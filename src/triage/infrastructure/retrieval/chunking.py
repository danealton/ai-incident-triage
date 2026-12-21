"""Чанкер корпуса: разбор шапки markdown-документа и нарезка по заголовкам, без ввода-вывода."""

from typing import NamedTuple

from triage.domain.knowledge import DocType


class CorpusError(ValueError):
    """Документ корпуса неверен. Текст — только причина: имя файла добавит индексация."""


class Chunk(NamedTuple):
    chunk_id: str
    doc_id: str
    title: str
    section: str
    service: str
    doc_type: DocType
    content: str


def chunk_document(doc_id: str, text: str) -> list[Chunk]:
    raise NotImplementedError
