"""Поиск по индексу тенанта: `RetrieverPort` поверх SQLite."""

import json
import math
import re
import sqlite3
from array import array
from collections.abc import Callable
from pathlib import Path

from triage.domain.errors import KnowledgeUnavailableError, ModelError
from triage.domain.knowledge import (
    ALL_SERVICES,
    SHARED,
    ChunkMetadata,
    DocType,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    ServiceStats,
)
from triage.domain.models import Tenant
from triage.domain.ports import EmbeddingPort
from triage.infrastructure.retrieval.database import FORMAT, LABEL, open_index
from triage.infrastructure.retrieval.fusion import rrf

_DIMENSION = "SELECT dimension FROM meta"
_SERVICES = "SELECT DISTINCT service FROM chunks"
_STATS = """
SELECT service, count(DISTINCT doc_id), count(*) FROM chunks
WHERE service IN (SELECT value FROM json_each(:services)) GROUP BY service ORDER BY service
"""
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

    def check(self, tenant: Tenant) -> None:
        """Индекс тенанта открывается и подходит; провайдер не нужен."""
        self._read(
            tenant,
            lambda _db: None,  # pragma: no mutate — результат никто не читает
        )

    def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
        return self._read(query.tenant, lambda db: self._search(db, query))

    def stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]:
        return self._read(tenant, lambda db: _stats(db, services))

    def _read[T](self, tenant: Tenant, use: Callable[[sqlite3.Connection], T]) -> T:
        """Метку сверяет и отвечает одно соединение: файл могли заменить."""
        path = self._index_dir / f"{tenant}.sqlite"
        try:
            with open_index(path) as db:
                # Метка — при старте, а потом на каждом запросе и до провайдера: индекс могли собрать заново другой моделью.
                if db.execute(LABEL).fetchall() != [(tenant, self._embeddings.model, FORMAT)]:
                    raise _unavailable(path, "index does not match")
                return use(db)
        except sqlite3.Error as error:
            # Код есть только у ошибок самой SQLite: у «Could not decode to UTF-8» его нет.
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_CANTOPEN:
                raise _unavailable(path, "index is not available") from error
            # В тексте SQLite файл не назван.
            error.add_note(str(path))
            raise

    def _search(self, db: sqlite3.Connection, query: SearchQuery) -> list[RetrievedChunk]:
        vector = self._embeddings.embed_query(query.text)
        # Нулевой вектор и `nan` не роняют косинус: порядок по `chunk_id` выглядел бы как результат.
        if [(len(vector),)] != db.execute(_DIMENSION).fetchall() or not 0 < math.hypot(*vector) < math.inf:
            raise ModelError("unusable query vector")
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


def _unavailable(path: Path, reason: str) -> KnowledgeUnavailableError:
    error = KnowledgeUnavailableError(f"{path.name}: {reason}")
    error.add_note(str(path))
    return error


def _words(text: str) -> str:
    """Запрос FTS5 — любое слово вопроса; в кавычках `AND` не читается как синтаксис. Пустой запрос FTS5 не принимает."""
    return " OR ".join(f'"{word}"' for word in re.findall(r"\w+", text))


def _services(db: sqlite3.Connection, scope: ServiceScope) -> list[str]:
    """Имена для фильтра: он есть в запросе всегда, и при `ALL_SERVICES` тоже."""
    if scope is ALL_SERVICES:
        return [service for (service,) in db.execute(_SERVICES)]
    return [*scope, SHARED]


def _stats(db: sqlite3.Connection, scope: ServiceScope) -> list[ServiceStats]:
    rows = db.execute(_STATS, {"services": json.dumps(_services(db, scope))})
    return [ServiceStats(service=service, documents=documents, chunks=chunks) for service, documents, chunks in rows]


def _chunk(
    chunk_id: str, doc_id: str, content: str, title: str, section: str, service: str, doc_type: str, *, score: float
) -> RetrievedChunk:
    metadata = ChunkMetadata(title=title, section=section, service=service, doc_type=DocType(doc_type))
    return RetrievedChunk(chunk_id=chunk_id, doc_id=doc_id, content=content, score=score, metadata=metadata)
