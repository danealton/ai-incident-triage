"""Приложение и настройки для тестов: только явные значения, без `.env` и `TRIAGE_*` из окружения."""

import hashlib
import time
from collections.abc import Callable

import httpx2
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from triage.domain.models import Tenant
from triage.domain.ports import IncidentRepository
from triage.infrastructure.auth import ApiKey
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import create_app

# Ключ клиента в тестах: заведомо фейковый, хеш вычисляется — вписанный gitleaks принял бы за секрет.
# Алфавит `secrets.token_urlsafe`: с одним регистром не видно, что вход его теряет.
TEST_KEY = "Test_Client-Key1".ljust(43, "t")
TEST_TENANT = Tenant("test-tenant")
TEST_ENTRY = ApiKey(tenant=TEST_TENANT, hash=hashlib.sha256(TEST_KEY.encode()).hexdigest())
# То же для `TRIAGE_API_KEYS` в окружении и `.env`.
TEST_API_KEYS = f"[{TEST_ENTRY.model_dump_json(exclude_none=True)}]"
AUTH = {"Authorization": f"Bearer {TEST_KEY}"}


class ExplicitSettings(Settings):
    """Тест не зависит от локального `.env` и переменных, выставленных у разработчика."""

    api_keys: tuple[ApiKey, ...] = (TEST_ENTRY,)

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
    return LLMTriager(ChatModel(settings or ExplicitSettings(), http_client, clock), history)


def client_of(app: FastAPI, *, raise_server_exceptions: bool = True) -> TestClient:
    """Клиент с верным ключом; без ключа — обычный `TestClient`, только в тестах отказа."""
    return TestClient(app, raise_server_exceptions=raise_server_exceptions, headers=AUTH)


# Общее приложение тестов HTTP: собрано фабрикой из явных настроек.
app = create_app(ExplicitSettings())
