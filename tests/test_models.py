from typing import Any

import pytest
from pydantic import ValidationError

from triage.domain.models import Incident, Note, TriageResult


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
