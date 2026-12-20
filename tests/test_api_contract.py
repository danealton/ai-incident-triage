"""Контракт API: коды ответов, описанные в OpenAPI."""

import pytest
from apps import app


# Все коды ответов — в схеме, включая те, до которых фаззер без состояния не
# дотягивается: 409 — повторный resolve, 413 — тело больше лимита.
@pytest.mark.parametrize(
    ("method", "path", "codes"),
    [
        ("post", "/incidents", {"201", "400", "401", "413", "422"}),
        ("post", "/incidents/stream", {"200", "400", "401", "413", "422"}),
        ("get", "/incidents", {"200", "401"}),
        ("get", "/incidents/{incident_id}", {"200", "401", "404", "422"}),
        ("post", "/incidents/{incident_id}/resolve", {"200", "401", "404", "409", "422"}),
        ("get", "/health", {"200"}),
    ],
)
def test_documents_every_response_code(method: str, path: str, codes: set[str]) -> None:
    responses = app.openapi()["paths"][path][method]["responses"]

    assert set(responses) == codes


@pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
def test_error_of_undecodable_body_is_documented_as_json(path: str) -> None:
    # У SSE-эндпоинта тип ответа по умолчанию — `text/event-stream`, ошибки же — JSON.
    schema = app.openapi()
    content = schema["paths"][path]["post"]["responses"]["400"]["content"]

    assert list(content) == ["application/json"]
    # На месте или по ссылке — дело FastAPI.
    body = content["application/json"]["schema"]
    body = schema["components"]["schemas"].get(body.get("$ref", "").rpartition("/")[2], body)
    assert body["properties"].keys() == {"detail"}


BEARER = {"type": "http", "scheme": "bearer"}
CLOSED = [
    ("post", "/incidents"),
    ("post", "/incidents/stream"),
    ("get", "/incidents"),
    ("get", "/incidents/{incident_id}"),
    ("post", "/incidents/{incident_id}/resolve"),
]


@pytest.mark.parametrize(("method", "path"), CLOSED)
def test_refusal_without_key_is_documented(method: str, path: str) -> None:
    schema = app.openapi()
    refusal = schema["paths"][path][method]["responses"].get("401", {"content": {}, "headers": {}})

    # Тип — явно: у SSE-эндпоинта по умолчанию был бы `text/event-stream`.
    assert (list(refusal["content"]), list(refusal["headers"])) == (["application/json"], ["WWW-Authenticate"])
    body = refusal["content"]["application/json"]["schema"]
    body = schema["components"]["schemas"].get(body.get("$ref", "").rpartition("/")[2], body)
    assert body["properties"].keys() == {"detail"}


def test_bearer_key_is_required_on_closed_endpoints_only() -> None:
    schema = app.openapi()
    [name] = [key for key, value in schema["components"].get("securitySchemes", {"": {}}).items() if value.items() >= BEARER.items()] or [""]
    declared = {
        (method, path): operation["security"]
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if "security" in operation
    }

    # Список — целиком: пустой `{}` рядом со схемой сделал бы ключ необязательным.
    assert declared == {endpoint: [{name: []}] for endpoint in CLOSED}
