"""Похожие инциденты: запрос и правило совпадения слов."""

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from triage.domain.knowledge import Question
from triage.domain.models import Incident

# Частые слова, которые ничего не говорят о сбое; список намеренно неполный. `not`, `no`, `after`, `before`, `down`, `up` —
# говорят, поэтому их здесь нет. `s` и `t` — хвосты `what's` и `can't`: `\w+` делит слово по апострофу.
_COMMON = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from", "has", "have", "in",
    "is", "it", "of", "on", "or", "that", "the", "this", "to", "was", "were", "with", "s", "t",
})  # fmt: skip


class IncidentQuery(BaseModel):
    text: Question
    limit: int = Field(default=5, ge=1, le=10)


def similar(incidents: Sequence[Incident], query: IncidentQuery) -> list[Incident]:
    """До `limit` инцидентов, в заголовке или описании которых есть слова запроса; служебные (`_COMMON`) не считаются.

    Больше разных слов — выше, при равенстве новые — выше. `incidents` — в порядке первого сохранения.
    """
    asked = _words(query.text) - _COMMON
    counted = [(len(asked & _words(f"{incident.title}\n{incident.description}")), incident) for incident in reversed(incidents)]
    # Сортировка устойчива и при `reverse`: равные остаются новыми вперёд.
    ranked = sorted(counted, key=lambda pair: pair[0], reverse=True)
    return [incident for common, incident in ranked if common][: query.limit]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))
