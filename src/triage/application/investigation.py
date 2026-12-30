"""Расследование инцидента: запуск агента и последний результат."""

import logging
import uuid
from collections.abc import Callable
from typing import NamedTuple

from pydantic import ValidationError

from triage.application.agent import AgentRunner
from triage.application.service import IncidentService
from triage.domain.agent import Approval, Investigation, ToolCall
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
    InvestigationNotFoundError,
    ModelError,
)
from triage.domain.knowledge import ServiceScope
from triage.domain.models import Incident, Note, Tenant
from triage.domain.ports import LLMPort, ToolExecutorPort

logger = logging.getLogger(__name__)

# Единственная мутация, которую человек может одобрить.
NOTE_TOOL = "add_incident_note"


class _Key(NamedTuple):
    """Чей результат: план мог быть составлен по документам, закрытым ключу с другой областью."""

    tenant: Tenant
    services: ServiceScope | None
    incident_id: str


class InvestigationService:
    """Запускает агента и хранит последний результат инцидента, в памяти.

    Фабрики: `model_of` — на каждый запуск, по id инцидента, `tools_of` — на каждый запуск, по доступу ключа.
    `instructions` — доверенные указания, `task_of` — сообщение с инцидентом.
    """

    def __init__(
        self,
        incidents: IncidentService,
        model_of: Callable[[str], LLMPort],
        tools_of: Callable[[Tenant, ServiceScope | None], ToolExecutorPort],
        instructions: str,
        task_of: Callable[[Incident], str],
    ) -> None:
        self._incidents = incidents
        self._model_of = model_of
        self._tools_of = tools_of
        self._instructions = instructions
        self._task_of = task_of
        self._latest: dict[_Key, Investigation] = {}

    def investigate(self, tenant: Tenant, services: ServiceScope, incident_id: str) -> Investigation:
        """Запуск агента; законченный заменяет прежний результат, прерванный ошибкой — нет."""
        incident = self._existing(tenant, incident_id)
        if incident.triage is None:
            raise InvalidTransitionError("triage is not finished")
        runner = AgentRunner(self._model_of(incident_id), self._tools_of(tenant, services))
        result = runner.run(self._instructions, self._task_of(incident))
        found = Investigation(
            stop_reason=result.stop_reason,
            answer=result.answer,
            step_count=result.step_count,
            total_tokens=result.total_tokens,
            tool_calls=result.tool_calls,
            approval=None if result.pending is None else _approval(incident_id, result.pending),
        )
        self._latest[_Key(tenant, services, incident_id)] = found
        logger.info(
            "investigation incident_id=%s stop_reason=%s steps=%d tokens=%d",
            incident_id,
            found.stop_reason,
            found.step_count,
            found.total_tokens,
        )
        return found

    def latest(self, tenant: Tenant, services: ServiceScope | None, incident_id: str) -> Investigation:
        found = self._latest.get(_Key(tenant, services, incident_id))
        if found is None:
            raise InvestigationNotFoundError(incident_id)
        return found

    def approve(self, tenant: Tenant, services: ServiceScope | None, approval_id: str) -> Incident:
        raise NotImplementedError

    def _existing(self, tenant: Tenant, incident_id: str) -> Incident:
        incident = self._incidents.get(tenant, incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)
        return incident


def _approval(incident_id: str, call: ToolCall) -> Approval:
    """Показать можно только вызов, который исполнится: заметку этому инциденту по правилу `Note`, без лишних аргументов."""
    if (
        call.name != NOTE_TOOL
        or call.arguments.keys() != {"incident_id", "note"}
        or call.arguments["incident_id"] != incident_id
        or not _is_note(call.arguments["note"])
    ):
        raise ModelError("proposed call cannot be executed")
    return Approval(id=uuid.uuid4().hex, tool=call.name, arguments=call.arguments)


def _is_note(text: object) -> bool:
    try:
        Note.model_validate({"text": text})
    except ValidationError:
        return False
    return True
