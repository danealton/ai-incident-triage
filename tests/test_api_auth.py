"""Ключ в HTTP (спека 05, раздел 2): без верного ключа закрытый эндпоинт отвечает `401` и ничего не делает."""

import hashlib

import httpx2
import pytest
from apps import AUTH, TEST_KEY, ExplicitSettings, app
from fakes import DEFAULT
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from llm_fakes import FakeLLM

from triage.application.service import IncidentService
from triage.domain.models import IncidentIn, Tenant, TriagerKind
from triage.infrastructure.auth import ApiKey
from triage.main import create_app

INCIDENT = {"title": "Login fails", "description": "401"}
WRONG_KEY = "Wrong_Client-Key2".ljust(43, "w")
WRONG = {"Authorization": f"Bearer {WRONG_KEY}"}

# Открытые пути — явным списком: любой новый маршрут считается закрытым и без проверки ключа роняет тест.
OPEN = {"/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
CLOSED = [
    (method, route.path or "")
    for route in iter_route_contexts(app.routes)
    if route.path not in OPEN
    for method in sorted(route.methods or ())
]


def refusal(response: httpx2.Response) -> tuple[int, str, str | None, str | None]:
    headers = response.headers
    return response.status_code, response.text, headers.get("content-type"), headers.get("www-authenticate")


REFUSED = (401, '{"detail":"invalid API key"}', "application/json", "Bearer")


def test_closed_routes_are_found() -> None:
    # Без этого тест по маршрутам был бы зелёным и на пустом списке.
    assert {
        ("POST", "/incidents"),
        ("POST", "/incidents/stream"),
        ("GET", "/incidents"),
        ("GET", "/incidents/{incident_id}"),
        ("POST", "/incidents/{incident_id}/resolve"),
    } <= set(CLOSED)


without_valid_key = pytest.mark.parametrize("headers", [{}, WRONG], ids=["no-key", "wrong-key"])


def ask(method: str, path: str, headers: dict[str, str], params: dict[str, str] | None = None) -> httpx2.Response:
    """Запрос, верный во всём, кроме ключа; latin-1 — так заголовки читает Starlette."""
    body = INCIDENT if method == "POST" else None
    sent = httpx2.Headers(headers, encoding="latin-1")
    return TestClient(app).request(method, path, json=body, headers=sent, params=params)


@without_valid_key
@pytest.mark.parametrize(("method", "path"), CLOSED)
def test_closed_route_refuses_without_valid_key(
    service: IncidentService, method: str, path: str, headers: dict[str, str]
) -> None:
    incident = service.create(DEFAULT, IncidentIn.model_validate(INCIDENT))

    response = ask(method, path.format(incident_id=incident.id), headers)

    assert refusal(response) == REFUSED
    assert service.list(DEFAULT) == [incident]


@without_valid_key
@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/incidents/nope"), ("POST", "/incidents/nope/resolve"), ("POST", "/incidents/{resolved}/resolve")],
    ids=["get-unknown", "resolve-unknown", "resolve-resolved"],
)
def test_refusal_does_not_show_whether_incident_exists(
    service: IncidentService, method: str, path: str, headers: dict[str, str]
) -> None:
    # `404` или `409` раньше `401` выдали бы, какие `id` есть и какие закрыты.
    incident = service.create(DEFAULT, IncidentIn.model_validate(INCIDENT))
    service.resolve(DEFAULT, incident.id)

    assert refusal(ask(method, path.format(resolved=incident.id), headers)) == REFUSED


WRONG_CREDENTIALS = {
    "basic": {"Authorization": f"Basic {TEST_KEY}"},
    "no-key-after-scheme": {"Authorization": "Bearer"},
    "empty-key": {"Authorization": "Bearer "},
    "no-scheme": {"Authorization": TEST_KEY},
    # Хеш вместо ключа: утёкшая настройка не открывает вход.
    "hash": {"Authorization": f"Bearer {hashlib.sha256(TEST_KEY.encode()).hexdigest()}"},
    "lower": {"Authorization": f"Bearer {TEST_KEY.lower()}"},
    "longer-non-ascii": {"Authorization": f"Bearer {TEST_KEY}é"},
    "second-word": {"Authorization": f"Bearer {TEST_KEY} x"},
    "after-comma": {"Authorization": f"Bearer {TEST_KEY},x"},
    # Верный ключ не в том месте.
    "x-api-key": {"X-API-Key": TEST_KEY},
    "x-api-key-with-wrong-bearer": {**WRONG, "X-API-Key": TEST_KEY},
    "cookie": {"Cookie": f"api_key={TEST_KEY}; Authorization=Bearer {TEST_KEY}"},
}


wrong_credentials = pytest.mark.parametrize("headers", WRONG_CREDENTIALS.values(), ids=WRONG_CREDENTIALS.keys())


# На каждом маршруте: у потока ключ из cookie напрашивается так же, как ключ в URL.
@wrong_credentials
@pytest.mark.parametrize(("method", "path"), CLOSED)
def test_wrong_credentials_are_refused(method: str, path: str, headers: dict[str, str]) -> None:
    response = ask(method, path, headers)

    assert refusal(response) == REFUSED
    # Ответ не выдаёт, чем плох ключ: и остальные заголовки те же, что без ключа.
    assert response.headers == ask("GET", "/incidents", {}).headers


@pytest.mark.parametrize("name", ["api_key", "access_token"])
@pytest.mark.parametrize(("method", "path"), CLOSED)
def test_key_in_url_is_not_accepted(method: str, path: str, name: str) -> None:
    # `EventSource` не шлёт заголовков, и ключ в URL напрашивается, но URL попадает в логи доступа.
    assert refusal(ask(method, path, {}, params={name: TEST_KEY})) == REFUSED


@pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
@without_valid_key
def test_model_is_not_called_without_valid_key(path: str, headers: dict[str, str]) -> None:
    fake = FakeLLM()
    application = create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=fake.client())

    response = TestClient(application).post(path, json=INCIDENT, headers=headers)

    assert (refusal(response), fake.requests, fake.tool_requests) == (REFUSED, [], [])


@pytest.mark.parametrize("path", ["/incidents", "/incidents/stream"])
@without_valid_key
def test_body_errors_are_not_shown_without_valid_key(path: str, headers: dict[str, str]) -> None:
    assert refusal(TestClient(app).post(path, json={"title": ""}, headers=headers)) == REFUSED


def test_keys_belong_to_application() -> None:
    other = ApiKey(tenant=Tenant("other"), hash=hashlib.sha256(WRONG_KEY.encode()).hexdigest())
    first = TestClient(create_app(ExplicitSettings()))
    second = TestClient(create_app(ExplicitSettings(api_keys=(other,))))

    codes = [client.get("/incidents", headers=headers).status_code for client in (first, second) for headers in (AUTH, WRONG)]

    assert codes == [200, 401, 401, 200]
