from context_gen.documents import render_documents
from context_gen.facts import ModuleFacts, ProjectFacts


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
