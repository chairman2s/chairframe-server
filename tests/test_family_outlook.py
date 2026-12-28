"""The Outlook adapter against tests/family_fakes/outlook_fake.py. No real account was used: what the fake assumes about
Microsoft's service, beyond its documentation, is listed in docs/family-outlook.md."""

from __future__ import annotations

import itertools
import random
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from family_fakes.outlook_fake import Fault, OutlookFake

from chairframe.family import outlook, recur
from chairframe.family.model import Changed, Denied, Series, ServiceDown
from chairframe.family.outlook import OutlookCalendar, Tokens, login_poll, login_start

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
    """Then Outlook has forgotten the dates for them, as it always does, and that is what we report."""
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
    assert (s.start, s.overrides) == ("2027-01-05T08:00", {})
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
    assert abs(r.updated - (fake.time + fake.skew)) < 60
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
    assert r.raw == {"read_only": "", "meeting": True}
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
