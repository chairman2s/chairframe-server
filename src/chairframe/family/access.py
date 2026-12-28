"""Who may open the family's pages (docs/family.md, Who may open it).

Two questions, answered apart:

- **Is it one of ours?** (`guard`) A device has a cookie with 256 random bits; the server keeps only its hash.
- **Is it our own page that asks?** (`door`) Any web site a person visits can make their browser send requests to an
  address at home. A request with a foreign Origin is refused, and one under a name that a stranger could have
  pointed at us (DNS rebinding), which matters before the family is set up and with FAMILY_OPEN.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import Response

from . import outside
from .store import Store

log = logging.getLogger(__name__)

COOKIE, ASK_COOKIE = "chairframe_family", "chairframe_ask"
COOKIE_SECONDS = 400 * 86_400  # the most a browser keeps one
RENEW_SECONDS = 30 * 86_400
CODE_SECONDS = 600
TAKEN_OUT = "family-taken-out.json"
_EINK = "eink:"  # before the hash of an e-ink frame's token: no cookie can have such a hash
TRIES = 20  # wrong codes from one address in CODE_SECONDS
ALL_TRIES = 500  # and from everywhere
MAX_ASKING = 100
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # none that look alike
# Names that only a home's own network gives out.
_HOME = ("local", "lan", "home", "internal", "localdomain", "intranet", "home.arpa")
_NAME = re.compile(r"^[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?$")


@dataclass(frozen=True, slots=True)
class Device:
    id: str
    name: str
    added: float
    seen: float
    renewed: float  # when it last got its cookie
    eink: bool = False  # a frame that only gets a picture (app.py): it cannot open anything


@dataclass(slots=True)
class _Ask:
    name: str
    until: float
    secret: str  # the hash of what the asking screen holds: the code itself is there for everyone to see
    address: str
    token: str = ""  # its cookie, once somebody has let it in


def taken_out(path: Path) -> set[str]:
    """The hashes of all that were ever taken out. Beside the database, so that no older copy lets one in again."""
    if not path.exists():
        return set()
    hashes = (outside.kept(path) or {}).get("hashes")
    if not isinstance(hashes, list):
        log.error("%s cannot be read: look under Screens and phones for some that were taken out", path)
        return set()
    return {h for h in hashes if isinstance(h, str)}


@dataclass(slots=True)
class _Tries:
    """Wrong guesses, by address."""

    at: dict[str, list[float]] = field(default_factory=dict)

    def check(self, address: str, now: float, known: bool = False) -> None:
        """`known`: a screen that is in already. Strangers cannot use up its guesses."""
        self.at = {a: kept for a, ts in self.at.items() if (kept := [t for t in ts if abs(now - t) < CODE_SECONDS])}
        if len(self.at.get(address, ())) >= TRIES or (not known and sum(map(len, self.at.values())) >= ALL_TRIES):
            raise HTTPException(429, "too many wrong codes: wait ten minutes")

    def wrong(self, address: str, now: float) -> None:
        self.at.setdefault(address, []).append(now)


class Door:
    """Is it our own page that asks? `hosts`: more names this server is reached by."""

    def __init__(self, hosts: Iterable[str] = ()) -> None:
        self._hosts = {h.strip().lower() for h in hosts if h.strip()}

    def door(self, request: Request) -> None:
        host = request.headers.get("host", "")
        if not self.host_ok(host):
            raise HTTPException(
                403,
                f"the family calendar does not answer to {host[:100]!r}: use the server's IP address",
            )
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        origin = request.headers.get("origin")
        if (origin is not None and urlsplit(origin).netloc.lower() != host.lower()) or request.headers.get(
            "sec-fetch-site", "same-origin"
        ) not in ("same-origin", "none"):
            raise HTTPException(403, "only the family's own pages can change something")
        # A form on another site can send these three without the browser asking us first; ours never do.
        kind = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        length = request.headers.get("content-length", "0" if "transfer-encoding" not in request.headers else "1")
        if length != "0" and kind != "application/json" and not kind.startswith("image/"):
            raise HTTPException(415, "send JSON (Content-Type: application/json)")

    def host_ok(self, host: str) -> bool:
        m = re.fullmatch(r"(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9._-]+)(?::[0-9]{1,5})?", host)
        if not m:
            return False
        name = m[1].strip("[]").lower().removesuffix(".")
        if name in self._hosts:
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            pass
        if not all(_NAME.match(part) for part in name.split(".")):
            return False
        return "." not in name or any(name.endswith("." + home) for home in _HOME)


class Access(Door):
    def __init__(
        self,
        store: Store,
        *,
        open_: bool = False,
        hosts: Iterable[str] = (),
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`open_`: everyone is let in. `hosts`: more names this server is reached by."""
        super().__init__(hosts)
        self.store, self.open, self._clock = store, open_, clock
        self._lock = threading.Lock()
        self._codes: dict[str, float] = {}  # join code -> until
        self._asks: dict[str, _Ask] = {}
        self._tries = _Tries()
        self._just_set_up: tuple[str, float] | None = None
        with store.transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE,"
                " name TEXT NOT NULL, added REAL NOT NULL, seen REAL NOT NULL,"
                " renewed REAL NOT NULL)"
            )
            rows = db.execute("SELECT hash, id, name, added, seen, renewed FROM devices").fetchall()
            # A copy from before one was taken out has it still.
            self._out = store.path.with_name(TAKEN_OUT)
            out = taken_out(self._out)
            db.executemany("DELETE FROM devices WHERE hash = ?", [(h,) for h, *_ in rows if h in out])
        self._devices = {h: Device(*rest, eink=h.startswith(_EINK)) for h, *rest in rows if h not in out}

    # ---- one of ours? ----

    async def guard(self, request: Request) -> Device | None:
        """For Depends(): `check`, on the event loop."""
        return self.check(request)

    def check(self, request: Request) -> Device | None:
        """Lets the family's devices through. None: everyone is let in, and this one is not known."""
        self.door(request)
        device = self.device(request)
        if device is None and not self.open:
            raise HTTPException(401, "this screen has not been let in")
        return device

    def device(self, request: Request) -> Device | None:
        token = request.cookies.get(COOKIE)
        if not token:
            return None
        h, now = _hash(token), self._clock()
        d = self._devices.get(h)
        if d and abs(now - d.seen) > 3600:  # also when the clock was ahead for a while
            d = self._devices[h] = replace(d, seen=now)
        return d

    # ---- e-ink frames, which have no browser and no cookie (docs/family-screens.md) ----

    def let_eink_in(self, token: str, name: str) -> None:
        """The frame that holds this token may have the calendar's picture, until someone takes it out."""
        if (h := _EINK + _hash(token)) not in self._devices:
            self._keep(h, name)

    def eink(self, token: str) -> bool:
        """Whether the frame with this token may."""
        h, now = _EINK + _hash(token), self._clock()
        if (d := self._devices.get(h)) and abs(now - d.seen) > 3600:
            self._devices[h] = replace(d, seen=now)
        return d is not None or self.open

    def knows_eink(self, token: str) -> bool:
        """`eink`, when it is not the frame that asks."""
        return self.open or _EINK + _hash(token) in self._devices

    def take_eink_out(self, token: str) -> None:
        if d := self._devices.get(_EINK + _hash(token)):
            self.take_out(d.id)

    def save_seen(self) -> None:
        """When each device was last here; to the hour, and not on the event loop."""
        with self.store.transaction() as db:
            db.executemany("UPDATE devices SET seen = ? WHERE id = ?", [(d.seen, d.id) for d in self.devices()])

    def devices(self) -> list[Device]:
        return sorted(self._devices.copy().values(), key=lambda d: d.added)

    @property
    def set_up(self) -> bool:
        """Also when the settings cannot be read: else the next one to come would be let in as the first."""
        return self.store.record("settings", "family") is not None or bool(self._devices)

    def let_in(self, response: Response, request: Request, name: str) -> Device:
        """A new device: puts its cookie on the response."""
        token = self._add(name)
        self._cookie(response, request, COOKIE, token, COOKIE_SECONDS)
        return self._devices[_hash(token)]

    def _add(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        self._keep(_hash(token), name)
        return token

    def _keep(self, h: str, name: str) -> None:
        now = self._clock()
        d = Device(secrets.token_hex(6), plain_name(name), now, now, now, h.startswith(_EINK))
        with self.store.transaction() as db:
            db.execute("INSERT INTO devices VALUES (?, ?, ?, ?, ?, ?)", (d.id, h, d.name, now, now, now))
            if h in (out := taken_out(self._out)):  # an e-ink frame that is let in again
                outside.keep(self._out, {"hashes": sorted(out - {h})})
        self._devices[h] = d

    def renew(self, response: Response, request: Request) -> None:
        """A browser forgets a cookie after 400 days, also on a wall that shows the page all the time."""
        d, now = self.device(request), self._clock()
        if d and abs(now - d.renewed) > RENEW_SECONDS:
            token = request.cookies[COOKIE]
            with self.store.transaction() as db:
                db.execute("UPDATE devices SET renewed = ? WHERE id = ?", (now, d.id))
            self._devices[_hash(token)] = replace(d, renewed=now)
            self._cookie(response, request, COOKIE, token, COOKIE_SECONDS)

    def take_out(self, id_: str) -> None:
        with self._lock:
            found = [h for h, d in self._devices.items() if d.id == id_]
            if not found:
                raise HTTPException(404, "no such screen")
            others = [d for h, d in self._devices.items() if h not in found and not d.eink]
            if not others and not self.open and not self._devices[found[0]].eink:
                raise HTTPException(409, "this is the only one: without it nobody could get in")
            with self.store.transaction() as db:
                outside.keep(self._out, {"hashes": sorted(taken_out(self._out) | set(found))})
                db.execute("DELETE FROM devices WHERE id = ?", (id_,))
            for h in found:
                del self._devices[h]

    def _cookie(self, response: Response, request: Request, name: str, value: str, seconds: int) -> None:
        response.set_cookie(
            name, value, max_age=seconds, path="/", httponly=True, samesite="lax", secure=scheme(request) == "https"
        )

    # ---- the first one ----

    def first(self, body: bytes) -> bool:
        """Whether this setup may be done. False: it was done with just this a moment ago, and the answer got lost;
        let it in, do nothing again."""
        now, h = self._clock(), hashlib.sha256(body).hexdigest()
        if not self.set_up:
            self._just_set_up = (h, now)
            return True
        if self._just_set_up and self._just_set_up[0] == h and abs(now - self._just_set_up[1]) < CODE_SECONDS:
            return False
        raise HTTPException(409, "the calendar is set up already: scan the code on a screen that is in")

    # ---- a link with a code ----

    def join_code(self) -> tuple[str, float]:
        """A code and how many seconds it works. The same one for a while, so that a wall that draws it again and again
        does not fill the house with keys."""
        with self._lock:
            now = self._clock()
            self._codes = {c: until for c, until in self._codes.items() if _good(until, now)}
            for code, until in self._codes.items():
                if until - now > CODE_SECONDS / 2:
                    return code, until - now
            code = _code(10)
            self._codes[code] = now + CODE_SECONDS
            return code, CODE_SECONDS

    def join(self, code: str, address: str) -> None:
        """Raises unless the code is one of ours."""
        now = self._clock()
        with self._lock:
            self._tries.check(address, now)
            if not _good(self._codes.get(_plain(code), 0), now):
                self._tries.wrong(address, now)
                raise HTTPException(404, "this code is too old: scan a new one")

    # ---- a screen that shows a code ----

    def ask(self, response: Response, request: Request, name: str) -> str:
        now, address = self._clock(), _address(request)
        with self._lock:
            self._asks = {c: a for c, a in self._asks.items() if _good(a.until, now)}
            mine = [c for c, a in self._asks.items() if a.address == address and not a.token]
            for old in mine[:-9]:  # behind a proxy the whole house has one address
                del self._asks[old]
            if len(self._asks) >= MAX_ASKING:
                raise HTTPException(429, "too many are asking: wait ten minutes")
            code, secret = _code(6), secrets.token_urlsafe(32)
            self._asks[code] = _Ask(plain_name(name), now + CODE_SECONDS, _hash(secret), address)
        self._cookie(response, request, ASK_COOKIE, secret, CODE_SECONDS)
        return code

    def answered(self, response: Response, request: Request, code: str) -> bool:
        """Whether the screen that asked has been let in; then the response has its cookie."""
        with self._lock:
            a = self._asks.get(_plain(code))
            if a is None or not _good(a.until, self._clock()) or _hash(request.cookies.get(ASK_COOKIE, "")) != a.secret:
                raise HTTPException(404, "this code is too old")
            if not a.token:
                return False
            self._cookie(response, request, COOKIE, a.token, COOKIE_SECONDS)
            return True

    def let(self, code: str, address: str) -> str:
        """Lets in the screen that shows this code; answers its name."""
        now = self._clock()
        with self._lock:
            self._tries.check(address, now, known=True)
            a = self._asks.get(_plain(code))
            if a is None or not _good(a.until, now):
                self._tries.wrong(address, now)
                raise HTTPException(404, "no screen shows this code now")
            a.token = a.token or self._add(a.name)
            return a.name


def scheme(request: Request) -> str:
    """https also when a proxy in front of us speaks it."""
    said = request.headers.get("x-forwarded-proto", "").partition(",")[0].strip().lower()
    return said if said in ("http", "https") else request.url.scheme


def plain_name(name: str) -> str:
    """A device's name as it can be kept and shown: no half letters, no control characters."""
    name = "".join(c if c.isprintable() else " " for c in name[:1000].encode("utf-8", "replace").decode())
    return " ".join(name.split())[:60] or "?"


def _good(until: float, now: float) -> bool:
    """Whether a code still works. One made while the clock was ahead does not work until then."""
    return 0 < until - now <= CODE_SECONDS


def device_name(agent: str) -> str:
    """What to call a device that came in with a link."""
    for sign, name in (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("SMART-TV", "TV"),
        ("Android TV", "TV"),
        ("Mobile", "Android phone"),
        ("Android", "Android tablet"),
        ("CrOS", "Chromebook"),
        ("Windows", "Windows PC"),
        ("Macintosh", "Mac"),
        ("Linux", "Linux PC"),
    ):
        if sign in agent:
            return name
    return "Browser"


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def _code(size: int) -> str:
    return "".join(secrets.choice(_LETTERS) for _ in range(size))


def _plain(code: str) -> str:
    """As people type it."""
    return re.sub(r"[^A-Z0-9]", "", code[:40].upper()).translate(str.maketrans("01", "OI"))
