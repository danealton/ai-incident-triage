"""Сверка исходов в базе cosmic-ray: всё, что не убито тестами и не пропущено по pragma, — проблема; запуск — make mutants."""

from pathlib import Path


def read(session: Path) -> list[str]:
    raise NotImplementedError


def problems(jobs: list[str]) -> list[str]:
    raise NotImplementedError
