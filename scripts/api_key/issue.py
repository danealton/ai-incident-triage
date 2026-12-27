"""Новый API-ключ для тенанта; запуск — make api-key TENANT=…"""

import secrets
import sys

from triage.domain.models import Tenant
from triage.infrastructure.auth import ApiKey, key_hash

USAGE = "нужен один TENANT: 1–50 символов a-z, 0-9 и «-», например make api-key TENANT=acme"


def main(argv: list[str]) -> int:
    key = secrets.token_urlsafe(32)  # pragma: no mutate — умолчание secrets те же 32 байта
    try:
        # Распаковка — в try: ValueError и у лишнего аргумента, и у неверного имени (ValidationError — её подкласс).
        [tenant] = argv
        entry = ApiKey(tenant=Tenant(tenant), hash=key_hash(key))
    except ValueError:
        print(USAGE, file=sys.stderr)
        return 1
    record = entry.model_dump_json(exclude_none=True)
    print(f"Ключ для {entry.tenant} — передать клиенту, повторно его не показать:\n{key}\n")
    print(f"Ключи уже есть — добавить запись в список TRIAGE_API_KEYS:\n{record}\n")
    print(f"Ключей ещё нет — строка для .env (вторая такая строка молча заменит первую):\nTRIAGE_API_KEYS=[{record}]")
    return 0
