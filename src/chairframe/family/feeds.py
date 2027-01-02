"""Calendars by link: read now and then, shown, never written (docs/family-more.md).

Feeds(store, folder, clock, get)
    .step()                 reads what is due; .state(key) -> {state, read_at, problem, name}, never the link
    .events(key)            its events made ready for windows
    .version                another number when any of this is another
get(url, etag, modified) -> Got     over the network, by the rules in Guard; tests give a pretend one

A link is typed by a person, but what is at the other end is not ours: it can send the server on to any address. So the
address is looked at where the connection is made, for each connection, and the connection goes to the one looked at.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import random
import socket
import ssl
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import httpcore
import httpx

from . import fields, ical, recur
from .access import _HOME as HOME_NAMES
from .outside import keep, kept
from .series import canon, outward
from .store import Store

log = logging.getLogger(__name__)

EVERY = 30 * 60.0
AGAIN = 5 * 60.0  # after no answer, doubling to EVERY
MAX_BYTES = 5 * 1024 * 1024
MAX_EVENTS = 10_000
MAX_REDIRECTS = 5
SECONDS = 60.0  # for one feed altogether
PATIENCE = 2.0  # seconds step() waits for those it asks; one that takes longer is looked for at the next step
AT_ONCE = 8


class Problem(Exception):
    """It could not be read; the text is for people, and never has the link in it."""


class HomeAddress(httpcore.ConnectError):
    """The link leads to an address in the home that nobody typed."""


@dataclass(slots=True)
class Got:
    text: str | None  # None: as it was
    etag: str = ""
    modified: str = ""


# -- over the network --------------------------------------------------------------------------------------------------


def outside(address: str) -> bool:
    """Whether this is an address on the internet, and not one in the home, of this machine or of its network."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is None and ip in ipaddress.ip_network("64:ff9b::/96"):
            inner = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return outside(str(inner))
        if _next_door(ip):
            return False
    return ip.is_global and not ip.is_multicast


def _next_door(ip: ipaddress.IPv6Address) -> bool:
    """With IPv6 the things at home have addresses of the internet: those with the same first half as ours."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:  # nothing is sent
            s.connect((str(ip), 9))
            mine = ipaddress.ip_address(s.getsockname()[0].partition("%")[0])
    except OSError:
        return False
    return int(mine) >> 64 == int(ip) >> 64


def at_home(host: str) -> bool:
    """Whether a person who types this means something in the home: such an address, or a name only a home has."""
    host = host.strip("[]").lower().removesuffix(".")
    try:
        return not outside(host)
    except ValueError:
        return "." not in host or any(host.endswith("." + h) for h in HOME_NAMES)


class Guard(httpcore.NetworkBackend):
    """Connects only to the internet, or to exactly the host and port that were typed when those are in the home."""

    def __init__(self, typed: tuple[str, int]) -> None:
        self._typed = typed if at_home(typed[0]) else None
        self._net = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        try:
            found = list(dict.fromkeys(a[4][0] for a in _look_up(host, port)))
        except OSError as e:
            raise httpcore.ConnectError(str(e)) from None
        if (host.lower(), port) != self._typed:
            found = [a for a in found if outside(a)]
            if not found:
                raise HomeAddress("an address in the home")
        for i, address in enumerate(found):
            try:
                return self._net.connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if i == len(found) - 1:
                    raise
        raise httpcore.ConnectError("no address")

    def connect_unix_socket(self, *args: Any, **more: Any) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("not over a socket file")


def _look_up(host: str, port: int) -> list[Any]:
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def _port(url: httpx.URL) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


def get(url: str, etag: str = "", modified: str = "") -> Got:
    first = httpx.URL(url)
    transport = httpx.HTTPTransport(trust_env=False)
    transport._pool = httpcore.ConnectionPool(
        ssl_context=ssl.create_default_context(), network_backend=Guard((first.raw_host.decode().lower(), _port(first)))
    )
    headers = {"User-Agent": "ChairFrame", "Accept": "text/calendar, */*;q=0.5", "Accept-Encoding": "gzip"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    until = time.monotonic() + SECONDS
    client = httpx.Client(
        transport=transport, timeout=20, trust_env=False, follow_redirects=True, max_redirects=MAX_REDIRECTS
    )
    try:
        with client, client.stream("GET", first, headers=headers) as r:
            if r.status_code == 304 and (etag or modified):
                return Got(None, etag, modified)
            if r.status_code != 200:
                raise Problem(_said(r.status_code))
            raw = _body(r, until)
            told = r.headers.get("etag", ""), r.headers.get("last-modified", "")
    except httpx.TooManyRedirects:
        raise Problem("The link leads from one address to the next without an end.") from None
    except (httpx.UnsupportedProtocol, httpx.InvalidURL):
        raise Problem("The link leads to something that is not a web address.") from None
    except httpx.TimeoutException:
        raise Problem("It did not answer in time.") from None
    except httpx.HTTPError as e:
        if isinstance(e.__cause__, HomeAddress):
            raise Problem("The link leads to an address in the home, so it was not followed.") from None
        raise Problem("It cannot be reached.") from None
    try:
        return Got(raw.decode("utf-8-sig"), *told)
    except UnicodeDecodeError:
        return Got(raw.decode("cp1252", "replace"), *told)


def _said(status: int) -> str:
    if status in (401, 403):
        return "It may not be read: the link may have been withdrawn, or it asks for a password."
    if status in (404, 410):
        return "There is no calendar at this link any more."
    return f"It answered with an error ({status})."


def _body(r: httpx.Response, until: float) -> bytes:
    """Never more than we take, also when little unpacks into much."""
    coding = r.headers.get("content-encoding", "identity").strip().lower()
    if coding not in ("identity", "", "gzip", "x-gzip"):
        raise Problem("It is packed in a way we cannot read.")
    unpack = zlib.decompressobj(31) if coding.endswith("gzip") else None
    out = bytearray()
    for chunk in r.iter_raw():
        try:
            out += unpack.decompress(chunk, MAX_BYTES + 1 - len(out)) if unpack else chunk
        except zlib.error:
            raise Problem("It is packed in a way we cannot read.") from None
        if len(out) > MAX_BYTES:
            raise Problem("It is too big: more than 5 MB.")
        if time.monotonic() > until:
            raise Problem("It did not answer in time.")
    if unpack and not unpack.eof:
        raise Problem("It broke off in the middle.")
    return bytes(out)


# -- what it says ------------------------------------------------------------------------------------------------------

Ready = tuple[recur.Expanded, dict[str, Any]]


def _apart(calendar: ical.Component) -> Iterator[tuple[str, ical.Component]]:
    """A calendar for each event in this one, as ical.read wants them, with only the zones it names."""
    zones = {c.text("TZID").replace('"', ""): c for c in calendar.children if c.name == "VTIMEZONE"}
    together: dict[str, list[ical.Component]] = {}
    for n, c in enumerate(calendar.children):
        if c.name == "VEVENT" and c.get("DTSTART"):
            together.setdefault(c.text("UID") or f"no uid {n}", []).append(c)
    for uid, events in together.items():
        whole = [c for c in events if not c.get("RECURRENCE-ID")]
        singles = [c for c in events if c.get("RECURRENCE-ID")]
        # Some calendars give all their events one UID, and an invitation can be to a few dates of a series only.
        main = next((c for c in whole if c.get("RRULE")), whole[0] if whole else None)
        seen = set()
        for c in whole or singles:
            own = next((p.value for p in (c.get("RECURRENCE-ID"), c.get("DTSTART")) if p), "")
            what = (own, c.text("SUMMARY"))
            if what in seen:
                continue
            seen.add(what)
            parts = [c, *singles] if c is main else [c]
            names = {p.params["TZID"].replace('"', "") for part in parts for p in part.props if "TZID" in p.params}
            one = ical.Component("VCALENDAR", [], [zones[z] for z in sorted(names) if z in zones] + parts)
            yield uid if len(whole or singles) == 1 else f"{uid}/{own}/{c.text('SUMMARY')}", one


def read(text: str, tz: str) -> tuple[str, dict[str, Ready], bool]:
    """The calendar's own name, its events by a hash that stays the same from one reading to the next, and whether
    there were more than we take. Raises Problem when it is no calendar. An event that is wrong costs only itself."""
    try:
        calendar = ical.parse(text)
    except ical.BadCalendar:
        raise Problem("What is at this link is not a calendar.") from None
    if "END:VCALENDAR" not in text[-10_000:].upper():  # half a calendar would look as if the rest was taken away
        raise Problem("It broke off in the middle.")
    out: dict[str, Ready] = {}
    bad = 0
    for uid, one in _apart(calendar):
        if len(out) >= MAX_EVENTS:
            return calendar.text("X-WR-CALNAME").strip()[:100], out, True
        try:
            got = ical.read(ical.serialise(one), tz)
            series = None if got.cancelled or got.series is None else canon(got.series, tz)
            if series is None:
                continue
            s = outward(series)
            first, last = date.fromisoformat(s.start[:10]), date.fromisoformat(s.end[:10])
            if not recur.FIRST_DAY <= first <= last < recur.LAST_DAY or last - first > fields.MAX_LENGTH:
                continue
            shape = {"start": s.start, "end": s.end, "all_day": s.all_day, "tz": s.tz, "rrule": s.rrule}
            common = {
                "event": "",
                "repeats": bool(s.rrule),
                "rrule": recur.for_people(s.rrule, s.start, s.tz),
                "tz": s.tz,
                "title": s.title,
                "location": s.location,
                "notes": s.notes,
            }
            out[hashlib.sha256(uid.encode("utf-8", "replace")).hexdigest()[:16]] = (
                recur.Expanded(shape, s.overrides, tz),
                common,
            )
        except (ValueError, OverflowError, ArithmeticError, LookupError):
            bad += 1
    if bad:
        log.info("a calendar by link: %d events could not be read", bad)
    return calendar.text("X-WR-CALNAME").strip()[:100], out, False


# -- all of them -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Feed:
    url: str
    tz: str = ""  # that `events` were made for
    events: dict[str, Ready] | None = None
    name: str = ""
    text: str = ""
    etag: str = ""
    modified: str = ""
    read_at: float = 0.0  # 0: never
    problem: str = ""  # why it could not be read the last time
    more: bool = False
    tries: int = 0
    next_at: float = 0.0


class Feeds:
    colls = ("feeds", "settings")

    def __init__(
        self,
        store: Store,
        folder: Path,
        clock: Callable[[], float] = time.time,
        get: Callable[[str, str, str], Got] | None = None,
    ) -> None:
        self._store, self._folder, self._clock = store, folder, clock
        self._get = get or globals()["get"]
        self._feeds: dict[str, _Feed] = {}  # only step() changes it; each value is replaced whole
        self._asking: dict[tuple[str, str], tuple[threading.Thread, list[_Feed]]] = {}  # (key, link) -> its answer
        self.version = 0

    # what is shown

    def events(self, key: str) -> dict[str, Ready]:
        f = self._current(key)
        return f.events or {} if f else {}

    def state(self, key: str) -> dict[str, Any]:
        f = self._current(key)
        if f is None:
            return {"state": "new", "read_at": None, "problem": "", "name": ""}
        problem = f.problem or (f"Only the first {MAX_EVENTS} events are shown." if f.more else "")
        state = "away" if f.problem else "ok" if f.read_at else "new"
        return {"state": state, "read_at": f.read_at or None, "problem": problem, "name": f.name}

    def _current(self, key: str) -> _Feed | None:
        """Nothing from before the link was changed."""
        f, record = self._feeds.get(key), self._store.get("feeds", key)
        return f if f and record and record["url"] == f.url else None

    # reading

    def _file(self, key: str) -> Path:
        return self._folder / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")

    def step(self) -> float:
        there, tz = self._store.all("feeds"), self._store.settings()["tz"]
        for key in self._feeds.keys() - there.keys():
            del self._feeds[key]
            self.version += 1
        if self._folder.is_dir():
            files = {self._file(key).name for key in there}
            for file in self._folder.iterdir():
                if file.name not in files:
                    file.unlink(missing_ok=True)
        self._answers(there)
        due = [self._one(key, record["url"], tz) for key, record in there.items()]
        until, new = time.monotonic() + PATIENCE, []
        for key, f in sorted(((key, f) for key, f, wait in due if wait <= 0), key=lambda kf: kf[1].next_at):
            if (key, f.url) not in self._asking and len(self._asking) < AT_ONCE:
                answer: list[_Feed] = []
                t = threading.Thread(target=self._ask, args=(f, tz, answer), name="family-feed", daemon=True)
                self._asking[key, f.url] = t, answer
                new.append(t)
                t.start()
        for t in new:
            t.join(max(0.0, until - time.monotonic()))
        self._answers(there)
        if self._asking:
            return 1.0
        now = self._clock()
        return max(0.0, min((self._feeds[key].next_at - now for key in there), default=EVERY))

    def _answers(self, there: dict[str, dict[str, Any]]) -> None:
        """Takes in what has been read since. The answer to a link that is not there any more is nobody's."""
        for (key, url), (thread, answer) in list(self._asking.items()):
            if thread.is_alive():
                continue
            del self._asking[key, url]
            if not answer or key not in there or there[key]["url"] != url:
                continue
            f = answer[0]
            if not f.problem:
                try:
                    keep(self._file(key), {n: getattr(f, n) for n in ("url", "text", "etag", "modified", "read_at")})
                except OSError as e:
                    log.warning("a calendar by link could not be kept: %s", e)
            self._show(key, f)

    def _one(self, key: str, url: str, tz: str) -> tuple[str, _Feed, float]:
        """As it is, and in how many seconds it is to be read."""
        f = self._feeds.get(key)
        if f is None or f.url != url:
            f = self._from_file(key, url)
        if f.text and f.tz != tz:
            f = self._understood(f, f.text, tz)
        now = self._clock()
        if f.next_at > now + EVERY * 2:  # the clock was set back
            f = replace(f, next_at=now)
        if f.text or f.problem:
            self._show(key, f)
        else:  # nothing to show yet: no news for the pages
            self._feeds[key] = f
        return key, f, f.next_at - now

    def _from_file(self, key: str, url: str) -> _Feed:
        had = kept(self._file(key)) or {}
        if had.get("url") != url or not isinstance(had.get("text"), str):
            return _Feed(url)
        read_at = float(had.get("read_at") or 0)
        etag, modified = str(had.get("etag", "")), str(had.get("modified", ""))
        return _Feed(url, text=had["text"], etag=etag, modified=modified, read_at=read_at, next_at=read_at + EVERY)

    def _understood(self, f: _Feed, text: str, tz: str) -> _Feed:
        try:
            name, events, more = read(text, tz)
        except Problem:  # it was a calendar when it was kept
            return replace(f, text="", etag="", modified="", next_at=0.0)
        return replace(f, text=text, tz=tz, name=name, events=events, more=more)

    def _ask(self, f: _Feed, tz: str, answer: list[_Feed]) -> None:
        """In a thread of its own: one that hangs holds up nobody."""
        try:
            answer.append(self._read(f, tz, self._clock()))
        except Exception as e:  # a fault of ours; without the message, which may have the link in it
            log.error("a calendar by link could not be read: %s", type(e).__name__)
            answer.append(replace(f, problem="It could not be read.", next_at=self._clock() + EVERY))

    def _read(self, f: _Feed, tz: str, now: float) -> _Feed:
        try:
            got = self._get(f.url, f.etag if f.text else "", f.modified if f.text else "")
            if got.text is None and not f.text:
                raise Problem("It gave no answer.")
            if got.text is not None:
                if got.text != f.text:
                    name, events, more = read(got.text, tz)
                    f = replace(f, text=got.text, tz=tz, name=name, events=events, more=more)
                f = replace(f, etag=got.etag[:1000], modified=got.modified[:200])
        except Problem as e:
            wait = min(EVERY, AGAIN * 2**f.tries)
            return replace(f, problem=str(e), tries=min(f.tries + 1, 10), next_at=now + wait * random.uniform(0.9, 1.1))
        # A little sooner or later each time, so that all homes do not ask a school at the same moment.
        return replace(f, problem="", tries=0, read_at=now, next_at=now + EVERY * random.uniform(0.95, 1.05))

    def _show(self, key: str, f: _Feed) -> None:
        old, self._feeds[key] = self._feeds.get(key), f
        if old is None or (old.url, old.events is f.events, old.name, old.problem, bool(old.read_at)) != (
            f.url,
            True,
            f.name,
            f.problem,
            bool(f.read_at),
        ):
            self.version += 1
            self._store.touch()
