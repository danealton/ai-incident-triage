from collections.abc import Iterator

import pytest
from hypothesis import settings

from triage.main import app, get_store
from triage.store import IncidentStore

# Гейт детерминирован: одни и те же входы в каждом прогоне, в том числе под mutmut,
# иначе мутант «мигает» от случайной выборки. Без deadline: под mutmut тест медленнее.
settings.register_profile(
    "gate", max_examples=200, derandomize=True, database=None, deadline=None
)
settings.load_profile("gate")


@pytest.fixture
def store() -> Iterator[IncidentStore]:
    injected = IncidentStore()
    app.dependency_overrides[get_store] = lambda: injected
    try:
        yield injected
    finally:
        app.dependency_overrides.pop(get_store, None)
