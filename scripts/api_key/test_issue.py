import json
import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from api_key.issue import main
from triage.infrastructure.auth import ApiKey, ApiKeys, key_hash
from triage.infrastructure.config import Settings

# Вид `secrets.token_urlsafe(32)`.
KEY = r"[A-Za-z0-9_-]{43}"
VARIABLE = "TRIAGE_API_KEYS="


@pytest.fixture(autouse=True)
def directory(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Пустой рабочий каталог и окружение без `TRIAGE_*`: ошибка скрипта не тронет настоящий `.env`.

    Не tmp_path: под форками mutmut он даёт suspicious.
    """
    for name in [name for name in os.environ if name.startswith("TRIAGE_")]:
        monkeypatch.delenv(name)
    with tempfile.TemporaryDirectory() as name, monkeypatch.context() as context:
        context.chdir(name)
        yield Path(name)


def issued(tenant: str, capsys: pytest.CaptureFixture[str]) -> tuple[str, dict[str, str], str]:
    """Ключ, запись и строка для `.env` — каждая на своей строке вывода ровно один раз."""
    code = main([tenant])
    lines = capsys.readouterr().out.splitlines()
    keys = [line for line in lines if re.fullmatch(KEY, line)]
    records = [line for line in lines if line.startswith("{")]
    variables = [line for line in lines if line.startswith(VARIABLE)]
    assert (code, len(keys), len(records), len(variables)) == (0, 1, 1, 1)
    # Запись — целиком: лишнее поле с ключом или чужую запись настройки приняли бы молча.
    record = json.loads(records[0])
    assert record == {"tenant": tenant, "hash": key_hash(keys[0])}
    assert json.loads(variables[0].removeprefix(VARIABLE)) == [record]
    return keys[0], record, variables[0]


def loaded_keys(directory: Path, text: str) -> ApiKeys:
    (directory / ".env").write_text(text + "\n")
    return ApiKeys(Settings().api_keys)


@pytest.mark.parametrize("tenant", ["acme", "globex-2"])
def test_printed_env_line_lets_the_key_in(
    tenant: str, directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key, record, variable = issued(tenant, capsys)

    assert loaded_keys(directory, variable).entry_of(key) == ApiKey.model_validate(record)


def test_printed_record_extends_existing_list(directory: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first_key, first, _ = issued("acme", capsys)
    second_key, second, _ = issued("globex", capsys)

    keys = loaded_keys(directory, VARIABLE + json.dumps([first, second]))

    assert [keys.entry_of(first_key), keys.entry_of(second_key)] == [ApiKey.model_validate(first), ApiKey.model_validate(second)]


def test_each_run_issues_new_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert issued("acme", capsys)[0] != issued("acme", capsys)[0]


@pytest.mark.parametrize(
    "argv",
    # "K" * 43 — ключ, вставленный вместо имени: ошибка его не повторяет.
    [[""], ["acme\n"], ["a b"], ["Acme"], ["a_b"], ["a" * 51], ["K" * 43], [], ["acme", "globex"]],
    ids=["empty", "newline", "space", "upper", "underscore", "51", "key-as-name", "no-argument", "extra-argument"],
)
def test_refuses_without_printing_key(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    code = main(argv)

    out, err = capsys.readouterr()
    assert (code, out, "TENANT" in err, re.search(KEY, err)) == (1, "", True, None)


def test_hints_what_to_do_with_existing_keys(capsys: pytest.CaptureFixture[str]) -> None:
    main(["acme"])

    out = capsys.readouterr().out
    assert ("добавить запись в список TRIAGE_API_KEYS" in out, "молча заменит первую" in out) == (True, True)


@pytest.mark.parametrize("before", [{}, {".env": "TRIAGE_ENV=dev\nTRIAGE_API_KEYS=[]\n"}], ids=["no-env", "has-env"])
def test_leaves_working_directory_alone(before: dict[str, str], directory: Path) -> None:
    # `.env` правит человек: скрипт не знает, есть ли там уже ключи.
    for name, text in before.items():
        (directory / name).write_text(text)

    main(["acme"])

    assert {path.name: path.read_text() for path in directory.iterdir()} == before
