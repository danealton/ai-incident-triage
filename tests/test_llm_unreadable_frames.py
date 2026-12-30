"""Кадр стрима, на котором разбор SDK падает голым исключением: длинное целое и глубокая вложенность (спека 07, шаг 5)."""

import json
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings, client_of, llm_triager
from fastapi.testclient import TestClient
from knowledge_app import Provider, knowledge_app
from llm_fakes import (
    MODEL_ANSWER,
    SSE,
    FakeClock,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    chunk,
    chunks_response,
    sse_events,
    streamed,
)
from llm_records import llm_values
from test_app import INCIDENT as NEW_INCIDENT
from test_llm import INCIDENT
from test_llm_breaker import BROKEN, FAILED, OK, REJECTED, failures, outcomes

from triage.domain.models import TriagerKind
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.errors import LLMContractError
from triage.main import create_app

ANSWER = streamed(json.dumps(MODEL_ANSWER))
MARKER = "frame-marker"
# Предел `int()` в Python — 4300 цифр.
LONG = "7" * 4301
# С запасом: стек кончается между сотней и тремя сотнями тысяч уровней.
DEEP = "[" * 1_000_000 + "]" * 1_000_000


def frame(value: str, content: str = MARKER) -> bytes:
    """Кадр с текстом `content` и значением `value` в поле, которое адаптер не читает."""
    return f'data: {{"choices":[{{"index":0,"delta":{{"content":"{content}"}}}}],"extra":{value}}}\n\n'.encode()


def error_frame(value: str) -> bytes:
    """Событие ошибки: разобранное, оно было бы отказом провайдера."""
    return f'data: {{"error":{{"message":"{MARKER}","extra":{value}}}}}\n\n'.encode()


def raised_by(call: Callable[[], object]) -> BaseException:
    with pytest.raises(Exception) as info:
        call()
    return info.value


def unreadable(items: list[dict[str, Any]], broken: bytes, caplog: pytest.LogCaptureFixture) -> tuple[Any, ...]:
    """Ошибка, её цепочка и след кадра; записи о вызове; число запросов."""
    caplog.set_level(1)
    fake = ReplayLLM(broken_frame_response(items, broken))
    error = raised_by(lambda: outcome_of(fake))
    shown = "".join(traceback.format_exception(error)) + str(vars(error)) + caplog.text
    return (
        type(error),
        str(error),
        error.__cause__,
        error.__context__,
        [text for text in (MARKER, "77777", "[[[[[") if text in shown],
        llm_values(caplog.records, "attempt", "error"),
        len(fake.requests),
    )


def outcome_of(fake: ReplayLLM) -> object:
    return list(llm_triager(http_client=fake.client()).stream(INCIDENT))


REPORTED: tuple[Any, ...] = (
    LLMContractError,
    "broken stream frame",
    None,
    None,
    [],
    [("INFO", "llm call failed", {"attempt": "1", "error": "broken stream frame"})],
    1,
)


def over_http(response: httpx2.Response) -> tuple[int, str, str]:
    app = create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=ReplayLLM(response).client())
    reply = client_of(app, raise_server_exceptions=False).post("/incidents", json=NEW_INCIDENT)
    # У `500` тело — текст, а не JSON.
    body: dict[str, Any] = reply.json() if reply.status_code == 201 else {"status": "", "triage": {"triager": ""}}
    return reply.status_code, body["status"], body["triage"]["triager"]


def asked(root: Path, response: httpx2.Response) -> tuple[int, str]:
    provider = Provider()
    provider.chat = lambda: response
    client = TestClient(knowledge_app(root, provider), raise_server_exceptions=False)
    reply = client.post(
        "/knowledge/ask", json={"question": "What is ERR_POOL_429?"}, headers={"Authorization": "Bearer acme-all"}
    )
    return reply.status_code, reply.text


@pytest.mark.parametrize("items", [[], ANSWER[:2], ANSWER], ids=["first", "after-chunks", "after-stop"])
@pytest.mark.parametrize("kind", [frame, error_frame], ids=["chunk", "error-event"])
def test_frame_with_too_long_integer_is_broken_frame(
    items: list[dict[str, Any]], kind: Callable[[str], bytes], caplog: pytest.LogCaptureFixture
) -> None:
    assert unreadable(items, kind(LONG), caplog) == REPORTED


def test_incident_with_too_long_integer_in_frame_is_triaged_by_heuristics() -> None:
    assert over_http(broken_frame_response(ANSWER[:2], frame(LONG))) == (201, "triaged", "heuristic")


def test_question_with_too_long_integer_in_frame_is_unavailable(tmp_path: Path) -> None:
    response = broken_frame_response(ANSWER[:2], frame(LONG))

    assert asked(tmp_path, response) == (503, '{"detail":"knowledge base is unavailable"}')


@pytest.mark.parametrize("items", [[], ANSWER[:2], ANSWER], ids=["first", "after-chunks", "after-stop"])
@pytest.mark.parametrize("kind", [frame, error_frame], ids=["chunk", "error-event"])
def test_frame_nested_too_deep_is_broken_frame(
    items: list[dict[str, Any]], kind: Callable[[str], bytes], caplog: pytest.LogCaptureFixture
) -> None:
    assert unreadable(items, kind(DEEP), caplog) == REPORTED


def test_incident_with_frame_nested_too_deep_is_triaged_by_heuristics() -> None:
    assert over_http(broken_frame_response(ANSWER[:2], frame(DEEP))) == (201, "triaged", "heuristic")


def test_question_with_frame_nested_too_deep_is_unavailable(tmp_path: Path) -> None:
    response = broken_frame_response(ANSWER[:2], frame(DEEP))

    assert asked(tmp_path, response) == (503, '{"detail":"knowledge base is unavailable"}')


def thrown(bug: Exception) -> BaseException:
    """Исключение потребителя, брошенное в генератор на первой части ответа, — то, что из него вышло."""
    stream = llm_triager(http_client=ReplayLLM(answer_response()).client()).stream(INCIDENT)
    for _ in stream:
        break
    return raised_by(lambda: stream.throw(bug))


CONSUMER_BUGS = [
    pytest.param(json.JSONDecodeError("bug", "", 0), id="json"),
    pytest.param(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bug"), id="unicode"),
]


@pytest.mark.parametrize("bug", CONSUMER_BUGS)
def test_decoding_error_of_consumer_is_not_a_broken_frame(bug: Exception) -> None:
    assert thrown(bug) is bug


def test_integer_at_the_limit_is_read() -> None:
    # Кадр с пробелом внутри JSON-ответа: разобран — ответ целый.
    text = json.dumps(MODEL_ANSWER)
    body = frame("7" * 4300, content=" ") + b"".join(
        f"data: {json.dumps(item)}\n\n".encode() for item in streamed(text)
    )
    fake = ReplayLLM(broken_frame_response([], body + b"data: [DONE]\n\n"))

    assert outcomes(llm_triager(http_client=fake.client()), 1) == [OK]


@pytest.mark.parametrize("bug", [ValueError("bug"), RecursionError("bug")], ids=["value", "recursion"])
def test_error_of_consumer_goes_out_as_is(bug: Exception) -> None:
    assert thrown(bug) is bug


class FailingStream(httpx2.SyncByteStream):
    """Две части ответа, затем исключение не от провайдера."""

    def __init__(self, bug: Exception) -> None:
        self._bug = bug

    def __iter__(self) -> Iterator[bytes]:
        yield sse_events(ANSWER[:2])
        raise self._bug


@pytest.mark.parametrize("bug", [RuntimeError("bug"), TypeError("bug"), AttributeError("bug")], ids=lambda bug: type(bug).__name__)
def test_other_error_while_reading_is_a_bug(bug: Exception) -> None:
    fake = ReplayLLM(httpx2.Response(200, headers=SSE, stream=FailingStream(bug)))

    assert raised_by(lambda: outcome_of(fake)) is bug


def test_request_that_cannot_be_encoded_is_a_bug_and_is_not_sent() -> None:
    fake = ReplayLLM()
    request = ChatModel(ExplicitSettings(), fake.client()).request(
        "incident_id=i", [{"role": "user", "content": "\ud800"}], "phase=answer attempt=1"
    )

    assert (type(raised_by(lambda: next(request))), fake.requests) == (UnicodeEncodeError, [])


@pytest.mark.parametrize("value", [LONG, DEEP], ids=["long", "deep"])
def test_unreadable_frame_does_not_open_breaker(value: str) -> None:
    broken = [broken_frame_response(ANSWER[:2], frame(value)) for _ in range(3)]
    triager = llm_triager(http_client=ReplayLLM(*broken, answer_response()).client())

    assert outcomes(triager, 4) == [BROKEN, BROKEN, BROKEN, OK]


@pytest.mark.parametrize("value", [LONG, DEEP], ids=["long", "deep"])
def test_unreadable_frame_does_not_reset_count_of_failures(value: str) -> None:
    fake = ReplayLLM(*failures(2), broken_frame_response(ANSWER[:2], frame(value)), *failures(1))
    triager = llm_triager(http_client=fake.client(), clock=FakeClock())

    assert outcomes(triager, 5) == [FAILED, FAILED, BROKEN, FAILED, REJECTED]


def test_chunk_without_reason_after_length_does_not_hide_the_cut() -> None:
    fake = ReplayLLM(chunks_response([*ANSWER[:-1], chunk(finish_reason="length"), chunk()]))

    assert outcomes(llm_triager(http_client=fake.client()), 1) == ["LLMContractError: finish_reason length"]
