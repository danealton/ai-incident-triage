"""Чанкер корпуса: разбор шапки markdown-документа и нарезка по заголовкам и длине, без ввода-вывода."""

import re
from collections.abc import Iterator
from typing import NamedTuple

from triage.domain.knowledge import SERVICE_NAME, DocType

_KEYS = ("title", "service", "type")
_HEADING = re.compile(r"(#{1,3})[ \t]+(.*\S)[ \t]*")
_FENCE = re.compile(r"(`{3,}|~{3,})[ \t]*(.*)")
_WORD_START = re.compile(r"(?<=\s)\S")
_PART_LIMIT = 1500  # символов: текст части с перекрытием, без contextual header
_OVERLAP_LIMIT = 200


class CorpusError(ValueError):
    """Корпус неверен. Чанкер даёт только причину, путь в корпусе добавляет `read_corpus`."""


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
    return [
        Chunk(
            chunk_id=f"{doc_id}#{section_id}" if number == 1 else f"{doc_id}#{section_id}.{number}",
            doc_id=doc_id,
            title=title,
            section=" > ".join(path),
            service=service,
            doc_type=doc_type,
            content=f"[Doc: {_clean(title)} | Section: {' > '.join(map(_clean, path))} | Service: {service}]\n{part}",
        )
        for section_id, path, text in _sections(title, body)
        for number, part in enumerate(_parts(text), start=1)
    ]


def _sections(title: str, body: list[str]) -> list[tuple[str, list[str], str]]:
    """Разделы с непустым текстом: id, путь заголовков и текст без крайних пробельных строк.

    Id занимают и пустые разделы, и intro: правка текста не меняет id остальных.
    """
    found: list[tuple[str, list[str], list[str]]] = [("intro", [title], [])]
    levels = ["", ""]  # levels[i] — заголовок уровня i + 1, пустой — уровень пропущен
    fence: str | None = None
    for line in body:
        if fence is None and (heading := _HEADING.fullmatch(line)):
            level = len(heading[1])
            levels = [*levels[: level - 1], heading[2], ""]
            section_id = _free_id(heading[2], {taken for taken, _, _ in found})
            found.append((section_id, [name for name in levels if name], []))
            continue
        found[-1][2].append(line)
        if marker := _FENCE.match(line):
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2]:  # маркер — повтор одного символа
                fence = None
    result = []
    for section_id, path, lines in found:
        kept = [i for i, line in enumerate(lines) if line.strip()]
        if kept:
            result.append((section_id, path, "\n".join(lines[kept[0] : kept[-1] + 1])))
    return result


def _free_id(heading: str, taken: set[str]) -> str:
    slug = "-".join(re.findall(r"[a-z0-9]+", heading.lower())) or "section"
    if slug not in taken:
        return slug
    # Номеров столько же, сколько занятых id, а среди них сам slug: свободный найдётся.
    return next(free for n, _ in enumerate(taken, start=2) if (free := f"{slug}-{n}") not in taken)


def _parts(text: str) -> list[str]:
    if len(text) <= _PART_LIMIT:
        return [text]
    parts = [""]
    for separator, unit in _units(text):
        added = separator + unit
        if len(parts[-1]) + len(added) <= _PART_LIMIT:
            parts[-1] += added
        else:
            overlap = _tail(parts[-1], min(_OVERLAP_LIMIT, _PART_LIMIT - len(added)))
            parts.append(overlap + added if overlap else unit)
    return parts


def _units(text: str) -> Iterator[tuple[str, str]]:
    """Абзацы, слова абзаца длиннее предела и куски слова длиннее предела — с разделителем перед каждым.

    Между кусками слова разделитель ни на что не влияет: кусок длиной в предел занимает часть целиком.
    """
    separator = ""
    for paragraph in re.split(r"\n\s*\n", text):
        for word in [paragraph] if len(paragraph) <= _PART_LIMIT else paragraph.split():
            for start in range(0, len(word), _PART_LIMIT):
                yield separator, word[start : start + _PART_LIMIT]
                separator = " "
        separator = "\n\n"


def _tail(part: str, limit: int) -> str | None:
    """Наибольший хвост из целых слов не длиннее `limit`."""
    return next((part[word.start() :] for word in _WORD_START.finditer(part) if len(part) - word.start() <= limit), None)


def _clean(name: str) -> str:
    return name.replace("|", "/").replace("]", ")")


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
