"""Поиск по индексу тенанта: `RetrieverPort` поверх SQLite."""

import json
import math
import re
import sqlite3
from array import array
from pathlib import Path

from triage.domain.knowledge import (
    ALL_SERVICES,
    SHARED,
    ChunkMetadata,
    DocType,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
)
from triage.domain.ports import EmbeddingPort
from triage.infrastructure.retrieval.database import open_index
from triage.infrastructure.retrieval.fusion import rrf

_SERVICES = "SELECT DISTINCT service FROM chunks"
_BY_VECTOR = """
SELECT chunk_id, doc_id, content, title, section, service, doc_type FROM chunks
WHERE service IN (SELECT value FROM json_each(:services)) AND doc_type = coalesce(:doc_type, doc_type)
ORDER BY cosine(vector) DESC, chunk_id LIMIT 20
"""
_BY_WORDS = """
SELECT chunk_id, doc_id, chunks.content, title, section, service, doc_type FROM chunks_fts JOIN chunks ON id = chunks_fts.rowid
WHERE chunks_fts MATCH :words
AND service IN (SELECT value FROM json_each(:services)) AND doc_type = coalesce(:doc_type, doc_type)
ORDER BY bm25(chunks_fts), chunk_id LIMIT 20
"""


class SqliteHybridRetriever:
    def __init__(self, index_dir: Path, embeddings: EmbeddingPort) -> None:
        self._index_dir = index_dir
        self._embeddings = embeddings

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        with open_index(self._index_dir / f"{query.tenant}.sqlite") as db:
            vector = self._embeddings.embed_query(query.text)
            db.create_function(
                "cosine",  # pragma: no mutate — имена функций SQLite не различают регистр
                1,
                lambda stored: math.sumprod(vector, array("f", stored)),
            )
            allowed = {"services": json.dumps(_services(db, query.services)), "doc_type": query.doc_type}
            by_vector = {row[0]: row for row in db.execute(_BY_VECTOR, allowed)}
            words = _words(query.text)
            by_words = {row[0]: row for row in db.execute(_BY_WORDS, allowed | {"words": words})} if words else {}
        found = by_vector | by_words
        ranked = rrf([list(by_vector), list(by_words)])
        return [_chunk(*found[chunk_id], score=score) for chunk_id, score in ranked[: query.top_k]]


def _words(text: str) -> str:
    """Запрос FTS5 — любое слово вопроса; в кавычках `AND` не читается как синтаксис. Пустой запрос FTS5 не принимает."""
    return " OR ".join(f'"{word}"' for word in re.findall(r"\w+", text))


def _services(db: sqlite3.Connection, scope: ServiceScope) -> list[str]:
    """Имена для фильтра: он есть в запросе всегда, и при `ALL_SERVICES` тоже."""
    if scope is ALL_SERVICES:
        return [service for (service,) in db.execute(_SERVICES)]
    return [*scope, SHARED]


def _chunk(
    chunk_id: str, doc_id: str, content: str, title: str, section: str, service: str, doc_type: str, *, score: float
) -> RetrievedChunk:
    metadata = ChunkMetadata(title=title, section=section, service=service, doc_type=DocType(doc_type))
    return RetrievedChunk(chunk_id=chunk_id, doc_id=doc_id, content=content, score=score, metadata=metadata)
