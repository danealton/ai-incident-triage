"""Запрос к базе знаний: пределы, умолчания, область сервисов и её сужение до сервиса из запроса. Правило цитат ответа."""

from typing import Any

import pytest
from fakes import ACME, GLOBEX
from pydantic import ValidationError

from triage.domain.errors import ServiceNotAllowedError
from triage.domain.knowledge import (
    ALL_SERVICES,
    ChunkMetadata,
    Citation,
    DocType,
    GroundedAnswer,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    citation_errors,
    search_scope,
)

VALID: dict[str, Any] = {"tenant": ACME, "services": frozenset({"db"}), "text": "pool exhausted"}


def query(**fields: Any) -> SearchQuery:
    """`VALID` с заменой полей."""
    return SearchQuery(**{**VALID, **fields})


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
    assert getattr(query(**{field: value}), field) == value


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
    assert query(services=services).services == services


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
        query(services=frozenset({"Db"}))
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
    assert (found, query(services=found).services) == (scope, scope)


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


def chunk(chunk_id: str, content: str) -> RetrievedChunk:
    metadata = ChunkMetadata(title="Pool", section="Recovery", service="db", doc_type=DocType.RUNBOOK)
    return RetrievedChunk(chunk_id=chunk_id, doc_id="pg-pool", content=content, score=0.5, metadata=metadata)


RECOVERY, LIMITS = "pg-pool#recovery", "pg-pool#limits.2"
CHUNKS = [
    chunk(RECOVERY, "Restart the pool. Wait 10 s.\n\nThen run `psql -c \"SELECT 1\"`  twice."),
    chunk(LIMITS, "Do not raise the limit above 200."),
]
FOREIGN_CHUNK = "chunk_id is not one of the retrieved chunks"
EMPTY = "quote is empty"
NOT_A_FRAGMENT = "quote is not a continuous fragment of the chunk"
CITED_WITHOUT_EVIDENCE = "insufficient_evidence is true: citations must be empty"
NOT_CITED = "insufficient_evidence is false: at least one citation is required"


def errors_of(*citations: tuple[str, str], insufficient_evidence: bool = False, chunks: list[RetrievedChunk] = CHUNKS) -> list[str]:
    cited = [Citation(chunk_id=chunk_id, quote=quote) for chunk_id, quote in citations]
    answer = GroundedAnswer(answer="Restart it.", citations=cited, insufficient_evidence=insufficient_evidence)
    return citation_errors(answer, chunks)


@pytest.mark.parametrize(
    "citation",
    [
        pytest.param((RECOVERY, "Wait 10 s."), id="middle"),
        pytest.param((RECOVERY, "Restart the pool."), id="beginning"),
        pytest.param((RECOVERY, "`  twice."), id="end"),
        pytest.param((LIMITS, "Do not raise the limit above 200."), id="whole-chunk"),
        pytest.param((RECOVERY, CHUNKS[0].content), id="whole-chunk-as-is"),
        pytest.param((RECOVERY, "pool. Wait 10 s. Then"), id="paragraphs-in-one-line"),
        pytest.param((RECOVERY, "Restart\n the\tpool.\xa0Wait"), id="other-whitespace"),
        pytest.param((RECOVERY, " \nWait 10 s.\t"), id="whitespace-around"),
        pytest.param((RECOVERY, "pool.\r\nWait\u202f10 s."), id="carriage-return-and-narrow-space"),
        pytest.param((RECOVERY, "start the poo"), id="part-of-a-word"),
        pytest.param((RECOVERY, "."), id="one-character"),
    ],
)
def test_quote_from_its_chunk_is_accepted(citation: tuple[str, str]) -> None:
    assert errors_of(citation) == []


@pytest.mark.parametrize(
    ("citation", "error"),
    [
        pytest.param(("pg-pool#restart", "Wait 10 s."), FOREIGN_CHUNK, id="unknown-chunk"),
        pytest.param(("pg-pool", "Wait 10 s."), FOREIGN_CHUNK, id="document-instead-of-chunk"),
        pytest.param(("PG-pool#recovery", "Wait 10 s."), FOREIGN_CHUNK, id="chunk-in-another-case"),
        pytest.param((f"{RECOVERY} ", "Wait 10 s."), FOREIGN_CHUNK, id="space-after-chunk"),
        pytest.param(("", "Wait 10 s."), FOREIGN_CHUNK, id="no-chunk"),
        pytest.param(("pg-pool#restart", ""), FOREIGN_CHUNK, id="unknown-chunk-and-empty-quote"),
        pytest.param((LIMITS, "Wait 10 s."), NOT_A_FRAGMENT, id="quote-of-another-chunk"),
        pytest.param((RECOVERY, "Do not raise the limit"), NOT_A_FRAGMENT, id="quote-of-the-next-chunk"),
        pytest.param((RECOVERY, "Restart the service."), NOT_A_FRAGMENT, id="another-word"),
        pytest.param((RECOVERY, "Wait 20 s."), NOT_A_FRAGMENT, id="another-number"),
        pytest.param((RECOVERY, "wait 10 s."), NOT_A_FRAGMENT, id="another-case"),
        pytest.param((RECOVERY, "Wait 10 s. Restart the pool."), NOT_A_FRAGMENT, id="another-order"),
        pytest.param((RECOVERY, "Restart the pool. Then run"), NOT_A_FRAGMENT, id="skipped-sentence"),
        pytest.param((RECOVERY, "Restart the pool ... Then run"), NOT_A_FRAGMENT, id="ellipsis"),
        pytest.param((RECOVERY, "psql -c 'SELECT 1'"), NOT_A_FRAGMENT, id="other-quotation-marks"),
        pytest.param((RECOVERY, "Restart thepool."), NOT_A_FRAGMENT, id="joined-words"),
        pytest.param((RECOVERY, "Re start the pool."), NOT_A_FRAGMENT, id="split-word"),
        pytest.param((RECOVERY, "Wait 10 s!"), NOT_A_FRAGMENT, id="another-punctuation"),
        pytest.param(("pg-pool#limits", "Do not raise"), FOREIGN_CHUNK, id="chunk-without-part-number"),
        pytest.param((RECOVERY, "Wait .. s."), NOT_A_FRAGMENT, id="pattern"),
        pytest.param((RECOVERY, "X"), NOT_A_FRAGMENT, id="absent-letter"),
        pytest.param((RECOVERY, "Pool"), NOT_A_FRAGMENT, id="title"),
        pytest.param((RECOVERY, "Recovery"), NOT_A_FRAGMENT, id="section"),
        pytest.param((RECOVERY, '"Wait 10 s."'), NOT_A_FRAGMENT, id="in-quotation-marks"),
        pytest.param((RECOVERY, "Wait 10 s. ..."), NOT_A_FRAGMENT, id="ellipsis-at-the-end"),
        pytest.param((RECOVERY, "psql -c &quot;SELECT 1&quot;"), NOT_A_FRAGMENT, id="entities"),
        pytest.param((RECOVERY, "Wait \uff11\uff10 s."), NOT_A_FRAGMENT, id="fullwidth-digits"),
        pytest.param((RECOVERY, ""), EMPTY, id="empty"),
        pytest.param((RECOVERY, " \n\t\xa0"), EMPTY, id="only-whitespace"),
    ],
)
def test_other_citation_is_an_error(citation: tuple[str, str], error: str) -> None:
    valid = (LIMITS, "Do not raise")

    # Номер — место цитаты в ответе; верные соседние цитаты негодную не покрывают.
    assert errors_of(citation) == [f"citations[0]: {error}"]
    assert errors_of(valid, citation, valid) == [f"citations[1]: {error}"]


def test_quote_is_checked_against_the_chunks_of_this_call() -> None:
    quote = (RECOVERY, "Wait 10 s.")

    assert errors_of(quote) == []
    assert errors_of(quote, chunks=[chunk(RECOVERY, "Another tenant.")]) == [f"citations[0]: {NOT_A_FRAGMENT}"]
    assert errors_of(quote, chunks=[]) == [f"citations[0]: {FOREIGN_CHUNK}"]
    assert errors_of(("pg-pool#x", "a b c"), chunks=[*CHUNKS, chunk("pg-pool#x", "a\tb\xa0c")]) == []


def test_long_quote_is_compared_to_the_end() -> None:
    text = "Wait 10 s. " * 27

    assert errors_of((RECOVERY, text), chunks=[chunk(RECOVERY, text)]) == []
    assert errors_of((RECOVERY, f"{text}No."), chunks=[chunk(RECOVERY, text)]) == [f"citations[0]: {NOT_A_FRAGMENT}"]


@pytest.mark.parametrize(
    ("citations", "insufficient_evidence", "errors"),
    [
        pytest.param([], False, [NOT_CITED], id="answer-without-citations"),
        pytest.param([], True, [], id="no-answer-without-citations"),
        pytest.param([(RECOVERY, "Wait 10 s.")], True, [CITED_WITHOUT_EVIDENCE], id="no-answer-with-citation"),
    ],
)
def test_answer_needs_a_citation_and_its_absence_forbids_them(
    citations: list[tuple[str, str]], insufficient_evidence: bool, errors: list[str]
) -> None:
    assert errors_of(*citations, insufficient_evidence=insufficient_evidence) == errors


def test_answer_without_chunks_needs_a_citation_too() -> None:
    assert errors_of(chunks=[]) == [NOT_CITED]


def test_every_error_is_listed_in_the_order_of_citations() -> None:
    broken = [(RECOVERY, "Wait 20 s."), (LIMITS, "Do not raise"), (LIMITS, ""), ("pg-pool#restart", "Wait 10 s.")]
    listed = [f"citations[0]: {NOT_A_FRAGMENT}", f"citations[2]: {EMPTY}", f"citations[3]: {FOREIGN_CHUNK}"]

    assert errors_of(*broken) == listed
    assert errors_of(*broken, insufficient_evidence=True) == [*listed, CITED_WITHOUT_EVIDENCE]


def test_equal_citations_have_their_own_numbers() -> None:
    # Одиннадцать: порядок по тексту поставил бы `citations[10]` раньше `citations[2]`.
    assert errors_of(*[(RECOVERY, "Wait 20 s.")] * 11) == [f"citations[{number}]: {NOT_A_FRAGMENT}" for number in range(11)]


def test_check_changes_and_logs_nothing(caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(0)
    cited = [Citation(chunk_id=RECOVERY, quote=" Wait  20 s.")]
    answer = GroundedAnswer(answer="", citations=cited, insufficient_evidence=False)
    before = answer.model_copy(deep=True)

    assert citation_errors(answer, CHUNKS) == [f"citations[0]: {NOT_A_FRAGMENT}"]
    assert answer == before
    assert (caplog.records, *capfd.readouterr()) == ([], "", "")
