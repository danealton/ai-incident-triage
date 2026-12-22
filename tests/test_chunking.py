import itertools
import traceback

import pytest
from hypothesis import given
from hypothesis import strategies as st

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


# Разделы. Текст раздела — `content` без первой строки (contextual header).

TITLE = "Postgres pool exhaustion"


def sections(body: str) -> list[tuple[str, str]]:
    return [(chunk.section, chunk.content.partition("\n")[2]) for chunk in chunk_document(DOC_ID, document(HEADER, body))]


def test_heading_levels_build_section_path_and_reset_deeper_levels() -> None:
    lines = [
        "# A", "a1",
        "## B", "b1",
        "### C", "c1",
        "##  \tD", "d1",
        "#### deep", "#hashtag", "#!/bin/sh", "#", "  # indented", "## ", "##\t \t", "## X\xa0", "## Y\u3000",
        "##\xa0Z", "##\u3000W",
        "## E  \t##", "e1",
    ]

    assert sections("\n".join(lines)) == [
        ("A", "a1"),
        ("A > B", "b1"),
        ("A > B > C", "c1"),
        ("A > D", "d1\n#### deep\n#hashtag\n#!/bin/sh\n#\n  # indented\n## \n##\t \t\n## X\xa0\n## Y\u3000\n##\xa0Z\n##\u3000W"),
        ("A > E  \t##", "e1"),
    ]


@pytest.mark.parametrize("heading", ["## D ", "## D\t", "## D \t "])
def test_trailing_spaces_and_tabs_do_not_turn_heading_into_text(heading: str) -> None:
    chunks = chunk_document(DOC_ID, document(HEADER, f"# A\nx\n{heading}\ny"))

    assert [chunk.content for chunk in chunks] == [
        f"[Doc: {TITLE} | Section: A | Service: pg-pool]\nx",
        f"[Doc: {TITLE} | Section: A > D | Service: pg-pool]\ny",
    ]
    assert chunks[1].section == "A > D"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("# A\na\n### C\nc\n## B\nb", [("A", "a"), ("A > C", "c"), ("A > B", "b")], id="skipped level"),
        pytest.param("## B\nb", [("B", "b")], id="no top level"),
        pytest.param("## B\nb\n## C\nc", [("B", "b"), ("C", "c")], id="siblings without top level"),
        pytest.param("### C\nc\n# A\na", [("C", "c"), ("A", "a")], id="top level resets deeper"),
        pytest.param("# A\nfirst\n## B\nb\n# A\nsecond", [("A", "first"), ("A > B", "b"), ("A", "second")],
                     id="repeated path keeps both sections"),
        pytest.param("# A\nx\n# A\ny", [("A", "x"), ("A", "y")], id="adjacent repeated path keeps both sections"),
    ],
)
def test_skipped_heading_levels_leave_no_empty_path_elements(body: str, expected: list[tuple[str, str]]) -> None:
    assert sections(body) == expected


FENCES = [
    ("hash inside fence", "# A\n```\n# x\n```\n# B\nb", [("A", "```\n# x\n```"), ("B", "b")]),
    ("fence with language", "# A\n```bash\n# x\n```\n# B\nb", [("A", "```bash\n# x\n```"), ("B", "b")]),
    ("tilde fence", "# A\n~~~\n# x\n~~~\n# B\nb", [("A", "~~~\n# x\n~~~"), ("B", "b")]),
    ("tilde fence with language", "# A\n~~~python\n# x\n~~~\n# B\nb", [("A", "~~~python\n# x\n~~~"), ("B", "b")]),
    ("fence in intro", "```\n# x\n```\n# A\na", [(TITLE, "```\n# x\n```"), ("A", "a")]),
    ("tilde does not close backticks", "# A\n```\n~~~\n# x\n```\n# B\nb", [("A", "```\n~~~\n# x\n```"), ("B", "b")]),
    ("backticks do not close tilde", "# A\n~~~\n```\n# x\n~~~\n# B\nb", [("A", "~~~\n```\n# x\n~~~"), ("B", "b")]),
    ("shorter does not close", "# A\n````\n```\n# x\n````\n# B\nb", [("A", "````\n```\n# x\n````"), ("B", "b")]),
    ("shorter tilde does not close", "# A\n~~~~\n~~~\n# x\n~~~~\n# B\nb", [("A", "~~~~\n~~~\n# x\n~~~~"), ("B", "b")]),
    ("longer closes", "# A\n````\n# x\n`````\n# B\nb", [("A", "````\n# x\n`````"), ("B", "b")]),
    ("closing with trailing spaces", "# A\n```\n# x\n```  \n# B\nb", [("A", "```\n# x\n```  "), ("B", "b")]),
    ("closing with trailing tab", "# A\n```\n# x\n```\t \n# B\nb", [("A", "```\n# x\n```\t "), ("B", "b")]),
    ("no-break space does not close", "# A\n```\n# x\n```\xa0\n# B\nb", [("A", "```\n# x\n```\xa0\n# B\nb")]),
    ("fence with language does not close", "# A\n```\n```bash\n# x\n```\n# B\nb",
     [("A", "```\n```bash\n# x\n```"), ("B", "b")]),
    ("unclosed fence runs to the end", "# A\n```\n# x\n## y\ntail", [("A", "```\n# x\n## y\ntail")]),
    ("two backticks do not open", "# A\n``\n# B\nb", [("A", "``"), ("B", "b")]),
    ("indented backticks do not open", "# A\n ```\n# B\nb", [("A", " ```"), ("B", "b")]),
    ("indented backticks do not close", "# A\n```\n ```\n# x\n```\n# B\nb", [("A", "```\n ```\n# x\n```"), ("B", "b")]),
    ("mixed markers do not open", "# A\n``~\n# B\nb", [("A", "``~"), ("B", "b")]),
]
# Правила ограждения одинаковы для обоих символов: случаи только с `` ` `` повторены с `~`.
FENCES += [
    (f"{name} (tilde)", body.replace("`", "~"), [(path, text.replace("`", "~")) for path, text in expected])
    for name, body, expected in FENCES
    if "`" in body and "~" not in body
]


@pytest.mark.parametrize(("body", "expected"), [(body, expected) for _, body, expected in FENCES],
                         ids=[name for name, _, _ in FENCES])
def test_code_fence_hides_headings(body: str, expected: list[tuple[str, str]]) -> None:
    assert sections(body) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("Intro text.\n# A\na", [(TITLE, "Intro text."), ("A", "a")], id="intro"),
        pytest.param("\n \nIntro.\n\t\n# A\na", [(TITLE, "Intro."), ("A", "a")], id="intro edges trimmed"),
        pytest.param("\n  \t\n# A\na", [("A", "a")], id="blank intro"),
        pytest.param("# A\n\n  \n## B\nb", [("A > B", "b")], id="blank section stays in path"),
        pytest.param("\n  \n", [], id="blank body"),
    ],
)
def test_intro_and_blank_sections(body: str, expected: list[tuple[str, str]]) -> None:
    assert sections(body) == expected


def test_section_text_drops_heading_and_blank_edge_lines_but_keeps_indent() -> None:
    body = "# A\n\u2003\n \t\xa0\n    indented first  \n   \n  tail\n \u3000\n\n"

    [chunk] = chunk_document(DOC_ID, document(HEADER, body))

    assert chunk.content == f"[Doc: {TITLE} | Section: A | Service: pg-pool]\n    indented first  \n   \n  tail"


def test_crlf_document_has_no_carriage_returns() -> None:
    text = document(HEADER, "# A\na1\na2\n").replace("\n", "\r\n")

    assert only_chunk(text).content == f"[Doc: {TITLE} | Section: A | Service: pg-pool]\na1\na2"


def test_contextual_header_replaces_pipe_and_bracket_but_section_keeps_them() -> None:
    header = ["title: Pool | outage | [p1]]", "service: api-gateway", "type: runbook"]
    body = "Intro.\n# Step | one ] > x\n## B|C]|]\nb"

    chunks = chunk_document(DOC_ID, document(header, body))

    assert [chunk.section for chunk in chunks] == ["Pool | outage | [p1]]", "Step | one ] > x > B|C]|]"]
    assert [chunk.content.splitlines()[0] for chunk in chunks] == [
        "[Doc: Pool / outage / [p1)) | Section: Pool / outage / [p1)) | Service: api-gateway]",
        "[Doc: Pool / outage / [p1)) | Section: Step / one ) > x > B/C)/) | Service: api-gateway]",
    ]


def test_line_separator_in_heading_splits_heading_from_text() -> None:
    [chunk] = chunk_document(DOC_ID, document(HEADER, "# Head\u2028tail text\nmore"))

    assert chunk.section == "Head"
    assert chunk.content == f"[Doc: {TITLE} | Section: Head | Service: pg-pool]\ntail text\nmore"


# `chunk_id`: `<doc_id>#<id раздела>`, id раздела — только от заголовков документа.


def section_ids(body: str) -> list[str]:
    ids = [chunk.chunk_id for chunk in chunk_document(DOC_ID, document(HEADER, body))]
    prefix = f"{DOC_ID}#"
    assert [chunk_id for chunk_id in ids if not chunk_id.startswith(prefix)] == []
    return [chunk_id.removeprefix(prefix) for chunk_id in ids]


def with_text(*headings: str) -> str:
    return "\n".join(f"{heading}\ntext" for heading in headings)


@pytest.mark.parametrize("doc_id", [DOC_ID, "PG_pool.v2"])
def test_chunk_id_is_doc_id_as_is_and_section_id(doc_id: str) -> None:
    [chunk] = chunk_document(doc_id, document(HEADER, "# Recovery\ntext"))

    assert chunk.chunk_id == f"{doc_id}#recovery"


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Pool: Recovery & Retry!", "pool-recovery-retry"),
        ("-- (Step 10) --", "step-10"),
        ("Ünïcode", "n-code"),
        ("Straße ٣ x²", "stra-e-x"),
        ("pg_pool", "pg-pool"),
        ("Error 53300", "error-53300"),
        ("503", "503"),
        ("CI/CD: don't retry v2.1", "ci-cd-don-t-retry-v2-1"),
        ("\u212aeep \u017fafe", "keep-afe"),  # знак кельвина в нижнем регистре — ASCII `k`, длинная s — не ASCII
        ("Recovery after connection pool exhaustion on the primary database",
         "recovery-after-connection-pool-exhaustion-on-the-primary-database"),
        ("!!!", "section"),
    ],
)
def test_section_id_is_slug_of_heading(heading: str, expected: str) -> None:
    assert section_ids(f"## {heading}\ntext") == [expected]


@pytest.mark.parametrize(
    ("headings", "expected"),
    [
        pytest.param(["## Recovery", "## Recovery", "## Recovery 2"], ["recovery", "recovery-2", "recovery-2-2"],
                     id="numbered heading after repeat"),
        pytest.param(["## Recovery 2", "## Recovery", "## Recovery"], ["recovery-2", "recovery", "recovery-3"],
                     id="numbered heading before repeat"),
        pytest.param(["## Recovery 3", *["## Recovery"] * 3], ["recovery-3", "recovery", "recovery-2", "recovery-4"],
                     id="first free number"),
        pytest.param(["## Recovery 2", "## Recovery 3", "## Recovery", "## Recovery"],
                     ["recovery-2", "recovery-3", "recovery", "recovery-4"], id="several taken numbers in a row"),
        pytest.param(["## Intro", "## Intro"], ["intro-2", "intro-3"], id="repeated intro heading"),
        pytest.param(["# Recovery", "## recovery!", "# Setup", "### Recovery"],
                     ["recovery", "recovery-2", "setup", "recovery-3"], id="same slug on any level and path"),
        pytest.param(["## Section", "## !!!"], ["section", "section-2"], id="empty slug after section"),
        pytest.param(["## !!!", "## ???", "## Section"], ["section", "section-2", "section-3"],
                     id="empty slug before section"),
    ],
)
def test_taken_section_id_gets_first_free_number(headings: list[str], expected: list[str]) -> None:
    assert section_ids(with_text(*headings)) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("Intro text.\n## Intro\ntext", ["intro", "intro-2"], id="intro with text"),
        pytest.param("## Intro\ntext", ["intro-2"], id="no intro"),
        pytest.param(" \n\n## Intro\ntext", ["intro-2"], id="blank intro"),
        pytest.param("## Recovery\n\n## Recovery\ntext", ["recovery-2"], id="blank section"),
        pytest.param("## Recovery\n\n## Recovery\n\n## Recovery\ntext", ["recovery-3"], id="two blank sections"),
        pytest.param("## Recovery 2\n\n## Recovery\ntext\n## Recovery\ntext", ["recovery", "recovery-3"],
                     id="blank numbered section"),
        pytest.param(f"Intro text.\n# {TITLE}\ntext", ["intro", "postgres-pool-exhaustion"],
                     id="heading equal to title"),
    ],
)
def test_intro_and_blank_sections_take_their_ids(body: str, expected: list[str]) -> None:
    assert section_ids(body) == expected


@pytest.mark.parametrize(
    ("intro", "edited"),
    [
        pytest.param("", "Other words, same headings.", id="other text"),
        pytest.param("", "word " * 400 + "\n\n" + "more " * 200, id="text for several parts"),
        pytest.param("", " \n", id="blank text"),
        pytest.param("", "#### Cleanup\n```\n## Cleanup\n```", id="headings that are text"),
        pytest.param("Intro appears.\n", "first", id="intro appears"),
    ],
)
def test_text_edit_keeps_ids_of_other_sections(intro: str, edited: str) -> None:
    body = f"{intro}# Setup\nsetup\n## Recovery\n{edited}\n## Recovery\nsecond\n# Cleanup\ncleanup"

    chunks = chunk_document(DOC_ID, document(HEADER, body))

    ids = {chunk.content.partition("\n")[2]: chunk.chunk_id for chunk in chunks}
    assert {text: ids[text] for text in ("setup", "second", "cleanup")} == {
        "setup": f"{DOC_ID}#setup",
        "second": f"{DOC_ID}#recovery-2",
        "cleanup": f"{DOC_ID}#cleanup",
    }


# Нарезка раздела длиннее 1500 символов. Ожидания — точные срезы исходного текста.


def words(prefix: str, length: int) -> str:
    """Текст ровно `length` символов: слова `a000 a001 …` начинаются на позициях, кратных 5; последний символ — `x`."""
    return " ".join(f"{prefix}{n:03}" for n in range(length // 5 + 1))[: length - 1] + "x"


def parts(text: str) -> list[str]:
    return [part for _, part in sections(f"# A\n{text}")]


def test_section_of_1500_chars_is_one_part_as_is() -> None:
    gap = "\n\n\n\n \t\n"
    text = words("a", 700) + gap + words("b", 800 - len(gap))

    assert len(text) == 1500
    assert parts(text) == [text]


STEM = st.sampled_from(["pool", "retry", "db", "connection", "timeout", "w" * 150])
PARAGRAPH = st.tuples(st.lists(STEM, min_size=1, max_size=3), st.integers(1, 400)).map(lambda pair: pair[0] * pair[1])


@given(drawn=st.lists(st.lists(PARAGRAPH, min_size=1, max_size=4), min_size=1, max_size=4))
def test_parts_keep_every_word_of_section_in_order(drawn: list[list[list[str]]]) -> None:
    number = itertools.count()
    source = [[[f"{stem}{next(number)}" for stem in paragraph] for paragraph in section] for section in drawn]
    body = "\n".join(
        f"## Section {n}\n" + "\n\n".join(" ".join(paragraph) for paragraph in section)
        for n, section in enumerate(source)
    )

    restored: dict[str, list[str]] = {}
    previous: list[str] = []
    for chunk in chunk_document(DOC_ID, document(HEADER, body)):
        kept = restored.setdefault(chunk.chunk_id.partition("#")[2].partition(".")[0], [])
        text = chunk.content.partition("\n")[2]
        current = text.split()
        # Слова уникальны: перекрытие с предыдущей частью — единственный общий префикс и суффикс.
        overlap = next(n for n in range(len(current), -1, -1) if not n or previous[-n:] == current[:n]) if kept else 0
        assert overlap < len(current)
        assert len(" ".join(current[:overlap])) <= 200
        assert text in body
        kept += current[overlap:]
        previous = current

    assert list(restored.values()) == [[word for paragraph in section for word in paragraph] for section in source]
