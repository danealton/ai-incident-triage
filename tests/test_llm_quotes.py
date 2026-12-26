"""Цитата в ответе базы знаний — буквальный текст фрагмента (спека 06, раздел 5)."""

import json

import pytest
from llm_fakes import ReplayLLM
from test_llm_answer import ANSWER, NO_ANSWER, QUESTION, answerer, found, reply

from triage.domain.knowledge import RetrievedChunk

CHUNK, OTHER = "pg-pool#recovery", "mail#limits"


def quotes(*cited: tuple[str, str], chunks: list[RetrievedChunk]) -> list[tuple[str, str]]:
    """Цитаты ответа, когда модель привела `cited`."""
    citations = [{"chunk_id": chunk_id, "quote": quote} for chunk_id, quote in cited]
    fake = ReplayLLM(reply(ANSWER | {"citations": citations}))
    answer = answerer(fake.client()).answer(QUESTION, chunks)
    return [(citation.chunk_id, citation.quote) for citation in answer.citations]


def quoted(quote: str, content: str) -> str:
    [(chunk_id, text)] = quotes((CHUNK, quote), chunks=[found(CHUNK, content)])
    assert chunk_id == CHUNK
    return text


def errors(*cited: tuple[str, str], chunks: list[RetrievedChunk]) -> list[str]:
    """Что модели сказано о цитатах `cited` во втором запросе: замены им не нашлось."""
    citations = [{"chunk_id": chunk_id, "quote": quote} for chunk_id, quote in cited]
    fake = ReplayLLM(reply(ANSWER | {"citations": citations}), reply(NO_ANSWER))
    answerer(fake.client()).answer(QUESTION, chunks)
    assert len(fake.requests) == 2
    listed: str = json.loads(fake.requests[1].content)["messages"][-1]["content"]
    return listed.splitlines()


NOT_A_FRAGMENT = "citations[0]: quote is not a continuous fragment of the chunk"
EMPTY = "citations[0]: quote is empty"


@pytest.mark.parametrize(
    ("quote", "content", "literal"),
    [
        pytest.param("Press 'Resend' once.", 'Open it. Press "Resend" once. Wait.', 'Press "Resend" once.', id="double-marks"),
        pytest.param('Press "Resend" once.', "Open it. Press 'Resend' once. Wait.", "Press 'Resend' once.", id="single-marks"),
        pytest.param("'Lock'", 'See "Lock" here.', '"Lock"', id="marks-at-the-edges"),
        pytest.param("443 < /dev/null", "run -c a:443 </dev/null | x", "443 </dev/null", id="extra-space"),
        pytest.param("run a|b", "Then run a | b now", "run a | b", id="missing-spaces"),
        pytest.param("Stop it. Then wait.", "Now:\nStop it.\n\nThen\t wait. Go.", "Stop it.\n\nThen\t wait.", id="line-breaks"),
        pytest.param(" Stop\n\nit. ", "Now: Stop it. Go.", "Stop it.", id="line-breaks-of-the-model"),
        pytest.param("wait 10", "Then wait 100 s.", "wait 100", id="cut-number"),
        pytest.param("ait 100 s", "Then wait 100 s.", "wait 100 s", id="cut-first-word"),
        pytest.param("ait 1", "Then await 100 s.", "await 100", id="cut-on-both-sides"),
        pytest.param("see ERR_POOL", "Then see ERR_POOL_429 now.", "see ERR_POOL_429", id="cut-code"),
        pytest.param("ait 1", "Then re-wait 100-fold.", "wait 100", id="hyphen-is-not-in-a-word"),
        # Знак слова не режет: соседнее слово к нему не относится.
        pytest.param("< /dev/null", "run a:443</dev/null | x", "</dev/null", id="word-before-a-sign"),
        pytest.param("run 'a'", 'Then run "a"b now', 'run "a"', id="word-after-a-sign"),
        pytest.param("run 'a' < /dev/null", 'Then run "a" </dev/null now', 'run "a" </dev/null', id="marks-and-spaces"),
        pytest.param("a time out", "Then a timeout here.", "a timeout", id="space-in-a-word"),
        pytest.param("a timeout", "Then a time out here.", "a time out", id="no-space-between-words"),
        pytest.param("ait 'a' 1", 'wait "a" 10', 'wait "a" 10', id="whole-chunk"),
        pytest.param("wait 10 s", "Then wait\u00a010\u00a0s now", "wait\u00a010\u00a0s", id="no-break-space"),
        # Цитата — 300 символов, предел схемы; текст фрагмента длиннее.
        pytest.param("x " * 149 + "xy", "x  " * 149 + "xy", "x  " * 149 + "xy", id="longer-than-the-limit-of-quote"),
        pytest.param("ход пул", "Перезапуск: проход пула.", "проход пула", id="cut-not-ascii"),
    ],
)
def test_quote_becomes_the_text_of_the_chunk(quote: str, content: str, literal: str) -> None:
    assert quoted(quote, content) == literal


@pytest.mark.parametrize(
    ("quote", "content", "literal"),
    [
        pytest.param("wait 1", "wait\n1 s, then wait 1 s", "wait\n1", id="exact"),
        pytest.param("say 'x'", 'say "x", then say  "x"', 'say "x"', id="other-marks"),
        pytest.param("say 'x'", 'say"x", then say "x"', 'say"x"', id="other-marks-and-spaces"),
    ],
)
def test_first_of_equal_matches_is_taken(quote: str, content: str, literal: str) -> None:
    assert quoted(quote, content) == literal


@pytest.mark.parametrize(
    ("quote", "content"),
    [
        pytest.param("wait 10", "First wait 100 s, then wait 10 s.", id="longer-number-first"),
        pytest.param("'Lock'", "See \"Lock\" or 'Lock'.", id="other-marks-first"),
        pytest.param("</dev/null", "a < /dev/null, b</dev/null", id="extra-space-first"),
        pytest.param("now here", "It is nowhere, now here.", id="joined-words-first"),
        pytest.param("ait", "Do wait, then ait.", id="end-of-a-word-first"),
        pytest.param("count(*) a|b \\d+ [x] ^$ .", "Run count(*) a|b \\d+ [x] ^$ . now", id="pattern-characters"),
    ],
)
def test_exact_text_is_preferred(quote: str, content: str) -> None:
    assert quoted(quote, content) == quote


def test_pattern_characters_are_literal_with_other_marks() -> None:
    assert quoted("x '\\d.*' (a|b)", 'run x "\\d.*" (a|b) now') == 'x "\\d.*" (a|b)'


@pytest.mark.parametrize(
    "quote",
    [
        pytest.param("Restart the service", id="another-word"),
        pytest.param("press 'Resend'", id="another-case"),
        pytest.param("restart.", id="another-case-same-marks"),
        pytest.param("'n.w'", id="pattern"),
        pytest.param("Press ''Resend'' now", id="extra-marks-inside"),
        pytest.param("Press “Resend”", id="typographic-marks"),
        pytest.param("Press `Resend`", id="backticks"),
        pytest.param("Press Resend", id="no-marks"),
        pytest.param("'run'", id="extra-marks"),
        pytest.param("run &lt;/dev/null", id="entity"),
        pytest.param(" Restart the service\n", id="whitespace-around"),
        pytest.param("Press 'Resend' Restart", id="skipped-text"),
    ],
)
def test_quote_without_a_match_is_not_replaced(quote: str) -> None:
    chunk = found(CHUNK, 'Press "Resend" now. run </dev/null. Say "now". Restart.')
    assert errors((CHUNK, quote), chunks=[chunk]) == [NOT_A_FRAGMENT]


def test_typographic_marks_of_the_chunk_are_not_equal() -> None:
    assert errors((CHUNK, "Press 'Resend'"), chunks=[found(CHUNK, "Press “Resend” now.")]) == [NOT_A_FRAGMENT]


@pytest.mark.parametrize("quote", ["", " \n"], ids=["empty", "only-whitespace"])
def test_empty_quote_does_not_become_a_word(quote: str) -> None:
    assert errors((CHUNK, quote), chunks=[found(CHUNK, "abc")]) == [EMPTY]


def test_quote_is_looked_up_in_its_own_chunk() -> None:
    chunks = [found(OTHER, 'Say "one".'), found(CHUNK, 'Say "two", say  "one".')]

    assert quotes((CHUNK, "'two'"), (OTHER, "'one'"), (CHUNK, "say 'one'"), chunks=chunks) == [
        (CHUNK, '"two"'),
        (OTHER, '"one"'),
        (CHUNK, 'say  "one"'),
    ]


def test_quote_of_another_chunk_is_not_replaced() -> None:
    chunks = [found(OTHER, 'Say "one".'), found(CHUNK, 'Say "two".')]
    cited = [(OTHER, "'two'"), ("pg-pool#x", "'two'"), ("pg-pool#x", "X")]

    assert errors(*cited, chunks=chunks) == [
        NOT_A_FRAGMENT,
        "citations[1]: chunk_id is not one of the retrieved chunks",
        "citations[2]: chunk_id is not one of the retrieved chunks",
    ]
