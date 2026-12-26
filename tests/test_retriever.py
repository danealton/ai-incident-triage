"""Поиск по индексу тенанта. Индекс строит `index_corpus`, векторы задаёт фейк: место в канале известно заранее."""

import gc
import math
import shutil
import sqlite3
import traceback
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fakes import ACME, GLOBEX, FailingEmbeddings, FakeEmbeddings, ModelDown
from hypothesis import given
from hypothesis import strategies as st

from triage.domain.errors import KnowledgeUnavailableError, ModelError
from triage.domain.knowledge import (
    ALL_SERVICES,
    ChunkMetadata,
    DocType,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
)
from triage.infrastructure.retrieval.index import index_corpus
from triage.infrastructure.retrieval.retriever import SqliteHybridRetriever

# Ни одного общего слова с корпусом и шапкой чанка: находит только канал векторов.
QUESTION = "  Zebra quagga?\n"
# Вектор вопроса — не вдоль оси: иначе хватило бы одной координаты документа, без самого вопроса.
CLOSE = [2 / 3, 1 / 3, 2 / 3]


def write(root: Path, name: str, body: str, title: str = "Postgres", service: str = "db", doc_type: str = "runbook") -> None:
    path = root / "knowledge" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntitle: {title}\nservice: {service}\ntype: {doc_type}\n---\n{body}\n")


def at(degrees: float) -> list[float]:
    """Вектор под углом к `CLOSE`: чем меньше угол, тем выше место."""
    along, across = math.cos(math.radians(degrees)), math.sin(math.radians(degrees)) / math.sqrt(2)
    return [along * CLOSE[0] + across, along * CLOSE[1], along * CLOSE[2] - across]


def retriever(root: Path, embeddings: FakeEmbeddings) -> SqliteHybridRetriever:
    index_corpus(root / "knowledge", root / "index", embeddings)
    return SqliteHybridRetriever(root / "index", embeddings)


def marked(**degrees: float) -> FakeEmbeddings:
    """Фейк, у которого чанк со словом `mark` стоит под своим углом к вопросу."""
    embeddings = FakeEmbeddings()
    embeddings.query_vector = CLOSE
    embeddings.marks = {mark: at(angle) for mark, angle in degrees.items()}
    return embeddings


def ask(text: str = QUESTION, **fields: Any) -> SearchQuery:
    values: dict[str, Any] = {"tenant": ACME, "services": ALL_SERVICES, "text": text} | fields
    return SearchQuery(**values)


def ids(chunks: list[RetrievedChunk]) -> list[str]:
    return [chunk.chunk_id for chunk in chunks]


# Канал векторов


def test_chunk_is_returned_with_metadata_and_score(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", "# Recovery\n## Restart\nalpha", title="Pool guide", service="pg-pool", doc_type="incident")
    assert retriever(tmp_path, marked(alpha=0)).retrieve(ask()) == [
        RetrievedChunk(
            chunk_id="pool#restart",
            doc_id="pool",
            content="[Doc: Pool guide | Section: Recovery > Restart | Service: pg-pool]\nalpha",
            score=1 / 61,
            metadata=ChunkMetadata(
                title="Pool guide", section="Recovery > Restart", service="pg-pool", doc_type=DocType.INCIDENT
            ),
        )
    ]


def test_closest_vector_is_first(tmp_path: Path) -> None:
    """Порядок не совпадает ни с порядком вставки, ни с именами; у близких углов первым — больший id. Поля — свои у каждого."""
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta", title="First")
    write(tmp_path, "acme/b.md", "# Three\ngamma\n# Four\ndelta", title="Second", service="api", doc_type="incident")
    found = retriever(tmp_path, marked(alpha=80, beta=11, gamma=170, delta=10)).retrieve(ask())
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [
        ("b#four", 1 / 61),
        ("a#two", 1 / 62),
        ("a#one", 1 / 63),
        ("b#three", 1 / 64),
    ]
    assert [(chunk.doc_id, chunk.content, *chunk.metadata.model_dump().values()) for chunk in found[:3]] == [
        ("b", "[Doc: Second | Section: Four | Service: api]\ndelta", "Second", "Four", "api", DocType.INCIDENT),
        ("a", "[Doc: First | Section: Two | Service: db]\nbeta", "First", "Two", "db", DocType.RUNBOOK),
        ("a", "[Doc: First | Section: One | Service: db]\nalpha", "First", "One", "db", DocType.RUNBOOK),
    ]


def test_equal_vectors_are_ordered_by_id(tmp_path: Path) -> None:
    """Ни порядок вставки, ни обратный, ни порядок разделов."""
    write(tmp_path, "acme/a.md", "# Zeta\nalpha\n# Alpha\nalpha")
    write(tmp_path, "acme/b.md", "# Beta\nalpha")
    assert ids(retriever(tmp_path, marked(alpha=20)).retrieve(ask())) == ["a#alpha", "a#zeta", "b#beta"]


@pytest.mark.parametrize(("fields", "count"), [({"top_k": 1}, 1), ({}, 5), ({"top_k": 10}, 10)], ids=["1", "default", "10"])
def test_no_more_than_top_k_chunks(fields: dict[str, Any], count: int, tmp_path: Path) -> None:
    marks = [f"m{number}" for number in range(11)]
    write(tmp_path, "acme/a.md", "\n".join(f"# {mark}\n{mark}" for mark in marks))
    angles = {mark: 100.0 - 5 * number for number, mark in enumerate(marks)}
    found = retriever(tmp_path, marked(**angles)).retrieve(ask(**fields))
    assert ids(found) == [f"a#{mark}" for mark in reversed(marks)][:count]


@pytest.mark.parametrize("question", [QUESTION, "z" * 999 + "q"], ids=["spaces", "longest"])
def test_question_is_embedded_once_and_unchanged(question: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    embeddings = marked(alpha=0)
    search = retriever(tmp_path, embeddings)
    embeddings.requests.clear()
    assert ids(search.retrieve(ask(question))) == ["a#one"]
    assert (embeddings.questions, embeddings.requests) == ([question], [])


def test_each_tenant_finds_its_own_chunks(tmp_path: Path) -> None:
    write(tmp_path, "acme/ours.md", "# One\nalpha")
    write(tmp_path, "globex/theirs.md", "# One\nalpha")
    search = retriever(tmp_path, marked(alpha=0))
    assert [ids(search.retrieve(ask(tenant=tenant))) for tenant in (GLOBEX, ACME, GLOBEX)] == [
        ["theirs#one"],
        ["ours#one"],
        ["theirs#one"],
    ]


def test_retriever_works_in_any_thread(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    search = retriever(tmp_path, marked(alpha=0))
    assert ids(search.retrieve(ask())) == ["a#one"]
    with ThreadPoolExecutor(1) as pool:
        assert ids(pool.submit(search.retrieve, ask()).result()) == ["a#one"]


def test_simultaneous_questions_do_not_mix(tmp_path: Path) -> None:
    """Оба вызова встречаются внутри провайдера: запрос, сохранённый в экземпляре, достался бы второму."""
    write(tmp_path, "acme/ours.md", "# One\nalpha\n# Two\nalpha")
    write(tmp_path, "globex/theirs.md", "# One\nalpha\n# Two\nalpha")
    embeddings = marked(alpha=0)
    search = retriever(tmp_path, embeddings)
    embeddings.meeting = Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        calls = [pool.submit(search.retrieve, ask(tenant=tenant, top_k=top_k)) for tenant, top_k in ((ACME, 1), (GLOBEX, 2))]
        assert [ids(call.result()) for call in calls] == [["ours#one"], ["theirs#one", "theirs#two"]]


def test_tenant_indexed_later_is_found(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    embeddings = marked(alpha=0)
    search = retriever(tmp_path, embeddings)
    write(tmp_path, "globex/b.md", "# One\nalpha")
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert ids(search.retrieve(ask(tenant=GLOBEX))) == ["b#one"]


def test_search_shows_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    search = retriever(tmp_path, marked(alpha=0))
    caplog.set_level(1)
    assert ids(search.retrieve(ask())) == ["a#one"]
    assert ids(search.retrieve(ask(services=frozenset({"db"}), doc_type=DocType.RUNBOOK))) == ["a#one"]
    assert ids(search.retrieve(ask("What does alpha mean?"))) == ["a#one"]
    assert (caplog.records, *capsys.readouterr()) == ([], "", "")


def test_new_index_is_seen_by_the_next_question(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    embeddings = marked(alpha=0, beta=0)
    search = retriever(tmp_path, embeddings)
    assert ids(search.retrieve(ask())) == ["a#one"]
    write(tmp_path, "acme/a.md", "# Two\nbeta", service="api")
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert ids(search.retrieve(ask())) == ["a#two"]


def unclosed(caught: list[warnings.WarningMessage]) -> list[str]:
    """Предупреждает деструктор соединения, поэтому сначала сборка мусора; исключение оттуда до теста не дошло бы."""
    gc.collect()
    return [str(warning.message) for warning in caught]


def test_connection_is_closed(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    search = retriever(tmp_path, marked(alpha=0))
    gc.collect()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert ids(search.retrieve(ask())) == ["a#one"]
        del search  # соединение могло остаться в экземпляре
        assert unclosed(caught) == []


def test_connection_is_closed_when_provider_is_down(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha")
    retriever(tmp_path, marked(alpha=0))
    down = ModelDown("down")
    search = SqliteHybridRetriever(tmp_path / "index", FailingEmbeddings(down))
    gc.collect()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(ModelDown):
            search.retrieve(ask())
        down.__traceback__ = None  # кадр `retrieve` держит соединение, и деструктор не сработал бы
        del search
        assert unclosed(caught) == []


# Фильтр


def places(chunks: list[RetrievedChunk]) -> list[tuple[int, str]]:
    """Выдача по порядку с местами, восстановленными из счёта единственного канала: место до фильтра было бы больше."""
    return [(round(1 / chunk.score) - 60, chunk.chunk_id) for chunk in chunks]


@pytest.mark.parametrize(
    ("services", "found"),
    [
        pytest.param({"db"}, ["common#one", "db#one"], id="one"),
        pytest.param({"db", "web"}, ["web#one", "common#one", "db#one"], id="two"),
        pytest.param({"db", "billing"}, ["common#one", "db#one"], id="one-is-not-in-index"),
        pytest.param({"billing"}, ["common#one"], id="not-in-index"),
    ],
)
def test_only_services_of_the_scope_and_shared(services: set[str], found: list[str], tmp_path: Path) -> None:
    """Чужих чанков больше, чем мест в канале, все ближе своих; имена чужих похожи на имя из области."""
    write(tmp_path, "acme/api.md", "\n".join(f"# {number}\nnear" for number in range(21)), service="api")
    write(tmp_path, "acme/longer.md", "# One\nnear", service="db-old")
    write(tmp_path, "acme/shorter.md", "# One\nnear", service="b")
    write(tmp_path, "acme/web.md", "# One\nmiddle", service="web")
    write(tmp_path, "acme/common.md", "# One\nfar", service="shared")
    write(tmp_path, "acme/db.md", "# One\nfarthest", service="db")
    search = retriever(tmp_path, marked(near=0, middle=30, far=45, farthest=60))
    assert places(search.retrieve(ask(services=frozenset(services)))) == list(enumerate(found, start=1))


def test_all_services_with_shared(tmp_path: Path) -> None:
    write(tmp_path, "acme/api.md", "# One\nalpha", service="api")
    write(tmp_path, "acme/db.md", "# One\nbeta", service="db")
    write(tmp_path, "acme/common.md", "# One\ngamma", service="shared")
    found = retriever(tmp_path, marked(alpha=10, beta=20, gamma=30)).retrieve(ask(services=ALL_SERVICES))
    assert ids(found) == ["api#one", "db#one", "common#one"]


def test_no_service_and_no_shared_gives_nothing(tmp_path: Path) -> None:
    write(tmp_path, "acme/api.md", "# One\nalpha", service="api")
    assert retriever(tmp_path, marked(alpha=0)).retrieve(ask(services=frozenset({"db"}))) == []


@pytest.mark.parametrize(("doc_type", "other"), [("runbook", "incident"), ("incident", "runbook")])
@pytest.mark.parametrize(
    ("services", "found"),
    [(frozenset({"db"}), ["common#one", "db#one"]), (ALL_SERVICES, ["api#one", "common#one", "db#one"])],
    ids=["scope", "all"],
)
def test_only_documents_of_the_type(services: ServiceScope, found: list[str], doc_type: str, other: str, tmp_path: Path) -> None:
    """Чанков другого типа больше, чем мест в канале, и они ближе — в том числе из `shared`."""
    write(tmp_path, "acme/other.md", "\n".join(f"# {number}\nnear" for number in range(21)), doc_type=other)
    write(tmp_path, "acme/common-other.md", "# One\nnear", service="shared", doc_type=other)
    write(tmp_path, "acme/api.md", "# One\nmiddle", service="api", doc_type=doc_type)
    write(tmp_path, "acme/common.md", "# One\nfar", service="shared", doc_type=doc_type)
    write(tmp_path, "acme/db.md", "# One\nfarthest", doc_type=doc_type)
    search = retriever(tmp_path, marked(near=0, middle=30, far=45, farthest=60))
    assert places(search.retrieve(ask(services=services, doc_type=doc_type))) == list(enumerate(found, start=1))


def test_scope_belongs_to_one_question(tmp_path: Path) -> None:
    """Ни область, ни тип, ни список сервисов тенанта не остаются в экземпляре."""
    write(tmp_path, "acme/api.md", "# One\nalpha", service="api")
    write(tmp_path, "acme/db.md", "# One\nalpha", service="db")
    write(tmp_path, "globex/web.md", "# One\nalpha", service="web")
    search = retriever(tmp_path, marked(alpha=0))
    scopes = [frozenset({"api"}), frozenset({"db"}), ALL_SERVICES]
    assert [ids(search.retrieve(ask(services=scope))) for scope in scopes] == [["api#one"], ["db#one"], ["api#one", "db#one"]]
    assert ids(search.retrieve(ask(tenant=GLOBEX, services=ALL_SERVICES))) == ["web#one"]
    assert ids(search.retrieve(ask(doc_type=DocType.INCIDENT))) == []
    assert ids(search.retrieve(ask(doc_type=DocType.RUNBOOK))) == ["api#one", "db#one"]


def test_top_k_and_order_hold_inside_the_scope(tmp_path: Path) -> None:
    write(tmp_path, "acme/db.md", "# Zeta\nalpha\n# Alpha\nalpha\n# Beta\nalpha")
    write(tmp_path, "acme/common.md", "# One\nbeta", service="shared")
    query = ask(services=frozenset({"db"}), doc_type=DocType.RUNBOOK, top_k=2)
    assert ids(retriever(tmp_path, marked(alpha=0, beta=30)).retrieve(query)) == ["db#alpha", "db#beta"]


# Канал слов и слияние


def numbered(marks: int, mark: str) -> str:
    """Разделы `n01`, `n02`, … с одним словом в каждом: при равных местах порядок — по номеру."""
    return "\n".join(f"# n{number:02}\n{mark}" for number in range(1, marks + 1))


def test_question_word_adds_its_place(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear\n# Two\nfar pool")
    found = retriever(tmp_path, marked(near=0, far=30)).retrieve(ask("pool"))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("a#two", 1 / 62 + 1 / 61), ("a#one", 1 / 61)]


def test_error_code_finds_its_chunk_and_not_the_next_code(tmp_path: Path) -> None:
    """Слова вокруг кода в чанке не встречаются: одного совпадения достаточно."""
    write(tmp_path, "acme/a.md", "# One\nnear ERR_POOL_430\n# Two\nfar ERR_POOL_429")
    found = retriever(tmp_path, marked(near=0, far=30)).retrieve(ask("what does ERR_POOL_429 mean?"))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("a#two", 1 / 62 + 1 / 61), ("a#one", 1 / 61)]


@pytest.mark.parametrize(
    "question",
    [
        pytest.param("connection", id="stem"),
        pytest.param("CONNECTIONS", id="case"),
        pytest.param("handbook", id="title"),
        pytest.param("naïve", id="diacritics"),
        pytest.param("пул", id="cyrillic"),
        pytest.param(" ".join(f"w{number}" for number in range(150)) + " s3", id="last-of-many"),
        pytest.param("s3" + " zebra" * 150, id="first-of-many"),
        pytest.param("zebra-s3-quagga", id="hyphens"),
        pytest.param("503", id="number"),
        pytest.param("not", id="stop-word"),
        pytest.param('"connections" AND zebra', id="syntax"),
    ],
)
def test_word_is_found(question: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear")
    write(tmp_path, "acme/b.md", "# Two\nfar naïve пул s3 503 not connections", title="Handbook")
    found = retriever(tmp_path, marked(near=0, far=30)).retrieve(ask(question))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("b#two", 1 / 62 + 1 / 61), ("a#one", 1 / 61)]


@pytest.mark.parametrize("question", ["ERR_POOL_42", "poo", "RR_POOL_429", "429_ERR"])
def test_part_of_a_word_is_not_a_match(question: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear ERR_POOL_429")
    found = retriever(tmp_path, marked(near=0)).retrieve(ask(question))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("a#one", 1 / 61)]


def test_chunk_with_more_matches_is_first_among_words(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear pool words words\n# Two\nfar pool pool pool")
    found = retriever(tmp_path, marked(near=0, far=30)).retrieve(ask("pool"))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [
        ("a#one", 1 / 61 + 1 / 62),
        ("a#two", 1 / 62 + 1 / 61),
    ]


def test_words_of_a_question_share_one_ranking(tmp_path: Path) -> None:
    """Совпали оба слова — это одно место в канале, а не два; порядок — общий `bm25`, а не порядок слов."""
    write(tmp_path, "acme/a.md", "# One\nnear pool pool\n# Two\nfar pool timeout")
    found = retriever(tmp_path, marked(near=0, far=30)).retrieve(ask("pool timeout"))
    assert {chunk.chunk_id: chunk.score for chunk in found} == {"a#one": 1 / 61 + 1 / 62, "a#two": 1 / 62 + 1 / 61}


def test_words_belong_to_one_question(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear pool\n# Two\nnear timeout")
    search = retriever(tmp_path, marked(near=0))
    assert [ids(search.retrieve(ask(word))) for word in ("timeout", "pool")] == [["a#two", "a#one"], ["a#one", "a#two"]]


def test_chunk_found_only_by_word_is_whole(tmp_path: Path) -> None:
    """Канал векторов занят ближними; `top_k` действует и на слитую выдачу."""
    write(tmp_path, "acme/a.md", numbered(20, "near"))
    write(
        tmp_path, "acme/b.md", "# Recovery\n## Restart\ntarget", title="Pool guide", service="pg-pool", doc_type="incident"
    )
    found = retriever(tmp_path, marked(near=0, target=60)).retrieve(ask("target", top_k=2))
    assert ids(found) == ["a#n01", "b#restart"]
    assert found[1] == RetrievedChunk(
        chunk_id="b#restart",
        doc_id="b",
        content="[Doc: Pool guide | Section: Recovery > Restart | Service: pg-pool]\ntarget",
        score=1 / 61,
        metadata=ChunkMetadata(
            title="Pool guide", section="Recovery > Restart", service="pg-pool", doc_type=DocType.INCIDENT
        ),
    )


def test_equal_word_matches_are_ordered_by_id(tmp_path: Path) -> None:
    """Места в канале векторов — обратные `chunk_id`: места в канале слов видны по счёту."""
    write(tmp_path, "acme/a.md", "# Two\nmiddle pool\n# Six\nfar pool")
    write(tmp_path, "acme/b.md", "# One\nnear pool")
    found = retriever(tmp_path, marked(near=0, middle=30, far=60)).retrieve(ask("pool"))
    assert {chunk.chunk_id: chunk.score for chunk in found} == {
        "a#six": 1 / 63 + 1 / 61,
        "a#two": 1 / 62 + 1 / 62,
        "b#one": 1 / 61 + 1 / 63,
    }


def test_twentieth_place_counts_and_the_next_does_not(tmp_path: Path) -> None:
    """Канал векторов: `target` за 19 или за 20 ближними; в канале слов он единственный."""
    embeddings = marked(near=0, target=60)
    scores = []
    for count in (19, 20):
        write(tmp_path, "acme/a.md", numbered(count, "near"))
        write(tmp_path, "acme/b.md", "# One\ntarget")
        found = {chunk.chunk_id: chunk.score for chunk in retriever(tmp_path, embeddings).retrieve(ask("target"))}
        scores.append(found.get("b#one"))
    assert scores == [1 / 80 + 1 / 61, 1 / 61]


def test_twentieth_word_match_counts_and_the_next_does_not(tmp_path: Path) -> None:
    """Канал слов: `b` за 19 или за 20 равными, потому что `chunk_id` больше. Их места в канале векторов заняты другими."""
    embeddings = marked(near=0, middle=30, far=60)
    write(tmp_path, "acme/b.md", "# n01\nnear pool")
    write(tmp_path, "acme/c.md", numbered(20, "middle"))
    scores = []
    for count in (19, 20):
        write(tmp_path, "acme/a.md", numbered(count, "far pool"))
        found = {chunk.chunk_id: chunk.score for chunk in retriever(tmp_path, embeddings).retrieve(ask("pool"))}
        scores.append(found["b#n01"])
    assert scores == [1 / 61 + 1 / 80, 1 / 61]


@pytest.mark.parametrize(
    ("services", "found"),
    [
        pytest.param(frozenset({"db"}), {"common#one": 1 / 61 + 1 / 62, "db#one": 1 / 62 + 1 / 61}, id="scope"),
        pytest.param(
            ALL_SERVICES, {"api#one": 1 / 61 + 1 / 63, "common#one": 1 / 62 + 1 / 62, "db#one": 1 / 63 + 1 / 61}, id="all"
        ),
    ],
)
def test_words_are_searched_in_the_scope(services: ServiceScope, found: dict[str, float], tmp_path: Path) -> None:
    """Места в канале слов обратны местам в канале векторов: `db` короче, и слово в нём чаще."""
    write(tmp_path, "acme/api.md", "# One\nnear pool filler filler filler filler filler filler", service="api")
    write(tmp_path, "acme/common.md", "# One\nmiddle pool filler filler", service="shared")
    write(tmp_path, "acme/db.md", "# One\nfar pool pool pool", service="db")
    search = retriever(tmp_path, marked(near=0, middle=30, far=60))
    assert {chunk.chunk_id: chunk.score for chunk in search.retrieve(ask("pool", services=services))} == found


@pytest.mark.parametrize(
    ("foreign", "services"),
    [
        pytest.param({"service": "api"}, frozenset({"db"}), id="service"),
        pytest.param({"doc_type": "incident"}, frozenset({"db"}), id="type"),
        pytest.param({"doc_type": "incident", "service": "shared"}, frozenset({"db"}), id="type-of-shared"),
        pytest.param({"doc_type": "incident"}, ALL_SERVICES, id="type-of-all"),
    ],
)
def test_foreign_word_matches_take_no_places(foreign: dict[str, str], services: ServiceScope, tmp_path: Path) -> None:
    """Чужих совпадений больше, чем мест в канале, и в каждом слово чаще, чем в своём."""
    write(tmp_path, "acme/a.md", numbered(21, "near pool pool pool"), **foreign)
    write(tmp_path, "acme/b.md", "# One\nfar pool filler filler filler")
    query = ask("pool", services=services, doc_type=DocType.RUNBOOK)
    found = retriever(tmp_path, marked(near=0, far=60)).retrieve(query)
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("b#one", 1 / 61 + 1 / 61)]


@pytest.mark.parametrize("question", ["???", "_", " ", '"', "* - ^ :"])
def test_question_without_words_uses_vectors_only(question: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nnear")
    found = retriever(tmp_path, marked(near=0)).retrieve(ask(question))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("a#one", 1 / 61)]


@pytest.fixture(scope="module")
def searched(tmp_path_factory: pytest.TempPathFactory) -> SqliteHybridRetriever:
    root = tmp_path_factory.mktemp("any-question")
    write(root, "acme/a.md", "# One\nnear pool AND OR NOT NEAR")
    write(root, "acme/b.md", "# One\nnear pool", service="api")
    return retriever(root, marked(near=0))


SYNTAX = st.sampled_from(['"', "AND", "OR", "NOT", "NEAR(", ")", "*", "^", ":", "-", "pool", "content"])


@given(st.text(min_size=1, max_size=1000) | st.lists(SYNTAX, min_size=1, max_size=50).map(" ".join))
def test_any_question_is_searched_in_the_scope(searched: SqliteHybridRetriever, question: str) -> None:
    assert ids(searched.retrieve(ask(question, services=frozenset({"db"})))) == ["a#one"]


# Отказы

ASKED = "zebrasecret"  # слово вопроса: в ошибке, логе и выводе его быть не должно


def change(root: Path, statement: str) -> None:
    with closing(sqlite3.connect(root / "index" / "acme.sqlite")) as db:
        db.executescript(statement)


def indexed(root: Path) -> tuple[SqliteHybridRetriever, FakeEmbeddings]:
    write(root, "acme/a.md", "# One\nalpha")
    embeddings = marked(alpha=0)
    return retriever(root, embeddings), embeddings


def remove(root: Path) -> None:
    (root / "index" / "acme.sqlite").unlink()


def remove_directory(root: Path) -> None:
    shutil.rmtree(root / "index")


@pytest.mark.parametrize("lose", [remove, remove_directory], ids=["file", "directory"])
def test_missing_index_is_reported_before_the_provider_is_asked(lose: Callable[[Path], None], tmp_path: Path) -> None:
    search, embeddings = indexed(tmp_path)
    lose(tmp_path)
    with pytest.raises(KnowledgeUnavailableError) as caught:
        search.retrieve(ask())
    assert str(caught.value) == "acme.sqlite: index is not available"
    assert isinstance(caught.value.__cause__, sqlite3.Error)
    assert vars(caught.value) == {"__notes__": [str(tmp_path / "index" / "acme.sqlite")]}
    assert embeddings.questions == []
    assert not (tmp_path / "index" / "acme.sqlite").exists()


def test_missing_index_is_named_by_its_tenant_and_found_after_indexing(tmp_path: Path) -> None:
    """Отказ не остаётся в экземпляре: `make index` чинит поиск без перезапуска."""
    search, embeddings = indexed(tmp_path)
    with pytest.raises(KnowledgeUnavailableError) as caught:
        search.retrieve(ask(tenant=GLOBEX))
    assert str(caught.value) == "globex.sqlite: index is not available"
    write(tmp_path, "globex/b.md", "# One\nalpha")
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert ids(search.retrieve(ask(tenant=GLOBEX))) == ["b#one"]


def test_index_without_access_is_reported(tmp_path: Path) -> None:
    search, embeddings = indexed(tmp_path)
    path = tmp_path / "index" / "acme.sqlite"
    path.chmod(0)
    try:
        with pytest.raises(KnowledgeUnavailableError) as caught:
            search.retrieve(ask())
    finally:
        path.chmod(0o600)
    assert str(caught.value) == "acme.sqlite: index is not available"
    assert vars(caught.value) == {"__notes__": [str(path)]}
    assert embeddings.questions == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE meta SET tenant = 'globex'",
        "UPDATE meta SET model = 'fake-embed/other'",
        "UPDATE meta SET format = format + 1",
        "UPDATE meta SET format = format - 1",
        "DELETE FROM meta",
        "INSERT INTO meta SELECT 'globex', model, dimension, format FROM meta",
    ],
    ids=["tenant", "model", "newer-format", "older-format", "no-label", "two-labels"],
)
def test_index_with_another_label_is_reported_before_the_provider_is_asked(statement: str, tmp_path: Path) -> None:
    search, embeddings = indexed(tmp_path)
    change(tmp_path, statement)
    with pytest.raises(KnowledgeUnavailableError) as caught:
        search.retrieve(ask())
    assert str(caught.value) == "acme.sqlite: index does not match"
    assert vars(caught.value) == {"__notes__": [str(tmp_path / "index" / "acme.sqlite")]}
    assert embeddings.questions == []


def test_index_rebuilt_with_another_model_is_noticed_until_it_is_rebuilt_again(tmp_path: Path) -> None:
    """Размерность та же: без сверки метки порядок был бы бессмысленным, а ошибки не было бы."""
    write(tmp_path, "globex/b.md", "# One\nalpha")
    search, embeddings = indexed(tmp_path)
    assert ids(search.retrieve(ask(tenant=GLOBEX))) == ["b#one"]
    index_corpus(tmp_path / "knowledge", tmp_path / "index", FakeEmbeddings(model="fake-embed/other"))
    with pytest.raises(KnowledgeUnavailableError) as caught:
        search.retrieve(ask(tenant=GLOBEX))
    assert str(caught.value) == "globex.sqlite: index does not match"
    assert embeddings.questions == [QUESTION]
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert ids(search.retrieve(ask(tenant=GLOBEX))) == ["b#one"]


@pytest.mark.parametrize("services", [ALL_SERVICES, frozenset({"billing"})], ids=["found", "nothing-in-scope"])
@pytest.mark.parametrize(
    "vector",
    [[0.0, 0.0, 0.0], [1.0, 1.0, math.nan], [1.0, 1.0, -math.inf], [], [1.0, 1.0], [1.0, 1.0, 1.0, 1.0]],
    ids=["zero", "nan", "infinity", "empty", "short", "long"],
)
def test_unusable_query_vector_is_a_model_error(vector: list[float], services: ServiceScope, tmp_path: Path) -> None:
    search, embeddings = indexed(tmp_path)
    embeddings.query_vector = vector
    with pytest.raises(ModelError) as caught:
        search.retrieve(ask(services=services))
    assert str(caught.value) == "unusable query vector"
    assert embeddings.questions == [QUESTION]


def test_query_vector_is_compared_with_the_dimension_of_the_label(tmp_path: Path) -> None:
    search, _ = indexed(tmp_path)
    change(tmp_path, "UPDATE meta SET dimension = 4")
    with pytest.raises(ModelError) as caught:
        search.retrieve(ask())
    assert str(caught.value) == "unusable query vector"


def empty(root: Path) -> None:
    (root / "index" / "acme.sqlite").write_bytes(b"")


def garbage(root: Path) -> None:
    (root / "index" / "acme.sqlite").write_bytes(b"not a database, but long enough to have a header" * 10)


def directory(root: Path) -> None:
    remove(root)
    (root / "index" / "acme.sqlite").mkdir()


def changed(statement: str) -> Callable[[Path], None]:
    return lambda root: change(root, statement)


def corrupt(root: Path) -> None:
    """Затёрта страница таблицы `chunks`: заголовок файла и метка целы."""
    path = root / "index" / "acme.sqlite"
    with closing(sqlite3.connect(path)) as db:
        ((size,),) = db.execute("PRAGMA page_size")
        ((page,),) = db.execute("SELECT rootpage FROM sqlite_master WHERE name = 'chunks'")
    data = bytearray(path.read_bytes())
    data[(page - 1) * size : page * size] = b"\xff" * size
    path.write_bytes(data)


WITHOUT_LABEL = {"empty": empty, "garbage": garbage, "directory": directory}
BROKEN = WITHOUT_LABEL | {
    "corrupt": corrupt,
    "no-chunks": changed("DROP TABLE chunks"),
    "no-words": changed("DROP TABLE chunks_fts"),
    "not-utf8": changed("UPDATE chunks SET title = CAST(x'ff' AS TEXT)"),
}


@pytest.mark.parametrize("name", BROKEN)
def test_broken_index_is_an_error_of_sqlite_with_the_path(name: str, tmp_path: Path) -> None:
    """Сбой не выдаётся ни за «индекса нет», ни за «ничего не найдено»; без метки провайдер не спрошен."""
    search, embeddings = indexed(tmp_path)
    BROKEN[name](tmp_path)
    with pytest.raises(sqlite3.Error) as caught:
        search.retrieve(ask())
    assert getattr(caught.value, "__notes__", []) == [str(tmp_path / "index" / "acme.sqlite")]
    assert embeddings.questions == ([] if name in WITHOUT_LABEL else [QUESTION])


def test_provider_error_passes_unchanged(tmp_path: Path) -> None:
    indexed(tmp_path)
    down = ModelDown("down")
    embeddings = FailingEmbeddings(down)
    with pytest.raises(ModelDown) as caught:
        SqliteHybridRetriever(tmp_path / "index", embeddings).retrieve(ask())
    assert caught.value is down
    assert vars(down) == {}  # ни заметок, ни атрибутов
    assert embeddings.questions == [QUESTION]


def test_index_replaced_during_the_question_does_not_mix(tmp_path: Path) -> None:
    """Оба канала читают файл, открытый до обращения к провайдеру."""
    write(tmp_path, "acme/a.md", "# One\nalpha")

    class Replacing(FakeEmbeddings):
        def embed_query(self, text: str) -> list[float]:
            write(tmp_path, "acme/a.md", "# Two\nalpha")
            index_corpus(tmp_path / "knowledge", tmp_path / "index", self)
            return super().embed_query(text)

    embeddings = Replacing()
    embeddings.query_vector, embeddings.marks = CLOSE, {"alpha": at(0)}
    search = retriever(tmp_path, embeddings)
    found = search.retrieve(ask("alpha"))
    assert [(chunk.chunk_id, chunk.score) for chunk in found] == [("a#one", 1 / 61 + 1 / 61)]


def test_index_replaced_after_the_file_is_opened_does_not_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Метку сверяют в том же соединении, из которого отвечают: второе открыло бы уже другой файл."""
    search, _ = indexed(tmp_path)
    write(tmp_path, "acme/a.md", "# Two\nalpha", service="billing")
    # Размерность и сервис тоже другие: видно и отдельное чтение каждого из них.
    index_corpus(tmp_path / "knowledge", tmp_path / "other", FakeEmbeddings(model="fake-embed/other", dimension=4))
    replacement = tmp_path / "other" / "acme.sqlite"
    connect = sqlite3.connect

    def replacing(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        db: sqlite3.Connection = connect(*args, **kwargs)
        if replacement.exists():
            replacement.replace(tmp_path / "index" / "acme.sqlite")
        return db

    monkeypatch.setattr(sqlite3, "connect", replacing)
    assert ids(search.retrieve(ask())) == ["a#one"]
    # Подмена состоялась: следующий вопрос видит чужую метку.
    with pytest.raises(KnowledgeUnavailableError, match="index does not match"):
        search.retrieve(ask())


def untouched(root: Path) -> None:
    """Файл цел: отказ — у провайдера или в его ответе."""


FAILURES = BROKEN | {
    "missing": remove,
    "label": changed("DELETE FROM meta"),
    "vector": untouched,
    "provider": untouched,
}


def failing(root: Path, name: str) -> SqliteHybridRetriever:
    """Ретривер, у которого следующий вопрос кончится отказом `name`."""
    search, embeddings = indexed(root)
    FAILURES[name](root)
    if name == "vector":
        embeddings.query_vector = []
    return SqliteHybridRetriever(root / "index", FailingEmbeddings(ModelDown("down"))) if name == "provider" else search


@pytest.mark.parametrize("name", FAILURES)
def test_failure_does_not_show_the_question(
    name: str, tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    search = failing(tmp_path, name)
    caplog.set_level(1)
    with pytest.raises((sqlite3.Error, KnowledgeUnavailableError, ModelError)) as caught:
        search.retrieve(ask(ASKED))
    shown = [*traceback.format_exception(caught.value), repr(vars(caught.value)), *map(repr, map(vars, caplog.records))]
    assert ASKED not in "".join([*shown, *capsys.readouterr()])


@pytest.mark.parametrize(
    ("name", "expected"),
    [("label", KnowledgeUnavailableError), ("vector", ModelError), ("no-chunks", sqlite3.Error), ("garbage", sqlite3.Error)],
    ids=["label", "vector", "no-chunks", "garbage"],
)
def test_connection_is_closed_after_a_failure(name: str, expected: type[Exception], tmp_path: Path) -> None:
    search = failing(tmp_path, name)
    gc.collect()
    failure: Exception | None = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            search.retrieve(ask())
        except (sqlite3.Error, KnowledgeUnavailableError, ModelError) as error:
            failure = error.with_traceback(None)  # кадр `retrieve` держит соединение
        del search
        assert unclosed(caught) == []
    assert isinstance(failure, expected)
