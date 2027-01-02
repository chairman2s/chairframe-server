"""The hours of a single date, when its series gets another zone or becomes one of whole days, or of hours: the date
stays at its moment, whoever changes the series, in whatever order, and also while it is asleep (docs/family.md)."""

from __future__ import annotations

import itertools
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from chairframe.family import recur
from chairframe.family.model import Series
from chairframe.family.store import Store
from chairframe.family.sync import merge, units, zone_of

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "tools")]
import family_stress as fs  # noqa: E402
from test_family_amid import SERVICES, Home  # noqa: E402

HOME = "Europe/Oslo"
FORMS = (HOME, "Europe/London", "Asia/Tokyo", "America/New_York", "")  # "": of whole days
DAYS = ("2027-02-08", "2027-07-12")  # a winter and a summer date
LAST = "20271201"
FIRST = "2027-01-04"
PAIRS = [(a, b) for a, b in itertools.product(FORMS, FORMS) if a != b]


def at(form: str, hour: int = 10) -> dict[str, Any]:
    if form:
        start, end = f"{FIRST}T{hour}:00", f"{FIRST}T{hour + 1}:00"
    else:
        start, end = FIRST, (date.fromisoformat(FIRST) + timedelta(days=1)).isoformat()
    return {"start": start, "end": end, "tz": form, "all_day": not form}


def rule(form: str, last: str = LAST) -> str:
    return f"FREQ=WEEKLY;UNTIL={last}" + ("T235900Z" if form else "")


def own(form: str, day: str, hour: int = 20) -> dict[str, str]:
    """Hours of its own, said as the clocks of this series show them: 20:00 to 21:30 at home."""
    begin = datetime.fromisoformat(f"{day}T{hour}:00").replace(tzinfo=ZoneInfo(HOME)).astimezone(UTC)
    there = [t.astimezone(ZoneInfo(form or HOME)) for t in (begin, begin + timedelta(minutes=90))]
    return {k: f"{t:%Y-%m-%dT%H:%M}" for k, t in zip(("start", "end"), there, strict=True)}


@pytest.mark.parametrize("asleep", [False, True])
@pytest.mark.parametrize("how", ["set", "one of them", "split", "from the first"])
@pytest.mark.parametrize(("a", "b"), PAIRS)
def test_the_store(tmp_path: Path, a: str, b: str, how: str, asleep: bool) -> None:
    store = Store(tmp_path / "family.sqlite3", durable=False)

    def do(coll: str, key: str, **op: Any) -> None:
        (got,) = store.apply("wall", [{"coll": coll, "key": key, **op}])
        assert "error" not in got, got

    do("settings", "family", set={"tz": HOME})
    do("events", "e", set={"title": "A", "rrule": rule(a), **at(a)})
    for d in DAYS:
        do("overrides", f"e@{d}", set=own(a, d))
    if asleep:
        do("events", "e", set={"rrule": rule(a, "20270120")})
    said = store.field_times("overrides", f"e@{DAYS[1]}")
    key = "e"
    if how == "set":
        do("events", key, set=at(b) | {"rrule": rule(b, "20270120" if asleep else LAST)})
    else:
        on = FIRST if how == "from the first" else "2027-01-11"
        move, new = date.fromisoformat(on) - date.fromisoformat(FIRST), at(b)
        for k in ("start", "end"):
            new[k] = (date.fromisoformat(new[k][:10]) + move).isoformat() + new[k][10:]
        if how == "one of them":
            do("events", key, occurrence=on, set=new)
        else:
            do("events", key, split=on, to="late", set=new)
            key = "late"
    if asleep:
        do("events", key, set={"rrule": rule(b)})
    got = store.overrides(key)
    assert {d: got[d] for d in DAYS} == {d: own(b, d) for d in DAYS}
    if how == "set":
        assert store.field_times("overrides", f"e@{DAYS[1]}") == said, "nobody has said anything of the date"
    store.close()


def series(form: str, dates: str | None, title: str = "A", hour: int = 10, **more: Any) -> Series:
    """`dates`: the zone that their hours are written for."""
    given = {} if dates is None else {d: own(form, d) for d in DAYS}
    return Series(title, **at(form, hour), rrule=rule(form).replace("T235900Z", ""), overrides=given, **more)


@pytest.mark.parametrize("newer", [0.0, 2.0], ids=["there last", "here last"])
@pytest.mark.parametrize("here", FORMS)
@pytest.mark.parametrize("there", FORMS)
@pytest.mark.parametrize("was", FORMS)
def test_the_merge(was: str, here: str, there: str, newer: float) -> None:
    """Each side with a form of its own, from one they had in common; one that did not change it is among them."""
    before, hub, remote = (units(series(x, x)) for x in (was, here, there))
    a, b = series(here, here), series(there, there)
    got = merge(a, b, before, before, lambda *_: newer, lambda _: 1.0, home=HOME)
    form = there if here == was or (there != was and not newer) else here
    assert got["when"] == units(series(form, None))["when"] and zone_of(got, HOME) == (form or HOME)
    assert {d: got[f"o:{d}"] for d in DAYS} == {d: own(form, d) for d in DAYS}
    assert hub["when"] == units(a)["when"] and remote["when"] == units(b)["when"]


@pytest.mark.parametrize("side", ["here", "there"])
@pytest.mark.parametrize("here", FORMS)
@pytest.mark.parametrize("there", FORMS)
@pytest.mark.parametrize("was", [HOME, "Asia/Tokyo", ""])
def test_the_merge_when_the_date_gets_other_hours_too(was: str, here: str, there: str, side: str) -> None:
    before = units(series(was, was))
    a, b = series(here, here), series(there, there)
    one, form = (a, here) if side == "here" else (b, there)
    one.overrides[DAYS[0]] = own(form, DAYS[0], 13)
    got = merge(a, b, before, before, lambda *_: 0.0, lambda _: 1.0, home=HOME)
    to = there if there != was else here
    assert {d: got[f"o:{d}"] for d in DAYS} == {DAYS[0]: own(to, DAYS[0], 13), DAYS[1]: own(to, DAYS[1])}


@pytest.mark.parametrize("form", FORMS)
def test_hours_named_again_as_they_were_shown(tmp_path: Path, form: str) -> None:
    """They were put into the zone of the series twice."""
    store = Store(tmp_path / "family.sqlite3", durable=False)
    day = DAYS[0]
    ops = [
        {"coll": "settings", "key": "family", "set": {"tz": HOME}},
        {"coll": "events", "key": "e", "set": {"title": "A", "rrule": rule(form), **at(form)}},
        {"coll": "overrides", "key": f"e@{day}", "set": own(form, day)},
    ]
    assert not [x for x in store.apply("wall", ops) if "error" in x]
    for zone in (HOME, "Asia/Tokyo"):
        store.apply("wall", [{"coll": "overrides", "key": f"e@{day}", "set": own(zone, day)}], tz=zone)
        assert store.overrides("e") == {day: own(form, day)}
    store.close()


def test_a_whole_day_stays_a_day_and_the_second_hour_stays_the_second() -> None:
    day = {"title": "B", "start": "2027-02-08", "end": "2027-02-09"}
    assert recur.rezoned(day, HOME, "Asia/Tokyo") == day
    night = {"start": "2027-10-31T02:15", "end": "2027-10-31T02:45", "second": ["start", "end"]}
    there = recur.rezoned(night, HOME, "Asia/Tokyo")
    assert there == {"start": "2027-10-31T10:15", "end": "2027-10-31T10:45"}
    assert recur.rezoned(there, "Asia/Tokyo", HOME) == night


def test_the_household_moves(tmp_path: Path) -> None:
    """Only a series of whole days has the hours of its dates by the clocks of the home."""
    store = Store(tmp_path / "family.sqlite3", durable=False)
    day = DAYS[0]
    ops: list[dict[str, Any]] = [{"coll": "settings", "key": "family", "set": {"tz": HOME}}]
    for key, form in (("whole", ""), ("timed", HOME)):
        ops.append({"coll": "events", "key": key, "set": {"title": "A", "rrule": rule(form), **at(form)}})
        ops.append({"coll": "overrides", "key": f"{key}@{day}", "set": own(form, day)})
    ops.append({"coll": "settings", "key": "family", "set": {"tz": "Asia/Tokyo"}})
    assert not [x for x in store.apply("wall", ops) if "error" in x]
    assert store.overrides("whole") == {day: own("Asia/Tokyo", day)}
    assert store.overrides("timed") == {day: own(HOME, day)}
    store.close()


# ---- the whole household ----


def moment(e: Any, day: str) -> tuple[int, int]:
    x = e.dates[day]
    return fs.span(x["start"], x["end"], e.tz or HOME)


@pytest.mark.parametrize(("a", "b"), [(HOME, ""), ("", "Asia/Tokyo"), ("Asia/Tokyo", ""), ("Asia/Tokyo", HOME)])
@pytest.mark.parametrize("asleep", [False, True])
@pytest.mark.parametrize("both", [False, True], ids=["here", "here and there"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_the_household(tmp_path: Path, who: str, rewrites: str, a: str, b: str, asleep: bool, both: bool) -> None:
    """The wall makes it a series of whole days, or of hours, or gives it another zone; a person there gives it London
    first. The date is at 20:00 before and after."""
    h = Home(tmp_path, rewrites)
    day = DAYS[0]
    h.say("events", "wall.1", set={"title": "#1 A", "rrule": rule(a, "20270301"), **at(a)})
    h.say("overrides", f"wall.1@{day}", set=own(HOME, day))  # as the wall says it
    if asleep:
        h.say("events", "wall.1", set={"rrule": rule(a, "20270120")})
    e = h.rest()
    want = fs.span(*own(HOME, day).values(), HOME)
    h.house.now += 600
    if both and who != "outlook" and rewrites != "reported":  # a series that is moved there loses its dates
        h.change(who, {"start": f"{FIRST}T10:00", "end": f"{FIRST}T11:00", "tz": "Europe/London", "rule": e.rule})
        h.house.now += 60
    h.say("events", "wall.1", set=at(b) | {"rrule": rule(b, "20270120" if asleep else "20270301")})
    h.rest()
    if asleep:
        h.say("events", "wall.1", set={"rrule": rule(b, "20270301")})
    assert moment(h.rest(), day) == want
    assert moment(h.event(who), day) == want
