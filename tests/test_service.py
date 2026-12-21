import logging
from datetime import UTC, datetime, timedelta

import pytest
from fakes import FailingTriager, FakeTriager, ModelDown, result_of

from triage.application.service import IncidentService
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    TriageMismatchError,
)
from triage.domain.events import (
    Created,
    Delta,
    Fallback,
    ServiceEvent,
    ToolStarted,
    TriageEvent,
)
from triage.domain.models import IncidentIn
from triage.domain.ports import Triager
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


def make_service(
    triager: Triager | None = None, fallback: Triager | None = None
) -> IncidentService:
    return IncidentService(
        InMemoryIncidentRepository(), triager or FakeTriager(), fallback or FakeTriager()
    )


class TestCreate:
    def test_returns_triaged_incident_with_triager_result(self) -> None:
        triager = FakeTriager()
        service = make_service(triager)

        incident = service.create(LOGIN_FAILS)

        assert (incident.status, incident.triage) == ("triaged", result_of(triager, incident))
        assert incident.model_dump(include={"title", "description", "source", "severity"}) == (
            LOGIN_FAILS.model_dump()
        )

    def test_hands_triaging_incident_to_triager(self) -> None:
        triager = FakeTriager()
        service = make_service(triager)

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


class TestFallback:
    def test_triages_with_fallback_when_triager_gives_no_result(self) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(ModelDown("model down")), fallback)

        incident = service.create(LOGIN_FAILS)

        assert [(seen.id, seen.status) for seen in fallback.seen] == [(incident.id, "triaging")]
        assert (incident.status, incident.triage) == ("triaged", result_of(fallback, incident))
        assert service.list() == [incident]

    def test_skips_fallback_when_triager_succeeds(self) -> None:
        fallback = FakeTriager()

        make_service(FakeTriager(), fallback).create(LOGIN_FAILS)

        assert fallback.seen == []

    def test_lets_bug_in_triager_through_and_keeps_incident_triaging(self) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(RuntimeError("bug")), fallback)

        with pytest.raises(RuntimeError, match="bug"):
            service.create(LOGIN_FAILS)

        assert [incident.status for incident in service.list()] == ["triaging"]
        assert fallback.seen == []

    def test_lets_result_of_another_incident_through_without_fallback(self) -> None:
        fallback = FakeTriager()
        service = make_service(FakeTriager(incident_id="foreign"), fallback)

        with pytest.raises(TriageMismatchError):
            service.create(LOGIN_FAILS)

        assert [incident.status for incident in service.list()] == ["triaging"]
        assert fallback.seen == []

    def test_warns_with_error_class_but_not_its_text(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = make_service(FailingTriager(ModelDown("secret detail")))

        with caplog.at_level(logging.WARNING):
            service.create(LOGIN_FAILS)

        # Точное сообщение — контракт LLM02: ни текста ошибки, ни текста инцидента.
        assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
            ("WARNING", "triager failed, using fallback: ModelDown")
        ]


# События хода триажа: сервис отдаёт их как есть, не разбирая.
PROGRESS: list[TriageEvent] = [ToolStarted(name="lookup"), Delta(text="Login")]


def statuses(service: IncidentService) -> list[str]:
    return [incident.status for incident in service.list()]


def take(service: IncidentService, count: int) -> list[ServiceEvent]:
    """Читает `count` событий и закрывает поток, как при уходе клиента."""
    stream = service.create_stream(LOGIN_FAILS)
    seen = [event for _, event in zip(range(count), stream, strict=False)]
    stream.close()
    return seen


class TestCreateStream:
    def test_gives_events_of_triager_then_saved_incident(self) -> None:
        triager = FakeTriager(events=PROGRESS)
        service = make_service(triager)

        events = list(service.create_stream(LOGIN_FAILS))

        [incident] = service.list()
        assert events == [*PROGRESS, Created(incident=incident)]
        assert (incident.status, incident.triage) == ("triaged", result_of(triager, incident))

    def test_gives_events_while_incident_is_still_triaging(self) -> None:
        service = make_service(FakeTriager(events=PROGRESS))

        seen = [(type(event).__name__, statuses(service)) for event in service.create_stream(LOGIN_FAILS)]

        assert seen == [("ToolStarted", ["triaging"]), ("Delta", ["triaging"]), ("Created", ["triaged"])]

    @pytest.mark.parametrize("before", [[], PROGRESS], ids=["at-once", "after-events"])
    def test_names_error_class_and_goes_on_with_fallback(
        self, before: list[TriageEvent], caplog: pytest.LogCaptureFixture
    ) -> None:
        # `events` у запасного — чтобы отличить его поток от одного результата.
        fallback = FakeTriager(events=[Delta(text="Fallback")])
        service = make_service(FailingTriager(ModelDown("secret detail"), before), fallback)

        events = list(service.create_stream(LOGIN_FAILS))

        [incident] = service.list()
        assert events == [*before, Fallback(reason="ModelDown"), Delta(text="Fallback"), Created(incident=incident)]
        assert (incident.status, len(fallback.seen)) == ("triaged", 1)
        assert [record.getMessage() for record in caplog.records] == ["triager failed, using fallback: ModelDown"]

    def test_bug_in_triager_ends_stream_without_fallback(self) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(RuntimeError("bug"), PROGRESS), fallback)
        seen: list[ServiceEvent] = []

        with pytest.raises(RuntimeError, match="bug"):
            for event in service.create_stream(LOGIN_FAILS):
                seen += [event]

        assert (seen, statuses(service), fallback.seen) == (PROGRESS, ["triaging"], [])


class TestCloseStream:
    def test_stops_triager_and_finishes_incident_with_fallback(self, caplog: pytest.LogCaptureFixture) -> None:
        triager, fallback = FakeTriager(events=PROGRESS), HeuristicTriager()
        service = make_service(triager, fallback)

        seen = take(service, 1)

        [incident] = service.list()
        assert (seen, triager.closed) == (PROGRESS[:1], True)
        assert (incident.status, incident.triage) == ("triaged", result_of(fallback, incident))
        # Триажёр не отказывал: записи об отказе нет.
        assert caplog.records == []

    def test_after_failure_runs_fallback_once(self, caplog: pytest.LogCaptureFixture) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(ModelDown("down")), fallback)

        seen = take(service, 1)

        assert (seen, statuses(service)) == ([Fallback(reason="ModelDown")], ["triaged"])
        assert [incident.status for incident in fallback.seen] == ["triaging"]
        assert [record.getMessage() for record in caplog.records] == ["triager failed, using fallback: ModelDown"]

    def test_after_last_event_keeps_result_of_triager(self) -> None:
        triager, fallback = FakeTriager(), FakeTriager()
        service = make_service(triager, fallback)

        [created] = take(service, 1)

        assert (created, fallback.seen) == (Created(incident=service.list()[0]), [])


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
