"""Запрос к базе знаний: пределы, умолчания, область сервисов и её сужение до сервиса из запроса."""

from typing import Any

import pytest
from fakes import ACME, GLOBEX
from pydantic import ValidationError

from triage.domain.errors import ServiceNotAllowedError
from triage.domain.knowledge import (
    ALL_SERVICES,
    DocType,
    SearchQuery,
    ServiceScope,
    search_scope,
)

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


DB_AND_API = frozenset({"db", "api-2"})


@pytest.mark.parametrize(
    ("allowed", "requested", "scope"),
    [
        pytest.param(DB_AND_API, None, DB_AND_API, id="nothing-requested"),
        pytest.param(ALL_SERVICES, None, ALL_SERVICES, id="nothing-requested-of-all"),
        pytest.param(DB_AND_API, "db", frozenset({"db"}), id="allowed"),
        pytest.param(DB_AND_API, b"api-2".decode(), frozenset({"api-2"}), id="allowed-another-object"),
        pytest.param(frozenset({"db"}), "db", frozenset({"db"}), id="the-only-one"),
        pytest.param(ALL_SERVICES, "db", frozenset({"db"}), id="one-of-all"),
        pytest.param(ALL_SERVICES, "shared-2", frozenset({"shared-2"}), id="one-of-all-shared-prefix"),
        pytest.param(ALL_SERVICES, "-api-2", frozenset({"-api-2"}), id="one-of-all-hyphen-first"),
        pytest.param(ALL_SERVICES, "x" * 50, frozenset({"x" * 50}), id="one-of-all-50-characters"),
    ],
)
def test_requested_service_only_narrows_the_scope(allowed: ServiceScope, requested: str | None, scope: ServiceScope) -> None:
    found = search_scope(allowed, requested)

    # Область — для запроса поиска: он принимает её как есть.
    assert (found, SearchQuery(**VALID | {"services": found}).services) == (scope, scope)


@pytest.mark.parametrize(
    ("allowed", "requested"),
    [
        pytest.param(None, None, id="no-knowledge-base"),
        pytest.param(None, "db", id="no-knowledge-base-and-service"),
        pytest.param(None, "Db", id="no-knowledge-base-and-bad-name"),
        pytest.param(DB_AND_API, "billing", id="another-service"),
        pytest.param(frozenset({"db"}), "billing", id="not-the-only-one"),
        pytest.param(DB_AND_API, "d", id="part-of-a-name"),
        pytest.param(DB_AND_API, "db-2", id="longer-name"),
        *(
            pytest.param(allowed, name, id=f"{kind}-{case}")
            for kind, allowed in (("list", DB_AND_API), ("all", ALL_SERVICES))
            for case, name in {
                "shared": "shared",
                "shared-another-object": b"shared".decode(),
                "star": "*",
                "empty": "",
                "capital": "Db",
                "space": " db",
                "newline": "db\n",
                "underscore": "d_b",
                "not-ascii": "бд",
                "51-characters": "x" * 51,
            }.items()
        ),
    ],
)
def test_service_outside_the_scope_is_refused_the_same_way(
    allowed: ServiceScope | None,
    requested: str | None,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(0)

    with pytest.raises(ServiceNotAllowedError) as caught:
        search_scope(allowed, requested)

    # Ни имени, ни причины: ответ одинаков для любого имени и для ключа без базы знаний.
    error = caught.value
    assert (type(error), error.args, vars(error)) == (ServiceNotAllowedError, ("service is not allowed",), {})
    assert (error.__context__, error.__cause__) == (None, None)
    assert (caplog.records, *capfd.readouterr()) == ([], "", "")
