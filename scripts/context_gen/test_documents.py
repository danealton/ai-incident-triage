from context_gen.documents import render_documents
from context_gen.facts import (
    ClassFacts,
    FunctionFacts,
    ModuleFacts,
    PackageFacts,
    ProjectFacts,
)

# Литерал, а не GENERATED_MARKER: ожидание не должно повторять код.
MARKER = (
    "<!-- Сгенерировано scripts/context_gen — не править руками, "
    "обновлять через `make docs` -->"
)


def make_module(
    name: str,
    imports: tuple[str, ...] = (),
    path: str = "",
    summary: str = "",
    functions: tuple[FunctionFacts, ...] = (),
    classes: tuple[ClassFacts, ...] = (),
    objects: tuple[str, ...] = (),
) -> ModuleFacts:
    return ModuleFacts(
        name=name,
        path=path or f"src/{name.replace('.', '/')}.py",
        summary=summary or f"Назначение {name}.",
        imports=frozenset(imports),
        functions=functions,
        classes=classes,
        objects=objects,
    )


def make_function(
    name: str, signature: str = "", decorators: tuple[str, ...] = (), line: int = 1
) -> FunctionFacts:
    return FunctionFacts(
        name=name, signature=signature or f"{name}()", decorators=decorators, line=line
    )


class TestModulesDocument:
    def test_lists_imports_importers_and_tests(self) -> None:
        facts = ProjectFacts(
            modules=(
                make_module("triage.models"),
                make_module("triage.store", imports=("uuid", "triage.models")),
            ),
            tests=(
                make_module(
                    "tests.test_store", imports=("triage.store",), path="tests/test_store.py"
                ),
            ),
        )

        modules = render_documents(facts)["modules.md"]

        assert modules == (
            "# Каталог модулей\n"
            "\n"
            f"{MARKER}\n"
            "\n"
            "| Модуль | Назначение | Импортирует | Используется в | Тесты |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n"
            "| [`triage.models`](../src/triage/models.py) | Назначение triage.models. "
            "| — | `triage.store` | — |\n"
            "| [`triage.store`](../src/triage/store.py) | Назначение triage.store. "
            "| `triage.models` | — | `test_store.py` |\n"
        )

    def test_escapes_pipe_in_module_summary(self) -> None:
        io = make_module("triage.io", summary="Вход | выход.")

        modules = render_documents(ProjectFacts(modules=(io,)))["modules.md"]

        assert "| [`triage.io`](../src/triage/io.py) | Вход \\| выход. |" in modules


class TestSignaturesDocument:
    def test_renders_objects_classes_and_functions_of_module(self) -> None:
        get_incident = make_function(
            "get_incident",
            signature="get_incident(incident_id: str) -> Incident | None",
            decorators=("app.get('/incidents/{incident_id}')", "traced"),
            line=4,
        )
        add = make_function("add", signature="add(self, data: IncidentIn) -> Incident", line=14)
        store = ClassFacts(
            name="IncidentStore",
            header="class IncidentStore",
            summary="Хранилище.",
            line=10,
            members=("items: dict[str, Incident] = {}",),
            methods=(add,),
        )
        main = make_module(
            "triage.main",
            functions=(get_incident,),
            classes=(store,),
            objects=("app = FastAPI()",),
        )

        signatures = render_documents(ProjectFacts(modules=(main,)))["signatures.md"]

        assert signatures == (
            "# Сигнатуры\n"
            "\n"
            f"{MARKER}\n"
            "\n"
            "## `triage.main` — [src/triage/main.py](../src/triage/main.py)\n"
            "\n"
            "### Объекты модуля\n"
            "\n"
            "- `app = FastAPI()`\n"
            "\n"
            "### Классы\n"
            "\n"
            "- **`class IncidentStore`** (L10) — Хранилище.\n"
            "  - `items: dict[str, Incident] = {}`\n"
            "\n"
            "### Функции и методы\n"
            "\n"
            "| Символ | Сигнатура | Декораторы | Строка |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| `get_incident` | `get_incident(incident_id: str) -> Incident \\| None` "
            "| `@app.get('/incidents/{incident_id}')`, `@traced` | L4 |\n"
            "| `IncidentStore.add` | `add(self, data: IncidentIn) -> Incident` | — | L14 |\n"
        )

    def test_skips_empty_sections(self) -> None:
        store = make_module(
            "triage.store", classes=(ClassFacts(name="Store", header="class Store", line=3),)
        )

        signatures = render_documents(ProjectFacts(modules=(store,)))["signatures.md"]

        assert "- **`class Store`** (L3)\n" in signatures
        assert "### Объекты модуля" not in signatures
        assert "### Функции и методы" not in signatures


class TestDependenciesDocument:
    def test_draws_graph_with_entrypoints_and_hubs_by_importer_count(self) -> None:
        facts = ProjectFacts(
            modules=(
                make_module("triage.api", imports=("triage.models", "triage.store")),
                make_module("triage.models"),
                make_module("triage.service", imports=("triage.models", "triage.store")),
                make_module("triage.store"),
                make_module("triage.worker", imports=("triage.store",)),
            )
        )

        dependencies = render_documents(facts)["dependencies.md"]

        assert dependencies == (
            "# Зависимости\n"
            "\n"
            f"{MARKER}\n"
            "\n"
            "## Внутренний граф импортов\n"
            "\n"
            "```mermaid\n"
            "graph LR\n"
            '    triage_api["triage.api"]\n'
            '    triage_models["triage.models"]\n'
            '    triage_service["triage.service"]\n'
            '    triage_store["triage.store"]\n'
            '    triage_worker["triage.worker"]\n'
            "    triage_api --> triage_models\n"
            "    triage_api --> triage_store\n"
            "    triage_service --> triage_models\n"
            "    triage_service --> triage_store\n"
            "    triage_worker --> triage_store\n"
            "```\n"
            "\n"
            "- **Точки входа** (не импортируются внутри пакета): "
            "`triage.api`, `triage.service`, `triage.worker`\n"
            "- **Хабы** (импортируются ≥ 2 модулями): `triage.store` (3), `triage.models` (2)\n"
            "\n"
            "## Сторонние пакеты\n"
            "\n"
            "Из `pyproject.toml`; ограничения и версии — там же и в `uv.lock`.\n"
            "\n"
            "| Пакет | Группа | Где используется |\n"
            "| :--- | :--- | :--- |\n"
            "\n"
            "## Импортируются, но не объявлены в `pyproject.toml`\n"
            "\n"
            "Нет.\n"
        )

    def test_lists_packages_and_undeclared_imports(self) -> None:
        facts = ProjectFacts(
            modules=(
                make_module("triage.main", imports=("fastapi",)),
                make_module("triage.models", imports=("pydantic",)),
            ),
            packages=(
                PackageFacts(
                    name="fastapi", group="runtime", constraint=">=0.165", version="0.165.2"
                ),
                PackageFacts(name="httpx2", group="runtime", constraint=">=2.16", version="2.16.2"),
                PackageFacts(name="ruff", group="dev", constraint=">=0.17", version="0.17.6"),
                PackageFacts(name="httpx2", group="dev", constraint=">=2.16", version="2.16.2"),
                PackageFacts(name="pytest", group="test", constraint="—", version="—"),
            ),
            makefile_tools=frozenset({"ruff"}),
        )

        dependencies = render_documents(facts)["dependencies.md"]

        # Раздел целиком: ограничений и версий нет — их держат `pyproject.toml` и `uv.lock`, которые меняет
        # Dependabot; пакет в двух группах — две строки.
        packages = dependencies.split("## Сторонние пакеты\n")[1].split("\n## ")[0]
        assert packages == (
            "\n"
            "Из `pyproject.toml`; ограничения и версии — там же и в `uv.lock`.\n"
            "\n"
            "| Пакет | Группа | Где используется |\n"
            "| :--- | :--- | :--- |\n"
            "| `fastapi` | runtime | `src/triage/main.py` |\n"
            "| `httpx2` | runtime | напрямую не импортируется |\n"
            "| `ruff` | dev | CLI в `Makefile` |\n"
            "| `httpx2` | dev | напрямую не импортируется |\n"
            "| `pytest` | test | напрямую не импортируется |\n"
        )
        assert "- `pydantic` — в `src/triage/models.py`" in dependencies

    def test_says_none_when_no_hubs_or_undeclared_imports(self) -> None:
        facts = ProjectFacts(modules=(make_module("triage.main", imports=("uuid",)),))

        dependencies = render_documents(facts)["dependencies.md"]

        assert "- **Хабы** (импортируются ≥ 2 модулями): —" in dependencies
        assert dependencies.endswith("## Импортируются, но не объявлены в `pyproject.toml`\n\nНет.\n")


def test_index_document_renders_navigation_and_quick_facts() -> None:
    test_api = make_module(
        "tests.test_api",
        path="tests/test_api.py",
        functions=(make_function("client"), make_function("test_health")),
        classes=(ClassFacts(name="TestResolve", methods=(make_function("test_twice"),)),),
    )
    facts = ProjectFacts(
        modules=(make_module("triage"), make_module("triage.main")),
        package_dir="src/triage",
        tests=(test_api,),
        requires_python=">=3.15",
    )

    index = render_documents(facts)["index.md"]

    assert index == (
        "# Контекст кодовой базы\n"
        "\n"
        f"{MARKER}\n"
        "\n"
        "## Навигация\n"
        "\n"
        "1. [Архитектура](architecture.md) — слои, путь запроса (вручную)\n"
        "2. [Каталог модулей](modules.md) — назначение и связи модулей\n"
        "3. [Сигнатуры](signatures.md) — классы с полями, функции, маршруты\n"
        "4. [Зависимости](dependencies.md) — граф импортов, сторонние пакеты\n"
        "5. [Конвенции](conventions.md) — ошибки, тесты, документация (вручную)\n"
        "\n"
        "## Быстрые факты\n"
        "\n"
        "- Python: `>=3.15`\n"
        "- Модулей в `src/triage`: 2\n"
        "- Тестовых файлов: 1, тест-функций: 2\n"
        "- Проверка: `make check`; обновить context/: `make docs`\n"
    )
