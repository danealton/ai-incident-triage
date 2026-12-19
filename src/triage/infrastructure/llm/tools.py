"""Инструменты модели (только чтение): описания для запроса фазы инструментов."""

from openai.types.chat import ChatCompletionFunctionToolParam

from triage.infrastructure.llm.schemas import ToolArguments

# Схема аргументов — из той же модели, что будет их проверять.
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
