"""Индексы базы знаний из корпуса `knowledge/`; запуск — make index."""

import sys
from pathlib import Path

import httpx2

from triage.domain.errors import ModelError
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.embeddings import MODEL, NomicEmbeddings
from triage.infrastructure.llm.errors import LLMConfigError
from triage.infrastructure.retrieval.chunking import CorpusError
from triage.infrastructure.retrieval.index import IndexingError, index_corpus

CORPUS = Path("knowledge")


def main(http_client: httpx2.Client | None = None) -> int:
    """Код выхода; `http_client` — шов для тестов. `Settings` не загрузились или ошибка диска — исключение."""
    settings = Settings()
    if settings.knowledge_dir is None:
        return _refuse("TRIAGE_KNOWLEDGE_DIR is not set")
    index_dir = Path(settings.knowledge_dir)
    if _is_inside(index_dir, CORPUS):
        return _refuse("TRIAGE_KNOWLEDGE_DIR is inside the corpus")
    try:
        index_corpus(CORPUS, index_dir, NomicEmbeddings(settings, http_client))
    except (CorpusError, IndexingError, LLMConfigError) as error:
        return _refuse(str(error))
    except ModelError as error:
        return _refuse(f"{MODEL}: {error}")
    print(f"Индексы — в {index_dir}")
    return 0


def _is_inside(directory: Path, root: Path) -> bool:
    """`directory` — сам `root` или внутри него; самого `directory` может ещё не быть."""
    # samefile, а не сравнение путей: там, где ФС не различает регистр, `Knowledge` — тот же каталог.
    resolved = directory.resolve()
    return any(path.exists() and path.samefile(root) for path in (resolved, *resolved.parents))


def _refuse(reason: str) -> int:
    print(f"make index: {reason}", file=sys.stderr)
    return 1
