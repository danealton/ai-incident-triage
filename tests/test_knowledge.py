"""Запрос к базе знаний: пределы, умолчания и область сервисов."""

from typing import Any

import pytest
from fakes import ACME, GLOBEX
from pydantic import ValidationError

from triage.domain.knowledge import ALL_SERVICES, DocType, SearchQuery

VALID: dict[str, Any] = {"tenant": ACME, "services": frozenset({"db"}), "text": "pool exhausted"}


def rejected(**fields: Any) -> set[Any]:
    """Поля, на которые указала проверка: первая часть `loc` каждой ошибки."""
    with pytest.raises(ValidationError) as caught:
        SearchQuery(**fields)
    return {error["loc"][0] for error in caught.value.errors()}


@pytest.mark.parametrize(
    "fields",
    [
        {"tenant": ACME, "services": frozenset({"db"}), "text": " Pool  x\n", "doc_type": DocType.INCIDENT, "top_k": 3},
        {"tenant": GLOBEX, "services": ALL_SERVICES, "text": "pool", "doc_type": DocType.RUNBOOK, "top_k": 7},
    ],
    ids=["acme", "globex"],
)
def test_query_keeps_every_field(fields: dict[str, Any]) -> None:
    assert SearchQuery(**fields).model_dump() == fields


def test_optional_fields_have_defaults() -> None:
    query = SearchQuery(**VALID)
    assert (query.doc_type, query.top_k) == (None, 5)


@pytest.mark.parametrize("field", ["tenant", "services", "text"])
def test_required_field_has_no_default(field: str) -> None:
    assert rejected(**{name: value for name, value in VALID.items() if name != field}) == {field}


@pytest.mark.parametrize(("field", "value"), [("text", "x"), ("text", "я" * 1000), ("top_k", 1), ("top_k", 10)])
def test_value_at_the_limit_is_accepted(field: str, value: object) -> None:
    assert getattr(SearchQuery(**VALID | {field: value}), field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [("text", ""), ("text", "я" * 1001), ("top_k", 0), ("top_k", 11), ("doc_type", "postmortem"), ("tenant", None)],
)
def test_value_outside_the_limit_is_rejected(field: str, value: object) -> None:
    assert rejected(**VALID | {field: value}) == {field}


@pytest.mark.parametrize(
    "services",
    [frozenset({"db"}), frozenset({"db", "api-2", "shared-db", "shared2", "share"}), frozenset({"x" * 50}), ALL_SERVICES],
    ids=["one", "several", "50-characters", "all"],
)
def test_scope_is_a_set_of_names_or_all_services(services: object) -> None:
    assert SearchQuery(**VALID | {"services": services}).services == services


@pytest.mark.parametrize(
    "services",
    [
        pytest.param(frozenset(), id="empty"),
        pytest.param(frozenset({"shared"}), id="shared"),
        pytest.param(frozenset({"db", "shared"}), id="db-and-shared"),
        pytest.param(frozenset({b"shared".decode()}), id="shared-another-object"),  # `is` вместо `==` её пропустит
        pytest.param(frozenset({"*"}), id="star-in-set"),
        pytest.param(frozenset({"db", "*"}), id="db-and-star"),
        pytest.param(frozenset({"Db"}), id="capital"),
        pytest.param(frozenset({"api_2"}), id="underscore"),
        pytest.param(frozenset({"бд"}), id="not-ascii"),
        pytest.param(frozenset({"db\n"}), id="newline"),
        pytest.param(frozenset({""}), id="empty-name"),
        pytest.param(frozenset({"x" * 51}), id="51-characters"),
        pytest.param("db", id="string"),
        pytest.param("*", id="star-string"),
        pytest.param(None, id="none"),
    ],
)
def test_scope_with_another_value_is_rejected(services: object) -> None:
    assert rejected(**VALID | {"services": services}) == {"services"}


def test_scope_error_gives_the_reason() -> None:
    with pytest.raises(ValidationError) as caught:
        SearchQuery(**VALID | {"services": frozenset({"Db"})})
    assert "Value error, invalid service" in [error["msg"] for error in caught.value.errors()]
