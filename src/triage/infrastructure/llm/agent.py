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
from triage.infrastructure.llm.errors import LLMContractError

# Аргументы, которых нельзя ни исполнить, ни показать человеку (спека 07, раздел 4); текста модели в сообщении нет.
INVALID_ARGUMENTS = "invalid tool arguments"
# Ни вызовов, ни текста: без проверки сбой провайдера выглядел бы законченным расследованием.
EMPTY_ANSWER = "empty answer"


class ChatAgentModel:
    """Адаптер порта `LLMPort` на модели, на один запуск; `chat` — готовый, breaker — в нём.

    `incident_id` — только для записи `triage.llm`.
    """

    def __init__(self, chat: ChatModel, incident_id: str) -> None:
        self._chat = chat
        self._subject = f"incident_id={incident_id}"

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        """Следующий ход модели; `tools` непуст. Повтора нет."""
        self._chat.admit(self._subject)
        history = [_message(message) for message in messages]
        functions = [_function(tool) for tool in tools]
        step = 1 + sum(isinstance(message, AssistantMessage) for message in messages)
        reply = self._chat.turn(self._subject, history, f"phase=agent step={step}", functions)
        calls = [_call(call) for call in reply.tool_calls]
        if not calls and not reply.content.strip():
            raise LLMContractError(EMPTY_ANSWER)
        # Нет поля — верхняя оценка: байтов не меньше, чем токенов.
        prompt = reply.usage.prompt_tokens if reply.usage else None
        completion = reply.usage.completion_tokens if reply.usage else None
        return LLMReply(
            content=reply.content,
            tool_calls=calls,
            total_tokens=(len(_json([history, functions]).encode()) if prompt is None else prompt)
            + (self._chat.max_tokens if completion is None else completion),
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
    """Вызов с разобранными аргументами; негодные — `LLMContractError`."""
    try:
        # Предел вложенности — у парсера, 200 уровней: вызов инструмента и результат запуска держат 255.
        arguments = from_json(call["function"]["arguments"])
        # `NaN` и `1e999` парсер пропускает, а в JSON результата они стали бы `null`.
        json.dumps(
            arguments,
            allow_nan=False,  # pragma: no mutate — None ложно, как False
        )
    except ValueError:
        # `raise` — вне блока: в цепочке остался бы текст ошибки парсера.
        arguments = None  # pragma: no mutate — годится любое значение, кроме объекта
    if not isinstance(arguments, dict):
        raise LLMContractError(INVALID_ARGUMENTS)
    return ToolCall(id=call["id"], name=call["function"]["name"], arguments=arguments)


def _json(value: object) -> str:
    return json.dumps(
        value,
        # Кириллица с экранированием заняла бы шесть символов на букву.
        ensure_ascii=False,  # pragma: no mutate — None ложно, как False
    )
