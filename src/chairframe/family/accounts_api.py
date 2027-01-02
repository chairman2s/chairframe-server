"""Linking calendars over HTTP (docs/family.md, Linking a calendar), and the secrets that open them.

Logins(data_dir)               who we are at each service; `services(home)` for the Syncer
router(syncer, guard)          the addresses; also gives the syncer its services

A *login* is a person's account at a service, a *linked account* one calendar in it. Secrets are in family-secrets.json,
which only the server's user can read. They are never logged and never leave the server by these addresses.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from . import caldav, google, outlook
from .model import Denied, Service, ServiceDown
from .sync import Account, Syncer

log = logging.getLogger(__name__)

FILE = "family-secrets.json"
OUR_CALENDAR = "Family"  # what we call the one we make
_MAX_BODY = 64 * 1024
_UNUSED = 86_400.0  # a login nobody linked a calendar with is forgotten after this


class Logins:
    """The logins and what is made of them. Good for several threads."""

    def __init__(
        self,
        data_dir: Path,
        google_login: google.GoogleLogin | None = None,
        ms_client_id: str | None = None,
        apple_url: str = caldav.APPLE,
        clock: Callable[[], float] = time.time,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """`transport`: to a pretend Apple, for tests."""
        self.transport = transport
        self.path = Path(data_dir) / FILE
        self.google = google_login or google.GoogleLogin()
        self.ms_client_id = os.environ.get("MS_CLIENT_ID", "") if ms_client_id is None else ms_client_id
        self.apple_url, self._clock = apple_url, clock
        self._lock = threading.RLock()
        self._tokens: dict[str, Any] = {}  # login → TokenSource or Tokens: one for all of its calendars
        try:
            self._all: dict[str, dict[str, Any]] = json.loads(self.path.read_text())
        except FileNotFoundError:
            self._all = {}

    def _write(self) -> None:
        """Beside it and then in its place, readable by nobody else from its first byte."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".family-secrets-")  # 0600
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(self._all, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, self.path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def put(self, service: str, who: str, values: dict[str, Any]) -> str:
        """Keeps a login; the same person at the same service again is the same login, with the new secret."""
        login = f"{service}:{hashlib.sha256(who.strip().lower().encode()).hexdigest()[:16]}"
        with self._lock:
            self._all[login] = {"service": service, "at": self._clock(), **values}
            self._tokens.pop(login, None)
            self._write()
        return login

    def get(self, login: str) -> dict[str, Any]:
        with self._lock:
            if login not in self._all:
                raise Denied("Log in again.")
            return self._all[login]

    def forget(self, login: str) -> None:
        with self._lock:
            known = self._all.pop(login, None)
            self._tokens.pop(login, None)
            if known is None:
                return
            self._write()
        if known["service"] == "google":
            try:
                self.google.revoke(known["tokens"])
            except Exception as e:  # it is forgotten here all the same
                log.info("google was not told: %s", type(e).__name__)

    def tidy(self, used: set[str]) -> None:
        with self._lock:
            for login in [k for k, v in self._all.items() if k not in used and v["at"] < self._clock() - _UNUSED]:
                self.forget(login)

    def tokens(self, login: str) -> Any:
        known = self.get(login)

        def save(tokens: dict[str, Any]) -> None:
            with self._lock:
                if login in self._all:
                    self._all[login]["tokens"] = tokens
                    self._write()

        with self._lock:
            if login not in self._tokens:
                if known["service"] == "google":
                    self._tokens[login] = google.TokenSource(self.google, known["tokens"], save)
                else:
                    self._tokens[login] = outlook.Tokens(self.ms_client_id, known["tokens"], save)
            return self._tokens[login]

    def dav(self, login: str) -> caldav.Login:
        known = self.get(login)
        return caldav.Login(known["user"], known["password"], known["url"], self.transport)

    def calendars(self, login: str) -> list[dict[str, Any]]:
        """`id`, `name`, `color`, `writable` of each calendar one may link; the main one first where there is one."""
        service = self.get(login)["service"]
        if service == "google":
            found = google.calendars(self.tokens(login))
        elif service == "outlook":
            found = sorted(outlook.calendars(self.tokens(login)), key=lambda c: not c["main"])
        else:
            dav = self.dav(login)
            try:
                found = [
                    {"id": c.url, "name": c.name, "color": c.color, "writable": c.writable} for c in dav.calendars()
                ]
            finally:
                dav.close()
        return [
            {"id": c["id"], "name": c["name"], "color": c.get("color", ""), "writable": c["writable"]} for c in found
        ]

    def make_calendar(self, login: str) -> dict[str, Any]:
        """The calendar called Family: the one there is, or a new one."""
        known = self.get(login)
        if known["service"] not in ("apple", "caldav"):
            raise caldav.Refused("Make a calendar for the family there first, and choose it here.")
        for c in self.calendars(login):
            if c["name"].strip().lower() == OUR_CALENDAR.lower() and c["writable"]:
                return c
        dav = self.dav(login)
        try:
            made = dav.make(OUR_CALENDAR)
        finally:
            dav.close()
        return {"id": made.url, "name": made.name, "color": "", "writable": True}

    def services(self, home: Callable[[], str]) -> dict[str, Callable[[Account], Service]]:
        def dav(a: Account) -> Service:
            known = self.get(a.login)
            return caldav.CalDav(a.calendar, known["user"], known["password"], home, self.transport)

        def ms(a: Account) -> Service:
            return outlook.OutlookCalendar(self.tokens(a.login), a.calendar, tz=home())

        return {
            "apple": dav,
            "caldav": dav,
            "google": lambda a: google.GoogleCalendar(self.tokens(a.login), a.calendar, tz=home()),
            "outlook": ms,
        }


async def _body(request: Request) -> dict[str, Any]:
    """By hand: what FastAPI says about a bad body repeats it, and there may be a password in it."""
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > _MAX_BODY:
            raise HTTPException(413, "too much")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise HTTPException(422, "not a JSON object")
    return data


Body = Annotated[dict[str, Any], Depends(_body)]


def _text(body: dict[str, Any], name: str, needed: bool = True, limit: int = 2000) -> str:
    v = body.get(name)
    if v is None and not needed:
        return ""
    if not isinstance(v, str) or len(v) > limit or (needed and not v.strip()):
        raise HTTPException(422, f"{name}: a text")
    return v.strip()


def router(syncer: Syncer, guard: Callable[..., Any], logins: Logins | None = None) -> APIRouter:
    logins = logins or Logins(syncer.data_dir)
    for name, make in logins.services(syncer.home).items():
        syncer.services.setdefault(name, make)
    logins.tidy({a.login for a in syncer.linked()})
    api = APIRouter(prefix="/api/family/accounts", dependencies=[Depends(guard)])
    pages = APIRouter(dependencies=[Depends(guard)])
    waiting: dict[str, tuple[float, dict[str, Any]]] = {}  # Outlook logins that have begun

    def tried(f: Callable[[], Any]) -> Any:
        try:
            return f()
        except (Denied, caldav.Refused, google.Refused, outlook.Refused, ValueError) as e:
            raise HTTPException(422, str(e) or "That did not work.") from None
        except ServiceDown as e:
            raise HTTPException(503, str(e) or "No answer. Try again.") from None

    def entered(login: str) -> dict[str, Any]:
        """The answer to a login that worked: what there is to choose from."""
        syncer.logged_in(login)
        return {"login": login, "calendars": logins.calendars(login)}

    def dav(service: str, url: str, body: dict[str, Any]) -> dict[str, Any]:
        user, password = _text(body, "user", limit=320), _text(body, "password", limit=1000)

        def go() -> dict[str, Any]:
            address = caldav.check_address(url)
            login = caldav.Login(user, password, address, logins.transport)  # looked at before it is kept
            try:
                login.home()
            finally:
                login.close()
            who = f"{user} {address}"
            return entered(logins.put(service, who, {"user": user, "password": password, "url": address}))

        return tried(go)

    @api.get("")
    def accounts() -> dict[str, Any]:
        services = {
            "apple": {"ready": True},
            "caldav": {"ready": True},
            "google": {"ready": logins.google.ready, "paste": logins.google.paste},
            "outlook": {"ready": bool(logins.ms_client_id)},
        }
        syncer.opened()
        return {"accounts": syncer.accounts(), "services": services}

    @api.post("/apple")
    def apple(body: Body) -> dict[str, Any]:
        return dav("apple", logins.apple_url, body)

    @api.post("/caldav")
    def other(body: Body) -> dict[str, Any]:
        return dav("caldav", _text(body, "url"), body)

    @api.post("/google/start")
    def google_start(body: Body) -> dict[str, Any]:
        if not logins.google.ready:
            raise HTTPException(422, "Google is not set up on this server: GOOGLE_CLIENT_ID is missing.")
        address = _text(body, "address")
        return {"url": tried(lambda: logins.google.login_start(address))["url"], "paste": logins.google.paste}

    def google_done(params: dict[str, str]) -> dict[str, Any]:
        tokens = logins.google.login_finish(params)
        login = logins.put("google", f"new {secrets.token_hex(8)}", {"tokens": tokens})
        try:
            main = next((c["id"] for c in google.calendars(logins.tokens(login)) if c["primary"]), login)
        except BaseException:
            logins.forget(login)
            raise
        tokens = logins.get(login)["tokens"]
        known = logins.put("google", main, {"user": main, "tokens": tokens})  # the main calendar's id is the address
        with logins._lock:
            logins._all.pop(login, None)  # not forget(): that would end the access we just got
            logins._write()
        return entered(known)

    @api.post("/google/finish")
    def google_finish(body: Body) -> dict[str, Any]:
        return tried(lambda: google_done({"url": _text(body, "url", limit=8000)}))

    @pages.get(google.RETURN_PATH)
    def google_back(request: Request) -> Response:
        """Where the relay page sends the phone. The settings go on from here."""
        try:
            done = google_done(dict(request.query_params))
        except (Denied, ServiceDown, google.Refused, ValueError) as e:
            return RedirectResponse(f"/family#login-failed={quote(str(e))}", 303)
        return RedirectResponse(f"/family#login={quote(done['login'])}", 303)

    @api.post("/outlook/start")
    def outlook_start() -> dict[str, Any]:
        started = tried(lambda: outlook.login_start(logins.ms_client_id))
        now = time.time()
        for k in [k for k, (until, _) in waiting.items() if until < now]:
            del waiting[k]
        key = secrets.token_urlsafe(16)
        waiting[key] = (started["expires_at"], started)
        return {"id": key, **{k: started[k] for k in ("url", "code", "interval", "expires_at")}}

    @api.post("/outlook/poll")
    def outlook_poll(body: Body) -> dict[str, Any]:
        """`{"wait": seconds}` until the person has typed the code, then as for the others."""
        key = _text(body, "id")
        if key not in waiting:
            raise HTTPException(422, "The code is too old. Start again to get a new one.")
        started = waiting[key][1]

        def go() -> dict[str, Any]:
            try:
                tokens = outlook.login_poll(logins.ms_client_id, started)
            except Denied:
                waiting.pop(key, None)
                raise
            if tokens is None:
                return {"wait": started["interval"]}
            waiting.pop(key, None)
            source = outlook.Tokens(logins.ms_client_id, tokens, tokens.update)
            found = outlook.calendars(source)
            main = next((c["id"] for c in found if c["main"]), secrets.token_hex(8))
            return entered(logins.put("outlook", main, {"tokens": tokens}))

        return tried(go)

    @api.post("/calendars")
    def calendars(body: Body) -> dict[str, Any]:
        """The calendars of a login once more."""
        login = _text(body, "login")
        return {"login": login, "calendars": tried(lambda: logins.calendars(login))}

    @api.post("/link")
    def link(body: Body) -> dict[str, Any]:
        login, chosen = _text(body, "login"), _text(body, "calendar", needed=False)
        person = _text(body, "person", needed=False, limit=120)
        mirror = body.get("mirror", True)
        if not isinstance(mirror, bool):
            raise HTTPException(422, "mirror: true or false")

        def go() -> dict[str, Any]:
            service = logins.get(login)["service"]
            if chosen:
                c = next((c for c in logins.calendars(login) if c["id"] == chosen), None)
                if c is None:  # also: only calendars of that login, or the password could be sent elsewhere
                    raise ValueError("That calendar is not there any more.")
            else:
                c = logins.make_calendar(login)
            if mirror and not c["writable"]:
                raise ValueError("This calendar can only be read. Link it without the family's other events.")
            key = syncer.add_account(service, c["id"], c["name"], login=login, person=person, mirror=mirror)
            return next(a for a in syncer.accounts() if a["key"] == key)

        return tried(go)

    def known(key: str) -> Account:
        if (a := syncer.account(key)) is None:
            raise HTTPException(404, "no such calendar")
        return a

    @api.delete("/{key}")
    def unlink(key: str) -> dict[str, Any]:
        """The events stay on both sides."""
        a = known(key)
        syncer.remove_account(key)
        if a.login and a.login not in {b.login for b in syncer.linked()}:
            logins.forget(a.login)
        return {}

    @api.post("/{key}/sync-now")
    def sync_now(key: str) -> dict[str, Any]:
        known(key)
        syncer.wake(key)
        return {}

    @api.post("/{key}/check")
    def check(key: str, body: Body) -> dict[str, Any]:
        """After "20 of 30 events were deleted": `{"answer": "accept" | "restore"}`."""
        if known(key).state != "check":
            raise HTTPException(409, "there is nothing to answer")
        if body.get("answer") not in ("accept", "restore"):
            raise HTTPException(422, "answer: accept or restore")
        syncer.answer(key, body["answer"])
        return {}

    out = APIRouter()
    out.include_router(api)
    out.include_router(pages)
    return out
