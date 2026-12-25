"""`LLMTriager`: триаж моделью — фаза инструментов, ответ по схеме, `TriageResult`; вызов модели — `ChatModel`."""

from collections.abc import Generator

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
from triage.infrastructure.llm.chat import ChatModel
from triage.infrastructure.llm.prompt import SYSTEM_PROMPT, incident_message
from triage.infrastructure.llm.schemas import LLMTriage
from triage.infrastructure.llm.tools import TOOLS, public_name, run_tool

# Запросы фазы инструментов (спека 04, раздел 4.2): вызовы последнего исполняются, следующего запроса нет.
ROUNDS = (1, 2, 3)
# Structured output (спека 04, раздел 3.1): схема `LLMTriage` в strict-режиме на каждой попытке; общий словарь
# модуля — SDK его не меняет.
RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {"name": "triage", "strict": True, "schema": LLMTriage.model_json_schema()},
}


class LLMTriager:
    """Адаптер порта `Triager` на модели; `chat` — готовый, breaker — в нём."""

    def __init__(self, chat: ChatModel, repository: IncidentRepository) -> None:
        self._chat = chat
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
        """Ответ модели по схеме `LLMTriage` — результат триажа."""

        def parse(content: str) -> LLMTriage:
            return LLMTriage.model_validate_json(content, context={"declared": incident.severity})

        def accept(answer: LLMTriage) -> TriageResult:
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

        return (yield from self._chat.answer(_subject(incident), messages, RESPONSE_FORMAT, parse, accept))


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
