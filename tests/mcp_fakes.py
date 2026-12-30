"""MCP-сервер в тестах: клиент в памяти, хранилище и база знаний, которые записывают обращения."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Coroutine, Generator
from threading import Barrier
from typing import Any, Self

import anyio
import anyio.lowlevel
import anyio.to_thread
from fakes import ACME
from mcp import Client
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult, TextContent, TextResourceContents

from triage.application.service import IncidentService
from triage.domain.events import TriageEvent
from triage.domain.knowledge import (
    ALL_SERVICES,
    ChunkMetadata,
    DocType,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    ServiceStats,
)
from triage.domain.models import (
    Category,
    Incident,
    IncidentIn,
    IncidentStatus,
    Severity,
    Tenant,
    TriageResult,
    TriagerKind,
)
from triage.infrastructure.mcp.server import Access, build_server
from triage.infrastructure.memory import InMemoryIncidentRepository

ACTIONS = ["Restart the pool", "Проверить лимиты"]


class Rater:
    """Оценка триажа — `critical`, не та, что заявлена в инциденте."""

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        yield from ()
        return TriageResult(
            incident_id=incident.id,
            category=Category.API,
            severity=Severity.CRITICAL,
            summary="Secret summary",
            suggested_actions=ACTIONS,
            assignee="oncall-api",
            confidence=0.5,
            triager=TriagerKind.LLM,
        )


class Repository(InMemoryIncidentRepository):
    """`touched` — обращения по порядку; `error` — отказ чтения, `save_error` — записи; `meeting` — встреча одновременных чтений."""

    def __init__(self) -> None:
        super().__init__()
        self.touched: list[str] = []
        self.error: Exception | None = None
        self.save_error: Exception | None = None
        self.save_seconds = 0.0
        self.meeting: Barrier | None = None

    def _touch(self, what: str) -> None:
        self.touched.append(what)
        if self.error:
            raise self.error
        if self.meeting:
            self.meeting.wait(5)

    def get(self, tenant: Tenant, incident_id: str) -> Incident | None:
        self._touch("get")
        return super().get(tenant, incident_id)

    def list(self, tenant: Tenant) -> list[Incident]:
        self._touch("list")
        return super().list(tenant)

    def save(self, incident: Incident) -> None:
        self.touched.append("save")
        time.sleep(self.save_seconds)
        if self.save_error:
            raise self.save_error
        super().save(incident)


def scope_name(services: ServiceScope) -> str:
    return "*" if services is ALL_SERVICES else "+".join(sorted(services))


def rated(incident_id: str, reported: Severity, severity: Severity, actions: list[str], title: str = "Pool") -> Incident:
    """Инцидент `ACME` с готовой оценкой: `reported` — заявленная тяжесть, `severity` — оценка триажа."""
    triage = TriageResult(
        incident_id=incident_id,
        category=Category.API,
        severity=severity,
        summary="Secret summary",
        suggested_actions=actions,
        assignee=None,
        confidence=0.5,
        triager=TriagerKind.LLM,
    )
    return Incident(
        id=incident_id, tenant=ACME, title=title, description="d", severity=reported, status=IncidentStatus.TRIAGED, triage=triage
    )


def chunk(
    chunk_id: str,
    content: str = "Restart the pool.",
    title: str = "Pool runbook",
    section: str = "Fix",
    service: str = "checkout",
) -> RetrievedChunk:
    metadata = ChunkMetadata(title=title, section=section, service=service, doc_type=DocType.RUNBOOK)
    return RetrievedChunk(chunk_id=chunk_id, doc_id="secret-doc", content=content, score=-0.25, metadata=metadata)


class Knowledge:
    """База знаний. Без `chunks` фрагмент называет тенанта и область запроса; `queries` и `asked` — обращения по порядку."""

    def __init__(self) -> None:
        self.queries: list[SearchQuery] = []
        self.asked: list[tuple[Tenant, ServiceScope]] = []
        self.chunks: list[RetrievedChunk] | None = None
        self.error: Exception | None = None
        self.meeting: Barrier | None = None

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        self.queries.append(query)
        self._answer()
        return [chunk(f"{query.tenant}/{scope_name(query.services)}")] if self.chunks is None else self.chunks

    def stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]:
        self.asked.append((tenant, services))
        self._answer()
        return [
            ServiceStats(service=f"{tenant}/{scope_name(services)}", documents=2, chunks=7),
            ServiceStats(service="shared", documents=1, chunks=3),
        ]

    def _answer(self) -> None:
        if self.error:
            raise self.error
        if self.meeting:
            self.meeting.wait(5)


class Site:
    """Сервер с хранилищем и базой знаний; `access` — доступ запроса, `access_of` можно подменить до первого запроса.

    `access_calls` — сколько раз сервер спросил доступ; `has_knowledge=False` — базы знаний нет ни у одного ключа.
    """

    def __init__(self) -> None:
        self.repository = Repository()
        self.knowledge = Knowledge()
        self.incidents = IncidentService(self.repository, Rater(), Rater())
        self.access = Access(ACME, ALL_SERVICES)
        self.access_of: Callable[[ServerRequestContext[Any, Any]], Access] = lambda _ctx: self.access
        self.access_calls = 0
        self.has_knowledge = True

    def built(self) -> Server:
        def access_of(ctx: ServerRequestContext[Any, Any]) -> Access:
            self.access_calls += 1
            return self.access_of(ctx)

        return build_server(self.incidents, self.knowledge if self.has_knowledge else None, access_of)

    @property
    def sources_asked(self) -> int:
        """Сколько раз сервер обратился к хранилищу и базе знаний."""
        return len(self.repository.touched) + len(self.knowledge.queries) + len(self.knowledge.asked)

    def ask[T](self, question: Callable[[Client], Awaitable[T]]) -> T:
        async def asked() -> T | MCPError:
            async with Client(self.built()) as client:
                try:
                    return await question(client)
                except MCPError as error:
                    # Наружу из `async with` SDK отдал бы `ExceptionGroup`.
                    return error

        answer = asyncio.run(asked())
        if isinstance(answer, MCPError):
            raise answer
        return answer

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        return self.ask(lambda client: client.call_tool(name, arguments))

    def report(self, name: str, **arguments: Any) -> Any:
        """Удачный вызов: разобранный JSON вывода."""
        result = self.call(name, arguments)
        assert not result.is_error, text_of(result)
        return json.loads(text_of(result))

    def refusal(self, name: str, **arguments: Any) -> str:
        """Ошибка для модели: её текст."""
        result = self.call(name, arguments)
        assert result.is_error
        return text_of(result)

    def stats(self) -> Any:
        return json.loads(self.ask(read_stats))

    def created(self, title: str, description: str = "No details.", tenant: Tenant = ACME, **fields: Any) -> Incident:
        """Инцидент после триажа; `touched` чист."""
        incident = self.incidents.create(tenant, IncidentIn(title=title, description=description, **fields))
        self.repository.touched.clear()
        return incident

    def stored(self, incident: Incident) -> Self:
        """Готовая запись мимо сервиса: состояние, которое живёт только во время триажа."""
        InMemoryIncidentRepository.save(self.repository, incident)
        return self


def text_of(result: CallToolResult) -> str:
    """Весь вывод — один текст: в других полях ответа ничего нет."""
    assert result.structured_content is None
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


async def read_stats(client: Client) -> str:
    [content] = (await client.read_resource("kb://stats")).contents
    assert isinstance(content, TextResourceContents)
    return content.text


async def when_all_threads_are_busy(
    started: Callable[[], bool], sources_asked: Callable[[], int], *work: Callable[[], Coroutine[Any, Any, None]]
) -> None:
    """Запускает `work` вместе; потоки свободны, только когда `started()`: всё, что до потока, у всех уже позади."""
    limiter = anyio.to_thread.current_default_thread_limiter()
    holders = [object() for _ in range(int(limiter.total_tokens))]
    for holder in holders:
        limiter.acquire_on_behalf_of_nowait(holder)
    async with anyio.create_task_group() as group:
        for task in work:
            group.start_soon(task)
        with anyio.fail_after(5):
            while not started():
                await anyio.lowlevel.checkpoint()
        # Сценарий в другом пуле ждать не стал бы, и гонки в тесте не было бы.
        await anyio.sleep(0.05)
        assert sources_asked() == 0
        for holder in holders:
            limiter.release_on_behalf_of(holder)
