"""Числа базы знаний: документы и чанки каждого сервиса области. Индекс строит `index_corpus`."""

from pathlib import Path

import pytest
from fakes import ACME, FakeEmbeddings
from test_retriever import retriever, write

from triage.domain.knowledge import ALL_SERVICES, ServiceScope, ServiceStats


def row(service: str, documents: int, chunks: int) -> ServiceStats:
    return ServiceStats(service=service, documents=documents, chunks=chunks)


def test_documents_and_chunks_are_counted(tmp_path: Path) -> None:
    """Заголовок документов и первый чанк совпадают дословно: считаются не они."""
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma")
    write(tmp_path, "acme/b.md", "# One\nalpha")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [row("db", 2, 4)]


def test_each_service_has_its_own_row_ordered_by_name(tmp_path: Path) -> None:
    """Порядок вставки — `web`, `api`, `shared`, `db`; ни один из столбцов чисел его тоже не задаёт."""
    write(tmp_path, "acme/a.md", "# One\nalpha\n# Two\nbeta", service="web")
    write(tmp_path, "acme/b.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma", service="api")
    write(tmp_path, "acme/c.md", "# One\nalpha", service="shared")
    write(tmp_path, "acme/d.md", "# One\nalpha", service="db")
    write(tmp_path, "acme/e.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma\n# Four\ndelta", service="db")
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, ALL_SERVICES) == [
        row("api", 1, 3),
        row("db", 2, 5),
        row("shared", 1, 1),
        row("web", 1, 2),
    ]


@pytest.mark.parametrize(
    ("services", "found"),
    [
        pytest.param({"db"}, [row("db", 1, 2), row("shared", 1, 1)], id="one"),
        pytest.param({"web", "db"}, [row("db", 1, 2), row("shared", 1, 1), row("web", 1, 3)], id="two"),
        pytest.param({"db", "billing"}, [row("db", 1, 2), row("shared", 1, 1)], id="one-is-not-in-index"),
        pytest.param({"billing"}, [row("shared", 1, 1)], id="not-in-index"),
    ],
)
def test_only_services_of_the_scope_and_shared_are_counted(
    services: set[str], found: list[ServiceStats], tmp_path: Path
) -> None:
    """Имена чужих сервисов похожи на имя из области."""
    write(tmp_path, "acme/longer.md", "# One\nalpha", service="db-old")
    write(tmp_path, "acme/shorter.md", "# One\nalpha", service="b")
    write(tmp_path, "acme/web.md", "# One\nalpha\n# Two\nbeta\n# Three\ngamma", service="web")
    write(tmp_path, "acme/db.md", "# One\nalpha\n# Two\nbeta", service="db")
    write(tmp_path, "acme/common.md", "# One\nalpha", service="shared")
    scope: ServiceScope = frozenset(services)
    assert retriever(tmp_path, FakeEmbeddings()).stats(ACME, scope) == found
