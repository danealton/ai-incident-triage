"""`LLMTriager`: запрос к модели через OpenAI-compatible SDK, ответ — `TriageResult`."""

import json
import logging
import os
import time
from collections.abc import Callable, Generator
from typing import NamedTuple

import httpx2
import openai
import pydantic
from openai.types import CompletionUsage
from openai.types.chat import (
    ChatCompletionChunk,
    ChatCompletionFunctionToolParam,
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionToolMessageParam,
)
from openai.types.chat.chat_completion_chunk import ChoiceDeltaToolCall
from openai.types.shared_params import ResponseFormatJSONSchema
from pydantic_core import from_json

from triage.domain.events import Delta, ToolFinished, ToolStarted, TriageEvent
from triage.domain.models import Incident, Tenant, TriageResult, TriagerKind
from triage.domain.owners import OWNERS
from triage.domain.ports import IncidentRepository
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.breaker import CircuitBreaker
from triage.infrastructure.llm.errors import (
    LLMConfigError,
    LLMContractError,
    LLMUnavailableError,
)
from triage.infrastructure.llm.prompt import SYSTEM_PROMPT, incident_message
from triage.infrastructure.llm.schemas import LLMTriage
from triage.infrastructure.llm.tools import TOOLS, public_name, run_tool

# Без явного ключа SDK взял бы OPENAI_API_KEY: чужой ключ ушёл бы на наш base_url.
NO_KEY = "not-set"
CONNECT_TIMEOUT_SECONDS = 5
# Решение спеки, а не умолчание SDK: три попытки на повторяемый отказ.
MAX_RETRIES = 2
# Переменные, которыми SDK сам меняет запрос на наш base_url (журнал спеки 2026-12-16):
# заголовки и Authorization в обход Settings. Остальные OPENAI_* запрос не меняют —
# инвентаризация в tests/test_llm.py.
FOREIGN_SDK_ENV = ("OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")
# Сообщение отказа без вызова модели: breaker открыт (спека 04, раздел 2.4).
CIRCUIT_OPEN = "circuit open"
# Ответ, который повтор не исправит (спека 04, раздел 3.3); в сообщении — наш литерал, а не текст модели
# или значение провайдера.
REFUSAL = "refusal"
STOPPED: dict[str | None, str] = {"length": "finish_reason length", "content_filter": "finish_reason content_filter"}
# Кадр стрима, который не декодируется (спека 04, раздел 3.3): нарушение протокола, повтор не исправит.
BROKEN_FRAME = "broken stream frame"
# Ответ не по схеме и после validation retry (спека 04, раздел 3.3); текст ошибок — в запросе модели, не в сообщении.
INVALID_ANSWER = "invalid answer"
# Вызов модели прерван закрытием потока — клиент ушёл (спека 04, раздел 2.3).
CANCELLED = "cancelled"
# Попытки structured output (спека 04, раздел 3.3): ответ и один validation retry; номер — в записи `triage.llm`.
ATTEMPTS = (1, 2)
# Запросы фазы инструментов (спека 04, раздел 4.2): вызовы последнего исполняются, следующего запроса нет.
ROUNDS = (1, 2, 3)
# Константа, а не литерал: регистр имени кодека неразличим — эквивалентные мутанты `"UTF-16"`.
UTF_16 = "utf-16"
# Structured output (спека 04, раздел 3.1): схема `LLMTriage` в strict-режиме на каждой попытке; общий словарь
# модуля — SDK его не меняет.
RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {"name": "triage", "strict": True, "schema": LLMTriage.model_json_schema()},
}

# Имя из спеки (раздел 2.3), а не __name__: по нему записи вызовов модели находят в логе.
logger = logging.getLogger("triage.llm")


class Reply(NamedTuple):
    """Дочитанный стрим: склеенные `content`, `refusal` и вызовы инструментов, `finish_reason` и `usage`."""

    content: str
    refusal: str
    finish_reason: str | None
    usage: CompletionUsage | None
    tool_calls: list[ChatCompletionMessageFunctionToolCallParam]


class LLMTriager:
    """Адаптер порта `Triager` на модели; `http_client` и `clock` — швы для тестов."""

    def __init__(
        self,
        settings: Settings,
        repository: IncidentRepository,
        http_client: httpx2.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # Чтение окружения — не настройка, а защита от чужой: SDK прочтёт эти переменные сам.
        # Пустое значение тоже: SDK проверяет `is not None`. Значения в ошибку не идут.
        present = [name for name in FOREIGN_SDK_ENV if name in os.environ]
        if present:
            raise LLMConfigError(
                f"unset {', '.join(present)}: the LLM adapter takes settings only from TRIAGE_* variables"
            )
        key = settings.llm_api_key
        self._client = openai.OpenAI(
            base_url=str(settings.llm_base_url),
            api_key=NO_KEY if key is None else key.get_secret_value(),
            timeout=httpx2.Timeout(settings.llm_timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS),
            max_retries=MAX_RETRIES,
            http_client=http_client,
        )
        self._model = settings.llm_model
        self._max_tokens = settings.llm_max_tokens
        self._reasoning_effort = settings.llm_reasoning_effort
        self._repository = repository
        self._clock = clock
        self._breaker = CircuitBreaker(clock)

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        if not self._breaker.allow():
            logger.info("llm call rejected incident_id=%s model=%s error=%s", incident.id, self._model, CIRCUIT_OPEN)
            raise LLMUnavailableError(CIRCUIT_OPEN)
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": incident_message(incident)},
        ]
        return (yield from self._answer(incident, (yield from self._look_up(incident, messages))))

    def _look_up(
        self, incident: Incident, messages: list[ChatCompletionMessageParam]
    ) -> Generator[TriageEvent, None, list[ChatCompletionMessageParam]]:
        """История для ответа: сообщения триажа, вызовы модели и вывод инструментов.

        Без `response_format`: с ним модель инструменты не вызывает. Текст фазы — не ответ, проверять в нём нечего;
        успех здесь серию отказов breaker'а не обнуляет: иначе он не открылся бы, когда падает только ответ.
        """
        for number in ROUNDS:
            reply = yield from self._request(incident, messages, f"phase=tools round={number}", tools=TOOLS)
            # По вызовам, а не по `finish_reason`: его значение — дело провайдера.
            if not reply.tool_calls:
                break
            messages = [*messages, *(yield from _executed(reply.tool_calls, incident.tenant, self._repository))]
        return messages

    def _answer(
        self, incident: Incident, messages: list[ChatCompletionMessageParam]
    ) -> Generator[TriageEvent, None, TriageResult]:
        """Ответ модели по схеме `LLMTriage`, не больше одного validation retry."""
        for attempt in ATTEMPTS:
            reply = yield from self._request(
                incident, messages, f"phase=answer attempt={attempt}", response_format=RESPONSE_FORMAT
            )
            # Провайдер ответил: ответ не по схеме — ошибка контракта, а не отказ (спека 04, раздел 2.4).
            self._breaker.succeeded()
            # До разбора: обрезанный или отклонённый ответ — не повод для validation retry.
            if reply.refusal:
                raise LLMContractError(REFUSAL)
            if reply.finish_reason in STOPPED:
                raise LLMContractError(STOPPED[reply.finish_reason])
            # В `except` — только текст ошибок без `input` (в `loc` бывает имя ключа из ответа — текст идёт только
            # модели); повтор и `raise` — вне блока: иначе в `__context__` ошибки и в `sys.exc_info()` записи
            # попытки 2 была бы ValidationError с ответом.
            try:
                answer = LLMTriage.model_validate_json(reply.content, context={"declared": incident.severity})
            except pydantic.ValidationError as invalid:
                feedback = invalid.json(include_input=False, include_url=False)
            else:
                return TriageResult(
                    incident_id=incident.id,
                    severity=answer.severity,
                    category=answer.category,
                    summary=answer.summary,
                    suggested_actions=answer.suggested_actions,
                    confidence=answer.confidence,
                    assignee=OWNERS[answer.category],
                    triager=TriagerKind.LLM,
                )
            messages = [
                *messages,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": feedback},
            ]
        raise LLMContractError(INVALID_ANSWER)

    def _request(
        self,
        incident: Incident,
        messages: list[ChatCompletionMessageParam],
        step: str,
        *,
        tools: list[ChatCompletionFunctionToolParam] | openai.Omit = openai.omit,
        response_format: ResponseFormatJSONSchema | openai.Omit = openai.omit,
    ) -> Generator[TriageEvent, None, Reply]:
        """Один вызов модели с записью `triage.llm`; отказ провайдера и битый кадр — ошибка адаптера.

        Закрытие генератора отменяет вызов: соединение закрыто, в записи `cancelled`.

        `step` — фаза и номер вызова в ней, как они идут в запись.
        """
        start = self._clock()
        # Ошибка адаптера создаётся в `except`, а записывается и поднимается после `try`: исключение SDK хранит
        # тело ответа (`.body`, `.response`) или кадр (`.doc`, `.object`), а `raise` и запись внутри `except` отдали
        # бы его трекеру ошибок (`__context__`, текущее исключение). Имя не `error`: `except … as error` его удаляет.
        adapter_error: LLMUnavailableError | LLMContractError | None = None
        try:
            stream = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                max_tokens=self._max_tokens,
                temperature=0,
                # None ушёл бы в тело как null: облачной модели без reasoning параметр не нужен.
                reasoning_effort=openai.omit if self._reasoning_effort is None else self._reasoning_effort,
                tools=tools,
                response_format=response_format,
                stream=True,
                # Без опции Ollama не шлёт usage в стриме; с ней — отдельным последним чанком без choices.
                stream_options={"include_usage": True},
            )
            # `with`: при закрытии потока SDK сам соединение не закрывает — провайдер генерировал бы в пустоту.
            with stream:
                # Текст фазы инструментов — не ответ: клиенту его не показываем.
                reply = yield from self._read_stream(stream, shows_summary=tools is openai.omit)
        except openai.APIError as error:
            # Базовый APIError, а не три класса спеки: событие ошибки посреди стрима — голый APIError.
            # В сообщении — класс и код, без тела ответа.
            status = f" (HTTP {error.status_code})" if isinstance(error, openai.APIStatusError) else ""
            adapter_error = LLMUnavailableError(f"{type(error).__name__}{status}")
            self._breaker.failed()
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Стрим не дочитан — не ответ; не openai.APIError — не отказ: breaker не меняется (спека 04, раздел 2.4).
            adapter_error = LLMContractError(BROKEN_FRAME)
        except GeneratorExit:
            # Запись — здесь: после `try` закрытый генератор не продолжится. Отказа нет — breaker не меняется.
            self._log_failed(incident, step, CANCELLED, start)
            raise
        if adapter_error is not None:
            self._log_failed(incident, step, adapter_error, start)
            raise adapter_error
        # Значения провайдера — через %r: SDK стрим не валидирует, перевод строки подделал бы запись.
        # Запись — до проверок и разбора ответа: вызов модели удался, даже если ответ нарушает контракт.
        logger.info(
            "llm call incident_id=%s model=%s %s finish_reason=%r latency_ms=%d input_tokens=%r output_tokens=%r",
            incident.id,
            self._model,
            step,
            reply.finish_reason,
            self._elapsed_ms(start),
            None if reply.usage is None else reply.usage.prompt_tokens,
            None if reply.usage is None else reply.usage.completion_tokens,
        )
        return reply

    def _read_stream(
        self, stream: openai.Stream[ChatCompletionChunk], *, shows_summary: bool
    ) -> Generator[TriageEvent, None, Reply]:
        """Стрим до конца, чанки склеены; с `shows_summary` — части `summary` по мере генерации."""
        shown = 0
        parts: list[str] = []
        refusals: list[str] = []
        finish_reason: str | None = None
        usage: CompletionUsage | None = None
        calls: dict[int, ChatCompletionMessageFunctionToolCallParam] = {}
        # Обрыв стрима, событие ошибки в нём и битый кадр SDK бросает здесь, при чтении.
        for chunk in stream:
            # usage и finish_reason — последнего чанка (с choices — для finish_reason): так их шлют
            # Ollama и OpenAI; последний ненулевой тестом не отличить (журнал, цикл 4a2).
            usage = chunk.usage
            # Фильтр по choices, а не по usage: провайдер может прислать usage и в чанке с текстом.
            # Первый чанк несёт только роль, последний с choices — только finish_reason: content у них None.
            if chunk.choices:
                parts.append(chunk.choices[0].delta.content or "")
                refusals.append(chunk.choices[0].delta.refusal or "")
                finish_reason = chunk.choices[0].finish_reason
                for part in chunk.choices[0].delta.tool_calls or ():
                    _add_part(calls, part)
            draft = _draft_summary("".join(parts)) if shows_summary else ""
            if len(draft) > shown:
                yield Delta(text=draft[shown:])
                shown = len(draft)
        tool_calls = [_well_formed_call(call) for call in calls.values()]
        return Reply(_well_formed("".join(parts)), "".join(refusals), finish_reason, usage, tool_calls)

    def _log_failed(self, incident: Incident, step: str, error: Exception | str, start: float) -> None:
        logger.info(
            "llm call failed incident_id=%s model=%s %s error=%s latency_ms=%d",
            incident.id,
            self._model,
            step,
            error,
            self._elapsed_ms(start),
        )

    def _elapsed_ms(self, start: float) -> int:
        """Миллисекунды от `start`: с ретраями и паузами SDK, до конца чтения стрима, отказа или отмены, вместе с ожиданием потребителя событий."""
        return round((self._clock() - start) * 1000)


def _draft_summary(content: str) -> str:
    """`summary` из начала JSON ответа; пустая строка, если его ещё нет или его не достать."""
    try:
        answer = from_json(_well_formed(content), allow_partial="trailing-strings")
    except ValueError:
        return ""
    summary = answer.get("summary") if isinstance(answer, dict) else None
    return summary if isinstance(summary, str) else ""


def _well_formed(text: str) -> str:
    """Текст, который кодируется в UTF-8: пара суррогатов — один символ, одиночный — U+FFFD.

    Только после склейки: пару провайдер режет между чанками.
    """
    return text.encode(UTF_16, "surrogatepass").decode(UTF_16, "replace")


def _well_formed_call(call: ChatCompletionMessageFunctionToolCallParam) -> ChatCompletionMessageFunctionToolCallParam:
    function = call["function"]
    return {
        **call,
        "id": _well_formed(call["id"]),
        "function": {"name": _well_formed(function["name"]), "arguments": _well_formed(function["arguments"])},
    }


def _executed(
    calls: list[ChatCompletionMessageFunctionToolCallParam], tenant: Tenant, repository: IncidentRepository
) -> Generator[TriageEvent, None, list[ChatCompletionMessageParam]]:
    """Вызовы раунда и вывод на каждый — сообщения истории; вокруг исполнения — события."""
    history: list[ChatCompletionMessageFunctionToolCallParam] = []
    outputs: list[ChatCompletionToolMessageParam] = []
    for call in calls:
        name = call["function"]["name"]
        shown = public_name(name)
        yield ToolStarted(name=shown)
        run = run_tool(name, call["function"]["arguments"], tenant, repository)
        yield ToolFinished(name=shown, ok=run.ok)
        history.append({**call, "function": {"name": name, "arguments": run.arguments}})
        outputs.append({"role": "tool", "tool_call_id": call["id"], "content": run.output})
    return [{"role": "assistant", "tool_calls": history}, *outputs]


def _add_part(calls: dict[int, ChatCompletionMessageFunctionToolCallParam], part: ChoiceDeltaToolCall) -> None:
    """Часть вызова — к вызову с тем же `index`: OpenAI режет `arguments`, `id` и `name` шлёт один раз."""
    call = calls.setdefault(part.index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    call["id"] += part.id or ""
    if part.function is not None:
        call["function"]["name"] += part.function.name or ""
        call["function"]["arguments"] += part.function.arguments or ""
