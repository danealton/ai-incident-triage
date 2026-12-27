"""`LLMAnswerer`: ответ на вопрос по найденным фрагментам — моделью; вызов модели — `ChatModel`."""

import re
from collections.abc import Generator, Sequence

from openai.types.chat import ChatCompletionMessageParam
from openai.types.shared_params import ResponseFormatJSONSchema

from triage.domain.events import Delta
from triage.domain.knowledge import (
    Citation,
    GroundedAnswer,
    RetrievedChunk,
    citation_errors,
)
from triage.infrastructure.llm.chat import ChatModel, Rejected
from triage.infrastructure.llm.prompt import ANSWER_PROMPT, question_message
from triage.infrastructure.llm.schemas import LLMAnswer

# Как у триажа: схема в strict-режиме, общий словарь модуля — SDK его не меняет.
RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {"name": "answer", "strict": True, "schema": LLMAnswer.model_json_schema()},
}

# Место, где слово не разрезано.
WHOLE = r"(?!(?<=\w)\w)"
# Модель меняет вид кавычек (спека 06, раздел 5).
SAME_MARKS = str.maketrans("'", '"')


class LLMAnswerer:
    """Адаптер порта `AnswererPort` на модели; `chat` — готовый, breaker — в нём."""

    def __init__(self, chat: ChatModel) -> None:
        self._chat = chat

    def answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
        """Ответ, который прошёл схему и правило цитат, не больше одного повтора."""
        subject = f"chunk_ids={','.join(chunk.chunk_id for chunk in chunks)}"
        self._chat.admit(subject)
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": ANSWER_PROMPT},
            {"role": "user", "content": question_message(question, chunks)},
        ]

        def accept(answer: LLMAnswer) -> GroundedAnswer | Rejected:
            grounded = _grounded(answer, chunks)
            errors = citation_errors(grounded, chunks)
            return Rejected("\n".join(errors)) if errors else grounded

        return _result_of(
            self._chat.answer(subject, messages, RESPONSE_FORMAT, LLMAnswer.model_validate_json, accept)
        )


def _grounded(answer: LLMAnswer, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
    """Ответ без обоснования; цитаты — текстом фрагментов. У чужого `chunk_id` фрагмента нет: цитата остаётся своей."""
    contents = {chunk.chunk_id: chunk.content for chunk in chunks}
    return GroundedAnswer(
        answer=answer.answer,
        citations=[
            Citation(chunk_id=cited.chunk_id, quote=_literal(cited.quote, contents.get(cited.chunk_id, cited.quote)))
            for cited in answer.citations
        ],
        insufficient_evidence=answer.insufficient_evidence,
    )


def _literal(quote: str, content: str) -> str:
    """Текст фрагмента, который процитировала модель; не нашёлся — цитата как есть, её отвергнет правило цитат."""
    words = quote.split()
    if not words:
        return quote
    # Дословное — первым: без учёта пробелов `now here` нашлось бы в `nowhere`.
    exact = re.search(WHOLE + r"\s+".join(map(re.escape, words)) + WHOLE, content)
    return exact.group() if exact else _similar("".join(words), content) or quote


def _similar(text: str, content: str) -> str | None:
    """Первое место, равное `text` без учёта пробелов и вида кавычек, до целых слов; нет его — `None`.

    `find`, а не регулярное выражение: на тексте из одной буквы оно перебирало бы варианты секундами.
    """
    found = "".join(content.split()).translate(SAME_MARKS).find(text.translate(SAME_MARKS))
    if found < 0:
        return None
    places = [place for place, char in enumerate(content) if not char.isspace()]
    first, last = places[found], places[found + len(text) - 1]
    pieces = re.finditer(r"\w+|\W", content)
    return "".join(piece.group() for piece in pieces if piece.end() > first and piece.start() <= last)


def _result_of(stream: Generator[Delta, None, GroundedAnswer]) -> GroundedAnswer:
    """Результат потока; события генерации порту не нужны."""
    results: list[GroundedAnswer] = []

    def whole() -> Generator[Delta]:
        results.append((yield from stream))

    list(whole())
    return results[0]
