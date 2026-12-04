"""Точка входа: FastAPI-приложение, эндпоинты инцидентов и сборка зависимостей."""

import json
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from triage.application.service import IncidentService
from triage.domain.errors import IncidentNotFoundError, InvalidTransitionError
from triage.domain.models import Incident, IncidentIn
from triage.infrastructure.config import settings
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

# Самый тяжёлый валидный инцидент в JSON — около 121 KiB (спека ДЗ №4, раздел 4.1).
MAX_BODY_BYTES = 128 * 1024


class BodySizeLimit:
    """Тело больше лимита — 413 до разбора JSON; читается не дальше лимита + 1 байт.

    Обрыв соединения посреди тела — приложение не вызывается: отвечать некому.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # pragma: no mutate — <, >, is на типах ASGI; пропуск lifespan — тест
            await self.app(scope, receive, send)
            return
        body = b""
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":  # pragma: no mutate — <=, is на типах ASGI
                return
            body += message.get("body", b"")
            more_body = bool(message.get("more_body"))
            if len(body) > self.max_bytes:
                response = JSONResponse({"detail": "request body too large"}, status_code=413)
                await response(scope, receive, send)  # pragma: no mutate — Response не читает receive
                return
        await self.app(scope, _replay(body, receive), send)


def _replay(body: bytes, receive: Receive) -> Receive:
    """Отдаёт приложению уже прочитанное тело, дальше — исходный канал (disconnect)."""
    pending: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

    async def replayed() -> Message:
        return pending.pop() if pending else await receive()

    return replayed


app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(BodySizeLimit, max_bytes=MAX_BODY_BYTES)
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
