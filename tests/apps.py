"""Приложение и настройки для тестов: только явные значения, без `.env` и `TRIAGE_*` из окружения."""

import time
from collections.abc import Callable

import httpx2
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from triage.domain.ports import IncidentRepository
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import create_app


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


def llm_triager(
    settings: Settings | None = None,
    *,
    http_client: httpx2.Client,
    repository: IncidentRepository | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> LLMTriager:
    """LLM-адаптер на фейке транспорта; сборка — в одном месте, настройки — умолчания `Settings`, история инцидентов пустая."""
    history = InMemoryIncidentRepository() if repository is None else repository
    return LLMTriager(settings or ExplicitSettings(), history, http_client=http_client, clock=clock)


# Общее приложение тестов HTTP: собрано фабрикой из явных настроек.
app = create_app(ExplicitSettings())
