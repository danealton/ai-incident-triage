import pytest

from context_gen.conftest import RepoFactory
from context_gen.extract import extract_project
from context_gen.facts import FunctionFacts, PackageFacts

PROJECT_FILES = {
    "pyproject.toml": (
        "[project]\n"
        'dependencies = ["fastapi>=0.165.0", "pydantic-settings>=2.16"]\n'
        "[dependency-groups]\n"
        'dev = ["ruff>=0.17", "httpx2"]\n'
        'test = [{include-group = "dev"}, "pytest>=9"]\n'
    ),
    "uv.lock": (
        '[[package]]\nname = "fastapi"\nversion = "0.165.2"\n'
        '[[package]]\nname = "pydantic-settings"\nversion = "2.16.3"\n'
        '[[package]]\nname = "ruff"\n'
    ),
    "Makefile": "lint:\n\tuv run ruff check src\n",
    "src/triage/config.py": "from pydantic_settings import BaseSettings\n",
    "src/triage/main.py": "import uuid\nfrom fastapi import FastAPI\n",
    "src/triage/models.py": "from pydantic import BaseModel\n",
    "tests/test_api.py": (
        "from fastapi.testclient import TestClient\nfrom triage.main import app\n"
    ),
}


class TestModules:
    def test_links_modules_and_tests_through_imports(self, make_repo: RepoFactory) -> None:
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

    def test_links_module_imported_from_its_package(self, make_repo: RepoFactory) -> None:
        root = make_repo(
            {
                "src/triage/domain/__init__.py": "",
                "src/triage/domain/lifecycle.py": "import uuid\n",
                "src/triage/service.py": "from triage.domain import lifecycle\n",
                "tests/test_lifecycle.py": "from triage.domain import lifecycle\n",
            }
        )

        facts = extract_project(root)

        assert facts.importers("triage.domain.lifecycle") == ("triage.service",)
        assert facts.tests_importing("triage.domain.lifecycle") == ("test_lifecycle.py",)

    def test_links_tests_through_helper_module(self, make_repo: RepoFactory) -> None:
        # tests/apps.py собирает приложение, HTTP-тесты импортируют его, а не triage.main.
        root = make_repo(
            {
                "src/triage/main.py": "import uuid\n",
                "tests/apps.py": "from triage.main import create_app\n",
                "tests/test_api.py": "from apps import app\n",
                "tests/fakes.py": "import uuid\n",
                "tests/test_service.py": "from fakes import FakeTriager\n",
            }
        )

        facts = extract_project(root)

        assert facts.tests_importing("triage.main") == ("apps.py", "test_api.py")

    def test_names_nested_package_by_its_directory(self, make_repo: RepoFactory) -> None:
        root = make_repo({"src/triage/api/__init__.py": ""})

        (api,) = extract_project(root).modules

        assert api.name == "triage.api"

    def test_marks_module_without_docstring_with_dash(self, make_repo: RepoFactory) -> None:
        root = make_repo({"src/triage/store.py": "import uuid\n"})

        (store,) = extract_project(root).modules

        assert store.summary == "—"


class TestSymbols:
    def test_collects_public_functions_methods_and_routes(self, make_repo: RepoFactory) -> None:
        root = make_repo(
            {
                "src/triage/main.py": (
                    "app = FastAPI()\n"
                    "\n"
                    "@app.get('/incidents/{incident_id}')\n"
                    "def get_incident(incident_id: str) -> Incident | None:\n"
                    "    pass\n"
                    "\n"
                    "def health():\n"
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
            FunctionFacts(name="health", signature="health()", decorators=(), line=7),
        )
        (store,) = main.classes
        assert [method.name for method in store.methods] == ["__init__", "add"]

    def test_collects_async_functions_and_methods_with_prefix(self, make_repo: RepoFactory) -> None:
        root = make_repo(
            {
                "src/triage/llm.py": (
                    "@app.post('/triage')\n"
                    "async def triage(text: str) -> str:\n"
                    "    pass\n"
                    "\n"
                    "async def _call() -> None:\n"
                    "    pass\n"
                    "\n"
                    "class Client:\n"
                    "    async def send(self, prompt: str) -> str:\n"
                    "        pass\n"
                ),
            }
        )

        (llm,) = extract_project(root).modules

        assert llm.functions == (
            FunctionFacts(
                name="triage",
                signature="async triage(text: str) -> str",
                decorators=("app.post('/triage')",),
                line=2,
            ),
        )
        (client,) = llm.classes
        assert [method.signature for method in client.methods] == [
            "async send(self, prompt: str) -> str"
        ]

    def test_collects_public_fields_and_objects_folding_long_values(
        self, make_repo: RepoFactory
    ) -> None:
        long_rules = "{" + ", ".join(f"'tag{i}': {i}" for i in range(20)) + "}"
        limit_value = "'" + "x" * 78 + "'"  # ровно MAX_INLINE_VALUE = 80 символов
        root = make_repo(
            {
                "src/triage/models.py": (
                    "class Severity(str, Enum):\n"
                    "    LOW = 'low'\n"
                    "\n"
                    "class IncidentIn(BaseModel):\n"
                    '    """Вход API.\n\n    Подробности."""\n'
                    "    _cache: dict[str, str] = {}\n"
                    "    id: str\n"
                    "    title: str = Field(min_length=1)\n"
                    "\n"
                    "_store = Store()\n"
                    "app = FastAPI()\n"
                    f"RULES: dict[str, int] = {long_rules}\n"
                    f"PATTERN = {limit_value}\n"
                ),
            }
        )

        (models,) = extract_project(root).modules

        assert models.objects == (
            "app = FastAPI()",
            "RULES: dict[str, int] = …",
            f"PATTERN = {limit_value}",
        )
        severity, incident_in = models.classes
        assert (severity.name, severity.header, severity.line, severity.members) == (
            "Severity",
            "class Severity(str, Enum)",
            1,
            ("LOW = 'low'",),
        )
        assert incident_in.summary == "Вход API."
        assert incident_in.members == ("id: str", "title: str = Field(min_length=1)")

    def test_renders_class_without_bases_as_bare_header(self, make_repo: RepoFactory) -> None:
        root = make_repo({"src/triage/store.py": "class IncidentStore:\n    pass\n"})

        (store,) = extract_project(root).modules[0].classes

        assert store.header == "class IncidentStore"


class TestPyproject:
    def test_reads_packages_with_locked_versions(self, make_repo: RepoFactory) -> None:
        root = make_repo(PROJECT_FILES)

        assert extract_project(root).packages == (
            PackageFacts(
                name="fastapi", group="runtime", constraint=">=0.165.0", version="0.165.2"
            ),
            PackageFacts(
                name="pydantic-settings", group="runtime", constraint=">=2.16", version="2.16.3"
            ),
            PackageFacts(name="ruff", group="dev", constraint=">=0.17", version="—"),
            PackageFacts(name="httpx2", group="dev", constraint="—", version="—"),
            PackageFacts(name="pytest", group="test", constraint=">=9", version="—"),
        )

    def test_maps_packages_to_importing_files(self, make_repo: RepoFactory) -> None:
        facts = extract_project(make_repo(PROJECT_FILES))

        assert facts.package_users("fastapi") == ("src/triage/main.py", "tests/test_api.py")
        assert facts.package_users("pydantic-settings") == ("src/triage/config.py",)

    def test_collects_tools_run_by_makefile(self, make_repo: RepoFactory) -> None:
        assert extract_project(make_repo(PROJECT_FILES)).makefile_tools == frozenset({"ruff"})

    def test_reports_third_party_imports_missing_from_pyproject(
        self, make_repo: RepoFactory
    ) -> None:
        facts = extract_project(make_repo(PROJECT_FILES))

        assert facts.undeclared_imports() == {"pydantic": ("src/triage/models.py",)}

    def test_reads_required_python_version(self, make_repo: RepoFactory) -> None:
        root = make_repo({"pyproject.toml": '[project]\nrequires-python = ">=3.15"\n'})

        assert extract_project(root).requires_python == ">=3.15"

    def test_defaults_python_version_to_dash_when_not_declared(
        self, make_repo: RepoFactory
    ) -> None:
        root = make_repo({"pyproject.toml": "[project]\n"})

        assert extract_project(root).requires_python == "—"

    def test_reports_package_directory(self, make_repo: RepoFactory) -> None:
        assert extract_project(make_repo({})).package_dir == "src/triage"

    def test_rejects_requirement_without_package_name(self, make_repo: RepoFactory) -> None:
        root = make_repo({"pyproject.toml": '[project]\ndependencies = ["@ file:///wheel.whl"]\n'})

        with pytest.raises(ValueError, match="@ file:///wheel.whl"):
            extract_project(root)
