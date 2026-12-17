"""Настройки сервиса из окружения и `.env` (префикс `TRIAGE_`)."""

from typing import Annotated

from pydantic import AnyUrl, Secret, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # hide_input_in_errors: ошибка валидации не повторяет входное значение — ключ
    # не попадёт в текст исключения и в лог при старте (LLM02).
    model_config = SettingsConfigDict(
        env_prefix="TRIAGE_", env_file=".env", hide_input_in_errors=True
    )

    app_name: str = "ai-incident-triage"
    env: str = "dev"
    log_level: str = "info"
    triager: str = "heuristic"
    llm_base_url: str | AnyUrl = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_timeout_seconds: float = 60
    llm_max_tokens: int = 1000
    llm_reasoning_effort: str | None = None
    # Ключ LLM-провайдера под неделю 3; Secret маскирует его в repr и str.
    llm_api_key: Secret[Annotated[str, StringConstraints(min_length=20)]] | None = None
