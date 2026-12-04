from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from triage.models import Incident, IncidentIn, TriageResult
from triage.store import IncidentNotFoundError, IncidentStore, InvalidTransitionError

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


def auth_triage(incident: Incident) -> TriageResult:
    return TriageResult(
        incident_id=incident.id,
        tags=["auth"],
        assignee="oncall-auth",
        suggested_fix="Check recent deploys and logs related to: auth",
        confidence=0.7,
    )


def add_new(store: IncidentStore) -> Incident:
    return store.add(LOGIN_FAILS)


def add_triaging(store: IncidentStore) -> Incident:
    incident = add_new(store)
    return store.start_triage(incident.id)


def add_triaged(store: IncidentStore) -> Incident:
    incident = add_triaging(store)
    result = auth_triage(incident)
    return store.save_triage(result)


def add_resolved(store: IncidentStore) -> Incident:
    incident = add_triaged(store)
    return store.resolve(incident.id)


def test_lists_added_incidents_in_insertion_order() -> None:
    store = IncidentStore()

    first = store.add(LOGIN_FAILS)
    second = store.add(IncidentIn(title="DB timeout", description="deadlock"))

    assert store.list() == [first, second]


class TestAdd:
    def test_adds_incident_as_new_without_triage(self) -> None:
        incident = IncidentStore().add(LOGIN_FAILS)

        assert (incident.status, incident.triage) == ("new", None)

    def test_stamps_creation_time_in_utc(self) -> None:
        before = datetime.now(UTC)

        incident = IncidentStore().add(LOGIN_FAILS)

        after = datetime.now(UTC)
        assert before <= incident.created_at <= after
        assert incident.created_at.utcoffset() == timedelta(0)


class TestGet:
    def test_returns_added_incident_by_id(self) -> None:
        store = IncidentStore()

        incident = store.add(LOGIN_FAILS)

        assert store.get(incident.id) == incident

    def test_returns_none_for_unknown_id(self) -> None:
        assert IncidentStore().get("nope") is None


class TestStartTriage:
    def test_moves_new_incident_to_triaging(self) -> None:
        store = IncidentStore()
        incident = store.add(LOGIN_FAILS)

        started = store.start_triage(incident.id)

        assert (started.status, store.get(incident.id)) == ("triaging", started)

    @pytest.mark.parametrize(
        ("prepare", "status"),
        [(add_triaging, "triaging"), (add_triaged, "triaged"), (add_resolved, "resolved")],
        ids=["triaging", "triaged", "resolved"],
    )
    def test_rejects_incident_past_new(
        self, prepare: Callable[[IncidentStore], Incident], status: str
    ) -> None:
        store = IncidentStore()
        incident = prepare(store)

        with pytest.raises(InvalidTransitionError, match=f"{status} → triaging"):
            store.start_triage(incident.id)

        assert store.get(incident.id) == incident


class TestSaveTriage:
    def test_moves_triaging_incident_to_triaged_with_result(self) -> None:
        store = IncidentStore()
        incident = add_triaging(store)
        result = auth_triage(incident)

        saved = store.save_triage(result)

        assert (saved.status, saved.triage, store.get(incident.id)) == ("triaged", result, saved)

    @pytest.mark.parametrize(
        ("prepare", "status"),
        [(add_new, "new"), (add_triaged, "triaged"), (add_resolved, "resolved")],
        ids=["new", "triaged", "resolved"],
    )
    def test_rejects_incident_not_triaging(
        self, prepare: Callable[[IncidentStore], Incident], status: str
    ) -> None:
        store = IncidentStore()
        incident = prepare(store)
        result = auth_triage(incident)

        with pytest.raises(InvalidTransitionError, match=f"{status} → triaged"):
            store.save_triage(result)

        assert store.get(incident.id) == incident


class TestResolve:
    @pytest.mark.parametrize(
        "prepare", [add_new, add_triaging, add_triaged], ids=["new", "triaging", "triaged"]
    )
    def test_resolves_incident_keeping_its_triage(
        self, prepare: Callable[[IncidentStore], Incident]
    ) -> None:
        store = IncidentStore()
        incident = prepare(store)

        resolved = store.resolve(incident.id)

        assert (resolved.id, resolved.status, resolved.triage) == (
            incident.id,
            "resolved",
            incident.triage,
        )
        assert store.get(incident.id) == resolved

    def test_rejects_incident_already_resolved(self) -> None:
        store = IncidentStore()
        incident = add_resolved(store)

        with pytest.raises(InvalidTransitionError, match="resolved → resolved"):
            store.resolve(incident.id)

        assert store.get(incident.id) == incident


def triage_unknown(store: IncidentStore) -> Incident:
    unknown = Incident(id="nope", **LOGIN_FAILS.model_dump())
    return store.save_triage(auth_triage(unknown))


@pytest.mark.parametrize(
    "transition",
    [lambda store: store.start_triage("nope"), triage_unknown, lambda store: store.resolve("nope")],
    ids=["start_triage", "save_triage", "resolve"],
)
def test_transition_rejects_unknown_id(transition: Callable[[IncidentStore], Incident]) -> None:
    store = IncidentStore()
    add_new(store)

    with pytest.raises(IncidentNotFoundError, match="nope"):
        transition(store)
