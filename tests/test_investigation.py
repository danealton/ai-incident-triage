"""Запуск расследования (спека 07, раздел 4): проверки до модели, итог без вызова, отказы."""


import pytest
from fakes import ACME, GLOBEX, FakeAgentModel, ModelDown
from investigation_fakes import (
    DB,
    INSTRUCTIONS,
    Desk,
    FailingModel,
    calls,
    says,
)

from triage.domain.agent import (
    Investigation,
    StopReason,
    SystemMessage,
    ToolRecord,
    UserMessage,
)
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    ToolUnavailableError,
)
from triage.domain.knowledge import ALL_SERVICES
from triage.domain.models import IncidentStatus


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
