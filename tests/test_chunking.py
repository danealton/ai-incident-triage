import traceback

import pytest

from triage.domain.knowledge import DocType
from triage.infrastructure.retrieval.chunking import Chunk, CorpusError, chunk_document

BODY = "# Overview\nPool exhausted on peak load."
HEADER = ["title: Postgres pool exhaustion", "service: pg-pool", "type: runbook"]


def document(header: list[str], body: str = BODY, opening: str = "---", closing: str = "---") -> str:
    return "\n".join([opening, *header, closing, body])


DOC_ID = "pool-runbook"  # не совпадает с `service` фикстур


def only_chunk(text: str) -> Chunk:
    [chunk] = chunk_document(DOC_ID, text)
    return chunk


def corpus_error(text: str) -> CorpusError:
    with pytest.raises(CorpusError) as info:
        chunk_document(DOC_ID, text)
    return info.value


# Шапка: поля


@pytest.mark.parametrize("doc_id", [DOC_ID, "gw-incident"])
def test_header_fields_reach_chunk_with_spaces_trimmed_in_any_key_order(doc_id: str) -> None:
    header = ["  type :  incident ", "\tservice:\tapi-gateway\t", " title\xa0:\xa0 Gateway 502 storm  "]

    [chunk] = chunk_document(doc_id, document(header))

    assert (chunk.doc_id, chunk.title, chunk.service) == (doc_id, "Gateway 502 storm", "api-gateway")
    assert chunk.doc_type is DocType.INCIDENT


@pytest.mark.parametrize("dash", ["--- ", "---\t", "---  \t"])
@pytest.mark.parametrize("place", ["opening", "closing"])
def test_dash_line_with_trailing_spaces_and_tabs_is_a_dash(place: str, dash: str) -> None:
    text = document(HEADER, opening=dash) if place == "opening" else document(HEADER, closing=dash)

    assert only_chunk(text).title == "Postgres pool exhaustion"


def test_value_is_split_at_first_colon_only() -> None:
    header = ["title: Postgres: pool exhaustion: 429", "service: pg-pool", "type: runbook"]

    assert only_chunk(document(header)).title == "Postgres: pool exhaustion: 429"


@pytest.mark.parametrize(("value", "expected"), [("runbook", DocType.RUNBOOK), ("incident", DocType.INCIDENT)])
def test_both_doc_types_are_accepted(value: str, expected: DocType) -> None:
    header = ["title: T", "service: pg-pool", f"type: {value}"]

    assert only_chunk(document(header)).doc_type is expected


FIFTY_CHARS = "a-9" + "z" * 47  # длиннее — ошибка, см. ERRORS


@pytest.mark.parametrize("service", ["shared", "pg-pool2", FIFTY_CHARS])
def test_service_names_by_pattern_are_accepted(service: str) -> None:
    header = ["title: T", f"service: {service}", "type: runbook"]

    assert only_chunk(document(header)).service == service


# Шапка: ошибки. Текст ошибки — причина целиком: ни значений, ни имён ключей документа.

VALID = "---\ntitle: T\nservice: pg-pool\ntype: runbook\n---\n" + BODY
NO_COLON_BODY = "# Overview\nno colon here\nnor here"

ERRORS = [
    ("empty document", "", "missing header"),
    ("no opening dash", "title: T\nservice: pg-pool\ntype: runbook\n---\n" + BODY, "missing header"),
    ("BOM before dash", "\ufeff" + VALID, "missing header"),
    ("indented dash", " " + VALID, "missing header"),
    ("text after dash", "---X" + VALID.removeprefix("---"), "missing header"),
    ("blank line before dash", "\n" + VALID, "missing header"),
    ("no-break space after dash", "---\xa0" + VALID.removeprefix("---"), "missing header"),
    ("indented closing dash", document(HEADER, body=NO_COLON_BODY, closing=" ---"), "unclosed header"),
    ("no-break space after closing dash", document(HEADER, body=NO_COLON_BODY, closing="---\xa0"), "unclosed header"),
    ("no closing dash", "---\ntitle: T\nservice: pg-pool\ntype: runbook\n" + NO_COLON_BODY, "unclosed header"),
    ("four dashes do not close", "---\ntitle: T\nservice: pg-pool\ntype: runbook\n----\n" + NO_COLON_BODY,
     "unclosed header"),
    ("line without colon", document(["title: T", "service pg-pool", "type: runbook"]), "header line without ':'"),
    ("blank line in header", document(["title: T", "", "service: pg-pool", "type: runbook"]),
     "header line without ':'"),
    ("line separator in value", document(["title: Pool\u2028exhaustion", "service: pg-pool", "type: runbook"]),
     "header line without ':'"),
    ("unknown key", document([*HEADER, "tenant: acme"]), "unknown header key"),
    ("key case matters", document(["Title: T", "service: pg-pool", "type: runbook"]), "unknown header key"),
    ("duplicate key", document([*HEADER, "service: billing"]), "duplicate header key"),
    ("empty value", document(["title:", "service: pg-pool", "type: runbook"]), "empty header value"),
    ("blank value", document(["title:   ", "service: pg-pool", "type: runbook"]), "empty header value"),
    ("no-break space value", document(["title:\xa0", "service: pg-pool", "type: runbook"]), "empty header value"),
    ("ideographic space value", document(["title:\u3000", "service: pg-pool", "type: runbook"]), "empty header value"),
    ("no title", document(["service: pg-pool", "type: runbook"]), "missing title"),
    ("no service is not shared", document(["title: T", "type: runbook"]), "missing service"),
    ("no type", document(["title: T", "service: pg-pool"]), "missing type"),
    ("service star", document(["title: T", "service: *", "type: runbook"]), "invalid service"),
    ("service upper case", document(["title: T", "service: Core", "type: runbook"]), "invalid service"),
    ("service underscore", document(["title: T", "service: pg_pool", "type: runbook"]), "invalid service"),
    ("service with non-ASCII digit", document(["title: T", "service: pg-\u0663", "type: runbook"]), "invalid service"),
    ("service 51 chars", document(["title: T", "service: " + "a" * 51, "type: runbook"]), "invalid service"),
    ("unknown type", document(["title: T", "service: pg-pool", "type: guide"]), "invalid type"),
    ("type upper case", document(["title: T", "service: pg-pool", "type: Runbook"]), "invalid type"),
]


@pytest.mark.parametrize(("text", "reason"), [(text, reason) for _, text, reason in ERRORS],
                         ids=[name for name, _, _ in ERRORS])
def test_bad_header_is_rejected_with_exact_reason(text: str, reason: str) -> None:
    assert str(corpus_error(text)) == reason


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        pytest.param([*HEADER[:1], "tenant: acme", "type: runbook"], "unknown header key",
                     id="unknown key before missing service"),
        pytest.param(["title: T", "service pg-pool", "service: pg-pool", "service: x", "type: runbook"],
                     "header line without ':'", id="line without colon before duplicate"),
        pytest.param(["title: T", "service: *", "tenant: x", "type: runbook"], "unknown header key",
                     id="keys before service value"),
        pytest.param(["title: T", "service: *"], "missing type", id="missing key before service value"),
        pytest.param(["title: T", "tenant: x", "service pg-pool"], "unknown header key", id="lines checked one by one"),
        pytest.param(["tenant:", *HEADER], "unknown header key", id="unknown key before empty value"),
        pytest.param([*HEADER, "service:"], "duplicate header key", id="duplicate before empty value"),
        pytest.param(["title: T", "service: *", "type: guide"], "invalid service", id="service value before type value"),
        pytest.param(["type: runbook"], "missing title", id="title before service"),
        pytest.param(["title: T"], "missing service", id="service before type"),
    ],
)
def test_header_checks_go_in_fixed_order(header: list[str], reason: str) -> None:
    assert str(corpus_error(document(header))) == reason


MARK = "secretmarker"

LEAKS = [
    ("missing header", MARK + "\n" + VALID),
    ("unclosed header", f"---\ntitle: {MARK}\nservice: pg-pool\ntype: runbook\n" + NO_COLON_BODY),
    ("header line without ':'", document([*HEADER, f"{MARK} x"])),
    ("unknown header key", document([*HEADER, f"{MARK}: x"])),
    ("duplicate header key", document([*HEADER, f"service: {MARK}"])),
    ("empty header value", document([f"title: {MARK}", "service:", "type: runbook"])),
    ("missing title", document(["service: pg-pool", f"type: {MARK}"])),
    ("missing service", document([f"title: {MARK}", "type: runbook"])),
    ("missing type", document([f"title: {MARK}", "service: pg-pool"])),
    ("invalid service", document(["title: T", f"service: {MARK}!", "type: runbook"])),
    ("invalid type", document(["title: T", "service: pg-pool", f"type: {MARK}"])),
]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("reason", "text"), LEAKS, ids=[reason for reason, _ in LEAKS])
def test_error_carries_no_document_content(
    reason: str, text: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1)  # ниже DEBUG — тоже

    err = corpus_error(text)

    out, errout = capsys.readouterr()
    assert str(err) == reason
    assert MARK not in "".join(traceback.format_exception(err))
    assert MARK not in repr(vars(err))
    assert MARK not in caplog.text
    assert MARK not in out + errout


# Тело после шапки


def test_dash_line_in_body_is_text() -> None:
    chunk = only_chunk(document(HEADER, body="Before rule.\n---\nAfter rule."))

    assert "Before rule.\n---\nAfter rule." in chunk.content
    assert "service: pg-pool" not in chunk.content
    assert chunk.content.count("---") == 1


def test_header_without_body_gives_no_chunks() -> None:
    assert chunk_document(DOC_ID, "\n".join(["---", *HEADER, "---"])) == []
