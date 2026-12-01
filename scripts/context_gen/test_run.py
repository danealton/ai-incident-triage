from context_gen.cli import run
from context_gen.conftest import RepoFactory


def test_run_writes_module_catalog_with_docstring_summary(make_repo: RepoFactory) -> None:
    root = make_repo(
        {
            "src/triage/__init__.py": '"""Пакет сервиса."""\n',
            "src/triage/store.py": '"""In-memory хранилище.\n\nПодробности."""\n',
        }
    )

    assert run(root, check=False) == (0, [])

    modules = (root / "context" / "modules.md").read_text()
    assert "| [`triage`](../src/triage/__init__.py) | Пакет сервиса. |" in modules
    assert "| [`triage.store`](../src/triage/store.py) | In-memory хранилище. |" in modules
