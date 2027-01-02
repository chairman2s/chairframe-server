"""What a person gives an event in one service that is no part of a family's calendar (an alarm, a colour, whether one
is busy) stays with it where our writes delete it there and make it again, and goes along with "this and all later
dates" (docs/family.md, Sync)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from test_family_amid import AT, Home

from chairframe.family import ical

SERIES = {"title": "#1 Party", "rrule": "FREQ=WEEKLY;COUNT=8", **AT}

OLD = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//x//EN
METHOD:REQUEST
BEGIN:VEVENT
UID:old
DTSTAMP:20270101T000000Z
DTSTART;TZID=Europe/Oslo:20271101T171500
DTEND;TZID=Europe/Oslo:20271101T174500
RRULE:FREQ=WEEKLY;COUNT=8
SUMMARY:Party
SEQUENCE:7
ORGANIZER:mailto:a@example.org
ATTENDEE;PARTSTAT=ACCEPTED:mailto:b@example.org
CATEGORIES:School
BEGIN:VALARM
ACTION:DISPLAY
DESCRIPTION:x
TRIGGER:-PT15M
END:VALARM
END:VEVENT
BEGIN:VEVENT
UID:old
DTSTAMP:20270101T000000Z
RECURRENCE-ID;TZID=Europe/Oslo:20271108T171500
DTSTART;TZID=Europe/Oslo:20271108T191500
DTEND;TZID=Europe/Oslo:20271108T194500
SUMMARY:Party
CATEGORIES:Trip
END:VEVENT
END:VCALENDAR
"""


def dressed(h: Home, who: str, which: int) -> Any:
    """Gives it the first, second … of what the tool can give an event there. How it looks then."""
    p, e = h.house.people[who], h.event(who)

    class Pick:
        choice = staticmethod(lambda some: some[which % len(some)])
        randrange = staticmethod(lambda *_: 7)

    was, p.r = p.r, Pick
    try:
        p.dress(e.id)
    finally:
        p.r = was
    return p.more(e.id)


def looks(h: Home, who: str) -> dict[str, Any]:
    p = h.house.people[who]
    return {e.mark: p.more(e.id) for e in p.all().values()}


@pytest.mark.parametrize("which", range(6))
@pytest.mark.parametrize("what", ["undo", "undo later", "deleted there", "edit", "later", "from the first", "twice"])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_what_an_event_has_there_besides_ours_stays(tmp_path: Path, who: str, what: str, which: int) -> None:
    h = Home(tmp_path, "reported", dressed="1")
    h.say("events", "wall.1", set=SERIES)
    h.rest()
    want = dressed(h, who, which)
    h.rest()
    h.house.now += 600
    if what == "later":
        h.say("events", "wall.1", split="2027-11-22", to="wall.2", set={"title": "#2 Cup"})
        h.house.settle()
        h.house.check()
        assert looks(h, who) == {"#1": want, "#2": want}
        return
    if what == "from the first":
        h.say("events", "wall.1", split="2027-11-01", to="wall.2", set={"title": "#1 Cup"})
        h.house.settle()
        assert looks(h, who) == {"#1": want}
        return
    if what == "edit":
        other = "apple" if who == "google" else "google"
        h.change(other, {"location": "Club"})
        h.house.now += 5
    if what == "deleted there":
        p, e = h.house.people[who], h.event(who)
        p.told([e.id], lambda: p.remove(e))
        h.house.step(who)
    else:
        h.say("events", "wall.1", delete=True)
        h.house.settle() if what in ("undo later", "twice") else h.house.step(who)
    if what != "edit":
        h.say("events", "wall.1", set={"title": "#1 Party"})
    h.house.settle()
    if what == "twice":
        h.say("events", "wall.1", delete=True)
        h.house.settle()
        h.say("events", "wall.1", set={"title": "#1 Party"})
        h.house.settle()
    assert looks(h, who) == {"#1": want}


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_it_is_put_back_elsewhere_after_another_took_its_place(
    tmp_path: Path, who: str, known: bool, before: bool
) -> None:
    """All dates became #2, and #1 is back from another calendar: both have what #1 had there. `before`: it had been
    deleted once, without the alarm. `known`: the delete had come there before the restore."""
    h = Home(tmp_path, "reported", dressed="1")
    h.say("events", "wall.1", set=SERIES)
    h.rest()
    if before:
        h.say("events", "wall.1", delete=True)
        h.house.settle()
        h.say("events", "wall.1", set={"title": "#1 Party"})
        h.rest()
    want = dressed(h, who, 0)
    h.rest()
    h.house.now += 600
    other = "apple" if who == "google" else "google"
    p, e = h.house.people[other], h.event(other)
    was = p.keep(e)
    h.say("events", "wall.1", split="2027-11-01", to="wall.2", set={"title": "#2 Cup"})
    h.house.step(other)
    if known:
        h.house.step(who)
    p.told([e.id], lambda: p.restore(e.id, was))
    h.house.now += 60
    h.house.step(other)
    h.house.settle()
    assert looks(h, who) == {"#1": want, "#2": want}


def test_a_new_file_like_an_old_one_has_nothing_of_its_guests() -> None:
    old = OLD.replace("\n", "\r\n")
    new = ical.like(old, "new", "made", 1.8e9)
    assert new
    series = ical.read(old).series
    assert series
    text = ical.write(series, "new", new)
    assert set(re.findall(r"^UID:(.*)\r$", text, re.M)) == {"new"}
    assert "ORGANIZER" not in text and "ATTENDEE" not in text and "METHOD" not in text and "SEQUENCE:7" not in text
    assert "BEGIN:VALARM" in text and "CATEGORIES:School" in text and "CATEGORIES:Trip" in text
    assert ical.read(text).series == series and ical.read(text).mark == "made"
    assert ical.like("nonsense", "new", "made", 1.8e9) is None
