"""Порты домена: триажёр (AI-порт), репозиторий инцидентов и эмбеддинги."""

from collections.abc import Generator, Sequence
from typing import Protocol

from triage.domain.events import TriageEvent
from triage.domain.models import Incident, Tenant, TriageResult


class Triager(Protocol):
    """Оценивает категорию, серьёзность и действия; адаптеры — эвристики и LLM."""

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        """События триажа инцидента в статусе `triaging`; результат — возвращаемое значение генератора."""


class IncidentRepository(Protocol):
    """Хранение инцидентов без правил жизненного цикла; чужих инцидентов для тенанта нет."""

    def get(self, tenant: Tenant, incident_id: str) -> Incident | None:
        """Инцидент тенанта по id; нет такого или чужой — `None`."""

    def list(self, tenant: Tenant) -> list[Incident]:
        """Инциденты тенанта в порядке первого сохранения."""

    def save(self, incident: Incident) -> None:
        """Сохраняет инцидент; версия с теми же тенантом и id заменяется."""


class EmbeddingPort(Protocol):
    """Векторы текстов базы знаний."""

    @property
    def model(self) -> str:
        """Имя пространства векторов документов: модель и префикс документа. Другой вектор — другое имя."""

    def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Векторы документов в порядке `texts`."""
