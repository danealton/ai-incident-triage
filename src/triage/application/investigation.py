"""Расследование инцидента: запуск агента."""

from collections.abc import Callable

from triage.application.agent import AgentRunner
from triage.application.service import IncidentService
from triage.domain.agent import Investigation
from triage.domain.errors import (
    IncidentNotFoundError,
    InvalidTransitionError,
)
from triage.domain.knowledge import ServiceScope
from triage.domain.models import Incident, Tenant
from triage.domain.ports import LLMPort, ToolExecutorPort


class InvestigationService:
    """Запускает агента по инциденту.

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

    def investigate(self, tenant: Tenant, services: ServiceScope, incident_id: str) -> Investigation:
        """Запуск агента по инциденту с оценкой."""
        incident = self._existing(tenant, incident_id)
        if incident.triage is None:
            raise InvalidTransitionError("triage is not finished")
        runner = AgentRunner(self._model_of(incident_id), self._tools_of(tenant, services))
        result = runner.run(self._instructions, self._task_of(incident))
        return Investigation(
            stop_reason=result.stop_reason,
            answer=result.answer,
            step_count=result.step_count,
            total_tokens=result.total_tokens,
            tool_calls=result.tool_calls,
            approval=None,
        )

    def _existing(self, tenant: Tenant, incident_id: str) -> Incident:
        incident = self._incidents.get(tenant, incident_id)
        if incident is None:
            raise IncidentNotFoundError(incident_id)
        return incident
