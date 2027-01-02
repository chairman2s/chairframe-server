"""Two people who do not know of each other say something of the same series, and what each of them said holds
(docs/family.md, Sync): a new time here and an end there, a name for one date here and for the series there. With the
people, the services and the judge of tools/family_stress.py."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_family_between import fs
from test_family_same_time import Some

from chairframe.family.series import Series, canon
from chairframe.family.sync import merge, units

SERVICES = ["google", "outlook", "apple"]
OSLO = "Europe/Oslo"
LUNCH = {"title": "#1 Lunch", "location": "", "notes": "", "all_day": False, "tz": OSLO}
LUNCH |= {"start": "2027-05-04T12:00", "end": "2027-05-04T13:00"}  # a Tuesday
DAYS = LUNCH | {"start": "2027-05-04", "end": "2027-05-05", "all_day": True, "tz": ""}


@pytest.fixture(autouse=True)
def tidy() -> Iterator[None]:
    yield
    fs.set_home(OSLO)


def home(tmp_path: Path, services: tuple[str, ...], event: dict[str, Any]) -> Some:
    h = Some(tmp_path, services)
    h.say("events", "wall.1", set=event)
    h.rest()
    h.house.now += 600
    return h


def there(h: Some, who: str, put: dict[str, Any]) -> None:
    """A person changes the series in that calendar's own app."""
    p, e = h.house.people[who], h.event(who)
    p.r.random, was = lambda: 0.9, p.r.random  # without an alarm or a colour besides
    try:
        p.told([e.id], lambda: p.change(e, put))
    finally:
        p.r.random = was
    h.house.now += 60


def moved_home(h: Some, tz: str) -> None:
    fs.set_home(tz)
    h.say("settings", "family", set={"tz": tz})


# ---- a new time or rule, and an end ----

MOVES = {  # what is done here, and the rule that it is to have
    "an hour": ({"start": "2027-05-04T07:00", "end": "2027-05-04T08:00"}, "FREQ=WEEKLY", "20270525"),
    "late": ({"start": "2027-05-04T23:30", "end": "2027-05-05T00:30"}, "FREQ=WEEKLY", "20270525"),
    "early": ({"start": "2027-05-04T00:30", "end": "2027-05-04T01:00"}, "FREQ=WEEKLY", "20270525"),
    "a day": ({"start": "2027-05-05T12:00", "end": "2027-05-05T13:00"}, "FREQ=WEEKLY", "20270525"),
    "a week": ({"start": "2027-05-11T12:00", "end": "2027-05-11T13:00"}, "FREQ=WEEKLY", "20270525"),
    "its zone": (
        {"start": "2027-05-04T19:00", "end": "2027-05-04T20:00", "tz": "Asia/Tokyo"},
        "FREQ=WEEKLY",
        "20270525",
    ),
    "over midnight": (
        {"start": "2027-05-05T02:00", "end": "2027-05-05T03:00", "tz": "Asia/Tokyo"},
        "FREQ=WEEKLY",
        "20270525",
    ),
    "its rule": ({"rrule": "FREQ=DAILY"}, "FREQ=DAILY", "20270525"),
    "its rule and hour": (
        {"start": "2027-05-04T07:00", "end": "2027-05-04T08:00", "rrule": "FREQ=WEEKLY;BYDAY=TU,TH"},
        "FREQ=WEEKLY;BYDAY=TU,TH",
        "20270525",
    ),
}


@pytest.mark.parametrize("later", ["the end", "the move"])
@pytest.mark.parametrize("before", ["", ";UNTIL=20270629T215959Z", ";COUNT=9"], ids=["endless", "until", "count"])
@pytest.mark.parametrize("what", MOVES)
@pytest.mark.parametrize("who", SERVICES)
def test_a_series_is_moved_here_and_ended_there(tmp_path: Path, who: str, what: str, before: str, later: str) -> None:
    """Both hold, whoever was later. The end is a day: no date is dropped or added for the hour that it had."""
    put, rule, last = MOVES[what]
    if "rrule" in put:
        put = put | {"rrule": put["rrule"] + before}
    services = (who, "apple" if who != "apple" else "google")
    h = home(tmp_path, services, LUNCH | {"rrule": "FREQ=WEEKLY" + before})
    e = h.event(who)
    until = "FREQ=WEEKLY;UNTIL=20270525T215959Z"
    acts = [
        lambda: there(h, who, {"start": e.start, "end": e.end, "tz": e.tz, "rule": until, "until": "2027-05-25"}),
        lambda: h.say("events", "wall.1", set=put),
    ]
    for act in acts if later == "the move" else acts[::-1]:
        act()
    h.house.settle()
    (key,) = h.house.store.all("events")
    got = h.house.store.get("events", key)
    s = canon(Series(**{f: got.get(f) or "" for f in ("title", "start", "end", "tz", "rrule")}), OSLO)
    assert s and (s.start, s.rrule) == (put.get("start", LUNCH["start"]), f"{rule};UNTIL={last}")
    for x in services:
        e = h.event(x)
        side = canon(Series("", e.start, e.end, tz=e.tz, rrule=e.rule), OSLO)
        assert side and (side.start, side.rrule) == (s.start, s.rrule), x


@pytest.mark.parametrize("hub_moves", [True, False])
@pytest.mark.parametrize("hub_later", [True, False])
@pytest.mark.parametrize(
    ("old", "move", "end", "want"),
    [
        # a daily series at the same moments in another zone ends a day later there
        (
            "FREQ=DAILY",
            {"start": "2027-05-05T04:00", "end": "2027-05-05T05:00", "tz": "Asia/Tokyo", "rrule": "FREQ=DAILY"},
            "FREQ=DAILY;UNTIL=20270525",
            "FREQ=DAILY;UNTIL=20270526",
        ),
        # the move took the end along, as the store does it: that is no other wish for an end
        (
            "FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270629",
            {"start": "2027-05-05T21:00", "end": "2027-05-05T22:00", "rrule": "FREQ=WEEKLY;BYDAY=WE,FR;UNTIL=20270630"},
            "FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270525",
            "FREQ=WEEKLY;BYDAY=WE,FR;UNTIL=20270525",
        ),
        # made longer
        (
            "FREQ=WEEKLY;UNTIL=20270525",
            {"start": "2027-05-04T07:00", "end": "2027-05-04T08:00", "rrule": "FREQ=WEEKLY;UNTIL=20270525"},
            "FREQ=WEEKLY",
            "FREQ=WEEKLY",
        ),
        # so many times
        (
            "FREQ=WEEKLY",
            {"start": "2027-05-05T21:00", "end": "2027-05-05T22:00", "rrule": "FREQ=WEEKLY"},
            "FREQ=WEEKLY;COUNT=4",
            "FREQ=WEEKLY;COUNT=4",
        ),
    ],
)
def test_a_move_and_an_end_are_merged(
    old: str, move: dict[str, str], end: str, want: str, hub_moves: bool, hub_later: bool
) -> None:
    def series(**more: str) -> Series:
        fields = {"title": "Lunch", "start": "2027-05-04T21:00", "end": "2027-05-04T22:00", "tz": OSLO, **more}
        s = canon(Series(all_day=False, **fields), OSLO)
        assert s
        return s

    was, moved, ended = units(series(rrule=old)), series(**move), series(rrule=end)
    hub, remote = (moved, ended) if hub_moves else (ended, moved)
    out = merge(hub, remote, was, was, lambda *_: 2.0 if hub_later else 1.0, lambda _: 1.5, home=OSLO)
    assert (out["when"], out["rrule"]) == (units(moved)["when"], want)


# ---- an end that is before the start ----


@pytest.mark.parametrize("said", [{}, {"all_day": False}], ids=["the end", "and that it is no whole day"])
@pytest.mark.parametrize("to", ["12:00", "23:30"])
@pytest.mark.parametrize("how", ["here", "here, all dates", "there"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_date_with_only_its_own_end_does_not_end_before_it_starts(
    tmp_path: Path, who: str, how: str, to: str, said: dict[str, bool]
) -> None:
    """Its series is moved past that end: the date ends as its series does again."""
    at = {"start": "2027-05-04T10:30", "end": "2027-05-04T11:30", "rrule": "FREQ=WEEKLY;COUNT=5"}
    h = home(tmp_path, (who,), LUNCH | at)
    h.say("overrides", "wall.1@2027-05-11", set={"end": "2027-05-11T11:45"} | said)
    h.rest()
    h.house.now += 600
    till = to[:3] + "59"
    if how == "there":
        e = h.event(who)
        put = {"start": f"2027-05-04T{to}", "end": f"2027-05-04T{till}", "tz": e.tz, "rule": e.rule}
        there(h, who, put | {"until": e.rule and "2027-06-01"} if who == "outlook" else put)
    elif how == "here":
        h.say("events", "wall.1", set={"start": f"2027-05-04T{to}", "end": f"2027-05-04T{till}"})
    else:
        put = {"start": f"2027-05-18T{to}", "end": f"2027-05-18T{till}"}
        h.say("events", "wall.1", occurrence="2027-05-18", set=put)
    h.house.settle()
    own = h.house.store.get("overrides", "wall.1@2027-05-11") or {}
    assert not own.get("end") or own["end"] >= (own.get("start") or f"2027-05-11T{to}")
    if how == "there" and who == "apple":  # each date in a file has its own start, and that stays
        to, till = "10:30", "11:45"
    for e in (*h.here(), h.event(who)):
        x = e.dates.get("2027-05-11") or {}
        assert (x.get("start", f"2027-05-11T{to}"), x.get("end", f"2027-05-11T{till}")) == (
            f"2027-05-11T{to}",
            f"2027-05-11T{till}",
        )


# ---- "all dates" of an event that does not repeat any more ----


@pytest.mark.parametrize("tz", [OSLO, "America/New_York"])
def test_all_dates_of_an_event_that_does_not_repeat_any_more(tmp_path: Path, tz: str) -> None:
    """A phone that still shows the series says it, by the clock of the home."""
    h = home(tmp_path, ("google",), LUNCH | {"tz": tz, "rrule": "FREQ=WEEKLY;COUNT=5"})
    h.say("events", "wall.1", set={"rrule": ""})
    to = {"start": "2027-05-12T16:30", "end": "2027-05-12T17:30"}
    h.house.store.apply("phone", [{"coll": "events", "key": "wall.1", "occurrence": "2027-05-11", "set": to}], tz=OSLO)
    got = h.house.store.get("events", "wall.1")
    hour = {OSLO: "16:30", "America/New_York": "10:30"}[tz]
    assert got["start"][11:] == hour


# ---- a name for one date ----


@pytest.mark.parametrize("more", [{}, {"title": "#1 Own"}], ids=["as shown", "with a name of its own"])
@pytest.mark.parametrize("between", [False, True], ids=["at once", "at rest between"])
@pytest.mark.parametrize("who", SERVICES)
def test_what_is_named_for_one_date_is_its_own(tmp_path: Path, who: str, between: bool, more: dict[str, str]) -> None:
    """Also when it is just what the series said, and somebody gives the series another place there."""
    h = home(tmp_path, (who,), DAYS | {"location": "Home", "rrule": "FREQ=DAILY;COUNT=9"})
    day = {"start": "2027-05-07", "end": "2027-05-08", "all_day": True, "title": "#1 Lunch", "location": "Home"}
    if between:
        h.say("overrides", "wall.1@2027-05-07", set=day | more)
        h.rest()
        h.house.now += 600
    there(h, who, {"location": "Hall"})
    if not between:
        h.say("overrides", "wall.1@2027-05-07", set=day | more)
    h.house.settle()
    for e in (*h.here(), h.event(who)):
        assert (e.location, e.dates["2027-05-07"]["location"]) == ("Hall", "Home")


@pytest.mark.parametrize("read", ["", "ok", "before"], ids=["at once", "read between", "read, and not written back"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_date_with_a_name_from_before_is_cancelled_there(tmp_path: Path, who: str, read: str) -> None:
    """The name shows only since its series has got another place. That is no edit of today, for a cancel to lose to."""
    h = home(tmp_path, (who,), DAYS | {"location": "Home", "rrule": "FREQ=DAILY;COUNT=9"})
    day = {"start": "2027-05-07", "end": "2027-05-08", "all_day": True, "title": "#1 Own", "location": "Home"}
    h.say("overrides", "wall.1@2027-05-07", set=day)
    h.rest()
    h.house.now += 600
    there(h, who, {"location": "Hall"})
    if read:
        h.house.ways[who].plan = lambda r: read if r.method in ("PUT", "PATCH") and read != "ok" else ""
        h.house.step(who)
        h.house.ways[who].plan = None
        h.house.now += 600
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.cancel(e, "2027-05-07"))
    h.house.settle()
    for e in (*h.here(), h.event(who)):
        assert e.location == "Hall" and e.dates["2027-05-07"] is None


# ---- refused, and put back ----


@pytest.mark.parametrize("free", ["before the delete", "after the delete", "after it is back"])
@pytest.mark.parametrize("who", SERVICES)
def test_an_event_that_was_refused_is_deleted_and_put_back(tmp_path: Path, who: str, free: str) -> None:
    """The calendar could only be read for a while. What it refused then does not make the event wait now."""
    h = Some(tmp_path, (who,))
    h.house.may_write(who, False)
    h.say("events", "wall.1", set=LUNCH)
    for _ in range(4):
        h.house.step(who)
        h.house.now += 60
    if free == "before the delete":
        h.house.may_write(who, True)
    h.say("events", "wall.1", delete=True)
    h.house.step(who)
    if free == "after the delete":
        h.house.may_write(who, True)
        h.house.step(who)
    h.say("events", "wall.1", set=LUNCH)
    if free != "after it is back":
        h.house.step(who)
        assert h.event(who).start == LUNCH["start"]
    else:
        h.house.step(who)
        h.house.may_write(who, True)
    h.rest()
    assert h.event(who).start == LUNCH["start"]


# ---- the home moves ----


@pytest.mark.parametrize("follows", "01")
@pytest.mark.parametrize("floats", "01")
@pytest.mark.parametrize(
    ("old", "new"),
    [("America/New_York", "Asia/Tokyo"), ("Asia/Tokyo", "America/New_York"), (OSLO, "America/New_York")],
)
def test_a_whole_day_named_in_outlook_after_the_home_moved(
    tmp_path: Path, old: str, new: str, floats: str, follows: str
) -> None:
    """Outlook keeps the zone in which the series was made; the date is on the same day all the same."""
    fs.set_home(old)
    h = Some(tmp_path, ("outlook", "google"))
    fixed = {"filters_uid": "1", "if_match": "1", "rewrites": "reported", "stamps": "later"}
    fixed |= {"all_day_floats": floats, "master_follows": follows}
    h.house = fs.House(tmp_path / "b", 1, fs.Options(fixed, services=("outlook", "google")))
    h.house.trouble, h.house.quiet = 0.0, True
    moved_home(h, old)
    h.say("events", "wall.1", set=DAYS | {"rrule": "FREQ=MONTHLY;INTERVAL=2;BYDAY=1TU"})
    h.rest()
    moved_home(h, new)
    h.house.settle()
    p, e = h.house.people["outlook"], h.event("outlook")
    day = {"start": "2027-07-06", "end": "2027-07-07", "title": "#1 Beach", "location": "", "notes": ""}
    p.told([e.id], lambda: p.change_date(fs.replace(e, tz=new), "2027-07-06", day))
    h.house.now += 60
    h.house.settle()
    for x in (*h.here(), h.event("google")):
        own = x.dates["2027-07-06"]
        assert own["title"] == "#1 Beach"
        assert (own.get("start", "2027-07-06"), own.get("end", "2027-07-07")) == ("2027-07-06", "2027-07-07")


@pytest.mark.parametrize("who", SERVICES)
def test_a_time_in_an_all_day_series_when_the_home_moves(tmp_path: Path, who: str) -> None:
    """It is at the same moment, by the clock of the new home, and stays there however often it is read."""
    h = home(tmp_path, (who,), DAYS | {"rrule": "FREQ=DAILY;COUNT=9"})
    at = {"start": "2027-05-07T20:00", "end": "2027-05-07T21:00", "all_day": False}
    h.say("overrides", "wall.1@2027-05-07", set=at)
    h.rest()
    moved_home(h, "America/New_York")
    for again in (False, False, True, True):
        if again:
            h.house.expire_lists(who)
        h.house.now += 600
        h.house.step(who)
        assert h.house.store.get("overrides", "wall.1@2027-05-07")["start"] == "2027-05-07T14:00"
    before = h.house.writes()
    h.house.step(who)
    assert h.house.writes() == before


@pytest.mark.parametrize("deleted", [False, True])
@pytest.mark.parametrize("rule", ["", "FREQ=WEEKLY;COUNT=9"], ids=["single", "series"])
def test_a_zone_without_our_note_when_the_home_moves(tmp_path: Path, rule: str, deleted: bool) -> None:
    """Outlook has a name for more zones than one. That it is read as another now is nobody's change."""
    h = home(tmp_path, ("outlook", "google"), LUNCH | {"rrule": rule})
    for e in h.house.outlook.events.values():
        for k in [k for k in e.props if k.endswith("ChairFrameState")]:
            del e.props[k]
    moved_home(h, "Asia/Tokyo")
    h.house.expire_lists("outlook")
    h.house.step("outlook")
    p = h.house.people["google"]
    if deleted:
        e = h.event("google")
        p.told([e.id], lambda: p.remove(e))
    h.house.settle()
    assert [e.tz for e in h.here()] == ([] if deleted else [OSLO])


def test_an_event_without_a_zone_in_google_when_the_home_moves(tmp_path: Path) -> None:
    h = home(tmp_path, ("google", "apple"), LUNCH)
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.again(e, None, "", "no name"))
    h.rest()
    before = h.house.writes()
    moved_home(h, "America/New_York")
    h.house.expire_lists("google")
    h.house.step("google")
    h.house.step("apple")
    (e,) = h.here()
    assert (e.tz, e.start, h.house.writes()) == (OSLO, LUNCH["start"], before)


# ---- a series in the hour that comes twice ----


@pytest.mark.parametrize("how", ["here", "there"])
@pytest.mark.parametrize(
    ("start", "end", "zone", "want"),
    [
        ("20:00", "21:00", OSLO, ("02:00", "03:00")),
        ("20:30", "21:00", OSLO, ("02:30", "03:00")),
        ("21:00", "21:30", OSLO, ("02:00", "02:30")),
        ("21:30", "23:00", "Europe/Berlin", ("02:30", "04:00")),
        ("15:00", "21:30", OSLO, ("21:00", "03:30")),
    ],
)
@pytest.mark.parametrize("who", SERVICES)
def test_a_series_in_the_hour_that_comes_twice(
    tmp_path: Path, who: str, start: str, end: str, zone: str, want: tuple[str, str], how: str
) -> None:
    """A series has no `second`: its times are for every date, and by the clock it is as long as was said. They are the
    same everywhere, and written once."""
    first, last = ("2027-10-30" if x > "12" else "2027-10-31" for x in want)
    h = home(tmp_path, ("google", "outlook", "apple"), LUNCH | {"tz": zone, "rrule": "FREQ=YEARLY"})
    if how == "here":  # said by a screen in New York, in the night the clocks go back in Europe
        moved_home(h, "America/New_York")
        h.rest()
        put = {"start": f"2027-10-30T{start}", "end": f"2027-10-30T{end}", "rrule": "FREQ=YEARLY"}
        op = {"coll": "events", "key": "wall.1", "set": put}
        (said,) = h.house.store.apply("phone", [op], tz="America/New_York")
        assert "error" not in said
    else:
        there(h, who, {"start": f"{first}T{want[0]}", "end": f"{last}T{want[1]}", "tz": zone, "rule": "new"})
    h.house.settle()
    for e in (*h.here(), *(h.event(x) for x in SERVICES)):
        assert (e.start, e.end) == (f"{first}T{want[0]}", f"{last}T{want[1]}")
    before = h.house.writes()
    for x in SERVICES:
        h.house.expire_lists(x)
        h.house.now += 4000
        h.house.step(x)
    assert h.house.writes() == before


@pytest.mark.parametrize("cut", ["before", "after", "crash", "crash after"])
@pytest.mark.parametrize("nth", [1, 2, 3])
@pytest.mark.parametrize("to", ["an hour", "another rule", "hours"])
@pytest.mark.parametrize("who", SERVICES)
def test_hours_named_for_one_date_stay_when_the_series_moves_and_we_are_cut_off(
    tmp_path: Path, who: str, to: str, nth: int, cut: str
) -> None:
    """They were those of the series, so that calendar does not know that they are the date's own."""
    days = to == "hours"
    was = DAYS | {"end": "2027-05-07"} if days else LUNCH
    own = {"location": "", "start": "2027-05-18T12:00", "end": "2027-05-18T13:00", "all_day": False}
    own |= {"start": "2027-05-18", "end": "2027-05-21", "all_day": True} if days else {}
    h = home(tmp_path, (who,), was | {"location": "Home", "rrule": "FREQ=WEEKLY;COUNT=30"})
    h.say("overrides", "wall.1@2027-05-18", set=own)
    h.rest()
    h.house.now += 600
    put = {"start": "2027-05-04T07:30", "end": "2027-05-04T08:30", "tz": "Europe/London", "all_day": False}
    h.say("events", "wall.1", set=put | ({"rrule": "FREQ=WEEKLY;BYDAY=TU,FR"} if to == "another rule" else {}))
    n, way = 0, h.house.ways[who]

    def plan(request: Any) -> str:
        nonlocal n
        n += request.method in ("PUT", "PATCH", "POST", "DELETE")
        return cut if n == nth and request.method in ("PUT", "PATCH", "POST", "DELETE") else ""

    way.plan = plan
    try:
        h.house.step(who)
    except fs.Crash:
        h.house.reopen()
    way.plan = None
    h.house.settle()
    for e in (*h.here(), h.event(who)):
        day = e.dates["2027-05-18"]
        if days:
            assert (day["start"], day["end"]) == ("2027-05-18", "2027-05-21"), (e, n)
        else:
            assert fs.convert(day["start"], e.tz, OSLO) == "2027-05-18T12:00", (e, n)
        assert day["location"] == ""


@pytest.mark.parametrize("rewrites", ["reported", "moved", "kept", "local"])
@pytest.mark.parametrize("cut", ["before", "after", "crash", "crash after"])
@pytest.mark.parametrize("nth", [0, 1, 2, 3])
@pytest.mark.parametrize("more", [{}, {"location": "Hall"}], ids=["as shown", "with a place of its own"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_name_for_one_date_stays_when_the_series_is_renamed_here_and_we_are_cut_off(
    tmp_path: Path, who: str, more: dict[str, str], nth: int, cut: str, rewrites: str
) -> None:
    h = home(tmp_path, (who,), LUNCH | {"location": "Home", "rrule": "FREQ=WEEKLY;COUNT=30"})
    h.house.google.rewrites = rewrites
    h.say("overrides", "wall.1@2027-05-18", set={"title": "#1 Lunch"} | more)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Dinner"})
    n, way = 0, h.house.ways[who]

    def plan(request: Any) -> str:
        nonlocal n
        writes = request.method in ("PUT", "PATCH", "POST", "DELETE")
        n += writes
        return cut if n == nth and writes else ""

    way.plan = plan
    try:
        h.house.step(who)
    except fs.Crash:
        h.house.reopen()
    way.plan = None
    h.house.settle()
    for e in (*h.here(), h.event(who)):
        assert (e.title, e.dates["2027-05-18"]["title"]) == ("#1 Dinner", "#1 Lunch"), n


@pytest.mark.parametrize("rewrites", ["reported", "moved", "kept", "local"])
@pytest.mark.parametrize("later", [True, False], ids=["allowed later", "allowed all the time"])
def test_what_a_move_left_behind_in_a_calendar_that_could_only_be_read(
    tmp_path: Path, later: bool, rewrites: str
) -> None:
    """Google leaves the dates of the old rule behind. We may take them away only when we may write there again, and
    nothing tells of that."""
    h = home(tmp_path, ("google", "apple"), LUNCH | {"rrule": "FREQ=YEARLY;COUNT=2"})
    h.house.google.rewrites = rewrites
    own = {"start": "2028-05-04T04:30", "end": "2028-05-04T06:30", "all_day": False}
    h.say("overrides", "wall.1@2028-05-04", set=own)
    h.rest()
    h.house.now += 600
    h.house.may_write("google", not later)
    there(h, "google", {"start": "2027-03-28T05:30", "end": "2027-03-28T06:30", "tz": OSLO, "rule": "FREQ=MONTHLY"})
    for _ in range(4):
        h.house.step("google")
        h.house.now += 60
    h.house.may_write("google", True)
    h.rest()
    assert h.event("google").rule == "FREQ=MONTHLY" and not h.event("google").strays


@pytest.mark.parametrize(
    ("who", "taken"), [("outlook", "a move there"), *((who, "by that person") for who in SERVICES)]
)
def test_a_date_loses_its_hours_there_and_keeps_its_name(tmp_path: Path, who: str, taken: str) -> None:
    """Its name was said here, and is just that of its series, so they see nothing of it there."""
    h = home(tmp_path, (who,), LUNCH | {"rrule": "FREQ=WEEKLY;COUNT=30"})
    hours = {"start": "2027-05-18T09:00", "end": "2027-05-18T10:00", "all_day": False}
    h.say("overrides", "wall.1@2027-05-18", set=hours | {"title": "#1 Lunch", "location": ""})
    h.rest()
    h.house.now += 600
    if taken == "a move there":
        e = h.event(who)
        there(h, who, {"start": "2027-05-04T07:30", "end": "2027-05-04T08:30", "tz": e.tz, "rule": e.rule})
        h.rest()
    else:
        p, e = h.house.people[who], h.event(who)
        same = fs.on_that(e, "2027-05-18")
        p.told([e.id], lambda: p.change_date(e, "2027-05-18", same))
        h.house.now += 60
        h.rest()
    h.say("events", "wall.1", set={"title": "#1 Dinner"})
    h.house.settle()
    for e in (*h.here(), h.event(who)):
        assert (e.title, e.dates["2027-05-18"]["title"]) == ("#1 Dinner", "#1 Lunch")


@pytest.mark.parametrize("put", [{"notes": "Other"}, {"notes": "Other", "end": "2027-05-18T13:00"}])
def test_a_date_keeps_its_place_when_somebody_saves_it_before_we_have_put_that_back(
    tmp_path: Path, put: dict[str, str]
) -> None:
    """Outlook drops what a date has of its own when its series gets another length. That it ends when its series did
    until then does not show that its place was there, and was taken away."""
    h = home(tmp_path, ("outlook", "google"), LUNCH | {"rrule": "FREQ=WEEKLY;COUNT=30"})
    h.say("overrides", "wall.1@2027-05-18", set={"location": "Town"})
    h.rest()
    h.say("events", "wall.1", set={"start": LUNCH["start"], "end": "2027-05-04T15:00"})
    way, n = h.house.ways["outlook"], []

    def plan(request: Any) -> str:
        if request.method == "PATCH" and len(n) < 2:
            n.append(1)
            if len(n) == 2:
                h.change_date("outlook", put, "2027-05-18")
        return ""

    way.plan = plan
    h.house.step("outlook")
    way.plan = None
    h.house.settle()
    for e in (*h.here(), h.event("outlook"), h.event("google")):
        own = e.dates["2027-05-18"]
        assert own and (own["location"], own["notes"].strip()) == ("Town", "Other")
