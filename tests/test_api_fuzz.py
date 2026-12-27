"""Фаззинг API по OpenAPI-схеме: все эндпоинты, ответы и коды — по контракту.

Вне прогона мутантов (pyproject.toml, tool.mutmut и cosmic-ray.toml): медленный, а
под fork mutmut Schemathesis падает с кодом 35.
"""

from pathlib import Path
from typing import Any

import pytest
import schemathesis
from apps import AUTH, app
from hypothesis import HealthCheck, find, settings
from knowledge_app import Provider, knowledge_app
from schemathesis.checks import allow_header_conformance

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


# Часть запросов Schemathesis сам шлёт без ключа и с неверными: так проверяется и отказ.
@schema.auth()
class ClientKey:
    def get(self, case: schemathesis.Case[Any], context: schemathesis.AuthContext) -> str:
        return AUTH["Authorization"]

    def set(self, case: schemathesis.Case[Any], data: str, context: schemathesis.AuthContext) -> None:
        case.headers["Authorization"] = data


# Сервис общий на все примеры одного эндпоинта: проверки смотрят только ответ.
# allow_header_conformance выключена: на 405 Starlette перечисляет в Allow методы
# только первого совпавшего маршрута (docs/backlog.md).
@pytest.mark.usefixtures("service")
@schema.parametrize()
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_api_conforms_to_openapi(case: schemathesis.Case[Any]) -> None:
    case.call_and_validate(excluded_checks=[allow_header_conformance])


def answered_by_handler(response: schemathesis.Response) -> bool:
    """`2xx`, а у чтения и закрытия — `404` обработчика: существующих `id` фаззер не знает."""
    return response.status_code in {200, 201} or (response.status_code, response.json()) == (404, {"detail": "incident not found"})


# С неверным ключом тест выше остался бы зелёным: отказ описан в схеме.
@pytest.mark.usefixtures("service")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/incidents"),
        ("POST", "/incidents/stream"),
        ("GET", "/incidents"),
        ("GET", "/incidents/{incident_id}"),
        ("POST", "/incidents/{incident_id}/resolve"),
    ],
)
def test_fuzzer_gets_past_key(method: str, path: str) -> None:
    find(schema[path][method].as_strategy(), lambda case: answered_by_handler(case.call()))


# У ключа общего приложения базы знаний нет: `403` приходит раньше проверки полей, и поля вопроса фаззер выше не видит.
KNOWLEDGE_KEY = {"Authorization": "Bearer acme-all"}


@pytest.fixture
def knowledge_schema(tmp_path: Path) -> schemathesis.BaseSchema:
    return schemathesis.openapi.from_asgi("/openapi.json", knowledge_app(tmp_path, Provider()))


knowledge = schemathesis.pytest.from_fixture("knowledge_schema").include(path="/knowledge/ask")


@knowledge.parametrize()
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_knowledge_base_conforms_to_openapi(case: schemathesis.Case[Any]) -> None:
    case.call_and_validate(headers=KNOWLEDGE_KEY, excluded_checks=[allow_header_conformance])


def test_fuzzer_gets_answer_from_knowledge_base(knowledge_schema: schemathesis.BaseSchema) -> None:
    question = knowledge_schema["/knowledge/ask"]["POST"].as_strategy()
    find(question, lambda case: case.call(headers=KNOWLEDGE_KEY).status_code == 200)
