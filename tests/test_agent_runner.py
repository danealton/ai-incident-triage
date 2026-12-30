"""`AgentRunner.run`: ход запуска, предохранители и итог (спека 07, раздел 2)."""

from collections.abc import Sequence
from typing import Any

import pytest
from fakes import FakeAgentModel, FakeTools, ModelDown, tool_output
from pydantic import ValidationError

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
    ToolResult,
    ToolSpec,
    UserMessage,
)
from triage.domain.errors import ModelError, ToolUnavailableError

INSTRUCTIONS = "Investigate the incident.\nUse the tools.\n"
# Пробелы и переводы строк — как в настоящем инциденте: текст доходит дословно.
GOAL = "Checkout is down.\n\n  504 from  gateway.\n"
ANSWER = "1. Restart the pool.\n2. Check  the limits.\n" + "Then watch the error rate. " * 5
# Имена не из спеки: набор инструментов агенту не известен заранее.
LOOK = ToolSpec(
    name="look",
    description="Find documents.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
    is_destructive=False,
)
WRITE = ToolSpec(name="write", description="Save a note.", parameters={"type": "object"}, is_destructive=True)

# Вторые — чтобы защита не держалась на одном имени, а вызов не путался с соседним.
FIND = LOOK.model_copy(update={"name": "find"})
ERASE = WRITE.model_copy(update={"name": "erase"})


def look(call_id: str, query: str) -> ToolCall:
    return ToolCall(id=call_id, name="look", arguments={"query": query})


def find(call_id: str, query: str) -> ToolCall:
    return ToolCall(id=call_id, name="find", arguments={"query": query})


def write(call_id: str, note: str) -> ToolCall:
    return ToolCall(id=call_id, name="write", arguments={"note": note})


def calling(text: str, tokens: int, *calls: ToolCall) -> LLMReply:
    return LLMReply(content=text, tool_calls=list(calls), total_tokens=tokens)


def final(text: str, tokens: int) -> LLMReply:
    return LLMReply(content=text, tool_calls=[], total_tokens=tokens)


def test_reply_without_calls_completes_run() -> None:
    runner = AgentRunner(FakeAgentModel(final(ANSWER, 70)), FakeTools(LOOK, WRITE))

    result = runner.run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(stop_reason=StopReason.COMPLETED, answer=ANSWER, step_count=1, total_tokens=70)


def test_model_gets_instructions_goal_and_tools() -> None:
    llm = FakeAgentModel(final("Done.", 70))

    # Порядок — не по алфавиту, мутирующий — первым.
    AgentRunner(llm, FakeTools(WRITE, LOOK)).run(INSTRUCTIONS, GOAL)

    assert llm.requests == [
        ([SystemMessage(content=INSTRUCTIONS), UserMessage(content=GOAL)], [WRITE, LOOK]),
    ]


def test_second_run_starts_from_scratch() -> None:
    # Первый запуск — с чтением и паузой: ни история, ни вызовы не переходят в следующий.
    llm = FakeAgentModel(
        calling("", 40, look("call-6", "pool")),
        calling("", 30, write("call-7", "Restart the pool.")),
        final("Renew the certificate.", 301),
    )
    tools = FakeTools(LOOK, WRITE)
    runner = AgentRunner(llm, tools)
    runner.run(INSTRUCTIONS, GOAL)
    tools.specs = (WRITE,)

    second = runner.run("Be brief.", "Login fails.")

    assert second == AgentResult(
        stop_reason=StopReason.COMPLETED, answer="Renew the certificate.", step_count=1, total_tokens=301
    )
    assert llm.requests[2] == ([SystemMessage(content="Be brief."), UserMessage(content="Login fails.")], [WRITE])


def test_destructive_call_waits_for_approval() -> None:
    save = ToolCall(id="call-7", name="write", arguments={"id": "e911", "note": "Restart the pool."})
    # Текст рядом с вызовом — не ответ: человек принял бы его за итог.
    llm = FakeAgentModel(LLMReply(content="Saving the plan.", tool_calls=[save], total_tokens=70))
    tools = FakeTools(LOOK, WRITE)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL, answer=None, step_count=1, total_tokens=70, pending=save
    )
    assert tools.executed == []


def test_first_of_two_destructive_calls_waits_for_approval() -> None:
    # Чтение между мутациями тоже не исполняется.
    first = ToolCall(id="call-9", name="write", arguments={"note": "Restart the pool."})
    second = ToolCall(id="call-2", name="write", arguments={"note": "Renew the certificate."})
    llm = FakeAgentModel(LLMReply(content="Saving both.", tool_calls=[first, look("call-5", "pool"), second], total_tokens=301))
    tools = FakeTools(LOOK, WRITE)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL, answer=None, step_count=1, total_tokens=301, pending=first
    )
    assert tools.executed == []


def test_tool_output_returns_to_model_and_run_goes_on() -> None:
    llm = FakeAgentModel(calling("Looking.", 70, look("call-7", "pool")), final(ANSWER, 301))
    tools = FakeTools(WRITE, LOOK)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.COMPLETED,
        answer=ANSWER,
        step_count=2,
        total_tokens=371,
        tool_calls=[ToolRecord(name="look", arguments={"query": "pool"}, ok=True)],
    )
    assert tools.executed == [("look", {"query": "pool"})]


def test_every_request_carries_whole_history() -> None:
    first, second = look("call-9", "pool"), look("call-2", "limits")
    llm = FakeAgentModel(calling("Looking.\n", 70, first), calling("One more.", 301, second), final("Done.", 5))
    tools = FakeTools(WRITE, LOOK)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    third = (
        [
            SystemMessage(content=INSTRUCTIONS),
            UserMessage(content=GOAL),
            AssistantMessage(content="Looking.\n", tool_calls=[first]),
            ToolMessage(call_id="call-9", content=tool_output(1, "look")),
            AssistantMessage(content="One more.", tool_calls=[second]),
            ToolMessage(call_id="call-2", content=tool_output(2, "look")),
        ],
        [WRITE, LOOK],
    )
    assert llm.requests[2:] == [third]
    assert tools.listed == 1
    assert result == AgentResult(
        stop_reason=StopReason.COMPLETED,
        answer="Done.",
        step_count=3,
        total_tokens=376,
        tool_calls=[
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
            ToolRecord(name="look", arguments={"query": "limits"}, ok=True),
        ],
    )


def test_calls_of_one_reply_run_in_order() -> None:
    first, second = look("call-9", "pool"), find("call-2", "limits")
    llm = FakeAgentModel(calling("", 70, first, second), final("Done.", 301))
    # Порядок набора — обратный порядку вызовов.
    tools = FakeTools(FIND, LOOK)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    turn = [
        AssistantMessage(content="", tool_calls=[first, second]),
        ToolMessage(call_id="call-9", content=tool_output(1, "look")),
        ToolMessage(call_id="call-2", content=tool_output(2, "find")),
    ]
    assert [messages[2:] for messages, _ in llm.requests] == [[], turn]
    assert tools.executed == [("look", {"query": "pool"}), ("find", {"query": "limits"})]
    assert result.tool_calls == [
        ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
        ToolRecord(name="find", arguments={"query": "limits"}, ok=True),
    ]
    assert result.step_count == 2


def test_reads_before_destructive_call_run_and_the_rest_do_not() -> None:
    # `id` мутаций — по возрастанию, в тесте двух мутаций — по убыванию: порядок решает ответ модели.
    save = write("call-3", "Restart the pool.")
    erase = ToolCall(id="call-5", name="erase", arguments={})
    llm = FakeAgentModel(
        calling("Saving.", 70, look("call-1", "pool"), find("call-2", "limits"), save, look("call-4", "disk"), erase)
    )
    tools = FakeTools(LOOK, FIND, ERASE, WRITE)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=1,
        total_tokens=70,
        tool_calls=[
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
            ToolRecord(name="find", arguments={"query": "limits"}, ok=True),
        ],
        pending=save,
    )
    assert tools.executed == [("look", {"query": "pool"}), ("find", {"query": "limits"})]


@pytest.mark.parametrize("name", ["write", "erase"])
def test_every_destructive_tool_waits_on_later_step_too(name: str) -> None:
    change = ToolCall(id="call-2", name=name, arguments={"note": "Restart the pool."})
    llm = FakeAgentModel(calling("", 70, look("call-1", "pool")), calling("Saving.", 301, change))
    tools = FakeTools(WRITE, LOOK, ERASE)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=2,
        total_tokens=371,
        tool_calls=[ToolRecord(name="look", arguments={"query": "pool"}, ok=True)],
        pending=change,
    )
    assert tools.executed == [("look", {"query": "pool"})]


def test_tool_error_returns_to_model_and_run_goes_on() -> None:
    first, second = look("call-9", "pool"), find("call-2", "limits")
    llm = FakeAgentModel(calling("", 70, first, second), final(ANSWER, 301))
    tools = FakeTools(FIND, LOOK)
    tools.failing = {"look"}

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.COMPLETED,
        answer=ANSWER,
        step_count=2,
        total_tokens=371,
        tool_calls=[
            ToolRecord(name="look", arguments={"query": "pool"}, ok=False),
            ToolRecord(name="find", arguments={"query": "limits"}, ok=True),
        ],
    )
    assert tools.executed == [("look", {"query": "pool"}), ("find", {"query": "limits"})]
    assert llm.requests[1][0][2:] == [
        AssistantMessage(content="", tool_calls=[first, second]),
        ToolMessage(call_id="call-9", content=tool_output(1, "look")),
        ToolMessage(call_id="call-2", content=tool_output(2, "find")),
    ]


def test_unknown_tool_is_refused_with_available_names() -> None:
    unknown = ToolCall(id="call-9", name="grep", arguments={"path": "../.env"})
    known = look("call-2", "pool")
    llm = FakeAgentModel(calling("", 70, unknown, known), final(ANSWER, 301))
    tools = FakeTools(WRITE, LOOK)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.COMPLETED,
        answer=ANSWER,
        step_count=2,
        total_tokens=371,
        tool_calls=[
            ToolRecord(name="grep", arguments={"path": "../.env"}, ok=False),
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
        ],
    )
    assert tools.executed == [("look", {"query": "pool"})]
    assert tools.listed == 1
    assert llm.requests[1][0][2:] == [
        AssistantMessage(content="", tool_calls=[unknown, known]),
        ToolMessage(call_id="call-9", content="unknown tool: grep; available tools: write, look"),
        ToolMessage(call_id="call-2", content=tool_output(1, "look")),
    ]


def test_failed_calls_of_any_step_do_not_stop_run_before_destructive_call() -> None:
    unknown = ToolCall(id="call-1", name="grep", arguments={})
    failing = look("call-2", "pool")
    save = write("call-4", "Restart the pool.")
    llm = FakeAgentModel(
        calling("", 70, unknown),
        calling("", 301, failing),
        # Имя с другим регистром — тоже неизвестное.
        calling("Saving.", 5, ToolCall(id="call-3", name="Look", arguments={"query": "disk"}), save),
    )
    tools = FakeTools(LOOK, WRITE)
    tools.failing = {"look"}

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=3,
        total_tokens=376,
        tool_calls=[
            ToolRecord(name="grep", arguments={}, ok=False),
            ToolRecord(name="look", arguments={"query": "pool"}, ok=False),
            ToolRecord(name="Look", arguments={"query": "disk"}, ok=False),
        ],
        pending=save,
    )
    assert tools.executed == [("look", {"query": "pool"})]
    refusal = "unknown tool: grep; available tools: look, write"
    assert llm.requests[2][0][2:] == [
        AssistantMessage(content="", tool_calls=[unknown]),
        ToolMessage(call_id="call-1", content=refusal),
        AssistantMessage(content="", tool_calls=[failing]),
        ToolMessage(call_id="call-2", content=tool_output(1, "look")),
    ]


# Второй предел больше умолчания; там же все вызовы неудачны.
@pytest.mark.parametrize(("limit", "failing"), [(1, set()), (8, {"look", "find"})])
def test_run_stops_at_step_limit(limit: int, failing: set[str]) -> None:
    queries = [f"query {number}" for number in range(limit)]
    # Дальше предела — готовый ответ: без предохранителя запуск закончился бы им.
    steps = [
        calling(
            "Looking.",
            70,
            look(f"look-{query}", query),
            find(f"find-{query}", query),
            ToolCall(id=f"grep-{query}", name="grep", arguments={"query": query}),
        )
        for query in queries
    ]
    llm = FakeAgentModel(*steps, final(ANSWER, 301))
    tools = FakeTools(LOOK, FIND)
    tools.failing = failing

    result = AgentRunner(llm, tools, max_steps=limit).run(INSTRUCTIONS, GOAL)

    # Вызовы последнего шага исполнены и записаны.
    assert result == AgentResult(
        stop_reason=StopReason.MAX_STEPS_REACHED,
        answer=None,
        step_count=limit,
        total_tokens=70 * limit,
        tool_calls=[
            ToolRecord(name=name, arguments={"query": query}, ok=name != "grep" and not failing)
            for query in queries
            for name in ("look", "find", "grep")
        ],
    )
    assert tools.executed == [(name, {"query": query}) for query in queries for name in ("look", "find")]
    # Последний запрос — как все: те же инструменты, история без добавок.
    requests = [(len(messages), specs) for messages, specs in llm.requests]
    assert requests == [(2 + 4 * number, [LOOK, FIND]) for number in range(limit)]


def test_step_limit_is_six_by_default() -> None:
    steps = [calling("", 70, look(f"call-{number}", f"query {number}")) for number in range(6)]
    llm = FakeAgentModel(*steps, final(ANSWER, 301))

    result = AgentRunner(llm, FakeTools(LOOK)).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.step_count) == (StopReason.MAX_STEPS_REACHED, 6)


def test_step_limit_is_the_same_for_every_run() -> None:
    steps = [calling("", 70, look(f"call-{number}", f"query {number}")) for number in range(4)]
    # Два готовых ответа: без предела каждый запуск закончился бы своим.
    llm = FakeAgentModel(*steps, final(ANSWER, 301), final(ANSWER, 301))
    runner = AgentRunner(llm, FakeTools(LOOK), max_steps=2)

    results = [runner.run(INSTRUCTIONS, GOAL) for _ in range(2)]

    assert [(result.stop_reason, result.step_count) for result in results] == [(StopReason.MAX_STEPS_REACHED, 2)] * 2


def test_answer_on_last_step_completes_run() -> None:
    # Два вызова в первом ответе: предел считает ответы модели, а не вызовы.
    llm = FakeAgentModel(calling("", 70, look("call-1", "pool"), look("call-2", "limits")), final(ANSWER, 301))

    result = AgentRunner(llm, FakeTools(LOOK), max_steps=2).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.answer) == (StopReason.COMPLETED, ANSWER)
    assert (result.step_count, result.total_tokens) == (2, 371)


def test_destructive_call_on_last_step_waits_for_approval() -> None:
    save = write("call-3", "Restart the pool.")
    erase = ToolCall(id="call-4", name="erase", arguments={})
    llm = FakeAgentModel(
        calling("", 70, look("call-1", "pool")), calling("Saving.", 301, look("call-2", "disk"), save, erase)
    )
    tools = FakeTools(LOOK, WRITE, ERASE)

    result = AgentRunner(llm, tools, max_steps=2).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=2,
        total_tokens=371,
        tool_calls=[
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
            ToolRecord(name="look", arguments={"query": "disk"}, ok=True),
        ],
        pending=save,
    )
    assert tools.executed == [("look", {"query": "pool"}), ("look", {"query": "disk"})]


@pytest.mark.parametrize("max_steps", [2, 6])
@pytest.mark.parametrize(
    "calls",
    [
        [find("call-2", "limits"), write("call-3", "Restart the pool.")],
        [write("call-2", "Restart the pool.")],
        [ToolCall(id="call-2", name="grep", arguments={})],
    ],
    ids=["read", "destructive", "unknown"],
)
def test_reply_over_token_budget_stops_run_before_its_calls(calls: list[ToolCall], max_steps: int) -> None:
    # Предел перейдён суммой: каждый ответ по отдельности — в бюджете.
    llm = FakeAgentModel(calling("", 70, look("call-1", "pool")), calling("Saving.", 31, *calls), final(ANSWER, 5))
    tools = FakeTools(LOOK, FIND, WRITE)

    result = AgentRunner(llm, tools, max_steps=max_steps, max_total_tokens=100).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.BUDGET_EXCEEDED,
        answer=None,
        step_count=2,
        total_tokens=101,
        tool_calls=[ToolRecord(name="look", arguments={"query": "pool"}, ok=True)],
    )
    assert tools.executed == [("look", {"query": "pool"})]
    assert len(llm.requests) == 2


def test_token_budget_is_twenty_thousand_by_default() -> None:
    llm = FakeAgentModel(calling("", 20_001, look("call-1", "pool")), final(ANSWER, 5))

    result = AgentRunner(llm, FakeTools(LOOK)).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.total_tokens) == (StopReason.BUDGET_EXCEEDED, 20_001)


def test_token_budget_is_the_same_for_every_run() -> None:
    # Предел переходит только сумма всех трёх ответов.
    steps = [calling("", tokens, look(f"call-{tokens}", f"query {tokens}")) for tokens in (40, 30, 31)]
    # Готовый ответ — второму запуску: без бюджета первый забрал бы все вызовы.
    llm = FakeAgentModel(*steps, *steps, final(ANSWER, 5))
    runner = AgentRunner(llm, FakeTools(LOOK), max_total_tokens=100)

    results = [runner.run(INSTRUCTIONS, GOAL) for _ in range(2)]

    assert [(result.stop_reason, result.step_count) for result in results] == [(StopReason.BUDGET_EXCEEDED, 3)] * 2


def test_run_goes_on_at_default_token_budget() -> None:
    llm = FakeAgentModel(calling("", 20_000, look("call-1", "pool")), final(ANSWER, 5))

    result = AgentRunner(llm, FakeTools(LOOK)).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.answer) == (StopReason.COMPLETED, ANSWER)


def test_calls_run_when_token_budget_is_spent_exactly() -> None:
    # Предел больше умолчания: переданное значение не урезается.
    llm = FakeAgentModel(
        calling("", 20_001, look("call-1", "pool")), calling("", 9_999, look("call-2", "limits")), final(ANSWER, 5)
    )
    tools = FakeTools(LOOK)

    result = AgentRunner(llm, tools, max_total_tokens=30_000).run(INSTRUCTIONS, GOAL)

    assert tools.executed == [("look", {"query": "pool"}), ("look", {"query": "limits"})]
    # Готовый ответ сверх бюджета уже оплачен: он и есть итог.
    assert (result.stop_reason, result.answer, result.total_tokens) == (StopReason.COMPLETED, ANSWER, 30_005)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (calling("", 100, look("call-1", "pool")), StopReason.MAX_STEPS_REACHED),
        (calling("", 100, write("call-1", "Restart the pool.")), StopReason.AWAITING_APPROVAL),
        (final(ANSWER, 101), StopReason.COMPLETED),
    ],
    ids=["read at limit", "destructive at limit", "answer over limit"],
)
def test_token_budget_does_not_replace_other_reasons_on_last_step(reply: LLMReply, reason: StopReason) -> None:
    runner = AgentRunner(FakeAgentModel(reply), FakeTools(LOOK, WRITE), max_steps=1, max_total_tokens=100)

    assert runner.run(INSTRUCTIONS, GOAL).stop_reason == reason


@pytest.mark.parametrize("sizes", [(1, 1, 1), (3,), (2, 1), (1, 2)], ids=str)
def test_third_identical_call_in_a_row_stops_run(sizes: tuple[int, ...]) -> None:
    # Одинаковые вызовы разложены по ответам; перед ними другой вызов, после третьего — мутация.
    batches = [[look(f"call-{step}-{number}", "pool") for number in range(size)] for step, size in enumerate(sizes)]
    batches[0].insert(0, find("call-first", "limits"))
    batches[-1].append(write("call-last", "Restart the pool."))
    llm = FakeAgentModel(*[calling("Looking.", 70, *batch) for batch in batches], final(ANSWER, 5))
    tools = FakeTools(LOOK, FIND, WRITE)

    # Три ответа — последний шаг: повтор важнее предела.
    result = AgentRunner(llm, tools, max_steps=3).run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(
        stop_reason=StopReason.LOOP_DETECTED,
        answer=None,
        step_count=len(sizes),
        total_tokens=70 * len(sizes),
        tool_calls=[
            ToolRecord(name="find", arguments={"query": "limits"}, ok=True),
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
            ToolRecord(name="look", arguments={"query": "pool"}, ok=True),
        ],
    )
    assert tools.executed == [("find", {"query": "limits"}), ("look", {"query": "pool"}), ("look", {"query": "pool"})]
    assert len(llm.requests) == len(sizes)


def test_key_order_does_not_hide_repeated_call() -> None:
    straight = {"query": "pool", "filter": {"team": "core", "days": 7}}
    shuffled = {"filter": {"days": 7, "team": "core"}, "query": "pool"}
    calls = [ToolCall(id=f"call-{n}", name="look", arguments=a) for n, a in enumerate([straight, shuffled, straight])]
    llm = FakeAgentModel(calling("", 70, *calls), final(ANSWER, 5))
    tools = FakeTools(LOOK)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, len(tools.executed)) == (StopReason.LOOP_DETECTED, 2)


class _FailsOnce(FakeTools):
    """Первый вызов — ошибка, остальные — успех."""

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        result = super().execute(name, arguments)
        return result.model_copy(update={"is_error": len(self.executed) == 1})


def test_repeated_call_stops_run_whatever_its_outcome() -> None:
    llm = FakeAgentModel(*[calling("", 70, look(f"call-{number}", "pool")) for number in range(3)], final(ANSWER, 5))

    result = AgentRunner(llm, _FailsOnce(LOOK)).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, [call.ok for call in result.tool_calls]) == (StopReason.LOOP_DETECTED, [False, True])


def test_repeated_unknown_tool_stops_run() -> None:
    calls = [ToolCall(id=f"call-{number}", name="grep", arguments={}) for number in range(3)]
    llm = FakeAgentModel(*[calling("", 70, call) for call in calls], final(ANSWER, 5))

    result = AgentRunner(llm, FakeTools(LOOK)).run(INSTRUCTIONS, GOAL)

    refused = ToolRecord(name="grep", arguments={}, ok=False)
    assert (result.stop_reason, result.tool_calls) == (StopReason.LOOP_DETECTED, [refused, refused])


def test_repeats_are_counted_anew_in_every_run() -> None:
    same = [look(f"call-{number}", "pool") for number in range(3)]
    # Последний готовый ответ — чтобы без остановки по повтору ответов хватило всем запускам.
    llm = FakeAgentModel(
        calling("", 70, *same), *[calling("", 70, *same[:2]), final(ANSWER, 5)] * 2, final(ANSWER, 5)
    )
    runner = AgentRunner(llm, FakeTools(LOOK))

    results = [runner.run(INSTRUCTIONS, GOAL) for _ in range(3)]

    assert [result.stop_reason for result in results] == [
        StopReason.LOOP_DETECTED,
        StopReason.COMPLETED,
        StopReason.COMPLETED,
    ]


@pytest.mark.parametrize(
    "calls",
    [
        [("look", "pool")] * 2,
        [("look", "pool"), ("look", "pool"), ("find", "pool"), ("look", "pool"), ("look", "pool")],
        [("look", "pool"), ("look", "limits"), ("look", "limits"), ("look", "pool"), ("look", "limits")],
        [("look", "pool"), ("look", "pool"), ("look", "Pool")],
        [("look", "pool"), ("find", "pool"), ("look", "pool")],
        [("look", "pool"), ("look", "pool"), ("grep", "pool"), ("look", "pool"), ("look", "pool")],
    ],
    ids=["two in a row", "interrupted", "other arguments", "other case", "other tool", "interrupted by unknown"],
)
@pytest.mark.parametrize("one_reply", [True, False])
def test_run_goes_on_without_three_identical_calls_in_a_row(calls: list[tuple[str, str]], one_reply: bool) -> None:
    batch = [ToolCall(id=f"call-{n}", name=name, arguments={"query": query}) for n, (name, query) in enumerate(calls)]
    replies = [calling("", 70, *batch)] if one_reply else [calling("", 70, call) for call in batch]
    llm = FakeAgentModel(*replies, final(ANSWER, 5))
    tools = FakeTools(LOOK, FIND)

    result = AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.answer) == (StopReason.COMPLETED, ANSWER)
    assert tools.executed == [(name, {"query": query}) for name, query in calls if name != "grep"]


@pytest.mark.parametrize(
    "other",
    [
        {"query": "pool", "filter": {"team": "core", "days": 30}},
        {"query": "pool"},
        {"query": "pool", "filter": {"team": "core", "days": 7}, "limit": 5},
        {"text": "pool", "filter": {"team": "core", "days": 7}},
    ],
    ids=["nested value", "key removed", "key added", "key renamed"],
)
def test_call_with_partly_same_arguments_is_not_repeat(other: dict[str, Any]) -> None:
    same = {"query": "pool", "filter": {"team": "core", "days": 7}}
    calls = [ToolCall(id=f"call-{n}", name="look", arguments=a) for n, a in enumerate([same, same, other])]
    tools = FakeTools(LOOK)

    result = AgentRunner(FakeAgentModel(calling("", 70, *calls), final(ANSWER, 5)), tools).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, len(tools.executed)) == (StopReason.COMPLETED, 3)


def test_destructive_call_goes_before_later_repeats() -> None:
    save = write("call-0", "Restart the pool.")
    llm = FakeAgentModel(calling("", 70, save, *[look(f"call-{number}", "pool") for number in range(1, 4)]))

    result = AgentRunner(llm, FakeTools(LOOK, WRITE)).run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.pending) == (StopReason.AWAITING_APPROVAL, save)


def test_token_budget_goes_before_repeated_call() -> None:
    calls = [look(f"call-{number}", "pool") for number in range(3)]
    runner = AgentRunner(FakeAgentModel(calling("", 101, *calls)), FakeTools(LOOK), max_total_tokens=100)

    result = runner.run(INSTRUCTIONS, GOAL)

    assert (result.stop_reason, result.tool_calls) == (StopReason.BUDGET_EXCEEDED, [])


class _ToolsDown(ToolUnavailableError):
    """Как в адаптере: отказ — подкласс доменной ошибки."""


class _FailingModel(FakeAgentModel):
    """Запрос номер `fails_at` — отказ `error`; следующий снова отвечает: повтор запроса был бы виден."""

    def __init__(self, error: Exception, fails_at: int, *replies: LLMReply) -> None:
        super().__init__(*replies)
        self.asked = 0
        self._error = error
        self._fails_at = fails_at

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        self.asked += 1
        if self.asked == self._fails_at:
            raise self._error
        return super().generate(messages, tools)


class _FailingTools(FakeTools):
    """Вызов номер `fails_at` — отказ `error`; следующий снова исполняется."""

    def __init__(self, error: Exception, fails_at: int, *specs: ToolSpec) -> None:
        super().__init__(*specs)
        self.asked = 0
        self._error = error
        self._fails_at = fails_at

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        self.asked += 1
        if self.asked == self._fails_at:
            raise self._error
        return super().execute(name, arguments)


class _NoTools(FakeTools):
    """Список инструментов недоступен."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self._error = error

    def list_tools(self) -> list[ToolSpec]:
        self.listed += 1
        raise self._error


@pytest.mark.parametrize("fails_at", [1, 2])
def test_model_failure_reaches_caller(fails_at: int) -> None:
    error = ModelDown("model is down")
    llm = _FailingModel(error, fails_at, calling("", 70, look("call-1", "pool")), final(ANSWER, 5))

    # Второй запрос — последний: отказ не подменяется и пределом шагов.
    with pytest.raises(ModelError) as caught:
        AgentRunner(llm, FakeTools(LOOK), max_steps=2).run(INSTRUCTIONS, GOAL)

    assert caught.value is error
    assert llm.asked == fails_at


@pytest.mark.parametrize("fails_at", [1, 2])
def test_unavailable_tool_reaches_caller(fails_at: int) -> None:
    error = _ToolsDown("notes are down")
    calls = [look("call-1", "pool"), look("call-2", "limits"), look("call-3", "disk")]
    llm = FakeAgentModel(calling("", 70, *calls), final(ANSWER, 5))
    tools = _FailingTools(error, fails_at, LOOK)

    with pytest.raises(ToolUnavailableError) as caught:
        AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert caught.value is error
    # Ни повтора, ни остатка ответа, ни нового запроса к модели.
    assert (tools.asked, len(llm.requests)) == (fails_at, 1)


def test_unavailable_tool_on_last_step_reaches_caller() -> None:
    error = _ToolsDown("notes are down")
    llm = FakeAgentModel(
        calling("", 70, look("call-1", "pool")), calling("", 5, look("call-2", "limits")), final(ANSWER, 5)
    )
    tools = _FailingTools(error, 2, LOOK)

    with pytest.raises(ToolUnavailableError) as caught:
        AgentRunner(llm, tools, max_steps=2).run(INSTRUCTIONS, GOAL)

    assert caught.value is error
    assert (tools.asked, len(llm.requests)) == (2, 2)


def test_run_after_failure_starts_from_scratch() -> None:
    llm = _FailingModel(ModelDown("model is down"), 2, calling("", 70, look("call-1", "pool")), final(ANSWER, 5))
    runner = AgentRunner(llm, FakeTools(LOOK))
    with pytest.raises(ModelError):
        runner.run(INSTRUCTIONS, GOAL)

    result = runner.run(INSTRUCTIONS, GOAL)

    assert result == AgentResult(stop_reason=StopReason.COMPLETED, answer=ANSWER, step_count=1, total_tokens=5)


def test_unavailable_tool_list_reaches_caller() -> None:
    error = _ToolsDown("tool server is down")
    llm = FakeAgentModel(final(ANSWER, 5))
    tools = _NoTools(error)

    with pytest.raises(ToolUnavailableError) as caught:
        AgentRunner(llm, tools).run(INSTRUCTIONS, GOAL)

    assert caught.value is error
    assert (tools.listed, llm.requests) == (1, [])


def test_stop_reasons_are_contract_strings() -> None:
    assert {reason.name: reason.value for reason in StopReason} == {
        "COMPLETED": "completed",
        "MAX_STEPS_REACHED": "max_steps_reached",
        "BUDGET_EXCEEDED": "budget_exceeded",
        "LOOP_DETECTED": "loop_detected",
        "AWAITING_APPROVAL": "awaiting_approval",
    }


def test_tool_spec_must_say_whether_it_is_destructive() -> None:
    with pytest.raises(ValidationError) as caught:
        ToolSpec.model_validate({"name": "look", "description": "Find documents.", "parameters": {}})

    [error] = caught.value.errors()
    assert (error["type"], error["loc"]) == ("missing", ("is_destructive",))


def test_tool_result_must_say_whether_it_is_error() -> None:
    with pytest.raises(ValidationError) as caught:
        ToolResult.model_validate({"content": "No documents."})

    [error] = caught.value.errors()
    assert (error["type"], error["loc"]) == ("missing", ("is_error",))
