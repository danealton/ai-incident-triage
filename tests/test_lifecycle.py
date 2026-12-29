from datetime import UTC, datetime

import pytest
from fakes import DEFAULT

from triage.domain import lifecycle
from triage.domain.errors import InvalidTransitionError, TriageMismatchError
from triage.domain.models import (
    Category,
    Incident,
    IncidentStatus,
    Note,
    Severity,
    TriageResult,
    TriagerKind,
)

RESULT = TriageResult(
    incident_id="inc-1",
    category=Category.AUTH,
    severity=Severity.MEDIUM,
    summary="Login fails",
    suggested_actions=["Check recent deploys and logs related to: auth"],
    assignee="oncall-auth",
    confidence=0.7,
    triager=TriagerKind.HEURISTIC,
)


def incident_in(status: IncidentStatus) -> Incident:
    triage = RESULT if status in {IncidentStatus.TRIAGED, IncidentStatus.RESOLVED} else None
    return Incident(
        id="inc-1", tenant=DEFAULT, title="Login fails", description="401", status=status, triage=triage
    )


class TestStartTriage:
    def test_moves_new_incident_to_triaging(self) -> None:
        incident = incident_in(IncidentStatus.NEW)

        started = lifecycle.start_triage(incident)

        assert started == incident.model_copy(update={"status": "triaging"})

    @pytest.mark.parametrize("status", ["triaging", "triaged", "resolved"])
    def test_rejects_incident_past_new(self, status: IncidentStatus) -> None:
        incident = incident_in(IncidentStatus(status))

        with pytest.raises(InvalidTransitionError, match=f"{status} → triaging"):
            lifecycle.start_triage(incident)

        assert incident.status == status


class TestCompleteTriage:
    def test_moves_triaging_incident_to_triaged_with_result(self) -> None:
        incident = incident_in(IncidentStatus.TRIAGING)

        triaged = lifecycle.complete_triage(incident, RESULT)

        assert triaged == incident.model_copy(update={"status": "triaged", "triage": RESULT})

    @pytest.mark.parametrize("status", ["new", "triaged", "resolved"])
    def test_rejects_incident_not_triaging(self, status: IncidentStatus) -> None:
        incident = incident_in(IncidentStatus(status))

        with pytest.raises(InvalidTransitionError, match=f"{status} → triaged"):
            lifecycle.complete_triage(incident, RESULT)

        assert incident.status == status

    def test_rejects_result_of_another_incident(self) -> None:
        incident = incident_in(IncidentStatus.TRIAGING)
        foreign = RESULT.model_copy(update={"incident_id": "inc-2"})

        with pytest.raises(TriageMismatchError, match="inc-2 ≠ inc-1"):
            lifecycle.complete_triage(incident, foreign)

        assert (incident.status, incident.triage) == ("triaging", None)


class TestResolve:
    @pytest.mark.parametrize("status", ["new", "triaging", "triaged"])
    def test_resolves_incident_keeping_its_triage(self, status: IncidentStatus) -> None:
        incident = incident_in(IncidentStatus(status))

        resolved = lifecycle.resolve(incident)

        assert resolved == incident.model_copy(update={"status": "resolved"})

    def test_rejects_incident_already_resolved(self) -> None:
        incident = incident_in(IncidentStatus.RESOLVED)

        with pytest.raises(InvalidTransitionError, match="resolved → resolved"):
            lifecycle.resolve(incident)

        assert incident.status == "resolved"


def note(text: str, year: int) -> Note:
    return Note(text=text, created_at=datetime(year, 1, 1, tzinfo=UTC))


def noted_in(status: IncidentStatus) -> Incident:
    """Инцидент с двумя заметками, старая — первой."""
    return incident_in(status).model_copy(update={"notes": [note("Earlier", 2021), note("Later", 2022)]})


class TestAddNote:
    @pytest.mark.parametrize("status", ["triaged", "resolved"])
    def test_puts_note_after_existing_ones_and_changes_nothing_else(self, status: IncidentStatus) -> None:
        incident = noted_in(IncidentStatus(status))
        before = incident.model_copy(deep=True)
        # Раньше прежних и по дате, и по алфавиту: место даёт только порядок добавления.
        added = note(" Added ", 2020)

        noted = lifecycle.add_note(incident, added)

        assert noted == before.model_copy(update={"notes": [*before.notes, added]})
        assert incident == before

    def test_same_note_twice_is_two_notes(self) -> None:
        incident = incident_in(IncidentStatus.TRIAGED)
        repeated = note("Restart the gateway", 2020)

        noted = lifecycle.add_note(lifecycle.add_note(incident, repeated), repeated)

        assert noted.notes == [repeated, repeated]

    # `resolved` без триажа — закрыт, пока триаж шёл: по одному статусу его не отличить от закрытого после.
    @pytest.mark.parametrize("status", ["new", "triaging", "resolved"])
    def test_rejects_note_until_triage_is_finished(self, status: IncidentStatus) -> None:
        incident = incident_in(IncidentStatus(status)).model_copy(update={"triage": None})

        with pytest.raises(InvalidTransitionError, match="^triage is not finished$"):
            lifecycle.add_note(incident, note("Restart the gateway", 2020))

        assert (incident.status, incident.notes) == (status, [])

    def test_resolve_keeps_notes(self) -> None:
        incident = noted_in(IncidentStatus.TRIAGED)
        before = incident.model_copy(deep=True)

        resolved = lifecycle.resolve(incident)

        assert (incident, resolved) == (before, before.model_copy(update={"status": "resolved"}))
