"""Контракт API: фаззинг всех эндпоинтов по OpenAPI-схеме и описанные коды ответов."""

from typing import Any

import pytest
import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.checks import allow_header_conformance

from triage.main import app

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


# Сервис общий на все примеры одного эндпоинта: проверки смотрят только ответ.
# allow_header_conformance выключена: на 405 Starlette перечисляет в Allow методы
# только первого совпавшего маршрута (docs/backlog.md).
@pytest.mark.usefixtures("service")
@schema.parametrize()
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_api_conforms_to_openapi(case: schemathesis.Case[Any]) -> None:
    case.call_and_validate(excluded_checks=[allow_header_conformance])


# Коды, до которых фаззер без состояния не дотягивается (409 — повторный resolve,
# 413 — тело больше лимита), всё равно обязаны быть в схеме.
@pytest.mark.parametrize(
    ("method", "path", "codes"),
    [
        ("post", "/incidents", {"201", "400", "413", "422"}),
        ("get", "/incidents", {"200"}),
        ("get", "/incidents/{incident_id}", {"200", "404", "422"}),
        ("post", "/incidents/{incident_id}/resolve", {"200", "404", "409", "422"}),
        ("get", "/health", {"200"}),
    ],
)
def test_documents_every_response_code(method: str, path: str, codes: set[str]) -> None:
    responses = app.openapi()["paths"][path][method]["responses"]

    assert set(responses) == codes
