"""Breaker у триажа и ответа базы знаний — один (спека 06, раздел 5)."""

from collections.abc import Callable

import httpx2
import pytest
from apps import ExplicitSettings
from llm_fakes import (
    FakeClock,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    chunks_response,
    error_event_response,
    refused,
    stopped,
)
from llm_records import llm_values
from test_llm_answer import ANSWER, CHUNKS, NO_ANSWER, QUESTION, reply
from test_llm_breaker import (
    BROKEN,
    CONTENT_FILTER,
    FAILED,
    INVALID_ANSWER,
    LENGTH,
    OK,
    REFUSED,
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


def test_failures_of_triage_reject_question_without_request(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    fake = ReplayLLM(*failures(3))
    triage, ask = pair(fake, FakeClock())

    assert [triage(), triage(), triage(), ask(), ask()] == [FAILED, FAILED, FAILED, REJECTED, REJECTED]
    assert (len(fake.requests), len(fake.tool_requests)) == (3, 3)
    chunk_ids = "pg-pool#recovery.2,api-gateway#symptoms,mail#limits"
    rejected = ("INFO", "llm call rejected", {"chunk_ids": chunk_ids, "error": REJECTED})
    assert llm_values(caplog.records, "chunk_ids", "error")[-2:] == [rejected, rejected]


# Ответы модели на один вопрос: провайдер работает, даже если ответ негоден.
ANSWERS = [
    pytest.param(lambda: [reply(ANSWER)], OK, id="answer"),
    pytest.param(lambda: [reply(NO_ANSWER)], OK, id="insufficient-evidence"),
    pytest.param(lambda: [answer_response("not json")] * 2, INVALID_ANSWER, id="off-schema"),
    pytest.param(lambda: [reply(ANSWER | {"citations": []})] * 2, INVALID_ANSWER, id="ungrounded"),
    pytest.param(lambda: [chunks_response(refused())], REFUSED, id="refusal"),
    pytest.param(lambda: [chunks_response(stopped("length"))], LENGTH, id="length"),
    pytest.param(lambda: [chunks_response(stopped("content_filter"))], CONTENT_FILTER, id="content-filter"),
]


@pytest.mark.parametrize(("answers", "result"), ANSWERS)
def test_answer_to_question_resets_failures_of_triage(answers: Callable[[], list[httpx2.Response]], result: str) -> None:
    fake = ReplayLLM(*failures(2), *answers(), *failures(3))
    triage, ask = pair(fake, FakeClock())

    calls = [triage, triage, ask, triage, triage, triage, triage]
    assert [call() for call in calls] == [FAILED, FAILED, result, FAILED, FAILED, FAILED, REJECTED]


def test_first_answer_resets_failures_even_if_the_repeated_request_fails() -> None:
    # Отказ на повторе — первый в новой серии.
    fake = ReplayLLM(*failures(2), answer_response("not json"), error_event_response(), *failures(2))
    triage, ask = pair(fake, FakeClock())

    assert [call() for call in (triage, triage, ask, triage, triage, triage)] == [FAILED] * 5 + [REJECTED]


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


def test_question_is_the_probe_for_both() -> None:
    clock = FakeClock()
    during: list[str] = []
    fake = ReplayLLM(
        *failures(3),
        reply(ANSWER),
        answer_response(),
        on_request={4: lambda: during.extend([triage(), ask()])},
    )
    triage, ask = pair(fake, clock)
    opened = [triage(), triage(), triage(), triage()]
    clock.advance(29.999)
    before = ask()
    clock.advance(0.001)

    # Проба одна: пока её исход неизвестен, остальные вызовы отклонены.
    assert (opened, before) == ([FAILED, FAILED, FAILED, REJECTED], REJECTED)
    assert ([ask(), triage()], during) == ([OK, OK], [REJECTED, REJECTED])


@pytest.mark.parametrize(
    ("repeated", "result"),
    [
        pytest.param(lambda: reply(ANSWER), OK, id="answer"),
        pytest.param(lambda: answer_response("not json"), INVALID_ANSWER, id="off-schema"),
        pytest.param(lambda: chunks_response(refused()), REFUSED, id="refusal"),
    ],
)
def test_repeated_answer_resets_failures_too(repeated: Callable[[], httpx2.Response], result: str) -> None:
    during: list[str] = []
    # Ответы — в порядке запросов: два отказа триажа приходят, пока повтор вопроса в полёте.
    fake = ReplayLLM(
        answer_response("not json"),
        repeated(),
        *failures(5),
        on_request={2: lambda: during.extend([triage(), triage()])},
    )
    triage, ask = pair(fake, FakeClock())

    assert ([ask(), triage(), triage(), triage(), triage()], during) == (
        [result, FAILED, FAILED, FAILED, REJECTED],
        [FAILED] * 2,
    )
