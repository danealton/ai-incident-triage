"""MCP-сервер через клиента в памяти: инструменты, отказы, прерывание, ресурс (спека 07, раздел 3)."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

import pytest
from fakes import ACME, GLOBEX, ModelDown
from leaks import leaked_parts
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp_fakes import ACTIONS, Site, chunk, rated, read_stats, text_of
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS, Tool
from pydantic import ValidationError

from triage.domain.errors import KnowledgeUnavailableError, ModelError
from triage.domain.knowledge import ALL_SERVICES, DocType, SearchQuery, ServiceScope
from triage.domain.models import Incident, IncidentStatus, Severity
from triage.infrastructure.mcp.server import Access

MARK = "Zq7marker"
NO_INCIDENTS = "No incidents share words with the query. Use other words or search_knowledge_base."
NO_CHUNKS = "Nothing found. Use other words, drop the filters or use search_incidents."
NOT_ALLOWED = "service is not allowed: search without service or use search_incidents"
SERVICE = {"anyOf": [{"not": {"const": "shared"}, "pattern": "^[a-z0-9-]{1,50}$", "type": "string"}, {"type": "null"}]}

# Эти тексты проверены с живой моделью: с короткими она передавала неверные аргументы.
DESCRIPTIONS = {
    "search_incidents": (
        "Find incidents of your team whose title or description shares words with the query; more shared words come first. "
        "The incident you are investigating can be in the results: it is not a similar incident."
    ),
    "search_knowledge_base": (
        "Search the knowledge base. Returns fragments with chunk_id. For step-by-step fixes set doc_type to runbook. "
        "Leave service out unless you know its exact name: it only narrows the search."
    ),
    "add_incident_note": (
        "Save an action plan as a note on the incident. Changes data. "
        "Name the title and chunk_id of the sources in the note."
    ),
}


class IndexGone(KnowledgeUnavailableError):
    """Подкласс: адаптер может уточнить отказ."""


@pytest.fixture
def site() -> Site:
    return Site()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Лог всех логгеров, в том числе уровня ниже `DEBUG`."""
    caplog.set_level(1)
    logging.getLogger("triage").setLevel(1)
    return caplog


def listed(site: Site, name: str) -> Tool:
    [tool] = [tool for tool in site.ask(lambda client: client.list_tools()).tools if tool.name == name]
    return tool


def hints(tool: Tool) -> tuple[bool | None, bool | None, bool | None]:
    assert tool.annotations is not None
    return tool.annotations.read_only_hint, tool.annotations.destructive_hint, tool.annotations.idempotent_hint


def interruption(site: Site, name: str = "", **arguments: Any) -> MCPError:
    """Ошибка протокола; без `name` — у чтения `kb://stats`."""
    with pytest.raises(MCPError) as caught:
        if name:
            site.call(name, arguments)
        else:
            site.stats()
    return caught.value


def invalid() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        SearchQuery(tenant=ACME, services=ALL_SERVICES, text="", top_k=1)
    return caught.value


def served(log: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """Записи сервера от `WARNING`: их видит дежурный."""
    return [
        (record.levelname, record.getMessage())
        for record in log.records
        if record.name == "triage.infrastructure.mcp.server" and record.levelno >= logging.WARNING
    ]


def test_server_names_itself(site: Site) -> None:
    async def ask(client: Client) -> str | None:
        return client.server_info.name if client.server_info else None

    assert site.ask(ask) == "triage"


def test_lists_only_three_tools(site: Site) -> None:
    tools = site.ask(lambda client: client.list_tools()).tools
    assert {tool.name: tool.description for tool in tools} == DESCRIPTIONS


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

    def test_shows_triage_of_each(self, site: Site) -> None:
        steps = [f"Step {number}" for number in range(5)]
        site.stored(rated("i1", Severity.HIGH, Severity.LOW, steps)).stored(rated("i2", Severity.LOW, Severity.MEDIUM, ["Wait"]))
        found = site.report("search_incidents", query="pool")["incidents"]
        assert [(item["severity"], item["suggested_actions"]) for item in found] == [("medium", ["Wait"]), ("low", steps)]

    def test_without_triage_shows_reported_severity(self, site: Site) -> None:
        site.stored(
            Incident(id="i1", tenant=ACME, title="Pool", description="d", severity=Severity.HIGH, status=IncidentStatus.TRIAGING)
        )
        [item] = site.report("search_incidents", query="pool")["incidents"]
        assert (item["severity"], item["status"], item["suggested_actions"]) == ("high", "triaging", [])

    def test_limit(self, site: Site) -> None:
        made = [site.created(f"Pool {number}") for number in range(11)]
        ids = [incident.id for incident in reversed(made)]
        for limit, expected in ((2, ids[:2]), (6, ids[:6]), ("3", ids[:3]), (3.0, ids[:3]), (True, ids[:1]), (1, ids[:1]), (10, ids[:10])):
            found = site.report("search_incidents", query="pool", limit=limit)["incidents"]
            assert [item["id"] for item in found] == expected
        assert [item["id"] for item in site.report("search_incidents", query="pool")["incidents"]] == ids[:5]

    def test_shows_nothing_else(self, site: Site) -> None:
        site.created("Пул <исчерпан> & закрыт", description=f"pool {MARK}")
        result = site.call("search_incidents", {"query": "pool"})
        text = text_of(result)
        assert MARK not in str(result)
        assert "Пул <исчерпан> & закрыт" in text
        assert ACTIONS[1] in text
        [item] = json.loads(text)["incidents"]
        assert item.keys() == {"id", "title", "severity", "status", "suggested_actions"}
        assert json.loads(text).keys() == {"incidents"}

    def test_sees_an_incident_created_later(self, site: Site) -> None:
        async def ask(client: Client) -> list[bool]:
            found = []
            for title in ("Pool one", "Pool two"):
                site.created(title)
                found.append("Pool two" in text_of(await client.call_tool("search_incidents", {"query": "pool"})))
            return found

        assert site.ask(ask) == [False, True]

    def test_nothing_found(self, site: Site) -> None:
        site.created("Printer jam")
        assert site.report("search_incidents", query="pool") == {"incidents": [], "hint": NO_INCIDENTS}


class TestArguments:
    """Неверный вызов — ошибка для модели: поле и причина, без значений и придуманных имён."""

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("search_incidents", {"query": "pool"}),
            ("search_knowledge_base", {"query": "pool"}),
            ("add_incident_note", {"incident_id": "i1", "note": "plan"}),
        ],
    )
    def test_unknown_argument(self, site: Site, name: str, arguments: dict[str, Any]) -> None:
        assert site.refusal(name, **arguments, servise=MARK) == "invalid arguments: unknown argument"
        assert (site.access_calls, site.sources_asked) == (0, 0)

    @pytest.mark.parametrize("name", ["search_incidents", "search_knowledge_base"])
    @pytest.mark.parametrize(
        ("arguments", "problem"),
        [
            ({"query": "pool", "limit": 0}, "limit: Input should be greater than or equal to 1"),
            ({"query": "pool", "limit": 11}, "limit: Input should be less than or equal to 10"),
            ({"query": "pool", "limit": None}, "limit: Input should be a valid integer"),
            ({}, "query: Field required"),
            ({"query": ""}, "query: String should have at least 1 character"),
            ({"query": "p" * 1001}, "query: String should have at most 1000 characters"),
            ({"query": "", "limit": 11}, "query: String should have at least 1 character; limit: Input should be less than or equal to 10"),
        ],
    )
    def test_invalid_search(self, site: Site, name: str, arguments: dict[str, Any], problem: str) -> None:
        assert site.refusal(name, **arguments) == f"invalid arguments: {problem}"
        assert (site.repository.touched, site.knowledge.queries) == ([], [])

    @pytest.mark.parametrize("doc_type", ["runbok", ["runbook"], ""])
    def test_invalid_doc_type(self, site: Site, doc_type: object) -> None:
        refusal = site.refusal("search_knowledge_base", query="pool", doc_type=doc_type)
        assert refusal == "invalid arguments: doc_type: Input should be 'runbook' or 'incident'"
        assert site.knowledge.queries == []

    def test_no_arguments_at_all(self, site: Site) -> None:
        result = site.call("search_incidents")
        assert result.is_error
        assert "query: Field required" in str(result.content)

    def test_unknown_tool(self, site: Site) -> None:
        assert site.refusal("resolve_incident") == "unknown tool, use one of the listed tools"
        assert site.access_calls == 0

    def test_correct_call_after_refusal(self, site: Site) -> None:
        incident = site.created("Pool is empty")

        async def ask(client: Client) -> tuple[bool | None, str]:
            refused = await client.call_tool("search_incidents", {"query": "pool", "limit": 11})
            return refused.is_error, str((await client.call_tool("search_incidents", {"query": "pool"})).content)

        is_error, text = site.ask(ask)
        assert is_error
        assert incident.id in text

    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("search_incidents", {"query": "pool", MARK: "x"}),
            ("search_incidents", {"query": "pool", "servise": MARK}),
            ("search_incidents", {"query": [MARK]}),
            ("search_incidents", {"query": "pool", "limit": MARK}),
            (MARK, {}),
            ("search_knowledge_base", {"query": "pool", "service": f"{MARK}!"}),
            ("search_knowledge_base", {"query": "pool", "doc_type": MARK}),
            ("add_incident_note", {"incident_id": [MARK], "note": "plan"}),
            ("add_incident_note", {"incident_id": "i1", "note": MARK * 300}),
        ],
    )
    def test_does_not_repeat_what_was_sent(
        self,
        site: Site,
        log: pytest.LogCaptureFixture,
        capfd: pytest.CaptureFixture[str],
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        result = site.call(name, arguments)
        assert result.is_error
        assert served(log) == []
        assert leaked_parts((MARK,), str(result), log, capfd) == []

    def test_schema_of_incident_search(self, site: Site) -> None:
        schema = listed(site, "search_incidents").input_schema
        schema.pop("title")
        assert schema == {
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 1000, "title": "Query"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5, "title": "Limit"},
            },
        }


class TestSearchKnowledgeBase:
    def test_is_listed_as_reading(self, site: Site) -> None:
        tool = listed(site, "search_knowledge_base")
        assert tool.description == DESCRIPTIONS["search_knowledge_base"]
        schema = tool.input_schema
        schema.pop("title")
        assert hints(tool) == (True, False, True)
        assert schema == {
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "$defs": {"DocType": {"enum": ["runbook", "incident"], "title": "DocType", "type": "string"}},
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 1000, "title": "Query"},
                "service": {**SERVICE, "default": None, "title": "Service"},
                "doc_type": {"anyOf": [{"$ref": "#/$defs/DocType"}, {"type": "null"}], "default": None},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 3, "title": "Limit"},
            },
        }

    @pytest.mark.parametrize(
        ("arguments", "doc_type", "top_k"),
        [
            ({"query": "pool", "doc_type": "runbook", "limit": 7}, DocType.RUNBOOK, 7),
            ({"query": "login storm", "doc_type": "incident", "limit": 1}, DocType.INCIDENT, 1),
            ({"query": " Pool Down "}, None, 3),
            ({"query": "pool", "limit": "4"}, None, 4),
            ({"query": "pool", "doc_type": None, "service": None}, None, 3),
        ],
    )
    def test_asks_within_the_key(
        self, site: Site, arguments: dict[str, Any], doc_type: DocType | None, top_k: int
    ) -> None:
        for access in (Access(ACME, frozenset({"billing", "checkout"})), Access(GLOBEX, ALL_SERVICES)):
            site.access = access
            site.report("search_knowledge_base", **arguments)
            assert access.services is not None
            expected = SearchQuery(
                tenant=access.tenant, services=access.services, text=arguments["query"], doc_type=doc_type, top_k=top_k
            )
            assert site.knowledge.queries == [expected]
            assert site.access_calls == 1
            site.knowledge.queries.clear()
            site.access_calls = 0

    def test_shows_fragments_in_order(self, site: Site) -> None:
        site.knowledge.chunks = [chunk("b#2", "Второй <шаг>", title="Login", section="Why", service="auth"), chunk("a#1")]
        text = text_of(site.call("search_knowledge_base", {"query": "pool"}))
        assert "Второй <шаг>" in text
        assert json.loads(text) == {
            "chunks": [
                {"chunk_id": "b#2", "title": "Login", "section": "Why", "service": "auth", "text": "Второй <шаг>"},
                {
                    "chunk_id": "a#1",
                    "title": "Pool runbook",
                    "section": "Fix",
                    "service": "checkout",
                    "text": "Restart the pool.",
                },
            ]
        }

    def test_nothing_found(self, site: Site) -> None:
        site.knowledge.chunks = []
        assert site.report("search_knowledge_base", query="pool") == {"chunks": [], "hint": NO_CHUNKS}

    def test_long_text_is_cut(self, site: Site) -> None:
        site.knowledge.chunks = [chunk("a", "я" * 4013), chunk("b", "ю" * 2000), chunk("c", "э" * 2001)]
        found = site.report("search_knowledge_base", query="pool")["chunks"]
        assert [(item["chunk_id"], item["text"]) for item in found] == [
            ("a", "я" * 2000 + "...[truncated 2013 chars]"),
            ("b", "ю" * 2000),
            ("c", "э" * 2000 + "...[truncated 1 chars]"),
        ]


class TestKnowledgeAccess:
    @pytest.mark.parametrize(
        ("services", "service"), [(frozenset({"billing"}), "checkout"), (None, None), (None, "billing")]
    )
    def test_refusal_is_the_same(self, site: Site, services: frozenset[str] | None, service: str | None) -> None:
        site.access = Access(ACME, services)
        assert site.refusal("search_knowledge_base", query="pool", service=service) == NOT_ALLOWED
        assert site.knowledge.queries == []

    @pytest.mark.parametrize("services", [frozenset({"billing", "checkout"}), ALL_SERVICES], ids=["named", "all"])
    def test_service_narrows(self, site: Site, services: Any) -> None:
        site.access = Access(ACME, services)
        site.report("search_knowledge_base", query="pool", service="checkout")
        assert site.knowledge.queries[0].services == frozenset({"checkout"})

    @pytest.mark.parametrize("service", ["shared", "../billing", ""])
    def test_not_a_service(self, site: Site, service: str) -> None:
        refusal = site.refusal("search_knowledge_base", query="pool", service=service)
        assert refusal == "invalid arguments: service: Value error, invalid service"

    def test_closed_service_is_not_named(
        self, site: Site, log: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
    ) -> None:
        site.access = Access(ACME, frozenset({"billing"}))
        result = site.call("search_knowledge_base", {"query": "pool", "service": "zq7closed"})
        assert result.is_error
        assert served(log) == []
        assert leaked_parts(("zq7closed",), str(result), log, capfd) == []

    def test_incidents_need_no_services(self, site: Site) -> None:
        site.access = Access(ACME, None)
        incident = site.created("Pool is empty")
        assert site.report("search_incidents", query="pool")["incidents"][0]["id"] == incident.id

    def test_note_needs_no_services(self, site: Site) -> None:
        site.access = Access(ACME, None)
        incident = site.created("Pool is empty")
        assert site.report("add_incident_note", incident_id=incident.id, note="plan") == {"status": "note added"}


class TestInterruption:
    """Сбой источника и баг — `MCPError`, а не ошибка для модели: иначе она придумает ответ без данных."""

    @pytest.mark.parametrize(
        ("error", "text"),
        [
            (KnowledgeUnavailableError(MARK), "knowledge base index is unavailable, check the index (make index)"),
            (IndexGone(MARK), "knowledge base index is unavailable, check the index (make index)"),
            (ModelError(MARK), "embedding model is unavailable, try again later"),
            (ModelDown(MARK), "embedding model is unavailable, try again later"),
        ],
        ids=["index", "index-subclass", "model", "model-subclass"],
    )
    @pytest.mark.parametrize("name", ["search_knowledge_base", ""], ids=["tool", "resource"])
    def test_source_is_unavailable(
        self,
        site: Site,
        log: pytest.LogCaptureFixture,
        capfd: pytest.CaptureFixture[str],
        name: str,
        error: Exception,
        text: str,
    ) -> None:
        site.knowledge.error = error
        raised = interruption(site, name, **({"query": MARK} if name else {}))
        assert (raised.code, raised.message, raised.data) == (-32050, text, None)
        self.check_only_class_is_seen(raised, error, log, capfd)
        assert site.sources_asked == 1

    @pytest.mark.parametrize(
        "error",
        [
            RuntimeError(MARK),
            invalid(),
            MCPError(1, MARK, MARK),
            MCPError(INVALID_PARAMS, MARK, MARK),
            MCPError(-32050, MARK, MARK),
        ],
        ids=["runtime", "validation", "protocol", "protocol-invalid", "protocol-unavailable"],
    )
    @pytest.mark.parametrize(
        ("name", "arguments"),
        [
            ("search_knowledge_base", {"query": MARK}),
            ("search_incidents", {"query": MARK}),
            ("add_incident_note", {"incident_id": MARK, "note": MARK}),
            ("", {}),
        ],
        ids=["knowledge", "incidents", "note", "resource"],
    )
    @pytest.mark.parametrize("where", ["source", "access"])
    def test_bug(
        self,
        site: Site,
        log: pytest.LogCaptureFixture,
        capfd: pytest.CaptureFixture[str],
        name: str,
        arguments: dict[str, Any],
        error: Exception,
        where: str,
    ) -> None:
        def broken(_ctx: object) -> Access:
            raise error

        if where == "access":
            site.access_of = broken
        else:
            site.repository.error = site.knowledge.error = error
        raised = interruption(site, name, **arguments)
        assert (raised.code, raised.message, raised.data) == (INTERNAL_ERROR, "internal error", None)
        assert site.sources_asked == (0 if where == "access" else 1)
        self.check_only_class_is_seen(raised, error, log, capfd)

    def test_next_call_succeeds(self, site: Site) -> None:
        async def ask(client: Client) -> str:
            site.knowledge.error = KnowledgeUnavailableError("gone")
            with pytest.raises(MCPError):
                await client.call_tool("search_knowledge_base", {"query": "pool"})
            site.knowledge.error = None
            return str((await client.call_tool("search_knowledge_base", {"query": "pool"})).content)

        assert "acme/*" in site.ask(ask)

    @staticmethod
    def check_only_class_is_seen(
        raised: MCPError, error: Exception, log: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
    ) -> None:
        assert served(log) == [("ERROR", f"mcp request failed: {type(error).__name__}")]
        # `from None` лишь прячет исходную ошибку: в `__context__` она осталась бы.
        assert (raised.__cause__, raised.__context__) == (None, None)
        assert leaked_parts((MARK,), "", log, capfd) == []


class TestAddIncidentNote:
    def test_is_listed_as_destructive(self, site: Site) -> None:
        tool = listed(site, "add_incident_note")
        assert tool.description == DESCRIPTIONS["add_incident_note"]
        schema = tool.input_schema
        schema.pop("title")
        assert hints(tool) == (False, True, False)
        assert schema == {
            "type": "object",
            "additionalProperties": False,
            "required": ["incident_id", "note"],
            "properties": {
                "incident_id": {"type": "string", "title": "Incident Id"},
                "note": {"type": "string", "minLength": 1, "maxLength": 2000, "title": "Note"},
            },
        }

    @pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
    def test_notes_are_kept_in_order(self, site: Site, closed: bool) -> None:
        texts = ["  Шаг <2> & 3\n", "x", "ж" * 2000]
        incident, other = site.created("Pool is empty"), site.created("Printer jam")
        if closed:
            site.incidents.resolve(ACME, incident.id)
        for text in texts:
            assert site.report("add_incident_note", incident_id=incident.id, note=text) == {"status": "note added"}
        assert self.notes(site, incident) == texts
        assert self.notes(site, other) == []

    def test_note_is_saved_before_the_answer(self, site: Site) -> None:
        incident = site.created("Pool is empty")
        site.repository.save_seconds = 0.05

        async def ask(client: Client) -> tuple[datetime, list[str]]:
            started = datetime.now(UTC)
            await client.call_tool("add_incident_note", {"incident_id": incident.id, "note": "plan"})
            # Здесь, а не после клиента: его закрытие дождалось бы и записи в фоне.
            return started, self.notes(site, incident)

        started, notes = site.ask(ask)
        assert notes == ["plan"]
        stored = site.incidents.get(ACME, incident.id)
        assert stored is not None
        assert started <= stored.notes[0].created_at <= datetime.now(UTC)

    def test_failed_save_is_not_hidden_or_repeated(self, site: Site) -> None:
        incident = site.created("Pool is empty")
        site.repository.save_error = RuntimeError("disk is full")
        raised = interruption(site, "add_incident_note", incident_id=incident.id, note="plan")
        assert raised.code == INTERNAL_ERROR
        assert site.repository.touched.count("save") == 1

    @pytest.mark.parametrize(
        ("note", "problem"),
        [("", "String should have at least 1 character"), ("ж" * 2001, "String should have at most 2000 characters")],
        ids=["empty", "long"],
    )
    def test_invalid_note(self, site: Site, note: str, problem: str) -> None:
        incident = site.created("Pool is empty")
        assert site.refusal("add_incident_note", incident_id=incident.id, note=note) == f"invalid arguments: note: {problem}"
        assert site.repository.touched == []

    def test_no_such_incident(self, site: Site) -> None:
        own = site.created("Pool is empty")
        stranger = site.created("Pool of a stranger", tenant=GLOBEX)
        for incident_id in (stranger.id, "missing", f"../globex/{stranger.id}", f"../acme/{own.id}", f"{own.id}/", ""):
            refusal = site.refusal("add_incident_note", incident_id=incident_id, note="plan")
            assert refusal == "incident not found, use search_incidents"
        assert "save" not in site.repository.touched
        assert site.incidents.get(GLOBEX, stranger.id) == stranger

    @pytest.mark.parametrize("status", [IncidentStatus.TRIAGING, IncidentStatus.RESOLVED])
    def test_triage_is_not_finished(self, site: Site, status: IncidentStatus) -> None:
        site.stored(Incident(id="i1", tenant=ACME, title="Pool", description="d", status=status))
        refusal = site.refusal("add_incident_note", incident_id="i1", note="plan")
        assert refusal == "triage is not finished, a note cannot be added yet"
        assert "save" not in site.repository.touched

    @staticmethod
    def notes(site: Site, incident: Incident) -> list[str]:
        stored = site.incidents.get(ACME, incident.id)
        assert stored is not None
        return [note.text for note in stored.notes]


class TestWithoutKnowledge:
    """Базы знаний нет ни у одного ключа: сервер отвечает как ключу без `services`."""

    @pytest.fixture
    def site(self) -> Site:
        site = Site()
        site.has_knowledge = False
        return site

    @pytest.mark.parametrize("services", [None, ALL_SERVICES], ids=["closed", "all"])
    def test_search_and_stats_are_refused(
        self, site: Site, log: pytest.LogCaptureFixture, services: ServiceScope | None
    ) -> None:
        site.access = Access(ACME, services)

        raised = interruption(site)

        assert (raised.code, raised.message, raised.data) == (INVALID_PARAMS, "service is not allowed", None)
        assert site.refusal("search_knowledge_base", query="pool") == NOT_ALLOWED
        assert served(log) == []

    def test_tools_are_the_same_and_incidents_work(self, site: Site) -> None:
        names = [tool.name for tool in site.ask(lambda client: client.list_tools()).tools]

        assert names == ["search_incidents", "search_knowledge_base", "add_incident_note"]
        assert site.report("search_incidents", query="pool")["incidents"] == []


class TestStats:
    def test_is_listed(self, site: Site) -> None:
        [resource] = site.ask(lambda client: client.list_resources()).resources
        assert (resource.uri, resource.name, resource.mime_type) == ("kb://stats", "stats", "application/json")
        assert resource.description == "Number of documents and fragments per service of the knowledge base."

    def test_names_itself_in_the_answer(self, site: Site) -> None:
        [content] = site.ask(lambda client: client.read_resource("kb://stats")).contents
        assert (content.uri, content.mime_type) == ("kb://stats", "application/json")

    @pytest.mark.parametrize(
        ("access", "service"),
        [(Access(ACME, frozenset({"billing", "auth"})), "acme/auth+billing"), (Access(GLOBEX, ALL_SERVICES), "globex/*")],
    )
    def test_numbers_of_the_key(self, site: Site, access: Access, service: str) -> None:
        site.access = access
        assert site.stats() == [
            {"service": service, "documents": 2, "chunks": 7},
            {"service": "shared", "documents": 1, "chunks": 3},
        ]
        assert site.knowledge.asked == [(access.tenant, access.services)]
        assert site.access_calls == 1

    def test_key_without_services(self, site: Site, log: pytest.LogCaptureFixture) -> None:
        site.access = Access(ACME, None)
        raised = interruption(site)
        assert (raised.code, raised.message, raised.data) == (INVALID_PARAMS, "service is not allowed", None)
        assert site.knowledge.asked == []
        assert served(log) == []

    @pytest.mark.parametrize("uri", [f"kb://{MARK}", "kb://stats/", f"file:///{MARK}"])
    def test_unknown_resource(
        self, site: Site, log: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str], uri: str
    ) -> None:
        with pytest.raises(MCPError) as caught:
            site.ask(lambda client: client.read_resource(uri))
        assert (caught.value.code, caught.value.message, caught.value.data) == (INVALID_PARAMS, "unknown resource", None)
        assert (site.access_calls, site.sources_asked) == (0, 0)
        assert served(log) == []
        assert leaked_parts((MARK,), "", log, capfd) == []


def test_answers_are_not_logged(site: Site, log: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> None:
    site.stored(rated(MARK, Severity.LOW, Severity.LOW, [f"Restart {MARK}"], title=f"Pool {MARK}"))
    site.stored(Incident(id=f"{MARK}-new", tenant=ACME, title="Printer", description="d"))
    site.knowledge.chunks = [chunk(MARK, f"Restart {MARK}")]

    async def ask(client: Client) -> list[bool | None]:
        await read_stats(client)
        calls: list[tuple[str, dict[str, Any]]] = [
            ("search_incidents", {"query": MARK}),
            ("search_knowledge_base", {"query": MARK}),
            ("add_incident_note", {"incident_id": MARK, "note": MARK}),
            ("add_incident_note", {"incident_id": f"{MARK}-gone", "note": MARK}),
            ("add_incident_note", {"incident_id": f"{MARK}-new", "note": MARK}),
        ]
        return [(await client.call_tool(name, arguments)).is_error for name, arguments in calls]

    assert site.ask(ask) == [False, False, False, True, True]
    assert served(log) == []
    assert leaked_parts((MARK,), "", log, capfd) == []
