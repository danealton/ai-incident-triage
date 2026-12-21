"""События LLM-адаптера (спека 04, раздел 1.4): вызовы инструментов и части `summary` по порядку."""

import json
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from fakes import events_of
from llm_fakes import (
    MODEL_ANSWER,
    SSE,
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunk,
    chunks_response,
    owner_call,
    sse_events,
)
from test_llm import INCIDENT
from test_llm_recent_incidents import LOOKUP, past
from test_llm_tool_calls import AUTH, DATABASE
from test_llm_tools import adapter

from triage.domain.events import Delta, ToolFinished, ToolStarted, TriageEvent
from triage.domain.models import Incident, Tenant
from triage.infrastructure.memory import InMemoryIncidentRepository

OWNER = "get_service_owner"


def answered(*parts: str) -> httpx2.Response:
    """Ответ модели, разрезанный на чанки ровно по `parts`."""
    return chunks_response([chunk(role="assistant"), *(chunk(part) for part in parts), chunk(finish_reason="stop")])


def answer_with(**fields: Any) -> str:
    return json.dumps({**MODEL_ANSWER, **fields}, ensure_ascii=False)


def events(fake: ReplayLLM) -> list[TriageEvent]:
    return events_of(adapter(fake), INCIDENT)[0]


def texts(fake: ReplayLLM) -> list[str]:
    """Части `summary`; событий другого вида быть не должно."""
    seen = events(fake)
    assert [event for event in seen if not isinstance(event, Delta)] == []
    return [event.text for event in seen if isinstance(event, Delta)]


def call_events(name: str, *, ok: bool) -> list[TriageEvent]:
    return [ToolStarted(name=name), ToolFinished(name=name, ok=ok)]


SUMMARY = Delta(text=MODEL_ANSWER["summary"])


def test_events_of_calls_go_in_order_of_calls_and_before_summary() -> None:
    first = calling([call_part(0, AUTH, call_id="call_a"), call_part(1, DATABASE, call_id="call_b", name=LOOKUP)])
    tools = [chunks_response(first), owner_call("call_c", "api")]

    seen = events(ReplayLLM(answered(json.dumps(MODEL_ANSWER)), tools=tools))

    # Вызовы раунда — по одному: начало второго — после конца первого.
    assert seen == [*call_events(OWNER, ok=True), *call_events(LOOKUP, ok=True), *call_events(OWNER, ok=True), SUMMARY]


def test_events_surround_execution_of_each_call() -> None:
    log: list[str] = []

    class Watched(InMemoryIncidentRepository):
        def list(self, tenant: Tenant) -> list[Incident]:
            log.append("run")
            return super().list(tenant)

    parts = [call_part(0, AUTH, call_id="call_a", name=LOOKUP), call_part(1, AUTH, call_id="call_b", name=LOOKUP)]
    fake = ReplayLLM(
        answered(json.dumps(MODEL_ANSWER)),
        tools=[chunks_response(calling(parts))],
        on_tool_request={number: lambda: log.append("request") for number in (1, 2)},
    )

    for event in adapter(fake, Watched()).stream(INCIDENT):
        log.append(type(event).__name__)

    assert log == ["request", *["ToolStarted", "run", "ToolFinished"] * 2, "request", "Delta"]


def test_found_incident_about_error_does_not_make_call_rejected() -> None:
    repository = InMemoryIncidentRepository()
    repository.save(past(1, title='Payment "error" 500'))
    call = chunks_response(calling([call_part(0, DATABASE, call_id="call_a", name=LOOKUP)]))
    fake = ReplayLLM(answered(json.dumps(MODEL_ANSWER)), tools=[call])

    assert events_of(adapter(fake, repository), INCIDENT)[0] == [*call_events(LOOKUP, ok=True), SUMMARY]


@pytest.mark.parametrize(
    ("name", "arguments", "shown"),
    [
        pytest.param("restart_service", AUTH, "unknown", id="unknown-tool"),
        pytest.param("", AUTH, "unknown", id="empty-name"),
        pytest.param(OWNER, '{"category":"storage"}', OWNER, id="invalid-arguments"),
    ],
)
def test_rejected_call_is_not_ok_and_made_up_name_is_not_shown(name: str, arguments: str, shown: str) -> None:
    # Отклонённый вызов не меняет события следующего за ним.
    parts = [call_part(0, arguments, call_id="call_a", name=name), call_part(1, AUTH, call_id="call_b")]
    fake = ReplayLLM(answered(json.dumps(MODEL_ANSWER)), tools=[chunks_response(calling(parts))])

    assert events(fake) == [*call_events(shown, ok=False), *call_events(OWNER, ok=True), SUMMARY]


def test_summary_is_streamed_as_it_is_generated() -> None:
    before, after = answer_with(summary="|").split("|")

    seen = texts(ReplayLLM(answered(before[:30], before[30:], "Сбой", " опла", "", "ты", after[:5], after[5:])))

    # Ни рассуждения, ни остальных полей; чанк без нового текста события не даёт.
    assert seen == ["Сбой", " опла", "ты"]


def test_every_part_is_given_before_the_rest_is_read() -> None:
    before, after = answer_with(summary="|").split("|")
    log: list[str | TriageEvent] = []

    class Watched(httpx2.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for part in (before, "Сбой", " оплаты", after):
                log.append(part)
                yield sse_events([chunk(part)])

    fake = ReplayLLM(httpx2.Response(200, headers=SSE, stream=Watched()))

    for event in adapter(fake).stream(INCIDENT):
        log += [event]

    assert log == [before, "Сбой", Delta(text="Сбой"), " оплаты", Delta(text=" оплаты"), after]


def test_text_in_chunk_with_finish_reason_is_shown() -> None:
    reply = chunks_response([chunk(json.dumps(MODEL_ANSWER), finish_reason="stop")])

    assert events(ReplayLLM(reply)) == [SUMMARY]


def test_escaped_summary_is_shown_as_text_at_any_cut() -> None:
    summary = 'Сбой "оплаты" \U0001f600\n\\ конец'
    answer = json.dumps({**MODEL_ANSWER, "summary": summary})

    seen = texts(ReplayLLM(answered(*answer)))

    assert ("".join(seen), "" in seen) == (summary, False)


def test_surrogate_pair_split_between_chunks_costs_at_most_one_symbol() -> None:
    # Сам символ черновик может показать как U+FFFD, но текст после него идёт дальше; итог — целый.
    before, after = answer_with(summary="|").split("|")
    fake = ReplayLLM(answered(before, "S", "\ud83d", "\ude00", " end", after))

    seen, result = events_of(adapter(fake), INCIDENT)

    shown = "".join(event.text for event in seen if isinstance(event, Delta))
    assert (result.summary, shown.replace("\U0001f600", "\ufffd")) == ("S\U0001f600 end", "S\ufffd end")


def test_retry_starts_summary_again() -> None:
    fake = ReplayLLM(answered(answer_with(summary="First", confidence=7)), answered(answer_with(summary="Second")))

    assert texts(fake) == ["First", "Second"]


# Первый ответ — не по схеме: `summary` из него не достать. Второй — верный.
UNREADABLE = [
    pytest.param("not json", id="text"),
    pytest.param("[1, 2", id="array"),
    pytest.param("42", id="number"),
    pytest.param('{"summary": 5}', id="number-summary"),
    pytest.param('{"summary": ["a"]}', id="array-summary"),
    pytest.param('{"summary": {"a": 1}}', id="object-summary"),
    pytest.param('{"summary": null}', id="null-summary"),
    pytest.param('{"summary": ""}', id="empty-summary"),
    pytest.param('{"severity": "high"}', id="no-summary"),
    pytest.param('{"nested": {"summary": "inner"}}', id="nested-summary"),
]


@pytest.mark.parametrize("answer", UNREADABLE)
def test_answer_without_readable_summary_gives_no_text(answer: str) -> None:
    fake = ReplayLLM(answered(answer), answered(answer_with(summary="Second")))

    assert texts(fake) == ["Second"]


def test_summary_given_twice_does_not_repeat_shown_text() -> None:
    # Второе значение ключа в разборе побеждает: пока короче показанного — событий нет, сколько бы ни росло.
    twice = answered('{"summary": "Long one"', ', "summary": "S', 'hort"}')
    fake = ReplayLLM(twice, answered(answer_with(summary="Second")))

    assert texts(fake) == ["Long one", "Second"]


def test_text_of_tools_phase_is_not_shown() -> None:
    # Модель без вызовов пишет в этой фазе целый ответ, а рядом с вызовом — текст.
    valid = answer_with(summary="From tools phase")
    with_call = chunks_response(calling([call_part(0, AUTH, call_id="call_a")], text=valid))
    fake = ReplayLLM(answered(json.dumps(MODEL_ANSWER)), tools=[with_call, answer_response(valid)])

    assert events(fake) == [*call_events(OWNER, ok=True), SUMMARY]
