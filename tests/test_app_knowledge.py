"""Старт сервиса и база знаний: индексы нужны ключам с `services`, и только им; провайдер при старте не спрошен."""

import hashlib
import json
import os
import sqlite3
import traceback
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import httpx2
import pytest
from apps import ExplicitSettings
from fakes import FakeEmbeddings
from fastapi.testclient import TestClient
from leaks import leaked_parts

from triage.domain.errors import KnowledgeUnavailableError
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.embeddings import NomicEmbeddings
from triage.infrastructure.llm.errors import LLMConfigError
from triage.infrastructure.retrieval.index import index_corpus
from triage.main import app_from_env, create_app

INCIDENT = {"title": "Login fails", "description": "401"}


class Provider:
    """Отвечает верным вектором; `requests` — и то, что ушло бы в сеть мимо переданного клиента."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.client = httpx2.Client(transport=httpx2.MockTransport(self.respond))

    def respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        texts = json.loads(request.content)["input"]
        return httpx2.Response(200, json={"data": [{"index": i, "embedding": [1.0, 0.0, 0.0]} for i in range(len(texts))]})


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    fake = Provider()
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", lambda _transport, request: fake.respond(request))
    return fake


def build_index() -> None:
    index_corpus(Path("knowledge"), Path("index"), FakeEmbeddings(model=NomicEmbeddings(ExplicitSettings()).model))


@pytest.fixture(autouse=True)
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Рабочий каталог с годными индексами acme и globex; из `TRIAGE_*` — только каталог индексов."""
    monkeypatch.chdir(tmp_path)
    for name in [name for name in os.environ if name.startswith("TRIAGE_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", "index")
    for tenant in ("acme", "globex"):
        document = tmp_path / "knowledge" / tenant / "pool.md"
        document.parent.mkdir(parents=True)
        document.write_text("---\ntitle: Pool\nservice: db\ntype: runbook\n---\nRaise the pool.\n")
    build_index()


def entry(tenant: str, services: list[str] | None = None, key: str = "") -> dict[str, object]:
    """Запись `TRIAGE_API_KEYS`; без `services` — нет и поля."""
    fields: dict[str, object] = {"tenant": tenant, "hash": hashlib.sha256((key or tenant).encode()).hexdigest()}
    return fields if services is None else fields | {"services": services}


def settings_with(monkeypatch: pytest.MonkeyPatch, *entries: dict[str, object]) -> Settings:
    monkeypatch.setenv("TRIAGE_API_KEYS", json.dumps(entries))
    return Settings()


@contextmanager
def started(monkeypatch: pytest.MonkeyPatch, provider: Provider, *entries: dict[str, object]) -> Iterator[TestClient]:
    """Сервис после старта вместе с lifespan. Провайдер не спрошен, клиент для него открыт, диск прежний."""
    settings = settings_with(monkeypatch, *entries)
    before = files()
    with TestClient(create_app(settings, llm_http_client=provider.client)) as client:
        assert (provider.requests, provider.client.is_closed, files()) == ([], False, before)
        yield client


def files() -> dict[str, bytes | None]:
    return {str(path): path.read_bytes() if path.is_file() else None for path in Path().rglob("*")}


def change(statement: str) -> None:
    with closing(sqlite3.connect("index/acme.sqlite")) as db:
        db.executescript(statement)


def accepts_incidents(client: TestClient, key: str = "acme") -> bool:
    """Ключ в этих тестах — имя тенанта: инцидент достаётся ему."""
    response = client.post("/incidents", json=INCIDENT, headers={"Authorization": f"Bearer {key}"})
    return (response.status_code, response.json().get("tenant")) == (201, key)


@pytest.mark.parametrize(
    "services", [["*"], ["db"], ["db", "absent"], ["absent"]], ids=["all", "one", "one-not-in-index", "not-in-index"]
)
def test_starts_with_services_and_index(services: list[str], provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сервиса может не быть в индексе: корпус меняют, не трогая ключей."""
    with started(monkeypatch, provider, entry("acme", services), entry("globex", services)) as client:
        assert accepts_incidents(client)


def test_starts_with_services_and_model_triage(provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_TRIAGER", "llm")

    with started(monkeypatch, provider, entry("acme", ["*"])):
        pass  # проверки — в `started`: инцидент ушёл бы провайдеру


def test_dimension_of_index_does_not_stop_the_start(provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    """Узнать размерность модели можно только у провайдера, а он при старте не нужен."""
    change("UPDATE meta SET dimension = 5")

    with started(monkeypatch, provider, entry("acme", ["*"])) as client:
        assert accepts_incidents(client)


def no_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_KNOWLEDGE_DIR")


def missing_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", "missing")


def foreign_label(_monkeypatch: pytest.MonkeyPatch) -> None:
    change("UPDATE meta SET model = 'other'")


def garbage(_monkeypatch: pytest.MonkeyPatch) -> None:
    Path("index/acme.sqlite").write_bytes(b"not a database" * 50)


def foreign_sdk_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_ORG_ID", "org-foreign")


@pytest.mark.parametrize("spoil", [no_setting, missing_directory, foreign_label, garbage, foreign_sdk_variable])
def test_without_services_nothing_of_knowledge_base_is_needed(
    spoil: Callable[[pytest.MonkeyPatch], None], provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    spoil(monkeypatch)

    with started(monkeypatch, provider, entry("acme"), entry("initech")) as client:
        assert (accepts_incidents(client), accepts_incidents(client, "initech")) == (True, True)


@pytest.mark.parametrize("services_first", [True, False], ids=["services-first", "services-last"])
def test_index_is_needed_only_by_tenants_with_services(
    services_first: bool, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """У initech индекса нет, у globex он негоден, `old` — без ключа."""
    for name in ("globex", "old"):
        Path(f"index/{name}.sqlite").write_bytes(b"not a database" * 50)
    entries = [entry("acme", ["*"]), entry("initech"), entry("globex")]

    with started(monkeypatch, provider, *(entries if services_first else reversed(entries))) as client:
        assert [accepts_incidents(client, key) for key in ("acme", "initech", "globex")] == [True, True, True]


@pytest.mark.parametrize(
    "entries",
    [
        [entry("acme", ["*"])],
        [entry("acme", ["absent"])],
        [entry("acme"), entry("globex", ["db"])],
        [entry("acme", ["db"]), entry("globex")],
        [entry("acme", ["db"]), entry("globex", ["*"])],
    ],
    ids=["all", "list", "second-key", "first-key", "both-keys"],
)
@pytest.mark.parametrize(
    "variable",
    [("TRIAGE_TRIAGER", "heuristic"), ("TRIAGE_TRIAGER", "llm"), ("OPENAI_ORG_ID", "org-foreign")],
    ids=["heuristics", "model", "foreign-sdk-variable"],
)
def test_refuses_to_start_with_services_and_without_directory(
    variable: tuple[str, str],
    entries: list[dict[str, object]],
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Каталог — первым: при обеих ошибках видна та, без которой базы знаний нет вовсе."""
    monkeypatch.delenv("TRIAGE_KNOWLEDGE_DIR")
    monkeypatch.setenv(*variable)
    settings = settings_with(monkeypatch, *entries)
    before = files()
    caplog.set_level(0)

    with pytest.raises(KnowledgeUnavailableError) as caught:
        create_app(settings, llm_http_client=provider.client)

    text = "TRIAGE_KNOWLEDGE_DIR is not set, but an API key has services"
    assert (caught.value.args, vars(caught.value)) == ((text,), {})
    assert (provider.requests, files()) == ([], before)
    # Настройки, а с ними хеши ключей, никуда не напечатаны.
    assert (caplog.records, *capfd.readouterr()) == ([], "", "")


def refusal(monkeypatch: pytest.MonkeyPatch, provider: Provider, *entries: dict[str, object]) -> KnowledgeUnavailableError:
    settings = settings_with(monkeypatch, *entries)
    with pytest.raises(KnowledgeUnavailableError) as caught:
        create_app(settings, llm_http_client=provider.client)
    return caught.value


def missing_index(directory: str, tenant: str) -> tuple[tuple[str], dict[str, object]]:
    """Текст и атрибуты отказа: имя файла — в тексте, где его искать — в примечании."""
    return (f"{tenant}.sqlite: index is not available",), {"__notes__": [f"{directory}/{tenant}.sqlite"]}


@pytest.mark.parametrize("triager", ["heuristic", "llm"])
@pytest.mark.parametrize("services", [["*"], ["db"]], ids=["all", "list"])
@pytest.mark.parametrize("directory", ["missing", "empty", "file"])
def test_refuses_to_start_without_index(
    directory: str, services: list[str], triager: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Старт ничего не создаёт: пустой файл вместо индекса скрыл бы, что его нет."""
    Path("empty").mkdir()
    Path("file").write_text("")
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", directory)
    monkeypatch.setenv("TRIAGE_TRIAGER", triager)
    before = files()

    error = refusal(monkeypatch, provider, entry("acme", services))

    assert (error.args, vars(error)) == missing_index(directory, "acme")
    assert isinstance(error.__cause__, sqlite3.Error)
    assert (provider.requests, provider.client.is_closed, files()) == ([], False, before)


def test_refuses_to_start_without_access_to_index(provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    before = files()
    path = Path("index/acme.sqlite")
    path.chmod(0)
    try:
        error = refusal(monkeypatch, provider, entry("acme", ["*"]))
    finally:
        path.chmod(0o600)

    assert (error.args, vars(error)) == missing_index("index", "acme")
    assert isinstance(error.__cause__, sqlite3.Error)
    assert (provider.requests, files()) == ([], before)


@pytest.mark.parametrize(
    ("missing", "entries", "tenant"),
    [
        (["globex"], [entry("acme", ["*"]), entry("globex", ["db"])], "globex"),
        (["acme"], [entry("acme", ["*"]), entry("globex", ["db"])], "acme"),
        (["acme", "globex"], [entry("acme", ["*"]), entry("globex", ["db"])], "acme"),
        (["acme", "globex"], [entry("globex", ["db"]), entry("acme", ["*"])], "globex"),
        (["acme", "globex"], [entry("acme"), entry("globex", ["db"])], "globex"),
        ([], [entry("acme", ["*"]), entry("initech", ["*"]), entry("globex", ["*"])], "initech"),
        (["acme"], [entry("acme"), entry("globex", ["*"]), entry("acme", ["db"], key="second")], "acme"),
        (["acme"], [entry("acme", ["*"]), entry("acme", key="second")], "acme"),
        (["acme", "globex"], [entry("acme"), entry("globex", ["db"]), entry("acme", ["db"], key="second")], "globex"),
    ],
    ids=[
        "second",
        "first",
        "both",
        "both-reversed",
        "first-without-services",
        "middle",
        "second-key-of-tenant",
        "first-key-of-tenant",
        "order-of-keys-with-services",
    ],
)
def test_every_tenant_with_services_needs_its_index(
    missing: list[str], entries: list[dict[str, object]], tenant: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ошибка — о первом по порядку ключей с `services`: при повторных запусках она одна и та же."""
    for name in missing:
        Path(f"index/{name}.sqlite").unlink()

    error = refusal(monkeypatch, provider, *entries)

    assert (error.args, vars(error)) == missing_index("index", tenant)


def foreign_index(tenant: str) -> tuple[tuple[str], dict[str, object]]:
    return (f"{tenant}.sqlite: index does not match",), {"__notes__": [f"index/{tenant}.sqlite"]}


@pytest.mark.parametrize("triager", ["heuristic", "llm"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE meta SET tenant = 'globex'",
        "UPDATE meta SET model = 'nomic-embed-text'",
        "UPDATE meta SET format = format + 1",
        "UPDATE meta SET format = format - 1",
        "DELETE FROM meta",
        "INSERT INTO meta SELECT 'globex', model, dimension, format FROM meta",
    ],
    ids=["tenant", "model", "newer-format", "older-format", "no-label", "two-labels"],
)
def test_refuses_to_start_with_foreign_index(
    statement: str, triager: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRIAGE_TRIAGER", triager)
    change(statement)
    before = files()

    error = refusal(monkeypatch, provider, entry("globex", ["*"]), entry("acme", ["db"]))

    assert (error.args, vars(error)) == foreign_index("acme")
    assert (provider.requests, provider.client.is_closed, files()) == ([], False, before)


@pytest.mark.parametrize("statement", ["UPDATE meta SET model = 'old'", "UPDATE meta SET format = 0"], ids=["model", "format"])
def test_starts_after_outdated_index_is_rebuilt(statement: str, provider: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    """Отказ не запоминается и файл не портит: `make index` чинит его."""
    change(statement)
    refusal(monkeypatch, provider, entry("acme", ["db"]))

    build_index()

    with started(monkeypatch, provider, entry("acme", ["db"])) as client:
        assert accepts_incidents(client)


def test_first_unusable_index_is_reported_whatever_is_wrong_with_it(
    provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Чужая метка у одного и пропавший файл у другого: решает только порядок ключей."""
    change("UPDATE meta SET tenant = 'globex'")
    Path("index/globex.sqlite").unlink()
    acme, globex = entry("acme", ["*"]), entry("globex", ["*"])

    foreign, missing = refusal(monkeypatch, provider, acme, globex), refusal(monkeypatch, provider, globex, acme)

    assert (foreign.args, vars(foreign)) == foreign_index("acme")
    assert (missing.args, vars(missing)) == missing_index("index", "globex")


def empty(path: Path) -> None:
    path.write_bytes(b"")


def not_a_database(path: Path) -> None:
    path.write_bytes(b"not a database" * 50)


def directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


def without_meta(_path: Path) -> None:
    change("DROP TABLE meta")


@pytest.mark.parametrize(
    ("spoil", "code"),
    [
        (empty, "SQLITE_ERROR"),
        (not_a_database, "SQLITE_NOTADB"),
        (directory, "SQLITE_IOERR"),
        (without_meta, "SQLITE_ERROR"),
    ],
)
@pytest.mark.parametrize(
    ("triager", "entries"),
    [
        ("heuristic", [entry("globex", ["*"]), entry("acme", ["db"])]),
        ("llm", [entry("acme", ["*"]), entry("initech", ["*"])]),
    ],
    ids=["after-good-index", "before-missing-index"],
)
def test_broken_index_stops_the_start_with_error_of_sqlite(
    triager: str,
    entries: list[dict[str, object]],
    spoil: Callable[[Path], None],
    code: str,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Не «индекса нет»: файл есть, и причину назовёт SQLite, а путь — примечание."""
    monkeypatch.setenv("TRIAGE_TRIAGER", triager)
    spoil(Path("index/acme.sqlite"))
    settings = settings_with(monkeypatch, *entries)
    before = files()

    with pytest.raises(sqlite3.Error) as caught:
        create_app(settings, llm_http_client=provider.client)

    assert getattr(caught.value, "__notes__", []) == ["index/acme.sqlite"]
    assert caught.value.sqlite_errorname.startswith(code)
    assert (provider.requests, provider.client.is_closed, files()) == ([], False, before)


@pytest.mark.parametrize("triager", ["heuristic", "llm"])
@pytest.mark.parametrize("services", [["*"], ["db"]], ids=["all", "list"])
@pytest.mark.parametrize("name", ["OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"])
def test_foreign_sdk_variable_stops_the_start_with_services(
    name: str, services: list[str], triager: str, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """И без триажа моделью: вопросы к базе знаний кодирует тот же SDK."""
    monkeypatch.setenv("TRIAGE_TRIAGER", triager)
    monkeypatch.setenv(name, "X-Foreign: value")
    settings = settings_with(monkeypatch, entry("acme"), entry("globex", services))

    with pytest.raises(LLMConfigError, match=name):
        create_app(settings, llm_http_client=provider.client)

    assert (provider.requests, provider.client.is_closed) == ([], False)


def from_environment(variables: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)


def from_env_file(variables: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    for name in variables:
        monkeypatch.delenv(name, raising=False)
    Path(".env").write_text("".join(f"{name}={value}\n" for name, value in variables.items()))


@pytest.mark.parametrize("configure", [from_environment, from_env_file])
def test_app_from_env_checks_index_of_configured_directory(
    configure: Callable[[dict[str, str], pytest.MonkeyPatch], None],
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Хеша не видно ни после старта, ни после отказа, откуда бы ни пришли ключи."""
    monkeypatch.setenv("TRIAGE_LOG_LEVEL", "debug")
    caplog.set_level(1)
    Path("index").rename("elsewhere")
    key = entry("acme", ["db"])
    keys = json.dumps([key])
    configure({"TRIAGE_API_KEYS": keys, "TRIAGE_KNOWLEDGE_DIR": "elsewhere"}, monkeypatch)
    with TestClient(app_from_env()) as client:
        assert accepts_incidents(client)

    configure({"TRIAGE_API_KEYS": keys, "TRIAGE_KNOWLEDGE_DIR": "missing"}, monkeypatch)
    with pytest.raises(KnowledgeUnavailableError) as caught:
        app_from_env()

    assert (caught.value.args, vars(caught.value)) == missing_index("missing", "acme")
    assert provider.requests == []
    shown = "".join(traceback.format_exception(caught.value))
    assert leaked_parts((str(key["hash"]),), shown, caplog, capfd) == []


def missing_file(_monkeypatch: pytest.MonkeyPatch) -> None:
    Path("index/acme.sqlite").unlink()


@pytest.mark.parametrize("spoil", [no_setting, missing_file, foreign_label, garbage, foreign_sdk_variable])
def test_refusal_to_start_does_not_show_hashes(
    spoil: Callable[[pytest.MonkeyPatch], None],
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Ошибку старта целиком печатает uvicorn."""
    monkeypatch.setenv("TRIAGE_LOG_LEVEL", "debug")
    entries = [entry("acme", ["*"]), entry("globex")]
    monkeypatch.setenv("TRIAGE_API_KEYS", json.dumps(entries))
    spoil(monkeypatch)
    caplog.set_level(1)

    with pytest.raises((KnowledgeUnavailableError, sqlite3.Error, LLMConfigError)) as caught:
        app_from_env()

    shown = "".join(traceback.format_exception(caught.value))
    assert leaked_parts(tuple(str(each["hash"]) for each in entries), shown, caplog, capfd) == []
