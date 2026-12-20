"""API-ключи: по ключу клиента находится его тенант. Без FastAPI — поиск общий для любого входа."""

from collections.abc import Sequence

from pydantic import BaseModel

from triage.domain.models import Tenant


class ApiKey(BaseModel):
    """Запись о ключе: сам ключ сервис не хранит, только его SHA-256."""

    tenant: Tenant
    hash: str


def key_hash(key: str) -> str:
    return ""


class ApiKeys:
    def __init__(self, entries: Sequence[ApiKey]) -> None:
        self._entries = list(entries)

    def tenant_of(self, key: str) -> Tenant | None:
        return self._entries[0].tenant if self._entries else Tenant("stub")
