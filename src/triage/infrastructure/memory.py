"""In-memory адаптер репозитория инцидентов: данные живут до рестарта процесса."""

from triage.domain.models import Incident, Tenant


class InMemoryIncidentRepository:
    """Словарь инцидентов по id у каждого тенанта; БД подключим позже по программе курса.

    Запросы идут в потоках. Обход общего словаря с отбором по тенанту падал бы при параллельной записи, а «проверить,
    затем создать» словарь тенанта теряло бы инцидент: поэтому снимок `list(...)` и `setdefault`. Тесты этого не ловят.
    """

    def __init__(self) -> None:
        self._items: dict[Tenant, dict[str, Incident]] = {}

    def get(self, tenant: Tenant, incident_id: str) -> Incident | None:
        return self._items.get(tenant, {}).get(incident_id)

    def list(self, tenant: Tenant) -> list[Incident]:
        return list(self._items.get(tenant, {}).values())

    def save(self, incident: Incident) -> None:
        self._items.setdefault(incident.tenant, {})[incident.id] = incident
