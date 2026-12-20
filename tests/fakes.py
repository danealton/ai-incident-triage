"""Fake-адаптеры доменных портов для тестов."""

from collections.abc import Generator, Sequence

from triage.domain.errors import TriagerError
from triage.domain.events import TriageEvent
from triage.domain.models import Category, Incident, Tenant, TriageResult, TriagerKind
from triage.domain.ports import Triager

ACME, GLOBEX = Tenant("acme"), Tenant("globex")
# Тенант HTTP до ключей (спека 05, шаг 3); литерал, а не `DEFAULT_TENANT` из кода.
DEFAULT = Tenant("default")


class FakeTriager:
    """Отдаёт `events` и фиксированный результат, как LLM-адаптер, и запоминает, какие инциденты получил и закрыт ли поток."""

    def __init__(self, incident_id: str | None = None, events: Sequence[TriageEvent] = ()) -> None:
        self.seen: list[Incident] = []
        self._incident_id = incident_id
        self._events = events
        self.closed = False

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        self.seen.append(incident)
        try:
            yield from self._events
        except GeneratorExit:
            self.closed = True
            raise
        return TriageResult(
            incident_id=self._incident_id or incident.id,
            category=Category.API,
            severity=incident.severity,
            summary="Fake summary",
            suggested_actions=["Fake action"],
            assignee="oncall-fake",
            confidence=0.5,
            triager=TriagerKind.LLM,
        )


class ModelDown(TriagerError):
    """Отказ модели, как его бросит LLM-адаптер: таймаут, 5xx, нарушение контракта."""


class FailingTriager:
    """Отдаёт `events`, затем бросает заданное исключение вместо результата."""

    def __init__(self, error: Exception, events: Sequence[TriageEvent] = ()) -> None:
        self._error = error
        self._events = events

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        yield from self._events
        raise self._error


def result_of(triager: Triager, incident: Incident) -> TriageResult:
    """Результат триажа через порт: поток до конца, события отброшены."""
    return events_of(triager, incident)[1]


def events_of(triager: Triager, incident: Incident) -> tuple[list[TriageEvent], TriageResult]:
    """События триажа по порядку и его результат — возвращаемое значение генератора."""
    results: list[TriageResult] = []

    def whole() -> Generator[TriageEvent]:
        results.append((yield from triager.stream(incident)))

    events = list(whole())
    return events, results[0]
