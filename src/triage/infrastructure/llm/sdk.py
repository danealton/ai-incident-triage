"""Клиент OpenAI-compatible SDK и перевод его отказов: общее для вызовов чата и эмбеддингов."""

import os

import httpx2
import openai
from pydantic import AnyHttpUrl, Secret

from triage.infrastructure.llm.errors import LLMConfigError, LLMUnavailableError

# Без явного ключа SDK взял бы OPENAI_API_KEY: чужой ключ ушёл бы на наш base_url.
NO_KEY = "not-set"
CONNECT_TIMEOUT_SECONDS = 5
# Решение спеки, а не умолчание SDK: три попытки на повторяемый отказ.
MAX_RETRIES = 2
# Переменные, которыми SDK сам меняет запрос на наш base_url (журнал спеки 2026-12-16):
# заголовки и Authorization в обход Settings. Остальные OPENAI_* запрос не меняют —
# инвентаризация в tests/test_llm.py.
FOREIGN_SDK_ENV = ("OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")


def sdk_client(
    base_url: AnyHttpUrl, key: Secret[str] | None, timeout_seconds: float, http_client: httpx2.Client | None
) -> openai.OpenAI:
    """Клиент, настройки которого не из окружения; `LLMConfigError`, если окружение меняет запрос SDK."""
    # Чтение окружения — не настройка, а защита от чужой: SDK прочтёт эти переменные сам.
    # Пустое значение тоже: SDK проверяет `is not None`. Значения в ошибку не идут.
    present = [name for name in FOREIGN_SDK_ENV if name in os.environ]
    if present:
        raise LLMConfigError(f"unset {', '.join(present)}: the LLM adapter takes settings only from TRIAGE_* variables")
    return openai.OpenAI(
        base_url=str(base_url),
        api_key=NO_KEY if key is None else key.get_secret_value(),
        timeout=httpx2.Timeout(timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS),
        max_retries=MAX_RETRIES,
        http_client=http_client,
    )


def unavailable(error: openai.APIError) -> LLMUnavailableError:
    """Отказ провайдера: класс SDK и код HTTP, без тела ответа. Поднимать — после `except` (`context/conventions.md`)."""
    status = f" (HTTP {error.status_code})" if isinstance(error, openai.APIStatusError) else ""
    return LLMUnavailableError(f"{type(error).__name__}{status}")
