"""Факты о кодовой базе — единственный вход для документов context/."""

import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FunctionFacts:
    name: str
    signature: str
    decorators: tuple[str, ...]
    line: int


@dataclass(frozen=True)
class ClassFacts:
    name: str
    header: str = ""
    summary: str = ""
    line: int = 0
    members: tuple[str, ...] = ()
    methods: tuple[FunctionFacts, ...] = ()


@dataclass(frozen=True)
class ModuleFacts:
    name: str
    path: str
    summary: str
    imports: frozenset[str] = frozenset()
    functions: tuple[FunctionFacts, ...] = ()
    classes: tuple[ClassFacts, ...] = ()
    objects: tuple[str, ...] = ()

    @property
    def top_level_name(self) -> str:
        return self.name.split(".")[0]

    @property
    def top_level_imports(self) -> frozenset[str]:
        return frozenset(name.split(".")[0] for name in self.imports)


@dataclass(frozen=True)
class PackageFacts:
    name: str
    group: str
    constraint: str
    version: str


@dataclass(frozen=True)
class ProjectFacts:
    modules: tuple[ModuleFacts, ...]
    package_dir: str = ""
    tests: tuple[ModuleFacts, ...] = ()
    packages: tuple[PackageFacts, ...] = ()
    makefile_tools: frozenset[str] = frozenset()
    requires_python: str = "—"

    def internal_imports(self, name: str) -> tuple[str, ...]:
        """Модули пакета, которые импортирует модуль `name`."""
        module = next(m for m in self.modules if m.name == name)
        return tuple(sorted(module.imports & self._module_names))

    def importers(self, name: str) -> tuple[str, ...]:
        """Модули пакета, которые импортируют модуль `name`."""
        return tuple(m.name for m in self.modules if name in m.imports)

    def tests_importing(self, name: str) -> tuple[str, ...]:
        """Имена тестовых файлов, которые импортируют модуль `name` сами или через
        вспомогательный модуль из `tests/` (один уровень: `tests/apps.py`)."""
        helpers = {Path(t.path).stem for t in self.tests if name in t.imports}
        return tuple(
            sorted(Path(t.path).name for t in self.tests if name in t.imports or t.imports & helpers)
        )

    def package_users(self, package: str) -> tuple[str, ...]:
        """Файлы пакета и тестов, импортирующие дистрибутив `package`."""
        return self._importing_files(_import_name(package))

    def undeclared_imports(self) -> dict[str, tuple[str, ...]]:
        """Сторонние импорты, которых нет в pyproject.toml, → файлы с ними."""
        known = (
            {_import_name(package.name) for package in self.packages}
            | {module.top_level_name for module in self.modules}
            | set(sys.stdlib_module_names)
        )
        imported = {name for f in self._files for name in f.top_level_imports}
        return {name: self._importing_files(name) for name in sorted(imported - known)}

    @property
    def _module_names(self) -> frozenset[str]:
        return frozenset(m.name for m in self.modules)

    @property
    def _files(self) -> tuple[ModuleFacts, ...]:
        return self.modules + self.tests

    def _importing_files(self, top_level_name: str) -> tuple[str, ...]:
        return tuple(sorted(f.path for f in self._files if top_level_name in f.top_level_imports))


def _import_name(distribution: str) -> str:
    """Имя для import по имени дистрибутива — эвристика.

    `pydantic-settings` → `pydantic_settings`; `PyYAML` (`yaml`) так не сопоставить.
    """
    return distribution.lower().replace("-", "_")
