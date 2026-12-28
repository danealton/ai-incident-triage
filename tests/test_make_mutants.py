"""Рецепты `make mutants`, `mutmut` и `cosmic-ray`: порядок шагов и отказ на каждом. Вне мутаций: подпроцесс `make`."""

import os
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from cosmic_ray.testing import run_tests  # type: ignore[import-untyped]

ROOT = Path(__file__).parent.parent
# Вместо uv: пишет в calls каталог, PYTHONPATH, PYTHONPYCACHEPREFIX и аргументы, затем делает то, что задано в файле с номером вызова.
FAKE_UV = """#!/bin/sh
root="$FAKE_ROOT"
echo "${PWD#"$root"}|$PYTHONPATH|$PYTHONPYCACHEPREFIX|$*" >> "$root/calls"
number=$(wc -l < "$root/calls" | tr -d ' ')
if [ -f "$root/step-$number" ]; then . "$root/step-$number"; fi
"""
FAKE_PYTEST = """#!/bin/sh
echo out
exit "$FAKE_CODE"
"""
MUTMUT = [
    "|||run mutmut run",
    "|||run mutmut results",
    "/scripts|||run mutmut run",
    "/scripts|||run mutmut results",
]


def cosmic_ray(part: str = "0 1") -> list[str]:
    return [
        "||mutants/pycache|run python -m compileall -q -j 0 .venv",
        "|||run cosmic-ray init cosmic-ray.toml mutants/cosmic-ray.sqlite",
        "|||run cr-filter-pragma mutants/cosmic-ray.sqlite",
        f"|scripts||run python -m mutation_part mutants/cosmic-ray.sqlite {part}",
        "|||run cosmic-ray baseline cosmic-ray.toml",
        "|||run cosmic-ray exec cosmic-ray.toml mutants/cosmic-ray.sqlite",
        "|||run cosmic-ray baseline cosmic-ray.toml",
        "|scripts||run python -m mutation_gate mutants/cosmic-ray.sqlite",
    ]


CALLS = MUTMUT + cosmic_ray()
SHOW_SURVIVORS = "|||run cr-report --surviving-only --show-diff mutants/cosmic-ray.sqlite"
EXEC = CALLS.index("|||run cosmic-ray exec cosmic-ray.toml mutants/cosmic-ray.sqlite") + 1


@pytest.fixture(scope="module")
def programs() -> Iterator[Path]:
    # Одни на все тесты: первый запуск нового файла macOS проверяет, это до полсекунды.
    with tempfile.TemporaryDirectory() as name:
        for program, text in (("uv", FAKE_UV), ("pytest", FAKE_PYTEST)):
            path = Path(name) / program
            path.write_text(text)
            path.chmod(0o755)
        yield Path(name)


@pytest.fixture
def project(programs: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    # Рецепт удаляет mutants/ и scripts/mutants: только во временном каталоге.
    with tempfile.TemporaryDirectory() as name:
        root = Path(name).resolve()
        for directory in ("src/package/deep", "scripts"):
            (root / directory).mkdir(parents=True)
        shutil.copy(ROOT / "Makefile", root)
        (root / "src" / "package" / "a.py").write_text("x = 1\n")
        (root / "src" / "package" / "deep" / "b.py").write_text("y = 1\n")
        monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_ROOT", str(root))
        yield root


def run_make(project: Path, *arguments: str) -> tuple[int, list[str], str]:
    """Код возврата, вызовы uv и весь вывод. Без переменных внешнего `make`: тесты сами идут под `make check`."""
    outer = {"MAKEFLAGS", "MAKELEVEL", "MFLAGS", "PYTHONPATH", "PYTHONPYCACHEPREFIX"}
    environment = {name: value for name, value in os.environ.items() if name not in outer}
    make = shutil.which("make")
    assert make is not None
    result = subprocess.run(  # noqa: S603 — команда и аргументы заданы тестом
        [make, "--no-print-directory", *arguments], cwd=project, env=environment, capture_output=True, text=True, check=False
    )
    calls = project / "calls"
    return result.returncode, calls.read_text().splitlines() if calls.exists() else [], result.stdout + result.stderr


def restored(output: str) -> bool:
    """Нет отказа сверки src/. С начала строки: сам рецепт make печатает целиком, вместе с этим текстом."""
    return not any(line.startswith("cosmic-ray не восстановил src/") for line in output.splitlines())


@pytest.mark.parametrize(
    ("arguments", "steps"),
    [
        (["mutants"], CALLS),
        (["mutmut"], MUTMUT),
        (["cosmic-ray"], cosmic_ray()),
        (["cosmic-ray", "PART=3", "PARTS=8"], cosmic_ray("3 8")),
        # Полный гейт остаётся полным.
        (["mutants", "PART=3", "PARTS=8"], CALLS),
    ],
    ids=["mutants", "mutmut", "cosmic-ray", "part", "mutants-ignores-part"],
)
def test_steps_go_in_order(project: Path, arguments: list[str], steps: list[str]) -> None:
    code, calls, output = run_make(project, *arguments)

    assert (code, calls, restored(output)) == (0, steps, True)


@pytest.mark.parametrize(("target", "left"), [("mutants", [False, False]), ("mutmut", [False, False]), ("cosmic-ray", [False, True])])
def test_cache_of_previous_run_is_removed_before_first_step(project: Path, target: str, left: list[bool]) -> None:
    # Выжившие из кэша mutmut могут не перепроверяться, а init не пишет поверх базы с результатами.
    for directory in ("mutants", "scripts/mutants"):
        (project / directory).mkdir()
        (project / directory / "stale").touch()
    (project / "step-1").write_text('ls -d "$root/mutants/stale" "$root/scripts/mutants/stale" > "$root/seen" 2>/dev/null\n')

    run_make(project, target)

    seen = (project / "seen").read_text().splitlines()
    assert [str(project / directory / "stale") in seen for directory in ("mutants", "scripts/mutants")] == left


def test_mutmut_results_are_read_from_the_run(project: Path) -> None:
    # Удалённый до чтения кэш — пустой список выживших, то есть зелёный гейт.
    for run in (1, 3):
        (project / f"step-{run}").write_text("mkdir -p mutants; touch mutants/made\n")
        (project / f"step-{run + 1}").write_text("[ -e mutants/made ] || exit 1\n")

    code, calls, _ = run_make(project, "mutmut")

    assert (code, calls) == (0, MUTMUT)


def test_compiled_libraries_live_until_the_end(project: Path) -> None:
    (project / "step-1").write_text("mkdir mutants/pycache; touch mutants/pycache/made\n")
    for step in range(2, len(cosmic_ray()) + 1):
        (project / f"step-{step}").write_text("[ -e mutants/pycache/made ] || exit 1\n")

    code, calls, _ = run_make(project, "cosmic-ray")

    assert (code, calls) == (0, cosmic_ray())


def test_part_from_environment_is_ignored(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PART", "3")
    monkeypatch.setenv("PARTS", "8")

    assert run_make(project, "cosmic-ray")[1] == cosmic_ray()


def test_parallel_make_keeps_order(project: Path) -> None:
    # cosmic-ray не начинает, пока mutmut копирует src/.
    (project / "step-1").write_text("sleep 1\n")

    code, calls, _ = run_make(project, "-j4", "mutants")

    assert (code, calls) == (0, CALLS)


@pytest.mark.parametrize("step", range(1, len(CALLS) + 1), ids=[f"{number}-{call.split()[-1]}" for number, call in enumerate(CALLS, 1)])
def test_failed_step_stops_the_gate(project: Path, step: int) -> None:
    (project / f"step-{step}").write_text("exit 1\n")

    code, calls, _ = run_make(project, "mutants")

    assert (code != 0, calls[:step]) == (True, CALLS[:step])
    # После отказа — ни одного следующего шага: только показ выживших после сверки.
    assert calls[step:] == ([SHOW_SURVIVORS] if step == len(CALLS) else [])


def test_failed_check_shows_problems_and_diff(project: Path) -> None:
    (project / f"step-{len(CALLS)}").write_text("echo 'a.py:1 AddNot' >&2; exit 1\n")
    (project / f"step-{len(CALLS) + 1}").write_text("echo '--- mutation diff ---'\n")

    _, _, output = run_make(project, "mutants")

    assert {"a.py:1 AddNot", "--- mutation diff ---"} <= set(output.splitlines())


@pytest.mark.parametrize("step", [2, 4], ids=["src", "scripts"])
def test_mutmut_survivor_fails_the_gate(project: Path, step: int) -> None:
    (project / f"step-{step}").write_text("echo 'x_main__mutmut_1: survived'\n")

    code, calls, output = run_make(project, "mutants")

    assert (code != 0, calls, "x_main__mutmut_1: survived" in output) == (True, CALLS[:step], True)


@pytest.mark.parametrize("code", [0, 1], ids=["exec-passed", "exec-failed"])
def test_changed_source_fails_the_gate(project: Path, code: int) -> None:
    # cosmic-ray оставил мутанта — и при успехе, и при своём падении.
    (project / f"step-{EXEC}").write_text(f'echo "y = 2" > "$root/src/package/deep/b.py"; exit {code}\n')

    result, calls, output = run_make(project, "mutants")

    assert (result != 0, calls, restored(output)) == (True, CALLS[:EXEC], False)


# С целым src/ гейт останавливает сам сигнал, с испорченным отвечает ещё и сверка.
@pytest.mark.parametrize("damage", ["", 'echo "x = 2" > "$root/src/package/a.py"; '], ids=["intact", "damaged"])
@pytest.mark.parametrize("signal", ["INT", "TERM"])
def test_interrupt_stops_the_gate_and_checks_source(project: Path, signal: str, damage: str) -> None:
    # Сигнал — только оболочке шага: при Ctrl+C его получил бы и сам make.
    (project / f"step-{EXEC}").write_text(f"{damage}kill -{signal} $PPID\n")

    code, calls, output = run_make(project, "mutants")

    assert (code != 0, calls, restored(output)) == (True, CALLS[:EXEC], not damage)


@pytest.mark.parametrize(
    ("uv", "code", "outcome", "last_line"),
    [
        ('shift; exec "$@"', 0, "survived", "pytest exit 0"),
        ('shift; exec "$@"', 1, "killed", "pytest exit 1"),
        ('shift; exec "$@"', 4, "killed", "pytest exit 4"),
        ("exit 1", 0, "killed", ""),
    ],
    ids=["passed", "failed", "import", "uv-broken"],
)
def test_test_command_reports_exit_code_of_pytest(
    project: Path, monkeypatch: pytest.MonkeyPatch, uv: str, code: int, outcome: str, last_line: str
) -> None:
    (project / "step-1").write_text(f"{uv}\n")
    monkeypatch.setenv("FAKE_CODE", str(code))
    command = tomllib.loads((ROOT / "cosmic-ray.toml").read_text())["cosmic-ray"]["test-command"]

    tests, output = run_tests(command, 30)

    assert (tests.value, (output.splitlines() or [""])[-1]) == (outcome, last_line)
