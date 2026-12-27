"""API-ключи: по ключу находится его запись, всё остальное — «ключа нет» (спека 05, раздел 1; спека 06, раздел 7)."""

import hashlib
import logging

import pytest

from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import Tenant
from triage.infrastructure.auth import ApiKey, ApiKeys, key_hash

ACME = Tenant("acme")
GLOBEX = Tenant("globex")
# 43 символа и весь алфавит `secrets.token_urlsafe(32)`: регистры, цифры, `-` и `_`; значения заведомо фейковые.
ACME_KEY = "Acme_First-Key1".ljust(43, "a")
ACME_SECOND_KEY = "acme-second-key".ljust(43, "b")
ACME_THIRD_KEY = "acme-third-key".ljust(43, "e")
GLOBEX_KEY = "globex-key".ljust(43, "c")
UNKNOWN_KEY = "unknown-key".ljust(43, "d")


def sha256(key: str) -> str:
    """Ожидаемый хеш — из `hashlib`, а не из проверяемого `key_hash`."""
    return hashlib.sha256(key.encode()).hexdigest()


def entry(tenant: Tenant, key: str, services: ServiceScope | None = None) -> ApiKey:
    return ApiKey(tenant=tenant, hash=sha256(key)) if services is None else ApiKey(tenant=tenant, hash=sha256(key), services=services)


@pytest.mark.parametrize("key", [ACME_KEY, "ключ-é"])
def test_key_hash_is_sha256_hex(key: str) -> None:
    assert key_hash(key) == sha256(key)


@pytest.mark.parametrize("step", [1, -1], ids=["as-listed", "reversed"])
def test_each_key_gives_its_own_entry(step: int) -> None:
    # Область — у ключа, а не у тенанта: у двух ключей acme она разная, у третьего её нет.
    first = entry(ACME, ACME_KEY, frozenset({"db"}))
    second = entry(ACME, ACME_SECOND_KEY, ALL_SERVICES)
    third = entry(ACME, ACME_THIRD_KEY)
    globex = entry(GLOBEX, GLOBEX_KEY, frozenset({"web", "mail"}))
    keys = ApiKeys([first, globex, second, third][::step])

    # Повтор — ключ не одноразовый; неизвестный после верных — прошлая запись не запоминается;
    # верный после неизвестного — чужой отказ не закрывает вход остальным.
    asked = (ACME_KEY, GLOBEX_KEY, ACME_SECOND_KEY, ACME_THIRD_KEY, ACME_KEY, UNKNOWN_KEY, ACME_KEY)
    found = [keys.entry_of(key) for key in asked]

    assert found == [first, globex, second, third, first, None, first]


@pytest.mark.parametrize(
    "key",
    [
        UNKNOWN_KEY,
        "",
        " " + ACME_KEY,
        ACME_KEY + " ",
        ACME_KEY + "\n",
        ACME_KEY + "\t",
        ACME_KEY.upper(),
        ACME_KEY.lower(),
        ACME_KEY + "x",
        ACME_KEY + "é",
        # Схему отрезает HTTP-слой: поиск принимает только сам ключ.
        "Bearer " + ACME_KEY,
        "ё" * 43,
        # Хеш вместо ключа: утёкшая настройка не открывает вход.
        sha256(ACME_KEY),
    ],
    ids=["unknown", "empty", "leading-space", "trailing-space", "newline", "tab", "upper", "lower", "longer", "longer-non-ascii", "with-scheme", "non-ascii", "hash"],
)
def test_wrong_key_gives_no_entry(key: str) -> None:
    keys = ApiKeys([entry(ACME, ACME_KEY), entry(GLOBEX, GLOBEX_KEY)])

    assert keys.entry_of(key) is None


@pytest.mark.parametrize("position", range(64))
def test_hash_is_compared_in_full(position: int) -> None:
    valid = sha256(ACME_KEY)
    changed = valid[:position] + ("1" if valid[position] == "0" else "0") + valid[position + 1 :]
    keys = ApiKeys([ApiKey(tenant=ACME, hash=changed)])

    assert keys.entry_of(ACME_KEY) is None


def test_without_entries_no_key_gives_entry() -> None:
    keys = ApiKeys([])

    assert [keys.entry_of(key) for key in (ACME_KEY, "")] == [None, None]


def test_key_and_hash_stay_out_of_logs_and_output(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    keys = ApiKeys([entry(ACME, ACME_KEY)])

    keys.entry_of(ACME_KEY)
    keys.entry_of(UNKNOWN_KEY)

    # Поля записи — отдельно: `extra` в тексте лога не виден. Начало секрета — тоже утечка.
    shown = caplog.text + str([vars(record) for record in caplog.records]) + "".join(capsys.readouterr())
    secrets = [ACME_KEY, UNKNOWN_KEY, sha256(ACME_KEY), sha256(UNKNOWN_KEY)]
    assert [secret[:8] in shown for secret in secrets] == [False] * 4


def test_hash_stays_out_of_keys_text() -> None:
    keys = ApiKeys([entry(ACME, ACME_KEY)])

    assert sha256(ACME_KEY)[:8] not in repr(keys) + str(keys)
