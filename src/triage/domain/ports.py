"""Порты домена: триажёр (AI-порт), репозиторий инцидентов, эмбеддинги, поиск по базе знаний, ответ на вопрос, модель и инструменты агента."""

from collections.abc import Generator, Sequence
from typing import Any, Protocol

from triage.domain.agent import AgentMessage, LLMReply, ToolResult, ToolSpec
from triage.domain.events import TriageEvent
from triage.domain.knowledge import (
    GroundedAnswer,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    ServiceStats,
)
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
        """Векторы документов в порядке `texts`; список непустой."""

    def embed_query(self, text: str) -> Sequence[float]:
        """Вектор вопроса в пространстве документов: модель может кодировать вопрос и документ по-разному."""


class RetrieverPort(Protocol):
    """Поиск по базе знаний тенанта."""

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        """До `top_k` фрагментов из области запроса, лучшие — первыми."""

    def stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]:
        """Числа сервисов области и `shared`, по имени; сервиса без документов в списке нет. Область — из `search_scope`."""


class AnswererPort(Protocol):
    """Ответ на вопрос по найденным фрагментам."""

    def answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
        """Ответ с цитатами из `chunks`; список непустой. Отказ модели — `ModelError`."""


class LLMPort(Protocol):
    """Модель агента."""

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        """Следующий ход модели: вызовы инструментов или готовый ответ. Отказ модели — `ModelError`."""


class ToolExecutorPort(Protocol):
    """Инструменты агента. Источник недоступен — `ToolUnavailableError`."""

    def list_tools(self) -> list[ToolSpec]:
        """Инструменты, открытые этому запуску."""

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Вызов инструмента из `list_tools`; ошибка, которую модель может исправить, — `is_error`."""
