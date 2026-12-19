"""События хода триажа: их отдают `Triager.stream` и `IncidentService.create_stream`."""

from pydantic import BaseModel

from triage.domain.models import Incident


class ToolStarted(BaseModel):
    """Модель позвала инструмент."""

    name: str


class ToolFinished(BaseModel):
    """Вызов инструмента закончен; `ok` — исполнен, а не отклонён."""

    name: str
    ok: bool


class Delta(BaseModel):
    """Следующая часть краткого описания — черновик: проверен только итог."""

    text: str


class Fallback(BaseModel):
    """Триажёр отказал, дальше — запасной; `reason` — класс ошибки. Прежние `Delta` недействительны."""

    reason: str


class Created(BaseModel):
    """Инцидент создан и оценён; последнее событие."""

    incident: Incident


type TriageEvent = ToolStarted | ToolFinished | Delta
type ServiceEvent = TriageEvent | Fallback | Created
