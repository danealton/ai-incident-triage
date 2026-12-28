"""Сверка исходов в базе cosmic-ray: всё, что не убито тестами и не пропущено по pragma, — проблема; запуск — make cosmic-ray."""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

# Код возврата pytest дописывает test-command из cosmic-ray.toml: 1 — упал тест или сбор, 4 — ошибка импорта в conftest.
# Метки нет у таймаута и у сбоя uv, другой код — у сбоя самого запуска: cosmic-ray и их считает убитыми.
KILLED_BY_TESTS = {"pytest exit 1", "pytest exit 4"}
# LEFT JOIN: задание без результата или без описания мутации — тоже проблема, а не пустое место.
QUERY = """
    SELECT module_path, start_pos_row, operator_name, occurrence, worker_outcome, test_outcome, output
    FROM work_items LEFT JOIN mutation_specs USING (job_id) LEFT JOIN work_results USING (job_id)
    ORDER BY module_path, start_pos_row, operator_name, occurrence
"""


class Job(NamedTuple):
    module: str | None
    line: int | None
    operator: str | None
    occurrence: int | None
    worker: str | None
    tests: str | None
    output: str | None

    @property
    def last_line(self) -> str:
        return ((self.output or "").splitlines() or [""])[-1]

    @property
    def killed(self) -> bool:
        return (self.worker, self.tests) == ("NORMAL", "KILLED") and self.last_line in KILLED_BY_TESTS

    @property
    def skipped_by_pragma(self) -> bool:
        # Остальные фильтры cosmic-ray пишут в output свою причину.
        return self.worker == "SKIPPED" and self.output is None


def read(session: Path) -> list[Job]:
    # mode=ro: обычный connect создал бы пустую базу на месте отсутствующей.
    uri = f"{session.absolute().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:  # pragma: no mutate — в этой сборке SQLite URI включён и без флага
        return [Job(*row) for row in connection.execute(QUERY)]


def problems(jobs: list[Job]) -> list[str]:
    found = [
        f"{job.module}:{job.line} {job.operator} #{job.occurrence}: {job.worker}, {job.tests}, {job.last_line!r}"
        for job in jobs
        if not (job.killed or job.skipped_by_pragma)
    ]
    if not found and not any(job.killed for job in jobs):
        return ["ни один мутант не убит"]
    return found


def main(argv: list[str]) -> int:
    jobs = read(Path(argv[0]))
    found = problems(jobs)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    killed = sum(job.killed for job in jobs)
    print(f"cosmic-ray: убито {killed}, пропущено по pragma {len(jobs) - killed}")
    return 0
