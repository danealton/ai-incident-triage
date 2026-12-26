"""`POST /knowledge/ask` (спека 06, раздел 6): доступ по ключу, ответ с цитатами; индекс настоящий, провайдер — фейк транспорта."""

from pathlib import Path
from typing import Any

import httpx2
import pytest
from apps import app, client_of
from fastapi import FastAPI
from fastapi.testclient import TestClient
from knowledge_app import (
    ENTRIES,
    NO_EVIDENCE,
    ONCALL,
    POOL,
    PROXY,
    QUESTION,
    QUEUE,
    Provider,
    ask,
    knowledge_app,
)


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def application(tmp_path: Path, provider: Provider) -> FastAPI:
    return knowledge_app(tmp_path, provider)


def result(response: httpx2.Response) -> tuple[int, str, str | None]:
    return response.status_code, response.text, response.headers.get("content-type")


def invalid(response: httpx2.Response) -> tuple[int, list[list[str]]]:
    """Код и поля, на которые указывают ошибки проверки."""
    detail = response.json().get("detail")
    return response.status_code, [error["loc"] for error in detail] if isinstance(detail, list) else []


DENIED = (403, '{"detail":"service is not allowed"}', "application/json")
REFUSED = (401, '{"detail":"invalid API key"}', "application/json")
NOTHING_FOUND = {"answer": "No documents match the question.", "citations": [], "insufficient_evidence": True}

WRONG_FIELDS = [
    {"question": QUESTION, name: value} for name, value in (("doc_type", "x"), ("servise", "db"), ("service", "*"))
]


@pytest.mark.parametrize(
    "body",
    [{"question": QUESTION}, {"question": ""}, {"question": QUESTION, "service": "db"}, {}, *WRONG_FIELDS],
    ids=["valid", "empty-question", "with-service", "no-question", "wrong-type", "unknown-field", "wrong-service"],
)
def test_key_without_knowledge_base_is_refused_before_the_body(
    application: FastAPI, provider: Provider, body: dict[str, str]
) -> None:
    assert result(ask(application, "acme-none", body)) == DENIED
    assert provider.calls == []


def test_service_without_knowledge_base_refuses_every_key() -> None:
    # Ни у одного ключа нет `services`, каталог индексов не задан.
    assert result(client_of(app).post("/knowledge/ask", json={"question": QUESTION})) == DENIED


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer unknown"}], ids=["no-key", "wrong-key"])
@pytest.mark.parametrize("question", [QUESTION, ""], ids=["valid", "empty-question"])
def test_nothing_is_asked_without_valid_key(
    application: FastAPI, provider: Provider, headers: dict[str, str], question: str
) -> None:
    response = TestClient(application).post("/knowledge/ask", json={"question": question}, headers=headers)

    assert (result(response), provider.calls) == (REFUSED, [])


@pytest.mark.parametrize(
    "body",
    [b'{"question": ', b'{"question": "Q\xff"}', b'{"question": "' + b"x" * 128 * 1024 + b'"}'],
    ids=["broken-json", "not-utf-8", "too-large"],
)
def test_nothing_is_asked_with_unreadable_body(application: FastAPI, provider: Provider, body: bytes) -> None:
    response = TestClient(application).post("/knowledge/ask", content=body, headers={"content-type": "application/json"})

    # Точный код задаёт FastAPI: тело он разбирает раньше ключа.
    assert (response.status_code in {400, 401, 413, 422}, provider.calls) == (True, [])


def test_answer_quotes_the_document_and_hides_reasoning(application: FastAPI, provider: Provider) -> None:
    # Кавычки и пробелы — модели; в ответе — текст документа.
    provider.answer = {
        "reasoning": "reasoning-marker",
        "answer": "The pool is exhausted.",
        "citations": [{"chunk_id": POOL, "quote": "raise  'max' to 50."}, {"chunk_id": ONCALL, "quote": "the owner"}],
        "insufficient_evidence": False,
    }

    response = ask(application, "acme-all")

    assert (response.status_code, response.json()) == (
        200,
        {
            "answer": "The pool is exhausted.",
            "citations": [{"chunk_id": POOL, "quote": 'raise "max" to 50.'}, {"chunk_id": ONCALL, "quote": "the owner"}],
            "insufficient_evidence": False,
        },
    )


def test_question_goes_to_embeddings_then_to_model(application: FastAPI, provider: Provider) -> None:
    response = ask(application, "acme-all", question="Why is it <slow>?")

    assert (response.status_code, provider.kinds()) == (200, ["embed", "chat"])
    assert provider.calls[0][1]["input"] == ["search_query: Why is it <slow>?"]
    assert "<question>Why is it &lt;slow>?</question>" in "".join(provider.message().split("\n"))


@pytest.mark.parametrize("step", [1, -1], ids=["as-listed", "reversed"])
def test_scope_belongs_to_the_key_and_not_to_the_tenant(tmp_path: Path, provider: Provider, step: int) -> None:
    application = knowledge_app(tmp_path, provider, ENTRIES[::step])
    shown = {}
    for key in ("acme-all", "acme-db", "acme-two"):
        assert ask(application, key).status_code == 200
        shown[key] = provider.shown()

    assert shown == {"acme-all": {POOL, PROXY, QUEUE, ONCALL}, "acme-db": {POOL, ONCALL}, "acme-two": {POOL, PROXY, ONCALL}}
    assert result(ask(application, "acme-none")) == DENIED


def test_each_tenant_is_answered_from_its_own_documents(application: FastAPI, provider: Provider) -> None:
    globex, acme = ("" if ask(application, key).is_error else provider.message() for key in ("globex-db", "acme-db"))

    assert ("close idle lines" in globex, "to 50" in globex) == (True, False)
    assert ("close idle lines" in acme, "to 50" in acme) == (False, True)


def test_nothing_found_is_answered_without_model(application: FastAPI, provider: Provider) -> None:
    # У globex есть документы только сервиса db, общих нет.
    response = ask(application, "globex-web")

    assert (response.status_code, response.json(), provider.kinds()) == (200, NOTHING_FOUND, ["embed"])


def test_model_that_found_no_evidence_is_an_answer(application: FastAPI) -> None:
    response = ask(application, "globex-db")

    assert (response.status_code, response.json()) == (
        200,
        {"answer": NO_EVIDENCE["answer"], "citations": [], "insufficient_evidence": True},
    )


def test_applications_do_not_share_the_knowledge_base(tmp_path: Path) -> None:
    providers = [Provider(), Provider()]
    first, _second = (knowledge_app(tmp_path / str(number), provider) for number, provider in enumerate(providers))

    assert ask(first, "acme-db").status_code == 200
    assert [provider.kinds() for provider in providers] == [["embed", "chat"], []]


@pytest.mark.parametrize(
    ("key", "service", "shown"),
    [
        pytest.param("acme-all", "db", {POOL, ONCALL}, id="all-to-db"),
        pytest.param("acme-all", "web", {PROXY, ONCALL}, id="all-to-web"),
        pytest.param("acme-two", "web", {PROXY, ONCALL}, id="two-to-one"),
        pytest.param("acme-db", "db", {POOL, ONCALL}, id="same"),
        pytest.param("acme-all", "absent", {ONCALL}, id="not-in-index"),
        pytest.param("acme-all", None, {POOL, PROXY, QUEUE, ONCALL}, id="null-all"),
        pytest.param("acme-db", None, {POOL, ONCALL}, id="null-list"),
    ],
)
def test_service_narrows_the_scope_of_the_key(
    application: FastAPI, provider: Provider, key: str, service: str | None, shown: set[str]
) -> None:
    assert ask(application, key, service=service).status_code == 200
    assert provider.shown() == shown


@pytest.mark.parametrize("service", ["mail", "absent"], ids=["in-index", "not-in-index"])
@pytest.mark.parametrize("key", ["acme-db", "acme-two", "acme-none"])
def test_service_outside_the_key_is_refused_without_search(
    application: FastAPI, provider: Provider, key: str, service: str
) -> None:
    # Ответ один и тот же: по нему не узнать, есть ли такой сервис.
    response = ask(application, key, service=service)

    assert (result(response), set(response.headers)) == (DENIED, {"content-type", "content-length"})
    assert provider.calls == []


def test_nothing_found_in_the_service_is_not_searched_wider(application: FastAPI, provider: Provider) -> None:
    response = ask(application, "globex-all", service="web")

    assert (response.status_code, response.json(), provider.kinds()) == (200, NOTHING_FOUND, ["embed"])


@pytest.mark.parametrize(
    ("key", "fields", "shown"),
    [
        pytest.param("acme-all", {"doc_type": "runbook"}, {POOL, QUEUE, ONCALL}, id="runbook"),
        pytest.param("acme-all", {"doc_type": "incident"}, {PROXY}, id="incident"),
        pytest.param("acme-two", {"doc_type": "runbook"}, {POOL, ONCALL}, id="key-with-list"),
        pytest.param("acme-all", {"doc_type": None}, {POOL, PROXY, QUEUE, ONCALL}, id="null"),
        pytest.param("acme-all", {"doc_type": "runbook", "service": "web"}, {ONCALL}, id="with-service"),
    ],
)
def test_doc_type_filters_documents(
    application: FastAPI, provider: Provider, key: str, fields: dict[str, Any], shown: set[str]
) -> None:
    assert ask(application, key, **fields).status_code == 200
    assert provider.shown() == shown


@pytest.mark.parametrize("key", ["acme-db", "acme-two"])
def test_doc_type_does_not_open_a_service(application: FastAPI, provider: Provider, key: str) -> None:
    assert result(ask(application, key, service="mail", doc_type="runbook")) == DENIED
    assert provider.calls == []


def test_nothing_found_of_the_type_is_not_searched_wider(application: FastAPI, provider: Provider) -> None:
    response = ask(application, "globex-db", doc_type="incident")

    assert (response.status_code, response.json(), provider.kinds()) == (200, NOTHING_FOUND, ["embed"])


def test_unknown_doc_type_is_an_error_of_the_client(application: FastAPI, provider: Provider) -> None:
    response = ask(application, "acme-all", doc_type="postmortem")

    assert invalid(response) == (422, [["body", "doc_type"]])
    assert provider.calls == []


@pytest.mark.parametrize("question", ["", "я" * 1001], ids=["empty", "1001-characters"])
def test_question_outside_the_limits_is_an_error_of_the_client(
    application: FastAPI, provider: Provider, question: str
) -> None:
    assert invalid(ask(application, "acme-all", question=question)) == (422, [["body", "question"]])
    assert provider.calls == []


@pytest.mark.parametrize("key", ["acme-all", "acme-db"])
@pytest.mark.parametrize(
    "service",
    ["", "shared", "*", "DB", "a_b", " db", "db\n", "бд", "db٣", "a" * 51],
    ids=["empty", "shared", "star", "upper", "underscore", "space", "newline", "non-ascii", "non-ascii-digit", "51-characters"],
)
def test_invalid_service_name_is_an_error_of_the_client(
    application: FastAPI, provider: Provider, key: str, service: str
) -> None:
    assert invalid(ask(application, key, service=service)) == (422, [["body", "service"]])
    assert provider.calls == []


def test_error_does_not_list_services_of_the_key(application: FastAPI) -> None:
    response = ask(application, "acme-two", service="DB")

    assert (response.status_code, "web" in response.text) == (422, False)


@pytest.mark.parametrize("name", ["servise", "tenant", "services", "top_k"])
@pytest.mark.parametrize("value", ["web", None], ids=["text", "null"])
def test_unknown_field_is_an_error_of_the_client(
    application: FastAPI, provider: Provider, name: str, value: str | None
) -> None:
    # Молча отброшенная опечатка в `service` дала бы ответ по всей области ключа.
    assert invalid(ask(application, "acme-all", **{name: value})) == (422, [["body", name]])
    assert provider.calls == []


def test_unknown_field_is_reported_before_the_scope(application: FastAPI, provider: Provider) -> None:
    assert invalid(ask(application, "acme-db", service="mail", servise="db")) == (422, [["body", "servise"]])
    assert provider.calls == []


@pytest.mark.parametrize(
    "question",
    ["?", "я" * 1000, "😀" * 1000, "???", "  \n", " Why?\n", "ﬁle ①"],
    ids=["one", "1000-characters", "1000-emoji", "no-words", "spaces", "edges", "compatibility-characters"],
)
def test_question_within_the_limits_is_asked_as_is(application: FastAPI, provider: Provider, question: str) -> None:
    assert ask(application, "acme-all", question=question).status_code == 200
    assert provider.calls[0][1]["input"] == [f"search_query: {question}"]


@pytest.mark.parametrize("service", ["a" * 50, "0", "-", "shared-2"], ids=["50-characters", "digit", "dash", "like-shared"])
def test_valid_service_name_is_searched(application: FastAPI, provider: Provider, service: str) -> None:
    assert ask(application, "acme-all", service=service).status_code == 200
    assert provider.shown() == {ONCALL}


@pytest.mark.parametrize(
    ("body", "places"),
    [
        pytest.param('{"service": "db"}', [["body", "question"]], id="no-question"),
        pytest.param('{"question": null}', [["body", "question"]], id="null-question"),
        pytest.param('{"question": 429}', [["body", "question"]], id="number"),
        pytest.param('{"question": ["Why?"]}', [["body", "question"]], id="list"),
        pytest.param('["Why?"]', [["body"]], id="body-is-list"),
        pytest.param('{"question": "", "service": "mail"}', [["body", "question"]], id="with-service-outside-the-key"),
        pytest.param('{"question": "Why?", "service": "mail", "doc_type": "x"}', [["body", "doc_type"]], id="type-with-service-outside-the-key"),
        pytest.param('{"question": "\\ud800"}', [["body", "question"]], id="surrogate-in-question"),
        pytest.param('{"question": "Why?", "service": "\\ud800"}', [["body", "service"]], id="surrogate-in-service"),
    ],
)
def test_malformed_body_is_an_error_of_the_client(
    application: FastAPI, provider: Provider, body: str, places: list[list[str]]
) -> None:
    headers = {"Authorization": "Bearer acme-db", "Content-Type": "application/json"}
    response = TestClient(application, raise_server_exceptions=False).post("/knowledge/ask", content=body, headers=headers)

    assert invalid(response) == (422, places)
    assert provider.calls == []


def test_surrogate_in_name_of_unknown_field_is_an_error_of_the_client(application: FastAPI, provider: Provider) -> None:
    # Где ошибка — дело pydantic: имя, которое не кодируется, в `loc` не попадает.
    headers = {"Authorization": "Bearer acme-all", "Content-Type": "application/json"}
    client = TestClient(application, raise_server_exceptions=False)

    assert client.post("/knowledge/ask", content='{"question": "Why?", "\\ud800": 1}', headers=headers).status_code == 422
    assert provider.calls == []


def test_large_body_is_refused(application: FastAPI, provider: Provider) -> None:
    assert ask(application, "acme-all", question="x" * 128 * 1024).status_code == 413
    assert provider.calls == []
