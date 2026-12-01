"""In-memory хранилище инцидентов."""

import uuid

from triage.models import Incident, IncidentIn, IncidentStatus, TriageResult


class InvalidTransitionError(Exception):
    pass


class IncidentStore:
    """In-memory хранилище инцидентов. БД подключим позже по программе курса."""

    def __init__(self) -> None:
        self._items: dict[str, Incident] = {}

    def add(self, data: IncidentIn) -> Incident:
        incident = Incident(id=uuid.uuid4().hex, **data.model_dump())
        self._items[incident.id] = incident
        return incident

    def list(self) -> list[Incident]:
        return list(self._items.values())

    def get(self, incident_id: str) -> Incident | None:
        return self._items.get(incident_id)

    def start_triage(self, incident_id: str) -> Incident:
        incident = self._items[incident_id]
        if incident.status != IncidentStatus.NEW:
            raise InvalidTransitionError(f"{incident.status} → {IncidentStatus.TRIAGING}")
        started = incident.model_copy(update={"status": IncidentStatus.TRIAGING})
        self._items[incident_id] = started
        return started

    def save_triage(self, result: TriageResult) -> Incident:
        incident = self._items[result.incident_id]
        if incident.status != IncidentStatus.TRIAGING:
            raise InvalidTransitionError(f"{incident.status} → {IncidentStatus.TRIAGED}")
        saved = incident.model_copy(update={"status": IncidentStatus.TRIAGED, "triage": result})
        self._items[incident.id] = saved
        return saved
