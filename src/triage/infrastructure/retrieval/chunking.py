"""Чанкер корпуса: разбор шапки markdown-документа и нарезка по заголовкам, без ввода-вывода."""

from typing import NamedTuple

from triage.domain.knowledge import SERVICE_NAME, DocType

_KEYS = ("title", "service", "type")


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
    lines = text.splitlines()
    if not lines or not _is_dash(lines[0]):
        raise CorpusError("missing header")
    closing = next((i for i, line in enumerate(lines[1:], start=1) if _is_dash(line)), None)
    if closing is None:
        raise CorpusError("unclosed header")
    title, service, doc_type = _header(lines[1:closing])
    body = lines[closing + 1 :]
    if not body:
        return []
    return [
        Chunk(
            chunk_id="",  # pragma: no mutate — заглушка до подцикла 2в
            doc_id=doc_id,
            title=title,
            section="",  # pragma: no mutate — заглушка до подцикла 2б
            service=service,
            doc_type=doc_type,
            content="\n".join(body),
        )
    ]


def _is_dash(line: str) -> bool:
    return line.rstrip(" \t") == "---"


def _header(lines: list[str]) -> tuple[str, str, DocType]:
    """Порядок проверок: строки по очереди, затем недостающие ключи, затем значения."""
    fields = _fields(lines)
    for key in _KEYS:
        if key not in fields:
            raise CorpusError(f"missing {key}")
    if not SERVICE_NAME.fullmatch(fields["service"]):
        raise CorpusError("invalid service")
    if fields["type"] not in DocType:
        raise CorpusError("invalid type")
    return fields["title"], fields["service"], DocType(fields["type"])


def _fields(lines: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in lines:
        key, colon, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not colon:
            raise CorpusError("header line without ':'")
        if key not in _KEYS:
            raise CorpusError("unknown header key")
        if key in fields:
            raise CorpusError("duplicate header key")
        if not value:
            raise CorpusError("empty header value")
        fields[key] = value
    return fields
