"""Факты о кодовой базе — единственный вход для документов context/."""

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


@dataclass(frozen=True)
class PackageFacts:
    name: str
    group: str
    constraint: str
    version: str


@dataclass(frozen=True)
class ProjectFacts:
    modules: tuple[ModuleFacts, ...]
    tests: tuple[ModuleFacts, ...] = ()
    packages: tuple[PackageFacts, ...] = ()
    cli_tools: frozenset[str] = frozenset()

    def package_users(self, package: str) -> tuple[str, ...]:
        raise NotImplementedError

    def undeclared_imports(self) -> dict[str, tuple[str, ...]]:
        raise NotImplementedError

    def internal_imports(self, name: str) -> tuple[str, ...]:
        """Модули пакета, которые импортирует модуль `name`."""
        module = next(m for m in self.modules if m.name == name)
        return tuple(sorted(module.imports & self._module_names - {name}))

    def importers(self, name: str) -> tuple[str, ...]:
        """Модули пакета, которые импортируют модуль `name`."""
        return tuple(m.name for m in self.modules if m.name != name and name in m.imports)

    def tests_importing(self, name: str) -> tuple[str, ...]:
        """Имена тестовых файлов, которые импортируют модуль `name`."""
        return tuple(Path(t.path).name for t in self.tests if name in t.imports)

    @property
    def _module_names(self) -> frozenset[str]:
        return frozenset(m.name for m in self.modules)
