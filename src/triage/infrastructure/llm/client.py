"""`LLMTriager`: запрос к модели через OpenAI-compatible SDK, ответ — `TriageResult`."""

import os
import time
from collections.abc import Callable

import httpx2
import openai

from triage.domain.models import Incident, TriageResult, TriagerKind
from triage.domain.owners import OWNERS
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.errors import LLMConfigError, LLMUnavailableError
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


class LLMTriager:
    """Адаптер порта `Triager` на модели; `http_client` — шов для тестов."""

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

    def triage(self, incident: Incident) -> TriageResult:
        data = incident.model_dump_json(include=INCIDENT_FIELDS)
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
            # Первый чанк несёт только роль, последний с choices — только finish_reason: content у них None.
            # Фильтр по choices, а не по usage: провайдер может прислать usage и в чанке с текстом.
            # Обрыв стрима и событие ошибки в нём SDK бросает здесь, при чтении.
            text = "".join(chunk.choices[0].delta.content or "" for chunk in stream if chunk.choices)
        except openai.APIError as error:
            # Базовый APIError, а не три класса спеки: событие ошибки посреди стрима — голый APIError.
            # Тело ответа — ни в сообщении, ни в напечатанном traceback (from None).
            status = f" (HTTP {error.status_code})" if isinstance(error, openai.APIStatusError) else ""
            raise LLMUnavailableError(f"{type(error).__name__}{status}") from None
        answer = LLMTriage.model_validate_json(text)
        return TriageResult(
            incident_id=incident.id,
            **answer.model_dump(),
            assignee=OWNERS[answer.category],
            triager=TriagerKind.LLM,
        )
