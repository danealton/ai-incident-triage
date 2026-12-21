import pytest
from fakes import DEFAULT

from triage.domain import lifecycle
from triage.domain.errors import InvalidTransitionError, TriageMismatchError
from triage.domain.models import (
    Category,
    Incident,
    IncidentStatus,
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
