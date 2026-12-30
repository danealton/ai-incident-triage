"""MCP-сервер через клиента в памяти: инструменты, отказы, прерывание, ресурс (спека 07, раздел 3)."""


import pytest
from fakes import ACME, GLOBEX
from mcp import Client
from mcp_fakes import Site, text_of
from mcp_types import Tool

from triage.infrastructure.mcp.server import Access

# Эти тексты проверены с живой моделью: с короткими она передавала неверные аргументы.
DESCRIPTIONS = {
    "search_incidents": (
        "Find incidents of your team whose title or description shares words with the query; more shared words come first. "
        "The incident you are investigating can be in the results: it is not a similar incident."
    ),
}


@pytest.fixture
def site() -> Site:
    return Site()


def listed(site: Site, name: str) -> Tool:
    [tool] = [tool for tool in site.ask(lambda client: client.list_tools()).tools if tool.name == name]
    return tool


def hints(tool: Tool) -> tuple[bool | None, bool | None, bool | None]:
    assert tool.annotations is not None
    return tool.annotations.read_only_hint, tool.annotations.destructive_hint, tool.annotations.idempotent_hint


def test_server_names_itself(site: Site) -> None:
    async def ask(client: Client) -> str | None:
        return client.server_info.name if client.server_info else None

    assert site.ask(ask) == "triage"


class TestSearchIncidents:
    def test_is_listed_as_reading(self, site: Site) -> None:
        tool = listed(site, "search_incidents")
        assert tool.description == DESCRIPTIONS["search_incidents"]
        assert tool.input_schema["required"] == ["query"]
        assert tool.input_schema["properties"]["query"]["type"] == "string"
        assert hints(tool) == (True, False, True)

    def test_finds_incidents_of_the_tenant(self, site: Site) -> None:
        one = site.created("Pool is empty")
        two = site.created("Pool timeout in checkout")
        site.created("Printer jam")
        site.created("Pool of a stranger", tenant=GLOBEX)
        site.incidents.resolve(ACME, one.id)
        found = site.report("search_incidents", query="pool timeout")["incidents"]
        assert [(item["id"], item["title"], item["status"]) for item in found] == [
            (two.id, "Pool timeout in checkout", "triaged"),
            (one.id, "Pool is empty", "resolved"),
        ]

    def test_sees_an_incident_created_later(self, site: Site) -> None:
        async def ask(client: Client) -> list[bool]:
            found = []
            for title in ("Pool one", "Pool two"):
                site.created(title)
                found.append("Pool two" in text_of(await client.call_tool("search_incidents", {"query": "pool"})))
            return found

        assert site.ask(ask) == [False, True]


class TestKnowledgeAccess:
    def test_incidents_need_no_services(self, site: Site) -> None:
        site.access = Access(ACME, None)
        incident = site.created("Pool is empty")
        assert site.report("search_incidents", query="pool")["incidents"][0]["id"] == incident.id
