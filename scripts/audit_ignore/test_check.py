import tempfile
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

import pytest

from audit_ignore.check import main, problems, vuln_ids

TODAY = date(2026, 12, 6)
# Дата далеко в будущем: main берёт сегодняшнюю дату, тест не должен устаревать.
ENTRY = "GHSA-w596-4wvx-j9j6  # уязвимость только в dev-зависимости; пересмотр до 2999-01-01"
FORMAT = "формат — ID  # причина; пересмотр до ГГГГ-ММ-ДД"

IgnoreFile = Callable[[str], Path]


@pytest.fixture
def ignore_file() -> Iterator[IgnoreFile]:
    # Не tmp_path: под форками mutmut он даёт suspicious (см. context_gen/conftest.py).
    with tempfile.TemporaryDirectory() as directory:

        def write(text: str) -> Path:
            path = Path(directory) / ".pip-audit-ignore"
            path.write_text(text)
            return path

        yield write


def test_accepts_entry_with_reason_and_review_date() -> None:
    assert problems(ENTRY + "\n", TODAY) == []
    assert vuln_ids(ENTRY + "\n") == ["GHSA-w596-4wvx-j9j6"]


def test_skips_comments_and_blank_lines() -> None:
    text = "# Формат: ID  # причина; пересмотр до ГГГГ-ММ-ДД\n\n"

    assert problems(text, TODAY) == []
    assert vuln_ids(text) == []


@pytest.mark.parametrize(
    "line",
    [
        "GHSA-w596-4wvx-j9j6",
        "GHSA-w596-4wvx-j9j6  # причина без срока",
        "GHSA-w596-4wvx-j9j6  # ; пересмотр до 2027-03-01",
        "GHSA-w596-4wvx-j9j6  # причина; пересмотр до 2027-13-01",
        "--index-url  # флаг вместо ID; пересмотр до 2027-03-01",
    ],
    ids=["no-reason", "no-date", "empty-reason", "bad-date", "flag-as-id"],
)
def test_rejects_malformed_entry(line: str) -> None:
    assert problems(f"# комментарий\n{line}\n", TODAY) == [f"строка 2: {FORMAT}"]


@pytest.mark.parametrize(
    ("review", "expected"),
    [
        ("2026-12-06", []),
        ("2026-12-05", ["строка 1: срок пересмотра GHSA-w596-4wvx-j9j6 истёк 2026-12-05"]),
    ],
)
def test_review_date_boundary(review: str, expected: list[str]) -> None:
    line = f"GHSA-w596-4wvx-j9j6  # причина; пересмотр до {review}\n"

    assert problems(line, TODAY) == expected


def test_main_prints_ignore_args(
    ignore_file: IgnoreFile, capsys: pytest.CaptureFixture[str]
) -> None:
    second = "PYSEC-2026-1  # причина; пересмотр до 2999-01-01"
    path = ignore_file(f"{ENTRY}\n{second}\n")

    assert main([str(path)]) == 0
    assert capsys.readouterr().out == (
        "--ignore-vuln GHSA-w596-4wvx-j9j6 --ignore-vuln PYSEC-2026-1\n"
    )


def test_main_prints_nothing_for_empty_list(
    ignore_file: IgnoreFile, capsys: pytest.CaptureFixture[str]
) -> None:
    path = ignore_file("# исключений нет\n")

    assert main([str(path)]) == 0
    assert capsys.readouterr().out == ""


def test_main_reports_to_stderr_with_exit_1(
    ignore_file: IgnoreFile, capsys: pytest.CaptureFixture[str]
) -> None:
    path = ignore_file("GHSA-w596-4wvx-j9j6  # причина; пересмотр до 2000-01-01\n")

    assert main([str(path)]) == 1

    captured = capsys.readouterr()
    assert captured.err == "строка 1: срок пересмотра GHSA-w596-4wvx-j9j6 истёк 2000-01-01\n"
    assert captured.out == ""
