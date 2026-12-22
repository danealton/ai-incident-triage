import hashlib
import os
import resource
import sqlite3
import traceback
from array import array
from contextlib import closing
from pathlib import Path

import pytest
from fakes import FakeEmbeddings

from triage.infrastructure.retrieval.chunking import CorpusError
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
