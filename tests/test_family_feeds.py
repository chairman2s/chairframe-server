"""Calendars by link (family/feeds.py). The network tests talk to small servers on this machine only."""

import gzip
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from chairframe.family import feeds
from chairframe.family.feeds import Feeds, Got, Problem
from chairframe.family.store import Store
from chairframe.family.view import View

NOW = 1_798_466_400.0  # Monday 2026-12-28 15:00 in Oslo
URL = "https://school.example/secret-token/cal.ics"


def cal(*events, more=""):
    body = "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{more}{body}END:VCALENDAR\r\n"


TRIP = "UID:a\r\nSUMMARY:Trip\r\nDTSTART;VALUE=DATE:20261229\r\nDTEND;VALUE=DATE:20261231"
SWIM = (
    "UID:b\r\nSUMMARY:Swimming\r\nLOCATION:Pool\r\nDTSTART;TZID=Europe/London:20261201T090000\r\n"
    "DTEND;TZID=Europe/London:20261201T100000\r\nRRULE:FREQ=WEEKLY\r\nEXDATE;TZID=Europe/London:20270105T090000"
)
SWIM_LATE = (
    "UID:b\r\nRECURRENCE-ID;TZID=Europe/London:20261229T090000\r\nSUMMARY:Swimming\\, late\r\nLOCATION:Pool\r\n"
    "DTSTART;TZID=Europe/London:20261229T110000\r\nDTEND;TZID=Europe/London:20261229T120000"
)


class House:
    def __init__(self, path):
        self.path, self.now = path, NOW
        self.answers, self.asked = {URL: Got(cal(TRIP, SWIM, SWIM_LATE), '"1"', "Mon")}, []
        self.store = Store(path / "family.sqlite3", clock=lambda: self.now, durable=False)
        self.start()

    def start(self):
        self.feeds = Feeds(self.store, self.path / "feeds", lambda: self.now, self.get)
        self.view = View(self.store, lambda: self.now, feeds=self.feeds)

    def get(self, url, etag, modified):
        self.asked.append((url, etag, modified))
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def edit(self, coll, key, **values):
        (out,) = self.store.apply("wall", [{"coll": coll, "key": key, "set": values}])
        assert "error" not in out, out

    def shown(self, first="2026-12-28", last="2027-01-11"):
        return self.view.read(date.fromisoformat(first), date.fromisoformat(last))


@pytest.fixture
def house(tmp_path):
    h = House(tmp_path)
    h.edit("settings", "family", tz="Europe/Oslo")
    h.edit("people", "p1", name="Ida")
    h.edit("feeds", "f1", name="School", url=URL, color="#112233", person="p1")
    yield h
    h.store.close()


def test_shown_like_other_events(house):
    house.feeds.step()
    v = house.shown()
    assert [(e["title"], e["start"], e["end"], e["date"], e["repeats"], e["changed"]) for e in v["events"]] == [
        ("Trip", "2026-12-29", "2026-12-31", None, False, False),
        ("Swimming, late", "2026-12-29T12:00", "2026-12-29T13:00", "2026-12-29", True, True),
    ]
    assert all((e["feed"], e["event"], e["people"]) == ("f1", "", ["p1"]) for e in v["events"])
    assert v["events"][0]["id"].startswith("f:f1:") and v["events"][0]["id"].endswith("@2026-12-29")
    assert [e["start"] for e in house.shown("2027-01-11", "2027-01-25")["events"]] == [
        "2027-01-12T10:00",
        "2027-01-19T10:00",
    ]
    assert v["feeds"] == [
        {
            "key": "f1",
            "name": "School",
            "color": "#112233",
            "person": "p1",
            "state": "ok",
            "read_at": NOW,
            "problem": "",
        }
    ]
    assert "secret-token" not in str(v)
    ids = [e["id"] for e in v["events"]]
    house.start()
    house.feeds.step()
    assert [e["id"] for e in house.shown()["events"]] == ids


def test_not_read_again_for_half_an_hour_and_then_only_when_new(house):
    assert 0.95 * 1800 <= house.feeds.step() <= 1.05 * 1800
    house.now += 1500
    house.feeds.step()
    house.start()  # nor after a restart
    house.feeds.step()
    assert house.asked == [(URL, "", "")]
    house.answers[URL] = Got(None, '"1"', "Mon")
    house.now += 700
    rev = house.store.rev
    house.feeds.step()
    assert house.asked[1:] == [(URL, '"1"', "Mon")]
    assert house.store.rev == rev and len(house.shown()["events"]) == 2
    house.answers[URL] = Got(cal(TRIP), '"2"')
    house.now += 2000
    house.feeds.step()
    assert house.store.rev == rev + 1 and len(house.shown()["events"]) == 1


def test_the_last_good_copy_while_it_is_away(house):
    house.feeds.step()
    for answer in (Problem("It cannot be reached."), Got("<html>Log in</html>"), Got(cal(TRIP)[:-20])):
        house.answers[URL] = answer
        house.now += 4000
        house.feeds.step()
        v = house.shown()
        assert len(v["events"]) == 2 and v["feeds"][0]["state"] == "away" and v["feeds"][0]["problem"]
        assert v["feeds"][0]["read_at"] == NOW
    house.start()
    house.feeds.step()
    assert len(house.shown()["events"]) == 2


def test_away_from_the_first(house):
    house.answers[URL] = Problem("It cannot be reached.")
    waits = []
    for _ in range(5):
        waits.append(house.feeds.step())
        house.now += waits[-1] + 1
    assert [round(w / 300) for w in waits[:3]] == [1, 2, 4] and 0.9 * 1800 <= waits[-1] <= 1.1 * 1800
    assert house.shown()["feeds"][0]["read_at"] is None


def test_another_link_another_zone_and_none(house):
    house.feeds.step()
    house.edit("settings", "family", tz="Europe/London")
    house.feeds.step()
    assert house.shown()["events"][1]["start"] == "2026-12-29T11:00" and len(house.asked) == 1
    house.answers["https://x.example/b"] = Problem("It cannot be reached.")
    house.edit("feeds", "f1", url="https://x.example/b")
    assert house.shown()["events"] == []  # at once, not first when it has been read
    house.feeds.step()
    assert house.shown()["events"] == []
    house.store.apply("wall", [{"coll": "feeds", "key": "f1", "delete": True}])
    house.feeds.step()
    assert house.shown()["feeds"] == [] and list((house.path / "feeds").iterdir()) == []


def test_calendars_as_they_are(house):
    """One UID for all, none at all, a rule we cannot follow, a time that is none, one that was called off."""
    same = "UID:x\r\nSUMMARY:{0}\r\nDTSTART:202612{0}T100000Z"
    house.answers[URL] = Got(
        cal(
            same.format("28"),
            same.format("29"),
            same.format("29"),
            "SUMMARY:No uid\r\nDTSTART:20261230T100000",
            "SUMMARY:No uid 2\r\nDTSTART:20261230T110000",
            "UID:h\r\nSUMMARY:Hourly\r\nDTSTART:20261230T120000\r\nRRULE:FREQ=HOURLY",
            "UID:n\r\nSUMMARY:Never\r\nDTSTART:99999999T120000",
            "UID:c\r\nSUMMARY:Off\r\nSTATUS:CANCELLED\r\nDTSTART:20261230T130000",
            "UID:o\r\nSUMMARY:Old\r\nDTSTART:00010101T130000",
            "UID:i\r\nRECURRENCE-ID:20261230T140000\r\nSUMMARY:One of theirs\r\nDTSTART:20261230T140000",
            "UID:i\r\nRECURRENCE-ID:20270106T140000\r\nSUMMARY:One of theirs\r\nDTSTART:20270106T140000",
            more="X-WR-CALNAME:Class 4B\r\n",
        )
    )
    house.edit("feeds", "f1", name=None)
    house.feeds.step()
    v = house.shown()
    titles = ["28", "29", "No uid", "No uid 2", "Hourly", "One of theirs", "One of theirs"]
    assert [e["title"] for e in v["events"]] == titles
    assert len({e["id"] for e in v["events"]}) == len(titles)
    assert v["feeds"][0]["name"] == "Class 4B"


def test_a_big_one(house):
    n = 3000
    many = [
        f"UID:u{i}\r\nSUMMARY:E{i}\r\nDTSTART;TZID=Europe/Oslo:2026{i % 12 + 1:02}{i % 28 + 1:02}T100000"
        for i in range(n)
    ]
    house.answers[URL] = Got(cal(*many))
    before = time.perf_counter()
    house.feeds.step()
    print("read", n, time.perf_counter() - before)
    before = time.perf_counter()
    house.shown()
    print("view", time.perf_counter() - before)
    assert len(house.feeds.events("f1")) == n


# ---- over the network ----


class Web:
    """A server on this machine. `pages`: path -> (status, headers, body)."""

    def __init__(self):
        self.pages, self.asked = {}, []
        web = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                web.asked.append((self.path, dict(self.headers)))
                status, headers, body = web.pages.get(self.path, (404, {}, b""))
                self.send_response(status)
                for k, v in ({"Content-Length": str(len(body))} | headers).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def webs():
    made = [Web(), Web()]
    yield made
    for w in made:
        w.server.shutdown()
        w.server.server_close()


def problem(url):
    with pytest.raises(Problem) as e:
        feeds.get(url)
    assert "127.0.0.1" not in str(e.value) and "localhost" not in str(e.value)
    return str(e.value)


def test_read_over_the_network(webs):
    web, _ = webs
    web.pages["/a"] = (302, {"Location": "/b"}, b"")
    web.pages["/b"] = (200, {"ETag": '"7"', "Last-Modified": "x"}, "Skøyter".encode())
    assert feeds.get(web.url + "/a") == Got("Skøyter", '"7"', "x")
    web.pages["/b"] = (304, {}, b"")
    assert feeds.get(web.url + "/b", '"7"', "x").text is None
    assert web.asked[-1][1]["If-None-Match"] == '"7"'
    web.pages["/z"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(b"zipped"))
    assert feeds.get(web.url + "/z").text == "zipped"
    web.pages["/latin"] = (200, {}, "Skøyter".encode("latin-1"))
    assert feeds.get(web.url + "/latin").text == "Skøyter"


def test_what_is_not_taken(webs):
    web, _ = webs
    web.pages["/big"] = (200, {}, b"x" * (feeds.MAX_BYTES + 1))
    web.pages["/bomb"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(b"\0" * (feeds.MAX_BYTES * 20)))
    web.pages["/half"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(b"BEGIN:VCALENDAR" * 999)[:-30])
    web.pages["/short"] = (200, {"Content-Length": "500"}, b"BEGIN")
    web.pages["/round"] = (302, {"Location": "/round"}, b"")
    web.pages["/file"] = (302, {"Location": "file:///etc/passwd"}, b"")
    web.pages["/401"] = (401, {}, b"")
    for path, words in {
        "/big": "too big",
        "/bomb": "too big",
        "/half": "broke off",
        "/round": "without an end",
        "/file": "not a web address",
        "/401": "may not be read",
        "/none": "no calendar",
    }.items():
        assert words in problem(web.url + path), path
    problem(web.url + "/short")
    assert len([a for a in web.asked if a[0] == "/round"]) == feeds.MAX_REDIRECTS + 1


def test_a_redirect_never_leads_to_another_address_at_home(webs):
    web, other = webs
    other.pages["/"] = (200, {}, b"the router's own page")
    for target in (
        f"http://127.0.0.1:{other.port}/",
        f"http://localhost:{other.port}/",
        f"http://localhost:{web.port}/x",
    ):
        web.pages["/a"] = (302, {"Location": target}, b"")
        assert "in the home" in problem(web.url + "/a"), target
    assert other.asked == []


def test_a_name_on_the_internet_that_points_into_the_home(webs, monkeypatch):
    web, _ = webs
    web.pages["/"] = (200, {}, b"private")
    real = feeds._look_up
    looked = []

    def look_up(host, port):
        looked.append(host)
        return real("127.0.0.1", port)

    monkeypatch.setattr(feeds, "_look_up", look_up)
    assert "in the home" in problem(f"http://calendar.example.com:{web.port}/")
    assert web.asked == []
    looked.clear()
    # A name only a home has, typed by a person; looked up once, so that the answer cannot be another the second time.
    assert feeds.get(f"http://nas.local:{web.port}/").text == "private"
    assert looked == ["nas.local"]


def test_one_good_address_among_bad(monkeypatch):
    tried = []
    guard = feeds.Guard(("calendar.example.com", 80))
    guard._net = type("Net", (), {"connect_tcp": lambda self, address, *more: tried.append(address) or "stream"})()
    found = [(2, 1, 6, "", (a, 80)) for a in ("10.0.0.1", "192.168.1.1", "93.184.216.34")]
    monkeypatch.setattr(feeds, "_look_up", lambda host, port: found)
    assert guard.connect_tcp("calendar.example.com", 80) == "stream" and tried == ["93.184.216.34"]


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fe80::1%eth0",
        "fd00::1",
        "::ffff:192.168.1.1",
        "64:ff9b::c0a8:101",
        "2002:c0a8:101::",
        "ff02::1",
    ],
)
def test_addresses_in_the_home(address):
    assert not feeds.outside(address)


def test_addresses_outside():
    assert feeds.outside("93.184.216.34") and feeds.outside("2606:4700::1111") and feeds.outside("::ffff:8.8.8.8")


def test_our_own_ipv6_network(monkeypatch):
    class Sock:
        def __init__(self, *args): ...
        def __enter__(self):
            return self

        def __exit__(self, *args): ...
        def connect(self, to): ...
        def getsockname(self):
            return ("2a01:799:1234:5600::10", 1, 0, 0)

    monkeypatch.setattr(feeds.socket, "socket", Sock)
    assert not feeds.outside("2a01:799:1234:5600::1")
    assert feeds.outside("2a01:799:1234:5601::1")
