"""A CalDAV server in memory, behind httpx.MockTransport. It is as iCloud is where that differs from the text of the
RFCs: a login host that redirects to another, no ETag in the answer to a PUT, the event's text written anew (another
order, another PRODID, DTSTAMP), sync tokens that run out, and UIDs that may be there once only."""

from __future__ import annotations

import base64
import random
import re
import time
from collections.abc import Callable
from functools import lru_cache
from urllib.parse import unquote
from xml.sax.saxutils import escape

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
        self.read_only: set[str] = set()
        self.log: dict[str, list[tuple[int, str]]] = {}  # path → [(revision, href)], for sync tokens
        self.rev = 0
        self.oldest = 0  # tokens from before this are refused
        self.fault: Callable[[str, str], str | None] = lambda method, path: None  # "before", "after", "429", "500"
        self.rewrite: Callable[[ical.Component], None] = lambda calendar: None
        self.requests: list[tuple[str, str]] = []
        self.password = PASSWORD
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


def ics(text: str) -> str:
    """An event written by hand in a test: the lines of a VEVENT, or of several."""
    lines = [line.strip() for line in text.strip().splitlines()]
    body = "\r\n".join(lines)
    if not re.search(r"^BEGIN:VEVENT", body, re.M):
        body = f"BEGIN:VEVENT\r\n{body}\r\nEND:VEVENT"
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\n{body}\r\nEND:VCALENDAR\r\n"
