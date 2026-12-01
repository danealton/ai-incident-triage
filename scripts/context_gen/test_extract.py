import pytest

from context_gen.conftest import RepoFactory
from context_gen.extract import extract_project
from context_gen.facts import FunctionFacts, PackageFacts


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


def test_extract_collects_public_functions_methods_and_routes(make_repo: RepoFactory) -> None:
    root = make_repo(
        {
            "src/triage/main.py": (
                "app = FastAPI()\n"
                "\n"
                "@app.get('/incidents/{incident_id}')\n"
                "def get_incident(incident_id: str) -> Incident | None:\n"
                "    pass\n"
                "\n"
                "def _helper() -> None:\n"
                "    pass\n"
                "\n"
                "class IncidentStore:\n"
                "    def __init__(self) -> None:\n"
                "        pass\n"
                "\n"
                "    def add(self, data: IncidentIn) -> Incident:\n"
                "        pass\n"
                "\n"
                "    def _transition(self) -> None:\n"
                "        pass\n"
            ),
        }
    )

    (main,) = extract_project(root).modules

    assert main.functions == (
        FunctionFacts(
            name="get_incident",
            signature="get_incident(incident_id: str) -> Incident | None",
            decorators=("app.get('/incidents/{incident_id}')",),
            line=4,
        ),
    )
    (store,) = main.classes
    assert [method.name for method in store.methods] == ["__init__", "add"]


def test_extract_collects_class_fields_and_module_objects(make_repo: RepoFactory) -> None:
    long_rules = "{" + ", ".join(f"'tag{i}': {i}" for i in range(20)) + "}"
    root = make_repo(
        {
            "src/triage/models.py": (
                "class Severity(StrEnum):\n"
                "    LOW = 'low'\n"
                "\n"
                "class IncidentIn(BaseModel):\n"
                '    """Вход API.\n\n    Подробности."""\n'
                "    title: str = Field(min_length=1)\n"
                "    _cache: dict[str, str] = {}\n"
                "\n"
                "app = FastAPI()\n"
                f"RULES: dict[str, int] = {long_rules}\n"
                "_store = Store()\n"
            ),
        }
    )

    (models,) = extract_project(root).modules

    assert models.objects == ("app = FastAPI()", "RULES: dict[str, int] = …")
    severity, incident_in = models.classes
    assert (severity.header, severity.line, severity.members) == (
        "class Severity(StrEnum)",
        1,
        ("LOW = 'low'",),
    )
    assert incident_in.summary == "Вход API."
    assert incident_in.members == ("title: str = Field(min_length=1)",)


def test_extract_maps_declared_packages_to_their_users(make_repo: RepoFactory) -> None:
    root = make_repo(
        {
            "pyproject.toml": (
                "[project]\n"
                'dependencies = ["fastapi>=0.165.0", "pydantic-settings>=2.16"]\n'
                "[dependency-groups]\n"
                'dev = ["ruff>=0.17"]\n'
            ),
            "uv.lock": (
                '[[package]]\nname = "fastapi"\nversion = "0.165.2"\n'
                '[[package]]\nname = "pydantic-settings"\nversion = "2.16.3"\n'
            ),
            "Makefile": "lint:\n\tuv run ruff check src\n",
            "src/triage/config.py": "from pydantic_settings import BaseSettings\n",
            "src/triage/main.py": "import uuid\nfrom fastapi import FastAPI\n",
            "src/triage/models.py": "from pydantic import BaseModel\n",
            "tests/test_api.py": "from fastapi.testclient import TestClient\n",
        }
    )

    facts = extract_project(root)

    assert facts.packages == (
        PackageFacts(name="fastapi", group="runtime", constraint=">=0.165.0", version="0.165.2"),
        PackageFacts(
            name="pydantic-settings", group="runtime", constraint=">=2.16", version="2.16.3"
        ),
        PackageFacts(name="ruff", group="dev", constraint=">=0.17", version="—"),
    )
    assert facts.package_users("fastapi") == ("src/triage/main.py", "tests/test_api.py")
    assert facts.package_users("pydantic-settings") == ("src/triage/config.py",)
    assert facts.makefile_tools == frozenset({"ruff"})
    assert facts.undeclared_imports() == {"pydantic": ("src/triage/models.py",)}


def test_extract_reads_required_python_version(make_repo: RepoFactory) -> None:
    root = make_repo({"pyproject.toml": '[project]\nrequires-python = ">=3.15"\n'})

    assert extract_project(root).requires_python == ">=3.15"


def test_extract_rejects_requirement_without_package_name(make_repo: RepoFactory) -> None:
    root = make_repo({"pyproject.toml": '[project]\ndependencies = ["@ file:///wheel.whl"]\n'})

    with pytest.raises(ValueError, match="@ file:///wheel.whl"):
        extract_project(root)
