"""Похожие инциденты: какие находятся по словам запроса и в каком порядке."""

from itertools import permutations

import pytest

from triage.domain.models import Incident, Tenant
from triage.domain.similarity import IncidentQuery, similar


def incident(id: str, title: str, description: str = "nothing else", **fields: object) -> Incident:
    return Incident.model_validate({"id": id, "tenant": Tenant("acme"), "title": title, "description": description} | fields)


def found(incidents: list[Incident], text: str) -> list[str]:
    return [each.id for each in similar(incidents, IncidentQuery(text=text))]


# Слова


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("handbook", id="title"),
        pytest.param("connections", id="description"),
        pytest.param("HANDBOOK Connections", id="case-of-the-query"),
        pytest.param("err_pool_429", id="case-of-the-incident"),
        pytest.param("ERR_POOL_429", id="error-code"),
        pytest.param("503", id="number"),
        pytest.param("ОПЛАТА", id="cyrillic"),
        pytest.param("zebra, (handbook)?", id="punctuation"),
    ],
)
def test_incident_with_a_word_of_the_query_is_found(text: str) -> None:
    incidents = [
        incident("other", "Printer jam", "Paper is stuck"),
        incident("ours", "Handbook: Оплата", "too many connections, ERR_POOL_429 (503)"),
        incident("another", "Mail delay", "Letters arrive late"),
    ]
    assert similar(incidents, IncidentQuery(text=text)) == [incidents[1]]


# Порядок


@pytest.mark.parametrize("order", list(permutations(["one", "two", "three"])), ids="-".join)
def test_more_common_words_are_first(order: tuple[str, ...]) -> None:
    """У `three` слова запроса — в обоих полях, ни в одном их не больше, чем у `two`."""
    incidents = {
        "one": incident("one", "Mail delay", "gateway letters"),
        "two": incident("two", "Pool timeout"),
        "three": incident("three", "Pool exhausted", "timeout of checkout"),
    }
    assert found([incidents[id] for id in order], "pool timeout checkout gateway") == ["three", "two", "one"]


def test_equal_incidents_are_ordered_from_the_last_saved() -> None:
    """Ни время создания, ни `id`, ни заголовок этого порядка не задают."""
    incidents = [
        incident("m", "Pool b", created_at="2020-01-02T00:00:00Z"),
        incident("z", "Pool c", created_at="2020-01-03T00:00:00Z"),
        incident("a", "Pool a", created_at="2020-01-01T00:00:00Z"),
    ]
    assert found(incidents, "pool") == ["a", "z", "m"]
