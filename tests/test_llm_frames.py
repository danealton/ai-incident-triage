"""Кадр стрима — валидный JSON чужой формы (спека 06, раздел 5): `LLMContractError`, а не `AttributeError`."""

from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pydantic
import pytest
from apps import llm_triager
from llm_fakes import (
    MODEL_ANSWER,
    SSE,
    USAGE_CHUNK,
    FakeLLM,
    ReplayLLM,
    answer_response,
    chunk,
    chunks_response,
    sse_body,
    with_delta,
)
from test_llm import ANSWER, INCIDENT, UNCAUGHT

from triage.domain.events import TriageEvent
from triage.infrastructure.llm import chat
from triage.infrastructure.llm.client import LLMTriager

OK = "ok"
# Значение кадра, которого не должно быть ни в ошибке, ни в логе, ни в предупреждениях.
MARKER = MODEL_ANSWER["reasoning"]


def choice_frame(**fields: Any) -> dict[str, Any]:
    """Чанк, в первом варианте ответа которого поля `fields` заменены или добавлены."""
    item = chunk()
    return {**item, "choices": [{**item["choices"][0], **fields}]}


def without(item: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in keys}


def around(frame: Any) -> list[Any]:
    """Чужой кадр между первым чанком (роль) и последним (`finish_reason`)."""
    return [chunk(role="assistant"), frame, chunk(finish_reason="stop")]


def run(triager: LLMTriager) -> tuple[list[TriageEvent], str]:
    """События триажа и исход: `ok` или класс и текст исключения, которое адаптер не перехватил бы."""
    events: list[TriageEvent] = []
    try:
        events.extend(triager.stream(INCIDENT))
    except UNCAUGHT as error:
        return events, f"{type(error).__name__}: {error}"
    return events, OK


def outcome(triager: LLMTriager) -> str:
    return run(triager)[1]


# Формы, которые адаптер не читает или читает как сегодня: чужое значение вне читаемых полей — не ошибка.
ACCEPTED = [
    pytest.param(choice_frame(finish_reason="eos"), id="finish-reason-eos"),
    pytest.param(with_delta(chunk(), role="model"), id="role-model"),
    pytest.param(without(chunk(), "id", "model", "created"), id="no-id-model-created"),
    pytest.param({**chunk(), "service_tier": "turbo"}, id="service-tier"),
    pytest.param({**chunk(), "extra": {"a": 1}}, id="extra-field"),
    pytest.param(with_delta(chunk(), reasoning="thinking"), id="delta-reasoning"),
    pytest.param({}, id="empty"),
    pytest.param({**chunk(), "choices": None}, id="choices-null"),
    pytest.param({**chunk(), "choices": []}, id="choices-empty"),
    pytest.param(USAGE_CHUNK, id="usage-without-choices"),
    pytest.param(with_delta(chunk(), content=None), id="content-null"),
    pytest.param(with_delta(chunk(), tool_calls=None), id="tool-calls-null"),
    pytest.param({**chunk(), "usage": None}, id="usage-null"),
    # Целое, к которому значение приводится, — целое: полный `usage` SDK приводит сам, до адаптера (характеризация
    # SDK: падение после обновления `openai` — смена приведения в SDK); неполный — модель адаптера, тем же правилом.
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": True}}, id="usage-bool-full"),
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": 12.0}}, id="usage-float-full"),
    pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": "12"}}, id="usage-digits-full"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": True, "completion_tokens": 9}}, id="usage-bool-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": 12.0, "completion_tokens": 9}}, id="usage-float-partial"),
    pytest.param({**USAGE_CHUNK, "usage": {"prompt_tokens": "12", "completion_tokens": 9}}, id="usage-digits-partial"),
    # Читается только первый вариант ответа.
    pytest.param({**chunk(), "choices": [chunk()["choices"][0], {"delta": "x"}]}, id="second-choice-foreign"),
]


@pytest.mark.parametrize("phase", ["tools", "answer"])
@pytest.mark.parametrize("frame", ACCEPTED)
def test_frame_shape_the_adapter_does_not_read_passes(frame: Any, phase: str) -> None:
    if phase == "tools":
        fake = ReplayLLM(answer_response(), tools=[chunks_response(around(frame))])
    else:
        fake = ReplayLLM(chunks_response([*ANSWER[:-1], frame, ANSWER[-1]]))

    result = outcome(llm_triager(http_client=fake.client()))

    assert (result, len(fake.tool_requests), len(fake.requests)) == (OK, 1, 1)


# Чужое значение в читаемом поле: `to_dict()` / `model_dump()` кадра SDK отдали бы его в `warnings`.
@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(choice_frame(delta=MARKER), id="delta"),
        pytest.param({**chunk(), "usage": MARKER}, id="usage"),
        pytest.param({**USAGE_CHUNK, "usage": {**USAGE_CHUNK["usage"], "prompt_tokens": MARKER}}, id="prompt-tokens"),
        pytest.param(with_delta(chunk(), content={"text": MARKER}), id="content"),
    ],
)
def test_foreign_frame_value_reaches_no_warning(frame: Any, recwarn: pytest.WarningsRecorder) -> None:
    fake = ReplayLLM(chunks_response(around(frame)), answer_response())

    outcome(llm_triager(http_client=fake.client()))

    assert [str(warning.message) for warning in recwarn] == []


class WatchedStream(httpx2.SyncByteStream):
    """Ответ из чанков `items`; запоминает, закрыто ли соединение."""

    def __init__(self, items: list[Any]) -> None:
        self.closed = False
        self._items = items

    def __iter__(self) -> Iterator[bytes]:
        yield sse_body(self._items)

    def close(self) -> None:
        self.closed = True


def test_foreign_frame_closes_response() -> None:
    watched = WatchedStream([*ANSWER[:2], choice_frame(delta="x"), *ANSWER[2:]])
    fake = ReplayLLM(httpx2.Response(200, headers=SSE, stream=watched), answer_response())

    outcome(llm_triager(http_client=fake.client()))

    assert watched.closed


def raises_validation_error(*_: object, **__: object) -> str:
    pydantic.TypeAdapter(int).validate_python("not a number")
    return ""


def raises_attribute_error(*_: object, **__: object) -> str:
    raise AttributeError("bug in adapter")


# Баг нашего кода посреди чтения стрима — не ошибка контракта: вылетает как есть. Приватные имена — осознанно:
# другого шва для бага внутри чтения стрима нет.
@pytest.mark.parametrize("name", ["_draft_summary", "Delta"])
@pytest.mark.parametrize(
    ("bug", "raised"),
    [(raises_validation_error, "ValidationError"), (raises_attribute_error, "AttributeError")],
    ids=["validation-error", "attribute-error"],
)
def test_bug_while_reading_stream_is_not_a_contract_error(
    name: str, bug: Callable[..., str], raised: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat, name, bug)

    result = outcome(llm_triager(http_client=FakeLLM().client()))

    assert result.split(":")[0] == raised
