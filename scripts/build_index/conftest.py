import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def root(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Пустой рабочий каталог, окружение без `TRIAGE_*` и `OPENAI_*`, ретраи SDK без пауз.

    Не tmp_path: под форками mutmut он даёт suspicious.
    """
    for name in [name for name in os.environ if name.startswith(("TRIAGE_", "OPENAI_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    with tempfile.TemporaryDirectory() as name, monkeypatch.context() as context:
        context.chdir(name)
        yield Path(name).resolve()
