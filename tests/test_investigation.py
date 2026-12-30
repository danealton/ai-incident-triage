"""Запуск расследования (спека 07, раздел 4): проверки до модели, негодный вызов, запись о запуске."""

import traceback
from typing import Any

import pytest
from fakes import ACME, GLOBEX, FakeAgentModel, ModelDown
from investigation_fakes import (
    DB,
    INSTRUCTIONS,
    Desk,
    FailingModel,
    calls,
    plans,
    says,
)
from leaks import leaked_parts

from triage.domain.agent import (
    Approval,
    Investigation,
    StopReason,
    SystemMessage,
    ToolRecord,
    UserMessage,
)
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    ModelError,
    ToolUnavailableError,
)
from triage.domain.knowledge import ALL_SERVICES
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
