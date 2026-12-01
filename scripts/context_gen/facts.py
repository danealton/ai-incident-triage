"""Факты о кодовой базе — единственный вход для документов context/."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleFacts:
    name: str
    path: str
    summary: str
    imports: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ProjectFacts:
    modules: tuple[ModuleFacts, ...]
    tests: tuple[ModuleFacts, ...] = ()

    def internal_imports(self, name: str) -> tuple[str, ...]:
        raise NotImplementedError

    def importers(self, name: str) -> tuple[str, ...]:
        raise NotImplementedError

    def tests_importing(self, name: str) -> tuple[str, ...]:
        raise NotImplementedError
