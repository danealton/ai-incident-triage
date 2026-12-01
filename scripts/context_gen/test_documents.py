from context_gen.documents import render_documents
from context_gen.facts import (
    ClassFacts,
    FunctionFacts,
    ModuleFacts,
    PackageFacts,
    ProjectFacts,
)


def make_module(name: str, imports: tuple[str, ...] = (), path: str = "") -> ModuleFacts:
    return ModuleFacts(
        name=name,
        path=path or f"src/{name.replace('.', '/')}.py",
        summary=f"Назначение {name}.",
        imports=frozenset(imports),
    )


def test_modules_document_lists_imports_importers_and_tests() -> None:
    facts = ProjectFacts(
        modules=(
            make_module("triage.models"),
            make_module("triage.store", imports=("uuid", "triage.models")),
        ),
        tests=(
            make_module("tests.test_store", imports=("triage.store",), path="tests/test_store.py"),
        ),
    )

    modules = render_documents(facts)["modules.md"]

    assert (
        "| [`triage.models`](../src/triage/models.py) | Назначение triage.models. "
        "| — | `triage.store` | — |" in modules
    )
    assert (
        "| [`triage.store`](../src/triage/store.py) | Назначение triage.store. "
        "| `triage.models` | — | `test_store.py` |" in modules
    )


def test_signatures_document_shows_routes_and_qualified_methods() -> None:
    get_incident = FunctionFacts(
        name="get_incident",
        signature="get_incident(incident_id: str) -> Incident | None",
        decorators=("app.get('/incidents/{incident_id}')",),
        line=4,
    )
    add = FunctionFacts(
        name="add", signature="add(self, data: IncidentIn) -> Incident", decorators=(), line=14
    )
    main = ModuleFacts(
        name="triage.main",
        path="src/triage/main.py",
        summary="HTTP-слой.",
        functions=(get_incident,),
        classes=(ClassFacts(name="IncidentStore", methods=(add,)),),
    )

    signatures = render_documents(ProjectFacts(modules=(main,)))["signatures.md"]

    assert "## `triage.main` — [src/triage/main.py](../src/triage/main.py)" in signatures
    assert (
        "| `get_incident` | `get_incident(incident_id: str) -> Incident \\| None` "
        "| `@app.get('/incidents/{incident_id}')` | L4 |" in signatures
    )
    assert "| `IncidentStore.add` | `add(self, data: IncidentIn) -> Incident` | — | L14 |" in signatures


def test_signatures_document_shows_class_fields_and_module_objects() -> None:
    incident = ClassFacts(
        name="Incident",
        header="class Incident(IncidentIn)",
        summary="Сущность.",
        line=22,
        members=("id: str", "triage: TriageResult | None = None"),
    )
    models = ModuleFacts(
        name="triage.models",
        path="src/triage/models.py",
        summary="Модели.",
        classes=(incident,),
        objects=("app = FastAPI()",),
    )

    signatures = render_documents(ProjectFacts(modules=(models,)))["signatures.md"]

    assert "- `app = FastAPI()`" in signatures
    assert "- **`class Incident(IncidentIn)`** (L22) — Сущность." in signatures
    assert "  - `triage: TriageResult | None = None`" in signatures


def test_dependencies_document_draws_graph_with_entrypoints_and_hubs() -> None:
    facts = ProjectFacts(
        modules=(
            make_module("triage.main", imports=("triage.models", "triage.store")),
            make_module("triage.models"),
            make_module("triage.store", imports=("triage.models",)),
        )
    )

    dependencies = render_documents(facts)["dependencies.md"]

    assert '    triage_store["triage.store"]' in dependencies
    assert "    triage_main --> triage_store" in dependencies
    assert "    triage_store --> triage_models" in dependencies
    assert "- **Точки входа** (не импортируются внутри пакета): `triage.main`" in dependencies
    assert "- **Хабы** (импортируются ≥ 2 модулями): `triage.models` (2)" in dependencies


def test_dependencies_document_lists_packages_and_undeclared_imports() -> None:
    facts = ProjectFacts(
        modules=(
            make_module("triage.main", imports=("fastapi",)),
            make_module("triage.models", imports=("pydantic",)),
        ),
        packages=(
            PackageFacts(name="fastapi", group="runtime", constraint=">=0.165", version="0.165.2"),
            PackageFacts(name="ruff", group="dev", constraint=">=0.17", version="0.17.6"),
            PackageFacts(name="httpx2", group="dev", constraint=">=2.16", version="2.16.2"),
        ),
        makefile_tools=frozenset({"ruff"}),
    )

    dependencies = render_documents(facts)["dependencies.md"]

    assert "| `fastapi` | runtime | `>=0.165` | 0.165.2 | `src/triage/main.py` |" in dependencies
    assert "| `ruff` | dev | `>=0.17` | 0.17.6 | CLI в `Makefile` |" in dependencies
    assert "| `httpx2` | dev | `>=2.16` | 2.16.2 | напрямую не импортируется |" in dependencies
    assert "- `pydantic` — в `src/triage/models.py`" in dependencies


def test_index_document_counts_modules_and_test_functions() -> None:
    test_api = ModuleFacts(
        name="tests.test_api",
        path="tests/test_api.py",
        summary="—",
        functions=(
            FunctionFacts(name="client", signature="client()", decorators=(), line=1),
            FunctionFacts(name="test_health", signature="test_health()", decorators=(), line=5),
        ),
        classes=(
            ClassFacts(
                name="TestResolve",
                methods=(
                    FunctionFacts(
                        name="test_twice", signature="test_twice(self)", decorators=(), line=9
                    ),
                ),
            ),
        ),
    )
    facts = ProjectFacts(
        modules=(make_module("triage"), make_module("triage.main")),
        package_dir="src/triage",
        tests=(test_api,),
        requires_python=">=3.15",
    )

    index = render_documents(facts)["index.md"]

    assert "- Python: `>=3.15`" in index
    assert "- Модулей в `src/triage`: 2" in index
    assert "- Тестовых файлов: 1, тест-функций: 2" in index


def test_modules_document_escapes_pipe_in_module_summary() -> None:
    io = ModuleFacts(name="triage.io", path="src/triage/io.py", summary="Вход | выход.")

    modules = render_documents(ProjectFacts(modules=(io,)))["modules.md"]

    assert "| [`triage.io`](../src/triage/io.py) | Вход \\| выход. |" in modules
