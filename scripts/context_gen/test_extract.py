from context_gen.conftest import RepoFactory
from context_gen.extract import extract_project


def test_extract_links_modules_and_tests_through_imports(make_repo: RepoFactory) -> None:
    root = make_repo(
        {
            "src/triage/__init__.py": "",
            "src/triage/models.py": "import uuid\n",
            "src/triage/store.py": "import uuid\nfrom triage.models import Incident\n",
            "src/triage/main.py": "from triage.store import IncidentStore\n",
            "tests/test_store.py": "from triage.store import IncidentStore\n",
        }
    )

    facts = extract_project(root)

    assert facts.internal_imports("triage.store") == ("triage.models",)
    assert facts.importers("triage.store") == ("triage.main",)
    assert facts.tests_importing("triage.store") == ("test_store.py",)
