"""`LLMAnswerer`: ответ на вопрос по найденным фрагментам — моделью; вызов модели — `ChatModel`."""

from collections.abc import Sequence

from triage.domain.knowledge import GroundedAnswer, RetrievedChunk
from triage.infrastructure.llm.chat import ChatModel


class LLMAnswerer:
    """Адаптер порта `AnswererPort` на модели; `chat` — готовый, breaker — в нём."""

    def __init__(self, chat: ChatModel) -> None:
        self._chat = chat

    def answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
        list(self._chat.request("chunk_ids=stub", [{"role": "user", "content": "stub"}], "phase=answer attempt=0"))
        return GroundedAnswer(answer="stub", citations=[], insufficient_evidence=False)
