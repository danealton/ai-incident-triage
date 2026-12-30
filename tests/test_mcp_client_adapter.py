"""`McpToolExecutorAdapter`: инструменты MCP-сервера для агента (спека 07, раздел 4)."""

import json
import traceback
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

import pytest
from leaks import leaked_parts
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp_fakes import Site
from mcp_types import (
    CallToolRequestParams,
    CallToolResult,
    ContentBlock,
    ImageContent,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)

from triage.domain.agent import (
    ToolResult,
    ToolSpec,
)
from triage.domain.errors import (
    KnowledgeUnavailableError,
    ModelError,
    ToolUnavailableError,
)
from triage.infrastructure.mcp.client_adapter import McpToolExecutorAdapter

MARK = "Zq7marker"
INDEX_DOWN = "knowledge base index is unavailable"
MODEL_DOWN = "embedding model is unavailable"
FOREIGN_CODES = [-32603, -32602, -32000, -32001, -32049, -32051]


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


def output(*blocks: ContentBlock, is_error: bool = False, structured: Any = None) -> CallToolResult:
    return CallToolResult(content=list(blocks), is_error=is_error, structured_content=structured)


def text(value: str) -> TextContent:
    return TextContent(text=value)


def adapter_of(site: Site) -> McpToolExecutorAdapter:
    return McpToolExecutorAdapter(site.built())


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


def test_call_reaches_the_server_and_returns_its_text() -> None:
    remote = Remote(answers=[output(text("two pools")), output(text("saved"))])
    adapter = remote.adapter()
    odd = {
        "filter": {"tags": ["a", None], "from": None, "deep": {"x": 1.0, "y": None}},
        "service": None,
        "exact": False,
        "limit": 0,
        "by": "",
    }
    note = {"note": "  План № ½ \n" + "x" * 5000}

    results = [adapter.execute("Find-It_2", odd), adapter.execute("write", note)]

    assert results == [ToolResult(content="two pools", is_error=False), ToolResult(content="saved", is_error=False)]
    # Текстом: `False == 0` и `1.0 == 1`.
    assert json.dumps(remote.calls) == json.dumps([("Find-It_2", odd), ("write", note)])


@pytest.mark.parametrize(
    "answer",
    [
        output(),
        output(text(MARK), text("second")),
        output(ImageContent(data="aGk=", mime_type="image/png")),
        output(text(MARK), ImageContent(data="aGk=", mime_type="image/png")),
        output(text(MARK), structured={"found": MARK}),
        output(text(MARK), structured={}),
        output(is_error=True),
        output(text(MARK), text("second"), is_error=True),
        output(text(MARK), structured={"found": MARK}, is_error=True),
    ],
    ids=[
        "empty",
        "two texts",
        "image",
        "text and image",
        "structured",
        "empty structured",
        "empty error",
        "error of two texts",
        "structured error",
    ],
)
def test_output_other_than_one_text_is_a_bug(
    answer: CallToolResult, log: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Отброшенная часть вывода выглядела бы для модели как «данных нет»."""
    with pytest.raises(TypeError) as caught:
        Remote(answers=[answer]).adapter().execute("look", {})
    assert str(caught.value) == "tool output is not a single text"
    assert leaked_parts((MARK,), all_of(caught.value), log, capsys) == []


def test_refusal_goes_back_to_the_model() -> None:
    remote = Remote(answers=[output(text("limit: too big"), is_error=True), output(text("found"))])
    adapter = remote.adapter()
    assert adapter.execute("look", {"limit": 11}) == ToolResult(content="limit: too big", is_error=True)
    assert adapter.execute("look", {"limit": 1}) == ToolResult(content="found", is_error=False)


def test_call_is_one_request() -> None:
    remote = Remote(tool("look"), answers=[output(text("found"))])
    remote.adapter().execute("look", {})
    assert (len(remote.calls), remote.listed) == (1, 0)


@pytest.mark.parametrize(
    ("failure", "message"),
    [(KnowledgeUnavailableError(MARK), INDEX_DOWN), (ModelError(MARK), MODEL_DOWN)],
    ids=["index", "embeddings"],
)
def test_unavailable_source_stops_the_run(failure: Exception, message: str) -> None:
    """По тексту человек отличает, что чинить: индекс или модель."""
    site = Site()
    site.knowledge.error = failure
    with pytest.raises(ToolUnavailableError) as caught:
        adapter_of(site).execute("search_knowledge_base", {"query": "pool"})
    assert str(caught.value) == message


def test_text_of_the_failure_is_kept() -> None:
    remote = Remote(answers=[MCPError(-32050, "  Хранилище\nнедоступно. ")])
    with pytest.raises(ToolUnavailableError) as caught:
        remote.adapter().execute("look", {})
    assert caught.value.args == ("  Хранилище\nнедоступно. ",)


@pytest.mark.parametrize("code", FOREIGN_CODES)
def test_other_failures_of_a_call_pass_as_they_are(code: int) -> None:
    """Баг не должен выглядеть как недоступный источник, даже если похож текст."""
    with pytest.raises(MCPError) as caught:
        Remote(answers=[MCPError(code, f"{code} is unavailable", {"at": code})]).adapter().execute("look", {})
    assert caught.value.args == (code, f"{code} is unavailable", {"at": code})


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Лог всех логгеров, в том числе уровня ниже `DEBUG`."""
    caplog.set_level(1)
    caplog.set_level(1, logger="triage")
    return caplog


def all_of(error: Exception) -> str:
    return "".join(traceback.format_exception(error)) + str(vars(error))
