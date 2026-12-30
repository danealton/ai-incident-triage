"""`McpToolExecutorAdapter`: инструменты MCP-сервера для агента (спека 07, раздел 4)."""

import asyncio
import json
import threading
import traceback
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from threading import Barrier
from typing import Any

import anyio
import anyio.to_thread
import pytest
from fakes import ACME, GLOBEX, FakeAgentModel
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

from triage.application.agent import AgentRunner
from triage.domain.agent import (
    AgentMessage,
    LLMReply,
    StopReason,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from triage.domain.errors import (
    KnowledgeUnavailableError,
    ModelError,
    ToolUnavailableError,
)
from triage.domain.knowledge import ALL_SERVICES
from triage.infrastructure.mcp.client_adapter import McpToolExecutorAdapter
from triage.infrastructure.mcp.server import Access

MARK = "Zq7marker"
INDEX_DOWN = "knowledge base index is unavailable, check the index (make index)"
MODEL_DOWN = "embedding model is unavailable, try again later"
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


def test_other_hints_do_not_make_a_read() -> None:
    remote = Remote(
        tool("idempotent", ToolAnnotations(idempotent_hint=True, open_world_hint=False)),
        tool("idempotent write", ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)),
        tool("read", ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=True)),
    )
    assert [spec.is_destructive for spec in remote.adapter().list_tools()] == [True, True, False]


def test_our_tools_reach_the_agent_whole() -> None:
    site = Site()
    listed = site.ask(lambda client: client.list_tools()).tools

    specs = adapter_of(site).list_tools()

    assert [(spec.name, spec.description, spec.parameters) for spec in specs] == [
        (tool.name, tool.description, tool.input_schema) for tool in listed
    ]
    assert [spec.name for spec in specs if spec.is_destructive] == ["add_incident_note"]


def test_list_is_asked_anew() -> None:
    remote = Remote(tool("look"))
    adapter = remote.adapter()
    adapter.list_tools()
    remote.tools = [tool("find")]
    assert [spec.name for spec in adapter.list_tools()] == ["find"]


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


@pytest.mark.parametrize("value", ["", "  Пул  <пуст> & \n\n 504 \n", "x" * 30_000], ids=["empty", "spaces", "long"])
@pytest.mark.parametrize("is_error", [False, True])
def test_text_is_not_changed(value: str, is_error: bool) -> None:
    result = Remote(answers=[output(text(value), is_error=is_error)]).adapter().execute("look", {})
    assert result == ToolResult(content=value, is_error=is_error)


def test_arguments_are_not_changed() -> None:
    arguments = {"filter": {"tags": ["b", "a"]}, "service": None}
    Remote(answers=[output(text("found"))]).adapter().execute("look", arguments)
    assert arguments == {"filter": {"tags": ["b", "a"]}, "service": None}


def test_same_call_is_asked_again() -> None:
    remote = Remote(answers=[output(text("nothing")), output(text("found"))])
    adapter = remote.adapter()
    assert [adapter.execute("look", {"query": "pool"}).content for _ in range(2)] == ["nothing", "found"]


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


def test_list_from_an_unavailable_source_stops_the_run() -> None:
    remote = Remote()
    remote.list_error = MCPError(-32050, "tools are away")
    with pytest.raises(ToolUnavailableError) as caught:
        remote.adapter().list_tools()
    assert (str(caught.value), remote.listed) == ("tools are away", 1)


@pytest.mark.parametrize("code", FOREIGN_CODES)
def test_other_failures_of_a_list_pass_as_they_are(code: int) -> None:
    remote = Remote()
    remote.list_error = MCPError(code, f"{code} is unavailable", {"at": code})
    with pytest.raises(MCPError) as caught:
        remote.adapter().list_tools()
    assert (caught.value.args, remote.listed) == ((code, f"{code} is unavailable", {"at": code}), 1)


@pytest.mark.parametrize("code", [-32050, *FOREIGN_CODES])
def test_failed_call_is_not_repeated(code: int) -> None:
    """Повтор одобренного вызова записал бы вторую заметку; следующий вызов — новый запрос."""
    remote = Remote(answers=[MCPError(code, "failure"), output(text("found"))])
    adapter = remote.adapter()
    with pytest.raises((ToolUnavailableError, MCPError)):
        adapter.execute("look", {})
    assert (len(remote.calls), remote.listed) == (1, 0)
    assert adapter.execute("look", {}) == ToolResult(content="found", is_error=False)


def test_bug_inside_the_client_is_not_an_unavailable_source(
    log: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Так глубоко SDK не сериализует: до сервера вызов не доходит."""
    arguments: dict[str, Any] = {"note": MARK}
    for _ in range(300):
        arguments = {"deeper": arguments}
    remote = Remote()
    with pytest.raises(Exception) as caught:
        remote.adapter().execute("look", arguments)
    assert not isinstance(caught.value, ToolUnavailableError)
    assert remote.calls == []
    assert leaked_parts((MARK,), all_of(caught.value), log, capsys) == []


def test_event_loop_does_not_outlive_the_call() -> None:
    before = set(threading.enumerate())
    adapter = Remote(tool("look"), answers=[output(text("found")), MCPError(-32050, "failure")]).adapter()
    adapter.list_tools()
    adapter.execute("look", {})
    with pytest.raises(ToolUnavailableError):
        adapter.execute("look", {})
    assert set(threading.enumerate()) <= before


def calling(name: str, **arguments: Any) -> LLMReply:
    return LLMReply(content="", tool_calls=[ToolCall(id="call-1", name=name, arguments=arguments)], total_tokens=9)


def test_agent_reads_and_waits_for_approval_of_the_note() -> None:
    site = Site()
    incident = site.created("Pool is empty")
    llm = FakeAgentModel(
        calling("search_incidents", query="pool"), calling("add_incident_note", incident_id=incident.id, note="Plan")
    )

    result = AgentRunner(llm, adapter_of(site)).run("Investigate.", "Pool")

    assert result.stop_reason == StopReason.AWAITING_APPROVAL
    assert result.pending == ToolCall(
        id="call-1", name="add_incident_note", arguments={"incident_id": incident.id, "note": "Plan"}
    )
    assert [(call.name, call.ok) for call in result.tool_calls] == [("search_incidents", True)]
    assert site.repository.touched == ["list"]


class _ModelFails:
    """Один вызов инструмента, затем отказ."""

    def __init__(self) -> None:
        self.asked = 0

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        self.asked += 1
        if self.asked == 1:
            return calling("search_incidents", query="pool")
        raise ModelError("circuit open")


def test_failure_of_the_agent_model_is_not_wrapped() -> None:
    with pytest.raises(ModelError) as caught:
        AgentRunner(_ModelFails(), adapter_of(Site())).run("Investigate.", "Pool")
    assert str(caught.value) == "circuit open"


def test_unavailable_source_stops_the_agent() -> None:
    site = Site()
    site.knowledge.error = KnowledgeUnavailableError("no file")
    llm = FakeAgentModel(calling("search_knowledge_base", query="pool"))
    with pytest.raises(ToolUnavailableError) as caught:
        AgentRunner(llm, adapter_of(site)).run("Investigate.", "Pool")
    assert (str(caught.value), len(llm.requests)) == (INDEX_DOWN, 1)


def test_note_is_written_once() -> None:
    site = Site()
    incident = site.created("Pool is empty")
    result = adapter_of(site).execute("add_incident_note", {"incident_id": incident.id, "note": "Plan"})
    stored = site.incidents.get(ACME, incident.id)
    assert stored is not None
    assert (result.is_error, [note.text for note in stored.notes]) == (False, ["Plan"])


def test_more_calls_than_threads() -> None:
    """Эндпоинты держат все потоки пула разом: инструменту хватает своих. Каждому — его инцидент.

    Взаимная блокировка не уронила бы тест, а остановила.
    """
    site = Site()
    made = [site.created(f"word{number}").id for number in range(80)]
    adapter = adapter_of(site)
    found: dict[int, list[str]] = {}

    def search(number: int) -> None:
        output = json.loads(adapter.execute("search_incidents", {"query": f"word{number}"}).content)
        found[number] = [incident["id"] for incident in output["incidents"]]

    async def all_at_once() -> None:
        threads = int(anyio.to_thread.current_default_thread_limiter().total_tokens)
        assert len(made) == 2 * threads
        site.repository.meeting = Barrier(threads)
        async with anyio.create_task_group() as group:
            for number in range(len(made)):
                group.start_soon(anyio.to_thread.run_sync, search, number)

    asyncio.run(all_at_once())

    assert found == {number: [incident_id] for number, incident_id in enumerate(made)}


def test_simultaneous_adapters_keep_their_access() -> None:
    accesses = {"acme/billing": Access(ACME, frozenset({"billing"})), "globex/*": Access(GLOBEX, ALL_SERVICES)}
    meeting = Barrier(2)
    adapters = []
    for access in accesses.values():
        site = Site()
        site.access, site.knowledge.meeting = access, meeting
        adapters.append(adapter_of(site))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda adapter: adapter.execute("search_knowledge_base", {"query": "pool"}), adapters))

    chunks = [json.loads(result.content)["chunks"] for result in results]
    assert [[chunk["chunk_id"] for chunk in found] for found in chunks] == [[name] for name in accesses]


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Лог всех логгеров, в том числе уровня ниже `DEBUG`."""
    caplog.set_level(1)
    caplog.set_level(1, logger="triage")
    return caplog


def all_of(error: Exception) -> str:
    return "".join(traceback.format_exception(error)) + str(vars(error))


def shown_by(call: Callable[[], object]) -> str:
    """Всё, что видно у ошибки вызова; удачный вызов ничего не показывает."""
    try:
        call()
    except (ToolUnavailableError, MCPError) as error:
        return all_of(error)
    return ""


@pytest.mark.parametrize("name", ["search_incidents", "search_knowledge_base", MARK])
@pytest.mark.parametrize("failure", [None, KnowledgeUnavailableError(MARK), ModelError(MARK), RuntimeError(MARK)])
def test_nothing_of_a_call_is_shown(
    name: str, failure: Exception | None, log: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    site = Site()
    site.created(MARK)
    site.knowledge.error = site.repository.error = failure
    adapter = adapter_of(site)

    shown = [shown_by(partial(adapter.execute, name, arguments)) for arguments in ({"query": MARK}, {MARK: MARK})]

    assert leaked_parts((MARK,), "".join(shown), log, capsys) == []


@pytest.mark.parametrize("failure", [None, RuntimeError(MARK)], ids=["stored", "storage down"])
@pytest.mark.parametrize("known", [True, False], ids=["known", "unknown"])
def test_text_of_the_note_is_not_shown(
    known: bool, failure: Exception | None, log: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    site = Site()
    incident = site.created("Pool is empty")
    site.repository.save_error = failure
    arguments = {"incident_id": incident.id if known else MARK, "note": MARK}

    shown = shown_by(partial(adapter_of(site).execute, "add_incident_note", arguments))

    assert ("save" in site.repository.touched) == known
    assert leaked_parts((MARK,), shown, log, capsys) == []
