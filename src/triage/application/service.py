"""Сценарии инцидентов: создание с триажем, чтение, закрытие."""

import logging
import uuid
from collections.abc import Generator

from triage.domain import lifecycle
from triage.domain.errors import IncidentNotFoundError, TriagerError
from triage.domain.events import Created, ServiceEvent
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
        """`create_stream` до конца: путь к триажёру и правило fallback — одни."""
        [incident] = [event.incident for event in self.create_stream(data) if isinstance(event, Created)]
        return incident

    def create_stream(self, data: IncidentIn) -> Generator[ServiceEvent]:
        """Создание с триажем: события триажёра, в конце — `Created`."""
        incident = Incident(id=uuid.uuid4().hex, **data.model_dump())
        started = lifecycle.start_triage(incident)
        self._repository.save(started)
        try:
            result = yield from self._triager.stream(started)
        except TriagerError as error:
            # Только класс ошибки: текст может нести ответ модели (LLM02).
            logger.warning("triager failed, using fallback: %s", type(error).__name__)
            result = yield from self._fallback.stream(started)
        triaged = lifecycle.complete_triage(started, result)
        self._repository.save(triaged)
        yield Created(incident=triaged)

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
