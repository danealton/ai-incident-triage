"""Приложение с настоящим индексом базы знаний двух тенантов; провайдер — фейк транспорта."""

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx2
from apps import ExplicitSettings
from fakes import ACME, GLOBEX, FakeEmbeddings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_fakes import answer_response, asks_tools, no_tool_calls

from triage.domain.knowledge import ServiceScope
from triage.domain.models import Tenant
from triage.infrastructure.auth import ApiKey
from triage.infrastructure.llm.embeddings import NomicEmbeddings
from triage.infrastructure.retrieval.index import index_corpus
from triage.main import create_app

QUESTION = "What does ERR_POOL_429 mean?"
# У тенантов один код ошибки, но разные документы; общих документов у globex нет.
CORPUS = {
    "acme/pool.md": ("db", "runbook", 'ERR_POOL_429: raise "max" to 50.'),
    "acme/proxy.md": ("web", "incident", "ERR_POOL_429 came from the proxy."),
    "acme/queue.md": ("mail", "runbook", "Drain the queue."),
    "acme/oncall.md": ("shared", "runbook", "Call the owner."),
    "globex/lines.md": ("db", "runbook", "ERR_POOL_429: close idle lines."),
}
POOL, PROXY, QUEUE, ONCALL = "pool#intro", "proxy#intro", "queue#intro", "oncall#intro"

NO_EVIDENCE: dict[str, Any] = {
    "reasoning": "reasoning-marker",
    "answer": "The documents do not say.",
    "citations": [],
    "insufficient_evidence": True,
}


def vector_response(vector: Sequence[float] = (1.0, 0.0, 0.0)) -> httpx2.Response:
    return httpx2.Response(200, json={"data": [{"index": 0, "embedding": list(vector)}]})


class Provider:
    """Эмбеддинги и чат на одном транспорте; `calls` — вид и тело каждого запроса по порядку.

    `embedding` и `chat` — чем ответить вместо верного вектора и ответа `answer`; `agent` — ход агента по телу запроса.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.client = httpx2.Client(transport=httpx2.MockTransport(self._respond))
        self.answer = NO_EVIDENCE
        self.embedding: Callable[[], httpx2.Response] = vector_response
        self.chat: Callable[[], httpx2.Response] = lambda: answer_response(json.dumps(self.answer))
        self.agent: Callable[[Any], httpx2.Response] = lambda _body: no_tool_calls()

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            self.calls.append(("embed", body))
            return self.embedding()
        if asks_tools(request):
            self.calls.append(("tools", body))
            return self.agent(body)
        self.calls.append(("chat", body))
        return self.chat()

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]

    def message(self) -> str:
        """Сообщение пользователя последнего ответа чата: фрагменты и вопрос; чат не спрошен — пустая строка."""
        chats = [body["messages"] for kind, body in self.calls if kind == "chat"]
        return "".join(message["content"] for message in chats[-1] if message["role"] == "user") if chats else ""

    def shown(self) -> set[str]:
        """`chunk_id` фрагментов, которые получила модель."""
        return set(re.findall(r'<retrieved_chunk id="([^"]+)"', self.message()))


def entry(key: str, tenant: Tenant, services: ServiceScope | list[str] | None = None) -> ApiKey:
    """Запись ключа `key`; без `services` — нет и поля."""
    fields: dict[str, Any] = {"tenant": tenant, "hash": hashlib.sha256(key.encode()).hexdigest()}
    return ApiKey.model_validate(fields if services is None else fields | {"services": services})


ENTRIES = (
    entry("acme-db", ACME, ["db"]),
    entry("acme-none", ACME),
    entry("acme-all", ACME, ["*"]),
    entry("acme-two", ACME, ["db", "web"]),
    entry("globex-db", GLOBEX, ["db"]),
    entry("globex-web", GLOBEX, ["web"]),
    entry("globex-all", GLOBEX, ["*"]),
)


def knowledge_app(root: Path, provider: Provider, entries: Sequence[ApiKey] = ENTRIES, **settings: Any) -> FastAPI:
    """Индекс строится в `root`; провайдер при этом не спрошен."""
    for name, (service, doc_type, text) in CORPUS.items():
        document = root / "knowledge" / name
        document.parent.mkdir(parents=True, exist_ok=True)
        document.write_text(f"---\ntitle: Pool\nservice: {service}\ntype: {doc_type}\n---\n{text}\n")
    index_corpus(root / "knowledge", root / "index", FakeEmbeddings(model=NomicEmbeddings(ExplicitSettings()).model))
    explicit = ExplicitSettings(api_keys=tuple(entries), knowledge_dir=str(root / "index"), **settings)
    return create_app(explicit, llm_http_client=provider.client)


def ask(application: FastAPI, key: str, body: Any = None, **fields: Any) -> httpx2.Response:
    """Вопрос с ключом `key`; `fields` — поля рядом с вопросом, `body` — тело вместо него."""
    sent = {"question": QUESTION, **fields} if body is None else body
    return TestClient(application).post("/knowledge/ask", json=sent, headers={"Authorization": f"Bearer {key}"})
