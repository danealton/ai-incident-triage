"""Инструменты модели (только чтение): описания для запроса фазы инструментов и исполнение."""

import json
from collections.abc import Callable
from typing import NamedTuple

import pydantic
from openai.types.chat import ChatCompletionFunctionToolParam

from triage.domain.models import Category, Tenant
from triage.domain.owners import OWNERS
from triage.domain.ports import IncidentRepository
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
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_recent_incidents",
            # «A few» — не украшение: без него `qwen3:8b` инструмент не звала (журнал спеки 04, цикл 5d2).
            "description": "A few most recent past incidents of the category, newest first.",
            "parameters": ToolArguments.model_json_schema(),
        },
    },
]
# Сколько прошлых инцидентов видит модель (спека 04, раздел 4.1).
MAX_INCIDENTS = 5
# Имя для клиента вместо придуманного моделью: его текст произвольный, длина — до `LLM_MAX_TOKENS`.
UNKNOWN_TOOL = "unknown"
# Предел вывода в символах (спека 04, раздел 4.3): длинный съел бы контекст модели.
MAX_OUTPUT_CHARS = 2000


class ToolRun(NamedTuple):
    """Итог вызова: `arguments` — для истории, `output` — вывод для модели, `ok` — исполнен, а не отклонён.

    Не прошедшие проверку аргументы в истории — `{}`: на не-объект Ollama отвечает `400` каждому следующему запросу.
    """

    arguments: str
    output: str
    ok: bool


def _service_owner(category: Category, _tenant: Tenant, _repository: IncidentRepository) -> dict[str, object]:
    return {"owner": OWNERS[category]}


def _recent_incidents(category: Category, tenant: Tenant, repository: IncidentRepository) -> dict[str, object]:
    """Последние инциденты категории, новые первыми: обрезка вывода отрежет старые.

    Категорию и `severity` даёт триаж. У текущего инцидента его ещё нет — сам себя он не найдёт.
    Без `description`: провайдеру уходит только нужное (LLM02).
    """
    found = [
        {
            "id": incident.id,
            "title": incident.title,
            "severity": incident.triage.severity,
            "status": incident.status,
            "created_at": incident.created_at.isoformat(),
        }
        for incident in reversed(repository.list(Tenant("default")))
        if incident.triage is not None and incident.triage.category is category
    ]
    return {"incidents": found[:MAX_INCIDENTS]}


# Allowlist: имя не отсюда — неизвестный инструмент.
RUNNERS: dict[str, Callable[[Category, Tenant, IncidentRepository], dict[str, object]]] = {
    "get_service_owner": _service_owner,
    "lookup_recent_incidents": _recent_incidents,
}


def run_tool(name: str, arguments: str, tenant: Tenant, repository: IncidentRepository) -> ToolRun:
    """Вызов инструмента из `RUNNERS`; неизвестное имя и неверные аргументы — ошибка для модели."""
    if name not in RUNNERS:
        return ToolRun("{}", _output({"error": f"unknown tool: {name}"}), ok=False)
    try:
        category = ToolArguments.model_validate_json(arguments).category
    except pydantic.ValidationError as invalid:
        # Без значений модели; в `loc` бывает имя ключа, придуманное ею, — список идёт только модели, не в логи.
        fields = invalid.errors(include_url=False, include_context=False, include_input=False)
    else:
        return ToolRun(arguments, _output(RUNNERS[name](category, tenant, repository)), ok=True)
    return ToolRun("{}", _output({"error": "invalid arguments", "fields": fields}), ok=False)


def public_name(name: str) -> str:
    """Имя инструмента, которое можно показать клиенту."""
    return name if name in RUNNERS else UNKNOWN_TOOL


def _output(report: dict[str, object]) -> str:
    """JSON для модели; длиннее предела — его начало и маркер (уже не JSON, модель читает как текст)."""
    # Без экранирования: кириллица заняла бы шесть символов на букву.
    text = json.dumps(report, ensure_ascii=False)  # pragma: no mutate — None ложно, как False
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return f"{text[:MAX_OUTPUT_CHARS]}...[truncated {len(text) - MAX_OUTPUT_CHARS} chars]"
