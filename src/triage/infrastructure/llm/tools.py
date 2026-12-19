"""Инструменты модели (только чтение): описания для запроса фазы инструментов и исполнение."""

import json
from typing import NamedTuple

import pydantic
from openai.types.chat import ChatCompletionFunctionToolParam

from triage.domain.owners import OWNERS
from triage.infrastructure.llm.schemas import ToolArguments

# Схема аргументов — из той же модели, что их проверяет.
TOOLS: list[ChatCompletionFunctionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "get_service_owner",
            "description": "On-call team that owns incidents of the category.",
            "parameters": ToolArguments.model_json_schema(),
        },
    }
]


class ToolRun(NamedTuple):
    """Итог вызова: `arguments` — для истории, `output` — вывод для модели.

    Не прошедшие проверку аргументы в истории — `{}`: на не-объект Ollama отвечает `400` каждому следующему запросу.
    """

    arguments: str
    output: str


def run_tool(name: str, arguments: str) -> ToolRun:
    """Вывод `get_service_owner` — владелец категории; неизвестное имя и неверные аргументы — ошибка для модели."""
    if name != "get_service_owner":
        return ToolRun("{}", json.dumps({"error": f"unknown tool: {name}"}))
    try:
        category = ToolArguments.model_validate_json(arguments).category
    except pydantic.ValidationError as invalid:
        # Без значений модели; в `loc` бывает имя ключа, придуманное ею, — список идёт только модели, не в логи.
        fields = invalid.errors(include_url=False, include_context=False, include_input=False)
    else:
        return ToolRun(arguments, json.dumps({"owner": OWNERS[category]}))
    return ToolRun("{}", json.dumps({"error": "invalid arguments", "fields": fields}))
