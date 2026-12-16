"""Wire-DTO ответа модели: `LLMTriage` — то, что модель обязана вернуть."""

from pydantic import BaseModel

from triage.domain.models import Category, Severity


class LLMTriage(BaseModel):
    """Поля, которые выбирает модель; `incident_id`, `assignee` и `triager` ставит адаптер (LLM05)."""

    severity: Severity
    category: Category
    summary: str
    suggested_actions: list[str]
    confidence: float
