import hashlib
import os
import resource
import shutil
import sqlite3
import traceback
from array import array
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fakes import ACME, FailingEmbeddings, FakeEmbeddings, ModelDown
from hypothesis import given
from hypothesis import strategies as st

from triage.infrastructure.retrieval.chunking import CorpusError
from triage.infrastructure.retrieval.corpus import read_corpus
from triage.infrastructure.retrieval.index import IndexingError, index_corpus

RECOVERY = "# Recovery\nRestart the pool."
CAUSES = "# Causes\nToo many connections."


def write(
    root: Path, name: str, body: str = RECOVERY, title: str = "Postgres", service: str = "pg-pool", doc_type: str = "incident"
) -> None:
    path = root / "knowledge" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntitle: {title}\nservice: {service}\ntype: {doc_type}\n---\n{body}\n")


def index(root: Path, embeddings: FakeEmbeddings) -> None:
    index_corpus(root / "knowledge", root / "index", embeddings)


def rows(path: Path, sql: str, *parameters: str) -> list[tuple[object, ...]]:
    assert path.is_file(), "индекса нет"
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as db:
        return db.execute(sql, parameters).fetchall()


def acme(root: Path, sql: str, *parameters: str) -> list[tuple[object, ...]]:
    return rows(root / "index" / "acme.sqlite", sql, *parameters)


def files(root: Path) -> list[str]:
    assert (root / "index").is_dir(), "каталога индекса нет"
    return sorted(path.name for path in (root / "index").iterdir())


def unit(vector: list[float]) -> bytes:
    norm = sum(value * value for value in vector) ** 0.5
    return array("f", [value / norm for value in vector]).tobytes()


# Новый индекс


def test_chunk_is_stored_with_metadata_hash_and_vector(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", "# Recovery\n## Restart\nRestart the pool.")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    content = "[Doc: Postgres | Section: Recovery > Restart | Service: pg-pool]\nRestart the pool."
    assert acme(tmp_path, "SELECT * FROM chunks") == [
        (
            1, "pool#restart", "pool", "Postgres", "Recovery > Restart", "pg-pool", "incident",
            content, hashlib.sha256(content.encode()).hexdigest(), unit(embeddings.vector(content)),
        )
    ]  # fmt: skip


def test_metadata_and_hash_belong_to_their_chunks(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md")
    write(tmp_path, "acme/b.md", "# Rollback\nRoll back.", title="Gateway", service="gateway", doc_type="runbook")

    index(tmp_path, FakeEmbeddings())

    first = "[Doc: Postgres | Section: Recovery | Service: pg-pool]\nRestart the pool."
    second = "[Doc: Gateway | Section: Rollback | Service: gateway]\nRoll back."
    sql = "SELECT chunk_id, doc_id, title, section, service, doc_type, content_hash FROM chunks ORDER BY id"
    assert acme(tmp_path, sql) == [
        ("a#recovery", "a", "Postgres", "Recovery", "pg-pool", "incident", hashlib.sha256(first.encode()).hexdigest()),
        ("b#rollback", "b", "Gateway", "Rollback", "gateway", "runbook", hashlib.sha256(second.encode()).hexdigest()),
    ]


def test_columns_are_named_for_search(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")

    index(tmp_path, FakeEmbeddings())

    assert [name for (name,) in acme(tmp_path, "SELECT name FROM pragma_table_info('chunks')")] == [
        "id", "chunk_id", "doc_id", "title", "section", "service", "doc_type", "content", "content_hash", "vector",
    ]  # fmt: skip


@pytest.mark.parametrize(("model", "dimension"), [("nomic/search_document", 3), ("other", 5)])
def test_label_names_tenant_model_dimension_and_format(model: str, dimension: int, tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")

    index(tmp_path, FakeEmbeddings(model, dimension))

    assert acme(tmp_path, "SELECT tenant, model, dimension, format FROM meta") == [("acme", model, dimension, 1)]


def test_vectors_are_normalized_and_stay_with_their_chunks(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    embeddings = FakeEmbeddings()
    embeddings.vectors = [[3.0, 4.0], [0.0, -0.5]]

    index(tmp_path, embeddings)

    assert acme(tmp_path, "SELECT chunk_id, vector FROM chunks ORDER BY id") == [
        ("pool#recovery", array("f", [0.6, 0.8]).tobytes()),
        ("pool#causes", array("f", [0.0, -1.0]).tobytes()),
    ]


@pytest.mark.parametrize(
    ("query", "found"),
    [("connection", ["pool#causes"]), ("restarting", ["pool#recovery"]), ("postgres", ["pool#recovery", "pool#causes"]), ("absent", []), ('"the pool"', ["pool#recovery"])],
)
def test_full_text_index_finds_stem_and_header_words(query: str, found: list[str], tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")

    index(tmp_path, FakeEmbeddings())

    sql = "SELECT chunk_id FROM chunks_fts JOIN chunks ON chunks.id = chunks_fts.rowid WHERE chunks_fts MATCH ? ORDER BY id"
    assert acme(tmp_path, sql, query) == [(chunk_id,) for chunk_id in found]


def test_each_tenant_has_its_own_file_and_one_request(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", f"{RECOVERY}\n{CAUSES}")
    write(tmp_path, "acme/b.md", "# Rollback\nAcme way.", service="gateway")
    write(tmp_path, "globex/a.md", "# Recovery\nGlobex way.")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    header = "[Doc: Postgres | Section: "
    acme_texts = [
        f"{header}Recovery | Service: pg-pool]\nRestart the pool.",
        f"{header}Causes | Service: pg-pool]\nToo many connections.",
        f"{header}Rollback | Service: gateway]\nAcme way.",
    ]
    globex_texts = [f"{header}Recovery | Service: pg-pool]\nGlobex way."]
    assert files(tmp_path) == ["acme.sqlite", "globex.sqlite"]
    assert embeddings.requests == [acme_texts, globex_texts]
    for name, texts in [("acme", acme_texts), ("globex", globex_texts)]:
        path = tmp_path / "index" / f"{name}.sqlite"
        expected = list(enumerate(texts, start=1))
        assert rows(path, "SELECT id, content FROM chunks ORDER BY id") == expected
        assert rows(path, "SELECT rowid, content FROM chunks_fts ORDER BY rowid") == expected
        assert rows(path, "SELECT tenant FROM meta") == [(name,)]


def test_chunks_with_equal_text_are_separate_rows(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{RECOVERY}")

    index(tmp_path, FakeEmbeddings())

    assert acme(tmp_path, "SELECT id, chunk_id FROM chunks ORDER BY id") == [(1, "pool#recovery"), (2, "pool#recovery-2")]
    assert acme(tmp_path, "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'restart' ORDER BY rowid") == [(1,), (2,)]


@pytest.mark.parametrize("name", ["var/deep/index", "in dex?mode=memory#x%20"])
@pytest.mark.parametrize("relative", [False, True])
def test_index_directory_is_created(name: str, relative: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path, "acme/pool.md")
    monkeypatch.chdir(tmp_path)

    index_corpus(tmp_path / "knowledge", Path(name) if relative else tmp_path / name, FakeEmbeddings())

    assert rows(tmp_path / name / "acme.sqlite", "SELECT chunk_id FROM chunks") == [("pool#recovery",)]
    assert [path.name for path in (tmp_path / name).iterdir()] == ["acme.sqlite"]


def test_corpus_error_in_any_tenant_stops_before_requests(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    write(tmp_path, "globex/README.md")
    embeddings = FakeEmbeddings()

    with pytest.raises(CorpusError):
        index(tmp_path, embeddings)

    assert embeddings.requests == []
    assert not (tmp_path / "index").exists()


def test_indexing_shows_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(1)
    write(tmp_path, "acme/pool.md")

    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite"]
    assert (caplog.records, "".join(capsys.readouterr())) == ([], "")


# Отказы


@pytest.mark.parametrize(
    ("vectors", "reason"),
    [
        ([[1.0, 2.0]], "wrong number of vectors"),
        ([[1.0, 2.0]] * 3, "wrong number of vectors"),
        ([], "wrong number of vectors"),
        ([[1.0, 2.0], [0.0, 0.0]], "vector without direction"),
        ([[float("nan"), 1.0], [1.0, 2.0]], "vector without direction"),
        ([[1.0, 2.0], [float("inf"), 1.0]], "vector without direction"),
        ([[], []], "vector without direction"),
        ([[1.0, 2.0], [1.0, 2.0, 3.0]], "vectors of different dimensions"),
    ],
    ids=["fewer", "more", "none", "zero", "nan", "inf", "empty", "dimensions"],
)
@pytest.mark.parametrize("tenant", ["acme", "globex"])
def test_unusable_vectors_leave_no_index(vectors: list[list[float]], reason: str, tenant: str, tmp_path: Path) -> None:
    write(tmp_path, f"{tenant}/pool.md", f"{RECOVERY}\n{CAUSES}")
    embeddings = FakeEmbeddings()
    embeddings.vectors = vectors

    with pytest.raises(IndexingError) as info:
        index(tmp_path, embeddings)

    assert str(info.value) == f"{tenant}: {reason}"
    assert not list(tmp_path.glob("index/*"))


def test_vector_error_names_the_tenant_that_failed(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    write(tmp_path, "globex/pool.md")
    embeddings = FakeEmbeddings()
    embeddings.vectors = [[1.0, 2.0], [3.0, 4.0]]

    with pytest.raises(IndexingError) as info:
        index(tmp_path, embeddings)

    assert str(info.value) == "globex: wrong number of vectors"


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("vectors", [[], [[1.0, 2.0], [0.0, 0.0]], [[1.0, 2.0], [1.0]]], ids=["number", "zero", "dimensions"])
def test_vector_error_does_not_carry_document_text(
    vectors: list[list[float]], tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1)
    write(tmp_path, "acme/pool.md", f"{RECOVERY} zebrasecret\n{CAUSES} zebrasecret")
    embeddings = FakeEmbeddings()
    embeddings.vectors = vectors

    with pytest.raises(IndexingError) as info:
        index(tmp_path, embeddings)

    assert (info.value.__context__, vars(info.value)) == (None, {})
    assert "zebrasecret" not in "".join(traceback.format_exception(info.value))
    assert (caplog.records, "".join(capsys.readouterr())) == ([], "")


def test_failed_write_keeps_previous_index(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    before = path.read_bytes()
    write(tmp_path, "acme/pool.md", CAUSES)
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)

    # Настоящий отказ записи посреди файла; предел — на весь процесс, поэтому только вокруг вызова.
    resource.setrlimit(resource.RLIMIT_FSIZE, (1000, hard))
    try:
        with pytest.raises(OSError, match="File too large"):
            index(tmp_path, FakeEmbeddings())
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))

    assert path.read_bytes() == before
    assert files(tmp_path) == [f"acme.{os.getpid()}.sqlite.tmp", "acme.sqlite"]


# Повторная индексация


def snapshot(path: Path) -> list[list[tuple[object, ...]]]:
    return [rows(path, sql) for sql in ("SELECT * FROM meta", "SELECT * FROM chunks", "SELECT rowid, * FROM chunks_fts")]


def built_from_scratch(root: Path, scratch: Path, embeddings: FakeEmbeddings) -> list[list[tuple[object, ...]]]:
    index_corpus(root / "knowledge", scratch, FakeEmbeddings(embeddings.model, embeddings.dimension))
    return snapshot(scratch / "acme.sqlite")


def change(path: Path, *statements: str) -> None:
    with closing(sqlite3.connect(path)) as db:
        for statement in statements:
            db.execute(statement)
        db.commit()


def contents(root: Path) -> list[str]:
    return [str(content) for (content,) in acme(root, "SELECT content FROM chunks ORDER BY id")]


def test_changed_title_requests_every_chunk_of_the_document(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}", title="PostgreSQL")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == [contents(tmp_path)]
    assert snapshot(tmp_path / "index" / "acme.sqlite") == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


@pytest.mark.parametrize("dimension", [3, 4])
def test_another_model_requests_everything(dimension: int, tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings("nomic/a", 3))
    embeddings = FakeEmbeddings("nomic/b", dimension)

    index(tmp_path, embeddings)

    assert embeddings.requests == [contents(tmp_path)]
    assert acme(tmp_path, "SELECT model, dimension FROM meta") == [("nomic/b", dimension)]
    assert snapshot(tmp_path / "index" / "acme.sqlite") == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


@pytest.mark.parametrize(
    "statements",
    [["UPDATE meta SET format = 0"], ["UPDATE meta SET format = 2"], ["UPDATE meta SET format = 2", "ALTER TABLE chunks DROP COLUMN vector"]],
    ids=["older", "newer", "newer-without-vector"],
)
def test_another_file_format_requests_everything(statements: list[str], tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    change(path, *statements)
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == [contents(tmp_path)]
    assert snapshot(path) == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


def test_dimension_may_change_when_no_previous_vector_is_used(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", RECOVERY)
    index(tmp_path, FakeEmbeddings(dimension=3))
    write(tmp_path, "acme/pool.md", CAUSES)

    index(tmp_path, FakeEmbeddings(dimension=4))

    assert acme(tmp_path, "SELECT dimension FROM meta") == [(4,)]


def test_failed_provider_keeps_indexes_not_yet_replaced(tmp_path: Path) -> None:
    for name in ["acme", "globex", "initech"]:
        write(tmp_path, f"{name}/pool.md")
    index(tmp_path, FakeEmbeddings())
    before = {name: (tmp_path / "index" / name).read_bytes() for name in files(tmp_path)}
    for name in ["acme", "globex", "initech"]:
        write(tmp_path, f"{name}/pool.md", CAUSES)
    error = ModelDown("no answer")

    with pytest.raises(ModelDown) as info:
        index(tmp_path, FailingEmbeddings(error, answers=1))

    after = {name: (tmp_path / "index" / name).read_bytes() for name in files(tmp_path)}
    assert info.value is error
    assert [name for name in before if after[name] != before[name]] == ["acme.sqlite"]
    assert list(after) == list(before)


def test_open_connection_keeps_reading_the_previous_index(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        # Открыть файл, но не читать `chunks`: прочитанное SQLite ответил бы из своего кеша.
        assert db.execute("SELECT tenant FROM meta").fetchall() == [("acme",)]
        write(tmp_path, "acme/pool.md", CAUSES)

        index(tmp_path, FakeEmbeddings())

        assert db.execute("SELECT chunk_id FROM chunks").fetchall() == [("pool#recovery",)]
    assert acme(tmp_path, "SELECT chunk_id FROM chunks") == [("pool#causes",)]


def test_changed_tenant_leaves_the_other_file_as_it_was(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    write(tmp_path, "globex/pool.md")
    index(tmp_path, FakeEmbeddings())
    before = (tmp_path / "index" / "globex.sqlite").read_bytes()
    write(tmp_path, "acme/pool.md", CAUSES)

    index(tmp_path, FakeEmbeddings())

    assert (tmp_path / "index" / "globex.sqlite").read_bytes() == before


def test_repeated_run_requests_nothing_and_changes_nothing(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", f"{RECOVERY}\n{CAUSES}")
    write(tmp_path, "acme/b.md")
    write(tmp_path, "globex/a.md")
    index(tmp_path, FakeEmbeddings())
    paths = [tmp_path / "index" / name for name in files(tmp_path)]
    before = [snapshot(path) for path in paths]
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == []
    assert [snapshot(path) for path in paths] == before


@pytest.mark.parametrize("name", ["index", "in dex?mode=memory#x%20"])
@pytest.mark.parametrize("relative", [False, True])
def test_previous_index_is_found_by_any_path(name: str, relative: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path, "acme/pool.md")
    monkeypatch.chdir(tmp_path)
    index_dir = Path(name) if relative else tmp_path / name
    index_corpus(tmp_path / "knowledge", index_dir, FakeEmbeddings())
    embeddings = FakeEmbeddings()

    index_corpus(tmp_path / "knowledge", index_dir, embeddings)

    assert embeddings.requests == []


def test_changed_section_is_requested_alone(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY} zebrasecret\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", f"# Recovery\nRaise the limit.\n{CAUSES}")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == [["[Doc: Postgres | Section: Recovery | Service: pg-pool]\nRaise the limit."]]
    assert acme(tmp_path, "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'zebrasecret'") == []
    assert snapshot(tmp_path / "index" / "acme.sqlite") == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


def test_removed_document_leaves_no_trace(tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", "# Recovery\nzebrasecret")
    write(tmp_path, "acme/b.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    assert b"zebrasecret" in path.read_bytes()
    (tmp_path / "knowledge" / "acme" / "a.md").unlink()
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == []
    assert b"zebrasecret" not in path.read_bytes()
    assert snapshot(path) == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


def test_added_document_is_requested_alone(tmp_path: Path) -> None:
    write(tmp_path, "acme/b.md", f"{RECOVERY}\n{CAUSES}")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/a.md", "# Rollback\nRoll back.", service="gateway")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == [["[Doc: Postgres | Section: Rollback | Service: gateway]\nRoll back."]]
    assert snapshot(tmp_path / "index" / "acme.sqlite") == built_from_scratch(tmp_path, tmp_path / "scratch", embeddings)


def test_one_of_equal_sections_is_removed_without_requests(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{RECOVERY}")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", RECOVERY)
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == []
    assert acme(tmp_path, "SELECT chunk_id FROM chunks") == [("pool#recovery",)]


def test_new_vector_of_another_dimension_keeps_previous_index(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", RECOVERY)
    index(tmp_path, FakeEmbeddings(dimension=3))
    path = tmp_path / "index" / "acme.sqlite"
    before = path.read_bytes()
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")

    with pytest.raises(IndexingError) as info:
        index(tmp_path, FakeEmbeddings(dimension=4))

    assert str(info.value) == "acme: vectors of different dimensions"
    assert path.read_bytes() == before


def test_file_labelled_with_another_tenant_gives_no_vectors(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "globex/pool.md")
    shutil.copy(tmp_path / "index" / "acme.sqlite", tmp_path / "index" / "globex.sqlite")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == [contents(tmp_path)]
    assert rows(tmp_path / "index" / "globex.sqlite", "SELECT tenant FROM meta") == [("globex",)]


def test_changed_type_reaches_the_index_without_requests(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", doc_type="incident")
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", doc_type="runbook")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == []
    assert acme(tmp_path, "SELECT doc_type FROM chunks") == [("runbook",)]


def test_number_of_vectors_is_checked_for_missing_texts_only(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", RECOVERY)
    index(tmp_path, FakeEmbeddings())
    write(tmp_path, "acme/pool.md", f"{RECOVERY}\n{CAUSES}")
    embeddings = FakeEmbeddings()
    embeddings.vectors = [[1.0, 2.0, 3.0], [3.0, 2.0, 1.0]]

    with pytest.raises(IndexingError) as info:
        index(tmp_path, embeddings)

    assert str(info.value) == "acme: wrong number of vectors"


DOCUMENTS = st.dictionaries(
    st.sampled_from(["a", "b", "c"]),
    st.lists(st.sampled_from([RECOVERY, RECOVERY.upper(), CAUSES, "# Recovery\nRaise the limit.", "# Rollback\nRoll back."]), min_size=1, max_size=3),
    min_size=1,
)


@given(states=st.lists(DOCUMENTS, min_size=1, max_size=4))
def test_index_follows_any_sequence_of_corpus_states(states: list[dict[str, list[str]]]) -> None:
    known: set[str] = set()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for state in states:
            shutil.rmtree(root / "knowledge", ignore_errors=True)
            for doc_id, sections in state.items():
                write(root, f"acme/{doc_id}.md", "\n".join(sections))
            chunks = read_corpus(root / "knowledge")[ACME]
            embeddings = FakeEmbeddings()

            index(root, embeddings)

            expected = [(chunk.chunk_id, chunk.content, unit(embeddings.vector(chunk.content))) for chunk in chunks]
            texts = [chunk.content for chunk in chunks]
            missing = [text for text in texts if text not in known]
            assert acme(root, "SELECT chunk_id, content, vector FROM chunks ORDER BY id") == expected
            assert acme(root, "SELECT rowid, content FROM chunks_fts ORDER BY rowid") == list(enumerate(texts, start=1))
            assert embeddings.requests == ([missing] if missing else [])
            known = set(texts)


# Прежний файл — не индекс или не читается

NOT_AN_INDEX: dict[str, list[str] | bytes] = {
    "garbage": b"not a database" * 500,
    "short": b"x",
    "empty": b"",
    "no-meta": ["DROP TABLE meta"],
    "no-column": ["ALTER TABLE meta DROP COLUMN tenant"],
    "no-row": ["DELETE FROM meta"],
    "no-chunks": ["DROP TABLE chunks"],
    "no-vector": ["ALTER TABLE chunks DROP COLUMN vector"],
}


def spoil(path: Path, how: list[str] | bytes) -> None:
    if isinstance(how, bytes):
        path.write_bytes(how)
    else:
        change(path, *how)


@pytest.mark.parametrize("how", NOT_AN_INDEX.values(), ids=NOT_AN_INDEX)
@pytest.mark.parametrize("tenant", ["acme", "globex"])
def test_file_that_is_not_an_index_is_left_alone(how: list[str] | bytes, tenant: str, tmp_path: Path) -> None:
    write(tmp_path, f"{tenant}/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / f"{tenant}.sqlite"
    spoil(path, how)
    before = path.read_bytes()
    write(tmp_path, f"{tenant}/pool.md", CAUSES)
    embeddings = FakeEmbeddings()

    with pytest.raises(IndexingError) as info:
        index(tmp_path, embeddings)

    assert str(info.value) == f"{tenant}.sqlite: not an index"
    assert (embeddings.requests, path.read_bytes()) == ([], before)
    assert files(tmp_path) == [f"{tenant}.sqlite"]


def test_file_that_cannot_be_read_is_another_error(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    path = tmp_path / "index" / "acme.sqlite"
    path.mkdir(parents=True)
    embeddings = FakeEmbeddings()

    with pytest.raises(sqlite3.OperationalError) as info:
        index(tmp_path, embeddings)

    assert info.value.__notes__ == [str(path)]
    assert embeddings.requests == []


def test_database_with_interrupted_write_is_not_repaired(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    journal = path.with_name("acme.sqlite-journal")
    with closing(sqlite3.connect(path)) as db:
        # Кеш в одну страницу: начатая запись сразу попадает в файл, а прежние страницы — в журнал.
        db.execute("PRAGMA cache_size = 1")
        db.executemany("INSERT INTO meta (model) VALUES (?)", [("x" * 1000,)] * 100)
        interrupted, saved = path.read_bytes(), journal.read_bytes()
    path.write_bytes(interrupted)
    journal.write_bytes(saved)

    with pytest.raises(sqlite3.OperationalError) as info:
        index(tmp_path, FakeEmbeddings())

    assert info.value.__notes__ == [str(path)]
    assert (path.read_bytes(), journal.read_bytes()) == (interrupted, saved)


def damage(path: Path) -> None:
    """Заголовок базы цел, вторая страница испорчена: это сбой чтения, а не чужой файл."""
    content = bytearray(path.read_bytes())
    content[4096:8192] = b"\xff" * 4096
    path.write_bytes(content)


def test_damaged_index_is_not_taken_for_a_foreign_file(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    damage(path)
    before = path.read_bytes()
    embeddings = FakeEmbeddings()

    with pytest.raises(sqlite3.DatabaseError, match="malformed") as info:
        index(tmp_path, embeddings)

    assert info.value.__notes__ == [str(path)]
    assert (embeddings.requests, path.read_bytes()) == ([], before)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE meta SET tenant = CAST(X'FF' AS TEXT)", "UPDATE chunks SET content_hash = CAST(X'FF' AS TEXT)"],
    ids=["label", "chunks"],
)
def test_text_that_is_not_utf8_is_a_reading_error(statement: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    path = tmp_path / "index" / "acme.sqlite"
    change(path, statement)
    before = path.read_bytes()
    embeddings = FakeEmbeddings()

    with pytest.raises(sqlite3.DatabaseError, match="UTF-8") as info:
        index(tmp_path, embeddings)

    assert info.value.__notes__ == [str(path)]
    assert (embeddings.requests, path.read_bytes()) == ([], before)


def test_previous_text_is_not_read(tmp_path: Path) -> None:
    """Иначе ошибка чтения показала бы текст документа: SQLite вставляет в неё значение столбца."""
    write(tmp_path, "acme/pool.md")
    index(tmp_path, FakeEmbeddings())
    change(tmp_path / "index" / "acme.sqlite", "UPDATE chunks SET content = CAST(X'FF' AS TEXT)")
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert embeddings.requests == []


# Ушедшие тенанты: что удалять нельзя


def remove(root: Path, tenant: str) -> None:
    shutil.rmtree(root / "knowledge" / tenant)


def two_tenants(root: Path) -> None:
    for name in ["acme/pool.md", "globex/pool.md"]:
        write(root, name)
    index(root, FakeEmbeddings())


def test_missing_corpus_removes_nothing(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    shutil.rmtree(tmp_path / "knowledge")

    with pytest.raises(FileNotFoundError):
        index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite", "globex.sqlite"]


def test_corpus_error_removes_nothing(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "acme")
    write(tmp_path, "globex/README.md")
    (tmp_path / "index" / "acme.1.sqlite.tmp").touch()

    with pytest.raises(CorpusError):
        index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.1.sqlite.tmp", "acme.sqlite", "globex.sqlite"]


WITHOUT_LABEL = {name: how for name, how in NOT_AN_INDEX.items() if name not in ("no-chunks", "no-vector")}


@pytest.mark.parametrize("how", WITHOUT_LABEL.values(), ids=WITHOUT_LABEL)
def test_foreign_file_without_tenant_is_not_removed(how: list[str] | bytes, tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    path = tmp_path / "index" / "globex.sqlite"
    spoil(path, how)
    before = path.read_bytes()

    index(tmp_path, FakeEmbeddings())

    assert path.read_bytes() == before


def test_files_that_only_look_like_ours_are_not_removed(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    ours = tmp_path / "index" / "globex.sqlite"
    (tmp_path / "index" / "nested").mkdir()
    kept = [
        "backup.sqlite", "globex.old.sqlite", "globex.db", "globex.sqlite.bak", "nested/globex.sqlite", "nested/globex.1.sqlite.tmp",
        "backup.sqlite.tmp", "backup-2026.sqlite.tmp", "Globex.1.sqlite.tmp", "globex.x.sqlite.tmp", "globex.1.sqlite.tmp.bak",
        f"{'a' * 51}.1.sqlite.tmp",
    ]  # fmt: skip
    for name in kept:
        shutil.copy(ours, tmp_path / "index" / name)

    index(tmp_path, FakeEmbeddings())

    assert [name for name in kept if not (tmp_path / "index" / name).exists()] == []


# Ушедшие тенанты: что удаляется


@pytest.mark.parametrize("statement", ["", "UPDATE meta SET model = 'old/x'", "UPDATE meta SET format = 0", "DROP TABLE chunks"])
def test_index_of_removed_tenant_is_deleted(statement: str, tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "acme")
    change(tmp_path / "index" / "acme.sqlite", statement)
    before = (tmp_path / "index" / "globex.sqlite").read_bytes()
    embeddings = FakeEmbeddings()

    index(tmp_path, embeddings)

    assert files(tmp_path) == ["globex.sqlite"]
    assert (embeddings.requests, (tmp_path / "index" / "globex.sqlite").read_bytes()) == ([], before)


@pytest.mark.parametrize("left", [[], [".DS_Store"]], ids=["empty", "ds-store"])
def test_tenant_directory_without_documents_is_a_removed_tenant(left: list[str], tmp_path: Path) -> None:
    two_tenants(tmp_path)
    (tmp_path / "knowledge" / "globex" / "pool.md").unlink()
    for name in left:
        (tmp_path / "knowledge" / "globex" / name).touch()

    index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite"]


def test_empty_corpus_removes_every_index(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "acme")
    remove(tmp_path, "globex")
    (tmp_path / "index" / "globex.1.sqlite.tmp").touch()

    index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == []


def test_removed_tenant_is_deleted_even_if_provider_fails(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    write(tmp_path, "acme/pool.md", CAUSES)
    (tmp_path / "index" / "globex.1.sqlite.tmp").touch()

    with pytest.raises(ModelDown):
        index(tmp_path, FailingEmbeddings(ModelDown("no answer")))

    assert files(tmp_path) == ["acme.sqlite"]


def test_unreadable_index_of_removed_tenant_stops_the_run(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md")
    path = tmp_path / "index" / "globex.sqlite"
    path.mkdir(parents=True)
    embeddings = FakeEmbeddings()

    with pytest.raises(sqlite3.OperationalError) as info:
        index(tmp_path, embeddings)

    assert info.value.__notes__ == [str(path)]
    assert (embeddings.requests, path.is_dir()) == ([], True)


@pytest.mark.parametrize(("how", "message"), [("damaged", "malformed"), ("not-utf8", "UTF-8")])
def test_damaged_index_of_removed_tenant_stops_the_run(how: str, message: str, tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    path = tmp_path / "index" / "globex.sqlite"
    if how == "damaged":
        damage(path)
    else:
        change(path, "UPDATE meta SET tenant = CAST(X'FF' AS TEXT)")
    before = path.read_bytes()

    with pytest.raises(sqlite3.DatabaseError, match=message) as info:
        index(tmp_path, FakeEmbeddings())

    assert info.value.__notes__ == [str(path)]
    assert path.read_bytes() == before


def test_removed_tenant_is_deleted_before_other_files_are_read(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    spoil(tmp_path / "index" / "acme.sqlite", NOT_AN_INDEX["garbage"])

    with pytest.raises(IndexingError):
        index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite"]


def test_removal_shows_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(1)
    two_tenants(tmp_path)
    remove(tmp_path, "globex")

    index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite"]
    assert (caplog.records, "".join(capsys.readouterr())) == ([], "")


def test_leftovers_of_killed_runs_are_removed(tmp_path: Path) -> None:
    two_tenants(tmp_path)
    remove(tmp_path, "globex")
    for name in ["acme.1.sqlite.tmp", "globex.4194304.sqlite.tmp", "team-7.2.sqlite.tmp", f"{'a' * 50}.7.sqlite.tmp"]:
        (tmp_path / "index" / name).write_bytes(b"zebrasecret")

    index(tmp_path, FakeEmbeddings())

    assert files(tmp_path) == ["acme.sqlite"]
