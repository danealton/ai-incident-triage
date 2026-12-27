import hashlib
import json
import logging
import os
import traceback
from pathlib import Path
from typing import Any

import pytest
from apps import TEST_API_KEYS
from leaks import leaked_parts
from pydantic import AnyHttpUrl, Secret, ValidationError

from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import Tenant, TriagerKind
from triage.infrastructure.auth import ApiKey
from triage.infrastructure.config import Settings

# Заведомо фейковые значения: настоящий ключ в тестах не нужен.
VALID_KEY = "sk-test-" + "x" * 24
# Не из ASCII: невалиден по правилу ключа (спека 04, раздел 2.1).
INVALID_KEY = "sk-тест-секрет"
# Невалидные ключи — не короче 20 символов: прежнее правило «≥ 20» их бы приняло.
LONG = "x" * 20
# Ключ клиента: 43 символа, как у `secrets.token_urlsafe(32)`; хеш вычисляется — вписанный gitleaks принял бы за секрет.
API_KEY = "Raw_Client-Key1".ljust(35, "z") + "_Tail-42"
API_KEY_HASH = hashlib.sha256(API_KEY.encode()).hexdigest()
OTHER_HASH = hashlib.sha256(b"other").hexdigest()
NO_API_KEYS = "Value error, no API keys: run `make api-key TENANT=acme` and set TRIAGE_API_KEYS"
QUERY_ERROR = "Value error, query and fragment in URL are not allowed: the SDK breaks the path after a query, a fragment is never sent"


def load(**values: Any) -> Settings:
    """Настройки без чтения `.env`: тест не зависит от локального файла с секретами.

    Ключ — сырой строкой, как из окружения: готовый Secret замаскировал бы его
    в ошибке и без hide_input_in_errors.
    """
    # _env_file — параметр pydantic-settings, mypy без плагина его не видит.
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture(autouse=True)
def no_triage_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """`TRIAGE_*` разработчика и CI не меняют проверки; тест ставит нужную переменную сам."""
    for name in [name for name in os.environ if name.startswith("TRIAGE_")]:
        monkeypatch.delenv(name)
    # Ключ клиента обязателен: без него отказ был бы не в проверяемом поле.
    monkeypatch.setenv("TRIAGE_API_KEYS", TEST_API_KEYS)


def rejected_fields(error: ValidationError) -> list[str | int]:
    """Поля, на которых упала валидация: отказ должен быть ровно в проверяемом поле."""
    return [detail["loc"][0] for detail in error.errors()]


def test_validation_error_does_not_echo_invalid_key() -> None:
    with pytest.raises(ValidationError) as error:
        load(llm_api_key=INVALID_KEY)

    assert ("llm_api_key" in str(error.value), INVALID_KEY in str(error.value)) == (True, False)


def test_validation_error_does_not_echo_key_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", INVALID_KEY)

    with pytest.raises(ValidationError) as error:
        load()

    assert ("llm_api_key" in str(error.value), INVALID_KEY in str(error.value)) == (True, False)


@pytest.mark.parametrize("field", ["llm_base_url", "embedding_base_url"])
@pytest.mark.parametrize(
    "url",
    [
        "ftp://user:sk-secret@h",
        "https://user:sk-secret@h/v1",
        "https://:sk-secret@h/v1",
        "https://sk-secret@h/v1",
        "https://h/v1?api-key=sk-secret",
        "https://h/v1#sk-secret",
    ],
)
def test_validation_error_does_not_echo_base_url_secrets(
    url: str,
    field: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(1)
    monkeypatch.setenv(f"TRIAGE_{field.upper()}", url)

    with pytest.raises(ValidationError) as error:
        load()

    shown = "".join(traceback.format_exception(error.value))
    assert (rejected_fields(error.value), leaked_parts(("sk-secret",), shown, caplog, capsys)) == ([field], [])


def test_base_url_credentials_error_points_to_key_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    # Закрыт после кода: мутационный прогон зелёного — выживали мутанты текста сообщения.
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "https://user:pass@h/v1")

    with pytest.raises(ValidationError) as error:
        load()

    assert "Value error, credentials in URL are not allowed, use TRIAGE_LLM_API_KEY" in str(error.value)


@pytest.mark.parametrize("credentials", ["user:pass", "user", ":pass"])
def test_embedding_url_credentials_error_does_not_point_to_chat_key(
    credentials: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ключ чата на адрес эмбеддингов не уходит (спека 06, раздел 7): совет задать его был бы неверным.
    monkeypatch.setenv("TRIAGE_EMBEDDING_BASE_URL", f"https://{credentials}@h/v1")

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["msg"] for detail in error.value.errors()] == [
        "Value error, credentials in URL are not allowed: embeddings are called without a key"
    ]


@pytest.mark.parametrize("name", ["LLM_BASE_URL", "EMBEDDING_BASE_URL"])
def test_base_url_query_error_explains_why(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(f"TRIAGE_{name}", "https://h/v1?api-version=1")

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["msg"] for detail in error.value.errors()] == [QUERY_ERROR]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TRIAGER", "gpt"),
        ("TRIAGER", "LLM"),
        ("LLM_BASE_URL", "ftp://h"),
        ("LLM_BASE_URL", "localhost:11434"),
        ("LLM_BASE_URL", ""),
        # Ключ задаётся только через LLM_API_KEY: кредлы в URL видны в repr настроек.
        ("LLM_BASE_URL", "https://user:pass@h/v1"),
        ("LLM_BASE_URL", "https://user@h/v1"),
        ("LLM_BASE_URL", "https://:pass@h/v1"),
        # SDK дописывает путь после query: ...?a=1chat/completions (журнал спеки, цикл 4c).
        ("LLM_BASE_URL", "https://h/v1?api-version=1"),
        ("LLM_BASE_URL", "https://h/v1?"),
        ("LLM_BASE_URL", "https://h/v1#frag"),
        ("LLM_BASE_URL", "https://h/v1#"),
        ("EMBEDDING_BASE_URL", "ftp://h"),
        ("EMBEDDING_BASE_URL", "localhost:11434"),
        ("EMBEDDING_BASE_URL", ""),
        ("EMBEDDING_BASE_URL", "https://user:pass@h/v1"),
        ("EMBEDDING_BASE_URL", "https://user@h/v1"),
        ("EMBEDDING_BASE_URL", "https://:pass@h/v1"),
        ("EMBEDDING_BASE_URL", "https://h/v1?api-version=1"),
        ("EMBEDDING_BASE_URL", "https://h/v1?"),
        ("EMBEDDING_BASE_URL", "https://h/v1#frag"),
        ("EMBEDDING_BASE_URL", "https://h/v1#"),
        # Path("") — текущий каталог: индексы молча легли бы в него.
        ("KNOWLEDGE_DIR", ""),
        ("LLM_MODEL", ""),
        ("LLM_API_KEY", ""),
        ("LLM_API_KEY", "   "),
        ("LLM_API_KEY", " " * 20),
        ("LLM_API_KEY", "\t" * 20),
        ("LLM_API_KEY", "ключ" * 5),
        ("LLM_API_KEY", " " + LONG),
        ("LLM_API_KEY", LONG + " "),
        ("LLM_API_KEY", "x" * 10 + " " + "x" * 10),
        ("LLM_API_KEY", LONG + "\n"),
        ("LLM_API_KEY", LONG + "\r\n"),
        ("LLM_API_KEY", LONG + "\x7f"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "-1"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("LLM_TIMEOUT_SECONDS", "nan"),
        ("LLM_TIMEOUT_SECONDS", "1e309"),
        ("LLM_MAX_TOKENS", "0"),
        ("LLM_MAX_TOKENS", "8193"),
        # SDK принимает "max", спека — нет; пустое значение — отказ, а не «не задано».
        ("LLM_REASONING_EFFORT", "max"),
        ("LLM_REASONING_EFFORT", ""),
        # Только нижний регистр, как у uvicorn --log-level; пустое значение — отказ.
        ("LOG_LEVEL", "verbose"),
        ("LOG_LEVEL", "INFO"),
        ("LOG_LEVEL", ""),
        # Ровно четыре уровня спеки: critical и trace есть у uvicorn, но не у нас.
        ("LOG_LEVEL", "critical"),
    ],
)
def test_rejects_invalid_value_from_environment(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(f"TRIAGE_{name}", value)

    with pytest.raises(ValidationError) as error:
        load()

    assert rejected_fields(error.value) == [name.lower()]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("llm_base_url", AnyHttpUrl("https://user:pass@h/v1")),
        ("llm_base_url", AnyHttpUrl("https://h/v1?api-version=1")),
        ("llm_base_url", AnyHttpUrl("https://h/v1#frag")),
        ("embedding_base_url", AnyHttpUrl("https://user:pass@h/v1")),
        ("embedding_base_url", AnyHttpUrl("https://h/v1?api-version=1")),
        ("embedding_base_url", AnyHttpUrl("https://h/v1#frag")),
        ("llm_api_key", Secret(LONG + " ")),
    ],
)
def test_rejects_invalid_instance_passed_to_constructor(field: str, value: object) -> None:
    with pytest.raises(ValidationError) as error:
        load(**{field: value})

    assert rejected_fields(error.value) == [field]


@pytest.mark.parametrize(("value", "kind"), [("llm", TriagerKind.LLM), ("heuristic", TriagerKind.HEURISTIC)])
def test_reads_triager_kind_from_environment(
    value: str, kind: TriagerKind, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRIAGE_TRIAGER", value)

    assert load().triager is kind


def test_triager_defaults_to_heuristics() -> None:
    assert load().triager is TriagerKind.HEURISTIC


@pytest.mark.parametrize("key", ["x", "!~"])
def test_accepts_short_printable_key(key: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", key)

    settings = load()

    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == key


@pytest.mark.parametrize(
    ("name", "value", "parsed"),
    [
        ("LLM_MODEL", "x", "x"),
        ("LLM_MAX_TOKENS", "1", 1),
        ("LLM_MAX_TOKENS", "8192", 8192),
        ("LLM_TIMEOUT_SECONDS", "0.001", 0.001),
        ("LLM_REASONING_EFFORT", "none", "none"),
        ("LLM_REASONING_EFFORT", "low", "low"),
        ("LLM_REASONING_EFFORT", "medium", "medium"),
        ("LLM_REASONING_EFFORT", "high", "high"),
    ],
)
def test_accepts_boundary_value_from_environment(
    name: str, value: str, parsed: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(f"TRIAGE_{name}", value)

    assert getattr(load(), name.lower()) == parsed


def test_reasoning_effort_is_unset_by_default() -> None:
    assert load().llm_reasoning_effort is None


def test_base_url_without_path_gets_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "http://h")

    assert str(load().llm_base_url) == "http://h/"


# Страж: отказ по query не задевает путь со слешем на конце.
def test_accepts_base_url_with_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "http://localhost:11434/v1/")

    assert str(load().llm_base_url) == "http://localhost:11434/v1/"


def test_default_base_url_keeps_its_path() -> None:
    assert str(load().llm_base_url) == "http://localhost:11434/v1"


@pytest.mark.parametrize("chat_url", ["https://cloud.example/v1", "http://gpu:8000/v1"])
def test_embedding_url_default_ignores_chat_url(chat_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", chat_url)

    assert str(load().embedding_base_url) == "http://localhost:11434/v1"


@pytest.mark.parametrize("url", ["http://embeddings:8080/v1", "https://embeddings.example/v1/"])
def test_reads_embedding_url_from_environment(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_EMBEDDING_BASE_URL", url)

    settings = load()

    assert (str(settings.embedding_base_url), str(settings.llm_base_url)) == (url, "http://localhost:11434/v1")


def test_knowledge_dir_is_unset_by_default() -> None:
    assert load().knowledge_dir is None


@pytest.mark.parametrize("value", ["i", "/var/lib/Triage index/", " i ", "~/i"])
def test_reads_knowledge_dir_as_is(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_KNOWLEDGE_DIR", value)

    assert load().knowledge_dir == value


def test_masks_valid_key_in_text_representations() -> None:
    settings = load(llm_api_key=VALID_KEY)

    shown = [repr(settings), str(settings), str(settings.model_dump())]

    assert [VALID_KEY in text for text in shown] == [False, False, False]


def test_keeps_valid_key_value_behind_mask() -> None:
    settings = load(llm_api_key=VALID_KEY)

    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == VALID_KEY


def test_key_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_LLM_API_KEY", raising=False)

    assert load().llm_api_key is None


def test_env_example_alone_asks_for_client_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_API_KEYS")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=".env.example")  # type: ignore[call-arg]

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [(("api_keys",), NO_API_KEYS)]


def test_env_example_loads_with_client_key() -> None:
    # Копии .env.example в .env для запуска не хватает только ключа клиента — он в окружении.
    settings = Settings(_env_file=".env.example")  # type: ignore[call-arg]

    # reasoning_effort задан только в файле: отсутствующий `_env_file` pydantic-settings молча пропускает.
    assert (settings.llm_api_key, len(settings.api_keys), settings.llm_reasoning_effort) == (None, 1, "none")


def test_env_example_sets_embedding_url_and_knowledge_dir() -> None:
    settings = Settings(_env_file=".env.example")  # type: ignore[call-arg]

    # Адрес совпадает с умолчанием: `model_fields_set` показывает, что он прочитан из файла.
    assert (
        "embedding_base_url" in settings.model_fields_set,
        str(settings.embedding_base_url),
        settings.knowledge_dir,
    ) == (True, "http://localhost:11434/v1", "knowledge-index")


def set_api_keys(monkeypatch: pytest.MonkeyPatch, *entries: tuple[str, str]) -> None:
    """`TRIAGE_API_KEYS` из пар «тенант, хеш», как их читает сервис: JSON в переменной окружения."""
    value = json.dumps([{"tenant": tenant, "hash": hash_} for tenant, hash_ in entries])
    monkeypatch.setenv("TRIAGE_API_KEYS", value)


@pytest.mark.parametrize(
    "hash_",
    [
        "",
        API_KEY_HASH[:-1],
        API_KEY_HASH + "0",
        API_KEY_HASH * 2,
        API_KEY_HASH.upper(),
        "g" + API_KEY_HASH[1:],
        API_KEY_HASH[:-1] + "z",
        API_KEY_HASH[:-1] + "٣",
        API_KEY_HASH + "\n",
    ],
    ids=["empty", "63", "65", "128", "upper", "not-hex-first", "not-hex-last", "arabic-digit", "newline"],
)
def test_rejects_api_key_with_malformed_hash(hash_: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_api_keys(monkeypatch, ("acme", hash_))

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys", 0, "hash")]


@pytest.mark.parametrize(
    "tenant",
    ["", "a" * 51, "a b", " acme", "Acme", "acme\n", "a_b", "a.b", "акме", "a٣"],
    ids=["empty", "51", "space", "leading-space", "upper", "newline", "underscore", "dot", "cyrillic", "arabic-digit"],
)
def test_rejects_api_key_with_malformed_tenant(tenant: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_api_keys(monkeypatch, (tenant, API_KEY_HASH))

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys", 0, "tenant")]


@pytest.mark.parametrize(
    "entries",
    [
        [("acme", API_KEY_HASH), ("acme", API_KEY_HASH)],
        [("acme", API_KEY_HASH), ("globex", API_KEY_HASH)],
        [("acme", API_KEY_HASH), ("globex", OTHER_HASH), ("acme", API_KEY_HASH)],
        [("globex", OTHER_HASH), ("acme", API_KEY_HASH), ("acme", API_KEY_HASH)],
    ],
    ids=["same-tenant", "two-tenants", "not-adjacent", "not-first"],
)
def test_rejects_repeated_api_key_hash(
    entries: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    set_api_keys(monkeypatch, *entries)

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [
        (("api_keys",), "Value error, duplicate hash in API keys")
    ]


@pytest.mark.parametrize(
    "entries",
    [
        [("acme", API_KEY)],
        [(API_KEY_HASH, "acme")],
        [(API_KEY, API_KEY_HASH)],
        [("acme", API_KEY_HASH), ("globex", API_KEY_HASH)],
    ],
    ids=["key-as-hash", "swapped", "key-as-tenant", "repeated"],
)
def test_api_keys_error_shows_neither_key_nor_hash(
    entries: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    set_api_keys(monkeypatch, *entries)

    with pytest.raises(ValidationError) as error:
        load()

    # Полная трассировка, как в логе упавшего старта.
    shown = "".join(traceback.format_exception(error.value))
    assert leaked_parts((API_KEY, API_KEY_HASH), shown, caplog, capsys) == []


def test_rejects_every_malformed_api_key_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    set_api_keys(monkeypatch, ("acme", API_KEY_HASH), ("Globex", OTHER_HASH[:-1]))

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys", 1, "tenant"), ("api_keys", 1, "hash")]


def test_takes_api_keys_passed_to_constructor() -> None:
    entry = ApiKey(tenant=Tenant("acme"), hash=API_KEY_HASH)

    assert load(api_keys=(entry,)).api_keys == (entry,)


def test_rejects_repeated_hash_passed_to_constructor() -> None:
    entry = ApiKey(tenant=Tenant("acme"), hash=API_KEY_HASH)

    with pytest.raises(ValidationError) as error:
        load(api_keys=(entry, entry))

    assert rejected_fields(error.value) == ["api_keys"]


def test_api_key_hash_stays_out_of_settings_text(monkeypatch: pytest.MonkeyPatch) -> None:
    set_api_keys(monkeypatch, ("acme", API_KEY_HASH))

    settings = load()

    # Сами записи — тоже: их repr без хеша, где бы их ни напечатали.
    shown = [repr(settings), str(settings), repr(settings.api_keys)]
    assert [API_KEY_HASH[:8] in text for text in shown] == [False, False, False]


def set_entries(monkeypatch: pytest.MonkeyPatch, *entries: object) -> None:
    """`TRIAGE_API_KEYS` из записей любой формы, в том числе не словарей."""
    monkeypatch.setenv("TRIAGE_API_KEYS", json.dumps(entries))


@pytest.mark.parametrize(
    "extra",
    [{"servics": ["db"]}, {"Tenant": "acme"}, {"comment": None}, {"comment": ""}, {"": "acme"}, {"a": 1, "b": 2}],
    ids=["typo", "capital", "null", "empty-value", "empty-name", "two"],
)
@pytest.mark.parametrize("position", [0, 1])
def test_rejects_unknown_field_of_api_key(position: int, extra: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> None:
    entries: list[dict[str, object]] = [{"tenant": "acme", "hash": API_KEY_HASH}, {"tenant": "globex", "hash": OTHER_HASH}]
    entries[position] |= extra
    set_entries(monkeypatch, *entries)

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [
        (("api_keys", position), "Value error, unknown field in API key entry")
    ]


@pytest.mark.parametrize(
    "entry",
    [
        {"tenant": "acme", "Hash": API_KEY_HASH},
        {"tenant": "Acme", "hash": "zz", "servics": 1},
        {"tenant": "acme", "hash": API_KEY_HASH, "tenant ": "globex"},
    ],
    ids=["instead-of-required", "wrong-values", "trailing-space"],
)
def test_unknown_field_is_the_only_error_of_its_entry(entry: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> None:
    # Лишнее поле — во всех записях: отказ первой не скрывает вторую.
    set_entries(monkeypatch, entry, entry)

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [
        (("api_keys", position), "Value error, unknown field in API key entry") for position in (0, 1)
    ]


def assert_refused_silently(
    recwarn: pytest.WarningsRecorder, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> ValidationError:
    """Отказ — только исключением: ни записей в логе, ни предупреждений; ключа и хеша нет нигде."""
    caplog.set_level(1)
    with pytest.raises(ValidationError) as error:
        load()

    shown = "".join(traceback.format_exception(error.value))
    leaked = leaked_parts((API_KEY, API_KEY_HASH), shown, caplog, capsys)
    assert (leaked, caplog.records, recwarn.list) == ([], [], [])
    return error.value


@pytest.mark.parametrize(
    "extra",
    [{API_KEY: ""}, {API_KEY_HASH: ""}, {"key": API_KEY}],
    ids=["key-as-name", "hash-as-name", "key-as-value"],
)
def test_unknown_field_error_shows_neither_name_nor_value(
    extra: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    set_entries(monkeypatch, {"tenant": "acme", "hash": API_KEY_HASH} | extra)

    assert_refused_silently(recwarn, caplog, capsys)


@pytest.mark.parametrize("entry", ["acme", ["tenant", "hash"], None, 1], ids=["string", "list", "null", "number"])
def test_rejects_api_key_that_is_not_an_object(entry: object, monkeypatch: pytest.MonkeyPatch) -> None:
    set_entries(monkeypatch, entry)

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys", 0)]


@pytest.mark.parametrize("entry", [API_KEY, [API_KEY]], ids=["key", "list"])
def test_key_instead_of_entry_is_not_shown(
    entry: object,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    set_entries(monkeypatch, entry)

    assert_refused_silently(recwarn, caplog, capsys)


def with_services(services: object, tenant: str = "acme", hash_: str = API_KEY_HASH) -> dict[str, object]:
    return {"tenant": tenant, "hash": hash_, "services": services}


@pytest.mark.parametrize(
    ("services", "scope"),
    [
        (["db"], frozenset({"db"})),
        (["db", "api-2", "shared-db"], frozenset({"db", "api-2", "shared-db"})),
        (["x" * 50], frozenset({"x" * 50})),
        (["db", "db-2", "api", "web"], frozenset({"db", "db-2", "api", "web"})),
        (["all"], frozenset({"all"})),
        (["*"], ALL_SERVICES),
    ],
    ids=["one", "several", "50-characters", "name-inside-name", "service-named-all", "all"],
)
def test_reads_services_of_api_key(services: list[str], scope: ServiceScope, monkeypatch: pytest.MonkeyPatch) -> None:
    set_entries(monkeypatch, with_services(services))

    assert [entry.services for entry in load().api_keys] == [scope]


def test_each_api_key_has_its_own_services(monkeypatch: pytest.MonkeyPatch) -> None:
    # Нет поля — базы знаний у ключа нет, даже если у других ключей того же тенанта она есть.
    set_entries(
        monkeypatch,
        with_services(["*"]),
        with_services(["db"], hash_=OTHER_HASH),
        {"tenant": "acme", "hash": hashlib.sha256(b"third").hexdigest()},
        with_services(["api"], tenant="globex", hash_=hashlib.sha256(b"fourth").hexdigest()),
    )

    assert [(entry.tenant, entry.services) for entry in load().api_keys] == [
        ("acme", ALL_SERVICES),
        ("acme", frozenset({"db"})),
        ("acme", None),
        ("globex", frozenset({"api"})),
    ]


@pytest.mark.parametrize(
    "services",
    [
        pytest.param([], id="empty"),
        pytest.param(["*", "db"], id="star-first"),
        pytest.param(["db", "*"], id="star-last"),
        pytest.param(["*", "*"], id="two-stars"),
        pytest.param(["*", ""], id="star-and-empty-name"),
        pytest.param(["*", None], id="star-and-null"),
        pytest.param(["* "], id="star-with-space"),
        pytest.param(["**"], id="double-star"),
        pytest.param(["db", ""], id="db-and-empty-name"),
        pytest.param(["d_b"], id="underscore"),
        pytest.param(["shared"], id="shared"),
        pytest.param(["db", "shared"], id="db-and-shared"),
        pytest.param(["Db"], id="capital"),
        pytest.param(["db\n"], id="newline"),
        pytest.param([" db"], id="space"),
        pytest.param([""], id="empty-name"),
        pytest.param(["x" * 51], id="51-characters"),
        pytest.param([1], id="number-in-list"),
        pytest.param([None], id="null-in-list"),
        pytest.param([["db"]], id="nested"),
        pytest.param([["*"]], id="nested-star"),
        pytest.param([{}], id="object-in-list"),
        pytest.param("*", id="star-string"),
        pytest.param("db", id="string"),
        pytest.param("", id="empty-string"),
        pytest.param({"db": 1}, id="object"),
        pytest.param({"*": 1}, id="star-object"),
        pytest.param({}, id="empty-object"),
        pytest.param(0, id="zero"),
        pytest.param(False, id="false"),
        pytest.param(True, id="true"),
    ],
)
@pytest.mark.parametrize("position", [0, 1])
def test_rejects_wrong_services(position: int, services: object, monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [with_services(["db"]), with_services(["db"], hash_=OTHER_HASH)]
    entries[position]["services"] = services
    set_entries(monkeypatch, *entries)

    with pytest.raises(ValidationError) as error:
        load()

    assert {detail["loc"][:3] for detail in error.value.errors()} == {("api_keys", position, "services")}


@pytest.mark.parametrize(
    ("services", "reason"),
    [
        pytest.param(None, "services is null", id="null"),
        pytest.param(["db", "db"], "repeated service", id="adjacent"),
        pytest.param(["db", "api", "db"], "repeated service", id="not-adjacent"),
        pytest.param(["db", "api", "api"], "repeated service", id="second-name"),
        pytest.param(["db", "db", "db"], "repeated service", id="three-times"),
        pytest.param(["db", "api", "web", "db"], "repeated service", id="long-list"),
        pytest.param([["db"], ["db"]], "repeated service", id="nested"),
    ],
)
def test_wrong_services_error_gives_the_reason(services: object, reason: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_entries(monkeypatch, with_services(services))

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [
        (("api_keys", 0, "services"), f"Value error, {reason}")
    ]


@pytest.mark.parametrize(
    "services",
    [[API_KEY], [API_KEY, API_KEY], [API_KEY_HASH], API_KEY, {API_KEY: 1}],
    ids=["key", "key-twice", "hash", "key-as-string", "key-as-object"],
)
def test_wrong_services_error_does_not_show_them(
    services: object,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    set_entries(monkeypatch, with_services(services))

    error = assert_refused_silently(recwarn, caplog, capsys)

    # Отказ — из-за `services`, а не из-за лишнего поля.
    assert {detail["loc"][:3] for detail in error.errors()} == {("api_keys", 0, "services")}


def test_repeated_hash_is_rejected_with_different_services(monkeypatch: pytest.MonkeyPatch) -> None:
    # Иначе доступ ключа решил бы порядок записей.
    set_entries(monkeypatch, with_services(["db"]), with_services(["*"]))

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [
        (("api_keys",), "Value error, duplicate hash in API keys")
    ]


@pytest.mark.parametrize("services", [ALL_SERVICES, frozenset({"db"})], ids=["all", "one"])
def test_api_key_takes_scope_in_code(services: ServiceScope) -> None:
    assert ApiKey(tenant=Tenant("acme"), hash=API_KEY_HASH, services=services).services == services


@pytest.mark.parametrize(
    "services",
    [frozenset({"*"}), frozenset({"shared"}), "*", frozenset(), None],
    ids=["star-in-set", "shared", "string", "empty", "none"],
)
def test_api_key_rejects_wrong_scope_in_code(services: Any) -> None:
    with pytest.raises(ValidationError) as error:
        ApiKey(tenant=Tenant("acme"), hash=API_KEY_HASH, services=services)

    assert {detail["loc"][0] for detail in error.value.errors()} == {"services"}


REPEATED_FIELD = [(("api_keys",), "Value error, repeated field in API key entry")]


def raw_entry(*fields: tuple[str, object]) -> str:
    """Запись JSON с повторами полей: словарь их не удержал бы."""
    return "{" + ", ".join(f"{json.dumps(name)}: {json.dumps(value)}" for name, value in fields) + "}"


TENANT, HASH = ("tenant", "acme"), ("hash", API_KEY_HASH)
REPEATED = {
    "wider-last": raw_entry(TENANT, HASH, ("services", ["db"]), ("services", ["*"])),
    "wider-first": raw_entry(TENANT, HASH, ("services", ["*"]), ("services", ["db"])),
    "same-value": raw_entry(TENANT, HASH, ("services", ["db"]), ("services", ["db"])),
    "null-first": raw_entry(TENANT, HASH, ("services", None), ("services", ["db"])),
    "not-adjacent": raw_entry(("services", ["db"]), TENANT, HASH, ("services", ["*"])),
    "three-times": raw_entry(TENANT, HASH, *[("services", ["db"])] * 3),
    "tenant": raw_entry(("tenant", "globex"), TENANT, HASH),
    "hash": raw_entry(TENANT, ("hash", OTHER_HASH), HASH),
    "unknown-field": raw_entry(TENANT, HASH, ("extra", 1), ("extra", 1)),
    "escaped-name": raw_entry(TENANT, HASH, ("services", ["db"]), ("services", ["*"])).replace('"services"', '"\\u0073ervices"', 1),
}


@pytest.mark.parametrize("entry", REPEATED.values(), ids=REPEATED)
@pytest.mark.parametrize("position", [0, 1, 2])
def test_rejects_repeated_field_of_api_key(position: int, entry: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """JSON берёт последнее значение молча: `["*"]` после `["db"]` открыл бы все сервисы."""
    entries = [raw_entry(("tenant", "globex"), ("hash", hashlib.sha256(key).hexdigest())) for key in (b"third", b"fourth")]
    entries.insert(position, entry)
    monkeypatch.setenv("TRIAGE_API_KEYS", f"[{', '.join(entries)}]")

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == REPEATED_FIELD


def test_rejects_repeated_field_from_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_API_KEYS")
    env_file = tmp_path / ".env"
    env_file.write_text(f"TRIAGE_API_KEYS=[{REPEATED['wider-last']}]\n")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == REPEATED_FIELD


@pytest.mark.parametrize(
    "entry",
    [
        raw_entry(TENANT, HASH, (API_KEY, 1), (API_KEY, 2)),
        raw_entry(HASH, ("tenant", API_KEY), ("tenant", API_KEY)),
        raw_entry(TENANT, ("hash", API_KEY), ("hash", API_KEY_HASH)),
    ],
    ids=["name", "value-of-tenant", "value-of-hash"],
)
def test_repeated_field_error_does_not_show_the_entry(
    entry: str,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TRIAGE_API_KEYS", f"[{entry}]")

    error = assert_refused_silently(recwarn, caplog, capsys)

    assert [(detail["loc"], detail["msg"]) for detail in error.errors()] == REPEATED_FIELD


def test_reads_api_keys_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Границы имени — 1 и 50 символов, дефис на любом месте; у одного тенанта может быть два ключа.
    entries = [("a", API_KEY_HASH), ("-0--" + "z" * 45 + "-", OTHER_HASH), ("a", hashlib.sha256(b"third").hexdigest())]
    set_api_keys(monkeypatch, *entries)

    assert [(entry.tenant, entry.hash) for entry in load().api_keys] == entries


@pytest.mark.parametrize("entry", [{}, {"tenant": None, "hash": None}], ids=["missing", "null"])
def test_rejects_api_key_without_tenant_and_hash(
    entry: dict[str, None], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Умолчания нет: запись без тенанта не достаётся никому.
    monkeypatch.setenv("TRIAGE_API_KEYS", json.dumps([entry]))

    with pytest.raises(ValidationError) as error:
        load()

    assert [detail["loc"] for detail in error.value.errors()] == [("api_keys", 0, "tenant"), ("api_keys", 0, "hash")]


@pytest.mark.parametrize("field", ["tenant", "hash"])
def test_incomplete_api_key_error_shows_neither_key_nor_hash(
    field: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    entry = {"tenant": API_KEY, "hash": API_KEY_HASH}
    del entry[field]
    monkeypatch.setenv("TRIAGE_API_KEYS", json.dumps([entry]))

    with pytest.raises(ValidationError) as error:
        load()

    shown = "".join(traceback.format_exception(error.value))
    assert leaked_parts((API_KEY, API_KEY_HASH), shown, caplog, capsys) == []


GOOD_ENTRIES = [{"tenant": "acme", "hash": API_KEY_HASH}]


@pytest.mark.parametrize(
    "value",
    [
        json.dumps({API_KEY: "acme", API_KEY_HASH: "globex"}),
        f"{API_KEY} {API_KEY_HASH}",
        json.dumps([{"tenant": API_KEY, "hash": API_KEY_HASH}])[:-1],
        json.dumps(GOOD_ENTRIES) + " x",
        json.dumps(GOOD_ENTRIES)[:-1] + ",]",
        json.dumps(json.dumps(GOOD_ENTRIES)),
        str(GOOD_ENTRIES),
    ],
    ids=["dict", "not-json", "truncated-json", "text-after-json", "trailing-comma", "json-in-string", "python-quotes"],
)
def test_unreadable_api_keys_error_shows_neither_key_nor_hash(
    value: str,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TRIAGE_API_KEYS", value)

    error = assert_refused_silently(recwarn, caplog, capsys)

    # Причина — своя: не «ключей нет» и не повтор поля.
    details = [(detail["loc"], detail["msg"] in (NO_API_KEYS, REPEATED_FIELD[0][1])) for detail in error.errors()]
    assert details == [(("api_keys",), False)]


@pytest.mark.parametrize("value", [None, "[]", "null"], ids=["unset", "empty-list", "null"])
def test_refuses_to_start_without_api_keys(value: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_API_KEYS")
    if value is not None:
        monkeypatch.setenv("TRIAGE_API_KEYS", value)

    with pytest.raises(ValidationError) as error:
        load()

    assert [(detail["loc"], detail["msg"]) for detail in error.value.errors()] == [(("api_keys",), NO_API_KEYS)]


@pytest.mark.parametrize("value", ["", " ", "{}", "0", "false", '""'], ids=["blank", "space", "object", "zero", "false", "string"])
def test_api_keys_variable_without_a_list_names_the_field(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Не «ключей нет»: переменная задана, но списка в ней не прочесть."""
    monkeypatch.setenv("TRIAGE_API_KEYS", value)

    with pytest.raises(ValidationError) as error:
        load()

    details = [(detail["loc"], detail["msg"] == NO_API_KEYS) for detail in error.value.errors()]
    assert details == [(("api_keys",), False)]
