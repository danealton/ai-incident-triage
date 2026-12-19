"""Закрытие потока LLM-адаптера посреди триажа (спека 04, разделы 1.4, 2.3, 2.4): клиент ушёл."""

import json
import logging
from collections.abc import Iterator

import httpx2
import pytest
from apps import llm_triager
from llm_fakes import (
    MODEL_ANSWER,
    SSE,
    FakeClock,
    ReplayLLM,
    answer_response,
    bug,
    call_part,
    calling,
    chunk,
    chunks_response,
    error_event_response,
    sse_events,
)
from llm_records import llm_values
from test_llm import INCIDENT
from test_llm_breaker import BUG, FAILED, OK, REJECTED, outcome, outcomes
from test_llm_tool_calls import AUTH
from test_llm_tools import records

from triage.domain.events import Delta, ToolFinished, ToolStarted, TriageEvent
from triage.infrastructure.llm.client import LLMTriager


class WatchedAnswer(httpx2.SyncByteStream):
    """Ответ модели, `summary` — в двух чанках; запоминает, сколько чанков прочитано и закрыто ли соединение."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.read = 0
        self.closed = False
        self._clock = clock or FakeClock()

    def __iter__(self) -> Iterator[bytes]:
        before, after = json.dumps({**MODEL_ANSWER, "summary": "|"}).split("|")
        for text in (f"{before}Checkout", " fails", after):
            self.read += 1
            self._clock.advance(1.5)
            yield sse_events([chunk(text)])

    def close(self) -> None:
        self.closed = True

    def response(self) -> httpx2.Response:
        return httpx2.Response(200, headers=SSE, stream=self)


def cancel_after(triager: LLMTriager, count: int) -> list[TriageEvent]:
    """Читает `count` событий триажа и закрывает поток, как при уходе клиента."""
    stream = triager.stream(INCIDENT)
    seen = [event for _, event in zip(range(count), stream, strict=False)]
    stream.close()
    return seen


def test_close_during_answer_drops_connection_and_leaves_one_record(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="triage.llm")
    clock = FakeClock()
    answer = WatchedAnswer(clock)
    # Второй ответ — чтобы лишний запрос краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(answer.response(), answer_response())

    seen = cancel_after(llm_triager(http_client=fake.client(), clock=clock), 1)

    assert (seen, answer.read, answer.closed, len(fake.requests)) == ([Delta(text="Checkout")], 1, True, 1)
    # Ни текста ответа, ни записи об успехе: закрытый список ключей сверяет `llm_values`.
    keys = ("incident_id", "attempt", "error", "latency_ms")
    expected = {"incident_id": INCIDENT.id, "attempt": "1", "error": "cancelled", "latency_ms": "1500"}
    assert llm_values(caplog.records, *keys) == [("INFO", "llm call failed", expected)]
    assert [record.exc_info for record in caplog.records if record.exc_info] == []


def test_close_during_retry_is_recorded_with_its_attempt(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="triage.llm")
    answer = WatchedAnswer()
    fake = ReplayLLM(answer_response("not json"), answer.response())

    seen = cancel_after(llm_triager(http_client=fake.client()), 1)

    assert (seen, answer.closed) == ([Delta(text="Checkout")], True)
    assert llm_values(caplog.records, "attempt", "error") == [
        ("INFO", "llm call", {"attempt": "1"}),
        ("INFO", "llm call failed", {"attempt": "2", "error": "cancelled"}),
    ]


def test_bug_during_call_is_not_recorded_as_cancelled(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="triage.llm")
    fake = ReplayLLM(answer_response(), on_request={1: bug})

    result = outcome(llm_triager(http_client=fake.client()))

    assert (result, llm_values(caplog.records, "error")) == (BUG, [])


def test_close_between_calls_stops_triage_without_record(caplog: pytest.LogCaptureFixture) -> None:
    # Вызов модели уже дочитан и записан: отменять нечего, следующий инструмент и запросы не нужны.
    caplog.set_level(logging.DEBUG, logger="triage.llm")
    parts = [call_part(0, AUTH, call_id="call_a"), call_part(1, AUTH, call_id="call_b")]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    seen = cancel_after(llm_triager(http_client=fake.client()), 2)

    owner = "get_service_owner"
    assert seen == [ToolStarted(name=owner), ToolFinished(name=owner, ok=True)]
    assert (len(fake.tool_requests), len(fake.requests), len(records(caplog))) == (1, 0, 1)


def test_cancelled_call_neither_counts_as_failure_nor_resets_series() -> None:
    # Посчитан отказом — закрыт уже третий триаж; обнулил серию — пропущен четвёртый.
    failed = [error_event_response() for _ in range(3)]
    fake = ReplayLLM(*failed[:2], WatchedAnswer().response(), failed[2], answer_response())
    triager = llm_triager(http_client=fake.client())

    before = outcomes(triager, 2)
    cancel_after(triager, 1)

    assert (before, outcomes(triager, 2)) == ([FAILED, FAILED], [FAILED, REJECTED])


def test_cancelled_probe_leaves_breaker_open_until_next_window() -> None:
    clock = FakeClock()
    failed = [error_event_response() for _ in range(3)]
    fake = ReplayLLM(*failed, WatchedAnswer(clock).response(), answer_response(), answer_response())
    triager = llm_triager(http_client=fake.client(), clock=clock)
    outcomes(triager, 3)
    # Проба позже конца паузы (31): аренда — 30 с от момента пробы, а не отмены (через 1,5 с).
    clock.now = 100.0
    probe = cancel_after(triager, 1)
    clock.now = 129.999
    waiting = outcome(triager)
    clock.now = 130.0

    assert (len(probe), waiting, outcome(triager)) == (1, REJECTED, OK)
