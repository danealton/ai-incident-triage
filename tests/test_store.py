from datetime import UTC, datetime, timedelta

from triage.models import IncidentIn
from triage.store import IncidentStore


def test_returns_added_incident_by_id() -> None:
    store = IncidentStore()

    incident = store.add(IncidentIn(title="Login fails", description="401"))

    assert store.get(incident.id) == incident


def test_lists_added_incidents_in_insertion_order() -> None:
    store = IncidentStore()

    first = store.add(IncidentIn(title="Login fails", description="401"))
    second = store.add(IncidentIn(title="DB timeout", description="deadlock"))

    assert store.list() == [first, second]


def test_returns_none_for_unknown_id() -> None:
    assert IncidentStore().get("nope") is None


def test_adds_incident_as_new_without_triage() -> None:
    incident = IncidentStore().add(IncidentIn(title="Login fails", description="401"))

    assert (incident.status, incident.triage) == ("new", None)


def test_stamps_creation_time_in_utc() -> None:
    before = datetime.now(UTC)

    incident = IncidentStore().add(IncidentIn(title="Login fails", description="401"))

    after = datetime.now(UTC)
    assert before <= incident.created_at <= after
    assert incident.created_at.utcoffset() == timedelta(0)
