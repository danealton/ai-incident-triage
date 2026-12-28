"""Деление непроверенных мутантов базы cosmic-ray на равные части; запуск — make cosmic-ray."""

import sqlite3
from contextlib import closing
from pathlib import Path

# job_id случаен в каждом init: порядок, одинаковый у всех частей, даёт только место мутанта.
PENDING = "SELECT job_id FROM mutation_specs ORDER BY module_path, operator_name, occurrence"
DELETE = "DELETE FROM work_items WHERE job_id = ?"


def split(session: Path, index: int, total: int) -> None:
    """Удаляет из базы чужих непроверенных мутантов."""
    with closing(sqlite3.connect(session)) as connection, connection:
        pending = connection.execute(PENDING).fetchall()
        connection.executemany(DELETE, [job for position, job in enumerate(pending) if position % total != index])
