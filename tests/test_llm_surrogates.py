"""Символы Unicode в строках модели: в историю и результат идут без изменений."""

import json
from typing import Any

from llm_fakes import (
    MODEL_ANSWER,
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunks_response,
)
from test_llm import INCIDENT
from test_llm_breaker import OK, outcome
from test_llm_tool_calls import AUTH, after_incident
from test_llm_tools import adapter, bodies


def history(fake: ReplayLLM) -> list[tuple[Any, ...]]:
    """Сообщения после инцидента в последнем запросе ответа."""
    return after_incident((bodies(fake.requests) or [{"messages": []}])[-1])


def reports(fake: ReplayLLM) -> dict[str, dict[str, Any]]:
    """Вывод инструментов в последнем запросе ответа по `id` вызова."""
    return {call_id: report for kind, call_id, report in history(fake) if kind == "output"}


def extra_field(name: str, *, call_id: str) -> dict[str, Any]:
    """Вызов с лишним полем `name`: его имя видно в ошибке, сами аргументы в историю не идут."""
    return call_part(1, json.dumps({"category": "auth", name: 1}, ensure_ascii=False), call_id=call_id)


# Начальный U+FEFF, разложенный символ (две кодовые точки), эмодзи, управляющие.
ORDINARY = "\ufeffСбой e\u0301 \U0001f600 \u0000\n"


def test_ordinary_symbols_reach_history_and_result_unchanged() -> None:
    answer = json.dumps({**MODEL_ANSWER, "summary": ORDINARY})
    fake = ReplayLLM(answer_response(ORDINARY), answer_response(answer))

    result = adapter(fake).triage(INCIDENT)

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
