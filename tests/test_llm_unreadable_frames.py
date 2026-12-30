"""Кадр стрима, на котором разбор SDK падает голым исключением: длинное целое и глубокая вложенность (спека 07, шаг 5)."""

import json
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from apps import ExplicitSettings, client_of, llm_triager
from fastapi.testclient import TestClient
from knowledge_app import Provider, knowledge_app
from llm_fakes import (
    MODEL_ANSWER,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    streamed,
)
from llm_records import llm_values
from test_app import INCIDENT as NEW_INCIDENT
from test_llm import INCIDENT

from triage.domain.models import TriagerKind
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
