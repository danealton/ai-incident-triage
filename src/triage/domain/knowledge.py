"""База знаний: тип документа, имя сервиса, область поиска, запрос и найденный фрагмент."""

import re
from enum import Enum, StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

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


def _is_service(name: str) -> str:
    if name == SHARED or not SERVICE_NAME.fullmatch(name):
        raise ValueError("invalid service")
    return name


type ServiceScope = (
    Annotated[frozenset[Annotated[str, AfterValidator(_is_service)]], Field(min_length=1)]
    | Annotated[AllServices, Field(strict=True)]  # строка "*" в коде — не «все»; из JSON — «все»
)


def search_scope(allowed: ServiceScope | None, requested: str | None) -> ServiceScope:
    return frozenset({"stub"})


class SearchQuery(BaseModel):
    """Умолчания у `services` нет: забытое значение не превращается в «все»."""

    tenant: Tenant
    services: ServiceScope
    text: str = Field(min_length=1, max_length=1000)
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
