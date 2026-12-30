"""Доменные сущности и DTO (pydantic): инцидент, вход, результат триажа, заметка."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, NewType

from pydantic import BaseModel, Field

# Чей инцидент. Отдельный тип, а не `str`: перестановку тенанта и `id` в аргументах ловит mypy.
Tenant = NewType("Tenant", str)
TENANT_PATTERN = r"^[a-z0-9-]{1,50}$"


# Порядок объявления — шкала тяжести: по нему сравнивает оценки LLM-адаптер (`RANK` в `llm/schemas.py`).
class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IncidentIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10_000)
    source: str = Field(default="manual", max_length=100)
    severity: Severity = Severity.MEDIUM


class Category(StrEnum):
    AUTH = "auth"
    DATABASE = "database"
    API = "api"
    INFRASTRUCTURE = "infrastructure"
    OTHER = "other"


class TriagerKind(StrEnum):
    LLM = "llm"
    HEURISTIC = "heuristic"


class TriageResult(BaseModel):
    incident_id: str
    category: Category
    severity: Severity
    summary: str = Field(min_length=1, max_length=200)
    suggested_actions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        min_length=1, max_length=5
    )
    assignee: str | None
    confidence: float = Field(ge=0, le=1)  # pragma: no mutate — сервис отдаёт 0.7 или 0.2
    triager: TriagerKind


class IncidentStatus(StrEnum):
    NEW = "new"
    TRIAGING = "triaging"
    TRIAGED = "triaged"
    RESOLVED = "resolved"


class Note(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Incident(IncidentIn):
    id: str
    tenant: Tenant
    status: IncidentStatus = IncidentStatus.NEW
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    triage: TriageResult | None = None
    notes: list[Note] = []
