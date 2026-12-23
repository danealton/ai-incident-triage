"""Reciprocal Rank Fusion: один порядок из мест в нескольких каналах поиска."""

from collections.abc import Sequence


def rrf(rankings: Sequence[Sequence[str]]) -> list[tuple[str, float]]:
    return [("", 0.0)]
