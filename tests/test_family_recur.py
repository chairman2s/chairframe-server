import random
import re
import time
from datetime import date, datetime, timedelta

import pytest
from dateutil.rrule import rrulestr

from chairframe.family import recur
from chairframe.family.recur import Expanded, moved, occurs_on, parse, rule

D = date.fromisoformat


def series(start, end, rrule="", tz="Europe/Oslo", **more):
    return {"start": start, "end": end, "rrule": rrule, "tz": tz, "all_day": len(start) == 10} | more


def shown(fields, a, b, overrides=None, zone="Europe/Oslo"):
    found = Expanded(fields, overrides or {}, zone).window(datetime.fromisoformat(a), datetime.fromisoformat(b))
    return sorted(recur.show(o.start, o.all_day) for o in found)


def random_rule(rng):
    freq = rng.choice(["DAILY", "WEEKLY", "MONTHLY", "YEARLY"])
    parts = [f"FREQ={freq}"]
    days = rng.sample(recur.WEEKDAYS, rng.randint(1, 3))
    if rng.random() < 0.4:
        parts.append(f"INTERVAL={rng.randint(1, 5)}")
    if rng.random() < 0.5:
        if freq in ("MONTHLY", "YEARLY") and rng.random() < 0.6:
            days = [f"{rng.choice([1, 2, 3, 4, 5, -1, -2])}{d}" for d in days]
        parts.append("BYDAY=" + ",".join(days))
    if freq != "WEEKLY" and rng.random() < 0.3:
        parts.append("BYMONTHDAY=" + ",".join(str(rng.choice([1, 13, 15, 29, 30, 31, -1, -3])) for _ in range(2)))
    if rng.random() < 0.3:
        parts.append("BYMONTH=" + ",".join(str(m) for m in rng.sample(range(1, 13), 3)))
    if freq in ("MONTHLY", "YEARLY") and len(parts) > 2 and rng.random() < 0.3:
        parts.append(f"BYSETPOS={rng.choice([1, 2, -1])}")
    if rng.random() < 0.3:
        parts.append(f"WKST={rng.choice(['SU', 'MO', 'WE'])}")
    if rng.random() < 0.3:
        parts.append(f"COUNT={rng.randint(1, 40)}")
    elif rng.random() < 0.3:
        parts.append(f"UNTIL=20{rng.randint(20, 28)}0615")
    return ";".join(parts)


def test_the_same_dates_as_dateutil():
    rng, compared = random.Random(6), 0
    for _ in range(1500):
        text, start = random_rule(rng), D("2019-01-01") + timedelta(days=rng.randint(0, 900))
        r = rrulestr(text, dtstart=datetime.combine(start, datetime.min.time()))
        # dateutil leaves out a first date the rule does not have; we count it.
        if not recur.fits(text, start) or r.before(datetime(2019, 1, 1) + timedelta(days=901), inc=True) is None:
            continue
        if "BYSETPOS" in text and next(iter(r)).date() != start:
            continue
        compared += 1
        a = start + timedelta(days=rng.randint(-50, 2500))
        b = a + timedelta(days=rng.randint(1, 400))
        mid = datetime.min.time()
        want = [x.date() for x in r.between(datetime.combine(a, mid), datetime.combine(b, mid), inc=True)]
        got = rule(text, start.isoformat(), "").between(a, b)
        assert got == [x for x in want if x < b], (text, start, a, b)
    assert compared > 200


def test_the_first_date_always_counts():
    r = rule("FREQ=WEEKLY;BYDAY=TU;COUNT=3", "2026-12-28", "")  # a Monday
    assert r.between(D("2026-01-01"), D("2028-01-01")) == [D("2026-12-28"), D("2026-12-29"), D("2027-01-05")]


@pytest.mark.parametrize(
    "bad",
    [
        *("", "WEEKLY", "FREQ=HOURLY", "FREQ=DAILY;BYHOUR=8,20", "FREQ=WEEKLY;BYDAY=XX", "FREQ=WEEKLY;BYDAY=2TU"),
        *("FREQ=DAILY;INTERVAL=0", "FREQ=DAILY;COUNT=-1", "FREQ=DAILY;UNTIL=20271340", "FREQ=YEARLY;BYWEEKNO=3"),
        *("FREQ=DAILY;FREQ=DAILY", "FREQ=MONTHLY;BYMONTHDAY=32", "FREQ=DAILY;COUNT=99999999"),
        "FREQ=DAILY;X=" + "1" * 600,
    ],
)
def test_bad_rules(bad):
    with pytest.raises(recur.BadRule):
        parse(bad)


def test_until_is_utc_a_date_or_the_wall_clock():
    for until, last in [
        ("20270105T160000Z", "2027-01-05"),  # 17:00 in Oslo: exactly the last one
        ("20270105T155959Z", "2027-01-04"),
        ("20270105", "2027-01-05"),
        ("20270105T235959", "2027-01-05"),
        ("20270104T233000Z", "2027-01-04"),  # 00:30 on the 5th in Oslo
    ]:
        r = rule(f"FREQ=DAILY;UNTIL={until}", "2027-01-01T17:00", "Europe/Oslo")
        assert r.between(D("2027-01-01"), D("2027-02-01"))[-1] == D(last), until


def test_summer_time():
    weekly = series("2027-03-21T17:00", "2027-03-21T18:00", "FREQ=WEEKLY")
    assert shown(weekly, "2027-03-20", "2027-04-01") == ["2027-03-21T17:00", "2027-03-28T17:00"]
    # Seen from New York, whose clocks changed a week earlier, it moves.
    assert shown(weekly, "2027-03-20", "2027-04-01", zone="America/New_York") == [
        "2027-03-21T12:00",
        "2027-03-28T11:00",
    ]
    skipped = series("2027-03-27T02:30", "2027-03-27T02:45", "FREQ=DAILY;COUNT=3")
    found = Expanded(skipped, {}, "Europe/Oslo").window(datetime(2027, 3, 28), datetime(2027, 3, 29))
    assert [(o.start.hour, o.start.minute, o.end.hour, o.end.minute) for o in found] == [(3, 30, 3, 45)]
    night = series("2027-03-27T22:00", "2027-03-28T06:00")
    found = Expanded(night, {}, "Europe/Oslo").window(datetime(2027, 3, 28), datetime(2027, 3, 29))
    assert found[0].end == datetime(2027, 3, 28, 6)


def test_the_window():
    trip = series("2026-12-20", "2027-01-03", tz="")
    assert shown(trip, "2026-12-28", "2027-01-04") == ["2026-12-20"]
    assert shown(trip, "2027-01-03", "2027-01-04") == []
    late = series("2026-12-27T22:00", "2026-12-28T00:00")
    assert shown(late, "2026-12-28", "2026-12-29") == []
    moment = series("2026-12-28T00:00", "2026-12-28T00:00")
    assert shown(moment, "2026-12-28", "2026-12-29") == ["2026-12-28T00:00"]
    long = series("2026-12-01T08:00", "2026-12-04T08:00", "FREQ=WEEKLY")
    assert shown(long, "2026-12-11", "2026-12-12") == ["2026-12-08T08:00"]
    tokyo = series("2026-12-28T07:00", "2026-12-28T08:00", "FREQ=DAILY", tz="Asia/Tokyo")
    assert shown(tokyo, "2026-12-28", "2026-12-29") == ["2026-12-28T23:00"]


def test_single_date_changes():
    weekly = series("2026-12-01T17:00", "2026-12-01T18:00", "FREQ=WEEKLY")
    changes = {
        "2026-12-08": {"cancelled": True},
        "2026-12-15": {"start": "2027-02-01T10:00"},  # far into another window
        "2026-12-22": {"title": "Cup"},
        "2026-12-23": {"start": "2026-12-24T10:00"},  # not in the pattern: dormant
        "2027-03-02": {"start": "2026-12-28T09:00", "end": "2026-12-28T09:30"},  # and out of one
    }
    assert shown(weekly, "2026-12-01", "2027-01-01", changes) == [
        "2026-12-01T17:00",
        "2026-12-22T17:00",
        "2026-12-28T09:00",
        "2026-12-29T17:00",
    ]
    assert shown(weekly, "2027-02-01", "2027-02-02", changes) == ["2027-02-01T10:00"]
    assert shown(weekly, "2027-03-02", "2027-03-03", changes) == []


def test_the_two_halves():
    start, tz = "2026-12-01T17:00", "Europe/Oslo"
    for text in ("FREQ=WEEKLY", "FREQ=WEEKLY;COUNT=10", "FREQ=WEEKLY;UNTIL=20270302T160000Z"):
        whole = rule(text, start, tz).between(D("2026-01-01"), D("2028-01-01"))
        a = recur.end_before(text, start, "2026-12-22", tz)
        b = recur.rest_from(text, start, "2026-12-22", tz)
        halves = rule(a, start, tz).between(D("2026-01-01"), D("2028-01-01"))
        assert halves[-1] == D("2026-12-15")
        halves += rule(b, "2026-12-22T17:00", tz).between(D("2026-01-01"), D("2028-01-01"))
        assert halves == whole, text


@pytest.mark.parametrize(
    ("rrule", "start", "old", "new", "want", "first"),
    [
        [f"FREQ={x}" if "=" in x or "LY" in x else x for x in row.split()]
        for row in """
        WEEKLY;BYDAY=TU 2026-12-01 2026-12-15 2026-12-16 WEEKLY;BYDAY=WE 2026-12-02
        WEEKLY 2026-12-01 2026-12-15 2026-12-14 WEEKLY 2026-11-30
        WEEKLY;BYDAY=MO,WE 2026-12-02 2026-12-07 2026-12-08 WEEKLY;BYDAY=TU,TH 2026-12-03
        MONTHLY;BYMONTHDAY=15 2026-01-15 2026-02-15 2026-02-17 MONTHLY;BYMONTHDAY=17 2026-01-17
        MONTHLY;BYMONTHDAY=28 2026-01-28 2026-02-28 2026-03-02 MONTHLY;BYMONTHDAY=2 2026-02-02
        MONTHLY;BYMONTHDAY=-1 2026-01-31 2026-02-28 2026-03-31 MONTHLY;BYMONTHDAY=-1 2026-02-28
        MONTHLY;BYDAY=2TU 2026-12-08 2027-01-12 2027-01-18 MONTHLY;BYDAY=3MO 2026-12-21
        MONTHLY 2026-01-28 2026-03-28 2026-03-31 MONTHLY 2026-01-31
        MONTHLY;BYMONTHDAY=3,4 2027-11-04 2027-11-04 2027-11-03 MONTHLY;BYMONTHDAY=3 2027-11-03
        MONTHLY;BYMONTHDAY=3,10 2027-11-03 2027-11-10 2027-11-01 MONTHLY;BYMONTHDAY=1,3 2027-11-01
        MONTHLY;BYMONTHDAY=1,2 2027-07-01 2027-07-01 2027-06-27 MONTHLY;BYMONTHDAY=2,27 2027-06-27
        YEARLY;BYMONTH=5;BYMONTHDAY=17 2020-05-17 2026-05-17 2026-06-01 YEARLY;BYMONTH=6;BYMONTHDAY=1 2020-06-01
        YEARLY 2020-05-17 2026-05-17 2026-06-01 YEARLY 2020-06-01
        MONTHLY;~28,29,30 2026-10-30 2027-02-28 2027-03-01 MONTHLY;BYMONTHDAY=1 2026-11-01
        MONTHLY;~28,29,30 2026-10-30 2026-11-30 2026-11-29 MONTHLY;~28,29 2026-10-29
        YEARLY;BYMONTH=2;~28,29 2024-02-29 2027-02-28 2027-02-27 YEARLY;BYMONTH=2;BYMONTHDAY=27 2024-02-27
        """.strip().splitlines()
    ],
)
def test_moving_a_series(rrule, start, old, new, want, first):
    """`~`: the last one of these days of the month."""
    rrule, want = (re.sub("~([0-9,]+)", r"BYMONTHDAY=\1;BYSETPOS=-1", x) for x in (rrule, want))
    m = moved(rrule, D(start), D(old), D(new))
    assert (m.rrule, m.start) == (want, D(first))
    assert m.where(D(old)) == D(new)
    assert occurs_on(series(first, first, m.rrule), new)
    assert recur.fits(m.rrule, m.start)


@pytest.mark.parametrize(
    ("rrule", "on"),
    [
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", "2026-12-31"),
        ("FREQ=MONTHLY;BYMONTHDAY=28,30;BYSETPOS=-1", "2026-12-30"),
        ("FREQ=WEEKLY;BYDAY=MO,TU;BYSETPOS=1", "2026-12-07"),
        ("FREQ=MONTHLY;BYMONTHDAY=28,29,30;BYSETPOS=-1", "2026-12-29"),  # not a date of it
        ("FREQ=MONTHLY;BYMONTHDAY=15", "2026-12-14"),
    ],
)
def test_a_series_that_cannot_go_to_another_day(rrule, on):
    assert moved(rrule, D("2026-10-30"), D(on), D(on) + timedelta(days=1)) is None


@pytest.mark.parametrize(
    ("rrule", "start", "old", "new", "want", "last"),
    [
        row.split()
        for row in """
        MONTHLY;COUNT=10 2027-10-31 2028-07-31 2028-07-30 MONTHLY;COUNT=15 2029-01-30
        MONTHLY;COUNT=10 2027-10-31 2029-01-31 2029-02-01 MONTHLY;COUNT=16 2029-02-01
        MONTHLY;COUNT=4 2027-10-30 2027-10-30 2027-10-31 MONTHLY;COUNT=3 2028-01-31
        MONTHLY;COUNT=4 2027-10-15 2027-11-15 2027-11-17 MONTHLY;COUNT=4 2028-01-17
        MONTHLY;UNTIL=20280131 2027-10-31 2027-10-31 2027-10-30 MONTHLY;UNTIL=20280130 2028-01-30
        MONTHLY;UNTIL=20280130 2027-10-31 2027-12-31 2028-01-01 MONTHLY;UNTIL=20280131 2028-01-01
        MONTHLY;UNTIL=20280120 2027-10-15 2027-10-15 2027-10-01 MONTHLY;UNTIL=20280106 2028-01-01
        MONTHLY;UNTIL=20280120 2027-10-15 2027-10-15 2027-10-29 MONTHLY;UNTIL=20280203 2028-01-29
        MONTHLY;UNTIL=20280115 2027-10-01 2027-10-01 2027-10-30 MONTHLY;UNTIL=20280213 2028-01-30
        YEARLY;COUNT=3 2024-02-29 2028-02-29 2028-02-28 YEARLY;COUNT=9 2032-02-28
        WEEKLY;COUNT=3 2027-10-04 2027-10-11 2027-10-12 WEEKLY;COUNT=3 2027-10-19
        """.strip().splitlines()
    ],
)
def test_a_moved_series_ends_in_the_month_that_it_ended_in(rrule, start, old, new, want, last):
    m = moved(f"FREQ={rrule}", D(start), D(old), D(new))
    text, days = recur.ended(f"FREQ={rrule}", start, "", m)
    text = recur.refit(text, start, "", m.start.isoformat(), "", days)
    assert text == f"FREQ={want}"
    assert rule(text, m.start.isoformat(), "").between(m.start, D("2040-01-01"))[-1] == D(last)


def test_moving_keeps_every_date_in_its_place():
    """Every other week on Friday and Sunday, a day later: the Mondays stay in the same fortnight."""
    old = rule("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR,SU", "2026-12-04", "").between(D("2026-12-01"), D("2027-06-01"))
    m = moved("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR,SU", D("2026-12-04"), D("2026-12-18"), D("2026-12-19"))
    new = rule(m.rrule, m.start.isoformat(), "").between(D("2026-12-01"), D("2027-06-02"))
    assert new == [d + timedelta(days=1) for d in old]


def test_moving_one_of_two_days_of_the_month_past_the_other():
    m = moved("FREQ=MONTHLY;BYMONTHDAY=3,10", D("2027-11-03"), D("2027-11-10"), D("2027-11-01"))
    assert [m.where(D(d)) for d in ("2027-12-03", "2027-12-10")] == [D("2027-12-03"), D("2027-12-01")]


def test_old_and_impossible_series_are_quick():
    began = time.perf_counter()
    for i in range(300):
        fields = series(f"1990-01-01T{i % 24:02}:{i % 60:02}", f"1990-01-01T{i % 24:02}:{i % 60:02}", "FREQ=DAILY")
        assert len(shown(fields, "2026-12-28", "2027-01-04")) == 7
    assert rule("FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30", "2020-02-01", "").next(D("2020-02-02")) is None
    assert time.perf_counter() - began < 1


def test_the_edge_of_time():
    r = rule("FREQ=WEEKLY", "2200-12-20", "")
    assert r.between(D("2200-12-01"), D("2200-12-31"))[-1] == D("2200-12-27")
    assert r.next(D("2200-12-28")) is None
    shown(series("2200-12-30", "2200-12-31", "FREQ=DAILY"), "2200-12-20", "2200-12-31")
