"""Тенант запроса — владелец ключа (спека 05, раздел 2): у каждого своё, чужой инцидент неотличим от несуществующего."""

import hashlib
import json
from typing import Any

import anyio
import anyio.lowlevel
import httpx2
import pytest
from apps import ExplicitSettings
from fakes import ACME, GLOBEX, FakeTriager
from fastapi import FastAPI
from fastapi.testclient import TestClient

from triage.application.service import IncidentService
from triage.domain.models import Incident, IncidentIn, Tenant
from triage.infrastructure.auth import ApiKey
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import create_app, get_service

INCIDENT = {"title": "Login fails", "description": "401"}
NOT_FOUND = (404, {"detail": "incident not found"})
# В тексте ключа имени тенанта нет: тенанта даёт только запись настройки.
ACME_KEY = "First_Client-Key1".ljust(43, "a")
ACME_SECOND_KEY = "Second_Client-Key2".ljust(43, "b")
GLOBEX_KEY = "Third_Client-Key3".ljust(43, "c")
KEY_OF = {ACME: ACME_KEY, GLOBEX: GLOBEX_KEY}


@pytest.fixture
def application() -> FastAPI:
    entries = [(ACME, ACME_KEY), (GLOBEX, GLOBEX_KEY), (ACME, ACME_SECOND_KEY)]
    keys = tuple(ApiKey(tenant=tenant, hash=hashlib.sha256(key.encode()).hexdigest()) for tenant, key in entries)
    return create_app(ExplicitSettings(api_keys=keys))


@pytest.fixture
def stored(application: FastAPI) -> IncidentService:
    """Сервис приложения: подготовка и проверка — мимо HTTP."""
    service: IncidentService = application.state.service
    return service


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def client(application: FastAPI, key: str) -> TestClient:
    return TestClient(application, headers=bearer(key))


def add(service: IncidentService, tenant: Tenant) -> Incident:
    return service.create(tenant, IncidentIn.model_validate(INCIDENT))


def created(response: httpx2.Response) -> dict[str, Any]:
    """Инцидент из ответа `POST /incidents` или из последнего события потока."""
    body: dict[str, Any] = json.loads(response.text.strip().rpartition("data: ")[2])
    return body


# Порядок — не по записям настройки, и один тенант спрашивает дважды: ни первый в списке, ни прошлый не подходят.
TURNS = [GLOBEX, ACME, ACME, GLOBEX]


@pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
def test_created_incident_belongs_to_owner_of_key(application: FastAPI, stored: IncidentService, path: str) -> None:
    incidents = [created(client(application, KEY_OF[tenant]).post(path, json=INCIDENT)) for tenant in TURNS]

    assert [incident["tenant"] for incident in incidents] == TURNS
    assert [len(stored.list(tenant)) for tenant in (ACME, GLOBEX)] == [2, 2]


def test_triager_gets_incident_of_owner_of_key(application: FastAPI) -> None:
    # Тенант верен уже при триаже: по нему инструмент модели ищет прошлые инциденты.
    triager = FakeTriager()
    service = IncidentService(InMemoryIncidentRepository(), triager, HeuristicTriager())
    application.dependency_overrides[get_service] = lambda: service

    for path in ("/incidents", "/incidents/stream"):
        for tenant in TURNS:
            client(application, KEY_OF[tenant]).post(path, json=INCIDENT)

    assert [incident.tenant for incident in triager.seen] == TURNS * 2


def test_tenant_is_taken_from_key_of_each_request(application: FastAPI) -> None:
    # Один HTTP-клиент: тенант прошлого запроса не возвращается в cookie.
    shared = TestClient(application)

    created_by = [shared.post("/incidents", json=INCIDENT, headers=bearer(KEY_OF[tenant])).json() for tenant in TURNS]
    listed_by = [shared.get("/incidents", headers=bearer(KEY_OF[tenant])).json() for tenant in TURNS]

    assert [incident["tenant"] for incident in created_by] == TURNS
    assert [{incident["tenant"] for incident in listed} for listed in listed_by] == [{tenant} for tenant in TURNS]


def test_list_shows_only_incidents_of_owner_of_key(application: FastAPI, stored: IncidentService) -> None:
    ids = {tenant: [add(stored, tenant).id for _ in range(count)] for tenant, count in ((ACME, 1), (GLOBEX, 2))}

    listed = [client(application, KEY_OF[tenant]).get("/incidents").json() for tenant in TURNS]

    assert [[incident["id"] for incident in incidents] for incidents in listed] == [ids[tenant] for tenant in TURNS]


@pytest.mark.parametrize(("method", "path"), [("GET", "/incidents/{}"), ("POST", "/incidents/{}/resolve")])
@pytest.mark.parametrize(("asking", "owner"), [(ACME, GLOBEX), (GLOBEX, ACME)])
def test_foreign_incident_is_not_found_and_own_is(
    application: FastAPI, stored: IncidentService, method: str, path: str, asking: Tenant, owner: Tenant
) -> None:
    own, foreign = add(stored, asking), add(stored, owner)

    of_own, of_foreign = (
        client(application, KEY_OF[asking]).request(method, path.format(incident.id)) for incident in (own, foreign)
    )

    assert (of_own.status_code, of_own.json().get("id")) == (200, own.id)
    assert (of_foreign.status_code, of_foreign.json()) == NOT_FOUND
    assert stored.get(owner, foreign.id) == foreign


def test_all_keys_of_tenant_share_incidents(application: FastAPI) -> None:
    first, second = client(application, ACME_KEY), client(application, ACME_SECOND_KEY)

    incident = first.post("/incidents", json=INCIDENT).json()
    resolved = second.post(f"/incidents/{incident['id']}/resolve")

    assert (incident["tenant"], resolved.status_code, resolved.json()["tenant"]) == (ACME, 200, ACME)
    assert first.get("/incidents").json() == second.get("/incidents").json() == [resolved.json()]
    assert second.get(f"/incidents/{incident['id']}").json() == resolved.json()


OPERATIONS = {
    "create": ("POST", "/incidents", INCIDENT),
    "stream": ("POST", "/incidents/stream", INCIDENT),
    "list": ("GET", "/incidents", None),
    "get": ("GET", "/incidents/{}", None),
    "resolve": ("POST", "/incidents/{}/resolve", None),
}


@pytest.mark.parametrize(("method", "path", "body"), OPERATIONS.values(), ids=OPERATIONS.keys())
def test_simultaneous_requests_do_not_mix_tenants(
    application: FastAPI, stored: IncidentService, method: str, path: str, body: dict[str, str] | None
) -> None:
    # Оба запроса встречаются в get_service, и дальше идут вплотную: пауза длиннее развела бы их.
    # Тенант в `app.state` затирает второй. Первым дальше идёт тот, кто ждал: пул отдаёт ему поток
    # второго (последний освободившийся), и тенант в `threading.local` тоже чужой.
    own = {tenant: add(stored, tenant).id for tenant in KEY_OF}
    both = anyio.Event()
    arrived: list[None] = []

    async def meet() -> IncidentService:
        arrived.append(None)
        if len(arrived) == len(KEY_OF):
            both.set()
            await anyio.lowlevel.checkpoint()
        with anyio.fail_after(5):
            await both.wait()
        return stored

    application.dependency_overrides[get_service] = meet
    answers: dict[Tenant, tuple[bool, set[Tenant]]] = {}

    async def ask_both() -> None:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(application), base_url="http://test") as shared:

            async def ask(tenant: Tenant) -> None:
                response = await shared.request(method, path.format(own[tenant]), json=body, headers=bearer(KEY_OF[tenant]))
                seen = {name for name in KEY_OF if f'"tenant":"{name}"' in response.text}
                answers[tenant] = (response.is_success, seen)

            async with anyio.create_task_group() as group:
                for tenant in KEY_OF:
                    group.start_soon(ask, tenant)

    anyio.run(ask_both)

    assert answers == {tenant: (True, {tenant}) for tenant in KEY_OF}


NAMED = {
    "header": {"headers": {"X-Tenant": "globex"}},
    "query": {"params": {"tenant": "globex"}},
    "cookie": {"headers": {"Cookie": "tenant=globex"}},
    # `globex` есть в настройках: выдуманного тенанта сервис мог бы отбросить.
    "body": {"json": {**INCIDENT, "tenant": "globex"}},
}


@pytest.mark.parametrize("named", NAMED.values(), ids=NAMED.keys())
@pytest.mark.parametrize("operation", OPERATIONS)
def test_tenant_named_by_client_is_ignored(
    application: FastAPI, stored: IncidentService, operation: str, named: dict[str, Any]
) -> None:
    own, foreign = add(stored, ACME), add(stored, GLOBEX)
    if operation == "resolve":
        # `409` на закрытый чужой выдал бы и то, что он есть, и его статус.
        foreign = stored.resolve(GLOBEX, foreign.id)
    method, path, body = OPERATIONS[operation]
    acme = client(application, ACME_KEY)

    of_own, of_foreign = (
        acme.request(method, path.format(incident.id), **{"json": body, **named}) for incident in (own, foreign)
    )

    assert (of_own.is_success, '"tenant":"acme"' in of_own.text) == (True, True)
    if operation in {"get", "resolve"}:
        assert (of_foreign.status_code, of_foreign.json()) == NOT_FOUND
    assert "globex" not in of_own.text + of_foreign.text
    assert stored.list(GLOBEX) == [foreign]
