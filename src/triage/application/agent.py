"""Агент: цикл запросов к модели с инструментами."""

from collections.abc import Iterable

from triage.domain.agent import (
    AgentResult,
    AgentState,
    AssistantMessage,
    StopReason,
    SystemMessage,
    ToolCall,
    ToolMessage,
    ToolRecord,
    ToolResult,
    UserMessage,
)
from triage.domain.ports import LLMPort, ToolExecutorPort


class AgentRunner:
    """Ведёт запуск агента через порты модели и инструментов.

    Пределы одного запуска, от 1: `max_steps` — ответов модели, `max_total_tokens` — токенов за все ответы.
    """

    def __init__(
        self, llm: LLMPort, tools: ToolExecutorPort, max_steps: int = 6, max_total_tokens: int = 20_000
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._max_steps = max_steps
        self._max_total_tokens = max_total_tokens

    def run(self, instructions: str, goal: str) -> AgentResult:
        """`instructions` — доверенные указания, `goal` — задание с недоверенным текстом: это разные сообщения."""
        state = AgentState(goal=goal)
        tools = self._tools.list_tools()
        specs = {tool.name: tool for tool in tools}
        while state.step_count < self._max_steps:
            reply = self._llm.generate(
                [SystemMessage(content=instructions), UserMessage(content=state.goal), *state.messages], tools
            )
            state.step_count += 1
            state.total_tokens += reply.total_tokens
            if not reply.tool_calls:
                return _result(state, StopReason.COMPLETED, answer=reply.content)
            if state.total_tokens > self._max_total_tokens:
                return _result(state, StopReason.BUDGET_EXCEEDED)
            state.messages.append(AssistantMessage(content=reply.content, tool_calls=reply.tool_calls))
            for call in reply.tool_calls:
                if _is_third_in_a_row(state, call):
                    return _result(state, StopReason.LOOP_DETECTED)
                spec = specs.get(call.name)
                if spec is None:
                    _record(state, call, _unknown(call.name, specs))
                elif spec.is_destructive:
                    return _result(state, StopReason.AWAITING_APPROVAL, pending=call)
                else:
                    _record(state, call, self._tools.execute(call.name, call.arguments))
        return _result(state, StopReason.MAX_STEPS_REACHED)


def _is_third_in_a_row(state: AgentState, call: ToolCall) -> bool:
    """Два последних вызова — те же имя и аргументы; исход и граница шагов не важны."""
    return [(done.name, done.arguments) for done in state.tool_calls[-2:]] == [(call.name, call.arguments)] * 2


def _unknown(name: str, known: Iterable[str]) -> ToolResult:
    """Модель придумала инструмент: ошибка подсказывает, какие есть."""
    return ToolResult(content=f"unknown tool: {name}; available tools: {', '.join(known)}", is_error=True)


def _record(state: AgentState, call: ToolCall, result: ToolResult) -> None:
    """Вывод — в историю для модели, запись о вызове — в итог."""
    state.messages.append(ToolMessage(call_id=call.id, content=result.content))
    state.tool_calls.append(ToolRecord(name=call.name, arguments=call.arguments, ok=not result.is_error))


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
