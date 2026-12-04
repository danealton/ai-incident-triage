import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from triage.application.service import IncidentService
from triage.main import app

client = TestClient(app)

LIMIT = 128 * 1024
TOO_LARGE = {"detail": "request body too large"}


def padded_incident(size: int) -> bytes:
    """Валидный инцидент, добитый пробелами до `size` байт: размер — единственная причина отказа."""
    body = json.dumps({"title": "Login fails", "description": "401"}).encode()
    return body + b" " * (size - len(body))


def post(content: bytes | Iterator[bytes]) -> tuple[int, object, bool]:
    response = client.post(
        "/incidents", content=content, headers={"content-type": "application/json"}
    )
    return response.status_code, response.json(), "content-length" in response.request.headers


def test_accepts_body_at_limit(service: IncidentService) -> None:
    status_code, _, _ = post(padded_incident(LIMIT))

    assert status_code == 201


def test_rejects_body_over_limit_with_content_length(service: IncidentService) -> None:
    status_code, body, declared = post(padded_incident(LIMIT + 1))

    assert (status_code, body, declared) == (413, TOO_LARGE, True)
    assert service.list() == []


def test_rejects_chunked_body_over_limit_without_content_length(service: IncidentService) -> None:
    body = padded_incident(LIMIT + 1)
    chunks = iter([body[:LIMIT], body[LIMIT:]])

    status_code, answer, declared = post(chunks)

    assert (status_code, answer, declared) == (413, TOO_LARGE, False)
    assert service.list() == []


def test_accepts_largest_valid_incident(service: IncidentService) -> None:
    # Символ вне BMP в JSON по умолчанию — суррогатная пара `\\uXXXX\\uXXXX`, 12 байт:
    # самое тяжёлое кодирование валидного инцидента (спека ДЗ №4, раздел 4.1).
    char = "\U0001f525"
    sent = {"title": char * 200, "description": char * 10_000, "source": char * 100}
    content = json.dumps(sent).encode()

    status_code, _, _ = post(content)

    assert (status_code, len(content) > 120_000) == (201, True)


@pytest.mark.parametrize("chunks", [1, 3])
def test_accepts_small_body_in_any_number_of_chunks(service: IncidentService, chunks: int) -> None:
    body = padded_incident(300)
    size = len(body) // chunks + 1
    parts = iter([body[i : i + size] for i in range(0, len(body), size)])

    status_code, _, _ = post(parts)

    assert status_code == 201


def test_passes_lifespan_through() -> None:
    with TestClient(app) as started:
        assert started.get("/health").json() == {"status": "ok"}
