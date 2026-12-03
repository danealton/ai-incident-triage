import pytest
from fastapi.testclient import TestClient

from triage.main import app

client = TestClient(app)

pytestmark = pytest.mark.usefixtures("store")


@pytest.mark.parametrize(
    ("title_length", "status_code"),
    [(0, 422), (1, 201), (200, 201), (201, 422)],
    ids=["empty", "1-char", "200-chars", "201-chars"],
)
def test_limits_title_to_1_200_chars(title_length: int, status_code: int) -> None:
    response = client.post("/incidents", json={"title": "x" * title_length, "description": "401"})

    assert response.status_code == status_code


@pytest.mark.parametrize(
    ("description_length", "status_code"),
    [(0, 422), (1, 201)],
    ids=["empty", "1-char"],
)
def test_requires_non_empty_description(description_length: int, status_code: int) -> None:
    response = client.post(
        "/incidents", json={"title": "Login fails", "description": "x" * description_length}
    )

    assert response.status_code == status_code


@pytest.mark.parametrize("severity", ["low", "medium", "high", "critical"])
def test_accepts_listed_severity(severity: str) -> None:
    response = client.post(
        "/incidents", json={"title": "Login fails", "description": "401", "severity": severity}
    )

    assert (response.status_code, response.json()["severity"]) == (201, severity)


def test_rejects_unknown_severity() -> None:
    response = client.post(
        "/incidents", json={"title": "Login fails", "description": "401", "severity": "urgent"}
    )

    assert response.status_code == 422
