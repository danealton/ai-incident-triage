"""`LLMAnswerer`: ответ на вопрос по найденным фрагментам — моделью; вызов модели — `ChatModel`."""

from collections.abc import Generator, Sequence

from openai.types.shared_params import ResponseFormatJSONSchema

from triage.domain.events import Delta
from triage.domain.knowledge import Citation, GroundedAnswer, RetrievedChunk
from triage.infrastructure.llm.chat import ChatModel, Reply
from triage.infrastructure.llm.prompt import ANSWER_PROMPT, question_message
from triage.infrastructure.llm.schemas import LLMAnswer

# Как у триажа: схема в strict-режиме, общий словарь модуля — SDK его не меняет.
RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {"name": "answer", "strict": True, "schema": LLMAnswer.model_json_schema()},
}


class LLMAnswerer:
    """Адаптер порта `AnswererPort` на модели; `chat` — готовый, breaker — в нём."""

    def __init__(self, chat: ChatModel) -> None:
        self._chat = chat

    def answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
        reply = _reply_of(
            self._chat.request(
                f"chunk_ids={','.join(chunk.chunk_id for chunk in chunks)}",
                [
                    {"role": "system", "content": ANSWER_PROMPT},
                    {"role": "user", "content": question_message(question, chunks)},
                ],
                "phase=answer attempt=1",
                response_format=RESPONSE_FORMAT,
            )
        )
        answer = LLMAnswer.model_validate_json(reply.content)
        return GroundedAnswer(
            answer=answer.answer,
            citations=[Citation(chunk_id=cited.chunk_id, quote=cited.quote) for cited in answer.citations],
            insufficient_evidence=answer.insufficient_evidence,
        )


def _reply_of(request: Generator[Delta, None, Reply]) -> Reply:
    """Ответ модели целиком; события генерации порту не нужны."""
    replies: list[Reply] = []

    def whole() -> Generator[Delta]:
        replies.append((yield from request))

    list(whole())
    return replies[0]
