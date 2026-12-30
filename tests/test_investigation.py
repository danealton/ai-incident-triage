"""Запуск расследования и последний результат (спека 07, раздел 4): проверки до модели, негодный вызов, замена результата."""

import logging
import traceback
from typing import Any

import pytest
from fakes import ACME, GLOBEX, FakeAgentModel, ModelDown
from investigation_fakes import (
    DB,
    DB_WEB,
    INSTRUCTIONS,
    Desk,
    FailingModel,
    Meanwhile,
    calls,
    plans,
    says,
)
from leaks import leaked_parts

from triage.domain.agent import (
    Approval,
    Investigation,
    LLMReply,
    StopReason,
    SystemMessage,
    ToolRecord,
    UserMessage,
)
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    InvestigationNotFoundError,
    ModelError,
    ToolUnavailableError,
)
from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import IncidentStatus

MARKER = "Secret-Argument"


@pytest.fixture
def desk() -> Desk:
    return Desk()


def test_answer_without_calls_is_result(desk: Desk) -> None:
    incident = desk.created()
    desk.models = [FakeAgentModel(calls("search_incidents", 11, query="pool"), says("Not enough evidence.", 31))]

    found = desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert found == Investigation(
        stop_reason=StopReason.COMPLETED,
        answer="Not enough evidence.",
        step_count=2,
        total_tokens=42,
        tool_calls=[ToolRecord(name="search_incidents", arguments={"query": "pool"}, ok=True)],
        approval=None,
    )


def test_model_gets_instructions_and_incident_apart(desk: Desk) -> None:
    desk.created("Other")
    incident = desk.created("Queue stuck")
    model = FakeAgentModel(says("done"))
    desk.models = [model]

    desk.service.investigate(ACME, DB, incident.id)

    [(messages, _)] = model.requests
    assert messages == [SystemMessage(content=INSTRUCTIONS), UserMessage(content="Task: Queue stuck")]
    assert (desk.models_for, desk.opened) == ([incident.id], [(ACME, DB)])


def test_each_run_gets_own_model_and_tools(desk: Desk) -> None:
    first, second = desk.created("A"), desk.created("B", GLOBEX)

    desk.run(first, says("one"), services=DB)
    desk.run(second, says("two"))

    assert desk.models_for == [first.id, second.id]
    assert desk.opened == [(ACME, DB), (GLOBEX, ALL_SERVICES)]


def test_every_run_of_incident_opens_tools_again(desk: Desk) -> None:
    incident = desk.created()

    desk.run(incident, says("one"))
    desk.run(incident, says("two"))

    assert desk.opened == [(ACME, ALL_SERVICES)] * 2


def test_failed_call_is_shown_as_failed(desk: Desk) -> None:
    incident = desk.created()
    desk.tools.refusal = "service is not allowed"
    desk.models = [FakeAgentModel(calls("search_incidents", query="q"), says("nothing"))]

    found = desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert found.tool_calls == [ToolRecord(name="search_incidents", arguments={"query": "q"}, ok=False)]


@pytest.mark.parametrize("own", [True, False], ids=["tenant-has-incidents", "tenant-is-empty"])
def test_missing_and_foreign_incident_is_not_investigated(desk: Desk, caplog: pytest.LogCaptureFixture, own: bool) -> None:
    foreign = desk.created(tenant=GLOBEX)
    if own:
        desk.created()

    caplog.set_level(1)
    caplog.clear()

    for incident_id in ("missing", foreign.id):
        with pytest.raises(IncidentNotFoundError):
            desk.service.investigate(ACME, ALL_SERVICES, incident_id)

    assert (desk.models_for, desk.opened, caplog.records) == ([], [], [])


@pytest.mark.parametrize("status", [IncidentStatus.TRIAGING, IncidentStatus.RESOLVED])
def test_incident_without_triage_is_not_investigated(
    desk: Desk, caplog: pytest.LogCaptureFixture, status: IncidentStatus
) -> None:
    incident = desk.untriaged(status)
    caplog.set_level(1)
    caplog.clear()

    with pytest.raises(InvalidTransitionError, match=r"^triage is not finished$"):
        desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert (desk.models_for, desk.opened, caplog.records) == ([], [], [])


def test_resolved_incident_is_investigated(desk: Desk) -> None:
    incident = desk.created()
    desk.incidents.resolve(ACME, incident.id)
    answer = "  Post-mortem\n" + "x" * 5000 + "\n"
    desk.models = [FakeAgentModel(says(answer))]

    assert desk.service.investigate(ACME, ALL_SERVICES, incident.id).answer == answer


@pytest.mark.parametrize("error", [ModelDown("timeout"), ToolUnavailableError("index"), RuntimeError("bug")])
def test_failure_of_run_comes_out_as_is(desk: Desk, error: Exception) -> None:
    incident = desk.created()
    desk.models = [FailingModel(error)]

    with pytest.raises(type(error)) as raised:
        desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert raised.value is error


def test_proposed_note_waits_for_approval(desk: Desk) -> None:
    incident = desk.created()
    desk.models = [
        FakeAgentModel(calls("search_incidents", 11, query="pool"), plans(incident, "  План: перезапустить пул <1>.  ", 31))
    ]

    found = desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert found.approval is not None
    assert found == Investigation(
        stop_reason=StopReason.AWAITING_APPROVAL,
        answer=None,
        step_count=2,
        total_tokens=42,
        tool_calls=[ToolRecord(name="search_incidents", arguments={"query": "pool"}, ok=True)],
        approval=Approval(
            id=found.approval.id,
            tool="add_incident_note",
            arguments={"incident_id": incident.id, "note": "  План: перезапустить пул <1>.  "},
        ),
    )
    assert [name for _, _, name, _ in desk.tools.executed] == ["search_incidents"]


def test_approval_id_is_random_and_does_not_reveal_incident_or_call() -> None:
    ids = []
    for desk in (Desk(), Desk()):
        incident = desk.copied(desk.created(), "same-incident-id")
        ids += [desk.run(incident, plans(incident)) for _ in range(2)]

    assert len(set(ids)) == 4
    assert [part for part in ("same-inc", "call-1") for found in ids if part in found] == []
    assert min(map(len, ids)) >= 32
    # Ни счётчика, ни времени по краям.
    assert (len({found[:8] for found in ids}), len({found[-8:] for found in ids})) == (4, 4)


@pytest.mark.parametrize(
    ("name", "changes"),
    [
        ("add_incident_note", {"incident_id": "OTHER"}),
        ("add_incident_note", {"incident_id": None}),
        ("add_incident_note", {"incident_id": "PADDED"}),
        ("add_incident_note", {"incident_id": "PREFIX"}),
        ("add_incident_note", {"extra": MARKER}),
        ("add_incident_note", {"note": ""}),
        ("add_incident_note", {"note": MARKER + "x" * (2001 - len(MARKER))}),
        ("add_incident_note", {"note": [MARKER]}),
        ("add_incident_note", {"note": None}),
        ("resolve_incident", {}),
        ("delete_incident", {}),
    ],
    ids=["other-id", "null-id", "padded-id", "id-prefix", "extra", "empty", "long", "list", "null-note", "resolve", "delete"],
)
def test_call_that_cannot_be_executed_is_model_error(desk: Desk, name: str, changes: dict[str, Any]) -> None:
    incident, other = desk.created(), desk.created()
    arguments = {"incident_id": incident.id, "note": MARKER} | changes
    known = {"OTHER": other.id, "PADDED": f"{incident.id} ", "PREFIX": incident.id[:8]}
    arguments["incident_id"] = known.get(arguments["incident_id"], arguments["incident_id"])

    with pytest.raises(ModelError, match=r"^proposed call cannot be executed$") as raised:
        desk.run(incident, calls(name, 7, **arguments))

    assert MARKER not in "".join(traceback.format_exception(raised.value)) + str(vars(raised.value))
    assert raised.value.__context__ is None


@pytest.mark.parametrize("missing", ["incident_id", "note"])
def test_call_without_required_argument_is_model_error(desk: Desk, missing: str) -> None:
    incident = desk.created()
    arguments = {"incident_id": incident.id, "note": "Plan"}
    del arguments[missing]

    with pytest.raises(ModelError, match=r"^proposed call cannot be executed$"):
        desk.run(incident, calls("add_incident_note", 7, **arguments))


@pytest.mark.parametrize("note", ["x", " ", "ы" * 2000])
def test_note_within_limits_is_proposed(desk: Desk, note: str) -> None:
    incident = desk.created()

    assert desk.run(incident, plans(incident, note))


def test_result_is_read_after_run(desk: Desk) -> None:
    incident = desk.created()
    with pytest.raises(InvestigationNotFoundError):
        desk.service.latest(ACME, ALL_SERVICES, incident.id)
    desk.models = [FakeAgentModel(plans(incident))]

    found = desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert [desk.service.latest(ACME, ALL_SERVICES, incident.id) for _ in range(2)] == [found, found]


SEARCH = [calls("search_incidents", 5, query=str(number)) for number in range(6)]


@pytest.mark.parametrize(
    ("replies", "reason", "steps", "tokens", "searches"),
    [
        ([says("new")], "completed", 1, 7, 0),
        (SEARCH, "max_steps_reached", 6, 30, 6),
        ([SEARCH[0], calls("search_incidents", 19_996, query="q")], "budget_exceeded", 2, 20_001, 1),
        ([SEARCH[0], calls("search_incidents", 19_995, query="q"), says("end", 0)], "completed", 3, 20_000, 2),
        ([SEARCH[0]] * 3, "loop_detected", 3, 15, 2),
    ],
    ids=["completed", "steps", "over-budget", "at-budget", "loop"],
)
def test_new_run_replaces_result_and_is_logged_once(
    desk: Desk, caplog: pytest.LogCaptureFixture, replies: list[LLMReply], reason: str, steps: int, tokens: int, searches: int
) -> None:
    incident = desk.created()
    desk.run(incident, plans(incident))
    caplog.set_level(1)
    caplog.clear()

    desk.run(incident, *replies)

    latest = desk.service.latest(ACME, ALL_SERVICES, incident.id)
    assert (latest.stop_reason, latest.step_count, latest.total_tokens) == (reason, steps, tokens)
    asked = [call.arguments for reply in replies[:searches] for call in reply.tool_calls]
    assert ([call.arguments for call in latest.tool_calls], latest.approval) == (asked, None)
    text = f"investigation incident_id={incident.id} stop_reason={reason} steps={steps} tokens={tokens}"
    assert caplog.record_tuples == [("triage.application.investigation", logging.INFO, text)]


def test_plan_and_answer_are_logged_without_their_text(
    desk: Desk, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = desk.created()
    caplog.set_level(1)
    caplog.clear()

    desk.run(incident, calls("search_incidents", 11, query=MARKER), plans(incident, MARKER, 31))

    [record] = caplog.records
    assert record.getMessage() == f"investigation incident_id={incident.id} stop_reason=awaiting_approval steps=2 tokens=42"
    desk.run(incident, says(MARKER))
    assert leaked_parts((MARKER,), "", caplog, capsys) == []


def test_failed_run_keeps_result_and_logs_nothing(
    desk: Desk, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    incident = desk.created()
    desk.run(incident, plans(incident))
    before = desk.service.latest(ACME, ALL_SERVICES, incident.id)
    caplog.set_level(1)
    caplog.clear()

    desk.models = [FailingModel(ModelDown(MARKER))]
    with pytest.raises(ModelDown):
        desk.service.investigate(ACME, ALL_SERVICES, incident.id)
    with pytest.raises(ModelError):
        desk.run(incident, calls("add_incident_note", incident_id=incident.id, note=MARKER, extra=MARKER))

    assert desk.service.latest(ACME, ALL_SERVICES, incident.id) == before
    # Запись об отказе — дело HTTP-слоя.
    assert (caplog.records, capsys.readouterr()) == ([], ("", ""))


def test_failed_run_keeps_result_that_appeared_meanwhile(desk: Desk) -> None:
    incident = desk.created()
    desk.run(incident, says("old"))

    def meanwhile() -> None:
        desk.run(incident, says("newer"))
        raise ModelDown("timeout")

    desk.models = [Meanwhile(says("never"), meanwhile)]
    with pytest.raises(ModelDown):
        desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert desk.service.latest(ACME, ALL_SERVICES, incident.id).answer == "newer"


def test_other_requests_do_not_wait_for_model(desk: Desk) -> None:
    incident, other = desk.created("A"), desk.created("B")
    desk.run(incident, says("previous"))
    seen: list[str | None] = []

    def meanwhile() -> None:
        seen.append(desk.service.latest(ACME, ALL_SERVICES, incident.id).answer)
        desk.run(other, says("other"))

    desk.models = [Meanwhile(says("slow"), meanwhile)]
    desk.service.investigate(ACME, ALL_SERVICES, incident.id)

    assert seen == ["previous"]
    assert desk.service.latest(ACME, ALL_SERVICES, other.id).answer == "other"


def test_results_of_incidents_and_scopes_do_not_mix(desk: Desk) -> None:
    first, second = desk.created("A"), desk.created("B")
    desk.run(first, says("first, all"))
    desk.run(first, says("first, db"), services=DB)
    desk.run(second, says("second, db"), services=DB)

    def answer(services: Any, incident_id: str) -> str | None:
        return desk.service.latest(ACME, services, incident_id).answer

    assert answer(ALL_SERVICES, first.id) == "first, all"
    assert answer(DB, first.id) == "first, db"
    assert answer(DB, second.id) == "second, db"
    for tenant, services, incident_id in [
        (ACME, ALL_SERVICES, second.id),
        (ACME, DB_WEB, first.id),
        (ACME, None, first.id),
        (GLOBEX, ALL_SERVICES, first.id),
    ]:
        with pytest.raises(InvestigationNotFoundError):
            desk.service.latest(tenant, services, incident_id)


@pytest.mark.parametrize(("ran", "asks"), [(ALL_SERVICES, DB), (DB_WEB, DB), (DB, DB_WEB)], ids=["all", "wider", "narrower"])
def test_result_of_overlapping_scope_is_closed(desk: Desk, ran: ServiceScope, asks: ServiceScope) -> None:
    incident = desk.created()
    desk.run(incident, says("closed"), services=ran)

    with pytest.raises(InvestigationNotFoundError):
        desk.service.latest(ACME, asks, incident.id)


def test_equal_scope_opens_result(desk: Desk) -> None:
    incident = desk.created()
    desk.run(incident, says("open"), services=frozenset(["web", "db"]))

    assert desk.service.latest(ACME, frozenset(["db", "web"]), incident.id).answer == "open"


def test_missing_result_does_not_say_why(desk: Desk) -> None:
    incident = desk.created()
    desk.run(incident, says("closed"), services=DB)
    texts = set()

    for tenant, services, asked in [
        (GLOBEX, DB, incident.id),
        (ACME, ALL_SERVICES, incident.id),
        (ACME, None, incident.id),
        (ACME, DB, "missing"),
    ]:
        with pytest.raises(InvestigationNotFoundError) as raised:
            desk.service.latest(tenant, services, asked)
        texts.add(str(raised.value).replace(asked, "<id>"))

    assert len(texts) == 1
