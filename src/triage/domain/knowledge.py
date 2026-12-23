"""База знаний: тип документа, имя сервиса, область поиска и запрос."""

import re
from enum import Enum, StrEnum

from pydantic import BaseModel

from triage.domain.models import Tenant


class DocType(StrEnum):
    RUNBOOK = "runbook"
    INCIDENT = "incident"


# Только `fullmatch`: `$` в `match` пропускает перевод строки в конце.
SERVICE_NAME = re.compile(r"[a-z0-9-]{1,50}")


class AllServices(Enum):
    ALL = "*"


ALL_SERVICES = AllServices.ALL

type ServiceScope = frozenset[str] | AllServices


class SearchQuery(BaseModel):
    tenant: Tenant | None = None
    services: ServiceScope | None = None
    text: str
    doc_type: DocType | None = None
    top_k: int = 0
