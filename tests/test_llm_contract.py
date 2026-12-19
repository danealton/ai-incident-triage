"""Ответ провайдера, нарушающий контракт (спека 04, раздел 3.3): отказ модели, `finish_reason`, битый кадр,
ответ не по схеме и validation retry."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pydantic
import pytest
from apps import ExplicitSettings
from llm_fakes import (
    BROKEN_FRAME,
    INVALID_UTF8_FRAME,
    MODEL_ANSWER,
    REFUSAL_TEXT,
    USAGE_CHUNK,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    chunk,
    chunks_response,
    error_event_response,
    refused,
    status_response,
    stopped,
    streamed,
    with_delta,
)
from test_llm import INCIDENT, OFF_SCHEMA
from test_llm_breaker import (
    BROKEN,
    CONTENT_FILTER,
    INVALID_ANSWER,
    LENGTH,
    OK,
    REFUSED,
    outcome,
)

from triage.domain.models import TriageResult, TriagerKind
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.schemas import LLMTriage

ANSWER = streamed(json.dumps(MODEL_ANSWER))


@pytest.mark.parametrize("empty", ["", None], ids=["empty-string", "null"])
def test_empty_refusal_in_every_chunk_is_not_a_refusal(empty: str | None) -> None:
    # OpenAI шлёт `refusal: null` в каждой дельте; пустая строка — тоже не отказ (спека 3.3: «не пуст»).
    fake = ReplayLLM(chunks_response([with_delta(item, refusal=empty) for item in ANSWER]))

    result = LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    assert (result.triager, result.summary) == (TriagerKind.LLM, MODEL_ANSWER["summary"])


# Другие причины остановки — не нарушение контракта: решает разбор ответа (спека 3.3 называет только две).
@pytest.mark.parametrize("reason", ["tool_calls", None], ids=["tool-calls", "none"])
def test_other_finish_reason_leaves_answer_to_parsing(reason: str | None) -> None:
    fake = ReplayLLM(chunks_response([*ANSWER[:-1], chunk(finish_reason=reason)]))

    result = LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    assert (result.triager, result.summary) == (TriagerKind.LLM, MODEL_ANSWER["summary"])


# Ответ, который повтор не исправит (спека 3.3): LLMContractError сразу, без второго запроса.
NOT_RETRIED = [
    pytest.param(stopped("length"), LENGTH, id="length"),
    pytest.param(stopped("content_filter"), CONTENT_FILTER, id="content-filter"),
    # Обычная форма фильтра — без текста: проверка причины идёт до разбора ответа.
    pytest.param(
        [chunk(role="assistant"), chunk(finish_reason="content_filter")], CONTENT_FILTER, id="content-filter-empty"
    ),
    pytest.param(refused(), REFUSED, id="refusal"),
    pytest.param(
        [chunk(role="assistant"), with_delta(chunk(), refusal=REFUSAL_TEXT), chunk(finish_reason="stop")],
        REFUSED,
        id="refusal-without-content",
    ),
    # Отказ по частям, последний чанк без refusal: отказ ищется во всём стриме.
    pytest.param(
        [*ANSWER[:-1], with_delta(chunk(), refusal="I can"), with_delta(chunk(), refusal="'t help"), ANSWER[-1]],
        REFUSED,
        id="refusal-in-two-chunks",
    ),
    # Отказ и причина остановки вместе: отказ проверяется первым (порядок спеки 3.3).
    pytest.param(
        [*ANSWER[:-1], with_delta(chunk(), refusal=REFUSAL_TEXT), chunk(finish_reason="content_filter")],
        REFUSED,
        id="refusal-and-content-filter",
    ),
]


@pytest.mark.parametrize(("items", "error"), NOT_RETRIED)
def test_answer_that_retry_cannot_fix_raises_contract_error_without_retry(
    items: list[dict[str, Any]], error: str
) -> None:
    # Без повтора — страж на validation retry (цикл 4b): второй запрос фейк роняет pytest.fail.
    fake = ReplayLLM(chunks_response(items))

    assert outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())) == error


# Кадр, который не декодируется (спека 3.3): нарушение протокола, а не ответ модели — без validation retry.
BROKEN_FRAMES = [
    pytest.param([], BROKEN_FRAME, id="first"),
    pytest.param(ANSWER[:2], BROKEN_FRAME, id="after-chunks"),
    # Ответ уже полный, но вместо `[DONE]` битый кадр: стрим не дочитан.
    pytest.param([*ANSWER, USAGE_CHUNK], BROKEN_FRAME, id="after-stop-and-usage"),
    # Стрим не дочитан — проверка отказа до него не доходит: битый кадр побеждает.
    pytest.param(refused()[:-1], BROKEN_FRAME, id="after-refusal"),
    pytest.param(ANSWER[:2], INVALID_UTF8_FRAME, id="invalid-utf8"),
]


@pytest.mark.parametrize(("items", "frame"), BROKEN_FRAMES)
def test_broken_stream_frame_raises_contract_error_without_retry(items: list[dict[str, Any]], frame: bytes) -> None:
    fake = ReplayLLM(broken_frame_response(items, frame))

    assert outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())) == BROKEN


# Ответ модели не по схеме (спека 3.3): невалидный JSON в `content` (не битый кадр), значение не из схемы, пустой ответ.
OFF_SCHEMA_ANSWERS = [
    pytest.param(lambda: answer_response("not json"), id="not-json"),
    pytest.param(lambda: answer_response(json.dumps({**MODEL_ANSWER, "category": "databse"})), id="wrong-category"),
    pytest.param(lambda: chunks_response([]), id="empty-stream"),
]


@pytest.mark.parametrize("first", OFF_SCHEMA_ANSWERS)
def test_answer_off_schema_is_retried_once_and_second_answer_is_the_result(first: Callable[[], httpx2.Response]) -> None:
    fake = ReplayLLM(first(), answer_response())

    assert (outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())), len(fake.requests)) == (OK, 2)


# Ответ на границах схемы `LLMTriage` (спека 3.1): одно поле на границе, остальное — из `MODEL_ANSWER`.
BOUNDARY_ANSWERS = [
    pytest.param({"reasoning": "r"}, id="reasoning-1"),
    pytest.param({"reasoning": "r" * 600}, id="reasoning-600"),
    pytest.param({"summary": "s"}, id="summary-1"),
    pytest.param({"summary": "s" * 200}, id="summary-200"),
    pytest.param({"suggested_actions": ["a"]}, id="actions-1"),
    pytest.param({"suggested_actions": ["a"] * 5}, id="actions-5"),
    pytest.param({"suggested_actions": ["a" * 200]}, id="action-200"),
    pytest.param({"confidence": 0}, id="confidence-0"),
    pytest.param({"confidence": 1}, id="confidence-1"),
]


@pytest.mark.parametrize("field", BOUNDARY_ANSWERS)
def test_answer_on_schema_boundary_is_accepted_without_retry(field: dict[str, Any]) -> None:
    # Второй ответ — чтобы суженная граница краснела на утверждении `(OK, 2)`, а не на «нет ответа» фейка.
    fake = ReplayLLM(answer_response(json.dumps({**MODEL_ANSWER, **field})), answer_response())

    assert (outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())), len(fake.requests)) == (OK, 1)


def parsed(text: str) -> Any:
    """JSON из `text` или None: не-JSON в сообщении краснеет на сравнении, а не на исключении."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# Сырые ответы не по схеме — неканонические (пробелы), чтобы нормализацию было видно: JSON с неверной категорией и
# невалидный JSON. Размышление модели — в дельтах `reasoning` (так шлёт Ollama для qwen3): в повтор идёт ровно
# склеенный `content`, без размышления.
RAW_OFF_SCHEMA = [
    pytest.param(json.dumps({**MODEL_ANSWER, "category": "databse"}, separators=(" , ", " : ")), id="wrong-category"),
    pytest.param("not  json", id="not-json"),
]


@pytest.mark.parametrize("raw", RAW_OFF_SCHEMA)
def test_retry_request_repeats_first_and_adds_raw_answer_and_errors_without_input(raw: str) -> None:
    first = [with_delta(item, reasoning="THINKING-MARKER") for item in streamed(raw)]
    fake = ReplayLLM(chunks_response(first), answer_response())
    with pytest.raises(pydantic.ValidationError) as invalid:
        LLMTriage.model_validate_json(raw)
    errors = json.loads(invalid.value.json(include_input=False, include_url=False))

    outcome(LLMTriager(ExplicitSettings(), http_client=fake.client()))

    bodies = [json.loads(request.content) for request in fake.requests]
    original, retry = bodies[0], (bodies[1:] or [{}])[0]
    *repeated, feedback = retry.get("messages", [{}])
    assert (
        {key: value for key, value in retry.items() if key != "messages"},
        repeated,
        (feedback.get("role"), parsed(feedback.get("content", ""))),
    ) == (
        {key: value for key, value in original.items() if key != "messages"},
        [*original["messages"], {"role": "assistant", "content": raw}],
        ("user", errors),
    )


def test_second_answer_off_schema_raises_contract_error_without_third_request() -> None:
    # Третьего запроса нет: ReplayLLM роняет тест на запросе сверх заготовок.
    fake = ReplayLLM(answer_response("not json"), answer_response(OFF_SCHEMA))

    assert outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())) == INVALID_ANSWER


# На попытке 2 — то же, что на первой: ответ, который повтор не исправит, битый кадр, отказ провайдера без ретраев SDK.
SECOND_ATTEMPT_FAILURES = [
    pytest.param(lambda: chunks_response(refused()), REFUSED, id="refusal"),
    pytest.param(lambda: chunks_response(stopped("length")), LENGTH, id="length"),
    pytest.param(lambda: chunks_response(stopped("content_filter")), CONTENT_FILTER, id="content-filter"),
    pytest.param(lambda: broken_frame_response(ANSWER[:2]), BROKEN, id="broken-frame"),
    pytest.param(error_event_response, "APIError", id="error-event"),
    pytest.param(lambda: status_response(401), "AuthenticationError (HTTP 401)", id="401"),
]


@pytest.mark.parametrize(("second", "error"), SECOND_ATTEMPT_FAILURES)
def test_failure_on_second_attempt_raises_its_own_error(second: Callable[[], httpx2.Response], error: str) -> None:
    fake = ReplayLLM(answer_response("not json"), second())

    assert (outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())), len(fake.requests)) == (error, 2)


def test_retry_messages_are_not_shared_with_nested_call_of_another_incident() -> None:
    # Вложенный вызов (другой инцидент) — пока в полёте запрос 1 внешнего: messages повтора — только свои.
    other = INCIDENT.model_copy(update={"title": "Disk full on reports"})
    nested: list[TriageResult] = []
    fake = ReplayLLM(
        answer_response("not json"),
        answer_response(),
        answer_response(),
        on_request={1: lambda: nested.append(triager.triage(other))},
    )
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client())

    result = outcome(triager)

    retry = json.dumps(json.loads(fake.requests[2].content)["messages"]) if len(fake.requests) > 2 else ""
    assert (result, len(nested), INCIDENT.title in retry, other.title in retry) == (OK, 1, True, False)
