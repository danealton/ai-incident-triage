"""In-memory репозиторий: контракт порта `IncidentRepository`."""

from datetime import UTC, datetime

import pytest
from fakes import DEFAULT

from triage.domain.models import Incident, IncidentStatus
from triage.infrastructure.memory import InMemoryIncidentRepository


def saved(name: str, year: int) -> Incident:
    created_at = datetime(year, 1, 1, tzinfo=UTC)
    return Incident(id=name, tenant=DEFAULT, title=name, description="D", created_at=created_at)


@pytest.mark.parametrize("status", [IncidentStatus.TRIAGED, IncidentStatus.RESOLVED])
def test_saving_incident_again_replaces_it_in_its_place(status: IncidentStatus) -> None:
    # Порядок — первого сохранения: у `id` и времени создания он обратный.
    first, second = saved("b", 2021), saved("a", 2020)
    changed = first.model_copy(update={"status": status})
    repository = InMemoryIncidentRepository()

    for incident in (first, second, changed):
        repository.save(incident)

    assert repository.list() == [changed, second]
