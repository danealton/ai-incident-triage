"""Ответ провайдера, нарушающий контракт (спека 04, раздел 3.3): отказ модели и `finish_reason`."""

import json

import pytest
from apps import ExplicitSettings
from llm_fakes import (
    MODEL_ANSWER,
    ReplayLLM,
    chunk,
    chunks_response,
    streamed,
    with_delta,
)
from test_llm import INCIDENT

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
