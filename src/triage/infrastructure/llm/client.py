"""`LLMTriager`: триаж моделью — фаза инструментов, ответ по схеме, `TriageResult`; вызов модели — `ChatModel`."""

import time
from collections.abc import Callable, Generator

import httpx2
import pydantic
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionToolMessageParam,
)
from openai.types.shared_params import ResponseFormatJSONSchema

from triage.domain.events import ToolFinished, ToolStarted, TriageEvent
from triage.domain.models import Incident, Tenant, TriageResult, TriagerKind
from triage.domain.owners import OWNERS
from triage.domain.ports import IncidentRepository
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.errors import LLMContractError
from triage.infrastructure.llm.prompt import SYSTEM_PROMPT, incident_message
from triage.infrastructure.llm.schemas import LLMTriage
from triage.infrastructure.llm.tools import TOOLS, public_name, run_tool

# Ответ, который повтор не исправит (спека 04, раздел 3.3); в сообщении — наш литерал, а не текст модели
# или значение провайдера.
REFUSAL = "refusal"
STOPPED: dict[str | None, str] = {"length": "finish_reason length", "content_filter": "finish_reason content_filter"}
# Ответ не по схеме и после validation retry (спека 04, раздел 3.3); текст ошибок — в запросе модели, не в сообщении.
INVALID_ANSWER = "invalid answer"
# Попытки structured output (спека 04, раздел 3.3): ответ и один validation retry; номер — в записи `triage.llm`.
ATTEMPTS = (1, 2)
# Запросы фазы инструментов (спека 04, раздел 4.2): вызовы последнего исполняются, следующего запроса нет.
ROUNDS = (1, 2, 3)
# Structured output (спека 04, раздел 3.1): схема `LLMTriage` в strict-режиме на каждой попытке; общий словарь
# модуля — SDK его не меняет.
RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {"name": "triage", "strict": True, "schema": LLMTriage.model_json_schema()},
}


class LLMTriager:
    """Адаптер порта `Triager` на модели; `http_client` и `clock` — швы для тестов."""

    def __init__(
        self,
        settings: Settings,
        repository: IncidentRepository,
        http_client: httpx2.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._chat = ChatModel(settings, http_client, clock)
        self._repository = repository

    def stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]:
        self._chat.admit(_subject(incident))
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
            reply = yield from self._chat.request(
                _subject(incident), messages, f"phase=tools round={number}", tools=TOOLS
            )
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
            reply = yield from self._chat.request(
                _subject(incident), messages, f"phase=answer attempt={attempt}", response_format=RESPONSE_FORMAT
            )
            # Провайдер ответил: ответ не по схеме — ошибка контракта, а не отказ (спека 04, раздел 2.4).
            self._chat.succeeded()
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


def _subject(incident: Incident) -> str:
    """Идентификатор вызова для записи `triage.llm`."""
    return f"incident_id={incident.id}"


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
