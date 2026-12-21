"""Текст вывода инструментов (спека 04, раздел 4.3): символы без экранирования, длинный вывод обрезан."""

import json
from typing import Any

import pytest
from llm_fakes import ReplayLLM, answer_response, call_part, calling, chunks_response
from test_llm_breaker import OK, outcome
from test_llm_tool_calls import AUTH
from test_llm_tools import adapter, bodies

LIMIT = 2000


def tool_messages(fake: ReplayLLM) -> list[tuple[list[dict[str, Any]], list[str]]]:
    """Вызовы и вывод как есть (не JSON: обрезанный не разобрать) в каждом запросе после раунда 1."""
    seen = []
    for body in bodies([*fake.tool_requests[1:], *fake.requests]):
        calls = [call["function"] for message in body["messages"] for call in message.get("tool_calls", [])]
        seen.append((calls, [message["content"] for message in body["messages"] if message["role"] == "tool"]))
    return seen


def unknown_tool(length: int) -> tuple[str, str]:
    """Имя кириллицей и ошибка о нём ровно в `length` символов."""
    frame = '{"error": "unknown tool: "}'
    name = "я" * (length - len(frame))
    return name, f'{{"error": "unknown tool: {name}"}}'


@pytest.mark.parametrize(
    ("length", "marker"),
    [
        pytest.param(LIMIT, "", id="at-limit"),
        pytest.param(LIMIT + 1, "...[truncated 1 chars]", id="one-over"),
        pytest.param(LIMIT + 1234, "...[truncated 1234 chars]", id="far-over"),
    ],
)
def test_output_over_limit_is_cut_with_marker_and_name_stays_whole(length: int, marker: str) -> None:
    # Предел — в символах, как их видит модель: кириллица не экранируется и не считается байтами.
    name, text = unknown_tool(length)
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling([call_part(0, AUTH, call_id="call_a", name=name)]))])

    result = outcome(adapter(fake))

    sent = ([{"name": name, "arguments": "{}"}], [text[:LIMIT] + marker])
    assert (result, tool_messages(fake)) == (OK, [sent, sent])


def test_long_report_on_invalid_arguments_is_cut() -> None:
    # Кириллица и точное число: отчёт об аргументах собирается отдельно от ошибки имени.
    keys = [f"лишнее_{number}" for number in range(60)]
    arguments = json.dumps({"category": "auth", **dict.fromkeys(keys, 1)}, ensure_ascii=False)
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling([call_part(0, arguments, call_id="call_a")]))])

    result = outcome(adapter(fake))

    fields = [{"type": "extra_forbidden", "loc": [key], "msg": "Extra inputs are not permitted"} for key in keys]
    text = json.dumps({"error": "invalid arguments", "fields": fields}, ensure_ascii=False)
    sent = (
        [{"name": "get_service_owner", "arguments": "{}"}],
        [f"{text[:LIMIT]}...[truncated {len(text) - LIMIT} chars]"],
    )
    assert (result, tool_messages(fake)) == (OK, [sent, sent])


def test_limit_is_for_each_output_of_round() -> None:
    name, text = unknown_tool(LIMIT)
    parts = [call_part(index, AUTH, call_id=f"call_{index}", name=name) for index in range(2)]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    result = outcome(adapter(fake))

    assert (result, [outputs for _, outputs in tool_messages(fake)]) == (OK, [[text, text]] * 2)
