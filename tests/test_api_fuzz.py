"""Фаззинг API по OpenAPI-схеме: все эндпоинты, ответы и коды — по контракту.

Вне прогона мутантов (pyproject.toml, tool.mutmut и cosmic-ray.toml): медленный, а
под fork mutmut Schemathesis падает с кодом 35.
"""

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
