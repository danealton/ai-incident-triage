"""API-ключи: по ключу клиента находится его тенант. Без FastAPI — поиск общий для любого входа."""

import hashlib
from collections.abc import Sequence
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from triage.domain.models import TENANT_PATTERN, Tenant


class ApiKey(BaseModel):
    """Запись о ключе: сам ключ сервис не хранит, только его SHA-256."""

    tenant: Annotated[Tenant, StringConstraints(pattern=TENANT_PATTERN)]
    # repr=False: запись входит в настройки, а их repr может попасть в лог.
    hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] = Field(repr=False)


def key_hash(key: str) -> str:
    """SHA-256 без соли: ключ случайный, 256 бит. Для паролей так нельзя."""
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    """Сравнивается хеш случайного ключа, а не сам ключ: постоянное время сравнения не нужно."""

    def __init__(self, entries: Sequence[ApiKey]) -> None:
        self._tenants = {entry.hash: entry.tenant for entry in entries}

    def tenant_of(self, key: str) -> Tenant | None:  # pragma: no mutate — аннотация не вычисляется (PEP 649)
        return self._tenants.get(key_hash(key))
