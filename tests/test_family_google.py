"""The Google adapter against tests/family_fakes/google_fake.py. Nothing here has met the real service."""

import base64
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from family_fakes.google_fake import FakeGoogle

from chairframe.family import google as g
from chairframe.family.model import Changed, Denied, Series, ServiceDown
from chairframe.family.series import canon, outward

MODES = ("reported", "kept", "moved")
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
    return g.GoogleCalendar(
        tokens or Token(), calendar, client=httpx.Client(transport=fake.transport()), sleep=lambda _: None
    )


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
