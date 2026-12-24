import json
import shutil
import sqlite3
import traceback
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import httpx2
import pydantic
import pytest
from pydantic_settings import SettingsError

from build_index.build import main

KEY_HASH = "a" * 64
API_KEYS = json.dumps([{"tenant": "acme", "hash": KEY_HASH}])
INSIDE = "make index: TRIAGE_KNOWLEDGE_DIR is inside the corpus\n"


class Provider:
    """Эмбеддинги: вектор на каждый текст или ответ `reply`."""

    def __init__(self, reply: Callable[[], httpx2.Response] | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self._reply = reply

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self._reply:
            return self._reply()
        texts = json.loads(request.content)["input"]
        return httpx2.Response(200, json={"data": [{"index": i, "embedding": [1.0, i]} for i in range(len(texts))]})


def write(name: str, text: str = "Raise the pool, text-marker.") -> None:
    path = Path("knowledge") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntitle: Pool\nservice: db\ntype: runbook\n---\n{text}\n")


def snapshot(root: Path) -> dict[str, bytes | None]:
    """Всё, что есть на диске: файлы с содержимым и каталоги."""
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


@pytest.fixture(autouse=True)
def configured(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_API_KEYS", API_KEYS)
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", "knowledge-index")
    write("acme/pool.md")
    write("globex/pool.md")


def build() -> None:
    """Верный прежний индекс."""
    main(Provider().client())
    assert Path("knowledge-index/acme.sqlite").is_file()


def tenants_and_texts(path: Path) -> tuple[list[tuple[str]], int]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT tenant FROM meta").fetchall(), len(db.execute("SELECT * FROM chunks").fetchall())


def test_builds_index_of_each_tenant(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    provider = Provider()

    code = main(provider.client())

    built = {path.name: tenants_and_texts(path) for path in root.glob("knowledge-index/*")}
    assert (code, built) == (0, {"acme.sqlite": ([("acme",)], 1), "globex.sqlite": ([("globex",)], 1)})
    assert tuple(capsys.readouterr()) == ("Индексы — в knowledge-index\n", "")


WITH_SERVICES = json.dumps([{"tenant": "acme", "hash": KEY_HASH, "services": ["*"]}])


def test_builds_first_index_for_key_with_services(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сервис без индекса с таким ключом не стартует: команда обязана работать раньше него."""
    monkeypatch.setenv("TRIAGE_API_KEYS", WITH_SERVICES)

    assert main(Provider().client()) == 0
    assert (root / "knowledge-index" / "acme.sqlite").is_file()


def test_rebuilds_outdated_index_for_key_with_services(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_API_KEYS", WITH_SERVICES)
    build()
    path = root / "knowledge-index" / "acme.sqlite"
    built = path.read_bytes()
    with closing(sqlite3.connect(path)) as db:
        db.executescript("UPDATE meta SET model = 'old'")

    assert main(Provider().client()) == 0
    assert path.read_bytes() == built


def test_key_with_services_does_not_change_the_refusal_without_directory(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TRIAGE_API_KEYS", WITH_SERVICES)
    monkeypatch.delenv("TRIAGE_KNOWLEDGE_DIR")

    code = main(Provider().client())

    assert (code, *capsys.readouterr()) == (1, "", "make index: TRIAGE_KNOWLEDGE_DIR is not set\n")


def test_reads_env_file_like_service(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TRIAGE_KNOWLEDGE_DIR")
    (root / ".env").write_text("TRIAGE_KNOWLEDGE_DIR=from-dotenv\n")

    code = main(Provider().client())

    assert (code, *capsys.readouterr()) == (0, "Индексы — в from-dotenv\n", "")
    assert (root / "from-dotenv" / "acme.sqlite").is_file()


def test_takes_provider_url_and_timeout_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_EMBEDDING_BASE_URL", "http://embeddings:8080/v1")
    monkeypatch.setenv("TRIAGE_LLM_TIMEOUT_SECONDS", "7.5")
    provider = Provider()

    main(provider.client())

    assert {(str(request.url), request.extensions["timeout"]["read"]) for request in provider.requests} == {
        ("http://embeddings:8080/v1/embeddings", 7.5)
    }


def test_second_run_does_not_call_provider() -> None:
    provider = Provider()

    codes = [main(provider.client()), main(provider.client())]

    assert (codes, len(provider.requests)) == ([0, 0], 2)


def test_empty_corpus_has_no_indexes(root: Path) -> None:
    for name in ("acme", "globex"):
        (root / "knowledge" / name / "pool.md").unlink()
    provider = Provider()

    code = main(provider.client())

    built = {name: data for name, data in snapshot(root).items() if name.startswith("knowledge-index")}
    assert (code, provider.requests, built) == (0, [], {"knowledge-index": None})


def test_refuses_without_index_directory(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TRIAGE_KNOWLEDGE_DIR")
    provider, before = Provider(), snapshot(root)

    code = main(provider.client())

    assert (code, *capsys.readouterr()) == (1, "", "make index: TRIAGE_KNOWLEDGE_DIR is not set\n")
    assert (provider.requests, snapshot(root)) == ([], before)


@pytest.mark.parametrize(
    "directory",
    [
        "knowledge",
        "./knowledge/",
        "knowledge/index",
        "knowledge/a/b/c/d",
        "knowledge/acme",
        "other/../knowledge/index",
        "link",
        "link/index",
        "{root}/knowledge/index",
    ],
)
def test_refuses_index_directory_inside_corpus(
    directory: str, root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "link").symlink_to(root / "knowledge")
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", directory.format(root=root))
    provider, before = Provider(), snapshot(root)

    code = main(provider.client())

    assert (code, *capsys.readouterr()) == (1, "", INSIDE)
    assert (provider.requests, snapshot(root)) == ([], before)


def test_refuses_index_directory_inside_linked_corpus(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "knowledge").rename(root / "docs")
    (root / "knowledge").symlink_to(root / "docs")
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", "docs/index")

    assert (main(Provider().client()), capsys.readouterr().err) == (1, INSIDE)


def test_refuses_corpus_directory_in_other_case(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Linux различает регистр: там `Knowledge` — другой каталог, и индексы в нём корпусу не мешают.
    same = (root / "KNOWLEDGE").exists()
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", "Knowledge/index")

    code = main(Provider().client())

    assert (code, capsys.readouterr().err) == ((1, INSIDE) if same else (0, ""))


@pytest.mark.parametrize(
    "directory", ["knowledge-index", "data/knowledge", "data/new/index", "knowledge/../index", "{root}/index"]
)
def test_accepts_index_directory_next_to_corpus(directory: str, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = directory.format(root=root)
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", directory)

    code = main(Provider().client())

    assert (code, (root / directory / "acme.sqlite").is_file()) == (0, True)


def answer(status: int, body: object) -> Callable[[], httpx2.Response]:
    return lambda: httpx2.Response(status, json=body)


def broken_corpus() -> None:
    (Path("knowledge") / "acme" / "pool.md").write_text("text-marker")


def new_text() -> None:
    write("acme/pool.md", "Changed text-marker.")


@pytest.mark.parametrize(
    ("change", "reply", "message"),
    [
        (broken_corpus, None, "acme/pool.md: missing header"),
        (new_text, answer(200, {"data": [{"index": 0, "embedding": [0]}]}), "acme: vector without direction"),
        (new_text, answer(404, {"error": "body-marker"}), "nomic-embed-text: NotFoundError (HTTP 404)"),
        (new_text, answer(200, {"error": "body-marker"}), "nomic-embed-text: foreign embeddings response"),
    ],
    ids=["corpus", "indexing", "unavailable", "contract"],
)
def test_failure_is_one_line_and_keeps_indexes(
    change: Callable[[], None],
    reply: Callable[[], httpx2.Response] | None,
    message: str,
    root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    build()
    change()
    before = snapshot(root)
    capsys.readouterr()

    code = main(Provider(reply).client())

    assert (code, *capsys.readouterr()) == (1, "", f"make index: {message}\n")
    assert snapshot(root) == before


def test_foreign_sdk_settings_are_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    build()
    new_text()
    monkeypatch.setenv("OPENAI_ORG_ID", "org-marker")
    provider, before = Provider(), snapshot(root)
    capsys.readouterr()

    code = main(provider.client())

    message = "make index: unset OPENAI_ORG_ID: the LLM adapter takes settings only from TRIAGE_* variables\n"
    assert (code, *capsys.readouterr()) == (1, "", message)
    assert (provider.requests, snapshot(root)) == ([], before)


def no_corpus() -> None:
    Path("knowledge").rename("elsewhere")


def file_instead_of_directory() -> None:
    shutil.rmtree("knowledge-index")
    Path("knowledge-index").write_text("file")


def damaged_vector() -> None:
    with closing(sqlite3.connect("knowledge-index/acme.sqlite")) as db:
        db.execute("UPDATE chunks SET vector = x'010203'")
        db.commit()


def damaged_file() -> None:
    path = Path("knowledge-index/acme.sqlite")
    # Заголовок базы цел, страницы — нет.
    path.write_bytes(path.read_bytes()[:100] + b"\xff" * 8000)


# Окружение или баг: причину показывает traceback, а не одна строка.
@pytest.mark.parametrize(
    ("change", "error", "path"),
    [
        (no_corpus, FileNotFoundError, "knowledge"),
        (file_instead_of_directory, FileExistsError, "knowledge-index"),
        (damaged_vector, ValueError, ""),
        (damaged_file, sqlite3.DatabaseError, "knowledge-index/acme.sqlite"),
    ],
    ids=["no-corpus", "file-instead-of-directory", "damaged-vector", "damaged-file"],
)
def test_unexpected_error_is_raised(
    change: Callable[[], None], error: type[Exception], path: str, root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build()
    change()
    before = snapshot(root)
    capsys.readouterr()

    with pytest.raises(error) as caught:
        main(Provider().client())

    # Последние строки — само исключение и его заметки: файл назван.
    assert path in "".join(traceback.format_exception_only(caught.value))
    assert (tuple(capsys.readouterr()), snapshot(root)) == (("", ""), before)


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("TRIAGE_API_KEYS", None, pydantic.ValidationError),
        ("TRIAGE_KNOWLEDGE_DIR", "", pydantic.ValidationError),
        ("TRIAGE_API_KEYS", '[{"tenant": "key-marker"', SettingsError),
    ],
    ids=["no-client-keys", "empty-directory", "broken-json"],
)
def test_wrong_settings_are_raised_without_values(
    name: str,
    value: str | None,
    error: type[Exception],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    before = snapshot(root)

    with pytest.raises(error) as caught:
        main(Provider().client())

    assert "key-marker" not in "".join(traceback.format_exception(caught.value))
    assert (tuple(capsys.readouterr()), snapshot(root)) == (("", ""), before)


def test_output_has_no_document_text_or_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(1)
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", "sk-marker")

    main(Provider().client())
    write("acme/pool.md", "New text-marker.")
    main(Provider(answer(500, {"error": "body-marker"})).client())

    out, err = capsys.readouterr()
    # Обе строки есть, и ни в одной нет лишнего.
    assert (out.count("\n"), err.count("\n"), "-marker" in out + err, KEY_HASH in out + err) == (1, 1, False, False)
    # Без настройки логов `WARNING` и выше Python печатает в stderr.
    assert ("-marker" in caplog.text, KEY_HASH in caplog.text) == (False, False)
