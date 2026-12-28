"""Агент расследования: описание инструмента, вызов, сообщения истории, ответ модели, причина остановки и итог запуска."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class ToolSpec(BaseModel):
    """Инструмент, каким его видит модель. Умолчания у `is_destructive` нет: забытый флаг не превращается в «безопасно»."""

    name: str
    description: str
    parameters: dict[str, Any]
    is_destructive: bool


class ToolCall(BaseModel):
    """Вызов, который просит модель; `id` связывает его с выводом."""

    id: str
    name: str
    arguments: dict[str, Any]


class SystemMessage(BaseModel):
    """Доверенные указания агенту."""

    content: str


class UserMessage(BaseModel):
    """Задание; внутри бывает недоверенный текст."""

    content: str


type AgentMessage = SystemMessage | UserMessage  # pragma: no mutate — до первого чтения псевдоним не вычисляется


class LLMReply(BaseModel):
    """Ответ модели на один запрос; без вызовов `content` — готовый ответ."""

    content: str
    tool_calls: list[ToolCall]
    total_tokens: int


class StopReason(StrEnum):
    COMPLETED = "completed"


class AgentResult(BaseModel):
    """Итог запуска; `step_count` — ответы модели."""

    stop_reason: StopReason
    answer: str
    step_count: int
    total_tokens: int
