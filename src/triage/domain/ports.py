"""Порты домена: триажёр (AI-порт) и репозиторий инцидентов."""

from typing import Protocol

from triage.domain.models import Incident, TriageResult


class Triager(Protocol):
    """Подбирает теги, ответственного и исправление; адаптеры — эвристики, позже LLM."""

    def triage(self, incident: Incident) -> TriageResult:
        """Результат триажа для инцидента в статусе `triaging`."""


class IncidentRepository(Protocol):
    """Хранение инцидентов без правил жизненного цикла."""

    def get(self, incident_id: str) -> Incident | None:
        """Инцидент по id или `None`."""

    def list(self) -> list[Incident]:
        """Все инциденты в порядке первого сохранения."""

    def save(self, incident: Incident) -> None:
        """Сохраняет инцидент; версия с тем же id заменяется."""
