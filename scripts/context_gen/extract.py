"""Сбор фактов о проекте: исходники, pyproject.toml, uv.lock, Makefile."""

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
UV_RUN_COMMAND = re.compile(r"uv run ([\w-]+)")
REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9._-]+")


def extract_project(root: Path) -> ProjectFacts:
    pyproject = _toml(root / "pyproject.toml")  # pragma: no mutate — смена регистра имени неотличима на ФС macOS
    project = pyproject.get("project", {})
    makefile_tools = frozenset(UV_RUN_COMMAND.findall(_read_or_empty(root / "Makefile")))  # pragma: no mutate — смена регистра имени неотличима на ФС macOS
    return ProjectFacts(
        modules=_modules(root, root / PACKAGE_DIR, source_root=root / SOURCE_ROOT),
        tests=_modules(root, root / TESTS_DIR, source_root=root),
        packages=_packages(root, project, pyproject.get("dependency-groups", {})),
        makefile_tools=makefile_tools,
        requires_python=project.get("requires-python", "—"),
        package_dir=PACKAGE_DIR,
    )


def _modules(root: Path, directory: Path, source_root: Path) -> tuple[ModuleFacts, ...]:
    paths = sorted(directory.rglob("*.py"))
    return tuple(_module(root, path, source_root) for path in paths)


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
    """Публичные присваивания имени: `name: тип = значение`; у `a = b = 1` — первое имя."""
    rendered = []
    for node in body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value = node.target.id, node.value
            text = f"{name}: {ast.unparse(node.annotation)}"
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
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
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _is_public(node.name)
    )


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix}{node.name}({ast.unparse(node.args)}){returns}"


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name == "__init__"


def _imported_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # `from пакет import модуль`: имя может быть подмодулем. Лишние имена
            # (классы, функции) отсеиваются сверкой со списком модулей пакета.
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return frozenset(names)


def _dotted_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _packages(
    root: Path, project: dict[str, Any], dependency_groups: dict[str, list[Any]]
) -> tuple[PackageFacts, ...]:
    locked_versions = {
        package["name"]: package.get("version", "—")
        for package in _toml(root / "uv.lock").get("package", [])  # pragma: no mutate — смена регистра имени неотличима на ФС macOS
    }
    groups = [("runtime", project.get("dependencies", [])), *dependency_groups.items()]
    packages = []
    for group, requirements in groups:
        for requirement in requirements:
            if not isinstance(requirement, str):  # {include-group = "…"} из PEP 735 — ссылка на группу, не пакет
                continue
            name_match = REQUIREMENT_NAME.match(requirement)
            if name_match is None:
                raise ValueError(f"не удалось выделить имя пакета: {requirement}")
            name = name_match.group()
            packages.append(
                PackageFacts(
                    name=name,
                    group=group,
                    constraint=requirement[name_match.end() :].strip() or "—",
                    version=locked_versions.get(name, "—"),
                )
            )
    return tuple(packages)


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(_read_or_empty(path))


def _read_or_empty(path: Path) -> str:
    return path.read_text() if path.exists() else ""
