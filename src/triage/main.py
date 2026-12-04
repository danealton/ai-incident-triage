"""Точка входа: FastAPI-приложение, эндпоинты инцидентов и сборка зависимостей."""

import json
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from triage.application.service import IncidentService
from triage.domain.errors import IncidentNotFoundError, InvalidTransitionError
from triage.domain.models import Incident, IncidentIn
from triage.infrastructure.config import settings
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

app = FastAPI(title=settings.app_name, version="0.1.0")
_service = IncidentService(InMemoryIncidentRepository(), HeuristicTriager())


def get_service() -> IncidentService:
    return _service


InjectedService = Annotated[IncidentService, Depends(get_service)]


@app.exception_handler(RequestValidationError)
def reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [_encodable(detail) for detail in jsonable_encoder(error.errors())]
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/incidents", status_code=201)
def create_incident(payload: IncidentIn, service: InjectedService) -> Incident:
    return service.create(payload)


@app.get("/incidents")
def list_incidents(service: InjectedService) -> list[Incident]:
    return service.list()


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str, service: InjectedService) -> Incident:
    incident = service.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@app.post("/incidents/{incident_id}/resolve")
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
