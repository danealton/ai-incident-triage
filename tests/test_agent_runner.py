"""`AgentRunner.run`: ход запуска, предохранители и итог (спека 07, раздел 2)."""

import pytest
from fakes import FakeAgentModel, FakeTools
from pydantic import ValidationError

from triage.application.agent import AgentRunner
from triage.domain.agent import (
    AgentResult,
    LLMReply,
    StopReason,
    SystemMessage,
    ToolSpec,
    UserMessage,
)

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
    llm = FakeAgentModel(final("Restart the pool.", 70), final("Renew the certificate.", 301))
    tools = FakeTools(LOOK)
    runner = AgentRunner(llm, tools)
    runner.run(INSTRUCTIONS, GOAL)
    tools.specs = (WRITE,)

    second = runner.run("Be brief.", "Login fails.")

    assert second == AgentResult(
        stop_reason=StopReason.COMPLETED, answer="Renew the certificate.", step_count=1, total_tokens=301
    )
    assert llm.requests[1] == ([SystemMessage(content="Be brief."), UserMessage(content="Login fails.")], [WRITE])


def test_tool_spec_must_say_whether_it_is_destructive() -> None:
    with pytest.raises(ValidationError) as caught:
        ToolSpec.model_validate({"name": "look", "description": "Find documents.", "parameters": {}})

    [error] = caught.value.errors()
    assert (error["type"], error["loc"]) == ("missing", ("is_destructive",))
