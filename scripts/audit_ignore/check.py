"""Разбор .pip-audit-ignore в аргументы --ignore-vuln; запуск — make audit."""

from datetime import date


def problems(text: str, today: date) -> list[str]:
    raise NotImplementedError


def vuln_ids(text: str) -> list[str]:
    raise NotImplementedError


def main(argv: list[str]) -> int:
    raise NotImplementedError
