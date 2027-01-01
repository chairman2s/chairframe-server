"""One event, every state its link to a calendar can be in, times what people and lost answers can do to it.

The rule (docs/family.md, Sync): the last thing a person did holds. When two did something without knowing of each
other, an event that somebody wants (made, changed, put back) wins over a delete. What the network does decides nothing:
a create or a delete that arrives late, or whose answer is lost, is neither a person's edit nor a person's delete.
Where nobody can know whether it was the network or a person, the event stays: REAPPEARS says where that brings one back
that nobody put back.
"""

from __future__ import annotations

import contextlib
import copy
import itertools
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_family_sync import HOME, House

from chairframe.family import sync as sync_
from chairframe.family.model import Changed, Changes, Remote, Series, ServerClock, ServiceDown


class Refused(ServiceDown):
    """As Outlook's: there is no use in asking again."""


class Killed(BaseException):
    """The program ends here."""


class Plain:
    """A calendar that does as it is told, and a network that need not. An id outlives a delete, as with a bin."""

    def __init__(self, kind: str = "outlook") -> None:
        """`kind`: google: an id is used once, is made of the key, and what nobody has touched since it was made says
        so; outlook: another id each time; apple: the same file each time, with the mark of the create that made it."""
        self.kind = kind
        self.ids: set[str] = set()
        self.made: Any = None
        self.used: Any = None
        self.deletes: Any = None
        self.creates: Any = None
        self.doubted: dict[str, Remote] = {}
        self.still: Any = None
        self.seen: Any = None
        self.found: Any = None
        self.asleep: Any = None
        self.recall: Any = None
        self.server_clock: Any = ServerClock(lambda: 0.0)
        self.arrived: dict[str, Any] = {}
        self.events: dict[str, Remote] = {}
        self.bin: dict[str, Remote] = {}
        self.n = self.asked = 0
        self.down = False
        # What happens to the next writes: lost (done, no answer), late (done in a while, no answer), half (a create is
        # done and answered, and which version it is cannot be read)
        self.net = ""
        self.blind = False
        self.refuses = ""  # titles with this in them
        self.unfit = self.quick = ""
        self.told: list[str] = []  # what the next list says was deleted
        self.later: list[Any] = []
        self.soon: list[Any] = []
        self.clock = lambda: 0.0
        self.same = False  # an event that is put back has the version it had
        self.meanwhile: Any = None  # what somebody does when the next list is on its way to us

    # people

    def touch(self, r: Remote) -> Remote:
        self.n += 1
        return replace(r, etag=f"v{self.n}", updated=self.clock(), untouched=False)

    def one(self) -> str:
        there = [r for r in self.events.values() if r.series.title != "Later"]
        if len(there) != 1:
            pytest.skip("this calendar has nothing to do that to" if not there else "which of the two?")
        (i,) = [i for i, r in self.events.items() if r.series.title != "Later"]
        return i

    def delete_(self) -> None:
        i = self.one()
        self.bin = {i: self.events.pop(i)}

    def restore(self) -> None:
        if not self.bin:
            pytest.skip("nobody can put back what was not there")
        ((i, r),) = self.bin.items()
        if i in self.events:
            pytest.skip("a file of that name is there")
        self.events[i], self.bin = r if self.same else self.touch(r), {}

    def copy(self) -> None:
        """Our key and mark and all, as Outlook does. An event of its own."""
        r = self.events[self.one()]
        self.n += 1
        i = f"id{self.n}"
        key, born = ("", "") if self.kind != "outlook" else (r.key, r.born)
        s = replace(r.series, title="Later")
        self.events[i] = self.touch(replace(r, remote_id=i, uid=f"uid{i}", key=key, born=born, series=s))

    def edit(self, title: str) -> None:
        i = self.one()
        r = self.events[i]
        self.events[i] = self.touch(replace(r, series=replace(r.series, title=title)))

    def arrive(self, n: int = 99) -> None:
        for do in self.later[:n]:
            with contextlib.suppress(Changed):
                do()
        del self.later[:n]

    # the service

    def _write(self, do: Any, make: bool = False) -> Any:
        """What we ask for can arrive when we have looked again already: a create can, when it was slow there. A change
        or a delete is taken to be there before that."""
        self.acted = True
        if self.net == "late":
            (self.later if make else self.soon).append(do)
            raise ServiceDown("no answer")
        out = do()
        if self.net == "lost" or (self.net == "half" and not make):
            raise ServiceDown("no answer")
        return out

    def _up(self, reading: bool = False) -> None:
        if self.down or (reading and self.blind and self.net == "half"):
            raise ServiceDown("away")

    def changes(self, token: str | None) -> Changes:
        self._up()
        while self.soon:
            self.soon.pop(0)()
        gone, self.told = [Remote(i, deleted=True) for i in self.told if i not in self.events], []
        out = Changes([copy.deepcopy(r) for r in self.events.values()] + gone, "t", True)
        if self.meanwhile:
            self.meanwhile, act = None, self.meanwhile
            act()
        return out

    def get(self, remote_id: str) -> Remote | None:
        self._up(reading=True)
        return copy.deepcopy(self.events.get(remote_id))

    def fits(self, series: Series) -> str | None:
        return "It does not fit" if self.unfit and self.unfit in series.title else None

    def create(self, key: str, series: Series) -> Remote:
        self._up()
        if self.refuses and self.refuses in series.title:
            raise Refused("It is refused")

        deleted = [x for x in sorted(self.ids) if x.startswith(f"{key} ") and x not in self.events]
        self.asked += 1
        mark, asked = f"b{self.asked}", self.clock()
        if self.kind != "google":
            self.creates(mark, key if self.kind == "apple" else "")

        def do() -> Remote:
            if there := [r for r in self.events.values() if r.key == key]:
                return copy.deepcopy(there[0])
            self.n += 1
            i = {"apple": key, "google": f"{key} {len(deleted)}"}.get(self.kind, f"id{self.n}")
            if i in self.ids:
                raise Changed("this id is used up", gone=True)
            if self.kind == "google":
                self.ids.add(i)
            made = self.touch(Remote(i, "", key, f"uid{i}", series=copy.deepcopy(series)))
            if self.kind == "apple":
                self.events[i] = replace(made, mark=mark, updated=asked)
            else:
                self.events[i] = replace(
                    made, untouched=self.kind == "google", born=mark, mark=mark if self.kind == "outlook" else ""
                )
            return copy.deepcopy(self.events[i])

        out = self._write(do, make=True)
        self.made(out.remote_id, mark if mark in (out.born, out.mark) else "")
        if self.net == "half":
            self.blind = True
            raise ServiceDown("no version")
        for i in deleted:
            self.used(i)
        return out

    def _same(self, remote: Remote) -> Remote:
        there = self.events.get(remote.remote_id)
        if there is None or there.etag != remote.etag:
            raise Changed("changed", gone=there is None)
        return there

    def extras(self, raw: Any) -> Any:
        return None

    def update(self, remote: Remote, series: Series) -> Remote:
        self._up()
        there = self._same(remote)
        if self.refuses and self.refuses in series.title:
            raise Refused("It is refused")

        def do() -> Remote:
            if self.events.get(there.remote_id, there).etag != there.etag or there.remote_id not in self.events:
                return remote  # somebody was first
            self.events[there.remote_id] = self.touch(replace(there, series=copy.deepcopy(series)))
            return copy.deepcopy(self.events[there.remote_id])

        return self._write(do)

    def delete(self, remote: Remote) -> None:
        self._up()
        if self.quick and remote.remote_id in self.events:  # someone is, and the service does not look
            self.edit(self.quick)
            self.quick, left = "", self.events.pop(remote.remote_id)
            self.bin = {left.remote_id: left}
            raise Changed("changed just before", gone=True, left=copy.deepcopy(left))
        if remote.remote_id not in self.events:
            if self.net:
                raise ServiceDown("no answer")
            return
        there = self._same(remote)
        if self.net == "reads":
            raise Killed
        if self.deletes:
            self.deletes()

        def do() -> None:
            if self.events.get(there.remote_id, there).etag == there.etag and there.remote_id in self.events:
                self.bin = {there.remote_id: self.events.pop(there.remote_id)}

        self._write(do)


class Family(House):
    """The hub, the calendar A whose link is looked at, and another one, B."""

    def __init__(self, path: Path, kind: str = "outlook") -> None:
        self.a, self.b = Plain(kind), Plain()
        super().__init__(path)
        for x in (self.a, self.b):
            x.clock = self.clock
        self.link_a = self.sync.add_account("a", "", "A")
        self.link_b = self.sync.add_account("b", "", "B")

    def open(self) -> None:
        super().open()
        self.sync.services |= {"a": lambda _: self.a, "b": lambda _: self.b}

    def step(self, account: str) -> Any:
        report = super().step(account)
        self.kept_there = getattr(self, "kept_there", 0) + report.kept
        return report

    def make(self) -> None:
        self.football(rrule="")

    def rounds(self, n: int = 5) -> None:
        for _ in range(n):
            self.now += 4000  # what was refused is tried again
            self.step(self.link_b)
            late = len(self.a.later)
            self.step(self.link_a)
            self.a.arrive(late)  # the event has been looked at once more in between

    def state(self) -> str:
        with self.sync._tx() as db:
            link = self.sync._link(db, "account=? AND key='e1'", self.link_a)
        if link is None:
            return "none"
        marks = [m for m, on in (("asked", link.intents), ("pending", link.pending), ("why", link.why)) if on]
        return " ".join([link.state, *marks])


# -- the states --------------------------------------------------------------------------------------------------------


def unknown(f: Family) -> None:
    f.a.down = True
    f.make()
    f.rounds(1)


def asked_late(f: Family) -> None:
    f.a.net = "late"
    f.make()
    f.rounds(1)


def asked_lost(f: Family) -> None:
    f.a.net = "lost"
    f.make()
    f.rounds(1)


def refused(f: Family) -> None:
    f.a.refuses = "Football"
    f.make()
    f.rounds(1)


def refused_again(f: Family) -> None:
    """It was there, somebody deleted it there while it was changed here, and the changed one is refused."""
    live(f)
    f.a.refuses = "Odd"
    f.a.delete_()
    f.edit("events", "e1", title="Odd")
    f.rounds(2)


def unfit_again(f: Family) -> None:
    live(f)
    f.a.unfit = "Odd"
    f.a.delete_()
    f.edit("events", "e1", title="Odd")
    f.rounds(2)


def made_again(f: Family) -> None:
    """The same, and the changed one is made there as an event of its own."""
    live(f)
    f.a.delete_()
    f.edit("events", "e1", title="Changed")
    f.rounds(2)
    assert (f.a.one() in f.a.bin) == (f.a.kind == "apple") and f.a.bin


def made_again_lost(f: Family) -> None:
    live(f)
    f.a.delete_()
    f.edit("events", "e1", title="Changed")
    f.a.net = "lost"
    f.step(f.link_a)
    f.step(f.link_b)


def made_again_late(f: Family) -> None:
    live(f)
    f.a.delete_()
    f.edit("events", "e1", title="Changed")
    f.a.net = "late"
    f.step(f.link_a)
    f.step(f.link_b)


def half(f: Family) -> None:
    """Made there and answered, and all that we were told is that it is there."""
    f.a.net = "half"
    f.make()
    f.rounds(1)


def made_again_half(f: Family) -> None:
    live(f)
    f.a.delete_()
    f.edit("events", "e1", title="Changed")
    f.a.net = "half"
    f.step(f.link_a)
    f.step(f.link_b)


def live(f: Family) -> None:
    f.make()
    f.rounds(2)


def imported(f: Family) -> None:
    """Made there by a person: it carries no key of ours."""
    s = Series("Football", "2027-01-05T17:00", "2027-01-05T18:00", False, HOME)
    f.a.events["id1"] = f.a.touch(Remote("id1", "", None, "theirs", series=s))
    f.rounds(2)


def pending(f: Family) -> None:
    """Changed here, and not told there yet."""
    live(f)
    f.a.net = "late"
    f.edit("events", "e1", title="Changed")
    f.step(f.link_a)
    f.step(f.link_b)
    f.a.soon.clear()


def pending_lost(f: Family) -> None:
    live(f)
    f.a.net = "lost"
    f.edit("events", "e1", title="Changed")
    f.step(f.link_a)
    f.step(f.link_b)


def unfit(f: Family) -> None:
    """There, and what it has become here does not fit."""
    live(f)
    f.a.unfit = "Odd"
    f.edit("events", "e1", title="Odd")
    f.rounds(1)


def gone(f: Family) -> None:
    live(f)
    f.delete("events", "e1")
    f.rounds(2)


def gone_there(f: Family) -> None:
    live(f)
    f.a.delete_()
    f.rounds(2)


def going_lost(f: Family) -> None:
    """Deleted here; the delete there was done, and nobody told us."""
    live(f)
    f.delete("events", "e1")
    f.a.net = "lost"
    f.step(f.link_a)


def going_late(f: Family) -> None:
    live(f)
    f.delete("events", "e1")
    f.a.net = "late"
    f.step(f.link_a)


# state → what the link says, and what A has: the event, only its bin has it, or nothing
STATES: dict[Any, tuple[str, str]] = {
    unknown: ("none", ""),
    asked_late: ("new asked pending", ""),
    asked_lost: ("new asked pending", "event"),
    refused: ("new asked pending why", ""),
    refused_again: ("new asked pending why", "bin"),
    unfit_again: ("new why", "bin"),
    made_again: ("live", "event"),
    made_again_lost: ("new asked pending", "event"),
    made_again_late: ("new asked pending", "bin"),
    half: ("live asked pending", "event"),
    made_again_half: ("live asked pending", "event"),
    live: ("live", "event"),
    imported: ("", "event"),
    pending: ("live asked pending", "event"),
    pending_lost: ("live asked pending", "event"),
    unfit: ("live why", "event"),
    gone: ("gone", "bin"),
    gone_there: ("gone", "bin"),
    going_lost: ("live asked pending", "bin"),
    going_late: ("live asked pending", "event"),
}
DELETED = {gone, gone_there, going_lost, going_late}  # a person has deleted it already
# Nobody here can know whether A had what was last sent, so a delete there may not have known of it
UNSURE = {asked_lost, asked_late, made_again_lost, made_again_late, pending, pending_lost, unfit}

# What we made there arrived, and we have never seen it
UNSEEN = {asked_lost, asked_late, made_again_lost, made_again_late}

# -- what is done, and what must come of it. "|": the calendars are read in between; "+": nobody knew of the other -----

LIVES, GONE, REAPPEARS = "lives", "gone", "reappears"
TABLE = {
    "nothing": LIVES,
    "delete here": GONE,
    "delete A": GONE,  # LIVES when UNSURE
    "delete B": GONE,
    "delete here | restore here": LIVES,
    "delete here | restore A": LIVES,
    "delete here | restore B": LIVES,
    "delete A | restore A": LIVES,
    "delete A | restore B": LIVES,
    "delete A | restore here": LIVES,
    "delete B | restore A": LIVES,
    "delete B | restore B": LIVES,
    "delete B | restore here": LIVES,
    "delete here + restore here": LIVES,
    "delete A + restore A": LIVES,
    "delete B + restore B": LIVES,
    "delete here + edit A": LIVES,
    "delete B + edit A": LIVES,
    "delete A + edit here": LIVES,
    "delete A + edit B": LIVES,
    "delete here + delete A": GONE,
    "delete here + delete A | restore A": LIVES,
    "delete A + delete B | restore A": LIVES,
    "delete here | restore A | delete here": GONE,
    "delete here + edit A | restore here": LIVES,
    "delete here | restore A | restore here": LIVES,
    "delete A | restore A | restore here": LIVES,
    "delete A | restore A | delete A": GONE,
    "delete A | restore A | delete B": GONE,
    "delete here | restore A | delete A | restore A": LIVES,
    "delete here + delete A | restore A | restore A": LIVES,
}
AFTER_A_DELETE = {
    "nothing": GONE,
    "restore here": LIVES,
    "restore A": LIVES,
    "restore B": LIVES,
    "restore A | delete here": GONE,
    "restore A | restore here": LIVES,
    "restore A | delete A": GONE,
    "restore here | delete A": GONE,
    "restore A + restore here": LIVES,
    "restore A + restore B": LIVES,
    "restore A | delete here | restore A": LIVES,
}


# The one that was deleted there is put back beside the one that we made in its place
BESIDE = {
    "restore A": LIVES,
    "restore A | delete A": GONE,
    "restore A | delete here": GONE,
    "restore A | delete B": GONE,
    "restore A + edit here": LIVES,
    "restore A + edit B": LIVES,
    "restore A + delete here": LIVES,
    "restore A + delete B": LIVES,
    "restore A + edit new": LIVES,
    "restore A + delete new": LIVES,
    "edit new + restore A": LIVES,
    "edit new | restore A": LIVES,
    "edit new | restore A | delete here": GONE,
}
AGAIN = {made_again, made_again_lost, made_again_late, made_again_half}


# "list, X": X is done here while we work through a list of A that was read before it
WORKING = {
    "list, delete here": GONE,
    "list, delete here | restore A": LIVES,
    "list, delete here | restore B": LIVES,
    "list, delete here | restore here": LIVES,
    "list, edit here": LIVES,
    "list, edit here | delete here": GONE,
    "edit A + list, delete here": LIVES,
    "edit A + list, edit here": LIVES,
    "delete A + list, delete here": GONE,
    "delete A + list, delete here | restore A": LIVES,
    "delete A + list, edit here": LIVES,
    "delete A + list, delete and restore here": LIVES,
    "delete A + restore A + list, delete here": GONE,
    "delete A | restore A + list, delete here": GONE,
    "list, delete and restore here": LIVES,
    "list, delete and restore here | delete here": GONE,
}
WORKING_AFTER_A_DELETE = {
    "list, restore here": LIVES,
    "restore A + list, restore here": LIVES,
    "restore here + list, delete here": GONE,
    "restore A + restore here + list, delete here": GONE,
    "restore A + restore here + list, delete here | restore A": LIVES,
    "restore A + restore here + edit here + list, delete here": GONE,
    "restore here | list, delete here": GONE,
    "restore A | list, delete here": GONE,
    "restore A | delete A + list, delete and restore here": LIVES,
}


def expected(state: Any, acts: str, when: str, must: str, kind: str) -> str:
    if state in UNSEEN and acts in ("delete here", "delete B") and kind != "google":
        return REAPPEARS  # what we made shows up after that: someone may have deleted it there and put it back
    late = {asked_late, made_again_late}
    if kind != "google" and when != "before" and (state in late and acts == "list, delete here"):
        return REAPPEARS  # the same: it was not in that list
    if kind != "google" and (state, acts, when) == (going_late, "restore here | list, delete here", "after"):
        return LIVES  # a second one that we asked for arrives after all of that, as with "restore here | delete here"
    if (state, acts, when) == (going_late, "restore here | delete A", "after"):
        return LIVES  # the one that is deleted is one we made in its place, and have not seen
    if state in UNSURE and acts == "delete A":
        return LIVES
    if (state is unfit or (state, when) == (pending, "after")) and acts == "delete A | restore A | delete A":
        return LIVES  # what it has become here was never there
    if (state, acts, when) == (made_again_lost, "restore A | delete A", "after"):
        return LIVES  # the same: nobody has told us that the one that was put back has it now
    return must


CASES = [
    (state, acts, when, expected(state, acts, when, must, kind), kind)
    for state in STATES
    for kind in (
        ("outlook", "google", "apple") if state in UNSEEN | AGAIN | {half, going_lost, going_late} else ("outlook",)
    )
    for (acts, must), when in itertools.product(
        (
            AFTER_A_DELETE | WORKING_AFTER_A_DELETE
            if state in DELETED
            else TABLE | WORKING | (BESIDE if state in AGAIN else {})
        ).items(),
        ("before", "between", "after"),
    )
]


def do(f: Family, act: str) -> None:
    if act.startswith("list, "):
        acts = act.removeprefix("list, ").replace("delete and", "delete here and").split(" and ")

        def meanwhile() -> None:
            for one in acts:
                do(f, one)

        f.a.meanwhile = meanwhile
        f.step(f.link_a)
        if f.a.meanwhile:  # there was no list
            f.a.meanwhile = None
            meanwhile()
        return
    f.now += 10
    what, _, where = act.partition(" ")
    if what == "nothing":
        return
    if where == "here":
        if what == "delete":
            if not f.store.all("events"):
                pytest.skip("it is gone already")
            (key,) = f.store.all("events")
            f.kept = (key, f.store.get("events", key))
            f.delete("events", key)
        elif what == "restore":
            if f.a.blind and f.a.net and f.store.all("events"):
                pytest.skip("nobody here knows that it is gone there")
            key, was = getattr(f, "kept", None) or ("e1", None)
            fields = ("title", "start", "end", "tz")
            f.football(key, **({x: was[x] for x in fields} if was else {}), rrule="")
        else:
            (key,) = f.store.all("events")
            f.edit("events", key, title="Edited here")
        return
    cal = f.a if where == "A" else f.b
    if where == "new":
        i = max(f.a.events, key=lambda i: int(f.a.events[i].etag[1:]), default="")
        if not i or i in f.a.bin:
            pytest.skip("it is not there yet")
        f.a.events[i] = f.a.touch(replace(r := f.a.events[i], series=replace(r.series, title="Edited there")))
        if what == "delete":
            del f.a.events[i]
        return
    if what == "delete":
        cal.delete_()
    elif what == "restore":
        cal.restore()
    else:
        cal.edit(f"Edited in {where}")


@pytest.mark.parametrize(
    ("state", "acts", "when", "must", "kind"),
    CASES,
    ids=[f"{s.__name__} {k}: {a} (late: {w})" for s, a, w, _, k in CASES],
)
def test_what_must_happen(tmp_path: Path, state: Any, acts: str, when: str, must: str, kind: str) -> None:
    """`when`: the network works again before, after the first thing done, or much later. What it still owes arrives
    before, or after our next look."""
    f = Family(tmp_path, kind)
    state(f)
    for key, fields in f.store.all("events").items():
        f.kept = (key, fields)
    says, _ = STATES[state]
    assert not says or f.state() == says

    def works() -> None:
        f.a.down, f.a.net = False, ""

    if when == "before":
        works()
        f.a.arrive()
    steps = acts.split(" | ")
    for n, together in enumerate(steps):
        if n:
            f.rounds(2)
        for act in together.split(" + "):
            do(f, act)
        if n == 0 and when == "between":
            works()
    f.rounds(2)
    works()
    f.rounds()
    hub = list(f.store.all("events").values())
    title = hub[0]["title"] if hub else ""
    assert len(hub) == (must != GONE), f.state()
    if must == REAPPEARS or acts == "nothing":
        assert f.kept_there == (must == REAPPEARS)
    assert [r.series.title for r in f.b.events.values()] == [title] * len(hub)
    if title in ("Odd",) or (state is refused and title == "Football"):
        assert len(f.a.events) <= 1  # what A does not take may stay there as it was
    else:
        assert [r.series.title for r in f.a.events.values()] == [title] * len(hub)
    writes = f.a.n, f.b.n
    f.rounds(2)
    assert (f.a.n, f.b.n) == writes
    if must == REAPPEARS:  # once more, and it is gone
        do(f, "delete here")
        f.rounds()
        assert not (f.store.all("events") or f.a.events or f.b.events)


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
@pytest.mark.parametrize("times", [1, 2])
@pytest.mark.parametrize(
    ("acts", "then", "must"),
    [
        ("delete here", "", GONE),
        ("delete A", "", GONE),
        ("delete B", "", GONE),
        ("edit here | delete here", "", GONE),
        ("edit A | delete here", "", GONE),
        ("delete here", "edit A", LIVES),  # what arrived, before we have looked
        ("delete here", "drop A", LIVES),
        ("delete A + edit here", "", LIVES),
        ("delete here | restore here", "", LIVES),
        ("delete here | restore A", "", LIVES),
        ("delete here", "delete A | restore here", LIVES),
        ("delete here", " | restore A", LIVES),
    ],
)
def test_a_create_that_arrives_when_another_was_answered(
    tmp_path: Path, kind: str, times: int, acts: str, then: str, must: str
) -> None:
    f = Family(tmp_path, kind)
    f.a.net = "late"
    f.make()
    for _ in range(times):
        f.now += 4000
        f.step(f.link_a)
    late, f.a.later, f.a.net = f.a.later, [], ""
    f.rounds(2)
    assert f.state() == "live" and len(late) >= times
    mine = f.a.one()

    def act(steps: str) -> None:
        for step in steps.split(" | "):
            for one in step.split(" + "):
                if one == "drop A":  # an app that writes only what it knows
                    f.a.events = {i: replace(r, mark="", born="") for i, r in f.a.events.items()}
                elif one:
                    do(f, one)
            f.rounds(2)

    act(acts)
    had = set(f.a.events)
    f.a.later = late[:1]
    f.a.arrive()
    if then.startswith((" ", "delete", "edit", "drop")) and set(f.a.events) == had and kind != "apple":
        pytest.skip("it did not arrive")
    act(then)
    f.rounds()
    left = list(f.store.all("events").values())
    assert (len(left), len(f.a.events), len(f.b.events)) == ((must == LIVES),) * 3, (mine, f.state())
    writes = f.a.n, f.b.n
    f.rounds(2)
    assert (f.a.n, f.b.n) == writes


@pytest.mark.parametrize(
    ("kind", "told", "left"), [("apple", True, 1), ("apple", False, 0), ("outlook", False, 0), ("google", False, 1)]
)
def test_a_create_that_was_there_and_that_a_person_deleted_before_we_knew(
    tmp_path: Path, kind: str, told: bool, left: int
) -> None:
    """Put back after the one we made in its place is deleted here. Where nothing says that it was there before, it is
    taken for one that was still on its way: the one place where a person may have to put it back once more."""
    f = Family(tmp_path, kind)
    f.a.net = "late"
    f.make()
    f.step(f.link_a)
    f.a.net = ""
    f.a.arrive(1)
    f.a.later = []
    first = f.a.events[f.a.one()]
    f.a.delete_()
    f.a.told = [first.remote_id] if told else []
    f.rounds(2)
    do(f, "delete here")
    f.rounds(2)
    assert not (f.store.all("events") or f.a.events or f.b.events)
    f.a.events[first.remote_id] = replace(first, etag="back")
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == left
    if not left:  # once more, and it stays: now we have seen it
        f.a.events[first.remote_id] = replace(first, etag="again")
        f.rounds()
        assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1


def first_then_another(f: Family) -> Any:
    """The first create is on its way, another one was answered. What brings the first one."""
    f.a.net = "late"
    f.make()
    f.step(f.link_a)
    first, f.a.later, f.a.net = f.a.later[0], [], ""
    f.rounds(2)
    return first


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
@pytest.mark.parametrize(
    ("acts", "must"),
    [("delete A", GONE), ("delete A + edit here", LIVES), ("edit here | delete A", GONE), ("edit A | delete A", GONE)],
)
def test_a_late_create_takes_the_place_of_one_a_person_deleted(tmp_path: Path, kind: str, acts: str, must: str) -> None:
    """Before we have looked. The delete is the last thing a person did."""
    f = Family(tmp_path, kind)
    first = first_then_another(f)
    *before, last = acts.split(" | ")
    for act in before:
        do(f, act)
        f.rounds(2)
    for act in last.split(" + "):
        do(f, act)
    with contextlib.suppress(Changed):
        first()
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == (must == LIVES)
    title = "Edited here" if "here" in acts else "Football"
    assert all(e["title"] == title for e in f.store.all("events").values())


def test_the_same_file_saved_by_an_app_stays(tmp_path: Path) -> None:
    f = Family(tmp_path, "apple")
    first = first_then_another(f)
    do(f, "delete here")
    f.rounds(2)
    first()
    f.now += 60
    i = f.a.one()
    f.a.events[i] = f.a.touch(f.a.events[i])
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1


def test_a_late_create_waits_for_the_delete_of_the_one_we_know(tmp_path: Path) -> None:
    f = Family(tmp_path)
    first = first_then_another(f)
    do(f, "delete here")

    def busy(remote: Remote) -> None:
        raise ServiceDown("busy", undone=True)

    f.a.delete, real = busy, f.a.delete  # type: ignore[method-assign]
    f.step(f.link_a)
    known, f.a.events = f.a.events, {}
    first()
    f.a.events |= known
    f.step(f.link_a)
    f.a.delete = real  # type: ignore[method-assign]
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 0


@pytest.mark.parametrize("same_id", [True, False])
@pytest.mark.parametrize("how", ["used", "made"])
def test_a_create_we_were_told_of_is_not_a_late_one(tmp_path: Path, how: str, same_id: bool) -> None:
    """Outlook answered with it, and it was deleted there before we read it (`used`: by then already)."""
    if (how, same_id) == ("made", False):
        pytest.skip("nobody can know")
    f = Family(tmp_path)
    f.a.net = "late"
    f.make()
    f.step(f.link_a)
    f.a.net = ""
    f.a.arrive(1)
    f.a.later = []
    first = f.a.events[f.a.one()]
    real = f.a.create

    def create(key: str, series: Series) -> Remote:
        f.a.create = real  # type: ignore[method-assign]
        f.a.creates("other", "")
        if how == "used":
            f.a.used(first.remote_id)
            return real(key, series)
        f.a.made(first.remote_id, "")
        raise ServiceDown("no version", 5.0)

    f.a.delete_()
    f.a.create = create  # type: ignore[method-assign]
    f.step(f.link_a)
    f.edit("events", "e1", title="Changed")
    f.rounds()
    assert len(f.a.events) == 1
    do(f, "delete here")
    f.rounds(2)
    assert not (f.store.all("events") or f.a.events)
    i = first.remote_id if same_id else "another"
    f.a.events[i] = replace(first, remote_id=i, etag="back")
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1


def test_nothing_is_lost_that_a_person_put_back_last() -> None:
    for state, acts, when, must, _ in CASES:
        if acts.split(" + ")[-1].split(" | ")[-1].startswith("restore"):
            assert must == LIVES, (state.__name__, acts, when)


@pytest.mark.parametrize("where", ["here", "B"])
@pytest.mark.parametrize("state", [live, imported, made_again, pending, unfit])
def test_an_edit_that_our_delete_took_with_it(tmp_path: Path, state: Any, where: str) -> None:
    f = Family(tmp_path)
    state(f)
    f.a.net, f.a.quick = "", "Just now"
    f.rounds(2)
    do(f, f"delete {where}")
    f.rounds()
    assert [e["title"] for e in f.store.all("events").values()] == ["Just now"]
    for cal in (f.a, f.b):
        assert [r.series.title for r in cal.events.values()] == ["Just now"]


def test_a_series_split_from_its_first_date_gets_the_edit_our_delete_took(tmp_path: Path) -> None:
    f = Family(tmp_path)
    f.football()
    f.rounds(2)
    f.a.quick = "Just now"
    f.now += 10
    op = {"coll": "events", "key": "e1", "split": "2027-01-05", "to": "e2", "set": {"location": "Hall"}}
    f.store.apply("wall", [op])
    f.rounds()
    assert [(e["title"], e["location"]) for e in f.store.all("events").values()] == [("Just now", "Hall")]
    for cal in (f.a, f.b):
        assert [(r.series.title, r.series.location) for r in cal.events.values()] == [("Just now", "Hall")]


@pytest.mark.parametrize(
    ("acts", "must"),
    [
        ("delete A | restore A | restore here", LIVES),
        ("delete A | restore A | delete here | restore here", LIVES),
        ("delete A | restore A | restore here | delete here", GONE),
        ("delete here | restore A | restore here", LIVES),
        ("delete here + edit A | restore here", LIVES),
        ("delete here + edit A | delete A", GONE),
        ("delete here + edit A + edit B", LIVES),
        ("delete here + edit A + edit B | restore here | delete B", GONE),
    ],
)
def test_a_series_that_gave_its_later_dates_away(tmp_path: Path, acts: str, must: str) -> None:
    """And that was moved past them. Edits of its key after a delete are for the later dates, so when it is put back in
    a calendar it goes on under another key, and has to stay one event when it is put back here as well."""
    f = Family(tmp_path)
    f.football()
    op = {"coll": "events", "key": "e1", "split": "2027-01-26", "to": "e2", "set": {"title": "Later"}}
    assert "error" not in f.store.apply("wall", [op])[0]
    f.edit("events", "e1", start="2027-03-02T17:00", end="2027-03-02T18:00", rrule="FREQ=WEEKLY;COUNT=3")
    f.rounds()
    assert len(f.a.events) == len(f.b.events) == 2
    for n, together in enumerate(acts.split(" | ")):
        if n:
            f.rounds(3)
        for act in together.split(" + "):
            f.now += 10
            if act == "delete here":
                (key,) = (k for k, e in f.store.all("events").items() if e["title"] != "Later")
                f.delete("events", key)
            elif act == "restore here":
                f.store.apply("wall", [{"coll": "events", "key": "e1", "set": {"title": "Put back"}}], now=f.now)
            else:
                do(f, act)
    f.rounds()
    titles = sorted(e["title"] for e in f.store.all("events").values())
    assert len(titles) == (2 if must == LIVES else 1) and "Later" in titles
    for cal in (f.a, f.b):
        assert sorted(r.series.title for r in cal.events.values()) == titles


@pytest.mark.parametrize("cut_here", [True, False])
def test_an_end_that_changes_no_date_does_not_beat_one_that_does(tmp_path: Path, cut_here: bool) -> None:
    f = Family(tmp_path)
    rule = "FREQ=WEEKLY;UNTIL=2027{}T225959Z"
    f.football(rrule=rule.format("0330"))
    f.rounds(2)
    here, there = ("0119", "0401") if cut_here else ("0401", "0119")
    f.now += 10
    f.edit("events", "e1", rrule=rule.format(here))
    if cut_here:  # the last to speak
        f.now += 10
    i = f.a.one()
    r = f.a.events[i]
    r = replace(r, updated=f.now if cut_here else f.now - 5)
    f.a.events[i] = replace(r, etag="x", series=replace(r.series, rrule=rule.format(there)))
    f.rounds()
    assert "UNTIL=20270119" in f.store.get("events", "e1")["rrule"]
    assert "UNTIL=20270119" in f.a.events[i].series.rrule and "UNTIL=20270119" in f.b.events[f.b.one()].series.rrule


def test_a_date_saved_again_does_not_undo_that_it_was_cancelled(tmp_path: Path) -> None:
    f = Family(tmp_path)
    f.football(notes="First\n\nlast")
    f.rounds(2)
    i, day = f.a.one(), "2027-01-12"
    s = f.a.events[i].series
    for notes, there in (("First\nlast", False), ("First\nnew", True)):
        f.now += 10
        f.a.events[i] = f.a.touch(replace(f.a.events[i], series=replace(s, overrides={day: {"notes": notes}})))
        f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"cancelled": True}}], now=f.now)
        f.rounds()
        assert (f.store.get("overrides", f"e1@{day}").get("cancelled") is not True) == there
        f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "delete": True}])
        f.rounds()


def test_a_date_with_its_own_notes_saved_again_does_not_undo_that_it_was_cancelled(tmp_path: Path) -> None:
    f = Family(tmp_path)
    f.football()
    day = "2027-01-12"
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"notes": "Own\n\nnotes"}}], now=f.now)
    f.rounds(2)
    i = f.a.one()
    f.a.events[i] = f.a.touch(
        replace(f.a.events[i], series=replace(f.a.events[i].series, overrides={day: {"notes": "Own\nnotes"}}))
    )
    f.now += 10
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"cancelled": True}}], now=f.now)
    f.rounds()
    assert f.store.get("overrides", f"e1@{day}")["cancelled"] is True


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("title", ["", "Cup"])
@pytest.mark.parametrize("seen", ["Own notes", "Other"])
def test_a_date_saved_again_does_not_undo_its_new_notes(tmp_path: Path, own: bool, title: str, seen: str) -> None:
    """Outlook drops an empty line when a date is saved, and the notes look like new ones: newer than those that were
    written here. What else was changed there is an edit, and so are notes with other words."""
    f = Family(tmp_path)
    f.football(notes="Own\n\nnotes")
    day = "2027-01-12"
    if own:
        f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"location": "Hall"}}], now=f.now)
    f.rounds(2)
    f.now += 10
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"notes": "New"}}], now=f.now)
    f.now += 10
    i = f.a.one()
    s = f.a.events[i].series
    date = s.overrides.get(day, {}) | {"notes": seen.replace(" ", "\n")} | ({"title": title} if title else {})
    f.a.events[i] = f.a.touch(replace(f.a.events[i], series=replace(s, overrides={day: date})))
    f.rounds()
    got = f.store.get("overrides", f"e1@{day}")
    assert (got["notes"], got.get("title") or "") == ("New" if seen == "Own notes" else "Other", title)
    assert f.a.events[i].series.overrides[day]["notes"] == got["notes"]


@pytest.mark.parametrize("then", ["delete", "nothing"])
def test_a_series_whose_new_notes_arrived_and_its_dates_did_not(tmp_path: Path, then: str) -> None:
    """The date still shows the notes the series had: against the new ones they look like its own. Nobody wrote them."""
    f = Family(tmp_path)
    f.football(notes="Old")
    day = "2027-01-12"
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"title": "Cup"}}], now=f.now)
    f.rounds(2)
    i = f.a.one()
    f.a.net = "late"
    f.edit("events", "e1", notes="New")
    f.step(f.link_a)
    f.a.net = ""
    f.a.soon.clear()
    half = replace(f.a.events[i].series, notes="New", overrides={day: {"title": "Cup", "notes": "Old"}})
    f.a.events[i] = f.a.touch(replace(f.a.events[i], series=half))
    if then == "delete":
        f.delete("events", "e1")
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == (then == "nothing")
    if then == "nothing":
        assert "notes" not in f.store.get("overrides", f"e1@{day}")
        assert f.a.events[f.a.one()].series.overrides == {day: {"title": "Cup"}}


def test_a_series_somebody_changed_while_ours_was_on_its_way_and_the_date_that_kept_the_old_place(
    tmp_path: Path,
) -> None:
    """A person gives the series another place: the date keeps the old one, as its own from now on. That is news,
    also while a change of ours has no answer yet."""
    f = Family(tmp_path)
    f.football(location="Hall")
    day, off = "2027-01-12", "2027-01-19"
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{day}", "set": {"title": "Cup"}}], now=f.now)
    f.rounds(2)
    f.a.net = "late"
    f.store.apply("wall", [{"coll": "overrides", "key": f"e1@{off}", "set": {"cancelled": True}}], now=f.now)
    f.step(f.link_a)
    f.a.net = ""
    f.a.soon.clear()
    i = f.a.one()
    f.a.events[i] = f.a.touch(
        replace(
            f.a.events[i],
            series=replace(f.a.events[i].series, location="", overrides={day: {"title": "Cup", "location": "Hall"}}),
        )
    )
    f.rounds()
    assert f.store.get("overrides", f"e1@{day}")["location"] == "Hall"
    assert f.store.get("events", "e1")["location"] == ""
    assert f.store.get("overrides", f"e1@{off}")["cancelled"] is True


def test_a_name_that_is_taken_by_another_event_is_not_what_we_made(tmp_path: Path) -> None:
    f = Family(tmp_path)
    live(f)
    taken, real = f.a.one(), f.a.create

    def create(key: str, series: Series) -> Remote:
        f.a.made(taken, "")
        raise ServiceDown("no answer")

    f.a.create = create  # type: ignore[method-assign]
    f.football("e2", title="Other")
    f.step(f.link_a)
    f.a.create = real  # type: ignore[method-assign]
    f.delete("events", "e2")
    f.rounds()
    assert list(f.store.all("events")) == ["e1"] and len(f.a.events) == len(f.b.events) == 1


def test_the_program_stopped_before_it_asked_for_the_delete(tmp_path: Path) -> None:
    """It was still reading. What is there with a new version is no event that somebody put back."""
    f = Family(tmp_path)
    live(f)
    f.delete("events", "e1")
    f.a.net = "reads"
    with pytest.raises(Killed):
        f.step(f.link_a)
    f.a.net = ""
    f.open()
    i = f.a.one()
    f.a.events[i] = f.a.touch(f.a.events[i])
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 0


@pytest.mark.parametrize(("undone", "left"), [(True, 0), (False, 1)])
def test_a_delete_that_the_service_did_not_take_up(tmp_path: Path, undone: bool, left: int) -> None:
    """429: it was not done, so what is there with a new version is no event that somebody put back."""
    f = Family(tmp_path)
    live(f)
    f.delete("events", "e1")

    def busy(remote: Remote) -> None:
        raise ServiceDown("busy", 5.0, undone)

    f.a.delete, real = busy, f.a.delete  # type: ignore[method-assign]
    f.step(f.link_a)
    f.a.delete = real  # type: ignore[method-assign]
    i = f.a.one()
    f.a.events[i] = f.a.touch(f.a.events[i])
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == left


def test_an_end_that_changes_no_date_does_not_undo_a_delete(tmp_path: Path) -> None:
    for n, (until, there) in enumerate((("0401", False), ("0420", True))):
        f = Family(tmp_path / str(n))
        f.football(rrule="FREQ=WEEKLY;UNTIL=20270330T225959Z")
        f.rounds(2)
        i = f.a.one()
        s = replace(f.a.events[i].series, rrule=f"FREQ=WEEKLY;UNTIL=2027{until}T225959Z")
        f.a.events[i] = f.a.touch(replace(f.a.events[i], series=s))
        f.delete("events", "e1")
        f.rounds()
        assert bool(f.store.all("events")) == bool(f.a.events) == bool(f.b.events) == there


def test_what_we_learn_of_an_id_outlives_a_crash(tmp_path: Path) -> None:
    """The service tells that what we made was deleted there; then the program stops, before the next one is made."""
    f = Family(tmp_path, "google")
    asked_lost(f)
    f.a.net = ""
    f.a.delete_()

    def create(key: str, series: Series) -> Remote:
        f.a.used("e1 0")
        raise KeyboardInterrupt

    f.a.create, was = create, f.a.create  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        f.step(f.link_a)
    f.a.create = was  # type: ignore[method-assign]
    f.restart()
    do(f, "delete here")
    do(f, "restore A")
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1
    with f.sync._tx() as db:
        assert db.execute("SELECT 1 FROM sync_past WHERE remote_id='e1 0'").fetchone()


def test_a_delete_without_an_answer_when_no_version_is_known(tmp_path: Path) -> None:
    """Nothing says that it is the one that was deleted here, so it stays."""
    f = Family(tmp_path)
    going_late(f)
    f.a.soon.clear()
    with f.sync._tx() as db:
        db.execute("UPDATE sync_links SET etag='' WHERE account=? AND key='e1'", (f.link_a,))
    f.a.net = ""
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
@pytest.mark.parametrize("state", [made_again, made_again_lost, made_again_late, made_again_half, half, live])
@pytest.mark.parametrize(("then", "must"), [("nothing", 2), ("delete A", 1), ("delete here", 1), ("edit A", 2)])
def test_a_copy_of_ours_is_never_ours(tmp_path: Path, state: Any, kind: str, then: str, must: int) -> None:
    f = Family(tmp_path, kind)
    state(f)
    f.a.net = ""
    f.a.arrive()
    f.rounds(2)
    f.a.copy()
    if then == "delete here":
        f.delete("events", "e1")
    else:
        do(f, then)
    f.rounds()
    titles = sorted(e["title"] for e in f.store.all("events").values())
    assert len(titles) == must and "Later" in titles
    for cal in (f.a, f.b):
        assert sorted(r.series.title for r in cal.events.values()) == titles


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
@pytest.mark.parametrize("state", [live, half, made_again, made_again_lost, made_again_half, gone_there])
@pytest.mark.parametrize("acts", ["edit A", "delete here + edit A", "delete A + edit here", "delete here", "nothing"])
def test_an_event_moved_to_the_date_it_was_split_at(tmp_path: Path, state: Any, kind: str, acts: str) -> None:
    """The other event is never touched by what happens to this one."""
    f = Family(tmp_path, kind)

    def make() -> None:
        f.football()
        op = {"coll": "events", "key": "e1", "split": "2027-01-26", "to": "e2", "set": {"title": "Later"}}
        assert "error" not in f.store.apply("wall", [op])[0]
        f.edit("events", "e1", start="2027-01-26T17:00", end="2027-01-26T18:00", rrule="")

    f.make = make  # type: ignore[method-assign]
    if state is half:
        make()
        f.a.net = "half"
        f.step(f.link_a)
    else:
        state(f)
    f.a.net = ""
    f.a.blind = False
    if state is gone_there:
        f.a.restore()
    else:
        for act in acts.split(" + "):
            f.now += 10
            if act == "delete here":
                f.delete("events", "e1")
            elif act == "edit here":
                f.edit("events", "e1", title="Edited here")
            else:
                do(f, act)
    f.rounds()
    hub = f.store.all("events")
    assert hub["e2"]["title"] == "Later" and hub["e2"]["start"] == "2027-01-26T17:00"
    titles = sorted(e["title"] for e in hub.values())
    known = state in (made_again_lost,)
    assert len(titles) == 1 + (acts != "delete here" or state is gone_there or (known and kind != "google"))
    for cal in (f.a, f.b):
        assert sorted(r.series.title for r in cal.events.values()) == titles


def test_what_was_set_aside_and_goes_on_with_another_id(tmp_path: Path) -> None:
    """Listed as set aside when the step began; before its turn came, it had been read under another id."""
    f = Family(tmp_path)
    live(f)
    old = f.a.one()
    with f.sync._tx() as db:
        db.execute("UPDATE sync_links SET reread=1, next_at=0 WHERE account=? AND key='e1'", (f.link_a,))
    f.a.events["other"] = f.a.touch(replace(f.a.events.pop(old), remote_id="other", born=""))
    news = [copy.deepcopy(f.a.events["other"])]  # only what is new, and not a word of the old id
    f.a.changes = lambda token: Changes(news, "t", False)  # type: ignore[method-assign]
    f.step(f.link_a)
    del f.a.changes  # type: ignore[method-assign]
    assert "e1" in f.store.all("events")
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 1


@pytest.mark.parametrize("marked", [True, False])
def test_put_back_after_many_were_deleted_and_made_again(tmp_path: Path, marked: bool) -> None:
    """ "Restore" makes them again there. Then a person takes the old ones out of the bin: they are the same events."""
    f = Family(tmp_path)
    for n in range(30):
        f.football(f"m{n}", title=f"Event {n}", rrule="")
    f.rounds(2)
    was, f.a.events = f.a.events, {}
    if not marked:  # nothing on them says that they are ours: only their ids do
        was = {i: replace(r, key=None, born="", uid=f"other {i}") for i, r in was.items()}
    f.rounds(1)
    assert f.sync.accounts()[0]["state"] == "check"
    f.sync.answer(f.link_a, "restore")
    f.rounds(2)
    assert len(f.a.events) == 30
    f.a.events |= {i: f.a.touch(r) for i, r in was.items()}
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == 30


def test_a_copy_does_not_take_the_place_of_one_that_waits_to_be_made_again(tmp_path: Path) -> None:
    """Deleted there, changed here into what does not fit there: there is nothing of it in A, only its copy."""
    f = Family(tmp_path)
    live(f)
    old = f.a.one()
    f.a.unfit = "Odd"
    f.edit("events", "e1", title="Odd")
    f.a.delete_()
    f.rounds(2)
    f.a.restore()
    f.a.copy()
    del f.a.events[old]
    f.rounds()
    assert sorted(e["title"] for e in f.store.all("events").values()) == ["Later", "Odd"]
    assert [r.series.title for r in f.a.events.values()] == ["Later"]


def ends(f: Family, must: str) -> None:
    f.rounds()
    assert len(f.store.all("events")) == len(f.a.events) == len(f.b.events) == (must != GONE)


@pytest.mark.parametrize("how", ["the answer says so", "it has another version, and is gone when we ask"])
def test_gone_there_when_we_delete_it_and_put_back_here_after_that(tmp_path: Path, how: str) -> None:
    """Our delete found nothing to delete, or another version. Who puts the event back here after that, wants it."""
    f = Family(tmp_path)
    live(f)
    f.delete("events", "e1")
    delete, get = f.a.delete, f.a.get

    def deleting(remote: Remote) -> None:
        f.a.delete = delete  # type: ignore[method-assign]
        if how == "the answer says so":
            f.a.delete_()
            f.football(rrule="")
            raise Changed("gone", gone=True)
        f.a.get = getting  # type: ignore[method-assign]
        raise Changed("another version")

    def getting(remote_id: str) -> Remote | None:
        f.a.get = get  # type: ignore[method-assign]
        f.a.delete_()
        f.football(rrule="")
        return None

    f.a.delete = deleting  # type: ignore[method-assign]
    ends(f, LIVES)


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
def test_put_back_here_while_a_late_create_is_in_the_list(tmp_path: Path, kind: str) -> None:
    f = Family(tmp_path, kind)
    first = first_then_another(f)
    f.kept = ("e1", f.store.get("events", "e1"))
    do(f, "delete A")
    with contextlib.suppress(Changed):
        first()
    do(f, "list, delete and restore here")
    ends(f, LIVES)


@pytest.fixture
def waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each list has something that must wait, so the next one is read from the same place."""
    finish = sync_._Run._finish

    def waits(self: Any, *args: Any) -> None:
        self.again = True
        finish(self, *args)

    monkeypatch.setattr(sync_._Run, "_finish", waits)


@pytest.mark.parametrize(
    ("kind", "state", "acts", "must"),
    [
        ("outlook", gone_there, "restore A + restore here + list, delete here", GONE),
        # What we knew of it is over once it is dealt with
        ("outlook", live, "edit A | delete here | restore A", LIVES),
        ("apple", live, "delete A + list, delete and restore here | delete A", GONE),
    ],
)
def test_the_same_version_after_it_was_put_back(
    tmp_path: Path, waiting: None, kind: str, state: Any, acts: str, must: str
) -> None:
    """In a service whose versions say what is in an event."""
    f = Family(tmp_path, kind)
    f.a.same = True
    state(f)
    f.kept = ("e1", f.store.record("events", "e1").fields)
    for together in acts.split(" | "):
        for act in together.split(" + "):
            do(f, act)
        f.rounds(2)
    ends(f, must)


@pytest.mark.parametrize("waits", [False, True])
def test_a_version_from_before_that_is_back_and_goes_and_is_back_again(
    tmp_path: Path, request: pytest.FixtureRequest, waits: bool
) -> None:
    if waits:
        request.getfixturevalue("waiting")
    f = Family(tmp_path)
    f.a.same = True
    live(f)
    ((i, first),) = f.a.events.items()
    do(f, "edit A")
    f.rounds(2)
    f.a.events[i] = first  # undone in the app

    def both() -> None:
        do(f, "delete here")
        do(f, "delete A")

    f.a.meanwhile = both
    f.step(f.link_a)
    assert not (f.store.all("events") or f.a.events)
    with f.sync._tx() as db:  # a round that came to all of it leaves nothing behind
        assert bool(db.execute("SELECT * FROM sync_sights").fetchall()) == waits
    do(f, "restore A")
    ends(f, LIVES)


@pytest.mark.parametrize("then", ["taken", "refused", "edit A"])
def test_an_invitation_first_seen_in_a_list_and_deleted_here_meanwhile(tmp_path: Path, then: str) -> None:
    """Both of A and B are invited. A says no to our delete: what we read is kept as what was deleted here, so that the
    next look does not take it for a new one."""
    f = Family(tmp_path)
    f.make()
    f.step(f.link_b)
    ((_, theirs),) = f.b.events.items()
    f.a.events["a1"] = replace(theirs, remote_id="a1", etag="a1", key=None, born="", mark="")
    delete, f.a.delete = f.a.delete, lambda remote: (_ for _ in ()).throw(Refused("Only who made it can"))  # type: ignore[method-assign]
    do(f, "list, delete here")
    f.rounds(4)
    assert not f.store.all("events")
    assert f.a.events
    if then == "edit A":
        do(f, then)
    if then != "refused":
        f.a.delete = delete  # type: ignore[method-assign]
    f.now += 7 * 3600
    f.rounds(4)
    assert bool(f.store.all("events")) == (then == "edit A")
    assert bool(f.a.events) == (then != "taken")


def test_a_series_deleted_here_with_its_dates_while_we_read(tmp_path: Path) -> None:
    """Our change of it was done and not answered, it was deleted there and put back, and then deleted here."""
    f = Family(tmp_path)
    f.football()
    f.rounds(2)
    f.a.net = "lost"
    f.edit("overrides", "e1@2027-01-12", title="Changed")
    f.step(f.link_a)
    f.a.net = ""
    do(f, "delete A")
    f.a.told = []
    f.rounds(2)
    do(f, "restore A")
    do(f, "list, delete here")
    ends(f, GONE)


def only_reads(f: Family, monkeypatch: pytest.MonkeyPatch, n: int = 1) -> None:
    """Rounds that are killed when the list of A has been read and what it says is saved."""

    def killed(*_: Any) -> None:
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(sync_._Run, "_guard", killed)
        for _ in range(n):
            with pytest.raises(Killed):
                f.step(f.link_a)


def a_delete_that_never_arrives(f: Family) -> None:
    live(f)
    f.delete("events", "e1")
    f.a.net = "late"
    f.step(f.link_a)
    f.a.soon.clear()
    f.a.net = ""


@pytest.mark.parametrize("seen", [0, 1, 2])
@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
def test_saved_again_there_after_a_delete_that_did_not_arrive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, seen: int
) -> None:
    """Nothing was changed in it, but it has another version. If we had seen it in the old one so long after we asked
    that our delete could no more arrive, nobody has put it back. If not, nobody can know, and it stays."""
    f = Family(tmp_path, kind)
    a_delete_that_never_arrives(f)
    f.now += sync_.LATE_SECONDS
    only_reads(f, monkeypatch, seen)
    f.a.edit("Football")
    ends(f, GONE if seen else LIVES)


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
def test_seen_after_our_delete_that_arrives_late_and_then_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """That it was still there after we asked does not show that our delete never comes. Here it came, and a person has
    put the event back before we looked again."""
    f = Family(tmp_path, kind)
    live(f)
    f.delete("events", "e1")
    f.a.net = "late"
    f.step(f.link_a)
    late, f.a.soon, f.a.net = f.a.soon, [], ""
    only_reads(f, monkeypatch)
    late[0]()
    assert not f.a.events
    f.a.restore()
    ends(f, LIVES)


@pytest.mark.parametrize("then", ["delete here", "delete here + delete A + restore A", "nothing"])
@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
def test_read_in_a_list_that_does_not_come_to_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, then: str
) -> None:
    """Ours, made without an answer. It is read before it is deleted here, so nobody has put it back since: unless it
    has another version by then."""
    f = Family(tmp_path, kind)
    f.a.net = "lost"
    f.make()
    f.step(f.link_a)
    f.a.net = ""
    ((i, r),) = f.a.events.items()
    f.a.events[i] = replace(r, untouched=False)  # the service cannot tell, or we have finished it

    def changes(token: str | None) -> Changes:
        f.a.seen(copy.deepcopy(f.a.events[i]))
        raise ServiceDown("the rest did not come")

    with monkeypatch.context() as m:
        m.setattr(f.a, "changes", changes)
        assert f.step(f.link_a).state == "away"
    for act in then.split(" + "):
        do(f, act)
    ends(f, GONE if then == "delete here" else LIVES)


def test_the_first_reading_of_a_calendar_saves_nothing_on_the_way(tmp_path: Path) -> None:
    f = Family(tmp_path)
    theirs = Remote("x1", "v1", None, "theirs", series=Series("Theirs", "2027-01-05", "2027-01-06", True))
    changes = f.a.changes

    def reads(token: str | None) -> Changes:
        f.a.seen(theirs)
        with f.sync._tx() as db:
            assert db.execute("SELECT * FROM sync_sights").fetchall() == []
        return changes(token)

    f.a.changes = reads  # type: ignore[method-assign]
    assert f.step(f.link_a).state == "ok"
    assert (f.a.doubted, f.a.still, f.a.seen) == ({}, None, None)


@pytest.mark.parametrize("still", [False, True])
def test_a_list_that_does_not_come_to_its_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, still: bool) -> None:
    """What the service has seen in the first part of it is saved all the same (`Service.still`)."""
    f = Family(tmp_path)
    a_delete_that_never_arrives(f)
    f.now += sync_.LATE_SECONDS
    ((i, r),) = f.a.events.items()

    def changes(token: str | None) -> Changes:
        assert [(k, x.etag) for k, x in f.a.doubted.items()] == [(i, r.etag)]
        if still:
            f.a.still(i)
        raise ServiceDown("the rest did not come")

    with monkeypatch.context() as m:
        m.setattr(f.a, "changes", changes)
        assert f.step(f.link_a).state == "away"
    f.a.edit("Football")
    ends(f, GONE if still else LIVES)


@pytest.mark.parametrize("kind", ["outlook", "google", "apple"])
def test_put_back_there_after_a_delete_that_did_not_arrive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Seen in the old version, then seen that it is gone, and then it is there again."""
    f = Family(tmp_path, kind)
    a_delete_that_never_arrives(f)
    only_reads(f, monkeypatch)
    f.a.delete_()
    only_reads(f, monkeypatch)
    f.a.restore()
    ends(f, LIVES)


def test_deleted_there_twice_while_no_round_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It was put back here and there after the first time. The second is the last thing a person did."""
    f = Family(tmp_path)
    live(f)
    f.a.delete_()
    only_reads(f, monkeypatch)
    f.delete("events", "e1")
    f.football(rrule="")
    f.a.restore()
    only_reads(f, monkeypatch)
    f.a.delete_()
    ends(f, GONE)


@pytest.mark.parametrize(("first", "same"), [("listed", False), ("listed", True), ("made since the last list", False)])
def test_back_after_a_list_of_changes_and_gone_before_the_next(tmp_path: Path, first: str, same: bool) -> None:
    """The list says that it is gone, and it is there again when we ask. What the next list is about begins where it
    was gone: when it is gone again by then, that list has nothing to say (RFC 6578)."""
    f = Family(tmp_path)
    f.a.same = same  # it has the version it had
    now: dict[str, dict[str, str]] = {}
    acts: list[str] = []

    def changes(token: str | None) -> Changes:
        there = {i: r.etag for i, r in f.a.events.items()}
        before = now[token] if token else {}
        now[new := f"t{len(now)}"] = there
        items = [copy.deepcopy(f.a.events[i]) for i, etag in there.items() if before.get(i) != etag]
        items += [Remote(i, deleted=True) for i in before if i not in there]
        while acts:
            do(f, acts.pop(0))
        return Changes(items, new, token is None)

    f.a.changes = changes  # type: ignore[method-assign]
    f.make()
    f.step(f.link_b)
    f.step(f.link_a)
    if first == "listed":
        f.step(f.link_a)
    ((i, _),) = f.a.events.items()
    do(f, "delete A")
    acts.append("restore A")
    f.step(f.link_a)
    assert i in f.a.events
    assert f.store.all("events")
    do(f, "delete A")
    f.rounds(3)
    assert not (f.store.all("events") or f.a.events or f.b.events)


def test_one_that_no_list_tells_of_is_not_asked_for_every_time(tmp_path: Path) -> None:
    f = Family(tmp_path)
    f.make()
    f.step(f.link_a)
    asked: list[str] = []
    get = f.a.get
    f.a.get = lambda i: asked.append(i) or get(i)  # type: ignore[method-assign, func-returns-value]
    f.a.changes = lambda token: Changes([], "t", False)  # type: ignore[method-assign]
    f.rounds(5)
    assert len(asked) == 1


@pytest.mark.parametrize("own", [{}, {"start": "2027-01-12T09:00", "end": "2027-01-12T10:00"}, {"notes": "Bring it"}])
@pytest.mark.parametrize(
    "before",
    [
        {"title": "Old"},
        {"title": "Old", "start": "2027-01-12T08:00", "end": "2027-01-12T09:30"},
        {"location": "Old", "notes": "Old"},
    ],
)
def test_a_cancelled_date_comes_back_as_it_is_there(
    tmp_path: Path, before: dict[str, Any], own: dict[str, Any]
) -> None:
    """What it had before it was cancelled here is still in its record, and is not what it has now."""
    f = Family(tmp_path)
    f.football()
    f.edit("overrides", "e1@2027-01-12", **before)
    f.rounds(2)
    f.edit("overrides", "e1@2027-01-12", cancelled=True)
    f.rounds(2)
    ((i, there),) = f.a.events.items()
    assert there.series.overrides == {"2027-01-12": {"cancelled": True}}
    f.a.events[i] = f.a.touch(
        replace(there, series=replace(there.series, overrides={"2027-01-12": own} if own else {}))
    )
    f.rounds(3)
    want = {"2027-01-12": own} if own else {}
    assert [r.series.overrides for x in (f.a, f.b) for r in x.events.values()] == [want, want]
    dates = f.store.overrides("e1")
    assert {k: v for k, v in dates.get("2027-01-12", {}).items() if v and k != "all_day"} == own
