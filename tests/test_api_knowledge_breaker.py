"""Breaker у триажа и базы знаний общий (спека 06): провайдер чата у них один, и отказ видят оба."""

import json
import logging
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from knowledge_app import NO_EVIDENCE, Provider, ask, knowledge_app
from llm_fakes import answer_response, error_event_response

from triage.domain.models import TriagerKind

KEY = "acme-all"
FAILURES_TO_OPEN = 3


@pytest.fixture
def provider() -> Provider:
    """Чат отказывает, эмбеддинги работают."""
    fake = Provider()
    fake.chat = error_event_response
    return fake


@pytest.fixture
def application(tmp_path: Path, provider: Provider) -> FastAPI:
    return knowledge_app(tmp_path, provider, triager=TriagerKind.LLM)


def report(application: FastAPI) -> httpx2.Response:
    incident = {"title": "Login fails", "description": "401"}
    return TestClient(application).post("/incidents", json=incident, headers={"Authorization": f"Bearer {KEY}"})


def test_failures_of_triage_stop_questions_to_the_model(
    application: FastAPI, provider: Provider, caplog: pytest.LogCaptureFixture
) -> None:
    triaged = [report(application).status_code for _ in range(FAILURES_TO_OPEN)]
    provider.calls.clear()
    caplog.clear()

    # Другой тенант: провайдер у всех один, и breaker тоже.
    status = ask(application, "globex-all").status_code

    logged = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert (triaged, status, provider.kinds()) == ([201] * FAILURES_TO_OPEN, 503, ["embed"])
    assert logged == ["knowledge base cannot answer: LLMUnavailableError: circuit open"]


def test_failures_of_questions_stop_triage_by_the_model(application: FastAPI, provider: Provider) -> None:
    asked = [ask(application, KEY).status_code for _ in range(FAILURES_TO_OPEN)]
    provider.calls.clear()

    response = report(application)

    assert (asked, response.status_code, provider.kinds()) == ([503] * FAILURES_TO_OPEN, 201, [])
    assert response.json()["triage"]["triager"] == "heuristic"


def test_answer_to_question_resets_failures_of_triage(application: FastAPI, provider: Provider) -> None:
    failing, provider.chat = provider.chat, lambda: answer_response(json.dumps(NO_EVIDENCE))
    codes = []
    for chat in (failing, failing, provider.chat, failing):
        provider.chat = chat
        codes.append(report(application).status_code if chat is failing else ask(application, KEY).status_code)
    provider.calls.clear()

    assert (codes, ask(application, KEY).status_code, provider.kinds()) == ([201, 201, 200, 201], 503, ["embed", "chat"])


def test_applications_do_not_share_the_breaker(tmp_path: Path, provider: Provider) -> None:
    # Клиент один, как в проде (`None` у обоих): breaker, общий для процесса, иначе не заметить.
    first, second = (knowledge_app(tmp_path / name, provider, triager=TriagerKind.LLM) for name in ("first", "second"))
    codes = [ask(first, KEY).status_code for _ in range(FAILURES_TO_OPEN)]
    provider.calls.clear()

    assert (codes, ask(second, KEY).status_code) == ([503] * FAILURES_TO_OPEN, 503)
    assert provider.kinds() == ["embed", "chat"]
