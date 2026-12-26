"""RRF: слияние мест из нескольких каналов поиска."""

from triage.infrastructure.retrieval.fusion import rrf


def test_place_in_one_ranking_gives_its_share() -> None:
    assert rrf([["b", "a", "c"]]) == [("b", 1 / 61), ("a", 1 / 62), ("c", 1 / 63)]


def test_places_in_both_rankings_add_up() -> None:
    assert rrf([["a", "both", "c"], ["d", "e", "both"]]) == [
        ("both", 1 / 62 + 1 / 63),
        ("a", 1 / 61),
        ("d", 1 / 61),
        ("e", 1 / 62),
        ("c", 1 / 63),
    ]


def test_equal_scores_are_ordered_by_id() -> None:
    """Места (1, 3) и (3, 1): счёт равен, на входе первым идёт больший id."""
    assert rrf([["z", "m", "a"], ["a", "m", "z"]]) == [
        ("a", 1 / 61 + 1 / 63),
        ("z", 1 / 61 + 1 / 63),
        ("m", 1 / 62 + 1 / 62),
    ]


def test_equal_scores_with_ids_of_common_beginning() -> None:
    assert rrf([["pool#fix-2"], ["pool#fix-10"]]) == [("pool#fix-10", 1 / 61), ("pool#fix-2", 1 / 61)]


def test_every_place_of_a_long_ranking_counts() -> None:
    a, b = [f"a-{n}" for n in range(1, 21)], [f"b-{n}" for n in range(1, 21)]
    assert rrf([a, b]) == [(f"{side}-{n}", 1 / (60 + n)) for n in range(1, 21) for side in "ab"]


def test_empty_channel_changes_nothing() -> None:
    assert rrf([[], ["b", "a"]]) == rrf([["b", "a"], []]) == [("b", 1 / 61), ("a", 1 / 62)]


def test_nothing_found_gives_nothing() -> None:
    assert rrf([[], []]) == []
