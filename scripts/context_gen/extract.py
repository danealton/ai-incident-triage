"""Сбор фактов о проекте из исходников."""

import ast
import re
import tomllib
from pathlib import Path
from typing import Any

from context_gen.facts import (
    ClassFacts,
    FunctionFacts,
    ModuleFacts,
    PackageFacts,
    ProjectFacts,
)

MAX_INLINE_VALUE = 80
PACKAGE_DIR = "src/triage"
SOURCE_ROOT = "src"
TESTS_DIR = "tests"


def extract_project(root: Path) -> ProjectFacts:
    pyproject = _toml(root / "pyproject.toml")
    return ProjectFacts(
        modules=_modules(root, PACKAGE_DIR, source_root=SOURCE_ROOT),
        tests=_modules(root, TESTS_DIR, source_root="."),
        packages=_packages(root, pyproject),
        cli_tools=frozenset(re.findall(r"uv run ([\w-]+)", _read(root / "Makefile"))),
        python=pyproject.get("project", {}).get("requires-python", "—"),
        package_dir=PACKAGE_DIR,
    )


def _packages(root: Path, pyproject: dict[str, Any]) -> tuple[PackageFacts, ...]:
    locked = {
        package["name"]: package.get("version", "—")
        for package in _toml(root / "uv.lock").get("package", [])
    }
    groups = [("runtime", pyproject.get("project", {}).get("dependencies", []))]
    groups += list(pyproject.get("dependency-groups", {}).items())
    packages = []
    for group, requirements in groups:
        for requirement in requirements:
            if not isinstance(requirement, str):  # {include-group = ...}
                continue
            name = re.match(r"[A-Za-z0-9._-]+", requirement)
            assert name, requirement
            packages.append(
                PackageFacts(
                    name=name.group(),
                    group=group,
                    constraint=requirement[name.end() :].strip() or "—",
                    version=locked.get(name.group(), "—"),
                )
            )
    return tuple(packages)


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(_read(path))


def _read(path: Path) -> str:
    return path.read_text() if path.exists() else ""


def _modules(root: Path, directory: str, source_root: str) -> tuple[ModuleFacts, ...]:
    paths = sorted((root / directory).rglob("*.py"))
    return tuple(_module(root, path, root / source_root) for path in paths)


def _module(root: Path, path: Path, source_root: Path) -> ModuleFacts:
    tree = ast.parse(path.read_text())
    return ModuleFacts(
        name=_dotted_name(path.relative_to(source_root)),
        path=path.relative_to(root).as_posix(),
        summary=_summary(tree) or "—",
        imports=_imported_names(tree),
        functions=_functions(tree.body),
        classes=tuple(
            _class(node)
            for node in tree.body
            if isinstance(node, ast.ClassDef) and _is_public(node.name)
        ),
        objects=_assignments(tree.body),
    )


def _summary(node: ast.Module | ast.ClassDef) -> str:
    docstring = ast.get_docstring(node) or ""
    return docstring.strip().split("\n")[0]


def _class(node: ast.ClassDef) -> ClassFacts:
    bases = ", ".join(ast.unparse(base) for base in node.bases)
    return ClassFacts(
        name=node.name,
        header=f"class {node.name}({bases})" if bases else f"class {node.name}",
        summary=_summary(node),
        line=node.lineno,
        members=_assignments(node.body),
        methods=_functions(node.body),
    )


def _assignments(body: list[ast.stmt]) -> tuple[str, ...]:
    """Публичные присваивания одному имени: `name: тип = значение`."""
    rendered = []
    for node in body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value = node.target.id, node.value
            text = f"{name}: {ast.unparse(node.annotation)}"
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            name, value = node.targets[0].id, node.value
            text = name
        else:
            continue
        if not _is_public(name):
            continue
        if value is not None:
            source = ast.unparse(value)
            text += f" = {source}" if len(source) <= MAX_INLINE_VALUE else " = …"
        rendered.append(text)
    return tuple(rendered)


def _functions(body: list[ast.stmt]) -> tuple[FunctionFacts, ...]:
    return tuple(
        FunctionFacts(
            name=node.name,
            signature=_signature(node),
            decorators=tuple(ast.unparse(d) for d in node.decorator_list),
            line=node.lineno,
        )
        for node in body
        if isinstance(node, ast.FunctionDef) and _is_public(node.name)
    )


def _signature(node: ast.FunctionDef) -> str:
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{node.name}({ast.unparse(node.args)}){returns}"


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name == "__init__"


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
