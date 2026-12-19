"""Инструменты модели (только чтение): описания для запроса фазы инструментов и исполнение."""

import json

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


def run_tool(arguments: str) -> str:
    """Вывод `get_service_owner`: владелец категории из реестра."""
    return json.dumps({"owner": OWNERS[ToolArguments.model_validate_json(arguments).category]})
