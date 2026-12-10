"""Разбор .pip-audit-ignore в аргументы --ignore-vuln; запуск — make audit."""

import re
import sys
from datetime import date
from pathlib import Path

# ID из шаблона, а не любой токен: строки файла становятся аргументами pip-audit.
ENTRY = re.compile(
    r"(?P<id>[A-Z]+-[0-9A-Za-z-]+) +# *[^;\s][^;]*; пересмотр до (?P<review>\d{4}-\d{2}-\d{2})"
)
FORMAT = "формат — ID  # причина; пересмотр до ГГГГ-ММ-ДД"


def problems(text: str, today: date) -> list[str]:
    found = []
    for number, line in _entries(text):
        match = ENTRY.fullmatch(line)
        review = _review_date(match)
        if match is None or review is None:
            found.append(f"строка {number}: {FORMAT}")
        elif review < today:
            found.append(f"строка {number}: срок пересмотра {match['id']} истёк {review}")
    return found


def vuln_ids(text: str) -> list[str]:
    matches = (ENTRY.fullmatch(line) for _, line in _entries(text))
    return [match["id"] for match in matches if match]


def main(argv: list[str]) -> int:
    text = Path(argv[0]).read_text()
    found = problems(text, date.today())
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    ids = vuln_ids(text)
    if ids:
        print(" ".join(f"--ignore-vuln {vuln_id}" for vuln_id in ids))
    return 0


def _entries(text: str) -> list[tuple[int, str]]:
    lines = enumerate(text.splitlines(), start=1)
    return [(number, line) for number, line in lines if line and not line.startswith("#")]


def _review_date(match: re.Match[str] | None) -> date | None:
    if match is None:
        return None
    try:
        return date.fromisoformat(match["review"])
    except ValueError:  # 2027-13-01 проходит шаблон, но не календарь
        return None
