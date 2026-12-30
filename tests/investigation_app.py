"""Расследование по HTTP: настоящие индекс, MCP-сервер и `ChatModel`; провайдер — фейк транспорта."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
from fastapi.testclient import TestClient
from llm_fakes import (
    USAGE_CHUNK,
    answer_response,
    call_part,
    calling,
    chunks_response,
)

type Turn = Callable[[Any], httpx2.Response]

PLAN = "Raise max to 50. Sources: Pool (pool#intro)."


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def step_of(body: Any) -> int:
    """Номер хода модели, с 0: одновременные запуски делят одного провайдера, очередь ответов перемешалась бы."""
    return sum(message["role"] == "assistant" for message in body["messages"])


def incident_of(body: Any) -> dict[str, Any]:
    """Инцидент из задания агенту."""
    text = body["messages"][1]["content"]
    incident: dict[str, Any] = json.loads(text.removeprefix("<incident>").removesuffix("</incident>"))
    return incident


def tool_call(name: str, **arguments: Any) -> httpx2.Response:
    part = call_part(0, json.dumps(arguments), call_id="call-1", name=name)
    return chunks_response([*calling([part]), USAGE_CHUNK])


def search_then_note(body: Any) -> httpx2.Response:
    """Поиск по базе знаний, затем план заметкой."""
    if step_of(body) == 0:
        return tool_call("search_knowledge_base", query="ERR_POOL_429")
    return tool_call("add_incident_note", incident_id=incident_of(body)["id"], note=PLAN)


def search_then_answer(body: Any) -> httpx2.Response:
    if step_of(body) == 0:
        return tool_call("search_knowledge_base", query="ERR_POOL_429")
    return answer_response("Not enough evidence.", include_usage=True)


def created(client: TestClient, key: str = "acme-all", **fields: str) -> str:
    """`id` нового инцидента."""
    body = {"title": "Checkout fails", "description": "ERR_POOL_429", **fields}
    response = client.post("/incidents", json=body, headers=bearer(key))
    assert response.status_code == 201
    incident_id: str = response.json()["id"]
    return incident_id


def investigate(client: TestClient, incident_id: str, key: str = "acme-all") -> httpx2.Response:
    return client.post(f"/incidents/{incident_id}/investigate", headers=bearer(key))


def result_of_run(client: TestClient, incident_id: str, key: str = "acme-all") -> httpx2.Response:
    return client.get(f"/incidents/{incident_id}/investigation", headers=bearer(key))


def approve(client: TestClient, approval_id: str, key: str = "acme-all") -> httpx2.Response:
    return client.post(f"/approvals/{approval_id}", headers=bearer(key))


def notes(client: TestClient, incident_id: str, key: str = "acme-all") -> list[str]:
    response = client.get(f"/incidents/{incident_id}", headers=bearer(key))
    return [note["text"] for note in response.json()["notes"]]
