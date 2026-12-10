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


@pytest.mark.parametrize(
    ("length", "expected"),
    [(72, []), (73, ["строка 1: длина заголовка 73, максимум 72"])],
)
def test_subject_boundary(length: int, expected: list[str]) -> None:
    assert problems("з" * length + "\n") == expected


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


@pytest.mark.parametrize(
    ("length", "expected"), [(72, []), (73, ["строка 3: длина 73, максимум 72"])]
)
def test_body_line_boundary(length: int, expected: list[str]) -> None:
    line = "- " + "т" * (length - 2)

    assert problems(f"{SUBJECT}\n\n{line}\n") == expected


def test_ignores_git_comments_and_scissors() -> None:
    message = (
        f"{VALID}"
        "# Please enter the commit message for your changes.\n"
        "# ------------------------ >8 ------------------------\n"
        "diff --git a/file b/file\n"
        "+строка диффа без маркера пункта\n"
    )

    assert problems(message) == []


SHA = "4f16c80" + "0" * 33
PROSE = "тело — пункты «- » и продолжения с отступом"


def test_accepts_revert_body_generated_by_git() -> None:
    assert problems(f'Revert "{SUBJECT}"\n\nThis reverts commit {SHA}.\n') == []


def test_rejects_revert_line_without_full_sha() -> None:
    found = problems(f'Revert "{SUBJECT}"\n\nThis reverts commit 4f16c80.\n')

    assert found == [f"строка 3: {PROSE}"]


LONG = "з" * 70


@pytest.mark.parametrize(
    "subject",
    [
        "Merge remote-tracking branch 'origin/main' into feature/architecture-security",
        f'Revert "{LONG}"',
        f"fixup! {LONG}",
        f"squash! {LONG}",
        f"amend! {LONG}",
    ],
    ids=["merge", "revert", "fixup", "squash", "amend"],
)
def test_accepts_long_subject_written_by_git(subject: str) -> None:
    assert problems(subject + "\n") == []


@pytest.mark.parametrize(
    "subject",
    [f"Revert {LONG}", f"Merged {LONG}", f"fixup {LONG}"],
    ids=["revert-without-quote", "merged", "fixup-without-bang"],
)
def test_checks_length_of_subject_only_resembling_git(subject: str) -> None:
    assert problems(subject + "\n") == [
        f"строка 1: длина заголовка {len(subject)}, максимум 72"
    ]


def test_checks_body_under_subject_written_by_git() -> None:
    found = problems(f"fixup! {SUBJECT}\n\nабзац без маркера\n")

    assert found == [f"строка 3: {PROSE}"]


def test_accepts_revert_of_merge_body_generated_by_git() -> None:
    message = (
        f'Revert "{SUBJECT}"\n\n'
        f"This reverts commit {SHA}, reversing\n"
        f"changes made to {'1' * 40}.\n"
    )

    assert problems(message) == []


def test_rejects_merge_revert_line_without_full_sha() -> None:
    message = f'Revert "{SUBJECT}"\n\nThis reverts commit {SHA}, reversing\nchanges made to 1.\n'

    assert problems(message) == [f"строка 4: {PROSE}"]


def test_accepts_final_trailer_paragraph() -> None:
    message = (
        f"{VALID}\n"
        "Co-authored-by: Имя Фамилия <name@example.com>\n"
        "Signed-off-by: Daniil <d@example.com>\n"
    )

    assert problems(message) == []


def test_accepts_trailers_followed_by_editor_comments() -> None:
    message = (
        f"{VALID}\n"
        "Co-authored-by: Имя Фамилия <name@example.com>\n"
        "\n"
        "# Please enter the commit message for your changes.\n"
    )

    assert problems(message) == []


def test_rejects_trailer_among_bullets() -> None:
    found = problems(f"{SUBJECT}\n\n- пункт\nCo-authored-by: Имя <name@example.com>\n")

    assert found == [f"строка 4: {PROSE}"]


def test_rejects_trailer_paragraph_before_bullets() -> None:
    found = problems(f"{SUBJECT}\n\nCo-authored-by: Имя <name@example.com>\n\n- пункт\n")

    assert found == [f"строка 3: {PROSE}"]


def test_rejects_final_paragraph_mixing_trailer_and_prose() -> None:
    found = problems(f"{SUBJECT}\n\n- пункт\n\nCo-authored-by: Имя <n@e.com>\nи ещё текст\n")

    assert found == [f"строка 5: {PROSE}", f"строка 6: {PROSE}"]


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
