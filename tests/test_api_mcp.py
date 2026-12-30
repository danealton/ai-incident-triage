"""`/mcp` (спека 07, раздел 4): ключ — из каждого запроса, без сессий, предел тела — как у остальных."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import httpx2
import pytest
from fakes import ACME
from fastapi import FastAPI
from fastapi.testclient import TestClient
from investigation_app import bearer, created, notes
from knowledge_app import Provider, entry, knowledge_app, vector_response
from leaks import leaked_parts
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_fakes import read_stats, text_of

TOOLS = ["search_incidents", "search_knowledge_base", "add_incident_note"]
ACCEPT = {"accept": "application/json, text/event-stream"}


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def application(tmp_path: Path, provider: Provider) -> FastAPI:
    return knowledge_app(tmp_path, provider)


@pytest.fixture
def client(application: FastAPI) -> Iterator[TestClient]:
    with TestClient(application, raise_server_exceptions=False) as running:
        yield running


def rpc(client: TestClient, key: str, method: str, **params: Any) -> httpx2.Response:
    """Один запрос протокола, без `initialize`."""
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post("/mcp", json=body, headers=bearer(key) | ACCEPT)


def called(client: TestClient, key: str, name: str, **arguments: Any) -> tuple[bool, str]:
    result = rpc(client, key, "tools/call", name=name, arguments=arguments).json()["result"]
    return result["isError"], result["content"][0]["text"]


def by_sdk[T](application: FastAPI, key: str, question: Callable[[Client], Awaitable[T]]) -> T:
    """Вопрос настоящего клиента SDK; адрес — не localhost."""

    async def asked() -> T:
        transport = httpx2.ASGITransport(app=application)
        async with (
            application.router.lifespan_context(application),
            httpx2.AsyncClient(transport=transport, headers=bearer(key)) as http,
            Client(streamable_http_client("http://triage.example/mcp", http_client=http)) as client,
        ):
            return await question(client)

    return asyncio.run(asked())


def test_sdk_client_lists_and_calls_tools(application: FastAPI) -> None:
    async def talk(client: Client) -> tuple[list[str], str, str]:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        found = await client.call_tool("search_knowledge_base", {"query": "ERR_POOL_429"})
        return listed, text_of(found), await read_stats(client)

    listed, found, stats = by_sdk(application, "acme-db", talk)

    assert listed == TOOLS
    assert [chunk["chunk_id"] for chunk in json.loads(found)["chunks"]] == ["pool#intro", "oncall#intro"]
    assert [row["service"] for row in json.loads(stats)] == ["db", "shared"]


@pytest.mark.parametrize("headers", [{}, bearer("wrong"), {"Authorization": "acme-all"}], ids=["none", "wrong", "no-scheme"])
def test_request_without_key_is_refused_before_protocol(client: TestClient, headers: dict[str, str]) -> None:
    for body in (b"{broken", b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}'):
        response = client.post("/mcp", content=body, headers=headers | ACCEPT | {"content-type": "application/json"})

        assert (response.status_code, response.json()) == (401, {"detail": "invalid API key"})
        assert response.headers["www-authenticate"] == "Bearer"


def test_each_request_has_access_of_its_key(client: TestClient) -> None:
    def documents(key: str) -> set[str]:
        _, text = called(client, key, "search_knowledge_base", query="ERR_POOL_429")
        return {chunk["chunk_id"] for chunk in json.loads(text)["chunks"]} - {"oncall#intro", "queue#intro"}

    assert [documents(key) for key in ("acme-db", "globex-db", "acme-two", "acme-db")] == [
        {"pool#intro"},
        {"lines#intro"},
        {"pool#intro", "proxy#intro"},
        {"pool#intro"},
    ]
    assert called(client, "acme-none", "search_knowledge_base", query="ERR_POOL_429")[0] is True


def test_simultaneous_requests_keep_their_access(client: TestClient, provider: Provider) -> None:
    meeting = Barrier(2)

    def together() -> httpx2.Response:
        # К вопросу эмбеддингов доступ обоих запросов уже разобран.
        meeting.wait(5)
        return vector_response()

    provider.embedding = together
    with ThreadPoolExecutor(2) as pool:
        asked = [
            pool.submit(called, client, key, "search_knowledge_base", query="ERR_POOL_429") for key in ("acme-db", "globex-db")
        ]
        [acme, globex] = [request.result(10)[1] for request in asked]

    assert ("pool#intro" in acme, "lines#intro" in acme) == (True, False)
    assert ("pool#intro" in globex, "lines#intro" in globex) == (False, True)


async def posted(application: FastAPI, key: str, body: bytes, before_body: Callable[[], Awaitable[object]]) -> str:
    """Ответ `/mcp`, тело запроса приходит после `before_body`."""
    headers = bearer(key) | ACCEPT | {"content-type": "application/json", "host": "triage.example"}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "root_path": "",
        "query_string": b"",
        "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
    }
    parts = [body]
    shown = b""

    async def receive() -> dict[str, Any]:
        if not parts:
            await asyncio.Event().wait()
        await before_body()
        return {"type": "http.request", "body": parts.pop(), "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        nonlocal shown
        shown += message.get("body", b"")

    await application(scope, receive, send)
    return shown.decode()


def test_request_keeps_its_access_while_body_arrives(application: FastAPI) -> None:
    params = {"name": "search_knowledge_base", "arguments": {"query": "ERR_POOL_429"}}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}).encode()
    shown: dict[str, str] = {}

    async def at_once() -> None: ...

    async def other_request() -> None:
        shown["globex-db"] = await posted(application, "globex-db", body, at_once)

    async def both() -> None:
        async with application.router.lifespan_context(application):
            shown["acme-db"] = await asyncio.wait_for(posted(application, "acme-db", body, other_request), 10)

    asyncio.run(both())

    assert {key: ("pool#intro" in text, "lines#intro" in text) for key, text in shown.items()} == {
        "acme-db": (True, False),
        "globex-db": (False, True),
    }


def test_note_is_saved_only_to_own_incident(client: TestClient) -> None:
    own, foreign = created(client), created(client, "globex-all")

    results = [called(client, "acme-none", "add_incident_note", incident_id=asked, note="Plan") for asked in (own, foreign)]

    assert [is_error for is_error, _ in results] == [False, True]
    assert (notes(client, own), notes(client, foreign, "globex-all")) == (["Plan"], [])


def test_without_knowledge_base_search_is_listed_and_refused(tmp_path: Path, provider: Provider) -> None:
    keys = [entry("first", ACME), entry("second", ACME)]
    with TestClient(knowledge_app(tmp_path, provider, keys)) as client:
        listed = rpc(client, "first", "tools/list").json()["result"]["tools"]
        refusal = called(client, "first", "search_knowledge_base", query="q")
        stats = rpc(client, "first", "resources/read", uri="kb://stats").json()
        found = called(client, "second", "search_incidents", query="q")

    assert [tool["name"] for tool in listed] == TOOLS
    assert refusal == (True, "service is not allowed: search without service or use search_incidents")
    assert stats["error"]["message"] == "service is not allowed"
    assert found[0] is False
    assert provider.calls == []


def test_missing_knowledge_base_looks_like_closed_one(tmp_path: Path, provider: Provider) -> None:
    requests: list[tuple[str, dict[str, Any]]] = [
        ("tools/list", {}),
        ("resources/list", {}),
        ("resources/read", {"uri": "kb://stats"}),
        ("tools/call", {"name": "search_knowledge_base", "arguments": {"query": "q"}}),
    ]
    answers = []

    for root, keys in (("without", [entry("key", ACME)]), ("closed", [entry("key", ACME), entry("other", ACME, ["*"])])):
        with TestClient(knowledge_app(tmp_path / root, provider, keys)) as client:
            answers.append([rpc(client, "key", method, **params).json() for method, params in requests])

    assert answers[0] == answers[1]


def test_large_body_is_refused(client: TestClient) -> None:
    body = b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"pad": "' + b"x" * 128 * 1024 + b'"}}'

    response = client.post("/mcp", content=body, headers=bearer("acme-all") | ACCEPT | {"content-type": "application/json"})

    assert response.status_code == 413


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_there_are_no_sessions(client: TestClient, method: str) -> None:
    assert client.request(method, "/mcp", headers=bearer("acme-all")).status_code == 405
    answer = rpc(client, "acme-all", "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "t", "version": "1"})
    assert (answer.status_code, answer.headers["content-type"]) == (200, "application/json")
    assert "mcp-session-id" not in answer.headers


def test_application_starts_again(application: FastAPI) -> None:
    for _ in range(2):
        with TestClient(application) as client:
            assert rpc(client, "acme-all", "tools/list").status_code == 200


MARKERS = ("acme-all", "Secret-Query", "Secret-Note", "Secret-Tool", "Secret-Argument", "Secret-Title", "ERR_POOL_429")


def test_requests_log_no_content(client: TestClient, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> None:
    incident_id = created(client, title="Secret-Title")
    caplog.set_level(1)

    called(client, "acme-all", "search_knowledge_base", query="Secret-Query")
    called(client, "acme-all", "search_incidents", query="Secret-Title")
    called(client, "acme-all", "add_incident_note", incident_id=incident_id, note="Secret-Note")
    called(client, "acme-all", "add_incident_note", incident_id="Secret-Argument", note="Secret-Note", extra="Secret-Argument")
    called(client, "acme-all", "Secret-Tool", field="Secret-Argument")

    assert caplog.records
    assert leaked_parts(MARKERS, "", caplog, capfd) == []
