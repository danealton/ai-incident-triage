"""Точка входа: FastAPI-приложение, эндпоинты инцидентов и сборка зависимостей."""

import json
import logging
from typing import Annotated, Any

import httpx2
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from triage.application.service import IncidentService
from triage.domain.errors import IncidentNotFoundError, InvalidTransitionError
from triage.domain.models import Incident, IncidentIn, TriagerKind
from triage.infrastructure.config import Settings
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.memory import InMemoryIncidentRepository

# Формат записей логгера `triage` в stderr; uvicorn печатает свои строки сам.
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
# Самый тяжёлый валидный инцидент в JSON — около 121 KiB (спека ДЗ №4, раздел 4.1).
MAX_BODY_BYTES = 128 * 1024

router = APIRouter()


def create_app(
    settings: Settings,
    llm_http_client: httpx2.Client | None = None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
) -> FastAPI:
    """Приложение со своим сервисом и репозиторием; окружение читает вызывающий."""
    # Тело больше лимита — 413 до разбора JSON, обработчик не вызывается (Starlette
    # RequestBodyLimitMiddleware): по Content-Length и по подсчёту байт chunked-тела.
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",  # pragma: no mutate — без аргумента FastAPI ставит тот же "0.1.0"
        max_body_size=MAX_BODY_BYTES,
    )
    # Один на сервис и адаптер: инструмент модели ищет прошлые инциденты там, куда их пишет сервис.
    repository = InMemoryIncidentRepository()
    triager = (
        LLMTriager(settings, repository, llm_http_client)
        # cosmic-ray: `==` для члена Enum равносилен `is`; `>=` — StrEnum сравнивает строки, а
        # при двух значениях "heuristic" < "llm" выбор тот же. Pragma скрывает и неэквивалентного
        # мутанта `is not` у mutmut: его ловят test_llm_setting_hands_triage_to_model и
        # test_triages_with_heuristics_by_default (pragma действует на оба инструмента).
        if settings.triager is TriagerKind.LLM  # pragma: no mutate — см. выше
        else HeuristicTriager()
    )
    app.state.service = IncidentService(
        repository,
        triager,
        HeuristicTriager(),
    )
    app.exception_handler(RequestValidationError)(reject_invalid_request)
    app.include_router(router)
    return app


def app_from_env() -> FastAPI:
    """Фабрика для `uvicorn --factory`: настройки из окружения и `.env` при запуске, логгер `triage` (`LOG_LEVEL`)."""
    settings = Settings()
    _configure_logging(settings.log_level)
    return create_app(settings)


def _configure_logging(level: str) -> None:
    """Свой обработчик только у логгера `triage`: корневой включил бы `httpx2` INFO с полным URL.

    Замена списка обработчиков — без дублей при повторном вызове; propagate=False — без дублей
    от обработчика на корневом (`OPENAI_LOG` зовёт `basicConfig`, `uvicorn --log-config`).
    """
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger = logging.getLogger("triage")
    # None роняет тесты, но и сам pytest (addHandler в pytest_sessionfinish): mutmut видит не падение, а suspicious.
    logger.handlers = [handler]  # pragma: no mutate — см. выше
    logger.setLevel(level.upper())
    # None ложно, как False (logging проверяет `not propagate`); True ловит test_triage_record_is_not_repeated_by_root_handler.
    logger.propagate = False  # pragma: no mutate — см. выше


def get_service(request: Request) -> IncidentService:
    service: IncidentService = request.app.state.service
    return service


InjectedService = Annotated[IncidentService, Depends(get_service)]


class ErrorMessage(BaseModel):
    """Тело ошибки `HTTPException`: `{"detail": "..."}`."""

    detail: str


# Коды ответов в OpenAPI — контракт: tests/test_api_contract.py, фаззер — tests/test_api_fuzz.py.
NOT_FOUND: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    404: {"model": ErrorMessage, "description": "Incident not found"}
}


def reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [_encodable(detail) for detail in jsonable_encoder(error.errors())]
    return JSONResponse(status_code=422, content={"detail": details})


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post(
    "/incidents",
    status_code=201,
    responses={
        400: {"model": ErrorMessage, "description": "Body cannot be decoded"},
        413: {"description": "Request body larger than 128 KiB"},
    },
)
def create_incident(payload: IncidentIn, service: InjectedService) -> Incident:
    return service.create(payload)


@router.get("/incidents")
def list_incidents(service: InjectedService) -> list[Incident]:
    return service.list()


@router.get("/incidents/{incident_id}", responses=NOT_FOUND)
def get_incident(incident_id: str, service: InjectedService) -> Incident:
    incident = service.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@router.post(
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
