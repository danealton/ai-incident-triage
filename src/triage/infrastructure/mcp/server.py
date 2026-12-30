"""MCP-сервер: инструменты над инцидентами и базой знаний, ресурс с её числами (спека 07, раздел 3)."""

import json
import logging
from collections.abc import Callable
from typing import Any, NamedTuple

import anyio.to_thread
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    ListResourcesResult,
    ListToolsResult,
    PaginatedRequestParams,
    ReadResourceRequestParams,
    ReadResourceResult,
    Resource,
    TextContent,
    TextResourceContents,
    Tool,
    ToolAnnotations,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from triage.application.service import IncidentService
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    KnowledgeUnavailableError,
    ModelError,
    ServiceNotAllowedError,
)
from triage.domain.knowledge import (
    DocType,
    Question,
    RetrievedChunk,
    SearchQuery,
    ServiceName,
    ServiceScope,
    search_scope,
)
from triage.domain.models import Incident, Note, Tenant
from triage.domain.ports import RetrieverPort
from triage.domain.similarity import IncidentQuery

logger = logging.getLogger(__name__)

# Свой код: `-32000` и `-32001` SDK занял под закрытое соединение и таймаут.
SOURCE_UNAVAILABLE = -32050
STATS_URI = "kb://stats"
_STATS = Resource(
    uri=STATS_URI,
    name="stats",
    description="Number of documents and fragments per service of the knowledge base.",
    mime_type="application/json",
)
# Предел текста фрагмента в символах. Не всего вывода: иначе пропали бы `chunk_id` последних.
MAX_TEXT_CHARS = 2000

_READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
_WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

_UNKNOWN_TOOL = "unknown tool, use one of the listed tools"
_NOT_ALLOWED = "service is not allowed: search without service or use search_incidents"
_NOT_FOUND = "incident not found, use search_incidents"
_NOT_TRIAGED = "triage is not finished, a note cannot be added yet"
_NO_INCIDENTS = "No incidents share words with the query. Use other words or search_knowledge_base."
_NO_CHUNKS = "Nothing found. Use other words, drop the filters or use search_incidents."


class Access(NamedTuple):
    """Чьи данные открыты запросу; `services=None` — базы знаний у ключа нет."""

    tenant: Tenant
    services: ServiceScope | None


type AccessOf = Callable[[ServerRequestContext[Any, Any]], Access]


# Без докстрингов: pydantic отдал бы их модели в схеме.
class _Arguments(BaseModel):
    # Отброшенная опечатка в `service` молча расширила бы поиск.
    model_config = ConfigDict(extra="forbid")


class _IncidentSearch(_Arguments):
    query: Question
    limit: int = Field(default=5, ge=1, le=10)


class _KnowledgeSearch(_Arguments):
    query: Question
    service: ServiceName | None = None
    doc_type: DocType | None = None
    limit: int = Field(default=3, ge=1, le=10)


class _NewNote(_Arguments):
    incident_id: str
    note: str = Field(min_length=1, max_length=2000)


class _Tool(NamedTuple):
    description: str
    arguments: type[_Arguments]
    annotations: ToolAnnotations
    run: Callable[[Access, Any], dict[str, object]]


def build_server(
    incidents: IncidentService,
    retriever: RetrieverPort | None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    access_of: AccessOf,
) -> Server:
    """`retriever=None` — базы знаний нет ни у одного ключа: список инструментов прежний, поиск отказывает.

    `access_of` зовётся заново на каждый запрос, который дошёл до сценария: у одного сервера бывают клиенты с разными ключами.
    """
    handlers = _Handlers(_tools(incidents, retriever), retriever, access_of)
    return Server(
        "triage",
        on_list_tools=handlers.list_tools,
        on_call_tool=handlers.call_tool,
        on_list_resources=handlers.list_resources,
        on_read_resource=handlers.read_resource,
    )


class _Handlers:
    """Запросы протокола. Доступ не хранится: он свой у каждого запроса."""

    def __init__(
        self,
        tools: dict[str, _Tool],
        retriever: RetrieverPort | None,  # pragma: no mutate — см. выше
        access_of: AccessOf,
    ) -> None:
        self._tools = tools
        self._retriever = retriever
        self._access_of = access_of

    async def list_tools(
        self,
        _ctx: ServerRequestContext,
        _params: PaginatedRequestParams | None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    ) -> ListToolsResult:
        return ListToolsResult(tools=[_listed(name, tool) for name, tool in self._tools.items()])

    async def call_tool(self, ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        tool = self._tools.get(params.name)
        if tool is None:
            return _result(_UNKNOWN_TOOL, is_error=True)
        try:
            arguments = tool.arguments.model_validate(params.arguments or {})
        except ValidationError as invalid:
            return _result(_explained(invalid), is_error=True)
        try:
            text = await self._run(
                ctx,
                lambda access: json.dumps(
                    tool.run(access, arguments),
                    ensure_ascii=False,  # pragma: no mutate — None ложно, как False
                ),
            )
        except ServiceNotAllowedError:
            return _result(_NOT_ALLOWED, is_error=True)
        except IncidentNotFoundError:
            return _result(_NOT_FOUND, is_error=True)
        except InvalidTransitionError:
            return _result(_NOT_TRIAGED, is_error=True)
        return _result(text, is_error=False)

    async def list_resources(
        self,
        _ctx: ServerRequestContext,
        _params: PaginatedRequestParams | None,  # pragma: no mutate — см. выше
    ) -> ListResourcesResult:
        return ListResourcesResult(resources=[_STATS])

    async def read_resource(self, ctx: ServerRequestContext, params: ReadResourceRequestParams) -> ReadResourceResult:
        if params.uri != STATS_URI:
            raise MCPError(INVALID_PARAMS, "unknown resource")
        try:
            text = await self._run(ctx, self._stats)
        except ServiceNotAllowedError as error:
            raise MCPError(INVALID_PARAMS, str(error)) from error
        return ReadResourceResult(contents=[TextResourceContents(uri=STATS_URI, text=text, mime_type="application/json")])

    def _stats(self, access: Access) -> str:
        stats = _opened(self._retriever).stats(access.tenant, search_scope(access.services, None))
        return json.dumps([row.model_dump() for row in stats])

    async def _run(self, ctx: ServerRequestContext, scenario: Callable[[Access], str]) -> str:
        """Сценарий вместе с сериализацией — в потоке. Сбой источника и баг прерывают запуск агента разными кодами; отказ, который модель исправит, проходит дальше."""
        try:
            # Доступ — до потока: он принадлежит этому запросу.
            return await anyio.to_thread.run_sync(scenario, self._access_of(ctx))
        except (ServiceNotAllowedError, IncidentNotFoundError, InvalidTransitionError):
            raise
        except KnowledgeUnavailableError as error:
            failure, code, text = type(error).__name__, SOURCE_UNAVAILABLE, "knowledge base index is unavailable, check the index (make index)"
        except ModelError as error:
            failure, code, text = type(error).__name__, SOURCE_UNAVAILABLE, "embedding model is unavailable, try again later"
        except Exception as error:  # noqa: BLE001 — запрос всё равно падает; иначе SDK пишет в лог текст исключения (спека 07, раздел 3)
            failure, code, text = type(error).__name__, INTERNAL_ERROR, "internal error"
        # После `except`: в цепочке `MCPError` нет исходной ошибки с её текстом.
        logger.error("mcp request failed: %s", failure)
        raise MCPError(code, text)


def _tools(
    incidents: IncidentService,
    retriever: RetrieverPort | None,  # pragma: no mutate — см. выше
) -> dict[str, _Tool]:
    """Allowlist: имя не отсюда — неизвестный инструмент."""

    def search_incidents(access: Access, arguments: _IncidentSearch) -> dict[str, object]:
        found = incidents.search(access.tenant, IncidentQuery(text=arguments.query, limit=arguments.limit))
        return _found("incidents", [_incident(incident) for incident in found], _NO_INCIDENTS)

    def search_knowledge_base(access: Access, arguments: _KnowledgeSearch) -> dict[str, object]:
        query = SearchQuery(
            tenant=access.tenant,
            services=search_scope(access.services, arguments.service),
            text=arguments.query,
            doc_type=arguments.doc_type,
            top_k=arguments.limit,
        )
        return _found("chunks", [_chunk(chunk) for chunk in _opened(retriever).retrieve(query)], _NO_CHUNKS)

    def add_incident_note(access: Access, arguments: _NewNote) -> dict[str, object]:
        incidents.add_note(access.tenant, arguments.incident_id, Note(text=arguments.note))
        return {"status": "note added"}

    return {
        "search_incidents": _Tool(
            "Find incidents of your team whose title or description shares words with the query; more shared words come first. "
            "The incident you are investigating can be in the results: it is not a similar incident.",
            _IncidentSearch,
            _READS,
            search_incidents,
        ),
        "search_knowledge_base": _Tool(
            "Search the knowledge base. Returns fragments with chunk_id. For step-by-step fixes set doc_type to runbook. "
            "Leave service out unless you know its exact name: it only narrows the search.",
            _KnowledgeSearch,
            _READS,
            search_knowledge_base,
        ),
        "add_incident_note": _Tool(
            "Save an action plan as a note on the incident. Changes data. "
            "Name the title and chunk_id of the sources in the note.",
            _NewNote,
            _WRITES,
            add_incident_note,
        ),
    }


def _opened(retriever: RetrieverPort | None) -> RetrieverPort:  # pragma: no mutate — см. выше
    """Базы знаний нет — отказ тот же, что у ключа без `services`: какой из случаев, не видно."""
    if retriever is None:
        raise ServiceNotAllowedError("service is not allowed")
    return retriever


def _listed(name: str, tool: _Tool) -> Tool:
    return Tool(
        name=name,
        description=tool.description,
        input_schema=tool.arguments.model_json_schema(),
        annotations=tool.annotations,
    )


def _result(text: str, is_error: bool) -> CallToolResult:
    return CallToolResult(content=[TextContent(text=text)], is_error=is_error)


def _explained(invalid: ValidationError) -> str:
    """Поле и причина без значений; имя лишнего аргумента придумал вызывающий — его в тексте нет."""
    problems = [
        "unknown argument"
        if error["type"] == "extra_forbidden"
        else f"{error['loc'][0]}: {error['msg']}"  # pragma: no mutate — вложенных полей нет: в `loc` одно имя
        for error in invalid.errors()
    ]
    return f"invalid arguments: {'; '.join(problems)}"


def _found(name: str, items: list[dict[str, object]], hint: str) -> dict[str, object]:
    return {name: items} if items else {name: items, "hint": hint}


def _incident(incident: Incident) -> dict[str, object]:
    """Без `description` и заметок: модели уходит только нужное (LLM02)."""
    triage = incident.triage
    return {
        "id": incident.id,
        "title": incident.title,
        "severity": triage.severity if triage else incident.severity,
        "status": incident.status,
        "suggested_actions": triage.suggested_actions if triage else [],
    }


def _chunk(chunk: RetrievedChunk) -> dict[str, object]:
    return {
        "chunk_id": chunk.chunk_id,
        "title": chunk.metadata.title,
        "section": chunk.metadata.section,
        "service": chunk.metadata.service,
        "text": _truncated(chunk.content),
    }


def _truncated(text: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return f"{text[:MAX_TEXT_CHARS]}...[truncated {len(text) - MAX_TEXT_CHARS} chars]"
