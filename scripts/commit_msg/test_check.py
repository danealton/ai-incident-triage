import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from commit_msg.check import main, problems

SUBJECT = "ДЗ №4: формат сообщения коммита"
VALID = f"""{SUBJECT}

- Первый пункт с продолжением,
  которое идёт с отступом.
- Пункт со вложенными:
  - вложенный пункт;
  - ещё один.
"""

MessageFile = Callable[[str], Path]


@pytest.fixture
def message_file() -> Iterator[MessageFile]:
    # Не tmp_path: под форками mutmut он даёт suspicious (см. context_gen/conftest.py).
    with tempfile.TemporaryDirectory() as directory:

        def write(text: str) -> Path:
            path = Path(directory) / "COMMIT_EDITMSG"
            path.write_text(text)
            return path

        yield write


def test_accepts_subject_only() -> None:
    assert problems(SUBJECT + "\n") == []


def test_accepts_bullets_with_continuation_and_nesting() -> None:
    assert problems(VALID) == []


@pytest.mark.parametrize(("length", "count"), [(72, 0), (73, 1)])
def test_subject_boundary(length: int, count: int) -> None:
    found = problems("з" * length + "\n")

    assert len(found) == count
    assert all("73" in problem for problem in found)


def test_rejects_empty_subject() -> None:
    assert problems("\n\n- пункт\n") == ["строка 1: пустой заголовок"]


def test_rejects_empty_message() -> None:
    assert problems("") == ["строка 1: пустой заголовок"]


def test_requires_blank_second_line() -> None:
    found = problems(f"{SUBJECT}\n- пункт сразу под заголовком\n")

    assert found == ["строка 2: после заголовка нужна пустая строка"]


def test_rejects_prose_line() -> None:
    found = problems(f"{SUBJECT}\n\n- пункт\nабзац без маркера\n")

    assert len(found) == 1
    assert "строка 4" in found[0]


def test_checks_lines_after_blank_line() -> None:
    found = problems(f"{SUBJECT}\n\n- пункт\n\nабзац после пустой строки\n")

    assert len(found) == 1
    assert "строка 5" in found[0]


def test_rejects_continuation_before_first_bullet() -> None:
    found = problems(f"{SUBJECT}\n\n  продолжение без пункта\n- пункт\n")

    assert len(found) == 1
    assert "строка 3" in found[0]


@pytest.mark.parametrize(("length", "count"), [(72, 0), (73, 1)])
def test_body_line_boundary(length: int, count: int) -> None:
    line = "- " + "т" * (length - 2)
    found = problems(f"{SUBJECT}\n\n{line}\n")

    assert len(found) == count
    assert all("строка 3" in problem and "73" in problem for problem in found)


def test_ignores_git_comments_and_scissors() -> None:
    message = (
        f"{VALID}"
        "# Please enter the commit message for your changes.\n"
        "# ------------------------ >8 ------------------------\n"
        "diff --git a/file b/file\n"
        "+строка диффа без маркера пункта\n"
    )

    assert problems(message) == []


def test_main_reports_to_stderr_with_exit_1(
    message_file: MessageFile, capsys: pytest.CaptureFixture[str]
) -> None:
    path = message_file(f"{SUBJECT}\n\nабзац без маркера\n")

    assert main([str(path)]) == 1

    captured = capsys.readouterr()
    assert "строка 3" in captured.err
    assert captured.out == ""


def test_main_exit_0_for_valid(
    message_file: MessageFile, capsys: pytest.CaptureFixture[str]
) -> None:
    path = message_file(VALID)

    assert main([str(path)]) == 0
    assert capsys.readouterr().err == ""
