"""Агент: цикл запросов к модели с инструментами."""

from triage.domain.agent import (
    AgentResult,
    AgentState,
    AssistantMessage,
    StopReason,
    SystemMessage,
    ToolCall,
    ToolMessage,
    ToolRecord,
    UserMessage,
)
from triage.domain.ports import LLMPort, ToolExecutorPort


class AgentRunner:
    """Ведёт запуск агента через порты модели и инструментов."""

    def __init__(self, llm: LLMPort, tools: ToolExecutorPort) -> None:
        self._llm = llm
        self._tools = tools

    def run(self, instructions: str, goal: str) -> AgentResult:
        """`instructions` — доверенные указания, `goal` — задание с недоверенным текстом: это разные сообщения."""
        state = AgentState(goal=goal)
        tools = self._tools.list_tools()
        # Имя не отсюда — пауза: исполняется только то, о чём известно, что это чтение.
        reads = {tool.name for tool in tools if not tool.is_destructive}
        while True:
            reply = self._llm.generate(
                [SystemMessage(content=instructions), UserMessage(content=state.goal), *state.messages], tools
            )
            state.step_count += 1
            state.total_tokens += reply.total_tokens
            if not reply.tool_calls:
                return _result(state, StopReason.COMPLETED, answer=reply.content)
            state.messages.append(AssistantMessage(content=reply.content, tool_calls=reply.tool_calls))
            for call in reply.tool_calls:
                if call.name not in reads:
                    return _result(state, StopReason.AWAITING_APPROVAL, pending=call)
                self._execute(state, call)

    def _execute(self, state: AgentState, call: ToolCall) -> None:
        """Вызов инструмента; вывод — в историю, запись о вызове — в итог."""
        result = self._tools.execute(call.name, call.arguments)
        state.messages.append(ToolMessage(call_id=call.id, content=result.content))
        state.tool_calls.append(ToolRecord(name=call.name, arguments=call.arguments, ok=True))


def _result(
    state: AgentState, reason: StopReason, answer: str | None = None, pending: ToolCall | None = None
) -> AgentResult:
    return AgentResult(
        stop_reason=reason,
        answer=answer,
        step_count=state.step_count,
        total_tokens=state.total_tokens,
        tool_calls=state.tool_calls,
        pending=pending,
    )
