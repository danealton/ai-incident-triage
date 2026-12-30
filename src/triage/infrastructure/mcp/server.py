"""MCP-сервер: инструменты над инцидентами и базой знаний, ресурс с её числами (спека 07, раздел 3)."""

from collections.abc import Callable
from typing import Any, NamedTuple

from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp_types import (
    ListToolsResult,
    PaginatedRequestParams,
    Tool,
    ToolAnnotations,
)
from pydantic import BaseModel

from triage.application.service import IncidentService
from triage.domain.knowledge import (
    Question,
    ServiceScope,
)
from triage.domain.models import Tenant
from triage.domain.ports import RetrieverPort

_READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


class Access(NamedTuple):
    """Чьи данные открыты запросу; `services=None` — базы знаний у ключа нет."""

    tenant: Tenant
    services: ServiceScope | None


type AccessOf = Callable[[ServerRequestContext[Any, Any]], Access]


# Без докстринга: pydantic отдал бы его модели в схеме.
class _IncidentSearch(BaseModel):
    query: Question


class _Tool(NamedTuple):
    description: str
    arguments: type[BaseModel]
    annotations: ToolAnnotations


def build_server(incidents: IncidentService, retriever: RetrieverPort, access_of: AccessOf) -> Server:
    handlers = _Handlers(_tools())
    return Server(
        "triage",
        on_list_tools=handlers.list_tools,
    )


class _Handlers:
    """Запросы протокола."""

    def __init__(self, tools: dict[str, _Tool]) -> None:
        self._tools = tools

    async def list_tools(
        self,
        _ctx: ServerRequestContext,
        _params: PaginatedRequestParams | None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    ) -> ListToolsResult:
        return ListToolsResult(tools=[_listed(name, tool) for name, tool in self._tools.items()])


def _tools() -> dict[str, _Tool]:

    return {
        "search_incidents": _Tool(
            "Find incidents of your team whose title or description shares words with the query; more shared words come first. "
            "The incident you are investigating can be in the results: it is not a similar incident.",
            _IncidentSearch,
            _READS,
        ),
    }


def _listed(name: str, tool: _Tool) -> Tool:
    return Tool(
        name=name,
        description=tool.description,
        input_schema=tool.arguments.model_json_schema(),
        annotations=tool.annotations,
    )
