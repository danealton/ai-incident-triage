"""`KnowledgeService.ask`: доступ, путь вопроса, пустая выдача и недоверие к порту ответа (спека 06, раздел 5)."""

import traceback
from contextlib import suppress
from threading import Barrier, Thread
from typing import Any

import pytest
from fakes import ACME, GLOBEX, FakeAnswerer, FakeRetriever, ModelDown
from pydantic import ValidationError
from test_knowledge import chunk

from triage.application.knowledge import KnowledgeService
from triage.domain.errors import (
    KnowledgeUnavailableError,
    ModelError,
    ServiceNotAllowedError,
    UngroundedAnswerError,
)
from triage.domain.knowledge import (
    ALL_SERVICES,
    Citation,
    DocType,
    GroundedAnswer,
    RetrievedChunk,
    SearchQuery,
    ServiceScope,
    ServiceStats,
)
from triage.domain.models import Tenant

QUESTION = "How do I free the pool?"
# Порядок поиска не совпадает ни с порядком `chunk_id`, ни с порядком `score`; фрагментов — `top_k`.
CHUNKS = [
    chunk("pg-pool#recovery", "Restart the pool.").model_copy(update={"score": 0.2}),
    chunk("mail#limits", "Do not raise the limit.").model_copy(update={"score": 0.01}),
    chunk("web#b", "Check the proxy.").model_copy(update={"score": 0.3}),
    chunk("db#c", "Call the owner.").model_copy(update={"score": 0.1}),
    chunk("api#a", "Wait 10 s.").model_copy(update={"score": 0.05}),
]
DB = frozenset({"db"})


def answer(*cited: tuple[str, str], insufficient_evidence: bool = False, text: str = "Restart it.") -> GroundedAnswer:
    citations = [Citation(chunk_id=chunk_id, quote=quote) for chunk_id, quote in cited]
    return GroundedAnswer(answer=text, citations=citations, insufficient_evidence=insufficient_evidence)


# Цитата из последнего фрагмента: проверка по одному первому её бы отвергла.
ANSWER = answer(("api#a", "Wait 10 s."), ("pg-pool#recovery", "the pool"))


@pytest.mark.parametrize(
    ("allowed", "service"),
    [
        pytest.param(None, None, id="no-knowledge-base"),
        pytest.param(None, "db", id="no-knowledge-base-and-service"),
        pytest.param(DB, "billing", id="another-service"),
        pytest.param(DB, "shared", id="shared"),
        pytest.param(ALL_SERVICES, "shared", id="shared-of-all"),
        pytest.param(DB, "", id="empty-service"),
        pytest.param(ALL_SERVICES, "*", id="asterisk-of-all"),
    ],
)
# Пустой вопрос — тоже отказ в доступе: он проверяется первым.
@pytest.mark.parametrize("question", [QUESTION, ""], ids=["question", "empty-question"])
def test_service_outside_the_key_is_refused_before_search(
    allowed: ServiceScope | None, service: str | None, question: str
) -> None:
    retriever, answerer = FakeRetriever(CHUNKS), FakeAnswerer(ANSWER)

    with pytest.raises(ServiceNotAllowedError) as caught:
        KnowledgeService(retriever, answerer).ask(ACME, allowed, question, service)

    assert caught.value.args == ("service is not allowed",)

    assert (retriever.queries, answerer.asked) == ([], [])


@pytest.mark.parametrize(
    ("asked", "query"),
    [
        pytest.param((ACME, DB, QUESTION), SearchQuery(tenant=ACME, services=DB, text=QUESTION), id="list"),
        pytest.param((GLOBEX, ALL_SERVICES, " Why? \n"), SearchQuery(tenant=GLOBEX, services=ALL_SERVICES, text=" Why? \n"), id="all"),
        pytest.param(
            (ACME, frozenset({"db", "api"}), QUESTION, "api", DocType.INCIDENT),
            SearchQuery(tenant=ACME, services=frozenset({"api"}), text=QUESTION, doc_type=DocType.INCIDENT),
            id="narrowed-list",
        ),
        pytest.param(
            (ACME, ALL_SERVICES, QUESTION, "api", DocType.RUNBOOK),
            SearchQuery(tenant=ACME, services=frozenset({"api"}), text=QUESTION, doc_type=DocType.RUNBOOK),
            id="narrowed-all",
        ),
    ],
)
def test_question_goes_to_search_then_to_model_with_what_was_found(asked: tuple[Any, ...], query: SearchQuery) -> None:
    retriever, answerer = FakeRetriever(CHUNKS), FakeAnswerer(ANSWER)

    result = KnowledgeService(retriever, answerer).ask(*asked)

    assert (result, retriever.queries, query.top_k) == (ANSWER, [query], 5)
    assert answerer.asked == [(asked[2], CHUNKS)]


def test_answer_without_evidence_is_returned_as_is() -> None:
    unknown = answer(insufficient_evidence=True, text="The documents do not say.")

    retriever, answerer = FakeRetriever(CHUNKS), FakeAnswerer(unknown)

    assert KnowledgeService(retriever, answerer).ask(ACME, DB, QUESTION) == unknown
    assert (len(retriever.queries), len(answerer.asked)) == (1, 1)


def test_quote_with_other_whitespace_is_returned_as_is() -> None:
    wrapped = answer(("api#a", "Wait\n 10 s."))

    assert KnowledgeService(FakeRetriever(CHUNKS), FakeAnswerer(wrapped)).ask(ACME, DB, QUESTION) == wrapped


def test_same_question_is_searched_again_for_another_key() -> None:
    retriever, answerer = FakeRetriever(CHUNKS), FakeAnswerer(ANSWER)
    service = KnowledgeService(retriever, answerer)
    keys: list[tuple[Tenant, ServiceScope]] = [(ACME, DB), (GLOBEX, DB), (ACME, ALL_SERVICES)]

    for tenant, allowed in keys:
        service.ask(tenant, allowed, QUESTION)

    assert retriever.queries == [SearchQuery(tenant=tenant, services=allowed, text=QUESTION) for tenant, allowed in keys]
    assert len(answerer.asked) == 3


@pytest.mark.parametrize(
    ("chunks", "search_error", "model_error", "allowed", "calls"),
    [
        pytest.param(CHUNKS, None, None, DB, (1, 1), id="answer"),
        pytest.param([], None, None, DB, (1, 0), id="nothing-found"),
        pytest.param(CHUNKS, None, None, None, (0, 0), id="refused"),
        pytest.param(CHUNKS, KnowledgeUnavailableError("index is not available"), None, DB, (1, 0), id="index"),
        pytest.param(CHUNKS, None, ModelDown("circuit open"), DB, (1, 1), id="model"),
    ],
)
def test_question_chunks_and_answer_are_not_logged(
    chunks: list[RetrievedChunk],
    search_error: Exception | None,
    model_error: Exception | None,
    allowed: ServiceScope | None,
    calls: tuple[int, int],
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(1)
    retriever, answerer = FakeRetriever(chunks, search_error), FakeAnswerer(ANSWER, model_error)

    with suppress(ServiceNotAllowedError, KnowledgeUnavailableError, ModelError):
        KnowledgeService(retriever, answerer).ask(ACME, allowed, QUESTION)

    assert (len(retriever.queries), len(answerer.asked)) == calls
    shown = caplog.text + str([vars(record) for record in caplog.records]) + "".join(capfd.readouterr())
    assert [text for text in (QUESTION, "Wait 10 s.", ANSWER.answer) if text in shown] == []


def test_nothing_found_is_answered_without_model() -> None:
    answerer = FakeAnswerer(ANSWER)

    retriever = FakeRetriever([])

    result = KnowledgeService(retriever, answerer).ask(ACME, DB, QUESTION, doc_type=DocType.RUNBOOK)

    assert result == answer(insufficient_evidence=True, text="No documents match the question.")
    # Пусто — это ответ: второй раз, с более широкой областью, не ищут.
    query = SearchQuery(tenant=ACME, services=DB, text=QUESTION, doc_type=DocType.RUNBOOK)
    assert (retriever.queries, answerer.asked) == ([query], [])


@pytest.mark.parametrize("question", ["", "я" * 1001], ids=["empty", "1001-characters"])
def test_question_outside_the_limits_is_an_error_of_the_caller(question: str) -> None:
    retriever = FakeRetriever(CHUNKS)

    with pytest.raises(ValidationError):
        KnowledgeService(retriever, FakeAnswerer(ANSWER)).ask(ACME, DB, question)

    assert retriever.queries == []


@pytest.mark.parametrize(
    "wrong",
    [
        pytest.param(answer(("id-marker", "Wait 10 s."), text="answer-marker"), id="foreign-chunk"),
        pytest.param(answer(("api#a", "quote-marker"), text="answer-marker"), id="invented-quote"),
        pytest.param(answer(("api#a", "Wait 10 s."), ("mail#limits", "quote-marker"), text="answer-marker"), id="second-quote"),
        pytest.param(answer(("mail#limits", "Wait 10 s."), text="answer-marker"), id="quote-of-another-chunk"),
        pytest.param(answer(("api#a", " "), text="answer-marker"), id="empty-quote"),
        pytest.param(answer(text="answer-marker"), id="no-citations"),
        pytest.param(answer(("api#a", "Wait 10 s."), text="answer-marker", insufficient_evidence=True), id="no-evidence"),
    ],
)
def test_answer_of_port_that_breaks_citation_rules_is_an_error(
    wrong: GroundedAnswer, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(1)
    answerer = FakeAnswerer(wrong)
    service = KnowledgeService(FakeRetriever(CHUNKS), answerer)
    question = "question-marker?"

    with pytest.raises(UngroundedAnswerError) as caught:
        service.ask(ACME, DB, question)

    # Повтор — дело адаптера: второй раз порт не спрашивают.
    assert len(answerer.asked) == 1
    error = caught.value
    # Не `ModelError`: это баг адаптера, а не отказ модели.
    assert (error.args, vars(error), isinstance(error, ModelError)) == (("answer violates citation rules",), {}, False)
    shown = "".join(traceback.format_exception(error)) + "".join(capfd.readouterr())
    shown += caplog.text + str([vars(record) for record in caplog.records])
    assert [part for part in ("id-marker", "quote-marker", "answer-marker", "question-marker") if part in shown] == []


SEARCH_FAILED, MODEL_FAILED = KnowledgeUnavailableError("index is not available"), ModelDown("circuit open")


@pytest.mark.parametrize(
    ("search_error", "model_error", "calls"),
    [
        pytest.param(SEARCH_FAILED, None, (1, 0), id="index"),
        pytest.param(MODEL_FAILED, None, (1, 0), id="embeddings"),
        pytest.param(None, MODEL_FAILED, (1, 1), id="model"),
    ],
)
def test_failure_of_port_is_not_an_answer(
    search_error: Exception | None, model_error: Exception | None, calls: tuple[int, int]
) -> None:
    retriever, answerer = FakeRetriever(CHUNKS, search_error), FakeAnswerer(ANSWER, model_error)
    error = search_error or model_error
    assert error is not None

    with pytest.raises(type(error)) as caught:
        KnowledgeService(retriever, answerer).ask(ACME, DB, QUESTION)

    assert caught.value is error
    # Без повтора.
    assert (len(retriever.queries), len(answerer.asked)) == calls


def test_two_tenants_at_once_get_their_own_answers() -> None:
    # Оба вопроса в поиске, затем оба у модели одновременно.
    class Search:
        def __init__(self) -> None:
            self.meeting = Barrier(2)

        def retrieve(self, query: SearchQuery) -> list[RetrievedChunk]:
            self.meeting.wait(5)
            return [chunk("pg-pool#recovery", f"Runbook of {query.tenant}.")]

        def stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]:
            raise NotImplementedError

    class Model:
        def __init__(self) -> None:
            self.meeting = Barrier(2)

        def answer(self, question: str, chunks: Any) -> GroundedAnswer:
            self.meeting.wait(5)
            return answer((chunks[0].chunk_id, chunks[0].content), text=question)

    service = KnowledgeService(Search(), Model())
    results: dict[Tenant, GroundedAnswer] = {}

    def ask(tenant: Tenant) -> None:
        results[tenant] = service.ask(tenant, DB, f"Question of {tenant}?")

    threads = [Thread(target=ask, args=(tenant,)) for tenant in (ACME, GLOBEX)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert results == {
        tenant: answer(("pg-pool#recovery", f"Runbook of {tenant}."), text=f"Question of {tenant}?") for tenant in (ACME, GLOBEX)
    }
