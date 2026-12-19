"""Порты домена: триажёр (AI-порт) и репозиторий инцидентов."""

from collections.abc import Generator
from typing import Protocol

from triage.domain.events import TriageEvent
from triage.domain.models import Incident, TriageResult


class Triager(Protocol):
    """Оценивает категорию, серьёзность и действия; адаптеры — эвристики и LLM."""

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        """События триажа инцидента в статусе `triaging`; результат — возвращаемое значение генератора."""


class IncidentRepository(Protocol):
    """Хранение инцидентов без правил жизненного цикла."""

    def get(self, incident_id: str) -> Incident | None:
        """Инцидент по id или `None`."""

    def list(self) -> list[Incident]:
        """Все инциденты в порядке первого сохранения."""

    def save(self, incident: Incident) -> None:
        """Сохраняет инцидент; версия с тем же id заменяется."""
