"""Wire-DTO ответа модели: `LLMTriage` — то, что модель обязана вернуть."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from triage.domain.models import Category, Severity


class LLMTriage(BaseModel):
    """Поля, которые выбирает модель; `incident_id`, `assignee` и `triager` ставит адаптер (LLM05)."""

    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(min_length=1, max_length=600)
    severity: Severity
    category: Category
    summary: str = Field(min_length=1, max_length=200)
    suggested_actions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=5)
    confidence: float = Field(ge=0, le=1)
