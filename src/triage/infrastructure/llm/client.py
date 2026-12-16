"""`LLMTriager`: запрос к модели через OpenAI-compatible SDK, ответ — `TriageResult`."""

import httpx2

from triage.domain.models import Incident, TriageResult
from triage.infrastructure.config import Settings


class LLMTriager:
    """Адаптер порта `Triager` на модели; `http_client` — шов для тестов."""

    def __init__(
        self, settings: Settings, http_client: httpx2.Client | None = None
    ) -> None:
        self._settings = settings

    def triage(self, incident: Incident) -> TriageResult:
        raise NotImplementedError
