"""Адаптер триажёра на эвристиках: категория по ключевым словам, владелец из реестра."""

from collections.abc import Generator

from triage.domain.events import TriageEvent
from triage.domain.models import Category, Incident, TriageResult, TriagerKind
from triage.domain.owners import OWNERS

# Категория -> ключевые слова; при нескольких совпадениях побеждает первое правило.
# Для infrastructure правил нет — её выбирает только LLM-адаптер.
RULES: dict[Category, list[str]] = {
    Category.AUTH: ["login", "auth", "token", "401", "403"],
    Category.DATABASE: ["sql", "deadlock", "timeout", "postgres", "db"],
    Category.API: ["500", "endpoint", "http", "rest"],
}


class HeuristicTriager:
    """Первый адаптер порта `Triager`: правила по ключевым словам, без сети."""

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        # Событий нет, но порт — генератор.
        yield from ()
        text = f"{incident.title} {incident.description}".lower()
        matched = [category for category, keys in RULES.items() if any(k in text for k in keys)]
        category = matched[0] if matched else Category.OTHER
        return TriageResult(
            incident_id=incident.id,
            category=category,
            severity=incident.severity,
            # Лимит заголовка IncidentIn совпадает с лимитом summary (1–200).
            summary=incident.title,
            suggested_actions=[
                f"Check recent deploys and logs related to: {', '.join(matched or [category])}"
            ],
            assignee=OWNERS[category],
            confidence=0.7 if matched else 0.2,
            triager=TriagerKind.HEURISTIC,
        )
