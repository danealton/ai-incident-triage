"""Запись `triage.llm` о вызове модели (спека 04, раздел 2.3): поля, формы `usage`, latency, LLM02."""

import contextlib
import json
import logging
import sys
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx2
import pytest
from apps import ExplicitSettings
from llm_fakes import (
    BODY_MARKER,
    BROKEN_FRAME,
    ERROR_BODY,
    INVALID_UTF8_FRAME,
    MODEL_ANSWER,
    REFUSAL_TEXT,
    USAGE_CHUNK,
    FailingLLM,
    Failure,
    FakeClock,
    FakeLLM,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    chunk,
    chunks_response,
    refused,
    sse_body,
    stopped,
    streamed,
    timed_response,
)
from llm_records import fields, llm_values
from pydantic import Secret
from test_llm import ADAPTER_FAILURES, CONFIGURED_KEY, INCIDENT, OFF_SCHEMA, UNCAUGHT
from test_llm_breaker import BROKEN, INVALID_ANSWER, LENGTH, REFUSED, outcome

from triage.domain.errors import TriagerError
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.errors import LLMUnavailableError

ANSWER = streamed(json.dumps(MODEL_ANSWER))
USAGE = USAGE_CHUNK["usage"]
CALL = "llm call incident_id=inc-7f3a9c model=qwen3:8b"
SUCCESS = f"{CALL} phase=answer attempt=1 finish_reason='stop'"
# Фаза инструментов до ответа: фейк отвечает без вызовов и без `usage`.
NO_TOOLS = f"{CALL} phase=tools round=1 finish_reason='stop' latency_ms=0 input_tokens=None output_tokens=None"


def llm_records(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """Записи логгера `triage.llm`: уровень и текст после подстановки аргументов — для точных строк."""
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "triage.llm"]


# Разбор записи: значения с пробелами и закрытый список ключей в порядке вывода.
@pytest.mark.parametrize(
    ("message", "kind", "values"),
    [
        pytest.param(
            "llm call failed incident_id=i model=m phase=tools round=2 error=broken stream frame latency_ms=3",
            "llm call failed",
            {
                "incident_id": "i",
                "model": "m",
                "phase": "tools",
                "round": "2",
                "error": "broken stream frame",
                "latency_ms": "3",
            },
            id="failed-frame",
        ),
        pytest.param(
            "llm call failed incident_id=i model=m phase=answer attempt=1 error=InternalServerError (HTTP 503) latency_ms=3",
            "llm call failed",
            {
                "incident_id": "i",
                "model": "m",
                "phase": "answer",
                "attempt": "1",
                "error": "InternalServerError (HTTP 503)",
                "latency_ms": "3",
            },
            id="failed-status",
        ),
        pytest.param(
            "llm call rejected incident_id=i model=m error=circuit open",
            "llm call rejected",
            {"incident_id": "i", "model": "m", "error": "circuit open"},
            id="rejected",
        ),
    ],
)
def test_fields_splits_values_with_spaces(message: str, kind: str, values: dict[str, str]) -> None:
    assert fields(message) == (kind, values)


@pytest.mark.parametrize(
    "message",
    [
        "llm call rejected incident_id=i model=m error=circuit open extra=1",
        "llm call rejected model=m incident_id=i error=circuit open",
        "llm call rejected incident_id=i model=m",
        "llm call refused incident_id=i model=m error=circuit open",
        "llm call failed incident_id=i model=m phase=tools attempt=1 error=e latency_ms=3",
        "llm call failed incident_id=i model=m attempt=1 error=e latency_ms=3",
    ],
    ids=["extra-key", "swapped-keys", "missing-key", "unknown-kind", "attempt-in-tools", "no-phase"],
)
def test_fields_rejects_record_outside_closed_list(message: str) -> None:
    with pytest.raises(AssertionError):
        fields(message)


@pytest.fixture
def caplog_llm(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """INFO `triage.llm` доходит до `caplog`: по умолчанию корневой уровень — WARNING."""
    caplog.set_level(logging.INFO, logger="triage.llm")
    return caplog


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleep_on_clock(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Паузы ретраев SDK (`time.sleep`) сдвигают поддельные часы, а не ждут."""
    monkeypatch.setattr(time, "sleep", clock.advance)
    return clock


def triaged(fake: ReplayLLM, clock: FakeClock) -> None:
    LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock).triage(INCIDENT)


def test_logs_successful_call_with_model_finish_reason_latency_and_tokens(
    clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    fake = ReplayLLM(timed_response([*ANSWER, USAGE_CHUNK], clock, 2.5))

    triaged(fake, clock)

    assert llm_records(caplog_llm) == [
        ("INFO", NO_TOOLS),
        ("INFO", f"{SUCCESS} latency_ms=2500 input_tokens=18 output_tokens=9")
    ]


def with_usage(item: dict[str, Any], usage: dict[str, Any] | None) -> dict[str, Any]:
    return {**item, "usage": usage}


def cumulative(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`usage` в каждом чанке, растёт к концу; в последнем — итог 18 / 9."""
    last = len(items) - 1
    return [
        with_usage(item, {"prompt_tokens": 18, "completion_tokens": 9 - (last - i), "total_tokens": 27 - (last - i)})
        for i, item in enumerate(items)
    ]


# Формы usage у провайдеров; триаж успешен везде, текст собран целиком.
USAGE_FORMS = [
    pytest.param([*ANSWER, USAGE_CHUNK], "18", "9", id="separate-chunk-ollama"),
    pytest.param(
        [*(with_usage(item, None) for item in ANSWER), USAGE_CHUNK], "18", "9", id="null-then-separate-cloud"
    ),
    pytest.param([*ANSWER[:-1], with_usage(ANSWER[-1], USAGE)], "18", "9", id="in-last-chunk-with-choices"),
    pytest.param(cumulative(ANSWER), "18", "9", id="cumulative-takes-last"),
    pytest.param(ANSWER, "None", "None", id="not-sent"),
    pytest.param([*ANSWER, with_usage(USAGE_CHUNK, {})], "None", "None", id="empty"),
    # Служебный чанк без choices в начале: чтение стрима на нём не останавливается.
    pytest.param(
        [{**USAGE_CHUNK, "usage": None}, *ANSWER, USAGE_CHUNK], "18", "9", id="chunk-without-choices-first"
    ),
]


@pytest.mark.parametrize(("items", "input_tokens", "output_tokens"), USAGE_FORMS)
def test_logs_tokens_from_last_usage_in_stream(
    items: list[dict[str, Any]],
    input_tokens: str,
    output_tokens: str,
    clock: FakeClock,
    caplog_llm: pytest.LogCaptureFixture,
) -> None:
    fake = ReplayLLM(chunks_response(items))

    triaged(fake, clock)

    assert llm_values(caplog_llm.records, "input_tokens", "output_tokens") == [
        ("INFO", "llm call", {"input_tokens": input_tokens, "output_tokens": output_tokens})
    ]


# Отказ после ретраев SDK: одна запись на вызов; часы сдвигаются фейком перед каждым отказом на 0,2506 с
# (дробные миллисекунды: int вместо round в ветке отказа даст 751 / 250), паузы ретраев не идут (no_retry_sleep).
FAILURES = [
    pytest.param(503, "InternalServerError (HTTP 503)", 752, id="503"),
    pytest.param(httpx2.ConnectError, "APIConnectionError", 752, id="connect"),
    pytest.param("error-event", "APIError", 251, id="error-event"),
    pytest.param("midstream-drop", "APIConnectionError", 251, id="midstream-drop"),
]


@pytest.mark.parametrize(("failure", "error", "latency_ms"), FAILURES)
def test_logs_failed_call_once_with_error_and_latency(
    failure: Failure,
    error: str,
    latency_ms: int,
    clock: FakeClock,
    failing_llm: type[FailingLLM],
    caplog_llm: pytest.LogCaptureFixture,
) -> None:
    fake = failing_llm(failure, clock=clock, seconds=0.2506)
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock)

    with pytest.raises(LLMUnavailableError):
        triager.triage(INCIDENT)

    assert llm_records(caplog_llm) == [
        ("INFO", f"llm call failed incident_id=inc-7f3a9c model=qwen3:8b phase=tools round=1 error={error} latency_ms={latency_ms}")
    ]


class ExcInfoAtEmit(logging.Handler):
    """Запоминает исключение, которое обрабатывается в момент записи, и `exc_info` записи: их видит handler трекера."""

    def __init__(self) -> None:
        super().__init__()
        self.handled: list[tuple[type[BaseException] | None, object]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.handled.append((sys.exc_info()[0], record.exc_info))


# LLM02: запись внутри `except` или с `exc_info` — handler трекера достал бы исключение SDK с телом или кадром.
@pytest.mark.parametrize(("client", "error_class"), ADAPTER_FAILURES)
def test_logs_failed_call_with_no_exception_being_handled(
    client: Callable[[], httpx2.Client],
    error_class: type[TriagerError],
    no_retry_sleep: None,
    caplog_llm: pytest.LogCaptureFixture,
) -> None:
    handler = ExcInfoAtEmit()
    llm_logger = logging.getLogger("triage.llm")
    llm_logger.addHandler(handler)
    try:
        # Исключения без перехвата адаптером — только для красноты на сравнении; класс сверяет тест цепочки.
        with pytest.raises(UNCAUGHT):
            LLMTriager(ExplicitSettings(), http_client=client()).triage(INCIDENT)
    finally:
        llm_logger.removeHandler(handler)

    # Множество: записей на вызов бывает больше одной; их число — в тестах значений и точных строк.
    assert set(handler.handled) == {(None, None)}


def test_escapes_provider_values_so_they_cannot_forge_log_lines(
    clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    # SDK стрим не валидирует: строки с переводом строки доходят до адаптера как есть (журнал спеки).
    forged_usage = {"prompt_tokens": "12\nFORGED", "completion_tokens": "9\nFORGED", "total_tokens": 21}
    items = [*ANSWER[:-1], chunk(finish_reason="stop\nFORGED"), with_usage(USAGE_CHUNK, forged_usage)]

    triaged(ReplayLLM(chunks_response(items)), clock)

    forged = {"finish_reason": "'stop\\nFORGED'", "input_tokens": "'12\\nFORGED'", "output_tokens": "'9\\nFORGED'"}
    assert llm_values(caplog_llm.records, *forged) == [("INFO", "llm call", forged)]


def test_latency_includes_retries_and_sdk_pauses(
    sleep_on_clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    # retry-after-ms SDK выжидает ровно, без джиттера (журнал спеки): 0,5 с паузы + 2,0 с ответа.
    clock = sleep_on_clock
    fake = ReplayLLM(
        httpx2.Response(503, headers={"retry-after-ms": "500"}, json=ERROR_BODY),
        timed_response([*ANSWER, USAGE_CHUNK], clock, 2.0),
    )

    triaged(fake, clock)

    assert (llm_values(caplog_llm.records, "latency_ms"), len(fake.requests)) == (
        [("INFO", "llm call", {"latency_ms": "2500"})],
        2,
    )


# Ни ключа, ни инцидента, ни ответа модели, ни тела отказа — ни в одной записи ни одного логгера (LLM02).
FORBIDDEN = {
    "key": CONFIGURED_KEY,
    "title": INCIDENT.title,
    "description": INCIDENT.description,
    "reasoning": MODEL_ANSWER["reasoning"],
    "summary": MODEL_ANSWER["summary"],
    "body": BODY_MARKER,
    "refusal": REFUSAL_TEXT,
}


# Успех, отказ модели (ответ с refusal), ответ не по схеме дважды, текст модели в фазе инструментов, битые кадры после чанков ответа и отказы провайдера.
@pytest.mark.parametrize(
    "failure",
    [None, "refusal", "invalid-twice", "tools-text", "broken-frame", "invalid-utf8", 503, "error-event", "midstream-drop"],
    ids=str,
)
def test_no_log_record_carries_key_incident_answer_or_provider_body(
    failure: Failure | Literal["refusal", "invalid-twice", "tools-text", "broken-frame", "invalid-utf8"] | None,
    failing_llm: type[FailingLLM],
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake: FakeLLM | ReplayLLM | FailingLLM
    match failure:
        case None:
            fake = FakeLLM()
        case "refusal":
            fake = ReplayLLM(chunks_response(refused()))
        case "invalid-twice":
            fake = ReplayLLM(answer_response(OFF_SCHEMA), answer_response(OFF_SCHEMA))
        case "tools-text":
            fake = ReplayLLM(answer_response("{}"), answer_response("{}"), tools=[answer_response()])
        case "broken-frame":
            fake = ReplayLLM(broken_frame_response(ANSWER[:2]))
        case "invalid-utf8":
            fake = ReplayLLM(broken_frame_response(ANSWER[:2], INVALID_UTF8_FRAME))
        case _:
            fake = failing_llm(failure)
    triager = LLMTriager(ExplicitSettings(llm_api_key=Secret(CONFIGURED_KEY)), http_client=fake.client())

    # Исключения без перехвата адаптером — чтобы тест краснел на предусловии, а не на исключении.
    with caplog.at_level(logging.DEBUG), contextlib.suppress(*UNCAUGHT):
        triager.triage(INCIDENT)

    messages = [record.getMessage() for record in caplog.records]
    leaked = [name for name, text in FORBIDDEN.items() if any(text in message for message in messages)]
    # Предусловие: запись адаптера есть, иначе проверять нечего.
    has_llm_record = any(record.name == "triage.llm" for record in caplog.records)
    assert (has_llm_record, leaked) == (True, [])


def test_logs_call_before_rejecting_truncated_answer(clock: FakeClock, caplog_llm: pytest.LogCaptureFixture) -> None:
    # Вызов модели удался, ответ обрезан лимитом: запись есть, затем ошибка контракта — до разбора ответа.
    truncated = [*stopped("length", json.dumps(MODEL_ANSWER)[:40]), USAGE_CHUNK]
    triager = LLMTriager(ExplicitSettings(), http_client=ReplayLLM(chunks_response(truncated)).client(), clock=clock)

    assert (outcome(triager), llm_values(caplog_llm.records, "finish_reason")) == (
        LENGTH,
        [("INFO", "llm call", {"finish_reason": "'length'"})],
    )


def test_logs_call_before_rejecting_refusal(clock: FakeClock, caplog_llm: pytest.LogCaptureFixture) -> None:
    # Отказ модели — тоже ответ: запись успеха есть, затем ошибка контракта.
    triager = LLMTriager(
        ExplicitSettings(), http_client=ReplayLLM(chunks_response([*refused(), USAGE_CHUNK])).client(), clock=clock
    )

    assert (outcome(triager), llm_values(caplog_llm.records, "finish_reason")) == (
        REFUSED,
        [("INFO", "llm call", {"finish_reason": "'stop'"})],
    )


@pytest.mark.parametrize("frame", [BROKEN_FRAME, INVALID_UTF8_FRAME], ids=["broken-json", "invalid-utf8"])
def test_logs_broken_frame_as_failed_call_with_latency_to_frame(
    frame: bytes, clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    # Часы сдвигаются перед битым кадром на 0,2506 с: латентность — до кадра, округлением (int дал бы 250).
    fake = ReplayLLM(timed_response(ANSWER[:2], clock, 0.2506, tail=frame))
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock)

    result = outcome(triager)

    # Записи две: фаза инструментов и ответ.
    no_exc_info = [r.exc_info is None for r in caplog_llm.records if r.name == "triage.llm"]
    assert (result, llm_values(caplog_llm.records, "error", "latency_ms"), no_exc_info) == (
        BROKEN,
        [("INFO", "llm call failed", {"error": "broken stream frame", "latency_ms": "251"})],
        [True, True],
    )


def test_logs_each_call_with_empty_stream_before_validating_answer(
    clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    # Провайдер закрыл стрим без единого чанка — дважды: вызовы были, значений нет (мутационный прогон цикла 4a2).
    fake = ReplayLLM(chunks_response([]), chunks_response([]))
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock)

    result = outcome(triager)

    empty = {"finish_reason": "None", "input_tokens": "None", "output_tokens": "None"}
    assert (result, llm_values(caplog_llm.records, "attempt", *empty)) == (
        INVALID_ANSWER,
        [("INFO", "llm call", {"attempt": "1", **empty}), ("INFO", "llm call", {"attempt": "2", **empty})],
    )


def usage_chunk(input_tokens: int, output_tokens: int) -> dict[str, Any]:
    usage = {"prompt_tokens": input_tokens, "completion_tokens": output_tokens, "total_tokens": input_tokens + output_tokens}
    return {**USAGE_CHUNK, "usage": usage}


# Попытка 2 — успех, остановка по лимиту или пустой стрим: у каждой записи — номер, латентность, причина и токены
# своей попытки; значения попытки 1 в запись попытки 2 не переходят.
@pytest.mark.parametrize(
    ("second", "second_values", "result"),
    [
        pytest.param([*ANSWER, usage_chunk(30, 40)], ["'stop'", "30", "40"], "ok", id="success"),
        pytest.param([*stopped("length"), usage_chunk(30, 40)], ["'length'", "30", "40"], LENGTH, id="length"),
        pytest.param([], ["None", "None", "None"], INVALID_ANSWER, id="empty"),
    ],
)
def test_logs_each_attempt_with_its_own_number_latency_and_tokens(
    second: list[dict[str, Any]],
    second_values: list[str],
    result: str,
    clock: FakeClock,
    caplog_llm: pytest.LogCaptureFixture,
) -> None:
    fake = ReplayLLM(
        timed_response([*streamed("not json"), usage_chunk(10, 20)], clock, 2.5),
        timed_response(second, clock, 1.0),
    )
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock)

    triaged_with = outcome(triager)

    keys = ("attempt", "latency_ms", "finish_reason", "input_tokens", "output_tokens")
    assert (triaged_with, llm_values(caplog_llm.records, *keys)) == (
        result,
        [
            ("INFO", "llm call", dict(zip(keys, ["1", "2500", "'stop'", "10", "20"], strict=True))),
            ("INFO", "llm call", dict(zip(keys, ["2", "1000", *second_values], strict=True))),
        ],
    )


def test_logs_failure_on_second_attempt_with_its_number_and_latency(
    clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    # Событие ошибки в стриме попытки 2 — после сдвига часов на 1 с: латентность от начала своей попытки.
    fake = ReplayLLM(
        timed_response(streamed("not json"), clock, 2.5),
        timed_response([], clock, 1.0, tail=sse_body([ERROR_BODY])),
    )

    result = outcome(LLMTriager(ExplicitSettings(), http_client=fake.client(), clock=clock))

    assert (result, llm_values(caplog_llm.records, "attempt", "error", "latency_ms")) == (
        "APIError",
        [
            ("INFO", "llm call", {"attempt": "1", "latency_ms": "2500"}),
            ("INFO", "llm call failed", {"attempt": "2", "error": "APIError", "latency_ms": "1000"}),
        ],
    )


@pytest.mark.parametrize(
    ("seconds", "latency_ms"), [(0.0016, 2), (0.0014, 1)], ids=["round-not-int", "round-not-ceil"]
)
def test_rounds_latency_to_nearest_millisecond(
    seconds: float, latency_ms: int, clock: FakeClock, caplog_llm: pytest.LogCaptureFixture
) -> None:
    fake = ReplayLLM(timed_response([*ANSWER, USAGE_CHUNK], clock, seconds))

    triaged(fake, clock)

    assert llm_values(caplog_llm.records, "latency_ms") == [("INFO", "llm call", {"latency_ms": str(latency_ms)})]
