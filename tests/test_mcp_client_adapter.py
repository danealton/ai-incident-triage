"""`McpToolExecutorAdapter`: инструменты MCP-сервера для агента (спека 07, раздел 4)."""

from collections.abc import Sequence
from copy import deepcopy
from typing import Any

from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp_types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    Tool,
    ToolAnnotations,
)

from triage.domain.agent import (
    ToolSpec,
)
from triage.infrastructure.mcp.client_adapter import McpToolExecutorAdapter


class Remote:
    """Сервер с заказанными ответами: на вызов — следующий из `answers`, на список — `tools` или `list_error`.

    `calls` — вызовы по порядку, `listed` — сколько раз спросили список.
    """

    def __init__(self, *tools: Tool, answers: Sequence[CallToolResult | MCPError] = ()) -> None:
        self.tools = list(tools)
        self.answers = answers
        self.list_error: MCPError | None = None
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.listed = 0

    def adapter(self) -> McpToolExecutorAdapter:
        return McpToolExecutorAdapter(Server("remote", on_list_tools=self._list, on_call_tool=self._call))

    async def _list(self, _ctx: ServerRequestContext, _params: PaginatedRequestParams | None) -> ListToolsResult:
        self.listed += 1
        if self.list_error:
            raise self.list_error
        return ListToolsResult(tools=self.tools)

    async def _call(self, _ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        self.calls.append((params.name, deepcopy(params.arguments)))
        answer = self.answers[len(self.calls) - 1]
        if isinstance(answer, MCPError):
            raise answer
        return answer


def tool(name: str, annotations: ToolAnnotations | None = None) -> Tool:
    return Tool(name=name, description="d", input_schema={"type": "object"}, annotations=annotations)


def test_lists_tools_as_the_server_describes_them() -> None:
    # Порядок — не по алфавиту; схемы вложенные и у каждого свои.
    write = {"type": "object", "properties": {"note": {"type": "string", "maxLength": 7}}, "required": ["note"]}
    find = {"type": "object", "properties": {"by": {"anyOf": [{"const": "id"}, {"type": "null"}], "default": None}}}
    long = "Look around. " * 50
    remote = Remote(
        Tool(name="write", title="Note", description="Save  a note.\nChanges data.", input_schema=write),
        Tool(name="find", description="Найти документ.", input_schema=find),
        Tool(name="look", description=long, input_schema={"type": "object"}),
    )

    assert remote.adapter().list_tools() == [
        ToolSpec(name="write", description="Save  a note.\nChanges data.", parameters=write, is_destructive=True),
        ToolSpec(name="find", description="Найти документ.", parameters=find, is_destructive=True),
        ToolSpec(name="look", description=long, parameters={"type": "object"}, is_destructive=True),
    ]
    assert remote.listed == 1


def test_tool_without_description_has_an_empty_one() -> None:
    [spec] = Remote(Tool(name="look", title="Look", input_schema={"type": "object"})).adapter().list_tools()
    assert spec.description == ""


def test_only_a_plain_read_only_tool_is_a_read() -> None:
    """Всё, что не названо чтением прямо, ждёт одобрения."""
    remote = Remote(
        tool("no annotations"),
        tool("empty", ToolAnnotations()),
        tool("read", ToolAnnotations(read_only_hint=True)),
        tool("not destructive", ToolAnnotations(destructive_hint=False)),
        tool("both", ToolAnnotations(read_only_hint=True, destructive_hint=True)),
        tool("write, not destructive", ToolAnnotations(read_only_hint=False, destructive_hint=False)),
        tool("read, not destructive", ToolAnnotations(read_only_hint=True, destructive_hint=False)),
        tool("write", ToolAnnotations(read_only_hint=False)),
        tool("destructive", ToolAnnotations(destructive_hint=True)),
        tool("write, destructive", ToolAnnotations(read_only_hint=False, destructive_hint=True)),
    )

    specs = remote.adapter().list_tools()

    assert [spec.name for spec in specs] == [listed.name for listed in remote.tools]
    assert [spec.name for spec in specs if not spec.is_destructive] == ["read", "read, not destructive"]
