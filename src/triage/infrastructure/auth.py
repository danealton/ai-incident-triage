"""API-ключи: по ключу клиента находится его тенант. Без FastAPI — поиск общий для любого входа."""

import hashlib
from collections.abc import Sequence
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, model_validator

from triage.domain.models import TENANT_PATTERN, Tenant


class ApiKey(BaseModel):
    """Запись о ключе: сам ключ сервис не хранит, только его SHA-256."""

    tenant: Annotated[Tenant, StringConstraints(pattern=TENANT_PATTERN)]
    # repr=False: запись входит в настройки, а их repr может попасть в лог.
    hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] = Field(repr=False)
    services: Any = None

    @model_validator(mode="before")
    @classmethod  # pragma: no mutate — без него pydantic сам обернёт функцию с `cls` в classmethod
    def _fields_are_known(cls, entry: Any) -> Any:
        """Опечатка в имени поля — ошибка. Не `extra="forbid"`: он напечатал бы имя, а им по ошибке мог стать сам ключ."""
        if isinstance(entry, dict) and entry.keys() - cls.model_fields.keys():
            raise ValueError("unknown field in API key entry")
        return entry


def key_hash(key: str) -> str:
    """SHA-256 без соли: ключ случайный, 256 бит. Для паролей так нельзя."""
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    """Сравнивается хеш случайного ключа, а не сам ключ: постоянное время сравнения не нужно."""

    def __init__(self, entries: Sequence[ApiKey]) -> None:
        self._tenants = {entry.hash: entry.tenant for entry in entries}

    def tenant_of(self, key: str) -> Tenant | None:  # pragma: no mutate — аннотация не вычисляется (PEP 649)
        return self._tenants.get(key_hash(key))
