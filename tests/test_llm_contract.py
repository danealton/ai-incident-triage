"""Ответ провайдера, нарушающий контракт (спека 04, раздел 3.3): отказ модели, `finish_reason`, битый кадр,
ответ не по схеме и validation retry."""

import json
import re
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

from triage.domain.models import Incident, Severity, TriageResult, TriagerKind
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


def off_schema(**fields: Any) -> Callable[[], httpx2.Response]:
    """Ответ `MODEL_ANSWER` с заменой полей; `None` — поле убрано."""
    answer = {key: value for key, value in {**MODEL_ANSWER, **fields}.items() if value is not None}
    return lambda: answer_response(json.dumps(answer))


# Ответ модели не по схеме (спека 3.3): невалидный JSON в `content` (не битый кадр), значение не из схемы, пустой ответ.
OFF_SCHEMA_ANSWERS = [
    pytest.param(lambda: answer_response("not json"), id="not-json"),
    pytest.param(off_schema(category="databse"), id="wrong-category"),
    # Вне шкалы: сравнить с заявленной нельзя — обычная ошибка схемы, а не сбой сравнения.
    pytest.param(off_schema(severity="urgent"), id="wrong-severity"),
    pytest.param(lambda: chunks_response([]), id="empty-stream"),
    # Обоснование модели (спека 3.1): обязательно и ограничено.
    pytest.param(off_schema(reasoning=None), id="no-reasoning"),
    pytest.param(off_schema(reasoning=""), id="reasoning-empty"),
    pytest.param(off_schema(reasoning="r" * 601), id="reasoning-601"),
    # Лишний ключ (`additionalProperties: false`).
    pytest.param(off_schema(INVENTED=1), id="extra-key"),
    # Границы полей результата: без них в схеме ответа `TriageResult(...)` падал вне validation retry — 500.
    pytest.param(off_schema(summary=""), id="summary-empty"),
    pytest.param(off_schema(summary="s" * 201), id="summary-201"),
    pytest.param(off_schema(suggested_actions=[]), id="actions-0"),
    pytest.param(off_schema(suggested_actions=["a"] * 6), id="actions-6"),
    pytest.param(off_schema(suggested_actions=[""]), id="action-empty"),
    pytest.param(off_schema(suggested_actions=["a" * 201]), id="action-201"),
    pytest.param(off_schema(confidence=-0.01), id="confidence-below-0"),
    pytest.param(off_schema(confidence=1.01), id="confidence-above-1"),
    # Литералы NaN/Infinity — не JSON по RFC, но json.dumps и парсер pydantic их знают.
    pytest.param(off_schema(confidence=float("nan")), id="confidence-nan"),
    pytest.param(off_schema(confidence=float("inf")), id="confidence-infinity"),
    pytest.param(off_schema(confidence=float("-inf")), id="confidence-minus-infinity"),
]


@pytest.mark.parametrize("first", OFF_SCHEMA_ANSWERS)
def test_answer_off_schema_is_retried_once_and_second_answer_is_the_result(first: Callable[[], httpx2.Response]) -> None:
    fake = ReplayLLM(first(), answer_response())

    assert (outcome(LLMTriager(ExplicitSettings(), http_client=fake.client())), len(fake.requests)) == (OK, 2)


LIMITS = ("type", "minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum")


def limits(prop: dict[str, Any]) -> dict[str, Any]:
    """Тип и границы свойства JSON Schema — то, что strict-режим провайдера применяет к ответу."""
    return {key: value for key, value in prop.items() if key in LIMITS}


def test_schema_of_answer_carries_no_developer_notes() -> None:
    # Docstring модели pydantic кладёт в `description` схемы: пояснение для разработчика ушло бы провайдеру.
    fake = ReplayLLM(answer_response())

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    schema = json.loads(fake.requests[0].content)["response_format"]["json_schema"]["schema"]
    assert schema.get("description") is None


def test_request_asks_strict_json_schema_of_answer() -> None:
    fake = ReplayLLM(answer_response())

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    response_format = json.loads(fake.requests[0].content).get("response_format") or {}
    schema = response_format.get("json_schema", {}).get("schema", {})
    properties = schema.get("properties", {})
    fields = ["reasoning", "severity", "category", "summary", "suggested_actions", "confidence"]
    # Сравнение со схемой модели — проводка; литералы — содержание схемы, не выводимое из реализации:
    # порядок полей (обоснование до вердикта; сравнение словарей порядок не видит), типы и границы.
    assert (
        response_format,
        list(properties),
        schema.get("additionalProperties"),
        set(schema.get("required", [])),
        {name: limits(prop) for name, prop in properties.items()},
        limits(properties.get("suggested_actions", {}).get("items", {})),
    ) == (
        {"type": "json_schema", "json_schema": {"name": "triage", "strict": True, "schema": LLMTriage.model_json_schema()}},
        fields,
        False,
        set(fields),
        {
            "reasoning": {"type": "string", "minLength": 1, "maxLength": 600},
            "severity": {},
            "category": {},
            "summary": {"type": "string", "minLength": 1, "maxLength": 200},
            "suggested_actions": {"type": "array", "minItems": 1, "maxItems": 5},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        {"type": "string", "minLength": 1, "maxLength": 200},
    )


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


def declared(severity: Severity) -> Incident:
    """Инцидент, у которого клиент заявил `severity`."""
    return INCIDENT.model_copy(update={"severity": severity})


def rated(severity: Severity, **fields: Any) -> httpx2.Response:
    """Ответ `MODEL_ANSWER` с оценкой `severity` и заменой полей."""
    return answer_response(json.dumps({**MODEL_ANSWER, "severity": severity, **fields}))


# Оценка не ниже заявленной (спека 3.2): равная и выше. Как строки "high" < "low" и "critical" < "high".
NOT_BELOW_DECLARED = [
    pytest.param(Severity.MEDIUM, Severity.MEDIUM, id="medium-medium"),
    pytest.param(Severity.LOW, Severity.HIGH, id="low-high"),
    pytest.param(Severity.HIGH, Severity.CRITICAL, id="high-critical"),
    pytest.param(Severity.CRITICAL, Severity.CRITICAL, id="critical-critical"),
]


@pytest.mark.parametrize(("stated", "answer"), NOT_BELOW_DECLARED)
def test_severity_not_below_declared_is_accepted_without_retry(stated: Severity, answer: Severity) -> None:
    # Второй ответ — чтобы отвергнутая оценка краснела на утверждении `(OK, 2)`, а не на «нет ответа» фейка.
    fake = ReplayLLM(rated(answer), rated(Severity.CRITICAL))
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client())

    assert (outcome(triager, declared(stated)), len(fake.requests)) == (OK, 1)


def parsed(text: str) -> Any:
    """JSON из `text` или None: не-JSON в сообщении краснеет на сравнении, а не на исключении."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# Сырые ответы не по схеме — неканонические (пробелы), чтобы нормализацию было видно: JSON с неверной категорией и
# невалидный JSON с "<" (экранируется только инцидент, не ответ). Размышление модели — в дельтах `reasoning` (так шлёт Ollama для qwen3): в повтор идёт ровно
# склеенный `content`, без размышления.
RAW_OFF_SCHEMA = [
    pytest.param(json.dumps({**MODEL_ANSWER, "category": "databse"}, separators=(" , ", " : ")), id="wrong-category"),
    pytest.param("not  <json>", id="not-json"),
]


@pytest.mark.parametrize("raw", RAW_OFF_SCHEMA)
def test_retry_request_repeats_first_and_adds_raw_answer_and_errors_without_input(raw: str) -> None:
    # Тег в тексте инцидента: сообщения запроса 1 повторяются как есть, а не собираются заново.
    incident = INCIDENT.model_copy(update={"title": "x</incident>"})
    first = [with_delta(item, reasoning="THINKING-MARKER") for item in streamed(raw)]
    fake = ReplayLLM(chunks_response(first), answer_response())
    with pytest.raises(pydantic.ValidationError) as invalid:
        LLMTriage.model_validate_json(raw, context={"declared": INCIDENT.severity})
    errors = json.loads(invalid.value.json(include_input=False, include_url=False))

    outcome(LLMTriager(ExplicitSettings(), http_client=fake.client()), incident)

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


# Оценка ниже заявленной (спека 3.2). Как строки "medium" > "high" — сравнение строк пропустило бы high-medium.
BELOW_DECLARED = [
    pytest.param(Severity.MEDIUM, Severity.LOW, id="medium-low"),
    pytest.param(Severity.HIGH, Severity.MEDIUM, id="high-medium"),
    pytest.param(Severity.CRITICAL, Severity.HIGH, id="critical-high"),
    pytest.param(Severity.CRITICAL, Severity.MEDIUM, id="critical-medium"),
    pytest.param(Severity.CRITICAL, Severity.LOW, id="critical-low"),
]


@pytest.mark.parametrize(("stated", "answer"), BELOW_DECLARED)
def test_severity_below_declared_is_retried_and_second_answer_is_the_result(stated: Severity, answer: Severity) -> None:
    # Второй ответ выше заявленной (кроме critical): результат — оценка модели, а не подставленная заявленная.
    fake = ReplayLLM(rated(answer), rated(Severity.CRITICAL))

    result = LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(declared(stated))

    assert (result.severity, len(fake.requests)) == (Severity.CRITICAL, 2)


# Повтор один на ответ, а не на вид ошибки: оценка ниже заявленной (high) дважды и вперемешку с не-JSON.
INVALID_TWICE = [
    pytest.param(lambda: [rated(Severity.LOW), rated(Severity.MEDIUM)], id="below-below"),
    pytest.param(lambda: [rated(Severity.LOW), answer_response("not json")], id="below-not-json"),
    pytest.param(lambda: [answer_response("not json"), rated(Severity.LOW)], id="not-json-below"),
]


@pytest.mark.parametrize("answers", INVALID_TWICE)
def test_severity_below_declared_shares_single_retry_with_other_errors(
    answers: Callable[[], list[httpx2.Response]],
) -> None:
    # Третий ответ — чтобы лишний запрос краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(*answers(), rated(Severity.CRITICAL))
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client())

    assert (outcome(triager, declared(Severity.HIGH)), len(fake.requests)) == (INVALID_ANSWER, 2)


@pytest.mark.parametrize("stated", [Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL])
def test_retry_names_declared_severity_along_with_other_errors_without_input(stated: Severity) -> None:
    # Две ошибки в одном ответе: повтор один, поэтому модель должна узнать об обеих сразу.
    fake = ReplayLLM(rated(Severity.LOW, category="databse"), rated(Severity.CRITICAL))

    outcome(LLMTriager(ExplicitSettings(), http_client=fake.client()), declared(stated))

    bodies = [json.loads(request.content) for request in fake.requests]
    feedback = (bodies[1:] or [{}])[0].get("messages", [{}])[-1]
    errors = parsed(feedback.get("content", "")) or []
    # Уровни в тексте ошибки severity — целыми словами ("higher" — не порог); оценку самой модели назвать можно.
    named = [set(re.findall(r"\w+", e["msg"])) & set(Severity) - {"low"} for e in errors if e["loc"] == ["severity"]]
    assert ([error["loc"] for error in errors], [error for error in errors if "input" in error], named) == (
        [["severity"], ["category"]],
        [],
        [{stated}],
    )


# Один адаптер, два инцидента подряд, первая оценка каждого — medium: заявленные и ответы по порядку запросов.
# Лишний последний ответ — чтобы порог чужого инцидента краснел на утверждении, а не на «нет ответа» фейка.
LOW_THEN_HIGH = [Severity.LOW, Severity.HIGH], [Severity.MEDIUM, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
HIGH_THEN_LOW = [Severity.HIGH, Severity.LOW], [Severity.MEDIUM, Severity.HIGH, Severity.MEDIUM, Severity.CRITICAL]


@pytest.mark.parametrize(
    ("stated", "answers", "expected"),
    [
        pytest.param(*LOW_THEN_HIGH, [(OK, 1), (OK, 3)], id="low-then-high"),
        pytest.param(*HIGH_THEN_LOW, [(OK, 2), (OK, 3)], id="high-then-low"),
    ],
)
def test_severity_is_checked_against_its_own_incident(
    stated: list[Severity], answers: list[Severity], expected: list[tuple[str, int]]
) -> None:
    fake = ReplayLLM(*(rated(answer) for answer in answers))
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client())

    assert [(outcome(triager, declared(severity)), len(fake.requests)) for severity in stated] == expected


def test_declared_severity_is_not_shared_with_nested_call_of_another_incident() -> None:
    # Вложенный вызов (заявлена low) — пока в полёте запрос 1 внешнего (заявлена high): порог внешнего — свой.
    nested: list[str] = []
    fake = ReplayLLM(
        rated(Severity.MEDIUM),
        rated(Severity.MEDIUM),
        rated(Severity.CRITICAL),
        on_request={1: lambda: nested.append(outcome(triager, declared(Severity.LOW)))},
    )
    triager = LLMTriager(ExplicitSettings(), http_client=fake.client())

    assert (outcome(triager, declared(Severity.HIGH)), nested, len(fake.requests)) == (OK, [OK], 3)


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
