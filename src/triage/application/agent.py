"""Агент: цикл запросов к модели с инструментами."""

from triage.domain.agent import AgentResult, StopReason
from triage.domain.ports import LLMPort, ToolExecutorPort


class AgentRunner:
    """Ведёт запуск агента через порты модели и инструментов."""

    def __init__(self, llm: LLMPort, tools: ToolExecutorPort) -> None:
        self._llm = llm
        self._tools = tools

    def run(self, instructions: str, goal: str) -> AgentResult:
        """`instructions` — доверенные указания, `goal` — задание с недоверенным текстом: это разные сообщения."""
        return AgentResult(stop_reason=StopReason.COMPLETED, answer="", step_count=0, total_tokens=0)
