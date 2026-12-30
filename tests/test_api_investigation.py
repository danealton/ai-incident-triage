"""Расследование по HTTP (спека 07, раздел 5): запуск, результат, одобрение."""

import json
import logging
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import httpx2
import pytest
from fakes import ACME
from fastapi.testclient import TestClient
from investigation_app import (
    PLAN,
    approve,
    bearer,
    created,
    incident_of,
    investigate,
    notes,
    result_of_run,
    search_then_answer,
    search_then_note,
    step_of,
    tool_call,
)
from knowledge_app import Provider, knowledge_app
from leaks import leaked_parts
from llm_fakes import BODY_MARKER, answer_response, error_event_response

from triage.domain.models import Incident, IncidentStatus
from triage.infrastructure.llm.prompt import INVESTIGATION_PROMPT
from triage.infrastructure.memory import InMemoryIncidentRepository

JSON = "application/json"
NO_APPROVAL = (
    "approval not found: it was already used, replaced by a newer run or created by a key with other services; "
    "check the notes of the incident"
)


class Repository(InMemoryIncidentRepository):
    """`error` — отказ записи."""

    def __init__(self) -> None:
        super().__init__()
        self.error: Exception | None = None

    def save(self, incident: Incident) -> None:
        if self.error:
            raise self.error
        super().save(incident)


@pytest.fixture
def provider() -> Provider:
    fake = Provider()
    fake.agent = search_then_note
    return fake


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch) -> Repository:
    """Хранилище приложения."""
    own = Repository()
    monkeypatch.setattr("triage.main.InMemoryIncidentRepository", lambda: own)
    return own


@pytest.fixture
def client(tmp_path: Path, provider: Provider, repository: Repository) -> Iterator[TestClient]:
    """Один клиент на тест: у одновременных запросов общий цикл событий и пул потоков, как в проде."""
    with TestClient(knowledge_app(tmp_path, provider), raise_server_exceptions=False) as running:
        yield running


def answer(response: httpx2.Response) -> tuple[int, Any]:
    return response.status_code, response.json()


def detail(text: str) -> dict[str, str]:
    return {"detail": text}


def turns(provider: Provider) -> list[Any]:
    """Тела запросов агента к модели."""
    return [body for kind, body in provider.calls if kind == "tools"]


def shown_to_model(provider: Provider) -> str:
    """Вывод инструментов последнего запроса к модели."""
    return "".join(message["content"] for message in turns(provider)[-1]["messages"] if message["role"] == "tool")


def test_run_answers_with_plan_to_approve(client: TestClient) -> None:
    incident_id = created(client)

    response = investigate(client, incident_id)

    body = response.json()
    assert (response.status_code, response.headers["content-type"]) == (200, JSON)
    assert body == {
        "stop_reason": "awaiting_approval",
        "answer": None,
        "step_count": 2,
        "total_tokens": 54,
        "tool_calls": [{"name": "search_knowledge_base", "arguments": {"query": "ERR_POOL_429"}, "ok": True}],
        "approval": {
            "id": body["approval"]["id"],
            "tool": "add_incident_note",
            "arguments": {"incident_id": incident_id, "note": PLAN},
        },
    }
    assert notes(client, incident_id) == []


def test_run_without_plan_answers_with_text(client: TestClient, provider: Provider) -> None:
    provider.agent = search_then_answer

    body = investigate(client, created(client)).json()

    assert (body["stop_reason"], body["answer"], body["approval"]) == ("completed", "Not enough evidence.", None)


def test_model_gets_investigation_prompt_and_this_incident(client: TestClient, provider: Provider) -> None:
    created(client, title="Other")
    incident_id = created(client, title="Queue stuck")

    investigate(client, incident_id)

    system, user = turns(provider)[0]["messages"]
    assert system == {"role": "system", "content": INVESTIGATION_PROMPT}
    incident = json.loads(user["content"].removeprefix("<incident>").removesuffix("</incident>"))
    assert (incident["id"], incident["title"]) == (incident_id, "Queue stuck")


def test_records_of_model_name_incident(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    incident_id = created(client)
    caplog.set_level(logging.INFO)

    investigate(client, incident_id)

    records = [record.getMessage() for record in caplog.records if record.name == "triage.llm"]
    assert [f"incident_id={incident_id}" in text for text in records if "phase=agent" in text] == [True, True]


@pytest.mark.parametrize(
    ("key", "documents"),
    [("acme-db", {"pool#intro"}), ("acme-two", {"pool#intro", "proxy#intro"}), ("globex-db", {"lines#intro"})],
)
def test_agent_sees_only_documents_of_key(client: TestClient, provider: Provider, key: str, documents: set[str]) -> None:
    investigate(client, created(client, key), key)

    known = {"pool#intro", "proxy#intro", "queue#intro", "lines#intro"}
    assert {name for name in known if name in shown_to_model(provider)} == documents


def test_keys_of_one_application_see_their_own(client: TestClient, provider: Provider) -> None:
    provider.agent = search_then_answer
    incident_id = created(client)
    seen = []

    for key in ("acme-db", "acme-all", "acme-db"):
        investigate(client, incident_id, key)
        seen.append("proxy#intro" in shown_to_model(provider))

    assert seen == [False, True, False]


def test_simultaneous_runs_see_their_own(client: TestClient, provider: Provider) -> None:
    keys = ("acme-db", "globex-db")
    incidents = {key: created(client, key, title=key) for key in keys}
    meeting = Barrier(2)
    shown: dict[str, str] = {}

    def agent(body: Any) -> httpx2.Response:
        if step_of(body) == 0:
            meeting.wait(5)
        else:
            shown[incident_of(body)["title"]] = body["messages"][-1]["content"]
        return search_then_answer(body)

    provider.agent = agent
    with ThreadPoolExecutor(2) as pool:
        codes = [response.status_code for response in pool.map(lambda key: investigate(client, incidents[key], key), keys)]

    assert codes == [200, 200]
    assert {key: ("pool#intro" in text, "lines#intro" in text) for key, text in shown.items()} == {
        "acme-db": (True, False),
        "globex-db": (False, True),
    }


def test_agent_sees_only_incidents_of_tenant(client: TestClient, provider: Provider) -> None:
    created(client, "globex-all", title="Checkout foreign-marker")
    created(client, title="Checkout own-marker")
    provider.agent = lambda body: tool_call("search_incidents", query="checkout") if len(turns(provider)) == 1 else search_then_answer(body)

    investigate(client, created(client))

    shown = shown_to_model(provider)
    assert ("own-marker" in shown, "foreign-marker" in shown) == (True, False)


def test_missing_and_foreign_incident_is_not_investigated(client: TestClient, provider: Provider) -> None:
    foreign = created(client, "globex-all")

    answers = [answer(investigate(client, incident_id)) for incident_id in ("missing", foreign)]

    assert answers == [(404, detail("incident not found"))] * 2
    assert provider.calls == []


def test_key_without_knowledge_base_is_refused_first(client: TestClient, provider: Provider) -> None:
    own = created(client, "acme-none")

    answers = [answer(investigate(client, incident_id, "acme-none")) for incident_id in (own, "missing")]

    assert answers == [(403, detail("service is not allowed"))] * 2
    assert provider.calls == []


@pytest.mark.parametrize("status", [IncidentStatus.TRIAGING, IncidentStatus.RESOLVED])
def test_incident_without_triage_is_conflict(
    client: TestClient, provider: Provider, repository: Repository, status: IncidentStatus
) -> None:
    repository.save(Incident(id="raw", tenant=ACME, title="t", description="d", status=status))

    assert answer(investigate(client, "raw")) == (409, detail("triage is not finished"))
    assert provider.calls == []


def embeddings_down(provider: Provider, _root: Path) -> None:
    provider.embedding = lambda: httpx2.Response(500, json={"error": "Secret-Body"})


def index_gone(_provider: Provider, root: Path) -> None:
    shutil.rmtree(root / "index")


def model_down(provider: Provider, _root: Path) -> None:
    provider.agent = lambda _body: error_event_response()


def bad_plan(provider: Provider, _root: Path) -> None:
    provider.agent = lambda _body: tool_call("add_incident_note", incident_id="Secret-Id", note="Secret-Note")


type Break = Callable[[Provider, Path], None]


@pytest.mark.parametrize(
    ("broken", "advice", "logged"),
    [
        (model_down, "model is unavailable, try again later", "LLMUnavailableError: APIError"),
        (bad_plan, "model is unavailable, try again later", "ModelError: proposed call cannot be executed"),
        (
            embeddings_down,
            "embedding model is unavailable, try again later",
            "ToolUnavailableError: embedding model is unavailable, try again later",
        ),
        (
            index_gone,
            "knowledge base index is unavailable, check the index (make index)",
            "ToolUnavailableError: knowledge base index is unavailable, check the index (make index)",
        ),
    ],
)
def test_failure_says_what_to_do(
    client: TestClient,
    provider: Provider,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    broken: Break,
    advice: str,
    logged: str,
) -> None:
    incident_id = created(client)
    investigate(client, incident_id)
    before = result_of_run(client, incident_id).json()
    broken(provider, tmp_path)
    caplog.clear()
    asked = len(turns(provider))

    response = investigate(client, incident_id)

    assert answer(response) == (503, detail(advice))
    records = [(record.levelno, record.getMessage()) for record in caplog.records if record.name == "triage.main"]
    assert records == [(logging.WARNING, f"investigation failed: {logged}")]
    # Повторный запуск — новая плата за модель: решает человек.
    assert len(turns(provider)) == asked + 1
    assert result_of_run(client, incident_id).json() == before


def break_index(root: Path) -> None:
    """Индекс, который открывается, но не читается: баг, а не «недоступен»."""
    for path in (root / "index").rglob("*"):
        if path.is_file():
            with sqlite3.connect(path) as database:
                names = [name for (name,) in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
                assert "chunks" in names
                database.execute("ALTER TABLE chunks RENAME TO chunks_gone")
            database.close()


def test_bug_in_tool_is_internal_error(client: TestClient, tmp_path: Path) -> None:
    incident_id = created(client)
    break_index(tmp_path)

    assert investigate(client, incident_id).status_code == 500
    assert result_of_run(client, incident_id).status_code == 404


def test_result_is_read_again(client: TestClient) -> None:
    incident_id = created(client)

    response = investigate(client, incident_id)

    assert answer(result_of_run(client, incident_id)) == (200, response.json())


def test_result_of_other_key_is_not_found(client: TestClient) -> None:
    incident_id = created(client)
    empty = created(client)
    investigate(client, incident_id, "acme-db")

    answers = [answer(result_of_run(client, incident_id, key)) for key in ("acme-all", "acme-two", "acme-none", "globex-db")]
    answers += [answer(result_of_run(client, asked, "acme-db")) for asked in (empty, "missing")]

    assert answers == [(404, detail("investigation not found: run it with this key first"))] * 6


def planned(client: TestClient, incident_id: str, key: str = "acme-all") -> str:
    approval_id: str = investigate(client, incident_id, key).json()["approval"]["id"]
    return approval_id


def test_approval_answers_with_noted_incident(client: TestClient) -> None:
    incident_id = created(client)
    approval_id = planned(client, incident_id)

    response = approve(client, approval_id)

    assert answer(response) == (200, client.get(f"/incidents/{incident_id}", headers=bearer("acme-all")).json())
    assert [note["text"] for note in response.json()["notes"]] == [PLAN]
    result = result_of_run(client, incident_id).json()
    assert (result["stop_reason"], result["approval"]) == ("awaiting_approval", None)


def test_every_missing_approval_is_answered_the_same(client: TestClient) -> None:
    incident_id = created(client)
    used = planned(client, incident_id)
    approve(client, used)
    replaced, live = planned(client, incident_id), planned(client, incident_id)

    answers = [answer(approve(client, approval_id)) for approval_id in ("missing", used, replaced)]
    answers += [answer(approve(client, live, key)) for key in ("globex-all", "acme-db", "acme-none")]

    assert answers == [(404, detail(NO_APPROVAL))] * 6
    assert notes(client, incident_id) == [PLAN]


def test_refusal_of_tool_is_conflict(client: TestClient, repository: Repository) -> None:
    incident_id = created(client)
    approval_id = planned(client, incident_id)
    stored = repository.get(ACME, incident_id)
    assert stored is not None
    repository.save(stored.model_copy(update={"triage": None}))

    assert answer(approve(client, approval_id)) == (409, detail("triage is not finished, a note cannot be added yet"))
    assert approve(client, approval_id).status_code == 404


def test_bug_while_saving_note_is_internal_error(client: TestClient, repository: Repository) -> None:
    incident_id = created(client)
    approval_id = planned(client, incident_id)
    repository.error = RuntimeError("Secret-Bug")

    assert approve(client, approval_id).status_code == 500

    repository.error = None
    assert approve(client, approval_id).status_code == 404
    assert result_of_run(client, incident_id).json()["approval"] is None


def test_simultaneous_approvals_save_one_note(client: TestClient) -> None:
    incident_id = created(client)
    approval_id = planned(client, incident_id)

    with ThreadPoolExecutor(8) as pool:
        codes = [response.status_code for response in pool.map(lambda _: approve(client, approval_id), range(8))]

    assert sorted(codes) == [200, *[404] * 7]
    assert notes(client, incident_id) == [PLAN]


def test_more_runs_than_threads_finish(client: TestClient, provider: Provider) -> None:
    """40 — предел потоков `anyio`: все они заняты запусками, а инструментам нужны ещё."""
    incident_ids = [created(client) for _ in range(45)]
    meeting = Barrier(40)

    def together(body: Any) -> httpx2.Response:
        if len(turns(provider)) <= 40 and len(body["messages"]) == 2:
            meeting.wait(20)
        return search_then_note(body)

    provider.agent = together

    with ThreadPoolExecutor(45) as pool:
        runs = [pool.submit(investigate, client, incident_id) for incident_id in incident_ids]
        bodies = [run.result(30).json() for run in runs]

    assert [body["approval"]["arguments"]["incident_id"] for body in bodies] == incident_ids


def test_breaker_is_shared_with_question_and_triage(tmp_path: Path) -> None:
    provider = Provider()
    with TestClient(knowledge_app(tmp_path, provider, triager="llm")) as client:
        incident_id = created(client)
        provider.agent = lambda _body: error_event_response()
        for _ in range(3):
            investigate(client, incident_id)
        asked = len(provider.calls)

        question = client.post("/knowledge/ask", json={"question": "ERR_POOL_429?"}, headers=bearer("acme-all"))
        created(client)

    assert question.status_code == 503
    # Вопрос дошёл до эмбеддингов: у них своего breaker'а нет. Триаж к модели не ходил.
    assert [kind for kind, _ in provider.calls[asked:]] == ["embed"]


MARKERS = ("acme-all", "Secret-Title", "Secret-Query", "Secret-Plan", "Secret-Tool", "Secret-Argument", "Secret-Answer", "Secret-Body", "Secret-Id", "Secret-Note", "ERR_POOL_429")


def secret_turns(body: Any) -> httpx2.Response:
    match step_of(body):
        case 0:
            return tool_call("search_knowledge_base", query="Secret-Query")
        case 1:
            return tool_call("Secret-Tool", field="Secret-Argument")
        case _:
            return tool_call("add_incident_note", incident_id=incident_of(body)["id"], note="Secret-Plan")


def test_run_and_approval_log_no_content(
    client: TestClient, provider: Provider, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    provider.agent = secret_turns
    incident_id = created(client, title="Secret-Title")
    caplog.set_level(1)

    approval_id = planned(client, incident_id)
    codes = [approve(client, approval_id).status_code for _ in range(2)]

    assert codes == [200, 404]
    assert caplog.records
    assert leaked_parts(MARKERS, "", caplog, capfd) == []


def secret_answer(provider: Provider, _root: Path) -> None:
    provider.agent = lambda _body: answer_response("Secret-Answer", include_usage=True)


@pytest.mark.parametrize("broken", [secret_answer, model_down, bad_plan, embeddings_down, index_gone])
def test_other_ends_of_run_log_no_content(
    client: TestClient,
    provider: Provider,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    broken: Break,
) -> None:
    provider.agent = secret_turns
    incident_id = created(client, title="Secret-Title")
    broken(provider, tmp_path)
    caplog.set_level(1)

    investigate(client, incident_id)

    assert caplog.records
    assert leaked_parts((*MARKERS, BODY_MARKER), "", caplog, capfd) == []


def chain(error: BaseException | None) -> str:
    """Исключение с полями и всеми причинами: так его покажет лог сервера."""
    shown = ""
    while error:
        shown += repr(error) + repr(vars(error))
        error = error.__cause__ or error.__context__
    return shown


@pytest.mark.parametrize("while_running", [True, False], ids=["run", "approval"])
def test_bug_shows_no_content(
    client: TestClient,
    provider: Provider,
    repository: Repository,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    while_running: bool,
) -> None:
    provider.agent = secret_turns
    incident_id = created(client, title="Secret-Title")
    if while_running:
        paths = [f"/incidents/{incident_id}/investigate"] * 2
        break_index(tmp_path)
    else:
        paths = [f"/approvals/{planned(client, asked)}" for asked in (incident_id, created(client, title="Secret-Title"))]
        repository.error = RuntimeError("Secret-Bug")
    caplog.set_level(1)

    response = client.post(paths[0], headers=bearer("acme-all"))
    # Сервер пишет исключение в свой лог целиком.
    with pytest.raises(Exception) as raised:
        TestClient(client.app).post(paths[1], headers=bearer("acme-all"))

    assert (response.status_code, response.text) == (500, "Internal Server Error")
    assert leaked_parts((*MARKERS, "Secret-Bug"), chain(raised.value), caplog, capfd) == []


def test_conflicts_log_no_content(
    client: TestClient,
    provider: Provider,
    repository: Repository,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    provider.agent = secret_turns
    incident_id = created(client, title="Secret-Title")
    approval_id = planned(client, incident_id)
    stored = repository.get(ACME, incident_id)
    assert stored is not None
    repository.save(stored.model_copy(update={"triage": None}))
    caplog.set_level(1)

    codes = [approve(client, approval_id).status_code, investigate(client, incident_id).status_code]

    assert codes == [409, 409]
    assert leaked_parts(MARKERS, "", caplog, capfd) == []
