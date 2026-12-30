"""База знаний: тип документа, имя сервиса, область поиска, запрос, найденный фрагмент, числа, ответ и правило цитат."""

import re
from collections.abc import Sequence
from enum import Enum, StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

from triage.domain.errors import ServiceNotAllowedError
from triage.domain.models import Tenant


class DocType(StrEnum):
    RUNBOOK = "runbook"
    INCIDENT = "incident"


# Только `fullmatch`: `$` в `match` пропускает перевод строки в конце.
SERVICE_NAME = re.compile(r"[a-z0-9-]{1,50}")
SHARED = "shared"  # документы, которые видны при любой области


# Не `StrEnum`: строку можно перебрать как множество имён, и `mypy` этого не заметит.
class AllServices(Enum):
    ALL = "*"


ALL_SERVICES = AllServices.ALL


def _names_service(name: str) -> bool:
    return name != SHARED and SERVICE_NAME.fullmatch(name) is not None


def _is_service(name: str) -> str:
    if not _names_service(name):
        raise ValueError("invalid service")
    return name


# Имя в запросе извне: правило то же, а схема его называет — клиент видит его до запроса.
ServiceName = Annotated[
    str,
    AfterValidator(_is_service),
    Field(json_schema_extra={"pattern": f"^{SERVICE_NAME.pattern}$", "not": {"const": SHARED}}),
]


type ServiceScope = (
    Annotated[frozenset[Annotated[str, AfterValidator(_is_service)]], Field(min_length=1)]
    | Annotated[AllServices, Field(strict=True)]  # строка "*" в коде — не «все»; из JSON — «все»
)


def search_scope(
    allowed: ServiceScope | None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    requested: str | None,  # pragma: no mutate — см. выше
) -> ServiceScope:
    """Сервис из запроса только сужает область ключа. Отказ один на все случаи: по нему не узнать, какие сервисы есть."""
    if allowed is not None:
        if requested is None:
            return allowed
        if (
            _names_service(requested)
            if allowed is ALL_SERVICES  # pragma: no mutate — у перечисления `==` то же, что `is`
            else requested in allowed
        ):
            return frozenset({requested})
    raise ServiceNotAllowedError("service is not allowed")


# Пределы — одни у запроса извне и у поиска: вопрос, принятый HTTP, поиск не отвергнет.
Question = Annotated[str, Field(min_length=1, max_length=1000)]


class SearchQuery(BaseModel):
    """Умолчания у `services` нет: забытое значение не превращается в «все»."""

    tenant: Tenant
    services: ServiceScope
    text: Question
    doc_type: DocType | None = None
    top_k: int = Field(default=5, ge=1, le=10)


class ChunkMetadata(BaseModel):
    title: str
    section: str
    service: str
    doc_type: DocType


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    content: str
    score: float
    metadata: ChunkMetadata


class ServiceStats(BaseModel):
    """Сколько документов и фрагментов у сервиса."""

    service: str  # не `ServiceName`: он отвергает `shared`
    documents: int
    chunks: int


class Citation(BaseModel):
    chunk_id: str
    quote: str


class GroundedAnswer(BaseModel):
    answer: str
    citations: list[Citation]
    insufficient_evidence: bool


def citation_errors(answer: GroundedAnswer, chunks: Sequence[RetrievedChunk]) -> list[str]:
    """Все нарушения правила цитат, у одной цитаты — первое; текста модели в них нет: он не попадёт ни в лог, ни в исключение."""
    contents = {chunk.chunk_id: _collapsed(chunk.content) for chunk in chunks}
    errors: list[str] = []
    for number, citation in enumerate(answer.citations):
        quote = _collapsed(citation.quote)
        if citation.chunk_id not in contents:
            errors.append(f"citations[{number}]: chunk_id is not one of the retrieved chunks")
        elif not quote:
            errors.append(f"citations[{number}]: quote is empty")
        elif quote not in contents[citation.chunk_id]:
            errors.append(f"citations[{number}]: quote is not a continuous fragment of the chunk")
    if answer.insufficient_evidence and answer.citations:
        errors.append("insufficient_evidence is true: citations must be empty")
    if not answer.insufficient_evidence and not answer.citations:
        errors.append("insufficient_evidence is false: at least one citation is required")
    return errors


def _collapsed(text: str) -> str:
    return " ".join(text.split())
