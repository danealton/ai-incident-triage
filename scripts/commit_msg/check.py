"""Правила формата сообщения коммита; запуск — хук commit-msg."""

import re
import sys
from itertools import dropwhile, takewhile
from pathlib import Path

MAX_LINE = 72
BULLET = "- "
CONTINUATION = "  "
# Строка, после которой git (commit -v) дописывает дифф; ниже не проверяем.
SCISSORS = "# ------------------------ >8 ------------------------"
# Строки, которые пишет сам git: заголовки merge, revert, fixup; тело git revert
# (у merge-коммита — две строки) и трейлеры (Co-authored-by: …).
GIT_SUBJECTS = ("Merge ", 'Revert "', "fixup! ", "squash! ", "amend! ")
REVERT = re.compile(
    r"This reverts commit [0-9a-f]{40}(\.|, reversing)|changes made to [0-9a-f]{40}\."
)
TRAILER = re.compile(r"[A-Za-z0-9-]+: \S")


def problems(message: str) -> list[str]:
    lines = message.split(SCISSORS)[0].splitlines()
    found = _subject_problems(lines[0] if lines else "")
    if len(lines) > 1 and lines[1]:
        found.append("строка 2: после заголовка нужна пустая строка")
    return found + _body_problems(lines)


def _subject_problems(subject: str) -> list[str]:
    if not subject.strip():
        return ["строка 1: пустой заголовок"]
    if len(subject) > MAX_LINE and not subject.startswith(GIT_SUBJECTS):
        return [f"строка 1: длина заголовка {len(subject)}, максимум {MAX_LINE}"]
    return []


def _body_problems(lines: list[str]) -> list[str]:
    # комментарии git удаляет сам
    body = [(n, line) for n, line in enumerate(lines[2:], start=3) if not line.startswith("#")]
    trailers = _final_trailers(body)
    found = []
    seen_bullet = False  # pragma: no mutate — None ложно так же, мутант эквивалентен
    for number, line in body:
        if not line:
            continue
        if line.startswith(BULLET):
            seen_bullet = True
        elif not (
            (seen_bullet and line.startswith(CONTINUATION))
            or number in trailers
            or REVERT.fullmatch(line)
        ):
            found.append(
                f"строка {number}: тело — пункты «{BULLET}» и продолжения с отступом"
            )
        if len(line) > MAX_LINE:
            found.append(f"строка {number}: длина {len(line)}, максимум {MAX_LINE}")
    return found


def _final_trailers(body: list[tuple[int, str]]) -> set[int]:
    """Номера строк последнего абзаца, если в нём только трейлеры."""
    from_end = dropwhile(lambda item: not item[1], reversed(body))
    paragraph = list(takewhile(lambda item: item[1], from_end))
    if all(TRAILER.match(line) for _, line in paragraph):
        return {number for number, _ in paragraph}
    return set()


def main(argv: list[str]) -> int:
    found = problems(Path(argv[0]).read_text())
    for problem in found:
        print(problem, file=sys.stderr)
    return 1 if found else 0
