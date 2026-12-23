"""Индексация корпуса: файл SQLite с чанками, FTS5 и векторами на каждого тенанта."""

import hashlib
import math
import os
import re
import sqlite3
from array import array
from collections.abc import Container, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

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
_LABEL = "SELECT tenant, model, format FROM meta"
_VECTORS = "SELECT content_hash, vector FROM chunks"
_LEFTOVER = re.compile(r"[a-z0-9-]{1,50}\.[0-9]+\.sqlite\.tmp")
_ADD_LABEL = "INSERT INTO meta VALUES (?, ?, ?, ?)"
_ADD_CHUNK = "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
_ADD_TEXT = "INSERT INTO chunks_fts (rowid, content) VALUES (?, ?)"


class IndexingError(ValueError):
    """Индекс не построен. В тексте — тенант или файл и причина, без текста документов."""


def index_corpus(corpus: Path, index_dir: Path, embeddings: EmbeddingPort) -> None:
    """Индекс каждого тенанта корпуса — `<index_dir>/<тенант>.sqlite`."""
    tenants = read_corpus(corpus)
    index_dir.mkdir(parents=True, exist_ok=True)
    _remove_outdated(index_dir, tenants)
    for tenant, chunks in tenants.items():
        path = index_dir / f"{tenant}.sqlite"
        vectors = _vectors(path, tenant, chunks, embeddings)
        temporary = index_dir / f"{tenant}.{os.getpid()}.sqlite.tmp"
        temporary.write_bytes(_database(tenant, embeddings.model, chunks, vectors))
        temporary.replace(path)


def _remove_outdated(index_dir: Path, tenants: Container[str]) -> None:
    """Индексы ушедших тенантов и остатки убитых запусков; чужие файлы не трогаются."""
    for path in index_dir.iterdir():
        if _LEFTOVER.fullmatch(path.name):
            path.unlink()
        elif path.suffix == ".sqlite" and path.stem not in tenants:
            label = _read(path, _LABEL)
            if label and label[0][0] == path.stem:
                path.unlink()


def _vectors(path: Path, tenant: Tenant, chunks: list[Chunk], embeddings: EmbeddingPort) -> list[array[float]]:
    """Векторы чанков: из прежнего файла тенанта, а каких там нет — от провайдера."""
    vectors = _known_vectors(path, (tenant, embeddings.model, _FORMAT))
    missing = [chunk.content for chunk in chunks if _hash(chunk.content) not in vectors]
    if missing:
        embedded = [_unit(tenant, vector) for vector in embeddings.embed_documents(missing)]
        if len(embedded) != len(missing):
            raise IndexingError(f"{tenant}: wrong number of vectors")
        vectors |= zip(map(_hash, missing), embedded)
    used = [vectors[_hash(chunk.content)] for chunk in chunks]
    if len({len(vector) for vector in used}) != 1:
        raise IndexingError(f"{tenant}: vectors of different dimensions")
    return used


def _known_vectors(path: Path, label: tuple[Tenant, str, int]) -> dict[str, array[float]]:
    if not path.exists():
        return {}
    found = _read(path, _LABEL)
    if not found:
        raise IndexingError(f"{path.name}: not an index")
    if found != [label]:
        return {}
    vectors = _read(path, _VECTORS)
    if vectors is None:
        raise IndexingError(f"{path.name}: not an index")
    return {content_hash: array("f", vector) for content_hash, vector in vectors}


def _read(path: Path, sql: str) -> list[Any] | None:
    """Строки файла индекса; `None` — файл не база или в нём нет нужных таблиц и столбцов."""
    try:
        uri = f"{path.absolute().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:  # pragma: no mutate — в этой сборке SQLite URI включён и без флага
            return db.execute(sql).fetchall()
    except sqlite3.DatabaseError as error:
        # Код есть только у ошибок самой SQLite: у «Could not decode to UTF-8» его нет.
        if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR):
            return None
        # Нет прав, занят, повреждён: в тексте SQLite файл не назван.
        error.add_note(str(path))
        raise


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
            db.execute(_ADD_CHUNK, (number, *chunk, _hash(chunk.content), vector.tobytes()))
            db.execute(_ADD_TEXT, (number, chunk.content))
        db.commit()
        return db.serialize()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
