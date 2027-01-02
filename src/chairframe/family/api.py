"""The family calendar over HTTP (docs/family.md).

Family(data_dir, ...)          everything put together, for app.py: `.router`, `start()`, `stop()`
router(store, access, view)    the addresses
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from typing import Any

import segno
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import fields, recur, weather
from .access import Access, device_name, plain_name, scheme
from .backup import Backup
from .feeds import Feeds
from .fields import Bad
from .history import History
from .outside import Rounds
from .reminders import Reminders
from .store import Store
from .view import MAX_DAYS, View

log = logging.getLogger(__name__)

PAGES = Path(__file__).parent.parent / "static" / "family"
MAX_WAIT = 25.0
MAX_WAITING = 200  # requests; more get their answer at once
MAX_OPS, MAX_OPS_BYTES = 1000, 8 * 1024 * 1024
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PEOPLE = 30
_NO_STORE = {"Cache-Control": "no-store"}
_PAGE = {"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
_COLORS = ("#d6336c", "#1971c2", "#2f9e44", "#e8590c", "#7048e8", "#0c8599", "#f08c00", "#c2255c")


class Bell:
    """Lets many requests wait for the store on the event loop, without a thread each."""

    def __init__(self, store: Store) -> None:
        self._store, self._lock = store, threading.Lock()
        self._waiting: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        store.listen(self._ring)

    async def wait(self, after: int, seconds: float) -> None:
        me = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            if len(self._waiting) >= MAX_WAITING:
                return
            self._waiting.add(me)
        try:
            if self._store.rev == after:  # looked at only now that a change would be heard
                await asyncio.wait_for(me[1].wait(), seconds)
        except (TimeoutError, asyncio.CancelledError):  # cancelled: the server is stopping, so answer now
            pass
        finally:
            with self._lock:
                self._waiting.discard(me)

    def _ring(self) -> None:
        with self._lock:
            for loop, event in self._waiting:
                with contextlib.suppress(RuntimeError):  # the server is stopping
                    loop.call_soon_threadsafe(event.set)


class Pages:
    """static/family/. The version is that of all the files together: when it changes, open pages load the new ones."""

    def __init__(self, folder: Path) -> None:
        self._folder, self._lock = folder, threading.Lock()
        self._looked, self._stamp = 0.0, ()
        self._files: dict[str, bytes] = {}
        self.version = ""

    def look(self) -> str:
        """The version; looks at the folder at most every other second."""
        with self._lock:
            if self._looked and time.monotonic() - self._looked < 2:
                return self.version
            self._looked = time.monotonic()
            found = sorted(p for p in self._folder.rglob("*") if p.is_file() and not p.name.startswith("."))
            stamp = tuple((str(p), (s := p.stat()).st_mtime_ns, s.st_size) for p in found)
            if stamp != self._stamp or not self.version:
                self._files = {p.relative_to(self._folder).as_posix(): p.read_bytes() for p in found}
                h = hashlib.sha256()
                for name, data in self._files.items():
                    h.update(f"{name}\0{len(data)}\0".encode() + data)
                self._stamp, self.version = stamp, h.hexdigest()[:12]
            return self.version

    def get(self, name: str) -> bytes | None:
        version = self.look()
        data = self._files.get(name)
        return data.replace(b"{{VERSION}}", version.encode()) if data and name == "index.html" else data


def router(
    store: Store,
    access: Access,
    view: View,
    *,
    pages: Path = PAGES,
    phone_host: Callable[[Request], str | None] = lambda request: None,
) -> APIRouter:
    """`phone_host`: an address of this server that works on a phone, when it is better than the one it was asked at."""
    api, bell, page = APIRouter(), Bell(store), Pages(pages)
    ours, door = [Depends(access.guard)], [Depends(_async(access.door))]

    # ---- reading and editing ----

    @api.get("/api/family/hello", dependencies=door)
    async def hello(request: Request) -> Response:
        known = access.open or access.device(request) is not None
        out = {"set_up": access.set_up, "known": known, "time": view.time(), "page": await run_in_threadpool(page.look)}
        if access.set_up:
            out |= {"today": view.now().date().isoformat(), "week_start": store.settings()["week_start"]}
        r = _json(out)
        await run_in_threadpool(access.renew, r, request)
        return r

    @api.get("/api/family/rev", dependencies=ours)
    async def rev(request: Request, after: int | None = None, wait: float = 0) -> Response:
        if after is not None and wait > 0:
            await bell.wait(after, min(wait, MAX_WAIT))
        r = _json({"rev": store.rev, "time": view.time(), "page": await run_in_threadpool(page.look)})
        await run_in_threadpool(access.renew, r, request)
        return r

    @api.get("/api/family/view", dependencies=ours)
    def read(request: Request) -> Response:
        try:
            first, last = (date.fromisoformat(fields.day(request.query_params.get(k))) for k in ("from", "to"))
        except Bad:
            raise HTTPException(422, "from and to: dates, YYYY-MM-DD") from None
        if not 0 < (last - first).days <= MAX_DAYS:
            raise HTTPException(422, f"from and to: 1 to {MAX_DAYS} days apart")
        return _json(view.read(first, last))

    @api.post("/api/family/ops", dependencies=ours)
    async def ops(request: Request) -> Response:
        body = await _object(request, MAX_OPS_BYTES)
        client, todo = body.get("client"), body.get("ops")
        if not isinstance(client, str) or not fields.KEY.fullmatch(client) or client.startswith("sync:"):
            raise HTTPException(422, "client: a name for this page, letters and digits")
        if not isinstance(todo, list) or len(todo) > MAX_OPS:
            raise HTTPException(422, f"ops: a list of at most {MAX_OPS}")
        for op in todo:
            if isinstance(op, dict) and not op.get("id"):
                op["id"] = ""  # needed here: without it a repeated one cannot be told from a new one

        device = access.device(request)

        def save() -> Response:
            results = store.apply(client, todo, tz=store.settings()["tz"], who=device.name if device else "")
            return _json({"rev": store.rev, "results": results})

        return await _saving(save)

    @api.get("/api/family/recipes/{key}", dependencies=ours)
    def recipe(key: str) -> Response:
        if (r := store.get("recipes", key)) is None:
            raise HTTPException(404, "there is no such recipe")
        return _json({"servings": None, "ingredients": [], "steps": "", "link": ""} | r | {"key": key})

    @api.get("/api/family/search", dependencies=ours)
    def search(q: str = "") -> Response:
        return _json(view.search(q[:200]))

    @api.get("/api/family/places", dependencies=ours)
    def places(q: str = "") -> Response:
        q = q.strip()[:100]
        if len(q) < 2:
            return _json({"places": []})
        try:
            return _json({"places": weather.places(q, store.settings()["lang"])})
        except weather.NoAnswer:
            raise HTTPException(503, "no answer from Open-Meteo: is the server on the internet?") from None

    # ---- the first start ----

    @api.post("/api/family/setup", dependencies=door)
    async def setup(request: Request) -> Response:
        raw = await _body(request, 64 * 1024)
        body = _parsed(raw)
        folk = body.get("people")
        if not isinstance(folk, list) or not 0 < len(folk) <= MAX_PEOPLE or not all(isinstance(p, dict) for p in folk):
            raise HTTPException(422, f"people: 1 to {MAX_PEOPLE}")

        def save() -> Response:
            r = _json({"ok": True})
            with store.transaction():  # two at the same moment: one is the first
                if access.first(raw):
                    results = store.apply(
                        "setup",
                        _first_ops(body, folk),
                        who=plain_name(said) if (said := str(body.get("device") or "")) else "",
                    )
                    if wrong := [a["error"] for a in results if "error" in a]:
                        raise HTTPException(422, wrong[0])
                access.let_in(r, request, str(body.get("device") or device_name(request.headers.get("user-agent", ""))))
            return r

        return await _saving(save)

    # ---- letting others in ----

    def link(request: Request, path: str) -> str:
        return f"{scheme(request)}://{phone_host(request) or request.headers.get('host', '')}{path}"

    @api.post("/api/family/join", dependencies=ours)
    def join_link(request: Request) -> Response:
        code, seconds = access.join_code()
        url = link(request, f"/family/join/{code}")
        qr = "data:image/svg+xml;base64," + base64.b64encode(_qr(url)).decode()
        return _json({"url": url, "qr": qr, "code": code, "seconds": int(seconds)})

    @api.get("/api/family/join.svg", dependencies=ours)
    def join_svg(request: Request) -> Response:
        code, _ = access.join_code()
        return Response(_qr(link(request, f"/family/join/{code}")), media_type="image/svg+xml", headers=_NO_STORE)

    @api.get("/family/join/{code}", dependencies=door)
    def join(request: Request, code: str) -> Response:
        r = RedirectResponse("/family", 303, headers=_NO_STORE | {"Referrer-Policy": "no-referrer"})
        if access.device(request):
            return r
        try:
            access.join(code, _address(request))
        except HTTPException as e:
            return HTMLResponse(_TOO_OLD, e.status_code, headers=_NO_STORE)
        access.let_in(r, request, device_name(request.headers.get("user-agent", "")))
        return r

    @api.post("/api/family/ask", dependencies=door)
    async def ask(request: Request) -> Response:
        body = await _object(request, 4096)
        if not access.set_up:
            raise HTTPException(409, "the calendar is not set up yet")
        r = _json({})
        code = access.ask(r, request, str(body.get("name") or device_name(request.headers.get("user-agent", ""))))
        return _json({"ask": code}, like=r)

    @api.get("/api/family/ask/{code}", dependencies=door)
    async def answered(request: Request, code: str) -> Response:
        r = _json({})
        return _json({"known": access.answered(r, request, code)}, like=r)

    @api.post("/api/family/let-in", dependencies=ours)
    async def let_in(request: Request) -> Response:
        body = await _object(request, 4096)
        name = await run_in_threadpool(access.let, str(body.get("code", "")), _address(request))
        return _json({"ok": True, "name": name})

    @api.get("/api/family/devices", dependencies=ours)
    def devices(request: Request) -> Response:
        access.save_seen()
        me = access.device(request)
        return _json(
            {
                "devices": [
                    {
                        "id": d.id,
                        "name": d.name,
                        "added": d.added,
                        "seen": d.seen,
                        "me": bool(me and me.id == d.id),
                        "eink": d.eink,
                    }
                    for d in access.devices()
                ]
            }
        )

    @api.delete("/api/family/devices/{id_}", dependencies=ours)
    def take_out(id_: str) -> Response:
        try:
            access.take_out(id_)
        except OSError as e:
            log.error("a screen could not be taken out: %s", e)
            raise HTTPException(503, "the server could not save it: is its disk full?") from None
        return _json({"ok": True})

    # ---- a school note ----

    @api.post("/api/family/notes", dependencies=ours)
    async def notes(request: Request, lang: str = "") -> Response:
        if not request.headers.get("content-type", "").startswith("image/"):
            raise HTTPException(415, "send the photo as the body (Content-Type: image/jpeg)")
        photo = await _body(request, MAX_PHOTO_BYTES)
        try:
            ocr = importlib.import_module(".ocr", __package__)
        except ImportError:
            raise HTTPException(501, "this server cannot read photos") from None
        try:
            return _json(await run_in_threadpool(ocr.read, photo, lang if lang in ("en", "nb") else ""))
        except ocr.NotInstalled as e:
            raise HTTPException(501, str(e)) from None
        except ocr.Busy as e:
            raise HTTPException(429, str(e)) from None
        except ocr.ReadError as e:
            raise HTTPException(422, str(e)) from None

    # ---- the pages ----

    @api.get("/family", dependencies=door)
    def family(request: Request) -> Response:
        html = page.get("index.html")
        if html is None:
            return HTMLResponse("<!doctype html><title>ChairFrame</title><p>The page is not here yet.", 503)
        r = _file(request, html, "text/html; charset=utf-8", _PAGE)
        if access.open and access.set_up and not access.device(request):
            # So that a family that lost every cookie gets in again: FAMILY_OPEN=1, open the page, take it away.
            access.let_in(r, request, device_name(request.headers.get("user-agent", "")))
        return r

    @api.get("/family/static/{name:path}")
    def static(request: Request, name: str, v: str = "") -> Response:
        data = page.get(name)
        if data is None or name == "index.html":
            raise HTTPException(404)
        kind = {".js": "text/javascript", ".woff2": "font/woff2", ".webmanifest": "application/manifest+json"}.get(
            Path(name).suffix
        ) or (mimetypes.guess_type(name)[0] or "application/octet-stream")
        kind += "; charset=utf-8" if kind.startswith("text/") else ""
        keep = "no-cache"
        if v and v == page.version:
            keep = "public, max-age=31536000, immutable"
        elif name.startswith("fonts/"):  # asked for by the style sheet, without a version
            keep = "public, max-age=604800"
        return _file(request, data, kind, {"Cache-Control": keep, "X-Content-Type-Options": "nosniff"})

    return api


_TOO_OLD = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>ChairFrame</title><body style="font:20px/1.5 sans-serif;margin:3em auto;max-width:22em;padding:0 1em">
<p>This code is too old. Open <b>Phone</b> on the wall again and scan the new one.
<p lang=nb>Denne koden er for gammel. Åpne <b>Mobil</b> på veggen igjen og skann den nye."""


def _first_ops(body: dict[str, Any], folk: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lang = body.get("lang") if body.get("lang") in ("en", "nb") else "en"
    tz = body.get("tz")
    if not tz or tz == "UTC":  # what an old browser says when it does not know
        tz = os.environ.get("TZ", "")
    try:
        recur.zone(tz)
    except ValueError:
        tz = "UTC"
    ops = [
        {
            "coll": "settings",
            "key": "family",
            "set": {"name": body.get("name") or "", "tz": tz, "lang": lang, "week_start": body.get("week_start") or 0},
        },
        {
            "coll": "lists",
            "key": f"l{secrets.token_hex(5)}",
            "set": {"title": "Handleliste" if lang == "nb" else "Groceries", "order": 0},
        },
    ]
    for i, p in enumerate(folk):
        color = p.get("color") or _COLORS[i % len(_COLORS)]
        values = {"name": p.get("name"), "color": color, "child": bool(p.get("child")), "order": i}
        ops.append({"coll": "people", "key": f"p{secrets.token_hex(5)}", "set": values})
    return ops


def _async(check: Callable[[Request], None]) -> Callable[..., Any]:
    async def f(request: Request) -> None:  # on the event loop: a thread for every request would cost more
        check(request)

    return f


async def _saving(save: Callable[[], Response]) -> Response:
    try:
        return await run_in_threadpool(save)
    except sqlite3.Error as e:  # the disk is full or gone; the page keeps the edit and tries again
        log.error("the family calendar could not be saved: %s", e)
        raise HTTPException(503, "the server could not save it: is its disk full?") from None


async def _body(request: Request, limit: int) -> bytes:
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > limit:
            raise HTTPException(413, f"too big: at most {limit // 1024} kB")
    return bytes(out)


def _parsed(raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        raise HTTPException(400, "not JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "not a JSON object")
    return body


async def _object(request: Request, limit: int) -> dict[str, Any]:
    return _parsed(await _body(request, limit))


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


def _qr(url: str) -> bytes:
    out = io.BytesIO()
    segno.make(url, error="m", micro=False).save(out, kind="svg", scale=8, border=4, light="#fff", dark="#000")
    return out.getvalue()


def _file(request: Request, data: bytes, kind: str, headers: dict[str, str]) -> Response:
    tag = f'"{hashlib.sha256(data).hexdigest()[:16]}"'
    asked = re.split(r"\s*,\s*", request.headers.get("if-none-match", "").replace("W/", ""))
    if tag in asked:
        return Response(status_code=304, headers=headers | {"ETag": tag})
    return Response(data, media_type=kind, headers=headers | {"ETag": tag})


def _json(data: Any, like: Response | None = None) -> Response:
    """`like`: with the cookies of this one."""
    r = Response(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), media_type="application/json", headers=_NO_STORE
    )
    if like:
        r.raw_headers += [h for h in like.raw_headers if h[0] == b"set-cookie"]
    return r


class Family:
    """The store, who may open it, the sync and the addresses."""

    def __init__(
        self,
        data_dir: Path,
        *,
        open_: bool = False,
        hosts: Iterable[str] = (),
        clock: Callable[[], float] = time.time,
        phone_host: Callable[[Request], str | None] = lambda request: None,
        durable: bool = True,
    ) -> None:
        self.store = Store(data_dir / "family.sqlite3", clock=clock, durable=durable)
        try:
            self.store.mend()
            self.access = Access(self.store, open_=open_, hosts=hosts, clock=clock)
            sync = _part("sync")
            self.syncer = sync.Syncer(self.store, data_dir) if sync else None
            feeds = Feeds(self.store, data_dir / "family-feeds", clock)
            forecast = weather.Weather(self.store, data_dir / "family-weather.json", clock)
            self.outside = Rounds(self.store, feeds, forecast)
            accounts_now = self.syncer.accounts if self.syncer else lambda: []
            invited = self.syncer.invited if self.syncer else dict
            self.view = View(self.store, clock, accounts_now, feeds, forecast, invited)
            self.router = router(self.store, self.access, self.view, phone_host=phone_host)
            if self.syncer and (accounts := _part("accounts_api")):
                self.router.include_router(accounts.router(self.syncer, self.access.guard))
            self.reminders = Reminders(self.store, clock)
            parts = (History(self.store), Backup(self.store, self.syncer, clock), self.reminders)
            self.router.include_router(importlib.import_module(".records_api", __package__).router(self.access, *parts))
        except BaseException:
            self.store.close()
            raise

    def start(self) -> None:
        self.outside.start()
        self.reminders.start()
        if self.syncer:
            self.syncer.start()

    def stop(self) -> None:
        self.outside.stop()
        self.reminders.stop()
        if self.syncer:
            self.syncer.stop()
        self.access.save_seen()
        self.store.close()


def _part(name: str) -> Any:
    """A part that may not be there."""
    if importlib.util.find_spec(f"{__package__}.{name}") is None:
        return None
    try:
        return importlib.import_module(f".{name}", __package__)
    except ImportError:
        log.exception("the family calendar runs without %s", name)
        return None
