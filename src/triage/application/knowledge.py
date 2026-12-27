"""Вопрос к базе знаний: доступ, поиск, ответ модели и проверка его цитат."""

from triage.domain.errors import UngroundedAnswerError
from triage.domain.knowledge import (
    DocType,
    GroundedAnswer,
    SearchQuery,
    ServiceScope,
    citation_errors,
    search_scope,
)
from triage.domain.models import Tenant
from triage.domain.ports import AnswererPort, RetrieverPort

# Ответ клиенту, когда поиск ничего не нашёл: модель не спрашивают.
NOTHING_FOUND = "No documents match the question."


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
        """`allowed` — сервисы ключа, `service` только сужает их; доступ проверяется первым, до поиска и проверки вопроса."""
        services = search_scope(allowed, service)
        chunks = self._retriever.retrieve(SearchQuery(tenant=tenant, services=services, text=question, doc_type=doc_type))
        if not chunks:
            return GroundedAnswer(answer=NOTHING_FOUND, citations=[], insufficient_evidence=True)
        answer = self._answerer.answer(question, chunks)
        if citation_errors(answer, chunks):
            raise UngroundedAnswerError("answer violates citation rules")
        return answer
