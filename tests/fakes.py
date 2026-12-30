"""Fake-адаптеры доменных портов для тестов."""

import hashlib
from collections.abc import Generator, Sequence
from copy import deepcopy
from threading import Barrier
from typing import Any

from triage.domain.agent import AgentMessage, LLMReply, ToolResult, ToolSpec
from triage.domain.errors import ModelError
from triage.domain.events import TriageEvent
from triage.domain.knowledge import (
    GroundedAnswer,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    ServiceStats,
)
from triage.domain.models import Category, Incident, Tenant, TriageResult, TriagerKind
from triage.domain.ports import Triager

ACME, GLOBEX = Tenant("acme"), Tenant("globex")
# Тенант тестов домена, сервиса и адаптера модели; у тестов HTTP — `TEST_TENANT`.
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


class ModelDown(ModelError):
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


class FakeEmbeddings:
    """Вектор зависит от модели и текста; `requests` — тексты каждого вызова, `vectors` — ответ вместо вычисленного.

    `marks` задаёт вектор документа по слову в его тексте, `query_vector` — вектор вопроса; `questions` — вопросы по порядку,
    `meeting` — встреча одновременных вопросов.
    """

    def __init__(self, model: str = "fake-embed/doc", dimension: int = 3) -> None:
        self.model = model
        self.dimension = dimension
        self.requests: list[list[str]] = []
        self.vectors: list[list[float]] | None = None
        self.marks: dict[str, list[float]] = {}
        self.query_vector: list[float] = [1.0, 0.0]
        self.questions: list[str] = []
        self.meeting: Barrier | None = None

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.requests.append(list(texts))
        return [self.vector(text) for text in texts] if self.vectors is None else self.vectors

    def vector(self, text: str) -> list[float]:
        """Не нормирован: норму обязана привести индексация."""
        for mark, vector in self.marks.items():
            if mark in text.split():
                return vector
        digest = hashlib.sha256(f"{self.model}\n{text}".encode()).digest()
        return [float(byte + 1) for byte in digest[: self.dimension]]

    def embed_query(self, text: str) -> list[float]:
        self.questions.append(text)
        if self.meeting:
            self.meeting.wait(5)
        return self.query_vector


class FailingEmbeddings(FakeEmbeddings):
    """Отвечает на первые `answers` запросов документов, затем бросает заданное исключение; на вопрос — сразу."""

    def __init__(self, error: Exception, answers: int = 0) -> None:
        super().__init__()
        self._error = error
        self._answers = answers

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if len(self.requests) == self._answers:
            raise self._error
        return super().embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        self.questions.append(text)
        raise self._error


class FakeRetriever:
    """Отдаёт `chunks` или бросает `error`; `queries` — запросы по порядку."""

    def __init__(self, chunks: list[RetrievedChunk], error: Exception | None = None) -> None:
        self.queries: list[SearchQuery] = []
        self._chunks = chunks
        self._error = error

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        self.queries.append(query)
        if self._error:
            raise self._error
        return deepcopy(self._chunks)

    def stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]:
        raise NotImplementedError


class FakeAnswerer:
    """Отдаёт готовый ответ или бросает `error`; `asked` — вопросы с фрагментами по порядку."""

    def __init__(self, answer: GroundedAnswer, error: Exception | None = None) -> None:
        self.asked: list[tuple[str, list[RetrievedChunk]]] = []
        self._answer = answer
        self._error = error

    def answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer:
        self.asked.append((question, list(chunks)))
        if self._error:
            raise self._error
        return deepcopy(self._answer)


class FakeAgentModel:
    """Отвечает `replies` по порядку, лишний запрос — `IndexError`; `requests` — сообщения и инструменты каждого запроса."""

    def __init__(self, *replies: LLMReply) -> None:
        self.requests: list[tuple[list[AgentMessage], list[ToolSpec]]] = []
        self._replies = replies

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        # Копия: агент дописывает историю после запроса.
        self.requests.append(deepcopy((list(messages), list(tools))))
        return deepcopy(self._replies[len(self.requests) - 1])


def tool_output(number: int, name: str) -> str:
    """Вывод вызова `number` в `FakeTools`: номер отличает вызовы, длина и пробелы — от обрезанного и схлопнутого."""
    return f"output {number} of {name}\n\n" + "  504 from  gateway\n" * 10


class FakeTools:
    """Инструменты агента с готовым списком `specs`; `executed` — исполненные вызовы по порядку, `listed` — сколько раз спросили список.

    Инструмент из `failing` отвечает ошибкой, текст вывода — тот же.
    """

    def __init__(self, *specs: ToolSpec) -> None:
        self.specs = specs
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.listed = 0
        self.failing: set[str] = set()

    def list_tools(self) -> list[ToolSpec]:
        self.listed += 1
        return deepcopy(list(self.specs))

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        self.executed.append((name, deepcopy(arguments)))
        return ToolResult(content=tool_output(len(self.executed), name), is_error=name in self.failing)
