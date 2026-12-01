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


def test_check_reports_stale_document_without_rewriting_it(make_repo: RepoFactory) -> None:
    root = make_repo({"src/triage/store.py": '"""Хранилище."""\n'})
    run(root, check=False)
    (root / "src" / "triage" / "store.py").write_text('"""Хранилище и переходы."""\n')

    assert run(root, check=True) == (1, ["context/modules.md устарел — запустите make docs"])
    assert "| Хранилище. |" in (root / "context" / "modules.md").read_text()


def test_check_passes_right_after_generation(make_repo: RepoFactory) -> None:
    root = make_repo({"src/triage/store.py": '"""Хранилище."""\n'})
    run(root, check=False)

    assert run(root, check=True) == (0, [])


def test_check_reports_documents_that_were_never_generated(make_repo: RepoFactory) -> None:
    root = make_repo({"src/triage/store.py": '"""Хранилище."""\n'})

    code, problems = run(root, check=True)

    assert code == 1
    assert "context/signatures.md устарел — запустите make docs" in problems
    assert not (root / "context").exists()
