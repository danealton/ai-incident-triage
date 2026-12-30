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


class ToolResult(BaseModel):
    """Вывод инструмента для модели. Умолчания у `is_error` нет: забытый флаг не превращается в успех."""

    content: str
    is_error: bool


class SystemMessage(BaseModel):
    """Доверенные указания агенту."""

    content: str


class UserMessage(BaseModel):
    """Задание; внутри бывает недоверенный текст."""

    content: str


class AssistantMessage(BaseModel):
    """Ход модели: вызовы и текст рядом с ними."""

    content: str
    tool_calls: list[ToolCall]


class ToolMessage(BaseModel):
    """Вывод инструмента на вызов `call_id`."""

    call_id: str
    content: str


type AgentMessage = SystemMessage | UserMessage | AssistantMessage | ToolMessage


class LLMReply(BaseModel):
    """Ответ модели на один запрос; без вызовов `content` — готовый ответ."""

    content: str
    tool_calls: list[ToolCall]
    total_tokens: int


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_STEPS_REACHED = "max_steps_reached"
    BUDGET_EXCEEDED = "budget_exceeded"
    LOOP_DETECTED = "loop_detected"
    AWAITING_APPROVAL = "awaiting_approval"


class ToolRecord(BaseModel):
    """Вызов в итоге запуска, без вывода; `ok` — инструмент исполнен и не вернул ошибку."""

    name: str
    arguments: dict[str, Any]
    ok: bool


class AgentState(BaseModel):
    """Ход одного запуска; `messages` — всё после задания."""

    goal: str
    messages: list[AgentMessage] = []
    step_count: int = 0
    total_tokens: int = 0
    tool_calls: list[ToolRecord] = []


class AgentResult(BaseModel):
    """Итог запуска; `step_count` — ответы модели.

    `answer` — только у `completed`, `pending` — вызов, который ждёт одобрения, только у `awaiting_approval`.
    """

    stop_reason: StopReason
    answer: str | None
    step_count: int
    total_tokens: int
    tool_calls: list[ToolRecord] = []
    pending: ToolCall | None = None


class Approval(BaseModel):
    """Вызов, который ждёт одобрения человека: исполнен будет ровно он."""

    id: str
    tool: str
    arguments: dict[str, Any]


class Investigation(BaseModel):
    """Итог расследования для человека. `awaiting_approval` без `approval` — вызов уже погашен."""

    stop_reason: StopReason
    answer: str | None
    step_count: int
    total_tokens: int
    tool_calls: list[ToolRecord]
    approval: Approval | None
