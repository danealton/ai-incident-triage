"""Изоляция у `POST /knowledge/ask`: область — только из записи ключа, одновременные вопросы встречаются у провайдера и не смешиваются."""

import json
from pathlib import Path
from threading import Barrier
from typing import Any

import anyio
import anyio.lowlevel
import httpx2
import pytest
from fastapi.testclient import TestClient
from knowledge_app import (
    CORPUS,
    ONCALL,
    POOL,
    PROXY,
    QUESTION,
    QUEUE,
    Provider,
    knowledge_app,
)
from llm_fakes import answer_response

from triage.application.knowledge import KnowledgeService
from triage.main import get_knowledge

# Документы, открытые ключу.
OPEN = {
    "acme-db": {"acme/pool.md", "acme/oncall.md"},
    "acme-two": {"acme/pool.md", "acme/proxy.md", "acme/oncall.md"},
    "globex-db": {"globex/lines.md"},
}


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


class MeetingProvider(Provider):
    """Каждый запрос ждёт второго такого же; модель повторяет показанное и цитирует каждый документ в нём."""

    def __init__(self) -> None:
        super().__init__()
        self.meetings = {"embeddings": Barrier(2, timeout=5), "completions": Barrier(2, timeout=5)}

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        kind = request.url.path.rpartition("/")[2]
        self.meetings[kind].wait()
        if kind == "embeddings":
            return super()._respond(request)
        shown = json.loads(request.content)["messages"][-1]["content"]
        citations = [
            {"chunk_id": f"{Path(name).stem}#intro", "quote": text} for name, (_, _, text) in CORPUS.items() if text in shown
        ]
        answer = {"reasoning": "repeats", "answer": shown, "citations": citations, "insufficient_evidence": False}
        return answer_response(json.dumps(answer))


@pytest.mark.parametrize(
    "asked",
    [{"acme-db": QUESTION, "globex-db": QUESTION}, {"acme-db": "First ERR_POOL_429?", "acme-two": "Second ERR_POOL_429?"}],
    ids=["tenants", "services-and-questions"],
)
def test_simultaneous_questions_do_not_mix(tmp_path: Path, asked: dict[str, str]) -> None:
    # Оба запроса — на одном цикле событий: обработчик, который его занимает, второго не дождётся.
    application = knowledge_app(tmp_path, MeetingProvider())
    knowledge: KnowledgeService = application.state.knowledge
    both = anyio.Event()
    arrived: list[None] = []

    async def meet() -> KnowledgeService:
        # Ключ уже проверен: тенант в `app.state` второй запрос успел бы затереть.
        arrived.append(None)
        if len(arrived) == len(asked):
            both.set()
            await anyio.lowlevel.checkpoint()
        with anyio.fail_after(5):
            await both.wait()
        return knowledge

    application.dependency_overrides[get_knowledge] = meet
    answers: dict[str, tuple[int, bool, set[str]]] = {}

    async def ask_both() -> None:
        transport = httpx2.ASGITransport(application, raise_app_exceptions=False)
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as shared:

            async def ask(key: str) -> None:
                response = await shared.post("/knowledge/ask", json={"question": asked[key]}, headers=bearer(key))
                shown = response.json()["answer"] if response.is_success else ""
                documents = {name for name, (_, _, text) in CORPUS.items() if text in shown}
                answers[key] = (response.status_code, asked[key] in shown, documents)

            async with anyio.create_task_group() as group:
                for key in asked:
                    group.start_soon(ask, key)

    anyio.run(ask_both)

    assert answers == {key: (200, True, OPEN[key]) for key in asked}


NAMES = {"tenant": "globex", "tenant_id": "globex", "service": "web", "services": "*", "doc_type": "incident"}
NAMED = {
    "header": {"headers": {f"X-{name.replace('_', '-')}": value for name, value in NAMES.items()} | NAMES},
    "query": {"params": NAMES},
    "cookie": {"headers": {"Cookie": "; ".join(f"{name}={value}" for name, value in NAMES.items())}},
}


@pytest.mark.parametrize("named", NAMED.values(), ids=NAMED.keys())
@pytest.mark.parametrize(
    ("key", "status", "shown"),
    [
        ("acme-db", 200, {POOL, ONCALL}),
        ("acme-two", 200, {POOL, PROXY, ONCALL}),
        ("acme-all", 200, {POOL, PROXY, QUEUE, ONCALL}),
        ("acme-none", 403, set()),
    ],
    ids=["one-service", "two-services", "all-services", "no-knowledge-base"],
)
def test_scope_named_outside_the_body_is_ignored(
    tmp_path: Path, named: dict[str, Any], key: str, status: int, shown: set[str]
) -> None:
    provider = Provider()
    client = TestClient(knowledge_app(tmp_path, provider), headers=bearer(key))

    response = client.post("/knowledge/ask", json={"question": QUESTION}, **named)

    assert (response.status_code, provider.shown()) == (status, shown)
