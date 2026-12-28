"""База — настоящая, из `cosmic_ray`: смена схемы при обновлении пакета роняет тесты."""

import runpy
import sqlite3
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from cosmic_ray.work_db import WorkDB, use_db  # type: ignore[import-untyped]
from cosmic_ray.work_item import MutationSpec, WorkerOutcome, WorkItem, WorkResult  # type: ignore[import-untyped]

from mutation_part.split import main, split

# Место мутанта: файл, оператор, номер вхождения.
Key = tuple[str, str, int]

A0, A2, A10 = ("src/a.py", "core/AddNot", 0), ("src/a.py", "core/AddNot", 2), ("src/a.py", "core/AddNot", 10)
A_NUMBER, B0 = ("src/a.py", "core/NumberReplacer", 0), ("src/b.py", "core/AddNot", 0)
ORDER = [A0, A2, A10, A_NUMBER, B0]
SHUFFLED = [B0, A10, A_NUMBER, A0, A2]


@pytest.fixture
def path() -> Iterator[Path]:
    # Не tmp_path: под форками mutmut он даёт suspicious (см. context_gen/conftest.py).
    with tempfile.TemporaryDirectory() as name:
        yield Path(name) / "session.sqlite"


def write(path: Path, keys: list[Key], done: tuple[Key, ...] = (), outcome: Any = WorkerOutcome.SKIPPED) -> None:
    with use_db(path, WorkDB.Mode.create) as db:
        for number, key in enumerate(keys):
            module, operator, occurrence = key
            # Строка убывает: порядок по месту в файле дал бы другое деление.
            spec = MutationSpec(module, operator, occurrence, (100 - number, 0), (100 - number, 9))
            db.add_work_item(WorkItem(job_id=f"job-{number}", mutations=(spec,)))
            if key in done:
                db.set_result(f"job-{number}", WorkResult(outcome))


def places(items: Iterable[Any]) -> list[Key]:
    return sorted((str(spec.module_path), spec.operator_name, spec.occurrence) for item in items for spec in item.mutations)


def pending(path: Path) -> list[Key]:
    """Что прогонит `cosmic-ray exec`. Список, а не множество: повтор тоже виден."""
    with use_db(path) as db:
        return places(db.pending_work_items)


@pytest.mark.parametrize(
    ("index", "total", "own"),
    [(0, 2, [A0, A10, B0]), (1, 2, [A2, A_NUMBER]), (0, 3, [A0, A_NUMBER]), (1, 3, [A2, B0]), (2, 3, [A10])],
)
def test_part_keeps_every_nth_mutant_by_place(path: Path, index: int, total: int, own: list[Key]) -> None:
    write(path, SHUFFLED)

    split(path, index, total)

    assert pending(path) == own


def test_mutants_of_other_parts_leave_no_rows(path: Path) -> None:
    # Описание без задания не видят ни exec, ни mutation_gate.
    write(path, SHUFFLED)

    split(path, 1, 2)

    with closing(sqlite3.connect(path)) as connection:
        jobs = [sorted(connection.execute(query)) for query in ("SELECT job_id FROM work_items", "SELECT job_id FROM mutation_specs")]
    assert jobs == [[("job-2",), ("job-4",)]] * 2


@pytest.mark.parametrize("outcome", [WorkerOutcome.SKIPPED, WorkerOutcome.NORMAL])
@pytest.mark.parametrize(("index", "own"), [(0, [A0, A_NUMBER]), (1, [A10])])
def test_mutants_with_result_stay_in_every_part_and_do_not_shift_it(path: Path, index: int, own: list[Key], outcome: Any) -> None:
    write(path, SHUFFLED, done=(A2, B0), outcome=outcome)

    split(path, index, 2)

    with use_db(path) as db:
        done = places(item for item, _ in db.completed_work_items)
    assert (pending(path), done) == (own, [A2, B0])


def test_missing_session_is_not_created(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Путь относительный, как в Makefile.
    monkeypatch.chdir(path.parent)

    with pytest.raises(sqlite3.OperationalError):
        split(Path(path.name), 0, 2)

    assert not path.exists()


@pytest.mark.parametrize(("index", "text"), [("0", "часть 1 из 3, мутантов 2 из 4"), ("1", "часть 2 из 3, мутантов 1 из 4")])
def test_main_prints_part_from_one_and_counts(path: Path, capsys: pytest.CaptureFixture[str], index: str, text: str) -> None:
    write(path, SHUFFLED, done=(A2,))

    code = main([str(path), index, "3"])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (0, f"cosmic-ray: {text}\n", "")


def test_module_splits_session_from_command_line(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(path, SHUFFLED)
    monkeypatch.setattr(sys, "argv", ["mutation_part", str(path), "1", "2"])

    with pytest.raises(SystemExit) as caught:
        runpy.run_module("mutation_part", run_name="__main__")

    assert (caught.value.code, pending(path)) == (0, [A2, A_NUMBER])
