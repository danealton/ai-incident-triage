"""Индексация корпуса: файл SQLite с чанками, FTS5 и векторами на каждого тенанта."""

import hashlib
import math
import os
import sqlite3
from array import array
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from triage.domain.models import Tenant
from triage.domain.ports import EmbeddingPort
from triage.infrastructure.retrieval.chunking import Chunk
from triage.infrastructure.retrieval.corpus import read_corpus

_FORMAT = 1  # схема таблиц и вид вектора; сменились — поднять
_SCHEMA = """
CREATE TABLE meta (tenant TEXT, model TEXT, dimension INTEGER, format INTEGER);
CREATE TABLE chunks (
    id INTEGER PRIMARY KEY, chunk_id TEXT, doc_id TEXT, title TEXT, section TEXT, service TEXT, doc_type TEXT,
    content TEXT, content_hash TEXT, vector BLOB
);
CREATE VIRTUAL TABLE chunks_fts USING fts5(content, tokenize = 'porter unicode61');
"""
_ADD_LABEL = "INSERT INTO meta VALUES (?, ?, ?, ?)"
_ADD_CHUNK = "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
_ADD_TEXT = "INSERT INTO chunks_fts (rowid, content) VALUES (?, ?)"


class IndexingError(ValueError):
    """Индекс не построен. В тексте — тенант или файл и причина, без текста документов."""


def index_corpus(corpus: Path, index_dir: Path, embeddings: EmbeddingPort) -> None:
    """Индекс каждого тенанта корпуса — `<index_dir>/<тенант>.sqlite`."""
    tenants = read_corpus(corpus)
    index_dir.mkdir(parents=True, exist_ok=True)
    for tenant, chunks in tenants.items():
        vectors = _embed(tenant, [chunk.content for chunk in chunks], embeddings)
        temporary = index_dir / f"{tenant}.{os.getpid()}.sqlite.tmp"
        temporary.write_bytes(_database(tenant, embeddings.model, chunks, vectors))
        temporary.replace(index_dir / f"{tenant}.sqlite")


def _embed(tenant: Tenant, texts: list[str], embeddings: EmbeddingPort) -> list[array[float]]:
    vectors = [_unit(tenant, vector) for vector in embeddings.embed_documents(texts)]
    if len(vectors) != len(texts):
        raise IndexingError(f"{tenant}: wrong number of vectors")
    if len({len(vector) for vector in vectors}) != 1:
        raise IndexingError(f"{tenant}: vectors of different dimensions")
    return vectors


def _unit(tenant: Tenant, vector: Sequence[float]) -> array[float]:
    norm = math.hypot(*vector)
    if not 0 < norm < math.inf:
        raise IndexingError(f"{tenant}: vector without direction")
    return array("f", [value / norm for value in vector])


def _database(tenant: Tenant, model: str, chunks: list[Chunk], vectors: list[array[float]]) -> bytes:
    """Файл базы собирается в памяти: у недописанной базы на диске остался бы журнал."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(_SCHEMA)
        db.execute(_ADD_LABEL, (tenant, model, len(vectors[0]), _FORMAT))
        for number, (chunk, vector) in enumerate(zip(chunks, vectors), start=1):
            content_hash = hashlib.sha256(chunk.content.encode()).hexdigest()
            db.execute(_ADD_CHUNK, (number, *chunk, content_hash, vector.tobytes()))
            db.execute(_ADD_TEXT, (number, chunk.content))
        db.commit()
        return db.serialize()
