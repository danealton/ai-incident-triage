import json
from pathlib import Path

import pytest

from context_gen.cli import main, run
from context_gen.conftest import RepoFactory

HAND_WRITTEN = {
    "context/architecture.md": "См. [модули](modules.md#связи) и `src/triage/store.py`.\n",
    "context/conventions.md": "Подробнее — [pytest](https://docs.pytest.org).\n",
}
STORE = {"src/triage/store.py": '"""Хранилище."""\n'}


class TestRun:
    def test_writes_module_catalog_with_docstring_summary(self, make_repo: RepoFactory) -> None:
        root = make_repo(
            {
                **HAND_WRITTEN,
                "src/triage/__init__.py": '"""Пакет сервиса."""\n',
                "src/triage/store.py": '"""In-memory хранилище.\n\nПодробности."""\n',
            }
        )

        assert run(root, check=False) == (0, [])

        modules = (root / "context" / "modules.md").read_text()
        assert "| [`triage`](../src/triage/__init__.py) | Пакет сервиса. |" in modules
        assert "| [`triage.store`](../src/triage/store.py) | In-memory хранилище. |" in modules

    def test_check_reports_stale_document_without_rewriting_it(
        self, make_repo: RepoFactory
    ) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE})
        run(root, check=False)
        (root / "src" / "triage" / "store.py").write_text('"""Хранилище и переходы."""\n')

        assert run(root, check=True) == (1, ["context/modules.md устарел — запустите make docs"])
        assert "| Хранилище. |" in (root / "context" / "modules.md").read_text()

    def test_check_reports_documents_that_were_never_generated(
        self, make_repo: RepoFactory
    ) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE})

        assert run(root, check=True) == (
            1,
            [
                *(
                    f"context/{name} устарел — запустите make docs"
                    for name in ("index.md", "modules.md", "signatures.md", "dependencies.md")
                ),
                "context/architecture.md: битая ссылка → modules.md#связи",
            ],
        )
        assert not (root / "context" / "signatures.md").exists()

    @pytest.mark.parametrize(
        ("broken", "problem"),
        [
            (
                {"AGENTS.md": "Навигация: [контекст](context/nope.md).\n"},
                "AGENTS.md: битая ссылка → context/nope.md",
            ),
            (
                {"context/architecture.md": "Хранилище — `src/triage/gone.py`.\n"},
                "context/architecture.md: нет пути `src/triage/gone.py`",
            ),
            (
                {"context/conventions.md": None},
                "context/conventions.md: ручной документ отсутствует",
            ),
        ],
        ids=["dead-link", "missing-path", "missing-hand-written"],
    )
    def test_reports_broken_agent_docs_in_both_modes(
        self, make_repo: RepoFactory, broken: dict[str, str | None], problem: str
    ) -> None:
        files = {**HAND_WRITTEN, **STORE, **broken}
        root = make_repo({path: text for path, text in files.items() if text is not None})

        assert run(root, check=False) == (1, [problem])
        # устаревших нет: строкой выше run сгенерировал документы
        assert run(root, check=True) == (1, [problem])


def project(packages: dict[str, list[str]], locked: dict[str, str]) -> dict[str, str]:
    """`pyproject.toml` с группами пакетов (`runtime` — `dependencies`) и `uv.lock` с версиями."""
    groups = "".join(f"{group} = {json.dumps(items)}\n" for group, items in packages.items() if group != "runtime")
    pyproject = f"[project]\ndependencies = {json.dumps(packages.get('runtime', []))}\n[dependency-groups]\n{groups}"
    lock = "".join(f'[[package]]\nname = "{name}"\nversion = "{version}"\n' for name, version in locked.items())
    return {"pyproject.toml": pyproject, "uv.lock": lock}


def write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        (root / relative).write_text(text)


LOCKED = {"fastapi": "0.165.2", "ruff": "0.17.6"}
PROJECT = project({"runtime": ["fastapi>=0.165"], "dev": ["ruff>=0.17"]}, LOCKED)
STALE = (1, ["context/dependencies.md устарел — запустите make docs"])


class TestPackages:
    # Dependabot поднимает ограничение и версию в `pyproject.toml` и `uv.lock`, а `context/` не перегенерирует:
    # его PR не должен падать на `docs-check`.
    @pytest.mark.parametrize(
        "bumped",
        [
            project({"runtime": ["fastapi>=0.166"], "dev": ["ruff>=0.17"]}, {**LOCKED, "fastapi": "0.166.0"}),
            project({"runtime": ["fastapi>=0.165"], "dev": ["ruff>=0.18"]}, {**LOCKED, "ruff": "0.18.0"}),
        ],
        ids=["runtime", "dev"],
    )
    def test_check_ignores_bumped_constraint_and_locked_version(
        self, make_repo: RepoFactory, bumped: dict[str, str]
    ) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE, **PROJECT})
        run(root, check=False)
        write(root, bumped)

        assert run(root, check=True) == (0, [])

    # Состав пакетов и их группы — по-прежнему часть документа.
    @pytest.mark.parametrize(
        "changed",
        [
            project({"runtime": ["fastapi>=0.165", "pydantic>=2"], "dev": ["ruff>=0.17"]}, LOCKED),
            project({"runtime": ["fastapi>=0.165"]}, LOCKED),
            project({"dev": ["fastapi>=0.165", "ruff>=0.17"]}, LOCKED),
        ],
        ids=["added", "removed", "moved-to-dev"],
    )
    def test_check_reports_changed_packages(self, make_repo: RepoFactory, changed: dict[str, str]) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE, **PROJECT})
        run(root, check=False)
        write(root, changed)

        assert run(root, check=True) == STALE


class TestMain:
    def test_prints_what_it_did_and_problems_to_stderr(
        self, make_repo: RepoFactory, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE})

        assert main([], root) == 0
        assert capsys.readouterr().out == "context/ перегенерирован\n"
        assert main(["--check"], root) == 0
        assert capsys.readouterr().out == "context/ актуален\n"

        (root / "context" / "conventions.md").unlink()
        assert main(["--check"], root) == 1
        assert capsys.readouterr() == ("", "context/conventions.md: ручной документ отсутствует\n")

    def test_check_flag_reports_missing_documents_without_writing_them(
        self, make_repo: RepoFactory
    ) -> None:
        root = make_repo({**HAND_WRITTEN, **STORE})

        assert main(["--check"], root) == 1
        assert not (root / "context" / "index.md").exists()
