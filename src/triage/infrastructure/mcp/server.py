"""MCP-сервер: инструменты над инцидентами и базой знаний, ресурс с её числами (спека 07, раздел 3)."""

from collections.abc import Callable
from typing import Any, NamedTuple

from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server

from triage.application.service import IncidentService
from triage.domain.knowledge import (
    ServiceScope,
)
from triage.domain.models import Tenant
from triage.domain.ports import RetrieverPort


class Access(NamedTuple):
    """Чьи данные открыты запросу; `services=None` — базы знаний у ключа нет."""

    tenant: Tenant
    services: ServiceScope | None


type AccessOf = Callable[[ServerRequestContext[Any, Any]], Access]


def build_server(incidents: IncidentService, retriever: RetrieverPort, access_of: AccessOf) -> Server:
    raise NotImplementedError
