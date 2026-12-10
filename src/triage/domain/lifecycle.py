"""Правила жизненного цикла инцидента: new → triaging → triaged → resolved."""

from triage.domain.errors import InvalidTransitionError
from triage.domain.models import Incident, IncidentStatus, TriageResult


def start_triage(incident: Incident) -> Incident:
    return _transition(incident, {IncidentStatus.NEW}, IncidentStatus.TRIAGING)


def complete_triage(incident: Incident, result: TriageResult) -> Incident:
    return _transition(incident, {IncidentStatus.TRIAGING}, IncidentStatus.TRIAGED, triage=result)


def resolve(incident: Incident) -> Incident:
    unresolved = set(IncidentStatus) - {IncidentStatus.RESOLVED}
    return _transition(incident, unresolved, IncidentStatus.RESOLVED)


def _transition(
    incident: Incident,
    sources: set[IncidentStatus],
    target: IncidentStatus,
    **changes: object,
) -> Incident:
    if incident.status not in sources:
        raise InvalidTransitionError(f"{incident.status} → {target}")
    return incident.model_copy(update={"status": target, **changes})
