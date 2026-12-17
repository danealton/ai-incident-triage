"""Ошибки LLM-адаптера: `LLMConfigError` — чужая настройка SDK в окружении."""

from triage.domain.errors import TriagerError


class LLMConfigError(Exception):
    """Окружение меняет запрос SDK в обход `Settings`: адаптер не собирается."""


class LLMUnavailableError(TriagerError):
    """Провайдер не ответил: сеть, таймаут, HTTP-ошибка после ретраев SDK; тела ответа в ошибке нет."""
