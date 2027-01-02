"""The Outlook adapter against tests/family_fakes/outlook_fake.py. No real account was used: what the fake assumes about
Microsoft's service, beyond its documentation, is listed in docs/family-outlook.md."""

from __future__ import annotations

import contextlib
import itertools
import json
import random
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from family_fakes.moves import DATES, MOVES, OFF, daily
from family_fakes.nights import moments, nights
from family_fakes.outlook_fake import Fault, Oops, OutlookFake

from chairframe.family import outlook, recur
from chairframe.family.model import Changed, Denied, Series, ServiceDown
from chairframe.family.outlook import OutlookCalendar, Tokens, _unpack, login_poll, login_start
from chairframe.family.series import canon, outward

OSLO = "Europe/Oslo"
WEEKLY = Series(
    "Football", "2027-01-05T17:00", "2027-01-05T18:30", False, OSLO, "Field 2", "Bring  water\nand shoes", "FREQ=WEEKLY"
)


def link(fake: OutlookFake, calendar: str = "", tz: str = OSLO) -> OutlookCalendar:
    first = {"access_token": "", "expires_at": 0, "refresh_token": "rt0"}
    fake.refresh.add("rt0")
    client = fake.client()
    tokens = Tokens("client-1", first, lambda data: None, client)
    return OutlookCalendar(tokens, calendar, tz=tz, client=client, now=lambda: fake.time, sleep=lambda s: None)


@pytest.fixture
def fake() -> OutlookFake:
    return OutlookFake()


def eq(a: Series, b: Series) -> bool:
    return canon(a, OSLO) == canon(b, OSLO)


def dates_there(fake: OutlookFake, i: str) -> dict[str, tuple[str, str]]:
    """What a person sees in Outlook: date → start and title."""
    e = fake.events[i]
    out = {}
    for d in e.occurrences(date(2027, 3, 1)):
        if d not in e.cancelled:
            s = e.singles.get(d)
            out[str(d)] = (e.when(d)[0].isoformat()[:16], (s.own if s else {}).get("subject", e.data["subject"]))
    return out


# -- rules


GOOD = [
    "FREQ=DAILY",
    "FREQ=DAILY;INTERVAL=3;COUNT=12",
    "FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR",
    "FREQ=WEEKLY",
    "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,SU;WKST=SU",
    "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,SU",
    "FREQ=WEEKLY;INTERVAL=3;BYDAY=TU;UNTIL=20270901T215959Z",
    "FREQ=MONTHLY",
    "FREQ=MONTHLY;BYMONTHDAY=-1",
    "FREQ=MONTHLY;BYMONTHDAY=28,29,30;BYSETPOS=-1",
    "FREQ=MONTHLY;INTERVAL=2;BYDAY=1TU",
    "FREQ=MONTHLY;BYDAY=-1FR;COUNT=7",
    "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
    "FREQ=MONTHLY;BYDAY=SA,SU;BYSETPOS=2",
    "FREQ=YEARLY",
    "FREQ=YEARLY;INTERVAL=2;BYMONTH=1;BYMONTHDAY=5",
    "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=-1",
    "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH;UNTIL=20351231",
]


@pytest.mark.parametrize("rrule", GOOD)
def test_a_rule_gives_the_same_dates_everywhere(fake, rrule):
    """In the hub, in our reading of Graph's form, in the fake's own reckoning, and after the way back."""
    any_day = date(2027, 1, 5)
    rule = outlook.rule_from_rrule(rrule, any_day, OSLO, "17:00")
    start = next(rule.dates(any_day))
    rule = outlook.rule_from_rrule(rrule, start, OSLO, "17:00")
    last = start + timedelta(days=4000)
    ours = list(itertools.takewhile(lambda d: d < last, rule.dates(start)))
    assert ours == recur.dates(Series(start=f"{start}T17:00", tz=OSLO, rrule=rrule), start, last)

    event = fake.person_makes(
        start={"dateTime": f"{start}T17:00:00", "timeZone": "W. Europe Standard Time"},
        end={"dateTime": f"{start}T18:00:00", "timeZone": "W. Europe Standard Time"},
        recurrence=outlook.rule_to_graph(rule, start),
    )
    assert event.occurrences(last - timedelta(days=1)) == ours
    back = outlook.rule_from_graph(event.recurrence, start)
    assert back == rule
    again = outlook.rule_to_rrule(back, start)
    assert outlook.rule_from_rrule(again, start, OSLO, "17:00") == rule


@pytest.mark.parametrize(
    ("rrule", "words"),
    [
        ("FREQ=HOURLY", "no such way"),
        ("FREQ=DAILY;INTERVAL=100", "99"),
        ("FREQ=DAILY;COUNT=1000", "999"),
        ("FREQ=DAILY;INTERVAL=2;BYDAY=MO", "mix"),
        ("FREQ=MONTHLY;BYDAY=1MO,3MO", "one day of the month"),
        ("FREQ=MONTHLY;BYDAY=5TU", "fourth and last"),
        ("FREQ=MONTHLY;BYMONTHDAY=31", "last day of shorter months"),
        ("FREQ=MONTHLY;BYMONTHDAY=1,15", "one day of the month"),
        ("FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13", "mix"),
        ("FREQ=YEARLY;BYMONTH=1,7", "one month"),
        ("FREQ=YEARLY;BYWEEKNO=20", "no such way"),
        ("FREQ=WEEKLY;BYDAY=WE", "first date"),
        ("FREQ=WEEKLY;UNTIL=20261201", "no date"),
        ("FREQ=WHATEVER", "no such way"),
        ("FREQ=DAILY;INTERVAL=x", "cannot read"),
    ],
)
def test_what_does_not_fit_is_said(fake, rrule, words):
    said = link(fake).fits(replace(WEEKLY, rrule=rrule))
    assert said and words in said


def test_fits_other_limits(fake):
    o = link(fake)
    assert o.fits(WEEKLY) is None
    assert "leap" not in (o.fits(replace(WEEKLY, start="2028-02-29T10:00", end="2028-02-29T11:00")) or "")
    leap = replace(WEEKLY, start="2028-02-29T10:00", end="2028-02-29T11:00", rrule="FREQ=YEARLY")
    assert "day 29" in o.fits(leap)
    assert "time zone" in o.fits(replace(WEEKLY, tz="Antarctica/Troll"))
    assert "ends before" in o.fits(replace(WEEKLY, end="2027-01-05T16:00"))
    assert "until the next" in o.fits(replace(WEEKLY, end="2027-01-07T17:00", rrule="FREQ=DAILY"))
    # A date may go as far as the day before the next one, and not in a daily series
    move = {"2027-01-12": {"start": "2027-01-18T10:00", "end": "2027-01-18T11:00"}}
    assert o.fits(replace(WEEKLY, overrides=move)) is None
    move = {"2027-01-12": {"start": "2027-01-19T10:00", "end": "2027-01-19T11:00"}}
    assert "2027-01-12" in o.fits(replace(WEEKLY, overrides=move))
    assert o.fits(replace(WEEKLY, overrides={**move, "2027-01-19": {"cancelled": True}})) is None
    assert o.fits(replace(WEEKLY, rrule="FREQ=DAILY", overrides={"2027-01-12": {"start": "2027-01-13T10:00"}}))


# -- one event


@pytest.mark.parametrize(
    "series",
    [
        Series("Dentist", "2027-02-01T09:00", "2027-02-01T09:30", False, OSLO, "Main St 1", "Bring card & <id>"),
        Series("Holiday", "2027-02-15", "2027-02-20", True),
        Series("", "2027-02-01T09:00", "2027-02-01T09:00", False, "America/New_York"),
        Series("Birthday", "2027-02-28", "2027-03-01", True, rrule="FREQ=YEARLY"),
        WEEKLY,
        replace(
            WEEKLY,
            overrides={
                "2027-01-12": {"cancelled": True},
                "2027-01-19": {"title": "Match", "start": "2027-01-20T12:00", "end": "2027-01-20T14:00"},
                "2027-01-26": {"notes": "Rain\n\nindoors", "location": ""},
            },
        ),
        Series(
            "Trip",
            "2027-02-01",
            "2027-02-03",
            True,
            rrule="FREQ=WEEKLY;INTERVAL=2",
            overrides={"2027-02-15": {"start": "2027-02-16", "end": "2027-02-17"}, "2027-03-01": {"cancelled": True}},
        ),
    ],
    ids=lambda s: s.title or "bare",
)
@pytest.mark.parametrize("floats", [True, False])
def test_what_is_made_comes_back_the_same(fake, series, floats):
    fake.all_day_floats = floats
    o = link(fake)
    made = o.create("e1", series)
    assert made.series == series
    assert made.key == "e1"
    got = o.get(made.remote_id)
    assert got == made
    [seen] = o.changes(None).items
    assert seen == made
    assert o.create("e1", series) == made  # the same key: the same event
    assert len(fake.live()) == 1


def test_the_same_change_twice_writes_nothing(fake):
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides={"2027-01-12": {"title": "Match"}}))
    fake.requests.clear()
    again = o.update(made, made.series)
    assert again == made
    assert {m for m, _ in fake.requests} == {"GET"}


def test_a_changed_title_is_one_write_and_keeps_the_dates(fake):
    o = link(fake)
    made = o.create(
        "e1", replace(WEEKLY, overrides={"2027-01-12": {"title": "Match"}, "2027-01-19": {"cancelled": True}})
    )
    fake.requests.clear()
    new = o.update(made, replace(made.series, title="Handball"))
    assert [m for m, _ in fake.requests if m != "GET"] == ["PATCH"]
    assert new.series == replace(made.series, title="Handball")
    assert o.get(made.remote_id) == new
    assert new.etag != made.etag


def test_a_new_time_brings_the_single_dates_along(fake):
    for fake.drops_dates in (True, False):
        o = link(fake)
        own = {"2027-01-12": {"title": "Match"}, "2027-01-19": {"cancelled": True}, "2027-01-26": {"location": "Hall"}}
        made = o.create(f"e{fake.drops_dates}", replace(WEEKLY, overrides=own))
        want = replace(made.series, start="2027-01-05T19:00", end="2027-01-05T20:00")
        new = o.update(made, want)
        assert new.series == want
        there = dates_there(fake, made.remote_id)
        assert "2027-01-19" not in there
        assert there["2027-01-12"] == ("2027-01-12T19:00", "Match")
        assert not o._view(o._read(made.remote_id)).state.get("todo")


@pytest.mark.parametrize("own", DATES)
@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize("mode", ["dropped", "kept"])
def test_a_moved_series_keeps_its_dates_where_they_are(mode, move, own):
    """And what a person cancels right before our change of the series, or right after. Exchange keeps the dates of a
    series in its own zone (MS-OXOCAL, 2.2.1.44.1, DeletedInstanceDates), not in UTC."""
    tz, at, to_tz, to = MOVES[move]
    want = daily(to_tz, to, DATES[own])
    cases = itertools.product(("2027-06-01", "2027-06-02", "2027-06-03", "2027-06-04"), (True, False))
    for day, early in ((None, False), *cases):
        if day and DATES[own].get(day) == OFF:
            continue
        fake = OutlookFake()
        fake.drops_dates = mode == "dropped"
        o = link(fake)
        made = o.create("e1", daily(tz, at, DATES[own]))
        real, done = o._call, []

        def call(method, path, *args, **kwargs):
            first = method == "PATCH" and not done  # noqa: B023
            if first:
                done.append(1)  # noqa: B023
            if first and early and day:  # noqa: B023
                fake.person_deletes(made.remote_id, day)  # noqa: B023
            out = real(method, path, *args, **kwargs)  # noqa: B023
            if first and not early and day:  # noqa: B023
                fake.person_deletes(made.remote_id, day)  # noqa: B023
            return out

        o._call = call
        if day:
            with contextlib.suppress(Changed):
                o.update(made, want)
        else:
            assert eq(o.update(made, want).series, want)
        there = link(fake).get(made.remote_id).series
        s = daily(tz, at, DATES[own]) if early else want  # the first: Outlook refuses ours, the etag is of all dates
        assert eq(there, replace(s, overrides={**s.overrides, day: OFF}) if day else s), (day, early, there)


def test_a_cancelled_date_can_come_back(fake):
    for fake.drops_dates in (True, False):
        o = link(fake)
        own = {"2027-01-12": {"title": "Match"}, "2027-01-19": {"cancelled": True}}
        made = o.create(f"e{fake.drops_dates}", replace(WEEKLY, overrides=own))
        want = replace(made.series, overrides={"2027-01-12": {"title": "Match"}})
        assert o.update(made, want).series == want
        assert "2027-01-19" in dates_there(fake, made.remote_id)


def test_neighbours_that_move_together_find_an_order(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    own = {
        "2027-01-12": {"start": "2027-01-19T10:00", "end": "2027-01-19T11:00"},
        "2027-01-19": {"start": "2027-01-21T10:00", "end": "2027-01-21T11:00"},
    }
    want = replace(WEEKLY, overrides=own)
    assert o.fits(want) is None
    assert o.update(made, want).series == want


def test_from_repeating_to_single_and_back(fake):
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides={"2027-01-12": {"title": "Match"}}))
    single = o.update(made, replace(WEEKLY, rrule=""))
    assert single.series == replace(WEEKLY, rrule="")
    again = o.update(single, replace(WEEKLY, rrule="FREQ=DAILY;COUNT=3"))
    assert again.series.rrule == "FREQ=DAILY;COUNT=3"
    allday = o.update(again, Series("Football", "2027-01-05", "2027-01-06", True))
    assert allday.series == Series("Football", "2027-01-05", "2027-01-06", True)


def test_an_old_version_is_not_written_over(fake):
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides={"2027-01-12": {"title": "Match"}}))
    for fake.master_follows, fake.if_match in ((True, True), (False, True), (True, False)):
        made = o.get(made.remote_id)
        fake.person_edits(made.remote_id, "2027-01-12", subject=f"Cup {fake.master_follows} {fake.if_match}")
        with pytest.raises(Changed):
            o.update(made, replace(made.series, title="Handball"))
        with pytest.raises(Changed):
            o.delete(made)
    fake.person_deletes(made.remote_id)
    with pytest.raises(Changed) as e:
        o.update(o._remote(o._read(made.remote_id)), WEEKLY)
    assert e.value.gone
    assert o.get(made.remote_id) is None


def test_a_person_in_between_the_reading_and_the_writing(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)

    def person(method, path):
        if method == "PATCH":
            fake.person_edits(made.remote_id, subject="Theirs")
        else:
            fake.before = person

    fake.before = person
    with pytest.raises(Changed):
        o.update(made, replace(WEEKLY, title="Ours"))
    assert fake.events[made.remote_id].data["subject"] == "Theirs"


def test_a_person_edits_a_date_while_the_dates_are_written_back(fake):
    own = {"2027-01-12": {"title": "Match"}, "2027-01-19": {"title": "Cup"}, "2027-01-26": {"cancelled": True}}
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides=own))
    hits = []

    def person(method, path):
        if method == "PATCH" and "." in path.rsplit("/", 1)[1]:
            hits.append(path)
            fake.person_edits(made.remote_id, "2027-01-19", subject="Moved to spring")
        else:
            fake.before = person

    fake.before = person
    with pytest.raises(Changed):
        o.update(made, replace(made.series, start="2027-01-05T19:00", end="2027-01-05T20:00"))
    assert hits
    got = o.changes(None).items[0].series
    assert got.start == "2027-01-05T19:00"
    assert got.overrides == {**own, "2027-01-19": {"title": "Moved to spring"}}
    assert not o._view(o._read(made.remote_id)).state.get("todo")


def test_delete(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    o.delete(made)
    o.delete(made)
    assert not fake.live()
    assert o.create("e1", WEEKLY).remote_id != made.remote_id  # an edit that beat the delete makes it again


# -- cut off in the middle


OWN = {
    "2027-01-12": {"title": "Match", "start": "2027-01-13T10:00", "end": "2027-01-13T11:00"},
    "2027-01-19": {"cancelled": True},
    "2027-01-26": {"notes": "Indoors"},
}
CUTS = {
    "time": lambda s: replace(s, start="2027-01-05T19:00", end="2027-01-05T20:00"),
    "rule": lambda s: replace(s, rrule="FREQ=WEEKLY;UNTIL=20270601T215959Z"),
    "back": lambda s: replace(s, overrides={k: v for k, v in s.overrides.items() if k != "2027-01-19"}),
    "both": lambda s: replace(
        s,
        start="2027-01-05T16:00",
        title="New",
        overrides={"2027-01-26": {"title": "X"}, "2027-02-02": {"cancelled": True}},
    ),
}


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize(("what", "drops"), [(w, True) for w in ("create", *CUTS)] + [("back", False), ("both", False)])
def test_cut_off_at_every_request(what, after, drops):
    """Whatever request is lost, with or without its effect: until it is finished the event is reported either as it
    was or as it was meant, and then it is finished."""
    cuts = 0
    for n in range(60):
        fake = OutlookFake()
        fake.drops_dates = drops
        o = link(fake)
        before = replace(WEEKLY, overrides=OWN)
        made = None
        if what != "create":
            made = o.create("e1", before)
        want = before if made is None else CUTS[what](made.series)
        token = o.changes(None).token
        fault = Fault("timeout", after, skip=n, path="/me/")
        double = Fault("timeout", after, skip=n, path="/me/") if what == "create" else None
        fake.faults = [f for f in (fault, double) if f]
        try:
            done = o.create("e1", want) if made is None else o.update(made, want)
        except ServiceDown:
            cuts += 1
        else:
            assert done.series == want
            if fake.faults:
                break
        fake.faults = []

        fresh = link(fake)  # the server was restarted
        for r in fresh.changes(token).items:
            assert r.series in (before, want)
        if made is None:
            done = fresh.create("e1", want)
        else:
            seen = fresh.get(made.remote_id)
            assert seen.series in (before, want)
            done = seen if seen.series == want else fresh.update(seen, want)
        assert done.series == want
        items = fresh.changes(None).items
        assert [r.series for r in items] == [want]
        assert len(fake.live()) == 1
        event = fake.live()[0]
        assert not fresh._view(fresh._read(event.id)).state.get("todo")
        there = dates_there(fake, event.id)
        for d, own in want.overrides.items():
            assert (d not in there) == bool(own.get("cancelled"))
            if "title" in own:
                assert there[d][1] == own["title"]
        assert [d for d in recur.dates(want, date(2027, 1, 1), date(2027, 3, 1)) if str(d) not in there] == [
            date.fromisoformat(d) for d, own in want.overrides.items() if own.get("cancelled")
        ]
    else:
        pytest.fail("never got through")
    assert cuts > 3


def test_a_person_moves_the_series_while_it_is_half_written(fake):
    """Its dates had nothing of their own any more then, by us. That is no reason to lose what they had."""
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides=OWN))
    fake.faults = [Fault("503", method="DELETE")]
    with pytest.raises(ServiceDown):
        o.update(made, CUTS["time"](made.series))
    w = "W. Europe Standard Time"
    fake.person_edits(
        made.remote_id,
        start={"dateTime": "2027-01-05T08:00:00", "timeZone": w},
        end={"dateTime": "2027-01-05T09:00:00", "timeZone": w},
    )
    s = o.get(made.remote_id).series
    assert (s.start, s.overrides) == ("2027-01-05T08:00", OWN)
    [r] = o.changes(None).items
    assert r.series == s


def test_a_lost_answer_does_not_make_two(fake):
    for kind, after in (("timeout", True), ("timeout", False), ("503", True)):
        o = link(fake)
        fake.faults = [Fault(kind, after, method="POST", path="events")]
        o.create(f"{kind}{after}", WEEKLY)
    assert len(fake.live()) == 3
    fake.faults = [
        Fault("timeout", True, method="POST", path="events"),
        Fault("timeout", True, method="POST", path="events"),
    ]
    with pytest.raises(ServiceDown):
        link(fake).create("late", WEEKLY)
    fake.time += 86400 * 30
    link(fake).create("late", WEEKLY)
    assert len(fake.live()) == 4


def test_an_event_we_are_given_and_that_is_gone_is_told_before_another_is_made(fake):
    first = link(fake).create("e1", WEEKLY).remote_id
    fake.person_deletes(first)
    fake.time += 60
    told = []
    o = link(fake)
    o.used = lambda i: told.append((i, len(fake.events)))
    before = len(fake.events)
    made = o.create("e1", WEEKLY)
    assert told == [(first, before)] and made.remote_id != first


def test_a_create_that_arrives_late_does_not_make_two(fake):
    sent = []

    def lost(request):
        sent.append(request)
        raise httpx.ReadTimeout("no answer", request=request)

    o = link(fake)
    real, o._client = o._client, httpx.Client(
        transport=httpx.MockTransport(lambda r: lost(r) if r.method == "POST" else real.send(r))
    )  # fmt: skip
    with pytest.raises(ServiceDown):
        o.create("late", WEEKLY)
    now = replace(WEEKLY, title="Changed since")
    link(fake).create("late", now)  # another run of the server
    for r in sent:
        real.send(r)
    assert [e.data["subject"] for e in fake.live()] == ["Changed since"]


def test_a_create_that_arrives_just_before_the_next_is_given_back_as_it_is(fake):
    """The hub merges: a person may have changed it already."""
    now = replace(WEEKLY, title="Changed since", overrides={"2027-01-12": {"cancelled": True}})
    old, o = link(fake), link(fake)
    find, o._find = o._find, lambda key: None if old.create(key, WEEKLY) else find(key)
    r = o.create("late", now)
    assert r.series == WEEKLY and len(fake.live()) == 1
    assert o.update(r, now).series == now


@pytest.mark.parametrize("conflict", [False, True])
def test_made_again_after_it_was_deleted(fake, conflict):
    """Whether Outlook answers with the deleted one or says that there is one: another is made, and only one."""
    handle = fake.handle

    def strict(method, url, headers, content):
        answer = handle(method, url, headers, content)
        if method == "POST" and answer[0] == 201 and fake.events[json.loads(answer[2])["id"]].calendar == "deleted":
            text = {"error": {"code": "ErrorDuplicateTransactionId", "message": "x"}}
            return 409, {}, json.dumps(text).encode()
        return answer

    if conflict:
        fake.handle = strict
    o = link(fake)
    for _ in range(3):
        for _ in range(5):
            try:
                r = o.create("again", WEEKLY)
                break
            except ServiceDown:
                assert conflict
        assert [e.id for e in fake.live()] == [r.remote_id]
        fake.person_deletes(r.remote_id)


# -- news


def test_only_what_changed(fake):
    o = link(fake)
    ids = [
        o.create(f"e{i}", replace(WEEKLY, title=f"T{i}", rrule="" if i % 2 else "FREQ=WEEKLY")).remote_id
        for i in range(23)
    ]
    c = o.changes(None)
    assert c.full
    assert len(c.items) == 23
    c = o.changes(c.token)
    assert (c.full, c.items) == (False, [])
    fake.person_edits(ids[1], subject="New")
    fake.person_edits(ids[2], "2027-01-12", subject="Match")
    fake.person_deletes(ids[4], "2027-01-19")
    fake.person_deletes(ids[5])
    fake.person_deletes(ids[6])
    fake.person_moves(ids[7], "cal-2")
    c = o.changes(c.token)
    got = {r.remote_id: r for r in c.items}
    assert {i for i, r in got.items() if r.deleted} == {ids[5], ids[6], ids[7]}
    assert got[ids[1]].series.title == "New"
    assert got[ids[2]].series.overrides == {"2027-01-12": {"title": "Match"}}
    assert got[ids[4]].series.overrides == {"2027-01-19": {"cancelled": True}}
    assert set(got) == set(ids[1:3] + ids[4:8])
    assert o.changes(c.token).items == []


@pytest.mark.parametrize("how", ["no delta", "expired", "second calendar", "one expand", "master stays"])
def test_news_when_the_service_is_less_helpful(fake, how):
    where = ""
    if how in ("no delta", "second calendar"):
        fake.delta_everywhere, where = how == "second calendar", "cal-2"
    fake.expands_both = how != "one expand"
    fake.master_follows = how != "master stays"
    fake.filters_uid = how != "one expand"
    o = link(fake, where)
    made = o.create("e1", WEEKLY)
    c = o.changes(o.changes(None).token)
    assert c.items == []
    if how == "expired":
        fake.oldest = fake.version + 1
    fake.person_edits(made.remote_id, "2027-01-12", subject="Match")
    c = o.changes(c.token)
    assert [r.series.overrides for r in c.items] == [{"2027-01-12": {"title": "Match"}}]
    fake.oldest = 0
    fake.person_deletes(made.remote_id, "2027-01-19")
    c = o.changes(c.token)
    assert c.items[0].series.overrides["2027-01-19"] == {"cancelled": True}
    fake.person_deletes(made.remote_id)
    for _ in range(3):
        if (c := o.changes(c.token)).items:
            break
    assert [r.deleted for r in c.items] == [True]


def test_everything_once_a_day_and_after_a_lost_token(fake):
    o = link(fake)
    o.create("e1", WEEKLY)
    token = o.changes(None).token
    fake.time += 86401
    assert o.changes(token).full
    assert o.changes("nonsense").full
    fake.time += 86400 * 40
    c = o.changes(token)
    assert c.full
    assert len(c.items) == 1


def test_an_empty_list_is_not_believed(fake):
    o = link(fake)
    ids = [o.create(f"e{i}", WEEKLY).remote_id for i in range(3)]
    token = o.changes(None).token
    really = fake._list
    fake._list = lambda where, path, query, zone: (
        {"value": []} if "$filter" not in query else really(where, path, query, zone)
    )
    for _ in range(5):
        c = o.changes(token)
        assert c.items == []
        token = c.token
    fake.time += 86401
    c = o.changes(token)
    assert {r.remote_id for r in c.items} == set(ids)
    fake._list = really
    assert not any(r.deleted for r in o.changes(c.token).items)


# -- a person in Outlook


def test_a_persons_event(fake):
    e = fake.person_makes(
        subject="Dinner",
        start={"dateTime": "2027-01-08T18:00:00", "timeZone": "Pacific Standard Time"},
        end={"dateTime": "2027-01-08T19:00:00", "timeZone": "Pacific Standard Time"},
        body={
            "contentType": "html",
            "content": "<html><head><style>p{}</style></head><body><p>Hi&nbsp;<b>all</b></p><ul><li>wine</li><li>"
            '<a href="https://x.example/menu">menu</a></li></ul></body></html>',
        },
        categories=["Red"],
        reminderMinutesBeforeStart=45,
    )
    o = link(fake)
    [r] = o.changes(None).items
    assert r.key is None
    assert r.series == Series(
        "Dinner",
        "2027-01-08T18:00",
        "2027-01-08T19:00",
        False,
        "America/Los_Angeles",
        "",
        "Hi all\n- wine\n- menu (https://x.example/menu)",
    )
    assert abs(r.updated - fake.time) < 5
    body = fake.events[e.id].data["body"]
    o.update(r, replace(r.series, title="Supper"))
    data = fake.events[e.id].data
    assert (data["body"], data["categories"], data["reminderMinutesBeforeStart"]) == (body, ["Red"], 45)
    assert data["subject"] == "Supper"


def test_zones_keep_their_name(fake):
    o = link(fake)
    for i, tz in enumerate((OSLO, "Europe/Berlin", "Europe/Kyiv", "Asia/Calcutta", "UTC")):
        made = o.create(f"e{i}", replace(WEEKLY, tz=tz))
        assert made.series.tz == tz
        assert o.get(made.remote_id).series.tz == tz
    w = {"dateTime": "2027-01-05T17:00:00", "timeZone": "W. Europe Standard Time"}
    e = fake.person_makes(start=w, end=w)
    assert o.get(e.id).series.tz == OSLO  # the household's, not Berlin
    fake.events[e.id].zone = "UTC"
    real, fake._show = fake._show, None
    fake._show = lambda *a: {**real(*a), "originalStartTimeZone": "tzone://Microsoft/Custom"}
    assert o.get(e.id).series.start == "2027-01-05T18:00"


def test_a_series_whose_start_is_not_on_the_rule(fake):
    w = "W. Europe Standard Time"
    e = fake.person_makes(
        start={"dateTime": "2027-01-05T17:00:00", "timeZone": w},
        end={"dateTime": "2027-01-05T18:00:00", "timeZone": w},
        recurrence={
            "pattern": {"type": "weekly", "interval": 2, "daysOfWeek": ["monday", "friday"]},
            "range": {"type": "numbered", "startDate": "2027-01-05", "numberOfOccurrences": 5},
        },
    )
    s = link(fake).get(e.id).series
    assert recur.dates(s, date(2027, 1, 1), date(2028, 1, 1)) == e.occurrences(date(2028, 1, 1))
    assert s.start == "2027-01-08T17:00"


def test_this_and_all_later_dates_in_outlook(fake):
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides=OWN))
    token = o.changes(None).token
    new = fake.person_splits(made.remote_id, "2027-01-19", subject="Later")
    c = o.changes(token)
    got = {r.remote_id: r for r in c.items}
    assert got[made.remote_id].key == "e1"
    assert got[made.remote_id].series.rrule == "FREQ=WEEKLY;UNTIL=20270118"
    assert got[made.remote_id].series.overrides == {"2027-01-12": OWN["2027-01-12"]}
    assert got[new.id].key is None  # it carries our key too, but the first one is ours
    assert got[new.id].series.title == "Later"
    assert got[new.id].series.overrides == {}


def test_a_copy_is_an_event_of_its_own(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    copy = fake.person_copies(made.remote_id)
    keys = {r.remote_id: r.key for r in o.changes(None).items}
    assert keys == {made.remote_id: "e1", copy.id: None}
    assert o.create("e1", WEEKLY).remote_id == made.remote_id
    assert o.get(copy.id).key is None
    token = o.changes(None).token
    fake.person_deletes(made.remote_id)
    o = link(fake)
    [gone] = o.changes(token).items
    assert (gone.remote_id, gone.deleted) == (made.remote_id, True)
    assert o.create("e1", WEEKLY).remote_id not in (made.remote_id, copy.id)


def test_meetings(fake):
    guests = [{"emailAddress": {"address": "bo@example.com"}, "type": "required"}]
    when = {k: {"dateTime": f"2027-01-08T{h}:00:00", "timeZone": "UTC"} for k, h in (("start", 18), ("end", 19))}
    o = link(fake)
    theirs = fake.person_makes(subject="Theirs", attendees=guests, isOrganizer=False, **when)
    r = o.get(theirs.id)
    assert "invited" in r.raw["read_only"]
    assert o.update(r, replace(r.series, title="Mine")) == r
    o.delete(r)
    assert fake.live() == [fake.events[theirs.id]]
    assert not fake.mails

    mine = fake.person_makes(subject="Mine", attendees=guests, **when)
    r = o.get(mine.id)
    assert r.raw["read_only"] == "" and r.raw["meeting"] is True
    o.update(r, replace(r.series, title="Mine "))  # no change to Outlook: nothing is sent, nobody gets mail
    assert not fake.mails
    r = o.update(r, replace(r.series, title="Ours"))
    assert fake.mails == ["updated Ours"]
    assert fake.events[mine.id].data["attendees"] == guests


def test_the_link_of_an_online_meeting_stays(fake):
    when = {k: {"dateTime": f"2027-01-08T{h}:00:00", "timeZone": "UTC"} for k, h in (("start", 18), ("end", 19))}
    block = '<div>________________</div><div><a href="https://teams.example/join/1">Join</a></div>'
    o = link(fake)
    for content in (f"<div>Agenda</div>{block}", '<a href="https://teams.example/join/1">Join</a>'):
        e = fake.person_makes(body={"contentType": "html", "content": content}, isOnlineMeeting=True, **when)
        r = o.get(e.id)
        new = o.update(r, replace(r.series, notes="Other & new"))
        data = fake.events[e.id].data
        assert data["isOnlineMeeting"]
        assert "Other &amp; new" in data["body"]["content"]
        assert new.series.notes.startswith("Other & new")
        assert new.series.notes.count("join/1") == 1


def test_an_invitations_own_uid():
    wrapped = (b"\x04\x00\x00\x00\x82\x00\xe0\x00" + b"\x00" * 32 + b"vCal-Uid\x01\x00\x00\x00abc@google.com\x00").hex()
    assert outlook._uid({"iCalUId": wrapped.upper()}) == "abc@google.com"
    assert outlook._uid({"iCalUId": "040000008200E00074C5"}) == "040000008200E00074C5"
    assert outlook._uid({"iCalUId": "x@y"}) == "x@y"


# -- trouble


def test_busy(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    fake.faults = [Fault("429", method="GET"), Fault("503", method="GET")]
    assert o.get(made.remote_id) == made  # a short wait is waited
    fake.faults = [Fault("429", method="GET", retry_after=120)]
    with pytest.raises(ServiceDown) as e:
        o.get(made.remote_id)
    assert e.value.retry_after == 120
    fake.faults = [Fault("429", method="PATCH")]
    with pytest.raises(ServiceDown) as e:
        o.update(made, replace(WEEKLY, title="X"))
    assert e.value.retry_after == 7


def test_the_token_runs_out_on_the_way(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    fake.access.clear()
    assert o.update(made, replace(WEEKLY, title="X")).series.title == "X"
    fake.access.clear()
    fake.refresh.clear()
    with pytest.raises(Denied):
        o.get(made.remote_id)


def test_the_token_goes_nowhere_else(fake):
    o = link(fake)
    with pytest.raises(ServiceDown):
        o._call("GET", "https://evil.example/v1.0/me")


def test_login(fake):
    client = fake.client()
    started = login_start("client-1", client)
    assert started["url"].startswith("https://microsoft.com")
    assert started["code"] == "CODE1"
    assert login_poll("client-1", started, client) is None
    fake.device["dev1"] = "yes"
    data = login_poll("client-1", started, client)
    saved = []
    tokens = Tokens("client-1", data, saved.append, client)
    assert outlook.calendars(tokens, client=client) == [
        {"id": "cal-main", "name": "Calendar", "main": True, "writable": True},
        {"id": "cal-2", "name": "Family", "main": False, "writable": True},
    ]
    for state in ("no", "old", "strange"):
        fake.device["dev1"] = state
        with pytest.raises(Denied):
            login_poll("client-1", started, client)
    with pytest.raises(Denied, match="MS_CLIENT_ID"):
        login_start("", client)
    with pytest.raises(Denied, match="no such application"):
        login_start("other", client)


def test_a_new_refresh_token_is_saved_before_it_is_used(fake):
    fake.refresh.add("rt0")
    client = fake.client()
    data = {"access_token": "", "expires_at": 0, "refresh_token": "rt0"}
    saved = []

    def crash(new):
        saved.append(new)
        raise OSError("disk full")

    with pytest.raises(OSError):
        Tokens("client-1", data, crash, client).access()
    assert Tokens("client-1", data, saved.append, client).access() == "at2"  # the old one still works
    assert saved[-1]["refresh_token"] == "rt2"
    assert saved[-1]["previous"] == "rt0"
    fake.refresh = {"rt0"}  # the new one was never registered
    t = Tokens("client-1", {**saved[-1], "expires_at": 0}, saved.append, client)
    assert t.access() == "at3"
    fake.faults = [Fault("503", path="token")]
    with pytest.raises(ServiceDown):  # Microsoft being away does not mean logging in again
        Tokens("client-1", {**saved[-1], "expires_at": 0}, saved.append, client).access()


# -- at random


def random_series(rng: random.Random) -> Series:
    day = date(2027, 1, 4) + timedelta(days=rng.randrange(14))
    hour = rng.randrange(8, 20)
    all_day = rng.random() < 0.2
    texts = (
        rng.choice(("A", "B  b", "Ærlig & <x>")),
        rng.choice(("", "Hall", "Å 2")),
        rng.choice(("", "x\n\n  y", "Hei <b>")),
    )
    if all_day:
        s = Series(texts[0], str(day), str(day + timedelta(days=1)), True, "", *texts[1:])
    else:
        s = Series(
            texts[0],
            f"{day}T{hour:02}:00",
            f"{day}T{hour + 1:02}:30",
            False,
            rng.choice((OSLO, "Asia/Tokyo")),
            *texts[1:],
        )
    s.rrule = rng.choice(("", "FREQ=DAILY;COUNT=20", "FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=2", "FREQ=DAILY;INTERVAL=3"))
    return s


def random_dates(rng: random.Random, s: Series) -> dict:
    if not s.rrule:
        return {}
    first = date.fromisoformat(s.start[:10])
    out = {}
    for d in recur.dates(s, first, first + timedelta(days=30)):
        if rng.random() < 0.2:
            t = ("", "") if s.all_day else ("T07:00", "T07:45")
            ends = str(d + timedelta(days=1)) if s.all_day else f"{d}{t[1]}"
            moved = {} if s.all_day else {"start": f"{d}{t[0]}", "end": ends}
            out[str(d)] = rng.choice(({"cancelled": True}, {"title": "Own"}, moved or {"title": "Z"}, {"notes": "n"}))
    return out


@pytest.mark.parametrize("seed", range(3))
def test_random_edits_from_both_sides(seed):
    """We write what we want, a person changes things in Outlook, requests get lost: whenever things are calm the
    adapter reports what Outlook shows, and what we wrote is there."""
    rng = random.Random(seed)
    fake = OutlookFake()
    fake.if_match = True
    fake.drops_dates = rng.random() < 0.8
    fake.expands_both = rng.random() < 0.7
    fake.all_day_floats = rng.random() < 0.5
    o = link(fake)
    made = o.create("e1", random_series(rng))
    token = o.changes(None).token
    for _ in range(25):
        want = random_series(rng) if rng.random() < 0.6 else replace(made.series, title=rng.choice("XYZ"))
        want.overrides = random_dates(rng, want)
        if rng.random() < 0.5:
            fake.faults = [
                Fault(rng.choice(("timeout", "503", "429")), rng.random() < 0.5, rng.randrange(12), path="/me/")
            ]
        for _ in range(6):
            try:
                made = o.update(made, want)
                break
            except (Changed, ServiceDown) as e:
                assert "bring back" not in str(e)
                fake.faults = []
                made = o.get(made.remote_id)
        else:
            pytest.fail("does not settle")
        fake.faults = []
        assert o.changes(None).items[0].series == made.series
        now = o._normal(want)[0]
        assert made.series == now
        event = fake.events[made.remote_id]
        if event.recurrence and rng.random() < 0.6 and len(event.occurrences(date(2027, 2, 10))) > len(event.cancelled):
            days = [d for d in event.occurrences(date(2027, 2, 10)) if d not in event.cancelled]
            day = str(rng.choice(days))
            if rng.random() < 0.3:
                fake.person_deletes(event.id, day)
                expect = {"cancelled": True}
            else:
                fake.person_edits(event.id, day, subject="Person")
                expect = {**now.overrides.get(day, {}), "title": "Person"}
            c = o.changes(token)
            assert c.items[0].series == replace(now, overrides={**now.overrides, day: expect})
            token = c.token
            made = c.items[0]
    assert len(fake.live()) == 1


# -- what the stress test found


def test_a_known_copy_does_not_make_ours_a_copy(fake):
    """The first event is deleted and its copy stays. Ours, made again with the key, is younger than the copy."""
    o = link(fake)
    made = o.create("e1", WEEKLY)
    copy = fake.person_copies(made.remote_id)
    token = o.changes(None).token
    fake.person_deletes(made.remote_id)
    token = o.changes(token).token
    fake.time += 60
    new = o.create("e1", WEEKLY)
    for again in (link(fake), link(fake)):
        c = again.changes(token)
        token = c.token
        assert {r.remote_id: r.key for r in c.items} in ({new.remote_id: "e1"}, {})
        assert again.get(new.remote_id).key == "e1"
        assert again.get(copy.id).key is None
        assert again.create("e1", WEEKLY).remote_id == new.remote_id
        assert len(fake.live()) == 2
        fake.person_edits(new.remote_id, subject="Seen")


SKIPPED = [
    ("2027-03-28T02:30", "2027-03-28T03:30"),
    ("2027-03-28T02:15", "2027-03-28T02:45"),
    ("2027-03-28T01:30", "2027-03-28T02:30"),
]


@pytest.mark.parametrize(("start", "end"), SKIPPED)
@pytest.mark.parametrize("ours", [True, False])
def test_a_series_that_starts_or_ends_in_a_skipped_hour(fake, start, end, ours):
    """In Oslo 28 March 2027 has no 02:30. Outlook gives the first date's time, which is an hour later."""
    zone = "W. Europe Standard Time"
    rule = {"type": "weekly", "interval": 1, "daysOfWeek": ["sunday"]}
    s = replace(WEEKLY, start=start, end=end, overrides={"2027-04-04": {"title": "Away"}})
    o = link(fake)
    if ours:
        i = o.create("e1", s).remote_id
    else:
        i = fake.person_makes(
            subject=WEEKLY.title,
            start={"dateTime": f"{start}:00", "timeZone": zone},
            end={"dateTime": f"{end}:00", "timeZone": zone},
            recurrence={"pattern": rule, "range": {"type": "noEnd", "startDate": start[:10]}},
        ).id
        fake.person_edits(i, "2027-04-04", subject="Away")
    for r in (o.get(i), link(fake).changes(None).items[0]):
        assert (r.series.start, r.series.end, r.series.tz) == (start, end, OSLO)
        assert r.series.overrides == {"2027-04-04": {"title": "Away"}}
    n = len(fake.log)
    o.update(r, r.series)
    if ours:
        assert len(fake.log) == n
    # Somebody puts it at the time it seemed to have
    late = {"dateTime": "2027-03-28T03:30:00", "timeZone": zone}
    fake.person_edits(i, start=late, end={**late, "dateTime": "2027-03-28T04:30:00"})
    assert (o.get(i).series.start, o.get(i).series.end) == ("2027-03-28T03:30", "2027-03-28T04:30")


@pytest.mark.parametrize(("start", "end"), SKIPPED)
@pytest.mark.parametrize("own", [{"title": "Away"}, {"start": "2027-04-04T12:00", "end": "2027-04-04T13:00"}, OFF])
@pytest.mark.parametrize("ours", [True, False])
def test_the_only_date_that_tells_the_time_is_changed(fake, start, end, own, ours):
    """The first date shows an hour that nobody said. With the other date changed nothing else tells what they said."""
    zone = "W. Europe Standard Time"
    rule = {"type": "weekly", "interval": 1, "daysOfWeek": ["sunday"]}
    i = fake.person_makes(
        subject="Football",
        start={"dateTime": f"{start}:00", "timeZone": zone},
        end={"dateTime": f"{end}:00", "timeZone": zone},
        recurrence={"pattern": rule, "range": {"type": "numbered", "startDate": start[:10], "numberOfOccurrences": 2}},
    ).id
    o = link(fake)
    r = o.get(i)
    if ours:
        got = o.update(r, replace(r.series, overrides={"2027-04-04": own}))
        assert got.series.overrides == {"2027-04-04": own}
    elif "title" in own:
        fake.person_edits(i, "2027-04-04", subject="Away")
    else:
        return  # then it is as Outlook shows it: nobody knows better
    for r in (o.get(i), link(fake).get(i)):
        assert (r.series.start, r.series.end, r.series.overrides) == (start, end, {"2027-04-04": own})
    r = o.update(r, r.series)  # said once, not again and again
    fake.requests.clear()
    assert o.update(r, r.series).series == r.series
    assert {m for m, _ in fake.requests} == {"GET"}


@pytest.mark.parametrize("made", ["here", "here, and changed", "there"])
def test_a_date_of_its_own_has_the_time_that_the_clocks_skip(fake, made):
    """Of a series at 03:15 on the night without a 02:15: on that date 02:15 would look the same."""
    o = link(fake)
    own = {"2027-04-04": {"start": "2027-04-04T02:15", "end": "2027-04-04T03:15"}}
    s = Series("Swim", "2027-03-28T03:15", "2027-03-28T04:15", False, "Europe/Oslo", rrule="FREQ=WEEKLY;COUNT=2")
    if made == "there":
        w = "W. Europe Standard Time"
        i = fake.person_makes(
            subject="Swim",
            start={"dateTime": f"{s.start}:00", "timeZone": w},
            end={"dateTime": f"{s.end}:00", "timeZone": w},
            recurrence={
                "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["sunday"]},
                "range": {"type": "numbered", "startDate": s.start[:10], "numberOfOccurrences": 2},
            },
        ).id
        r = o.get(i)
    else:
        r = o.create("e1", replace(s, overrides=own) if made == "here" else s)
    if made != "here":
        r = o.update(r, replace(r.series, overrides=own))
    for x in (o.get(r.remote_id), link(fake).get(r.remote_id)):
        assert (x.series.start, x.series.end, x.series.overrides) == (s.start, s.end, own)


def test_a_date_of_its_own_that_ends_an_hour_too_early_in_the_spring(fake):
    """02:00-11:00 on the other dates, which is 03:00-12:00 on this one. 03:00-11:00 is something else."""
    o = link(fake)
    day, zone = "2027-03-28", "W. Europe Standard Time"
    s = replace(WEEKLY, start="2027-03-14T02:00", end="2027-03-14T11:00", rrule="FREQ=WEEKLY;COUNT=12", overrides={})
    r = o.create("e1", s)
    when = {n: {"dateTime": f"{day}T{h}:00:00", "timeZone": zone} for n, h in (("start", "03"), ("end", 11))}
    fake.person_edits(r.remote_id, day, **when)
    r = o.get(r.remote_id)
    assert (r.series.overrides[day].get("start"), r.series.overrides[day]["end"]) == (f"{day}T03:00", f"{day}T11:00")
    r = o.update(r, s)
    assert r.series == s and o.get(r.remote_id).series == s
    ends = [x.end.hour for x in fake.events[r.remote_id].singles.values()]
    assert ends in ([], [12])


def test_which_edit_is_newer_goes_by_one_clock(fake):
    """Outlook's clock is behind here (fake.skew)."""
    o = link(fake)
    r = o.create("e1", WEEKLY)
    fake.time += 100
    fake.person_edits(r.remote_id, subject="Theirs")
    assert abs(o.get(r.remote_id).updated - fake.time) < 5


def test_a_date_changed_between_two_of_our_requests_is_the_persons(fake):
    """We write the series; before we look again a person gives one date notes of its own."""
    o = link(fake)
    r = o.create("e1", replace(WEEKLY, overrides={}))
    want = replace(r.series, notes="All dates")
    really, there = fake._patch, []

    def patch(e, day, body):
        out = really(e, day, body)
        if not there:
            there.append(1)
            fake.person_edits(r.remote_id, "2027-01-19", body={"contentType": "text", "content": "Only this one"})
        return out

    fake._patch = patch
    with pytest.raises(Changed):
        o.update(r, want)
    assert o.get(r.remote_id).series.overrides["2027-01-19"]["notes"] == "Only this one"


def meddle(fake, o) -> None:
    """A person changes the event between our reading it and our delete, and Outlook does not look at If-Match."""
    fake.if_match, really = False, o._call

    def call(method, path, *a, **kw):
        if method == "DELETE":
            o._call = really
            fake.person_edits(fake.live()[0].id, subject="Changed just now")
        return really(method, path, *a, **kw)

    o._call = call


def test_an_edit_that_our_delete_took_with_it_is_handed_back(fake):
    o = link(fake)
    r = o.create("e1", WEEKLY)
    other = o.create("e2", replace(WEEKLY, title="Other"))
    meddle(fake, o)
    with pytest.raises(Changed) as e:
        o.delete(r)
    assert e.value.gone and e.value.left.series.title == "Changed just now"
    o.delete(other)  # nobody touched this one
    assert not fake.live()


def test_one_date_only_and_in_a_skipped_hour(fake):
    """No other date to ask: then what we wrote."""
    o = link(fake)
    s = replace(WEEKLY, start="2027-03-28T02:30", end="2027-03-28T03:30", rrule="FREQ=WEEKLY;COUNT=1")
    assert o.create("e1", s).series == s


def refusing(fake: OutlookFake, *days: str) -> list[str]:
    """Outlook takes no change of these dates, for a reason of its own. → the dates that were asked for."""
    asked: list[str] = []
    really = fake._apply_single

    def apply(e, day, body):
        if str(day) in days:
            asked.append(str(day))
            raise Oops(400, "ErrorInvalidRequest", "Not this one")
        really(e, day, body)

    fake._apply_single = apply
    return asked


@pytest.mark.parametrize("drops", [True, False])
@pytest.mark.parametrize("before", [{}, {"title": "Away"}])
def test_a_refused_date_is_asked_for_once(fake, drops, before):
    fake.drops_dates = drops
    o = link(fake)
    old = {"2027-01-12": before} if before else {}
    made = o.create("e1", replace(WEEKLY, overrides=old))
    token = o.changes(None).token
    asked = refusing(fake, "2027-01-12")
    dates = {"2027-01-12": {"title": "At home"}, "2027-01-19": {"title": "Match"}}
    want = replace(WEEKLY, start="2027-01-05T18:00", end="2027-01-05T19:30", overrides=dates)
    with pytest.raises(outlook.Refused, match="Not this one"):
        o.update(made, want)
    assert asked == ["2027-01-12"]
    assert dates_there(fake, made.remote_id)["2027-01-19"] == ("2027-01-19T18:00", "Match")  # the others are there
    # It is not reported as done, nor as something a person took away
    there = replace(want, overrides={**old, "2027-01-19": {"title": "Match"}})
    for _ in range(4):
        c = o.changes(token)
        token = c.token
        assert all(r.series == there for r in c.items)
        fake.time += 9 * 3600
    assert o.get(made.remote_id).series == there
    assert "Not this one" in o.fits(want)
    assert asked == ["2027-01-12"]
    # Another change of the event tries again
    want = replace(want, title="Football!")
    assert o.fits(want) is None
    with pytest.raises(outlook.Refused):
        o.update(o.get(made.remote_id), want)
    assert asked == ["2027-01-12"] * 2
    # And taking back what was refused leaves nothing behind
    del fake._apply_single
    want = replace(want, overrides=there.overrides)
    assert o.update(o.get(made.remote_id), want).series == want
    assert link(fake).get(made.remote_id).series == want
    assert dates_there(fake, made.remote_id)["2027-01-12"][1] == (before.get("title") or "Football!")


def test_a_refused_event_is_asked_for_once(fake):
    o = link(fake)

    def refuse(*args):
        raise Oops(400, "ErrorInvalidRequest", "Not this one")

    fake._create = refuse
    with pytest.raises(outlook.Refused):
        o.create("e1", WEEKLY)
    assert "Not this one" in o.fits(WEEKLY)
    assert o.fits(replace(WEEKLY, title="Other")) is None


def test_the_rest_of_a_change_that_was_cut_off_is_refused(fake):
    o = link(fake)
    made = o.create("e1", replace(WEEKLY, overrides={"2027-01-12": {"title": "Away"}}))
    token = o.changes(None).token
    fake.faults.append(Fault("timeout", method="PATCH", path=".2027-"))
    with pytest.raises(ServiceDown):
        o.update(made, replace(made.series, start="2027-01-05T18:00", end="2027-01-05T19:30"))
    asked = refusing(fake, "2027-01-12")
    for _ in range(4):
        c = o.changes(token)
        token = c.token
        assert all(r.series.overrides == {"2027-01-12": {"title": "Away"}} for r in c.items)
    assert asked == ["2027-01-12"]


@pytest.mark.parametrize("readable", [True, False])
def test_what_is_deleted_when_outlook_does_not_filter_by_uid(fake, readable):
    fake.filters_uid, fake.keeps_deleted_readable = False, readable
    o = link(fake)
    made = [o.create(f"e{i}", WEEKLY) for i in range(15)]  # more than a page
    token = o.changes(None).token
    fake.person_deletes(made[0].remote_id)
    fake.person_moves(made[1].remote_id, "cal-2")
    assert [o.get(m.remote_id) is None for m in made] == [True, True, *[False] * 13]
    for m in made[:2]:
        with pytest.raises(Changed) as e:
            o.update(m, replace(WEEKLY, title="Other"))
        assert e.value.gone
    assert {r.remote_id for r in o.changes(token).items if r.deleted} == {m.remote_id for m in made[:2]}
    fake.time += 86401
    c = o.changes(token)
    assert c.full
    assert {r.remote_id for r in c.items} == {m.remote_id for m in made[2:]}


def test_a_list_that_loses_a_row_between_its_pages_is_no_proof(fake):
    """The pages count from the front, so a delete on the way hides one event at the seam."""
    fake.filters_uid = False
    o = link(fake)
    made = [o.create(f"e{i}", WEEKLY) for i in range(12)]
    seen = []

    def delete_on_the_way(method, path):
        if path.endswith("/events"):
            seen.append(path)
            if len(seen) == 3:  # the refused filter, the first page, the second
                fake.person_deletes(made[0].remote_id)

    delete_on_the_way.again = True
    fake.before = delete_on_the_way
    assert o.get(made[10].remote_id) is not None
    assert len(seen) > 3


@pytest.mark.parametrize(
    ("own", "fits"),
    [
        ({"start": "2027-05-10", "end": "2027-05-12"}, False),
        ({"start": "2027-05-10", "end": "2027-05-11"}, True),
        ({"start": "2027-05-09", "end": "2027-05-10"}, False),
    ],
)
def test_an_all_day_date_among_dates_with_a_time(fake, own, fits):
    o = link(fake)
    daily = replace(WEEKLY, start="2027-05-04T03:00", end="2027-05-04T04:30", rrule="FREQ=DAILY")
    made = o.create("e1", daily)
    want = replace(daily, overrides={"2027-05-10": own})
    assert (o.fits(want) is None) is fits
    if fits:
        assert o.update(made, want).series == want


@pytest.mark.parametrize("floats", [True, False])
@pytest.mark.parametrize(
    ("home", "zone"),
    [(OSLO, "Eastern Standard Time"), ("America/Los_Angeles", "Tokyo Standard Time"), (OSLO, "Tokyo Standard Time")],
)
def test_a_time_on_one_date_of_an_all_day_series_of_another_zone(fake, home, zone, floats):
    fake.all_day_floats = floats
    o = link(fake, tz=home)
    e = fake.person_makes(
        subject="School",
        isAllDay=True,
        start={"dateTime": "2027-03-09T00:00:00", "timeZone": zone},
        end={"dateTime": "2027-03-10T00:00:00", "timeZone": zone},
        recurrence={
            "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["tuesday"]},
            "range": {"type": "noEnd", "startDate": "2027-03-09"},
        },
    )
    r = o.get(e.id)
    dates = {
        "2027-03-16": {"start": "2027-03-16T07:00", "end": "2027-03-16T07:30"},
        "2027-03-23": {"start": "2027-03-24", "end": "2027-03-25"},
        "2027-03-30": {"title": "Closed"},
    }
    want = replace(r.series, overrides=dates)
    assert o.update(r, want).series == want
    assert link(fake, tz=home).get(e.id).series == want


@pytest.mark.parametrize("rrule", ["", "FREQ=WEEKLY"])
def test_the_nights_the_clocks_change(fake, rrule):
    o = link(fake)
    r = None
    for i, s in enumerate(nights(rrule)):
        want = canon(s, "Europe/Oslo")
        assert want and moments(want) == moments(s)
        r = o.update(r, outward(want)) if r else o.create("moved", outward(want))
        new = o.create(f"n{i}", outward(want)) if i % 5 == 0 else r
        for x in (r, new):
            assert canon(x.series, "Europe/Oslo") == want
            assert canon(o.get(x.remote_id).series, "Europe/Oslo") == want
        requests = len(fake.requests)
        o.update(r, outward(want))
        assert not any(m != "GET" for m, _ in fake.requests[requests:])


def test_a_create_is_told_before_its_dates_are_written(fake):
    o, told = link(fake), []
    o.made = lambda i, born: told.append((i, born, len(fake.live()), fake.requests[-1][0]))
    made = o.create("e1", WEEKLY)
    assert [t[0] for t in told] == [made.remote_id] and told[0][1] and told[0][3] == "POST"
    assert o.get(made.remote_id).born == told[0][1]


@pytest.mark.parametrize("arrived", [True, False])
def test_each_request_that_makes_an_event_has_a_mark_of_its_own(fake, arrived):
    """The second goes out at once, and it may be the first that made the event."""
    o, marks, told = link(fake), [], []
    o.creates = lambda mark, remote_id: marks.append((mark, sum(r[0] == "POST" for r in fake.requests)))
    o.made = lambda i, born: told.append(born)
    fake.faults = [Fault("timeout", arrived, method="POST", path="events")]
    made = o.create("e1", WEEKLY)
    assert len({m for m, _ in marks}) == len(marks) == 2 and marks[0][1] < marks[1][1]
    assert told == [""]  # we cannot say, so it is read
    assert made.mark == made.born == marks[0 if arrived else 1][0] and made.series == WEEKLY
    assert len(fake.live()) == 1


@pytest.mark.parametrize("looks", [True, False])
def test_a_change_of_an_event_that_was_just_deleted_is_not_taken_for_done(fake, looks):
    """A person deletes it between our reading and our change. Outlook changes the one in Deleted Items, too."""
    o = link(fake)
    made = o.create("e1", WEEKLY)
    fake.if_match, real = looks, o._call

    def call(method, *args, **kwargs):
        if method == "PATCH" and fake.live():
            fake.person_deletes(made.remote_id)
        return real(method, *args, **kwargs)

    o._call = call
    with pytest.raises(Changed) as e:
        o.update(made, replace(WEEKLY, title="Changed here"))
    assert e.value.gone or o.get(made.remote_id) is None


@pytest.mark.parametrize("follows", [True, False])
def test_a_date_changed_while_a_cancelled_one_is_brought_back(fake, follows):
    """The series is made anew for that. What a person says of a date in that moment is not written over."""
    fake.master_follows = follows
    o = link(fake)
    s = replace(WEEKLY, overrides={"2027-01-12": {"cancelled": True}, "2027-01-26": {"title": "Cup"}})
    made, real = o.create("e1", s), o._call

    def call(method, path, *args, **kwargs):
        out = real(method, path, *args, **kwargs)
        if method == "PATCH" and (kwargs.get("body") or {}).get("recurrence"):
            o._call = real
            fake.person_edits(made.remote_id, "2027-01-19", subject="Just now")
        return out

    o._call = call
    want = replace(WEEKLY, overrides={"2027-01-26": {"title": "Cup"}})
    with pytest.raises(Changed):
        o.update(o.get(made.remote_id), want)
    now = o.get(made.remote_id)
    assert now.series.overrides == {"2027-01-19": {"title": "Just now"}, "2027-01-26": {"title": "Cup"}}
    assert o.update(now, now.series).series == now.series


def test_a_copy_of_a_copy_is_no_event_of_ours(fake):
    """Not in the list, and not when the key is looked for: the first one is long gone."""
    o = link(fake)
    made = o.create("e1", WEEKLY)
    copy = fake.person_copies(made.remote_id)
    token = o.changes(None).token
    fake.person_deletes(made.remote_id)
    token = o.changes(token).token
    fake.time += 60
    second = fake.person_copies(copy.id)
    o = link(fake)
    c = o.changes(token)
    assert {r.remote_id: (r.key, r.born) for r in c.items} == {second.id: (None, "")}
    third = fake.person_copies(second.id)
    assert o.create("e1", WEEKLY).remote_id not in (copy.id, second.id, third.id)


def test_two_that_we_made_are_both_ours(fake):
    o = link(fake)
    first = o.create("e1", WEEKLY)
    o.changes(None)
    fake.events[first.remote_id].calendar = "deleted"
    second = o.create("e1", WEEKLY)
    fake.events[first.remote_id].calendar = "cal-main"
    got = {r.remote_id: (r.key, r.born) for r in o.changes(None).items}
    assert {k for k, _ in got.values()} == {"e1"} and len({b for _, b in got.values()}) == 2 and second.remote_id in got


def test_a_copy_that_we_first_see_when_the_first_one_is_gone(fake):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    token = o.changes(None).token
    copy = fake.person_copies(made.remote_id)
    fake.person_deletes(made.remote_id)
    got = {r.remote_id: r.key for r in link(fake).changes(token).items if not r.deleted}
    assert got == {copy.id: None}


@pytest.mark.parametrize(("kind", "undone"), [("429", True), ("503", True), ("timeout", False)])
def test_whether_a_delete_may_have_been_done(fake, kind, undone):
    o = link(fake)
    made = o.create("e1", WEEKLY)
    fake.faults = [Fault(kind, method="DELETE")] * 9
    with pytest.raises(ServiceDown) as e:
        o.delete(made)
    assert e.value.undone == undone


def test_a_delete_is_told_of_after_all_that_is_read_first(fake):
    o = link(fake)
    made, told = o.create("e1", WEEKLY), []
    o.deletes = lambda: told.append(fake.requests[-1][0])
    before = len(fake.requests)
    o.delete(made)
    assert [r[0] for r in fake.requests[before:]].index("DELETE") == 1 and told == ["GET"]


@pytest.mark.parametrize("takes_it", [True, False])
@pytest.mark.parametrize("made", ["with it", "after"])
def test_a_date_that_outlook_shows_like_that_anyway_keeps_its_times(fake, monkeypatch, made, takes_it):
    """02:00-03:00 every week: in the night that skips 02:00 Outlook shows 03:00-03:00, and we mean 03:00-04:00. Who
    says 03:00-03:00 for that date has said something, though Outlook has it already. Nobody has written down whether it
    takes that for a change."""
    o, day = link(fake), "2027-03-28"
    patch = fake._patch

    def no_change(e, d, body):
        same = d and d not in e.singles and body.keys() == {"start", "end", "isAllDay"}
        if not (same and body["start"]["dateTime"][11:16] == body["end"]["dateTime"][11:16] == "03:00"):
            patch(e, d, body)

    if not takes_it:
        monkeypatch.setattr(fake, "_patch", no_change)
    plain = replace(WEEKLY, start="2027-03-14T02:00", end="2027-03-14T03:00", rrule="FREQ=WEEKLY", overrides={})
    own = {day: {"start": f"{day}T03:00", "end": f"{day}T03:00"}}
    assert plain.tz == OSLO
    if made == "with it":
        i = o.create("e1", replace(plain, overrides=own)).remote_id
    else:
        i = o.create("e1", plain).remote_id
        assert eq(o.update(o.get(i), replace(plain, overrides=own)).series, replace(plain, overrides=own))
    assert eq(link(fake).get(i).series, replace(plain, overrides=own))
    assert [str(d) for d in fake.events[i].singles] == ([day] if takes_it else [])
    # It stays when the rest is changed, here or by a person there
    new = replace(plain, title="New", overrides=own)
    assert eq(o.update(o.get(i), new).series, new)
    fake.person_edits(i, subject="Theirs")
    assert eq(o.get(i).series, replace(new, title="Theirs"))
    # and goes when it is taken away, or when a person gives the date other times
    assert eq(o.update(o.get(i), plain).series, plain)
    assert eq(link(fake).get(i).series, plain)
    o.update(o.get(i), replace(plain, overrides=own))
    later = {day: {"start": f"{day}T03:00", "end": f"{day}T05:00"}}
    assert eq(o.update(o.get(i), replace(plain, overrides=later)).series, replace(plain, overrides=later))
    # Other times for all dates, by a person: what was said of this one was about the old ones
    o.update(o.get(i), replace(plain, overrides=own))
    zone = "W. Europe Standard Time"
    fake.person_edits(
        i,
        start={"dateTime": "2027-03-14T10:00:00", "timeZone": zone},
        end={"dateTime": "2027-03-14T11:00:00", "timeZone": zone},
    )
    assert o.get(i).series.overrides == {}


@pytest.mark.parametrize("filters", [True, False])
@pytest.mark.parametrize("who", ["ours", "a person's"])
def test_one_left_half_done_is_deleted_before_the_rest_is_done(fake, who, filters):
    """It is read once more to do the rest. Outlook still answers, from Deleted Items: that is not an event."""
    o = link(fake)
    o._filters = filters
    token = o.changes(None).token
    made = o.create("e1", replace(WEEKLY, overrides=OWN))
    fake.faults = [Fault("503", method="DELETE")]
    with pytest.raises(ServiceDown):
        o.update(made, CUTS["time"](made.series))
    fake.faults = [Fault("503", method="DELETE") for _ in range(9)]
    token = o.changes(token).token
    assert _unpack(token)["half"] == [made.remote_id]
    fake.faults = []
    o.delete(o.get(made.remote_id)) if who == "ours" else fake.person_deletes(made.remote_id)
    for _ in range(2):
        changes = o.changes(token)
        assert all(r.deleted for r in changes.items)
        token = changes.token
    assert _unpack(token)["half"] == []


def test_one_deleted_after_the_list_and_before_it_is_read(fake):
    o = link(fake)
    token = o.changes(None).token
    i = o.create("e1", replace(WEEKLY, overrides=OWN)).remote_id
    read = o._read

    def first_deleted(event):
        o._read = read
        fake.person_deletes(event)
        return read(event)

    o._read = first_deleted
    assert [(r.remote_id, r.deleted) for r in o.changes(token).items] == [(i, True)]


@pytest.mark.parametrize("if_match", [True, False])
@pytest.mark.parametrize("change", ["a date", "the title", "delete"])
@pytest.mark.parametrize(
    ("start", "end"),
    [*SKIPPED, ("2027-03-28T03:30", "2027-03-28T04:30"), ("2027-03-28T02:00", "2027-03-28T03:00")],
)
def test_moved_while_we_ask_for_the_other_dates(fake, start, end, change, if_match):
    """Their time of day is that of the series only if they are of the version that we have read. Else a person's move
    of the series would look like ours, and be undone."""
    s = replace(WEEKLY, start=start, end=end, overrides={})
    made = link(fake).create("e1", s)
    fake.if_match = if_match
    o, zone = link(fake), "W. Europe Standard Time"
    ask = o._day_of

    def moved_first(series, day):
        o._day_of = ask
        fake.person_edits(
            made.remote_id,
            start={"dateTime": "2027-03-28T07:00:00", "timeZone": zone},
            end={"dateTime": "2027-03-28T08:00:00", "timeZone": zone},
        )
        return ask(series, day)

    o._day_of = moved_first
    new = replace(s, title="New") if change == "the title" else replace(s, overrides={"2027-04-04": {"title": "Away"}})
    if change == "delete":
        r = o.get(made.remote_id)
        assert (r.series.start, r.series.end) == (start, end)
        with pytest.raises(Changed):
            o.delete(r)
    else:
        with contextlib.suppress(Changed):  # or the answer says so
            assert o.update(made, new).series.start == "2027-03-28T07:00"
    assert o._day_of == ask
    now = link(fake).get(made.remote_id).series
    assert (now.start, now.end) == ("2027-03-28T07:00", "2027-03-28T08:00")


@pytest.mark.parametrize("shown", [True, False])
def test_a_version_that_any_answer_has_shown_since_holds_a_write_back(fake: OutlookFake, shown: bool) -> None:
    """An Outlook that does not look at If-Match, and a person who moves the event after we read it. Any list that we
    ask for before we write shows its new version."""
    fake.if_match = False
    o = link(fake)
    made = o.create("e1", Series(title="Dinner", start="2027-01-05T17:00", end="2027-01-05T18:00", tz=OSLO))
    really = o._write

    def write(raw, series):
        fake.person_edits(made.remote_id, subject="Theirs")
        if shown:
            o._list({"$select": "id"})
        return really(raw, series)

    o._write = write
    if shown:
        with pytest.raises(outlook.Changed):
            o.update(made, replace(made.series, title="Ours"))
    else:  # no answer had it: nothing can tell (docs/family-outlook.md)
        o.update(made, replace(made.series, title="Ours"))
    o._write = really
    now = o.get(made.remote_id)
    assert now.series.title == ("Theirs" if shown else "Ours")
    assert o.update(now, replace(now.series, title="Later")).series.title == "Later"


@pytest.mark.parametrize("filters", [True, False])
def test_the_event_is_read_last_before_it_is_written(fake, filters):
    """What somebody does between our last look and our write may be lost."""
    fake.filters_uid = filters
    o = link(fake)
    made = o.create("e1", WEEKLY)
    o.changes(None)
    asked, call = [], o._call
    o._call = lambda method, path, *a, **k: (asked.append((method, path)), call(method, path, *a, **k))[1]
    o.update(made, replace(made.series, title="Other"))
    first = next(i for i, (method, _) in enumerate(asked) if method == "PATCH")
    assert asked[first - 1] == ("GET", f"/me/events/{quote(made.remote_id, safe='')}")
    old = replace(o.get(made.remote_id), raw=None)  # as an older version has kept it
    o.update(old, replace(made.series, title="Third"))
    assert o.get(made.remote_id).series.title == "Third"
