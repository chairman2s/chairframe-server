from __future__ import annotations

import json
import random
import time
from itertools import pairwise

import pytest

from chairframe.cycle import Cycle, Now

D = 10.0  # display time used by most tests


class Clock:
    """A fake clock: a mutable time you advance by hand."""

    def __init__(self, t: float = 1_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def make(ids: list[str] | None = None, *, seed: int = 0, display: float = D) -> tuple[Cycle, Clock]:
    clock = Clock()
    cycle = Cycle(display, now=clock, rng=random.Random(seed))
    if ids is not None:
        cycle.sync(ids)
    return cycle, clock


def ids(n: int) -> list[str]:
    return [f"item{i:03d}" for i in range(n)]


def current_id(cycle: Cycle) -> str:
    now = cycle.current()
    assert now is not None
    return now.id


def play(cycle: Cycle, count: int) -> list[str]:
    """The ids shown by `count` calls to next(), starting with what's on screen now."""
    shown = [current_id(cycle)]
    for _ in range(count - 1):
        nxt = cycle.next()
        assert nxt is not None
        shown.append(nxt.id)
    return shown


# --- the cycle ---------------------------------------------------------------------------------------------------


def test_every_id_plays_once_per_cycle_before_any_repeats() -> None:
    cycle, _ = make(ids(7))
    shown = play(cycle, 21)
    for start in (0, 7, 14):
        assert sorted(shown[start : start + 7]) == ids(7)


def test_each_new_cycle_is_reshuffled() -> None:
    cycle, _ = make(ids(10))
    shown = play(cycle, 50)
    orders = {tuple(shown[i : i + 10]) for i in range(0, 50, 10)}
    assert len(orders) > 1


def test_a_new_cycle_never_starts_with_the_item_that_just_ended() -> None:
    for seed in range(200):
        cycle, _ = make(ids(2), seed=seed)
        shown = play(cycle, 10)
        assert all(a != b for a, b in pairwise(shown)), seed


def test_a_single_item_just_repeats() -> None:
    cycle, clock = make(["only"])
    assert current_id(cycle) == "only"
    assert cycle.next() == Now("only", clock.t, D)
    clock.advance(D * 3)
    assert current_id(cycle) == "only"


def test_empty_has_nothing_on_screen() -> None:
    cycle, _ = make()
    assert cycle.current() is None
    assert cycle.next() is None
    assert cycle.prev() is None
    assert cycle.peek_next() is None
    cycle.sync([])
    assert cycle.current() is None


def test_sync_after_empty_starts_playing_now() -> None:
    cycle, clock = make([])
    clock.advance(500)
    cycle.sync(ids(3))
    now = cycle.current()
    assert now is not None
    assert now.id in ids(3)
    assert now.started_at == clock.t
    assert now.remaining == D


def test_display_time_must_be_positive() -> None:
    with pytest.raises(ValueError):
        Cycle(0)
    cycle, _ = make(ids(2))
    with pytest.raises(ValueError):
        cycle.display_seconds = -1


# --- wall-clock advance ------------------------------------------------------------------------------------------


def test_the_current_item_stays_until_its_display_time_is_used_up() -> None:
    cycle, clock = make(ids(3))
    first = cycle.current()
    assert first is not None
    clock.advance(D - 0.5)
    assert cycle.current() == Now(first.id, first.started_at, 0.5)


def test_the_next_item_starts_exactly_when_the_previous_one_ended() -> None:
    cycle, clock = make(ids(3))
    first = cycle.current()
    assert first is not None
    expected = cycle.peek_next()
    clock.advance(D + 3.25)  # polled late
    second = cycle.current()
    assert second == Now(expected, first.started_at + D, D - 3.25)  # type: ignore[arg-type]


def test_no_drift_with_irregular_polling() -> None:
    cycle, clock = make(ids(5))
    start = clock.t
    rng = random.Random(42)
    for _ in range(500):
        clock.advance(rng.uniform(0.1, 7.0))
        now = cycle.current()
        assert now is not None
        assert 0 <= now.remaining <= D
        assert (now.started_at - start) % D == 0
        assert now.started_at <= clock.t < now.started_at + D


def test_several_display_times_passed_skips_several_items() -> None:
    cycle, clock = make(ids(10))
    reference, _ = make(ids(10))
    expected = play(reference, 4)
    clock.advance(3 * D + 1)
    now = cycle.current()
    assert now == Now(expected[3], 1_000.0 + 3 * D, D - 1)


def test_automatic_advance_follows_the_cycle_rules() -> None:
    cycle, clock = make(ids(4))
    shown = []
    for _ in range(40):
        shown.append(current_id(cycle))
        clock.advance(D)
    for start in range(0, 40, 4):
        assert sorted(shown[start : start + 4]) == ids(4)
    assert all(a != b for a, b in pairwise(shown))


@pytest.mark.parametrize("count", [1, 3, 1000])
def test_a_long_gap_is_skipped_arithmetically_and_lands_consistently(count: int) -> None:
    cycle, clock = make(ids(count))
    gap = 30 * 24 * 3600 + 4.5
    clock.advance(gap)
    t0 = time.perf_counter()
    now = cycle.current()
    assert time.perf_counter() - t0 < 0.5
    assert now is not None
    assert now.started_at == 1_000.0 + (gap // D) * D
    assert now.remaining == pytest.approx(D - 4.5)
    # Still a sane cycle afterwards: the queue plus what's on screen are distinct ids.
    following = play(cycle, 2 * count + 1)
    assert set(following) == set(ids(count))
    # And the history was filled by the gap: prev goes back to a real id.
    back = cycle.prev()
    assert back is not None and back.id in ids(count)


def test_remaining_is_never_negative_and_never_more_than_the_display_time() -> None:
    cycle, clock = make(ids(3))
    for step in (0.0, 9.999, 0.001, 25.0, 0.0):
        clock.advance(step)
        now = cycle.current()
        assert now is not None
        assert 0 <= now.remaining <= D


def test_a_huge_number_of_display_times_is_skipped_without_stepping_through_them() -> None:
    cycle, clock = make(["a", "b"], display=1.0)
    clock.advance(10_000_000.25)  # ten million display times
    t0 = time.perf_counter()
    now = cycle.current()
    assert time.perf_counter() - t0 < 0.5
    assert now == Now(now.id, 1_000.0 + 10_000_000, 0.75)  # type: ignore[union-attr]


def test_items_skipped_automatically_go_into_history() -> None:
    cycle, clock = make(ids(4), seed=3)
    twin, twin_clock = make(ids(4), seed=3)
    shown = []
    for _ in range(31):  # the twin steps one display time at a time, crossing several cycles
        shown.append(current_id(twin))
        twin_clock.advance(D)
    clock.advance(30 * D)  # the cycle gets there in one jump
    assert current_id(cycle) == shown[-1]
    assert [cycle.prev().id for _ in range(30)] == shown[-2::-1]  # type: ignore[union-attr]


# --- sync --------------------------------------------------------------------------------------------------------


def test_new_ids_play_within_the_current_cycle_after_the_current_position() -> None:
    cycle, _ = make(ids(10))
    played = play(cycle, 4)
    cycle.sync([*ids(10), "new1", "new2"])
    rest = [current_id(cycle), *play(cycle, 9)[1:]]  # the current item plus the 8 still to come
    assert rest[0] == played[-1]  # the current item stays on screen
    assert sorted(played + rest[1:]) == sorted([*ids(10), "new1", "new2"])
    assert "new1" not in played and "new2" not in played


def test_new_ids_go_to_random_places_in_the_rest_of_the_cycle() -> None:
    positions = set()
    for seed in range(30):
        cycle, _ = make(ids(10), seed=seed)
        cycle.sync([*ids(10), "new"])
        positions.add(play(cycle, 11).index("new"))
    assert 0 not in positions  # never before (or instead of) the current item
    assert len(positions) > 3


def test_sync_does_not_restart_the_current_item() -> None:
    cycle, clock = make(ids(5))
    clock.advance(4)
    before = cycle.current()
    cycle.sync([*ids(5), "new"])
    assert cycle.current() == before


def test_sync_with_the_same_set_is_a_no_op() -> None:
    cycle, clock = make(ids(6))
    clock.advance(3)
    before = cycle.current()
    upcoming = cycle.peek_next()
    state = cycle.to_dict()
    cycle.sync(reversed(ids(6)))
    assert cycle.current() == before
    assert cycle.peek_next() == upcoming
    assert cycle.to_dict() == state


def test_removed_ids_leave_at_once() -> None:
    cycle, _ = make(ids(10))
    on_screen = current_id(cycle)
    gone = [i for i in ids(10) if i != on_screen][:5]
    cycle.sync([i for i in ids(10) if i not in gone])
    assert not set(play(cycle, 30)) & set(gone)


def test_removing_the_current_id_starts_the_next_one_now() -> None:
    cycle, clock = make(ids(5))
    clock.advance(4)
    on_screen = current_id(cycle)
    following = cycle.peek_next()
    cycle.sync([i for i in ids(5) if i != on_screen])
    assert cycle.current() == Now(following, clock.t, D)  # type: ignore[arg-type]


def test_removing_the_current_id_at_the_end_of_a_cycle_starts_a_new_cycle() -> None:
    cycle, clock = make(ids(4))
    last = play(cycle, 4)[-1]
    upcoming = cycle.peek_next()
    cycle.sync([i for i in ids(4) if i != last])
    now = cycle.current()
    assert now is not None and now.id != last and now.started_at == clock.t
    assert sorted(play(cycle, 3)) == sorted(i for i in ids(4) if i != last)
    assert upcoming != last


def test_removing_everything_leaves_nothing_then_new_ids_play() -> None:
    cycle, clock = make(ids(3))
    cycle.sync([])
    assert cycle.current() is None
    assert cycle.peek_next() is None
    clock.advance(100)
    cycle.sync(["x"])
    assert cycle.current() == Now("x", clock.t, D)


def test_removed_ids_are_dropped_from_history() -> None:
    cycle, _ = make(ids(5))
    shown = play(cycle, 4)
    cycle.sync([i for i in ids(5) if i != shown[2]])
    back = cycle.prev()
    assert back is not None and back.id == shown[1]


def test_a_removed_id_that_comes_back_is_not_in_history_any_more() -> None:
    cycle, _ = make(ids(5))
    shown = play(cycle, 4)
    cycle.sync([i for i in ids(5) if i != shown[2]])
    cycle.sync(ids(5))
    assert cycle.prev().id == shown[1]  # type: ignore[union-attr]


def test_ids_added_on_the_last_item_of_a_cycle_also_play_in_the_next_cycle() -> None:
    cycle, _ = make(ids(4))
    play(cycle, 4)
    cycle.peek_next()  # the next cycle's order is decided now...
    cycle.sync([*ids(4), "new"])  # ...and must still include the newcomer
    assert cycle.peek_next() == "new"
    following = [cycle.next().id for _ in range(6)]  # type: ignore[union-attr]
    assert following[0] == "new"
    assert sorted(following[1:]) == sorted([*ids(4), "new"])


def test_a_removed_id_that_comes_back_joins_the_rest_of_the_cycle() -> None:
    cycle, _ = make(ids(5))
    shown = play(cycle, 2)
    cycle.sync([i for i in ids(5) if i != shown[0]])
    cycle.sync(ids(5))
    rest = play(cycle, 5)[1:]  # the 3 still to come plus the returned one, then the cycle ends
    assert shown[0] in rest


def test_sync_scales_to_a_few_thousand_items() -> None:
    cycle, _ = make(ids(5000))
    library = ids(5000)
    t0 = time.perf_counter()
    for k in range(50):
        cycle.sync([*library, f"extra{k}"])
        cycle.current()
    assert time.perf_counter() - t0 < 1.0


# --- next / prev -------------------------------------------------------------------------------------------------


def test_next_moves_on_and_restarts_the_display_time() -> None:
    cycle, clock = make(ids(5))
    clock.advance(7)
    expected = cycle.peek_next()
    assert cycle.next() == Now(expected, clock.t, D)  # type: ignore[arg-type]


def test_next_at_the_end_of_a_cycle_starts_a_new_shuffled_cycle() -> None:
    for seed in range(50):
        cycle, _ = make(ids(3), seed=seed)
        shown = play(cycle, 6)
        assert sorted(shown[3:]) == ids(3)
        assert shown[3] != shown[2]


def test_prev_returns_to_what_was_on_screen_and_restarts_its_time() -> None:
    cycle, clock = make(ids(5))
    shown = play(cycle, 3)
    clock.advance(4)
    assert cycle.prev() == Now(shown[1], clock.t, D)


def test_repeated_prev_walks_back_further() -> None:
    cycle, _ = make(ids(8))
    shown = play(cycle, 5)
    back = [cycle.prev() for _ in range(4)]
    assert [n.id for n in back if n] == shown[3::-1]


def test_prev_includes_items_that_advanced_automatically() -> None:
    cycle, clock = make(ids(5))
    first = current_id(cycle)
    clock.advance(D)
    second = current_id(cycle)
    cycle.next()
    assert [cycle.prev().id, cycle.prev().id] == [second, first]  # type: ignore[union-attr]


def test_prev_with_no_history_stays_and_restarts_the_time() -> None:
    cycle, clock = make(ids(3))
    on_screen = current_id(cycle)
    clock.advance(6)
    assert cycle.prev() == Now(on_screen, clock.t, D)


def test_prev_past_the_start_of_history_stays_on_the_oldest() -> None:
    cycle, _ = make(ids(5))
    shown = play(cycle, 2)
    cycle.prev()
    assert cycle.prev().id == shown[0]  # type: ignore[union-attr]


def test_prev_skips_ids_no_longer_playable() -> None:
    cycle, _ = make(ids(6))
    shown = play(cycle, 5)
    cycle.sync([i for i in ids(6) if i not in (shown[3], shown[2])])
    assert cycle.prev().id == shown[1]  # type: ignore[union-attr]


def test_history_is_capped_at_200() -> None:
    cycle, _ = make(ids(300))
    shown = play(cycle, 260)
    back = [cycle.prev().id for _ in range(210)]  # type: ignore[union-attr]
    assert back[:200] == shown[-2:-202:-1]
    assert set(back[200:]) == {shown[-201]}  # history exhausted: stays put


def test_next_after_prev_continues_the_cycle_where_it_was_going() -> None:
    cycle, _ = make(ids(6))
    shown = play(cycle, 3)  # a, b, c on screen
    coming = cycle.peek_next()
    cycle.prev()  # b again, as a detour
    cycle.prev()  # a
    assert cycle.peek_next() == coming
    assert current_id(cycle) == shown[0]
    assert cycle.next().id == coming  # type: ignore[union-attr]
    # The cycle still plays every id exactly once.
    assert sorted(shown + play(cycle, 3)) == ids(6)


def test_automatic_advance_after_prev_also_continues_the_cycle() -> None:
    cycle, clock = make(ids(6))
    play(cycle, 3)
    coming = cycle.peek_next()
    cycle.prev()
    clock.advance(D)
    assert current_id(cycle) == coming


def test_the_detour_item_goes_into_history_when_left() -> None:
    cycle, _ = make(ids(6))
    shown = play(cycle, 3)
    cycle.prev()  # shown[1]
    cycle.next()
    assert cycle.prev().id == shown[1]  # type: ignore[union-attr]
    assert cycle.prev().id == shown[0]  # type: ignore[union-attr]


def test_prev_onto_the_id_that_starts_the_next_cycle_does_not_repeat_it() -> None:
    for seed in range(50):
        cycle, _ = make(ids(3), seed=seed)
        shown = play(cycle, 3)
        cycle.peek_next()  # decide the next cycle's order
        cycle.prev()
        cycle.prev()  # back on shown[0]
        on_screen = current_id(cycle)
        assert on_screen == shown[0]
        upcoming = cycle.peek_next()
        assert upcoming != on_screen
        assert cycle.next().id == upcoming  # type: ignore[union-attr]


# --- display time ------------------------------------------------------------------------------------------------


def test_a_longer_display_time_takes_effect_for_the_current_item() -> None:
    cycle, clock = make(ids(3))
    first = cycle.current()
    clock.advance(8)
    cycle.display_seconds = 60
    assert cycle.display_seconds == 60
    assert cycle.current() == Now(first.id, first.started_at, 52)  # type: ignore[union-attr]
    clock.advance(51)
    assert current_id(cycle) == first.id  # type: ignore[union-attr]


def test_a_shorter_display_time_takes_effect_for_the_current_item() -> None:
    cycle, clock = make(ids(3), display=60)
    first = cycle.current()
    clock.advance(8)
    cycle.display_seconds = 10
    assert cycle.current() == Now(first.id, first.started_at, 2)  # type: ignore[union-attr]


def test_a_display_time_shorter_than_already_shown_moves_on_now() -> None:
    cycle, clock = make(ids(3), display=60)
    clock.advance(30)
    coming = cycle.peek_next()
    cycle.display_seconds = 10
    assert cycle.current() == Now(coming, clock.t, 10)  # type: ignore[arg-type]


# --- peek_next ---------------------------------------------------------------------------------------------------


def test_peek_next_names_what_next_shows_across_cycle_boundaries() -> None:
    cycle, _ = make(ids(4))
    for _ in range(20):
        expected = cycle.peek_next()
        assert cycle.peek_next() == expected  # stable when asked twice
        assert cycle.next().id == expected  # type: ignore[union-attr]


def test_peek_next_names_what_the_automatic_advance_shows_across_cycle_boundaries() -> None:
    cycle, clock = make(ids(4))
    for _ in range(20):
        expected = cycle.peek_next()
        clock.advance(D)
        assert current_id(cycle) == expected


def test_peek_next_survives_removing_an_unrelated_id_at_the_end_of_a_cycle() -> None:
    cycle, _ = make(ids(5))
    shown = play(cycle, 5)
    expected = cycle.peek_next()
    unrelated = next(i for i in shown[:4] if i != expected)
    cycle.sync([i for i in ids(5) if i != unrelated])
    assert cycle.peek_next() == expected
    assert cycle.next().id == expected  # type: ignore[union-attr]


def test_peek_next_of_a_single_item_is_itself() -> None:
    cycle, _ = make(["only"])
    assert cycle.peek_next() == "only"


# --- saving and resuming -----------------------------------------------------------------------------------------


def roundtrip(cycle: Cycle, clock: Clock, seed: int = 99) -> Cycle:
    data = json.loads(json.dumps(cycle.to_dict()))
    return Cycle.from_dict(data, now=clock, rng=random.Random(seed))


def test_to_dict_from_dict_resumes_the_same_item_and_start() -> None:
    cycle, clock = make(ids(8))
    play(cycle, 3)
    clock.advance(4)
    restored = roundtrip(cycle, clock)
    assert restored.current() == cycle.current()
    assert restored.display_seconds == D


def test_a_resumed_cycle_continues_the_same_order_and_history() -> None:
    cycle, clock = make(ids(8))
    play(cycle, 3)
    restored = roundtrip(cycle, clock)
    # The rest of this cycle is kept; the next cycle is shuffled afresh (nobody has seen it yet).
    assert [restored.next().id for _ in range(5)] == [cycle.next().id for _ in range(5)]  # type: ignore[union-attr]
    assert [restored.prev().id for _ in range(7)] == [cycle.prev().id for _ in range(7)]  # type: ignore[union-attr]


def test_a_resumed_cycle_keeps_a_peeked_next_cycle() -> None:
    cycle, clock = make(ids(4))
    play(cycle, 4)
    expected = cycle.peek_next()
    restored = roundtrip(cycle, clock)
    assert restored.next().id == expected  # type: ignore[union-attr]


def test_a_resumed_cycle_catches_up_with_time_spent_down() -> None:
    cycle, clock = make(ids(8))
    data = json.loads(json.dumps(cycle.to_dict()))
    expected = play(cycle, 4)[3]
    clock.advance(3 * D + 2)
    restored = Cycle.from_dict(data, now=clock, rng=random.Random(5))
    assert restored.current() == Now(expected, 1_000.0 + 3 * D, D - 2)


def test_a_resumed_cycle_does_not_replay_items_already_played_this_cycle() -> None:
    cycle, clock = make(ids(6))
    played = play(cycle, 3)
    restored = roundtrip(cycle, clock)
    restored.sync(ids(6))
    assert sorted(played + play(restored, 4)[1:]) == ids(6)


def test_a_resumed_cycle_drops_ids_that_sync_no_longer_has() -> None:
    cycle, clock = make(ids(6))
    shown = play(cycle, 3)
    restored = roundtrip(cycle, clock)
    restored.sync([i for i in ids(6) if i not in (shown[2], shown[1])])
    now = restored.current()
    assert now is not None and now.id not in (shown[1], shown[2]) and now.started_at == clock.t
    assert restored.prev().id == shown[0]  # type: ignore[union-attr]
    assert not set(play(restored, 20)) & {shown[1], shown[2]}


def test_an_empty_cycle_round_trips() -> None:
    cycle, clock = make()
    restored = roundtrip(cycle, clock)
    assert restored.current() is None
    restored.sync(["a"])
    assert restored.current() == Now("a", clock.t, D)
