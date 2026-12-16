"""Реестр владельцев: категория инцидента → дежурная команда."""

from triage.domain.models import Category

# Владельца даёт реестр по category; модель не назначает assignee.
OWNERS: dict[Category, str | None] = {
    Category.AUTH: "oncall-auth",
    Category.DATABASE: "oncall-db",
    Category.API: "oncall-api",
    Category.INFRASTRUCTURE: "oncall-infra",
    Category.OTHER: None,
}
