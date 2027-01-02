"""Apple's calendars, and every other CalDAV server (RFC 4791, 6578)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import secrets
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, fields
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat
from xml.sax.saxutils import escape as xml_escape

import httpx

from . import ical
from . import series as canonical
from .model import Changed, Changes, Denied, Remote, Series, ServerClock, ServiceDown, may_have_acted, undone

log = logging.getLogger(__name__)

APPLE = "https://caldav.icloud.com/"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_CHUNK = 50  # events asked for in one multiget
_MAX_REDIRECTS = 5
D, C, CS = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}", "{http://calendarserver.org/ns/}"
_NS = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/"'


class Refused(Exception):
    """The server will not take this event, now or later. In words for people."""


@dataclass(frozen=True, slots=True)
class Found:
    """A calendar one may link."""

    url: str
    name: str
    color: str = ""
    writable: bool = True


# -- XML ---------------------------------------------------------------------------------------------------------------


class BadXML(ValueError):
    pass


def parse_xml(data: bytes) -> Element:
    """Without document types, so without entities of any kind: nothing to expand and nothing to fetch."""
    builder = TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")

    def refuse(*_: Any) -> None:
        raise BadXML("a document type is not allowed")

    def name(n: str) -> str:
        return "{" + n if "}" in n else n

    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.StartElementHandler = lambda n, a: builder.start(name(n), {name(k): v for k, v in a.items()})
    parser.EndElementHandler = lambda n: builder.end(name(n))
    parser.CharacterDataHandler = builder.data
    parser.buffer_text = True
    try:
        parser.Parse(data, True)
        return builder.close()
    except (expat.ExpatError, AssertionError) as e:
        raise BadXML(str(e)) from None


@dataclass(slots=True)
class _Response:
    href: str
    status: int
    props: dict[str, Element]

    def text(self, name: str) -> str:
        e = self.props.get(name)
        return (e.text or "").strip() if e is not None else ""


def _status(e: Element | None) -> int:
    m = re.search(r"\s(\d{3})\b", (e.text or "") if e is not None else "")
    return int(m[1]) if m else 200


def _responses(root: Element) -> list[_Response]:
    out = []
    for r in root.iter(f"{D}response"):
        props: dict[str, Element] = {}
        for ps in r.findall(f"{D}propstat"):
            if _status(ps.find(f"{D}status")) < 300 and (prop := ps.find(f"{D}prop")) is not None:
                props.update({p.tag: p for p in prop})
        status = _status(r.find(f"{D}status"))
        out += [_Response((h.text or "").strip(), status, props) for h in r.findall(f"{D}href")]
    return out


# -- HTTP --------------------------------------------------------------------------------------------------------------


def _wrote(series: Series, over: str, home: str) -> str:
    """The mark of one change of ours: what was to be written, over which file. Should the answer be lost, it says that
    the change arrived, also when a person has taken it back since."""
    s = canonical.canon(series, home) or series
    said = json.dumps([getattr(s, f.name) for f in fields(Series)], sort_keys=True)
    return hashlib.sha256(f"{said} {over}".encode()).hexdigest()[:16]


def _near(host: str, first: str) -> bool:
    """Whether a password for `first` may go to `host`: the same, or a sibling as in caldav.icloud.com → p52-caldav…"""
    if host == first:
        return True
    parent = first.split(".")[1:]
    if len(parent) < 2 or (len(parent) == 2 and (len(parent[0]) <= 3 or parent[0] in ("gov", "edu", "info"))):
        return False  # a "parent" such as co.uk or com.au
    return host.endswith("." + ".".join(parent))


def _at_home(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host == "localhost" or host.endswith((".local", ".lan", ".home.arpa")) or "." not in host


def check_address(url: str) -> str:
    """The address of a CalDAV server: https, or plain http inside the house only."""
    parts = urlsplit(url.strip() if "://" in url else "https://" + url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("Write the address like https://calendar.example.com/")
    if parts.scheme == "http" and not _at_home(parts.hostname):
        raise ValueError("Over the internet the address must start with https://")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def _retry_after(r: httpx.Response) -> float | None:
    v = r.headers.get("Retry-After", "").strip()
    if v.isdigit():
        return min(float(v), 86400.0)
    try:
        return min(max(0.0, parsedate_to_datetime(v).timestamp() - time.time()), 86400.0) if v else None
    except (TypeError, ValueError):
        return None


def _http_date(text: str) -> float:
    """0: there is none."""
    try:
        return parsedate_to_datetime(text).timestamp()
    except ValueError:
        return 0.0


def _path(href: str) -> str:
    """One spelling for each resource, whatever way the server escapes it today."""
    return quote(unquote(urlsplit(href).path), safe="/@:~!$&'()*+,;=-._")


class _Dav:
    """Requests with a login. Every trouble comes out as one of the exceptions the sync knows."""

    def __init__(self, url: str, user: str, password: str, transport: httpx.BaseTransport | None = None) -> None:
        self.url = check_address(url)
        self._host = urlsplit(self.url).hostname or ""
        self._auth = httpx.BasicAuth(user, password)
        # verify stays at httpx's default: the certificate is always checked
        self._client = httpx.Client(timeout=TIMEOUT, transport=transport, headers={"User-Agent": "ChairFrame"})

    def close(self) -> None:
        self._client.close()

    def request(
        self, method: str, url: str, body: str | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        url = urljoin(self.url, url)
        for _ in range(_MAX_REDIRECTS + 1):
            r = self._send(method, url, body, headers or {})
            if r.status_code not in (301, 302, 303, 307, 308) or "Location" not in r.headers:
                break
            url = urljoin(url, r.headers["Location"])
            parts = urlsplit(url)
            if not _near(parts.hostname or "", self._host) or (
                parts.scheme != "https" and urlsplit(self.url).scheme == "https"
            ):
                raise Refused("The calendar server sends us to another server.")
        else:
            raise ServiceDown("The calendar server sends us in a circle.")
        s = r.status_code
        if s == 401:
            raise Denied("The calendar did not accept the user name and password.")
        if s in (408, 425, 429) or (s >= 500 and s not in (501, 505, 507)):
            raise ServiceDown(f"The calendar server answered {s}.", _retry_after(r), undone(method, s))
        return r

    def _send(self, method: str, url: str, body: str | None, headers: dict[str, str]) -> httpx.Response:
        try:
            return self._client.request(
                method,
                url,
                content=body.encode() if body is not None else None,
                headers=headers,
                auth=self._auth,
                follow_redirects=False,
            )
        except httpx.HTTPError as e:
            raise ServiceDown(
                f"The calendar server did not answer ({type(e).__name__}).", undone=undone(method)
            ) from None

    def xml(self, method: str, url: str, body: str, depth: str = "0") -> tuple[int, Element | None, httpx.Response]:
        headers = {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"}
        r = self.request(method, url, '<?xml version="1.0" encoding="utf-8"?>' + body, headers)
        try:
            return r.status_code, parse_xml(r.content), r
        except BadXML:
            if r.status_code == 207:
                raise ServiceDown("The calendar server sent something unreadable.") from None
            return r.status_code, None, r

    def propfind(self, url: str, props: str, depth: str = "0") -> tuple[int, list[_Response], httpx.Response]:
        status, root, r = self.xml("PROPFIND", url, f"<d:propfind {_NS}><d:prop>{props}</d:prop></d:propfind>", depth)
        return status, _responses(root) if status == 207 and root is not None else [], r


# -- finding the calendars ---------------------------------------------------------------------------------------------


class Login:
    """A person's calendars on a server."""

    def __init__(
        self, user: str, password: str, url: str = APPLE, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._dav = _Dav(url, user, password, transport)
        self._home = ""

    def close(self) -> None:
        self._dav.close()

    def _hrefs(self, url: str, prop: str, tag: str) -> str:
        """The first address inside a property, made absolute against where the answer came from."""
        status, found, r = self._dav.propfind(url, prop)
        if status == 403:
            raise Denied("The calendar did not accept the user name and password.")
        for f in found:
            if (e := f.props.get(tag)) is not None and (h := e.find(f"{D}href")) is not None and h.text:
                return urljoin(str(r.url), h.text.strip())
        return ""

    def home(self) -> str:
        if self._home:
            return self._home
        principal_prop, home_prop = "<d:current-user-principal/>", "<c:calendar-home-set/>"
        start = self._dav.url
        for url in dict.fromkeys((start, urljoin(start, "/.well-known/caldav"), urljoin(start, "/"))):
            home = self._hrefs(url, home_prop, f"{C}calendar-home-set")
            if not home and (principal := self._hrefs(url, principal_prop, f"{D}current-user-principal")):
                home = self._hrefs(principal, home_prop, f"{C}calendar-home-set")
            if home:
                self._home = home if home.endswith("/") else home + "/"
                return self._home
        raise Refused("There are no calendars at this address.")

    def calendars(self) -> list[Found]:
        home = self.home()
        props = (
            "<d:resourcetype/><d:displayname/><d:current-user-privilege-set/>"
            '<c:supported-calendar-component-set/><a:calendar-color xmlns:a="http://apple.com/ns/ical/"/>'
        )
        status, found, r = self._dav.propfind(home, props, "1")
        if status != 207:
            raise ServiceDown(f"The calendar server answered {status} to the list of calendars.")
        out = []
        for f in found:
            kind = f.props.get(f"{D}resourcetype")
            if kind is None or kind.find(f"{C}calendar") is None:
                continue
            comps = f.props.get(f"{C}supported-calendar-component-set")
            if comps is not None and len(comps) and "VEVENT" not in {c.get("name", "").upper() for c in comps}:
                continue
            rights = f.props.get(f"{D}current-user-privilege-set")
            writable = True
            if rights is not None and len(rights):
                names = {e.tag for p in rights for e in p}
                writable = bool(names & {f"{D}all", f"{D}write", f"{D}write-content", f"{D}bind"})
            url = urljoin(str(r.url), f.href)
            color = f.text("{http://apple.com/ns/ical/}calendar-color")[:7]
            name = f.text(f"{D}displayname") or unquote(url.rstrip("/").rsplit("/", 1)[-1])
            out.append(Found(url, name, color, writable))
        return out

    def make(self, name: str) -> Found:
        url = urljoin(self.home(), secrets.token_hex(16) + "/")
        body = (
            f"<c:mkcalendar {_NS}><d:set><d:prop><d:displayname>{xml_escape(name)}</d:displayname>"
            '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
            "</d:prop></d:set></c:mkcalendar>"
        )
        status, _, r = self._dav.xml("MKCALENDAR", url, body)
        if status not in (200, 201, 207):
            raise Refused(f"The calendar server would not make a calendar ({status}). Make one there and choose it.")
        return Found(str(r.url), name)


# -- one calendar ------------------------------------------------------------------------------------------------------


class CalDav:
    """One linked calendar: model.Service. `home` gives the household's time zone, for times that have none."""

    def __init__(
        self,
        url: str,
        user: str,
        password: str,
        home: Callable[[], str] = lambda: "UTC",
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._dav = _Dav(url if url.endswith("/") else url + "/", user, password, transport)
        self._url = self._dav.url
        self._self = _path(self._url).rstrip("/")
        self._home = home
        self.server_clock = ServerClock(clock)
        self.made: Callable[[str, str], None] | None = None  # see Service
        self.used: Callable[[str], None] | None = None
        self.deletes: Callable[[], None] | None = None
        self.acted = False
        self.arrived: dict[str, Any] = {}  # always empty: all of an event is one file
        self.extra: Any = None
        self.creates: Callable[[str, str], None] | None = None
        self.doubted: dict[str, Remote] = {}
        self.still: Callable[[str], None] | None = None
        self.seen: Callable[[Remote], None] | None = None
        self.found: Callable[[str, dict[str, Any], str, float], None] | None = None
        self.asleep: Callable[[str, str], dict[str, dict[str, Any]]] | None = None
        self.recall: Callable[[str, Series, tuple[str, ...]], Series] | None = None

    def close(self) -> None:
        self._dav.close()

    # reading

    def changes(self, token: str | None) -> Changes:
        """Tokens: "s:" and the server's own, or "e:" and what every event's etag was, for servers without one."""
        if token and token.startswith("s:"):
            if (c := self._since(token[2:])) is not None:
                return c
        elif token and token.startswith("e:"):
            return self._compare(json.loads(token[2:]))
        if (c := self._since("")) is not None:
            return c
        return self._compare(None)

    def _gone(self, status: int) -> None:
        if status in (404, 410):
            raise Denied("This calendar is no longer in the account. Link it again.")
        if status == 403:
            raise Denied("This calendar is no longer shared with this account. Link it again.")

    def _since(self, sync_token: str) -> Changes | None:
        """RFC 6578. None: the token is too old, or the server cannot do this."""
        full = not sync_token
        etags: dict[str, str | None] = {}
        for _ in range(1000):
            status, root, _r = self._dav.xml(
                "REPORT",
                self._url,
                f"<d:sync-collection {_NS}><d:sync-token>{xml_escape(sync_token)}</d:sync-token>"
                "<d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop></d:sync-collection>",
            )
            if status != 207 or root is None:
                if status in (404, 410) and full:
                    self._gone(status)
                return None
            more = False
            for r in _responses(root):
                path = _path(r.href)
                if path.rstrip("/") == self._self:
                    more = more or r.status == 507
                elif r.status in (404, 410):
                    etags[path] = None
                elif r.status < 300 and not r.href.endswith("/"):
                    etags[path] = r.text(f"{D}getetag")
            self._listed(etags)
            new = (root.findtext(f"{D}sync-token") or "").strip()
            if not new:
                return None
            if not more or new == sync_token:
                return Changes(self._read(etags), "s:" + new, full)
            sync_token = new
        raise ServiceDown("The calendar server never finished its list.")

    def _compare(self, old: dict[str, Any] | None) -> Changes:
        status, found, _ = self._dav.propfind(self._url, "<cs:getctag/>")
        self._gone(status)
        ctag = found[0].text(f"{CS}getctag") if found else ""
        if old and ctag and old["ctag"] == ctag:
            self._listed(old["etags"])
            return Changes([], "e:" + json.dumps(old))
        status, found, _ = self._dav.propfind(self._url, "<d:getetag/><d:resourcetype/>", "1")
        self._gone(status)
        if status != 207:
            raise ServiceDown(f"The calendar server answered {status} to the list of events.")
        now: dict[str, str] = {}
        for r in found:
            path, kind = _path(r.href), r.props.get(f"{D}resourcetype")
            if path.rstrip("/") != self._self and not (kind is not None and len(kind)) and r.status < 300:
                now[path] = r.text(f"{D}getetag")
        self._listed(now)
        known = old["etags"] if old else {}
        changed: dict[str, str | None] = {p: e for p, e in now.items() if not e or known.get(p) != e}
        changed.update({p: None for p in known if p not in now})
        return Changes(self._read(changed), "e:" + json.dumps({"ctag": ctag, "etags": now}), old is None)

    def _listed(self, etags: Mapping[str, str | None]) -> None:
        for path, was in self.doubted.items():
            if self.still and was.etag and etags.get(path) == was.etag:
                self.still(path)

    def _read(self, etags: dict[str, str | None]) -> list[Remote]:
        out = [Remote(p, deleted=True) for p, e in etags.items() if e is None]
        paths = [p for p, e in etags.items() if e is not None]
        for i in range(0, len(paths), _CHUNK):
            out += self._multiget(paths[i : i + _CHUNK])
        return out

    def _multiget(self, paths: Iterable[str]) -> list[Remote]:
        paths = list(paths)
        hrefs = "".join(f"<d:href>{xml_escape(p)}</d:href>" for p in paths)
        status, root, _ = self._dav.xml(
            "REPORT",
            self._url,
            f"<c:calendar-multiget {_NS}><d:prop><d:getetag/><d:getlastmodified/><c:calendar-data/></d:prop>{hrefs}"
            "</c:calendar-multiget>",
        )
        self._gone(status)
        if status != 207 or root is None:
            raise ServiceDown(f"The calendar server answered {status} to a question for events.")
        out, seen = [], set()
        for r in _responses(root):
            path = _path(r.href)
            data = r.text(f"{C}calendar-data")
            if r.status in (404, 410):
                out.append(Remote(path, deleted=True))
            elif data:
                out.append(self._remote(path, r.text(f"{D}getetag"), data))
                out[-1].stamp = _http_date(r.text(f"{D}getlastmodified"))
                if self.seen:
                    self.seen(out[-1])
            else:
                continue
            seen.add(path)
        for p in paths:  # left out of the answer: ask for it by itself, rather than guess
            if p not in seen:
                out.append(self.get(p) or Remote(p, deleted=True))
        return out

    def _arrived_since(self, now: ical.Resource, data: str, sent: Series, before: str) -> bool:
        """See `Remote.over`. A change is one file, so all of it has arrived or nothing. Not every app leaves our mark
        in the file. But no app saves an event in which nothing was changed: when it is as it was before, and yet
        somebody has saved it, they have taken back what we wrote."""
        return now.wrote == _wrote(sent, before, self._home()) or ical.saved_again(data, before)

    def _remote(self, path: str, etag: str, data: str) -> Remote:
        remote = Remote(path, etag, raw=data)
        try:
            res = ical.read(data, self._home())
        except ical.BadCalendar:
            return remote
        remote.uid, remote.updated, remote.series = res.uid, res.updated, res.series
        remote.key, remote.mark = res.key, res.mark
        remote.over = lambda sent, _, before: bool(before) and self._arrived_since(res, data, sent, before)
        if res.cancelled:
            remote.deleted, remote.series = True, None
        return remote

    def get(self, remote_id: str) -> Remote | None:
        r = self._dav.request("GET", remote_id)
        if r.status_code in (404, 410):
            return None
        if r.status_code != 200:
            raise ServiceDown(f"The calendar server answered {r.status_code} to a question for an event.")
        if not (etag := r.headers.get("ETag", "")):
            _, found, _ = self._dav.propfind(remote_id, "<d:getetag/>")
            etag = found[0].text(f"{D}getetag") if found else ""
        remote = self._remote(remote_id, etag, r.content.decode("utf-8", "replace"))
        return None if remote.deleted else remote

    # writing

    def _put(self, path: str, data: str, condition: dict[str, str]) -> httpx.Response:
        before, self.acted = self.acted, True
        try:
            r = self._dav.request("PUT", path, data, {"Content-Type": "text/calendar; charset=utf-8", **condition})
        except ServiceDown as e:
            self.acted = before or not e.undone
            raise
        except (Denied, Refused):
            self.acted = before
            raise
        self.acted = before or may_have_acted("PUT", r.status_code)
        return r

    def _written(self, path: str, data: str, r: httpx.Response) -> Remote:
        """A strong etag in the answer promises that the text was kept as sent (RFC 4791, 5.3.4). Else read it."""
        etag = r.headers.get("ETag", "")
        if etag and not etag.startswith("W/"):
            return self._remote(path, etag, data)
        if (remote := self.get(path)) is None:
            raise Changed("deleted right after it was written", gone=True)
        return remote

    def _refuse(self, r: httpx.Response) -> None:
        s = r.status_code
        if s == 403 and b"need-privileges" in r.content:
            raise Refused("This calendar can only be read.")
        raise Refused(f"The calendar did not take the event ({s}).")

    def create(self, key: str, series: Series) -> Remote:
        path = _path(f"{self._self}/{quote(key, safe='')}.ics")
        uid = key + ical.OUR_UID
        mark = secrets.token_hex(16)
        like = ical.like(self.extra, uid, mark, self.server_clock.now()) if self.extra else None
        data = ical.write(series, uid, like, self._home(), self.server_clock.now(), mark)
        if self.creates:
            self.creates(mark, path)
        r = self._put(path, data, {"If-None-Match": "*"})
        if r.status_code in (200, 201, 204, 412) and self.made:
            self.made(
                path, "" if r.status_code == 412 else mark
            )  # 412: there is one by that name now, from a create of ours that got no answer
        if r.status_code in (200, 201, 204):
            return self._written(path, data, r)
        if remote := self.get(path):
            return remote
        if remote := self._by_uid(uid):
            return remote
        if r.status_code == 412:
            raise Changed("it was there, and now it is not", gone=True)
        self._refuse(r)
        raise AssertionError

    def _by_uid(self, uid: str) -> Remote | None:
        """Someone may have moved our event to another file name."""
        status, root, _ = self._dav.xml(
            "REPORT",
            self._url,
            f"<c:calendar-query {_NS}><d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter>"
            '<c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:prop-filter name="UID">'
            f'<c:text-match collation="i;octet">{xml_escape(uid)}</c:text-match>'
            "</c:prop-filter></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>",
            "1",
        )
        for r in _responses(root) if status == 207 and root is not None else []:
            if data := r.text(f"{C}calendar-data"):
                remote = self._remote(_path(r.href), r.text(f"{D}getetag"), data)
                if remote.uid == uid and not remote.deleted:
                    return remote
        return None

    def update(self, remote: Remote, series: Series) -> Remote:
        raw = remote.raw
        if not raw or not remote.etag:
            fresh = self.get(remote.remote_id)
            if fresh is None:
                raise Changed(gone=True)
            if fresh.etag != remote.etag:
                raise Changed
            raw = fresh.raw
        wrote = _wrote(series, raw, self._home())
        data = ical.write(series, remote.uid, raw, self._home(), self.server_clock.now(), wrote=wrote)
        r = self._put(remote.remote_id, data, {"If-Match": remote.etag})
        if r.status_code in (404, 410):
            raise Changed(gone=True)
        if r.status_code in (409, 412):
            raise Changed
        if r.status_code not in (200, 201, 204):
            self._refuse(r)
        return self._written(remote.remote_id, data, r)

    def delete(self, remote: Remote) -> None:
        self.was_gone = False
        if self.deletes:
            self.deletes()
        r = self._dav.request("DELETE", remote.remote_id, headers={"If-Match": remote.etag} if remote.etag else {})
        if r.status_code in (409, 412):
            if self.get(remote.remote_id) is None:  # 412 is also the answer for one that is not there
                self.was_gone = True
                return
            raise Changed
        if r.status_code not in (200, 202, 204, 404, 410):
            self._refuse(r)
        self.was_gone = r.status_code in (404, 410)

    def extras(self, raw: Any) -> Any:
        return raw or None  # the whole file, with what single dates have

    def fits(self, series: Series) -> str | None:
        return None
