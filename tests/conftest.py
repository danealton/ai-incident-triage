import os
from collections.abc import Iterator

import pytest
from apps import app
from hypothesis import settings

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
