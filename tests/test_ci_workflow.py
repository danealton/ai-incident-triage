"""Устройство `.github/workflows/check.yml`: лишний ключ, шаг или условие могли бы сделать обязательную проверку зелёной
без проверки, поэтому задания сверяются целиком. Вне мутаций."""

import subprocess
from itertools import product
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "check.yml"
RESULTS = ["success", "failure", "cancelled", "skipped", ""]
ON_PR = "github.event_name != 'push'"
UV: list[dict[str, Any]] = [{"uses": "astral-sh/setup-uv", "with": {"enable-cache": True}}, {"run": "uv sync --locked"}]
CHECKOUT = {"uses": "actions/checkout"}


@pytest.fixture(scope="module")
def workflow() -> dict[Any, Any]:
    found: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return found


def steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    """Шаги без версий actions: их меняет Dependabot."""
    return [step | {"uses": step["uses"].split("@")[0]} if "uses" in step else step for step in job["steps"]]


def settings(job: dict[str, Any]) -> dict[str, Any]:
    """Всё, кроме шагов и предела времени."""
    return {key: value for key, value in job.items() if key not in {"steps", "timeout-minutes"}}


def test_workflow_runs_on_every_pull_request_and_on_main(workflow: dict[Any, Any]) -> None:
    # Ключ on для YAML 1.1 — логическое значение.
    assert {key: value for key, value in workflow.items() if key != "jobs"} == {
        "name": "check",
        True: {"pull_request": None, "push": {"branches": ["main"]}},
        "concurrency": {"group": "check-${{ github.event.pull_request.number || github.run_id }}", "cancel-in-progress": True},
        "permissions": {"contents": "read"},
    }


def test_fast_job_runs_check_push_on_whole_history(workflow: dict[Any, Any]) -> None:
    job = workflow["jobs"]["fast"]
    checkout, gitleaks, *rest = steps(job)

    assert (settings(job), checkout, rest) == (
        {"runs-on": "ubuntu-latest"},
        CHECKOUT | {"with": {"fetch-depth": 0}},
        [*UV, {"run": "make check-push"}],
    )
    assert (gitleaks["name"], sorted(gitleaks), "sha256sum -c -" in gitleaks["run"]) == ("Install gitleaks", ["env", "name", "run"], True)


def test_mutmut_job_runs_unless_push(workflow: dict[Any, Any]) -> None:
    job = workflow["jobs"]["mutmut"]

    assert (settings(job), steps(job)) == ({"if": ON_PR, "runs-on": "ubuntu-latest"}, [CHECKOUT, *UV, {"run": "make mutmut"}])


def test_matrix_gives_number_and_count_of_parts(workflow: dict[Any, Any]) -> None:
    job = workflow["jobs"]["cosmic-ray"]
    parts = job["strategy"]["matrix"]["part"]

    assert settings(job) == {
        "if": ON_PR,
        "strategy": {"fail-fast": False, "matrix": {"part": list(range(len(parts)))}},
        "runs-on": "ubuntu-latest",
    }
    assert steps(job) == [CHECKOUT, *UV, {"run": "make cosmic-ray PART=${{ strategy.job-index }} PARTS=${{ strategy.job-total }}"}]


def test_check_always_reads_result_of_every_job(workflow: dict[Any, Any]) -> None:
    jobs = workflow["jobs"]
    [step] = jobs["check"]["steps"]

    # Новое задание — и в needs, и в сверку: иначе его падения никто не увидит.
    assert (sorted(jobs), sorted(jobs["check"]["needs"])) == (["check", "cosmic-ray", "fast", "mutmut"], ["cosmic-ray", "fast", "mutmut"])
    assert settings(jobs["check"]) == {"if": "always()", "needs": jobs["check"]["needs"], "runs-on": "ubuntu-latest"}
    assert ({key: value for key, value in step.items() if key != "run"}, "${{" in step["run"]) == (
        {
            "shell": "bash",
            "env": {
                "EVENT": "${{ github.event_name }}",
                "FAST": "${{ needs.fast.result }}",
                "MUTMUT": "${{ needs.mutmut.result }}",
                "COSMIC_RAY": "${{ needs.cosmic-ray.result }}",
            },
        },
        False,
    )


def test_check_passes_only_when_everything_required_passed(workflow: dict[Any, Any]) -> None:
    [step] = workflow["jobs"]["check"]["steps"]

    passed = []
    for event, fast, mutmut, cosmic_ray in product(["pull_request", "push", "workflow_dispatch"], RESULTS, RESULTS, RESULTS):
        environment = {"EVENT": event, "FAST": fast, "MUTMUT": mutmut, "COSMIC_RAY": cosmic_ray}
        # С этими флагами GitHub запускает шаг с shell: bash.
        finished = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail"], input=step["run"], env=environment, capture_output=True, text=True, check=False
        )
        assert finished.stdout == f"{event}: fast {fast}, mutmut {mutmut}, cosmic-ray {cosmic_ray}\n"
        if finished.returncode == 0:
            passed.append((event, fast, mutmut, cosmic_ray))

    assert passed == [
        ("pull_request", "success", "success", "success"),
        ("push", "success", "skipped", "skipped"),
        ("workflow_dispatch", "success", "success", "success"),
    ]


def test_no_job_hangs(workflow: dict[Any, Any]) -> None:
    # Без предела зависшая часть держит обязательную проверку 6 часов.
    assert [name for name, job in workflow["jobs"].items() if not 0 < job.get("timeout-minutes", 0) <= 30] == []
