"""Фейк LLM-провайдера на уровне транспорта: ответ `chat.completions` SSE-чанками, запросы — для проверки."""

import itertools
import json
from typing import Any

import httpx2

# Ответ модели по схеме LLMTriage (спека 04, раздел 3.1): категория database, оценка выше medium.
MODEL_ANSWER: dict[str, Any] = {
    "reasoning": "Deadlock in orders points to the database.",
    "severity": "high",
    "category": "database",
    "summary": "Checkout fails on a database deadlock",
    "suggested_actions": ["Inspect lock waits", "Roll back the last migration"],
    "confidence": 0.8,
}


def chunk(
    content: str | None = None,
    *,
    role: str | None = None,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    delta = {
        key: value
        for key, value in (("role", role), ("content", content))
        if value is not None
    }
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "fake",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


def streamed(text: str) -> list[dict[str, Any]]:
    """Как у Ollama: первый чанк — только роль, текст разрезан посреди значений, последний — без текста."""
    cuts = [0, len(text) // 3, 2 * len(text) // 3, len(text)]
    parts = [chunk(text[start:end]) for start, end in itertools.pairwise(cuts)]
    return [chunk(role="assistant"), *parts, chunk(finish_reason="stop")]


def sse_body(items: list[dict[str, Any]]) -> bytes:
    """События SSE `data: <json>` и `[DONE]` в конце, как у провайдера."""
    events = "".join(f"data: {json.dumps(item)}\n\n" for item in items)
    return f"{events}data: [DONE]\n\n".encode()


class FakeLLM:
    """Отвечает на каждый запрос текстом `text` в SSE и запоминает запросы."""

    def __init__(self, text: str = json.dumps(MODEL_ANSWER)) -> None:
        self.requests: list[httpx2.Request] = []
        self._text = text

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_body(streamed(self._text)),
        )
