"""Чтение корпуса с диска: каталог тенанта с markdown-документами → чанки тенанта."""

import re
from pathlib import Path

from triage.domain.models import TENANT_PATTERN, Tenant
from triage.infrastructure.retrieval.chunking import Chunk, CorpusError, chunk_document

_DOCUMENT_NAME = re.compile(r"([a-z0-9-]+)\.md")
# Символов вместе с contextual header: вход эмбеддинга длиннее 2048 токенов Ollama обрезает молча.
_CHUNK_LIMIT = 2000


def read_corpus(corpus: Path) -> dict[Tenant, list[Chunk]]:
    """Чанки по тенантам; каталога без документов в результате нет. Первая же ошибка прерывает чтение."""
    return {Tenant(directory.name): chunks for directory in _entries(corpus) if (chunks := _tenant_chunks(directory))}


def _entries(directory: Path) -> list[Path]:
    return sorted(path for path in directory.iterdir() if not path.name.startswith("."))


def _tenant_chunks(directory: Path) -> list[Chunk]:
    if not re.fullmatch(TENANT_PATTERN, directory.name):
        raise CorpusError(f"{directory.name}: invalid tenant name")
    return [chunk for path in _entries(directory) for chunk in _document_chunks(path)]


def _document_chunks(path: Path) -> list[Chunk]:
    source = f"{path.parent.name}/{path.name}"
    name = _DOCUMENT_NAME.fullmatch(path.name)
    if not name:
        raise CorpusError(f"{source}: invalid document name")
    # `raise` — после `try`: ошибка декодирования хранит весь документ и осталась бы в `__context__`.
    try:
        chunks, reason = chunk_document(name[1], path.read_bytes().decode()), "no text"
    except UnicodeDecodeError:
        chunks, reason = [], "not UTF-8"
    except CorpusError as error:
        chunks, reason = [], str(error)
    if not chunks:
        raise CorpusError(f"{source}: {reason}")
    if any(len(chunk.content) > _CHUNK_LIMIT for chunk in chunks):
        raise CorpusError(f"{source}: chunk longer than {_CHUNK_LIMIT} characters")
    return chunks
