"""Одобрение (спека 07, раздел 5): исполнен ровно показанный вызов, один раз и только ключом с той же областью."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from threading import Barrier, BrokenBarrierError
from typing import Any

import pytest
from fakes import ACME, GLOBEX, ModelDown
from investigation_fakes import (
    DB,
    DB_WEB,
    Desk,
    FailingModel,
    Meanwhile,
    calls,
    plans,
    says,
)

from triage.domain.agent import LLMReply, StopReason
from triage.domain.errors import (
    ApprovalNotFoundError,
    ApprovalRefusedError,
    IncidentNotFoundError,
    ModelError,
    ToolUnavailableError,
)
from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import IncidentStatus, Tenant


@pytest.fixture
def desk() -> Desk:
    return Desk()


SEARCH = [calls("search_incidents", 5, query=str(number)) for number in range(6)]


def refused(desk: Desk, approval: str, tenant: Tenant = ACME, services: ServiceScope | None = ALL_SERVICES) -> str:
    """Такого вызова нет, и инструменты не тронуты; текст отказа без `id`."""
    before = (len(desk.opened), len(desk.tools.executed))
    with pytest.raises(ApprovalNotFoundError) as raised:
        desk.service.approve(tenant, services, approval)
    assert (len(desk.opened), len(desk.tools.executed)) == before
    return str(raised.value).replace(approval, "<id>")


def test_approval_executes_exactly_shown_call(desk: Desk) -> None:
    other, incident = desk.created("Other"), desk.created("Pool")
    desk.run(other, plans(other, "Other plan"), services=DB)
    approval = desk.run(incident, plans(incident, "  План <1>.  "), services=DB)
    desk.opened.clear()

    noted = desk.service.approve(ACME, DB, approval)

    assert desk.tools.executed == [
        (ACME, DB, "add_incident_note", {"incident_id": incident.id, "note": "  План <1>.  "})
    ]
    assert desk.opened == [(ACME, DB)]
    assert noted == desk.incidents.get(ACME, incident.id)
    assert (noted.id, [note.text for note in noted.notes]) == (incident.id, ["  План <1>.  "])
    assert desk.notes(other) == []


def test_approved_call_leaves_result(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, SEARCH[0], plans(incident))
    before = desk.service.latest(ACME, ALL_SERVICES, incident.id)

    desk.service.approve(ACME, ALL_SERVICES, approval)

    assert desk.service.latest(ACME, ALL_SERVICES, incident.id) == before.model_copy(update={"approval": None})
    assert before.approval is not None


def test_unknown_and_used_approval_is_not_found(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident))
    refused(desk, "missing")

    desk.service.approve(ACME, ALL_SERVICES, approval)

    refused(desk, approval)
    assert desk.notes(incident) == ["Restart the pool."]


def test_replaced_approval_is_not_found(desk: Desk) -> None:
    incident = desk.created()
    first = desk.run(incident, plans(incident, "Old"))
    second = desk.run(incident, plans(incident, "New"))
    refused(desk, first)

    desk.service.approve(ACME, ALL_SERVICES, second)

    third = desk.run(incident, plans(incident, "Dropped"))
    desk.run(incident, says("nothing"))
    refused(desk, third)
    assert desk.notes(incident) == ["New"]


@pytest.mark.parametrize("replies", [SEARCH, [calls("search_incidents", 20_001, query="q")], [SEARCH[0]] * 3], ids=["steps", "budget", "loop"])
def test_run_without_plan_replaces_approval_too(desk: Desk, replies: list[LLMReply]) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident))

    desk.run(incident, *replies)

    refused(desk, approval)


@pytest.mark.parametrize(
    ("ran", "tenant", "services"),
    [
        (DB, GLOBEX, DB),
        (DB, ACME, DB_WEB),
        (DB, ACME, ALL_SERVICES),
        (DB, ACME, frozenset({"web"})),
        (DB, ACME, None),
        (DB_WEB, ACME, DB),
        (ALL_SERVICES, ACME, DB),
    ],
    ids=["tenant", "wider", "all", "other", "no-knowledge", "narrower", "narrower-than-all"],
)
def test_foreign_approval_is_not_found_and_stays(
    desk: Desk, ran: ServiceScope, tenant: Tenant, services: ServiceScope | None
) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident), services=ran)

    refused(desk, approval, tenant, services)

    assert desk.service.latest(ACME, ran, incident.id).approval is not None
    desk.service.approve(ACME, ran, approval)
    assert desk.notes(incident) == ["Restart the pool."]


def test_equal_scope_approves(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident), services=frozenset(["web", "db"]))

    desk.service.approve(ACME, frozenset(["db", "web"]), approval)

    assert desk.notes(incident) == ["Restart the pool."]


def test_refusal_does_not_say_why(desk: Desk) -> None:
    incident = desk.created()
    used = desk.run(incident, plans(incident))
    desk.service.approve(ACME, ALL_SERVICES, used)
    replaced = desk.run(incident, plans(incident))
    live = desk.run(incident, plans(incident))

    texts = {refused(desk, approval) for approval in ("missing", used, replaced)}
    texts |= {refused(desk, live, GLOBEX), refused(desk, live, ACME, DB), refused(desk, live, ACME, None)}

    assert len(texts) == 1


def test_approvals_of_other_scope_and_incident_stay(desk: Desk) -> None:
    first, second = desk.created("A"), desk.created("B")
    narrow = desk.run(first, plans(first, "db"), services=DB)
    wide = desk.run(first, plans(first, "all"))
    other = desk.run(second, plans(second, "other"))

    desk.service.approve(ACME, DB, narrow)

    latest = desk.service.latest(ACME, ALL_SERVICES, first.id)
    assert latest.approval is not None
    assert latest.approval.id == wide
    desk.service.approve(ACME, ALL_SERVICES, other)
    desk.service.approve(ACME, ALL_SERVICES, wide)
    assert (desk.notes(first), desk.notes(second)) == (["db", "all"], ["other"])


def test_failed_run_keeps_approval(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident, "Kept"))
    desk.models = [FailingModel(ModelDown("timeout"))]
    with pytest.raises(ModelDown):
        desk.service.investigate(ACME, ALL_SERVICES, incident.id)
    with pytest.raises(ModelError):
        desk.run(incident, calls("resolve_incident"))

    desk.service.approve(ACME, ALL_SERVICES, approval)

    assert desk.notes(incident) == ["Kept"]


def test_note_is_saved_to_resolved_incident(desk: Desk) -> None:
    incident = desk.created()
    desk.incidents.resolve(ACME, incident.id)

    noted = desk.service.approve(ACME, ALL_SERVICES, desk.run(incident, plans(incident, "Post-mortem")))

    assert (noted.status, [note.text for note in noted.notes]) == (IncidentStatus.RESOLVED, ["Post-mortem"])


def test_approvals_log_nothing(desk: Desk, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    incidents = [desk.created(title) for title in ("A", "B", "C")]
    accepted, declined, broken = [desk.run(incident, plans(incident, "Secret-Note")) for incident in incidents]
    caplog.set_level(1)
    caplog.clear()

    desk.service.approve(ACME, ALL_SERVICES, accepted)
    refused(desk, accepted)
    refused(desk, declined, GLOBEX)
    refused(desk, declined, ACME, DB)
    desk.tools.refusal = "Secret-Note"
    with pytest.raises(ApprovalRefusedError):
        desk.service.approve(ACME, ALL_SERVICES, declined)
    desk.tools.error = RuntimeError("Secret-Note")
    with pytest.raises(RuntimeError):
        desk.service.approve(ACME, ALL_SERVICES, broken)

    assert (caplog.records, capsys.readouterr()) == ([], ("", ""))


def test_refused_call_is_used_up(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident))
    desk.tools.refusal = "incident not found"

    with pytest.raises(ApprovalRefusedError, match=r"^incident not found$"):
        desk.service.approve(ACME, ALL_SERVICES, approval)

    desk.tools.refusal = None
    assert_used_up(desk, incident.id, approval)


@pytest.mark.parametrize("error", [RuntimeError("bug"), ToolUnavailableError("index"), IncidentNotFoundError("id")])
def test_failure_of_tool_uses_up_call(desk: Desk, error: Exception) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident))
    desk.tools.error = error

    with pytest.raises(type(error)) as raised:
        desk.service.approve(ACME, ALL_SERVICES, approval)

    assert raised.value is error
    desk.tools.error = None
    assert_used_up(desk, incident.id, approval)


def assert_used_up(desk: Desk, incident_id: str, approval: str) -> None:
    latest = desk.service.latest(ACME, ALL_SERVICES, incident_id)
    assert (latest.stop_reason, latest.approval) == (StopReason.AWAITING_APPROVAL, None)
    refused(desk, approval)


def together(*work: Callable[[], Any]) -> list[Any]:
    """Результаты или ошибки одновременных вызовов."""
    with ThreadPoolExecutor(len(work)) as pool:
        futures = [pool.submit(one) for one in work]
        return [future.exception(20) or future.result() for future in futures]


def test_call_is_used_up_before_execution(desk: Desk) -> None:
    incident = desk.created()
    approval = desk.run(incident, plans(incident))
    shown: list[object] = []

    def meanwhile() -> None:
        shown.append(desk.service.latest(ACME, ALL_SERVICES, incident.id).approval)
        refused(desk, approval)

    desk.tools.before = meanwhile

    desk.service.approve(ACME, ALL_SERVICES, approval)

    assert (shown, desk.notes(incident)) == ([None], ["Restart the pool."])


class MeetingScope(frozenset[str]):
    """Область, сравнение которой ждёт такое же сравнение в другом потоке: оно стоит между «найти» и «погасить» вызов."""

    meeting: Barrier | None = None

    def __eq__(self, other: object) -> bool:
        if self.meeting:
            # Под `Lock` второго сравнения не будет: барьер ломается по времени, и вызовы идут по очереди.
            with suppress(BrokenBarrierError):
                self.meeting.wait(0.5)
        return super().__eq__(other)

    __hash__ = frozenset.__hash__


def test_simultaneous_approvals_execute_call_once(desk: Desk) -> None:
    incident = desk.created()
    ran, *keys = [MeetingScope({"db"}) for _ in range(3)]
    approval = desk.run(incident, plans(incident), services=ran)
    meeting = Barrier(2)
    # Всем трём: `==` зовёт метод левого операнда, а какой он — дело реализации.
    for scope in (ran, *keys):
        scope.meeting = meeting

    with ThreadPoolExecutor(2) as pool:
        attempts = [pool.submit(desk.service.approve, ACME, key, approval) for key in keys]
        outcomes = [type(attempt.exception(10)) for attempt in attempts]

    assert sorted(outcome.__name__ for outcome in outcomes) == ["ApprovalNotFoundError", "NoneType"]
    assert desk.notes(incident) == ["Restart the pool."]


def test_calls_of_different_incidents_are_executed_together(desk: Desk) -> None:
    incidents = [desk.created("A"), desk.created("B")]
    first, second = [desk.run(incident, plans(incident, incident.title)) for incident in incidents]
    desk.tools.meeting = Barrier(2)

    noted = together(
        lambda: desk.service.approve(ACME, ALL_SERVICES, first), lambda: desk.service.approve(ACME, ALL_SERVICES, second)
    )

    assert [[note.text for note in incident.notes] for incident in noted] == [["A"], ["B"]]


def test_run_finished_during_execution_stays_latest(desk: Desk) -> None:
    incident = desk.created()
    old = desk.run(incident, plans(incident, "Old"))
    newer: list[str] = []

    def investigate_again() -> None:
        desk.tools.before = lambda: None
        newer.append(desk.run(incident, plans(incident, "New")))

    desk.tools.before = investigate_again

    desk.service.approve(ACME, ALL_SERVICES, old)

    latest = desk.service.latest(ACME, ALL_SERVICES, incident.id)
    assert latest.approval is not None
    assert [latest.approval.id] == newer
    desk.service.approve(ACME, ALL_SERVICES, newer[0])
    assert desk.notes(incident) == ["Old", "New"]


def test_approval_does_not_wait_for_model_of_new_run(desk: Desk) -> None:
    incident = desk.created()
    old = desk.run(incident, plans(incident, "Old"))
    desk.models = [Meanwhile(says("new"), lambda: approve(desk, old))]

    desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert desk.notes(incident) == ["Old"]


def approve(desk: Desk, approval: str) -> None:
    desk.service.approve(ACME, ALL_SERVICES, approval)


def test_run_that_finished_last_wins(desk: Desk) -> None:
    incident = desk.created()
    inner: list[str] = []
    desk.models = [Meanwhile(plans(incident, "Slow"), lambda: inner.append(desk.run(incident, plans(incident, "Fast"))))]

    found = desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert desk.service.latest(ACME, ALL_SERVICES, incident.id) == found
    assert found.approval is not None
    assert found.approval.arguments["note"] == "Slow"
    refused(desk, inner[0])
