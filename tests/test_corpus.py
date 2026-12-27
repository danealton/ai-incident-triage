import traceback
from pathlib import Path

import pytest
from fakes import ACME, GLOBEX

from triage.infrastructure.retrieval.chunking import CorpusError, chunk_document
from triage.infrastructure.retrieval.corpus import read_corpus

HEADER = "---\ntitle: Postgres\nservice: pg-pool\ntype: runbook\n---\n"
MARK = "zebrasecret"


def document(text: str) -> str:
    return f"{HEADER}# Recovery\n{text}\n\n# Causes\nTraffic peak."


def write(corpus: Path, name: str, content: str | bytes) -> None:
    path = corpus / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def corpus_error(corpus: Path) -> CorpusError:
    with pytest.raises(CorpusError) as info:
        read_corpus(corpus)
    return info.value


def test_document_becomes_chunks_with_doc_id_from_file_name(tmp_path: Path) -> None:
    text = document("Перезапустить пул.")
    write(tmp_path, "acme/pg-pool-2.md", text)

    assert read_corpus(tmp_path) == {ACME: chunk_document("pg-pool-2", text)}


def test_tenants_keep_their_own_documents_with_the_same_name(tmp_path: Path) -> None:
    write(tmp_path, "globex/pool.md", document("Globex way."))
    write(tmp_path, "acme/pool.md", document("Acme way."))

    assert read_corpus(tmp_path) == {
        ACME: chunk_document("pool", document("Acme way.")),
        GLOBEX: chunk_document("pool", document("Globex way.")),
    }


def test_tenants_and_documents_are_ordered_by_name(tmp_path: Path) -> None:
    for name in ["globex/a.md", "acme/c.md", "acme/a.md", "acme/b.md", "acme/a-b.md"]:
        write(tmp_path, name, document(f"Text of {name}."))

    chunks = read_corpus(tmp_path)

    assert list(chunks) == [ACME, GLOBEX]
    # Порядок имён файлов, а не `doc_id`: `-` раньше точки.
    assert chunks[ACME] == [
        chunk for doc_id in ["a-b", "a", "b", "c"] for chunk in chunk_document(doc_id, document(f"Text of acme/{doc_id}.md."))
    ]


def test_long_document_with_long_name_is_read_whole(tmp_path: Path) -> None:
    doc_id, text = "a" * 60, document("Restart the pool. " * 5000)
    write(tmp_path, f"acme/{doc_id}.md", text)

    assert read_corpus(tmp_path) == {ACME: chunk_document(doc_id, text)}


# Предел модели эмбеддингов — 2048 токенов, лишнее Ollama отрезает молча; предел чанка — 2000 символов вместе с шапкой.
# Текст части — не длиннее 1500: длинным чанк делают название документа и заголовки. 1535 — всё, кроме них.
FULL_PART = "б" * 1500
LONG_NAME = "é" * 600


def with_long_title(length: int) -> str:
    return f"---\ntitle: {'é' * (length - 1535)}\nservice: db\ntype: runbook\n---\n# A\n{FULL_PART}\n"


def with_long_heading(length: int) -> str:
    return f"---\ntitle: T\nservice: db\ntype: runbook\n---\n# {'é' * (length - 1535)}\n{FULL_PART}\n"


@pytest.mark.parametrize("text", [with_long_title(2000), with_long_heading(2000)], ids=["title", "heading"])
def test_chunk_of_2000_characters_with_header_is_read(text: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", text)

    chunks = read_corpus(tmp_path)[ACME]

    # Символы, а не байты: буквы здесь двухбайтные.
    assert ([len(chunk.content) for chunk in chunks], chunks) == ([2000], chunk_document("pool", text))


def test_long_heading_with_short_text_is_read(tmp_path: Path) -> None:
    text = f"{HEADER}# {'é' * 1900}\nShort.\n"
    write(tmp_path, "acme/pool.md", text)

    assert read_corpus(tmp_path) == {ACME: chunk_document("pool", text)}


@pytest.mark.parametrize(
    "text",
    [
        with_long_title(2001),
        with_long_heading(2001),
        f"---\ntitle: {LONG_NAME}\nservice: db\ntype: runbook\n---\n{FULL_PART}\n",
        f"{HEADER}# A\nShort.\n# {LONG_NAME}\n{FULL_PART}\n# B\nShort.\n",
        f"{HEADER}# A\nShort.\n# B\nShort.\n# {LONG_NAME}\n{FULL_PART}\n",
        f"{HEADER}# {LONG_NAME}\nShort.\n\n{FULL_PART}\n# B\nShort.\n",
    ],
    ids=["title", "heading", "intro", "middle", "last", "second-part"],
)
def test_rejects_chunk_longer_than_2000_characters(text: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", document("Text."))
    write(tmp_path, "globex/a.md", document("Text."))
    write(tmp_path, "globex/pool.md", text)
    # Ошибка — первая по имени: до следующего документа чтение не доходит.
    write(tmp_path, "globex/z.md", "no header")

    assert str(corpus_error(tmp_path)) == "globex/pool.md: chunk longer than 2000 characters"


def test_dot_names_are_skipped(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", document("Text."))
    for name in [".DS_Store", ".git/config", "acme/.DS_Store", "acme/.md", "acme/.draft.md", "acme/.obsidian/x.md"]:
        write(tmp_path, name, "not a document")

    assert read_corpus(tmp_path) == {ACME: chunk_document("pool", document("Text."))}


def test_corpus_inside_dot_directory_is_read(tmp_path: Path) -> None:
    corpus = tmp_path / ".data" / "knowledge"
    write(corpus, "acme/pool.md", document("Text."))

    assert read_corpus(corpus) == {ACME: chunk_document("pool", document("Text."))}


def test_directory_without_documents_is_not_a_tenant(tmp_path: Path) -> None:
    write(tmp_path, "acme/pool.md", document("Text."))
    write(tmp_path, "globex/.DS_Store", "")
    (tmp_path / "initech").mkdir()

    assert list(read_corpus(tmp_path)) == [ACME]


def test_empty_corpus_has_no_tenants(tmp_path: Path) -> None:
    assert read_corpus(tmp_path) == {}


def test_tenant_name_of_50_characters_is_accepted(tmp_path: Path) -> None:
    write(tmp_path, f"{'a' * 47}-09/pool.md", document("Text."))

    assert list(read_corpus(tmp_path)) == ["a" * 47 + "-09"]


@pytest.mark.parametrize("name", ["Acme", "a" * 51, "acme\n", "a_b", "a.b", "a b", "акме", "README.md"])
def test_rejects_malformed_tenant_name(name: str, tmp_path: Path) -> None:
    write(tmp_path, "0-first/pool.md", document("Text."))
    write(tmp_path, f"{name}/pool.md", document("Text."))

    assert str(corpus_error(tmp_path)) == f"{name}: invalid tenant name"


def test_rejects_file_with_malformed_name_next_to_tenants(tmp_path: Path) -> None:
    write(tmp_path, "README.md", document("Text."))

    assert str(corpus_error(tmp_path)) == "README.md: invalid tenant name"


@pytest.mark.parametrize(
    "name",
    ["README.md", "pg_pool.md", "a b.md", "a#b.md", "a.b.md", "a.md\n", "пул.md", "pool.txt", "pool.MD", "pool", "poolxmd", "pool.md.bak", "pool.md~", "_draft.md"],
)
def test_rejects_malformed_document_name(name: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/0-first.md", document("Text."))
    write(tmp_path, f"acme/{name}", document("Text."))

    assert str(corpus_error(tmp_path)) == f"acme/{name}: invalid document name"


def test_rejects_nested_directory(tmp_path: Path) -> None:
    write(tmp_path, "acme/sub/pool.md", document("Text."))

    assert str(corpus_error(tmp_path)) == "acme/sub: invalid document name"


@pytest.mark.parametrize(
    ("name", "message"),
    [("Acme", "Acme: invalid tenant name"), ("acme/sub", "acme/sub: invalid document name")],
)
def test_rejects_malformed_name_of_empty_directory(name: str, message: str, tmp_path: Path) -> None:
    (tmp_path / name).mkdir(parents=True)

    assert str(corpus_error(tmp_path)) == message


def test_reports_the_first_error_by_name(tmp_path: Path) -> None:
    for name in ["globex/b.md", "acme/z.md", "acme/b.md", "zeta/README.md"]:
        write(tmp_path, name, "no header")

    assert str(corpus_error(tmp_path)) == "acme/b.md: missing header"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (document("Text.").encode() + b"\xff", "not UTF-8"),
        (document("Text.").encode("utf-16"), "not UTF-8"),
        (b"\xef\xbb\xbf" + document("Text.").encode(), "missing header"),
        (b"", "missing header"),
        (b"---\ntitle: Postgres\ntype: runbook\n---\n# A\nText.", "missing service"),
        (HEADER.encode(), "no text"),
        (f"{HEADER}# Recovery\n\n## Causes\n".encode(), "no text"),
    ],
    ids=["byte", "utf-16", "bom", "empty", "no-service", "header-only", "headings-only"],
)
@pytest.mark.parametrize("path", ["acme/pool.md", "globex/gateway.md"])
def test_rejects_document_naming_tenant_and_file(content: bytes, reason: str, path: str, tmp_path: Path) -> None:
    for name in ["acme/a.md", "acme/z.md", "globex/a.md", "globex/z.md"]:
        write(tmp_path, name, document("Text."))
    write(tmp_path, path, content)

    assert str(corpus_error(tmp_path)) == f"{path}: {reason}"


def test_missing_corpus_is_an_error(tmp_path: Path) -> None:
    corpus = tmp_path / "knowledge"

    with pytest.raises(FileNotFoundError) as info:
        read_corpus(corpus)

    assert Path(info.value.filename) == corpus


def test_file_in_place_of_tenant_directory_is_an_error(tmp_path: Path) -> None:
    write(tmp_path, "acme", document("Text."))

    with pytest.raises(NotADirectoryError) as info:
        read_corpus(tmp_path)

    assert Path(info.value.filename) == tmp_path / "acme"


def test_directory_in_place_of_document_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "acme" / "pool.md"
    path.mkdir(parents=True)

    with pytest.raises(IsADirectoryError) as info:
        read_corpus(tmp_path)

    assert Path(info.value.filename) == path


def test_file_in_place_of_corpus_is_an_error(tmp_path: Path) -> None:
    write(tmp_path, "knowledge", document("Text."))

    with pytest.raises(NotADirectoryError) as info:
        read_corpus(tmp_path / "knowledge")

    assert Path(info.value.filename) == tmp_path / "knowledge"


def test_link_to_tenant_directory_is_followed(tmp_path: Path) -> None:
    write(tmp_path, "elsewhere/pool.md", document("Text."))
    corpus = tmp_path / "knowledge"
    corpus.mkdir()
    (corpus / "acme").symlink_to(tmp_path / "elsewhere", target_is_directory=True)

    assert read_corpus(corpus) == {ACME: chunk_document("pool", document("Text."))}


@pytest.mark.parametrize("name", ["globex", "acme/pool.md"], ids=["tenant", "document"])
def test_broken_link_is_an_error(name: str, tmp_path: Path) -> None:
    write(tmp_path, "acme/a.md", document("Text."))
    path = tmp_path / name
    path.symlink_to(tmp_path / "nowhere.md")

    with pytest.raises(FileNotFoundError) as info:
        read_corpus(tmp_path)

    assert Path(info.value.filename) == path


@pytest.mark.parametrize("name", [".", "globex", "globex/pool.md"], ids=["corpus", "tenant", "document"])
def test_unreadable_path_is_an_error(name: str, tmp_path: Path) -> None:
    for document_name in ["acme/pool.md", "globex/a.md", "globex/pool.md"]:
        write(tmp_path, document_name, document("Text."))
    path = tmp_path / name
    mode = path.stat().st_mode
    path.chmod(0)

    try:
        with pytest.raises(PermissionError) as info:
            read_corpus(tmp_path)
    finally:
        path.chmod(mode)

    assert Path(info.value.filename) == path


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    "content",
    [
        f"{HEADER}# A\n{MARK}".encode() + b"\xff",
        f"---\ntitle: {MARK}\nservice: *\ntype: runbook\n---\n# A\n{MARK}".encode(),
        f"---\ntitle: {MARK}\nservice: db\ntype: runbook\n---\n# {MARK}".encode(),
        f"---\ntitle: {MARK}\nservice: db\ntype: runbook\n---\n# {MARK * 200}\n{MARK}".encode(),
    ],
    ids=["not-utf-8", "chunker", "no-text", "long-chunk"],
)
def test_error_does_not_carry_document_text(
    content: bytes, tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1)
    write(tmp_path, "acme/pool.md", content)

    error = corpus_error(tmp_path)

    assert (error.__cause__, error.__context__, vars(error)) == (None, None, {})
    shown = "".join(traceback.format_exception(error)) + repr(error.args) + "".join(capsys.readouterr())
    assert MARK not in shown + str([vars(record) for record in caplog.records])


def test_reading_shows_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(1)
    write(tmp_path, "acme/pool.md", document(MARK))

    assert read_corpus(tmp_path) == {ACME: chunk_document("pool", document(MARK))}
    assert (caplog.records, "".join(capsys.readouterr())) == ([], "")
