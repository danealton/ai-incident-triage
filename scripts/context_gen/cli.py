"""CLI генератора: перегенерировать context/ или проверить, что он актуален."""

from pathlib import Path

from context_gen.documents import render_documents
from context_gen.extract import extract_project

CONTEXT_DIR = "context"


def run(root: Path, check: bool) -> tuple[int, list[str]]:
    context = root / CONTEXT_DIR
    context.mkdir(exist_ok=True)
    for filename, text in render_documents(extract_project(root)).items():
        (context / filename).write_text(text)
    return 0, []
