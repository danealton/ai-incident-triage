"""База знаний: тип документа корпуса."""

from enum import StrEnum


class DocType(StrEnum):
    RUNBOOK = "runbook"
    INCIDENT = "incident"
