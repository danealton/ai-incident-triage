"""Точка входа: FastAPI-приложение, эндпоинты инцидентов и сборка зависимостей."""

import json
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from triage.application.service import IncidentService
from triage.domain.errors import IncidentNotFoundError, InvalidTransitionError
from triage.domain.models import Incident, IncidentIn
from triage.infrastructure.config import Settings, settings
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

# Самый тяжёлый валидный инцидент в JSON — около 121 KiB (спека ДЗ №4, раздел 4.1).
MAX_BODY_BYTES = 128 * 1024


def create_app(settings: Settings) -> FastAPI:
    raise NotImplementedError


def app_from_env() -> FastAPI:
    raise NotImplementedError


# Тело больше лимита — 413 до разбора JSON, обработчик не вызывается (Starlette
# RequestBodyLimitMiddleware): по Content-Length и по подсчёту байт chunked-тела.
app = FastAPI(title=settings.app_name, version="0.1.0", max_body_size=MAX_BODY_BYTES)
_service = IncidentService(InMemoryIncidentRepository(), HeuristicTriager())


def get_service() -> IncidentService:
    return _service


InjectedService = Annotated[IncidentService, Depends(get_service)]


class ErrorMessage(BaseModel):
    """Тело ошибки `HTTPException`: `{"detail": "..."}`."""

    detail: str


# Коды ответов в OpenAPI — контракт: tests/test_api_contract.py, фаззер — tests/test_api_fuzz.py.
NOT_FOUND: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    404: {"model": ErrorMessage, "description": "Incident not found"}
}


@app.exception_handler(RequestValidationError)
def reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [_encodable(detail) for detail in jsonable_encoder(error.errors())]
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/incidents",
    status_code=201,
    responses={
        400: {"model": ErrorMessage, "description": "Body cannot be decoded"},
        413: {"description": "Request body larger than 128 KiB"},
    },
)
def create_incident(payload: IncidentIn, service: InjectedService) -> Incident:
    return service.create(payload)


@app.get("/incidents")
def list_incidents(service: InjectedService) -> list[Incident]:
    return service.list()


@app.get("/incidents/{incident_id}", responses=NOT_FOUND)
def get_incident(incident_id: str, service: InjectedService) -> Incident:
    incident = service.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@app.post(
    "/incidents/{incident_id}/resolve",
    responses={
        **NOT_FOUND,
        409: {"model": ErrorMessage, "description": "Incident already resolved"},
    },
)
def resolve_incident(incident_id: str, service: InjectedService) -> Incident:
    try:
        return service.resolve(incident_id)
    except IncidentNotFoundError as error:
        raise HTTPException(status_code=404, detail="incident not found") from error
    except InvalidTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def _encodable(detail: dict[str, Any]) -> dict[str, Any]:
    """Ошибка валидации без эха входа, если вход не кодируется в UTF-8 (одиночный суррогат).

    Стандартный обработчик 422 возвращает input как есть, и ответ с ним падает в 500.
    """
    try:
        json.dumps(detail, ensure_ascii=False).encode()  # pragma: no mutate — None ложно, как False
    except UnicodeEncodeError:
        return {key: value for key, value in detail.items() if key != "input"}
    return detail
