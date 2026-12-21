"""Цель `make api-key` целиком: имя тенанта доходит до скрипта одним аргументом. Вне мутаций: подпроцесс `make`."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
KEY = r"(?<![\w-])[A-Za-z0-9_-]{43}(?![\w-])"


def make_api_key(*arguments: str, **variables: str) -> subprocess.CompletedProcess[str]:
    """Без переменных внешнего `make`: тесты сами идут под `make check`."""
    environment = {name: value for name, value in os.environ.items() if name not in {"MAKEFLAGS", "MAKELEVEL", "MFLAGS", "TENANT"}}
    make = shutil.which("make")
    assert make is not None
    return subprocess.run(  # noqa: S603 — команда и аргументы заданы тестом
        [make, "--no-print-directory", "api-key", *arguments], cwd=ROOT, env=environment | variables, capture_output=True, text=True, check=False
    )


def tenants(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [json.loads(line)["tenant"] for line in result.stdout.splitlines() if line.startswith("{")]


@pytest.mark.parametrize(("arguments", "tenant"), [([], "dev"), (["TENANT=acme"], "acme")], ids=["default", "given"])
def test_issues_key_for_tenant(arguments: list[str], tenant: str) -> None:
    result = make_api_key(*arguments)

    # stderr обычно остаётся в логе терминала и CI: ключа там нет.
    assert (result.returncode, tenants(result), re.search(KEY, result.stderr)) == (0, [tenant], None)


def test_takes_tenant_from_environment() -> None:
    # TENANT=acme make api-key: иначе ключ молча достался бы dev.
    assert tenants(make_api_key(TENANT="acme")) == ["acme"]


def test_each_process_issues_new_key() -> None:
    first, second = (re.findall(rf"^{KEY}$", make_api_key().stdout, re.MULTILINE) for _ in range(2))

    assert (len(first), len(second), first == second) == (1, 1, False)


@pytest.mark.parametrize(
    "tenant",
    ["acme; true", "acme globex", "acme ", "`echo acme`", 'acme"; true; "', "acme'; true '"],
    ids=["command", "two-words", "trailing-space", "substitution", "double-quotes", "single-quotes"],
)
def test_tenant_is_not_parsed_by_shell(tenant: str) -> None:
    result = make_api_key(f"TENANT={tenant}")

    assert (result.returncode != 0, re.search(KEY, result.stdout + result.stderr)) == (True, None)
