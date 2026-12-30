"""Правила жизненного цикла инцидента: new → triaging → triaged → resolved; заметки — после триажа."""

from triage.domain.errors import InvalidTransitionError, TriageMismatchError
from triage.domain.models import Incident, IncidentStatus, Note, TriageResult


def start_triage(incident: Incident) -> Incident:
    return _transition(incident, {IncidentStatus.NEW}, IncidentStatus.TRIAGING)


def complete_triage(incident: Incident, result: TriageResult) -> Incident:
    triaged = _transition(incident, {IncidentStatus.TRIAGING}, IncidentStatus.TRIAGED, triage=result)
    if result.incident_id != incident.id:
        raise TriageMismatchError(f"{result.incident_id} ≠ {incident.id}")
    return triaged


def resolve(incident: Incident) -> Incident:
    unresolved = set(IncidentStatus) - {IncidentStatus.RESOLVED}
    return _transition(incident, unresolved, IncidentStatus.RESOLVED)


def add_note(incident: Incident, note: Note) -> Incident:
    """Заметка в конец списка. Пока `triage` пуст, запрещена: конец триажа затёр бы её. Статуса мало: закрыть инцидент можно и во время триажа."""
    if incident.triage is None:
        raise InvalidTransitionError("triage is not finished")
    return incident.model_copy(update={"notes": [*incident.notes, note]})


def _transition(
    incident: Incident,
    sources: set[IncidentStatus],
    target: IncidentStatus,
    **changes: object,
) -> Incident:
    if incident.status not in sources:
        raise InvalidTransitionError(f"{incident.status} → {target}")
    return incident.model_copy(update={"status": target, **changes})
