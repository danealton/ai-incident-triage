"""Circuit breaker LLM-адаптера через порт `Triager` на поддельных часах (спека 04, раздел 2.4)."""

import json
import logging
from collections.abc import Callable
from typing import Any

import httpx2
import pydantic
import pytest
from apps import ExplicitSettings, llm_triager
from fakes import result_of
from fastapi.testclient import TestClient
from llm_fakes import (
    BROKEN_FRAME,
    INVALID_UTF8_FRAME,
    FailingLLM,
    Failure,
    FakeClock,
    ReplayLLM,
    answer_response,
    broken_frame_response,
    bug,
    chunks_response,
    error_event_response,
    refused,
    stopped,
)
from llm_records import llm_values
from test_app import INCIDENT as NEW_INCIDENT
from test_llm import INCIDENT

from triage.domain.models import Incident, TriagerKind
from triage.infrastructure.llm.client import LLMTriager
from triage.infrastructure.llm.errors import LLMContractError, LLMUnavailableError
from triage.main import create_app

# Исходы вызова `triage`: отказ провайдера — строка LLMUnavailableError (событие ошибки — "APIError"),
# нарушение контракта — класс и строка LLMContractError, баг — имя класса исключения.
OK = "ok"
FAILED = "APIError"
REJECTED = "circuit open"
INVALID = "ValidationError"
BUG = "RuntimeError"
REFUSED = "LLMContractError: refusal"
LENGTH = "LLMContractError: finish_reason length"
CONTENT_FILTER = "LLMContractError: finish_reason content_filter"
BROKEN = "LLMContractError: broken stream frame"
INVALID_ANSWER = "LLMContractError: invalid answer"


def outcome(triager: LLMTriager, incident: Incident = INCIDENT) -> str:
    """Исход одного вызова; `pytest.fail` фейка (лишний запрос) — BaseException, проходит наружу."""
    try:
        result_of(triager, incident)
    except LLMUnavailableError as error:
        return str(error)
    except LLMContractError as error:
        return f"LLMContractError: {error}"
    except pydantic.ValidationError:
        return INVALID
    # Битый SSE-кадр вылетает из SDK как JSONDecodeError / UnicodeDecodeError: исход — имя класса, а не падение теста.
    except (RuntimeError, json.JSONDecodeError, UnicodeDecodeError) as error:
        return type(error).__name__
    return OK


def outcomes(triager: LLMTriager, count: int) -> list[str]:
    return [outcome(triager) for _ in range(count)]


def failures(count: int) -> list[httpx2.Response]:
    """Отказы событием ошибки: по одному запросу на вызов, без ретраев SDK."""
    return [error_event_response() for _ in range(count)]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def adapter(fake: ReplayLLM | FailingLLM, clock: FakeClock) -> LLMTriager:
    return llm_triager(http_client=fake.client(), clock=clock)


# Вид отказа и запросов на вызов: 503 и ConnectError SDK повторяет (3), остальные — нет (1).
KINDS = [
    pytest.param(503, "InternalServerError (HTTP 503)", 3, id="503"),
    pytest.param(httpx2.ConnectError, "APIConnectionError", 3, id="connect"),
    pytest.param("error-event", "APIError", 1, id="error-event"),
    pytest.param(401, "AuthenticationError (HTTP 401)", 1, id="401"),
    # Чанки ответа, затем обрыв: успех вызова — только дочитанный стрим, а не первый чанк.
    pytest.param("midstream-drop", "APIConnectionError", 1, id="midstream-drop"),
]


@pytest.mark.parametrize(("failure", "error", "per_call"), KINDS)
def test_third_failure_in_a_row_rejects_next_call_without_request(
    failure: Failure, error: str, per_call: int, clock: FakeClock, failing_llm: type[FailingLLM]
) -> None:
    # Отказ с ретраями SDK — один отказ breaker'а, а не три.
    fake = failing_llm(failure)

    assert (outcomes(adapter(fake, clock), 4), len(fake.requests)) == ([error] * 3 + [REJECTED], 3 * per_call)


def test_success_resets_failures_in_a_row(clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(2), answer_response(), *failures(3))

    assert outcomes(adapter(fake, clock), 7) == [FAILED, FAILED, OK, FAILED, FAILED, FAILED, REJECTED]


# Ответы на один вызов, нарушающие контракт: не по схеме дважды (с validation retry), отказ модели, остановка.
CONTRACT_ANSWERS = [
    pytest.param(lambda: [answer_response("not json"), answer_response("not json")], INVALID_ANSWER, id="off-schema"),
    pytest.param(lambda: [chunks_response(refused())], REFUSED, id="refusal"),
    pytest.param(lambda: [chunks_response(stopped("length"))], LENGTH, id="length"),
    pytest.param(lambda: [chunks_response(stopped("content_filter"))], CONTENT_FILTER, id="content-filter"),
]


@pytest.mark.parametrize(("answers", "contract"), CONTRACT_ANSWERS)
def test_answer_breaking_contract_is_an_answer_and_resets_failures(
    answers: Callable[[], list[httpx2.Response]], contract: str, clock: FakeClock
) -> None:
    # Ошибка контракта — модель отвечает (спека 2.4): серия отказов обнуляется.
    fake = ReplayLLM(*failures(2), *answers(), *failures(3))

    assert outcomes(adapter(fake, clock), 7) == [FAILED, FAILED, contract, FAILED, FAILED, FAILED, REJECTED]


def test_off_schema_answer_resets_failures_even_if_retry_fails(clock: FakeClock) -> None:
    # succeeded() / failed() — на каждый запрос (P8): ответ попытки 1 обнулил серию, отказ попытки 2 — первый в ней.
    fake = ReplayLLM(*failures(2), answer_response("not json"), error_event_response(), *failures(2))

    assert outcomes(adapter(fake, clock), 6) == [FAILED] * 5 + [REJECTED]


def test_bug_neither_counts_nor_resets_failures(clock: FakeClock) -> None:
    # Баг (не openai.APIError) — ни отказ провайдера, ни ответ: серия не меняется (решение цикла 5).
    # Баг — в обработчике транспорта, до стрима; баг посреди чтения стрима закрепляют тесты битого кадра.
    fake = ReplayLLM(*failures(2), answer_response(), error_event_response(), on_request={3: bug})

    assert outcomes(adapter(fake, clock), 5) == [FAILED, FAILED, BUG, FAILED, REJECTED]


# Битый кадр — не openai.APIError: серию не продолжает (решение цикла 4a2).
@pytest.mark.parametrize("frame", [BROKEN_FRAME, INVALID_UTF8_FRAME], ids=["broken-json", "invalid-utf8"])
def test_broken_frame_is_not_a_provider_failure(frame: bytes, clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(2), broken_frame_response(frame=frame), answer_response())

    assert outcomes(adapter(fake, clock), 4) == [FAILED, FAILED, BROKEN, OK]


# Кадр после отказа модели: отказ был бы ответом и обнулил серию, но стрим не дочитан — ответа нет.
NOT_ANSWERS = [
    pytest.param([], BROKEN_FRAME, id="first"),
    pytest.param(refused()[:-1], BROKEN_FRAME, id="after-refusal"),
    pytest.param([], INVALID_UTF8_FRAME, id="invalid-utf8"),
]


@pytest.mark.parametrize(("items", "frame"), NOT_ANSWERS)
def test_broken_frame_is_not_an_answer(items: list[dict[str, Any]], frame: bytes, clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(2), broken_frame_response(items, frame), *failures(2))

    assert outcomes(adapter(fake, clock), 5) == [FAILED, FAILED, BROKEN, FAILED, REJECTED]


def test_lets_probe_through_exactly_thirty_seconds_after_opening(clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(3), answer_response())
    triager = adapter(fake, clock)
    opened = outcomes(triager, 3)

    clock.now = 30.999
    before = outcome(triager)
    clock.now = 31.0

    assert (opened, before, outcome(triager)) == ([FAILED] * 3, REJECTED, OK)


def test_counts_thirty_seconds_from_end_of_third_failure(clock: FakeClock, failing_llm: type[FailingLLM]) -> None:
    # Каждый вызов идёт 15 с (3 запроса по 5 с): третий кончается при t = 46, а начался при t = 31.
    fake = failing_llm(503, clock=clock, seconds=5)
    triager = adapter(fake, clock)
    outcomes(triager, 3)

    clock.now = 75.999
    before = (outcome(triager), len(fake.requests))
    clock.now = 76.0
    outcome(triager)

    assert (before, len(fake.requests)) == ((REJECTED, 9), 12)


def test_successful_probe_closes_breaker(clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(3), answer_response(), *failures(3))
    triager = adapter(fake, clock)
    opened = outcomes(triager, 4)
    clock.now = 31.0

    assert (opened, outcomes(triager, 5)) == ([FAILED] * 3 + [REJECTED], [OK, FAILED, FAILED, FAILED, REJECTED])


def test_failed_probe_rejects_for_thirty_seconds_from_its_end(
    clock: FakeClock, failing_llm: type[FailingLLM]
) -> None:
    # Вызов идёт 15 с: три отказа — до t = 46 (открыт до 76); проба с t = 76 падает при t = 91.
    fake = failing_llm(503, clock=clock, seconds=5)
    triager = adapter(fake, clock)
    outcomes(triager, 3)
    clock.now = 76.0
    outcome(triager)

    clock.now = 106.001
    before = (outcome(triager), len(fake.requests))
    clock.now = 121.0
    outcome(triager)

    assert (before, len(fake.requests)) == ((REJECTED, 12), 15)


def nested(triager: Callable[[], LLMTriager], seen: list[str], count: int = 1) -> Callable[[], None]:
    """Вложенные вызовы на том же адаптере, пока внешний вызов в полёте; исходы — в `seen`."""
    return lambda: seen.extend(outcome(triager()) for _ in range(count))


def test_rejects_other_calls_while_probe_is_in_flight(clock: FakeClock) -> None:
    seen: list[str] = []
    fake = ReplayLLM(
        *failures(3), answer_response(), answer_response(), on_request={4: nested(lambda: triager, seen)}
    )
    triager = adapter(fake, clock)
    outcomes(triager, 3)
    # Позже конца паузы (31): аренда — от момента пробы, а не от прошлого конца паузы.
    clock.now = 100.0

    assert (outcomes(triager, 2), seen) == ([OK, OK], [REJECTED])


def test_probe_that_hits_a_bug_does_not_lock_breaker(clock: FakeClock) -> None:
    # Заготовка запроса 4 снимается до бага: при промахе хука проба дала бы OK.
    fake = ReplayLLM(*failures(3), answer_response(), answer_response(), on_request={4: bug})
    triager = adapter(fake, clock)
    outcomes(triager, 3)
    # Проба позже конца паузы (31): аренда — 30 с от момента пробы.
    clock.now = 100.0
    probe = outcomes(triager, 2)
    clock.now = 129.999
    before = outcome(triager)
    clock.now = 130.0

    assert (probe, before, outcome(triager)) == ([BUG, REJECTED], REJECTED, OK)


def test_rejections_do_not_extend_open_period(clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(3), answer_response())
    triager = adapter(fake, clock)
    outcomes(triager, 3)
    seen = []
    for now in (11.0, 21.0, 31.0):
        clock.now = now
        seen.append(outcome(triager))

    assert seen == [REJECTED, REJECTED, OK]


def test_probe_answer_off_schema_closes_breaker(clock: FakeClock) -> None:
    fake = ReplayLLM(*failures(3), answer_response("not json"), answer_response("not json"), *failures(3))
    triager = adapter(fake, clock)
    outcomes(triager, 3)
    clock.now = 31.0

    assert outcomes(triager, 5) == [INVALID_ANSWER, FAILED, FAILED, FAILED, REJECTED]


def test_late_success_of_call_started_before_opening_closes_breaker(clock: FakeClock) -> None:
    # Вызов A в полёте; за это время три отказа открывают breaker; A успешен — провайдер отвечает.
    seen: list[str] = []
    fake = ReplayLLM(
        answer_response(), *failures(3), answer_response(), on_request={1: nested(lambda: triager, seen, 4)}
    )
    triager = adapter(fake, clock)

    assert (outcomes(triager, 2), seen) == ([OK, OK], [FAILED, FAILED, FAILED, REJECTED])


def test_calls_already_in_flight_reach_provider_before_breaker_opens(clock: FakeClock) -> None:
    # Документирует ограничение: breaker не отменяет вызовы в полёте — все N доходят до провайдера
    # (здесь по одному запросу; с ретраями SDK — до 3N запросов).
    seen: list[str] = []
    fake = ReplayLLM(
        *failures(4),
        on_request={k: nested(lambda: triager, seen) for k in (1, 2, 3)},
    )
    triager = adapter(fake, clock)

    assert (outcomes(triager, 2), seen, len(fake.requests)) == ([FAILED, REJECTED], [FAILED] * 3, 4)


def test_logs_rejected_call_without_model_call(clock: FakeClock, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="triage.llm")
    outcomes(adapter(ReplayLLM(*failures(3)), clock), 4)

    # Отказы — по значениям, отказ breaker'а — точной строкой (формат записи `rejected`).
    # До него — три триажа по две записи: фаза инструментов и отказ ответа.
    rejected = [r.getMessage() for r in caplog.records if r.name == "triage.llm"][6:]
    assert (llm_values(caplog.records, "error"), rejected) == (
        [*[("INFO", "llm call failed", {"error": "APIError"})] * 3, ("INFO", "llm call rejected", {"error": "circuit open"})],
        ["llm call rejected incident_id=inc-7f3a9c model=qwen3:8b error=circuit open"],
    )


def test_each_adapter_has_its_own_breaker(clock: FakeClock) -> None:
    first = adapter(ReplayLLM(*failures(3)), clock)
    opened = outcomes(first, 4)

    assert (opened, outcome(adapter(ReplayLLM(answer_response()), clock))) == ([FAILED] * 3 + [REJECTED], OK)


def test_app_requests_share_breaker(failing_llm: type[FailingLLM]) -> None:
    # Часы настоящие: шва часов у create_app нет, четыре запроса укладываются в миллисекунды.
    llm = failing_llm("error-event")
    client = TestClient(create_app(ExplicitSettings(triager=TriagerKind.LLM), llm_http_client=llm.client()))

    responses = [client.post("/incidents", json=NEW_INCIDENT) for _ in range(4)]

    assert ([(r.status_code, r.json()["triage"]["triager"]) for r in responses], len(llm.requests)) == (
        [(201, "heuristic")] * 4,
        3,
    )
