"""Сценарии инцидентов: создание с триажем, чтение, закрытие."""

import logging
import uuid

from triage.domain import lifecycle
from triage.domain.errors import IncidentNotFoundError, TriagerError
from triage.domain.models import Incident, IncidentIn
from triage.domain.ports import IncidentRepository, Triager

logger = logging.getLogger(__name__)


class IncidentService:
    """Оркестрирует репозиторий, триажёр с fallback и правила жизненного цикла."""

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
        try:
            result = self._triager.triage(started)
        except TriagerError as error:
            # Только класс ошибки: текст может нести ответ модели (LLM02).
            logger.warning("triager failed, using fallback: %s", type(error).__name__)
            result = self._fallback.triage(started)
        triaged = lifecycle.complete_triage(started, result)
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
