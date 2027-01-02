"""A CalDAV server in memory, behind httpx.MockTransport. It is as iCloud is where that differs from the text of the
RFCs: a login host that redirects to another, no ETag in the answer to a PUT, the event's text written anew (another
order, another PRODID, DTSTAMP), sync tokens that run out, and UIDs that may be there once only."""

from __future__ import annotations

import base64
import random
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import formatdate
from functools import lru_cache
from urllib.parse import unquote
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import httpx

from chairframe.family import ical
from chairframe.family.caldav import CalDav, Login, parse_xml
from chairframe.family.model import Series

D, C = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
HOST, PARTITION = "caldav.icloud.com", "p52-caldav.icloud.com"
USER, PASSWORD = "ida@example.com", "abcd-efgh-ijkl-mnop"


@lru_cache(maxsize=10_000)
def _uid(text: str) -> str:
    return ical.read(text).uid


class FakeDav:
    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        icloud: bool = True,
        sync: bool = True,
        ctag: bool = True,
        page: int = 1000,
    ) -> None:
        self.clock, self.icloud, self.sync, self.ctag, self.page = clock, icloud, sync, ctag, page
        self.calendars: dict[str, dict[str, tuple[str, str]]] = {}  # path → {href: (etag, text)}
        self.names: dict[str, str] = {}
        self.says_when = True  # `getlastmodified` (RFC 4918, 15.7). Nobody has checked that iCloud gives it
        self.saved: dict[str, float] = {}  # href → when it was written here
        self.read_only: set[str] = set()
        self.log: dict[str, list[tuple[int, str]]] = {}  # path → [(revision, href)], for sync tokens
        self.rev = 0
        self.oldest = 0  # tokens from before this are refused
        self.fault: Callable[[str, str], str | None] = lambda method, path: None  # "before", "after", "429", "500"
        self.rewrite: Callable[[ical.Component], None] = lambda calendar: None
        self.requests: list[tuple[str, str]] = []
        self.password = PASSWORD
        self.refused: list[str] = []  # why a file was
        self.make("family", "Family")

    # for tests

    def make(self, slug: str, name: str) -> str:
        path = f"/1234/calendars/{slug}/"
        self.calendars[path], self.names[path], self.log[path] = {}, name, []
        return path

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def login(self) -> Login:
        return Login(USER, PASSWORD, f"https://{HOST}/", transport=self.transport)

    def service(self, slug: str = "family", home: str = "Europe/Oslo") -> CalDav:
        url = f"https://{PARTITION}/1234/calendars/{slug}/"
        return CalDav(url, USER, PASSWORD, lambda: home, transport=self.transport, clock=self.clock)

    @property
    def writes(self) -> int:
        return sum(m in ("PUT", "DELETE", "MKCALENDAR") for m, _ in self.requests)

    def events(self, slug: str = "family") -> dict[str, tuple[str, str]]:
        return self.calendars[f"/1234/calendars/{slug}/"]

    def series(self, slug: str = "family", home: str = "Europe/Oslo") -> dict[str, Series]:
        out = {}
        for href, (_, text) in self.events(slug).items():
            s = ical.read(text, home).series
            assert s
            out[href] = s
        return out

    def put(self, text: str, name: str = "", slug: str = "family") -> str:
        """As another app of the same person would."""
        cal = f"/1234/calendars/{slug}/"
        href = name if name.startswith("/") else cal + (name or ical.parse(text).children[-1].text("UID") + ".ics")
        self._store(cal, href, text)
        return href

    def edit(
        self, href: str, change: Callable[[Series], None], slug: str = "family", home: str = "Europe/Oslo"
    ) -> None:
        text = self.events(slug)[href][1]
        res = ical.read(text, home)
        assert res.series
        change(res.series)
        self.put(ical.write(res.series, res.uid, text, home, self.clock()), href, slug)

    def remove(self, href: str, slug: str = "family") -> None:
        cal = f"/1234/calendars/{slug}/"
        del self.calendars[cal][href]
        self.rev += 1
        self.log[cal].append((self.rev, href))

    def expire(self) -> None:
        self.rev += 1
        self.oldest = self.rev

    # the server

    def _store(self, cal: str, href: str, text: str) -> None:
        calendar = ical.parse(text)
        if self.icloud:
            calendar.put("PRODID", "-//Apple Inc.//iCloud Calendar//EN")
            calendar.children.sort(key=lambda c: c.name != "VTIMEZONE")
            for c in calendar.children:
                if c.name == "VEVENT":
                    c.props.sort(key=lambda p: p.name)
        self.rewrite(calendar)
        self.rev += 1
        self.calendars[cal][href] = (f'"e{self.rev}"', ical.serialise(calendar))
        self.saved[href] = self.clock()
        self.log[cal].append((self.rev, href))

    def handle(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        self.requests.append((r.method, path))
        expect = "Basic " + base64.b64encode(f"{USER}:{self.password}".encode()).decode()
        if r.headers.get("Authorization") != expect:
            return httpx.Response(401)
        if r.url.host == HOST and self.icloud and path != "/":
            return httpx.Response(301, headers={"Location": f"https://{PARTITION}{path}"})
        fault = self.fault(r.method, path)
        if fault == "before":
            raise httpx.ConnectTimeout("no answer", request=r)
        if fault == "429":
            return httpx.Response(429, headers={"Retry-After": "7"})
        if fault == "500":
            return httpx.Response(500)
        answer = self._answer(r, path)
        if fault == "after":
            raise httpx.ReadTimeout("the answer was lost", request=r)
        return answer

    def _answer(self, r: httpx.Request, path: str) -> httpx.Response:
        cal = path if path in self.calendars else path.rsplit("/", 1)[0] + "/"
        if r.method == "PROPFIND":
            return self._propfind(path, r.headers.get("Depth", "0"), r.content.decode())
        if r.method == "MKCALENDAR":
            name = parse_xml(r.content).find(f".//{D}displayname")
            self.calendars[path], self.log[path] = {}, []
            self.names[path] = name.text or "" if name is not None else ""
            return httpx.Response(201)
        if cal not in self.calendars:
            return httpx.Response(404)
        events = self.calendars[cal]
        href = unquote(path)
        there = events.get(href)
        if r.method == "REPORT":
            return self._report(cal, r)
        if r.method == "GET":
            if there is None:
                return httpx.Response(404)
            return httpx.Response(200, headers={"ETag": there[0]}, text=there[1])
        if cal in self.read_only:
            return httpx.Response(403, text='<d:error xmlns:d="DAV:"><d:need-privileges/></d:error>')
        if r.headers.get("If-None-Match") == "*" and there is not None:
            return httpx.Response(412)
        if (tag := r.headers.get("If-Match")) and (there is None or there[0] != tag):
            return httpx.Response(412)
        if r.method == "DELETE":
            if there is None:
                return httpx.Response(404)
            del events[href]
            self.rev += 1
            self.log[cal].append((self.rev, href))
            return httpx.Response(204)
        assert r.method == "PUT"
        text = r.content.decode()
        assert all(len(line.encode()) <= 75 for line in text.split("\r\n")), "a line is too long"
        if why := forbidden(text):
            self.refused.append(why)
            space = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
            return httpx.Response(403, text=f"<d:error {space}><c:valid-calendar-data/></d:error>")
        uid = _uid(text)
        assert uid
        if any(h != href and _uid(t) == uid for h, (_, t) in events.items()):
            return httpx.Response(403, text='<d:error xmlns:d="DAV:"><no-uid-conflict/></d:error>')
        self._store(cal, href, text)
        headers = {} if self.icloud else {"ETag": events[href][0]}
        if self.icloud and self.rev % 3 == 0:
            headers["Schedule-Tag"] = f'"s{self.rev}"'
        return httpx.Response(204 if there else 201, headers=headers)

    def _multi(self, body: str) -> httpx.Response:
        space = 'xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
        xml = f'<?xml version="1.0"?><multistatus {space}>{body}</multistatus>'
        return httpx.Response(207, content=xml.encode())

    @staticmethod
    def _ok(href: str, props: str) -> str:
        return (
            f"<response><href>{escape(href)}</href><propstat><prop>{props}</prop>"
            "<status>HTTP/1.1 200 OK</status></propstat></response>"
        )

    def _propfind(self, path: str, depth: str, body: str) -> httpx.Response:
        if "current-user-principal" in body and path in ("/", "/.well-known/caldav"):
            where = f"https://{PARTITION}/1234/principal/" if self.icloud else "/1234/principal/"
            props = f"<current-user-principal><href>{where}</href></current-user-principal>"
            return self._multi(self._ok(path, props))
        if path == "/1234/principal/" and "calendar-home-set" in body:
            props = "<c:calendar-home-set><href>/1234/calendars/</href></c:calendar-home-set>"
            return self._multi(self._ok(path, props))
        if path == "/1234/calendars/" and depth == "1":
            out = [self._ok(path, "<resourcetype><collection/></resourcetype>")]
            for p, name in self.names.items():
                rights = "<read/>" if p in self.read_only else "<read/></privilege><privilege><write/>"
                props = (
                    "<resourcetype><collection/><c:calendar/></resourcetype>"
                    f"<displayname>{escape(name)}</displayname>"
                    f"<current-user-privilege-set><privilege>{rights}</privilege></current-user-privilege-set>"
                    '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                )
                out.append(self._ok(p, props))
            props = (
                "<resourcetype><collection/><c:calendar/></resourcetype><displayname>Reminders</displayname>"
                '<c:supported-calendar-component-set><c:comp name="VTODO"/></c:supported-calendar-component-set>'
            )
            return self._multi("".join(out) + self._ok("/1234/calendars/tasks/", props))
        if path in self.calendars:
            if depth == "0":
                tag = f'<x:getctag xmlns:x="http://calendarserver.org/ns/">{len(self.log[path])}</x:getctag>'
                return self._multi(self._ok(path, tag if self.ctag else ""))
            rows = [self._ok(path, "<resourcetype><collection/></resourcetype><getetag>x</getetag>")]
            rows += [
                self._ok(h, f"<getetag>{escape(e)}</getetag><resourcetype/>")
                for h, (e, _) in self.calendars[path].items()
            ]
            return self._multi("".join(rows))
        for events in self.calendars.values():
            if path in events:
                return self._multi(self._ok(path, f"<getetag>{escape(events[path][0])}</getetag>"))
        if path in ("/", "/.well-known/caldav") or path.startswith("/1234/p"):
            return self._multi(self._ok(path, ""))
        return httpx.Response(404)

    def _report(self, cal: str, r: httpx.Request) -> httpx.Response:
        root, events = parse_xml(r.content), self.calendars[cal]

        def data(href: str) -> str:
            etag, text = events[href]
            # As servers do: escaped line ends, or none
            props = f"<getetag>{escape(etag)}</getetag><c:calendar-data>{escape(text)}</c:calendar-data>"
            if self.says_when and href in self.saved and b"getlastmodified" in r.content:
                props += f"<getlastmodified>{formatdate(self.saved[href], usegmt=True)}</getlastmodified>"
            return self._ok(href, props.replace("\r", "&#13;" if self.rev % 2 else ""))

        if root.tag == f"{C}calendar-multiget":
            hrefs = [unquote(h.text or "") for h in root.findall(f"{D}href")]
            missing = "<response><href>{}</href><status>HTTP/1.1 404 Not Found</status></response>"
            return self._multi("".join(data(h) if h in events else missing.format(escape(h)) for h in hrefs))
        if root.tag == f"{C}calendar-query":
            uid = root.findtext(f".//{C}text-match")
            return self._multi("".join(data(h) for h, (_, t) in events.items() if _uid(t) == uid))
        assert root.tag == f"{D}sync-collection"
        if not self.sync:
            return httpx.Response(501)
        token = root.findtext(f"{D}sync-token") or ""
        since = int(token.rsplit("-", 1)[1]) if token else -1
        if token and since < self.oldest:
            status = random.choice((403, 409, 507)) if self.icloud else 403
            return httpx.Response(status, text='<error xmlns="DAV:"><valid-sync-token/></error>')
        last: dict[str, int] = {}
        for rev, href in self.log[cal]:
            last[href] = rev
        news = sorted((rev, h) for h, rev in last.items() if rev > since and (token or h in events))
        rows, more = news[: self.page], len(news) > self.page
        body = "".join(
            self._ok(h, f"<getetag>{escape(events[h][0])}</getetag>")
            if h in events
            else f"<response><href>{escape(h)}</href><status>HTTP/1.1 404 Not Found</status></response>"
            for _, h in rows
        )
        if more:
            body += f"<response><href>{cal}</href><status>HTTP/1.1 507 Insufficient Storage</status></response>"
        at = rows[-1][0] if more else self.rev
        return self._multi(body + f"<sync-token>https://{PARTITION}/sync/token-{at}</sync-token>")


_DATE, _TIME = re.compile(r"\d{8}"), re.compile(r"(\d{8}T\d{6})(Z?)")
_ONCE = [
    "UID",
    "DTSTAMP",
    "DTSTART",
    "DTEND",
    "DURATION",
    "RECURRENCE-ID",
    "CREATED",
    "LAST-MODIFIED",
    "SEQUENCE",
    "SUMMARY",
    "LOCATION",
    "DESCRIPTION",
    "CLASS",
    "GEO",
    "ORGANIZER",
    "PRIORITY",
    "STATUS",
    "TRANSP",
    "URL",
]
_LINE = re.compile(r'[A-Za-z0-9-]+(;[A-Za-z0-9-]+=("[^"]*"|[^";:,]+)(,("[^"]*"|[^";:,]+))*)*:')


def forbidden(text: str) -> str:
    """What RFC 5545 does not allow in a file, and RFC 4791 (4.1) in a calendar. Empty: nothing that we look for."""
    try:
        return _forbidden(text)
    except (ValueError, KeyError) as e:
        return f"cannot be read: {e!r}"


def _forbidden(text: str) -> str:
    if re.search(r"[^\r]\n|\r[^\n]", text) or not text.endswith("\r\n"):
        return "a line does not end in CRLF (3.1)"
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        return "a control character (3.1)"
    for line in text.replace("\r\n ", "").split("\r\n"):
        if line and not _LINE.match(line):
            return f"not a line of a file, or a parameter is empty (3.1, 3.2): {line[:60]}"
    calendar = ical.parse(text)
    if any(len(calendar.all(n)) != 1 for n in ("VERSION", "PRODID")) or calendar.get("METHOD"):
        return "VERSION and PRODID once, and no METHOD (3.6; RFC 4791, 4.1)"
    named = [c for c in calendar.children if c.name == "VTIMEZONE"]
    zones = [c.text("TZID") for c in named]
    if len(set(zones)) != len(zones) or not all(c.children for c in named):
        return "a zone is there twice, or says nothing (3.6.5)"
    events = [c for c in calendar.children if c.name == "VEVENT"]
    masters = [e for e in events if not e.get("RECURRENCE-ID")]
    which = [p.value for e in events if (p := e.get("RECURRENCE-ID"))]
    if not events or len({e.text("UID") for e in events}) != 1 or len(masters) > 1 or len(set(which)) != len(which):
        return "one UID, and each date once (RFC 4791, 4.1)"
    like = masters[0].get("DTSTART") if masters else None
    return next((why for e in events if (why := _forbidden_event(e, zones, like))), "")


def _forbidden_event(e: ical.Component, zones: list[str], like: ical.Prop | None) -> str:
    if any(len(e.all(n)) > 1 for n in _ONCE) or not (e.get("UID") and e.get("DTSTAMP") and e.get("DTSTART")):
        return "a property that must be there once (3.6.1)"
    if e.get("DTEND") and e.get("DURATION"):
        return "both DTEND and DURATION (3.6.1)"
    for name in ("DTSTAMP", "CREATED", "LAST-MODIFIED"):
        if (p := e.get(name)) and not re.fullmatch(r"\d{8}T\d{6}Z", p.value):
            return f"{name} is not in UTC (3.8.7)"
    if (p := e.get("SEQUENCE")) and not p.value.isdigit():
        return "SEQUENCE is not a number (3.8.7.4)"
    times: dict[str, list[tuple[bool, datetime]]] = {}
    for p in (p for p in e.props if p.name in ("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE")):
        day, tzid = p.params.get("VALUE") == "DATE", p.params.get("TZID", "").strip('"')
        for v in p.value.split(",") if p.params.get("VALUE") != "PERIOD" else ():
            m = (_DATE if day else _TIME).fullmatch(v)
            if not m or (tzid and (day or m[2])):
                return f"{p.name}: value and form do not go together (3.2.19, 3.2.20): {p.params} {v}"
            if tzid and tzid not in zones:
                return f"{p.name}: the zone {tzid!r} is not in the file (3.2.19)"
            at = datetime.strptime(m[0].rstrip("Z"), "%Y%m%d" if day else "%Y%m%dT%H%M%S")
            zone = "UTC" if day or m[2] else ical.zone_name(tzid) or "UTC"
            times.setdefault(p.name, []).append((day, at.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC)))
    start = times["DTSTART"][0]
    if end := times.get("DTEND"):
        if end[0][0] != start[0]:
            return "DTEND is of another kind than DTSTART (3.8.2.2)"
        if end[0][1] <= start[1]:
            return "DTEND is not later than DTSTART (3.8.2.2)"
    if like:
        whole = like.params.get("VALUE") == "DATE"
        if any(d != whole for n in ("RECURRENCE-ID", "EXDATE") for d, _ in times.get(n, ())):
            return "a date is of another kind than the DTSTART of the series (3.8.4.4, 3.8.5.1)"
    for p in e.all("RRULE"):
        rule = dict(x.split("=", 1) for x in p.value.upper().split(";"))
        if "COUNT" in rule and "UNTIL" in rule:
            return "both COUNT and UNTIL (3.3.10)"
        if "UNTIL" in rule and not re.fullmatch(r"\d{8}" if start[0] else r"\d{8}T\d{6}Z", rule["UNTIL"]):
            return "UNTIL is of another kind than DTSTART (3.3.10)"
    return ""


def ics(text: str) -> str:
    """An event written by hand in a test: the lines of a VEVENT, or of several."""
    lines = [line.strip() for line in text.strip().splitlines()]
    body = "\r\n".join(lines)
    if not re.search(r"^BEGIN:VEVENT", body, re.M):
        body = f"BEGIN:VEVENT\r\n{body}\r\nEND:VEVENT"
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\n{body}\r\nEND:VCALENDAR\r\n"
