"""Реестр владельцев: категория инцидента → дежурная команда."""

from triage.domain.models import Category

OWNERS: dict[Category, str | None] = {}
