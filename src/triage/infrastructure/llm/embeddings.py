"""`NomicEmbeddings`: векторы документов и вопросов от `nomic-embed-text` через OpenAI-compatible SDK."""

from collections.abc import Sequence

import httpx2

from triage.infrastructure.config import Settings


class NomicEmbeddings:
    """Адаптер `EmbeddingPort`; `http_client` — шов для тестов."""

    def __init__(self, settings: Settings, http_client: httpx2.Client | None = None) -> None:
        pass

    @property
    def model(self) -> str:
        return ""

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return []

    def embed_query(self, text: str) -> list[float]:
        return []
