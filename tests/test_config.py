from typing import Any

import pytest
from pydantic import ValidationError

from triage.infrastructure.config import Settings

# Заведомо фейковые значения: настоящий ключ в тестах не нужен.
VALID_KEY = "sk-test-" + "x" * 24
SHORT_KEY = "sk-test-short"


def load(**values: Any) -> Settings:
    """Настройки без чтения `.env`: тест не зависит от локального файла с секретами.

    Ключ — сырой строкой, как из окружения: готовый SecretStr замаскировал бы его
    в ошибке и без hide_input_in_errors.
    """
    # _env_file — параметр pydantic-settings, mypy без плагина его не видит.
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_validation_error_does_not_echo_invalid_key() -> None:
    with pytest.raises(ValidationError) as error:
        load(llm_api_key=SHORT_KEY)

    assert SHORT_KEY not in str(error.value)


def test_validation_error_does_not_echo_key_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRIAGE_LLM_API_KEY", SHORT_KEY)

    with pytest.raises(ValidationError) as error:
        load()

    assert SHORT_KEY not in str(error.value)


def test_masks_valid_key_in_text_representations() -> None:
    settings = load(llm_api_key=VALID_KEY)

    shown = [repr(settings), str(settings), str(settings.model_dump())]

    assert [VALID_KEY in text for text in shown] == [False, False, False]


def test_keeps_valid_key_value_behind_mask() -> None:
    settings = load(llm_api_key=VALID_KEY)

    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == VALID_KEY


def test_key_is_optional_until_llm_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRIAGE_LLM_API_KEY", raising=False)

    assert load().llm_api_key is None


def test_env_example_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    # Копия .env.example в .env должна запускать сервис: пустой ключ не прошёл бы min_length.
    monkeypatch.delenv("TRIAGE_LLM_API_KEY", raising=False)

    settings = Settings(_env_file=".env.example")  # type: ignore[call-arg]

    assert settings.llm_api_key is None


@pytest.mark.parametrize(("length", "valid"), [(19, False), (20, True)])
def test_requires_key_of_at_least_20_chars(length: int, valid: bool) -> None:
    key = "sk-test-" + "x" * (length - len("sk-test-"))

    try:
        load(llm_api_key=key)
    except ValidationError:
        accepted = False
    else:
        accepted = True

    assert accepted is valid
