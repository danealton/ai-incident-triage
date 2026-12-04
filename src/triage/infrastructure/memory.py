"""In-memory хранилище инцидентов и правила их жизненного цикла."""

import uuid

from triage.models import Incident, IncidentIn, IncidentStatus, TriageResult


class InvalidTransitionError(Exception):
    """Переход запрещён из текущего статуса; инцидент остаётся как был."""


class IncidentNotFoundError(Exception):
    """Инцидента с таким id в сторе нет."""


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
        return self._transition(incident_id, {IncidentStatus.NEW}, IncidentStatus.TRIAGING)

    def save_triage(self, result: TriageResult) -> Incident:
        return self._transition(
            result.incident_id, {IncidentStatus.TRIAGING}, IncidentStatus.TRIAGED, triage=result
        )

    def resolve(self, incident_id: str) -> Incident:
        unresolved = set(IncidentStatus) - {IncidentStatus.RESOLVED}
        return self._transition(incident_id, unresolved, IncidentStatus.RESOLVED)

    def _transition(
        self,
        incident_id: str,
        sources: set[IncidentStatus],
        target: IncidentStatus,
        **changes: object,
    ) -> Incident:
        incident = self._items.get(incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)
        if incident.status not in sources:
            raise InvalidTransitionError(f"{incident.status} → {target}")
        moved = incident.model_copy(update={"status": target, **changes})
        self._items[incident_id] = moved
        return moved
