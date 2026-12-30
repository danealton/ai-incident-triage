"""Похожие инциденты: какие находятся по словам запроса и в каком порядке."""

from itertools import permutations
from typing import Any

import pytest
from fakes import FakeTriager, result_of
from pydantic import ValidationError

from triage.domain.models import Incident, Tenant
from triage.domain.similarity import IncidentQuery, similar


def incident(id: str, title: str, description: str = "nothing else", **fields: Any) -> Incident:
    return Incident.model_validate({"id": id, "tenant": Tenant("acme"), "title": title, "description": description} | fields)


def found(incidents: list[Incident], text: str) -> list[str]:
    return [each.id for each in similar(incidents, IncidentQuery(text=text))]


TRIAGE = result_of(FakeTriager(), incident("any", "Any"))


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


@pytest.mark.parametrize(
    ("text", "old"),
    [
        pytest.param("pool POOL pool timeout", incident("old", "Pool"), id="query"),
        pytest.param("pool timeout", incident("old", "Pool pool", "nothing"), id="title"),
        pytest.param("pool timeout", incident("old", "Slow", "pool, Pool and POOL"), id="description"),
        pytest.param("pool timeout", incident("old", "Pool", "pool"), id="both"),
    ],
)
def test_repeated_word_counts_once(text: str, old: Incident) -> None:
    """Слово, посчитанное дважды, подняло бы старый инцидент над новым."""
    assert found([old, incident("new", "Timeout")], text) == ["new", "old"]


@pytest.mark.parametrize("text", ["checkout", "api", "db", "pool", "orders", "status", "504", "5", "user", "timeout", "gateway"])
def test_punctuation_divides_words(text: str) -> None:
    ours = incident("ours", "checkout-api: db.pool", "GET /orders/5?status=504 from the user's phone, error:timeout in 'gateway'")
    assert found([ours], text) == ["ours"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param({"title": "Pool"}, {"title": "Mail", "description": "slow pool"}, id="field"),
        pytest.param({"title": "Pool", "severity": "critical"}, {"title": "Pool", "severity": "low"}, id="severity"),
        pytest.param({"title": "Pool", "severity": "low"}, {"title": "Pool", "severity": "critical"}, id="low-severity"),
        pytest.param({"title": "Pool", "triage": TRIAGE, "status": "triaged"}, {"title": "Pool"}, id="triage"),
        pytest.param({"title": "Pool"}, {"title": "Pool", "status": "resolved"}, id="open"),
    ],
)
def test_only_common_words_and_time_set_the_place(old: dict[str, Any], new: dict[str, Any]) -> None:
    assert found([incident("old", **old), incident("new", **new)], "pool") == ["new", "old"]


def test_every_common_word_counts() -> None:
    """Общих слов пять и четыре: места не сравниваются по первым трём."""
    incidents = [incident("five", "alpha beta gamma delta zeta"), incident("four", "alpha beta gamma delta")]
    assert found(incidents, "alpha beta gamma delta zeta") == ["five", "four"]


def test_long_text_and_long_list_are_searched_whole() -> None:
    ours = incident("ours", "Mail", "filler " * 1400 + "pool")
    others = [incident(str(number), "Printer") for number in range(150)]
    assert found([ours, *others], "zebra " * 160 + "pool") == ["ours"]


@pytest.mark.parametrize(
    ("text", "ids"), [("pool", ["ours"]), ("timeout", ["ours"]), ("pooltimeout", [])], ids=["last", "first", "joined"]
)
def test_title_and_description_are_not_joined(text: str, ids: list[str]) -> None:
    assert found([incident("ours", "Slow pool", "timeout again")], text) == ids


@pytest.mark.parametrize("text", ["poo", "ool", "pools", "ERR_POOL_42", "429", "zebra", "???", " ", "Manual", "acme", "secret", "note"])
def test_nothing_in_common_gives_nothing(text: str) -> None:
    """Ни часть слова, ни слово из других полей — `source`, тенанта, `id`, заметки — не совпадение."""
    ours = incident("secret", "Pool", "ERR_POOL_429", source="manual", notes=[{"text": "note"}])
    assert found([ours], text) == []


@pytest.mark.parametrize(
    "text", ["fake", "summary", "action", "oncall", "api", "critical", "triaged", "llm"]
)  # fmt: skip
def test_result_of_the_triage_is_not_searched(text: str) -> None:
    """Сводку и действия писала модель: по спеке им не верят."""
    ours = incident("ours", "Pool", severity="critical", status="triaged", triage=TRIAGE)
    assert found([ours], text) == []


def test_no_incidents_give_nothing() -> None:
    assert found([], "pool") == []


def test_incidents_are_not_changed() -> None:
    incidents = [incident("one", "Pool"), incident("two", "Mail"), incident("three", "Pool timeout")]
    before = [each.model_copy(deep=True) for each in incidents]
    assert similar(incidents, IncidentQuery(text="pool timeout")) == [before[2], before[0]]
    assert incidents == before


# Запрос


@pytest.mark.parametrize("text", ["z", "z" * 1000], ids=["shortest", "longest"])
def test_text_within_the_bounds_is_accepted(text: str) -> None:
    assert IncidentQuery(text=text).text == text


@pytest.mark.parametrize("text", ["", "z" * 1001], ids=["empty", "too-long"])
def test_text_out_of_the_bounds_is_rejected(text: str) -> None:
    with pytest.raises(ValidationError) as caught:
        IncidentQuery(text=text)
    assert [error["loc"] for error in caught.value.errors()] == [("text",)]


# Предел

# По одному слову запроса у `one…`, оба — у `both`: он не последний и не первый по времени.
SIX = [
    incident("one", "Pool"),
    incident("two", "Pool"),
    incident("both", "Pool timeout"),
    incident("four", "Pool"),
    incident("five", "Timeout"),
    incident("six", "Pool"),
]
RANKED = ["both", "six", "five", "four", "two", "one"]


@pytest.mark.parametrize(
    ("fields", "count"), [({"limit": 1}, 1), ({"limit": 2}, 2), ({}, 5)], ids=["one", "two", "default"]
)
def test_no_more_than_limit_and_the_best_are_kept(fields: dict[str, int], count: int) -> None:
    query = IncidentQuery(text="pool timeout", **fields)
    assert [each.id for each in similar(SIX, query)] == RANKED[:count]


@pytest.mark.parametrize("limit", [0, 11, -1])
def test_limit_out_of_the_bounds_is_rejected(limit: int) -> None:
    with pytest.raises(ValidationError) as caught:
        IncidentQuery(text="pool", limit=limit)
    assert [error["loc"] for error in caught.value.errors()] == [("limit",)]


@pytest.mark.parametrize(("limit", "count"), [(1, 1), (10, 10)])
def test_limit_on_the_bounds_is_accepted(limit: int, count: int) -> None:
    incidents = [incident(str(number), "Pool") for number in range(11)]
    query = IncidentQuery(text="pool", limit=limit)
    assert [each.id for each in similar(incidents, query)] == [str(10 - number) for number in range(count)]


def test_all_are_returned_when_limit_is_larger() -> None:
    assert [each.id for each in similar(SIX, IncidentQuery(text="pool timeout", limit=10))] == RANKED


# Служебные слова

# Из плана, а не из кода.
COMMON = [
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from", "has", "have", "in",
    "is", "it", "of", "on", "or", "that", "the", "this", "to", "was", "were", "with", "s", "t",
]  # fmt: skip


@pytest.mark.parametrize("word", COMMON)
def test_common_word_is_not_a_match(word: str) -> None:
    ours = incident("ours", f"{word.capitalize()} printer {word} jam", f"Paper {word.upper()} stuck")
    assert [found([ours], text) for text in (word, word.upper(), word.capitalize())] == [[], [], []]


def test_incident_with_only_common_words_is_not_found() -> None:
    incidents = [incident("ours", "Checkout errors"), incident("other", "The printer is jammed", "This is the third time")]
    assert found(incidents, "the checkout is failing") == ["ours"]


@pytest.mark.parametrize(
    ("text", "title"),
    [("what's wrong", "The user's phone"), ("can't login", "Printer isn't here"), ("What’s wrong", "The user’s phone")],
    ids=["s", "t", "typographic"],
)
def test_ending_after_an_apostrophe_is_not_a_match(text: str, title: str) -> None:
    assert found([incident("ours", title)], text) == []


def test_common_words_do_not_change_the_place() -> None:
    """У нового общих слов пять, из них обычное — одно; у старого обычных два."""
    incidents = [incident("old", "Pool limit"), incident("new", "The pool is at an end", "It was on")]
    assert found(incidents, "is the pool at an limit") == ["old", "new"]


def test_endings_after_an_apostrophe_do_not_change_the_place() -> None:
    incidents = [incident("old", "Pool limit"), incident("new", "The pool's down, it isn't up")]
    assert found(incidents, "what's the pool limit, can't see") == ["old", "new"]


@pytest.mark.parametrize(
    "word",
    ["not", "no", "never", "without", "after", "before", "down", "up", "out", "off", "over", "under", "when", "while", "all"]
    + ["failing", "error", "issue", "service", "db", "s3", "t3", "ci", "x", "ist", "their", "i", "if", "but", "incident"],
)
def test_other_words_are_matches(word: str) -> None:
    """Отбор — по списку, а не по длине и не по началу слова."""
    assert found([incident("ours", f"Printer {word} jam")], word) == ["ours"]


@pytest.mark.parametrize("text", ["what's the user's problem", "user’s"])
@pytest.mark.parametrize("title", ["The user's phone", "The user’s phone"])
def test_word_before_an_apostrophe_is_a_match(text: str, title: str) -> None:
    assert found([incident("ours", title)], text) == ["ours"]


@pytest.mark.parametrize(
    ("text", "title"), [("error in 'gateway'", "Gateway"), ("reilly", "O'Reilly mail")], ids=["quotes", "name"]
)
def test_word_after_an_apostrophe_is_a_match(text: str, title: str) -> None:
    assert found([incident("ours", title)], text) == ["ours"]
