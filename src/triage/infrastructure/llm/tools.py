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
# Предел вывода в символах (спека 04, раздел 4.3): длинный съел бы контекст модели.
MAX_OUTPUT_CHARS = 2000


class ToolRun(NamedTuple):
    """Итог вызова: `arguments` — для истории, `output` — вывод для модели.

    Не прошедшие проверку аргументы в истории — `{}`: на не-объект Ollama отвечает `400` каждому следующему запросу.
    """

    arguments: str
    output: str


def run_tool(name: str, arguments: str) -> ToolRun:
    """Вывод `get_service_owner` — владелец категории; неизвестное имя и неверные аргументы — ошибка для модели."""
    if name != "get_service_owner":
        return ToolRun("{}", _output({"error": f"unknown tool: {name}"}))
    try:
        category = ToolArguments.model_validate_json(arguments).category
    except pydantic.ValidationError as invalid:
        # Без значений модели; в `loc` бывает имя ключа, придуманное ею, — список идёт только модели, не в логи.
        fields = invalid.errors(include_url=False, include_context=False, include_input=False)
    else:
        return ToolRun(arguments, _output({"owner": OWNERS[category]}))
    return ToolRun("{}", _output({"error": "invalid arguments", "fields": fields}))


def _output(report: dict[str, object]) -> str:
    """JSON для модели; длиннее предела — его начало и маркер (уже не JSON, модель читает как текст)."""
    # Без экранирования: кириллица заняла бы шесть символов на букву.
    text = json.dumps(report, ensure_ascii=False)  # pragma: no mutate — None ложно, как False
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return f"{text[:MAX_OUTPUT_CHARS]}...[truncated {len(text) - MAX_OUTPUT_CHARS} chars]"
