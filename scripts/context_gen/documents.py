"""Документы context/: каждый рендерит markdown из фактов."""

from typing import Protocol

from context_gen.facts import FunctionFacts, ModuleFacts, ProjectFacts

HEADER = (
    "<!-- Сгенерировано scripts/context_gen — не править руками, "
    "обновлять через `make docs` -->"
)
MIN_HUB_IMPORTERS = 2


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


class DependenciesDocument:
    filename = "dependencies.md"

    def render(self, facts: ProjectFacts) -> str:
        names = [module.name for module in facts.modules]
        importer_counts = {name: len(facts.importers(name)) for name in names}
        entrypoints = [name for name in names if importer_counts[name] == 0]
        hubs = sorted(
            (name for name in names if importer_counts[name] >= MIN_HUB_IMPORTERS),
            key=lambda name: (-importer_counts[name], name),
        )
        lines = [
            "# Зависимости",
            "",
            HEADER,
            "",
            "## Внутренний граф импортов",
            "",
            "```mermaid",
            "graph LR",
            *(f'    {_node_id(name)}["{name}"]' for name in names),
        ]
        for name in names:
            lines += [
                f"    {_node_id(name)} --> {_node_id(dependency)}"
                for dependency in facts.internal_imports(name)
            ]
        hub_list = ", ".join(f"`{name}` ({importer_counts[name]})" for name in hubs)
        lines += [
            "```",
            "",
            "- **Точки входа** (не импортируются внутри пакета): "
            + _code_list(tuple(entrypoints)),
            f"- **Хабы** (импортируются ≥ {MIN_HUB_IMPORTERS} модулями): {hub_list or '—'}",
            "",
            "## Сторонние пакеты",
            "",
            "Из `pyproject.toml`; версии — из `uv.lock`.",
            "",
            "| Пакет | Группа | Ограничение | Версия | Где используется |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for package in facts.packages:
            lines.append(
                f"| `{package.name}` | {package.group} | `{_cell(package.constraint)}` "
                f"| {package.version} | {_package_usage(facts, package.name)} |"
            )
        lines += ["", "## Импортируются, но не объявлены в `pyproject.toml`", ""]
        undeclared = facts.undeclared_imports()
        lines += [f"- `{name}` — в {_code_list(paths)}" for name, paths in undeclared.items()]
        lines += [] if undeclared else ["Нет."]
        return "\n".join(lines) + "\n"


def _package_usage(facts: ProjectFacts, package: str) -> str:
    users = facts.package_users(package)
    if users:
        return _code_list(users)
    if package in facts.cli_tools:
        return "CLI в `Makefile`"
    return "напрямую не импортируется"


def _node_id(module_name: str) -> str:
    """Идентификатор узла mermaid: точки в нём недопустимы."""
    return module_name.replace(".", "_")


class IndexDocument:
    filename = "index.md"

    def render(self, facts: ProjectFacts) -> str:
        test_functions = [
            function
            for test_file in facts.tests
            for _, function in _qualified_functions(test_file)
            if function.name.startswith("test_")
        ]
        return "\n".join(
            [
                "# Контекст кодовой базы",
                "",
                HEADER,
                "",
                "## Навигация",
                "",
                "1. [Архитектура](architecture.md) — слои, путь запроса (вручную)",
                "2. [Каталог модулей](modules.md) — назначение и связи модулей",
                "3. [Сигнатуры](signatures.md) — классы с полями, функции, маршруты",
                "4. [Зависимости](dependencies.md) — граф импортов, сторонние пакеты",
                "5. [Конвенции](conventions.md) — ошибки, тесты, документация (вручную)",
                "",
                "## Быстрые факты",
                "",
                f"- Python: `{facts.python}`",
                f"- Модулей в `{facts.package_dir}`: {len(facts.modules)}",
                f"- Тестовых файлов: {len(facts.tests)}, тест-функций: {len(test_functions)}",
                "- Проверка: `make check`; обновить context/: `make docs`",
            ]
        ) + "\n"


DOCUMENTS: tuple[Document, ...] = (
    IndexDocument(),
    ModulesDocument(),
    SignaturesDocument(),
    DependenciesDocument(),
)


def render_documents(facts: ProjectFacts) -> dict[str, str]:
    return {document.filename: document.render(facts) for document in DOCUMENTS}
