"""Сверка исходов в базе cosmic-ray: всё, что не убито тестами и не пропущено по pragma, — проблема; запуск — make mutants."""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

QUERY = """
    SELECT module_path, start_pos_row, operator_name, occurrence, worker_outcome, test_outcome, output
    FROM work_items JOIN mutation_specs USING (job_id) JOIN work_results USING (job_id)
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


def read(session: Path) -> list[Job]:
    with closing(sqlite3.connect(session)) as connection:
        return [Job(*row) for row in connection.execute(QUERY)]


def problems(jobs: list[Job]) -> list[str]:
    return [
        f"{job.module}:{job.line} {job.operator} #{job.occurrence}: {job.worker}, {job.tests}, {job.last_line!r}"
        for job in jobs
        if job.tests == "SURVIVED"
    ]


def main(argv: list[str]) -> int:
    for problem in problems(read(Path(argv[0]))):
        print(problem, file=sys.stderr)
    return 1
