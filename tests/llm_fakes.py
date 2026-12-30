"""Фейк LLM-провайдера на уровне транспорта: ответ `chat.completions` SSE-чанками, запросы — для проверки."""

import itertools
import json
from collections.abc import Callable, Iterator, Sequence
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


def with_delta(item: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """Чанк с полями `fields` в дельте, в том числе со значением null (`chunk` пропускает None)."""
    choice = item["choices"][0]
    return {**item, "choices": [{**choice, "delta": {**choice["delta"], **fields}}]}


def streamed(text: str) -> list[dict[str, Any]]:
    """Как у Ollama: первый чанк — только роль, текст разрезан посреди значений, последний — без текста."""
    cuts = [0, len(text) // 3, 2 * len(text) // 3, len(text)]
    parts = [chunk(text[start:end]) for start, end in itertools.pairwise(cuts)]
    return [chunk(role="assistant"), *parts, chunk(finish_reason="stop")]


# Текст отказа модели: в ошибке адаптера и в логах его быть не должно.
REFUSAL_TEXT = "I can't help with that"


def refused(text: str = json.dumps(MODEL_ANSWER)) -> list[dict[str, Any]]:
    """Отказ модели в дельте перед финальным чанком; `content` — `text`: проверку отказа не спутать с разбором."""
    answer = streamed(text)
    return [*answer[:-1], with_delta(chunk(), refusal=REFUSAL_TEXT), answer[-1]]


def stopped(reason: str, text: str = json.dumps(MODEL_ANSWER)) -> list[dict[str, Any]]:
    """Ответ `text`, остановленный по причине `reason` (`length`, `content_filter`) в финальном чанке."""
    return [*streamed(text)[:-1], chunk(finish_reason=reason)]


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


def error_event_response() -> httpx2.Response:
    """Событие ошибки в стриме (так Ollama сообщает о сбое модели): отказ без ретраев SDK."""
    return httpx2.Response(200, headers=SSE, content=sse_body([ERROR_BODY]))


# Битый SSE-кадр — усечённый JSON с ответом модели (SDK бросает `JSONDecodeError`, в `.doc` — сам кадр):
# текста ответа не должно быть ни в ошибке адаптера, ни в логах.
BROKEN_FRAME = f'data: {{"choices":[{{"index":0,"delta":{{"content":"{MODEL_ANSWER["reasoning"]}\n\n'.encode()
# Кадр ответа модели с байтом не из UTF-8: SDK бросает `UnicodeDecodeError` (в `.object` — сам кадр).
# Байты, а не строка: кодирование строки дало бы валидный UTF-8.
INVALID_UTF8_FRAME = f'data: {{"choices":[{{"index":0,"delta":{{"content":"{MODEL_ANSWER["reasoning"]}'.encode() + (
    b'\xff"}}]}\n\n'
)


def broken_frame_response(items: list[dict[str, Any]] | None = None, frame: bytes = BROKEN_FRAME) -> httpx2.Response:
    """События `items`, затем битый кадр `frame` вместо `[DONE]`."""
    return httpx2.Response(200, headers=SSE, content=sse_events(items or []) + frame)


def bug() -> None:
    """Для `ReplayLLM(on_request=…)`: исключение не от провайдера — SDK его не оборачивает, вылетает как есть."""
    raise RuntimeError("bug in adapter")


class TrickleStream(httpx2.SyncByteStream):
    """Тело ответа по одному байту: многобайтные символы UTF-8 разрезаны между кусками потока."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def __iter__(self) -> Iterator[bytes]:
        for index in range(len(self._body)):
            yield self._body[index : index + 1]


def asks_tools(request: httpx2.Request) -> bool:
    """Запрос фазы инструментов (спека 04, раздел 4.2): в теле есть `tools`."""
    return "tools" in json.loads(request.content)


def call_part(
    index: int, arguments: str, *, call_id: str | None = None, name: str = "get_service_owner"
) -> dict[str, Any]:
    """Часть вызова инструмента в дельте; `id`, `type` и `name` — только в первой части, с `call_id`."""
    if call_id is None:
        return {"index": index, "function": {"arguments": arguments}}
    return {"index": index, "id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def calling(
    *deltas: list[dict[str, Any]], text: str | None = None, finish_reason: str = "tool_calls"
) -> list[dict[str, Any]]:
    """Чанки ответа с вызовами: каждый элемент `deltas` — `tool_calls` одной дельты; `text` — текст перед ними."""
    calls = [with_delta(chunk(), tool_calls=parts) for parts in deltas]
    return [chunk(text, role="assistant"), *calls, chunk(finish_reason=finish_reason)]


def owner_call(call_id: str, category: str) -> httpx2.Response:
    """Модель просит владельца категории одним чанком, как Ollama."""
    return chunks_response(calling([call_part(0, json.dumps({"category": category}), call_id=call_id)]))


def no_tool_calls() -> httpx2.Response:
    """Модель не просит инструментов: фаза окончена, текст — не ответ."""
    return answer_response("no lookups needed")


class FakeLLM:
    """Отвечает на каждый запрос текстом `text` в SSE и запоминает запросы.

    Запросы фазы инструментов — отдельно, в `tool_requests`: на них модель инструментов не просит.
    """

    def __init__(self, text: str = json.dumps(MODEL_ANSWER)) -> None:
        self.requests: list[httpx2.Request] = []
        self.tool_requests: list[httpx2.Request] = []
        self._text = text

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        if asks_tools(request):
            self.tool_requests.append(request)
            return no_tool_calls()
        self.requests.append(request)
        return answer_response(self._text, include_usage=wants_usage(request))


# Статус HTTP, сбой транспорта (класс: на каждый запрос — свежее исключение),
# обрыв стрима после двух чанков или событие ошибки в стриме (так Ollama сообщает о сбое модели).
Failure = int | type[httpx2.TransportError] | Literal["midstream-drop", "error-event"]


class FakeClock:
    """Поддельные монотонные часы: время идёт только по `advance`."""

    def __init__(self, now: float = 1.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


DONE = b"data: [DONE]\n\n"


class TimedStream(httpx2.SyncByteStream):
    """События SSE, затем часы сдвигаются на `seconds`, затем `tail` (`[DONE]` или битый кадр): время чтения стрима."""

    def __init__(self, items: list[dict[str, Any]], clock: FakeClock, seconds: float, tail: bytes = DONE) -> None:
        self._items = items
        self._clock = clock
        self._seconds = seconds
        self._tail = tail

    def __iter__(self) -> Iterator[bytes]:
        yield sse_events(self._items)
        self._clock.advance(self._seconds)
        yield self._tail


def chunks_response(items: list[dict[str, Any]]) -> httpx2.Response:
    """Успешный ответ ровно из чанков `items` и `[DONE]`."""
    return httpx2.Response(200, headers=SSE, content=sse_body(items))


def timed_response(items: list[dict[str, Any]], clock: FakeClock, seconds: float, tail: bytes = DONE) -> httpx2.Response:
    """Ответ из чанков `items`; перед `tail` (по умолчанию `[DONE]`) часы сдвигаются на `seconds`."""
    return httpx2.Response(200, headers=SSE, stream=TimedStream(items, clock, seconds, tail))


class ReplayLLM:
    """Отдаёт заготовленные ответы по порядку и запоминает запросы; запрос сверх них роняет тест.

    `on_request[k]` вызывается на k-м запросе (с 1) после выбора ответа на него, пока вызов в полёте:
    вложенные вызовы получают следующие заготовки — ответы идут в порядке поступления запросов.
    Запросы фазы инструментов заготовок и номеров не тратят: они в `tool_requests`, ответы на них — `tools` по
    порядку, сверх них модель инструментов не просит; `on_tool_request[k]` — то же, что `on_request`, для них.
    `strict_tools` — запрос с инструментами сверх `tools` роняет тест: у агента «инструменты не нужны» — готовый ответ.
    """

    def __init__(
        self,
        *responses: httpx2.Response,
        on_request: dict[int, Callable[[], None]] | None = None,
        tools: Sequence[httpx2.Response] = (),
        on_tool_request: dict[int, Callable[[], None]] | None = None,
        strict_tools: bool = False,
    ) -> None:
        self.requests: list[httpx2.Request] = []
        self.tool_requests: list[httpx2.Request] = []
        self._responses = iter(responses)
        self._tools = iter(tools)
        self._on_request = on_request or {}
        self._on_tool_request = on_tool_request or {}
        self._strict_tools = strict_tools

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        if asks_tools(request):
            self.tool_requests.append(request)
            reply = next(self._tools, None)
            if reply is None:
                if self._strict_tools:
                    pytest.fail(f"no response for tool request {len(self.tool_requests)}")
                reply = no_tool_calls()
            self._on_tool_request.get(len(self.tool_requests), lambda: None)()
            return reply
        self.requests.append(request)
        response = next(self._responses, None)
        if response is None:
            pytest.fail(f"no response for request {len(self.requests)}")
        self._on_request.get(len(self.requests), lambda: None)()
        return response


class DroppedStream(httpx2.SyncByteStream):
    """Два чанка ответа, затем `before_drop` (сдвиг часов) и соединение рвётся."""

    def __init__(self, before_drop: Callable[[], None] = lambda: None) -> None:
        self._before_drop = before_drop

    def __iter__(self) -> Iterator[bytes]:
        yield sse_events(streamed(json.dumps(MODEL_ANSWER))[:2])
        self._before_drop()
        raise httpx2.ReadError("connection reset by peer")


class FailingLLM:
    """Отвечает на каждый запрос отказом `failure` и запоминает запросы (до отказа).

    С `clock` перед каждым отказом (ответом, исключением, обрывом) часы сдвигаются на `seconds`.
    """

    def __init__(self, failure: Failure, *, clock: FakeClock | None = None, seconds: float = 0) -> None:
        self.requests: list[httpx2.Request] = []
        self._failure = failure
        self._delay: Callable[[], None] = (lambda: clock.advance(seconds)) if clock else (lambda: None)

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        match self._failure:
            case "midstream-drop":
                return httpx2.Response(200, headers=SSE, stream=DroppedStream(self._delay))
            case "error-event":
                self._delay()
                return error_event_response()
            case int() as status:
                self._delay()
                return status_response(status)
            case transport_error:
                self._delay()
                raise transport_error("provider unreachable", request=request)


class ScriptedLLM:
    """Отвечает по сценарию: статус — отказ, None — успешный ответ; запоминает запросы.

    Запрос сверх сценария роняет тест: `pytest.fail` — BaseException, SDK его не перехватит.
    Запросы фазы инструментов — вне сценария, в `tool_requests`.
    """

    def __init__(self, steps: list[int | None]) -> None:
        self.requests: list[httpx2.Request] = []
        self.tool_requests: list[httpx2.Request] = []
        self._steps = iter(steps)

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        if asks_tools(request):
            self.tool_requests.append(request)
            return no_tool_calls()
        self.requests.append(request)
        step = next(self._steps, "exhausted")
        if isinstance(step, str):
            pytest.fail(f"script exhausted at request {len(self.requests)}")
        return answer_response(include_usage=wants_usage(request)) if step is None else status_response(step)
