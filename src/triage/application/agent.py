"""Агент: цикл запросов к модели с инструментами."""

from triage.domain.agent import AgentResult, StopReason, SystemMessage, UserMessage
from triage.domain.ports import LLMPort, ToolExecutorPort


class AgentRunner:
    """Ведёт запуск агента через порты модели и инструментов."""

    def __init__(self, llm: LLMPort, tools: ToolExecutorPort) -> None:
        self._llm = llm
        self._tools = tools

    def run(self, instructions: str, goal: str) -> AgentResult:
        """`instructions` — доверенные указания, `goal` — задание с недоверенным текстом: это разные сообщения."""
        reply = self._llm.generate(
            [SystemMessage(content=instructions), UserMessage(content=goal)], self._tools.list_tools()
        )
        if reply.tool_calls:
            # Любой вызов — пауза: исполнения ещё нет.
            return AgentResult(
                stop_reason=StopReason.AWAITING_APPROVAL,
                answer=None,
                step_count=1,
                total_tokens=reply.total_tokens,
                pending=reply.tool_calls[0],
            )
        return AgentResult(
            stop_reason=StopReason.COMPLETED,
            answer=reply.content,
            step_count=1,
            total_tokens=reply.total_tokens,
        )
