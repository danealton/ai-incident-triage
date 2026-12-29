from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from triage.domain.models import Incident, Note, Tenant, TriageResult


def make_result(**overrides: Any) -> TriageResult:
    fields: dict[str, Any] = {
        "incident_id": "inc-1",
        "category": "auth",
        "severity": "high",
        "summary": "Login fails",
        "suggested_actions": ["Check auth logs"],
        "assignee": "oncall-auth",
        "confidence": 0.7,
        "triager": "llm",
    }
    return TriageResult(**(fields | overrides))


# Пара на каждую границу: значение на ней принимается, сразу за ней — отказ.
@pytest.mark.parametrize(
    ("field", "accepted", "rejected"),
    [
        ("summary", "s", ""),
        ("summary", "s" * 200, "s" * 201),
        ("suggested_actions", ["a"], []),
        ("suggested_actions", ["a"] * 5, ["a"] * 6),
        ("suggested_actions", ["a"], [""]),
        ("suggested_actions", ["a" * 200], ["a" * 201]),
    ],
)
def test_accepts_value_on_bound_and_rejects_one_past_it(
    field: str, accepted: object, rejected: object
) -> None:
    assert getattr(make_result(**{field: accepted}), field) == accepted

    with pytest.raises(ValidationError, match=field):
        make_result(**{field: rejected})


def test_incident_without_tenant_is_invalid() -> None:
    # Умолчание приписало бы инцидент без тенанта кому-то одному.
    with pytest.raises(ValidationError) as invalid:
        Incident.model_validate({"id": "inc-1", "title": "T", "description": "D"})

    assert [(error["loc"], error["type"]) for error in invalid.value.errors()] == [(("tenant",), "missing")]


@pytest.mark.parametrize("length", [0, 2001])
def test_note_rejects_text_out_of_bounds(length: int) -> None:
    with pytest.raises(ValidationError) as invalid:
        Note(text="x" * length)

    assert [error["loc"] for error in invalid.value.errors()] == [("text",)]


# Предел — в символах, а не в байтах; пробелы по краям — часть текста.
@pytest.mark.parametrize("text", [" ", f" {'я' * 1998}\n"], ids=["1-char", "2000-chars"])
def test_note_keeps_text_on_bounds(text: str) -> None:
    assert Note(text=text).text == text


def test_note_is_stamped_with_creation_time_in_utc() -> None:
    before = datetime.now(UTC)

    note = Note(text="Restarted the gateway")

    after = datetime.now(UTC)
    assert before <= note.created_at <= after
    assert note.created_at.utcoffset() == timedelta(0)


def test_new_incident_has_no_notes() -> None:
    incident = Incident(id="inc-1", tenant=Tenant("acme"), title="T", description="D")

    assert incident.notes == []


def test_incident_keeps_given_notes() -> None:
    # Не по датам ни по возрастанию, ни по убыванию.
    given = [(f"Note of {year}", datetime(year, 1, 1, tzinfo=UTC)) for year in (2022, 2021, 2023)]
    notes = [Note(text=text, created_at=created_at) for text, created_at in given]

    incident = Incident(id="inc-1", tenant=Tenant("acme"), title="T", description="D", notes=notes)

    assert [(note.text, note.created_at) for note in incident.notes] == given
