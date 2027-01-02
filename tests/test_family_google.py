"""The Google adapter against tests/family_fakes/google_fake.py. Nothing here has met the real service."""

import base64
import contextlib
import hashlib
import itertools
import json
import os
import random
import re
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
from family_fakes.google_fake import FakeGoogle
from family_fakes.moves import DATES, MOVES, NEW_YORK, OFF, OSLO, TOKYO, daily

from chairframe.family import google as g
from chairframe.family import recur
from chairframe.family import series as canonical
from chairframe.family.model import Changed, Denied, Series, ServiceDown
from chairframe.family.series import canon, outward

MODES = ("reported", "kept", "moved", "local")
STAMPS = ("earlier", "equal", "later")
MOVED_BY = [(m, "earlier") for m in MODES] + [("moved", "equal")] + [(m, "later") for m in MODES if m != "kept"]
ROUNDS = int(os.environ.get("ROUNDS", 4))


class Token:
    def __init__(self, token="access-0", new="access-0"):
        self.token, self.new, self.stale = token, new, []

    def access(self, stale=""):
        if stale:
            self.stale.append(stale)
            self.token = self.new
        return self.token


def link(fake, calendar="primary", tokens=None):
    client = httpx.Client(transport=fake.transport())
    cal = g.GoogleCalendar(tokens or Token(), calendar, client=client, sleep=lambda _: None)
    cal.server_clock.now = lambda: fake.clock()
    return cal


@pytest.fixture(params=MODES)
def fake(request):
    return FakeGoogle(rewrites=request.param)


@pytest.fixture
def one():
    return FakeGoogle()


def event(title="Football", start="2027-01-05T17:00", end="2027-01-05T18:30", rrule="", **more):
    all_day = len(start) == 10
    return Series(title, start, end, all_day, "" if all_day else more.pop("tz", "Europe/Oslo"), rrule=rrule, **more)


def weekly(**more):
    return event(rrule="FREQ=WEEKLY;COUNT=8", **more)


def same(a, b):
    assert canon(a, "Europe/Oslo") == canon(b, "Europe/Oslo")
    return True


def eq(a, b):
    return canon(a, "Europe/Oslo") == canon(b, "Europe/Oslo")


def shown(s, first="2026-01-01", last="2029-01-01"):
    """What a person is to see of a Series, worked out without the adapter: daily and weekly rules, UNTIL and COUNT."""
    s = canon(s, "Europe/Oslo")
    start, end = datetime.fromisoformat(s.start), datetime.fromisoformat(s.end)
    rule = dict(p.split("=") for p in s.rrule.split(";")) if s.rrule else {}
    step = {"DAILY": 1, "WEEKLY": 7}.get(rule.get("FREQ", ""), 0) * int(rule.get("INTERVAL", 1))
    show = (lambda t: t.date().isoformat()) if s.all_day else (lambda t: t.isoformat(timespec="minutes"))
    out = []
    for n in range(int(rule.get("COUNT", 2000)) if rule else 1):
        at = start + timedelta(days=n * step)
        if f"{at:%Y%m%d}" > rule.get("UNTIL", "9"):
            break
        o = s.overrides.get(at.date().isoformat(), {})
        if not o.get("cancelled"):
            when = o.get("start", show(at)), o.get("end", show(at + (end - start)))
            out.append((*when, *(o.get(f, getattr(s, f)) for f in ("title", "location", "notes"))))
    return sorted(x for x in out if first <= x[0] < last)


def see(fake):
    return [(*x[:4], g.notes_from_google(x[4])) for x in fake.shown("2026-01-01", "2029-01-01")]


# -- one event ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "s",
    [
        event(),
        event(location="Hall 2", notes="Bring:\n- shoes\n- a ball < 5 & <b>water</b> &amp; fruit"),
        event(start="2027-01-05", end="2027-01-08"),
        event(tz="America/New_York"),
        event(start="2027-03-27T23:00", end="2027-03-28T04:00"),
        weekly(),
        event(rrule="FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;UNTIL=20270301"),
        event(start="2027-02-28", end="2027-03-01", rrule="FREQ=YEARLY"),
        event(rrule="FREQ=MONTHLY;BYDAY=1TU"),
        weekly(overrides={"2027-01-12": {"cancelled": True}, "2027-01-19": {"title": "Cup", "notes": "Early"}}),
        weekly(overrides={"2027-01-12": {"start": "2027-01-13T10:00", "end": "2027-01-13T11:00"}}),
        weekly(overrides={"2027-01-12": {"start": "2027-01-13", "end": "2027-01-14"}}),
        event(
            start="2027-01-05",
            end="2027-01-06",
            rrule="FREQ=WEEKLY",
            overrides={
                "2027-01-12": {"start": "2027-01-12T10:00", "end": "2027-01-12T11:00"},
                "2027-01-19": {"start": "2027-01-20", "end": "2027-01-22"},
            },
        ),
    ],
)
def test_what_is_written_is_read_back(fake, s):
    cal = link(fake)
    made = cal.create("e1", s)
    assert same(made.series, s)
    assert made.key == "e1" and made.uid.endswith("@google.com") and made.updated == 0
    assert same(cal.get(made.remote_id).series, s)
    everything = cal.changes(None)
    assert everything.full and [r.etag for r in everything.items] == [made.etag]
    assert same(everything.items[0].series, s)
    json.dumps(made.raw)


def test_ids_are_what_google_allows():
    for key in ("e1", "wall-3f2a@x.y:z_" * 7):
        assert re.fullmatch(r"[0-9a-v]{5,1024}", g.event_id(key))
    assert len({g.event_id("e1"), g.event_id("e1", 1), g.event_id("e2")}) == 3


def test_a_create_whose_answer_was_lost_finds_itself(fake):
    cal = link(fake)
    s = weekly(overrides={"2027-01-12": {"cancelled": True}})
    fake.fail("timeout_after")
    with pytest.raises(ServiceDown):
        cal.create("e1", s)
    made = link(fake).create("e1", s)
    assert same(made.series, s) and see(fake) == shown(s)
    assert len(cal.changes(None).items) == 1


@pytest.mark.parametrize("theirs", [False, True])
def test_only_what_a_person_gave_a_date_that_the_series_lost_is_told(one, theirs):
    """We had put a date back as its series was; then somebody renames the series and lets it end before that date."""
    said = []
    cal = link(one)
    cal.found = lambda remote_id, dates, zone, when: said.append(dates)
    zone = {"timeZone": OSLO}
    texts = {"summary": "Old title", "location": "", "description": ""}
    at = {"start": {"dateTime": "2027-01-19T17:00:00+01:00", **zone}, "end": {"dateTime": "2027-01-19T18:00:00+01:00"}}
    stray = {"id": "s_20270119T160000Z", "originalStartTime": at["start"], **texts, **at}
    first = {
        "start": {"dateTime": "2027-01-05T17:00:00+01:00", **zone},
        "end": {"dateTime": "2027-01-05T18:00:00+01:00"},
    }
    rule = ["RRULE:FREQ=WEEKLY;UNTIL=20270112T225959Z"]
    group = g._Group({"id": "s", **texts, "summary": "New title", **first, "recurrence": rule}, {}, OSLO)
    stray["extendedProperties"] = {"private": {g._WROTE: group.print(group._content(stray))}}
    if theirs:
        stray["summary"] = "Their title"
    cal._tell(group, {"at": 1, "known": []}, stray)
    assert said == ([{"2027-01-19": {"title": "Their title"}}] if theirs else [])


@pytest.mark.parametrize("stamps", ["earlier", "equal", "later"])
def test_a_date_keeps_its_title_when_its_series_gets_another_zone(stamps):
    """We wrote the date as its series was. The series was renamed since, and the date has the old title for its own.
    Then somebody names another zone with the same hours, and Google writes the date together with its series."""
    fake = FakeGoogle(stamps=stamps, rewrites="moved")
    cal = link(fake)
    made = cal.create("e1", weekly(overrides={"2027-01-12": {"title": "Cup"}}))
    cal.update(made, weekly())
    i = made.remote_id
    fake.person.edit(i, summary="Handball")
    own = {"2027-01-12": {"title": "Football"}}
    assert cal.get(i).series.overrides == own
    zone = {"timeZone": "America/New_York"}
    when = {"start": "2027-01-05T11:00:00", "end": "2027-01-05T12:30:00"}
    fake.person.edit(i, **{n: {"dateTime": at, **zone} for n, at in when.items()})
    there = link(fake).get(i).series
    assert (there.tz, there.start, there.overrides) == ("America/New_York", "2027-01-05T11:00", own)


def test_a_deleted_key_gets_a_new_id(one):
    cal = link(one)
    ids = set()
    for _ in range(3):
        made = cal.create("e1", event())
        assert made.key == "e1"
        ids.add(made.remote_id)
        cal.delete(made)
        assert cal.get(made.remote_id) is None
        cal.delete(made)
    assert len(ids) == 3


def test_an_id_that_was_used_is_told_before_another_is_tried(one):
    cal = link(one)
    first = cal.create("e1", event()).remote_id
    one.person.delete(first)
    told = []
    again = link(one)
    again.used = lambda i: told.append((i, sum(m == "POST" for m, _ in one.requests)))
    posts = sum(m == "POST" for m, _ in one.requests)
    made = again.create("e1", event())
    assert told == [(first, posts + 1)] and made.remote_id != first


def test_google_says_what_nobody_touched(one):
    cal = link(one)
    made = cal.create("e1", weekly())
    i = made.remote_id
    assert made.untouched and cal.get(i).untouched
    one.clock = lambda: 2_000_000_000.0
    was = dict(one.person.cal.events[i])
    one.person.delete(i)
    one._store(one.person.cal, was)  # put back
    assert not cal.get(i).untouched


def test_what_we_finish_ourselves_is_untouched_still(one):
    cal = link(one)
    writes = iter(range(9))
    one.fault = lambda method, _: "timeout_before" if method in ("PATCH", "PUT") and next(writes) == 0 else None
    with pytest.raises(ServiceDown):
        cal.create("e1", BEFORE)
    one.fault = None
    real, one.clock = one.clock, lambda: real() + 500
    (now,) = link(one).changes(None).items
    assert same(now.series, BEFORE) and now.untouched


def test_a_copy_does_not_carry_the_key(one):
    cal = link(one)
    made = cal.create("e1", weekly())
    rest = one.person.edit_following(made.remote_id, "2027-01-26", summary="Handball")
    items = {r.remote_id: r for r in cal.changes(None).items}
    assert items[made.remote_id].key == "e1" and items[rest].key is None
    assert items[rest].uid != items[made.remote_id].uid
    assert [x[0][:10] for x in shown(items[made.remote_id].series)] == ["2027-01-05", "2027-01-12", "2027-01-19"]
    assert items[rest].series.title == "Handball" and items[rest].series.start == "2027-01-26T17:00"


def test_only_changed_fields_are_sent(one):
    cal = link(one)
    guests = [{"email": "a@example.com"}]
    more = {"attendees": guests, "colorId": "5", "reminders": {"useDefault": False, "overrides": []}}
    rich = "<b>Bring</b><br>shoes &amp; <a href='https://x.example/'>this</a>"
    i = one.person.add("Party", "2027-01-05T17:00", "2027-01-05T18:00", description=rich, transparency="opaque", **more)
    r = cal.get(i)
    assert r.series.notes == "Bring\nshoes & this (https://x.example/)"
    s = r.series
    s.title = "Big party"
    r = cal.update(r, s)
    e = one.person.cal.events[i]
    assert e["summary"] == "Big party" and e["description"] == rich and e["transparency"] == "opaque"
    assert {k: e[k] for k in more} == more
    s.start, s.end, s.all_day, s.tz = "2027-01-06", "2027-01-07", True, ""
    assert same(cal.update(r, s).series, s)
    writes = len(one.requests)
    cal.update(cal.get(i), s)
    assert {m for m, _ in one.requests[writes:]} == {"GET"}


@pytest.mark.parametrize(
    "text", ["a &lt; b", "x<br>y", "<b>", "1 < 2 > 0", "Tom & Jerry", "&nbsp;", "<3 you", "a\n\nb"]
)
def test_notes_survive(text):
    assert g.notes_from_google(g.notes_for_google(text)) == text


def test_an_old_etag_is_told(fake):
    cal = link(fake)
    single, series = cal.create("e1", event()), cal.create("e2", weekly())
    fake.person.edit(single.remote_id, summary="Theirs")
    fake.person.delete_date(series.remote_id, "2027-01-19")
    for r in (single, series):
        with pytest.raises(Changed) as e:
            cal.update(r, event("Ours"))
        assert not e.value.gone
        with pytest.raises(Changed):
            cal.delete(r)
        fake.person.delete(r.remote_id)
        now = cal.get(r.remote_id)
        assert now is None
    with pytest.raises(Changed) as e:
        cal.update(series, weekly(title="Ours"))
    assert e.value.gone


# -- news --------------------------------------------------------------------------------------------------------------


def test_news(fake):
    cal = link(fake)
    fake.page = 2
    a, b = cal.create("a", event()), cal.create("b", weekly())
    seen = cal.changes(None)
    assert seen.full
    assert cal.changes(seen.token).items == []
    fake.person.edit_date(b.remote_id, "2027-01-19", summary="Cup", location="Away")  # comes without its master
    fake.person.delete(a.remote_id)
    new = fake.person.add("Dentist", "2027-02-01T09:00", "2027-02-01T09:30", tz="Europe/London")
    news = cal.changes(seen.token)
    got = {r.remote_id: r for r in news.items}
    assert not news.full and set(got) == {a.remote_id, b.remote_id, new}
    assert got[a.remote_id].deleted and got[a.remote_id].series is None
    assert got[b.remote_id].series.overrides == {"2027-01-19": {"title": "Cup", "location": "Away"}}
    assert got[b.remote_id].updated > 0 and got[b.remote_id].etag == cal.get(b.remote_id).etag
    assert got[new].series.tz == "Europe/London" and got[new].series.start == "2027-02-01T09:00"
    fake.person.delete_date(b.remote_id, "2027-01-26")
    assert cal.changes(news.token).items[0].series.overrides["2027-01-26"] == {"cancelled": True}
    assert cal.changes(None).items


def test_an_expired_token_reads_everything(one):
    cal = link(one)
    cal.create("a", event())
    token = cal.changes(None).token
    one.expire_tokens()
    again = cal.changes(token)
    assert again.full and len(again.items) == 1
    assert cal.changes("nonsense").full


def test_a_list_that_is_cut_off_is_not_the_end(one):
    cal = link(one)
    for i in range(5):
        cal.create(f"e{i}", event())
    one.page = 2
    one.fail("")
    one.fail("503")
    with pytest.raises(ServiceDown):
        cal.changes(None)
    for body in ("<html>Log in to Hotel Wi-Fi</html>", "{}", '{"kind": "calendar#events", "items": []}'):
        client = httpx.Client(transport=httpx.MockTransport(lambda _, body=body: httpx.Response(200, text=body)))
        with pytest.raises(ServiceDown):
            g.GoogleCalendar(Token(), "primary", client=client).changes(None)


def test_a_moved_series_in_google(one):
    """As people report it: single-date changes are undone, and what Google leaves behind is no cancelled date."""
    cal = link(one)
    s = weekly(overrides={"2027-01-12": {"cancelled": True}, "2027-01-19": {"title": "Cup"}})
    made = cal.create("e1", s)
    token = cal.changes(None).token
    one.person.drag(made.remote_id, 60)
    news = cal.changes(token).items
    assert len(news) == 1
    assert same(news[0].series, weekly(start="2027-01-05T18:00", end="2027-01-05T19:30"))
    assert news[0].updated > 0


def by_day(s):
    return {d: o.get("title") or ("gone" if o.get("cancelled") else "") for d, o in s.overrides.items()}


@pytest.mark.parametrize("lost", ["", "timeout_before", "timeout_after"])
@pytest.mark.parametrize("known", [True, False])
def test_a_series_moved_in_google_keeps_its_changed_dates(known, lost):
    """Where Google leaves them at their old time, each beside the occurrence it stood for."""
    one = FakeGoogle(rewrites="kept")
    cal = link(one)
    made = cal.create("e1", weekly())
    token = cal.changes(None).token
    one.person.edit_date(made.remote_id, "2027-01-12", summary="Cup", start="2027-01-12T10:00", end="2027-01-12T11:00")
    if known:
        token = cal.changes(token).token
    one.clock = lambda: 2_000_000_000.0
    one.person.drag(made.remote_id, 60)
    one.clock = lambda: 2_000_001_000.0
    meant = weekly(
        start="2027-01-05T18:00",
        end="2027-01-05T19:30",
        overrides={"2027-01-12": {"title": "Cup", "start": "2027-01-12T10:00", "end": "2027-01-12T11:00"}},
    )
    for n in range(6) if lost else ():  # the writes that put it right, cut off anywhere
        writes = iter(range(100))
        one.fault = lambda method, _, n=n, writes=writes: lost if method == "PATCH" and next(writes) == n else None
        with contextlib.suppress(ServiceDown):
            link(one).get(made.remote_id)
        one.fault = None
    (now,) = cal.changes(token).items
    assert same(now.series, meant) and see(one) == shown(meant)
    assert now.updated == pytest.approx(2_000_000_000, abs=5), "when the person did it, not we"
    assert now.etag == cal.get(made.remote_id).etag
    requests = len([m for m, _ in one.requests if m != "GET"])
    assert same(link(one).changes(None).items[0].series, meant)
    assert len([m for m, _ in one.requests if m != "GET"]) == requests, "put right once"
    assert same(cal.update(now, weekly(title="Handball")).series, weekly(title="Handball"))


def test_changed_dates_when_a_series_moves_to_other_dates():
    """As in the hub: they stay with their date, and one whose date the series no longer has is not shown."""
    one = FakeGoogle(rewrites="kept")
    cal = link(one)
    made = cal.create("e1", event(rrule="FREQ=DAILY;COUNT=20"))
    one.person.edit_date(made.remote_id, "2027-01-06", summary="Early")
    one.person.edit_date(made.remote_id, "2027-01-15", summary="Late")
    one.person.edit(made.remote_id, start="2027-01-12", end="2027-01-13")
    now = cal.get(made.remote_id)
    assert by_day(now.series) == {"2027-01-15": "Late"} and see(one) == shown(now.series)


def test_a_date_changed_again_after_the_series_moved():
    one = FakeGoogle(rewrites="kept")
    cal = link(one)
    made = cal.create("e1", weekly())
    one.person.edit_date(made.remote_id, "2027-01-12", summary="Before")
    one.person.drag(made.remote_id, 60)
    new = next(x for x in one._instances(one.person.cal, one.person.cal.events[made.remote_id])
               if x["originalStartTime"]["dateTime"].startswith("2027-01-12T17"))  # fmt: skip
    one.patch(one.person.cal, new, {"summary": "After"})
    now = cal.get(made.remote_id)
    assert by_day(now.series) == {"2027-01-12": "After"} and see(one) == shown(now.series)


def test_a_moved_series_that_may_not_be_put_right():
    one = FakeGoogle(rewrites="kept")
    cal = link(one)
    made = cal.create("e1", weekly())
    one.person.edit_date(made.remote_id, "2027-01-12", summary="Cup")
    one.person.drag(made.remote_id, 60)
    one.person.cal.role = "reader"
    before = len(one.requests)
    now = link(one).get(made.remote_id)
    assert by_day(now.series) == {"2027-01-12": "Cup"}
    assert all(m == "GET" for m, _ in one.requests[before:])


@pytest.mark.parametrize("how", ["get", "changes", "create", "update", "delete"])
def test_deleted_between_two_requests(one, how, monkeypatch):
    cal = link(one)
    s = weekly(overrides={"2027-01-12": {"title": "Cup"}})
    made = cal.create("e1", s)
    token = cal.changes(None).token
    one.person.edit(made.remote_id, location="Hall")
    if how in ("update", "delete"):
        made = cal.get(made.remote_id)
    real, done = cal._list, []

    def listed(params, path=""):
        if "iCalUID" in params and not done:
            done.append(1)
            one.person.delete(made.remote_id)
        return real(params, path)

    monkeypatch.setattr(cal, "_list", listed)
    if how == "get":
        assert cal.get(made.remote_id) is None
    elif how == "changes":
        assert [r.deleted for r in cal.changes(token).items] == [True]
    elif how == "create":  # deleted since: made again, as when it had been deleted before
        again = cal.create("e1", s)
        assert not again.deleted and same(again.series, s) and again.remote_id != made.remote_id
    elif how == "update":
        with pytest.raises(Changed) as e:
            cal.update(made, weekly(title="Handball"))
        assert e.value.gone
    else:
        cal.delete(made)
    assert done


def test_restored_while_it_is_made_again(one):
    cal = link(one)
    made = cal.create("e1", event())
    was = dict(one.person.cal.events[made.remote_id])
    one.person.delete(made.remote_id)
    posts = iter(range(9))

    def fault(method, _):
        if method == "POST" and next(posts) == 1:
            one._store(one.person.cal, was)

    one.fault = fault
    assert cal.create("e1", event()).remote_id == made.remote_id
    assert len(see(one)) == 1


@pytest.mark.parametrize("after", range(6))
def test_deleted_while_it_is_put_right(after):
    one = FakeGoogle(rewrites="kept")
    cal = link(one)
    made = cal.create("e1", weekly())
    one.person.edit_date(made.remote_id, "2027-01-12", summary="Cup")
    one.person.drag(made.remote_id, 60)
    left = [after]

    def fault(method, path):
        left[0] -= 1
        if left[0] == 0:
            one.person.delete(made.remote_id)

    one.fault = fault
    now = cal.get(made.remote_id)
    assert now is None or (after == 0 and not now.deleted)


def test_a_calendar_taken_away_is_not_a_deleted_event(one):
    cal = link(one)
    made = cal.create("e1", weekly())
    del one.calendars["primary"]
    with pytest.raises(Denied):
        cal.create("e2", event())
    with pytest.raises(Denied):
        cal._regroup(made.raw["event"], {})


GAP, TWICE = "2027-03-28", "2027-10-31"  # in Oslo 02:00-03:00 does not exist, and exists two times


@pytest.mark.parametrize(
    ("s", "start", "end"),
    [
        (event(start=f"{GAP}T02:15", end=f"{GAP}T03:30"), "01:15", "02:30"),
        (event(start=f"{GAP}T01:15", end=f"{GAP}T02:30"), "00:15", "01:30"),
        (event(start=f"{TWICE}T02:15", end=f"{TWICE}T02:45"), "00:15", "00:45"),
        (event(start=f"{TWICE}T01:15", end=f"{TWICE}T03:15"), "23:15", "02:15"),
        (weekly(start=f"{GAP}T02:15", end=f"{GAP}T03:30"), "01:15", "02:30"),
        (weekly(start="2027-03-27T23:00", end=f"{GAP}T02:00"), "22:00", "01:00"),
    ],
)
def test_the_night_the_clocks_change(fake, s, start, end):
    """What is sent names its offset, so Google has nothing to guess; what Google holds is what we say it holds."""
    cal = link(fake)
    made = cal.create("e1", s)
    raw = made.raw["event"]
    assert [datetime.fromisoformat(raw[x]["dateTime"]).astimezone(UTC).strftime("%H:%M") for x in ("start", "end")] == [
        start,
        end,
    ]
    assert see(fake) == [(*canonical.on_the_clock(*x[:2], "Europe/Oslo")[:2], *x[2:]) for x in shown(made.series)]
    assert same(cal.changes(None).items[0].series, made.series)
    writes = len([m for m, _ in fake.requests if m != "GET"])
    assert cal.update(made, made.series).etag == made.etag
    assert len([m for m, _ in fake.requests if m != "GET"]) == writes


@pytest.mark.parametrize("day", [GAP, TWICE])
def test_a_date_on_the_night_the_clocks_change(fake, day):
    cal = link(fake)
    s = event(start="2027-03-07T02:15", end="2027-03-07T02:45", rrule="FREQ=WEEKLY;COUNT=40")
    made = cal.create("e1", s)
    s.overrides = {day: {"title": "Night"}}
    made = cal.update(made, s)
    assert same(made.series, s) and same(cal.get(made.remote_id).series, s)
    s.overrides = {day: {"cancelled": True}}
    made = cal.update(made, s)
    assert same(made.series, s) and len(see(fake)) == 39


@pytest.mark.parametrize("hours", [("02:30", "03:15"), ("01:30", "02:30"), ("02:00", "02:45")])
@pytest.mark.parametrize(
    "rrule",
    ["FREQ=DAILY", "FREQ=DAILY;INTERVAL=3;COUNT=9", "FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,SU;WKST=SU",
     "FREQ=WEEKLY;COUNT=5", "FREQ=WEEKLY;UNTIL=20270501", "FREQ=MONTHLY;COUNT=4", "FREQ=MONTHLY;INTERVAL=2;BYDAY=-1SU",
     "FREQ=YEARLY", "FREQ=YEARLY;INTERVAL=2;BYMONTH=3;BYDAY=-1SU"],
)  # fmt: skip
def test_a_series_that_begins_at_a_skipped_time(fake, rrule, hours):
    """Its first time is an hour later, and only that one: 02:30 on every other date."""
    cal = link(fake)

    def right(remote, want):
        assert same(remote.series, want) and same(cal.get(remote.remote_id).series, want)
        shown = fake.shown("2027-03-01", "2031-01-01")
        days = recur.dates(want, date(2027, 3, 1), date(2031, 1, 1))
        assert [x[0][:10] for x in shown] == [d.isoformat() for d in days]
        for x, d in zip(shown, days, strict=True):
            assert (
                x[:2]
                == canonical.on_the_clock(*canonical.on_date(want.start, want.end, d.isoformat()), "Europe/Oslo")[:2]
            )

    s = event(start=f"{GAP}T{hours[0]}", end=f"{GAP}T{hours[1]}", rrule=rrule)
    made = cal.create("e1", s)
    right(made, s)
    writes = len([m for m, _ in fake.requests if m != "GET"])
    assert cal.update(made, s).etag == made.etag
    assert len([m for m, _ in fake.requests if m != "GET"]) == writes
    made = cal.update(made, replace(s, title="Later"))
    right(made, replace(s, title="Later"))
    other = event(start=f"{GAP}T10:00", end=f"{GAP}T11:00", rrule=rrule)
    made = cal.update(made, other)
    right(made, other)
    made = cal.update(made, s)
    right(made, s)
    s.overrides = {GAP: {"cancelled": True}, "2027-04-11": {"title": "Eleven"}}
    assert same(cal.update(made, s).series, s)
    s.overrides = {}
    right(cal.update(cal.get(made.remote_id), s), s)


def test_moved_to_a_skipped_time_with_a_date_of_its_own_an_hour_earlier(fake):
    """The old changed date was at 01:00: that is not the 02:00 that the clocks skip, and it would show twice."""
    cal = link(fake)
    s = event(start=f"{GAP}T01:00", end=f"{GAP}T01:30", rrule="FREQ=WEEKLY;COUNT=5")
    made = cal.create("e1", s)
    s.overrides = {GAP: {"title": "Night", "end": f"{GAP}T03:00", "start": f"{GAP}T01:00"}}
    made = cal.update(made, s)
    s = replace(s, start=f"{GAP}T02:00", end=f"{GAP}T02:30")
    made = cal.update(made, s)
    s = replace(s, overrides={})
    made = cal.update(made, s)
    assert same(made.series, s) and same(cal.get(made.remote_id).series, s)
    assert [x[0] for x in fake.shown("2027-03-01", "2027-04-05")] == [f"{GAP}T03:00", "2027-04-04T02:00"]


def test_the_date_left_out_before_a_skipped_time_is_put_back(fake):
    """Then Google shows it, and so do we."""
    cal = link(fake)
    s = event(start=f"{GAP}T02:00", end=f"{GAP}T02:15", rrule="FREQ=MONTHLY;INTERVAL=2;BYDAY=-1SU;COUNT=3")
    made = cal.create("e1", s)
    raw = fake.calendars["primary"].events[made.remote_id]
    fake.person.edit(made.remote_id, recurrence=[x for x in raw["recurrence"] if not x.startswith("EXDATE")])
    assert cal.get(made.remote_id).series.start == "2027-03-27T02:00"


def test_a_first_date_that_is_not_on_the_rule(fake):
    cal = link(fake)
    s = event(start="2028-01-01T07:30", end="2028-01-01T08:00", rrule="FREQ=MONTHLY;INTERVAL=2;BYDAY=-1FR;COUNT=2")
    made = cal.create("e1", s)
    s.overrides = {"2028-01-01": {"title": "First"}}
    assert same(cal.update(made, s).series, s) and same(cal.get(made.remote_id).series, s)
    assert [x[0][:10] for x in fake.shown("2028-01-01", "2029-01-01")] == ["2028-01-01", "2028-01-28"]


def test_a_series_that_was_moved_past_its_end(fake):
    cal = link(fake)
    made = cal.create("e1", event(rrule="FREQ=MONTHLY;UNTIL=20270601"))
    s = event(start="2028-02-29T18:30", end="2028-02-29T20:00", rrule="FREQ=MONTHLY;UNTIL=20270601")
    s.overrides = {"2028-02-29": {"title": "Last"}}
    made = cal.update(made, s)
    assert by_day(made.series) == {"2028-02-29": "Last"}
    assert [x[:3] for x in see(fake)] == [("2028-02-29T18:30", "2028-02-29T20:00", "Last")]


@pytest.mark.parametrize("second", [["start", "end"], ["end"]])
def test_the_second_time_in_the_repeated_hour(one, second):
    i = one.person.add("Night train", f"{TWICE}T00:30", f"{TWICE}T04:00")
    start = "02:30:00+01:00" if "start" in second else "02:30:00+02:00"
    one.patch(one.person.cal, one.person.cal.events[i],
              {"start": {"dateTime": f"{TWICE}T{start}"}, "end": {"dateTime": f"{TWICE}T02:45:00+01:00"}})  # fmt: skip
    cal = link(one)
    now = cal.get(i)
    s = now.series
    assert (s.start, s.end, s.second, s.tz) == (f"{TWICE}T02:30", f"{TWICE}T02:45", second, "Europe/Oslo")
    made = cal.create("e2", s)
    assert same(made.series, s) and made.updated == 0
    s.second = []
    again = cal.update(made, s)
    assert same(again.series, s) and again.raw["event"]["end"]["dateTime"] == f"{TWICE}T02:45:00+02:00"


@pytest.mark.parametrize("second", [["start", "end"], ["end"], []])
def test_a_date_in_the_repeated_hour(fake, second):
    cal = link(fake)
    s = weekly(start="2027-10-24T17:00", end="2027-10-24T18:00")
    made = cal.create("e1", s)
    s.overrides = {TWICE: {"start": f"{TWICE}T02:15", "end": f"{TWICE}T02:45", "second": second}}
    made = cal.update(made, s)
    s = canon(s, "Europe/Oslo")
    assert made.series == s and cal.get(made.remote_id).series == s
    s.title = "Handball"
    assert cal.update(made, s).series == s


def test_exdate_and_rdate(one):
    cal = link(one)
    lines = ["RRULE:FREQ=WEEKLY;COUNT=8", "EXDATE;TZID=Europe/Oslo:20270112T170000,20270126T170000"]
    i = one.person.add("Choir", "2027-01-05T17:00", "2027-01-05T18:00", recurrence=lines)
    r = cal.get(i)
    assert r.series.overrides == {"2027-01-12": {"cancelled": True}, "2027-01-26": {"cancelled": True}}
    s = r.series
    s.title = "Big choir"
    r = cal.update(r, s)
    assert same(r.series, s) and see(one) == shown(s)
    del s.overrides["2027-01-12"]
    s.start, s.end = "2027-01-05T18:00", "2027-01-05T19:00"
    r = cal.update(r, s)
    assert same(cal.get(i).series, s) and see(one) == shown(s)


def test_exdate_for_another_time_than_the_series_has(one):
    """It leaves out nothing, and would again as soon as the series gets that time."""
    cal = link(one)
    lines = ["RRULE:FREQ=WEEKLY;COUNT=8", "EXDATE;TZID=Europe/Oslo:20270112T020000"]
    i = one.person.add("Choir", "2027-01-05T17:00", "2027-01-05T18:00", recurrence=lines)
    r = cal.get(i)
    s = r.series
    assert not s.overrides
    s.start, s.end = "2027-01-05T02:00", "2027-01-05T03:00"
    r = cal.update(r, s)
    assert same(r.series, s) and same(cal.get(i).series, s) and see(one) == shown(s)


def test_events_that_are_not_ours_to_change(one):
    cal = link(one)
    p = one.person
    ids = [
        p.add("Ida's birthday", "2027-01-05", "2027-01-06", eventType="birthday", recurrence=["RRULE:FREQ=YEARLY"]),
        p.add("Flight", "2027-01-05T10:00", "2027-01-05T12:00", eventType="fromGmail"),
        p.add("School play", "2027-01-05T10:00", "2027-01-05T12:00", organizer={"email": "school@example.com"}),
    ]
    p.add("Focus", "2027-01-05T10:00", "2027-01-05T12:00", eventType="focusTime")
    open_one = p.add("Trip", "2027-01-05T10:00", "2027-01-05T12:00", organizer={"email": "x@y.z"}, guestsCanModify=True)
    items = {r.remote_id: r for r in cal.changes(None).items}
    assert set(items) == {*ids, open_one}
    for i in ids:
        assert cal.read_only(items[i]) and items[i].raw["read_only"]
        for write in (lambda r: cal.update(r, event("Ours")), cal.delete):
            with pytest.raises(g.Refused) as e:
                write(items[i])
            assert e.value.read_only
    assert cal.update(items[open_one], event("Ours")).series.title == "Ours"
    assert not {m for m, path in one.requests if m != "GET" and open_one not in path}


def test_a_calendar_to_look_at(one):
    i = one.person.add("Match", "2027-01-05T10:00", "2027-01-05T12:00")
    one.person.cal.role = "reader"
    cal = link(one)
    r = cal.get(i)
    with pytest.raises(g.Refused):
        cal.update(r, event("Ours"))
    with pytest.raises(g.Refused):
        cal.create("e1", event())


def test_an_invitation_to_one_date_of_a_series(one):
    cal = link(one)
    i = one.person.add("Class", "2027-01-05T10:00", "2027-01-05T12:00", recurrence=["RRULE:FREQ=WEEKLY"])
    one.person.edit_date(i, "2027-01-12", summary="Parents' day")
    one.person.edit_date(i, "2027-01-19", summary="Another")
    token = cal.changes(None).token
    one._drop(one.person.cal, i)
    items = cal.changes(None).items
    assert sorted(r.series.title for r in items) == ["Another", "Parents' day"]
    assert len({r.uid for r in items}) == 2 and all(cal.read_only(r) for r in items)
    assert all(cal.get(r.remote_id).etag == r.etag for r in items)
    one._store(one.person.cal, one.person.cal.events[items[0].remote_id])
    assert [r.remote_id for r in cal.changes(token).items] != [] and not cal.changes(token).items[0].deleted


# -- half-written ------------------------------------------------------------------------------------------------------

BEFORE = weekly(
    overrides={
        "2027-01-12": {"cancelled": True},
        "2027-01-19": {"title": "Cup", "location": "Away"},
        "2027-01-26": {"notes": "Late"},
    }
)
AFTER = [
    weekly(title="Handball", location="Hall", overrides=BEFORE.overrides),
    weekly(start="2027-01-05T19:00", end="2027-01-05T20:00", overrides=BEFORE.overrides),
    weekly(title="Handball", overrides={"2027-01-12": {"title": "Final"}, "2027-02-02": {"cancelled": True}}),
    weekly(),
    event("Once"),
    event(start="2027-01-05", end="2027-01-06", rrule="FREQ=WEEKLY", overrides={"2027-01-12": {"cancelled": True}}),
    event(rrule="FREQ=WEEKLY;UNTIL=20270119", overrides={"2027-01-19": {"title": "Last"}}),
    event(tz="Europe/London", rrule="FREQ=DAILY;COUNT=20", overrides={"2027-01-08": {"title": "X"}}),
]


@pytest.mark.parametrize("after", range(len(AFTER)))
@pytest.mark.parametrize("kind", ["timeout_before", "timeout_after"])
def test_cut_off_anywhere(kind, after):
    """Whichever request goes wrong: another reader sees the old event or the new one, never something between."""
    want = AFTER[after]
    for mode in MODES:
        for broken in range(40):
            fake = FakeGoogle(rewrites=mode)
            made = link(fake).create("e1", BEFORE)
            token = link(fake).changes(None).token
            fake.fail("", broken)
            fake.fail(kind)
            try:
                r = link(fake).update(made, want)
                finished = bool(fake._faults)  # by then the request that was to go wrong has not come
                fake._faults.clear()
            except ServiceDown:
                fake._faults.clear()
                finished = False
                news = link(fake).changes(token).items
                r = link(fake).get(made.remote_id)
                assert r.updated == 0, "our own write is not newer than the hub"
                assert all(n.series == r.series and n.etag == r.etag for n in news)
                assert canon(r.series) in (canon(BEFORE), canon(want))
                r = link(fake).update(r, want)
            assert same(r.series, want) and same(link(fake).get(r.remote_id).series, want)
            assert see(fake) == shown(want), (mode, broken)
            assert not any(k.startswith("cfj") for k in g._private(fake.person.cal.events[made.remote_id]))
            if finished:
                break
        else:
            raise AssertionError("never got through")


@pytest.mark.parametrize("own", DATES)
@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize(("mode", "stamps"), MOVED_BY)
def test_a_series_moved_here_keeps_its_dates_where_they_are(stamps, mode, move, own):
    """Whatever Google does with the exceptions, also when it goes by the date in UTC and that is another one now; and
    whichever of our requests goes wrong."""
    tz, at, to_tz, to = MOVES[move]
    want = daily(to_tz, to, DATES[own])
    some = "side" in own or "both" in own if stamps == "earlier" else own == "both, side by side"
    faults = itertools.product(range(12), ("timeout_before", "timeout_after")) if some else ()
    for broken, kind in ((99, ""), *faults):
        fake = FakeGoogle(rewrites=mode, stamps=stamps)
        made = link(fake).create("e1", daily(tz, at, DATES[own]))
        fake.fail("", broken)
        fake.fail(kind or "timeout_before")
        try:
            link(fake).update(made, want)
            finished = bool(fake._faults)
        except ServiceDown:
            finished = False
        fake._faults.clear()
        r = link(fake).get(made.remote_id)
        if not eq(r.series, want):  # the first request did not arrive
            assert same(r.series, made.series)
            r = link(fake).update(r, want)
        assert same(r.series, want) and see(fake) == shown(want), (broken, kind)
        if finished and kind:
            break


DAYS_TOO = {  # moved to another weekday as well: start and end before, after, and both zones
    "all day Monday to Tuesday night": ("2027-05-31", "2027-06-01", "", "2027-06-01T00:30", "2027-06-01T02:00", OSLO),
    "Tuesday night to all day Monday": ("2027-06-01T00:30", "2027-06-01T02:00", OSLO, "2027-05-31", "2027-06-01", ""),
    "Monday evening to Tuesday morning": (
        *("2027-05-31T21:30", "2027-05-31T22:00", NEW_YORK),
        *("2027-06-01T06:15", "2027-06-01T07:00", NEW_YORK),
    ),
    "Tuesday night to Monday noon": (
        *("2027-06-01T00:30", "2027-06-01T02:00", OSLO),
        *("2027-05-31T12:00", "2027-05-31T13:00", OSLO),
    ),
}


@pytest.mark.parametrize("more", [{}, {"title": "Cup"}])
@pytest.mark.parametrize("every", [1, 2])
@pytest.mark.parametrize("move", DAYS_TOO)
@pytest.mark.parametrize(("mode", "stamps"), MOVED_BY)
def test_a_series_moved_to_another_weekday_loses_its_dates(stamps, mode, move, every, more):
    """None of its old dates is one of the new series. In UTC they can be the same day all the same."""
    start, end, tz, *new = DAYS_TOO[move]
    one = date.fromisoformat(start[:10])
    dates = {(one + timedelta(days=14)).isoformat(): OFF, (one + timedelta(days=28)).isoformat(): OFF}
    dates |= {(one + timedelta(days=42)).isoformat(): more} if more else {}
    old = Series("Football", start, end, not tz, tz, rrule="FREQ=WEEKLY;COUNT=20", overrides=dates)
    want = Series("Football", *new[:2], not new[2], new[2], rrule=f"FREQ=WEEKLY;INTERVAL={every};COUNT=10")
    for broken, kind in ((99, ""), *itertools.product(range(12), ("timeout_before", "timeout_after"))):
        fake = FakeGoogle(rewrites=mode, stamps=stamps)
        made = link(fake).create("e1", old)
        fake.fail("", broken)
        fake.fail(kind or "timeout_before")
        with contextlib.suppress(ServiceDown):
            link(fake).update(made, want)
        fake._faults.clear()
        r = link(fake).get(made.remote_id)
        if not eq(r.series, want):
            assert same(r.series, made.series)
            r = link(fake).update(r, want)
        assert same(r.series, want) and see(fake) == shown(want), (broken, kind)


@pytest.mark.parametrize(("mode", "stamps"), MOVED_BY)
def test_the_old_time_of_a_date_is_the_new_time_of_the_next(stamps, mode):
    """23:00 in Oslo is 06:00 the day after in Tokyo."""
    dates = {"2027-07-01": OFF} | {f"2027-{d}": {"title": "Final"} for d in ("06-04", "06-28", "07-13")}
    rule = "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TU,TH"
    old = event(start="2027-06-04T23:00", end="2027-06-04T23:30", rrule=rule, overrides=dates)
    want = event(start="2027-06-04T06:00", end="2027-06-04T06:30", tz=TOKYO, rrule=rule, overrides=dates)
    fake = FakeGoogle(rewrites=mode, stamps=stamps)
    made = link(fake).create("e1", old)
    assert eq(link(fake).update(made, want).series, want)


def lands(day, move):
    """Where Google puts the exception of a date when it goes by the date in UTC."""
    tz, at, to_tz, to = MOVES[move]
    utc = [
        datetime.fromisoformat("2027-06-02" + t).replace(tzinfo=ZoneInfo(z)).astimezone(UTC).day if t else 2
        for z, t in ((tz, at), (to_tz, to))
    ]
    return (date.fromisoformat(day) + timedelta(days=utc[0] - utc[1])).isoformat()


def either(mode, move, own, day):
    """Whether what is cancelled then fits with a Google that went by the date in the zone, and as well with one that
    went by that in UTC."""
    if mode not in ("moved", "local") or lands(day, move) == day or any(o != OFF for o in own.values()):
        return False
    outside = {"2027-05-28", "2027-05-29", "2027-06-19", "2027-06-20"}
    by_utc = {lands(d, move) for d in own} - outside
    shown = {lands(d, move) if mode == "moved" else d for d in (*own, day)} - outside
    return (mode == "moved" or len(by_utc) == len(own)) and own.keys() | by_utc <= shown


def unclear(mode, move, own, day):
    """What we end up with where nothing that Google says tells what happened, None: it does tell."""
    if (mode == "kept" and own.keys() == {day}) or either(mode, move, own, day):
        return own  # cancelled by a person, or brought there by Google: a date is never deleted on a guess
    return None


def may_be_kept(stamps, mode, move, own, day, early):
    """Whether it was the person who cancelled what is cancelled now, or Google that put it on the date beside its own,
    shows only by the time: by an exception that Google took along, has not been touched since, and is not later than
    the series. With none, no date is cancelled."""
    if mode == "local" and not early:
        return stamps == "later" and either(mode, move, own, day)
    if lands(day, move) == day or mode in ("kept", "local"):
        return False
    pattern = {(date(2027, 5, 30) + timedelta(days=n)).isoformat() for n in range(20)}
    if mode == "reported":  # with one left behind at its old time, or one missing where it would be, it took none along
        return all(o == OFF for o in own.values()) and {lands(d, move) for d in own} & pattern <= {day}
    took = {lands(d, move) for d in (*own, *([day] if early else []))} & pattern - (set() if early else {day})
    return stamps == "later" or not took


@pytest.mark.parametrize("own", DATES)
@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize(("mode", "stamps"), MOVED_BY)
def test_a_date_that_a_person_cancels_while_we_move_the_series(stamps, mode, move, own):
    """Right before our change of the series arrives, or right after. Google itself brings back what was cancelled
    before in "reported", and tells nobody."""
    tz, at, to_tz, to = MOVES[move]
    want = daily(to_tz, to, DATES[own])
    for day, early in itertools.product(("2027-06-01", "2027-06-02", "2027-06-03", "2027-06-04"), (True, False)):
        if DATES[own].get(day) == OFF or (early and mode == "reported"):
            continue
        fake = FakeGoogle(rewrites=mode, stamps=stamps)
        cal = link(fake)
        made = cal.create("e1", daily(tz, at, DATES[own]))
        real, done = cal._call, []

        def call(method, path, *args, **kwargs):
            first = method == "PATCH" and not done  # noqa: B023
            if first:
                done.append(1)  # noqa: B023
            if first and early:  # noqa: B023
                fake.person.delete_date(made.remote_id, day)  # noqa: B023
            out = real(method, path, *args, **kwargs)  # noqa: B023
            if first and not early:  # noqa: B023
                try:
                    fake.person.delete_date(made.remote_id, day)  # noqa: B023
                except KeyError:  # not there to be cancelled: Google has put another one's there
                    done.append(2)  # noqa: B023
            return out

        cal._call = call
        with contextlib.suppress(Changed):
            cal.update(made, want)
        there = link(fake).get(made.remote_id).series
        meant = replace(want, overrides={**want.overrides, day: OFF}) if len(done) == 1 else want
        if early and (known := unclear(mode, move, DATES[own], day)) is not None:
            meant = replace(want, overrides=known)
        kept = may_be_kept(stamps, mode, move, DATES[own], day, early) and eq(there, want)
        assert kept or eq(there, meant), (day, early, there.overrides)


@pytest.mark.parametrize("how", ["cancel", "title"])
@pytest.mark.parametrize("own", ["cancelled", "changed", "both", "both, the other way", "three"])
@pytest.mark.parametrize("move", ["New York, back", "Oslo, on", "Oslo to all day"])
@pytest.mark.parametrize("stamps", STAMPS)
def test_a_person_before_our_move_and_then_we_are_cut_off(stamps, move, own, how):
    """Where the exceptions went is found out before the first of them is written, and holds from then on: wherever it
    stops, it ends as it does when nothing goes wrong."""
    tz, at, to_tz, to = MOVES[move]
    want, day = daily(to_tz, to, DATES[own]), "2027-06-09"
    for mode in ("moved", "local"):
        ends = []
        for broken, kind in ((99, ""), *itertools.product(range(1, 14), ("timeout_before", "timeout_after"))):
            fake = FakeGoogle(rewrites=mode, stamps=stamps)
            made = link(fake).create("e1", daily(tz, at, DATES[own]))
            n = len(fake.requests)

            def fault(method, _, fake=fake, n=n, broken=broken, kind=kind, i=made.remote_id, done=[]):  # noqa: B006
                if method == "PATCH" and n not in done:
                    done.append(n)
                    if how == "cancel":
                        fake.person.delete_date(i, day)
                    else:
                        fake.person.edit_date(i, day, summary="Theirs")
                return kind if broken < 99 and len(fake.requests) - n > broken else None

            fake.fault = fault
            with contextlib.suppress(ServiceDown, Changed):
                link(fake).update(made, want)
            fake.fault = None
            there = link(fake).get(made.remote_id).series
            if there.start != want.start:
                continue  # ours did not arrive
            ends.append((there.overrides, broken, kind))
        assert len(ends) > 10
        for end, broken, kind in ends:
            assert end == ends[0][0], (mode, broken, kind)
        theirs = OFF if how == "cancel" else {"title": "Theirs"}
        if mode == "local" or how == "title" or (stamps != "later"):
            assert {d: _bare(o) for d, o in ends[0][0].items()} == {**DATES[own], day: theirs}, mode


@pytest.mark.parametrize("own", ["changed", "both"])
@pytest.mark.parametrize("move", ["New York, back", "Oslo, on"])
@pytest.mark.parametrize("stamps", STAMPS)
def test_a_person_before_our_move_and_once_more_when_we_are_cut_off(stamps, move, own):
    """Their first edit is written into the journal. It must not come back over the second."""
    tz, at, to_tz, to = MOVES[move]
    want, day = daily(to_tz, to, DATES[own]), "2027-06-09"
    seen = 0
    for broken in range(1, 14):
        fake = FakeGoogle(rewrites="moved", stamps=stamps)
        made = link(fake).create("e1", daily(tz, at, DATES[own]))
        n = len(fake.requests)

        def fault(method, _, fake=fake, n=n, broken=broken, i=made.remote_id, done=[]):  # noqa: B006
            if method == "PATCH" and n not in done:
                done.append(n)
                fake.person.edit_date(i, day, summary="Theirs")
            return "timeout_before" if len(fake.requests) - n > broken else None

        fake.fault = fault
        with contextlib.suppress(ServiceDown, Changed):
            link(fake).update(made, want)
        fake.fault = None
        master = fake.person.cal.events[made.remote_id]
        journal = g._Group(master, {}, OSLO).journal()
        if not journal or not journal.get("since"):
            continue
        try:
            fake.person.edit_date(made.remote_id, day, summary="Once more")
        except KeyError:  # not there yet: the cancelled one beside it has gone there
            continue
        seen += 1
        there = link(fake).get(made.remote_id).series
        assert {d: _bare(o) for d, o in there.overrides.items()} == {**DATES[own], day: {"title": "Once more"}}, broken
    assert seen


@pytest.mark.parametrize("own", DATES)
@pytest.mark.parametrize(("mode", "stamps"), MOVED_BY)
def test_the_same_moment_on_another_date(mode, stamps, own):
    """23:00 in Oslo is 06:00 in Tokyo on the date after: by the moment, each exception fits the next date."""
    old = daily(OSLO, "T23:00", DATES[own])
    want = daily(TOKYO, "T06:00", DATES[own])
    fake = FakeGoogle(rewrites=mode, stamps=stamps)
    made = link(fake).create("e1", old)
    link(fake).update(made, want)
    assert same(link(fake).get(made.remote_id).series, want)


def _bare(o):
    return {k: v for k, v in o.items() if k not in ("start", "end")}


@pytest.mark.parametrize("stamps", STAMPS)
def test_a_person_cancels_a_date_long_after_we_were_cut_off(stamps):
    """What is later than the series by minutes is not what Google wrote together with it."""
    now = [1_800_000_000.0]
    tz, at, to_tz, to = MOVES["New York, back"]
    for mode, day in itertools.product(MODES, ("2027-06-01", "2027-06-03", "2027-06-04")):
        fake = FakeGoogle(rewrites=mode, stamps=stamps, clock=lambda: now[0])
        made = link(fake).create("e1", daily(tz, at, DATES["cancelled"]))
        done = []

        def fault(method, _, done=done):
            if method == "PATCH" and not done:
                done.append(method)
                return "timeout_after"
            return "timeout_before" if done else None

        fake.fault = fault
        want = daily(to_tz, to, DATES["cancelled"])
        with pytest.raises(ServiceDown):
            link(fake).update(made, want)
        fake.fault = None
        now[0] += 300
        try:
            fake.person.delete_date(made.remote_id, day)
        except KeyError:  # Google has put another one's there
            continue
        there = link(fake).get(made.remote_id).series
        assert there == replace(want, overrides={"2027-06-02": OFF, day: OFF}), (mode, day)


@pytest.mark.parametrize("moves", [False, True])
def test_a_date_cancelled_while_ours_was_half_written(moves):
    """There are cancelled dates from a time when the series was at another hour. That one more is cancelled now is
    a person's doing all the same."""
    for mode, done in itertools.product(MODES, range(1, 7)):
        fake = FakeGoogle(rewrites=mode)
        cal = link(fake)
        made = cal.create("e1", weekly(overrides={"2027-01-12": {"cancelled": True}, "2027-01-26": {"title": "Own"}}))
        made = cal.update(made, weekly(start="2027-01-05T19:00", overrides={"2027-01-26": {"title": "Own"}}))
        made = cal.get(made.remote_id)
        more = {"start": "2027-01-05T18:00"} if moves else {"start": "2027-01-05T19:00", "title": "New"}
        fake.fail("", done)
        fake.fail("timeout_before", 9)
        with contextlib.suppress(ServiceDown):
            cal.update(made, weekly(**more, overrides={"2027-01-26": {"title": "Own"}}))
        fake._faults.clear()
        fake.person.delete_date(made.remote_id, "2027-02-02")
        there = link(fake).get(made.remote_id).series
        assert there.overrides["2027-02-02"] == {"cancelled": True}, (mode, done)
        assert "2027-01-12" not in there.overrides, (mode, done)


@pytest.mark.parametrize("edit", ["title", "delete", "all", "drag"])
def test_a_person_in_the_middle(edit):
    """Somebody changes a date between two of our requests: it is found and not written over."""
    for broken in range(3, 12):
        fake = FakeGoogle()
        cal = link(fake)
        made = cal.create("e1", BEFORE)
        n = len(fake.requests)

        def act(fake=fake, i=made.remote_id):
            if edit == "title":
                fake.person.edit_date(i, "2027-01-19", summary="Theirs")
            elif edit == "delete":
                fake.person.delete_date(i, "2027-01-19")
            elif edit == "all":
                fake.person.edit(i, location="Theirs")
            else:
                fake.person.drag(i, 30)

        def fault(_method, _path, fake=fake, n=n, act=act, broken=broken):
            if len(fake.requests) == n + broken:
                act()
            return None

        fake.fault = fault
        want = weekly(title="Handball", overrides=BEFORE.overrides)
        try:
            r = cal.update(made, want)
        except Changed:
            r = cal.get(made.remote_id)
        fake.fault = None
        if len(fake.requests) < n + broken:
            break
        now = cal.get(made.remote_id)
        assert shown(now.series) == see(fake)
        if edit == "title" and r.series.overrides != want.overrides:
            assert now.series.overrides["2027-01-19"]["title"] == "Theirs" and now.updated > 0
        if edit == "all" and now.updated:
            assert now.series.location == "Theirs"
        r = cal.update(now, want)
        assert same(r.series, want) and see(fake) == shown(want)


def test_a_person_puts_a_date_back_in_a_half_written_event():
    """To just what the series has: that is an edit like any other, and is not written over."""
    fake = FakeGoogle(rewrites="kept")
    cal = link(fake)
    moved = {"start": "2027-01-19T10:00", "end": "2027-01-19T11:00"}
    made = cal.create("e1", weekly(overrides={"2027-01-19": moved}))
    writes = iter(range(9))
    fake.fault = lambda method, _: "timeout_before" if method == "PATCH" and next(writes) > 0 else None
    with pytest.raises(ServiceDown):
        cal.update(made, weekly(location="Hall", overrides={"2027-01-12": {"title": "Cup"}, "2027-01-19": moved}))
    fake.fault = None
    fake.person.edit_date(
        made.remote_id, "2027-01-19", start="2027-01-19T17:00", end="2027-01-19T18:30", location="Hall"
    )
    now = cal.get(made.remote_id)
    assert by_day(now.series) == {"2027-01-12": "Cup"} and now.updated > 0
    assert see(fake) == shown(now.series)


def test_a_person_changes_a_half_written_event(one):
    cal = link(one)
    made = cal.create("e1", BEFORE)
    one.fail("", 3)
    one.fail("timeout_after")  # the master and one date are written
    with pytest.raises(ServiceDown):
        cal.update(made, AFTER[1])
    assert any("cfj" in p for p in g._private(one.person.cal.events[made.remote_id]))
    one.person.edit_date(made.remote_id, "2027-01-26", summary="Theirs")
    r = cal.get(made.remote_id)
    assert r.updated > 0
    assert r.series.overrides["2027-01-26"]["title"] == "Theirs"
    assert r.series.overrides["2027-01-12"] == {"cancelled": True}
    assert r.series.start == "2027-01-05T19:00"


def test_a_person_gives_a_half_written_series_another_title():
    """Google leaves its dates as they are, and shows the old title there: so do we, cut off or not."""
    fake = FakeGoogle(rewrites="kept")
    cal = link(fake)
    own = {"2027-01-19": {"location": "Away"}}
    made = cal.create("e1", weekly(overrides=own))
    was = made.series.title
    writes = iter(range(9))
    fake.fault = lambda method, _: "timeout_before" if method == "PATCH" and next(writes) > 0 else None
    with pytest.raises(ServiceDown):
        cal.update(made, weekly(notes="New", overrides=own))
    fake.fault = None
    fake.person.edit(made.remote_id, summary="Theirs")
    now = cal.get(made.remote_id)
    assert now.series.title == "Theirs" and now.updated > 0
    assert now.series.overrides == {"2027-01-19": {"location": "Away", "title": was}}
    assert see(fake) == shown(now.series)


def test_lists_that_lag_behind(fake):
    cal = link(fake)
    made = cal.create("e1", BEFORE)
    for want in AFTER[:4]:
        fake.fault = lambda *_: setattr(fake, "lists_lag", random.Random(len(fake.requests)).choice((0, 0, 1)))
        for _ in range(30):
            try:
                made = cal.update(made, want)
                break
            except (Changed, ServiceDown):
                made = cal.get(made.remote_id)
        fake.fault, fake.lists_lag = None, 0
        assert same(cal.get(made.remote_id).series, want) and see(fake) == shown(want)
        made = cal.get(made.remote_id)


def test_an_old_list_after_a_restore(fake):
    """The list still says that it is deleted, or shows a date as it was, when the news is already here."""
    cal = link(fake)
    s = weekly()
    made = cal.create("e1", s)
    was = dict(fake.person.cal.events[made.remote_id])
    fake.person.delete(made.remote_id)
    token = cal.changes(None).token
    fake._store(fake.person.cal, was)
    fake.lists_lag = 1
    assert same(cal.get(made.remote_id).series, s)
    token = cal.changes(token).token
    for do, o in (
        (lambda: fake.person.edit_date(made.remote_id, "2027-01-12", summary="Cup"), {"title": "Cup"}),
        (lambda: fake.person.delete_date(made.remote_id, "2027-01-12"), {"cancelled": True}),
    ):
        do()
        real = fake._list

        def listed(cal_, params, types, real=real, once=[1]):  # noqa: B006
            fake.lists_lag = once.pop() if "iCalUID" in params and once else 0
            return real(cal_, params, types)

        fake._list = listed
        news = cal.changes(token)
        fake._list = real
        token = news.token
        assert same(news.items[0].series, weekly(overrides={"2027-01-12": o}))


def test_the_new_rule_is_not_taken(one, monkeypatch):
    """Reported of a series that was split: 200, and the rule is as it was."""
    cal = link(one)
    made = cal.create("e1", weekly())
    clean = one._clean
    monkeypatch.setattr(one, "_clean", lambda s, d: {k: v for k, v in clean(s, d).items() if k != "recurrence"})
    with pytest.raises(g.Refused):
        cal.update(made, event(rrule="FREQ=DAILY"))


def any_series(r):
    all_day = r.random() < 0.25
    day = date(2027, 3, r.randint(1, 28))
    if all_day:
        start, end = day.isoformat(), (day + timedelta(days=r.randint(1, 3))).isoformat()
    else:
        at = datetime(day.year, day.month, day.day, r.randint(4, 22), r.choice((0, 30)))
        start, end = (t.isoformat(timespec="minutes") for t in (at, at + timedelta(minutes=30 * r.randint(0, 5))))
    rule = r.choice(("", "FREQ=DAILY;COUNT=9", "FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=2;UNTIL=20270501", "FREQ=DAILY"))
    s = event(r.choice("ABC"), start, end, rule, location=r.choice(("", "Hall")), notes=r.choice(("", "1 < 2\n&amp;")))
    if rule:
        for _ in range(r.randint(0, 4)):
            d = (day + timedelta(days=r.randint(0, 20))).isoformat()
            moved = (date.fromisoformat(d) + timedelta(days=r.randint(0, 2))).isoformat()
            when = (
                {"start": moved, "end": (date.fromisoformat(moved) + timedelta(days=1)).isoformat()}
                if all_day
                else {"start": f"{moved}T03:00", "end": f"{moved}T03:30"}
            )
            s.overrides[d] = r.choice(({"cancelled": True}, {"title": "D"}, {"notes": "Own", "location": "Away"}, when))
    return outward(canon(s, "Europe/Oslo"))


@pytest.mark.parametrize("mode", MODES)
def test_random_writes_with_random_faults(mode):
    r = random.Random(mode + os.environ.get("SEED", ""))
    kinds = ("timeout_before", "timeout_after", "429", "403", "503", "502html", "401")
    for _ in range(ROUNDS):
        fake = FakeGoogle(rewrites=mode, page=r.choice((3, 250)))
        cal = link(fake)
        old = any_series(r)
        made = cal.create("e1", old)
        token = cal.changes(None).token
        for _ in range(5):
            want = any_series(r)
            want = r.choice((want, outward(canon(Series(**{**as_dict(old), "title": want.title}), "Europe/Oslo"))))
            if r.random() < 0.3:
                want.overrides = {}
            fake.fault = lambda *_: r.choice(kinds) if r.random() < 0.15 else None
            for _ in range(200):
                try:
                    if made is None:
                        made = cal.get(g.event_id("e1"))
                        assert eq(made.series, old) or eq(made.series, want)
                        assert made.updated == 0
                    made = cal.update(made, want)
                    break
                except (ServiceDown, Changed, Denied):
                    made = None
            fake.fault = None
            assert made and same(made.series, want), "not done"
            assert see(fake) == shown(want)
            news = cal.changes(token)
            token = news.token
            assert all(n.etag == made.etag and same(n.series, want) for n in news.items)
            old = want


def as_dict(s):
    return {f: getattr(s, f) for f in Series.__slots__}


# -- errors ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["429", "403", "503", "timeout_before", "502html"])
def test_try_later(one, kind):
    one.fail(kind)
    with pytest.raises(ServiceDown) as e:
        link(one).changes(None)
    assert (e.value.retry_after is not None) == (kind in ("429", "403"))


def test_a_stale_access_token(one):
    tokens = Token("old", "access-0")
    assert link(one, tokens=tokens).changes(None).full and tokens.stale == ["old"]
    with pytest.raises(Denied):
        link(one, tokens=Token("old", "old")).changes(None)


def test_a_calendar_that_is_gone(one):
    with pytest.raises(Denied):
        link(one, "gone@group.calendar.google.com").changes(None)


def test_what_does_not_fit(one):
    cal = link(one)
    assert cal.fits(event()) is None
    assert "notes" in cal.fits(event(notes="x" * 9000))
    rng = random.Random(1)
    long = {f"2027-{m:02}-{d:02}": {"notes": rng.randbytes(500).hex()} for m in range(1, 13) for d in range(1, 29)}
    much = event(rrule="FREQ=DAILY", overrides=long)
    assert "changed dates" in cal.fits(much)
    with pytest.raises(g.Refused):
        cal.create("e1", much)
    long = {d: {"notes": rng.randbytes(500).hex()} for d in list(long)[4:18]}
    assert same(
        cal.create("e1", event(rrule="FREQ=DAILY", overrides=long)).series, event(rrule="FREQ=DAILY", overrides=long)
    )


# -- logging in --------------------------------------------------------------------------------------------------------

RELAY = Path(__file__).parents[1] / "docs/relay/index.html"


@pytest.fixture
def login(one):
    client = httpx.Client(transport=one.transport())
    return g.GoogleLogin(*one.client, "https://relay.example/connect/", client, one.clock)


def test_login(one, login):
    start = login.login_start("http://192.168.1.20:8000")
    assert "PRIVATE" not in start["url"] and one.client[1] not in start["url"]
    back = one.consent(start["url"])
    tokens = login.login_finish(back)
    with pytest.raises(Denied):
        login.login_finish(back)  # once
    saved = []
    source = g.TokenSource(login, tokens, saved.append)
    assert link(one, tokens=source).changes(None).full and not saved
    one.access_tokens.clear()
    assert link(one, tokens=source).changes(None).full
    assert len(saved) == 1 and saved[0]["refresh_token"] == tokens["refresh_token"]
    [c] = g.calendars(source, httpx.Client(transport=one.transport()))
    assert c["primary"] and c["writable"] and c["name"]
    login.revoke(tokens)
    login.revoke(tokens)
    with pytest.raises(Denied):
        link(one, tokens=source).changes(None)


def test_login_without_a_relay(one):
    login = g.GoogleLogin(*one.client, client=httpx.Client(transport=one.transport()))
    login.relay = ""
    assert login.paste
    start = login.login_start("http://zima.local:8000")
    address = str(httpx.URL(g.PASTE_URI, params=one.consent(start["url"])))
    assert login.login_finish({"url": f" {address}\n"})["refresh_token"]


def test_login_that_fails(one, login):
    url = login.login_start("http://10.0.0.2")["url"]
    for answer in (
        one.consent(url, say_yes=False),
        {},
        {"state": "!", "code": "x"},
        {"state": base64.urlsafe_b64encode(b'{"n": "guess"}').decode(), "code": "x"},
        one.consent(login.login_start("http://10.0.0.2")["url"], scopes={g.LIST_SCOPE}),
        one.consent(login.login_start("http://10.0.0.2")["url"]) | {"iss": "https://evil.example"},
        one.consent(login.login_start("http://10.0.0.2")["url"]) | {"code": "4/other"},
    ):
        with pytest.raises(Denied):
            login.login_finish(answer)
    one.fail("503")
    with pytest.raises(ServiceDown):
        login.refresh({"refresh_token": "refresh-0"})


HOMES = ["http://192.168.1.20:8000", "http://10.1.2.3", "http://172.16.0.9:80", "https://zima.local", "http://zimaos:8080",
         "http://frame.home.arpa:8000", "http://127.0.0.1:8000"]  # fmt: skip
ELSEWHERE = ["http://8.8.8.8", "http://172.32.0.1", "http://192.169.0.1", "https://evil.example", "http://3232235777",
             "http://192.168.1.20@evil.example", "http://192.168.1.20.evil.example", "http://evil.example/.local",
             "http://192.168.1.20:8000/path", "javascript:alert(1)", "http://evil.example#.local", "ftp://10.0.0.1",
             "http://0x08080808", "http://[2001:db8::1]", "", "//evil.example", "http://010.8.8.8",
             "http://evil.example\\.local"]  # fmt: skip


def test_only_homes():
    for a in HOMES:
        assert g.home_address(a + "/").startswith("http")
    for a in ELSEWHERE:
        with pytest.raises(ValueError):
            g.home_address(a)


def test_the_relay_page_is_closed():
    page = RELAY.read_text()
    script = re.search(r"<script>(.*?)</script>", page, re.S)[1]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in page
    assert not re.search(r"""(src|href)=["']?(https?:)?//|url\(|@import|fetch\(|XMLHttp|innerHTML""", page)
    assert g.RETURN_PATH in script


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_where_the_relay_page_sends_people(one, login):
    script = re.search(r"<script>(.*?)</script>", RELAY.read_text(), re.S)[1]
    good = [login.login_start(a)["state"] for a in HOMES]

    def state(**s):
        return base64.urlsafe_b64encode(json.dumps(s).encode()).decode().rstrip("=")

    wrong = [
        state(a=a, s="google", n="x") for a in ELSEWHERE if a != "http://3232235777"
    ]  # a browser reads it as 192.168.1.1
    wrong += [state(a=HOMES[0], s="__proto__", n="x"), state(a=HOMES[0], n="x"), state(a=[HOMES[0]], s="google"), "%%"]
    asked = ["?" + str(httpx.QueryParams({"state": s, "code": "4/a&b", "next": "x"})) for s in good + wrong]
    code = script + f"\nconsole.log(JSON.stringify({json.dumps(asked)}.map(q => (target(q) || {{}}).url || null)))"
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, check=True, text=True).stdout)
    for home, s, url in zip(HOMES, good, out, strict=False):
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == home.replace(":80", "" if home.endswith(":80") else ":80")
        assert parts.path == g.RETURN_PATH and dict(parse_qsl(parts.query)) == {"code": "4/a&b", "state": s}
    assert out[len(good) :] == [None] * len(wrong)


def test_a_create_is_told_before_anything_else_is_asked(one):
    cal, told = link(one), []
    cal.made = lambda i, born: told.append((i, born, one.requests[-1][0]))
    made = cal.create("e1", weekly(overrides={"2027-01-12": {"cancelled": True}}))
    assert told == [(made.remote_id, made.remote_id, "POST")] and made.born == made.remote_id


def test_a_time_on_one_date_of_an_all_day_series_is_by_the_clocks_of_the_home():
    fake = FakeGoogle(tz="America/New_York")
    home = lambda: g.GoogleCalendar(  # noqa: E731
        Token(), "primary", client=httpx.Client(transport=fake.transport()), sleep=lambda _: None, tz="Europe/Oslo"
    )
    own = {"2027-01-12": {"start": "2027-01-12T09:00", "end": "2027-01-12T10:00"}}
    made = home().create("e1", event(start="2027-01-05", end="2027-01-06", rrule="FREQ=WEEKLY", overrides=own))
    assert home().get(made.remote_id).series.overrides == own
    (there,) = (e for e in fake.person.cal.events.values() if e.get("recurringEventId"))
    assert there["start"]["dateTime"].startswith("2027-01-12T09:00:00+01:00")


def test_a_date_renamed_before_we_read_is_kept_and_one_in_the_same_instant_is_not(one):
    """docs/family-google.md, What cannot be done: between our read and our PATCH a new title of one date is lost."""
    cal = link(one)
    made = cal.create("e1", weekly())
    one.person.edit_date(made.remote_id, "2027-01-12", summary="Party")
    now = cal.get(made.remote_id)
    assert now.etag != made.etag and now.series.overrides == {"2027-01-12": {"title": "Party"}}
    with pytest.raises(Changed):
        cal.update(made, replace(made.series, title="Supper"))
    renamed = []

    def just_then(method, _):
        if method == "PATCH" and not renamed:
            renamed.append(1)
            one.person.edit_date(made.remote_id, "2027-01-19", summary="Cinema")

    one.fault = just_then
    cal.update(now, replace(now.series, title="Supper"))
    assert "Cinema" not in {t for _, _, t, _, _ in one.shown("2027-01-01", "2027-02-01")}


@pytest.mark.parametrize(("kind", "undone"), [("429", True), ("503", True), ("timeout_after", False)])
def test_whether_a_delete_may_have_been_done(one, kind, undone):
    cal = link(one)
    made = cal.create("e1", event())
    one.fault = lambda method, _: kind if method == "DELETE" else None
    with pytest.raises(ServiceDown) as e:
        cal.delete(made)
    assert e.value.undone == undone


def test_a_delete_is_told_of_after_all_that_is_read_first(one):
    cal = link(one)
    made, told = cal.create("e1", weekly()), []
    cal.deletes = lambda: told.append(one.requests[-1][0])
    before = len(one.requests)
    cal.delete(made)
    assert [r[0] for r in one.requests[before:]][-1] == "DELETE" and told == ["GET"]


def test_two_splits_at_one_date_are_two_events(one):
    """In the pretend Google; the real one will not write over an event either, whatever id it gives."""
    i = one.person.add("Class", "2027-01-05", "2027-01-06", recurrence=["RRULE:FREQ=WEEKLY"])
    first = one.person.edit_following(i, "2027-01-19", summary="First")
    one.person.edit(i, recurrence=["RRULE:FREQ=WEEKLY"])
    second = one.person.edit_following(i, "2027-01-19", summary="Second")
    assert first != second and one.person.cal.events[first]["summary"] == "First"
