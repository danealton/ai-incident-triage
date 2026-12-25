"""Ответ базы знаний на пределах схемы и с незнакомой причиной остановки (спека 06, раздел 5)."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pydantic
import pytest
from llm_fakes import (
    ReplayLLM,
    chunk,
    chunks_response,
    streamed,
)
from test_llm_answer import ANSWER, CHUNKS, QUESTION, answerer, found, reply

from triage.domain.errors import ModelError
from triage.domain.knowledge import GroundedAnswer
from triage.domain.ports import AnswererPort

type Outcome = GroundedAnswer | str
type Reply = Callable[[], httpx2.Response]

CITED: dict[str, Any] = {"chunk_id": "mail#limits", "quote": "the limit"}
def grounded(answer: dict[str, Any]) -> GroundedAnswer:
    return GroundedAnswer.model_validate({key: answer[key] for key in GroundedAnswer.model_fields})


def outcome(port: AnswererPort) -> Outcome:
    """Ответ или класс и текст ошибки; ValidationError — ответ не по схеме вышел наружу."""
    try:
        return port.answer(QUESTION, CHUNKS)
    except (ModelError, pydantic.ValidationError) as error:
        return f"{type(error).__name__}: {error}"


def replayed(*replies: Reply) -> tuple[Outcome, ReplayLLM]:
    fake = ReplayLLM(*(make() for make in replies))
    return outcome(answerer(fake.client())), fake


LONG = "x" * 300


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(ANSWER | {"reasoning": "r"}, id="reasoning-1"),
        pytest.param(ANSWER | {"reasoning": "r" * 600}, id="reasoning-600"),
        pytest.param(ANSWER | {"answer": "a"}, id="answer-1"),
        pytest.param(ANSWER | {"answer": "a" * 1000}, id="answer-1000"),
        pytest.param(ANSWER | {"citations": [CITED] * 5}, id="citations-5"),
        pytest.param(ANSWER | {"citations": [{"chunk_id": "long#a", "quote": LONG}]}, id="quote-300"),
    ],
)
def test_answer_at_the_limits_is_accepted_at_once(answer: dict[str, Any]) -> None:
    fake = ReplayLLM(reply(answer))

    assert answerer(fake.client()).answer(QUESTION, [*CHUNKS, found("long#a", LONG)]) == grounded(answer)


# Верный ответ, который не годится: разбор и цитаты его бы приняли.
FULL = json.dumps(ANSWER)
ITEMS = streamed(FULL)
@pytest.mark.parametrize("reason", ["eos", None], ids=["unknown", "absent"])
def test_other_finish_reason_is_not_an_error(reason: str | None) -> None:
    result, fake = replayed(lambda: chunks_response([*ITEMS[:-1], chunk(finish_reason=reason)]))

    assert (result, len(fake.requests)) == (grounded(ANSWER), 1)
