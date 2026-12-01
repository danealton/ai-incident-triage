"""CLI генератора: перегенерировать или проверить context/ и ссылки в документах агента."""

import sys
from pathlib import Path

from context_gen.checks import dead_references, missing_hand_written
from context_gen.documents import render_documents
from context_gen.extract import extract_project

CONTEXT_DIR = "context"
ROOT = Path(__file__).resolve().parents[2]


def run(root: Path, check: bool) -> tuple[int, list[str]]:
    context = root / CONTEXT_DIR
    documents = render_documents(extract_project(root))
    if check:
        problems = [
            f"{CONTEXT_DIR}/{filename} устарел — запустите make docs"
            for filename, text in documents.items()
            if _read_if_exists(context / filename) != text
        ]
    else:
        context.mkdir(exist_ok=True)
        for filename, text in documents.items():
            (context / filename).write_text(text)
        problems = []

    problems += missing_hand_written(root) + dead_references(root)
    return (1 if problems else 0), problems


def _read_if_exists(path: Path) -> str | None:
    return path.read_text() if path.exists() else None


def main(argv: list[str], root: Path = ROOT) -> int:
    check = "--check" in argv
    code, problems = run(root, check)
    for problem in problems:
        print(problem, file=sys.stderr)
    if code == 0:
        print(f"{CONTEXT_DIR}/ актуален" if check else f"{CONTEXT_DIR}/ перегенерирован")
    return code
