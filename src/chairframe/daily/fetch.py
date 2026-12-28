"""Getting a file from an address that people typed in, safely, and keeping the last good answer.

Only http, https and webcal; a limit on time, size and redirects; no redirect from the internet into the house, or
from https to http. Calendar addresses are secrets: they are in no message, no log line and no file name.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import ipaddress
import json
import logging
import os
import secrets
import socket
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from .. import __version__

log = logging.getLogger(__name__)

AGENT = f"ChairFrame-Server/{'.'.join(__version__.split('.')[:2])}"
REDIRECTS = 5
KEEP_DAYS = 14  # an answer nobody has asked for in this long is deleted
Why = Literal["silent", "gone", "page", "big", "address"]


class Failed(Exception):
    """No answer that can be used. `why` is all there is to say: the address must not end up in a log."""

    def __init__(self, why: Why, status: int = 0) -> None:
        super().__init__(f"{why} {status}" if status else why)
        self.why, self.status = why, status


@dataclass(slots=True)
class Answer:
    status: int  # 200, or 304: what you have is still right
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)  # names in small letters


def clean(url: str) -> list[str]:
    """The addresses to try for what people typed, the best first; Failed("address") when it is not one."""
    text = "".join(url.split())
    if "://" not in text and "." in text.partition("/")[0]:
        text = "https://" + text
    try:
        u = urlsplit(text)
        host, port = (u.hostname or "").encode("idna").decode("ascii"), u.port
    except ValueError:  # also a UnicodeError
        raise Failed("address") from None
    scheme = u.scheme.lower()
    if scheme not in ("http", "https", "webcal", "webcals") or not host:
        raise Failed("address")
    host = f"[{host}]" if ":" in host else host
    netloc = (u.netloc.rpartition("@")[0] + "@" if "@" in u.netloc else "") + host + (f":{port}" if port else "")
    path, query = (quote(x, safe="%/:=&?~+!$,;'@()*[]-._") for x in (u.path or "/", u.query))
    # webcal says nothing about http or https; most answer https, and some old ones only http
    schemes = {"webcal": ("https", "http"), "webcals": ("https",)}.get(scheme, (scheme,))
    return [urlunsplit((s, netloc, path, query, "")) for s in schemes]


def _inside(host: str) -> bool | None:
    """Whether this is a machine in the house (or this one); None when the name is not known here."""
    try:
        found = {ipaddress.ip_address(a[4][0].partition("%")[0]) for a in socket.getaddrinfo(host, None)}
    except (OSError, ValueError):
        return None
    return any(not ip.is_global for ip in found)


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # get() follows them itself


def _opener() -> urllib.request.OpenerDirector:
    """Only http and https: urllib's usual one also opens files."""
    o = urllib.request.OpenerDirector()
    for h in (urllib.request.ProxyHandler, urllib.request.HTTPHandler, urllib.request.HTTPSHandler, _Stay,
              urllib.request.HTTPDefaultErrorHandler, urllib.request.HTTPErrorProcessor):  # fmt: skip
        o.add_handler(h())
    return o


def get(url: str, *, seconds: float, most: int, headers: dict[str, str] | None = None) -> Answer:
    """What is at the address, or Failed."""
    until = time.monotonic() + seconds
    tries = clean(url)
    for i, u in enumerate(tries):
        try:
            return _get(u, until, most, headers or {})
        except Failed as e:
            if e.why != "silent" or e.status or i == len(tries) - 1 or time.monotonic() > until:
                raise
    raise Failed("address")


def _get(url: str, until: float, most: int, headers: dict[str, str]) -> Answer:
    opener = _opener()
    for _ in range(REDIRECTS + 1):
        u = urlsplit(url)
        send = {"User-Agent": AGENT, "Accept": "*/*", "Accept-Encoding": "gzip", **headers}
        if "@" in u.netloc:  # https://name:password@host/
            login, _, bare = u.netloc.rpartition("@")
            send["Authorization"] = "Basic " + base64.b64encode(unquote(login).encode()).decode()
            url = urlunsplit(u._replace(netloc=bare))
        left = until - time.monotonic()
        if left <= 0:
            raise Failed("silent")
        try:
            with opener.open(urllib.request.Request(url, headers=send), timeout=min(10.0, left)) as r:
                if r.status != 200:
                    raise Failed("silent", r.status)
                kept = {k.lower(): v for k, v in r.headers.items()}
                return Answer(200, _body(r, until, most, kept.get("content-encoding", "")), kept)
        except urllib.error.HTTPError as e:
            with e:
                if e.code == 304:
                    return Answer(304, headers={k.lower(): v for k, v in e.headers.items()})
                if e.code in (301, 302, 303, 307, 308) and (to := e.headers.get("Location")):
                    url = _follow(url, to)
                    continue
                gone = e.code in (400, 401, 403, 404, 410)
                raise Failed("gone" if gone else "silent", e.code) from None
        except (OSError, http.client.HTTPException, ValueError, zlib.error):
            raise Failed("silent") from None  # without the cause: its text can have the address in it
    raise Failed("silent")


def _follow(url: str, to: str) -> str:
    was = urlsplit(url)
    new = clean(urljoin(url, to))[0]
    u = urlsplit(new)
    if was.scheme == "https" and u.scheme != "https":
        raise Failed("silent")
    if u.hostname != was.hostname and _inside(u.hostname or "") and not _inside(was.hostname or ""):
        raise Failed("silent")
    return new


def _body(r: http.client.HTTPResponse, until: float, most: int, encoding: str) -> bytes:
    if (r.length or 0) > most:
        raise Failed("big")
    got = bytearray()
    while chunk := r.read1(65536):
        got += chunk
        if len(got) > most:
            raise Failed("big")
        if time.monotonic() > until:
            raise Failed("silent")
    if r.length:  # the line went dead before the end
        raise Failed("silent")
    data = bytes(got)
    if data[:2] == b"\x1f\x8b" or encoding.lower() in ("gzip", "x-gzip", "deflate"):  # some pack it without saying so
        z = zlib.decompressobj(47 if data[:1] in (b"\x1f", b"\x78") else -15)
        data = z.decompress(data, most + 1)
        if len(data) > most:
            raise Failed("big")
        if not z.eof:
            raise Failed("silent")
    return data


class Kept:
    """The last good answers, in files that only the server can read."""

    def __init__(self, folder: Path, clock: Callable[[], float]) -> None:
        self.folder, self._clock = folder, clock

    def _path(self, key: str) -> Path:
        return self.folder / (hashlib.sha256(key.encode()).hexdigest()[:40] + ".kept")

    def read(self, key: str) -> tuple[dict[str, Any], bytes] | None:
        try:
            head, _, body = self._path(key).read_bytes().partition(b"\n")
            meta = json.loads(head)
            return {**meta, "at": float(meta["at"])}, gzip.decompress(body)
        except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error):
            return None

    def write(self, key: str, meta: dict[str, Any], body: bytes) -> None:
        path = self._path(key)
        tmp = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self.folder, 0o700)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(json.dumps(meta).encode() + b"\n" + gzip.compress(body, 5))
            os.replace(tmp, path)
        except OSError as e:
            log.warning("cannot keep an answer for the morning page: %s", e.strerror)
            with suppress(OSError):
                tmp.unlink(missing_ok=True)

    def forget(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def tidy(self, used: set[str]) -> None:
        """Marks the answers in use, and deletes those that have not been for KEEP_DAYS."""
        now = self._clock()
        mine = {self._path(k) for k in used}
        with suppress(OSError):
            for p in self.folder.iterdir():
                if p in mine:
                    os.utime(p, (now, now))
                elif p.suffix in (".kept", ".tmp") and now - p.stat().st_mtime > KEEP_DAYS * 86400:
                    p.unlink(missing_ok=True)
