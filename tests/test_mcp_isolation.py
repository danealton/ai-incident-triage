"""MCP-сервер: один на клиентов с разными ключами, запросы одновременные (спека 07, разделы 3 и 7)."""

import asyncio
from collections.abc import Awaitable, Callable
from threading import Barrier
from typing import Any

import pytest
from fakes import ACME, GLOBEX
from mcp import Client
from mcp.server.context import ServerRequestContext
from mcp_fakes import Site, read_stats, text_of, when_all_threads_are_busy
from mcp_types import Implementation

from triage.infrastructure.mcp.server import Access

# Различаются и тенант, и область.
KEYS = {"acme": Access(ACME, frozenset({"billing"})), "globex": Access(GLOBEX, frozenset({"checkout"}))}


def asked_by(ctx: ServerRequestContext[Any, Any]) -> str:
    params = ctx.session.client_params
    assert params is not None
    assert params.client_info is not None
    return params.client_info.name


type Question = Callable[[Client], Awaitable[str]]


def calling(name: str, **arguments: str) -> Question:
    async def question(client: Client) -> str:
        result = await client.call_tool(name, arguments)
        assert not result.is_error
        return text_of(result)

    return question


search = calling("search_knowledge_base", query="pool")


async def both(site: Site, questions: dict[str, Question], keys: dict[str, Access] = KEYS) -> dict[str, str]:
    """Клиенты спрашивают одновременно: сценарии начинаются, когда доступ получен для обоих."""
    seen: list[str] = []
    answers: dict[str, str] = {}

    def access_of(ctx: ServerRequestContext[Any, Any]) -> Access:
        seen.append(asked_by(ctx))
        return keys[seen[-1]]

    site.access_of = access_of
    server = site.built()
    async with (
        Client(server, client_info=Implementation(name="acme", version="1")) as acme,
        Client(server, client_info=Implementation(name="globex", version="1")) as globex,
    ):

        async def ask(name: str, client: Client) -> None:
            answers[name] = await questions[name](client)

        await when_all_threads_are_busy(
            lambda: len(seen) == 2,
            lambda: site.sources_asked,
            lambda: ask("acme", acme),
            lambda: ask("globex", globex),
        )
    return answers


@pytest.mark.parametrize("question", [search, read_stats], ids=["tool", "resource"])
def test_simultaneous_keys_are_not_mixed(question: Question) -> None:
    answers = asyncio.run(both(Site(), dict.fromkeys(KEYS, question)))
    assert "acme/billing" in answers["acme"]
    assert "globex/checkout" in answers["globex"]


def test_simultaneous_incident_searches_are_not_mixed() -> None:
    site = Site()
    made = {name: site.created("Pool is empty", tenant=access.tenant).id for name, access in KEYS.items()}
    answers = asyncio.run(both(site, dict.fromkeys(KEYS, calling("search_incidents", query="pool"))))
    assert [made[name] in answers[name] for name in KEYS] == [True, True]


def test_simultaneous_notes_are_not_mixed() -> None:
    site = Site()
    made = {name: site.created("Pool is empty", tenant=access.tenant) for name, access in KEYS.items()}
    asyncio.run(both(site, {name: calling("add_incident_note", incident_id=made[name].id, note=name) for name in KEYS}))
    for name, incident in made.items():
        stored = site.incidents.get(incident.tenant, incident.id)
        assert stored is not None
        assert [note.text for note in stored.notes] == [name]


def test_simultaneous_arguments_are_not_mixed() -> None:
    site = Site()
    pool, disk = site.created("Pool is empty"), site.created("Disk is full")
    questions = {"acme": calling("search_incidents", query="pool"), "globex": calling("search_incidents", query="disk")}
    answers = asyncio.run(both(site, questions, dict.fromkeys(KEYS, KEYS["acme"])))
    assert pool.id in answers["acme"]
    assert disk.id in answers["globex"]


def test_simultaneous_questions_are_not_mixed() -> None:
    site = Site()
    questions = {name: calling("search_knowledge_base", query=f"from {name}") for name in KEYS}
    asyncio.run(both(site, questions))
    assert {query.tenant: query.text for query in site.knowledge.queries} == {ACME: "from acme", GLOBEX: "from globex"}


def test_access_belongs_to_the_request_not_to_the_client() -> None:
    """Меняется то тенант, то одна область: память по клиенту или по тенанту отдала бы чужое."""
    site = Site()
    accesses = {
        "acme/billing": Access(ACME, frozenset({"billing"})),
        "acme/checkout": Access(ACME, frozenset({"checkout"})),
        "globex/checkout": Access(GLOBEX, frozenset({"checkout"})),
    }

    async def ask(client: Client) -> dict[str, list[str]]:
        answers = {}
        for name, access in accesses.items():
            site.access = access
            answers[name] = [await search(client), await read_stats(client)]
        return answers

    for name, texts in site.ask(ask).items():
        assert [name in text for text in texts] == [True, True]


def test_same_incidents_of_two_tenants() -> None:
    site = Site()
    made = {tenant: site.created("Pool is empty", tenant=tenant).id for tenant in (ACME, GLOBEX)}

    async def ask(client: Client) -> list[str]:
        found = []
        for tenant in (ACME, GLOBEX, ACME):
            site.access = Access(tenant, None)
            found.append(str((await client.call_tool("search_incidents", {"query": "pool"})).content))
        return found

    for tenant, text in zip((ACME, GLOBEX, ACME), site.ask(ask), strict=True):
        assert [owner for owner, incident_id in made.items() if incident_id in text] == [tenant]


@pytest.mark.parametrize("name", ["search_incidents", "search_knowledge_base", "add_incident_note", "stats"])
def test_waiting_call_does_not_stop_others(name: str) -> None:
    """Встреча двух вызовов в источнике: сценарий в цикле событий её не дождался бы."""
    site = Site()
    incident = site.created("Pool is empty")
    site.repository.meeting = site.knowledge.meeting = Barrier(2)
    arguments = {"incident_id": incident.id, "note": "plan"} if name == "add_incident_note" else {"query": "pool"}

    async def ask(client: Client) -> list[bool]:
        async def one() -> bool:
            if name == "stats":
                return bool(await read_stats(client))
            return not (await client.call_tool(name, arguments)).is_error

        return list(await asyncio.gather(one(), one()))

    assert site.ask(ask) == [True, True]
