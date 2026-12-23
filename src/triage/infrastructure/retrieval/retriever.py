"""Поиск по индексу тенанта: `RetrieverPort` поверх SQLite."""

from pathlib import Path

from triage.domain.knowledge import RetrievedChunk, SearchQuery
from triage.domain.ports import EmbeddingPort


class SqliteHybridRetriever:
    def __init__(self, index_dir: Path, embeddings: EmbeddingPort) -> None:
        pass

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        return []
