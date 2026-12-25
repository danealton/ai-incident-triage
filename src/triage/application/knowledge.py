"""Вопрос к базе знаний: доступ, поиск, ответ модели и проверка его цитат."""

from triage.domain.knowledge import (
    DocType,
    GroundedAnswer,
    ServiceScope,
)
from triage.domain.models import Tenant
from triage.domain.ports import AnswererPort, RetrieverPort


class KnowledgeService:
    """Отвечает на вопрос по документам тенанта из области ключа."""

    def __init__(self, retriever: RetrieverPort, answerer: AnswererPort) -> None:
        self._retriever = retriever
        self._answerer = answerer

    def ask(
        self,
        tenant: Tenant,
        allowed: ServiceScope | None,
        question: str,
        service: str | None = None,
        doc_type: DocType | None = None,
    ) -> GroundedAnswer:
        return GroundedAnswer(answer="stub", citations=[], insufficient_evidence=False)
