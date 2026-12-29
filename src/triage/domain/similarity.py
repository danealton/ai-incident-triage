"""Похожие инциденты: запрос и правило совпадения слов."""

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from triage.domain.knowledge import Question
from triage.domain.models import Incident


class IncidentQuery(BaseModel):
    text: Question
    limit: int = Field(default=5, ge=1, le=10)


def similar(incidents: Sequence[Incident], query: IncidentQuery) -> list[Incident]:
    """До `limit` инцидентов, в заголовке или описании которых есть слова запроса: больше разных слов — выше, при равенстве новые — выше.

    `incidents` — в порядке первого сохранения.
    """
    asked = _words(query.text)
    counted = [(len(asked & _words(f"{incident.title}\n{incident.description}")), incident) for incident in reversed(incidents)]
    # Сортировка устойчива и при `reverse`: равные остаются новыми вперёд.
    ranked = sorted(counted, key=lambda pair: pair[0], reverse=True)
    return [incident for common, incident in ranked if common][: query.limit]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))
