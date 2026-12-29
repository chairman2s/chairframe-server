"""The Apple and CalDAV adapter, against a pretend iCloud and a real Radicale."""

from __future__ import annotations

import importlib.util
import itertools
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from family_fakes.caldav_fake import HOST, PARTITION, PASSWORD, USER, FakeDav, ics
from family_fakes.moves import DATES, MOVES, OFF, daily

from chairframe.family import caldav
from chairframe.family.model import Changed, Denied, Series, ServiceDown
from chairframe.family.series import canon, outward

HOME = "Europe/Oslo"
S = Series(
    "Football",
    "2027-01-05T17:00",
    "2027-01-05T18:30",
    False,
    HOME,
    "Pitch; 2, east",
    "Bring water\nand æøå 🎉",
    "FREQ=WEEKLY;UNTIL=20270330",
    {"2027-01-12": {"cancelled": True}, "2027-01-19": {"start": "2027-01-20T18:00", "end": "2027-01-20T19:30"}},
)


def test_finds_the_calendars_of_an_apple_account() -> None:
    dav = FakeDav()
    dav.read_only.add(dav.make("school", "School"))
    login = dav.login()
    assert [(c.name, c.writable) for c in login.calendars()] == [("Family", True), ("School", False)]
    made = login.make("Family & friends")
    assert made.url.startswith(f"https://{PARTITION}/1234/calendars/")
    assert "Family & friends" in [c.name for c in login.calendars()]


def test_a_wrong_password_is_denied() -> None:
    dav = FakeDav()
    dav.password = "changed"
    with pytest.raises(Denied):
        dav.login().calendars()
    with pytest.raises(Denied):
        dav.service().changes(None)


def test_the_password_goes_to_apples_own_hosts_only() -> None:
    def handle(r: httpx.Request) -> httpx.Response:
        assert r.url.host == HOST
        return httpx.Response(301, headers={"Location": "https://caldav.icloud.com.evil.example/"})

    with pytest.raises(caldav.Refused):
        caldav.Login(USER, PASSWORD, transport=httpx.MockTransport(handle)).calendars()
    assert caldav._near("p52-caldav.icloud.com", "caldav.icloud.com")
    assert not caldav._near("evilicloud.com", "caldav.icloud.com")
    assert not caldav._near("other.co.uk", "example.co.uk")


def test_addresses() -> None:
    assert caldav.check_address("cloud.example.com/dav") == "https://cloud.example.com/dav"
    assert caldav.check_address("http://192.168.1.5:5232") == "http://192.168.1.5:5232/"
    for bad in ("http://cloud.example.com/", "ftp://x/", "https://me:secret@example.com/", ""):
        with pytest.raises(ValueError):
            caldav.check_address(bad)


def test_xml_with_entities_is_refused() -> None:
    for text in (
        '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>',
        '<!DOCTYPE x SYSTEM "file:///etc/passwd"><x/>',
    ):
        for coding in ("utf-8", "utf-16"):
            with pytest.raises(caldav.BadXML):
                caldav.parse_xml(text.encode(coding))


@pytest.mark.parametrize("kind", ["icloud", "plain", "no sync", "no ctag"])
def test_a_life_of_an_event(kind: str) -> None:
    dav = FakeDav(icloud=kind == "icloud", sync=kind in ("icloud", "plain"), ctag=kind != "no ctag", page=2)
    a, b = dav.service(), dav.service()
    first = a.changes(None)
    assert first.full and not first.items
    made = a.create("e1", outward(S))
    assert made.key == "e1" and canon(made.series, HOME) == S
    again = a.create("e1", outward(S))
    assert (again.remote_id, again.etag) == (made.remote_id, made.etag) and len(dav.events()) == 1
    news = b.changes(first.token)
    assert not news.full and [r.key for r in news.items] == ["e1"]
    assert canon(news.items[0].series, HOME) == S and news.items[0].etag == made.etag
    assert b.changes(news.token).items == []

    s = Series("Match", S.start, S.end, tz=HOME)
    changed = b.update(news.items[0], s)
    assert canon(changed.series, HOME) == s
    with pytest.raises(Changed) as e:
        a.update(made, s)
    assert not e.value.gone
    with pytest.raises(Changed):
        a.delete(made)
    b.delete(changed)
    b.delete(changed)
    with pytest.raises(Changed):
        b.update(changed, s)
    assert a.get(changed.remote_id) is None
    gone = a.changes(news.token)
    assert [(r.remote_id, r.deleted) for r in gone.items] == [(made.remote_id, True)]


def test_long_lists_come_in_pages_and_old_tokens_read_everything() -> None:
    dav = FakeDav(page=30)
    for i in range(120):
        dav.put(ics(f"UID:u{i}\nSUMMARY:{i}\nDTSTART:20270105T160000Z"))
    dav.put(ics("UID:t").replace("VEVENT", "VTODO"), "task.ics")
    a = dav.service()
    first = a.changes(None)
    assert first.full and {r.uid for r in first.items if r.series} == {f"u{i}" for i in range(120)}
    dav.remove(first.items[0].remote_id)
    dav.expire()
    second = a.changes(first.token)
    assert second.full and len([r for r in second.items if r.series]) == 119


def test_a_cancelled_invitation_is_gone() -> None:
    dav = FakeDav()
    href = dav.put(ics("UID:1\nSTATUS:CANCELLED\nDTSTART:20270105T160000Z"))
    assert dav.service().changes(None).items[0].deleted and dav.service().get(href) is None


def test_what_goes_wrong_has_a_name() -> None:
    dav = FakeDav()
    a = dav.service()
    for fault in ("before", "after", "500", "429"):
        dav.fault = lambda m, p, fault=fault: fault
        with pytest.raises(ServiceDown) as e:
            a.changes(None)
        assert (e.value.retry_after == 7) == (fault == "429")
    dav.fault = lambda m, p: "after" if m == "PUT" else None
    with pytest.raises(ServiceDown):
        a.create("e1", S)
    dav.fault = lambda m, p: None
    assert canon(a.create("e1", S).series, HOME) == S and len(dav.events()) == 1
    dav.read_only.update(dav.calendars)
    with pytest.raises(caldav.Refused, match="only be read"):
        a.create("e2", S)
    dav.calendars.clear()
    with pytest.raises(Denied, match="no longer"):
        a.changes(None)


def test_an_event_moved_to_another_file_name_is_found() -> None:
    dav = FakeDav()
    a = dav.service()
    made = a.create("e1", S)
    dav.remove(made.remote_id)
    href = dav.put(made.raw, "other.ics")
    assert a.create("e1", S).remote_id == href


@pytest.fixture(scope="module")
def radicale(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if importlib.util.find_spec("radicale") is None:
        pytest.skip("Radicale is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    folder: Path = tmp_path_factory.mktemp("radicale")
    (folder / "users").write_text(f"{USER}:{PASSWORD}\n")
    args = [
        *(sys.executable, "-m", "radicale", "--config", ""),
        *("--server-hosts", f"127.0.0.1:{port}", "--storage-filesystem-folder", str(folder / "data")),
        *("--auth-type", "htpasswd", "--auth-htpasswd-filename", str(folder / "users")),
        *("--auth-htpasswd-encryption", "plain", "--auth-delay", "0", "--logging-level", "error"),
    ]
    server = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/"
    try:
        for _ in range(200):
            assert server.poll() is None, "Radicale did not start"
            try:
                httpx.get(url, trust_env=False)
                break
            except httpx.HTTPError:
                time.sleep(0.05)
        yield url
    finally:
        server.terminate()
        server.wait(10)


def test_radicale(radicale: str) -> None:
    login = caldav.Login(USER, PASSWORD, radicale)
    made = login.make("Family")
    assert "Family" in [c.name for c in login.calendars()]
    a = caldav.CalDav(made.url, USER, PASSWORD, lambda: HOME)
    b = caldav.CalDav(made.url, USER, PASSWORD, lambda: HOME)
    first = a.changes(None)
    assert first.full and first.token.startswith("s:")
    e = a.create("e1", outward(S))
    assert canon(e.series, HOME) == S
    assert a.create("e1", outward(S)).etag == e.etag
    news = b.changes(first.token)
    assert not news.full and canon(news.items[0].series, HOME) == S
    s = Series("Trip", "2027-03-27", "2027-03-30", True, "", rrule="FREQ=DAILY;INTERVAL=7;COUNT=9")
    s.overrides = {"2027-04-03": {"title": "Home"}, "2027-04-10": {"cancelled": True}}
    changed = b.update(news.items[0], outward(s))
    assert canon(changed.series, HOME) == s
    with pytest.raises(Changed):
        a.update(e, s)
    with pytest.raises(Changed):
        a.delete(e)
    full = a.changes("s:http://radicale.org/ns/sync/" + "0" * 64)
    assert full.full and len(full.items) == 1
    a.delete(changed)
    assert b.get(e.remote_id) is None
    assert [r.deleted for r in b.changes(news.token).items] == [True]
    with pytest.raises(Denied):
        caldav.Login(USER, "wrong", radicale).calendars()


def test_a_create_is_told_before_its_version_is_asked_for() -> None:
    dav = FakeDav(icloud=True)
    cal, told = dav.service(), []
    cal.made = lambda i, born: told.append((i, born, dav.requests[-1][0]))
    asked: list[tuple[str, int]] = []
    cal.creates = lambda mark, path: asked.append((mark, sum(r[0] == "PUT" for r in dav.requests)))
    dav.fault = lambda m, p: "before" if m != "PUT" and dav.events() else None
    with pytest.raises(ServiceDown):
        cal.create("e1", S)
    assert asked[0][1] == 0  # told before it is sent
    (href,) = dav.events()
    ((mark, _),) = asked
    assert told == [(href, mark, "PUT")] and f"X-CHAIRFRAME-MADE:{mark}" in dav.events()[href][1]
    with pytest.raises(ServiceDown):  # 412: it is there, from a create that got no answer
        cal.create("e1", S)
    assert told[1:] == [(href, "", "PUT")] and len(asked) == len({m for m, _ in asked}) == 2
    dav.fault = lambda m, p: None
    remote = cal.get(href)
    assert remote and remote.mark == mark
    assert cal.update(remote, replace(S, title="Changed")).mark == mark  # another write of ours leaves it


def test_the_mark_of_a_create_is_not_on_a_date_of_its_own() -> None:
    cal = FakeDav().service()
    s = Series("Trip", "2027-03-27", "2027-03-28", True, "", rrule="FREQ=DAILY;COUNT=9")
    s.overrides = {"2027-03-29": {"title": "Home"}}
    assert cal.create("e1", s).raw.count("X-CHAIRFRAME-MADE") == 1


def test_an_invalid_file_is_refused() -> None:
    dav = FakeDav()
    cal = dav.service()
    made = cal.create("e1", S)
    r = cal._dav.request("PUT", made.remote_id, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    assert r.status_code == 403 and dav.refused


@pytest.mark.parametrize(("kind", "undone"), [("429", True), ("500", False), ("after", False)])
def test_whether_a_delete_may_have_been_done(kind: str, undone: bool) -> None:
    dav = FakeDav()
    cal = dav.service()
    made = cal.create("e1", S)
    dav.fault = lambda m, p: kind if m == "DELETE" else None
    with pytest.raises(ServiceDown) as e:
        cal.delete(made)
    assert e.value.undone == undone


def test_a_delete_is_told_of_before_it_is_asked_for() -> None:
    dav = FakeDav()
    cal = dav.service()
    made, told = cal.create("e1", S), []
    cal.deletes = lambda: told.append("DELETE" in [r[0] for r in dav.requests])
    cal.delete(made)
    assert told == [False] and dav.requests[-1][0] == "DELETE"


def moment(line: str) -> str:
    """Of a DTSTART, EXDATE or RECURRENCE-ID, read without our own code: in UTC, or the date."""
    head, value = line.split(":")
    if len(value) == 8 or value.endswith("Z"):
        return value
    zone = ZoneInfo(re.search("TZID=([^;]+)", head)[1].strip('"'))
    return f"{datetime.strptime(value, '%Y%m%dT%H%M%S').replace(tzinfo=zone).astimezone(UTC):%Y%m%dT%H%M%SZ}"


def in_utc(text: str) -> str:
    """The dates of a file as another app may write them."""
    return re.sub(r"(?m)^(EXDATE|RECURRENCE-ID);TZID=.*$", lambda m: f"{m[1]}:{moment(m[0].strip())}\r", text)


@pytest.mark.parametrize("utc", [False, True])
@pytest.mark.parametrize("own", DATES)
@pytest.mark.parametrize("move", MOVES)
def test_a_moved_series_keeps_its_dates_where_they_are(move, own, utc) -> None:
    """All of it is in one file, and that is ours to write: every date goes along by its date in the series' zone. What
    a person cancels right before is refused by the etag, and right after they had the moved one in front of them."""
    tz, at, to_tz, to = MOVES[move]
    want = daily(to_tz, to, DATES[own])
    dav = FakeDav()
    made = dav.service().create("e1", daily(tz, at, DATES[own]))
    if utc:
        dav.put(in_utc(dav.events()[made.remote_id][1]), made.remote_id)
        made = dav.service().get(made.remote_id)
        assert made and canon(made.series, HOME) == canon(daily(tz, at, DATES[own]), HOME)
    saved = dav.events()[made.remote_id]
    assert canon(dav.service().update(made, want).series, HOME) == canon(want, HOME)
    text = dav.events()[made.remote_id][1]
    assert canon(dav.series()[made.remote_id], HOME) == canon(want, HOME)
    days = [d + to for d in DATES[own]]
    if to:
        days = [
            f"{datetime.fromisoformat(d).replace(tzinfo=ZoneInfo(to_tz)).astimezone(UTC):%Y%m%dT%H%M%SZ}" for d in days
        ]
    lines = re.findall(r"(?m)^(?:EXDATE|RECURRENCE-ID).*?(?=\r?$)", text)
    assert sorted(map(moment, lines)) == sorted(d.replace("-", "") if len(d) == 10 else d for d in days)

    for day, early in itertools.product(("2027-06-01", "2027-06-02", "2027-06-03", "2027-06-04"), (True, False)):
        if DATES[own].get(day) == OFF:
            continue
        dav.put(saved[1], made.remote_id)
        old = dav.service().get(made.remote_id)
        assert old

        def cancel(s: Series) -> None:
            s.overrides[day] = dict(OFF)  # noqa: B023

        if early:
            dav.edit(made.remote_id, cancel)
            with pytest.raises(Changed):
                dav.service().update(old, want)
        else:
            dav.service().update(old, want)
            dav.edit(made.remote_id, cancel)
        s = daily(tz, at, DATES[own]) if early else want
        there = dav.service().get(made.remote_id)
        assert there and canon(there.series, HOME) == canon(replace(s, overrides={**s.overrides, day: OFF}), HOME)
