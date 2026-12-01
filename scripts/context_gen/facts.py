"""Факты о кодовой базе — единственный вход для документов context/."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleFacts:
    name: str
    path: str
    summary: str


@dataclass(frozen=True)
class ProjectFacts:
    modules: tuple[ModuleFacts, ...]
