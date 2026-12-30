"""Числа базы знаний: документы и чанки каждого сервиса области. Индекс строит `index_corpus`."""

import gc
import sqlite3
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fakes import ACME, GLOBEX, FailingEmbeddings, FakeEmbeddings, ModelDown
from test_retriever import (
    BROKEN,
    FAILURES,
    changed,
    indexed,
    numbered,
    remove,
    retriever,
    unclosed,
    write,
)

from triage.domain.errors import KnowledgeUnavailableError
from triage.domain.knowledge import ALL_SERVICES, ServiceScope, ServiceStats
from triage.infrastructure.retrieval.index import index_corpus
from triage.infrastructure.retrieval.retriever import SqliteHybridRetriever

DB = frozenset({"db"})


def row(service: str, documents: int, chunks: int) -> ServiceStats:
    return ServiceStats(service=service, documents=documents, chunks=chunks)


def test_documents_and_chunks_are_counted(tmp_path: Path) -> None:
    """Заголовок документов и первый чанк совпадают дословно: считаются не они."""
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma")
    write(tmp_path, "acme/b.md", "# One\nalpha")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [row("db", 2, 4)]


def test_each_service_has_its_own_row_ordered_by_name(tmp_path: Path) -> None:
    """Порядок вставки — `web`, `api`, `shared`, `db`; ни один из столбцов чисел его тоже не задаёт."""
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta", service="web")
    write(tmp_path, "acme/b.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma", service="api")
    write(tmp_path, "acme/c.md", "# One\nalpha", service="shared")
    write(tmp_path, "acme/d.md", "# One\nalpha", service="db")
    write(tmp_path, "acme/e.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma\n# Four\ndelta", service="db")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [
        row("api", 1, 3),
        row("db", 2, 5),
        row("shared", 1, 1),
        row("web", 1, 2),
    ]


@pytest.mark.parametrize(
    ("services", "found"),
    [
        pytest.param({"db"}, [row("db", 1, 2), row("shared", 1, 1)], id="one"),
        pytest.param({"web", "db"}, [row("db", 1, 2), row("shared", 1, 1), row("web", 1, 3)], id="two"),
        pytest.param({"db", "billing"}, [row("db", 1, 2), row("shared", 1, 1)], id="one-is-not-in-index"),
        pytest.param({"billing"}, [row("shared", 1, 1)], id="not-in-index"),
    ],
)
def test_only_services_of_the_scope_and_shared_are_counted(
    services: set[str], found: list[ServiceStats], tmp_path: Path
) -> None:
    """Имена чужих сервисов похожи на имя из области."""
    write(tmp_path, "acme/longer.md", "# One\nalpha", service="db-old")
    write(tmp_path, "acme/shorter.md", "# One\nalpha", service="b")
    write(tmp_path, "acme/web.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma", service="web")
    write(tmp_path, "acme/db.md", "# One\nalpha\n# Two\nbeta", service="db")
    write(tmp_path, "acme/common.md", "# One\nalpha", service="shared")
    scope: ServiceScope = frozenset(services)
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, scope) == found


def test_documents_of_both_types_and_every_chunk_are_counted(tmp_path: Path) -> None:
    """Ни фильтр по типу, ни предел в двадцать чанков от поиска сюда не переходят."""
    write(tmp_path, "acme/a.md", numbered(21, "alpha"))
    write(tmp_path, "acme/b.md", "# One\nalpha\n# Two\nbeta", doc_type="incident")
    write(tmp_path, "acme/c.md", numbered(22, "alpha"), service="shared", doc_type="incident")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, DB) == [row("db", 2, 23), row("shared", 1, 22)]


def test_documents_of_a_service_are_counted_together(tmp_path: Path) -> None:
    """Между документами `db` — документ другого сервиса; длинный раздел разрезан на два чанка с одним заголовком."""
    write(tmp_path, "acme/a.md", "# One\nalpha")
    write(tmp_path, "acme/b.md", "# One\nalpha", service="api")
    write(tmp_path, "acme/c.md", "# One\n" + "alpha " * 400)
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [row("api", 1, 1), row("db", 2, 3)]


def test_number_of_services_is_not_limited(tmp_path: Path) -> None:
    names = [f"s{number:02}" for number in range(21)]
    for name in names:
        write(tmp_path, f"acme/{name}.md", "# One\nalpha", service=name)
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [row(name, 1, 1) for name in names]


def test_simultaneous_calls_do_not_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Вызовы встречаются при открытии файла: область, сохранённая в экземпляре, досталась бы другому."""
    write(tmp_path, "acme/a.md", "# One\nalpha")
    write(tmp_path, "acme/b.md", "# One\nalpha\n# Two\nbeta", service="api")
    search = retriever(tmp_path, FakeEmbeddings())
    connect, meeting = sqlite3.connect, Barrier(2)

    def together(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        meeting.wait(5)
        db: sqlite3.Connection = connect(*args, **kwargs)
        return db

    monkeypatch.setattr(sqlite3, "connect", together)
    with ThreadPoolExecutor(2) as pool:
        calls = [pool.submit(search.stats, ACME, frozenset({name})) for name in ("db", "api")]
        assert [call.result() for call in calls] == [[row("db", 1, 1)], [row("api", 1, 2)]]


@pytest.mark.parametrize("services", [ALL_SERVICES, DB], ids=["all", "scope"])
def test_index_replaced_after_the_file_is_opened_does_not_mix(
    services: ServiceScope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Метка, имена сервисов и числа — из одного соединения: второе открыло бы уже другой файл."""
    search, embeddings = indexed(tmp_path)
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta", service="billing")
    index_corpus(tmp_path / "knowledge", tmp_path / "other", embeddings)
    replacement = tmp_path / "other" / "acme.sqlite"
    connect = sqlite3.connect

    def replacing(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        db: sqlite3.Connection = connect(*args, **kwargs)
        if replacement.exists():
            replacement.replace(tmp_path / "index" / "acme.sqlite")
        return db

    monkeypatch.setattr(sqlite3, "connect", replacing)
    assert search.stats(ACME, services) == [row("db", 1, 1)]
    # Подмена состоялась: следующий вызов видит новый файл.
    assert search.stats(ACME, ALL_SERVICES) == [row("billing", 1, 2)]


def test_numbers_belong_to_one_call(tmp_path: Path) -> None:
    """Ни тенант, ни область, ни прежние числа не остаются в экземпляре."""
    write(tmp_path, "acme/a.md", "# One\nalpha")
    write(tmp_path, "acme/b.md", "# One\nalpha\n# Two\nbeta", service="api")
    write(tmp_path, "globex/c.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma")
    embeddings = FakeEmbeddings()
    search = retriever(tmp_path, embeddings)
    assert search.stats(ACME, DB) == [row("db", 1, 1)]
    assert search.stats(GLOBEX, DB) == [row("db", 1, 3)]
    assert search.stats(ACME, frozenset({"api"})) == [row("api", 1, 2)]
    assert search.stats(ACME, ALL_SERVICES) == [row("api", 1, 2), row("db", 1, 1)]
    write(tmp_path, "acme/d.md", "# One\nalpha\n# Two\nbeta")
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert search.stats(ACME, DB) == [row("db", 2, 3)]
    assert search.stats(GLOBEX, ALL_SERVICES) == [row("db", 1, 3)]


def test_nothing_in_the_scope_and_no_shared_gives_no_rows(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# One\nalpha", service="api")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, DB) == []


def test_provider_is_not_asked(tmp_path: Path) -> None:
    """Числа читаются и тогда, когда сервер эмбеддингов не отвечает."""
    write(tmp_path, "acme/a.md", "# One\nalpha")
    retriever(tmp_path, FakeEmbeddings())
    embeddings = FailingEmbeddings(ModelDown("down"))
    search = SqliteHybridRetriever(tmp_path / "index", embeddings)
    assert search.stats(ACME, ALL_SERVICES) == [row("db", 1, 1)]
    assert search.stats(ACME, frozenset({"billing"})) == []
    assert (embeddings.questions, embeddings.requests) == ([], [])


@pytest.mark.parametrize(
    ("spoil", "text"),
    [
        pytest.param(remove, "acme.sqlite: index is not available", id="missing"),
        pytest.param(changed("UPDATE meta SET tenant = 'globex'"), "acme.sqlite: index does not match", id="tenant"),
        pytest.param(changed("UPDATE meta SET model = 'fake-embed/other'"), "acme.sqlite: index does not match", id="model"),
        pytest.param(changed("UPDATE meta SET format = format - 1"), "acme.sqlite: index does not match", id="format"),
    ],
)
def test_unsuitable_index_is_reported_until_it_is_rebuilt(spoil: Callable[[Path], None], text: str, tmp_path: Path) -> None:
    """Отказ — и после удачного ответа, и дважды; у другого тенанта числа те же."""
    write(tmp_path, "globex/b.md", "# One\nalpha\n# Two\nbeta")
    search, embeddings = indexed(tmp_path)
    assert search.stats(ACME, ALL_SERVICES) == [row("db", 1, 1)]
    spoil(tmp_path)
    for _ in range(2):
        with pytest.raises(KnowledgeUnavailableError) as caught:
            search.stats(ACME, ALL_SERVICES)
        assert str(caught.value) == text
        assert vars(caught.value) == {"__notes__": [str(tmp_path / "index" / "acme.sqlite")]}
    assert search.stats(GLOBEX, ALL_SERVICES) == [row("db", 1, 2)]
    index_corpus(tmp_path / "knowledge", tmp_path / "index", embeddings)
    assert search.stats(ACME, ALL_SERVICES) == [row("db", 1, 1)]


@pytest.mark.parametrize("services", [ALL_SERVICES, DB], ids=["all", "scope"])
@pytest.mark.parametrize("name", ["empty", "garbage", "directory", "corrupt", "no-chunks"])
def test_broken_index_is_an_error_and_not_zeros(name: str, services: ServiceScope, tmp_path: Path) -> None:
    search, _ = indexed(tmp_path)
    BROKEN[name](tmp_path)
    with pytest.raises(sqlite3.Error) as caught:
        search.stats(ACME, services)
    assert getattr(caught.value, "__notes__", []) == [str(tmp_path / "index" / "acme.sqlite")]


@pytest.mark.parametrize("name", [None, "no-chunks"], ids=["answer", "failure"])
def test_connection_is_closed_after_counting(name: str | None, tmp_path: Path) -> None:
    search, _ = indexed(tmp_path)
    if name:
        BROKEN[name](tmp_path)
    gc.collect()
    failure: Exception | None = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            search.stats(ACME, ALL_SERVICES)
        except sqlite3.Error as error:
            failure = error.with_traceback(None)  # кадр держит соединение
        del search
        assert unclosed(caught) == []
    assert (failure is None) == (name is None)


@pytest.mark.parametrize("name", [None, "missing", "label", "no-chunks"], ids=["answer", "missing", "label", "broken"])
def test_counting_shows_nothing(
    name: str | None, tmp_path: Path, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    search, _ = indexed(tmp_path)
    if name:
        FAILURES[name](tmp_path)
    caplog.set_level(1)
    for services in (ALL_SERVICES, DB, frozenset({"billing"})):  # все, один, ни одного
        with pytest.raises((KnowledgeUnavailableError, sqlite3.Error)) if name else nullcontext():
            search.stats(ACME, services)
    assert (caplog.records, *capfd.readouterr()) == ([], "", "")
