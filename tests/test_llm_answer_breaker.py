"""Breaker у триажа и ответа базы знаний — один (спека 06, раздел 5)."""

from collections.abc import Callable

import httpx2
import pytest
from apps import ExplicitSettings
from llm_fakes import (
    FakeClock,
    ReplayLLM,
    broken_frame_response,
    chunks_response,
)
from test_llm_answer import CHUNKS, QUESTION
from test_llm_breaker import (
    BROKEN,
    FAILED,
    OK,
    REJECTED,
    failures,
)
from test_llm_breaker import outcome as triage_outcome

from triage.domain.errors import ModelError
from triage.infrastructure.llm.answerer import LLMAnswerer
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.errors import LLMUnavailableError
from triage.infrastructure.memory import InMemoryIncidentRepository

type Ask = Callable[[], str]


def pair(fake: ReplayLLM, clock: FakeClock) -> tuple[Ask, Ask]:
    """Триаж и вопрос к базе знаний на одном `ChatModel`: исход каждого вызова."""
    chat = ChatModel(ExplicitSettings(), fake.client(), clock)
    triager, answerer = LLMTriager(chat, InMemoryIncidentRepository()), LLMAnswerer(chat)

    def ask() -> str:
        try:
            answerer.answer(QUESTION, CHUNKS)
        except LLMUnavailableError as error:
            return str(error)
        except ModelError as error:
            return f"{type(error).__name__}: {error}"
        return OK

    return lambda: triage_outcome(triager), ask


@pytest.mark.parametrize(
    ("unread", "result"),
    [
        pytest.param(broken_frame_response, BROKEN, id="broken"),
        pytest.param(lambda: chunks_response([{"choices": [{}]}]), "LLMContractError: foreign stream frame", id="foreign"),
    ],
)
def test_unread_answer_neither_resets_nor_counts(unread: Callable[[], httpx2.Response], result: str) -> None:
    fake = ReplayLLM(*failures(2), unread(), *failures(1))
    triage, ask = pair(fake, FakeClock())

    assert [call() for call in (triage, triage, ask, triage, triage)] == [FAILED, FAILED, result, FAILED, REJECTED]


@pytest.mark.parametrize("order", ["qqq", "tqt", "qtq", "ttq"])
def test_failures_of_both_make_one_series(order: str) -> None:
    fake = ReplayLLM(*failures(3))
    triage, ask = pair(fake, FakeClock())

    assert [(triage if call == "t" else ask)() for call in f"{order}t"] == [FAILED] * 3 + [REJECTED]
    assert len(fake.requests) == 3
