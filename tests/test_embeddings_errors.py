"""Адаптер эмбеддингов: отказы провайдера и негодные ответы — настоящий SDK на фейке транспорта."""

import json
import math
import traceback
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings

from triage.domain.errors import ModelError
from triage.infrastructure.llm.embeddings import NomicEmbeddings
from triage.infrastructure.llm.errors import LLMContractError, LLMUnavailableError

# Паузы между ретраями SDK — без ожидания; предупреждение с текстом — тоже утечка.
pytestmark = [pytest.mark.usefixtures("no_retry_sleep"), pytest.mark.filterwarnings("error")]

Reply = Callable[[httpx2.Request], httpx2.Response]
Call = Callable[[NomicEmbeddings], object]

# Тексты — отдельно от вызовов: трейсбек печатает строку вызова из этого файла.
TEXTS = ["document-marker one", "document-marker two"]
ASKED = "question-marker"
DOCUMENTS: Call = lambda embeddings: embeddings.embed_documents(TEXTS)
QUESTION: Call = lambda embeddings: embeddings.embed_query(ASKED)
CALLS = [pytest.param(DOCUMENTS, id="documents"), pytest.param(QUESTION, id="question")]


def body(content: bytes, content_type: str = "application/json") -> Reply:
    return lambda _: httpx2.Response(200, headers={"content-type": content_type}, content=content)


def items(*pairs: tuple[Any, Any]) -> Reply:
    """Ответ из пар «номер, вектор»."""
    data = [{"object": "embedding", "index": index, "embedding": embedding} for index, embedding in pairs]
    return body(json.dumps({"object": "list", "data": data}).encode())


def valid(request: httpx2.Request) -> httpx2.Response:
    """Верный ответ: вектор — номер текста плюс 0,5."""
    return items(*[(index, [index + 0.5]) for index in range(len(json.loads(request.content)["input"]))])(request)


def status(code: int) -> Reply:
    return lambda _: httpx2.Response(code, json={"error": {"message": "body-marker"}})


def broken(error: type[httpx2.TransportError]) -> Reply:
    def reply(request: httpx2.Request) -> httpx2.Response:
        raise error("transport-marker", request=request)

    return reply


class DroppedBody(httpx2.SyncByteStream):
    def __iter__(self) -> Iterator[bytes]:
        yield b'{"data": [{"embedding": "body-marker'
        raise httpx2.ReadError("transport-marker")


def dropped(_: httpx2.Request) -> httpx2.Response:
    """Соединение рвётся посреди тела ответа `200`."""
    return httpx2.Response(200, headers={"content-type": "application/json"}, stream=DroppedBody())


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


# Ответа нет: класс ошибки SDK и код; `requests` — попытки для документов, у вопроса она всегда одна.
UNAVAILABLE = [
    pytest.param(status(400), "BadRequestError (HTTP 400)", 1, id="400"),
    pytest.param(status(401), "AuthenticationError (HTTP 401)", 1, id="401"),
    pytest.param(status(404), "NotFoundError (HTTP 404)", 1, id="404"),
    pytest.param(status(429), "RateLimitError (HTTP 429)", 3, id="429"),
    pytest.param(status(500), "InternalServerError (HTTP 500)", 3, id="500"),
    pytest.param(broken(httpx2.ConnectError), "APIConnectionError", 3, id="connect"),
    pytest.param(broken(httpx2.ReadTimeout), "APITimeoutError", 3, id="read-timeout"),
    pytest.param(dropped, "APIConnectionError", 3, id="dropped-body"),
]


@pytest.mark.parametrize(("reply", "message", "requests"), UNAVAILABLE)
def test_documents_are_retried_before_provider_is_unavailable(reply: Reply, message: str, requests: int) -> None:
    provider = Provider(reply)

    error = error_of(DOCUMENTS, provider.embeddings())

    assert (type(error), str(error), len(provider.requests)) == (LLMUnavailableError, message, requests)


@pytest.mark.parametrize(("reply", "message", "requests"), UNAVAILABLE)
def test_question_fails_after_single_request(reply: Reply, message: str, requests: int) -> None:
    provider = Provider(reply)

    error = error_of(QUESTION, provider.embeddings())

    assert (type(error), str(error), len(provider.requests)) == (LLMUnavailableError, message, 1)


def test_documents_survive_two_failures() -> None:
    provider = Provider(status(500), broken(httpx2.ConnectError), valid)

    assert provider.embeddings().embed_documents(["one", "two"]) == [[0.5], [1.5]]


def test_question_limits_do_not_leak_into_documents() -> None:
    provider = Provider(status(500))
    embeddings = provider.embeddings()

    for call in (QUESTION, DOCUMENTS, QUESTION):
        error_of(call, embeddings)

    assert [request.extensions["timeout"]["read"] for request in provider.requests] == [15, 90, 90, 90, 15]


DIGITS = b'{"data": [{"index": 0, "embedding": [1%s]}]}'
MARKED = "body-marker"
# Ответ `200`, который не разобрать или не той формы; номера, кроме случаев `index-*`, верны для одного текста.
FOREIGN = [
    pytest.param(body(b""), id="empty-body"),
    pytest.param(body(b'{"data": [{"index": 0, "embedding": ["body-marker'), id="truncated"),
    # Байт не UTF-8 — в поле, которое адаптер не читает; сам вектор верен.
    pytest.param(body(b'{"model": "body-marker \xff", "data": [{"index": 0, "embedding": [0.5]}]}'), id="not-utf8"),
    pytest.param(body(b"<html>body-marker</html>", "text/html"), id="html"),
    pytest.param(body(DIGITS % (b"0" * 5000)), id="5000-digits"),
    pytest.param(body(b"[" * 200_000), id="deep-nesting"),
    pytest.param(body(b"null"), id="null"),
    pytest.param(body(b'"body-marker"'), id="string"),
    pytest.param(body(b'[{"index": 0, "embedding": [0.5]}]'), id="list"),
    pytest.param(body(b'{"error": "body-marker"}'), id="no-data"),
    pytest.param(body(b'{"data": null}'), id="data-null"),
    pytest.param(body(b'{"data": "body-marker"}'), id="data-string"),
    pytest.param(body(b'{"data": {"index": 0, "embedding": [0.5]}}'), id="data-object"),
    pytest.param(body(b'{"data": [null]}'), id="item-null"),
    pytest.param(body(b'{"data": [{"index": 0}]}'), id="no-embedding"),
    pytest.param(body(b'{"data": [{"embedding": [0.5]}]}'), id="no-index"),
    pytest.param(items((0, None)), id="embedding-null"),
    pytest.param(items((0, "AAAAPw==")), id="embedding-base64"),
    pytest.param(items((0, [0.5, None])), id="number-null"),
    pytest.param(items((0, [0.5, MARKED])), id="number-word"),
    pytest.param(items((0, [[0.5]])), id="number-list"),
    pytest.param(items((None, [0.5])), id="index-null"),
    pytest.param(items((0.5, [0.5])), id="index-fraction"),
    pytest.param(items((MARKED, [0.5])), id="index-word"),
]


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("reply", FOREIGN)
def test_foreign_response_breaks_contract(reply: Reply, call: Call) -> None:
    provider = Provider(reply)

    error = error_of(call, provider.embeddings())

    assert (type(error), str(error), len(provider.requests)) == (LLMContractError, "foreign embeddings response", 1)


ONE, TWO, THREE = [0.5], [1.5], [2.5]
THREE_DOCUMENTS: Call = lambda embeddings: embeddings.embed_documents(["one", "two", "three"])
# Номера не те, что у текстов: вектор достался бы чужому тексту или потерялся.
MISNUMBERED = [
    pytest.param(DOCUMENTS, items(), id="documents-none"),
    pytest.param(DOCUMENTS, items((0, ONE)), id="documents-last-missing"),
    pytest.param(DOCUMENTS, items((1, TWO)), id="documents-first-missing"),
    pytest.param(DOCUMENTS, items((0, ONE), (1, TWO), (2, THREE)), id="documents-extra"),
    pytest.param(DOCUMENTS, items((0, ONE), (1, TWO), (1, TWO)), id="documents-extra-repeat"),
    pytest.param(DOCUMENTS, items((0, ONE), (0, TWO)), id="documents-repeat"),
    # Число и крайние номера верны, среднего нет.
    pytest.param(THREE_DOCUMENTS, items((0, ONE), (0, TWO), (2, THREE)), id="documents-middle-missing"),
    # Сумма номеров — как у верных.
    pytest.param(THREE_DOCUMENTS, items((0, ONE), (0, TWO), (3, THREE)), id="documents-same-sum"),
    pytest.param(DOCUMENTS, items((1, ONE), (2, TWO)), id="documents-from-one"),
    pytest.param(DOCUMENTS, items((0, ONE), (2, TWO)), id="documents-gap"),
    pytest.param(DOCUMENTS, items((-1, ONE), (0, TWO)), id="documents-negative"),
    pytest.param(DOCUMENTS, items((-1, ONE), (1, TWO)), id="documents-negative-and-last"),
    pytest.param(QUESTION, items(), id="question-none"),
    pytest.param(QUESTION, items((1, ONE)), id="question-from-one"),
    pytest.param(QUESTION, items((-1, ONE)), id="question-negative"),
    pytest.param(QUESTION, items((0, ONE), (1, TWO)), id="question-extra"),
    pytest.param(QUESTION, items((0, ONE), (0, ONE)), id="question-repeat"),
]


@pytest.mark.parametrize(("call", "reply"), MISNUMBERED)
def test_vectors_with_foreign_numbers_break_contract(call: Call, reply: Reply) -> None:
    provider = Provider(reply)

    error = error_of(call, provider.embeddings())

    assert (type(error), str(error), len(provider.requests)) == (LLMContractError, "foreign embeddings response", 1)


@pytest.mark.parametrize(
    ("failure", "error_type"),
    [(status(404), LLMUnavailableError), (body(b""), LLMContractError), (items(), LLMContractError)],
    ids=["unavailable", "foreign", "misnumbered"],
)
def test_failure_is_not_remembered(failure: Reply, error_type: type[Exception]) -> None:
    # Десять отказов подряд: отключения провайдера (breaker) нет — решение спеки 06, раздел 7.
    embeddings = Provider(*[failure] * 10, valid).embeddings()

    errors = [type(error_of(call, embeddings)) for call in (DOCUMENTS, QUESTION) * 5]

    assert (errors, embeddings.embed_documents(["one", "two"]), embeddings.embed_query("one")) == (
        [error_type] * 10,
        [ONE, TWO],
        ONE,
    )


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize(
    "reply",
    [
        *(pytest.param(case.values[0], id=case.id) for case in [*UNAVAILABLE, *FOREIGN]),
        pytest.param(
            body(b'{"model": "body-marker", "data": [{"index": 7, "embedding": [-0.8125]}]}'), id="misnumbered"
        ),
    ],
)
def test_error_carries_neither_text_nor_response(
    reply: Reply, call: Call, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1)

    error = error_of(call, Provider(reply).embeddings())

    # Причина и контекст — исключения SDK и pydantic: в них тело ответа и запрос.
    assert (isinstance(error, ModelError), error.__cause__, error.__context__, vars(error)) == (True, None, None, {})
    logged = str([vars(record) for record in caplog.records])
    shown = "".join(traceback.format_exception(error)) + caplog.text + logged
    assert ("-marker" in shown, "-0.8125" in shown, tuple(capsys.readouterr())) == (False, False, ("", ""))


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
