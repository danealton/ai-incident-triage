"""API-ключи: по ключу клиента находится его тенант. Без FastAPI — поиск общий для любого входа."""

import hashlib
from collections.abc import Sequence
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import TENANT_PATTERN, Tenant


class ApiKey(BaseModel):
    """Запись о ключе: сам ключ сервис не хранит, только его SHA-256."""

    tenant: Annotated[Tenant, StringConstraints(pattern=TENANT_PATTERN)]
    # repr=False: запись входит в настройки, а их repr может попасть в лог.
    hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] = Field(repr=False)
    # Область базы знаний; `None` — поля в записи нет, базы знаний у ключа нет.
    services: ServiceScope | None = None

    @model_validator(mode="before")
    @classmethod  # pragma: no mutate — без него pydantic сам обернёт функцию с `cls` в classmethod
    def _fields_are_known(cls, entry: Any) -> Any:
        """Опечатка в имени поля — ошибка. Не `extra="forbid"`: он напечатал бы имя, а им по ошибке мог стать сам ключ."""
        if isinstance(entry, dict) and entry.keys() - cls.model_fields.keys():
            raise ValueError("unknown field in API key entry")
        return entry

    @field_validator("services", mode="before")
    @classmethod  # pragma: no mutate — см. выше
    def _scope(cls, services: Any) -> Any:
        """Из JSON — список: `["*"]` — все сервисы; повтор имени множество потеряло бы молча."""
        if services is None:
            raise ValueError("services is null")
        if services == ["*"]:
            return ALL_SERVICES
        # `count`, а не множество: в списке может быть и нехешируемое.
        if isinstance(services, list) and any(
            services.count(name) > 1  # pragma: no mutate — `!=` то же самое: имя из списка встречается в нём хотя бы раз
            for name in services
        ):
            raise ValueError("repeated service")
        return services


def key_hash(key: str) -> str:
    """SHA-256 без соли: ключ случайный, 256 бит. Для паролей так нельзя."""
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    """Сравнивается хеш случайного ключа, а не сам ключ: постоянное время сравнения не нужно."""

    def __init__(self, entries: Sequence[ApiKey]) -> None:
        self._tenants = {entry.hash: entry.tenant for entry in entries}

    def tenant_of(self, key: str) -> Tenant | None:  # pragma: no mutate — аннотация не вычисляется (PEP 649)
        return self._tenants.get(key_hash(key))

    def entry_of(self, key: str) -> ApiKey | None:  # pragma: no mutate — аннотация не вычисляется (PEP 649)
        return None
