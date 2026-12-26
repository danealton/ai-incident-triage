"""Файл индекса: версия формата, запрос метки и открытие на чтение."""

import sqlite3
from contextlib import closing
from pathlib import Path

FORMAT = 1  # схема таблиц и вид вектора; сменились — поднять
LABEL = "SELECT tenant, model, format FROM meta"


def open_index(path: Path) -> closing[sqlite3.Connection]:
    """Соединение только на чтение: файла нет — ошибка, а не новая база; журнал прерванной записи не применяется."""
    uri = f"{path.absolute().as_uri()}?mode=ro"
    return closing(sqlite3.connect(uri, uri=True))  # pragma: no mutate — в этой сборке SQLite URI включён и без флага
