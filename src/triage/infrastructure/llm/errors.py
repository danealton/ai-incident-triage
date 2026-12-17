"""Ошибки LLM-адаптера: `LLMConfigError` — чужая настройка SDK в окружении."""


class LLMConfigError(Exception):
    """Окружение меняет запрос SDK в обход `Settings`: адаптер не собирается."""
