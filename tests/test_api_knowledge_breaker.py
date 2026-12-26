"""Breaker у триажа и базы знаний общий (спека 06): провайдер чата у них один, и отказ видят оба."""

import logging
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from knowledge_app import Provider, ask, knowledge_app
from llm_fakes import error_event_response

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
