"""Ошибки LLM-адаптера: `LLMConfigError` — чужая настройка SDK, `LLMUnavailableError` — провайдер не ответил."""

from triage.domain.errors import TriagerError


class LLMConfigError(Exception):
    """Окружение меняет запрос SDK в обход `Settings`: адаптер не собирается."""


class LLMUnavailableError(TriagerError):
    """Провайдер не ответил (`openai.APIError`): сеть, таймаут, HTTP-статус (после ретраев SDK, где они положены), обрыв или событие ошибки в стриме; без тела ответа."""
