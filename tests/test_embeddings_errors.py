"""Адаптер эмбеддингов: отказы провайдера и негодные ответы — настоящий SDK на фейке транспорта."""

import json
import math
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings

from triage.infrastructure.llm.embeddings import NomicEmbeddings

# Паузы между ретраями SDK — без ожидания; предупреждение с текстом — тоже утечка.
pytestmark = [pytest.mark.usefixtures("no_retry_sleep"), pytest.mark.filterwarnings("error")]

Reply = Callable[[httpx2.Request], httpx2.Response]
Call = Callable[[NomicEmbeddings], object]


def body(content: bytes, content_type: str = "application/json") -> Reply:
    return lambda _: httpx2.Response(200, headers={"content-type": content_type}, content=content)


def items(*pairs: tuple[Any, Any]) -> Reply:
    """Ответ из пар «номер, вектор»."""
    data = [{"object": "embedding", "index": index, "embedding": embedding} for index, embedding in pairs]
    return body(json.dumps({"object": "list", "data": data}).encode())


def valid(request: httpx2.Request) -> httpx2.Response:
    """Верный ответ: вектор — номер текста."""
    return items(*[(index, [index + 0.5]) for index in range(len(json.loads(request.content)["input"]))])(request)


def status(code: int) -> Reply:
    return lambda _: httpx2.Response(code, json={"error": {"message": "body-marker"}})


def broken(error: type[httpx2.TransportError]) -> Reply:
    def reply(request: httpx2.Request) -> httpx2.Response:
        raise error("transport-marker", request=request)

    return reply


class Provider:
    """Отвечает `replies` по порядку, последним — и на все следующие запросы."""

    def __init__(self, *replies: Reply) -> None:
        self.requests: list[httpx2.Request] = []
        self._replies = replies

    def embeddings(self) -> NomicEmbeddings:
        client = httpx2.Client(transport=httpx2.MockTransport(self._respond))
        return NomicEmbeddings(ExplicitSettings(llm_timeout_seconds=90), client)

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._replies[min(len(self.requests), len(self._replies)) - 1](request)


def error_of(call: Call, embeddings: NomicEmbeddings) -> Exception:
    # Любое исключение: чужое падает на сравнении класса, а не мимо теста.
    with pytest.raises(Exception) as caught:
        call(embeddings)
    return caught.value


def test_documents_survive_two_failures() -> None:
    provider = Provider(status(500), broken(httpx2.ConnectError), valid)

    assert provider.embeddings().embed_documents(["one", "two"]) == [[0.5], [1.5]]


DIGITS = b'{"data": [{"index": 0, "embedding": [1%s]}]}'


def test_unencodable_question_is_caller_error() -> None:
    # Одиночный суррогат: ошибка входа, а не ответа провайдера. `SearchQuery` такой вопрос не пропускает.
    provider = Provider(valid)

    error = error_of(lambda embeddings: embeddings.embed_query("\ud800"), provider.embeddings())

    assert (type(error), provider.requests) == (UnicodeEncodeError, [])


@pytest.mark.parametrize(
    ("reply", "vector"),
    [
        (items((0, [math.nan, 1])), [math.nan, 1]),
        (body(DIGITS % (b"0" * 400)), [math.inf]),
        (items((0, [0, 0])), [0, 0]),
        (items((0, [])), []),
    ],
    ids=["nan", "400-digits", "zero", "empty"],
)
def test_unusable_vector_is_left_to_index_and_search(reply: Reply, vector: list[float]) -> None:
    # Направление и размерность проверяют индексация и поиск: у них есть с чем сравнить.
    embeddings = Provider(reply).embeddings()

    vectors = [embeddings.embed_query("one"), *embeddings.embed_documents(["one"])]

    assert vectors == [pytest.approx(vector, nan_ok=True)] * 2
