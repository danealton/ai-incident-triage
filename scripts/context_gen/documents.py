"""Документы context/: каждый рендерит markdown из фактов."""

from typing import Protocol

from context_gen.facts import ProjectFacts

HEADER = (
    "<!-- Сгенерировано scripts/context_gen — не править руками, "
    "обновлять через `make docs` -->"
)


class Document(Protocol):
    filename: str

    def render(self, facts: ProjectFacts) -> str: ...


class ModulesDocument:
    filename = "modules.md"

    def render(self, facts: ProjectFacts) -> str:
        lines = [
            "# Каталог модулей",
            "",
            HEADER,
            "",
            "| Модуль | Назначение | Импортирует | Используется в | Тесты |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for module in facts.modules:
            lines.append(
                f"| [`{module.name}`](../{module.path}) | {module.summary} "
                f"| {_code_list(facts.internal_imports(module.name))} "
                f"| {_code_list(facts.importers(module.name))} "
                f"| {_code_list(facts.tests_importing(module.name))} |"
            )
        return "\n".join(lines) + "\n"


def _code_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"`{name}`" for name in names) or "—"


DOCUMENTS: tuple[Document, ...] = (ModulesDocument(),)


def render_documents(facts: ProjectFacts) -> dict[str, str]:
    return {document.filename: document.render(facts) for document in DOCUMENTS}
