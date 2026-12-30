"""`ChatAgentModel`: ход агента — моделью; вызов модели — `ChatModel`."""

from collections.abc import Sequence

from triage.domain.agent import AgentMessage, LLMReply, ToolSpec
from triage.infrastructure.llm.chat import ChatModel


class ChatAgentModel:
    """Адаптер порта `LLMPort` на модели, на один запуск; `chat` — готовый, breaker — в нём.

    `incident_id` — только для записи `triage.llm`.
    """

    def __init__(self, chat: ChatModel, incident_id: str) -> None:
        pass

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        """Следующий ход модели; `tools` непуст. Повтора нет."""
        return LLMReply(content="", tool_calls=[], total_tokens=0)
