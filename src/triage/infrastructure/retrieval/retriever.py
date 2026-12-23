"""Поиск по индексу тенанта: `RetrieverPort` поверх SQLite."""

import math
from array import array
from pathlib import Path

from triage.domain.knowledge import ChunkMetadata, DocType, RetrievedChunk, SearchQuery
from triage.domain.ports import EmbeddingPort
from triage.infrastructure.retrieval.database import open_index
from triage.infrastructure.retrieval.fusion import rrf

_BY_VECTOR = """
SELECT chunk_id, doc_id, content, title, section, service, doc_type FROM chunks
ORDER BY cosine(vector) DESC, chunk_id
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
            found = {row[0]: row for row in db.execute(_BY_VECTOR)}
        return [_chunk(*found[chunk_id], score=score) for chunk_id, score in rrf([list(found)])[: query.top_k]]


def _chunk(
    chunk_id: str, doc_id: str, content: str, title: str, section: str, service: str, doc_type: str, *, score: float
) -> RetrievedChunk:
    metadata = ChunkMetadata(title=title, section=section, service=service, doc_type=DocType(doc_type))
    return RetrievedChunk(chunk_id=chunk_id, doc_id=doc_id, content=content, score=score, metadata=metadata)
