from datetime import UTC, datetime, timedelta

import pytest

from triage.models import IncidentIn
from triage.store import IncidentStore, InvalidTransitionError

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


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

    def test_rejects_incident_already_triaging(self) -> None:
        store = IncidentStore()
        added = store.add(LOGIN_FAILS)
        incident = store.start_triage(added.id)

        with pytest.raises(InvalidTransitionError, match="triaging → triaging"):
            store.start_triage(incident.id)

        assert store.get(incident.id) == incident
