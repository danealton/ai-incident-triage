"""Reciprocal Rank Fusion: один порядок из мест в нескольких каналах поиска."""

from collections.abc import Sequence

_K = 60


def rrf(rankings: Sequence[Sequence[str]]) -> list[tuple[str, float]]:
    """Id и счёт `sum(1 / (60 + место))` по убыванию счёта; при равенстве — по id."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for place, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (_K + place)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
