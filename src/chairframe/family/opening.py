"""Opening the calendar, and what is said when it cannot be opened (docs/family.md, When it cannot be opened).

Opening(data_dir, ready=…, open_=…, hosts=…, clock=…, phone_host=…)
    .family                 api.Family, or None; `ready` hears of each one before anybody can reach it
    .route                  every address of the calendar, for app.py; while there is none, they answer 503 and say why
    .start(), .stop()

Whatever goes wrong with the calendar ends here: the photos go on without it.

A damaged database is kept, never written over. An empty one, or none, beside copies of an earlier calendar is not taken
for a new home: whoever came first on the network would then set it up. A person who was let in chooses a copy to go
back to, or a new calendar; who that is, the copies know.
"""

from __future__ import annotations

import html
import json
import logging
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response
from starlette.routing import BaseRoute, Match
from starlette.types import Receive, Scope, Send

from .access import COOKIE, TAKEN_OUT, Door, _hash, taken_out
from .store import copies

log = logging.getLogger(__name__)

DAMAGED, EMPTY, UNAVAILABLE = "damaged", "empty", "unavailable"
AGAIN = 10.0  # seconds between tries when it may be over by itself: the disk is not there yet
AHEAD = 1_000_000  # revisions: more than anyone has made since the copy, which phones may have seen
_NO_STORE = {"Cache-Control": "no-store"}
_WHY = {
    DAMAGED: "The family calendar's file is damaged. It is kept, and nothing is written to it.",
    EMPTY: "The family calendar's file is empty or gone, but there are copies of the calendar from before.",
    UNAVAILABLE: "The family calendar cannot be opened just now. The server's log says why.",
}


class Opening:
    def __init__(
        self,
        data_dir: Path,
        *,
        ready: Callable[[Any], None] = lambda family: None,
        anew: Callable[[], None] = lambda: None,
        open_: bool = False,
        hosts: Iterable[str] = (),
        clock: Callable[[], float] = time.time,
        **more: Any,
    ) -> None:
        """`anew`: a new calendar was chosen, and what was allowed for the old one is not for the new."""
        self._dir, self._ready, self._anew, self._open, self._clock = data_dir, ready, anew, open_, clock
        self._more = {"open_": open_, "hosts": hosts, "clock": clock, **more}
        self._door, self._lock = Door(hosts), threading.RLock()
        self._started, self._tried = False, 0.0
        self.family: Any = None
        self.why = ""  # DAMAGED, EMPTY or UNAVAILABLE
        self._closed = self._router()
        self.route = _Way(self)
        self._look()

    # ---- opening it ----

    @property
    def _file(self) -> Path:
        return self._dir / "family.sqlite3"

    def _copies(self) -> list[Path]:
        """Those with a calendar in them. One from before anybody set it up is nothing to go back to."""
        try:
            return [p for p in copies(self._dir / "family-backups") if _calendar_in(p)]
        except OSError:
            return []

    def _look(self) -> None:
        self._tried = time.monotonic()
        family = None
        try:
            # Looked at before it is opened: an open one makes a copy a day, and pushes the good ones out.
            if _calendar_in(self._file) is False and self._copies():
                self.why = EMPTY
            else:
                if self._file.exists() and not self._file.stat().st_size:
                    log.warning("%s is empty, and there are no copies: a new calendar", self._file)
                from .api import Family

                family = Family(self._dir, **self._more)
                self._ready(family)
        except sqlite3.OperationalError as e:
            self.why, said = UNAVAILABLE, e
        except sqlite3.DatabaseError as e:
            self.why, said = DAMAGED, e
        except OSError as e:
            self.why, said = UNAVAILABLE, e
        except Exception as e:  # a fault of ours: the photos go on all the same
            log.exception("the family calendar")
            self.why, said = UNAVAILABLE, e
        else:
            if self.why != EMPTY:
                self.family = family
                if self._started:
                    self._start()
                return
            said = "it is empty"
        log.error("no family calendar: %s: %s (family-backups/ has %d copies)", self._file, said, len(self._copies()))
        if family:
            _quietly(family.store.close)

    def _start(self) -> None:
        try:
            self.family.start()
        except Exception:
            log.exception("the family calendar could not be started")

    def start(self) -> None:
        with self._lock:
            self._started = True
            if self.family:
                self._start()

    def stop(self) -> None:
        with self._lock:
            self._started = False
            if self.family:
                _quietly(self.family.stop)

    def try_again(self) -> None:
        """The disk may be there by now."""
        if self.why == UNAVAILABLE and time.monotonic() - self._tried > AGAIN:
            with self._lock:
                if self.family is None and time.monotonic() - self._tried > AGAIN:
                    self.why = ""
                    self._look()

    # ---- going back ----

    def _knows(self, path: Path, request: Request) -> bool:
        """Whether whoever asks was let in when this copy was made, and not taken out since."""
        try:
            with closing(_read_only(path)) as db:
                if self._open:
                    return True
                token = _hash(request.cookies.get(COOKIE, ""))
                if token in taken_out(self._dir / TAKEN_OUT):
                    return False
                return db.execute("SELECT 1 FROM devices WHERE hash = ?", (token,)).fetchone() is not None
        except sqlite3.Error:
            return False

    def _mine(self, request: Request) -> list[Path]:
        return [p for p in self._copies() if self._knows(p, request)]

    def go_back(self, request: Request, name: str) -> bool:
        """Whether it had been done already."""
        with self._lock:
            if self._done(request):
                return True
            path = next((p for p in self._mine(request) if p.stem == name), None)
            if path is None:
                raise HTTPException(404, "there is no such copy, or this screen had not been let in then")
            part = self._file.with_suffix(".part")
            part.unlink(missing_ok=True)
            shutil.copyfile(path, part)
            try:
                with closing(sqlite3.connect(part, isolation_level=None)) as db:
                    good = db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
                    db.execute("UPDATE meta SET value = value + ? WHERE name = 'rev'", (AHEAD,))
                    db.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.Error:
                good = False
            if not good:
                part.unlink(missing_ok=True)
                raise HTTPException(409, "this copy is damaged too: choose another")
            self._lay_aside()
            part.replace(self._file)
            log.warning("the family calendar goes back to %s", path.name)
            self._reopen()
            return False

    def begin_anew(self, request: Request) -> bool:
        with self._lock:
            if self._done(request):
                return True
            if not self._mine(request):
                raise HTTPException(401, "only a screen that had been let in can do this")
            self._lay_aside()
            folder = self._dir / "family-backups"
            earlier = folder / f"earlier-{self._stamp()}"  # so that no new copy pushes them out
            earlier.mkdir()
            for path in self._copies():
                path.rename(earlier / path.name)
            log.warning("a new family calendar; the copies of the one before are in %s", earlier)
            self._anew()
            self._reopen()
            return False

    def _done(self, request: Request) -> bool:
        """The calendar is there: someone else was quicker, or pressed twice."""
        if self.family is None:
            return False
        access = self.family.access
        if access.set_up and not access.open and access.device(request) is None:
            raise HTTPException(401, "the calendar is back already, but this screen has not been let in")
        return True

    def _reopen(self) -> None:
        self.why = ""
        self._look()
        if self.family is None:
            raise HTTPException(503, _WHY[self.why])

    def _stamp(self) -> str:
        return datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d-%H%M%S")

    def _lay_aside(self) -> None:
        """What comes in its place must never meet the log of the old one, so the log goes first."""
        name = f"family-damaged-{self._stamp()}.sqlite3"
        for end in ("-wal", "-shm", ""):
            old = self._file.with_name(self._file.name + end)
            if old.exists():
                old.rename(self._dir / f"{name}{end}")

    # ---- what is said meanwhile ----

    def _router(self) -> APIRouter:
        async def door(request: Request) -> None:
            self._door.door(request)

        api = APIRouter(dependencies=[Depends(door)])

        def answer(request: Request) -> dict[str, Any]:
            mine = self._mine(request)
            copies = [{"name": p.stem, "day": p.stem[-10:]} for p in mine]
            return {"detail": _WHY[self.why or UNAVAILABLE], "code": self.why, "known": bool(mine), "copies": copies}

        @api.post("/api/family/recover")
        async def recover(request: Request) -> Response:
            if int(request.headers.get("content-length") or 0) > 4096:
                raise HTTPException(413, "too big")
            try:
                body = json.loads(await request.body())
            except (ValueError, RecursionError):
                body = None
            if not isinstance(body, dict) or not (isinstance(body.get("copy"), str) or body.get("new") is True):
                raise HTTPException(422, "copy: the name of one, or new: true")

            def do() -> bool:
                """Whether someone else had done it already."""
                try:
                    if body.get("new") is True:
                        return self.begin_anew(request)
                    return self.go_back(request, body["copy"])
                except OSError as e:
                    log.error("the family calendar could not be put back: %s", e)
                    raise HTTPException(503, "the server could not do it: is its disk full?") from None

            out = {"ok": True, "already": await run_in_threadpool(do)}
            return Response(json.dumps(out), media_type="application/json", headers=_NO_STORE)

        @api.get("/family{rest:path}")
        def page(request: Request, rest: str) -> Response:
            return HTMLResponse(_page(request, answer(request)), 503, headers=_NO_STORE)

        @api.api_route("/api/family{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
        def closed(request: Request, rest: str) -> Response:
            said = answer(request)
            return Response(json.dumps(said), 503, media_type="application/json", headers=_NO_STORE)

        return api


class _Way(BaseRoute):
    """Hands the calendar's addresses to the calendar there is just now."""

    def __init__(self, opening: Opening) -> None:
        self._opening = opening

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = scope.get("path", "")
        ours = path.startswith(("/family/", "/api/family/")) or path in ("/family", "/api/family")
        return (Match.FULL if ours and scope["type"] == "http" else Match.NONE), {}

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        o = self._opening
        if o.family is None:
            await run_in_threadpool(o.try_again)
        begun = False

        async def sending(message: Any) -> None:
            nonlocal begun
            begun = True
            await send(message)

        try:
            # /recover is asked again by whoever pressed a moment after another one did.
            here = o.family and scope["path"] != "/api/family/recover"
            await (o.family.router if here else o._closed)(scope, receive, sending)
        except sqlite3.Error as e:
            log.exception("the family calendar's file")
            if begun:
                raise
            code = UNAVAILABLE if isinstance(e, sqlite3.OperationalError) else DAMAGED
            said = json.dumps({"detail": _WHY[UNAVAILABLE], "code": code, "known": False, "copies": []})
            await Response(said, 503, media_type="application/json", headers=_NO_STORE)(scope, receive, send)


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)


def _calendar_in(path: Path) -> bool | None:
    """Whether a family has set up a calendar in this file. None: it cannot be read."""
    try:
        if not path.exists() or not path.stat().st_size:
            return False
        with closing(_read_only(path)) as db:
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            return any(
                table in tables and db.execute(f"SELECT 1 FROM {table} {where} LIMIT 1").fetchone() is not None
                for table, where in (
                    ("records", "WHERE coll = 'settings'"),
                    ("aside", "WHERE coll = 'settings'"),
                    ("devices", ""),
                )
            )
    except (sqlite3.Error, OSError):
        return None


def _quietly(f: Callable[[], None]) -> None:
    try:
        f()
    except Exception:
        log.exception("the family calendar could not be closed")


_WORDS: dict[str, dict[str, Any]] = {
    "en": {
        DAMAGED: "The calendar's file is damaged. It is kept, and nothing is written to it.",
        EMPTY: "The calendar's file is empty or gone, but there are copies from before.",
        UNAVAILABLE: "The calendar cannot be opened just now. The server's log says why. It tries again by itself.",
        "title": "The calendar is not here",
        "photos": "The photos go on as before. What was changed on a phone meanwhile waits there.",
        "back": "Go back to the calendar as it was on",
        "sure": "Go back to this day? What was changed later is not in it.",
        "new": "Begin with a new, empty calendar",
        "really": "Begin with an empty calendar? The copies are kept on the server.",
        "other": "Open this page on a phone or a screen that has the calendar: there you can go back to a copy.",
        "months": "January February March April May June July August September October November December",
        "date": "{day} {month}",
    },
    "nb": {
        DAMAGED: "Filen til kalenderen er skadet. Den er tatt vare på, og ingenting skrives til den.",
        EMPTY: "Filen til kalenderen er tom eller borte, men det finnes kopier fra før.",
        UNAVAILABLE: "Kalenderen kan ikke åpnes akkurat nå. Serverens logg sier hvorfor. Den prøver igjen av seg selv.",
        "title": "Kalenderen er ikke her",
        "photos": "Bildene går som før. Det som er endret på en mobil imens, venter der.",
        "back": "Gå tilbake til kalenderen slik den var",
        "sure": "Gå tilbake til denne dagen? Det som er endret senere, er ikke med.",
        "new": "Begynn med en ny, tom kalender",
        "really": "Begynne med en tom kalender? Kopiene blir liggende på serveren.",
        "other": "Åpne denne siden på en mobil eller en skjerm som har kalenderen: der kan du gå tilbake til en kopi.",
        "months": "januar februar mars april mai juni juli august september oktober november desember",
        "date": "{day}. {month}",
    },
}  # fmt: skip

_HTML = """<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="60">
<title>{title}</title>
<body style="font:20px/1.5 sans-serif;margin:2em auto;max-width:26em;padding:0 1em;background:#fff;color:#111">
<h1 style="font-size:1.4em">{title}</h1><p>{why}</p><p>{photos}</p>{choices}<p id="said" role="alert"></p>
<script>
document.addEventListener("click", function (e) {{
  var b = e.target, r;
  if (b.tagName !== "BUTTON" || !window.confirm(b.getAttribute("data-ask"))) return;
  r = new XMLHttpRequest();
  r.open("POST", "/api/family/recover");
  r.setRequestHeader("Content-Type", "application/json");
  r.onload = function () {{
    if (r.status === 200) {{ location.reload(); return; }}
    try {{ document.getElementById("said").textContent = JSON.parse(r.responseText).detail; }} catch (x) {{ /* 5xx */ }}
  }};
  r.send(b.getAttribute("data-body"));
}});
</script></body></html>"""


def _page(request: Request, said: dict[str, Any]) -> str:
    asked = request.headers.get("accept-language", "").lower()
    lang = "nb" if asked[:2] in ("nb", "no", "nn") else "en"
    words = _WORDS[lang]

    def button(text: str, ask: str, body: dict[str, Any]) -> str:
        style = "font:inherit;display:block;width:100%;margin:.5em 0;padding:.6em"
        put = html.escape(json.dumps(body))
        return f'<button style="{style}" data-ask="{html.escape(ask)}" data-body="{put}">{html.escape(text)}</button>'

    choices = ""
    if said["copies"]:
        months = words["months"].split()
        for copy in said["copies"]:
            try:
                d = date.fromisoformat(copy["day"])
            except ValueError:
                continue
            day = words["date"].format(day=d.day, month=months[d.month - 1])
            choices += button(f"{words['back']} {day} {d.year}", words["sure"], {"copy": copy["name"]})
        choices += button(words["new"], words["really"], {"new": True})
    elif said["code"] in (DAMAGED, EMPTY):
        choices = f"<p>{html.escape(words['other'])}</p>"
    return _HTML.format(
        lang=lang, title=words["title"], why=words[said["code"] or UNAVAILABLE], photos=words["photos"], choices=choices
    )
