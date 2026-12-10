"""Fake-адаптеры доменных портов для тестов."""

from triage.domain.models import Incident, TriageResult


class FakeTriager:
    """Отдаёт фиксированный результат и запоминает, какие инциденты получил."""

    def __init__(self) -> None:
        self.seen: list[Incident] = []

    def triage(self, incident: Incident) -> TriageResult:
        self.seen.append(incident)
        return TriageResult(
            incident_id=incident.id,
            tags=["fake"],
            assignee="oncall-fake",
            suggested_fix="Fake fix",
            confidence=0.5,
        )


class FailingTriager:
    """Падает, как упадёт LLM-адаптер на таймауте или невалидном ответе."""

    def triage(self, incident: Incident) -> TriageResult:
        raise TimeoutError("triager unavailable")
