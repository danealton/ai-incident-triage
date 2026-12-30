"""Контракт API: коды ответов, описанные в OpenAPI."""

from typing import Any

import pytest
from apps import app

from triage.domain.agent import StopReason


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
        ("post", "/knowledge/ask", {"200", "400", "401", "403", "413", "422", "503"}),
        ("post", "/incidents/{incident_id}/investigate", {"200", "401", "403", "404", "409", "422", "503"}),
        ("get", "/incidents/{incident_id}/investigation", {"200", "401", "404", "422"}),
        ("post", "/approvals/{approval_id}", {"200", "401", "404", "409", "422"}),
        ("get", "/health", {"200"}),
    ],
)
def test_documents_every_response_code(method: str, path: str, codes: set[str]) -> None:
    responses = app.openapi()["paths"][path][method]["responses"]

    assert set(responses) == codes


@pytest.mark.parametrize("path", ["/incidents", "/incidents/stream", "/knowledge/ask"])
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
    ("post", "/knowledge/ask"),
    ("post", "/incidents/{incident_id}/investigate"),
    ("get", "/incidents/{incident_id}/investigation"),
    ("post", "/approvals/{approval_id}"),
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


def test_answer_of_knowledge_base_is_documented_without_reasoning() -> None:
    schema = app.openapi()
    answer = schema["paths"].get("/knowledge/ask", {"post": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}})
    name = answer["post"]["responses"]["200"]["content"]["application/json"]["schema"].get("$ref", "").rpartition("/")[2]

    assert schema["components"]["schemas"].get(name, {"properties": {}})["properties"].keys() == {
        "answer",
        "citations",
        "insufficient_evidence",
    }


def knowledge_question() -> dict[str, Any]:
    schema: dict[str, Any] = app.openapi()["components"]["schemas"]["KnowledgeQuestion"]
    return schema


def test_limits_of_question_are_documented() -> None:
    question = knowledge_question()["properties"]["question"]

    assert (question.get("minLength"), question.get("maxLength")) == (1, 1000)


def test_rule_of_service_name_is_documented() -> None:
    # Фаззер почти не пробует `shared`: запрет держит этот тест.
    name = {"type": "string", "pattern": "^[a-z0-9-]{1,50}$", "not": {"const": "shared"}}

    assert knowledge_question()["properties"]["service"]["anyOf"] == [name, {"type": "null"}]


def test_unknown_fields_of_question_are_documented_as_errors() -> None:
    assert knowledge_question().get("additionalProperties") is False


@pytest.mark.parametrize("code", ["403", "503"])
def test_refusal_of_knowledge_base_is_documented(code: str) -> None:
    schema = app.openapi()
    refusal = schema["paths"].get("/knowledge/ask", {"post": {"responses": {}}})["post"]["responses"].get(code, {"content": {}})

    assert list(refusal["content"]) == ["application/json"]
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


NEXT_STEP = {
    StopReason.COMPLETED: "`answer`",
    StopReason.AWAITING_APPROVAL: "/approvals/",
    StopReason.MAX_STEPS_REACHED: "again",
    StopReason.BUDGET_EXCEEDED: "again",
    StopReason.LOOP_DETECTED: "again",
}


@pytest.mark.parametrize(("method", "path"), [("post", "investigate"), ("get", "investigation")])
def test_result_of_investigation_is_documented_with_next_step(method: str, path: str) -> None:
    operation = app.openapi()["paths"][f"/incidents/{{incident_id}}/{path}"][method]
    lines = operation["description"].splitlines()

    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Investigation"}
    assert NEXT_STEP.keys() == set(StopReason)
    for reason, step in NEXT_STEP.items():
        # Причина — в одной строке: два совета об одной могли бы разойтись.
        [line] = [line for line in lines if f"`{reason}`" in line]
        assert step in line


def test_used_approval_is_documented() -> None:
    description = app.openapi()["paths"]["/incidents/{incident_id}/investigation"]["get"]["description"]

    [line] = [line for line in description.splitlines() if f"`{StopReason.AWAITING_APPROVAL}`" in line]
    assert "`approval`" in line
    assert "already used" in line


def test_mcp_is_not_in_openapi() -> None:
    assert "/mcp" not in app.openapi()["paths"]
