"""Записи `triage.llm` (спека 04, раздел 2.3): вид записи и поля, закрытый список ключей каждого вида."""

import logging
import re

# Закрытый список (спека 2.3): ключи каждого вида записи в порядке вывода; всё не названное запрещено.
# Вид и фаза: у фазы инструментов — номер раунда, у ответа — номер попытки, у агента — номер шага; у `rejected` вызова нет — нет и фазы.
CALLED = ("finish_reason", "latency_ms", "input_tokens", "output_tokens")
KEYS: dict[tuple[str, str | None], tuple[str, ...]] = {
    ("llm call", "tools"): ("incident_id", "model", "phase", "round", *CALLED),
    ("llm call", "answer"): ("incident_id", "model", "phase", "attempt", *CALLED),
    ("llm call", "agent"): ("incident_id", "model", "phase", "step", *CALLED),
    ("llm call failed", "tools"): ("incident_id", "model", "phase", "round", "error", "latency_ms"),
    ("llm call failed", "answer"): ("incident_id", "model", "phase", "attempt", "error", "latency_ms"),
    ("llm call failed", "agent"): ("incident_id", "model", "phase", "step", "error", "latency_ms"),
    ("llm call rejected", None): ("incident_id", "model", "error"),
}
# Вид — текст до первого `key=`; значение — до следующего ` key=`: в `error` бывают пробелы.
RECORD = re.compile(r"(?P<kind>.*?) (?P<pairs>\w+=.*)", flags=re.DOTALL)
PAIR = re.compile(r"(\w+)=(.*?)(?= \w+=|$)", flags=re.DOTALL)


def fields(message: str) -> tuple[str, dict[str, str]]:
    """Вид записи и её поля; упорядоченный список ключей сверяется с закрытым списком вида и фазы."""
    record = RECORD.fullmatch(message)
    if record is None:
        raise AssertionError(f"not a triage.llm record: {message!r}")
    kind = record["kind"]
    pairs = PAIR.findall(record["pairs"])
    keys = tuple(key for key, _ in pairs)
    expected = KEYS.get((kind, dict(pairs).get("phase")))
    if expected and keys[:1] == ("chunk_ids",) and not {"round", "step"} & set(expected):
        # Вызов для базы знаний (спека 06, раздел 8): те же поля, но вместо инцидента — фрагменты; инструментов нет.
        expected = ("chunk_ids", *expected[1:])
    if keys != expected:
        raise AssertionError(f"keys of {kind!r}: {keys} != closed list {expected}")
    return kind, dict(pairs)


def llm_values(
    records: list[logging.LogRecord], *keys: str, phase: str = "answer"
) -> list[tuple[str, str, dict[str, str]]]:
    """Записи `triage.llm` фазы `phase` и `rejected`: уровень, вид и значения `keys`, которые есть у вида.

    Каждая запись, в том числе другой фазы, проходит через `fields`.
    """
    result = []
    for record in records:
        if record.name == "triage.llm":
            kind, values = fields(record.getMessage())
            if values.get("phase", phase) == phase:
                result.append((record.levelname, kind, {key: values[key] for key in keys if key in values}))
    return result
