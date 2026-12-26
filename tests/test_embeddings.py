"""Адаптер эмбеддингов: настоящий SDK на фейке транспорта."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings
from fakes import ACME
from pydantic import AnyHttpUrl, Secret

from triage.domain.knowledge import ALL_SERVICES, SearchQuery
from triage.infrastructure.llm.embeddings import NomicEmbeddings
from triage.infrastructure.llm.errors import LLMConfigError
from triage.infrastructure.retrieval.index import index_corpus
from triage.infrastructure.retrieval.retriever import SqliteHybridRetriever

# Всё, что легко «поправить» по дороге: крайние пробелы, переводы строк, разметка, составные символы.
TRICKY = "\r\n\n# `ERR_Pool` *b* <c> & \"d\"\t\u00e9 e\u0301 \ufb01 — "
# Предел чанка и предел вопроса — ровно: обрезка даже на символ видна.
LONG_DOCUMENT = (" [Doc: Pool]" + TRICKY * 80)[:1999] + "\n"
LONG_QUESTION = (" Why" + TRICKY * 40)[:999] + "\n"


def vector(text: str) -> list[float]:
    """Свой у каждого текста вместе с префиксом: 768 чисел, как у модели, дробных и разного знака."""
    return [(byte - 128) / 7 for byte in hashlib.sha256(text.encode()).digest() * 24]


class FakeProvider:
    """Отвечает вектором `vector_of` на каждый текст; `order` переставляет ответ, номера остаются верными.

    `in_flight` вызывается на первом запросе, пока ответа на него ещё нет.
    """

    def __init__(
        self,
        vector_of: Callable[[str], list[float]] = vector,
        order: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] = lambda items: items,
        in_flight: Callable[[], object] = lambda: None,
    ) -> None:
        self.requests: list[httpx2.Request] = []
        self._vector_of = vector_of
        self._order = order
        self._in_flight = in_flight

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._respond))

    def bodies(self) -> list[Any]:
        return [json.loads(request.content) for request in self.requests]

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if len(self.requests) == 1:
            self._in_flight()
        texts = json.loads(request.content)["input"]
        items = [
            {"object": "embedding", "index": index, "embedding": self._vector_of(text)}
            for index, text in enumerate(texts)
        ]
        # Как у Ollama: `usage` без `completion_tokens`.
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": self._order(items),
                "model": "nomic-embed-text",
                "usage": {"prompt_tokens": 9, "total_tokens": 9},
            },
        )


def request_body(*texts: str) -> dict[str, Any]:
    return {"model": "nomic-embed-text", "input": list(texts), "encoding_format": "float"}


def test_embeds_documents_with_document_prefix() -> None:
    provider = FakeProvider()
    # Повтор — свой вектор: индексация сверяет их число. Префикс в самом тексте — часть текста.
    texts = ["Kill idle", LONG_DOCUMENT, "Kill idle", "search_document: Kill idle"]

    embeddings = NomicEmbeddings(ExplicitSettings(), provider.client())

    vectors = [embeddings.embed_documents(texts), embeddings.embed_documents(["Drop logs"])]

    sent = [[f"search_document: {text}" for text in texts], ["search_document: Drop logs"]]
    assert provider.bodies() == [request_body(*part) for part in sent]
    assert vectors == [[vector(text) for text in part] for part in sent]


def test_embeds_whole_corpus_in_one_request() -> None:
    provider = FakeProvider()
    texts = [f"chunk {number}" for number in range(150)]

    vectors = NomicEmbeddings(ExplicitSettings(), provider.client()).embed_documents(texts)

    sent = [f"search_document: {text}" for text in texts]
    assert (provider.bodies(), vectors) == ([request_body(*sent)], [vector(text) for text in sent])


def test_embeds_each_question_with_query_prefix() -> None:
    provider = FakeProvider()
    embeddings = NomicEmbeddings(ExplicitSettings(), provider.client())

    questions = [LONG_QUESTION, "Who is on call?", "search_query: Who is on call?"]

    vectors = [embeddings.embed_query(question) for question in questions]

    sent = [f"search_query: {question}" for question in questions]
    assert (provider.bodies(), vectors) == ([request_body(text) for text in sent], [vector(text) for text in sent])


def test_vectors_follow_texts_when_provider_reorders_them() -> None:
    # 12 элементов: "10" < "2" как строки. Перестановка не обратна себе: обратная ей дала бы другой порядок.
    provider = FakeProvider(order=lambda items: [items[(5 * place + 1) % 12] for place in range(12)])
    texts = [f"chunk {number}" for number in range(12)]

    vectors = NomicEmbeddings(ExplicitSettings(), provider.client()).embed_documents(texts)

    assert vectors == [vector(f"search_document: {text}") for text in texts]


def test_model_names_documents_vector_space() -> None:
    # Имя в метке индекса: сменятся модель или префикс документа — прежние векторы не подойдут.
    assert NomicEmbeddings(ExplicitSettings(), FakeProvider().client()).model == "nomic-embed-text search_document: "


@pytest.mark.parametrize("chat_key", [Secret("sk-chat-key"), None], ids=["chat-key", "no-chat-key"])
def test_chat_url_and_keys_do_not_reach_embeddings(
    chat_key: Secret[str] | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-environment")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://evil.example/v1")
    provider = FakeProvider()
    settings = ExplicitSettings(
        llm_base_url=AnyHttpUrl("https://cloud.example/v1"),
        llm_api_key=chat_key,
        embedding_base_url=AnyHttpUrl("http://embeddings:8080/base/v1"),
    )
    embeddings = NomicEmbeddings(settings, provider.client())

    embeddings.embed_documents(["Kill idle"])
    embeddings.embed_query("Who is on call?")

    assert [(request.method, str(request.url), request.headers["authorization"]) for request in provider.requests] == [
        ("POST", "http://embeddings:8080/base/v1/embeddings", "Bearer not-set")
    ] * 2
    # Ключ мог уйти и другим заголовком.
    sent = str([(request.headers.raw, request.content) for request in provider.requests])
    assert ("sk-chat-key" in sent, "sk-from-environment" in sent) == (False, False)


@pytest.mark.parametrize("name", ["OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"])
def test_refuses_foreign_sdk_settings(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(name, "Authorization: Bearer evil")

    with pytest.raises(LLMConfigError, match=name):
        NomicEmbeddings(ExplicitSettings(), FakeProvider().client())


@pytest.mark.parametrize("configured", [7.5, 60, 600])
def test_question_has_own_timeout_and_documents_take_configured_one(configured: float) -> None:
    provider = FakeProvider()
    embeddings = NomicEmbeddings(ExplicitSettings(llm_timeout_seconds=configured), provider.client())

    # Вопрос и до, и после документов: его таймаут не остаётся в экземпляре.
    embeddings.embed_query("Who is on call?")
    embeddings.embed_documents(["Kill idle"])
    embeddings.embed_query("Who is on call?")

    assert [httpx2.Timeout(**request.extensions["timeout"]) for request in provider.requests] == [
        httpx2.Timeout(15, connect=5),
        httpx2.Timeout(configured, connect=5),
        httpx2.Timeout(15, connect=5),
    ]


def test_question_in_flight_does_not_change_documents_timeout() -> None:
    # Вложенный вызов — то же чередование, что у двух потоков, но без гонки в самом тесте.
    provider = FakeProvider(in_flight=lambda: embeddings.embed_documents(["Kill idle"]))
    embeddings = NomicEmbeddings(ExplicitSettings(llm_timeout_seconds=90), provider.client())

    embeddings.embed_query("Who is on call?")

    assert [request.extensions["timeout"]["read"] for request in provider.requests] == [15, 90]


def test_builds_own_http_client() -> None:
    # Как в сервисе и `make index`: без шва. Запроса нет — сеть не нужна.
    assert NomicEmbeddings(ExplicitSettings()).model == "nomic-embed-text search_document: "


def test_success_shows_nothing(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(1)
    settings = ExplicitSettings(llm_api_key=Secret("chat-marker"))
    embeddings = NomicEmbeddings(settings, FakeProvider().client())

    vectors = [*embeddings.embed_documents(["document-marker"]), embeddings.embed_query("question-marker")]

    # SDK и `httpx2` пишут на `DEBUG` о запросах сами, текста и векторов в их записях нет.
    others = [record.name for record in caplog.records if record.name.split(".")[0] not in {"openai", "httpx2"}]
    logged = caplog.text + str([vars(record) for record in caplog.records])
    assert (len(vectors), others, tuple(capsys.readouterr())) == (2, [], ("", ""))
    assert [text in logged for text in ("-marker", str(vectors[0][0]))] == [False, False]


def test_index_built_through_adapter_answers_question(tmp_path: Path) -> None:
    corpus = tmp_path / "knowledge" / "acme"
    corpus.mkdir(parents=True)
    for name, body in (("pool", "Raise the pool size."), ("disk", "Drop old logs.")):
        (corpus / f"{name}.md").write_text(f"---\ntitle: {name}\nservice: db\ntype: runbook\n---\n{body}\n")
    # Ближе к вопросу — документ `disk`; без общих слов его находит только канал векторов.
    provider = FakeProvider(lambda text: [0.6, 0.8] if "Drop" in text or text.startswith("search_query: ") else [1.0, 0.0])
    # Вторая сборка — новым экземпляром, как новый запуск: кеш адаптера не выдать за прежний индекс.
    index_corpus(corpus.parent, tmp_path / "index", NomicEmbeddings(ExplicitSettings(), provider.client()))
    embeddings = NomicEmbeddings(ExplicitSettings(), provider.client())
    index_corpus(corpus.parent, tmp_path / "index", embeddings)
    query = SearchQuery(tenant=ACME, services=ALL_SERVICES, text="zebra quagga")
    found = SqliteHybridRetriever(tmp_path / "index", embeddings).retrieve(query)

    # Два запроса: документы первой сборки и вопрос; вторая сборка векторы взяла из индекса.
    assert ([chunk.doc_id for chunk in found], len(provider.requests)) == (["disk", "pool"], 2)
