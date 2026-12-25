"""Цитата в ответе базы знаний — буквальный текст фрагмента (спека 06, раздел 5)."""

import pytest
from llm_fakes import ReplayLLM
from test_llm_answer import ANSWER, QUESTION, answerer, found, reply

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
        pytest.param("", id="empty"),
        pytest.param(" \n", id="only-whitespace"),
    ],
)
def test_quote_without_a_match_stays_as_it_is(quote: str) -> None:
    # Ошибкой её назовёт правило цитат, а не замена.
    assert quoted(quote, 'Press "Resend" now. run </dev/null. Say "now". Restart.') == quote


def test_typographic_marks_of_the_chunk_are_not_equal() -> None:
    assert quoted("Press 'Resend'", "Press “Resend” now.") == "Press 'Resend'"


@pytest.mark.parametrize("quote", ["", " \n"], ids=["empty", "only-whitespace"])
def test_empty_quote_does_not_become_a_word(quote: str) -> None:
    assert quoted(quote, "abc") == quote


def test_quote_of_another_chunk_stays_as_it_is() -> None:
    chunks = [found(OTHER, 'Say "one".'), found(CHUNK, 'Say "two".')]
    cited = [(OTHER, "'two'"), ("pg-pool#x", "'two'")]

    assert quotes(*cited, chunks=chunks) == cited
