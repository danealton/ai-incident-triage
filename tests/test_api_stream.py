"""`POST /incidents/stream` (спека 04, раздел 7.1): формат событий, отказ модели, уход клиента."""

import json
import logging
import threading
from collections.abc import Generator, Iterator
from typing import Any

import anyio
import httpx2
import pytest
from apps import AUTH, TEST_TENANT, ExplicitSettings, app, client_of
from fakes import FailingTriager
from fastapi import FastAPI
from llm_fakes import (
    MODEL_ANSWER,
    SSE,
    FakeLLM,
    ReplayLLM,
    call_part,
    calling,
    chunk,
    chunks_response,
    owner_call,
    refused,
    sse_events,
)
from llm_records import llm_values

from triage.application.service import IncidentService
from triage.domain.events import Delta, ToolFinished, ToolStarted, TriageEvent
from triage.domain.models import Incident, TriageResult, TriagerKind
from triage.infrastructure.heuristic import HeuristicTriager
from triage.infrastructure.memory import InMemoryIncidentRepository
from triage.main import create_app, get_service

INCIDENT = {"title": "Login fails", "description": "401"}
JSON = {"content-type": "application/json"}
STREAM = "/incidents/stream"


def llm_app(fake: ReplayLLM | FakeLLM) -> FastAPI:
    return create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=fake.client())


def parsed(text: str) -> list[tuple[str, Any]]:
    """События `(event, data)`; других полей и строк в потоке быть не должно."""
    events = []
    for block in text.removesuffix("\n\n").split("\n\n"):
        event, data = block.split("\n")
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_streams_calls_summary_and_incident() -> None:
    before, after = json.dumps({**MODEL_ANSWER, "summary": "|"}).split("|")
    answer = [chunk(before), chunk("Checkout "), chunk("fails"), chunk(after, finish_reason="stop")]
    fake = ReplayLLM(chunks_response(answer), tools=[owner_call("call_a", "auth")])
    client = client_of(llm_app(fake))

    response = client.post(STREAM, json=INCIDENT)

    assert (response.status_code, response.headers["content-type"]) == (200, "text/event-stream; charset=utf-8")
    [incident] = client.get("/incidents").json()
    assert parsed(response.text) == [
        ("tool_start", {"tool": "get_service_owner"}),
        ("tool_result", {"tool": "get_service_owner", "ok": True}),
        ("delta", {"text": "Checkout "}),
        ("delta", {"text": "fails"}),
        ("done", incident),
    ]
    assert (incident["status"], incident["triage"]["triager"]) == ("triaged", "llm")


def test_streamed_incident_belongs_to_tenant_of_key() -> None:
    response = client_of(llm_app(FakeLLM())).post(STREAM, json=INCIDENT)

    kind, incident = parsed(response.text)[-1]
    assert (kind, incident["tenant"]) == ("done", TEST_TENANT)


def test_reports_rejected_call_and_fallback_after_shown_summary() -> None:
    # Отказ модели — перед последним чанком: черновик клиент уже видел.
    unknown_call = chunks_response(calling([call_part(0, "{}", call_id="call_a", name="restart_service")]))
    client = client_of(llm_app(ReplayLLM(chunks_response(refused()), tools=[unknown_call])))

    response = client.post(STREAM, json=INCIDENT)

    assert response.status_code == 200
    events = parsed(response.text)

    [incident] = client.get("/incidents").json()
    draft = "".join(data["text"] for kind, data in events if kind == "delta")
    assert draft == MODEL_ANSWER["summary"]
    assert [event for event in events if event[0] != "delta"] == [
        ("tool_start", {"tool": "unknown"}),
        ("tool_result", {"tool": "unknown", "ok": False}),
        ("fallback", {"reason": "LLMContractError"}),
        ("done", incident),
    ]
    assert (incident["status"], incident["triage"]["triager"]) == ("triaged", "heuristic")


@pytest.mark.parametrize(
    ("body", "code"),
    [
        pytest.param(b'{"title": "T"}', 422, id="no-description"),
        pytest.param(b'{"title": "T\xff", "description": "D"}', 400, id="not-utf-8"),
        # Лимит тела — у приложения: этот случай зелёный и без эндпоинта.
        pytest.param(json.dumps({**INCIDENT, "pad": "x" * 128 * 1024}).encode(), 413, id="too-large"),
    ],
)
def test_bad_body_is_rejected_before_stream(body: bytes, code: int) -> None:
    fake = FakeLLM()
    client = client_of(llm_app(fake))

    response = client.post(STREAM, content=body, headers=JSON)

    assert (response.status_code, client.get("/incidents").json(), fake.tool_requests) == (code, [], [])


@pytest.fixture
def broken_service() -> Iterator[IncidentService]:
    """Сервис общего приложения, в триажёре которого баг после первой части текста."""
    triager = FailingTriager(RuntimeError("bug"), [Delta(text="Draft")])
    service = IncidentService(InMemoryIncidentRepository(), triager, HeuristicTriager())
    app.dependency_overrides[get_service] = lambda: service
    try:
        yield service
    finally:
        app.dependency_overrides.pop(get_service)


def test_bug_ends_stream_without_done(broken_service: IncidentService) -> None:
    response = client_of(app, raise_server_exceptions=False).post(STREAM, json=INCIDENT)

    # Код уже отправлен, ответ завершён штатно: признак сбоя для клиента — нет `done`.
    # Отданную перед багом часть FastAPI может потерять: исключение отменяет и пересылку.
    assert response.status_code == 200
    events = parsed(response.text) if response.text else []
    assert events in ([], [("delta", {"text": "Draft"})])
    assert [incident.status for incident in broken_service.list(TEST_TENANT)] == ["triaging"]


class BugAfterShownEvents:
    """Триажёр ждёт, пока клиент получит каждое событие; баг — после последнего."""

    def __init__(self) -> None:
        self.shown = threading.Event()

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        events: list[TriageEvent] = [
            ToolStarted(name="search"),
            ToolFinished(name="search", ok=True),
            Delta(text="Dra"),
            Delta(text="ft"),
        ]
        for event in events:
            yield event
            assert self.shown.wait(5), "event is held back"
            self.shown.clear()
        raise RuntimeError("bug")


def test_each_event_is_sent_before_next_one() -> None:
    triager = BugAfterShownEvents()
    service = IncidentService(InMemoryIncidentRepository(), triager, HeuristicTriager())
    application = llm_app(FakeLLM())
    application.dependency_overrides[get_service] = lambda: service
    requests = [{"type": "http.request", "body": json.dumps(INCIDENT).encode(), "more_body": False}]
    body = bytearray()

    async def receive() -> dict[str, Any]:
        if not requests:
            await anyio.sleep_forever()
        return requests.pop()

    async def send(message: Any) -> None:
        body.extend(message.get("body", b""))
        if message.get("body"):
            triager.shown.set()

    async def post() -> None:
        with anyio.fail_after(10):
            await application(stream_scope("2.3"), receive, send)

    with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="bug"), flatten_subgroups=True):
        anyio.run(post)

    assert parsed(body.decode()) == [
        ("tool_start", {"tool": "search"}),
        ("tool_result", {"tool": "search", "ok": True}),
        ("delta", {"text": "Dra"}),
        ("delta", {"text": "ft"}),
    ]


@pytest.mark.usefixtures("broken_service")
def test_bug_reaches_server_log() -> None:
    # Исключение выходит из приложения: трассировку пишет сервер (uvicorn), клиенту она не видна.
    with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="bug")):
        client_of(app).post(STREAM, json=INCIDENT)


class LongAnswer(httpx2.SyncByteStream):
    """Ответ модели, `summary` — в 100 чанках: больше, чем буферы между генератором и клиентом.

    Запоминает потоки, в которых его читали и закрыли: в потоке event loop это остановило бы весь сервер.
    """

    def __init__(self) -> None:
        self.read = 0
        self.closed = False
        self.threads: set[int] = set()

    def __iter__(self) -> Iterator[bytes]:
        before, after = json.dumps({**MODEL_ANSWER, "summary": "|"}).split("|")
        for text in (before, *["x"] * 100, after):
            self.read += 1
            self.threads.add(threading.get_ident())
            yield sse_events([chunk(text)])

    def close(self) -> None:
        self.closed = True
        self.threads.add(threading.get_ident())


def stream_scope(spec_version: str) -> dict[str, Any]:
    """Запрос потока для прямого вызова приложения: ответ виден по частям, без буферов тестового клиента."""
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": STREAM,
        "raw_path": STREAM.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"authorization", AUTH["Authorization"].encode())],
        "client": ("client", 1),
        "server": ("server", 80),
    }


async def post_and_leave(app: FastAPI, spec_version: str) -> None:
    """Клиент читает первое событие и уходит: сервер узнаёт из `receive` (ASGI до 2.4) или из ошибки `send`."""
    body = json.dumps(INCIDENT).encode()
    requests = [{"type": "http.request", "body": body, "more_body": False}]
    left = anyio.Event()

    async def receive() -> dict[str, Any]:
        if requests:
            return requests.pop()
        await left.wait()
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        assert message.get("status", 200) == 200
        if message.get("body"):
            left.set()
            if spec_version == "2.4":
                raise OSError("client left")
            await anyio.sleep_forever()

    with anyio.fail_after(10):
        await app(stream_scope(spec_version), receive, send)


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_client_that_leaves_cancels_model_and_incident_is_still_triaged(
    spec_version: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    answer = LongAnswer()
    application = llm_app(ReplayLLM(httpx2.Response(200, headers=SSE, stream=answer)))

    # При ASGI 2.4 Starlette сам бросает ClientDisconnect — его видит сервер, а не клиент.
    try:
        anyio.run(post_and_leave, application, spec_version)
    except ExceptionGroup as error:
        assert [type(inner).__name__ for inner in error.exceptions] == ["ClientDisconnect"]

    [incident] = client_of(application).get("/incidents").json()
    assert (incident["status"], incident["triage"]["triager"]) == ("triaged", "heuristic")
    assert (answer.closed, answer.read < 20) == (True, True)
    # `anyio.run` крутит event loop в потоке теста.
    assert threading.get_ident() not in answer.threads
    assert llm_values(caplog.records, "error") == [("INFO", "llm call failed", {"error": "cancelled"})]


def test_stream_takes_nothing_but_body() -> None:
    # При `422` из-за другого параметра зависимость уже выполнена: инцидент был бы создан.
    assert "parameters" not in app.openapi()["paths"][STREAM]["post"]


def test_done_event_has_empty_notes() -> None:
    response = client_of(llm_app(FakeLLM())).post(STREAM, json=INCIDENT)

    kind, incident = parsed(response.text)[-1]
    assert (kind, incident["notes"]) == ("done", [])
