"""Faults that households of tools/family_stress.py found, each as short as it can be: what only looked like a person's
change of a date, and what looked like somebody else's event though it was ours (docs/family.md, Whose change is it)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import test_family_amid as amid  # its folder and tools/ are on the path by that

fs = amid.fs
DAY = amid.DAY
Home = amid.Home
SERIES = {"title": "#1 Dinner", "notes": "Bring cake", "rrule": "FREQ=WEEKLY;UNTIL=20271122T225959Z", **amid.AT}


def once(h: Any, who: str, when: Any, do: Any) -> list[int]:
    """Has a person do something as soon as a write for which `when` is true is on its way there."""
    way = h.house.ways[who]
    give, done = way.give, []

    def amid_it(request: Any) -> Any:
        if request.method in ("PUT", "PATCH", "DELETE") and not done and when(request):
            done.append(1)
            h.house.now += 1
            do()
        return give(request)

    way.give = amid_it
    return done


def start(folder: Path, rewrites: str = "kept", **own: Any) -> Any:
    h = Home(folder, rewrites)
    h.say("events", "wall.1", set=SERIES)
    if own:
        h.date(set=own)
    h.rest()
    return h


@pytest.mark.parametrize("own", [{"title": "#1 Own"}, {"start": f"{DAY}T19:00", "end": f"{DAY}T20:00"}])
@pytest.mark.parametrize(
    "new", [{"title": "#1 Cup"}, {"notes": "Bring tea"}, {"title": "#1 Cup", "notes": "Bring tea"}]
)
@pytest.mark.parametrize(("who", "rewrites"), amid.SERVICES)
@pytest.mark.parametrize("cancelled", ["here", "in Apple"])
def test_a_new_text_for_the_series_brings_no_cancelled_date_back(
    tmp_path: Path, who: str, rewrites: str, new: dict[str, str], own: dict[str, str], cancelled: str
) -> None:
    if who == "apple" and cancelled != "here":
        pytest.skip("both in one file")
    h = start(tmp_path, rewrites, **own)
    if cancelled == "here":
        h.date(set={"cancelled": True})
    else:
        h.cancel_date("apple")
        h.house.now += 60
    h.change(who, new)
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert e.dates[DAY] is None
    assert all(getattr(e, f) == v for f, v in new.items())


@pytest.mark.parametrize("own", [False, True])
def test_a_cancel_in_an_old_copy_does_not_beat_what_the_split_series_gave_its_date(tmp_path: Path, own: bool) -> None:
    """Outlook cannot have a series with that rule once its later dates are taken off, and shows the old one."""
    h, day = Home(tmp_path, ""), "2027-05-21"
    rule = "FREQ=YEARLY;BYMONTH=5;BYDAY=3FR;COUNT=2"
    at = {"tz": "Europe/Oslo", "all_day": False, "rrule": rule}
    h.say("events", "wall.1", set={"title": "#1 Dinner", "start": f"{day}T17:00", "end": f"{day}T18:00", **at})
    h.rest()
    h.say("events", "wall.1", set={"start": "2027-01-07T17:00", "end": "2027-01-07T18:00", "rrule": rule})
    h.rest()
    h.say("events", "wall.1", split=day, to="wall.2", set={"title": "#2 Cup"})
    h.house.settle()
    h.house.now += 600
    if own:
        h.say("overrides", f"wall.2@{day}", set={"title": "#2 Own"})
        h.house.settle()
        h.house.now += 600
    p = h.house.people["outlook"]
    (old,) = [e for e in p.all().values() if e.mark == "#1"]
    assert day in old.spans()
    p.told([old.id], lambda: p.cancel(old, day))
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.2")
    assert (e.dates[day]["title"] == "#2 Own") if own else (e.dates[day] is None)


@pytest.mark.parametrize("who", ["outlook", "google", "apple"])
def test_what_a_date_had_got_here_comes_back_with_it(tmp_path: Path, who: str) -> None:
    """It gets a title here and is cancelled; a calendar that has heard of neither gives it a time, which brings it
    back: with the title that it had here last, not with the one that this calendar still shows."""
    h = start(tmp_path, title="#1 Old")
    h.date(set={"title": "#1 New", "location": "Hall"})
    h.date(set={"cancelled": True})
    h.change_date(who, {"start": f"{DAY}T19:00", "end": f"{DAY}T20:00"})
    e = h.rest()
    date = e.dates[DAY]
    assert (date["title"], date["location"], date["start"]) == ("#1 New", "Hall", f"{DAY}T19:00")


@pytest.mark.parametrize("what", ["title", "time"])
@pytest.mark.parametrize(("who", "rewrites"), [("google", "reported"), ("google", "kept"), ("outlook", "")])
def test_a_date_saved_unchanged_just_before_our_change_goes_along(
    tmp_path: Path, who: str, rewrites: str, what: str
) -> None:
    if what == "time" and (who, rewrites) != ("google", "kept"):
        pytest.skip("there a move takes the date along, or undoes what it had")
    h = start(tmp_path, rewrites)
    new = {"title": "#1 New"} if what == "title" else {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}
    h.say("events", "wall.1", set=new)

    def save() -> None:
        h.change_date(who, {"title": "#1 Dinner x"})
        h.change_date(who, {"title": "#1 Dinner"})

    done = once(h, who, lambda request: True, save)
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert done and DAY not in e.dates


@pytest.mark.parametrize("new", [False, True], ids=["known", "changed just before"])
@pytest.mark.parametrize("later", [False, True], ids=["shorter", "shorter and moved"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
@pytest.mark.parametrize("stop", ["412", "crash after"])
def test_what_we_take_out_in_google_is_never_taken_for_a_persons_cancel(
    tmp_path: Path, stop: str, rewrites: str, later: bool, new: bool
) -> None:
    """Our shorter series leaves a changed date behind, which we cancel. Whatever stops us: made longer there,
    the series has that date."""
    own = {"title": "#1 Own", "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"}
    h = start(tmp_path, rewrites, **({} if new else own))
    h.house.now += 600
    moved = {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"} if later else {}
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20271102T225959Z", **moved})
    way, cancelled = h.house.ways["google"], []

    def plan(request: Any) -> str:
        if request.method == "PATCH" and b'"cancelled"' in request.content and not cancelled:
            cancelled.append(1)
            return stop if stop != "412" else ""
        if stop == "412" and len(cancelled) == 1 and request.method == "PATCH":
            cancelled.append(2)
            h.change("google", {"location": "Club"})  # so that this one is refused
        return ""

    way.plan = plan
    if new:
        once(h, "google", lambda request: True, lambda: h.change_date("google", own))
    for _ in range(3):
        try:
            h.house.settle()
            break
        except fs.Crash:
            continue
    if not cancelled:
        pytest.skip("Google took the date along")
    h.house.now += 600
    now = h.event("google")
    h.change("google", {"start": now.start, "end": now.end, "tz": now.tz, "rule": "FREQ=WEEKLY;UNTIL=20271122T225959Z"})
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert e.dates.get(DAY, 0) is not None


@pytest.mark.parametrize("edited", [False, True])
def test_our_copy_of_an_invitation_and_the_invitation_itself(tmp_path: Path, edited: bool) -> None:
    """Google has it, our copy reaches Apple as we are stopped, and then the mail puts the real one there too."""
    h = Home(tmp_path, "kept")
    house, uid = h.house, "1-invite@example.org"
    e = fs.Ev("", "#1 Invitation", "Hall", "", "2027-11-01T17:15", "2027-11-01T17:45", "Europe/Oslo")
    house.oracle.shared.add("#1")
    house.land("google", e, uid)
    house.step("google")
    way = house.ways["apple"]
    way.plan = lambda request: "crash after" if request.method == "PUT" else ""
    with pytest.raises(fs.Crash):
        house.step("apple")
    way.plan = lambda request: ""
    house.land("apple", e, uid)
    p = house.people["apple"]
    if edited:
        (ours,) = [x for x in p.all().values() if "invite" not in x.id]
        p.told(
            [ours.id],
            lambda: p.change(
                ours, {"start": ours.start, "end": ours.end, "tz": ours.tz, "rule": ours.rule, "location": "Club"}
            ),
        )
    house.now += 60
    house.settle()
    assert len(house.store.all("events")) == 1
    for who in ("google", "apple"):
        assert len(house.people[who].all()) == 1
    (key,) = house.store.all("events")
    assert fs.read_hub(house.store, key).location == ("Club" if edited else "Hall")


def test_private_in_google_just_before_we_delete_the_first_half_of_a_split(tmp_path: Path) -> None:
    h = start(tmp_path)
    h.say("events", "wall.1", split="2027-11-01", to="wall.2", set={"title": "#2 Cup"})
    google = h.house.google
    cal = google.calendars["primary"]
    (old,) = [i for i, x in cal.events.items() if "recurringEventId" not in x]
    done = once(
        h,
        "google",
        lambda request: request.method == "DELETE" or old in str(request.url),
        lambda: google.person.edit(old, visibility="private"),
    )
    h.house.settle()
    there = [x for x in cal.events.values() if x["status"] != "cancelled" and "recurringEventId" not in x]
    assert done and [x.get("visibility") for x in there] == ["private"]


@pytest.mark.parametrize("acts", ["puts it back", "names it", "moves it", "cancels it"])
@pytest.mark.parametrize("cancelled", [True, False], ids=["a cancelled date", "a changed date"])
@pytest.mark.parametrize("at", ["18:15", "00:15", "23:30"])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_what_a_person_does_to_one_date_as_we_move_the_series_cancels_no_other(
    tmp_path: Path, rewrites: str, stamps: str, at: str, cancelled: bool, acts: str
) -> None:
    """The 8th has a title of its own, and nobody touches it."""
    if (acts == "puts it back") != cancelled and acts != "names it":
        pytest.skip("it is that already")
    h, other = Home(tmp_path, rewrites, stamps=stamps), "2027-11-15"
    h.say("events", "wall.1", set=SERIES)
    h.date(set={"title": "#1 Other"})
    h.say("overrides", f"wall.1@{other}", set={"cancelled": True} if cancelled else {"location": "Hall"})
    h.house.settle()
    h.house.now += 600
    end = fs.plus(f"2027-11-01T{at}", fs.timedelta(minutes=30))
    h.say("events", "wall.1", set={"start": f"2027-11-01T{at}", "end": end})
    p, e = h.house.people["google"], h.event("google")

    def act() -> None:
        own = {"title": "#1 Its"} if acts == "names it" else {"start": f"{other}T09:00", "end": f"{other}T10:00"}
        if acts == "puts it back":
            p.told([e.id], lambda: p.uncancel(e, other))
        elif acts == "cancels it":
            p.told([e.id], lambda: p.cancel(e, other))
        else:
            h.change_date("google", own, other)

    done = once(h, "google", lambda request: b"dateTime" in request.content, act)
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert done and now.dates[DAY]["title"] == "#1 Other"
    assert acts == "cancels it" or cancelled or now.dates[other] is not None  # and this one nobody cancelled


def test_the_series_gets_a_new_text_just_before_each_of_two_writes_of_ours(tmp_path: Path) -> None:
    """The wall sets a date back to its series as somebody changes the notes of the series, and again the moment we put
    that right: the date is still one that nobody gave notes of its own."""
    h = Home(tmp_path, "local")
    h.say("events", "wall.1", set={**SERIES, "notes": "Old"})
    h.date(set={"notes": "Its"})
    h.house.settle()
    h.house.now += 600
    h.date(set={"notes": None})
    p, e, n = h.house.people["google"], h.event("google"), 0

    def note() -> None:
        nonlocal n
        n += 1
        p.told([e.id], lambda: p.change(h.event("google"), {"notes": f"New {n}"}))

    first = once(h, "google", lambda request: b"description" in request.content, note)
    h.house.step("google")
    second = once(h, "google", lambda request: request.method == "PATCH", note)
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert first and second and now.notes == "New 2"
    assert now.dates.get(DAY, {"notes": "New 2"})["notes"] == "New 2"


@pytest.mark.parametrize("ours", ["title", "time", "title and time", "title and notes"])
@pytest.mark.parametrize("series", [{"notes": "New"}, {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}])
@pytest.mark.parametrize("theirs", ["location", "start", "title"])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_an_edit_of_a_date_between_our_write_of_its_series_and_of_that_date(
    tmp_path: Path, rewrites: str, theirs: str, series: dict[str, str], ours: str
) -> None:
    """The date had a title and an hour of its own, and gets others here, with a change of its series. When that of the
    series has arrived, somebody in Google changes another part of the date: ours is still to come."""
    if (theirs, ours) in {("title", "title"), ("start", "time")} or ("and" in ours and theirs == "title"):
        pytest.skip("the same part")
    h = start(tmp_path, rewrites, title="#1 Own", start=f"{DAY}T19:00", end=f"{DAY}T20:00")
    h.house.now += 600
    h.say("events", "wall.1", set=series)
    title, time = {"title": "#1 Ours"}, {"start": f"{DAY}T21:00", "end": f"{DAY}T21:30"}
    want = {"title": title, "time": time, "title and time": title | time, "title and notes": title | {"notes": "Its"}}[
        ours
    ]
    if theirs == "start":
        want = {f: v for f, v in want.items() if f not in ("start", "end")}
    h.date(set=want)
    edit = {
        "location": {"location": "Club"},
        "title": {"title": "#1 Theirs"},
        "start": {"start": f"{DAY}T09:00", "end": f"{DAY}T10:00"},
    }[theirs]
    a_date = r"/events/[^/]*_\d{8}T\d{6}Z$"
    written = lambda q: q.method == "PATCH" and bool(fs.re.search(a_date, q.url.path))  # noqa: E731
    done = once(h, "google", written, lambda: h.change_date("google", edit))
    h.house.settle()
    got = fs.read_hub(h.house.store, "wall.1").dates[DAY]
    assert done and {f: got.get(f) for f in want | edit} == want | edit


@pytest.mark.parametrize("follows", [True, False], ids=["", "the series has no new version by that"])
@pytest.mark.parametrize("edited", [False, True], ids=["saved only", "edited"])
def test_a_date_saved_in_outlook_as_it_was_goes_along_with_its_series(
    tmp_path: Path, follows: bool, edited: bool
) -> None:
    """The app loses an empty line of the notes as it saves the date. That is all: the date has not been edited."""
    h = Home(tmp_path, "kept")
    h.house.outlook.master_follows = follows
    h.say("events", "wall.1", set={**SERIES, "location": "Hall", "notes": "One\n\ntwo"})
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 New", "location": ""})
    new = {"notes": "One\ntwo", **({"title": "#1 Its"} if edited else {})}
    done = once(h, "outlook", lambda q: q.method == "PATCH", lambda: h.change_date("outlook", new))
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert done and now.title == "#1 New" and now.dates.get(DAY, {}).get("title") == ("#1 Its" if edited else None)


@pytest.mark.parametrize("follows", [True, False])
@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("new", [{"end": "2027-11-01T21:00"}, {"start": "2027-11-01T09:00"}, {"title": "#1 New"}])
def test_a_date_saved_as_it_was_just_before_the_series_gets_other_times(
    tmp_path: Path, new: dict[str, str], edited: bool, follows: bool
) -> None:
    """In an Outlook that keeps the single dates of a series that is moved."""
    h = Home(tmp_path, "kept", drops_dates="")
    h.house.outlook.master_follows = follows
    h.say("events", "wall.1", set=SERIES)
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set=new)
    theirs = {"location": "Club"} if edited else {}
    done = once(h, "outlook", lambda q: q.method == "PATCH", lambda: h.change_date("outlook", theirs))
    h.rest()
    now = fs.read_hub(h.house.store, "wall.1")
    whole = fs.on_that(now, DAY)
    assert done and {f: v for f, v in now.dates.get(DAY, whole).items() if v and f != "location"} == {
        f: v for f, v in whole.items() if v and f != "location"
    }
    assert now.dates.get(DAY, {}).get("location", "") == theirs.get("location", "")


@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
@pytest.mark.parametrize("moved", [False, True], ids=["another zone", "another time"])
def test_an_event_that_only_got_another_zone_is_still_deleted(tmp_path: Path, who: str, moved: bool) -> None:
    """Deleted there while it was given a zone with the same clock here. With another time it stays: that is an edit."""
    h = Home(tmp_path, "kept")
    at = {"start": "2027-11-03T01:00", "end": "2027-11-03T03:00", "tz": "UTC"}
    h.say("events", "wall.1", set={**SERIES, **at, "rrule": ""})
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set=at | {"tz": "Europe/London"} | ({"end": "2027-11-03T04:00"} if moved else {}))
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.remove(e))
    h.house.settle()
    assert len(h.house.store.all("events")) == moved
    assert all(len(x.all()) == moved for x in h.house.people.values())


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_what_got_only_another_zone_there_is_still_deleted_here(tmp_path: Path, who: str, moved: bool) -> None:
    h = Home(tmp_path, "kept")
    at = {"start": "2027-11-03T01:00", "end": "2027-11-03T03:00", "tz": "UTC"}
    h.say("events", "wall.1", set={**SERIES, **at, "rrule": ""})
    h.house.settle()
    h.house.now += 600
    p, e = h.house.people[who], h.event(who)
    new = at | {"tz": "Europe/London"} | ({"end": "2027-11-03T04:00"} if moved else {})
    p.told([e.id], lambda: p.change(e, new | {"rule": ""}))
    h.say("events", "wall.1", delete=True)
    h.house.settle()
    assert len(h.house.store.all("events")) == moved
    assert all(len(x.all()) == moved for x in h.house.people.values())


@pytest.mark.parametrize("stop", ["after", "late", "412"])
@pytest.mark.parametrize(("who", "rewrites"), [("outlook", ""), ("google", "reported"), ("google", "kept")])
def test_dates_that_go_back_to_their_series_all_get_there(tmp_path: Path, who: str, rewrites: str, stop: str) -> None:
    """The series gets a new title and its dates lose theirs. We are stopped after the first of them."""
    h = start(tmp_path, rewrites, title="#1 Own")
    last = "2027-11-15"
    h.say("overrides", f"wall.1@{last}", set={"title": "#1 Other", "notes": "Its own"})
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Cup"})
    h.date(set={"title": None})
    h.say("overrides", f"wall.1@{last}", set={"title": None})
    way, seen = h.house.ways[who], []

    def plan(request: Any) -> str:
        if request.method == "PATCH":
            seen.append(1)
            if len(seen) == 2:
                if stop != "412":
                    return stop
                h.change(who, {"location": "Club"})
        return ""

    way.plan = plan
    h.house.settle()
    e = h.event(who)
    assert e.title == "#1 Cup" and {d["title"] for d in e.dates.values() if d} <= {"#1 Cup"}, e.dates
    assert e.dates[last]["notes"].strip() == "Its own"
    h.house.check()


@pytest.mark.parametrize("rewrites", ["kept", "moved"])
@pytest.mark.parametrize("own", [False, True], ids=["as its series", "with a title from here"])
def test_a_time_that_keeps_a_date_brings_no_old_title(tmp_path: Path, rewrites: str, own: bool) -> None:
    """The series gets a new title and one date of it is cancelled; between our two writes somebody gives that date
    another time, which beats the cancel. The old title of the series, which Google left on it, is nobody's edit."""
    h = start(tmp_path, rewrites, start=f"{DAY}T19:00", end=f"{DAY}T20:00")
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Cup"})
    if own:
        h.date(set={"title": "#1 Own"})
    h.date(set={"cancelled": True})
    later = {"start": f"{DAY}T21:00", "end": f"{DAY}T21:30"}
    done = once(h, "google", lambda q: b"cancelled" in q.content, lambda: h.change_date("google", later))
    h.house.settle()
    date = fs.read_hub(h.house.store, "wall.1").dates[DAY]
    assert done and date is not None
    assert date["start"] == later["start"] and date["title"] == ("#1 Own" if own else "#1 Cup")
    h.house.check()


@pytest.mark.parametrize("theirs", [{"title": "#1 Theirs"}, {"title": "#1 Theirs", "start": f"{DAY}T07:15"}])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_a_date_that_somebody_edits_again_as_we_put_its_notes_right(
    tmp_path: Path, rewrites: str, theirs: dict[str, str]
) -> None:
    """Somebody in Google gives a date a title just before our new notes of the series, which leaves the old ones on the
    date. As we begin to put those right, they edit that date once more: that is no writing of ours."""
    h = start(tmp_path, rewrites)
    h.house.now += 600
    h.say("events", "wall.1", set={"notes": "Bring tea"})
    first = once(h, "google", lambda q: q.method == "PATCH", lambda: h.change_date("google", {"title": "#1 First"}))
    h.house.step("google")
    again = once(h, "google", lambda q: b'"cfj0"' in q.content, lambda: h.change_date("google", theirs))
    h.rest()
    got = fs.read_hub(h.house.store, "wall.1")
    if not again:
        pytest.skip("Google left no old notes on the date")
    assert first and got.notes == "Bring tea" and got.dates[DAY] == got.dates[DAY] | theirs
    assert got.dates[DAY].get("notes", "Bring tea") == "Bring tea"


@pytest.mark.parametrize("looks", ["1", ""])  # whether Outlook looks at If-Match
@pytest.mark.parametrize("filters", ["1", ""])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_a_change_here_beats_a_delete_just_before_it_arrives(
    tmp_path: Path, who: str, filters: str, looks: str
) -> None:
    """Outlook changes an event that is in Deleted Items by then: that does not make the delete one that knew of it."""
    h = Home(tmp_path, "kept", filters_uid=filters, if_match=looks)
    h.say("events", "wall.1", set={**SERIES, "rrule": ""})
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 New"})
    p = h.house.people[who]
    done = once(h, who, lambda q: q.method in ("PATCH", "PUT"), lambda: p.remove(h.event(who)))
    h.house.settle()
    assert done and fs.read_hub(h.house.store, "wall.1").title == "#1 New"
    assert [e.title for e in p.all().values()] == ["#1 New"]


@pytest.mark.parametrize("first", [{"notes": "Tea"}, {"title": "#1 Tea"}, {"location": "Hall"}])
def test_dates_lost_while_a_cancelled_one_came_back_are_not_taken_for_a_persons(
    tmp_path: Path, first: dict[str, str]
) -> None:
    """To bring a date back Outlook has to forget them all. Before we have written them again somebody changes a text of
    the series, and then its hour."""
    other = "2027-11-15"
    h = start(tmp_path, cancelled=True)
    h.say("overrides", f"wall.1@{other}", set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.date(set={"cancelled": False, "title": "#1 Back"})
    a_date = lambda q: q.method == "PATCH" and DAY in q.url.path  # noqa: E731
    moved: list[int] = []

    def text() -> None:
        h.change("outlook", first)
        moved.append(0)

    one = once(h, "outlook", a_date, text)
    at = {"start": "2027-11-01T09:00", "end": "2027-11-01T09:30", "rule": "FREQ=WEEKLY;UNTIL=20271122T225959Z"}
    two = once(h, "outlook", lambda q: bool(moved) and a_date(q), lambda: h.change("outlook", at))
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert one and two and now.start == at["start"]
    assert (now.dates[DAY]["title"], now.dates[other]["title"]) == ("#1 Back", "#1 Its")


def test_what_outlook_does_not_take_while_we_finish_a_change_is_said(tmp_path: Path) -> None:
    """In the moment that the event is a single one somebody makes it longer than the time to its next date."""
    h = start(tmp_path, cancelled=True)
    h.house.now += 600
    h.date(set={"cancelled": False, "title": "#1 Back"})
    alone = lambda q: q.method == "PATCH" and b'"recurrence":{' in q.content  # noqa: E731
    p = h.house.people["outlook"]

    def longer() -> None:
        e = h.event("outlook")
        p.told([e.id], lambda: p.change(e, {"start": e.start, "end": "2027-11-09T10:00", "rule": ""}))

    done = once(h, "outlook", alone, longer)
    h.house.settle()
    outlook = next(a for a in h.house.sync.accounts() if a["service"] == "outlook")
    assert done and fs.read_hub(h.house.store, "wall.1").end == "2027-11-09T10:00"
    assert "not up to date" in outlook["problem"], outlook


def test_the_series_in_outlook_gets_a_new_title_before_each_of_our_two_writes_of_a_date(tmp_path: Path) -> None:
    """The wall sets a date back to its series. Just before that arrives the series is renamed, and once more just
    before we give the date the first of the two new titles. Here Outlook does not say that it changed meanwhile."""
    h = Home(tmp_path, "local", if_match="0")
    h.say("events", "wall.1", set=SERIES)
    h.date(set={"title": "#1 Own"})
    h.rest()
    h.house.now += 600
    h.date(set={"title": None})
    p, n = h.house.people["outlook"], 0

    def rename() -> None:
        nonlocal n
        n += 1
        p.told([h.event("outlook").id], lambda: p.change(h.event("outlook"), {"title": f"#1 New {n}"}))
        if n == 1:
            once(h, "outlook", ours, rename)

    ours = lambda q: q.method == "PATCH" and b"subject" in q.content  # noqa: E731
    once(h, "outlook", ours, rename)
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert n == 2 and now.title == "#1 New 2"
    assert now.dates.get(DAY, {}).get("title", now.title) == now.title


@pytest.mark.parametrize("cancelled", ["2027-10-28", "2027-11-07"])
def test_a_series_moved_again_right_after_our_move_loses_no_date_that_nobody_cancelled(
    tmp_path: Path, cancelled: str
) -> None:
    """Google goes by the date in UTC as we move the series away from midnight, and puts a cancelled date on the day
    before. Before we have noted that, somebody moves the series once more."""
    h = Home(tmp_path, "moved")
    day = "2027-09-29"
    h.say(
        "events",
        "wall.1",
        set={"title": "#1 Dinner", "rrule": "FREQ=DAILY", "start": f"{day}T00:00", "end": f"{day}T02:00"},
    )
    h.say("overrides", f"wall.1@{cancelled}", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": f"{day}T16:00", "end": f"{day}T16:15"})
    ours = lambda q: b"extendedProperties" in q.content and b'"start"' not in q.content  # noqa: E731
    done = once(h, "google", ours, lambda: h.change("google", {"start": f"{day}T18:00", "end": f"{day}T18:30"}))
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert done and now.start == f"{day}T18:00"
    assert [d for d, own in now.dates.items() if own is None] == [cancelled]


@pytest.mark.parametrize("title", ["#1 Back", None])
def test_a_cancelled_date_put_back_here_as_somebody_changes_its_series_in_outlook(
    tmp_path: Path, title: str | None
) -> None:
    """We have noted that the date is to come back. Then the series is renamed there, and just before we go on it gets
    another last day: nobody has cancelled the date once more."""
    h = Home(tmp_path, "kept", drops_dates="0")  # Outlook keeps the single dates when somebody changes the pattern
    h.say("events", "wall.1", set=SERIES)
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.date(**({"set": {"cancelled": False, "title": title}} if title else {"delete": True}))
    alone = lambda q: q.method == "PATCH" and b'"recurrence":null' in q.content  # noqa: E731
    noted = lambda q: q.method == "PATCH" and b'"recurrence"' not in q.content  # noqa: E731
    later: list[list[int]] = []

    def rename() -> None:
        h.change("outlook", {"title": "#1 New"})
        later.append(once(h, "outlook", noted, lambda: h.change("outlook", {"until": "2027-11-15"})))

    once(h, "outlook", alone, rename)
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert later[0] and now.title == "#1 New" and "UNTIL=20271115" in now.rule
    for e in (now, h.event("outlook")):
        assert DAY not in e.dates or (e.dates[DAY] or {}).get("title") == (title or "#1 New")


@pytest.mark.parametrize("act", ["changes it", "cancels it"])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "local"])
@pytest.mark.parametrize("stamps", ["same", "later"])
def test_a_series_gets_longer_just_after_somebody_was_at_one_date(
    tmp_path: Path, rewrites: str, stamps: str, act: str
) -> None:
    """Google cancels the dates that differ when the time of their series changes. When they only last longer, that
    looks as if a person had cancelled the date."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=SERIES)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"end": "2027-11-01T18:45"})

    def theirs() -> None:
        h.change_date("google", {"title": "#1 Theirs"}) if act == "changes it" else h.cancel_date("google")
        h.house.now += 0.02  # Google's clock tells which of the two was first

    done = once(h, "google", lambda q: b'"end"' in q.content, theirs)
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert done and now.end == "2027-11-01T18:45"
    if act == "changes it":
        assert now.dates.get(DAY, {}) is not None
    elif rewrites == "kept":  # with the others Google gives all dates the time of our write
        assert now.dates.get(DAY, {}) is None


def test_a_cancel_just_before_a_series_gets_longer_stands_where_google_leaves_its_dates_alone(tmp_path: Path) -> None:
    """Even with the very time of our write: the other cancelled date shows that Google itself has cancelled none."""
    h = Home(tmp_path, "kept")
    h.say("events", "wall.1", set=SERIES)
    h.say("overrides", "wall.1@2027-11-15", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"end": "2027-11-01T18:45"})
    done = once(h, "google", lambda q: b'"end"' in q.content, lambda: h.cancel_date("google"))
    h.house.settle()
    now = fs.read_hub(h.house.store, "wall.1")
    assert done and now.end == "2027-11-01T18:45"
    assert now.dates == {DAY: None, "2027-11-15": None}
