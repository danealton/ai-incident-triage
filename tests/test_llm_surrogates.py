"""Суррогаты UTF-16 в строках модели (спека 04, раздел 3.3): пара из двух чанков — символ, одиночный — U+FFFD."""

import json
from typing import Any

import pytest
from fakes import result_of
from llm_fakes import (
    MODEL_ANSWER,
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunk,
    chunks_response,
)
from test_llm import INCIDENT
from test_llm_breaker import OK, outcome
from test_llm_tool_calls import AUTH, after_incident, output
from test_llm_tools import adapter, bodies

# Одиночный суррогат в UTF-8 не кодируется: запрос с ним в истории не отправить.
LONE = [
    pytest.param("a\ud800b", "a\ufffdb", id="high"),
    pytest.param("a\udc00b", "a\ufffdb", id="low"),
    pytest.param("a\ud800", "a\ufffd", id="high-at-end"),
    pytest.param("\ude00\ud83d", "\ufffd\ufffd", id="reversed-pair"),
    pytest.param("\ud800\U0001f600", "\ufffd\U0001f600", id="before-emoji"),
]
# Половины символа 😀: провайдер режет текст на чанки, не глядя на пары.
HIGH, LOW = "\ud83d", "\ude00"


def history(fake: ReplayLLM) -> list[tuple[Any, ...]]:
    """Сообщения после инцидента в последнем запросе ответа."""
    return after_incident((bodies(fake.requests) or [{"messages": []}])[-1])


def reports(fake: ReplayLLM) -> dict[str, dict[str, Any]]:
    """Вывод инструментов в последнем запросе ответа по `id` вызова."""
    return {call_id: report for kind, call_id, report in history(fake) if kind == "output"}


def extra_field(name: str, *, call_id: str) -> dict[str, Any]:
    """Вызов с лишним полем `name`: его имя видно в ошибке, сами аргументы в историю не идут."""
    return call_part(1, json.dumps({"category": "auth", name: 1}, ensure_ascii=False), call_id=call_id)


@pytest.mark.parametrize(("text", "sent"), LONE)
def test_lone_surrogate_in_tool_call_does_not_break_next_request(text: str, sent: str) -> None:
    parts = [call_part(0, AUTH, call_id=text), call_part(1, AUTH, call_id="call_b", name=text)]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    result = outcome(adapter(fake))

    calls = [
        {"id": sent, "type": "function", "function": {"name": "get_service_owner", "arguments": AUTH}},
        {"id": "call_b", "type": "function", "function": {"name": sent, "arguments": "{}"}},
    ]
    assert (result, history(fake)) == (
        OK,
        [("calls", None, calls), output(sent, "oncall-auth"), ("output", "call_b", {"error": f"unknown tool: {sent}"})],
    )


@pytest.mark.parametrize(("text", "sent"), LONE)
def test_lone_surrogate_in_invalid_answer_does_not_break_retry(text: str, sent: str) -> None:
    fake = ReplayLLM(answer_response(text), answer_response())

    result = outcome(adapter(fake))

    assert (result, history(fake)[:1]) == (OK, [("assistant", sent)])


@pytest.mark.parametrize(("text", "sent"), LONE)
def test_lone_surrogate_in_arguments_does_not_hide_error_from_model(text: str, sent: str) -> None:
    # Строку с суррогатом pydantic не разбирает вовсе: модель не узнала бы, какое поле лишнее.
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling([extra_field(text, call_id="call_a")]))])

    result = outcome(adapter(fake))

    assert (result, reports(fake)["call_a"]["fields"][0]["loc"]) == (OK, [sent])


@pytest.mark.parametrize(("text", "shown"), LONE)
def test_lone_surrogate_in_valid_answer_is_replaced_without_retry(text: str, shown: str) -> None:
    answer = json.dumps({**MODEL_ANSWER, "summary": text}, ensure_ascii=False)
    # Второй ответ — чтобы лишний повтор краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(answer_response(answer), answer_response())

    result = result_of(adapter(fake), INCIDENT)

    assert (result.summary, len(fake.requests)) == (shown, 1)


def test_pair_split_between_chunks_of_answer_is_one_symbol() -> None:
    before, after = json.dumps({**MODEL_ANSWER, "summary": "S|"}).split("|")
    items = [chunk(before + HIGH), chunk(LOW + after), chunk(finish_reason="stop")]
    fake = ReplayLLM(chunks_response(items), answer_response())

    result = result_of(adapter(fake), INCIDENT)

    assert (result.summary, len(fake.requests)) == ("S\U0001f600", 1)


def test_pair_split_between_parts_of_tool_call_is_one_symbol() -> None:
    # Символ виден в `id`, в имени неизвестного инструмента и в имени лишнего поля: сами аргументы в историю не идут.
    first = [call_part(0, "", call_id=HIGH, name=HIGH), call_part(1, f'{{"category":"auth","{HIGH}', call_id="call_b")]
    second = [{"index": 0, "id": LOW, "function": {"name": LOW}}, call_part(1, f'{LOW}":1}}')]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(first, second))])

    result = outcome(adapter(fake))

    assert result == OK
    seen = reports(fake)
    assert list(seen) == ["\U0001f600", "call_b"]
    assert (seen["\U0001f600"]["error"], seen["call_b"]["fields"][0]["loc"]) == (
        "unknown tool: \U0001f600",
        ["\U0001f600"],
    )


# Начальный U+FEFF, разложенный символ (две кодовые точки), эмодзи, управляющие.
ORDINARY = "\ufeffСбой e\u0301 \U0001f600 \u0000\n"


def test_ordinary_symbols_reach_history_and_result_unchanged() -> None:
    answer = json.dumps({**MODEL_ANSWER, "summary": ORDINARY})
    fake = ReplayLLM(answer_response(ORDINARY), answer_response(answer))

    result = result_of(adapter(fake), INCIDENT)

    assert (result.summary, history(fake)[0]) == (ORDINARY, ("assistant", ORDINARY))


def test_ordinary_symbols_in_tool_call_reach_history_unchanged() -> None:
    # U+0000 в аргументах JSON не допускает: у лишнего поля он экранирован.
    parts = [call_part(0, AUTH, call_id=ORDINARY, name=ORDINARY), extra_field(ORDINARY, call_id="call_b")]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    result = outcome(adapter(fake))

    seen = reports(fake)
    assert (result, seen[ORDINARY], seen["call_b"]["fields"][0]["loc"]) == (
        OK,
        {"error": f"unknown tool: {ORDINARY}"},
        [ORDINARY],
    )
