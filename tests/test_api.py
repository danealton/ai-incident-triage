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


def test_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_create_incident_returns_triage() -> None:
    resp = client.post(
        "/incidents",
        json={"title": "Login fails", "description": "401 on token refresh"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "auth" in body["tags"]
    assert body["assignee"] == "oncall-auth"
    assert body["incident_id"]


def test_list_and_get_incident() -> None:
    created = client.post(
        "/incidents", json={"title": "DB timeout", "description": "deadlock in postgres"}
    ).json()
    assert any(i["id"] == created["incident_id"] for i in client.get("/incidents").json())
    assert client.get(f"/incidents/{created['incident_id']}").status_code == 200


def test_get_unknown_incident_404() -> None:
    assert client.get("/incidents/nope").status_code == 404


def test_create_incident_validation_error() -> None:
    assert client.post("/incidents", json={"title": ""}).status_code == 422


class TestCreateIncident:
    def test_saves_incident_to_injected_store(self, store: IncidentStore) -> None:
        client.post("/incidents", json={"title": "Login fails", "description": "401"})

        assert [incident.title for incident in store.list()] == ["Login fails"]


class TestListIncidents:
    def test_lists_incidents_from_injected_store(self, store: IncidentStore) -> None:
        first = store.add(IncidentIn(title="Login fails", description="401"))
        second = store.add(IncidentIn(title="DB timeout", description="deadlock"))

        listed = client.get("/incidents").json()

        assert [incident["id"] for incident in listed] == [first.id, second.id]


class TestGetIncident:
    def test_returns_incident_from_injected_store(self, store: IncidentStore) -> None:
        incident = store.add(IncidentIn(title="Login fails", description="401"))

        response = client.get(f"/incidents/{incident.id}")

        assert response.json() == incident.model_dump(mode="json")
