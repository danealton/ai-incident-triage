import logging
import os
import time
from collections.abc import Iterator

import pytest
from apps import app
from hypothesis import settings
from llm_fakes import FailingLLM, ScriptedLLM

from triage.application.service import IncidentService
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import get_service

# Гейт детерминирован: одни и те же входы в каждом прогоне, в том числе под mutmut,
# иначе мутант «мигает» от случайной выборки. Без deadline: под mutmut тест медленнее.
settings.register_profile(
    "gate", max_examples=200, derandomize=True, database=None, deadline=None
)
# Ночной прогон CI (--hypothesis-profile=nightly): случайный seed и больше примеров
# находят то, чего не видит фиксированная выборка гейта.
settings.register_profile("nightly", max_examples=1000, database=None, deadline=None)
settings.load_profile("gate")


@pytest.fixture
def service() -> Iterator[IncidentService]:
    injected = IncidentService(InMemoryIncidentRepository(), HeuristicTriager(), HeuristicTriager())
    app.dependency_overrides[get_service] = lambda: injected
    try:
        yield injected
    finally:
        app.dependency_overrides.pop(get_service, None)


@pytest.fixture(autouse=True)
def no_sdk_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """SDK `openai` сам читает `OPENAI_*`: переменные разработчика не должны менять тесты."""
    for name in [name for name in os.environ if name.startswith("OPENAI_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def restore_triage_logger() -> Iterator[None]:
    """`app_from_env` настраивает логгер `triage` на весь процесс: без восстановления в следующие
    тесты переходят его уровень и `propagate`, а обработчик пишет в stderr `capsys` завершённого
    теста — `Logging error` (закрытый поток). Удаление фикстуры не ловит ни один тест (журнал, цикл 4b)."""
    logger = logging.getLogger("triage")
    level, handlers, propagate = logger.level, list(logger.handlers), logger.propagate
    try:
        yield
    finally:
        # setLevel, а не присваивание level: сбрасывает кэш уровней дочерних логгеров.
        logger.setLevel(level)
        logger.handlers = handlers
        logger.propagate = propagate


@pytest.fixture
def no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Паузы между ретраями SDK — `time.sleep`: без подмены каждый тест отказа ждал бы backoff ~1,5 с.

    Подмена на весь процесс: тесты в нём идут последовательно.
    """
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)


@pytest.fixture
def failing_llm(no_retry_sleep: None) -> type[FailingLLM]:
    """Фабрика фейка отказов: тест не получит его без подмены пауз ретраев."""
    return FailingLLM


@pytest.fixture
def scripted_llm(no_retry_sleep: None) -> type[ScriptedLLM]:
    """Фабрика сценарного фейка: как `failing_llm`, только с подменой пауз ретраев."""
    return ScriptedLLM
