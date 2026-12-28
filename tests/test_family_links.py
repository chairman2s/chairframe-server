"""One event, every state its link to a calendar can be in, times what people and lost answers can do to it.

The rule (docs/family.md, Sync): the last thing a person did holds. When two did something without knowing of each
other, an event that somebody wants (made, changed, put back) wins over a delete. What the network does decides nothing:
a create or a delete that arrives late, or whose answer is lost, is neither a person's edit nor a person's delete.
Where nobody can know whether it was the network or a person, the event stays: REAPPEARS says where that brings one back
that nobody put back.
"""

from __future__ import annotations

import copy
import itertools
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_family_sync import HOME, House

from chairframe.family.model import Changed, Changes, Remote, Series, ServiceDown


class Refused(ServiceDown):
    """As Outlook's: there is no use in asking again."""


class Plain:
    """A calendar that does as it is told, and a network that need not. An id outlives a delete, as with a bin."""

    def __init__(self, knows: bool = False) -> None:
        self.knows = knows  # as Google: an id is used once, and what nobody has touched since it was made says so
        self.ids: set[str] = set()
        self.used: Any = None
        self.events: dict[str, Remote] = {}
        self.bin: dict[str, Remote] = {}
        self.n = 0
        self.down = False
        self.net = ""  # what happens to the next writes: lost (done, no answer), late (done in a while, no answer)
        self.refuses = ""  # titles with this in them
        self.unfit = self.quick = ""
        self.later: list[Any] = []
        self.soon: list[Any] = []
        self.clock = lambda: 0.0

    # people

    def touch(self, r: Remote) -> Remote:
        self.n += 1
        return replace(r, etag=f"v{self.n}", updated=self.clock(), untouched=False)

    def one(self) -> str:
        if not [r for r in self.events.values() if r.series.title != "Later"]:
            pytest.skip("this calendar has nothing to do that to")
        (i,) = [i for i, r in self.events.items() if r.series.title != "Later"]
        return i

    def delete_(self) -> None:
        i = self.one()
        self.bin = {i: self.events.pop(i)}

    def restore(self) -> None:
        if not self.bin:
            pytest.skip("nobody can put back what was not there")
        ((i, r),) = self.bin.items()
        self.events[i], self.bin = self.touch(r), {}

    def edit(self, title: str) -> None:
        i = self.one()
        r = self.events[i]
        self.events[i] = self.touch(replace(r, series=replace(r.series, title=title)))

    def arrive(self, n: int = 99) -> None:
        for do in self.later[:n]:
            do()
        del self.later[:n]

    # the service

    def _write(self, do: Any, make: bool = False) -> Any:
        """What we ask for can arrive when we have looked again already: a create can, when it was slow there. A change
        or a delete is taken to be there before that."""
        if self.net == "late":
            (self.later if make else self.soon).append(do)
            raise ServiceDown("no answer")
        out = do()
        if self.net == "lost":
            raise ServiceDown("no answer")
        return out

    def _up(self) -> None:
        if self.down:
            raise ServiceDown("away")

    def changes(self, token: str | None) -> Changes:
        self._up()
        while self.soon:
            self.soon.pop(0)()
        return Changes([copy.deepcopy(r) for r in self.events.values()], "t", True)

    def get(self, remote_id: str) -> Remote | None:
        self._up()
        return copy.deepcopy(self.events.get(remote_id))

    def fits(self, series: Series) -> str | None:
        return "It does not fit" if self.unfit and self.unfit in series.title else None

    def create(self, key: str, series: Series) -> Remote:
        self._up()
        if self.refuses and self.refuses in series.title:
            raise Refused("It is refused")

        deleted: list[str] = []

        def do() -> Remote:
            if there := [r for r in self.events.values() if r.key == key]:
                return copy.deepcopy(there[0])
            self.n += 1
            i = f"id{self.n}"
            if self.knows:
                deleted.extend(x for x in sorted(self.ids) if x.startswith(f"{key} "))
                i = f"{key} {len(deleted)}"
                self.ids.add(i)
            made = self.touch(Remote(i, "", key, f"uid{i}", series=copy.deepcopy(series)))
            self.events[i] = replace(made, untouched=self.knows)
            return copy.deepcopy(self.events[i])

        out = self._write(do, make=True)
        for i in deleted:
            self.used(i)
        return out

    def _same(self, remote: Remote) -> Remote:
        there = self.events.get(remote.remote_id)
        if there is None or there.etag != remote.etag:
            raise Changed("changed", gone=there is None)
        return there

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

        def do() -> None:
            if self.events.get(there.remote_id, there).etag == there.etag and there.remote_id in self.events:
                self.bin = {there.remote_id: self.events.pop(there.remote_id)}

        self._write(do)


class Family(House):
    """The hub, the calendar A whose link is looked at, and another one, B."""

    def __init__(self, path: Path, knows: bool = False) -> None:
        self.a, self.b = Plain(knows), Plain()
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
    assert f.a.one() not in f.a.bin and f.a.bin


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


def expected(state: Any, acts: str, when: str, must: str, knows: bool) -> str:
    if state in UNSEEN and acts in ("delete here", "delete B") and not knows:
        return REAPPEARS  # what we made shows up after that: someone may have deleted it there and put it back
    if (state, acts, when) == (going_late, "restore here | delete A", "after"):
        return LIVES  # the one that is deleted is one we made in its place, and have not seen
    if state in UNSURE and acts == "delete A":
        return LIVES
    if (state is unfit or (state, when) == (pending, "after")) and acts == "delete A | restore A | delete A":
        return LIVES  # what it has become here was never there
    return must


CASES = [
    (state, acts, when, expected(state, acts, when, must, knows), knows)
    for state in STATES
    for knows in ((False, True) if state in UNSEEN | {going_lost, going_late} else (False,))
    for (acts, must), when in itertools.product(
        (AFTER_A_DELETE if state in DELETED else TABLE).items(), ("before", "between", "after")
    )
]


def do(f: Family, act: str) -> None:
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
            key, was = getattr(f, "kept", None) or ("e1", None)
            fields = ("title", "start", "end", "tz")
            f.football(key, **({x: was[x] for x in fields} if was else {}), rrule="")
        else:
            (key,) = f.store.all("events")
            f.edit("events", key, title="Edited here")
        return
    cal = f.a if where == "A" else f.b
    if what == "delete":
        cal.delete_()
    elif what == "restore":
        cal.restore()
    else:
        cal.edit(f"Edited in {where}")


@pytest.mark.parametrize(
    ("state", "acts", "when", "must", "knows"),
    CASES,
    ids=[f"{s.__name__}{' known' * k}: {a} (late: {w})" for s, a, w, _, k in CASES],
)
def test_what_must_happen(tmp_path: Path, state: Any, acts: str, when: str, must: str, knows: bool) -> None:
    """`when`: the network works again before, after the first thing done, or much later. What it still owes arrives
    before, or after our next look."""
    f = Family(tmp_path, knows)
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
    f = Family(tmp_path, knows=True)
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
