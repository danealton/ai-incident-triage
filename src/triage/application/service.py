"""Сценарии инцидентов: создание с триажем, чтение, поиск похожих, закрытие, заметки."""

import logging
import uuid
from collections.abc import Generator

from triage.domain import lifecycle
from triage.domain.errors import IncidentNotFoundError, ModelError
from triage.domain.events import Created, Fallback, ServiceEvent
from triage.domain.models import Incident, IncidentIn, Note, Tenant, TriageResult
from triage.domain.ports import IncidentRepository, Triager
from triage.domain.similarity import IncidentQuery, similar

logger = logging.getLogger(__name__)


class IncidentService:
    """Оркестрирует репозиторий, триажёр с fallback и правила жизненного цикла."""

    def __init__(
        self, repository: IncidentRepository, triager: Triager, fallback: Triager
    ) -> None:
        self._repository = repository
        self._triager = triager
        self._fallback = fallback

    def create(self, tenant: Tenant, data: IncidentIn) -> Incident:
        """`create_stream` до конца: путь к триажёру и правило fallback — одни."""
        [incident] = [event.incident for event in self.create_stream(tenant, data) if isinstance(event, Created)]
        return incident

    def create_stream(self, tenant: Tenant, data: IncidentIn) -> Generator[ServiceEvent]:
        """Создание с триажем: события триажёра, `Fallback` при его отказе, в конце — `Created`."""
        incident = Incident(id=uuid.uuid4().hex, tenant=tenant, **data.model_dump())
        started = lifecycle.start_triage(incident)
        self._repository.save(started)
        try:
            result = yield from self._evaluate(started)
        except GeneratorExit:
            # Клиент ушёл: без оценки инцидент остался бы в `triaging`. Отдавать события
            # здесь нельзя — запасной триажёр (эвристики) их и не отдаёт.
            self._complete(started, (yield from self._fallback.stream(started)))
            raise
        yield Created(incident=self._complete(started, result))

    def _evaluate(self, started: Incident) -> Generator[ServiceEvent, None, TriageResult]:
        """Оценка триажёра, при его отказе — запасного."""
        try:
            return (yield from self._triager.stream(started))
        except ModelError as error:
            # Только класс ошибки: текст может нести ответ модели (LLM02).
            reason = type(error).__name__
        logger.warning("triager failed, using fallback: %s", reason)
        yield Fallback(reason=reason)
        return (yield from self._fallback.stream(started))

    def _complete(self, started: Incident, result: TriageResult) -> Incident:
        triaged = lifecycle.complete_triage(started, result)
        self._repository.save(triaged)
        return triaged

    def get(self, tenant: Tenant, incident_id: str) -> Incident | None:
        return self._repository.get(tenant, incident_id)

    def search(self, tenant: Tenant, query: IncidentQuery) -> list[Incident]:
        return similar(self._repository.list(tenant), query)

    def list(self, tenant: Tenant) -> list[Incident]:
        return self._repository.list(tenant)

    def resolve(self, tenant: Tenant, incident_id: str) -> Incident:
        resolved = lifecycle.resolve(self._existing(tenant, incident_id))
        self._repository.save(resolved)
        return resolved

    def add_note(self, tenant: Tenant, incident_id: str, note: Note) -> Incident:
        noted = lifecycle.add_note(self._existing(tenant, incident_id), note)
        self._repository.save(noted)
        return noted

    def _existing(self, tenant: Tenant, incident_id: str) -> Incident:
        incident = self._repository.get(tenant, incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)
        return incident
