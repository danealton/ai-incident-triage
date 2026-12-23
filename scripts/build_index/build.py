"""Индексы базы знаний из корпуса `knowledge/`; запуск — make index."""

import httpx2


def main(http_client: httpx2.Client | None = None) -> int:
    """Код выхода; `http_client` — шов для тестов."""
    return 0
