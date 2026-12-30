import logging
from datetime import UTC, datetime

import pytest
from apps import TEST_TENANT, app, client_of
from fakes import GLOBEX

from triage.application.service import IncidentService
from triage.domain.models import Incident, IncidentIn, Note

client = client_of(app)

LOGIN_FAILS = IncidentIn(title="Login fails", description="401")


def test_reports_ok_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_keeps_incidents_between_requests_without_override() -> None:
    created = client.post(
        "/incidents", json={"title": "DB timeout", "description": "deadlock in postgres"}
    ).json()

    response = client.get(f"/incidents/{created['id']}")

    assert response.json()["title"] == "DB timeout"


def test_lists_incidents_from_injected_service(service: IncidentService) -> None:
    first = service.create(TEST_TENANT, LOGIN_FAILS)
    second = service.create(TEST_TENANT, IncidentIn(title="DB timeout", description="deadlock"))

    listed = client.get("/incidents").json()

    assert listed == [incident.model_dump(mode="json") for incident in (first, second)]


class TestCreateIncident:
    def test_returns_triaged_incident_with_triage(self, service: IncidentService) -> None:
        response = client.post(
            "/incidents", json={"title": "Login fails", "description": "401 on token refresh"}
        )

        assert response.status_code == 201
        body = response.json()
        assert (body["status"], body["triage"]["category"], body["triage"]["assignee"]) == (
            "triaged",
            "auth",
            "oncall-auth",
        )
        assert body["triage"]["incident_id"] == body["id"]

    def test_exposes_exactly_the_triage_contract_fields(self, service: IncidentService) -> None:
        body = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        assert set(body["triage"]) == {
            "incident_id",
            "category",
            "severity",
            "summary",
            "suggested_actions",
            "assignee",
            "confidence",
            "triager",
        }

    def test_persists_triage_for_later_reads(self, service: IncidentService) -> None:
        created = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        response = client.get(f"/incidents/{created['id']}")

        assert response.json() == created

    def test_saves_incident_to_injected_service(self, service: IncidentService) -> None:
        client.post("/incidents", json={"title": "Login fails", "description": "401"})

        assert [incident.title for incident in service.list(TEST_TENANT)] == ["Login fails"]

    def test_incident_belongs_to_tenant_of_key(self, service: IncidentService) -> None:
        body = client.post("/incidents", json={"title": "Login fails", "description": "401"}).json()

        assert body["tenant"] == TEST_TENANT

    @pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
    def test_ignores_tenant_named_in_body(self, service: IncidentService, path: str) -> None:
        client.post(path, json={"title": "Login fails", "description": "401", "tenant": "evil"})

        assert [incident.tenant for incident in service.list(TEST_TENANT)] == [TEST_TENANT]

    def test_defaults_source_and_severity(self, service: IncidentService) -> None:
        body = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        assert (body["source"], body["severity"]) == ("manual", "medium")


class TestGetIncident:
    def test_returns_incident_from_injected_service(self, service: IncidentService) -> None:
        incident = service.create(TEST_TENANT, LOGIN_FAILS)

        response = client.get(f"/incidents/{incident.id}")

        assert response.json() == incident.model_dump(mode="json")

    def test_returns_404_for_unknown_id(self, service: IncidentService) -> None:
        response = client.get("/incidents/nope")

        assert (response.status_code, response.json()) == (
            404,
            {"detail": "incident not found"},
        )


class TestResolveIncident:
    def test_returns_resolved_incident(self, service: IncidentService) -> None:
        incident = service.create(TEST_TENANT, LOGIN_FAILS)

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert response.status_code == 200
        body = response.json()
        assert (body["id"], body["tenant"], body["status"]) == (incident.id, TEST_TENANT, "resolved")

    def test_returns_404_for_unknown_id(self, service: IncidentService) -> None:
        response = client.post("/incidents/nope/resolve")

        assert (response.status_code, response.json()) == (
            404,
            {"detail": "incident not found"},
        )

    def test_returns_409_for_resolved_incident(self, service: IncidentService) -> None:
        incident = service.create(TEST_TENANT, LOGIN_FAILS)
        service.resolve(TEST_TENANT, incident.id)

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert (response.status_code, response.json()) == (
            409,
            {"detail": "resolved → resolved"},
        )


@pytest.mark.parametrize("has_own", [False, True], ids=["no-own", "has-own"])
class TestForeignIncident:
    """Чужой инцидент неотличим от несуществующего: ни ответ, ни лог не выдают, что он есть."""

    def test_is_not_listed(
        self, service: IncidentService, has_own: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        own = [service.create(TEST_TENANT, LOGIN_FAILS).id] if has_own else []
        service.create(GLOBEX, LOGIN_FAILS)
        service.resolve(GLOBEX, service.create(GLOBEX, LOGIN_FAILS).id)

        with caplog.at_level(logging.DEBUG, logger="triage"):
            listed = client.get("/incidents").json()

        assert [incident["id"] for incident in listed] == own
        assert [record for record in caplog.records if record.name.startswith("triage")] == []

    @pytest.mark.parametrize(("method", "path"), [("GET", "/incidents/{}"), ("POST", "/incidents/{}/resolve")])
    @pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
    @pytest.mark.parametrize("noted", [False, True], ids=["no-note", "noted"])
    def test_answers_as_unknown_id(
        self,
        service: IncidentService,
        has_own: bool,
        method: str,
        path: str,
        closed: bool,
        noted: bool,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        if has_own:
            service.create(TEST_TENANT, LOGIN_FAILS)
        foreign = service.create(GLOBEX, LOGIN_FAILS)
        if noted:
            foreign = service.add_note(GLOBEX, foreign.id, Note(text="Restart the gateway"))
        if closed:
            foreign = service.resolve(GLOBEX, foreign.id)

        with caplog.at_level(logging.DEBUG, logger="triage"):
            of_foreign, of_unknown = (client.request(method, path.format(name)) for name in (foreign.id, "nope"))

        assert (of_foreign.status_code, of_foreign.json()) == (404, {"detail": "incident not found"})
        assert (of_foreign.status_code, of_foreign.content, of_foreign.headers) == (
            of_unknown.status_code,
            of_unknown.content,
            of_unknown.headers,
        )
        assert [record for record in caplog.records if record.name.startswith("triage")] == []
        assert service.get(GLOBEX, foreign.id) == foreign


# Не по датам и не по алфавиту, в обе стороны; текст и время такие, что видны обрезка, экранирование и округление.
MARKUP = f" <b>Restart</b> & check\n{'я' * 1900} "
NOTES = [
    Note(text=MARKUP, created_at=datetime(2020, 1, 2, 3, 4, 5, 678901, tzinfo=UTC)),
    Note(text="Gateway is back", created_at=datetime(2020, 1, 1, tzinfo=UTC)),
    Note(text="All clear", created_at=datetime(2020, 1, 3, tzinfo=UTC)),
]
SHOWN_NOTES = [
    {"text": MARKUP, "created_at": "2020-01-02T03:04:05.678901Z"},
    {"text": "Gateway is back", "created_at": "2020-01-01T00:00:00Z"},
    {"text": "All clear", "created_at": "2020-01-03T00:00:00Z"},
]


def logged_notes(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Заметки `NOTES`, попавшие в лог, — по узнаваемому слову каждой."""
    return [word for word in ("Restart", "Gateway", "All clear") if word in caplog.text]


class TestNotes:
    """Заметки пишет только сервис: клиент HTTP их читает, но не задаёт; в лог они не попадают."""

    @pytest.fixture(autouse=True)
    def debug_log(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG)

    @pytest.fixture
    def noted(self, service: IncidentService) -> Incident:
        incident = service.create(TEST_TENANT, LOGIN_FAILS)
        for note in NOTES:
            service.add_note(TEST_TENANT, incident.id, note)
        return incident

    def test_are_shown_when_reading_incident(self, noted: Incident, caplog: pytest.LogCaptureFixture) -> None:
        response = client.get(f"/incidents/{noted.id}")

        assert (response.status_code, response.json()["notes"]) == (200, SHOWN_NOTES)
        assert logged_notes(caplog) == []

    def test_are_listed_only_at_their_incident(
        self, service: IncidentService, noted: Incident, caplog: pytest.LogCaptureFixture
    ) -> None:
        other = service.create(TEST_TENANT, LOGIN_FAILS)
        foreign = service.create(GLOBEX, LOGIN_FAILS)
        service.add_note(GLOBEX, foreign.id, NOTES[0])

        listed = client.get("/incidents").json()

        assert [(incident["id"], incident["notes"]) for incident in listed] == [(noted.id, SHOWN_NOTES), (other.id, [])]
        assert logged_notes(caplog) == []

    def test_stay_with_resolved_incident(self, noted: Incident, caplog: pytest.LogCaptureFixture) -> None:
        response = client.post(f"/incidents/{noted.id}/resolve")

        resolved = response.json()
        assert (response.status_code, resolved["status"], resolved["notes"]) == (200, "resolved", SHOWN_NOTES)
        assert client.get(f"/incidents/{noted.id}").json() == resolved
        assert client.get("/incidents").json() == [resolved]
        assert logged_notes(caplog) == []

    # Ответ потока — события, а не JSON: его `notes` сверяет test_api_stream.
    @pytest.mark.parametrize(("path", "code"), [("/incidents", 201), ("/incidents/stream", 200)])
    def test_named_in_body_are_ignored(self, service: IncidentService, path: str, code: int) -> None:
        response = client.post(path, json={**LOGIN_FAILS.model_dump(), "notes": SHOWN_NOTES})

        assert (response.status_code, "Gateway is back" in response.text) == (code, False)
        assert [incident.notes for incident in service.list(TEST_TENANT)] == [[]]

    def test_created_incident_has_empty_notes(self, service: IncidentService) -> None:
        body = client.post("/incidents", json=LOGIN_FAILS.model_dump()).json()

        assert body["notes"] == []
