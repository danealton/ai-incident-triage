"""Похожие инциденты: запрос и правило совпадения слов."""

from collections.abc import Sequence

from pydantic import BaseModel

from triage.domain.knowledge import Question
from triage.domain.models import Incident


class IncidentQuery(BaseModel):
    text: Question


def similar(incidents: Sequence[Incident], query: IncidentQuery) -> list[Incident]:
    """Инциденты, в заголовке или описании которых есть слова запроса: больше разных слов — выше, при равенстве новые — выше.

    `incidents` — в порядке первого сохранения.
    """
    return []
