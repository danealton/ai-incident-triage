"""Сбор фактов о проекте из исходников."""

import ast
from pathlib import Path

from context_gen.facts import ModuleFacts, ProjectFacts

PACKAGE_DIR = "src/triage"
SOURCE_ROOT = "src"
TESTS_DIR = "tests"


def extract_project(root: Path) -> ProjectFacts:
    return ProjectFacts(
        modules=_modules(root, PACKAGE_DIR, source_root=SOURCE_ROOT),
        tests=_modules(root, TESTS_DIR, source_root="."),
    )


def _modules(root: Path, directory: str, source_root: str) -> tuple[ModuleFacts, ...]:
    paths = sorted((root / directory).rglob("*.py"))
    return tuple(_module(root, path, root / source_root) for path in paths)


def _module(root: Path, path: Path, source_root: Path) -> ModuleFacts:
    tree = ast.parse(path.read_text())
    docstring = ast.get_docstring(tree) or ""
    return ModuleFacts(
        name=_dotted_name(path.relative_to(source_root)),
        path=path.relative_to(root).as_posix(),
        summary=docstring.strip().split("\n")[0] or "—",
        imports=_imported_names(tree),
    )


def _imported_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module)
    return frozenset(names)


def _dotted_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)
