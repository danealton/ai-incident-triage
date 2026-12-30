"""`ChatAgentModel`: ход агента — моделью; вызов модели — `ChatModel`."""

import json
from collections.abc import Sequence

from openai.types.chat import (
    ChatCompletionFunctionToolParam,
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
)
from pydantic_core import from_json

from triage.domain.agent import (
    AgentMessage,
    AssistantMessage,
    LLMReply,
    SystemMessage,
    ToolCall,
    ToolSpec,
    UserMessage,
)
from triage.infrastructure.llm.chat import ChatModel


class ChatAgentModel:
    """Адаптер порта `LLMPort` на модели, на один запуск; `chat` — готовый, breaker — в нём.

    `incident_id` — только для записи `triage.llm`.
    """

    def __init__(self, chat: ChatModel, incident_id: str) -> None:
        self._chat = chat
        self._subject = f"incident_id={incident_id}"

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        """Следующий ход модели; `tools` непуст. Повтора нет."""
        history = [_message(message) for message in messages]
        functions = [_function(tool) for tool in tools]
        reply = self._chat.turn(self._subject, history, "phase=agent step=1", functions)
        return LLMReply(
            content=reply.content,
            tool_calls=[_call(call) for call in reply.tool_calls],
            total_tokens=0,
        )


def _message(message: AgentMessage) -> ChatCompletionMessageParam:
    match message:
        case SystemMessage():
            return {"role": "system", "content": message.content}
        case UserMessage():
            return {"role": "user", "content": message.content}
        case AssistantMessage():
            return {
                "role": "assistant",
                "content": message.content,
                "tool_calls": [
                    {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": _json(call.arguments)}}
                    for call in message.tool_calls
                ],
            }
        case _:
            return {"role": "tool", "tool_call_id": message.call_id, "content": message.content}


def _function(tool: ToolSpec) -> ChatCompletionFunctionToolParam:
    """Без `is_destructive`: остановка перед мутацией — правило кода, а не подсказка модели."""
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description, "parameters": tool.parameters},
    }


def _call(call: ChatCompletionMessageFunctionToolCallParam) -> ToolCall:
    """Вызов с разобранными аргументами."""
    function = call["function"]
    return ToolCall(id=call["id"], name=function["name"], arguments=from_json(function["arguments"]))


def _json(value: object) -> str:
    return json.dumps(
        value,
        # Кириллица с экранированием заняла бы шесть символов на букву.
        ensure_ascii=False,  # pragma: no mutate — None ложно, как False
    )
