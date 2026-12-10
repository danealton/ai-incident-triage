from datetime import UTC, datetime, timedelta

import pytest
from fakes import FailingTriager, FakeTriager

from triage.application.service import IncidentService
from triage.domain.errors import IncidentNotFoundError, InvalidTransitionError
from triage.domain.models import IncidentIn
from triage.infrastructure.memory import InMemoryIncidentRepository

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


def make_service() -> IncidentService:
    return IncidentService(InMemoryIncidentRepository(), FakeTriager())


class TestCreate:
    def test_returns_triaged_incident_with_triager_result(self) -> None:
        triager = FakeTriager()
        service = IncidentService(InMemoryIncidentRepository(), triager)

        incident = service.create(LOGIN_FAILS)

        assert (incident.status, incident.triage) == ("triaged", triager.triage(incident))
        assert incident.model_dump(include={"title", "description", "source", "severity"}) == (
            LOGIN_FAILS.model_dump()
        )

    def test_hands_triaging_incident_to_triager(self) -> None:
        triager = FakeTriager()
        service = IncidentService(InMemoryIncidentRepository(), triager)

        incident = service.create(LOGIN_FAILS)

        assert [(seen.id, seen.status) for seen in triager.seen] == [(incident.id, "triaging")]

    def test_saves_created_incident(self) -> None:
        service = make_service()

        incident = service.create(LOGIN_FAILS)

        assert service.get(incident.id) == incident

    def test_assigns_unique_ids(self) -> None:
        service = make_service()

        first = service.create(LOGIN_FAILS)
        second = service.create(LOGIN_FAILS)

        assert first.id != second.id

    def test_stamps_creation_time_in_utc(self) -> None:
        before = datetime.now(UTC)

        incident = make_service().create(LOGIN_FAILS)

        after = datetime.now(UTC)
        assert before <= incident.created_at <= after
        assert incident.created_at.utcoffset() == timedelta(0)

    def test_keeps_incident_triaging_when_triager_fails(self) -> None:
        # Известный пробел (docs/backlog.md): закрывает спека недели 3.
        service = IncidentService(InMemoryIncidentRepository(), FailingTriager())

        with pytest.raises(TimeoutError):
            service.create(LOGIN_FAILS)

        assert [incident.status for incident in service.list()] == ["triaging"]


def test_lists_incidents_in_creation_order() -> None:
    service = make_service()

    first = service.create(LOGIN_FAILS)
    second = service.create(IncidentIn(title="DB timeout", description="deadlock"))

    assert service.list() == [first, second]


def test_get_returns_none_for_unknown_id() -> None:
    assert make_service().get("nope") is None


class TestResolve:
    def test_resolves_and_saves_incident_keeping_its_triage(self) -> None:
        service = make_service()
        incident = service.create(LOGIN_FAILS)

        resolved = service.resolve(incident.id)

        assert resolved == incident.model_copy(update={"status": "resolved"})
        assert service.get(incident.id) == resolved

    def test_rejects_unknown_id(self) -> None:
        service = make_service()
        service.create(LOGIN_FAILS)

        with pytest.raises(IncidentNotFoundError, match="nope"):
            service.resolve("nope")

    def test_rejects_resolved_incident_and_keeps_it(self) -> None:
        service = make_service()
        resolved = service.resolve(service.create(LOGIN_FAILS).id)

        with pytest.raises(InvalidTransitionError, match="resolved → resolved"):
            service.resolve(resolved.id)

        assert service.get(resolved.id) == resolved
