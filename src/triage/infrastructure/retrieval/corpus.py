"""Чтение корпуса с диска: каталог тенанта с markdown-документами → чанки тенанта."""

from pathlib import Path

from triage.domain.models import Tenant
from triage.infrastructure.retrieval.chunking import Chunk


def read_corpus(corpus: Path) -> dict[Tenant, list[Chunk]]:
    return {Tenant(""): []}
