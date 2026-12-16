"""LLM-адаптер через порт `Triager`: настоящий SDK, фейк на уровне транспорта (спека 04, раздел 9)."""

import json
import re

import httpx2
import pytest
from apps import ExplicitSettings
from llm_fakes import FakeLLM
from pydantic import SecretStr

from triage.domain.models import (
    Category,
    Incident,
    IncidentStatus,
    Severity,
    TriageResult,
    TriagerKind,
)
from triage.infrastructure.llm.client import LLMTriager

INCIDENT = Incident(
    id="inc-7f3a9c",
    title="Checkout fails",
    description="deadlock detected in orders",
    source="pagerduty",
    severity=Severity.MEDIUM,
    status=IncidentStatus.TRIAGING,
)
# Заведомо фейковый ключ.
CONFIGURED_KEY = "sk-test-" + "x" * 24


def test_returns_model_triage_with_id_owner_and_kind_set_by_code() -> None:
    triager = LLMTriager(ExplicitSettings(), http_client=FakeLLM().client())

    result = triager.triage(INCIDENT)

    assert result == TriageResult(
        incident_id="inc-7f3a9c",
        category=Category.DATABASE,
        severity=Severity.HIGH,
        summary="Checkout fails on a database deadlock",
        suggested_actions=["Inspect lock waits", "Roll back the last migration"],
        assignee="oncall-db",
        confidence=0.8,
        triager=TriagerKind.LLM,
    )


def test_sends_default_model_and_limits_to_default_url() -> None:
    fake = FakeLLM()

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    body = json.loads(request.content)
    assert str(request.url) == "http://localhost:11434/v1/chat/completions"
    assert {
        key: body.get(key) for key in ("model", "max_tokens", "temperature", "stream")
    } == {
        "model": "qwen3:8b",
        "max_tokens": 1000,
        "temperature": 0,
        "stream": True,
    }


def test_limits_read_by_default_timeout_and_connect_by_five_seconds() -> None:
    fake = FakeLLM()

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    assert httpx2.Timeout(**request.extensions["timeout"]) == httpx2.Timeout(60, connect=5)


def test_without_configured_key_ignores_sdk_key_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Иначе SDK взял бы OPENAI_API_KEY, и чужой ключ ушёл бы на наш base_url (спека 04, раздел 2.1).
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-environment")
    fake = FakeLLM()

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    assert request.headers["authorization"] == "Bearer not-set"


def test_sends_configured_key() -> None:
    fake = FakeLLM()
    settings = ExplicitSettings(llm_api_key=SecretStr(CONFIGURED_KEY))

    LLMTriager(settings, http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    assert request.headers["authorization"] == f"Bearer {CONFIGURED_KEY}"


def test_sends_incident_fields_inside_incident_tags() -> None:
    fake = FakeLLM()

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    [user] = [m for m in json.loads(request.content)["messages"] if m["role"] == "user"]
    tagged = re.search(r"<incident>(.*)</incident>", user["content"], flags=re.DOTALL)
    assert tagged is not None
    fields = ("Checkout fails", "deadlock detected in orders", "pagerduty", "medium")
    assert [value for value in fields if value not in tagged.group(1)] == []


def test_never_sends_incident_id_to_model() -> None:
    fake = FakeLLM()

    LLMTriager(ExplicitSettings(), http_client=fake.client()).triage(INCIDENT)

    [request] = fake.requests
    sent = f"{request.url} {dict(request.headers)} {request.content.decode()}"
    assert "inc-7f3a9c" not in sent
