"""Настройки для тестов: только явные значения, без `.env` и `TRIAGE_*` из окружения."""

from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from triage.infrastructure.config import Settings


class ExplicitSettings(Settings):
    """Тест не зависит от локального `.env` и переменных, выставленных у разработчика."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)
