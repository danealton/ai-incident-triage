import os
from typing import Any

import pytest
from pydantic import AnyHttpUrl, Secret, ValidationError

from triage.domain.models import TriagerKind
from triage.infrastructure.config import Settings

# Заведомо фейковые значения: настоящий ключ в тестах не нужен.
VALID_KEY = "sk-test-" + "x" * 24
# Не из ASCII: невалиден по правилу ключа (спека 04, раздел 2.1).
INVALID_KEY = "sk-тест-секрет"
# Невалидные ключи — не короче 20 символов: прежнее правило «≥ 20» их бы приняло.
LONG = "x" * 20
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
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", url)

    with pytest.raises(ValidationError) as error:
        load()

    assert ("llm_base_url" in str(error.value), "sk-secret" in str(error.value)) == (True, False)


def test_base_url_credentials_error_points_to_key_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    # Закрыт после кода: мутационный прогон зелёного — выживали мутанты текста сообщения.
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "https://user:pass@h/v1")

    with pytest.raises(ValidationError) as error:
        load()

    assert "Value error, credentials in URL are not allowed, use TRIAGE_LLM_API_KEY" in str(error.value)


def test_base_url_query_error_explains_why(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_LLM_BASE_URL", "https://h/v1?api-version=1")

    with pytest.raises(ValidationError) as error:
        load()

    assert QUERY_ERROR in str(error.value)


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


def test_env_example_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    # Копия .env.example в .env должна запускать сервис: пустой ключ — отказ.
    monkeypatch.delenv("TRIAGE_LLM_API_KEY", raising=False)

    settings = Settings(_env_file=".env.example")  # type: ignore[call-arg]

    assert settings.llm_api_key is None
