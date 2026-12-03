from collections.abc import Iterator

import pytest

from triage.main import app, get_store
from triage.store import IncidentStore


@pytest.fixture
def store() -> Iterator[IncidentStore]:
    injected = IncidentStore()
    app.dependency_overrides[get_store] = lambda: injected
    try:
        yield injected
    finally:
        app.dependency_overrides.pop(get_store, None)
