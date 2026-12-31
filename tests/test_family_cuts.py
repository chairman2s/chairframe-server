"""A change of ours that is stopped between two of its requests, and a person who edits the event before it goes on.
Outlook drops what single dates have of their own when their series is rewritten: a person who then edits a date said
nothing about the parts it lost by us (docs/family.md, Sync)."""

from __future__ import annotations

import contextlib
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from family_fakes.outlook_fake import Fault, OutlookFake
from test_family_outlook import WEEKLY, link

from chairframe.family.model import Changed, Series, ServiceDown

RICH, PLACE, PLAIN, OFF, STILL_OFF = "2027-01-12", "2027-01-19", "2027-01-26", "2027-02-02", "2027-02-09"
OWN: dict[str, dict[str, Any]] = {
    RICH: {
        "title": "Match",
        "location": "Stadium",
        "notes": "Bring a flag",
        "start": "2027-01-13T10:00",
        "end": "2027-01-13T11:00",
    },
    PLACE: {"location": "Hall 7"},
    OFF: {"cancelled": True},
    STILL_OFF: {"cancelled": True},
}
BACK = {d: o for d, o in OWN.items() if d != OFF}
TIMES = {"start": "2027-01-05T19:00", "end": "2027-01-05T20:00"}
CHANGES = {
    "a date is back": lambda s: replace(s, overrides=BACK),
    "a date is back, with a name": lambda s: replace(s, overrides={**BACK, OFF: {"title": "Cup"}}),
    "a date is back, another has a new name": lambda s: replace(
        s, overrides={**BACK, RICH: {**OWN[RICH], "title": "Cup"}}
    ),
    "another time": lambda s: replace(s, **TIMES),
    "another end": lambda s: replace(s, rrule="FREQ=WEEKLY;UNTIL=20270601T215959Z"),
    "both": lambda s: replace(s, **TIMES, title="Final", overrides={**BACK, RICH: {"location": "Stadium"}}),
    "another time, and one date goes": lambda s: replace(s, **TIMES, overrides={**OWN, PLACE: {"cancelled": True}}),
}
W = "W. Europe Standard Time"
EDITS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {  # what the app sends, and what it means
    "title": ({"subject": "Theirs"}, {"title": "Theirs"}),
    "location": ({"location": {"displayName": "Theirs"}}, {"location": "Theirs"}),
    "notes": ({"body": {"contentType": "text", "content": "Theirs"}}, {"notes": "Theirs"}),
    "time": (
        {f: {"dateTime": f"{{day}}T0{h}:00:00", "timeZone": W} for f, h in (("start", 7), ("end", 8))},
        {"start": "{day}T07:00", "end": "{day}T08:00"},
    ),
}


def on(day: str, x: Any) -> Any:
    if isinstance(x, dict):
        return {k: on(day, v) for k, v in x.items()}
    return x.replace("{day}", day) if isinstance(x, str) else x


def stops(what: str, drops: bool, after: bool, rrule: str = WEEKLY.rrule) -> Any:
    """The change, stopped at each of its requests in turn: (the fake, the id, what was, what is to be)."""
    for n in range(80):
        fake = OutlookFake()
        fake.drops_dates = drops
        made = link(fake).create("e1", replace(WEEKLY, rrule=rrule, overrides=OWN))
        want = CHANGES[what](made.series)
        fake.faults = [Fault("timeout", after, skip=n, path="/me/")]
        try:
            link(fake).update(made, want)
        except ServiceDown:
            fake.faults = []
            yield fake, made.remote_id, made.series, want
        else:
            assert fake.faults and n > 5
            return
    pytest.fail("it never came to an end")


def finished(fake: OutlookFake, i: str, want: Series) -> Series:
    """What is reported next; then that the change comes to its end, and what is there is what was reported."""
    fresh = link(fake)
    said = fresh.changes(None).items[0].series
    for _ in range(4):
        got = fresh.get(i)
        try:
            fresh.update(got, got.series)
            break
        except Changed:
            continue
    again = link(fake)
    raw = again._read(i)
    view = again._view(raw)
    assert "todo" not in view.state
    assert {d: x.own for d, x in view.seen.items() if x.own} == said.overrides == view.series.overrides
    return said


@pytest.mark.parametrize(("after", "drops"), [(False, True), (True, True), (True, False)])
@pytest.mark.parametrize("day", [RICH, PLACE, PLAIN])
@pytest.mark.parametrize("edit", [*EDITS, "cancelled"])
@pytest.mark.parametrize("what", CHANGES)
def test_a_person_edits_a_date_while_a_change_waits(what: str, edit: str, day: str, drops: bool, after: bool) -> None:
    if not drops and day != PLACE:
        pytest.skip("they keep what they have: nothing to be mistaken for")
    for fake, i, was, want in stops(what, drops, after):
        e = fake.events[i]
        if not e.recurrence:
            continue  # a single event for a moment: see below
        if edit == "cancelled":
            fake.person_deletes(i, day)
            may = [{**s.overrides, day: {"cancelled": True}} for s in (was, want)]
        else:
            if date.fromisoformat(day) in e.cancelled:
                continue  # nothing there to be edited
            body, own = (on(day, x) for x in EDITS[edit])
            fake.person_edits(i, day, **body)
            # An edit of a date that we were about to cancel wins, with what the date had
            had = [was if want.overrides.get(day) == {"cancelled": True} else s for s in (was, want)]
            may = [
                {**s.overrides, day: {**h.overrides.get(day, {}), **own}} for s, h in zip((was, want), had, strict=True)
            ]
        assert finished(fake, i, want).overrides in may


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("drops", [True, False])
@pytest.mark.parametrize("what", ["a date is back", "another time"])
def test_a_person_takes_away_what_we_had_written(what: str, drops: bool, after: bool) -> None:
    """A date that has all it is to have again, and one part of it goes: that was a person."""
    seen = 0
    for fake, i, _was, want in stops(what, drops, after):
        single = fake.events[i].singles.get(date.fromisoformat(RICH))
        if single and {"subject", "location"} <= single.own.keys():
            seen += 1
            fake.person_edits(i, RICH, location={"displayName": WEEKLY.location})
            own = {f: v for f, v in OWN[RICH].items() if f != "location"}
            assert finished(fake, i, want).overrides[RICH] == own
    assert seen > 2


def test_a_person_writes_again_what_a_date_had() -> None:
    """It was to get another name with the change that waits. What they write into it then is theirs, though it is what
    the date had before."""
    seen = 0
    for fake, i, _was, want in stops("a date is back, another has a new name", True, True):
        single = fake.events[i].singles.get(date.fromisoformat(RICH))
        if not fake.events[i].recurrence or (single and single.own):
            continue
        seen += 1
        when = {f: {"dateTime": OWN[RICH][f] + ":00", "timeZone": W} for f in ("start", "end")}
        texts = {"location": {"displayName": "Stadium"}, "body": {"contentType": "text", "content": "Bring a flag"}}
        fake.person_edits(i, RICH, subject="Match", **when, **texts)
        assert finished(fake, i, want).overrides == {**want.overrides, RICH: OWN[RICH]}
    assert seen


@pytest.mark.parametrize("until", ["", ";UNTIL=20270601T215959Z"])
@pytest.mark.parametrize("edit", ["title", "time", "day", "nothing"])
def test_a_person_edits_it_while_it_is_a_single_event(edit: str, until: str) -> None:
    """For a moment there is no other way to bring a date back: that it does not repeat then is not their doing."""
    seen = 0
    for after in (False, True):
        for fake, i, _was, want in stops("a date is back", True, after, WEEKLY.rrule + until):
            if fake.events[i].recurrence:
                continue
            seen += 1
            due = want
            if edit == "title":
                fake.person_edits(i, subject="Theirs")
                due = replace(want, title="Theirs")
            elif edit in ("time", "day"):
                day = "2027-01-05" if edit == "time" else "2027-01-06"
                fake.person_edits(i, **on(day, EDITS["time"][0]))
                due = replace(want, start=f"{day}T07:00", end=f"{day}T08:00")
                if edit == "day":  # the dates it had are no dates of this one
                    due = replace(due, overrides={}, rrule=due.rrule.replace("0601T", "0602T"))
            assert finished(fake, i, want) == due
    assert seen > 1


@pytest.mark.parametrize("next_change", [{"title": "Ours"}, {}])
@pytest.mark.parametrize("edit", EDITS)
def test_a_person_edits_a_date_that_outlook_did_not_take(edit: str, next_change: dict[str, str]) -> None:
    """Its series was moved, which emptied it, and what it had was refused: that is still what it has here."""
    from test_family_outlook import refusing

    from chairframe.family import outlook

    fake = OutlookFake()
    made = link(fake).create("e1", replace(WEEKLY, overrides={RICH: OWN[RICH], PLACE: OWN[PLACE]}))
    really = fake._apply_single
    refusing(fake, RICH)
    o = link(fake)
    with pytest.raises(outlook.Refused):
        o.update(made, replace(made.series, **TIMES))
    assert o.get(made.remote_id).series.overrides == made.series.overrides
    fake._apply_single = really
    body, own = (on(RICH, x) for x in EDITS[edit])
    fake.person_edits(made.remote_id, RICH, **body)
    due = {**OWN[RICH], **own}
    said = o.get(made.remote_id)
    assert said.series.overrides == {RICH: due, PLACE: OWN[PLACE]}
    done = o.update(said, replace(said.series, **next_change))  # the next change writes it there too
    assert done.series.overrides == {RICH: due, PLACE: OWN[PLACE]}
    assert "kept" not in o._view(o._read(made.remote_id)).state
    assert o._view(o._read(made.remote_id)).seen[RICH].own == due


@pytest.mark.parametrize("then", ["before", "after"])
@pytest.mark.parametrize("follows", [False, True])
@pytest.mark.parametrize("day", [RICH, PLACE])
@pytest.mark.parametrize("edit", [*EDITS, "cancelled", "as before"])
@pytest.mark.parametrize("what", [*CHANGES, "a name", "nothing but a date"])
def test_a_person_edits_a_date_just_as_we_write_its_series(
    what: str, edit: str, day: str, follows: bool, then: str
) -> None:
    """`follows`: whether the series gets another version with it, which our write would then be refused for. When it
    does not, and we write new times or another rule, Outlook itself drops the date: nobody has seen the edit."""
    change = CHANGES.get(what) or (
        (lambda s: replace(s, title="Final"))
        if what == "a name"
        else (lambda s: replace(s, overrides={**OWN, day: {**OWN[day], "title": "Ours"}}))
    )
    fake = OutlookFake()
    fake.master_follows = follows
    made = link(fake).create("e1", replace(WEEKLY, overrides=OWN))
    i, want, done, asked = made.remote_id, change(made.series), [], []

    def person(method: str, _: str) -> None:
        asked.append(method)
        if not done and (method if then == "before" else "".join(asked[-2:-1])) == "PATCH":
            done.append(method)
            if edit == "cancelled":
                fake.person_deletes(i, day)
            elif edit == "as before":  # it is all as in the series again
                texts = {"subject": WEEKLY.title, "location": {"displayName": WEEKLY.location}}
                times = {
                    f: {"dateTime": f"{day}T{h}:00", "timeZone": W} for f, h in (("start", "17:00"), ("end", "18:30"))
                }
                fake.person_edits(i, day, **texts, **times, body={"contentType": "text", "content": WEEKLY.notes})
            else:
                fake.person_edits(i, day, **on(day, EDITS[edit][0]))

    person.again = True  # type: ignore[attr-defined]  # it is called for every request
    fake.before = person
    o = link(fake)
    try:
        said = o.update(o.get(i), want).series
    except Changed:
        said = o.get(i).series
    fake.before = None
    assert done
    now = said.overrides.get(day, {})
    if not follows and then == "before" and (want.start, want.rrule) != (WEEKLY.start, WEEKLY.rrule):
        assert now == want.overrides.get(day, {})  # gone before anybody could read it, and all is as we meant it
    elif edit == "cancelled":
        assert now == {"cancelled": True}
    elif edit == "as before":
        # Moved: nobody can know that it was not our write. And after that write it may show this already
        moved = (want.start, want.rrule) != (WEEKLY.start, WEEKLY.rrule)
        assert moved or "location" not in now
    else:
        assert {f: now.get(f) for f in EDITS[edit][1]} == on(day, EDITS[edit][1])


NEW_TEXTS = [
    {"title": "Final", "location": "School", "notes": "New shoes"},
    {"title": "Cup", "location": "Park", "notes": "Old shoes"},
]


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("edit", [*EDITS, None])
def test_a_copy_of_an_older_text_is_nobodys_edit(edit: str | None, moved: bool, after: bool) -> None:
    """A date in Outlook can have texts of its own that say what the series says. Two changes of the series, one after
    the other, are both cut off, and those texts are still there: nobody has given them to that date."""
    seen = 0
    texts = {"subject": WEEKLY.title, "location": {"displayName": WEEKLY.location}}
    body = {"contentType": "text", "content": WEEKLY.notes}
    for m in range(1, 9):
        for n in range(1, 9):
            fake = OutlookFake()
            fake.drops_dates = False
            made = link(fake).create("e1", replace(WEEKLY, overrides={PLACE: OWN[PLACE]}))
            i, hit = made.remote_id, []
            fake.person_edits(i, PLAIN, **texts, body=body)
            fake.person_edits(i, PLACE, subject=WEEKLY.title, body=body)
            now = link(fake).get(i)
            assert now.series == made.series
            for skip, new in zip((m, n), NEW_TEXTS, strict=True):
                now = replace(now, series=replace(now.series, **new, **(TIMES if moved else {})))
                fake.faults = [Fault("timeout", after, skip=skip, path="/me/")]
                o = link(fake)
                with contextlib.suppress(ServiceDown, Changed):
                    o.update(o.get(i), now.series)
                hit.append(not fake.faults)
                fake.faults = []
                now = link(fake).get(i)
                assert now.series.overrides == {PLACE: OWN[PLACE]}
            seen += all(hit)
            due = {PLACE: OWN[PLACE]}
            if edit:
                what, own = (on(PLAIN, x) for x in EDITS[edit])
                fake.person_edits(i, PLAIN, **what)
                due[PLAIN] = own
            assert finished(fake, i, now.series).overrides == due
    assert seen > 5


def test_a_copy_of_an_event_that_is_half_written_is_what_outlook_shows() -> None:
    """All our properties go with a copy, also what is still to be done: that is about the event that it was made of."""
    seen = 0
    for what in CHANGES:
        for fake, i, was, want in stops(what, True, True):
            seen += 1
            raw = link(fake)._read(i)
            shown = replace(link(fake)._view(raw).series, overrides={})
            twin = fake.person_copies(i).id
            o = link(fake)
            r = {x.remote_id: x for x in o.changes(None).items}
            e = fake.events[twin]
            if e.recurrence:
                own = {d.isoformat() for d, x in e.singles.items() if x.own} | {d.isoformat() for d in e.cancelled}
                assert r[twin].series.overrides.keys() <= own
                assert r[twin].series.rrule == shown.rrule
            else:
                assert r[twin].series.rrule == "" and r[twin].series.overrides == {}
            assert o.update(r[twin], r[twin].series).series == r[twin].series
            assert r[i].series in (was, want) and link(fake).get(i).series == r[i].series
    assert seen > 20
