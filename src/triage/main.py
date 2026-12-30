"""Точка входа: FastAPI-приложение, эндпоинты инцидентов, базы знаний, расследований и MCP, сборка зависимостей."""

import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from functools import cache
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import httpx2
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict

from triage.application.investigation import InvestigationService
from triage.application.knowledge import KnowledgeService
from triage.application.service import IncidentService
from triage.domain.agent import Investigation
from triage.domain.errors import (
    ApprovalNotFoundError,
    ApprovalRefusedError,
    IncidentNotFoundError,
    InvalidTransitionError,
    InvestigationNotFoundError,
    KnowledgeUnavailableError,
    ModelError,
    ServiceNotAllowedError,
    ToolUnavailableError,
)
from triage.domain.events import (
    Delta,
    Fallback,
    ServiceEvent,
    ToolFinished,
    ToolStarted,
)
from triage.domain.knowledge import (
    DocType,
    GroundedAnswer,
    Question,
    ServiceName,
    ServiceScope,
    search_scope,
)
from triage.domain.models import Incident, IncidentIn, Tenant, TriagerKind
from triage.infrastructure.auth import ApiKey, ApiKeys
from triage.infrastructure.config import Settings
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.llm.agent import ChatAgentModel
from triage.infrastructure.llm.answerer import LLMAnswerer
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.embeddings import NomicEmbeddings
from triage.infrastructure.llm.prompt import (
    INVESTIGATION_PROMPT,
    investigation_message,
)
from triage.infrastructure.mcp.client_adapter import McpToolExecutorAdapter
from triage.infrastructure.mcp.http import (
    McpResponse,
    access_of_request,
    mcp_over_http,
)
from triage.infrastructure.mcp.server import Access, build_server
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.infrastructure.retrieval.retriever import SqliteHybridRetriever

# Формат записей логгера `triage` в stderr; uvicorn печатает свои строки сам.
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
# Самый тяжёлый валидный инцидент в JSON — около 121 KiB (спека ДЗ №4, раздел 4.1).
MAX_BODY_BYTES = 128 * 1024

router = APIRouter()
logger = logging.getLogger(__name__)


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
        lifespan=_serve_mcp,
    )
    # Один на сервис и адаптер: инструмент модели ищет прошлые инциденты там, куда их пишет сервис.
    repository = InMemoryIncidentRepository()
    # Один на триаж, ответ и агента — у них общий breaker; собирается, только если нужен: окружение SDK проверяет конструктор.
    chat = cache(lambda: ChatModel(settings, llm_http_client))
    triager = (
        LLMTriager(chat(), repository)
        # cosmic-ray: `==` для члена Enum равносилен `is`; `>=` — StrEnum сравнивает строки, а
        # при двух значениях "heuristic" < "llm" выбор тот же. Pragma скрывает и неэквивалентного
        # мутанта `is not` у mutmut: его ловят test_llm_setting_hands_triage_to_model и
        # test_triages_with_heuristics_by_default (pragma действует на оба инструмента).
        if settings.triager is TriagerKind.LLM  # pragma: no mutate — см. выше
        else HeuristicTriager()
    )
    app.state.api_keys = ApiKeys(settings.api_keys)
    incidents = IncidentService(
        repository,
        triager,
        HeuristicTriager(),
    )
    retriever = _retriever(settings, llm_http_client)
    app.state.service = incidents
    app.state.knowledge = retriever and KnowledgeService(retriever, LLMAnswerer(chat()))
    # Модель и инструменты — на каждый запуск. `chat()` здесь не зовём: без базы знаний запусков нет, и окружение SDK проверять незачем.
    app.state.investigations = InvestigationService(
        incidents,
        lambda incident_id: ChatAgentModel(chat(), incident_id),
        lambda tenant, services: McpToolExecutorAdapter(
            build_server(incidents, retriever, lambda _ctx: Access(tenant, services))
        ),
        INVESTIGATION_PROMPT,
        investigation_message,
    )
    app.state.mcp_server = build_server(incidents, retriever, access_of_request)
    app.exception_handler(RequestValidationError)(reject_invalid_request)
    app.exception_handler(ServiceNotAllowedError)(refuse_service)
    app.include_router(router)
    return app


@asynccontextmanager  # pragma: no mutate — без него FastAPI сам обернёт генератор
async def _serve_mcp(app: FastAPI) -> AsyncIterator[None]:
    async with mcp_over_http(app.state.mcp_server) as app.state.mcp:
        yield


def _retriever(
    settings: Settings,
    http_client: httpx2.Client | None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
) -> SqliteHybridRetriever | None:  # pragma: no mutate — см. выше
    """База знаний нужна ключам с `services`, без них — `None`. Без индекса сервис не стартует, а не отказывает на первом вопросе."""
    tenants = [entry.tenant for entry in settings.api_keys if entry.services is not None]
    if not tenants:
        return None
    if settings.knowledge_dir is None:
        raise KnowledgeUnavailableError("TRIAGE_KNOWLEDGE_DIR is not set, but an API key has services")
    retriever = SqliteHybridRetriever(Path(settings.knowledge_dir), NomicEmbeddings(settings, http_client))
    for tenant in tenants:
        retriever.check(tenant)
    return retriever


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

# auto_error=False: ответ на запрос без ключа — тот же, что на неверный ключ.
BearerKey = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def get_api_key(request: Request, key: BearerKey) -> ApiKey:
    """Единственное место, где HTTP узнаёт ключ, а с ним — тенанта (ADR-0003)."""
    api_keys: ApiKeys = request.app.state.api_keys
    entry = api_keys.entry_of(key.credentials) if key else None
    if entry is None:
        # Регистр имени заголовка не важен: мутанты имени эквивалентны. Значение проверяет test_api_auth.
        headers = {"WWW-Authenticate": "Bearer"}  # pragma: no mutate — см. выше
        raise HTTPException(status_code=401, detail="invalid API key", headers=headers)
    return entry


InjectedApiKey = Annotated[ApiKey, Depends(get_api_key)]


def get_tenant(entry: InjectedApiKey) -> Tenant:
    return entry.tenant


InjectedTenant = Annotated[Tenant, Depends(get_tenant)]


class KnowledgeAccess(NamedTuple):
    """Чьи документы и каких сервисов открыты ключу."""

    tenant: Tenant
    services: ServiceScope


def get_knowledge_access(entry: InjectedApiKey) -> KnowledgeAccess:
    """Ключу без базы знаний — отказ до проверки полей тела."""
    return KnowledgeAccess(entry.tenant, search_scope(entry.services, None))


def get_knowledge(request: Request) -> KnowledgeService:
    """`None` в состоянии приложения — только когда базы знаний нет ни у одного ключа: каждому уже отказал `get_knowledge_access`."""
    knowledge: KnowledgeService = request.app.state.knowledge
    return knowledge


def get_investigations(request: Request) -> InvestigationService:
    investigations: InvestigationService = request.app.state.investigations
    return investigations


InjectedInvestigations = Annotated[InvestigationService, Depends(get_investigations)]


class ErrorMessage(BaseModel):
    """Тело ошибки с одним сообщением: `{"detail": "..."}`."""

    detail: str


class KnowledgeQuestion(BaseModel):
    # Не как в `IncidentIn`: отброшенная опечатка в `service` молча расширила бы поиск.
    model_config = ConfigDict(extra="forbid")

    question: Question
    service: ServiceName | None = None
    doc_type: DocType | None = None


# Коды ответов в OpenAPI — контракт: tests/test_api_contract.py, фаззер — tests/test_api_fuzz.py.
NOT_FOUND: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    404: {"model": ErrorMessage, "description": "Incident not found"}
}
# Схема — в `content`, а не `model`: у SSE-эндпоинта FastAPI записал бы `model` под `text/event-stream`.
UNAUTHORIZED: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — см. выше
    401: {
        "content": {"application/json": {"schema": ErrorMessage.model_json_schema()}},
        "headers": {"WWW-Authenticate": {"schema": {"type": "string"}}},
        "description": "No valid API key",
    }
}
BAD_BODY: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — см. выше
    400: {
        "content": {"application/json": {"schema": ErrorMessage.model_json_schema()}},
        "description": "Body cannot be decoded",
    },
    413: {"description": "Request body larger than 128 KiB"},
}


FORBIDDEN: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — см. выше
    403: {"model": ErrorMessage, "description": "The key does not open this service"}
}
UNAVAILABLE: dict[int | str, dict[str, Any]] = {  # pragma: no mutate — см. выше
    503: {"model": ErrorMessage, "description": "The knowledge base cannot answer now"}
}


# Причины остановки и что делать человеку; полноту держит tests/test_api_contract.py.
INVESTIGATION = """Agent run: it reads similar incidents and the knowledge base, and never changes data itself.

What to do next depends on `stop_reason`:
- `completed` — read `answer`; nothing was changed.
- `awaiting_approval` — check `approval.arguments`, then `POST /approvals/{id}` executes exactly this call. To decline, do nothing. \
`approval` is null when the call was already used: see the notes of the incident.
- `max_steps_reached`, `budget_exceeded`, `loop_detected` — there is no plan: check `tool_calls` and run again, or investigate by hand."""
NO_INCIDENT = "incident not found"
NO_INVESTIGATION = "investigation not found: run it with this key first"
NO_APPROVAL = (
    "approval not found: it was already used, replaced by a newer run or created by a key with other services; "
    "check the notes of the incident"
)


def refuse_service(request: Request, error: ServiceNotAllowedError) -> JSONResponse:
    """Правило доступа — `search_scope`; отказ один на все случаи."""
    return JSONResponse(status_code=403, content={"detail": str(error)})


def reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [_encodable(detail) for detail in jsonable_encoder(error.errors())]
    return JSONResponse(status_code=422, content={"detail": details})


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/incidents", status_code=201, responses=UNAUTHORIZED | BAD_BODY)
def create_incident(payload: IncidentIn, tenant: InjectedTenant, service: InjectedService) -> Incident:
    return service.create(tenant, payload)


def open_stream(payload: IncidentIn, tenant: InjectedTenant, service: InjectedService) -> Iterator[Iterator[ServiceEvent]]:
    """Поток сервиса; выход зависимости закрывает его: сам FastAPI при уходе клиента бросает генератор незакрытым."""
    with closing(service.create_stream(tenant, payload)) as events:
        yield events


# Других параметров не добавлять: при их 422 зависимость уже выполнена. Область зависимости — по умолчанию
# (`request`): с `function` поток закрылся бы до ответа.
@router.post("/incidents/stream", response_class=EventSourceResponse, responses=UNAUTHORIZED | BAD_BODY)
def stream_incident(events: Annotated[Iterator[ServiceEvent], Depends(open_stream)]) -> Iterator[ServerSentEvent]:
    for event in events:
        yield _sse(event)


@router.get("/incidents", responses=UNAUTHORIZED)
def list_incidents(tenant: InjectedTenant, service: InjectedService) -> list[Incident]:
    return service.list(tenant)


@router.get("/incidents/{incident_id}", responses=UNAUTHORIZED | NOT_FOUND)
def get_incident(incident_id: str, tenant: InjectedTenant, service: InjectedService) -> Incident:
    incident = service.get(tenant, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@router.post(
    "/incidents/{incident_id}/resolve",
    responses={
        **UNAUTHORIZED,
        **NOT_FOUND,
        409: {"model": ErrorMessage, "description": "Incident already resolved"},
    },
)
def resolve_incident(incident_id: str, tenant: InjectedTenant, service: InjectedService) -> Incident:
    try:
        return service.resolve(tenant, incident_id)
    except IncidentNotFoundError as error:
        raise HTTPException(status_code=404, detail="incident not found") from error
    except InvalidTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/knowledge/ask", responses=UNAUTHORIZED | FORBIDDEN | BAD_BODY | UNAVAILABLE)
def ask_knowledge(
    payload: KnowledgeQuestion,
    access: Annotated[KnowledgeAccess, Depends(get_knowledge_access)],
    knowledge: Annotated[KnowledgeService, Depends(get_knowledge)],
) -> GroundedAnswer:
    try:
        return knowledge.ask(access.tenant, access.services, payload.question, payload.service, payload.doc_type)
    except (ModelError, KnowledgeUnavailableError) as error:
        logger.warning("knowledge base cannot answer: %s: %s", type(error).__name__, error)
        raise HTTPException(status_code=503, detail="knowledge base is unavailable") from error


@router.post(
    "/incidents/{incident_id}/investigate",
    description=INVESTIGATION,
    responses={
        **UNAUTHORIZED,
        **FORBIDDEN,
        **NOT_FOUND,
        409: {"model": ErrorMessage, "description": "Triage is not finished"},
        503: {"model": ErrorMessage, "description": "The model, the embeddings or the index is unavailable: `detail` says what to do"},
    },
)
def investigate_incident(
    incident_id: str,
    access: Annotated[KnowledgeAccess, Depends(get_knowledge_access)],
    investigations: InjectedInvestigations,
) -> Investigation:
    try:
        return investigations.investigate(access.tenant, access.services, incident_id)
    except IncidentNotFoundError as error:
        raise HTTPException(status_code=404, detail=NO_INCIDENT) from error
    except InvalidTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ModelError as error:
        logger.warning("investigation failed: %s: %s", type(error).__name__, error)
        raise HTTPException(status_code=503, detail="model is unavailable, try again later") from error
    except ToolUnavailableError as error:
        logger.warning("investigation failed: %s: %s", type(error).__name__, error)
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get(
    "/incidents/{incident_id}/investigation",
    description=f"Last finished run of this key's services.\n\n{INVESTIGATION}",
    responses={**UNAUTHORIZED, 404: {"model": ErrorMessage, "description": "No result for this key"}},
)
def get_investigation(incident_id: str, entry: InjectedApiKey, investigations: InjectedInvestigations) -> Investigation:
    try:
        return investigations.latest(entry.tenant, entry.services, incident_id)
    except InvestigationNotFoundError as error:
        raise HTTPException(status_code=404, detail=NO_INVESTIGATION) from error


@router.post(
    "/approvals/{approval_id}",
    description="Executes the shown call once. After `500` check the notes of the incident before a new run: the note may be saved.",
    responses={
        **UNAUTHORIZED,
        404: {"model": ErrorMessage, "description": "No such approval for this key"},
        409: {"model": ErrorMessage, "description": "The tool refused the call: no note was saved and the approval is used, start a new run"},
    },
)
def approve_call(approval_id: str, entry: InjectedApiKey, investigations: InjectedInvestigations) -> Incident:
    try:
        return investigations.approve(entry.tenant, entry.services, approval_id)
    except ApprovalNotFoundError as error:
        raise HTTPException(status_code=404, detail=NO_APPROVAL) from error
    except ApprovalRefusedError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


# Тело описывает протокол MCP, а не OpenAPI.
@router.post("/mcp", include_in_schema=False)
def serve_mcp(request: Request, entry: InjectedApiKey) -> McpResponse:
    return McpResponse(request.app.state.mcp, Access(entry.tenant, entry.services))


def _sse(event: ServiceEvent) -> ServerSentEvent:
    """Событие сервиса в формате потока (спека 04, раздел 7.1)."""
    match event:
        case ToolStarted(name=name):
            return ServerSentEvent(event="tool_start", data={"tool": name})
        case ToolFinished(name=name, ok=ok):
            return ServerSentEvent(event="tool_result", data={"tool": name, "ok": ok})
        case Delta(text=text):
            return ServerSentEvent(event="delta", data={"text": text})
        case Fallback(reason=reason):
            return ServerSentEvent(event="fallback", data={"reason": reason})
    return ServerSentEvent(event="done", data=event.incident)


def _encodable(detail: dict[str, Any]) -> dict[str, Any]:
    """Ошибка валидации без эха входа, если вход не кодируется в UTF-8 (одиночный суррогат).

    Стандартный обработчик 422 возвращает input как есть, и ответ с ним падает в 500.
    """
    try:
        json.dumps(detail, ensure_ascii=False).encode()  # pragma: no mutate — None ложно, как False
    except UnicodeEncodeError:
        return {key: value for key, value in detail.items() if key != "input"}
    return detail
