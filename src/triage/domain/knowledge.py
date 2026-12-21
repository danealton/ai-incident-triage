"""База знаний: тип документа корпуса и имя сервиса."""

import re
from enum import StrEnum


class DocType(StrEnum):
    RUNBOOK = "runbook"
    INCIDENT = "incident"


# Только `fullmatch`: `$` в `match` пропускает перевод строки в конце.
SERVICE_NAME = re.compile(r"[a-z0-9-]{1,50}")
