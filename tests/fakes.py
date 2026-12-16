"""Fake-адаптеры доменных портов для тестов."""

from triage.domain.models import Category, Incident, TriageResult, TriagerKind


class FakeTriager:
    """Отдаёт фиксированный результат, как LLM-адаптер, и запоминает, какие инциденты получил."""

    def __init__(self) -> None:
        self.seen: list[Incident] = []

    def triage(self, incident: Incident) -> TriageResult:
        self.seen.append(incident)
        return TriageResult(
            incident_id=incident.id,
            category=Category.API,
            severity=incident.severity,
            summary="Fake summary",
            suggested_actions=["Fake action"],
            assignee="oncall-fake",
            confidence=0.5,
            triager=TriagerKind.LLM,
        )


class FailingTriager:
    """Падает, как упадёт LLM-адаптер на таймауте или невалидном ответе."""

    def triage(self, incident: Incident) -> TriageResult:
        raise TimeoutError("triager unavailable")
