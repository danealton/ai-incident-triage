"""MCP по HTTP: сервер без сессий, его ответ — изнутри обычного маршрута (спека 07, раздел 4)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from triage.infrastructure.mcp.server import Access

_ACCESS = "triage.mcp_access"


def access_of_request(ctx: ServerRequestContext[Any, Any]) -> Access:
    """Доступ, с которым маршрут отдал запрос в `McpResponse`."""
    request: Any = ctx.request
    access: Access = request.scope[_ACCESS]
    return access


@asynccontextmanager
async def mcp_over_http(server: Server) -> AsyncIterator[ASGIApp]:
    """Приложение протокола, пока открыт контекст. Менеджер SDK запускается один раз, поэтому он — на каждый запуск сервиса."""
    manager = StreamableHTTPSessionManager(
        server,
        json_response=True,
        stateless=True,
        # Проверка `Host` защищает серверы без ключа от запросов из браузера, а здесь без ключа ответа нет.
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    async with manager.run():
        yield manager.handle_request


class McpResponse(Response):
    """Ответ, который пишет приложение протокола; тело запроса маршрут не читал."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        super().__init__()
        self._app = app
        self._access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._app({**scope, _ACCESS: self._access}, receive, send)
