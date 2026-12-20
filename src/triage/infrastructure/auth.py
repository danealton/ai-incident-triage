"""API-ключи: по ключу клиента находится его тенант. Без FastAPI — поиск общий для любого входа."""

import hashlib
from collections.abc import Sequence

from pydantic import BaseModel

from triage.domain.models import Tenant


class ApiKey(BaseModel):
    """Запись о ключе: сам ключ сервис не хранит, только его SHA-256."""

    tenant: Tenant
    hash: str


def key_hash(key: str) -> str:
    """SHA-256 без соли: ключ случайный, 256 бит. Для паролей так нельзя."""
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    """Сравнивается хеш случайного ключа, а не сам ключ: постоянное время сравнения не нужно."""

    def __init__(self, entries: Sequence[ApiKey]) -> None:
        self._tenants = {entry.hash: entry.tenant for entry in entries}

    def tenant_of(self, key: str) -> Tenant | None:  # pragma: no mutate — аннотация не вычисляется (PEP 649)
        return self._tenants.get(key_hash(key))
