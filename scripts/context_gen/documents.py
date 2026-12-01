"""Документы context/: каждый рендерит markdown из фактов."""

from typing import Protocol

from context_gen.facts import FunctionFacts, ModuleFacts, ProjectFacts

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


class SignaturesDocument:
    filename = "signatures.md"

    def render(self, facts: ProjectFacts) -> str:
        lines = ["# Сигнатуры", "", HEADER]
        for module in facts.modules:
            lines += ["", f"## `{module.name}` — [{module.path}](../{module.path})"]
            lines += _objects(module)
            lines += _classes(module)
            lines += _functions_table(_qualified_functions(module))
        return "\n".join(lines) + "\n"


def _objects(module: ModuleFacts) -> list[str]:
    if not module.objects:
        return []
    return ["", "### Объекты модуля", "", *(f"- `{text}`" for text in module.objects)]


def _classes(module: ModuleFacts) -> list[str]:
    if not module.classes:
        return []
    lines = ["", "### Классы", ""]
    for cls in module.classes:
        summary = f" — {cls.summary}" if cls.summary else ""
        lines.append(f"- **`{cls.header}`** (L{cls.line}){summary}")
        lines += [f"  - `{member}`" for member in cls.members]
    return lines


def _qualified_functions(module: ModuleFacts) -> list[tuple[str, FunctionFacts]]:
    functions = [(function.name, function) for function in module.functions]
    for cls in module.classes:
        functions += [(f"{cls.name}.{method.name}", method) for method in cls.methods]
    return functions


def _functions_table(functions: list[tuple[str, FunctionFacts]]) -> list[str]:
    if not functions:
        return []
    lines = [
        "",
        "### Функции и методы",
        "",
        "| Символ | Сигнатура | Декораторы | Строка |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for name, function in functions:
        decorators = ", ".join(f"`@{_cell(d)}`" for d in function.decorators) or "—"
        lines.append(
            f"| `{name}` | `{_cell(function.signature)}` | {decorators} | L{function.line} |"
        )
    return lines


def _cell(text: str) -> str:
    """Текст, безопасный внутри ячейки markdown-таблицы."""
    return text.replace("|", "\\|")


DOCUMENTS: tuple[Document, ...] = (ModulesDocument(), SignaturesDocument())


def render_documents(facts: ProjectFacts) -> dict[str, str]:
    return {document.filename: document.render(facts) for document in DOCUMENTS}
