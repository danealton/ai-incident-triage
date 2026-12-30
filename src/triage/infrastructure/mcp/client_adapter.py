"""Инструменты агента через MCP-клиент в памяти (спека 07, раздел 4)."""

import asyncio
from typing import Any

from mcp import Client
from mcp.server.lowlevel.server import Server
from mcp_types import CallToolResult, TextContent, Tool

from triage.domain.agent import ToolResult, ToolSpec


class McpToolExecutorAdapter:
    """`ToolExecutorPort` поверх MCP-сервера в том же процессе. Зовётся из потока без цикла событий: у каждого вызова свой цикл и клиент."""

    def __init__(self, server: Server) -> None:
        self._server = server

    def list_tools(self) -> list[ToolSpec]:
        return [_spec(tool) for tool in asyncio.run(self._listed())]

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        result = asyncio.run(self._called(name, arguments))
        match result:
            case CallToolResult(content=[TextContent(text=text)], structured_content=None):
                return ToolResult(content=text, is_error=result.is_error)
            case _:
                raise TypeError("tool output is not a single text")

    async def _listed(self) -> list[Tool]:
        async with Client(self._server) as client:
            return (await client.list_tools()).tools

    async def _called(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        # Схем вывода у сервера нет, а проверка по ним добавила бы к вызову `tools/list`.
        async with Client(
            self._server,
            validate_tool_results=False,  # pragma: no mutate — None ложно, как False
        ) as client:
            return await client.call_tool(name, arguments)


def _spec(tool: Tool) -> ToolSpec:
    hints = tool.annotations
    reads = hints is not None and hints.read_only_hint is True and hints.destructive_hint is not True
    return ToolSpec(
        name=tool.name, description=tool.description or "", parameters=tool.input_schema, is_destructive=not reads
    )
