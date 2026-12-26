"""Кадр стрима — валидный JSON чужой формы (спека 06, раздел 5): `LLMContractError`, а не `AttributeError`."""

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any, Literal

import httpx2
import pydantic
import pytest
from apps import ExplicitSettings, client_of, llm_triager
from llm_fakes import (
    DONE,
    MODEL_ANSWER,
    SSE,
    USAGE_CHUNK,
    FakeClock,
    FakeLLM,
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunk,
    chunks_response,
    sse_body,
    sse_events,
    with_delta,
)
from llm_records import llm_values
from test_api_stream import INCIDENT as STREAM_INCIDENT
from test_api_stream import STREAM, llm_app, parsed
from test_app import INCIDENT as NEW_INCIDENT
from test_llm import ANSWER, INCIDENT, OFF_SCHEMA, UNCAUGHT
from test_llm_breaker import failures
from test_llm_tool_calls import AUTH

from triage.domain.events import ToolStarted, TriageEvent
from triage.domain.models import TriagerKind
from triage.infrastructure.llm import chat
from triage.infrastructure.llm.client import LLMTriager
from triage.main import create_app

OK = "ok"
FOREIGN = "LLMContractError: foreign stream frame"
UNAVAILABLE = "LLMUnavailableError: APIError"
REJECTED = "LLMUnavailableError: circuit open"
# Значение кадра, которого не должно быть ни в ошибке, ни в логе, ни в предупреждениях.
MARKER = MODEL_ANSWER["reasoning"]
# Кадр целиком, а не поле: строки с этим путём мета-тест не сверяет.
WHOLE = "frame"
# Путь поля в кадре — по модели читаемых полей адаптера.
PATHS = {
    "_Frame": "",
    "_Choice": "choices[0].",
    "_Delta": "choices[0].delta.",
    "_ToolCallPart": "choices[0].delta.tool_calls[0].",
    "_Function": "choices[0].delta.tool_calls[0].function.",
    "_Usage": "usage.",
}


def choice_frame(**fields: Any) -> dict[str, Any]:
    """Чанк, в первом варианте ответа которого поля `fields` заменены или добавлены."""
    item = chunk()
    return {**item, "choices": [{**item["choices"][0], **fields}]}


def without(item: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in keys}


PART: dict[str, Any] = {"index": 0, "id": "call_a", "type": "function", "function": {"name": "get_service_owner"}}


def part_frame(part: dict[str, Any]) -> dict[str, Any]:
    """Чанк с одной частью вызова инструмента `part`."""
    return with_delta(chunk(), tool_calls=[part])


def function_frame(**fields: Any) -> dict[str, Any]:
    return part_frame({**PART, "function": {"name": "get_service_owner", "arguments": "{}", **fields}})


def usage_rows(path: str, what: str, **fields: Any) -> list[Any]:
    """Чужое значение в `usage` — и в чанке с текстом, и в отдельном последнем чанке без `choices`, как у Ollama."""
    usage = {**USAGE_CHUNK["usage"], **fields}
    return [
        pytest.param(path, {**chunk("x"), "usage": usage}, id=f"{path}:{what}:with-choices"),
        pytest.param(path, {**USAGE_CHUNK, "usage": usage}, id=f"{path}:{what}:usage-chunk"),
    ]


def row(path: str, frame: Any, what: str) -> Any:
    return pytest.param(path, frame, id=f"{path}:{what}")


# По строке на каждое поле, которое адаптер читает (сверяет мета-тест), и кадры не-объекты.
FOREIGN_FRAMES = [
    row(WHOLE, 42, "number"),
    row(WHOLE, "x", "string"),
    row(WHOLE, None, "null"),
    row(WHOLE, [], "list"),
    row("choices", {**chunk(), "choices": "x"}, "string"),
    row("choices", {**chunk(), "choices": [1]}, "item-number"),
    row("choices[0].delta", choice_frame(delta="x"), "string"),
    row("choices[0].delta", choice_frame(delta=None), "null"),
    row("choices[0].delta", {**chunk(), "choices": [without(chunk()["choices"][0], "delta")]}, "missing"),
    row("choices[0].finish_reason", choice_frame(finish_reason=5), "number"),
    row("choices[0].delta.content", with_delta(chunk(), content=5), "number"),
    row("choices[0].delta.refusal", with_delta(chunk(), refusal=5), "number"),
    row("choices[0].delta.tool_calls", with_delta(chunk(), tool_calls="x"), "string"),
    row("choices[0].delta.tool_calls", with_delta(chunk(), tool_calls=[1]), "item-number"),
    row("choices[0].delta.tool_calls[0].index", part_frame({**PART, "index": "a"}), "string"),
    row("choices[0].delta.tool_calls[0].index", part_frame({**PART, "index": 12.5}), "fraction"),
    row("choices[0].delta.tool_calls[0].index", part_frame(without(PART, "index")), "missing"),
    row("choices[0].delta.tool_calls[0].id", part_frame({**PART, "id": 5}), "number"),
    row("choices[0].delta.tool_calls[0].function", part_frame({**PART, "function": "x"}), "string"),
    row("choices[0].delta.tool_calls[0].function", part_frame({**PART, "function": 5}), "number"),
    row("choices[0].delta.tool_calls[0].function.name", function_frame(name=5), "number"),
    row("choices[0].delta.tool_calls[0].function.arguments", function_frame(arguments=5), "number"),
    row("usage", {**chunk("x"), "usage": "x"}, "string:with-choices"),
    row("usage", {**USAGE_CHUNK, "usage": "x"}, "string:usage-chunk"),
    *usage_rows("usage.prompt_tokens", "string", prompt_tokens="a"),
    *usage_rows("usage.prompt_tokens", "fraction", prompt_tokens=12.5),
    *usage_rows("usage.completion_tokens", "string", completion_tokens="a"),
    *usage_rows("usage.completion_tokens", "fraction", completion_tokens=12.5),
]

Phase = Literal["tools", "answer", "retry"]
# Запросы фазы инструментов и ответа к моменту чужого кадра: после него запросов нет.
REQUESTS: dict[Phase, tuple[int, int]] = {"tools": (1, 0), "answer": (1, 1), "retry": (1, 2)}


def around(frame: Any) -> list[Any]:
    """Чужой кадр между первым чанком (роль) и последним (`finish_reason`)."""
    return [chunk(role="assistant"), frame, chunk(finish_reason="stop")]


def fake_for(phase: Phase, items: list[Any]) -> ReplayLLM:
    """Ответ из `items` — на первый запрос фазы инструментов, на ответ или на повтор после ответа не по схеме.

    Запасной верный ответ после чужого кадра — чтобы лишний запрос краснел на утверждении, а не в фейке.
    """
    foreign = chunks_response(items)
    match phase:
        case "tools":
            return ReplayLLM(answer_response(), tools=[foreign])
        case "answer":
            return ReplayLLM(foreign, answer_response())
        case "retry":
            return ReplayLLM(answer_response(OFF_SCHEMA), foreign, answer_response())


def run(triager: LLMTriager) -> tuple[list[TriageEvent], str]:
    """События триажа и исход: `ok` или класс и текст исключения, которое адаптер не перехватил бы."""
    events: list[TriageEvent] = []
    try:
        events.extend(triager.stream(INCIDENT))
    except UNCAUGHT as error:
        return events, f"{type(error).__name__}: {error}"
    return events, OK


def outcome(triager: LLMTriager) -> str:
    return run(triager)[1]


@pytest.mark.parametrize("phase", ["tools", "answer", "retry"])
@pytest.mark.parametrize(("path", "frame"), FOREIGN_FRAMES)
def test_foreign_frame_fails_call_without_further_requests(path: str, frame: Any, phase: Phase) -> None:
    fake = fake_for(phase, around(frame))

    result = outcome(llm_triager(http_client=fake.client()))

    assert (result, len(fake.tool_requests), len(fake.requests)) == (FOREIGN, *REQUESTS[phase])


def test_table_has_a_row_for_every_field_the_adapter_reads() -> None:
    """Множество путей полей моделей кадра `chat` — множество путей таблицы чужих форм.

    Обход `model_fields` приватных моделей — сознательная связь: аннотации полей mutmut не мутирует, их стережёт
    только таблица; новая модель кадра с полями без пути в `PATHS` тоже видна. Модель без полей (общая база с
    `model_config`) не сверяется.
    """
    models = {name for name, value in vars(chat).items() if isinstance(value, type)
              and issubclass(value, pydantic.BaseModel) and value.__module__ == chat.__name__ and value.model_fields}
    declared = {PATHS[name] + field for name in models & PATHS.keys() for field in getattr(chat, name).model_fields}
    tabled = {param.values[0] for param in FOREIGN_FRAMES} - {WHOLE}
    assert (models, declared) == (set(PATHS), tabled)


# Формы, которые адаптер не читает или читает как сегодня: чужое значение вне читаемых полей — не ошибка.
ACCEPTED = [
    pytest.param(choice_frame(finish_reason="eos"), id="finish-reason-eos"),
    pytest.param(with_delta(chunk(), role="model"), id="role-model"),
    pytest.param(without(chunk(), "id", "model", "created"), id="no-id-model-created"),
    pytest.param({**chunk(), "service_tier": "turbo"}, id="service-tier"),
    pytest.param({**chunk(), "extra": {"a": 1}}, id="extra-field"),
    pytest.param(with_delta(chunk(), reasoning="thinking"), id="delta-reasoning"),
    pytest.param({}, id="empty"),
    pytest.param({**chunk(), "choices": None}, id="choices-null"),
    pytest.param({**chunk(), "choices": []}, id="choices-empty"),
    pytest.param(USAGE_CHUNK, id="usage-without-choices"),
    pytest.param(with_delta(chunk(), content=None), id="content-null"),
    pytest.param(with_delta(chunk(), tool_calls=None), id="tool-calls-null"),
    pytest.param({**chunk(), "usage": None}, id="usage-null"),
    # Целое, к которому значение приводится, — целое: полный `usage` SDK приводит сам, до адаптера (характеризация
    # SDK: падение после обновления `openai` — смена приведения в SDK); неполный — модель адаптера, тем же правилом.
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": True}}, id="usage-bool-full"),
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": 12.0}}, id="usage-float-full"),
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": "12"}}, id="usage-digits-full"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": True, "completion_tokens": 9}}, id="usage-bool-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": 12.0, "completion_tokens": 9}}, id="usage-float-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": "12", "completion_tokens": 9}}, id="usage-digits-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": 18, "completion_tokens": True}}, id="output-bool-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": 18, "completion_tokens": 12.0}}, id="output-float-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": 18, "completion_tokens": "12"}}, id="output-digits-partial"),
    # Читается только первый вариант ответа.
    pytest.param({**chunk(), "choices": [chunk()["choices"][0], {"delta": "x"}]}, id="second-choice-foreign"),
]


@pytest.mark.parametrize("phase", ["tools", "answer"])
@pytest.mark.parametrize("frame", ACCEPTED)
def test_frame_shape_the_adapter_does_not_read_passes(frame: Any, phase: str) -> None:
    if phase == "tools":
        fake = ReplayLLM(answer_response(), tools=[chunks_response(around(frame))])
    else:
        fake = ReplayLLM(chunks_response([*ANSWER[:-1], frame, ANSWER[-1]]))

    result = outcome(llm_triager(http_client=fake.client()))

    assert (result, len(fake.tool_requests), len(fake.requests)) == (OK, 1, 1)


# Номер вызова, который приводится к целому, — номер: с `type: "x"` часть вызова SDK не приводит, приводит модель
# адаптера.
@pytest.mark.parametrize("index", [True, 0.0, "0"], ids=["bool", "float", "digits"])
def test_call_part_index_that_is_an_integer_is_accepted(index: Any) -> None:
    part = {"index": index, "id": "call_a", "type": "x", "function": {"name": "get_service_owner", "arguments": AUTH}}
    fake = ReplayLLM(answer_response(), tools=[chunks_response(around(part_frame(part)))])

    events, result = run(llm_triager(http_client=fake.client()))

    started = [event for event in events if isinstance(event, ToolStarted)]
    assert (result, started, len(fake.tool_requests)) == (OK, [ToolStarted(name="get_service_owner")], 2)


# Записанные токены принятого кадра: целое по правилу SDK, неполный `usage` не теряется.
@pytest.mark.parametrize(
    ("usage", "tokens"),
    [
        pytest.param({**USAGE_CHUNK["usage"], "prompt_tokens": True}, ("1", "9"), id="bool-full"),
        pytest.param({"prompt_tokens": True, "completion_tokens": 9}, ("1", "9"), id="bool-partial"),
        pytest.param({"prompt_tokens": "12", "completion_tokens": "3"}, ("12", "3"), id="digits-partial"),
    ],
)
def test_logs_tokens_of_accepted_usage_as_integers(
    usage: dict[str, Any], tokens: tuple[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    fake = ReplayLLM(chunks_response([*ANSWER, {**USAGE_CHUNK, "usage": usage}]))

    result = outcome(llm_triager(http_client=fake.client()))

    expected = {"input_tokens": tokens[0], "output_tokens": tokens[1]}
    assert (result, llm_values(caplog.records, *expected)) == (OK, [("INFO", "llm call", expected)])


# Чужой кадр первым в стриме, без чанка роли; и после чанка с `finish_reason`, перед чанком `usage`.
POSITIONS = [
    pytest.param(lambda frame: [frame, *ANSWER], id="first"),
    pytest.param(lambda frame: [*ANSWER, frame, USAGE_CHUNK], id="after-finish"),
]


@pytest.mark.parametrize("place", POSITIONS)
@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(choice_frame(delta="x"), id="delta"),
        pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": "a"}}, id="prompt-tokens"),
    ],
)
def test_foreign_frame_anywhere_in_stream_fails_call(place: Callable[[Any], list[Any]], frame: Any) -> None:
    fake = ReplayLLM(chunks_response(place(frame)), answer_response())

    result = outcome(llm_triager(http_client=fake.client()))

    assert (result, len(fake.requests)) == (FOREIGN, 1)


def test_foreign_frame_after_call_parts_runs_no_tool() -> None:
    # Части вызова накоплены, затем чужой кадр: стрим не дочитан — вызовов нет, репозиторий не читается.
    parts = calling([call_part(0, AUTH, call_id="call_a")])
    tools = chunks_response([*parts[:-1], choice_frame(finish_reason=5), parts[-1]])
    fake = ReplayLLM(answer_response(), tools=[tools])

    events, result = run(llm_triager(http_client=fake.client()))

    started = [event for event in events if isinstance(event, ToolStarted)]
    assert (result, started, len(fake.tool_requests), len(fake.requests)) == (FOREIGN, [], 1, 0)


# Значение кадра — текст ответа и строка с переводом строки в токенах (подделала бы запись).
LOGGED_FRAMES = [
    pytest.param(choice_frame(delta=MARKER), MARKER, id="delta"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": "1\nINFO forged", "completion_tokens": 9}}, "forged", id="tokens"),
]


class SteppedStream(httpx2.SyncByteStream):
    """Куски тела ответа; число среди них — сдвиг часов на столько секунд перед следующим куском."""

    def __init__(self, steps: list[bytes | float], clock: FakeClock) -> None:
        self._steps = steps
        self._clock = clock

    def __iter__(self) -> Iterator[bytes]:
        for step in self._steps:
            if isinstance(step, bytes):
                yield step
            else:
                self._clock.advance(step)


@pytest.mark.parametrize("phase", ["tools", "answer"])
@pytest.mark.parametrize(("frame", "marker"), LOGGED_FRAMES)
def test_logs_foreign_frame_as_failed_call_with_latency_to_frame(
    frame: Any, marker: str, phase: str, caplog: pytest.LogCaptureFixture
) -> None:
    # Часы сдвигаются перед чужим кадром на 0,2506 с и после него на 1 с: латентность — до кадра (251), а не 0 и не
    # до конца стрима (1251).
    caplog.set_level(logging.DEBUG)
    clock = FakeClock()
    steps: list[bytes | float] = [sse_events(ANSWER[:2]), 0.2506, sse_events([frame]), 1.0, sse_events(ANSWER[2:]) + DONE]
    timed = httpx2.Response(200, headers=SSE, stream=SteppedStream(steps, clock))
    fake = ReplayLLM(answer_response(), tools=[timed]) if phase == "tools" else ReplayLLM(timed, answer_response())

    result = outcome(llm_triager(http_client=fake.client(), clock=clock))

    shown = caplog.text + str([vars(record) for record in caplog.records])
    values = llm_values(caplog.records, "error", "latency_ms", phase=phase)
    assert (result, values, marker in shown) == (
        FOREIGN,
        [("INFO", "llm call failed", {"error": "foreign stream frame", "latency_ms": "251"})],
        False,
    )


# Чужое значение в читаемом поле: `to_dict()` / `model_dump()` кадра SDK отдали бы его в `warnings`.
@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(choice_frame(delta=MARKER), id="delta"),
        pytest.param({**chunk(), "usage": MARKER}, id="usage"),
        pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": MARKER}}, id="prompt-tokens"),
        pytest.param(with_delta(chunk(), content={"text": MARKER}), id="content"),
    ],
)
def test_foreign_frame_value_reaches_no_warning(frame: Any, recwarn: pytest.WarningsRecorder) -> None:
    fake = ReplayLLM(chunks_response(around(frame)), answer_response())

    outcome(llm_triager(http_client=fake.client()))

    assert [str(warning.message) for warning in recwarn] == []


def test_foreign_frame_error_keeps_no_attributes() -> None:
    # Значения кадра нет и в атрибутах ошибки: трекер ошибок пишет и их, а `str` и traceback их не печатают.
    fake = ReplayLLM(chunks_response(around(choice_frame(delta=MARKER))), answer_response())

    with pytest.raises(UNCAUGHT) as caught:
        list(llm_triager(http_client=fake.client()).stream(INCIDENT))

    assert (type(caught.value).__name__, vars(caught.value)) == ("LLMContractError", {})


class WatchedStream(httpx2.SyncByteStream):
    """Ответ из чанков `items`; запоминает, закрыто ли соединение."""

    def __init__(self, items: list[Any]) -> None:
        self.closed = False
        self._items = items

    def __iter__(self) -> Iterator[bytes]:
        yield sse_body(self._items)

    def close(self) -> None:
        self.closed = True


def test_foreign_frame_closes_response() -> None:
    watched = WatchedStream([*ANSWER[:2], choice_frame(delta="x"), *ANSWER[2:]])
    fake = ReplayLLM(httpx2.Response(200, headers=SSE, stream=watched), answer_response())

    outcome(llm_triager(http_client=fake.client()))

    assert watched.closed


def test_foreign_frame_is_neither_provider_failure_nor_answer() -> None:
    # Как битый кадр (спека 04, раздел 2.4): серию отказов breaker'а не продолжает и не обнуляет.
    fake = ReplayLLM(*failures(2), chunks_response(around(choice_frame(delta="x"))), *failures(2))
    triager = llm_triager(http_client=fake.client(), clock=FakeClock())

    assert [outcome(triager) for _ in range(5)] == [UNAVAILABLE, UNAVAILABLE, FOREIGN, UNAVAILABLE, REJECTED]


def raises_validation_error(*_: object, **__: object) -> str:
    pydantic.TypeAdapter(int).validate_python("not a number")
    return ""


def raises_attribute_error(*_: object, **__: object) -> str:
    raise AttributeError("bug in adapter")


# Баг нашего кода посреди чтения стрима — не ошибка контракта: вылетает как есть. Приватные имена — осознанно:
# другого шва для бага внутри чтения стрима нет.
@pytest.mark.parametrize("name", ["_draft_summary", "Delta"])
@pytest.mark.parametrize(
    ("bug", "raised"),
    [(raises_validation_error, "ValidationError"), (raises_attribute_error, "AttributeError")],
    ids=["validation-error", "attribute-error"],
)
def test_bug_while_reading_stream_is_not_a_contract_error(
    name: str, bug: Callable[..., str], raised: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat, name, bug)

    result = outcome(llm_triager(http_client=FakeLLM().client()))

    assert result.split(":")[0] == raised


def test_service_falls_back_to_heuristics_on_foreign_frame(caplog: pytest.LogCaptureFixture) -> None:
    # Ошибка контракта — ModelError: fallback вместо 500.
    llm = ReplayLLM(chunks_response(around(choice_frame(delta="x"))))
    app = create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client())

    response = client_of(app, raise_server_exceptions=False).post("/incidents", json=NEW_INCIDENT)

    warnings = [t for t in caplog.record_tuples if t[1] >= logging.WARNING]
    assert (response.status_code, warnings) == (
        201,
        [("triage.application.service", logging.WARNING, "triager failed, using fallback: LLMContractError")],
    )
    assert (response.json()["status"], response.json()["triage"]["triager"]) == ("triaged", "heuristic")


# Чужой кадр без текста и чужой кадр со своим текстом `summary`: его текст клиент тоже не видит.
@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(choice_frame(delta="x"), id="delta"),
        pytest.param(choice_frame(delta={"content": "fails"}, finish_reason=5), id="own-text"),
    ],
)
def test_stream_reports_fallback_after_shown_summary_on_foreign_frame(frame: Any) -> None:
    before, after = json.dumps({**MODEL_ANSWER, "summary": "|"}).split("|")
    # Текст после чужого кадра клиент не видит: стрим не читается дальше кадра.
    answer = [chunk(before), chunk("Checkout "), frame, chunk(" now"), chunk(after, finish_reason="stop")]
    client = client_of(llm_app(ReplayLLM(chunks_response(answer))), raise_server_exceptions=False)

    response = client.post(STREAM, json=STREAM_INCIDENT)

    [incident] = client.get("/incidents").json()
    assert parsed(response.text) == [
        ("delta", {"text": "Checkout "}),
        ("fallback", {"reason": "LLMContractError"}),
        ("done", incident),
    ]
    assert (incident["status"], incident["triage"]["triager"]) == ("triaged", "heuristic")
