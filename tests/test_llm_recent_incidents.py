"""Инструмент `lookup_recent_incidents` (спека 04, раздел 4.1): последние инциденты категории из репозитория."""

import json
import logging
import re
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from typing import Any

import pytest
from apps import ExplicitSettings, client_of
from fakes import ACME, DEFAULT, GLOBEX
from llm_fakes import (
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunks_response,
    no_tool_calls,
)
from test_llm import INCIDENT
from test_llm_breaker import OK, outcome
from test_llm_tool_calls import AUTH, DATABASE, after_incident, output
from test_llm_tool_output import LIMIT, tool_messages
from test_llm_tools import adapter, bodies

from triage.application.service import IncidentService
from triage.domain.events import TriageEvent
from triage.domain.models import (
    Category,
    Incident,
    IncidentIn,
    IncidentStatus,
    Note,
    Severity,
    Tenant,
    TriageResult,
    TriagerKind,
)
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import create_app

LOOKUP = "lookup_recent_incidents"
# Вердикты чередуются: порядок по тяжести не совпадёт с порядком по времени. Оба выше заявленной `low`.
VERDICTS = (Severity.MEDIUM, Severity.HIGH)


def past_id(number: int) -> str:
    """`id` убывает, когда время растёт: в проде он случайный, порядка не даёт."""
    return f"{99 - number}-past"


def past(
    number: int,
    category: Category = Category.DATABASE,
    *,
    title: str | None = None,
    status: IncidentStatus = IncidentStatus.TRIAGED,
    triager: TriagerKind = TriagerKind.LLM,
    tenant: Tenant = DEFAULT,
) -> Incident:
    """Инцидент с триажем; заявленная `severity` ниже вердикта, описание узнаваемо; дата давняя: «недавние» — последние, а не за неделю."""
    incident_id = past_id(number)
    return Incident(
        id=incident_id,
        tenant=tenant,
        title=title or f"Title {number}",
        description="withheld description",
        source="withheld source",
        severity=Severity.LOW,
        status=status,
        created_at=datetime(2020, 12, 18, 10, tzinfo=UTC) + timedelta(minutes=number),
        triage=TriageResult(
            incident_id=incident_id,
            category=category,
            severity=VERDICTS[number % 2],
            summary="withheld summary",
            suggested_actions=["withheld action"],
            assignee="withheld assignee",
            confidence=0.5,
            triager=triager,
        ),
    )


def shown(number: int, status: str = "triaged") -> dict[str, str]:
    """Запись вывода об инциденте `past(number)`: только эти поля, `severity` — из вердикта."""
    return {
        "id": past_id(number),
        "title": f"Title {number}",
        "severity": VERDICTS[number % 2].value,
        "status": status,
        "created_at": f"2020-12-18T10:{number:02}:00+00:00",
    }


def stored(*incidents: Incident) -> InMemoryIncidentRepository:
    repository = InMemoryIncidentRepository()
    for incident in incidents:
        repository.save(incident)
    return repository


def lookup(arguments: str = DATABASE) -> ReplayLLM:
    """Модель один раз зовёт `lookup_recent_incidents`."""
    part = call_part(0, arguments, call_id="call_a", name=LOOKUP)
    return ReplayLLM(answer_response(), tools=[chunks_response(calling([part]))])


def found(fake: ReplayLLM) -> Any:
    """Вывод последнего вызова в последнем запросе ответа; его нет — `None`."""
    outputs = [text for _, texts in tool_messages(fake)[-1:] for text in texts]
    return json.loads(outputs[-1]) if outputs else None


def test_shows_five_newest_incidents_of_category_newest_first() -> None:
    fake = lookup()
    history = stored(*(past(number) for number in range(7)))

    result = outcome(adapter(fake, history))

    assert (result, found(fake)) == (OK, {"incidents": [shown(number) for number in (6, 5, 4, 3, 2)]})


def test_category_is_chosen_before_limit_and_closed_or_heuristic_triage_counts() -> None:
    # Чужие новее своих: лимит до отбора по категории не оставил бы ни одного.
    own = [
        past(0, Category.AUTH, triager=TriagerKind.HEURISTIC),
        past(1, Category.AUTH, status=IncidentStatus.RESOLVED),
    ]
    fake = lookup(AUTH)

    result = outcome(adapter(fake, stored(*own, *(past(number) for number in range(2, 60)))))

    assert (result, found(fake)) == (OK, {"incidents": [shown(1, "resolved"), shown(0)]})


def test_no_incidents_of_category_is_empty_list() -> None:
    fake = lookup()

    result = outcome(adapter(fake, stored(past(0, Category.API))))

    assert (result, found(fake)) == (OK, {"incidents": []})


def test_call_goes_to_history_next_to_owner_call_with_outputs_under_their_ids() -> None:
    parts = [call_part(0, DATABASE, call_id="call_a"), call_part(1, DATABASE, call_id="call_b", name=LOOKUP)]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    result = outcome(adapter(fake, stored(past(0))))

    [answer] = bodies(fake.requests)
    (_, _, calls), *outputs = after_incident(answer)
    assert (result, [(call["id"], call["function"]) for call in calls], outputs) == (
        OK,
        [
            ("call_a", {"name": "get_service_owner", "arguments": DATABASE}),
            ("call_b", {"name": LOOKUP, "arguments": DATABASE}),
        ],
        [output("call_a", "oncall-db"), ("output", "call_b", {"incidents": [shown(0)]})],
    )


def test_invalid_arguments_are_reported_and_no_incidents_are_shown() -> None:
    fake = lookup('{"category":"storage"}')

    result = outcome(adapter(fake, stored(past(0))))

    calls = [call for called, _ in tool_messages(fake)[-1:] for call in called]
    report = found(fake) or {}
    assert (result, calls, report.keys(), report.get("error")) == (
        OK,
        [{"name": LOOKUP, "arguments": "{}"}],
        {"error", "fields"},
        "invalid arguments",
    )


def test_long_titles_are_cut_from_oldest_incidents() -> None:
    # Кавычка в JSON — два символа: пять заголовков предельной длины не помещаются.
    fake = lookup()

    result = outcome(adapter(fake, stored(*(past(number, title='"' * 200) for number in range(5)))))

    whole = json.dumps({"incidents": [{**shown(number), "title": '"' * 200} for number in (4, 3, 2, 1, 0)]})
    outputs = [texts for _, texts in tool_messages(fake)[-1:]]
    assert (result, outputs) == (OK, [[f"{whole[:LIMIT]}...[truncated {len(whole) - LIMIT} chars]"]])


def test_logs_carry_nothing_of_found_incidents(caplog: pytest.LogCaptureFixture) -> None:
    fake = lookup()

    with caplog.at_level(logging.DEBUG):
        result = outcome(adapter(fake, stored(past(0))))

    lines = [f"{record.getMessage()} {record.__dict__!r}" for record in caplog.records]
    leaked = [text for text in (past_id(0), "Title 0", "withheld", LOOKUP) if any(text in line for line in lines)]
    assert (result, found(fake), leaked) == (OK, {"incidents": [shown(0)]}, [])


def test_each_call_reads_repository_anew() -> None:
    part = call_part(0, DATABASE, call_id="call_a", name=LOOKUP)
    tools = [chunks_response(calling([part])), no_tool_calls(), chunks_response(calling([part]))]
    fake = ReplayLLM(answer_response(), answer_response(), tools=tools)
    history = stored(past(0))
    triager = adapter(fake, history)

    first = outcome(triager)
    history.save(past(1))
    second = outcome(triager)

    assert (first, second, found(fake)) == (OK, OK, {"incidents": [shown(1), shown(0)]})


def test_lookup_reads_incidents_of_service_without_current_one() -> None:
    # Обе записи — базы данных (так отвечает фейк); у второй в момент вызова ещё нет триажа.
    part = call_part(0, DATABASE, call_id="call_a", name=LOOKUP)
    fake = ReplayLLM(answer_response(), answer_response(), tools=[no_tool_calls(), chunks_response(calling([part]))])
    client = client_of(create_app(ExplicitSettings(triager=TriagerKind.LLM), fake.client()))

    posted = [
        client.post("/incidents", json={"title": title, "description": INCIDENT.description}).json()
        for title in ("First", "Second")
    ]

    assert [incident["triage"]["triager"] for incident in posted] == ["llm", "llm"]
    seen = [(incident["id"], incident["title"]) for incident in (found(fake) or {}).get("incidents", [])]
    assert seen == [(posted[0]["id"], "First")]


def of(tenant: Tenant) -> Incident:
    return INCIDENT.model_copy(update={"tenant": tenant})


@pytest.mark.parametrize(
    ("caller", "expected"),
    [(ACME, [1, 0]), (GLOBEX, [3, 2]), (Tenant("initech"), [])],
    ids=["acme", "globex", "no-own"],
)
def test_only_incidents_of_tenant_of_current_one_are_shown(caller: Tenant, expected: list[int]) -> None:
    # Чужие новее и их больше пяти: лимит до отбора по тенанту не оставил бы ни одного своего.
    owners = [ACME, ACME, GLOBEX, GLOBEX, *[DEFAULT] * 10]
    closed = (IncidentStatus.TRIAGED, IncidentStatus.RESOLVED)
    history = stored(*(past(n, tenant=owner, status=closed[n % 2]) for n, owner in enumerate(owners)))
    fake = lookup()

    result = outcome(adapter(fake, history), of(caller))

    shown_own = [shown(number, closed[number % 2].value) for number in expected]
    assert (result, found(fake)) == (OK, {"incidents": shown_own})


def test_triage_of_another_tenant_during_request_does_not_mix() -> None:
    # Окно без событий, чередование его не видит: `GLOBEX` проходит целиком, пока запрос `ACME` в полёте.
    part = call_part(0, DATABASE, call_id="call_a", name=LOOKUP)
    fake = ReplayLLM(
        answer_response(),
        answer_response(),
        tools=[chunks_response(calling([part])) for _ in range(2)],
        on_tool_request={1: lambda: nested.append(outcome(triager, of(GLOBEX)))},
    )
    triager = adapter(fake, stored(past(0, tenant=ACME), past(1, tenant=GLOBEX)))
    nested: list[str] = []

    result = outcome(triager, of(ACME))

    # Ответы по порядку: вложенный, внешний.
    outputs = [[json.loads(text) for text in texts] for _, texts in tool_messages(fake)[-2:]]
    assert (result, nested, outputs) == (OK, [OK], [[{"incidents": [shown(1)]}], [{"incidents": [shown(0)]}]])


def test_interleaved_triages_of_two_tenants_do_not_mix(caplog: pytest.LogCaptureFixture) -> None:
    # Адаптер один на приложение: два открытых потока, по событию за шаг, у каждого по два вызова.
    part = call_part(0, DATABASE, call_id="call_a", name=LOOKUP)
    tools = [chunks_response(calling([part])) for _ in range(4)]
    fake = ReplayLLM(answer_response(), answer_response(), tools=tools)
    triager = adapter(fake, stored(past(0, tenant=ACME), past(1, tenant=GLOBEX)))
    current = [of(tenant).model_copy(update={"id": f"inc-{tenant}", "title": tenant}) for tenant in (ACME, GLOBEX)]
    results: list[str] = []

    def whole(incident: Incident) -> Generator[TriageEvent]:
        results.append((yield from triager.stream(incident)).incident_id)

    with caplog.at_level(logging.DEBUG, logger="triage.llm"):
        for _ in zip_longest(*map(whole, current)):
            pass

    outputs = {
        json.loads(body["messages"][1]["content"].removeprefix("<incident>").removesuffix("</incident>"))["title"]: [
            json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"
        ]
        for body in bodies(fake.requests)
    }
    assert outputs == {"acme": [{"incidents": [shown(0)]}] * 2, "globex": [{"incidents": [shown(1)]}] * 2}
    logged = [name for record in caplog.records for name in re.findall(r"incident_id=(\S+)", record.getMessage())]
    # Запись на каждый вызов модели: три раунда (в третьем инструментов не просит) и ответ.
    assert (results, sorted(logged)) == (["inc-acme", "inc-globex"], ["inc-acme"] * 4 + ["inc-globex"] * 4)


def test_lookup_in_application_does_not_show_incident_of_another_tenant() -> None:
    part = call_part(0, DATABASE, call_id="call_a", name=LOOKUP)
    tools = [no_tool_calls(), no_tool_calls(), chunks_response(calling([part]))]
    fake = ReplayLLM(*(answer_response() for _ in range(3)), tools=tools)
    application = create_app(ExplicitSettings(triager=TriagerKind.LLM), fake.client())
    service: IncidentService = application.state.service

    foreign = client_of(application).post("/incidents", json={"title": "Foreign", "description": "D"})
    own, current = (service.create(ACME, IncidentIn(title=title, description="D")) for title in ("Own", "Current"))

    # Иначе «чужого не видно» выполнялось бы и без чужого инцидента.
    assert foreign.status_code == 201
    assert current.triage is not None and current.triage.triager == "llm"
    seen = [(incident["id"], incident["title"]) for incident in (found(fake) or {}).get("incidents", [])]
    assert seen == [(own.id, "Own")]


def test_tenant_named_by_model_is_invalid_argument_and_shows_nothing() -> None:
    fake = lookup('{"category":"database","tenant":"globex"}')

    result = outcome(adapter(fake, stored(past(0, tenant=ACME), past(1, tenant=GLOBEX))), of(ACME))

    report = found(fake)
    assert (result, report.keys(), report.get("error")) == (OK, {"error", "fields"}, "invalid arguments")


@pytest.mark.parametrize("status", [IncidentStatus.TRIAGED, IncidentStatus.RESOLVED])
def test_notes_of_found_incidents_are_not_shown(status: IncidentStatus, caplog: pytest.LogCaptureFixture) -> None:
    fake = lookup()
    noted = past(0, status=status).model_copy(update={"notes": [Note(text="note-marker")]})

    with caplog.at_level(logging.DEBUG):
        result = outcome(adapter(fake, stored(noted)))

    # Вывод целиком: `id` прошлого инцидента в нём есть, заметок — нет.
    assert (result, found(fake)) == (OK, {"incidents": [shown(0, status.value)]})
    assert "note-marker" not in caplog.text
