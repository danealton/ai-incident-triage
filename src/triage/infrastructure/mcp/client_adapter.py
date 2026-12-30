"""Инструменты агента через MCP-клиент в памяти (спека 07, раздел 4)."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from mcp import Client
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult, TextContent, Tool

from triage.domain.agent import ToolResult, ToolSpec
from triage.domain.errors import ToolUnavailableError
from triage.infrastructure.mcp.server import SOURCE_UNAVAILABLE


class McpToolExecutorAdapter:
    """`ToolExecutorPort` поверх MCP-сервера в том же процессе. Зовётся из потока без цикла событий: у каждого запроса свой цикл и клиент."""

    def __init__(self, server: Server) -> None:
        self._server = server

    def list_tools(self) -> list[ToolSpec]:
        return [_spec(tool) for tool in self._ask(lambda client: client.list_tools()).tools]

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        result = self._ask(lambda client: client.call_tool(name, arguments))
        match result:
            case CallToolResult(content=[TextContent(text=text)], structured_content=None):
                return ToolResult(content=text, is_error=result.is_error)
            case _:
                raise TypeError("tool output is not a single text")

    def _ask[T](self, request: Callable[[Client], Awaitable[T]]) -> T:
        answer = asyncio.run(self._answer(request))
        if not isinstance(answer, MCPError):
            return answer
        if answer.code == SOURCE_UNAVAILABLE:
            raise ToolUnavailableError(answer.message)
        raise answer

    async def _answer[T](self, request: Callable[[Client], Awaitable[T]]) -> T | MCPError:
        # Схем вывода у сервера нет, а проверка по ним добавила бы к вызову `tools/list`.
        async with Client(
            self._server,
            validate_tool_results=False,  # pragma: no mutate — None ложно, как False
        ) as client:
            try:
                return await request(client)
            except MCPError as error:
                # Из `async with` она вышла бы в `ExceptionGroup`.
                return error


def _spec(tool: Tool) -> ToolSpec:
    hints = tool.annotations
    reads = hints is not None and hints.read_only_hint is True and hints.destructive_hint is not True
    return ToolSpec(
        name=tool.name, description=tool.description or "", parameters=tool.input_schema, is_destructive=not reads
    )
