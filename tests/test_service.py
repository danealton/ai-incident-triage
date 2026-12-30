import logging
from datetime import UTC, datetime, timedelta

import pytest
from fakes import (
    ACME,
    DEFAULT,
    GLOBEX,
    FailingTriager,
    FakeTriager,
    ModelDown,
    result_of,
)

from triage.application.service import IncidentService
from triage.domain import lifecycle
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
from triage.domain.models import (
    Incident,
    IncidentIn,
    IncidentStatus,
    Note,
    Severity,
    Tenant,
)
from triage.domain.ports import IncidentRepository, Triager
from triage.domain.similarity import IncidentQuery
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


def make_service(
    triager: Triager | None = None,
    fallback: Triager | None = None,
    repository: IncidentRepository | None = None,
) -> IncidentService:
    return IncidentService(
        repository or InMemoryIncidentRepository(), triager or FakeTriager(), fallback or FakeTriager()
    )


class TestCreate:
    def test_returns_triaged_incident_with_triager_result(self) -> None:
        triager = FakeTriager()
        service = make_service(triager)

        incident = service.create(DEFAULT, LOGIN_FAILS)

        assert (incident.status, incident.triage) == ("triaged", result_of(triager, incident))
        assert incident.model_dump(include={"title", "description", "source", "severity"}) == (
            LOGIN_FAILS.model_dump()
        )

    def test_hands_triaging_incident_to_triager(self) -> None:
        triager = FakeTriager()
        service = make_service(triager)

        incident = service.create(DEFAULT, LOGIN_FAILS)

        assert [(seen.id, seen.status) for seen in triager.seen] == [(incident.id, "triaging")]

    def test_saves_created_incident(self) -> None:
        service = make_service()

        incident = service.create(DEFAULT, LOGIN_FAILS)

        assert service.get(DEFAULT, incident.id) == incident

    def test_assigns_unique_ids(self) -> None:
        service = make_service()

        first = service.create(DEFAULT, LOGIN_FAILS)
        second = service.create(DEFAULT, LOGIN_FAILS)

        assert first.id != second.id

    def test_incident_belongs_to_tenant_of_its_call(self) -> None:
        service = make_service()

        incidents = [service.create(tenant, LOGIN_FAILS) for tenant in (ACME, GLOBEX)]

        assert [incident.tenant for incident in incidents] == ["acme", "globex"]

    def test_stamps_creation_time_in_utc(self) -> None:
        before = datetime.now(UTC)

        incident = make_service().create(DEFAULT, LOGIN_FAILS)

        after = datetime.now(UTC)
        assert before <= incident.created_at <= after
        assert incident.created_at.utcoffset() == timedelta(0)


class TestFallback:
    def test_triages_with_fallback_when_triager_gives_no_result(self) -> None:
        fallback, repository = FakeTriager(), InMemoryIncidentRepository()
        service = make_service(FailingTriager(ModelDown("model down")), fallback, repository)

        incident = service.create(ACME, LOGIN_FAILS)

        assert [(seen.id, seen.tenant, seen.status) for seen in fallback.seen] == [(incident.id, "acme", "triaging")]
        assert (incident.status, incident.triage) == ("triaged", result_of(fallback, incident))
        assert repository.list(ACME) == [incident]

    def test_skips_fallback_when_triager_succeeds(self) -> None:
        fallback = FakeTriager()

        make_service(FakeTriager(), fallback).create(DEFAULT, LOGIN_FAILS)

        assert fallback.seen == []

    def test_lets_bug_in_triager_through_and_keeps_incident_triaging(self) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(RuntimeError("bug")), fallback)

        with pytest.raises(RuntimeError, match="bug"):
            service.create(DEFAULT, LOGIN_FAILS)

        assert [incident.status for incident in service.list(DEFAULT)] == ["triaging"]
        assert fallback.seen == []

    def test_lets_result_of_another_incident_through_without_fallback(self) -> None:
        fallback = FakeTriager()
        service = make_service(FakeTriager(incident_id="foreign"), fallback)

        with pytest.raises(TriageMismatchError):
            service.create(DEFAULT, LOGIN_FAILS)

        assert [incident.status for incident in service.list(DEFAULT)] == ["triaging"]
        assert fallback.seen == []

    def test_warns_with_error_class_but_not_its_text(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = make_service(FailingTriager(ModelDown("secret detail")))

        with caplog.at_level(logging.WARNING):
            service.create(DEFAULT, LOGIN_FAILS)

        # Точное сообщение — контракт LLM02: ни текста ошибки, ни текста инцидента.
        assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
            ("WARNING", "triager failed, using fallback: ModelDown")
        ]


# События хода триажа: сервис отдаёт их как есть, не разбирая.
PROGRESS: list[TriageEvent] = [ToolStarted(name="lookup"), Delta(text="Login")]


def statuses(service: IncidentService) -> list[str]:
    return [incident.status for incident in service.list(DEFAULT)]


def take(service: IncidentService, count: int, tenant: Tenant = DEFAULT) -> list[ServiceEvent]:
    """Читает `count` событий и закрывает поток, как при уходе клиента."""
    stream = service.create_stream(tenant, LOGIN_FAILS)
    seen = [event for _, event in zip(range(count), stream, strict=False)]
    stream.close()
    return seen


class TestCreateStream:
    def test_gives_events_of_triager_then_saved_incident(self) -> None:
        triager = FakeTriager(events=PROGRESS)
        service = make_service(triager)

        events = list(service.create_stream(DEFAULT, LOGIN_FAILS))

        [incident] = service.list(DEFAULT)
        assert events == [*PROGRESS, Created(incident=incident)]
        assert (incident.status, incident.triage) == ("triaged", result_of(triager, incident))

    def test_triager_and_created_get_incident_of_caller(self) -> None:
        triager = FakeTriager()

        [created] = make_service(triager).create_stream(ACME, LOGIN_FAILS)

        assert isinstance(created, Created)
        assert ([seen.tenant for seen in triager.seen], created.incident.tenant) == (["acme"], "acme")

    def test_every_saved_state_belongs_to_caller(self) -> None:
        repository = InMemoryIncidentRepository()
        stream = make_service(FakeTriager(events=PROGRESS), repository=repository).create_stream(ACME, LOGIN_FAILS)

        next(stream)
        during = [(incident.tenant, incident.status) for incident in repository.list(ACME)]
        [*_, created] = stream

        assert isinstance(created, Created)
        assert (during, repository.list(ACME)) == ([("acme", "triaging")], [created.incident])

    @pytest.mark.parametrize(
        ("triager", "fallback_calls"),
        [(FakeTriager(events=PROGRESS), []), (FailingTriager(ModelDown("down"), PROGRESS), ["acme", "globex"])],
        ids=["answer", "failure"],
    )
    def test_open_streams_keep_their_tenants(self, triager: Triager, fallback_calls: list[str]) -> None:
        fallback, repository = FakeTriager(), InMemoryIncidentRepository()
        service = make_service(triager, fallback, repository)
        streams = [service.create_stream(tenant, LOGIN_FAILS) for tenant in (ACME, GLOBEX)]

        for stream in streams:
            next(stream)
        last = [list(stream)[-1] for stream in streams]

        assert [event.incident.tenant for event in last if isinstance(event, Created)] == ["acme", "globex"]
        stored = [[incident.tenant for incident in repository.list(tenant)] for tenant in (ACME, GLOBEX)]
        assert stored == [["acme"], ["globex"]]
        assert [seen.tenant for seen in fallback.seen] == fallback_calls

    def test_gives_events_while_incident_is_still_triaging(self) -> None:
        service = make_service(FakeTriager(events=PROGRESS))

        seen = [(type(event).__name__, statuses(service)) for event in service.create_stream(DEFAULT, LOGIN_FAILS)]

        assert seen == [("ToolStarted", ["triaging"]), ("Delta", ["triaging"]), ("Created", ["triaged"])]

    @pytest.mark.parametrize("before", [[], PROGRESS], ids=["at-once", "after-events"])
    def test_names_error_class_and_goes_on_with_fallback(
        self, before: list[TriageEvent], caplog: pytest.LogCaptureFixture
    ) -> None:
        # `events` у запасного — чтобы отличить его поток от одного результата.
        fallback = FakeTriager(events=[Delta(text="Fallback")])
        service = make_service(FailingTriager(ModelDown("secret detail"), before), fallback)

        events = list(service.create_stream(DEFAULT, LOGIN_FAILS))

        [incident] = service.list(DEFAULT)
        assert events == [*before, Fallback(reason="ModelDown"), Delta(text="Fallback"), Created(incident=incident)]
        assert (incident.status, len(fallback.seen)) == ("triaged", 1)
        assert [record.getMessage() for record in caplog.records] == ["triager failed, using fallback: ModelDown"]

    def test_bug_in_triager_ends_stream_without_fallback(self) -> None:
        fallback = FakeTriager()
        service = make_service(FailingTriager(RuntimeError("bug"), PROGRESS), fallback)
        seen: list[ServiceEvent] = []

        with pytest.raises(RuntimeError, match="bug"):
            for event in service.create_stream(DEFAULT, LOGIN_FAILS):
                seen += [event]

        assert (seen, statuses(service), fallback.seen) == (PROGRESS, ["triaging"], [])


class TestCloseStream:
    def test_stops_triager_and_finishes_incident_with_fallback(self, caplog: pytest.LogCaptureFixture) -> None:
        triager, fallback = FakeTriager(events=PROGRESS), HeuristicTriager()
        service = make_service(triager, fallback)

        seen = take(service, 1)

        [incident] = service.list(DEFAULT)
        assert (seen, triager.closed) == (PROGRESS[:1], True)
        assert (incident.status, incident.triage) == ("triaged", result_of(fallback, incident))
        # Триажёр не отказывал: записи об отказе нет.
        assert caplog.records == []

    def test_fallback_gets_and_saves_incident_of_caller(self) -> None:
        fallback, repository = FakeTriager(), InMemoryIncidentRepository()

        take(make_service(FakeTriager(events=PROGRESS), fallback, repository), 1, ACME)

        assert [(seen.tenant, seen.status) for seen in fallback.seen] == [("acme", "triaging")]
        assert [(incident.tenant, incident.status) for incident in repository.list(ACME)] == [("acme", "triaged")]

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

        assert (created, fallback.seen) == (Created(incident=service.list(DEFAULT)[0]), [])


def test_lists_incidents_in_creation_order() -> None:
    service = make_service()

    first = service.create(DEFAULT, LOGIN_FAILS)
    second = service.create(DEFAULT, IncidentIn(title="DB timeout", description="deadlock"))

    assert service.list(DEFAULT) == [first, second]


def test_get_returns_none_for_unknown_id() -> None:
    assert make_service().get(DEFAULT, "nope") is None


class TestResolve:
    def test_resolves_and_saves_incident_keeping_its_triage(self) -> None:
        service = make_service()
        incident = service.create(DEFAULT, LOGIN_FAILS)

        resolved = service.resolve(DEFAULT, incident.id)

        assert resolved == incident.model_copy(update={"status": "resolved"})
        assert service.get(DEFAULT, incident.id) == resolved

    def test_rejects_unknown_id(self) -> None:
        service = make_service()
        service.create(DEFAULT, LOGIN_FAILS)

        with pytest.raises(IncidentNotFoundError, match="nope"):
            service.resolve(DEFAULT, "nope")

    def test_rejects_resolved_incident_and_keeps_it(self) -> None:
        service = make_service()
        resolved = service.resolve(DEFAULT, service.create(DEFAULT, LOGIN_FAILS).id)

        with pytest.raises(InvalidTransitionError, match="resolved → resolved"):
            service.resolve(DEFAULT, resolved.id)

        assert service.get(DEFAULT, resolved.id) == resolved


class Recorded(InMemoryIncidentRepository):
    """Запоминает каждую запись: временную правку чужого инцидента по итогу не видно."""

    def __init__(self) -> None:
        super().__init__()
        self.saved: list[Incident] = []

    def save(self, incident: Incident) -> None:
        self.saved.append(incident)
        super().save(incident)


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
class TestTenants:
    """Чужого инцидента для тенанта нет, есть у него свои (`ACME`) или нет (`GLOBEX`); `closed` — о чужом."""

    @pytest.fixture
    def repository(self) -> Recorded:
        return Recorded()

    @pytest.fixture
    def service(self, repository: Recorded) -> IncidentService:
        return make_service(repository=repository)

    @pytest.fixture
    def own(self, service: IncidentService) -> Incident:
        return service.create(ACME, LOGIN_FAILS)

    @pytest.fixture
    def foreign(self, service: IncidentService, repository: Recorded, own: Incident, closed: bool) -> Incident:
        incident = service.create(DEFAULT, LOGIN_FAILS)
        if closed:
            incident = incident.model_copy(update={"status": IncidentStatus.RESOLVED})
            repository.save(incident)
        # Дальше — только записи самого теста.
        repository.saved.clear()
        return incident

    def test_get_finds_only_incident_of_caller(
        self, service: IncidentService, own: Incident, foreign: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="triage")

        found = [service.get(tenant, item.id) for tenant in (ACME, DEFAULT, GLOBEX) for item in (own, foreign)]

        assert found == [own, None, None, foreign, None, None]
        assert caplog.records == []

    def test_list_has_only_incidents_of_caller(
        self, service: IncidentService, own: Incident, foreign: Incident
    ) -> None:
        second = service.create(ACME, LOGIN_FAILS)

        listed = [service.list(tenant) for tenant in (ACME, DEFAULT, GLOBEX)]

        assert listed == [[own, second], [foreign], []]

    def test_resolve_closes_and_saves_only_incident_of_caller(
        self, service: IncidentService, repository: Recorded, own: Incident, foreign: Incident
    ) -> None:
        resolved = service.resolve(ACME, own.id)

        assert resolved == own.model_copy(update={"status": "resolved"})
        assert repository.saved == [resolved]
        assert repository.list(DEFAULT) == [foreign]

    def test_second_resolve_of_own_incident_is_rejected(
        self, service: IncidentService, repository: Recorded, own: Incident, foreign: Incident
    ) -> None:
        resolved = service.resolve(ACME, own.id)

        with pytest.raises(InvalidTransitionError, match="resolved → resolved"):
            service.resolve(ACME, own.id)

        assert repository.saved == [resolved]

    @pytest.mark.parametrize("caller", [ACME, GLOBEX])
    def test_resolve_does_not_know_foreign_incident(
        self,
        service: IncidentService,
        repository: Recorded,
        foreign: Incident,
        caller: Tenant,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="triage")

        # Не `InvalidTransitionError` у закрытого: он выдал бы, что такой инцидент есть.
        with pytest.raises(IncidentNotFoundError, match=f"^{foreign.id}$"):
            service.resolve(caller, foreign.id)

        assert (repository.saved, caplog.records) == ([], [])


# Длинная, с пробелами по краям и подряд: обрезка и чистка текста видны.
NOTE = Note(text="  Restart the  gateway\n" * 50, created_at=datetime(2020, 1, 1, tzinfo=UTC))
# Не умолчания: пересборка инцидента их потеряла бы.
PAGED = IncidentIn(title="Login fails", description="401", source="pager", severity=Severity.HIGH)


class TestAddNote:
    @pytest.fixture(autouse=True)
    def debug_log(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG)

    @pytest.fixture
    def repository(self) -> Recorded:
        return Recorded()

    @pytest.fixture
    def service(self, repository: Recorded) -> IncidentService:
        return make_service(repository=repository)

    @pytest.fixture
    def incident(self, service: IncidentService, repository: Recorded) -> Incident:
        incident = service.create(ACME, PAGED)
        # Дальше — только записи самого теста.
        repository.saved.clear()
        return incident

    def test_saves_incident_with_note_once_and_logs_nothing(
        self, service: IncidentService, repository: Recorded, incident: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Хранится сам объект: ожидание — от копии, иначе правку на месте не видно.
        before = incident.model_copy(deep=True)

        noted = service.add_note(ACME, incident.id, NOTE)

        assert (incident, noted) == (before, before.model_copy(update={"notes": [NOTE]}))
        assert (repository.saved, service.get(ACME, incident.id)) == ([noted], noted)
        assert caplog.records == []

    def test_next_notes_keep_previous_ones_and_other_incidents(
        self, service: IncidentService, incident: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        other = service.create(ACME, LOGIN_FAILS)
        second = Note(text="Gateway is back", created_at=datetime(2019, 1, 1, tzinfo=UTC))

        for note in (NOTE, second, NOTE):
            service.add_note(ACME, incident.id, note)

        assert service.list(ACME) == [incident.model_copy(update={"notes": [NOTE, second, NOTE]}), other]
        assert caplog.records == []

    def test_note_goes_to_incident_of_its_caller(self, service: IncidentService) -> None:
        incident = service.create(GLOBEX, LOGIN_FAILS)

        noted = service.add_note(GLOBEX, incident.id, NOTE)

        assert (noted.notes, service.list(GLOBEX)) == ([NOTE], [noted])

    def test_adds_note_to_incident_resolved_after_triage(
        self, service: IncidentService, repository: Recorded, incident: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        resolved = service.resolve(ACME, incident.id)

        noted = service.add_note(ACME, incident.id, NOTE)

        assert noted == incident.model_copy(update={"status": "resolved", "notes": [NOTE]})
        assert (repository.saved, caplog.records) == ([resolved, noted], [])

    def test_rejects_unknown_id(
        self, service: IncidentService, repository: Recorded, incident: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        with pytest.raises(IncidentNotFoundError, match="^nope$"):
            service.add_note(ACME, "nope", NOTE)

        assert (repository.saved, caplog.records) == ([], [])

    @pytest.mark.parametrize("caller", [ACME, GLOBEX], ids=["has-own", "no-own"])
    @pytest.mark.parametrize(
        "state",
        [{}, {"status": IncidentStatus.RESOLVED}, {"status": IncidentStatus.TRIAGING, "triage": None}],
        ids=["triaged", "resolved", "triaging"],
    )
    def test_does_not_know_foreign_incident(
        self,
        service: IncidentService,
        repository: Recorded,
        incident: Incident,
        caller: Tenant,
        state: dict[str, object],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        foreign = service.create(DEFAULT, LOGIN_FAILS).model_copy(update=state)
        repository.save(foreign)
        repository.saved.clear()

        # Не `InvalidTransitionError` у незаконченного: он выдал бы, что такой инцидент есть.
        with pytest.raises(IncidentNotFoundError, match=f"^{foreign.id}$"):
            service.add_note(caller, foreign.id, NOTE)

        assert (repository.saved, caplog.records) == ([], [])

    def test_same_id_of_two_tenants_gets_note_only_in_own(
        self, service: IncidentService, repository: Recorded, incident: Incident
    ) -> None:
        foreign = incident.model_copy(update={"tenant": GLOBEX}, deep=True)
        repository.save(foreign)

        noted = service.add_note(ACME, incident.id, NOTE)

        assert (repository.list(ACME), repository.list(GLOBEX)) == ([noted], [foreign])
        assert noted == incident.model_copy(update={"notes": [NOTE]})

    def test_note_is_rejected_until_triage_ends_and_accepted_after(
        self, repository: Recorded, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = make_service(FakeTriager(events=PROGRESS), repository=repository)
        stream = service.create_stream(ACME, LOGIN_FAILS)
        next(stream)
        [started] = repository.saved

        with pytest.raises(InvalidTransitionError, match="^triage is not finished$"):
            service.add_note(ACME, started.id, NOTE)

        assert (repository.saved, caplog.records) == ([started], [])

        [*_, created] = stream
        noted = service.add_note(ACME, started.id, NOTE)

        assert isinstance(created, Created)
        assert created.incident.triage is not None
        assert noted == created.incident.model_copy(update={"notes": [NOTE]})

    def test_rejects_note_to_incident_resolved_during_triage(
        self, repository: Recorded, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = make_service(FakeTriager(events=PROGRESS), repository=repository)
        stream = service.create_stream(ACME, LOGIN_FAILS)
        next(stream)
        [started] = repository.saved
        resolved = service.resolve(ACME, started.id)

        with pytest.raises(InvalidTransitionError, match="^triage is not finished$"):
            service.add_note(ACME, started.id, NOTE)

        assert (repository.saved, caplog.records) == ([started, resolved], [])


POOL = IncidentIn(title="Pool exhausted", description="checkout hangs")


class TestSearch:
    """Похожие инциденты тенанта: правило совпадения — в `test_similarity.py`."""

    def test_finds_incidents_in_any_status(self) -> None:
        repository = InMemoryIncidentRepository()
        service = make_service(repository=repository)
        triaging = lifecycle.start_triage(Incident(id="triaging", tenant=ACME, title="Pool", description="slow"))
        repository.save(triaging)
        closed = service.resolve(ACME, service.create(ACME, POOL).id)
        service.create(ACME, LOGIN_FAILS)
        triaged = service.create(ACME, POOL)

        assert service.search(ACME, IncidentQuery(text="pool")) == [triaged, closed, triaging]

    def test_query_is_used_whole(self) -> None:
        service = make_service()
        login, first, second = (service.create(ACME, data) for data in (LOGIN_FAILS, POOL, POOL))

        assert service.search(ACME, IncidentQuery(text="pool", limit=1)) == [second]
        assert service.search(ACME, IncidentQuery(text="pool", limit=2)) == [second, first]
        assert service.search(ACME, IncidentQuery(text="login")) == [login]

    def test_each_tenant_finds_its_own(self) -> None:
        service = make_service()
        ours, theirs = service.create(ACME, POOL), service.create(GLOBEX, POOL)

        assert [service.search(tenant, IncidentQuery(text="pool")) for tenant in (GLOBEX, ACME, GLOBEX)] == [
            [theirs],
            [ours],
            [theirs],
        ]

    @pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
    def test_tenant_without_incidents_finds_nothing(self, closed: bool) -> None:
        service = make_service()
        theirs = service.create(ACME, POOL)
        if closed:
            service.resolve(ACME, theirs.id)

        assert service.search(GLOBEX, IncidentQuery(text="pool")) == []

    def test_new_incident_is_found_by_the_next_query(self) -> None:
        service = make_service()
        query = IncidentQuery(text="pool")
        first = service.create(ACME, POOL)
        assert service.search(ACME, query) == [first]
        second = service.create(ACME, POOL)
        assert service.search(ACME, query) == [second, first]
        noted = service.add_note(ACME, second.id, Note(text="Restarted"))
        closed = service.resolve(ACME, first.id)
        assert service.search(ACME, query) == [noted, closed]

    @pytest.mark.parametrize("status", [IncidentStatus.NEW, IncidentStatus.RESOLVED])
    def test_incident_without_triage_is_found(self, status: IncidentStatus) -> None:
        repository = InMemoryIncidentRepository()
        ours = Incident(id="ours", tenant=ACME, status=status, **POOL.model_dump())
        repository.save(ours)

        assert make_service(repository=repository).search(ACME, IncidentQuery(text="pool")) == [ours]

    def test_search_writes_nothing(self, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> None:
        repository = Recorded()
        service = make_service(repository=repository)
        ours = service.create(ACME, POOL)
        before = ours.model_copy(deep=True)
        repository.saved.clear()
        caplog.clear()
        caplog.set_level(1)

        assert service.search(ACME, IncidentQuery(text="pool")) == [before]
        assert service.search(ACME, IncidentQuery(text="pool", limit=1)) == [before]
        assert service.search(ACME, IncidentQuery(text="zebra")) == []
        assert service.search(GLOBEX, IncidentQuery(text="pool")) == []

        assert (repository.saved, repository.list(ACME)) == ([], [before])
        assert (caplog.records, *capfd.readouterr()) == ([], "", "")
