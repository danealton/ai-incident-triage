"""Исполнение вызовов инструментов (спека 04, раздел 4.2): вывод в истории, раунды, отказы, записи."""

import json
import logging
import re
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings
from llm_fakes import (
    REFUSAL_TEXT,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    call_part,
    calling,
    chunk,
    chunks_response,
    error_event_response,
    owner_call,
    with_delta,
)
from llm_records import fields
from test_llm import INCIDENT
from test_llm_breaker import BROKEN, FAILED, OK, REJECTED, outcome, outcomes
from test_llm_tools import adapter, bodies, records, without

from triage.domain.models import Category, Incident, Severity
from triage.domain.owners import OWNERS
from triage.infrastructure.llm.client import LLMTriager

# Компактный JSON, не как у `json.dumps`: в историю аргументы идут дословно.
AUTH = '{"category":"auth"}'
DATABASE = '{"category":"database"}'


def after_incident(request: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Сообщения запроса после `system` и `user`: вызовы модели, вывод инструментов, прочее — роль и текст."""
    seen: list[tuple[Any, ...]] = []
    for message in request["messages"][2:]:
        match message["role"]:
            case "assistant" if "tool_calls" in message:
                # `content` рядом с вызовами — отсутствует или null: текст фазы инструментов отбрасывается.
                seen.append(("calls", message.get("content"), message["tool_calls"]))
            case "tool":
                seen.append(("output", message["tool_call_id"], json.loads(message["content"])))
            case role:
                seen.append((role, message["content"]))
    return seen


def called(*calls: tuple[str, str]) -> tuple[Any, ...]:
    """Сообщение модели с вызовами `(id, arguments)` инструмента `get_service_owner`."""
    return (
        "calls",
        None,
        [
            {"id": call_id, "type": "function", "function": {"name": "get_service_owner", "arguments": arguments}}
            for call_id, arguments in calls
        ],
    )


def output(call_id: str, owner: str | None) -> tuple[Any, ...]:
    return ("output", call_id, {"owner": owner})


# Владелец из реестра; у `other` его нет — `null`, а не пустая строка.
@pytest.mark.parametrize(("category", "owner"), [("infrastructure", "oncall-infra"), ("other", None)])
def test_output_of_call_goes_to_next_round_and_to_answer(category: str, owner: str | None) -> None:
    fake = ReplayLLM(answer_response(), tools=[owner_call("call_a", category)])

    result = outcome(adapter(fake))

    seen = [after_incident(body) for body in bodies([*fake.tool_requests, *fake.requests])]
    history = [called(("call_a", json.dumps({"category": category}))), output("call_a", owner)]
    assert (result, len(fake.tool_requests), seen) == (OK, 2, [[], history, history])


# Два вызова в раунде: одной дельтой, двумя (Ollama) и частями вперемешку (OpenAI режет `arguments`,
# `id` и `name` — в первой части).
TWO_CALLS = [
    pytest.param([[call_part(0, AUTH, call_id="call_a"), call_part(1, DATABASE, call_id="call_b")]], id="one-delta"),
    pytest.param([[call_part(0, AUTH, call_id="call_a")], [call_part(1, DATABASE, call_id="call_b")]], id="two-deltas"),
    pytest.param(
        [
            [call_part(0, "", call_id="call_a")],
            [call_part(0, AUTH[:8])],
            [call_part(1, "", call_id="call_b")],
            [call_part(1, DATABASE[:15])],
            [call_part(0, AUTH[8:])],
            [call_part(1, DATABASE[15:])],
        ],
        id="interleaved-parts",
    ),
    # Поля дельты в SDK необязательные: `id` приходит раньше `function`.
    pytest.param(
        [
            [{"index": 0, "id": "call_a", "type": "function"}],
            [{"index": 0, "function": {"name": "get_service_owner"}}],
            [call_part(0, AUTH)],
            [call_part(1, DATABASE, call_id="call_b")],
        ],
        id="id-before-function",
    ),
]


@pytest.mark.parametrize("deltas", TWO_CALLS)
def test_every_call_of_round_is_executed_under_its_own_id(deltas: list[list[dict[str, Any]]]) -> None:
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(*deltas))])

    result = outcome(adapter(fake))

    [answer] = bodies(fake.requests) or [{"messages": []}]
    assert (result, after_incident(answer)) == (
        OK,
        [called(("call_a", AUTH), ("call_b", DATABASE)), output("call_a", "oncall-auth"), output("call_b", "oncall-db")],
    )


# Вызов есть, когда он есть в дельтах, что бы ни говорил `finish_reason`; текст рядом с ним отбрасывается.
# Остановка фазы вызов не отменяет: целые аргументы исполняются.
@pytest.mark.parametrize(
    ("text", "finish_reason"),
    [(None, "stop"), ("Let me look it up", "tool_calls"), (None, "length"), (None, "content_filter")],
)
def test_call_is_executed_whatever_surrounds_it(text: str | None, finish_reason: str) -> None:
    reply = calling([call_part(0, AUTH, call_id="call_a")], text=text, finish_reason=finish_reason)
    fake = ReplayLLM(answer_response(), tools=[chunks_response(reply)])

    result = outcome(adapter(fake))

    [answer] = bodies(fake.requests) or [{"messages": []}]
    assert (result, after_incident(answer)) == (OK, [called(("call_a", AUTH)), output("call_a", "oncall-auth")])


def test_call_is_executed_next_to_refusal() -> None:
    reply = calling([call_part(0, AUTH, call_id="call_a")])
    fake = ReplayLLM(answer_response(), tools=[chunks_response([with_delta(chunk(), refusal=REFUSAL_TEXT), *reply])])

    result = outcome(adapter(fake))

    [answer] = bodies(fake.requests) or [{"messages": []}]
    assert (result, after_incident(answer)) == (OK, [called(("call_a", AUTH)), output("call_a", "oncall-auth")])


def test_bug_in_tool_is_not_reported_to_model_as_its_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Категория без строки в реестре — баг кода, а не вызова: исключение выходит наружу (спека 04, раздел 4.3).
    monkeypatch.delitem(OWNERS, Category.AUTH)
    fake = ReplayLLM(answer_response(), tools=[owner_call("call_a", "auth")])

    with pytest.raises(KeyError):
        adapter(fake).triage(INCIDENT)


def three_rounds() -> ReplayLLM:
    """В раунде 1 вызовов два (лимит — на запросы, а не на вызовы); четвёртый ответ с вызовом — лишний."""
    first = calling([call_part(0, AUTH, call_id="call_1"), call_part(1, DATABASE, call_id="call_2")])
    rest = [owner_call("call_3", "api"), owner_call("call_4", "infrastructure"), owner_call("call_5", "other")]
    return ReplayLLM(answer_response(), tools=[chunks_response(first), *rest])


def test_three_rounds_at_most_and_calls_of_the_third_reach_answer() -> None:
    fake = three_rounds()

    result = outcome(adapter(fake))

    one = [called(("call_1", AUTH), ("call_2", DATABASE)), output("call_1", "oncall-auth"), output("call_2", "oncall-db")]
    two = [called(("call_3", '{"category": "api"}')), output("call_3", "oncall-api")]
    three = [called(("call_4", '{"category": "infrastructure"}')), output("call_4", "oncall-infra")]
    seen = [after_incident(body) for body in bodies([*fake.tool_requests, *fake.requests])]
    # Каждый запрос несёт всю историю до него; последний — запрос ответа.
    assert (result, len(fake.tool_requests), seen) == (
        OK,
        3,
        [[], one, [*one, *two], [*one, *two, *three]],
    )


def test_rounds_differ_only_in_history_and_answer_only_in_schema() -> None:
    fake = three_rounds()

    outcome(adapter(fake))

    first, *later = bodies(fake.tool_requests)
    answers = bodies(fake.requests)
    heads = [body["messages"][:2] for body in [*later, *answers]]
    constant = [without(body, "messages") for body in later]
    asked = [without(without(body, "messages"), "response_format") for body in answers]
    assert (len(later), heads) == (2, [first["messages"]] * 3)
    assert constant == [without(first, "messages")] * 2
    assert (asked, ["response_format" in body for body in answers]) == ([without(without(first, "messages"), "tools")], [True])


def test_validation_retry_repeats_tool_history_without_new_rounds() -> None:
    fake = ReplayLLM(answer_response("not json"), answer_response(), tools=[owner_call("call_a", "auth")])

    result = outcome(adapter(fake))

    first, retry = (after_incident(body) for body in bodies(fake.requests))
    history = [called(("call_a", '{"category": "auth"}')), output("call_a", "oncall-auth")]
    assert (result, len(fake.tool_requests), first, retry[:3], [role for role, *_ in retry[3:]]) == (
        OK,
        2,
        history,
        [*history, ("assistant", "not json")],
        ["user"],
    )


@pytest.mark.parametrize(
    ("second", "error"),
    [pytest.param(error_event_response, FAILED, id="error-event"), pytest.param(broken_frame_response, BROKEN, id="broken-frame")],
)
def test_failure_in_second_round_ends_triage_without_answer_request(
    second: Callable[[], httpx2.Response], error: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    fake = ReplayLLM(answer_response(), tools=[owner_call("call_a", "auth"), second()])

    result = outcome(adapter(fake))

    # Последняя запись — отказ раунда 2; остальные её поля закрывает закрытый список ключей.
    last = fields(records(caplog)[-1])
    seen = (last[0], last[1]["phase"], last[1].get("round"))
    assert (result, len(fake.tool_requests), len(fake.requests), seen) == (error, 2, 0, ("llm call failed", "tools", "2"))


def test_failure_after_successful_round_counts_once_for_breaker() -> None:
    # Успех раунда 1 серию не обнуляет, отказ раунда 2 — один отказ: breaker открыт ровно после трёх триажей.
    tools = [reply for number in range(3) for reply in (owner_call(f"call_{number}", "auth"), error_event_response())]
    # Лишние ответы — чтобы неверный счёт краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(*(answer_response() for _ in range(4)), tools=tools)

    assert (outcomes(adapter(fake), 4), len(fake.tool_requests)) == ([FAILED, FAILED, FAILED, REJECTED], 6)


def test_history_of_one_incident_does_not_reach_another() -> None:
    # Вложенный триаж — во время раунда 1 внешнего, следующий — после него: история не хранится на адаптере.
    other = Incident(id="inc-2", title="T2", description="D2", source="S2", severity=Severity.LOW)
    fake = ReplayLLM(
        *(answer_response() for _ in range(3)),
        tools=[owner_call("call_outer", "auth"), owner_call("call_nested", "database")],
        on_tool_request={1: lambda: nested.append(triager.triage(other).incident_id)},
    )
    triager = adapter(fake)
    nested: list[str] = []

    results = [triager.triage(INCIDENT).incident_id, triager.triage(other).incident_id]

    ids = [[name for kind, name, *_ in after_incident(body) if kind == "output"] for body in bodies(fake.requests)]
    # Ответы по порядку: вложенный, внешний, следующий (инструментов не просил).
    assert (nested, results, ids) == (
        ["inc-2"],
        [INCIDENT.id, "inc-2"],
        [["call_nested"], ["call_outer"], []],
    )


def test_logs_number_every_round_and_carry_no_arguments_or_output(caplog: pytest.LogCaptureFixture) -> None:
    tools = [owner_call(f"call_{number}", "auth") for number in range(3)]
    fake = ReplayLLM(answer_response(), tools=tools)

    with caplog.at_level(logging.DEBUG):
        result = outcome(LLMTriager(ExplicitSettings(), http_client=fake.client()))

    steps = [re.findall(r"phase=\w+ \w+=\d+", record) for record in records(caplog)]
    messages = [record.getMessage() for record in caplog.records]
    leaked = [text for text in ("auth", "call_0", "get_service_owner") if any(text in line for line in messages)]
    assert (result, steps, leaked) == (
        OK,
        [["phase=tools round=1"], ["phase=tools round=2"], ["phase=tools round=3"], ["phase=answer attempt=1"]],
        [],
    )
