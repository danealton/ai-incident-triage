"""Корпус `knowledge/`: состав, на который опираются примеры, живой прогон и оценка поиска."""

import re
from collections import Counter
from pathlib import Path

import pytest

from triage.domain.knowledge import SHARED, DocType
from triage.infrastructure.retrieval.corpus import read_corpus

KNOWLEDGE = Path(__file__).parent.parent / "knowledge"
# (тенант, doc_id, сервис, тип) → текст всех чанков документа.
type Documents = dict[tuple[str, str, str, DocType], str]


@pytest.fixture(scope="module")
def documents() -> Documents:
    texts: Documents = {}
    for tenant, chunks in read_corpus(KNOWLEDGE).items():
        for chunk in chunks:
            key = (tenant, chunk.doc_id, chunk.service, chunk.doc_type)
            texts[key] = f"{texts.get(key, '')}{chunk.content}\n"
    return texts


def owners_of(text: str, documents: Documents) -> set[tuple[str, str, DocType]]:
    """Где есть `text` (регулярное выражение) — целым словом; перенос строки внутри него не мешает."""
    pattern = re.compile(rf"\b{text}\b")
    return {
        (tenant, service, doc_type)
        for (tenant, _, service, doc_type), content in documents.items()
        if pattern.search(" ".join(content.split()))
    }


def test_acme_has_runbooks_and_incident_of_each_service(documents: Documents) -> None:
    kinds = Counter((service, doc_type) for tenant, _, service, doc_type in documents if tenant == "acme")

    assert kinds == {
        **{(service, DocType.RUNBOOK): 2 for service in ("auth", "billing", "checkout")},
        **{(service, DocType.INCIDENT): 1 for service in ("auth", "billing", "checkout")},
        (SHARED, DocType.RUNBOOK): 3,
    }


def test_tenants_have_agreed_number_of_documents(documents: Documents) -> None:
    tenants = Counter(tenant for tenant, *_ in documents)

    assert tenants == {"acme": 12, "globex": 3}


def test_error_codes_belong_to_their_services(documents: Documents) -> None:
    # Один код у двух тенантов — на нём видна изоляция; соседний код — у другого сервиса.
    assert owners_of("ERR_POOL_429", documents) == {
        ("acme", "checkout", DocType.RUNBOOK),
        ("acme", "checkout", DocType.INCIDENT),
        ("globex", "gateway", DocType.RUNBOOK),
    }
    assert owners_of("ERR_POOL_430", documents) == {("acme", "billing", DocType.RUNBOOK)}


def test_one_symptom_belongs_to_three_services(documents: Documents) -> None:
    assert owners_of("(?i:requests time out)", documents) == {
        ("acme", service, DocType.RUNBOOK) for service in ("auth", "billing", "checkout")
    }


def test_addresses_are_fictional() -> None:
    texts = "\n".join(path.read_text() for path in KNOWLEDGE.rglob("*.md"))
    # Любые слова через точку; в SQL это столбцы.
    addresses = re.findall(r"[\w-]+(?:\.[\w-]+)+", re.sub(r"(?s)```sql.*?```", "", texts))

    # `example.com` зарезервирован (RFC 2606): настоящих адресов в корпусе нет.
    assert {".".join(address.split(".")[-2:]) for address in addresses} == {"example.com"}
