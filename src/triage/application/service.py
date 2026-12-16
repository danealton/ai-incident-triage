"""Сценарии инцидентов: создание с триажем, чтение, закрытие."""

import uuid

from triage.domain import lifecycle
from triage.domain.errors import IncidentNotFoundError
from triage.domain.models import Incident, IncidentIn
from triage.domain.ports import IncidentRepository, Triager


class IncidentService:
    """Оркестрирует репозиторий, триажёр и правила жизненного цикла."""

    def __init__(
        self, repository: IncidentRepository, triager: Triager, fallback: Triager
    ) -> None:
        self._repository = repository
        self._triager = triager
        self._fallback = fallback

    def create(self, data: IncidentIn) -> Incident:
        incident = Incident(id=uuid.uuid4().hex, **data.model_dump())
        started = lifecycle.start_triage(incident)
        self._repository.save(started)
        triaged = lifecycle.complete_triage(started, self._triager.triage(started))
        self._repository.save(triaged)
        return triaged

    def get(self, incident_id: str) -> Incident | None:
        return self._repository.get(incident_id)

    def list(self) -> list[Incident]:
        return self._repository.list()

    def resolve(self, incident_id: str) -> Incident:
        incident = self._repository.get(incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)
        resolved = lifecycle.resolve(incident)
        self._repository.save(resolved)
        return resolved
