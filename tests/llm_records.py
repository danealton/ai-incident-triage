"""Записи `triage.llm` (спека 04, раздел 2.3): вид записи и поля, закрытый список ключей каждого вида."""

import logging
import re

# Закрытый список (спека 2.3): ключи каждого вида записи в порядке вывода; всё не названное запрещено.
KEYS: dict[str, tuple[str, ...]] = {
    "llm call": ("incident_id", "model", "attempt", "finish_reason", "latency_ms", "input_tokens", "output_tokens"),
    "llm call failed": ("incident_id", "model", "attempt", "error", "latency_ms"),
    "llm call rejected": ("incident_id", "model", "error"),
}
# Вид — текст до первого `key=`; значение — до следующего ` key=`: в `error` бывают пробелы.
RECORD = re.compile(r"(?P<kind>.*?) (?P<pairs>\w+=.*)", flags=re.DOTALL)
PAIR = re.compile(r"(\w+)=(.*?)(?= \w+=|$)", flags=re.DOTALL)


def fields(message: str) -> tuple[str, dict[str, str]]:
    """Вид записи и её поля; упорядоченный список ключей сверяется с закрытым списком вида."""
    record = RECORD.fullmatch(message)
    if record is None:
        raise AssertionError(f"not a triage.llm record: {message!r}")
    kind = record["kind"]
    pairs = PAIR.findall(record["pairs"])
    keys = tuple(key for key, _ in pairs)
    if keys != KEYS.get(kind):
        raise AssertionError(f"keys of {kind!r}: {keys} != closed list {KEYS.get(kind)}")
    return kind, dict(pairs)


def llm_values(records: list[logging.LogRecord], *keys: str) -> list[tuple[str, str, dict[str, str]]]:
    """Записи `triage.llm`: уровень, вид и значения `keys`, которые есть у вида; каждая запись — через `fields`."""
    result = []
    for record in records:
        if record.name == "triage.llm":
            kind, values = fields(record.getMessage())
            result.append((record.levelname, kind, {key: values[key] for key in keys if key in values}))
    return result
