from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from triage.main import app, get_store
from triage.models import IncidentIn
from triage.store import IncidentStore

client = TestClient(app)


@pytest.fixture
def store() -> Iterator[IncidentStore]:
    injected = IncidentStore()
    app.dependency_overrides[get_store] = lambda: injected
    yield injected
    app.dependency_overrides = {}


def test_reports_ok_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_keeps_incidents_between_requests_without_override() -> None:
    created = client.post(
        "/incidents", json={"title": "DB timeout", "description": "deadlock in postgres"}
    ).json()

    response = client.get(f"/incidents/{created['id']}")

    assert response.json()["title"] == "DB timeout"


def test_lists_incidents_from_injected_store(store: IncidentStore) -> None:
    first = store.add(IncidentIn(title="Login fails", description="401"))
    second = store.add(IncidentIn(title="DB timeout", description="deadlock"))

    listed = client.get("/incidents").json()

    assert [incident["id"] for incident in listed] == [first.id, second.id]


class TestCreateIncident:
    def test_returns_triaged_incident_with_triage(self, store: IncidentStore) -> None:
        response = client.post(
            "/incidents", json={"title": "Login fails", "description": "401 on token refresh"}
        )

        assert response.status_code == 201
        body = response.json()
        assert (body["status"], body["triage"]["tags"], body["triage"]["assignee"]) == (
            "triaged",
            ["auth"],
            "oncall-auth",
        )
        assert body["triage"]["incident_id"] == body["id"]

    def test_persists_triage_for_later_reads(self, store: IncidentStore) -> None:
        created = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        response = client.get(f"/incidents/{created['id']}")

        assert response.json() == created

    def test_saves_incident_to_injected_store(self, store: IncidentStore) -> None:
        client.post("/incidents", json={"title": "Login fails", "description": "401"})

        assert [incident.title for incident in store.list()] == ["Login fails"]

    def test_defaults_source_and_severity(self, store: IncidentStore) -> None:
        body = client.post(
            "/incidents", json={"title": "Login fails", "description": "401"}
        ).json()

        assert (body["source"], body["severity"]) == ("manual", "medium")


class TestCreateIncidentValidation:
    @pytest.mark.parametrize("severity", ["low", "medium", "high", "critical"])
    def test_accepts_listed_severity(self, store: IncidentStore, severity: str) -> None:
        response = client.post(
            "/incidents",
            json={"title": "Login fails", "description": "401", "severity": severity},
        )

        assert (response.status_code, response.json()["severity"]) == (201, severity)

    @pytest.mark.parametrize(
        ("title_length", "status_code"),
        [(0, 422), (1, 201), (200, 201), (201, 422)],
        ids=["empty", "1-char", "200-chars", "201-chars"],
    )
    def test_limits_title_to_1_200_chars(
        self, store: IncidentStore, title_length: int, status_code: int
    ) -> None:
        response = client.post(
            "/incidents", json={"title": "x" * title_length, "description": "401"}
        )

        assert response.status_code == status_code

    def test_rejects_empty_description(self, store: IncidentStore) -> None:
        response = client.post("/incidents", json={"title": "Login fails", "description": ""})

        assert response.status_code == 422

    def test_rejects_unknown_severity(self, store: IncidentStore) -> None:
        response = client.post(
            "/incidents",
            json={"title": "Login fails", "description": "401", "severity": "urgent"},
        )

        assert response.status_code == 422


class TestGetIncident:
    def test_returns_incident_from_injected_store(self, store: IncidentStore) -> None:
        incident = store.add(IncidentIn(title="Login fails", description="401"))

        response = client.get(f"/incidents/{incident.id}")

        assert response.json() == incident.model_dump(mode="json")

    def test_returns_404_for_unknown_id(self, store: IncidentStore) -> None:
        assert client.get("/incidents/nope").status_code == 404


class TestResolveIncident:
    def test_returns_resolved_incident(self, store: IncidentStore) -> None:
        incident = store.add(IncidentIn(title="Login fails", description="401"))

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert response.status_code == 200
        body = response.json()
        assert (body["id"], body["status"]) == (incident.id, "resolved")

    def test_returns_404_for_unknown_id(self, store: IncidentStore) -> None:
        response = client.post("/incidents/nope/resolve")

        assert (response.status_code, response.json()) == (
            404,
            {"detail": "incident not found"},
        )

    def test_returns_409_for_resolved_incident(self, store: IncidentStore) -> None:
        incident = store.add(IncidentIn(title="Login fails", description="401"))
        store.resolve(incident.id)

        response = client.post(f"/incidents/{incident.id}/resolve")

        assert (response.status_code, response.json()) == (
            409,
            {"detail": "resolved → resolved"},
        )
