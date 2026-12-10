import pytest
from fastapi.testclient import TestClient

from triage.main import app

client = TestClient(app)

pytestmark = pytest.mark.usefixtures("service")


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
    [(0, 422), (1, 201), (10_000, 201), (10_001, 422)],
    ids=["empty", "1-char", "10000-chars", "10001-chars"],
)
def test_limits_description_to_1_10000_chars(description_length: int, status_code: int) -> None:
    response = client.post(
        "/incidents", json={"title": "Login fails", "description": "x" * description_length}
    )

    assert response.status_code == status_code


@pytest.mark.parametrize(
    ("source_length", "status_code"),
    [(0, 201), (100, 201), (101, 422)],
    ids=["empty", "100-chars", "101-chars"],
)
def test_limits_source_to_100_chars(source_length: int, status_code: int) -> None:
    response = client.post(
        "/incidents",
        json={"title": "Login fails", "description": "401", "source": "x" * source_length},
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


JSON = {"content-type": "application/json"}


UNICODE_ERROR = "Input should be a valid string, unable to parse raw data as a unicode string"
SEVERITIES = "'low', 'medium', 'high' or 'critical'"


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (
            b'{"title": "", "description": "\\ud800"}',
            [
                {
                    "type": "string_too_short",
                    "loc": ["body", "title"],
                    "msg": "String should have at least 1 character",
                    "input": "",
                    "ctx": {"min_length": 1},
                },
                {"type": "string_unicode", "loc": ["body", "description"], "msg": UNICODE_ERROR},
            ],
        ),
        (
            b'{"title": "\\ud800"}',
            [
                {"type": "string_unicode", "loc": ["body", "title"], "msg": UNICODE_ERROR},
                {"type": "missing", "loc": ["body", "description"], "msg": "Field required"},
            ],
        ),
        (
            b'{"title": "x", "description": "x", "severity": ["\\ud800"]}',
            [
                {
                    "type": "enum",
                    "loc": ["body", "severity"],
                    "msg": f"Input should be {SEVERITIES}",
                    "ctx": {"expected": SEVERITIES},
                },
            ],
        ),
    ],
    ids=["pbt-counterexample", "surrogate-in-body-of-missing-field", "surrogate-with-ctx"],
)
def test_drops_only_unencodable_input_from_422(body: bytes, detail: list[object]) -> None:
    response = client.post("/incidents", content=body, headers=JSON)

    assert (response.status_code, response.json()) == (422, {"detail": detail})


def test_keeps_input_in_ordinary_validation_error() -> None:
    response = client.post("/incidents", content=b'{"title": "", "description": "x"}', headers=JSON)

    assert response.status_code == 422
    assert response.json()["detail"][0]["input"] == ""
