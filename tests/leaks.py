"""Поиск секретов в том, что сервис показал: текст, лог с полями записей, stdout и stderr."""

import pytest


def leaked_parts(
    secrets: tuple[str, ...], text: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    """Видимые начала и концы секретов: часть ключа или хеша — тоже утечка."""
    shown = text + caplog.text + str([vars(record) for record in caplog.records]) + "".join(capsys.readouterr())
    return [part for secret in secrets for part in (secret[:8], secret[-8:]) if part in shown]
