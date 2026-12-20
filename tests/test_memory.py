"""In-memory репозиторий: контракт порта `IncidentRepository`."""

from datetime import UTC, datetime

import pytest
from fakes import ACME, GLOBEX

from triage.domain.models import Incident, IncidentStatus, Tenant
from triage.infrastructure.memory import InMemoryIncidentRepository


def incident(name: str, year: int = 2020, *, tenant: Tenant = ACME, title: str = "T") -> Incident:
    created_at = datetime(year, 1, 1, tzinfo=UTC)
    return Incident(id=name, tenant=tenant, title=title, description="D", created_at=created_at)


def stored(*incidents: Incident) -> InMemoryIncidentRepository:
    repository = InMemoryIncidentRepository()
    for item in incidents:
        repository.save(item)
    return repository


@pytest.mark.parametrize("status", [IncidentStatus.TRIAGED, IncidentStatus.RESOLVED])
@pytest.mark.parametrize("place", [0, 1])
def test_saving_incident_again_replaces_it_in_its_place(place: int, status: IncidentStatus) -> None:
    # Порядок — первого сохранения: у `id` и времени создания он обратный.
    saved = [incident("b", 2021), incident("a", 2020)]
    changed = saved[place].model_copy(update={"status": status})

    repository = stored(*saved, changed)

    saved[place] = changed
    assert repository.list(ACME) == saved


def test_incident_is_found_only_by_its_tenant() -> None:
    # Чужой спрашивают и тенант со своими инцидентами, и тенант без них.
    own, foreign = incident("a"), incident("b", tenant=GLOBEX)

    repository = stored(own, foreign)

    found = [repository.get(tenant, name) for tenant in (ACME, GLOBEX, Tenant("initech")) for name in ("a", "b")]
    assert found == [own, None, None, foreign, None, None]


def test_list_has_only_incidents_of_tenant_in_order_of_saving() -> None:
    # Порядок своих не совпадает с порядком `id` и дат ни по возрастанию, ни по убыванию.
    first, second, third = incident("b", 2021), incident("d", 2020), incident("c", 2022)
    foreign = incident("a", tenant=GLOBEX)

    repository = stored(first, foreign, second, third)

    listed = [repository.list(tenant) for tenant in (ACME, GLOBEX, Tenant("initech"))]
    assert listed == [[first, second, third], [foreign], []]


def test_same_id_of_two_tenants_is_two_incidents() -> None:
    own, foreign = incident("a", title="own"), incident("a", tenant=GLOBEX, title="foreign")
    changed = own.model_copy(update={"status": IncidentStatus.RESOLVED})

    repository = stored(own, foreign, changed)

    assert (repository.list(ACME), repository.list(GLOBEX)) == ([changed], [foreign])
    assert (repository.get(ACME, "a"), repository.get(GLOBEX, "a")) == (changed, foreign)


@pytest.mark.parametrize(("name", "tenant", "other_name"), [("1x", "acme1", "x"), ("1-x", "acme-1", "x")])
def test_tenant_and_id_do_not_run_together(name: str, tenant: str, other_name: str) -> None:
    first, second = incident(name), incident(other_name, tenant=Tenant(tenant))

    repository = stored(first, second)

    assert [repository.list(owner) for owner in (ACME, Tenant(tenant))] == [[first], [second]]
    assert (repository.get(ACME, other_name), repository.get(Tenant(tenant), name)) == (None, None)


def test_list_is_snapshot() -> None:
    first = incident("a")
    repository = stored(first)

    listed = repository.list(ACME)
    repository.save(incident("b"))

    assert listed == [first]
