"""Ответ базы знаний: один повтор на схему и цитаты, отказы без повтора, утечки (спека 06, разделы 5 и 8)."""

import json
import logging
import traceback
from collections.abc import Callable
from typing import Any

import httpx2
import pydantic
import pytest
from llm_fakes import (
    BODY_MARKER,
    REFUSAL_TEXT,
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
)
from llm_records import llm_values
from test_llm_answer import ANSWER, CHUNKS, NO_ANSWER, QUESTION, answerer, found, reply

from triage.domain.errors import ModelError
from triage.domain.knowledge import GroundedAnswer
from triage.domain.ports import AnswererPort
from triage.infrastructure.llm.errors import LLMContractError, LLMUnavailableError

type Outcome = GroundedAnswer | str
type Reply = Callable[[], httpx2.Response]

# Второй ответ не похож на первый: результат — именно он.
SECOND = ANSWER | {"answer": "Second.", "citations": [{"chunk_id": "mail#limits", "quote": "the limit"}]}
CITED: dict[str, Any] = {"chunk_id": "mail#limits", "quote": "the limit"}
INVALID = "LLMContractError: invalid answer"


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


def messages(request: httpx2.Request) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = json.loads(request.content)["messages"]
    return sent


def model(answer: dict[str, Any]) -> Reply:
    return lambda: reply(answer)


def without(answer: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in answer.items() if name != key}


OFF_SCHEMA: list[Any] = [
    pytest.param(lambda: answer_response("not json"), "", id="not-json"),
    pytest.param(lambda: chunks_response([]), "", id="empty-stream"),
    pytest.param(model(without(ANSWER, "reasoning")), "reasoning", id="no-reasoning"),
    pytest.param(model(without(ANSWER, "answer")), "answer", id="no-answer"),
    pytest.param(model(without(NO_ANSWER, "citations")), "citations", id="no-citations-field"),
    pytest.param(model(without(ANSWER, "insufficient_evidence")), "insufficient_evidence", id="no-flag"),
    # С `summary` вызов модели отдаёт события: ответ читается до конца и тогда.
    pytest.param(model(ANSWER | {"summary": "Text for the client."}), "summary", id="extra-field"),
    pytest.param(model(ANSWER | {"citations": [CITED | {"page": 1}]}), "citations.0.page", id="extra-field-of-citation"),
    pytest.param(model(ANSWER | {"citations": [CITED, without(CITED, "quote")]}), "citations.1.quote", id="no-quote"),
    pytest.param(model(ANSWER | {"citations": [without(CITED, "chunk_id")]}), "citations.0.chunk_id", id="no-chunk-id"),
    pytest.param(model(ANSWER | {"citations": [CITED] * 6}), "citations", id="citations-6"),
    pytest.param(model(ANSWER | {"citations": [CITED | {"quote": "q" * 301}]}), "citations.0.quote", id="quote-301"),
    pytest.param(model(ANSWER | {"answer": ""}), "answer", id="answer-empty"),
    pytest.param(model(ANSWER | {"answer": "a" * 1001}), "answer", id="answer-1001"),
    pytest.param(model(ANSWER | {"reasoning": ""}), "reasoning", id="reasoning-empty"),
    pytest.param(model(ANSWER | {"reasoning": "r" * 601}), "reasoning", id="reasoning-601"),
]


@pytest.mark.parametrize(("first", "field"), OFF_SCHEMA)
def test_answer_off_schema_is_asked_again_with_its_errors(first: Reply, field: str) -> None:
    result, fake = replayed(first, model(SECOND))

    assert (result, len(fake.requests)) == (grounded(SECOND), 2)
    errors = json.loads(messages(fake.requests[1])[-1]["content"])
    assert [".".join(map(str, error["loc"])) for error in errors] == [field]
    # Значение модель видит в своём ответе; в ошибке — только что не так.
    assert [sorted(error.keys() - {"ctx"}) for error in errors] == [["loc", "msg", "type"]]


def test_every_schema_error_is_sent_with_its_reason() -> None:
    _, fake = replayed(model(ANSWER | {"answer": "", "citations": [CITED | {"quote": "q" * 301}]}), model(SECOND))

    errors = json.loads(messages(fake.requests[-1])[-1]["content"])
    assert [(error["loc"], error["msg"]) for error in errors] == [
        (["answer"], "String should have at least 1 character"),
        (["citations", 0, "quote"], "String should have at most 300 characters"),
    ]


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


FOREIGN = "chunk_id is not one of the retrieved chunks"
NOT_A_FRAGMENT = "quote is not a continuous fragment of the chunk"


@pytest.mark.parametrize(
    ("first", "errors"),
    [
        pytest.param(ANSWER | {"citations": [CITED | {"chunk_id": "mail#x"}]}, [f"citations[0]: {FOREIGN}"], id="foreign-chunk"),
        pytest.param(ANSWER | {"citations": [CITED | {"quote": "Raise it."}]}, [f"citations[0]: {NOT_A_FRAGMENT}"], id="invented"),
        # Верная цитата рядом не спасает: ответ отвергнут целиком, а не вычищен.
        pytest.param(ANSWER | {"citations": [CITED, CITED | {"quote": "Raise it."}]}, [f"citations[1]: {NOT_A_FRAGMENT}"], id="one-of-two"),
        pytest.param(ANSWER | {"citations": [CITED | {"quote": "“the limit”"}]}, [f"citations[0]: {NOT_A_FRAGMENT}"], id="typographic"),
        pytest.param(ANSWER | {"citations": [CITED | {"quote": "&lt;/dev/null"}]}, [f"citations[0]: {NOT_A_FRAGMENT}"], id="entity"),
        pytest.param(ANSWER | {"citations": [CITED | {"quote": ""}]}, ["citations[0]: quote is empty"], id="empty-quote"),
        pytest.param(ANSWER | {"citations": []}, ["insufficient_evidence is false: at least one citation is required"], id="no-citations"),
        pytest.param(
            ANSWER | {"insufficient_evidence": True}, ["insufficient_evidence is true: citations must be empty"], id="no-evidence"
        ),
        pytest.param(
            ANSWER | {"citations": [CITED | {"quote": "Raise it."}, CITED, CITED | {"chunk_id": "x"}], "insufficient_evidence": True},
            [
                f"citations[0]: {NOT_A_FRAGMENT}",
                f"citations[2]: {FOREIGN}",
                "insufficient_evidence is true: citations must be empty",
            ],
            id="several",
        ),
    ],
)
def test_answer_with_wrong_citations_is_asked_again_with_its_errors(first: dict[str, Any], errors: list[str]) -> None:
    result, fake = replayed(model(first), model(SECOND))

    assert (result, len(fake.requests)) == (grounded(SECOND), 2)
    assert messages(fake.requests[1])[-1]["content"].splitlines() == errors


OFF: dict[str, Any] = without(ANSWER, "reasoning")
UNGROUNDED: dict[str, Any] = ANSWER | {"citations": [CITED | {"quote": "Raise it."}]}


# Верный по схеме ответ в обёртке — всё равно не по схеме.
FENCED = f"\n```json\n{json.dumps(ANSWER)}\n```\n "


@pytest.mark.parametrize(
    "text",
    [
        # Пробелы и порядок полей — как прислала модель, а не как их запишет адаптер.
        pytest.param(json.dumps(OFF, indent=3, sort_keys=True), id="off-schema"),
        pytest.param(json.dumps(UNGROUNDED, indent=3, sort_keys=True), id="ungrounded"),
        pytest.param(FENCED, id="fenced"),
        pytest.param("", id="empty"),
    ],
)
def test_second_request_continues_the_first(text: str) -> None:
    result, fake = replayed(lambda: answer_response(text), model(SECOND))

    assert (result, len(fake.requests)) == (grounded(SECOND), 2)
    one, two = [json.loads(request.content) for request in fake.requests]
    assert two["messages"][:-1] == [*one["messages"], {"role": "assistant", "content": text}]
    assert two["messages"][-1]["role"] == "user"
    assert without(one, "messages") == without(two, "messages")


# Соблазн исправить последний ответ самому: выбросить негодную цитату или поменять флаг.
PARTLY: dict[str, Any] = ANSWER | {"citations": [CITED, CITED | {"quote": "Raise it."}]}
CITED_NO_EVIDENCE: dict[str, Any] = ANSWER | {"insufficient_evidence": True}
NOT_CITED: dict[str, Any] = ANSWER | {"citations": []}


@pytest.mark.parametrize(
    "second",
    [OFF, UNGROUNDED, PARTLY, CITED_NO_EVIDENCE, NOT_CITED],
    ids=["then-off-schema", "then-ungrounded", "then-one-of-two", "then-no-evidence", "then-no-citations"],
)
@pytest.mark.parametrize("first", [OFF, UNGROUNDED], ids=["off-schema", "ungrounded"])
def test_second_wrong_answer_is_an_error(
    first: dict[str, Any], second: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")

    result, fake = replayed(model(first), model(second))

    # Третий запрос уронил бы фейк.
    assert (result, len(fake.requests)) == (INVALID, 2)
    assert llm_values(caplog.records, "chunk_ids", "phase", "attempt") == [
        ("INFO", "llm call", {"chunk_ids": ",".join(chunk.chunk_id for chunk in CHUNKS), "phase": "answer", "attempt": number})
        for number in ("1", "2")
    ]


# Верный ответ, который не годится: разбор и цитаты его бы приняли.
FULL = json.dumps(ANSWER)
STOPS: list[Any] = [
    pytest.param(lambda: chunks_response(refused(FULL)), "LLMContractError: refusal", id="refusal"),
    pytest.param(lambda: chunks_response(refused("")), "LLMContractError: refusal", id="refusal-without-answer"),
    pytest.param(lambda: chunks_response(stopped("length", FULL)), "LLMContractError: finish_reason length", id="length"),
    pytest.param(
        lambda: chunks_response(stopped("content_filter", FULL)), "LLMContractError: finish_reason content_filter", id="content-filter"
    ),
    pytest.param(lambda: chunks_response(stopped("length", FULL[:40])), "LLMContractError: finish_reason length", id="cut"),
]


@pytest.mark.parametrize(("stop", "error"), STOPS)
@pytest.mark.parametrize("before", [(), (model(OFF),), (model(UNGROUNDED),)], ids=["first", "after-off-schema", "after-ungrounded"])
def test_refused_or_cut_answer_is_not_asked_again(before: tuple[Reply, ...], stop: Reply, error: str) -> None:
    result, fake = replayed(*before, stop)

    assert (result, len(fake.requests)) == (error, len(before) + 1)


ITEMS = streamed(FULL)
FOREIGN_FRAME = {"choices": [{"index": 0, "delta": "answer-marker"}]}


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        pytest.param(error_event_response, "LLMUnavailableError: APIError", id="provider"),
        pytest.param(lambda: broken_frame_response(ITEMS[:2]), "LLMContractError: broken stream frame", id="broken-frame"),
        pytest.param(lambda: chunks_response([*ITEMS[:2], FOREIGN_FRAME]), "LLMContractError: foreign stream frame", id="foreign-frame"),
    ],
)
@pytest.mark.parametrize("before", [(), (model(OFF),), (model(UNGROUNDED),)], ids=["first", "after-off-schema", "after-ungrounded"])
def test_failed_call_is_not_asked_again(before: tuple[Reply, ...], failure: Reply, error: str) -> None:
    result, fake = replayed(*before, failure)

    assert (result, len(fake.requests)) == (error, len(before) + 1)


@pytest.mark.parametrize("reason", ["eos", None], ids=["unknown", "absent"])
def test_other_finish_reason_is_not_an_error(reason: str | None) -> None:
    result, fake = replayed(lambda: chunks_response([*ITEMS[:-1], chunk(finish_reason=reason)]))

    assert (result, len(fake.requests)) == (grounded(ANSWER), 1)


def test_question_asked_during_another_has_its_own_answer() -> None:
    # Второй вопрос задан, пока первый в полёте; у первого после этого ещё повтор.
    inner: list[GroundedAnswer] = []
    chunks = [found("disk#cleanup", "Delete old logs.")]
    other = NO_ANSWER | {"answer": "Other."}
    fake = ReplayLLM(
        reply(UNGROUNDED),
        reply(other),
        # Лишний пробел: цитату ищут во фрагментах своего вопроса.
        reply(SECOND | {"citations": [CITED | {"quote": "the  limit"}]}),
        on_request={1: lambda: inner.append(port.answer("Disk is full?", chunks))},
    )
    port = answerer(fake.client())

    assert (port.answer(QUESTION, CHUNKS), inner) == (grounded(SECOND), [grounded(other)])
    first, nested, repeated = [messages(request) for request in fake.requests]
    assert "Delete old logs." in nested[1]["content"]
    assert QUESTION not in str(nested)
    assert repeated[: len(first)] == first
    assert "Delete old logs." not in str(repeated)


def test_question_asked_during_the_retry_does_not_add_another() -> None:
    inner: list[GroundedAnswer] = []
    fake = ReplayLLM(
        reply(UNGROUNDED),
        reply(UNGROUNDED),
        reply(NO_ANSWER),
        on_request={2: lambda: inner.append(port.answer("Disk is full?", CHUNKS))},
    )
    port = answerer(fake.client())

    # Четвёртый запрос уронил бы фейк.
    assert (outcome(port), inner, len(fake.requests)) == (INVALID, [grounded(NO_ANSWER)], 3)


MARKED = [found("mail#limits", "chunk-marker the limit", title="title-marker")]
MARKED_ANSWER = ANSWER | {"reasoning": "reasoning-marker", "answer": "answer-marker"}
WRONG_QUOTE = MARKED_ANSWER | {"citations": [CITED | {"quote": "quote-marker"}]}
WRONG_ID = MARKED_ANSWER | {"citations": [CITED | {"chunk_id": "id-marker"}]}
EXTRA_KEY = MARKED_ANSWER | {"key-marker": 1}
SECRETS = ["question-marker", "chunk-marker", "title-marker", "reasoning-marker", "answer-marker", "quote-marker", "id-marker",
           "key-marker", BODY_MARKER, REFUSAL_TEXT]
MARKED_ITEMS = streamed(json.dumps(MARKED_ANSWER))


@pytest.mark.parametrize(
    ("replies", "error_class"),
    [
        pytest.param([model(EXTRA_KEY)] * 2, LLMContractError, id="off-schema"),
        pytest.param([model(WRONG_QUOTE)] * 2, LLMContractError, id="wrong-quote"),
        pytest.param([model(WRONG_ID)] * 2, LLMContractError, id="wrong-chunk"),
        pytest.param([model(WRONG_QUOTE), model(EXTRA_KEY)], LLMContractError, id="wrong-quote-then-off-schema"),
        pytest.param([lambda: chunks_response(refused(json.dumps(MARKED_ANSWER)))], LLMContractError, id="refusal"),
        pytest.param([lambda: chunks_response(stopped("length", json.dumps(MARKED_ANSWER)))], LLMContractError, id="length"),
        pytest.param([lambda: status_response(401)], LLMUnavailableError, id="provider"),
        pytest.param([error_event_response], LLMUnavailableError, id="error-event"),
        pytest.param([lambda: broken_frame_response(MARKED_ITEMS[:3])], LLMContractError, id="broken-frame"),
        pytest.param([lambda: chunks_response([*MARKED_ITEMS[:3], FOREIGN_FRAME])], LLMContractError, id="foreign-frame"),
        pytest.param([model(EXTRA_KEY), lambda: status_response(401)], LLMUnavailableError, id="off-schema-then-provider"),
        pytest.param([model(WRONG_QUOTE), lambda: status_response(401)], LLMUnavailableError, id="wrong-quote-then-provider"),
        pytest.param([model(EXTRA_KEY), lambda: broken_frame_response(MARKED_ITEMS[:3])], LLMContractError, id="off-schema-then-frame"),
    ],
)
def test_error_carries_no_text_of_question_chunks_or_model(
    replies: list[Reply],
    error_class: type[ModelError],
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    # Уровень 1 у своего логгера: записи SDK на DEBUG включают тело запроса — их включает только `OPENAI_LOG`.
    caplog.set_level(1, logger="triage")
    port = answerer(ReplayLLM(*(make() for make in replies)).client())
    question = "question-marker?"

    with pytest.raises((ModelError, pydantic.ValidationError)) as caught:
        port.answer(question, MARKED)

    error = caught.value
    shown = str(error) + "".join(traceback.format_exception(error)) + str(vars(error))
    logged = caplog.text + str([vars(record) for record in caplog.records]) + "".join(capfd.readouterr())
    assert (type(error), error.__context__, error.__cause__) == (error_class, None, None)
    assert [secret for secret in SECRETS if secret in shown + logged] == []
    assert {record.name for record in caplog.records} == {"triage.llm"}
    assert {record.levelno for record in caplog.records} == {logging.INFO}
    assert len(caplog.records) == len(replies)


def test_accepted_answer_leaves_no_text_in_log(caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(1, logger="triage")
    fake = ReplayLLM(reply(EXTRA_KEY), reply(MARKED_ANSWER | {"citations": [CITED]}))

    answerer(fake.client()).answer("question-marker?", MARKED)

    logged = caplog.text + str([vars(record) for record in caplog.records]) + "".join(capfd.readouterr())
    assert [secret for secret in SECRETS if secret in logged] == []
    assert len(caplog.records) == 2
