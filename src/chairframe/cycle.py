"""The cycle: which item is on screen now and for how long. Pure logic, no I/O; the clock is injected.

Owned by the cycle work. Contract:

    Cycle(display_seconds: float, now: Callable[[], float] = time.time, rng: random.Random | None = None)

    cycle.sync(ids: Iterable[str]) -> None
        The set of playable item ids right now (ready files in switched-on albums). Ids not in the cycle yet are
        put into the REST of the current cycle at random places (never before the current position). Ids no
        longer playable leave the cycle at once; if the current one leaves, the next one starts now.
        An empty set leaves nothing on screen (current() -> None).

    cycle.current() -> Now | None
        Advances by wall-clock time first: when the current item's display time is used up, the next one starts
        at the moment the previous one ended (so the timing doesn't drift with poll times). After a long gap
        (server down for days) it must not loop millions of times: skip ahead arithmetically.
        At the end of a cycle a new one starts in a fresh shuffled order that never begins with the item that
        just ended (if there are at least 2 items).

    cycle.peek_next() -> str | None       the id that will follow the current one (for the frame's prefetch)
    cycle.next() -> Now | None            on to the next item in the cycle; restarts the display time
    cycle.prev() -> Now | None            back to what was actually on screen before (history, at most 200 deep,
                                          skipping ids that are no longer playable); restarts the display time.
                                          With no history: stays on the current item and restarts its time.
    cycle.display_seconds                  settable property; takes effect for the current item at once
                                          (remaining = new display time - time already shown, floored at 0)

    cycle.to_dict() -> dict / Cycle.from_dict(d, now=..., rng=...) -> Cycle
        JSON-safe, so the frame resumes where it left off after a restart.

    Now: frozen dataclass(id: str, started_at: float, remaining: float)  # remaining seconds, >= 0

The model behind this is described in the Cycle class docstring.
"""

from __future__ import annotations

import math
import random
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from typing import Any

HISTORY_DEPTH = 200
_FORMAT = 1


@dataclass(frozen=True, slots=True)
class Now:
    id: str
    started_at: float
    remaining: float


class Cycle:
    """Which item is on screen and for how long.

    The state is: the item on screen (``current``, with ``started_at``), the ``queue`` of ids still to come in this
    cycle, the set of ``members`` (every playable id; members not in the queue and not current have already played
    this cycle), and a ``history`` stack of ids that were on screen before.

    * Advancing (automatically when the display time is used up, or by ``next()``) pushes the outgoing id onto the
      history and takes the head of the queue. When the queue is empty a new cycle starts: every member in a fresh
      shuffled order, never starting with the id that was on screen.
    * ``prev()`` pops the history (dropping ids no longer playable) and shows that id. It is a detour outside the
      cycle order: the queue is untouched, and prev does not push the id it leaves (so repeated prev walks further
      back instead of toggling). ``next()`` -- or the automatic advance -- after ``prev()`` pushes the detour item
      onto the history and continues with the head of the queue, i.e. where the cycle was going before prev; the
      item that was on screen when prev was pressed counts as played.
    * The next cycle's order is decided the first time it is needed (``peek_next()`` on the last item of a cycle,
      or the cycle actually ending) and kept, so ``peek_next()`` always names what ``next()`` will show, unless
      ``sync()`` changes the set of ids in between.
    * ``sync()`` with new ids inserts them into the queue at random places; ids that left are dropped from the
      queue, the history and the cached next-cycle order. If the current id left, the head of the queue starts now
      (without going into the history).
    * Shortening the display time below what the current item has already been shown ends it now: the next item
      starts at once (so ``remaining`` is never negative and no item is shortened retroactively).
    """

    def __init__(
        self,
        display_seconds: float,
        now: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> None:
        self._display = _positive(display_seconds)
        self._now = now
        self._rng = rng if rng is not None else random.Random()
        self._members: set[str] = set()
        self._current: str | None = None
        self._started_at = 0.0
        self._queue: deque[str] = deque()
        self._upcoming: list[str] | None = None  # the next cycle's order, once decided
        self._history: deque[str] = deque(maxlen=HISTORY_DEPTH)
        self._held_at: float | None = None  # time stands still for the cycle from here (a notification shows)

    # --- public interface ---------------------------------------------------------------------------------------

    @property
    def display_seconds(self) -> float:
        return self._display

    @display_seconds.setter
    def display_seconds(self, seconds: float) -> None:
        seconds = _positive(seconds)
        self._catch_up()
        self._display = seconds
        if self._current is not None and self._time() - self._started_at >= seconds:
            self._step(self._time())

    def sync(self, ids: Iterable[str]) -> None:
        """Make the playable set exactly ``ids``: new ones join the rest of this cycle, gone ones leave now."""
        wanted = set(ids)
        if wanted == self._members:
            return
        self._catch_up()
        removed = self._members - wanted
        added = wanted - self._members
        self._members = wanted
        if removed:
            self._drop(removed)
        if added:
            self._insert_into_queue(added)
            self._upcoming = None  # the next cycle must include them too; decided afresh when needed
        if self._current is None and self._members:
            self._step(self._time(), remember=False)

    def current(self) -> Now | None:
        self._catch_up()
        if self._current is None:
            return None
        shown = self._time() - self._started_at
        remaining = min(self._display, max(0.0, self._display - shown))
        return Now(self._current, self._started_at, remaining)

    def peek_next(self) -> str | None:
        self._catch_up()
        if self._current is None:
            return None
        if self._queue:
            return self._queue[0]
        return self._next_cycle()[0]

    def next(self) -> Now | None:
        self._catch_up()
        if self._current is None:
            return None
        self._step(self._time())
        return self.current()

    def prev(self) -> Now | None:
        self._catch_up()
        if self._current is None:
            return None
        while self._history:
            candidate = self._history.pop()
            if candidate in self._members:
                self._current = candidate
                break
        self._started_at = self._time()
        return self.current()

    @property
    def held(self) -> bool:
        return self._held_at is not None

    def hold(self, at: float | None = None) -> None:
        """Stops the clock for the current item (from ``at``, default now): a notification is on screen."""
        if self._held_at is None:
            at = self._now() if at is None else min(at, self._now())
            self._catch_up_to(at)
            self._held_at = at

    def release(self, at: float | None = None) -> None:
        """Starts the clock again; the current item gets back the time it had left when held. ``at`` is when the
        hold really ended (default now), for a release noticed later."""
        if self._held_at is None:
            return
        at = self._now() if at is None else min(max(at, self._held_at), self._now())
        self._started_at += at - self._held_at
        self._held_at = None

    def to_dict(self) -> dict[str, Any]:
        self._catch_up()
        started_at = self._started_at
        if self._held_at is not None:  # saved as if released now: a restart forgets the notification
            started_at += self._now() - self._held_at
        return {
            "format": _FORMAT,
            "display_seconds": self._display,
            "members": sorted(self._members),
            "current": self._current,
            "started_at": started_at,
            "queue": list(self._queue),
            "upcoming": self._upcoming,
            "history": list(self._history),
        }

    @classmethod
    def from_dict(
        cls,
        d: dict[str, Any],
        now: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> Cycle:
        cycle = cls(float(d["display_seconds"]), now=now, rng=rng)
        members = {str(i) for i in d["members"]}
        current = d["current"]
        cycle._members = members
        cycle._current = str(current) if current in members else None
        cycle._started_at = float(d["started_at"])
        cycle._queue = deque(str(i) for i in d["queue"] if i in members)
        upcoming = d.get("upcoming")
        if upcoming is not None:
            cycle._upcoming = [str(i) for i in upcoming if i in members] or None
        cycle._history.extend(str(i) for i in d["history"] if i in members)
        if cycle._current is None and members:
            cycle._step(now(), remember=False)
        return cycle

    # --- internals ----------------------------------------------------------------------------------------------

    def _step(self, started_at: float, *, remember: bool = True) -> None:
        """Show the next id (head of the queue, or the first of a new cycle) from ``started_at``."""
        if remember and self._current is not None:
            self._history.append(self._current)
        if not self._queue:
            self._start_cycle()
        self._current = self._queue.popleft()
        self._started_at = started_at

    def _start_cycle(self) -> None:
        self._queue = deque(self._next_cycle())
        self._upcoming = None

    def _next_cycle(self) -> list[str]:
        """The next cycle's order: decided once, then kept until the cycle starts or the ids change."""
        if self._upcoming is None:
            self._upcoming = list(self._members)
            self._rng.shuffle(self._upcoming)
        order = self._upcoming
        if len(order) >= 2 and order[0] == self._current:  # checked again: prev() may have changed current
            swap = self._rng.randrange(1, len(order))
            order[0], order[swap] = order[swap], order[0]
        return order

    def _time(self) -> float:
        """The cycle's clock: wall-clock time, standing still while held."""
        return self._held_at if self._held_at is not None else self._now()

    def _catch_up(self) -> None:
        """Advance by wall-clock time: whole display times passed since the current item started."""
        self._catch_up_to(self._time())

    def _catch_up_to(self, now: float) -> None:
        if self._current is None:
            return
        steps = math.floor((now - self._started_at) / self._display)
        if steps > 0:
            self._advance(steps)

    def _advance(self, steps: int) -> None:
        """Advance ``steps`` items back to back, in time proportional to the library, not to ``steps``.

        Within a cycle the queue is walked without touching the clock. Whole cycles in the middle of a long gap
        were never seen, so they are skipped by count alone; only enough of the last cycles are played through to
        fill the history.
        """
        end = self._started_at + steps * self._display
        cycle_length = len(self._members)
        cycles_to_play = HISTORY_DEPTH // cycle_length + 2
        while steps > 0:
            if steps <= len(self._queue):
                self._jump(steps)
                break
            steps -= len(self._queue) + 1
            if self._queue:
                self._jump(len(self._queue))  # onto the cycle's last item, which the next must not start with
            self._step(end)  # the first item of a new cycle
            whole = steps // cycle_length
            if whole > cycles_to_play:
                steps -= (whole - cycles_to_play) * cycle_length
        self._started_at = end

    def _jump(self, steps: int) -> None:
        """Move ``steps`` (1..len(queue)) items along the queue, recording the last ones shown in the history."""
        assert self._current is not None
        self._history.append(self._current)
        self._history.extend(islice(self._queue, max(0, steps - 1 - HISTORY_DEPTH), steps - 1))
        for _ in range(steps - 1):
            self._queue.popleft()
        self._current = self._queue.popleft()

    def _drop(self, removed: set[str]) -> None:
        self._queue = deque(i for i in self._queue if i not in removed)
        self._history = deque((i for i in self._history if i not in removed), maxlen=HISTORY_DEPTH)
        if self._upcoming is not None:
            self._upcoming = [i for i in self._upcoming if i not in removed] or None
        if self._current in removed:
            self._current = None
            if self._members:
                self._step(self._time(), remember=False)

    def _insert_into_queue(self, added: set[str]) -> None:
        """Put ``added`` at random places in the queue (the rest of this cycle), in O(len(queue) + len(added))."""
        newcomers = sorted(added)  # sorted so a seeded rng gives the same result every run
        self._rng.shuffle(newcomers)
        total = len(self._queue) + len(newcomers)
        slots = set(self._rng.sample(range(total), len(newcomers)))
        old = iter(self._queue)
        new = iter(newcomers)
        self._queue = deque(next(new) if i in slots else next(old) for i in range(total))


def _positive(seconds: float) -> float:
    if not seconds > 0:
        raise ValueError(f"display time must be positive, got {seconds!r}")
    return float(seconds)
