"""In-memory адаптер репозитория инцидентов: данные живут до рестарта процесса."""

from triage.domain.models import Incident


class InMemoryIncidentRepository:
    """Словарь инцидентов по id; БД подключим позже по программе курса."""

    def __init__(self) -> None:
        self._items: dict[str, Incident] = {}

    def get(self, incident_id: str) -> Incident | None:
        return self._items.get(incident_id)

    def list(self) -> list[Incident]:
        return list(self._items.values())

    def save(self, incident: Incident) -> None:
        self._items[incident.id] = incident
