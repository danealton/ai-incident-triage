"""Сборка приложения фабрикой: состояние не общее, окружение читается при запуске, а не при импорте."""

import importlib
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from apps import TEST_API_KEYS, ExplicitSettings, client_of
from fastapi.testclient import TestClient
from llm_fakes import (
    BODY_MARKER,
    FailingLLM,
    FakeLLM,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    chunks_response,
    error_event_response,
    refused,
)
from llm_records import llm_values
from pydantic import ValidationError

from triage.domain.models import TriagerKind
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.errors import LLMConfigError
from triage.main import app_from_env, create_app

INCIDENT = {"title": "Login fails", "description": "401"}
JSON = {"content-type": "application/json"}
# Заведомо фейковый ключ не из ASCII: невалиден для Settings.
INVALID_KEY = "sk-тест-секрет"


@pytest.fixture
def clean_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Каталог без `.env` и окружение без `TRIAGE_*` разработчика и CI, кроме ключа клиента."""
    monkeypatch.chdir(tmp_path)
    for name in [name for name in os.environ if name.startswith("TRIAGE_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("TRIAGE_API_KEYS", TEST_API_KEYS)
    return tmp_path


def test_apps_do_not_share_incidents() -> None:
    settings = ExplicitSettings()
    first = client_of(create_app(settings))
    second = client_of(create_app(settings))

    incident_id = first.post("/incidents", json=INCIDENT).json()["id"]

    assert first.get(f"/incidents/{incident_id}").status_code == 200
    assert second.get(f"/incidents/{incident_id}").status_code == 404


def test_uses_given_settings() -> None:
    info = create_app(ExplicitSettings(app_name="given")).openapi()["info"]

    assert (info["title"], info["version"]) == ("given", "0.1.0")


def test_triages_with_heuristics_by_default() -> None:
    # Фейк, а не сеть: мутант «всегда LLM» иначе ушёл бы в fallback и выжил (цикл 2).
    llm = FakeLLM()
    client = client_of(create_app(ExplicitSettings(), llm_http_client=llm.client()))

    triage = client.post("/incidents", json=INCIDENT).json()["triage"]

    assert (triage["triager"], llm.requests) == ("heuristic", [])


def test_llm_setting_hands_triage_to_model() -> None:
    llm = FakeLLM()
    client = client_of(create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client()))

    response = client.post("/incidents", json=INCIDENT)

    assert response.status_code == 201
    triage = response.json()["triage"]
    assert (triage["triager"], triage["category"], triage["assignee"]) == ("llm", "database", "oncall-db")
    assert len(llm.requests) == 1


def test_falls_back_to_heuristics_when_model_is_unavailable(
    failing_llm: type[FailingLLM], caplog: pytest.LogCaptureFixture
) -> None:
    # Проводка fallback в create_app (журнал спеки 2.3); логи — при уровнях по умолчанию (WARNING).
    llm = failing_llm(503)
    client = client_of(create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client()))

    response = client.post("/incidents", json=INCIDENT)

    incident = response.json()
    assert (response.status_code, incident["status"], incident["triage"]["triager"]) == (
        201,
        "triaged",
        "heuristic",
    )
    assert llm.requests != []
    # Фильтр по уровню, а не по имени: OPENAI_LOG=debug добавляет DEBUG-записи SDK, а чужих WARNING+ нет.
    assert [t for t in caplog.record_tuples if t[1] >= logging.WARNING] == [
        (
            "triage.application.service",
            logging.WARNING,
            "triager failed, using fallback: LLMUnavailableError",
        )
    ]
    assert BODY_MARKER not in caplog.text


def test_falls_back_to_heuristics_when_model_refuses(caplog: pytest.LogCaptureFixture) -> None:
    # Ошибка контракта — тоже TriagerError: проводка fallback та же, что у отказа провайдера.
    llm = ReplayLLM(chunks_response(refused()))
    client = client_of(create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client()))

    response = client.post("/incidents", json=INCIDENT)

    warnings = [t for t in caplog.record_tuples if t[1] >= logging.WARNING]
    assert (response.status_code, response.json()["triage"]["triager"], warnings) == (
        201,
        "heuristic",
        [("triage.application.service", logging.WARNING, "triager failed, using fallback: LLMContractError")],
    )


def test_falls_back_to_heuristics_on_broken_stream_frame(caplog: pytest.LogCaptureFixture) -> None:
    # Битый кадр — LLMContractError, то есть TriagerError: fallback вместо 500 (цикл 4a2).
    llm = ReplayLLM(broken_frame_response())
    app = create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client())
    client = client_of(app, raise_server_exceptions=False)

    response = client.post("/incidents", json=INCIDENT)

    warnings = [t for t in caplog.record_tuples if t[1] >= logging.WARNING]
    assert (response.status_code, warnings) == (
        201,
        [("triage.application.service", logging.WARNING, "triager failed, using fallback: LLMContractError")],
    )
    assert (response.json()["status"], response.json()["triage"]["triager"]) == ("triaged", "heuristic")


# Validation retry (цикл 4b): ответ не по схеме, затем снова не по схеме или отказ провайдера — fallback вместо 500 (G6);
# у fallback по LLMUnavailableError — ровно одна запись `failed` адаптера (спека 2.3).
RETRY_FAILURES = [
    pytest.param(
        lambda: answer_response("not json"), "LLMContractError", [("llm call", {"attempt": "2"})], id="invalid-twice"
    ),
    pytest.param(error_event_response, "LLMUnavailableError", [("llm call failed", {"attempt": "2"})], id="retry-failed"),
]


@pytest.mark.parametrize(("second", "error", "second_record"), RETRY_FAILURES)
def test_falls_back_to_heuristics_when_retry_fails(
    second: Callable[[], httpx2.Response],
    error: str,
    second_record: list[tuple[str, dict[str, str]]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    llm = ReplayLLM(answer_response("not json"), second())
    app = create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client())
    client = client_of(app, raise_server_exceptions=False)

    response = client.post("/incidents", json=INCIDENT)

    warnings = [t for t in caplog.record_tuples if t[1] >= logging.WARNING]
    records = [(kind, values) for _, kind, values in llm_values(caplog.records, "attempt")]
    assert (response.status_code, warnings, records) == (
        201,
        [("triage.application.service", logging.WARNING, f"triager failed, using fallback: {error}")],
        [("llm call", {"attempt": "1"}), *second_record],
    )


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_refuses_to_start_llm_with_foreign_sdk_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Отказ при старте процесса (uvicorn --factory), а не на первом запросе.
    monkeypatch.setenv("TRIAGE_TRIAGER", "llm")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "")

    with pytest.raises(LLMConfigError):
        app_from_env()


def test_foreign_sdk_variable_does_not_block_heuristics(monkeypatch: pytest.MonkeyPatch) -> None:
    # Страж, зелёный и без проверки: она — только при сборке LLM-адаптера.
    monkeypatch.setenv("OPENAI_ORG_ID", "org-from-environment")
    client = client_of(create_app(ExplicitSettings()))

    response = client.post("/incidents", json=INCIDENT)

    assert (response.status_code, response.json()["triage"]["triager"]) == (201, "heuristic")


# Лимит и обработчик 422 подключает фабрика. Тесты test_body_limit и test_validation
# идут через общее приложение из tests/apps.py, собранное при импорте: mutmut не
# связывает их с create_app и не запускает на её мутантах.
def test_factory_app_rejects_body_over_limit() -> None:
    client = client_of(create_app(ExplicitSettings()))
    body = json.dumps(INCIDENT).encode()

    response = client.post("/incidents", content=body + b" " * (128 * 1024 + 1 - len(body)), headers=JSON)

    assert response.status_code == 413


def test_factory_app_drops_unencodable_input_from_422() -> None:
    client = client_of(create_app(ExplicitSettings()))

    response = client.post("/incidents", content=b'{"title": "\\ud800", "description": "x"}', headers=JSON)

    assert response.status_code == 422
    assert "input" not in response.json()["detail"][0]


@pytest.mark.parametrize("module", ["triage.infrastructure.config", "triage.main"])
@pytest.mark.usefixtures("clean_env")
def test_import_does_not_read_environment(module: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", INVALID_KEY)
    # Ловушка взведена: чтение окружения в этом состоянии падает.
    with pytest.raises(ValidationError):
        Settings()
    # Свежий импорт всего пакета, как при старте процесса: чтение окружения в любом
    # модуле, который тянет импорт, уронит его. monkeypatch вернёт прежние модули.
    for name in [name for name in sys.modules if name.partition(".")[0] == "triage"]:
        monkeypatch.delitem(sys.modules, name)

    importlib.import_module(module)


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_APP_NAME", "from-env")

    assert app_from_env().openapi()["info"]["title"] == "from-env"


def test_app_from_env_reads_env_file(clean_env: Path) -> None:
    (clean_env / ".env").write_text("TRIAGE_APP_NAME=from-file\n")

    assert app_from_env().openapi()["info"]["title"] == "from-file"


@pytest.mark.parametrize("env", ["dev", "prod"])
@pytest.mark.usefixtures("clean_env")
def test_app_from_env_refuses_to_start_without_api_keys(env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Сервис без ключей не бывает открыт случайно: отказ при старте и в любом окружении, открытого режима нет.
    monkeypatch.delenv("TRIAGE_API_KEYS")
    monkeypatch.setenv("TRIAGE_ENV", env)

    with pytest.raises(ValidationError) as error:
        app_from_env()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys",)]


@pytest.mark.parametrize("env", ["dev", "prod"])
@pytest.mark.usefixtures("clean_env")
def test_app_from_env_accepts_only_keys_from_environment(env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_ENV", env)
    application = app_from_env()

    codes = [client.get("/incidents").status_code for client in (client_of(application), TestClient(application))]

    assert codes == [200, 401]


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_hides_invalid_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", INVALID_KEY)

    with pytest.raises(ValidationError) as error:
        app_from_env()

    assert ("llm_api_key" in str(error.value), INVALID_KEY in str(error.value)) == (True, False)


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_hides_base_url_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "https://user:sk-secret@h/v1")

    with pytest.raises(ValidationError) as error:
        app_from_env()

    assert ("llm_base_url" in str(error.value), "sk-secret" in str(error.value)) == (True, False)


def test_explicit_settings_ignore_environment_and_env_file(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Проверяет тестовый helper, а не сервис: зелёный и в красном коммите.
    (clean_env / ".env").write_text("TRIAGE_ENV=from-file\n")
    monkeypatch.setenv("TRIAGE_APP_NAME", "from-env")
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", INVALID_KEY)

    settings = ExplicitSettings()

    assert (settings.app_name, settings.env) == ("ai-incident-triage", "dev")


# Логи приложения (спека 04, раздел 2.3): app_from_env настраивает логгер `triage` — уровень из
# TRIAGE_LOG_LEVEL, свой обработчик в stderr; корневой не трогает (httpx2 INFO печатает полный URL).
TIMESTAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} "
LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]


def printed(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Строки stderr без метки времени; метка — в начале каждой строки."""
    lines = capsys.readouterr().err.splitlines()
    assert [line for line in lines if not re.match(TIMESTAMP, line)] == []
    return [re.sub(f"^{TIMESTAMP}", "", line) for line in lines]


def write_probes() -> None:
    """По записи каждого уровня в `triage.llm` и чужие записи, которых в выводе быть не должно."""
    llm = logging.getLogger("triage.llm")
    for level in LEVELS:
        llm.log(logging.getLevelNamesMapping()[level], "probe-%s", level.lower())
    logging.getLogger("httpx2").info("HTTP Request: POST http://h/v1/chat/completions")
    logging.getLogger("openai").debug("Request options")


@pytest.mark.usefixtures("clean_env")
@pytest.mark.parametrize(
    ("value", "shown"),
    [
        pytest.param("debug", LEVELS, id="debug"),
        pytest.param("info", LEVELS[1:], id="info"),
        pytest.param("warning", LEVELS[2:], id="warning"),
        pytest.param("error", LEVELS[3:], id="error"),
        pytest.param(None, LEVELS[1:], id="unset"),
    ],
)
def test_app_from_env_prints_triage_records_from_log_level(
    value: str | None, shown: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if value is not None:
        monkeypatch.setenv("TRIAGE_LOG_LEVEL", value)
    app_from_env()

    write_probes()

    assert printed(capsys) == [f"{level} triage.llm probe-{level.lower()}" for level in shown]


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_called_twice_prints_record_once(capsys: pytest.CaptureFixture[str]) -> None:
    app_from_env()
    app_from_env()

    logging.getLogger("triage.llm").info("probe")

    assert printed(capsys) == ["INFO triage.llm probe"]


@pytest.mark.usefixtures("clean_env")
def test_triage_record_is_not_repeated_by_root_handler(capsys: pytest.CaptureFixture[str]) -> None:
    # Обработчик на корневом — как после OPENAI_LOG=info (SDK зовёт basicConfig) или uvicorn --log-config.
    root_handler = logging.StreamHandler()
    root_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.getLogger().addHandler(root_handler)
    try:
        app_from_env()
        logging.getLogger("triage.llm").info("probe")
        # Корневой обработчик пишет в тот же stderr: так видна и настройка уровня корневого.
        logging.getLogger("httpx2").info("HTTP Request: POST http://h/v1/chat/completions")
    finally:
        logging.getLogger().removeHandler(root_handler)

    assert printed(capsys) == ["INFO triage.llm probe"]


@pytest.mark.usefixtures("clean_env")
def test_app_from_env_prints_service_fallback_warning(capsys: pytest.CaptureFixture[str]) -> None:
    # Единственный тест на запись не из triage.llm: ловит настройку triage.llm вместо triage.
    app_from_env()

    logging.getLogger("triage.application.service").warning("probe")

    assert printed(capsys) == ["WARNING triage.application.service probe"]
