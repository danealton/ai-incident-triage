"""Фаза инструментов перед ответом (спека 04, раздел 4): запрос с `tools`, отказы, записи `triage.llm`."""

import json
import logging
import re
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from apps import llm_triager
from fakes import result_of
from llm_fakes import (
    MODEL_ANSWER,
    USAGE_CHUNK,
    FakeClock,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    calling,
    chunk,
    chunks_response,
    error_event_response,
    refused,
    status_response,
    stopped,
    streamed,
    timed_response,
)
from test_llm import INCIDENT
from test_llm_breaker import BROKEN, FAILED, OK, REJECTED, outcome, outcomes

from triage.domain.models import Category
from triage.domain.ports import IncidentRepository
from triage.infrastructure.llm.client import LLMTriager


def adapter(fake: ReplayLLM, repository: IncidentRepository | None = None) -> LLMTriager:
    return llm_triager(http_client=fake.client(), repository=repository)


def bodies(requests: list[httpx2.Request]) -> list[dict[str, Any]]:
    return [json.loads(request.content) for request in requests]


def records(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Тексты записей `triage.llm` обеих фаз по порядку."""
    return [record.getMessage() for record in caplog.records if record.name == "triage.llm"]


def without(body: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in body.items() if name != key}


def test_tools_are_offered_once_before_answer_and_never_with_schema() -> None:
    # С `response_format` модель инструмент не вызывает (проверка до спеки): у каждой фазы — своё.
    order: list[int] = []
    fake = ReplayLLM(answer_response(), on_request={1: lambda: order.append(len(fake.tool_requests))})

    result = outcome(adapter(fake))

    assert (result, order, len(fake.tool_requests), len(fake.requests)) == (OK, [1], 1, 1)
    [offer], [answer] = bodies(fake.tool_requests), bodies(fake.requests)
    own = {"tools", "response_format"}
    assert (own & offer.keys(), own & answer.keys()) == ({"tools"}, {"response_format"})
    # Остальное — те же модель, лимиты и сообщения: текст фазы инструментов в запрос ответа не идёт.
    assert without(offer, "tools") == without(answer, "response_format")


def enum_of(schema: dict[str, Any], name: str) -> list[str] | None:
    """Значения enum свойства: на месте или по ссылке в `$defs` (так их отдаёт pydantic)."""
    prop = schema["properties"][name]
    target = schema.get("$defs", {}).get(prop.get("$ref", "").removeprefix("#/$defs/"), prop)
    values: list[str] | None = target.get("enum")
    return values


def test_offered_tools_take_only_category_from_enum() -> None:
    fake = ReplayLLM(answer_response())

    outcome(adapter(fake))

    tools = (bodies(fake.tool_requests) or [{}])[0].get("tools", [])
    # Прочие поля функции (`strict`) тест не закрепляет: аргументы проверит код.
    named = [(tool["type"], tool["function"]["name"], bool(tool["function"].get("description"))) for tool in tools]
    parameters = [tool["function"]["parameters"] for tool in tools]
    categories = [enum_of(schema, "category") for schema in parameters]
    limits = [(list(s["properties"]), s.get("required"), s.get("additionalProperties")) for s in parameters]
    # Docstring модели аргументов pydantic кладёт в `description` схемы: пояснение для разработчика ушло бы модели.
    leaked = [schema["description"] for schema in parameters if "description" in schema]
    assert (named, categories, limits, leaked) == (
        [("function", "get_service_owner", True), ("function", "lookup_recent_incidents", True)],
        [list(Category)] * 2,
        [(["category"], ["category"], False)] * 2,
        [],
    )


# Ответ фазы инструментов без вызовов: текст отбрасывается, каким бы он ни был, — ответ даёт следующая фаза.
DISCARDED = [
    pytest.param(lambda: answer_response(json.dumps({**MODEL_ANSWER, "summary": "From tools phase"})), id="valid-answer"),
    pytest.param(lambda: chunks_response([]), id="empty-stream"),
    pytest.param(lambda: chunks_response(refused()), id="refusal"),
    pytest.param(lambda: chunks_response(stopped("length")), id="length"),
    pytest.param(lambda: chunks_response([chunk(finish_reason="content_filter")]), id="content-filter"),
    # Обещаны `finish_reason`, но в дельтах их нет.
    pytest.param(lambda: chunks_response(calling()), id="promised-calls"),
]


@pytest.mark.parametrize("reply", DISCARDED)
def test_reply_without_calls_is_discarded_and_answer_phase_gives_result(reply: Callable[[], httpx2.Response]) -> None:
    fake = ReplayLLM(answer_response(), tools=[reply()])

    result = result_of(adapter(fake), INCIDENT)

    roles = [[message["role"] for message in body["messages"]] for body in bodies(fake.requests)]
    assert (result.summary, len(fake.tool_requests), roles) == (MODEL_ANSWER["summary"], 1, [["system", "user"]])


# Отказ провайдера и недочитанный стрим в фазе инструментов: ошибка триажа, запроса ответа нет.
FAILURES = [
    pytest.param(error_event_response, FAILED, id="error-event"),
    pytest.param(lambda: status_response(400), "BadRequestError (HTTP 400)", id="400"),
    pytest.param(broken_frame_response, BROKEN, id="broken-frame"),
]


@pytest.mark.parametrize(("reply", "error"), FAILURES)
def test_failure_in_tools_phase_ends_triage_without_answer_request(
    reply: Callable[[], httpx2.Response], error: str
) -> None:
    fake = ReplayLLM(answer_response(), tools=[reply()])

    assert (outcome(adapter(fake)), len(fake.tool_requests), len(fake.requests)) == (error, 1, 0)


def test_validation_retry_does_not_offer_tools_again() -> None:
    fake = ReplayLLM(answer_response("not json"), answer_response())

    assert (outcome(adapter(fake)), len(fake.tool_requests), len(fake.requests)) == (OK, 1, 2)


def test_failures_of_both_phases_make_one_series_for_breaker() -> None:
    # Отказы: инструменты, ответ (после успешной фазы инструментов), инструменты. Успех фазы серию не обнуляет.
    tools = [error_event_response(), answer_response("no lookups"), error_event_response()]
    # Лишние ответы — чтобы неверный счёт краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(error_event_response(), *(answer_response() for _ in range(3)), tools=tools)

    # Открытый breaker не пускает и фазу инструментов: запросов с `tools` — три.
    assert (outcomes(adapter(fake), 4), len(fake.tool_requests), len(fake.requests)) == (
        [FAILED, FAILED, FAILED, REJECTED],
        3,
        1,
    )


# Битый кадр и необычный конец фазы инструментов серию не меняют (спека 2.4): до них два отказа.
NOT_COUNTED = [
    pytest.param(broken_frame_response, [FAILED, FAILED, BROKEN, FAILED, REJECTED], id="broken-frame"),
    # Фаза окончена, третьим отказом становится ответ.
    pytest.param(
        lambda: chunks_response(stopped("length")), [FAILED, FAILED, FAILED, REJECTED, REJECTED], id="length"
    ),
]


@pytest.mark.parametrize(("third", "series"), NOT_COUNTED)
def test_tools_phase_without_provider_failure_keeps_breaker_series(
    third: Callable[[], httpx2.Response], series: list[str]
) -> None:
    tools = [error_event_response(), error_event_response(), third(), error_event_response()]
    # Лишние ответы — чтобы неверный счёт краснел на утверждении, а не на «нет ответа» фейка.
    fake = ReplayLLM(error_event_response(), *(answer_response() for _ in range(4)), tools=tools)

    assert outcomes(adapter(fake), 5) == series


def test_logs_tools_phase_with_its_own_round_latency_and_tokens(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    clock = FakeClock()
    fake = ReplayLLM(
        timed_response(streamed(json.dumps(MODEL_ANSWER)), clock, 1.0),
        tools=[timed_response([*stopped("length"), USAGE_CHUNK], clock, 2.5)],
    )

    result_of(llm_triager(http_client=fake.client(), clock=clock), INCIDENT)

    call = "llm call incident_id=inc-7f3a9c model=qwen3:8b"
    assert records(caplog) == [
        f"{call} phase=tools round=1 finish_reason='length' latency_ms=2500 input_tokens=18 output_tokens=9",
        f"{call} phase=answer attempt=1 finish_reason='stop' latency_ms=1000 input_tokens=None output_tokens=None",
    ]


def test_logs_failed_answer_with_its_own_phase_after_tools_phase(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    fake = ReplayLLM(error_event_response())

    result = outcome(llm_triager(http_client=fake.client(), clock=FakeClock()))

    _, failed = [*records(caplog), ""][:2]
    assert (result, failed) == (
        FAILED,
        "llm call failed incident_id=inc-7f3a9c model=qwen3:8b phase=answer attempt=1 error=APIError latency_ms=0",
    )


def test_logs_tools_phase_once_when_answer_is_retried(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    fake = ReplayLLM(answer_response("not json"), answer_response())

    outcome(adapter(fake))

    steps = [re.findall(r"phase=\w+ \w+=\d+", record) for record in records(caplog)]
    assert steps == [["phase=tools round=1"], ["phase=answer attempt=1"], ["phase=answer attempt=2"]]
