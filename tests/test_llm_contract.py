"""Ответ провайдера, нарушающий контракт (спека 04, раздел 3.3): отказ модели, `finish_reason`, битый кадр."""

import json
from typing import Any

import pytest
from apps import ExplicitSettings
from llm_fakes import (
    BROKEN_FRAME,
    INVALID_UTF8_FRAME,
    MODEL_ANSWER,
    REFUSAL_TEXT,
    USAGE_CHUNK,
    ReplayLLM,
    broken_frame_response,
    chunk,
    chunks_response,
    refused,
    stopped,
    streamed,
    with_delta,
)
from test_llm import INCIDENT
from test_llm_breaker import BROKEN, CONTENT_FILTER, LENGTH, REFUSED, outcome

from triage.domain.models import TriagerKind
from triage.infrastructure.llm.client import LLMTriager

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
