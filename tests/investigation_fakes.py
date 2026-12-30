"""Расследование в тестах: инструменты, которые пишут заметку в сервис, и сборка сервиса на фейках портов."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from typing import Any

from fakes import ACME, FakeAgentModel, FakeTriager

from triage.application.investigation import InvestigationService
from triage.application.service import IncidentService
from triage.domain.agent import (
    AgentMessage,
    LLMReply,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from triage.domain.knowledge import ALL_SERVICES, ServiceScope
from triage.domain.models import Incident, IncidentIn, IncidentStatus, Note, Tenant
from triage.infrastructure.memory import InMemoryIncidentRepository

INSTRUCTIONS = "Trusted instructions."
DB: ServiceScope = frozenset({"db"})
DB_WEB: ServiceScope = frozenset({"db", "web"})

SPECS = [
    ToolSpec(name="search_incidents", description="Past", parameters={}, is_destructive=False),
    ToolSpec(name="add_incident_note", description="Note", parameters={}, is_destructive=True),
    ToolSpec(name="resolve_incident", description="Close", parameters={}, is_destructive=True),
    ToolSpec(name="delete_incident", description="Delete", parameters={}, is_destructive=True),
]


def says(text: str, tokens: int = 7) -> LLMReply:
    return LLMReply(content=text, tool_calls=[], total_tokens=tokens)


def calls(name: str, tokens: int = 7, /, **arguments: Any) -> LLMReply:
    return LLMReply(content="", tool_calls=[ToolCall(id="call-1", name=name, arguments=arguments)], total_tokens=tokens)


def plans(incident: Incident, note: str = "Restart the pool.", tokens: int = 7) -> LLMReply:
    """Модель предлагает записать план заметкой."""
    return calls("add_incident_note", tokens, incident_id=incident.id, note=note)


def within_limit(action: Callable[[], None]) -> None:
    """`action` в другом потоке, не дольше 5 с: взаимная блокировка роняет тест, а не останавливает его."""
    pool = ThreadPoolExecutor(1)
    try:
        pool.submit(action).result(5)
    finally:
        pool.shutdown(wait=False)


class NoteTools:
    """Инструменты запуска: заметка пишется в сервис инцидентов.

    `refusal` — отказ вместо записи, `error` — баг, `meeting` — встреча одновременных исполнений, `before` — что случится во время исполнения.
    """

    def __init__(self, incidents: IncidentService) -> None:
        self.executed: list[tuple[Tenant, ServiceScope | None, str, dict[str, Any]]] = []
        self.refusal: str | None = None
        self.error: Exception | None = None
        self.meeting: Barrier | None = None
        self.before: Callable[[], None] = lambda: None
        self._incidents = incidents

    def opened(self, tenant: Tenant, services: ServiceScope | None) -> OpenTools:
        return OpenTools(self, tenant, services)

    def run(self, tenant: Tenant, services: ServiceScope | None, name: str, arguments: dict[str, Any]) -> ToolResult:
        self.executed.append((tenant, services, name, deepcopy(arguments)))
        within_limit(self.before)
        if self.meeting:
            self.meeting.wait(5)
        if self.error:
            raise self.error
        if self.refusal is not None:
            return ToolResult(content=self.refusal, is_error=True)
        if name == "add_incident_note":
            self._incidents.add_note(tenant, arguments["incident_id"], Note(text=arguments["note"]))
        return ToolResult(content="done", is_error=False)


class OpenTools:
    """`ToolExecutorPort` одного доступа."""

    def __init__(self, tools: NoteTools, tenant: Tenant, services: ServiceScope | None) -> None:
        self._tools = tools
        self._access = (tenant, services)

    def list_tools(self) -> list[ToolSpec]:
        return deepcopy(SPECS)

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        return self._tools.run(*self._access, name, arguments)


class FailingModel:
    """Модель, которая бросает `error`."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        raise self._error


class Meanwhile(FakeAgentModel):
    """Перед своим ответом ждёт `action`: она идёт в другом потоке, как запрос другого клиента."""

    def __init__(self, reply: LLMReply, action: Callable[[], None]) -> None:
        super().__init__(reply)
        self._action = action

    def generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply:
        within_limit(self._action)
        return super().generate(messages, tools)


class Desk:
    """Сервис расследований на фейках; `models` — модель каждого следующего запуска, `models_for` и `opened` — вызовы фабрик."""

    def __init__(self) -> None:
        self.repository = InMemoryIncidentRepository()
        self.incidents = IncidentService(self.repository, FakeTriager(), FakeTriager())
        self.tools = NoteTools(self.incidents)
        self.models: list[FakeAgentModel | FailingModel] = []
        self.models_for: list[str] = []
        self.opened: list[tuple[Tenant, ServiceScope | None]] = []
        self.service = InvestigationService(
            self.incidents, self._model, self._tools, INSTRUCTIONS, lambda incident: f"Task: {incident.title}"
        )

    def _model(self, incident_id: str) -> FakeAgentModel | FailingModel:
        self.models_for.append(incident_id)
        return self.models.pop(0)

    def _tools(self, tenant: Tenant, services: ServiceScope | None) -> OpenTools:
        self.opened.append((tenant, services))
        return self.tools.opened(tenant, services)

    def created(self, title: str = "Pool", tenant: Tenant = ACME) -> Incident:
        return self.incidents.create(tenant, IncidentIn(title=title, description="d"))

    def copied(self, incident: Incident, incident_id: str) -> Incident:
        """Тот же инцидент под заданным id."""
        copy = incident.model_copy(update={"id": incident_id})
        self.repository.save(copy)
        return copy

    def untriaged(self, status: IncidentStatus) -> Incident:
        """Запись без оценки: идёт триаж или инцидент закрыли во время него."""
        incident = Incident(id=f"raw-{status}", tenant=ACME, title="t", description="d", status=status)
        self.repository.save(incident)
        return incident

    def run(
        self, incident: Incident, *replies: LLMReply, services: ServiceScope = ALL_SERVICES
    ) -> str:
        """Запуск с ответами модели `replies`; `id` ожидающего вызова, без вызова — пустая строка."""
        self.models.append(FakeAgentModel(*replies))
        found = self.service.investigate(incident.tenant, services, incident.id)
        return found.approval.id if found.approval else ""

    def notes(self, incident: Incident) -> list[str]:
        stored = self.incidents.get(incident.tenant, incident.id)
        assert stored is not None
        return [note.text for note in stored.notes]


