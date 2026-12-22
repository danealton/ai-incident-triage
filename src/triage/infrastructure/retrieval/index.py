"""Индексация корпуса: файл SQLite с чанками, FTS5 и векторами на каждого тенанта."""

from pathlib import Path

from triage.domain.ports import EmbeddingPort


class IndexingError(ValueError):
    """Индекс не построен. В тексте — тенант или файл и причина, без текста документов."""


def index_corpus(corpus: Path, index_dir: Path, embeddings: EmbeddingPort) -> None:
    """Индекс каждого тенанта корпуса — `<index_dir>/<тенант>.sqlite`."""
