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
from mutation_gate.check import main as gate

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


def dump(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


def part(path: Path, keys: list[Key], index: int, total: int) -> list[Key]:
    path.unlink(missing_ok=True)
    write(path, keys)
    split(path, index, total)
    return pending(path)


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


# Дальше — защитные: зелёные с первого запуска, силу доказывает протокол красноты.


@pytest.mark.parametrize("total", [1, 2, 3, 5, 7])
def test_parts_together_give_the_whole_list_once(path: Path, total: int) -> None:
    parts = [part(path, SHUFFLED, index, total) for index in range(total)]

    sizes = [len(own) for own in parts]
    assert (sorted(key for own in parts for key in own), max(sizes) - min(sizes) <= 1) == (ORDER, True)


# Чужих двое, строк пять: четыре остаются перед вторым удалением.
@pytest.mark.parametrize(
    "trigger",
    [
        "BEFORE DELETE ON mutation_specs WHEN (SELECT count(*) FROM mutation_specs) = 4",
        "BEFORE DELETE ON work_items WHEN (SELECT count(*) FROM work_items) = 4",
    ],
    ids=["mutation_specs", "work_items"],
)
def test_failed_split_leaves_session_as_it_was(path: Path, trigger: str) -> None:
    write(path, SHUFFLED)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(f"CREATE TRIGGER fail {trigger} BEGIN SELECT RAISE(ABORT, 'stop'); END")
    before = dump(path)

    with pytest.raises(sqlite3.IntegrityError, match="stop"):
        split(path, 0, 2)

    assert dump(path) == before


def test_single_part_changes_nothing(path: Path) -> None:
    write(path, SHUFFLED, done=(A2,))
    before = dump(path)

    split(path, 0, 1)

    assert dump(path) == before


def test_part_out_of_range_fails_the_gate(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(path, SHUFFLED, done=(A2,))

    split(path, 2, 2)

    assert (gate([str(path)]), capsys.readouterr().err) == (1, "ни один мутант не убит\n")
