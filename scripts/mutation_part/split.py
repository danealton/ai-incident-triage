"""Деление непроверенных мутантов базы cosmic-ray на равные части; запуск — make cosmic-ray."""

import sqlite3
from contextlib import closing
from pathlib import Path

# job_id случаен в каждом init: порядок, одинаковый у всех частей, даёт только место мутанта.
PENDING = """
    SELECT job_id FROM mutation_specs WHERE job_id NOT IN (SELECT job_id FROM work_results)
    ORDER BY module_path, operator_name, occurrence
"""
DELETE = ("DELETE FROM mutation_specs WHERE job_id = ?", "DELETE FROM work_items WHERE job_id = ?")


def split(session: Path, index: int, total: int) -> tuple[int, int]:
    """Удаляет из базы чужих непроверенных мутантов. Возвращает число своих и число всех."""
    # mode=rw: обычный connect создал бы пустую базу на месте отсутствующей.
    uri = f"{session.absolute().as_uri()}?mode=rw"
    with closing(sqlite3.connect(uri, uri=True)) as connection, connection:  # pragma: no mutate — в этой сборке SQLite URI включён и без флага
        pending = connection.execute(PENDING).fetchall()
        foreign = [job for position, job in enumerate(pending) if position % total != index]
        for statement in DELETE:
            connection.executemany(statement, foreign)
    return len(pending) - len(foreign), len(pending)


def main(argv: list[str]) -> int:
    session, index, total = Path(argv[0]), int(argv[1]), int(argv[2])
    own, everything = split(session, index, total)
    print(f"cosmic-ray: часть {index + 1} из {total}, мутантов {own} из {everything}")
    return 0
