"""Сбор фактов о проекте из исходников."""

import ast
from pathlib import Path

from context_gen.facts import ModuleFacts, ProjectFacts

PACKAGE_DIR = "src/triage"
SOURCE_ROOT = "src"


def extract_project(root: Path) -> ProjectFacts:
    paths = sorted((root / PACKAGE_DIR).rglob("*.py"))
    return ProjectFacts(modules=tuple(_module(root, path) for path in paths))


def _module(root: Path, path: Path) -> ModuleFacts:
    tree = ast.parse(path.read_text())
    docstring = ast.get_docstring(tree) or ""
    return ModuleFacts(
        name=_dotted_name(path.relative_to(root / SOURCE_ROOT)),
        path=path.relative_to(root).as_posix(),
        summary=docstring.strip().split("\n")[0] or "—",
    )


def _dotted_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)
