from context_gen.documents import render_documents
from context_gen.facts import ClassFacts, FunctionFacts, ModuleFacts, ProjectFacts


def module(name: str, imports: tuple[str, ...] = (), path: str = "") -> ModuleFacts:
    return ModuleFacts(
        name=name,
        path=path or f"src/{name.replace('.', '/')}.py",
        summary=f"Назначение {name}.",
        imports=frozenset(imports),
    )


def test_modules_document_lists_imports_importers_and_tests() -> None:
    facts = ProjectFacts(
        modules=(
            module("triage.models"),
            module("triage.store", imports=("uuid", "triage.models")),
        ),
        tests=(module("tests.test_store", ("triage.store",), "tests/test_store.py"),),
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
            module("triage.main", imports=("triage.models", "triage.store")),
            module("triage.models"),
            module("triage.store", imports=("triage.models",)),
        )
    )

    dependencies = render_documents(facts)["dependencies.md"]

    assert '    triage_store["triage.store"]' in dependencies
    assert "    triage_main --> triage_store" in dependencies
    assert "    triage_store --> triage_models" in dependencies
    assert "- **Точки входа** (не импортируются внутри пакета): `triage.main`" in dependencies
    assert "- **Хабы** (импортируются ≥ 2 модулями): `triage.models` (2)" in dependencies
