"""Правила формата сообщения коммита; запуск — хук commit-msg."""

import sys
from pathlib import Path

MAX_LINE = 72
BULLET = "- "
CONTINUATION = "  "
# Строка, после которой git (commit -v) дописывает дифф; ниже не проверяем.
SCISSORS = "# ------------------------ >8 ------------------------"


def problems(message: str) -> list[str]:
    lines = message.split(SCISSORS)[0].splitlines()
    found = _subject_problems(lines[0] if lines else "")
    if len(lines) > 1 and lines[1]:
        found.append("строка 2: после заголовка нужна пустая строка")
    return found + _body_problems(lines)


def _subject_problems(subject: str) -> list[str]:
    if not subject.strip():
        return ["строка 1: пустой заголовок"]
    if len(subject) > MAX_LINE:
        return [f"строка 1: заголовок {len(subject)} символов, максимум {MAX_LINE}"]
    return []


def _body_problems(lines: list[str]) -> list[str]:
    found = []
    seen_bullet = False  # pragma: no mutate — None ложно так же, мутант эквивалентен
    for number, line in enumerate(lines[2:], start=3):
        if not line or line.startswith("#"):  # комментарии git удаляет сам
            continue
        if line.startswith(BULLET):
            seen_bullet = True
        elif not (seen_bullet and line.startswith(CONTINUATION)):
            found.append(
                f"строка {number}: тело — пункты «{BULLET}» и продолжения с отступом"
            )
        if len(line) > MAX_LINE:
            found.append(f"строка {number}: {len(line)} символов, максимум {MAX_LINE}")
    return found


def main(argv: list[str]) -> int:
    found = problems(Path(argv[0]).read_text())
    for problem in found:
        print(problem, file=sys.stderr)
    return 1 if found else 0
