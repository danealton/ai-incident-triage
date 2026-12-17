"""Фейк LLM-провайдера на уровне транспорта: ответ `chat.completions` SSE-чанками, запросы — для проверки."""

import itertools
import json
from collections.abc import Iterator
from typing import Any, Literal

import httpx2
import pytest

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


def sse_events(items: list[dict[str, Any]]) -> bytes:
    """События SSE `data: <json>` без конца стрима."""
    return "".join(f"data: {json.dumps(item)}\n\n" for item in items).encode()


def sse_body(items: list[dict[str, Any]]) -> bytes:
    """События SSE `data: <json>` и `[DONE]` в конце, как у провайдера."""
    return sse_events(items) + b"data: [DONE]\n\n"


# Тело ответа провайдера с отказом: в ошибке адаптера и в логах его быть не должно.
BODY_MARKER = "provider-body-marker"
ERROR_BODY: dict[str, Any] = {"error": {"message": f"provider failed: {BODY_MARKER}"}}
SSE = {"content-type": "text/event-stream"}
# Как у Ollama при include_usage: отдельный последний чанк без choices.
USAGE_CHUNK: dict[str, Any] = {
    "id": "chatcmpl-fake",
    "object": "chat.completion.chunk",
    "created": 0,
    "model": "fake",
    "choices": [],
    "usage": {"prompt_tokens": 18, "completion_tokens": 9, "total_tokens": 27},
}


def wants_usage(request: httpx2.Request) -> bool:
    """Просит ли запрос `usage` в стриме: Ollama шлёт его только при `include_usage: true`."""
    options = json.loads(request.content).get("stream_options", {})
    return options.get("include_usage") is True


def answer_response(text: str = json.dumps(MODEL_ANSWER), *, include_usage: bool = False) -> httpx2.Response:
    """Успешный ответ: текст модели SSE-чанками, при `include_usage` — и чанк `usage` в конце."""
    items = [*streamed(text), *([USAGE_CHUNK] if include_usage else [])]
    return httpx2.Response(200, headers=SSE, content=sse_body(items))


def status_response(status: int) -> httpx2.Response:
    """Отказ провайдера статусом HTTP с телом `ERROR_BODY`."""
    return httpx2.Response(status, json=ERROR_BODY)


class FakeLLM:
    """Отвечает на каждый запрос текстом `text` в SSE и запоминает запросы."""

    def __init__(self, text: str = json.dumps(MODEL_ANSWER)) -> None:
        self.requests: list[httpx2.Request] = []
        self._text = text

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return answer_response(self._text, include_usage=wants_usage(request))


# Статус HTTP, сбой транспорта (класс: на каждый запрос — свежее исключение),
# обрыв стрима после двух чанков или событие ошибки в стриме (так Ollama сообщает о сбое модели).
Failure = int | type[httpx2.TransportError] | Literal["midstream-drop", "error-event"]


class DroppedStream(httpx2.SyncByteStream):
    """Два чанка ответа, затем соединение рвётся."""

    def __iter__(self) -> Iterator[bytes]:
        yield sse_events(streamed(json.dumps(MODEL_ANSWER))[:2])
        raise httpx2.ReadError("connection reset by peer")


class FailingLLM:
    """Отвечает на каждый запрос отказом `failure` и запоминает запросы (до отказа)."""

    def __init__(self, failure: Failure) -> None:
        self.requests: list[httpx2.Request] = []
        self._failure = failure

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        match self._failure:
            case "midstream-drop":
                return httpx2.Response(200, headers=SSE, stream=DroppedStream())
            case "error-event":
                return httpx2.Response(200, headers=SSE, content=sse_body([ERROR_BODY]))
            case int() as status:
                return status_response(status)
            case transport_error:
                raise transport_error("provider unreachable", request=request)


class ScriptedLLM:
    """Отвечает по сценарию: статус — отказ, None — успешный ответ; запоминает запросы.

    Запрос сверх сценария роняет тест: `pytest.fail` — BaseException, SDK его не перехватит.
    """

    def __init__(self, steps: list[int | None]) -> None:
        self.requests: list[httpx2.Request] = []
        self._steps = iter(steps)

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        step = next(self._steps, "exhausted")
        if isinstance(step, str):
            pytest.fail(f"script exhausted at request {len(self.requests)}")
        return answer_response(include_usage=wants_usage(request)) if step is None else status_response(step)
