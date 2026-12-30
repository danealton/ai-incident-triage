"""Инструменты агента через MCP-клиент в памяти (спека 07, раздел 4)."""

from mcp.server.lowlevel.server import Server

from triage.domain.agent import ToolSpec


class McpToolExecutorAdapter:
    """`ToolExecutorPort` поверх MCP-сервера в том же процессе. Зовётся из потока без цикла событий: у каждого вызова свой цикл и клиент."""

    def __init__(self, server: Server) -> None:
        self._server = server

    def list_tools(self) -> list[ToolSpec]:
        raise NotImplementedError
