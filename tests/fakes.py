"""Fake-адаптеры доменных портов для тестов."""

from triage.domain.errors import TriagerError
from triage.domain.models import Category, Incident, TriageResult, TriagerKind
from triage.domain.ports import Triager


class FakeTriager:
    """Отдаёт фиксированный результат, как LLM-адаптер, и запоминает, какие инциденты получил."""

    def __init__(self, incident_id: str | None = None) -> None:
        self.seen: list[Incident] = []
        self._incident_id = incident_id

    def triage(self, incident: Incident) -> TriageResult:
        self.seen.append(incident)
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
    """Бросает заданное исключение вместо результата."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def triage(self, incident: Incident) -> TriageResult:
        raise self._error


def result_of(triager: Triager, incident: Incident) -> TriageResult:
    """Результат триажа через порт: вызов порта в тестах — в одном месте."""
    return triager.triage(incident)
