"""Getting a file from an address that people typed in, safely, and keeping the last good answer.

Only http, https and webcal; a limit on time, size and redirects; no redirect from the internet into the house, or
from https to http. Calendar addresses are secrets: they are in no message, no log line and no file name, and go over
the internet in clear text only when they say http:// themselves.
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
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from .. import __version__

log = logging.getLogger(__name__)

AGENT = f"ChairFrame-Server/{'.'.join(__version__.split('.')[:2])}"
REDIRECTS = 5
KEEP_DAYS = 14  # an answer nobody has asked for in this long is deleted
_HOST = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9._-]*[A-Za-z0-9_.])?")
_HOME = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]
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


def clean(url: str) -> str:
    """The tidy address for what people typed; Failed("address") when it is not one. webcal:// stays: it is https, and
    http only for a machine in the house that has no https."""
    tidy = _tidy(url)
    if tidy is None:  # raised here, so that no other error, with the address in its text, hangs on to it
        raise Failed("address")
    return tidy


def _tidy(url: str) -> str | None:
    text = "".join(url.split())
    if "://" not in text and "." in text.partition("/")[0]:
        text = "https://" + text
    try:
        u = urlsplit(text)
        host, port, scheme = u.hostname or "", u.port, u.scheme.lower()
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host)}]"
        else:
            host = host.encode("idna").decode("ascii")
            if not _HOST.fullmatch(host):
                return None
        login = quote(u.netloc.rpartition("@")[0], safe="%:!$&'()*+,;=-._~")
        path, query = (quote(x, safe="%/:=&?~+!$,;'@()*[]-._") for x in (u.path or "/", u.query))
    except ValueError:  # also a UnicodeError
        return None
    if scheme not in ("http", "https", "webcal", "webcals"):
        return None
    netloc = (login + "@" if login else "") + host + (f":{port}" if port else "")
    return urlunsplit((scheme, netloc, path, query, ""))


def _addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    found = (ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None))
    return [getattr(ip, "ipv4_mapped", None) or ip for ip in found]


def _inside(host: str) -> bool | None:
    """Whether this is a machine in the house (or this one); None when the name is not known here."""
    try:
        return any(not ip.is_global for ip in _addresses(host))
    except (OSError, ValueError):
        return None


def _at_home(ip: str) -> bool:
    """Whether what is sent to this address stays in the house."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_loopback or a.is_link_local or any(a in n for n in _HOME if n.version == a.version)


class _Line:
    """One request's connections: all are cut when its time is up, however slowly the other side still talks."""

    def __init__(self, until: float, only_home: bool) -> None:
        self.until, self.only_home, self.over = until, only_home, False
        self._open: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(max(0.0, until - time.monotonic()), self._cut)
        self._timer.daemon = True

    def __enter__(self) -> _Line:
        self._timer.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._timer.cancel()
        with self._lock:
            for s in self._open:
                s.close()
            self._open.clear()

    def _cut(self) -> None:
        with self._lock:
            self.over = True
            for s in self._open:
                with suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)

    def left(self) -> float:
        left = self.until - time.monotonic()
        if left <= 0 or self.over:
            raise Failed("silent")
        return min(10.0, left)

    def dial(self, address: tuple[str, int], *_: object) -> socket.socket:
        """Like socket.create_connection, but all the tries together have one time limit."""
        for family, kind, proto, _name, where in socket.getaddrinfo(*address, 0, socket.SOCK_STREAM):
            if self.only_home and not _at_home(str(where[0])):
                continue
            s = socket.socket(family, kind, proto)
            try:
                s.settimeout(self.left())
                s.connect(where)
                with self._lock:
                    if self.over:
                        raise Failed("silent")
                    self._open.append(s.dup())  # a copy still reaches the connection when TLS has taken the first one
            except OSError:
                s.close()
                continue
            except BaseException:
                s.close()
                raise
            return s
        raise OSError("no connection")


class _Plain(http.client.HTTPConnection):
    def __init__(self, line: _Line, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = line.dial


class _Secure(http.client.HTTPSConnection):
    def __init__(self, line: _Line, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = line.dial


class _Web(urllib.request.HTTPSHandler):
    """http and https over a _Line."""

    def __init__(self, line: _Line) -> None:
        self._safe = ssl.create_default_context()
        super().__init__(context=self._safe)
        self._line = line

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(partial(_Plain, self._line), req)  # type: ignore[arg-type]

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(partial(_Secure, self._line), req, context=self._safe)  # type: ignore[arg-type]

    http_request = urllib.request.AbstractHTTPHandler.do_request_


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # _get() follows them itself


def _opener(line: _Line) -> urllib.request.OpenerDirector:
    """Only http and https: urllib's usual one also opens files."""
    o = urllib.request.OpenerDirector()
    for h in (_Web(line), _Stay(), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        o.add_handler(h)
    if not line.only_home:  # a proxy is another way out of the house
        o.add_handler(urllib.request.ProxyHandler())
    return o


def get(url: str, *, seconds: float, most: int, headers: dict[str, str] | None = None) -> Answer:
    """What is at the address, or Failed."""
    until = time.monotonic() + seconds
    tidy = clean(url)
    scheme, rest = tidy.split(":", 1)
    if not scheme.startswith("webcal"):
        return _get(tidy, until, most, headers or {})
    try:
        return _get("https:" + rest, until, most, headers or {})
    except Failed as e:
        if scheme == "webcals" or e.why != "silent" or e.status or time.monotonic() > until:
            raise
    # Old programs in the house have no https. The secret in the address must not leave it in clear text.
    return _get("http:" + rest, until, most, headers or {}, only_home=True)


def _get(url: str, until: float, most: int, headers: dict[str, str], only_home: bool = False) -> Answer:
    failed = Failed("silent")
    try:
        with _Line(until, only_home) as line:
            return _ask(url, line, most, headers)
    except Failed as e:
        failed = e
    except (OSError, http.client.HTTPException, ValueError, zlib.error):
        pass
    raise Failed(failed.why, failed.status)  # a new one, without the cause: its text can have the address in it


def _ask(url: str, line: _Line, most: int, headers: dict[str, str]) -> Answer:
    opener = _opener(line)
    for _ in range(REDIRECTS + 1):
        u = urlsplit(url)
        send = {"User-Agent": AGENT, "Accept": "*/*", "Accept-Encoding": "gzip", **headers}
        if "@" in u.netloc:  # https://name:password@host/
            login, _, bare = u.netloc.rpartition("@")
            send["Authorization"] = "Basic " + base64.b64encode(unquote(login).encode()).decode()
            url = urlunsplit(u._replace(netloc=bare))
        try:
            with opener.open(urllib.request.Request(url, headers=send), timeout=line.left()) as r:
                if r.status != 200:
                    raise Failed("silent", r.status)
                kept = {k.lower(): v for k, v in r.headers.items()}
                body = _body(r, line.until, most, kept.get("content-encoding", ""))
                line.left()  # a connection that was cut looks like the end of the answer
                return Answer(200, body, kept)
        except urllib.error.HTTPError as e:
            with e:
                line.left()
                if e.code == 304:
                    return Answer(304, headers={k.lower(): v for k, v in e.headers.items()})
                if e.code in (301, 302, 303, 307, 308) and (to := e.headers.get("Location")):
                    url = _follow(url, to)
                    continue
                raise Failed("gone" if e.code in (400, 401, 403, 404, 410) else "silent", e.code) from None
    raise Failed("silent")


def _follow(url: str, to: str) -> str:
    was = urlsplit(url)
    new = clean(urljoin(url, to))
    if new.startswith("webcal"):
        new = "https:" + new.split(":", 1)[1]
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
    data: bytes | bytearray = got
    if data[:2] == b"\x1f\x8b" or encoding.lower() in ("gzip", "x-gzip", "deflate"):  # some pack it without saying so
        z = zlib.decompressobj(47 if data[:1] in (b"\x1f", b"\x78") else -15)
        data = z.decompress(data, most + 1)
        if len(data) > most:
            raise Failed("big")
        if not z.eof:
            raise Failed("silent")
    return bytes(data)


class Kept:
    """The last good answers, in files that only the server can read."""

    def __init__(self, folder: Path, clock: Callable[[], float]) -> None:
        self.folder, self._clock = folder, clock

    def _path(self, key: str) -> Path:
        return self.folder / (hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:40] + ".kept")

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
