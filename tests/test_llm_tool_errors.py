"""Неверные вызовы инструментов (спека 04, раздел 4.3): ошибка — модели, триаж продолжается."""

import logging
import sys
from typing import Any

import httpx2
import pytest
from apps import llm_triager
from llm_fakes import (
    ReplayLLM,
    answer_response,
    call_part,
    calling,
    chunks_response,
    error_event_response,
    owner_call,
)
from test_llm_breaker import FAILED, OK, REJECTED, outcome, outcomes
from test_llm_tool_calls import AUTH, after_incident, output
from test_llm_tools import adapter, bodies

from triage.domain.models import Category

OWNER = "get_service_owner"
# Значение и имя ключа, придуманные моделью: значению не место в ошибке, обоим — в логах.
VALUE = "made-up-value"
KEY = "made_up_key"


def call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    """Вызов, как он стоит в истории."""
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def asks(arguments: str, *, name: str = OWNER, call_id: str = "call_a", finish_reason: str = "tool_calls") -> httpx2.Response:
    """Модель зовёт инструмент `name` с аргументами `arguments` как есть."""
    return chunks_response(calling([call_part(0, arguments, call_id=call_id, name=name)], finish_reason=finish_reason))


def histories(fake: ReplayLLM) -> list[list[tuple[Any, ...]]]:
    """Сообщения после инцидента в каждом запросе: фаза инструментов, затем ответ."""
    return [after_incident(body) for body in bodies([*fake.tool_requests, *fake.requests])]


# Похожие на настоящее имена — тоже чужие; кавычка и перевод строки не ломают JSON вывода.
UNKNOWN = [
    pytest.param("restart_service", id="unknown"),
    pytest.param("", id="empty"),
    pytest.param("Get_Service_Owner", id="other-case"),
    pytest.param(" get_service_owner", id="leading-space"),
    pytest.param("get_service_owner_v2", id="longer"),
    pytest.param('a"b\\\n', id="json-special"),
]


# Аргументы не проверить — схемы у неизвестного инструмента нет: в истории всегда `{}`.
@pytest.mark.parametrize("arguments", [AUTH, '{"cat'], ids=["valid-arguments", "broken-arguments"])
@pytest.mark.parametrize("name", UNKNOWN)
def test_unknown_tool_is_reported_to_model_and_phase_goes_on(name: str, arguments: str) -> None:
    fake = ReplayLLM(answer_response(), tools=[asks(arguments, name=name)])

    result = outcome(adapter(fake))

    history = [
        ("calls", None, [call("call_a", name, "{}")]),
        ("output", "call_a", {"error": f"unknown tool: {name}"}),
    ]
    assert (result, histories(fake)) == (OK, [[], history, history])


# Аргументы, причина остановки, ошибки `(type, loc)`.
INVALID = [
    pytest.param('{"category":"auth"', "length", [("json_invalid", [])], id="cut-by-length"),
    pytest.param("", "tool_calls", [("json_invalid", [])], id="empty"),
    pytest.param(VALUE, "tool_calls", [("json_invalid", [])], id="text"),
    pytest.param(f'["{VALUE}"]', "tool_calls", [("model_type", [])], id="array"),
    pytest.param("null", "tool_calls", [("model_type", [])], id="null"),
    pytest.param('{"category":"AUTH"}', "tool_calls", [("enum", ["category"])], id="category-in-other-case"),
    pytest.param("{}", "tool_calls", [("missing", ["category"])], id="no-category"),
    pytest.param(f'{{"category":"{VALUE}"}}', "tool_calls", [("enum", ["category"])], id="foreign-category"),
    pytest.param(f'{{"category":"auth","{KEY}":"{VALUE}"}}', "tool_calls", [("extra_forbidden", [KEY])], id="extra-field"),
    pytest.param(
        f'{{"category":"{VALUE}","{KEY}":1}}',
        "tool_calls",
        [("enum", ["category"]), ("extra_forbidden", [KEY])],
        id="two-errors",
    ),
]


@pytest.mark.parametrize(("arguments", "finish_reason", "errors"), INVALID)
def test_invalid_arguments_are_reported_without_values_and_replaced_in_history(
    arguments: str, finish_reason: str, errors: list[tuple[str, list[str]]]
) -> None:
    fake = ReplayLLM(answer_response(), tools=[asks(arguments, finish_reason=finish_reason)])

    result = outcome(adapter(fake))

    offered, *later = histories(fake) or [[]]
    assert (result, offered, len(later)) == (OK, [], 2)
    assert later[0] == later[1]
    calls, (kind, call_id, report) = later[0]
    assert (calls, kind, call_id) == (("calls", None, [call("call_a", OWNER, "{}")]), "output", "call_a")
    assert (report.keys(), report["error"]) == ({"error", "fields"}, "invalid arguments")
    # `msg` — текст pydantic: закреплено, что он есть; `input`, `ctx` и `url` модели не нужны.
    assert [(field["type"], field["loc"]) for field in report["fields"]] == errors
    assert [(field.keys(), bool(field["msg"])) for field in report["fields"]] == [({"type", "loc", "msg"}, True)] * len(errors)
    assert not [request for request in [*fake.tool_requests, *fake.requests] if VALUE in request.content.decode()]


def test_foreign_category_error_names_allowed_ones() -> None:
    fake = ReplayLLM(answer_response(), tools=[asks('{"category":"storage"}')])

    result = outcome(adapter(fake))

    assert result == OK
    [*_, (_, _, report)] = histories(fake)[-1]
    text = report["fields"][0]["msg"]
    assert [category for category in Category if f"'{category}'" not in text] == []


def test_invalid_calls_do_not_affect_valid_one_of_same_round() -> None:
    parts = [
        call_part(0, "[1]", call_id="call_bad", name=OWNER),
        call_part(1, AUTH, call_id="call_good"),
        call_part(2, AUTH, call_id="call_unknown", name="restart_service"),
    ]
    fake = ReplayLLM(answer_response(), tools=[chunks_response(calling(parts))])

    result = outcome(adapter(fake))

    assert result == OK
    calls, bad, *rest = histories(fake)[-1]
    assert (calls, bad[:2], bad[2]["error"], rest) == (
        (
            "calls",
            None,
            [call("call_bad", OWNER, "{}"), call("call_good", OWNER, AUTH), call("call_unknown", "restart_service", "{}")],
        ),
        ("output", "call_bad"),
        "invalid arguments",
        [output("call_good", "oncall-auth"), ("output", "call_unknown", {"error": "unknown tool: restart_service"})],
    )


def test_model_corrects_call_in_next_round() -> None:
    fake = ReplayLLM(answer_response(), tools=[asks("[1]", call_id="call_1"), asks(AUTH, call_id="call_2")])

    result = outcome(adapter(fake))

    assert (result, len(fake.tool_requests)) == (OK, 3)
    first, report, *corrected = histories(fake)[-1]
    assert (first, report[2]["error"], corrected) == (
        ("calls", None, [call("call_1", OWNER, "{}")]),
        "invalid arguments",
        [("calls", None, [call("call_2", OWNER, AUTH)]), output("call_2", "oncall-auth")],
    )


def test_invalid_calls_spend_rounds_and_answer_is_still_given() -> None:
    # Четвёртый ответ с вызовом — лишний: неверные вызовы раундов не добавляют.
    tools = [asks("[1]", call_id="call_1"), asks(AUTH, name="x", call_id="call_2"), asks("", call_id="call_3")]
    fake = ReplayLLM(answer_response(), tools=[*tools, owner_call("call_4", "auth")])

    result = outcome(adapter(fake))

    reported = [(call_id, report["error"]) for kind, call_id, report in histories(fake)[-1] if kind == "output"]
    assert (result, len(fake.tool_requests), len(fake.requests), reported) == (
        OK,
        3,
        1,
        [("call_1", "invalid arguments"), ("call_2", "unknown tool: x"), ("call_3", "invalid arguments")],
    )


@pytest.mark.parametrize("name", [OWNER, "restart_service"], ids=["invalid-arguments", "unknown-tool"])
def test_invalid_call_neither_counts_as_failure_nor_resets_series(name: str) -> None:
    # Триаж 2: неверные вызовы во всех раундах, затем отказ ответа — один отказ. Посчитан и вызов — закрыт уже
    # триаж 3; обнулена серия — пропущен триаж 4.
    tools = [error_event_response(), *(asks("[1]", name=name) for _ in range(3)), error_event_response()]
    # Лишние ответы — чтобы неверный счёт краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(error_event_response(), *(answer_response() for _ in range(2)), tools=tools)

    assert (outcomes(adapter(fake), 4), len(fake.tool_requests)) == ([FAILED, FAILED, FAILED, REJECTED], 5)


def test_logs_carry_nothing_of_invalid_calls(caplog: pytest.LogCaptureFixture) -> None:
    # Третий вызов — вывод длиннее 2000 символов (раздел 4.3).
    tools = [asks(f'{{"category":"{VALUE}","{KEY}":1}}'), *(asks(AUTH, name=name) for name in ("restart_service", "x" * 3000))]
    fake = ReplayLLM(answer_response(), tools=tools)

    with caplog.at_level(logging.DEBUG):
        result = outcome(llm_triager(http_client=fake.client()))

    # Все поля записи, в том числе `args`, `exc_info` и `extra`: трекер хранит их отдельно от текста.
    lines = [f"{record.getMessage()} {record.__dict__!r}" for record in caplog.records]
    secrets = (VALUE, KEY, "restart_service", "xxxx", "unknown tool", "invalid arguments")
    assert (result, [text for text in secrets if any(text in line for line in lines)]) == (OK, [])


class ActiveExceptions(logging.Handler):
    """Запоминает исключение, активное в момент записи, — его увидел бы трекер ошибок."""

    def __init__(self, active: list[BaseException | None]) -> None:
        super().__init__()
        self._active = active

    def emit(self, record: logging.LogRecord) -> None:
        self._active.append(sys.exception())


@pytest.mark.parametrize("name", [OWNER, "restart_service"], ids=["invalid-arguments", "unknown-tool"])
def test_requests_and_logs_after_invalid_call_see_no_active_exception(
    name: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `ValidationError` хранит аргументы модели: запрос или запись внутри `except` отдали бы их трекеру.
    active: list[BaseException | None] = []
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(logging.getLogger(), "handlers", [*logging.getLogger().handlers, ActiveExceptions(active)])
    fake = ReplayLLM(
        answer_response(),
        tools=[asks("[1]", name=name)],
        on_tool_request={2: lambda: active.append(sys.exception())},
        on_request={1: lambda: active.append(sys.exception())},
    )

    result = outcome(adapter(fake))

    # Не меньше двух запросов и трёх записей `triage.llm`.
    assert (result, len(active) >= 5, [error for error in active if error is not None]) == (OK, True, [])
