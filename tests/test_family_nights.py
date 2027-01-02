"""The two nights the clocks change (docs/family.md): when an event really is, and what is said of it."""

import random
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from test_family_api import NOW, WEEK, house, make, wall  # noqa: F401

from chairframe.family import fields, recur
from chairframe.family.store import Store
from chairframe.family.view import View

OSLO, DOCS = "Europe/Oslo", Path(__file__).parents[1] / "docs/family.md"


@pytest.fixture
def home(tmp_path):
    store = Store(tmp_path / "f.sqlite3", clock=lambda: NOW, durable=False)
    store.apply("w", [{"coll": "settings", "key": "family", "set": {"tz": OSLO}}])
    yield store
    store.close()


def put(store, by=None, key="e", coll="events", client="sync:a", **new):
    (answer,) = store.apply(client, [{"coll": coll, "key": key, "set": new}], tz=by)
    assert "error" not in answer, answer
    return store.get(coll, key)


def seen(store, day):
    first = date.fromisoformat(day)
    found = View(store, lambda: NOW).read(first, first + timedelta(days=2))["events"]
    return [(e["start"][11:], e["end"][11:], e.get("minutes")) for e in found]


BACK, ON = "2027-10-31T", "2027-03-28T"


@pytest.mark.parametrize(
    ("tz", "start", "end", "second", "shown"),
    [
        (OSLO, BACK + "02:30", BACK + "02:00", [], ("02:30", "03:00", None)),  # the second 02:00
        ("UTC", BACK + "00:30", BACK + "01:00", [], ("02:30", "03:00", None)),
        (OSLO, BACK + "02:15", BACK + "02:45", ["end"], ("02:15", "02:45", 90)),
        (OSLO, BACK + "02:15", BACK + "02:45", ["start", "end"], ("02:15", "02:45", None)),
        (OSLO, BACK + "02:15", BACK + "02:15", ["end"], ("02:15", "02:15", 60)),
        (OSLO, BACK + "01:00", BACK + "06:00", [], ("01:00", "06:00", 360)),
        ("UTC", "2027-10-30T23:00", BACK + "05:00", [], ("01:00", "06:00", 360)),
        (OSLO, ON + "02:30", ON + "03:00", [], ("03:30", "04:00", None)),
        (OSLO, ON + "02:30", ON + "03:30", [], ("03:30", "04:30", None)),
        (OSLO, ON + "01:30", ON + "02:30", [], ("01:30", "03:30", 60)),
    ],
)
def test_what_is_shown(home, tz, start, end, second, shown):
    put(home, start=start, end=end, tz=tz, second=second)
    assert seen(home, start[:10]) == [shown]


def test_what_a_calendar_says_stays(home):
    """The store keeps it, whatever else is changed, and also when a page names the times as it was shown them."""
    was = put(home, start=BACK + "02:30", end=BACK + "02:00", tz=OSLO)
    assert was["end"] == BACK + "02:00" and was["second"] == ["end"]
    for new in ({"title": "A"}, {"end": BACK + "03:00"}, {"start": BACK + "02:30", "end": BACK + "03:00"}):
        now = put(home, by=OSLO, client="wall", **new)
        assert {k: now[k] for k in ("start", "end", "second")} == {k: was[k] for k in ("start", "end", "second")}
    moved = put(home, by=OSLO, client="wall", start="2027-11-02T10:00")
    assert (moved["end"], moved.get("second")) == ("2027-11-02T10:30", None)


def test_one_date_of_a_series(home):
    put(home, start="2027-10-30T02:30", end="2027-10-30T03:00", tz=OSLO, rrule="FREQ=DAILY;COUNT=3")
    assert seen(home, "2027-10-31")[0] == ("02:30", "03:00", 90)
    one = put(home, coll="overrides", key="e@2027-10-31", start=BACK + "02:30", end=BACK + "02:00")
    assert one["second"] == ["end"] and seen(home, "2027-10-31")[0] == ("02:30", "03:00", None)
    home.apply(
        "wall", [{"coll": "events", "key": "e", "occurrence": "2027-11-01", "set": {"start": "2027-11-02T02:30"}}]
    )
    assert home.get("overrides", "e@2027-11-01") == {"start": "2027-11-01T02:30", "end": "2027-11-01T03:00"}


def test_all_dates_moved_from_the_one_that_is_the_second(home):
    """The times are named for all dates, and this one has none of its own any more: it is the first 02:30, like any."""
    put(home, start="2027-10-30T02:30", end="2027-10-30T02:30", tz=OSLO, rrule="FREQ=DAILY;COUNT=3")
    put(home, coll="overrides", key="e@2027-10-31", start=BACK + "02:30", end=BACK + "02:30", second=["start", "end"])
    put(home, coll="overrides", key="e@2027-10-31", title="Night")
    new = {"start": BACK + "02:30", "end": BACK + "02:30"}
    home.apply("wall", [{"coll": "events", "key": "e", "occurrence": "2027-10-31", "set": new}])
    assert home.get("overrides", "e@2027-10-31") == {"title": "Night"}


@pytest.mark.parametrize(
    ("start", "end", "shown"),
    [("02:00", "03:30", ("03:00", "04:30", None)), ("02:30", "03:00", ("03:30", "04:00", None)),
     ("01:30", "02:30", ("01:30", "03:30", 60))],
)  # fmt: skip
def test_a_series_on_the_night_that_skips_its_start(home, start, end, shown):
    """As long as on any date (RFC 5545, 3.8.5.3)."""
    put(home, start=f"2027-03-21T{start}", end=f"2027-03-21T{end}", tz=OSLO, rrule="FREQ=WEEKLY;COUNT=3")
    assert seen(home, "2027-03-28")[0] == shown


def test_any_moment_in_any_zone_is_kept():
    rng = random.Random(3)
    zones = [OSLO, "UTC", "America/New_York", "Australia/Lord_Howe", "Asia/Kolkata"]
    nights = [datetime(2027, 10, 31, 1), datetime(2027, 3, 28, 1), datetime(2027, 11, 7, 6), datetime(2027, 4, 3, 15)]
    for _ in range(4000):
        a = (rng.choice(nights) + timedelta(minutes=rng.randint(-240, 240))).replace(tzinfo=UTC)
        b = a + timedelta(minutes=rng.randint(0, 300))
        tz, shown_in = rng.choice(zones), rng.choice(zones)
        said = {"tz": tz, "second": []}
        for name, at in (("start", a), ("end", b)):
            there = at.astimezone(recur.zone(tz))
            said[name] = recur.show(there.replace(tzinfo=None, fold=0), False)
            said["second"] += [name] if there.fold else []
        kept = fields.whole("events", {}, fields.clean("events", said), tz)
        assert (kept["start"], kept["end"], kept.get("second", [])) == (said["start"], said["end"], said["second"])
        occ = recur.Expanded(kept, {}, shown_in).once
        assert occ.begins == a and occ.end >= occ.start and (occ.end > occ.start or a == b or occ.minutes)
        long = timedelta(minutes=occ.minutes) if occ.minutes is not None else occ.end - occ.start
        assert long == b - a
        ordinary = kept | {"second": []}  # nobody said which: still never backwards
        occ = recur.Expanded(ordinary, {}, shown_in).once
        assert occ.end >= occ.start


def test_a_reminder_of_the_second_one(home):
    from chairframe.family.reminders import Reminders

    put(home, start=BACK + "02:30", end=BACK + "02:50", tz=OSLO, second=["start", "end"], remind=[10])
    at = datetime(2027, 10, 31, 1, 20, tzinfo=UTC).timestamp()
    [r] = Reminders(home, lambda: at).between(at - 60, at)
    assert r.at == at and r.until == at + 600


# ---- the time, and refusals ----


def test_the_servers_time(wall):  # noqa: F811
    for address in (WEEK, "/api/family/rev", "/api/family/hello"):
        assert wall.get(address).json()["time"] == NOW


def test_every_refusal_has_a_code_and_the_docs_have_it(home):
    folder = Path(fields.__file__).parent
    codes = set()
    for name in ("fields.py", "store.py"):
        text = (folder / name).read_text().replace('Bad(f"{name}: {e}", e.code', "")  # passes one on
        found = re.findall(r'\bBad\((?:.|\n)*?, "([a-z_]+)"[,)]', text)
        assert len(found) == len(re.findall(r"raise Bad\(\S", text)), name
        codes |= set(found)
    listed = DOCS.read_text().split("### What an op can be refused for", 1)[1].split("\n#", 1)[0]
    assert codes == {
        c for row in re.findall(r"^\| (`[^|]*)\|", listed, re.M) for c in re.findall("`([a-z_]+)`", row)
    } - {"code"}
    bad = [
        ({"coll": "x", "key": "k", "set": {}}, "kind", {"field": "coll"}),
        ({"coll": "events", "key": "k", "set": {}}, "missing", {"field": "start"}),
        ({"coll": "chores", "key": "k", "set": {"title": "x" * 301}}, "too_long", {"field": "title", "max": 300}),
        (
            {"coll": "chores", "key": "k", "set": {"stars": -1}},
            "whole_number",
            {"field": "stars", "min": 0, "max": 1000},
        ),
        (
            {"coll": "settings", "key": "family", "set": {"place": {"lat": 91, "lon": 0}}},
            "range",
            {"field": "place.lat", "min": -90, "max": 90},
        ),
        ({"coll": "events", "key": "k", "delete": True, "set": {"title": ""}}, "both", {}),
    ]
    for (_op, code, args), a in zip(bad, home.apply("w", [op for op, *_ in bad]), strict=True):
        assert (a["code"], a["code_args"]) == (code, args) and a["error"], a
