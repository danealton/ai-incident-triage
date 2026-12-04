"""Контракт API: коды ответов, описанные в OpenAPI."""

import pytest

from triage.main import app


# Все коды ответов — в схеме, включая те, до которых фаззер без состояния не
# дотягивается: 409 — повторный resolve, 413 — тело больше лимита.
@pytest.mark.parametrize(
    ("method", "path", "codes"),
    [
        ("post", "/incidents", {"201", "400", "413", "422"}),
        ("get", "/incidents", {"200"}),
        ("get", "/incidents/{incident_id}", {"200", "404", "422"}),
        ("post", "/incidents/{incident_id}/resolve", {"200", "404", "409", "422"}),
        ("get", "/health", {"200"}),
    ],
)
def test_documents_every_response_code(method: str, path: str, codes: set[str]) -> None:
    responses = app.openapi()["paths"][path][method]["responses"]

    assert set(responses) == codes
