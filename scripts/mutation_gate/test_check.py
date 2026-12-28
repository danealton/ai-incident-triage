"""База — настоящая, из `cosmic_ray`: смена схемы или исходов при обновлении пакета роняет тесты."""

import runpy
import shlex
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from cosmic_ray.testing import run_tests  # type: ignore[import-untyped]
from cosmic_ray.tools.filters.pragma_no_mutate import PragmaNoMutateFilter  # type: ignore[import-untyped]
from cosmic_ray.work_db import WorkDB, use_db  # type: ignore[import-untyped]
from cosmic_ray.work_item import (  # type: ignore[import-untyped]
    MutationSpec,
    WorkerOutcome,
    WorkItem,
    WorkResult,
)
from cosmic_ray.work_item import (
    TestOutcome as Outcome,  # иначе pytest примет его за класс тестов
)

from mutation_gate.check import main, problems, read

NORMAL, KILLED = WorkerOutcome.NORMAL, Outcome.KILLED
FAILED_TEST = WorkResult(NORMAL, "FAILED tests/test_a.py::test_a\npytest exit 1\n", KILLED)
FAILED_IMPORT = WorkResult(NORMAL, "pytest exit 4\n", KILLED)
SURVIVED = WorkResult(NORMAL, "2 passed\npytest exit 0\n", Outcome.SURVIVED)
BY_PRAGMA = WorkResult(WorkerOutcome.SKIPPED)
NOTHING_KILLED = ["ни один мутант не убит"]

# Задание — место мутанта и результат; None — результата нет.
Place = tuple[str, int, str, int]
Session = Callable[..., Path]


@pytest.fixture
def directory() -> Iterator[Path]:
    # Не tmp_path: под форками mutmut он даёт suspicious (см. context_gen/conftest.py).
    with tempfile.TemporaryDirectory() as name:
        yield Path(name)


@pytest.fixture
def session(directory: Path) -> Session:
    def write(*jobs: tuple[Place, Any]) -> Path:
        path = directory / "session.sqlite"
        with use_db(path, WorkDB.Mode.create) as db:
            for number, ((module, line, operator, occurrence), result) in enumerate(jobs):
                spec = MutationSpec(module, operator, occurrence, (line, 4), (line + 1, 9))
                db.add_work_item(WorkItem(job_id=f"job-{number}", mutations=(spec,)))
                if result is not None:
                    db.set_result(f"job-{number}", result)
        return path

    return write


def at(line: int, module: str = "src/a.py", operator: str = "core/AddNot", occurrence: int = 0) -> Place:
    return module, line, operator, occurrence


def found(path: Path) -> list[str]:
    return problems(read(path))


def test_mutants_killed_by_tests_are_no_problem(session: Session) -> None:
    assert found(session((at(1), FAILED_TEST), (at(2), FAILED_IMPORT))) == []


def test_survivor_is_reported_with_its_place(session: Session) -> None:
    path = session((at(1), FAILED_TEST), (at(7, "src/b.py", "core/NumberReplacer", 3), SURVIVED), (at(9), FAILED_TEST))

    assert found(path) == ["src/b.py:7 core/NumberReplacer #3: NORMAL, SURVIVED, 'pytest exit 0'"]


def test_main_fails_on_problem(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    path = session((at(1), FAILED_TEST), (at(9), SURVIVED), (at(10), SURVIVED))

    code = main([str(path)])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (
        1,
        "",
        "src/a.py:9 core/AddNot #0: NORMAL, SURVIVED, 'pytest exit 0'\nsrc/a.py:10 core/AddNot #0: NORMAL, SURVIVED, 'pytest exit 0'\n",
    )


ABNORMAL = WorkResult(WorkerOutcome.ABNORMAL, "Connect call failed")
TIMEOUT = WorkResult(NORMAL, "timeout", KILLED)


@pytest.mark.parametrize(
    ("result", "problem"),
    [
        (None, "None, None, ''"),
        (TIMEOUT, "NORMAL, KILLED, 'timeout'"),
        (ABNORMAL, "ABNORMAL, None, 'Connect call failed'"),
        (WorkResult(WorkerOutcome.SKIPPED, "Filtered git"), "SKIPPED, None, 'Filtered git'"),
    ],
    ids=["no-result", "timeout", "abnormal", "filtered"],
)
def test_main_fails_on_each_kind_of_problem(session: Session, capsys: pytest.CaptureFixture[str], result: Any, problem: str) -> None:
    code = main([str(session((at(1), FAILED_TEST), (at(2), result)))])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (1, "", f"src/a.py:2 core/AddNot #0: {problem}\n")


def test_main_prints_problems_of_all_kinds_by_place(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    path = session((at(5), None), (at(4), FAILED_TEST), (at(3), TIMEOUT), (at(2), SURVIVED), (at(1), ABNORMAL))

    code = main([str(path)])

    assert (code, capsys.readouterr().err.splitlines()) == (
        1,
        [
            "src/a.py:1 core/AddNot #0: ABNORMAL, None, 'Connect call failed'",
            "src/a.py:2 core/AddNot #0: NORMAL, SURVIVED, 'pytest exit 0'",
            "src/a.py:3 core/AddNot #0: NORMAL, KILLED, 'timeout'",
            "src/a.py:5 core/AddNot #0: None, None, ''",
        ],
    )


def test_main_fails_on_empty_session_by_relative_path(
    session: Session, directory: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    session()
    monkeypatch.chdir(directory)

    code = main(["session.sqlite"])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (1, "", "ни один мутант не убит\n")


@pytest.mark.parametrize(("killed", "skipped"), [(1, 0), (3, 1), (2, 5)])
def test_main_prints_counts(session: Session, capsys: pytest.CaptureFixture[str], killed: int, skipped: int) -> None:
    results = [BY_PRAGMA] * skipped + [FAILED_IMPORT] + [FAILED_TEST] * (killed - 1)
    path = session(*((at(line), result) for line, result in enumerate(results)))

    code = main([str(path)])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (0, f"cosmic-ray: убито {killed}, пропущено по pragma {skipped}\n", "")


def run_module(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(sys, "argv", ["mutation_gate", str(path)])
    runpy.run_module("mutation_gate", run_name="__main__")


@pytest.mark.parametrize(
    ("result", "code", "out", "err"),
    [
        (SURVIVED, 1, "", "src/a.py:1 core/AddNot #0: NORMAL, SURVIVED, 'pytest exit 0'\n"),
        (FAILED_TEST, 0, "cosmic-ray: убито 1, пропущено по pragma 0\n", ""),
    ],
    ids=["problem", "clean"],
)
def test_module_exits_with_code_of_main(
    session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], result: Any, code: int, out: str, err: str
) -> None:
    with pytest.raises(SystemExit) as caught:
        run_module(monkeypatch, session((at(1), result)))

    captured = capsys.readouterr()
    assert (caught.value.code, captured.out, captured.err) == (code, out, err)


def test_module_does_not_hide_missing_session(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(sqlite3.OperationalError):
        run_module(monkeypatch, directory / "session.sqlite")


def test_problems_are_sorted_by_place(session: Session) -> None:
    places = [
        at(1, "src/a.py", "core/AddNot", 2),
        at(1, "src/a.py", "core/AddNot", 10),
        at(1, "src/a.py", "core/NumberReplacer", 0),
        at(9, "src/a.py", "core/AddNot", 0),
        at(10, "src/a.py", "core/AddNot", 0),
        at(1, "src/b.py", "core/AddNot", 0),
    ]
    path = session(*((place, SURVIVED) for place in reversed(places)))

    assert [line.split(": ")[0] for line in found(path)] == [f"{module}:{line} {operator} #{number}" for module, line, operator, number in places]


def test_mutant_without_result_is_a_problem(session: Session) -> None:
    assert found(session((at(1), FAILED_TEST), (at(2), None))) == ["src/a.py:2 core/AddNot #0: None, None, ''"]


def test_job_without_mutation_is_a_problem(session: Session) -> None:
    path = session((at(1), FAILED_TEST))
    with use_db(path) as db:
        db.add_work_item(WorkItem(job_id="empty", mutations=()))

    assert found(path) == ["None:None None #None: None, None, ''"]


def test_empty_session_is_a_problem(session: Session) -> None:
    assert found(session()) == NOTHING_KILLED


@pytest.mark.parametrize(
    ("output", "last_line"),
    [
        *((f"FAILED tests/test_a.py::test_a\npytest exit {code}\n", f"pytest exit {code}") for code in (0, 2, 3, 5, 6, 14, 41, 127, 130, 137, 139)),
        ("FAILED tests/test_a.py::test_a\n", "FAILED tests/test_a.py::test_a"),
        ("pytest exit 1\nKilled\n", "Killed"),
        ("not pytest exit 1\n", "not pytest exit 1"),
        ("pytest exit 1 \n", "pytest exit 1 "),
        ("pytest exit 1\n\n", ""),
        ("timeout", "timeout"),
        ("", ""),
        (None, ""),
    ],
)
def test_killed_without_exit_code_of_failed_tests_is_a_problem(session: Session, output: str | None, last_line: str) -> None:
    assert found(session((at(1), FAILED_TEST), (at(2), WorkResult(NORMAL, output, KILLED)))) == [
        f"src/a.py:2 core/AddNot #0: NORMAL, KILLED, {last_line!r}"
    ]


@pytest.mark.parametrize("tests", [Outcome.INCOMPETENT, Outcome.SURVIVED, None])
def test_only_killed_counts_even_with_exit_code_of_failed_tests(session: Session, tests: Any) -> None:
    path = session((at(1), FAILED_TEST), (at(2), WorkResult(NORMAL, "pytest exit 1\n", tests)))

    assert found(path) == [f"src/a.py:2 core/AddNot #0: NORMAL, {tests and tests.name}, 'pytest exit 1'"]


@pytest.mark.parametrize("worker", [outcome for outcome in WorkerOutcome if outcome is not NORMAL])
def test_only_normal_worker_counts_even_with_exit_code_of_failed_tests(session: Session, worker: Any) -> None:
    path = session((at(1), FAILED_TEST), (at(2), WorkResult(worker, "pytest exit 1\n", KILLED)))

    assert found(path) == [f"src/a.py:2 core/AddNot #0: {worker.name}, KILLED, 'pytest exit 1'"]


@pytest.mark.parametrize(("worker", "tests"), [("CRASHED", "KILLED"), (None, "KILLED"), ("NORMAL", "CRASHED")])
def test_unknown_outcome_is_a_problem(session: Session, worker: str | None, tests: str) -> None:
    path = session((at(1), FAILED_TEST), (at(2), FAILED_TEST))
    # Нынешний WorkDB таких не запишет: это исходы, которых в cosmic-ray ещё нет.
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE work_results SET worker_outcome = ?, test_outcome = ? WHERE job_id = 'job-1'", (worker, tests))

    assert found(path) == [f"src/a.py:2 core/AddNot #0: {worker}, {tests}, 'pytest exit 1'"]


def test_skip_by_pragma_is_no_problem(session: Session) -> None:
    assert found(session((at(1), BY_PRAGMA), (at(2), FAILED_TEST))) == []


@pytest.mark.parametrize("reason", ["Filtered git", "Filtered operator", "something new", ""])
def test_skip_for_another_reason_is_a_problem(session: Session, reason: str) -> None:
    path = session((at(1), FAILED_TEST), (at(2), WorkResult(WorkerOutcome.SKIPPED, reason)))

    assert found(path) == [f"src/a.py:2 core/AddNot #0: SKIPPED, None, {reason!r}"]


def test_session_with_everything_skipped_is_a_problem(session: Session) -> None:
    assert found(session((at(1), BY_PRAGMA), (at(2), BY_PRAGMA))) == NOTHING_KILLED


def test_nothing_killed_is_not_added_to_other_problems(session: Session) -> None:
    assert found(session((at(1), BY_PRAGMA), (at(2), SURVIVED))) == ["src/a.py:2 core/AddNot #0: NORMAL, SURVIVED, 'pytest exit 0'"]


def test_missing_session_is_not_created(directory: Path) -> None:
    path = directory / "session.sqlite"

    with pytest.raises(sqlite3.OperationalError):
        read(path)

    assert not path.exists()


def test_file_of_another_format_is_an_error(directory: Path) -> None:
    path = directory / "session.sqlite"
    path.write_text("not a database, but long enough to have a header " * 10)

    with pytest.raises(sqlite3.DatabaseError):
        read(path)


def test_real_timeout_is_a_problem(session: Session) -> None:
    tests, output = run_tests(f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(60)'", 0.2)

    assert found(session((at(1), FAILED_TEST), (at(2), WorkResult(NORMAL, output, tests)))) == [
        "src/a.py:2 core/AddNot #0: NORMAL, KILLED, 'timeout'"
    ]


def test_real_pragma_filter_gives_allowed_skip(session: Session, directory: Path) -> None:
    module = directory / "a.py"
    module.write_text("w = 0\nx = 1  # pragma: no mutate\ny = 2\nz = 3\n")
    # Мутация занимает строку из at() и следующую; фильтр смотрит на последнюю.
    path = session((at(1, str(module)), None), (at(3, str(module)), None))
    with use_db(path) as db:
        PragmaNoMutateFilter().filter(db, None)

    assert found(path) == [f"{module}:3 core/AddNot #0: None, None, ''"]
