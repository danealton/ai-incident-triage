"""Настройки сервиса из окружения и `.env` (префикс `TRIAGE_`)."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRIAGE_", env_file=".env")

    app_name: str = "ai-incident-triage"
    env: str = "dev"
    log_level: str = "info"
    # Ключ LLM-провайдера под неделю 3; SecretStr маскирует его в repr и str.
    llm_api_key: SecretStr | None = Field(default=None, min_length=20)


settings = Settings()
