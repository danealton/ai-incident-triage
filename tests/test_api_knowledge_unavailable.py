"""`503` у `POST /knowledge/ask` (спека 06, раздел 6): спросить не удалось; причина — в логе, а не в ответе."""

import json
import logging
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from knowledge_app import (
    CORPUS,
    NO_EVIDENCE,
    Provider,
    ask,
    knowledge_app,
    vector_response,
)
from leaks import leaked_parts
from llm_fakes import (
    BODY_MARKER,
    REFUSAL_TEXT,
    answer_response,
    chunks_response,
    error_event_response,
    refused,
    status_response,
    stopped,
)

from triage.domain.errors import ModelError, UngroundedAnswerError
from triage.infrastructure.heuristic import HeuristicTriager
from triage.main import get_knowledge

UNAVAILABLE = (503, '{"detail":"knowledge base is unavailable"}', {"content-type": "application/json", "content-length": "42"})
QUESTION = "zebra-question: why do orders fail?"
KEY = "acme-all"


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def application(tmp_path: Path, provider: Provider) -> FastAPI:
    return knowledge_app(tmp_path, provider)


def asked(application: FastAPI) -> httpx2.Response:
    """Вопрос к серверу, который на необработанное исключение отвечает `500`, как настоящий."""
    client = TestClient(application, raise_server_exceptions=False)
    return client.post("/knowledge/ask", json={"question": QUESTION}, headers={"Authorization": f"Bearer {KEY}"})


def result(response: httpx2.Response) -> tuple[int, str, dict[str, str]]:
    return response.status_code, response.text, dict(response.headers)


def warnings(caplog: pytest.LogCaptureFixture) -> list[tuple[str, int, str, bool]]:
    """Записи от `WARNING` всех логгеров; последнее — есть ли traceback: в нём был бы путь индекса."""
    return [
        (record.name, record.levelno, record.getMessage(), bool(record.exc_info or record.stack_info))
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]


def reason(text: str) -> list[tuple[str, int, str, bool]]:
    return [("triage.main", logging.WARNING, f"knowledge base cannot answer: {text}", False)]


def disconnected() -> httpx2.Response:
    raise httpx2.ConnectError(BODY_MARKER)


MODEL_FAILURES = [
    pytest.param("embedding", lambda: status_response(500), "LLMUnavailableError: InternalServerError (HTTP 500)", id="embedding-status"),
    pytest.param("embedding", disconnected, "LLMUnavailableError: APIConnectionError", id="embedding-disconnect"),
    pytest.param("embedding", lambda: httpx2.Response(200, text=BODY_MARKER), "LLMContractError: foreign embeddings response", id="embedding-foreign"),
    pytest.param("embedding", lambda: vector_response((0.0, 0.0, 0.0)), "ModelError: unusable query vector", id="embedding-zero"),
    pytest.param("chat", error_event_response, "LLMUnavailableError: APIError", id="chat-error"),
    pytest.param("chat", lambda: chunks_response(refused(json.dumps(NO_EVIDENCE))), "LLMContractError: refusal", id="chat-refusal"),
    pytest.param("chat", lambda: chunks_response(stopped("length", json.dumps(NO_EVIDENCE))), "LLMContractError: finish_reason length", id="chat-length"),
    pytest.param("chat", lambda: answer_response('{"reasoning": "reasoning-marker"}'), "LLMContractError: invalid answer", id="chat-invalid-twice"),
]


@pytest.mark.parametrize(("part", "failure", "logged"), MODEL_FAILURES)
def test_failure_of_the_model_is_unavailable_with_reason_in_the_log(
    application: FastAPI,
    provider: Provider,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    part: str,
    failure: Callable[[], httpx2.Response],
    logged: str,
) -> None:
    caplog.set_level(1, logger="triage")
    setattr(provider, part, failure)

    response = asked(application)

    assert (result(response), warnings(caplog)) == (UNAVAILABLE, reason(logged))
    assert provider.kinds().count("embed") == 1
    secrets = (QUESTION, KEY, BODY_MARKER, REFUSAL_TEXT, "reasoning-marker", *(text for _, _, text in CORPUS.values()))
    assert leaked_parts(secrets, response.text + str(response.headers), caplog, capfd) == []


def test_every_refusal_is_logged(application: FastAPI, provider: Provider, caplog: pytest.LogCaptureFixture) -> None:
    provider.embedding = lambda: status_response(500)
    codes = [asked(application).status_code for _ in range(2)]

    assert (codes, warnings(caplog)) == ([503, 503], reason("LLMUnavailableError: InternalServerError (HTTP 500)") * 2)


@pytest.mark.parametrize("part", ["embedding", "chat"])
def test_answers_again_when_the_model_is_back(application: FastAPI, provider: Provider, part: str) -> None:
    working = getattr(provider, part)
    setattr(provider, part, error_event_response)
    first = asked(application).status_code
    setattr(provider, part, working)

    assert (first, asked(application).status_code) == (503, 200)


def closed_by_permissions(index: Path) -> None:
    (index / "acme.sqlite").chmod(0)


INDEX_FAILURES = [
    pytest.param(lambda index: (index / "acme.sqlite").unlink(), "acme.sqlite: index is not available", id="missing"),
    pytest.param(closed_by_permissions, "acme.sqlite: index is not available", id="no-permission"),
    pytest.param(lambda index: shutil.copy(index / "globex.sqlite", index / "acme.sqlite"), "acme.sqlite: index does not match", id="other-tenant"),
]


@pytest.mark.parametrize(("spoil", "logged"), INDEX_FAILURES)
def test_index_lost_after_start_is_unavailable_with_reason_in_the_log(
    tmp_path: Path,
    application: FastAPI,
    provider: Provider,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    spoil: Callable[[Path], object],
    logged: str,
) -> None:
    caplog.set_level(1, logger="triage")
    index = tmp_path / "index"
    shutil.copytree(index, tmp_path / "copy")
    spoil(index)

    response = asked(application)

    assert (result(response), warnings(caplog)) == (UNAVAILABLE, reason(f"KnowledgeUnavailableError: {logged}"))
    assert provider.kinds() == []
    assert leaked_parts((QUESTION, KEY, tmp_path.name), response.text, caplog, capfd) == []
    shutil.rmtree(index)
    shutil.copytree(tmp_path / "copy", index)
    assert asked(application).status_code == 200


def test_nothing_is_logged_without_failure(
    application: FastAPI, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1, logger="triage")
    answered = asked(application)
    codes = [
        ask(application, key, question=question, service=service).status_code
        for key, question, service in (("acme-db", QUESTION, "mail"), ("acme-none", QUESTION, None), (KEY, "", None))
    ]

    assert (answered.status_code, codes, warnings(caplog)) == (200, [403, 403, 422], [])
    secrets = (QUESTION, KEY, "reasoning-marker", str(NO_EVIDENCE["answer"]), *(text for _, _, text in CORPUS.values()))
    assert leaked_parts(secrets, "", caplog, capfd) == []


@pytest.mark.parametrize("content", [b"not a database" * 100, b""], ids=["garbage", "no-tables"])
def test_broken_index_is_not_hidden(
    tmp_path: Path, application: FastAPI, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    (tmp_path / "index" / "acme.sqlite").write_bytes(content)

    with pytest.raises(sqlite3.DatabaseError):
        ask(application, KEY)
    assert (asked(application).status_code, warnings(caplog)) == (500, [])


@pytest.mark.parametrize("bug", [UngroundedAnswerError, RuntimeError, ValueError, OSError, LookupError, TypeError])
def test_bug_is_not_hidden(application: FastAPI, caplog: pytest.LogCaptureFixture, bug: type[Exception]) -> None:
    class Broken:
        def ask(self, *_args: object) -> None:
            raise bug

    application.dependency_overrides[get_knowledge] = Broken

    assert (asked(application).status_code, warnings(caplog)) == (500, [])


def test_model_failure_outside_the_knowledge_base_is_not_unavailable(
    application: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_args: object) -> None:
        raise ModelError("bug in fallback")

    monkeypatch.setattr(HeuristicTriager, "stream", fail)
    client = TestClient(application, raise_server_exceptions=False)
    incident = {"title": "Login fails", "description": "401"}
    response = client.post("/incidents", json=incident, headers={"Authorization": f"Bearer {KEY}"})

    assert (response.status_code, [each for each in warnings(caplog) if each[0] == "triage.main"]) == (500, [])
