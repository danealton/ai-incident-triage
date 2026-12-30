"""`ChatAgentModel` (спека 07, раздел 4): запрос агента, разбор ответа, негодные ответы, токены, breaker, запись о вызове."""

import copy
import json
import traceback
from collections.abc import Callable, Sequence
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings, llm_triager
from fakes import ACME
from leaks import leaked_parts
from llm_fakes import (
    DONE,
    REFUSAL_TEXT,
    SSE,
    FakeClock,
    ReplayLLM,
    broken_frame_response,
    call_part,
    calling,
    chunk,
    chunks_response,
    error_event_response,
    sse_events,
    with_delta,
)
from llm_records import llm_values
from mcp_fakes import Site
from test_llm_breaker import FAILED, REJECTED, outcomes

from triage.application.agent import AgentRunner
from triage.domain.agent import (
    AgentMessage,
    AgentResult,
    AssistantMessage,
    LLMReply,
    StopReason,
    SystemMessage,
    ToolCall,
    ToolMessage,
    ToolRecord,
    ToolSpec,
    UserMessage,
)
from triage.domain.errors import ModelError
from triage.domain.models import IncidentIn, Severity
from triage.infrastructure.llm.agent import ChatAgentModel
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.errors import LLMContractError, LLMUnavailableError
from triage.infrastructure.mcp.client_adapter import McpToolExecutorAdapter

TASK: list[AgentMessage] = [
    SystemMessage(content="Investigate <one> incident."),
    UserMessage(content="  Не проходит оплата & вход  "),
]
SEARCH = ToolSpec(
    name="search",
    description="Поиск по словам",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    is_destructive=False,
)
ERASE = ToolSpec(name="erase", description="", parameters={"type": "object", "properties": {}}, is_destructive=True)
FINAL = "  Перезапустить пул.\n"


def usage(**fields: Any) -> dict[str, Any]:
    """Последний чанк с `usage`: только названные поля."""
    return {**chunk(), "choices": [], "usage": fields}


SPENT = usage(prompt_tokens=300, completion_tokens=40, total_tokens=9999)


def text_items(text: str = FINAL) -> list[dict[str, Any]]:
    return [chunk(role="assistant"), chunk(text[:5]), chunk(text[5:]), chunk(finish_reason="stop"), SPENT]


def replied(items: list[dict[str, Any]], tail: bytes = DONE) -> httpx2.Response:
    return httpx2.Response(200, headers=SSE, content=sse_events(items) + tail)


def called(*arguments: str, reason: str = "tool_calls") -> list[dict[str, Any]]:
    """Ответ с вызовами `search`: по одному на строку аргументов."""
    parts = [call_part(index, text, call_id=f"c{index}", name="search") for index, text in enumerate(arguments)]
    return [*calling(parts, finish_reason=reason), SPENT]


def fake_of(*responses: httpx2.Response, **options: Any) -> ReplayLLM:
    return ReplayLLM(tools=responses, strict_tools=True, **options)


def agent(fake: ReplayLLM, clock: Callable[[], float] | None = None, **settings: Any) -> ChatAgentModel:
    chat = ChatModel(ExplicitSettings(**settings), fake.client(), *([clock] if clock else []))
    return ChatAgentModel(chat, "inc-7")


def bodies(fake: ReplayLLM) -> list[dict[str, Any]]:
    assert fake.requests == []
    return [json.loads(request.content) for request in fake.tool_requests]


def ask(
    *responses: httpx2.Response, messages: Sequence[AgentMessage] = TASK, tools: Sequence[ToolSpec] = (SEARCH,)
) -> LLMReply:
    return agent(fake_of(*responses)).generate(messages, tools)


def sent(messages: Sequence[AgentMessage] = TASK, tools: Sequence[ToolSpec] = (SEARCH,)) -> dict[str, Any]:
    """Тело запроса, ответ на который — текст."""
    fake = fake_of(replied(text_items()))
    agent(fake).generate(messages, tools)
    [body] = bodies(fake)
    return body


def failed(response: httpx2.Response) -> tuple[type[BaseException], str, object, object, dict[str, Any]]:
    """Ошибка целиком: класс, текст, цепочка и поля."""
    with pytest.raises(ModelError) as info:
        ask(response)
    error = info.value
    return type(error), str(error), error.__cause__, error.__context__, vars(error)


def contract(text: str) -> tuple[type[BaseException], str, object, object, dict[str, Any]]:
    return LLMContractError, text, None, None, {}


def exact(value: object) -> str:
    """Сравнение без подмены типов: `False == 0` и `1.0 == 1`."""
    return json.dumps(value, ensure_ascii=False)


def test_task_is_sent_and_text_is_the_answer() -> None:
    fake = fake_of(replied(text_items()))

    reply = agent(fake).generate(TASK, [SEARCH])

    [body] = bodies(fake)
    assert (reply.content, reply.tool_calls) == (FINAL, [])
    assert body["messages"] == [
        {"role": "system", "content": "Investigate <one> incident."},
        {"role": "user", "content": "  Не проходит оплата & вход  "},
    ]
    # Список полей закрыт: с `tool_choice="required"` агент не закончил бы текстом.
    assert set(body) == {"model", "messages", "max_tokens", "temperature", "tools", "stream", "stream_options"}


def test_tools_are_sent_whole_and_in_order() -> None:
    assert exact(sent(tools=[SEARCH, ERASE])["tools"]) == exact(
        [
            {
                "type": "function",
                "function": {
                    "name": "search",
                    "description": "Поиск по словам",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "erase",
                    "description": "",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        ]
    )


def test_call_and_its_output_are_sent_back() -> None:
    turn = AssistantMessage(content="Looking.", tool_calls=[ToolCall(id="c1", name="search", arguments={"query": "pool"})])

    messages = sent([*TASK, turn, ToolMessage(call_id="c1", content=" found ")])["messages"]

    assert messages[2:] == [
        {
            "role": "assistant",
            "content": "Looking.",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"query": "pool"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": " found "},
    ]


MIXED: dict[str, Any] = {"query": "  пул № ½ ", "filter": {"b": [None, False, 0, 1.0], "a": ""}}


def test_two_calls_are_sent_in_order_with_arguments_as_they_were() -> None:
    calls = [ToolCall(id="z", name="search", arguments=MIXED), ToolCall(id="a", name="erase", arguments={})]
    outputs = [ToolMessage(call_id="z", content="один"), ToolMessage(call_id="a", content="")]

    messages = sent([*TASK, AssistantMessage(content="", tool_calls=calls), *outputs])["messages"]

    assert messages[2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "z",
                    "type": "function",
                    "function": {
                        "name": "search",
                        "arguments": '{"query": "  пул № ½ ", "filter": {"b": [null, false, 0, 1.0], "a": ""}}',
                    },
                },
                {"id": "a", "type": "function", "function": {"name": "erase", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "z", "content": "один"},
        {"role": "tool", "tool_call_id": "a", "content": ""},
    ]


def turns(*names: str) -> list[AgentMessage]:
    """Задание и по ходу модели на каждое имя: два вызова и два вывода."""
    messages = [*TASK]
    for name in names:
        calls = [ToolCall(id=f"{name}{number}", name="search", arguments={"query": name}) for number in "21"]
        messages.append(AssistantMessage(content=name, tool_calls=calls))
        messages += [ToolMessage(call_id=call.id, content=f"output of {call.id}") for call in calls]
    return messages


def test_history_of_several_turns_is_sent_whole() -> None:
    messages = sent(turns("b", "a", "c"))["messages"]

    assert [message.get("tool_call_id", message["content"]) for message in messages[2:]] == [
        "b", "b2", "b1", "a", "a2", "a1", "c", "c2", "c1",
    ]  # fmt: skip


def test_messages_and_tools_of_caller_stay_as_they_were() -> None:
    calls = [ToolCall(id=name, name="search", arguments=copy.deepcopy(MIXED)) for name in "za"]
    outputs = [ToolMessage(call_id=name, content="x") for name in "za"]
    messages, tools = [*TASK, AssistantMessage(content="", tool_calls=calls), *outputs], [SEARCH, ERASE]
    before = copy.deepcopy((messages, tools))

    sent(messages, tools)

    assert (messages, tools) == before


def test_long_output_is_sent_whole() -> None:
    messages = sent([*turns("a"), ToolMessage(call_id="z", content="я" * 3000)])["messages"]

    assert messages[-1] == {"role": "tool", "tool_call_id": "z", "content": "я" * 3000}


def test_settings_of_model_are_sent() -> None:
    fake = fake_of(replied(text_items()))

    agent(fake, llm_model="m-7", llm_max_tokens=700, llm_reasoning_effort="low").generate(TASK, [SEARCH])

    [body] = bodies(fake)
    assert (body["model"], body["max_tokens"], body["temperature"], body["reasoning_effort"]) == ("m-7", 700, 0, "low")


def test_call_is_read_with_text_beside_it() -> None:
    parts = [[call_part(0, '{"query": "п', call_id="c1", name="search")], [call_part(0, 'ул", "limit": 3}')]]

    reply = ask(replied([*calling(*parts, text="Ищу."), SPENT]))

    assert (reply.content, reply.tool_calls) == (
        "Ищу.",
        [ToolCall(id="c1", name="search", arguments={"query": "пул", "limit": 3})],
    )


INVALID = "invalid tool arguments"
GOOD = '{"query": "pool"}'


def nested(levels: int) -> str:
    """JSON-объект аргументов глубиной `levels` вместе с самим объектом; внутри — число."""
    return '{"query":' + "[" * (levels - 1) + "1" + "]" * (levels - 1) + "}"


NOT_JSON = [
    pytest.param("", id="empty"),
    pytest.param('{"query": "pool"', id="cut"),
    pytest.param('{"query": "pool"} x', id="tail"),
    pytest.param('{"query": "a"}{"query": "b"}', id="two-objects"),
    pytest.param("{'query': 'pool'}", id="single-quotes"),
    pytest.param('{"query": "pool",}', id="trailing-comma"),
    pytest.param('{"query": "\\ud800"}', id="lone-surrogate"),
    pytest.param('{"limit": ' + "7" * 4301 + "}", id="long-integer"),
    pytest.param(nested(201), id="201-levels"),
    pytest.param(nested(256), id="256-levels"),
    pytest.param(nested(100_000), id="100000-levels"),
]


@pytest.mark.parametrize("arguments", NOT_JSON)
def test_arguments_that_are_not_json_break_the_run(arguments: str) -> None:
    assert failed(replied(called(arguments))) == contract(INVALID)


def test_second_call_with_invalid_arguments_breaks_the_run() -> None:
    assert failed(replied(called('{"query": "pool"}', '{"query": '))) == contract(INVALID)


@pytest.mark.parametrize("arguments", ["null", "[]", '[["query", "pool"]]', '"{}"', "0", "false"])
def test_arguments_that_are_not_an_object_break_the_run(arguments: str) -> None:
    assert failed(replied(called(arguments))) == contract(INVALID)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
@pytest.mark.parametrize("place", ['{"limit": %s}', '{"a": [{"b": %s}]}'], ids=["top", "inside"])
def test_number_that_json_cannot_show_breaks_the_run(number: str, place: str) -> None:
    assert failed(replied(called(place % number))) == contract(INVALID)


def test_two_calls_in_parts_keep_order_of_appearance() -> None:
    parts = [
        [call_part(1, '{"query": ', call_id="z", name="search")],
        [call_part(0, '{"q', call_id="a", name="erase")],
        [call_part(1, '"pool"}'), call_part(0, '": 1}')],
    ]

    reply = ask(replied([*calling(*parts), SPENT]))

    assert reply.tool_calls == [
        ToolCall(id="z", name="search", arguments={"query": "pool"}),
        ToolCall(id="a", name="erase", arguments={"q": 1}),
    ]


def test_arguments_reach_the_caller_as_the_model_wrote_them() -> None:
    [call] = ask(replied(called(json.dumps(MIXED | {"emoji": "😀"})))).tool_calls

    assert exact(call.arguments) == exact(MIXED | {"emoji": "😀"})


def test_empty_object_is_valid_arguments() -> None:
    assert [call.arguments for call in ask(replied(called("{}"))).tool_calls] == [{}]


def test_words_nan_and_infinity_in_text_are_valid() -> None:
    [call] = ask(replied(called('{"query": "NaN Infinity 1e999"}'))).tool_calls

    assert call.arguments == {"query": "NaN Infinity 1e999"}


@pytest.mark.parametrize(
    ("written", "read"),
    [
        pytest.param("\n {\"query\": \"pool\"}\n", {"query": "pool"}, id="spaces-around"),
        pytest.param('{"limit": 9007199254740993}', {"limit": 9007199254740993}, id="above-float-precision"),
        # Сырой суррогат, как у триажа, заменяется; экранированный прерывает запуск (цикл выше).
        pytest.param('{"query": "a\ud800b"}', {"query": "a\ufffdb"}, id="raw-surrogate"),
    ],
)
def test_unusual_arguments_are_valid(written: str, read: dict[str, Any]) -> None:
    [call] = ask(replied(called(written))).tool_calls

    assert exact(call.arguments) == exact(read)


def test_name_of_tool_is_not_changed() -> None:
    parts = [call_part(0, "{}", call_id=" c ", name=" Search ")]

    assert ask(replied([*calling(parts), SPENT])).tool_calls == [ToolCall(id=" c ", name=" Search ", arguments={})]


def test_calls_with_other_finish_reason_are_read() -> None:
    assert len(ask(replied(called(GOOD, reason="stop"))).tool_calls) == 1


@pytest.mark.parametrize("ids", [("a", "b", "c"), ("", "", "")], ids=["own-ids", "empty-ids"])
def test_equal_calls_are_all_kept(ids: tuple[str, ...]) -> None:
    parts = [call_part(index, GOOD, call_id=call_id, name="search") for index, call_id in enumerate(ids)]

    calls = ask(replied([*calling(parts), SPENT])).tool_calls

    assert calls == [ToolCall(id=call_id, name="search", arguments={"query": "pool"}) for call_id in ids]


def test_text_beside_call_keeps_its_spaces() -> None:
    parts = [call_part(0, GOOD, call_id="c1", name="search")]

    assert ask(replied([*calling(parts, text=" Ищу.\n"), SPENT])).content == " Ищу.\n"


def test_accepted_nesting_passes_tool_call_and_result() -> None:
    # Предел парсера (200) обязан оставаться ниже 255: глубже падают и вызов MCP, и JSON результата.
    [call] = ask(replied(called(nested(200)))).tool_calls
    record = ToolRecord(name=call.name, arguments=call.arguments, ok=False)
    result = AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL, answer=None, step_count=1, total_tokens=1, tool_calls=[record], pending=call
    )

    output = McpToolExecutorAdapter(Site().built()).execute("search_incidents", call.arguments)

    assert (json.loads(result.model_dump_json())["pending"]["arguments"], output.is_error) == (call.arguments, True)


@pytest.mark.parametrize("arguments", [[GOOD], ["{"], []], ids=["valid-call", "cut-call", "nothing"])
@pytest.mark.parametrize(
    ("reason", "text"),
    [("length", "finish_reason length"), ("content_filter", "finish_reason content_filter")],
    ids=["length", "content-filter"],
)
def test_cut_answer_breaks_the_run(arguments: list[str], reason: str, text: str) -> None:
    assert failed(replied(called(*arguments, reason=reason))) == contract(text)


REFUSED = [
    pytest.param(text_items(), id="text"),
    pytest.param(called(GOOD), id="valid-call"),
    pytest.param(called("{"), id="cut-call"),
    pytest.param([chunk(finish_reason="stop")], id="nothing"),
    pytest.param([chunk(finish_reason="content_filter")], id="content-filter"),
    pytest.param([], id="unfinished"),
]


@pytest.mark.parametrize("items", REFUSED)
def test_refusal_breaks_the_run(items: list[dict[str, Any]]) -> None:
    refusal = with_delta(chunk(), refusal=REFUSAL_TEXT)

    assert failed(replied([refusal, *items])) == contract("refusal")


UNFINISHED = [
    pytest.param(replied(text_items()[:2]), id="text"),
    pytest.param(replied(text_items()[:2], tail=b""), id="text-without-done"),
    pytest.param(replied([*called(GOOD)[:-2], SPENT]), id="call"),
    pytest.param(replied(called("{")[:-2]), id="cut-call"),
    pytest.param(replied([]), id="nothing"),
]


@pytest.mark.parametrize("response", UNFINISHED)
def test_answer_without_finish_reason_breaks_the_run(response: httpx2.Response) -> None:
    assert failed(response) == contract("no finish_reason")


def test_blank_finish_reason_is_no_reason() -> None:
    assert failed(replied([*text_items()[:2], chunk(finish_reason=""), SPENT])) == contract("no finish_reason")


def test_chunk_without_reason_after_stop_does_not_spoil_the_answer() -> None:
    assert ask(replied([*text_items()[:-1], chunk(), SPENT])).content == FINAL


def test_unknown_finish_reason_is_a_reason() -> None:
    assert ask(replied([chunk(FINAL), chunk(finish_reason="load"), SPENT])).content == FINAL


def test_last_reason_decides() -> None:
    stop, length = chunk(finish_reason="stop"), chunk(finish_reason="length")

    assert failed(replied([chunk(FINAL), stop, length])) == contract("finish_reason length")
    assert ask(replied([chunk(FINAL), length, stop])).content == FINAL


@pytest.mark.parametrize("text", ["", " ", " \n\t\u00a0"], ids=["empty", "space", "blank"])
def test_answer_without_text_and_calls_breaks_the_run(text: str) -> None:
    assert failed(replied(text_items(text))) == contract("empty answer")


def test_call_without_text_is_an_answer() -> None:
    reply = ask(replied(called(GOOD)))

    assert (reply.content, len(reply.tool_calls)) == ("", 1)


def test_tokens_are_prompt_and_completion() -> None:
    assert (ask(replied(text_items())).total_tokens, ask(replied(called(GOOD))).total_tokens) == (340, 340)


SMALL = ToolSpec(name="t", description="ы", parameters={}, is_destructive=False)
# `[[{"role": "user", "content": "ёж"}], [{"type": "function", "function": {"name": "t", "description": "ы", "parameters": {}}}]]`
# — JSON сообщений и инструментов; кириллические буквы — по два байта.
REQUEST_BYTES = len('[[{"role": "user", "content": "ёж"}], [{"type": "function", "function": {"name": "t", "description": "ы", "parameters": {}}}]]') + 3


@pytest.mark.parametrize(
    ("counted", "total"),
    [
        pytest.param([usage(prompt_tokens=300)], 300 + 700, id="no-completion"),
        pytest.param([usage(completion_tokens=40)], REQUEST_BYTES + 40, id="no-prompt"),
        pytest.param([usage(total_tokens=9999)], REQUEST_BYTES + 700, id="only-total"),
        pytest.param([], REQUEST_BYTES + 700, id="no-usage"),
        pytest.param([usage(prompt_tokens=0, completion_tokens=40)], 40, id="zero-prompt"),
        pytest.param([usage(prompt_tokens=300, completion_tokens=0)], 300, id="zero-completion"),
    ],
)
def test_missing_usage_is_estimated_from_above(counted: list[dict[str, Any]], total: int) -> None:
    fake = fake_of(replied([*text_items()[:-1], *counted]))

    reply = agent(fake, llm_max_tokens=700).generate([UserMessage(content="ёж")], [SMALL])

    assert reply.total_tokens == total


def test_estimate_counts_every_message_and_tool() -> None:
    fake = fake_of(replied(text_items()[:-1]))
    messages = [*turns("a", "ё"), ToolMessage(call_id="z", content="я" * 3000)]

    reply = agent(fake, llm_max_tokens=900).generate(messages, [SEARCH, ERASE])

    [body] = bodies(fake)
    assert reply.total_tokens == 900 + len(json.dumps([body["messages"], body["tools"]], ensure_ascii=False).encode())


def outcome(model: ChatAgentModel, messages: Sequence[AgentMessage] = TASK) -> str:
    try:
        model.generate(messages, [SEARCH])
    except (LLMUnavailableError, LLMContractError) as error:
        return str(error)
    return "ok"


def test_three_failures_stop_requests_for_thirty_seconds() -> None:
    clock = FakeClock()
    fake = fake_of(*(error_event_response() for _ in range(3)), replied(text_items()))
    model = agent(fake, clock)

    first = [outcome(model) for _ in range(4)]
    clock.advance(29.9)
    waiting = outcome(model), len(fake.tool_requests)
    clock.advance(0.1)
    after = outcome(model)

    assert (first, waiting, after) == ([FAILED, FAILED, FAILED, REJECTED], (REJECTED, 3), "ok")


ANSWERED = [
    pytest.param(text_items(), "ok", id="text"),
    pytest.param(called(GOOD), "ok", id="call"),
    pytest.param([with_delta(chunk(), refusal=REFUSAL_TEXT), *text_items()], "refusal", id="refusal"),
    pytest.param(called(GOOD, reason="length"), "finish_reason length", id="length"),
    pytest.param(called("{"), INVALID, id="invalid-arguments"),
    pytest.param(text_items(""), "empty answer", id="empty"),
    pytest.param(text_items()[:2], "no finish_reason", id="unfinished"),
]


@pytest.mark.parametrize(("items", "result"), ANSWERED)
def test_any_answer_starts_the_count_of_failures_again(items: list[dict[str, Any]], result: str) -> None:
    fails = [error_event_response() for _ in range(5)]
    model = agent(fake_of(*fails[:2], replied(items), *fails[2:]), FakeClock())

    assert [outcome(model) for _ in range(7)] == [FAILED, FAILED, result, FAILED, FAILED, FAILED, REJECTED]


def test_foreign_frame_does_not_reset_count_of_failures() -> None:
    foreign = replied([{"choices": [{"index": 0, "delta": {"content": 5}}]}])
    fails = [error_event_response() for _ in range(3)]
    model = agent(fake_of(*fails[:2], foreign, fails[2]), FakeClock())

    assert [outcome(model) for _ in range(5)] == [FAILED, FAILED, "foreign stream frame", FAILED, REJECTED]


def test_broken_frame_neither_counts_as_failure_nor_as_answer() -> None:
    broken = "broken stream frame"
    replies = [
        *(broken_frame_response() for _ in range(3)),
        *(error_event_response() for _ in range(2)),
        broken_frame_response(),
        error_event_response(),
    ]
    model = agent(fake_of(*replies), FakeClock())

    assert [outcome(model) for _ in range(8)] == [broken, broken, broken, FAILED, FAILED, broken, FAILED, REJECTED]


def test_tool_phase_of_triage_still_does_not_reset_the_count() -> None:
    fake = ReplayLLM(*(error_event_response() for _ in range(3)))

    assert outcomes(llm_triager(http_client=fake.client(), clock=FakeClock()), 4) == [FAILED, FAILED, FAILED, REJECTED]
    assert len(fake.tool_requests) == 3


def test_breaker_opened_by_others_stops_the_run_between_steps() -> None:
    fake = fake_of(replied(called(GOOD)), *(error_event_response() for _ in range(3)))
    chat = ChatModel(ExplicitSettings(), fake.client(), FakeClock())
    model, other = ChatAgentModel(chat, "inc-7"), ChatAgentModel(chat, "inc-8")

    turn = AssistantMessage(content="", tool_calls=[ToolCall(id="c0", name="search", arguments={"query": "pool"})])

    steps = [outcome(model), *(outcome(other) for _ in range(3))]
    steps.append(outcome(model, [*TASK, turn, ToolMessage(call_id="c0", content="x")]))

    assert (steps, len(fake.tool_requests)) == (["ok", FAILED, FAILED, FAILED, REJECTED], 4)


def test_record_names_incident_and_step(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(1)
    fake = fake_of(replied(called(GOOD)), replied(called(GOOD)), replied(text_items()))
    chat = ChatModel(ExplicitSettings(), fake.client())

    ChatAgentModel(chat, "inc-8").generate(TASK, [SEARCH])
    ChatAgentModel(chat, "inc-9").generate(turns("a"), [SEARCH])
    ChatAgentModel(chat, "inc-9").generate(turns("a", "b"), [SEARCH])

    assert llm_values(caplog.records, "incident_id", "step", "finish_reason", "input_tokens", phase="agent") == [
        ("INFO", "llm call", {"incident_id": incident, "step": step, "finish_reason": reason, "input_tokens": "300"})
        for incident, step, reason in (
            ("inc-8", "1", "'tool_calls'"),
            ("inc-9", "2", "'tool_calls'"),
            ("inc-9", "3", "'stop'"),
        )
    ]


def test_failed_and_rejected_requests_are_recorded(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(1)
    model = agent(fake_of(*(error_event_response() for _ in range(3))), FakeClock())

    for _ in range(4):
        outcome(model)

    assert llm_values(caplog.records, "incident_id", "step", "error", phase="agent") == [
        *[("INFO", "llm call failed", {"incident_id": "inc-7", "step": "1", "error": FAILED})] * 3,
        ("INFO", "llm call rejected", {"incident_id": "inc-7", "error": REJECTED}),
    ]


@pytest.mark.parametrize("items", [called("{"), text_items(""), text_items()[:2]], ids=["arguments", "empty", "unfinished"])
def test_answer_that_breaks_the_run_is_recorded_once(
    items: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(1)

    outcome(agent(fake_of(replied(items))))

    assert [kind for _, kind, _ in llm_values(caplog.records, phase="agent")] == ["llm call"]


def tool_reply(name: str, arguments: dict[str, Any], call_id: str) -> httpx2.Response:
    return chunks_response([*calling([call_part(0, json.dumps(arguments), call_id=call_id, name=name)]), SPENT])


def test_run_with_mcp_server_reads_and_waits_for_approval_of_note() -> None:
    site = Site()
    incident = site.incidents.create(ACME, IncidentIn(title="Pool is exhausted", description="ERR", source="alert", severity=Severity.LOW))
    note = {"incident_id": incident.id, "note": "План: поднять предел"}
    fake = fake_of(
        tool_reply("search_incidents", {"query": "pool"}, "c1"), tool_reply("add_incident_note", note, "c2")
    )

    result = AgentRunner(agent(fake), McpToolExecutorAdapter(site.built())).run("Investigate.", "Pool")

    [_, second] = bodies(fake)
    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=2,
        total_tokens=680,
        tool_calls=[ToolRecord(name="search_incidents", arguments={"query": "pool"}, ok=True)],
        pending=ToolCall(id="c2", name="add_incident_note", arguments=note),
    )
    assert [message["role"] for message in second["messages"]] == ["system", "user", "assistant", "tool"]
    assert incident.id in second["messages"][3]["content"]
    assert [tool["function"]["name"] for tool in second["tools"]] == [
        "search_incidents",
        "search_knowledge_base",
        "add_incident_note",
    ]


@pytest.mark.parametrize(
    ("response", "error"),
    [(error_event_response, LLMUnavailableError), (lambda: replied(called("{")), LLMContractError)],
    ids=["unavailable", "contract"],
)
def test_model_error_after_tool_call_goes_out_of_the_run(
    response: Callable[[], httpx2.Response], error: type[ModelError]
) -> None:
    fake = fake_of(tool_reply("search_incidents", {"query": "pool"}, "c1"), response())

    with pytest.raises(ModelError) as info:
        AgentRunner(agent(fake), McpToolExecutorAdapter(Site().built())).run("Investigate.", "Pool")

    assert type(info.value) is error


SECRETS = ("secret-system", "secret-goal-text", "secret-output", "secret-zebra", "secret-tool-name", "secret-answer", "secret-listed", "secret-description")
LEAKING = [
    pytest.param([*calling([call_part(0, '{"q": "secret-zebra"}', call_id="c1", name="secret-tool-name")], text="secret-answer"), SPENT], id="call"),
    pytest.param([*calling([call_part(0, '{"q": "secret-zebra"', call_id="c1", name="secret-tool-name")], text="secret-answer"), SPENT], id="invalid-arguments"),
    pytest.param([*calling([call_part(0, '["secret-zebra"]', call_id="c1", name="secret-tool-name")], text="secret-answer"), SPENT], id="not-an-object"),
    pytest.param([with_delta(chunk("secret-answer"), refusal="secret-answer"), chunk(finish_reason="stop")], id="refusal"),
    pytest.param([chunk("secret-answer")], id="unfinished"),
    pytest.param([chunk("secret-answer"), chunk(finish_reason="length")], id="length"),
    pytest.param([{"error": {"message": "secret-answer"}}], id="unavailable"),
]


@pytest.mark.parametrize("items", LEAKING)
def test_texts_of_run_are_not_shown(
    items: list[dict[str, Any]], caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    # SDK на DEBUG пишет запрос целиком. Общий уровень — вторым: `set_level` меняет и уровень самого сборщика.
    caplog.set_level("INFO", logger="openai")
    caplog.set_level(1)
    turn = AssistantMessage(content="", tool_calls=[ToolCall(id="c0", name="secret-tool-name", arguments={"q": "secret-zebra"})])
    messages: list[AgentMessage] = [
        SystemMessage(content="secret-system"),
        UserMessage(content="secret-goal-text"),
        turn,
        ToolMessage(call_id="c0", content="secret-output"),
    ]
    tool = ToolSpec(name="secret-listed", description="secret-description", parameters={}, is_destructive=True)
    model = agent(fake_of(replied(items)))
    shown = ""

    try:
        model.generate(messages, [tool])
    except ModelError as error:
        shown = "".join(traceback.format_exception(error)) + str(vars(error))

    assert leaked_parts(SECRETS, shown, caplog, capsys) == []
