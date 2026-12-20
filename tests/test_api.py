import pytest
from apps import app
from fakes import DEFAULT
from fastapi.testclient import TestClient

from triage.application.service import IncidentService
from triage.domain.models import IncidentIn

client = TestClient(app)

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
    first = service.create(DEFAULT, LOGIN_FAILS)
    second = service.create(DEFAULT, IncidentIn(title="DB timeout", description="deadlock"))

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

        assert [incident.title for incident in service.list(DEFAULT)] == ["Login fails"]

    def test_incident_belongs_to_default_tenant(self, service: IncidentService) -> None:
        body = client.post("/incidents", json={"title": "Login fails", "description": "401"}).json()

        assert body["tenant"] == "default"

    @pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
    def test_ignores_tenant_named_in_body(self, service: IncidentService, path: str) -> None:
        client.post(path, json={"title": "Login fails", "description": "401", "tenant": "evil"})

        assert [incident.tenant for incident in service.list(DEFAULT)] == ["default"]

    def test_defaults_source_and_severity(self, service: IncidentService) -> None:
        body = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        assert (body["source"], body["severity"]) == ("manual", "medium")


class TestGetIncident:
    def test_returns_incident_from_injected_service(self, service: IncidentService) -> None:
        incident = service.create(DEFAULT, LOGIN_FAILS)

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
        incident = service.create(DEFAULT, LOGIN_FAILS)

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert response.status_code == 200
        body = response.json()
        assert (body["id"], body["tenant"], body["status"]) == (incident.id, "default", "resolved")

    def test_returns_404_for_unknown_id(self, service: IncidentService) -> None:
        response = client.post("/incidents/nope/resolve")

        assert (response.status_code, response.json()) == (
            404,
            {"detail": "incident not found"},
        )

    def test_returns_409_for_resolved_incident(self, service: IncidentService) -> None:
        incident = service.create(DEFAULT, LOGIN_FAILS)
        service.resolve(DEFAULT, incident.id)

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert (response.status_code, response.json()) == (
            409,
            {"detail": "resolved → resolved"},
        )
