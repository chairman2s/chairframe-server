from __future__ import annotations

import random

from chairframe.offline import choose


def _candidates(n: int, size: int = 100) -> list[tuple[str, int]]:
    return [(f"pic{i:04d}", size) for i in range(n)]


def test_selection_fits_the_budget() -> None:
    chosen = choose(_candidates(50), 1_000)
    assert len(chosen) == 10
    assert len(set(chosen)) == 10


def test_everything_is_offered_when_it_all_fits() -> None:
    candidates = _candidates(5)
    assert sorted(choose(candidates, 10_000)) == [c for c, _ in candidates]


def test_same_input_in_any_order_gives_same_output_in_same_order() -> None:
    candidates = [(f"pic{i}", 50 + i * 7) for i in range(200)]
    first = choose(candidates, 5_000)
    shuffled = candidates[:]
    random.Random(1).shuffle(shuffled)
    assert choose(shuffled, 5_000) == first
    assert choose(iter(candidates), 5_000) == first


def test_zero_or_negative_budget_gives_nothing() -> None:
    assert choose(_candidates(3), 0) == []
    assert choose(_candidates(3), -5) == []
    assert choose([], 1_000) == []


def test_items_that_do_not_fit_are_skipped_but_smaller_later_ones_still_fill() -> None:
    sizes = {f"pic{i}": 10 for i in range(100)}
    # Make the item ranked first by the hash too big; the rest must still fill the budget.
    first = choose(list(sizes.items()), 10_000)[0]
    sizes[first] = 1_000
    chosen = choose(list(sizes.items()), 500)
    assert first not in chosen
    assert len(chosen) == 50
    assert sum(sizes[c] for c in chosen) <= 500


def test_adding_a_candidate_changes_the_choice_minimally() -> None:
    candidates = _candidates(100)
    before = choose(candidates, 3_000)
    after = choose([*candidates, ("newcomer", 100)], 3_000)
    assert len(set(before) ^ set(after)) <= 2
    assert len(after) == 30


def test_removing_a_candidate_changes_the_choice_minimally() -> None:
    candidates = _candidates(100)
    before = choose(candidates, 3_000)
    gone = before[3]
    after = choose([c for c in candidates if c[0] != gone], 3_000)
    assert set(before) - set(after) == {gone}
    assert len(set(after) - set(before)) == 1


def test_removing_an_unchosen_candidate_changes_nothing() -> None:
    candidates = _candidates(100)
    before = choose(candidates, 3_000)
    gone = next(c for c, _ in candidates if c not in before)
    assert choose([c for c in candidates if c[0] != gone], 3_000) == before


def test_duplicate_ids_are_offered_once_and_counted_once() -> None:
    chosen = choose([("a", 60), ("a", 60), ("b", 40)], 100)
    assert sorted(chosen) == ["a", "b"]


def test_duplicate_ids_with_different_sizes_are_resolved_independent_of_order() -> None:
    one = choose([("a", 60), ("a", 200), ("b", 40)], 100)
    two = choose([("a", 200), ("b", 40), ("a", 60)], 100)
    assert one == two
