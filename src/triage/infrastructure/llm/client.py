"""`LLMTriager`: запрос к модели через OpenAI-compatible SDK, ответ — `TriageResult`."""

import json
import logging
import os
import time
from collections.abc import Callable

import httpx2
import openai
from openai.types import CompletionUsage

from triage.domain.models import Incident, TriageResult, TriagerKind
from triage.domain.owners import OWNERS
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.breaker import CircuitBreaker
from triage.infrastructure.llm.errors import (
    LLMConfigError,
    LLMContractError,
    LLMUnavailableError,
)
from triage.infrastructure.llm.schemas import LLMTriage

# Без явного ключа SDK взял бы OPENAI_API_KEY: чужой ключ ушёл бы на наш base_url.
NO_KEY = "not-set"
CONNECT_TIMEOUT_SECONDS = 5
# Решение спеки, а не умолчание SDK: три попытки на повторяемый отказ.
MAX_RETRIES = 2
# Поля инцидента для модели; id и created_at ей не нужны.
INCIDENT_FIELDS = {"title", "description", "source", "severity"}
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

# Имя из спеки (раздел 2.3), а не __name__: по нему записи вызовов модели находят в логе.
logger = logging.getLogger("triage.llm")


class LLMTriager:
    """Адаптер порта `Triager` на модели; `http_client` и `clock` — швы для тестов."""

    def __init__(
        self,
        settings: Settings,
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
        self._clock = clock
        self._breaker = CircuitBreaker(clock)

    def triage(self, incident: Incident) -> TriageResult:
        if not self._breaker.allow():
            logger.info("llm call rejected incident_id=%s model=%s error=%s", incident.id, self._model, CIRCUIT_OPEN)
            raise LLMUnavailableError(CIRCUIT_OPEN)
        data = incident.model_dump_json(include=INCIDENT_FIELDS)
        start = self._clock()
        # Сообщение ошибки битого кадра, а не флаг: у флага `False` → `None` — эквивалентный мутант.
        frame_error: str | None = None
        try:
            stream = self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": f"<incident>{data}</incident>"}],
                max_tokens=self._max_tokens,
                temperature=0,
                # None ушёл бы в тело как null: облачной модели без reasoning параметр не нужен.
                reasoning_effort=openai.omit if self._reasoning_effort is None else self._reasoning_effort,
                stream=True,
                # Без опции Ollama не шлёт usage в стриме; с ней — отдельным последним чанком без choices.
                stream_options={"include_usage": True},
            )
            parts: list[str] = []
            refusals: list[str] = []
            finish_reason: str | None = None
            usage: CompletionUsage | None = None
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
        except openai.APIError as error:
            # Базовый APIError, а не три класса спеки: событие ошибки посреди стрима — голый APIError.
            # Тело ответа — ни в сообщении, ни в напечатанном traceback (from None).
            status = f" (HTTP {error.status_code})" if isinstance(error, openai.APIStatusError) else ""
            message = f"{type(error).__name__}{status}"
            self._breaker.failed()
            logger.info(
                "llm call failed incident_id=%s model=%s error=%s latency_ms=%d",
                incident.id,
                self._model,
                message,
                self._elapsed_ms(start),
            )
            raise LLMUnavailableError(message) from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Без raise здесь: исключение SDK хранит сам кадр (`.doc`, `.object`) — в цепочку нашего оно не попадёт.
            frame_error = BROKEN_FRAME
        # Стрим не дочитан — не ответ; не openai.APIError — не отказ: breaker не меняется (спека 04, раздел 2.4).
        if frame_error is not None:
            logger.info(
                "llm call failed incident_id=%s model=%s error=%s latency_ms=%d",
                incident.id,
                self._model,
                frame_error,
                self._elapsed_ms(start),
            )
            raise LLMContractError(frame_error)
        # Провайдер ответил: ответ не по схеме — ошибка контракта, а не отказ (спека 04, раздел 2.4).
        self._breaker.succeeded()
        # Значения провайдера — через %r: SDK стрим не валидирует, перевод строки подделал бы запись.
        # Запись — до проверок и разбора ответа: вызов модели удался, даже если ответ нарушает контракт.
        logger.info(
            "llm call incident_id=%s model=%s finish_reason=%r latency_ms=%d input_tokens=%r output_tokens=%r",
            incident.id,
            self._model,
            finish_reason,
            self._elapsed_ms(start),
            None if usage is None else usage.prompt_tokens,
            None if usage is None else usage.completion_tokens,
        )
        # До разбора: обрезанный или отклонённый ответ — не повод для validation retry.
        if "".join(refusals):
            raise LLMContractError(REFUSAL)
        if finish_reason in STOPPED:
            raise LLMContractError(STOPPED[finish_reason])
        answer = LLMTriage.model_validate_json("".join(parts))
        return TriageResult(
            incident_id=incident.id,
            **answer.model_dump(),
            assignee=OWNERS[answer.category],
            triager=TriagerKind.LLM,
        )

    def _elapsed_ms(self, start: float) -> int:
        """Миллисекунды от `start`: с ретраями и паузами SDK, до конца чтения стрима или отказа."""
        return round((self._clock() - start) * 1000)
