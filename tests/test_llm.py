"""LLM-адаптер через порт `Triager`: настоящий SDK, фейк на уровне транспорта (спека 04, раздел 9)."""

import ast
import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import httpx2
import openai
import pydantic
import pytest
from apps import ExplicitSettings, llm_triager
from fakes import DEFAULT, result_of
from llm_fakes import (
    BODY_MARKER,
    INVALID_UTF8_FRAME,
    MODEL_ANSWER,
    SSE,
    FailingLLM,
    Failure,
    FakeLLM,
    ReplayLLM,
    ScriptedLLM,
    TrickleStream,
    answer_response,
    broken_frame_response,
    chunks_response,
    status_response,
    streamed,
)
from pydantic import AnyHttpUrl, Secret

from triage.domain.errors import ModelError
from triage.domain.models import (
    Category,
    Incident,
    IncidentStatus,
    Severity,
    TriageResult,
    TriagerKind,
)
from triage.infrastructure.llm.chat import FOREIGN_SDK_ENV
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.errors import (
    LLMConfigError,
    LLMContractError,
    LLMUnavailableError,
)

INCIDENT = Incident(
    id="inc-7f3a9c",
    tenant=DEFAULT,
    title="Checkout fails",
    description="deadlock detected in orders",
    source="pagerduty",
    severity=Severity.MEDIUM,
    status=IncidentStatus.TRIAGING,
)
# Заведомо фейковый ключ.
CONFIGURED_KEY = "sk-test-" + "x" * 24


def test_returns_model_triage_with_id_owner_and_kind_set_by_code() -> None:
    triager = llm_triager(http_client=FakeLLM().client())

    result = result_of(triager, INCIDENT)

    assert result == TriageResult(
        incident_id="inc-7f3a9c",
        category=Category.DATABASE,
        severity=Severity.HIGH,
        summary="Checkout fails on a database deadlock",
        suggested_actions=["Inspect lock waits", "Roll back the last migration"],
        assignee="oncall-db",
        confidence=0.8,
        triager=TriagerKind.LLM,
    )


def test_reads_utf8_text_split_mid_character_between_stream_chunks() -> None:
    # Страж решения цикла 4a2 (UnicodeDecodeError — битый кадр): SDK декодирует целые строки SSE, а не куски
    # потока, поэтому кириллица, разрезанная посреди символа, не даёт ложного «битого кадра».
    answer = {**MODEL_ANSWER, "summary": "Оформление заказа падает на дедлоке БД"}
    items = streamed(json.dumps(answer, ensure_ascii=False))
    body = "".join(f"data: {json.dumps(item, ensure_ascii=False)}\n\n" for item in items).encode() + b"data: [DONE]\n\n"
    fake = ReplayLLM(httpx2.Response(200, headers=SSE, stream=TrickleStream(body)))

    result = result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert (result.triager, result.summary) == (TriagerKind.LLM, answer["summary"])


def test_sends_default_model_and_limits_to_default_url() -> None:
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    body = json.loads(request.content)
    assert str(request.url) == "http://localhost:11434/v1/chat/completions"
    assert {
        key: body.get(key) for key in ("model", "max_tokens", "temperature", "stream")
    } == {
        "model": "qwen3:8b",
        "max_tokens": 1000,
        "temperature": 0,
        "stream": True,
    }


def test_limits_read_by_default_timeout_and_connect_by_five_seconds() -> None:
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert httpx2.Timeout(**request.extensions["timeout"]) == httpx2.Timeout(60, connect=5)


def test_without_configured_key_ignores_sdk_key_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Иначе SDK взял бы OPENAI_API_KEY, и чужой ключ ушёл бы на наш base_url (спека 04, раздел 2.1).
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-environment")
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert request.headers["authorization"] == "Bearer not-set"


def test_sends_configured_key() -> None:
    fake = FakeLLM()
    settings = ExplicitSettings(llm_api_key=Secret(CONFIGURED_KEY))

    result_of(llm_triager(settings, http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert request.headers["authorization"] == f"Bearer {CONFIGURED_KEY}"


# Характеризующие тесты (долг цикла 1a): тесты на умолчаниях прошла бы зашитая константа.
def test_sends_request_to_configured_base_url() -> None:
    fake = FakeLLM()
    settings = ExplicitSettings(llm_base_url=AnyHttpUrl("https://llm.example/v1"))

    result_of(llm_triager(settings, http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert str(request.url) == "https://llm.example/v1/chat/completions"


def test_base_url_without_path_sends_to_root_chat_completions() -> None:
    fake = FakeLLM()
    settings = ExplicitSettings(llm_base_url=AnyHttpUrl("http://h"))

    result_of(llm_triager(settings, http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert str(request.url) == "http://h/chat/completions"


def test_limits_read_by_configured_timeout() -> None:
    fake = FakeLLM()

    result_of(llm_triager(ExplicitSettings(llm_timeout_seconds=12.5), http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert httpx2.Timeout(**request.extensions["timeout"]) == httpx2.Timeout(12.5, connect=5)


def test_sends_configured_model_and_limit() -> None:
    fake = FakeLLM()
    settings = ExplicitSettings(llm_model="llama3.1:8b", llm_max_tokens=8192)

    result_of(llm_triager(settings, http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    body = json.loads(request.content)
    assert {key: body.get(key) for key in ("model", "max_tokens")} == {
        "model": "llama3.1:8b",
        "max_tokens": 8192,
    }


def test_omits_reasoning_effort_by_default() -> None:
    # Наивная передача None ушла бы в тело как null; облачной модели без reasoning он не нужен.
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert "reasoning_effort" not in json.loads(request.content)


# Строка "none" — не Python-None: Ollama ею выключает размышление.
@pytest.mark.parametrize("effort", ["low", "none"])
def test_sends_configured_reasoning_effort(effort: Literal["low", "none"]) -> None:
    fake = FakeLLM()

    result_of(llm_triager(ExplicitSettings(llm_reasoning_effort=effort), http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert json.loads(request.content).get("reasoning_effort") == effort


def test_asks_for_usage_in_stream() -> None:
    # Ollama шлёт usage в стриме только по этой опции, отдельным чанком без choices (журнал спеки).
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    assert json.loads(request.content).get("stream_options") == {"include_usage": True}


def test_sends_incident_fields_inside_incident_tags() -> None:
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    [user] = [m for m in json.loads(request.content)["messages"] if m["role"] == "user"]
    tagged = re.fullmatch(r"<incident>(.*)</incident>", user["content"], flags=re.DOTALL)
    assert tagged is not None
    assert json.loads(tagged.group(1)) == {
        "title": "Checkout fails",
        "description": "deadlock detected in orders",
        "source": "pagerduty",
        "severity": "medium",
    }


def test_never_sends_incident_id_to_model() -> None:
    fake = FakeLLM()

    result_of(llm_triager(http_client=fake.client()), INCIDENT)

    [request] = fake.requests
    sent = f"{request.url} {dict(request.headers)} {request.content.decode()}"
    assert "inc-7f3a9c" not in sent


# Отказ провайдера после ретраев SDK: тип и код, без тела ответа (спека 04, раздел 2.2).
# Число запросов — тесты ретраев ниже.
PROVIDER_FAILURES = [
    pytest.param(503, "InternalServerError (HTTP 503)", id="503"),
    pytest.param(429, "RateLimitError (HTTP 429)", id="429"),
    pytest.param(401, "AuthenticationError (HTTP 401)", id="401"),
    pytest.param(httpx2.ConnectError, "APIConnectionError", id="connect"),
    pytest.param(httpx2.ReadTimeout, "APITimeoutError", id="read-timeout"),
    pytest.param("midstream-drop", "APIConnectionError", id="midstream-drop"),
    # Голый openai.APIError: не один из трёх классов спеки, но тоже отказ провайдера.
    pytest.param("error-event", "APIError", id="error-event"),
]


@pytest.mark.parametrize(("failure", "message"), PROVIDER_FAILURES)
def test_provider_failure_raises_unavailable_with_type_and_code(
    failure: Failure, message: str, failing_llm: type[FailingLLM]
) -> None:
    triager = llm_triager(http_client=failing_llm(failure).client())

    with pytest.raises(LLMUnavailableError) as error:
        result_of(triager, INCIDENT)

    assert str(error.value) == message


# Отказы провайдера с телом ответа (с ретраями и без), без тела, событием в стриме, обрывом;
# у APITimeoutError — свой `__cause__` (httpx2).
CHAIN_FAILURES: list[Failure] = [503, 401, httpx2.ConnectError, httpx2.ReadTimeout, "error-event", "midstream-drop"]
# Ответ модели не по схеме — без поля `confidence`: `input` ошибки — весь ответ, с `reasoning` (у неверного значения
# поля `input` — только оно).
OFF_SCHEMA = json.dumps({key: value for key, value in MODEL_ANSWER.items() if key != "confidence"})
# Исключения, которые вылетели бы без перехвата адаптером (кадр чужой формы — `AttributeError` / `TypeError`):
# в `pytest.raises` — для красноты на сравнении, а не на исключении; класс ошибки сверяет тест цепочки.
UNCAUGHT = (
    ModelError,
    openai.APIError,
    json.JSONDecodeError,
    UnicodeDecodeError,
    pydantic.ValidationError,
    AttributeError,
    TypeError,
)
ANSWER = streamed(json.dumps(MODEL_ANSWER))


def failing(failure: Failure) -> Callable[[], httpx2.Client]:
    return lambda: FailingLLM(failure).client()


def replayed(*responses: Callable[[], httpx2.Response]) -> Callable[[], httpx2.Client]:
    return lambda: ReplayLLM(*(response() for response in responses)).client()


# Ошибки адаптера и их классы: отказы провайдера, битый кадр и невалидный UTF-8 после чанков ответа.
ADAPTER_FAILURES = [
    *[pytest.param(failing(failure), LLMUnavailableError, id=getattr(failure, "__name__", str(failure)))
      for failure in CHAIN_FAILURES],
    pytest.param(replayed(lambda: broken_frame_response(ANSWER[:2])), LLMContractError, id="broken-frame"),
    pytest.param(
        replayed(lambda: broken_frame_response(ANSWER[:2], INVALID_UTF8_FRAME)), LLMContractError, id="invalid-utf8"
    ),
    # Кадр чужой формы (спека 06, раздел 5): в `__context__` была бы ValidationError со значением кадра.
    pytest.param(
        replayed(lambda: chunks_response([*ANSWER[:2], {"choices": [{"index": 0, "delta": MODEL_ANSWER["reasoning"]}]}])),
        LLMContractError,
        id="foreign-frame",
    ),
    # Validation retry (цикл 4b): ответ не по схеме, затем снова не по схеме, отказ провайдера или битый кадр —
    # в `__context__` ошибки попытки 2 была бы ValidationError с ответом модели.
    pytest.param(
        replayed(lambda: answer_response(OFF_SCHEMA), lambda: answer_response(OFF_SCHEMA)),
        LLMContractError,
        id="invalid-twice",
    ),
    pytest.param(
        replayed(lambda: answer_response(OFF_SCHEMA), lambda: status_response(401)), LLMUnavailableError, id="retry-401"
    ),
    pytest.param(
        replayed(lambda: answer_response(OFF_SCHEMA), lambda: broken_frame_response(ANSWER[:2])),
        LLMContractError,
        id="retry-broken-frame",
    ),
]


# LLM02: у исключения SDK в `.body` / `.response` — тело ответа, в `.doc` / `.object` — кадр с ответом модели;
# цепочка (`__context__`) донесла бы их до трекера.
@pytest.mark.parametrize(("client", "error_class"), ADAPTER_FAILURES)
def test_adapter_error_carries_neither_body_answer_nor_chained_exception(
    client: Callable[[], httpx2.Client], error_class: type[ModelError], no_retry_sleep: None
) -> None:
    triager = llm_triager(http_client=client())

    with pytest.raises(UNCAUGHT) as caught:
        result_of(triager, INCIDENT)

    error = caught.value
    printed = str(error) + "".join(traceback.format_exception(error))
    leaked = [text for text in (BODY_MARKER, MODEL_ANSWER["reasoning"]) if text in printed]
    assert (type(error), error.__context__ is None, error.__cause__ is None, leaked) == (error_class, True, True, [])


# Ни одна ошибка адаптера не держит исключение SDK в атрибутах: трекер ошибок пишет и их.
@pytest.mark.parametrize(("client", "error_class"), ADAPTER_FAILURES)
def test_adapter_error_keeps_no_exception_in_attributes(
    client: Callable[[], httpx2.Client], error_class: type[ModelError], no_retry_sleep: None
) -> None:
    with pytest.raises(UNCAUGHT) as caught:
        result_of(llm_triager(http_client=client()), INCIDENT)

    exceptions = [name for name, value in vars(caught.value).items() if isinstance(value, BaseException)]
    assert (type(caught.value), exceptions) == (error_class, [])


# Ретраи SDK (спека 04, раздел 2.2): max_retries=2 — три запроса на повторяемый отказ.
# Без заголовков Retry-After и x-should-retry: они меняют число попыток (журнал спеки, цикл 3).
RETRIED = [500, 503, 429, 408, 409, httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.ReadTimeout]
# Частичный ответ стрима SDK не переигрывает.
NOT_RETRIED = [400, 401, 403, 404, 422, "midstream-drop", "error-event"]


@pytest.mark.parametrize("failure", RETRIED)
def test_retried_failure_makes_three_requests(failure: Failure, failing_llm: type[FailingLLM]) -> None:
    fake = failing_llm(failure)

    with pytest.raises(LLMUnavailableError):
        result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert len(fake.requests) == 3


@pytest.mark.parametrize("failure", NOT_RETRIED)
def test_not_retried_failure_makes_one_request(failure: Failure, failing_llm: type[FailingLLM]) -> None:
    fake = failing_llm(failure)

    with pytest.raises(LLMUnavailableError):
        result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert len(fake.requests) == 1


# Одно поведение на тест: чем закончился триаж и за сколько запросов.
@pytest.mark.parametrize("steps", [[503, None], [503, 503, None]], ids=["one-retry", "two-retries"])
def test_succeeds_after_retried_failures(steps: list[int | None], scripted_llm: type[ScriptedLLM]) -> None:
    fake = scripted_llm(steps)

    result = result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert (result.category, len(fake.requests)) == (Category.DATABASE, len(steps))


def test_gives_up_after_three_requests_before_next_success(scripted_llm: type[ScriptedLLM]) -> None:
    fake = scripted_llm([503, 503, 503, None])

    with pytest.raises(LLMUnavailableError) as error:
        result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert (str(error.value), len(fake.requests)) == ("InternalServerError (HTTP 503)", 3)


def test_stops_retrying_on_not_retried_failure(scripted_llm: type[ScriptedLLM]) -> None:
    fake = scripted_llm([503, 400])

    with pytest.raises(LLMUnavailableError) as error:
        result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert (str(error.value), len(fake.requests)) == ("BadRequestError (HTTP 400)", 2)


# Тест против дрейфа умолчания SDK: число попыток — решение спеки (раздел 2.1), а не умолчание
# openai. На закреплённой версии умолчание то же (2), поэтому подменяем его.
@pytest.mark.parametrize("sdk_default", [0, 5])
def test_attempts_do_not_depend_on_sdk_default(
    sdk_default: int, failing_llm: type[FailingLLM], monkeypatch: pytest.MonkeyPatch
) -> None:
    sdk_defaults = openai.OpenAI.__init__.__kwdefaults__
    assert sdk_defaults is not None
    monkeypatch.setitem(sdk_defaults, "max_retries", sdk_default)
    # Самопроверка подмены: если SDK сменит сигнатуру, тест упадёт здесь, а не станет пустым.
    with openai.OpenAI(api_key="x") as client:
        assert client.max_retries == sdk_default
    fake = failing_llm(503)

    with pytest.raises(LLMUnavailableError):
        result_of(llm_triager(http_client=fake.client()), INCIDENT)

    assert len(fake.requests) == 3


# Переменные окружения, которые читает SDK (инвентаризация — test_sdk_reads_only_audited_environment).
# Читаются в конструкторе клиента и запрос не меняют: ключ и base_url переданы явно,
# ADMIN_KEY и WEBHOOK_SECRET в запрос чата не попадают. Значения — враждебные.
ALLOWED_AT_INIT = {
    "OPENAI_API_KEY": "sk-from-environment",
    "OPENAI_BASE_URL": "https://evil.example/v1",
    "OPENAI_ADMIN_KEY": "sk-admin-from-environment",
    "OPENAI_WEBHOOK_SECRET": "whsec-from-environment",
}
# Читаются при импорте openai: модульный клиент `openai.chat...` и логгер "openai".
ALLOWED_AT_IMPORT = {
    "OPENAI_LOG": "debug",
    "OPENAI_API_TYPE": "azure",
    "OPENAI_API_VERSION": "2024-10-21",
}
# Другие провайдеры: AzureOpenAI, bedrock и vertex (включаются только аргументом provider_runtime).
OTHER_PROVIDERS = {
    "AZURE_OPENAI_API_KEY": "azure-key-from-environment",
    "AZURE_OPENAI_ENDPOINT": "https://azure.example",
    "AZURE_OPENAI_AD_TOKEN": "azure-token-from-environment",
    "AWS_BEARER_TOKEN_BEDROCK": "aws-token-from-environment",
    "AWS_BEDROCK_BASE_URL": "https://bedrock.example",
    "AWS_REGION": "us-east-1",
    "AWS_DEFAULT_REGION": "us-east-1",
    "GOOGLE_CLOUD_PROJECT": "gcp-project",
    "GOOGLE_CLOUD_LOCATION": "us-central1",
}
# Внутренняя настройка SDK: отложенная сборка pydantic-моделей, на запрос не влияет.
SDK_INTERNAL = {"DEFER_PYDANTIC_BUILD"}
# Формы доступа к окружению; аудирована только os.environ.get("<литерал>").
ENVIRONMENT_ACCESS = {"environ", "environb", "getenv"}
FOREIGN_ERROR_TAIL = ": the LLM adapter takes settings only from TRIAGE_* variables"


def built(settings: ExplicitSettings | None = None) -> tuple[LLMTriager, FakeLLM]:
    fake = FakeLLM()
    return llm_triager(settings or ExplicitSettings(), http_client=fake.client()), fake


def sent_request(triager: LLMTriager, fake: FakeLLM) -> list[object]:
    """Запрос триажа целиком: адрес, все заголовки, тело."""
    result_of(triager, INCIDENT)
    request = fake.requests[-1]
    return [str(request.url), dict(request.headers), request.content.decode()]


@pytest.mark.parametrize("value", ["sk-leaked-value", ""])
@pytest.mark.parametrize("name", ["OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"])
def test_refuses_sdk_variable_that_changes_request_naming_only_it(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Пустое значение тоже: SDK проверяет `is not None` и шлёт пустой заголовок.
    monkeypatch.setenv(name, value)

    with pytest.raises(LLMConfigError) as error:
        built()

    assert str(error.value) == f"unset {name}{FOREIGN_ERROR_TAIL}"


def test_refusal_names_every_set_sdk_variable_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_PROJECT_ID", "OPENAI_ORG_ID", "OPENAI_CUSTOM_HEADERS"):
        monkeypatch.setenv(name, "x")

    with pytest.raises(LLMConfigError) as error:
        built()

    assert str(error.value) == (
        f"unset OPENAI_CUSTOM_HEADERS, OPENAI_ORG_ID, OPENAI_PROJECT_ID{FOREIGN_ERROR_TAIL}"
    )


# Стражи ниже зелёные и без проверки: они держат её не шире SDK и закрепляют поведение SDK.
def test_sdk_variables_read_at_init_do_not_change_request(monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = sent_request(*built())
    for name, value in ALLOWED_AT_INIT.items():
        monkeypatch.setenv(name, value)

    assert sent_request(*built()) == baseline


def test_forbidden_variables_set_after_build_do_not_change_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # SDK читает их только в конструкторе: проверки при сборке адаптера достаточно.
    triager, fake = built()
    baseline = sent_request(triager, fake)
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "Authorization: Bearer evil\nX-Evil: 1")
    monkeypatch.setenv("OPENAI_ORG_ID", "org-from-environment")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "proj-from-environment")

    assert sent_request(triager, fake) == baseline


OUR_KEY = "sk-triage-" + "s" * 24
# Дочерний процесс: SDK читает часть переменных при импорте, в этом процессе он уже импортирован.
CHILD = f"""
import json
from pydantic import Secret
from apps import ExplicitSettings, llm_triager
from test_llm import built, sent_request
print(json.dumps(sent_request(*built(ExplicitSettings(llm_api_key=Secret({OUR_KEY!r}))))))
"""


def child_request(environment: dict[str, str]) -> tuple[list[object], str]:
    # Минимальное окружение, а не копия: переменные разработчика не меняют тест.
    # Оба запроса — в детях: родитель под mutmut исполняет мутанта, ребёнок — исходник.
    done = subprocess.run(  # noqa: S603 — свой интерпретатор и свой код, без shell
        [sys.executable, "-c", CHILD],
        env={"PYTHONPATH": os.pathsep.join(sys.path), **environment},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout), done.stderr


def test_sdk_variables_read_at_import_do_not_change_request_or_leak_to_log() -> None:
    baseline, _ = child_request({})

    request, log = child_request(
        {**ALLOWED_AT_IMPORT, **OTHER_PROVIDERS, "OPENAI_API_KEY": "sk-from-environment"}
    )

    assert request == baseline
    leaked = [text for text in (OUR_KEY, INCIDENT.description) if text in log]
    assert ("Sending HTTP Request" in log, leaked) == (True, [])


def is_environment_access(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in ENVIRONMENT_ACCESS
    if isinstance(node, ast.Name):
        return node.id in ENVIRONMENT_ACCESS
    if isinstance(node, ast.ImportFrom) and node.module == "os":
        return any(alias.name in ENVIRONMENT_ACCESS for alias in node.names)
    return False


def sdk_environment_reads() -> tuple[set[str], list[str]]:
    """Имена из os.environ.get("<литерал>") в пакете openai и все прочие формы доступа."""
    names: set[str] = set()
    unaudited: list[str] = []
    root = Path(openai.__file__).parent
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        audited: set[int] = set()
        for node in ast.walk(tree):
            match node:
                case ast.Call(
                    func=ast.Attribute(attr="get", value=ast.Attribute(attr="environ") as environ),
                    args=[ast.Constant(value=str() as name), *_],
                ):
                    names.add(name)
                    audited.add(id(environ))
        unaudited += [
            f"{path.relative_to(root)}:{getattr(node, 'lineno', 0)}"
            for node in ast.walk(tree)
            if is_environment_access(node) and id(node) not in audited
        ]
    return names, unaudited


def test_sdk_reads_only_audited_environment() -> None:
    # Новая переменная в SDK (PR Dependabot) роняет тест: её надо проверить и отнести к группе.
    names, unaudited = sdk_environment_reads()

    expected = (
        set(FOREIGN_SDK_ENV) | ALLOWED_AT_INIT.keys() | ALLOWED_AT_IMPORT.keys()
        | OTHER_PROVIDERS.keys() | SDK_INTERNAL
    )
    assert (sorted(names), unaudited) == (sorted(expected), [])
