"""The HTTP side: the frame's endpoints (docs/frame-contract.md), the web UI and its API (docs/web-api.md), and the
renditions themselves."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import re
import shutil
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from . import __version__, bloomin8, discovery, frame_agent, notify, overlay, qrcard, skycard, uploads, weathercard
from .catalog import Catalog, NotAPhoto, Status
from .config import Config
from .devices import BadDevice, Device, Devices, UnknownDevice
from .features import SERVER_FEATURES, DeviceType, Shows, why_not
from .models import NO_LABEL, Label, Orientation
from .notifiers import NOTIFIERS
from .occasions import BadOccasion
from .player import (
    MAX_DISPLAY,
    MAX_PHOTOS_AFTER,
    MAX_TRANSITION,
    MIN_DISPLAY,
    MIN_PHOTOS_AFTER,
    MIN_TRANSITION,
    Player,
    UnknownAlbum,
)
from .render import LANDSCAPE_PICTURE, H, W

if TYPE_CHECKING:
    from .family.api import Family

log = logging.getLogger(__name__)

_RENDITION_NAME = re.compile(r"^[0-9a-f]{20}(?:\.poster)?\.(?:jpg|mp4)$")
_EINK_NAME = re.compile(r"^[0-9a-f]{20}-\d+-\d{3,4}x\d{3,4}_[PL]\.jpg$")
_TIME = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_WEB_ADDRESS = r"^(https?://[^\s/]+\S*)?$"  # or none
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_NO_STORE = {"Cache-Control": "no-store"}


class AlbumSwitch(BaseModel):
    enabled: bool


MAX_PICTURE_BYTES = 10 * 1024 * 1024
PAGE_SECONDS = 900  # how long a page of the calendar can be fetched: the frame does so at once
QR_SECONDS = 300  # on the frame; its code works for longer (uploads.py)


class NotificationPost(BaseModel):
    message: str = Field("", max_length=1000)
    title: str = Field("", max_length=200)
    seconds: float = Field(notify.DEFAULT_SECONDS, ge=notify.MIN_SECONDS, le=notify.MAX_SECONDS)
    urgent: bool = False
    tag: str = Field("", max_length=100)
    picture: str | None = Field(None, max_length=MAX_PICTURE_BYTES * 4 // 3 + 4, description="JPEG/PNG, base64")

    @model_validator(mode="after")
    def _something_to_show(self) -> NotificationPost:
        if not self.message.strip() and not self.picture:
            raise ValueError("a message, a picture, or both")
        return self

    def picture_bytes(self) -> bytes | None:
        if not self.picture:
            return None
        try:
            data = base64.b64decode(self.picture, validate=True)
            with Image.open(io.BytesIO(data)) as im:
                im.verify()
        except Exception:
            raise HTTPException(422, "picture: not a picture (JPEG or PNG, base64)") from None
        return data


class WeatherHour(BaseModel):
    time: datetime
    condition: str = Field(max_length=40)
    temperature: float
    precipitation: float | None = None
    daytime: bool | None = None


class WeatherDay(BaseModel):
    time: datetime
    condition: str = Field(max_length=40)
    high: float
    low: float | None = None
    precipitation: float | None = None


class WeatherPost(BaseModel):
    """docs/notifications.md: the numbers for the weather picture. Times in local time, with their offset."""

    condition: str = Field(max_length=40)
    temperature: float
    now: datetime
    location: str = Field("", max_length=60)
    daytime: bool = True
    high: float | None = None
    low: float | None = None
    wind_speed: float | None = None
    wind_unit: str = Field("m/s", max_length=10)
    hours: list[WeatherHour] = Field(default_factory=list, max_length=48)
    days: list[WeatherDay] = Field(default_factory=list, max_length=14)
    seconds: float = Field(120.0, ge=notify.MIN_SECONDS, le=notify.MAX_SECONDS)
    urgent: bool = False
    tag: str = Field("weather", max_length=100)

    def weather(self) -> weathercard.Weather:
        return weathercard.Weather(
            condition=self.condition,
            temperature=self.temperature,
            now=self.now,
            location=self.location,
            daytime=self.daytime,
            high=self.high,
            low=self.low,
            wind_speed=self.wind_speed,
            wind_unit=self.wind_unit,
            hours=[weathercard.Hour(**h.model_dump()) for h in self.hours],
            days=[weathercard.Day(**d.model_dump()) for d in self.days],
        )


class SkyPost(BaseModel):
    """docs/notifications.md: where and when, for the picture of the sky."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    now: AwareDatetime
    direction: Literal["north", "east", "south", "west"] = "south"
    location: str = Field("", max_length=60)
    seconds: float = Field(120.0, ge=notify.MIN_SECONDS, le=notify.MAX_SECONDS)
    urgent: bool = False
    tag: str = Field("sky", max_length=100)


class AlbumNew(BaseModel):
    name: str = Field(max_length=200)


class QrPost(BaseModel):
    """docs/uploads.md: the QR code on a frame."""

    album: str | None = Field(None, max_length=200, description="only for this one; made when it is not there")
    seconds: float = Field(QR_SECONDS, ge=notify.MIN_SECONDS, le=notify.MAX_SECONDS)


class LivingSwitch(BaseModel):
    on: bool


class OccasionNew(BaseModel):
    """docs/web-api.md: one's own occasion."""

    name: str = Field(min_length=1, max_length=60)
    rule: str = Field(min_length=1, max_length=20)
    scene: str | None = Field(None, max_length=40)
    album: str | None = Field(None, max_length=200)
    born: int | None = None


class OccasionChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    rule: str | None = Field(None, min_length=1, max_length=20)
    scene: str | None = Field(None, max_length=40)
    album: str | None = Field(None, max_length=200)
    enabled: bool | None = None
    born: int | None = None


class Settings(BaseModel):
    display_seconds: float | None = Field(None, ge=MIN_DISPLAY, le=MAX_DISPLAY)
    transition_seconds: float | None = Field(None, ge=MIN_TRANSITION, le=MAX_TRANSITION)
    clock: bool | None = None
    weather: bool | None = None
    night: bool | None = None
    night_from: str | None = Field(None, pattern=_TIME)
    night_to: str | None = Field(None, pattern=_TIME)
    dashboard: str | None = Field(None, max_length=500, pattern=_WEB_ADDRESS)
    shows: Shows | None = None
    photos_after: int | None = Field(None, ge=MIN_PHOTOS_AFTER, le=MAX_PHOTOS_AFTER)
    videos: bool | None = None
    living: bool | None = None
    special_days: bool | None = None
    notifications: bool | None = None
    reminders: bool | None = None


class ShowsPost(BaseModel):
    """docs/family-screens.md: what people chose on the frame itself, at its first start."""

    shows: Shows


class PagePost(BaseModel):
    """docs/web-api.md: a web page on a frame instead of its pictures."""

    url: str = Field(min_length=1, max_length=500, pattern=_WEB_ADDRESS)
    tag: str = Field("", max_length=100)
    seconds: float | None = Field(None, ge=notify.MIN_SECONDS, le=7 * 86_400)


class DeviceNew(BaseModel):
    name: str
    type: DeviceType = DeviceType.LCD
    orientation: Orientation = Orientation.LANDSCAPE


class Bloomin8Post(BaseModel):
    """docs/bloomin8.md: connect the frame that is awake at this address."""

    address: str = Field(max_length=40)


class DeviceChange(BaseModel):
    name: str | None = None
    type: DeviceType | None = None
    orientation: Orientation | None = None


def create_app(
    config: Config,
    *,
    catalog: Catalog | None = None,
    player: Player | None = None,
    landscape: Player | None = None,
    latest_weather: overlay.LatestWeather | None = None,
    clock: Callable[[], float] | None = None,
    background: bool = True,
) -> FastAPI:
    """`background=False` runs no scanner or worker threads (for tests, which drive the catalog themselves)."""
    catalog = catalog or Catalog(config)
    player = player or Player(config, catalog)
    occasions = player.occasions
    # Every show shares the library and the special days, and has its own cycle, album switches, timing and features.
    landscape = landscape or Player(config, catalog, occasions=occasions, orientation=Orientation.LANDSCAPE)

    latest_weather = latest_weather or overlay.LatestWeather()  # one for both shows

    devices = Devices(config, catalog, occasions, player, landscape, clock=clock)

    def chosen(device: str | None = None, orientation: Orientation = Orientation.PORTRAIT) -> Device:
        """The device a request is about: `device`, or (Home Assistant, older pages) one of the two by shape."""
        if device is None:
            return devices.by_shape(orientation)
        try:
            return devices.get(device)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None

    the_chosen = Depends(chosen)
    sent_here, codes = uploads.Uploads(config, catalog), uploads.Codes(clock or time.time)
    reached_at: dict[str, str] = {}  # device -> the address it reaches the server at, for the QR code

    frames_find_us = discovery.Responder(config.port)

    def family_ready(family: Family) -> None:
        app.state.family = family
        family.reminders.frames = reminder_frames

    def family_anew() -> None:
        for d in devices.all():
            d.player.set_settings(reminders=False)

    def status_of(d: Device) -> Response:
        return _json(d.player.status() | {"device": devices.view(d)})

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        config.cache_dir.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(config.cache_dir / "note", ignore_errors=True)  # no notification is showing any more
        sent_here.clean()
        catalog.load()
        occasions.load()
        devices.load()
        if background:
            catalog.start()
            occasions.start()
            frames_find_us.start()
            if calendar:
                calendar.start()
        log.info("serving %s on port %d", config.photos_dir, config.port)
        try:
            yield
        finally:
            frames_find_us.stop()
            if calendar:
                calendar.stop()
            occasions.stop()
            catalog.stop()  # joins the threads (if any) and saves the catalog
            devices.save()

    app = FastAPI(title="ChairFrame-Server", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.catalog, app.state.player, app.state.devices = catalog, player, devices
    app.state.family = None
    static = files("chairframe") / "static"
    play_page = (static / "play.html").read_bytes()
    play_version = hashlib.sha256(play_page).hexdigest()[:12]  # when it changes, open pages load the new one
    play_page = play_page.replace(b"{{VERSION}}", play_version.encode())

    # ---- the frame ----

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/frame/state")
    def frame_state(
        request: Request,
        scr: str | None = None,
        client: str = "",
        device: str | None = None,
        name: str = "",
        notes: bool = False,
        done: str | None = None,
    ) -> Response:
        """`device` says which frame asks; without it, the shape of its screen (`scr`) picks one. client=page is the
        player page (/play): it must not pass for the EO1, whose address, notifications and control page its show
        keeps track of. notes=1: this page is on screen and can show a notification, so a waiting one may start;
        done: the id of one that people closed on it."""
        address = request.client.host if request.client else None
        asking = devices.asking(device, scr, name, address)
        frame_show, page = asking.player, client == "page"
        reached_at[asking.id] = request.headers.get("host", "")
        if request.client and not page:  # where the frame is: the web UI links to its own control page
            frame_show.saw_frame(request.client.host)
        notifier = NOTIFIERS.get(frame_show.kind)
        shows_notes = notes and notifier is not None and notifier.by_page
        state = frame_show.frame_state(watching=page and not shows_notes, done=done if shows_notes else None)
        # Only for the page: the EO1's player draws no overlay. Left out while a notification shows, whose text goes
        # in the same place; null when it is switched off.
        if page:
            state["page"] = play_version
            state["turned"] = frame_show.orientation is Orientation.PORTRAIT  # how its videos are stored
            if frame_show.on_screen is not Shows.PHOTOS:  # docs/family-screens.md
                after = frame_show.photos_after * 60_000 if frame_show.on_screen is Shows.BOTH else None
                state["calendar"] = {"url": f"/family?device={asking.id}", "photos_after_ms": after}
        if page and frame_show.notes.showing(start=False) is None:
            clock, weather_on = frame_show.has("clock"), frame_show.has("weather")
            weather = latest_weather.view() if weather_on else None
            state["overlay"] = {"clock": clock, "weather": weather} if clock or weather_on else None
        return _json(state)

    @app.get("/api/frame/screen")
    def frame_screen(request: Request, scr: str | None = None, device: str | None = None, name: str = "") -> Response:
        """For the Android app (android/): when to have the screen off, in the frame's own time (null: never), and the
        dashboard beside the photos, and the page to show instead of them now (null: none)."""
        d = devices.asking(device, scr, name, request.client.host if request.client else None)
        s, page = d.player, devices.page(d)
        answer: dict[str, Any] = {
            "night": {"from": s.night_from, "to": s.night_to} if s.has("night") else None,
            "dashboard": s.dashboard if s.has("dashboard") else None,
            "page": {"id": page.id, "url": page.url} if page else None,
        }
        if s.on_screen is not Shows.PHOTOS:
            answer["shows"] = s.on_screen.value
        return _json(answer)

    @app.post("/api/frame/shows")
    def frame_shows(
        request: Request, body: ShowsPost, scr: str | None = None, device: str | None = None, name: str = ""
    ) -> Response:
        """The app asks people at its first start, and in its menu, what the screen is for."""
        d = devices.asking(device, scr, name, request.client.host if request.client else None)
        if why := why_not(d.player.kind, d.player.orientation, "calendar"):
            raise HTTPException(409, why)
        choose_shows(request, d, body.shows)
        d.player.set_settings(shows=body.shows)
        return _json({"shows": d.player.on_screen.value})

    @app.get("/api/frame/playlist")
    def frame_playlist(scr: str | None = None, device: str | None = None) -> Response:
        return _json(devices.asking(device, scr).player.playlist())

    @app.post("/api/now/next")
    def now_next(d: Device = the_chosen) -> Response:
        d.player.next()
        return status_of(d)

    @app.post("/api/now/prev")
    def now_prev(d: Device = the_chosen) -> Response:
        d.player.prev()
        return status_of(d)

    @app.get("/media/weather/{condition}-{when}.png")
    def weather_icon(condition: str, when: Literal["day", "night"]) -> Response:
        if condition not in weathercard.CONDITIONS:
            raise HTTPException(404)
        png = overlay.icon_png(condition, when == "day")
        return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/media/eink/{name}")
    def eink_picture(name: str) -> FileResponse:
        if not _EINK_NAME.match(name):
            raise HTTPException(404)
        path = config.cache_dir / "eink" / name
        if bloomin8.is_page(name) and _age(path) > PAGE_SECONDS:
            raise HTTPException(404)
        return _rendition_file(path)

    @app.get("/media/{folder}/{name}")
    def rendition(folder: str, name: str) -> FileResponse:
        if folder not in ("img", "vid", "note") or not _RENDITION_NAME.match(name):
            raise HTTPException(404)
        path = config.cache_dir / folder / name
        if folder == "note" and _age(path) > 2 * notify.MAX_SECONDS:  # it says what was on the frame then
            raise HTTPException(404)
        return _rendition_file(path)

    @app.get("/media/occ/{folder}/{name}")
    def scene_file(folder: str, name: str) -> FileResponse:
        if folder not in ("img", "vid") or not _RENDITION_NAME.match(name):
            raise HTTPException(404)
        return _rendition_file(config.cache_dir / "occ" / folder / name)

    def _rendition_file(path: Path) -> FileResponse:
        if not path.is_file():
            raise HTTPException(404)
        media_type = "video/mp4" if path.name.endswith(".mp4") else "image/jpeg"
        return FileResponse(path, media_type=media_type, headers=_IMMUTABLE)

    # ---- Bloomin8 frames (docs/bloomin8.md); the two paths are the frame's own ----

    now_is = clock or time.time

    @app.get("/eink_pull")
    def eink_pull(
        request: Request, pull_id: str = "", battery: str | None = None, x_access_token: str = Header("")
    ) -> Response:
        d, now = devices.with_token(x_access_token), now_is()
        if d is None or d.bloomin8 is None:
            return _json(bloomin8.answer(401, "unknown token: connect the frame again", now + bloomin8.UNKNOWN_WAKE))
        link = d.bloomin8
        if request.client:
            d.seen = (request.client.host, now)
            link.asked_from = request.client.host
        if (level := bloomin8.battery(battery)) is not None:
            link.battery = level
        found = eink_offer(d, request.headers.get("host", ""))
        if found is None:
            link.wakes_at = now + bloomin8.EMPTY_WAKE
            body = bloomin8.answer(204, "nothing to show", link.wakes_at)
        else:
            name, left = found
            link.wakes_at = now + max(bloomin8.MIN_WAKE, left + bloomin8.AFTER_CHANGE)
            if name == link.shown:
                body = bloomin8.answer(204, "nothing new", link.wakes_at)
            else:
                link.offered = (pull_id[:100], name)
                host = request.headers.get("host", "")
                body = bloomin8.answer(200, "a picture", link.wakes_at, f"http://{host}/media/eink/{name}")
        devices.remember()
        return _json(body)

    def eink_calendar(d: Device, folder: Path, size: tuple[int, int], host: str) -> tuple[str, float] | None:
        """The family's page, made now. A new one each time, also when nothing changed: it says when it was made and
        when the next one comes. None: it cannot be made, and the frame tries again in a while."""
        now, way = now_is(), d.player.orientation
        try:
            from .family import eink, recur

            family = calendar.family if calendar else None
            assert family and d.bloomin8
            said = family.store.settings()
            if family.access.set_up and not family.access.eink(d.bloomin8.token):
                wake = eink.next_update(now, recur.zone(said["tz"]))
                page = eink.start_page(f"http://{_for_phones(host) or host}/", size, way, said["lang"], let_in=True)
            elif family.access.set_up:
                tz = recur.zone(said["tz"])
                wake, day = eink.next_update(now, tz), eink.page_day(now, tz)
                view = family.view.read(day, day + timedelta(days=eink.DAYS_AFTER + 1))
                made, nxt = datetime.fromtimestamp(now, tz), datetime.fromtimestamp(wake, tz)
                page = eink.page(view, size, way, made, said["lang"], nxt, day)
            else:
                wake = now + bloomin8.EMPTY_WAKE
                page = eink.start_page(f"http://{_for_phones(host) or host}/family", size, way, said["lang"])
            name = bloomin8.page_name(size, way)
            bloomin8.save(page, folder / name, way)
        except Exception:  # whatever it is, the frame needs an answer: without the next time it never wakes again
            log.exception("no calendar page for %s", d.name)
            return None
        for old in folder.glob("*-0-*.jpg"):  # they say when the house is empty: gone as soon as they were fetched
            if old.name != name and _age(old) > PAGE_SECONDS:
                old.unlink(missing_ok=True)
        return name, wake - now

    def eink_offer(d: Device, host: str) -> tuple[str, float] | None:
        """The picture for the frame now, made for its panel, and how many seconds it stays."""
        folder, show = config.cache_dir / "eink", d.player
        w, h = sorted(int(n) for n in d.screen.split("x"))
        if show.on_screen is Shows.CALENDAR and calendar and calendar.family:
            return eink_calendar(d, folder, (w, h), host)
        for _ in range(5):  # past files that cannot be made into a picture
            found = show.for_sleeper(bloomin8.early(show.cycle.display_seconds))
            if found is None:
                return None
            entry, left = found
            assert entry.rendition is not None
            name = bloomin8.picture_name(entry.key, (w, h), show.orientation)
            if (folder / name).is_file():
                return name, left
            # The file itself has more pixels than the rendition, which is for a narrower screen.
            for src in (catalog.original(entry), config.cache_dir / entry.rendition.file):
                if src is None:
                    continue
                try:
                    bloomin8.make_picture(src, folder / name, (w, h), show.orientation)
                except Exception as e:  # a one-frame video, gone, damaged
                    log.info("no e-ink picture from %s: %r", src, e)
                else:
                    for old in folder.glob("*.jpg"):  # earlier ones: the frame has long fetched them
                        if old.name != name and time.time() - old.stat().st_mtime > 2 * 86_400:
                            old.unlink(missing_ok=True)
                    return name, left
            show.next()
        return None

    @app.get("/eink_signal")
    def eink_signal(pull_id: str = "", success: str = "", x_access_token: str = Header("")) -> Response:
        """The frame shows the picture, or could not."""
        d = devices.with_token(x_access_token)
        if d and d.bloomin8 and d.bloomin8.offered and d.bloomin8.offered[0] == pull_id[:100]:
            page_done(d.bloomin8.offered[1])
            if success == "1":
                d.bloomin8.shown = d.bloomin8.offered[1]
            else:
                log.warning("%s could not show %s", d.name, d.bloomin8.offered[1])
            d.bloomin8.offered = None
            devices.remember()
        return _json({"status": 200, "message": "ok"})

    def page_done(name: str) -> None:
        """The frame has it: nobody else needs a page of the calendar."""
        if bloomin8.is_page(name):
            (config.cache_dir / "eink" / name).unlink(missing_ok=True)

    # ---- who may give a frame something of the family's (docs/family.md, What a guest sees) ----

    def let_in(request: Request) -> bool:
        """Whether whoever asks has the family calendar."""
        try:
            only_let_in(request)
            return True
        except HTTPException:
            return False

    def only_let_in(request: Request) -> None:
        family = calendar.family if calendar else None
        if family is None:
            raise HTTPException(503, "the family calendar cannot be opened just now")
        if not family.access.set_up and not family.access.open:
            raise HTTPException(409, "the family calendar is not set up yet: open /family first")
        try:
            family.access.check(request)
        except HTTPException as e:
            if e.status_code != 401:
                raise
            raise HTTPException(
                401, "only a browser that has the family calendar can do this: open /family here, and let it in"
            ) from None

    def takes_eink_out(d: Device) -> None:
        if calendar and calendar.family and d.bloomin8:
            calendar.family.access.take_eink_out(d.bloomin8.token)

    def eink_let_in(d: Device) -> bool:
        access = calendar.family.access if calendar and calendar.family else None
        return bool(access and access.set_up and d.bloomin8 and access.knows_eink(d.bloomin8.token))

    def nothing_there_yet() -> bool:
        return bool(calendar and calendar.family and not calendar.family.access.set_up)

    def choose_shows(request: Request, d: Device, shows: Shows) -> None:
        """A frame with a browser asks for the calendar with a cookie of its own. E-ink has none: the person who chooses
        the calendar for it lets it in, and so has to be in. It is then known by its token, until it is taken out."""
        if d.player.kind is not DeviceType.EINK:
            return
        if shows is Shows.PHOTOS:
            takes_eink_out(d)
            return
        if nothing_there_yet() or eink_let_in(d):
            return
        if d.player.on_screen is Shows.CALENDAR and not (d.bloomin8 and d.bloomin8.vouched and let_in(request)):
            return  # as it was: the web UI sends it along with every other setting
        only_let_in(request)
        if d.bloomin8:
            if not d.bloomin8.vouched:
                raise HTTPException(
                    409, "wake the frame and press Connect first: it was connected by a browser without the calendar"
                )
            calendar.family.access.let_eink_in(d.bloomin8.token, d.name)

    def described() -> dict[str, Any]:
        """GET /api/ui/devices."""
        out = devices.describe()
        for view in out["devices"]:
            if view["type"] == DeviceType.EINK.value and view["shows"] == Shows.CALENDAR.value:
                with contextlib.suppress(UnknownDevice):
                    view["let_in"] = nothing_there_yet() or eink_let_in(devices.get(view["id"]))
        return out

    @app.post("/api/ui/devices/{id_}/bloomin8")
    def ui_bloomin8(request: Request, id_: str, body: Bloomin8Post) -> Response:
        """Connects the frame that is awake at this address to this device."""
        d = chosen(id_)
        if d.player.kind is not DeviceType.EINK:
            raise HTTPException(409, "save it as an E-ink frame first")
        host = _for_phones(request.headers.get("host", ""))
        if host is None or not re.match(r"\d+\.\d+\.\d+\.\d+(:|$)", host):
            raise HTTPException(409, "open this page with the server's IP address: the frame cannot look up names")
        gives = d.player.on_screen is Shows.CALENDAR and not nothing_there_yet()
        if gives:
            only_let_in(request)
        link = bloomin8.Link(vouched=let_in(request))

        def sleepers() -> list[Any]:
            return [o for o in devices.all() if o.bloomin8]

        def may(serial: str) -> None:
            """A frame that has the calendar is not moved, nor given another token, by someone who has not."""
            if not link.vouched and any(o.bloomin8.serial == serial and eink_let_in(o) for o in sleepers()):
                only_let_in(request)

        try:
            link.serial, size, link.battery = bloomin8.connect(
                body.address, f"http://{host}", link.token, now_is(), may
            )
        except bloomin8.CannotConnect as e:
            raise HTTPException(409, str(e)) from None
        for other in sleepers():  # it is that frame, moved to this device
            if other.bloomin8.serial == link.serial:
                takes_eink_out(other)
        takes_eink_out(d)
        link.address = body.address.strip()
        link.wakes_at = now_is() + bloomin8.FIRST_WAKE
        if d.bloomin8 is None and d.player.cycle.display_seconds == config.default_display_seconds:
            d.player.set_settings(display_seconds=bloomin8.DISPLAY_SECONDS)
        devices.connected(id_, link, size)
        if gives:
            calendar.family.access.let_eink_in(link.token, d.name)
        return _json(described())

    show_now = bloomin8.ShowNow()

    @app.post("/api/ui/devices/{id_}/show", status_code=202)
    def ui_show(request: Request, id_: str) -> Response:
        """Show now: sends the frame what its show is at, as soon as it is awake."""
        d = chosen(id_)
        if d.bloomin8 is None:
            raise HTTPException(409, "only a connected Bloomin8 frame needs this")
        if not (d.bloomin8.address or d.bloomin8.asked_from):  # connected before the server remembered it
            raise HTTPException(409, "the server does not know the frame's address yet: connect it again")

        host = request.headers.get("host", "")

        def picture() -> Path | None:
            found = eink_offer(d, host)
            return config.cache_dir / "eink" / found[0] if found else None

        def sent(name: str) -> None:
            if d.bloomin8:
                d.bloomin8.shown, d.bloomin8.offered = name, None
                devices.remember()
            page_done(name)

        show_now.start(d.bloomin8, picture, sent, lambda: d.player.on_screen is Shows.CALENDAR)
        r = _json(described())
        r.status_code = 202
        return r

    # ---- notifications (Home Assistant; docs/notifications.md) ----

    def notify_key(authorization: str = Header("")) -> None:
        if not config.notify_key:
            raise HTTPException(503, "this is off: set NOTIFY_KEY on the server")
        scheme, _, key = authorization.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(key.strip().encode(), config.notify_key.encode()):
            raise HTTPException(401, "wrong or missing key", headers={"WWW-Authenticate": "Bearer"})

    def notified(device: str | None = None) -> Device:
        """The device a notification is for: the EO1 when it is not said."""
        d = chosen(device)
        if why := why_not(d.player.kind, d.player.orientation, "notifications"):
            raise HTTPException(409, why)
        return d

    the_notified = Depends(notified)

    def poke_frame() -> None:
        """Tells the frame to ask again now, rather than at its next poll. Needs its access code, which goes only
        to the address set for the frame, and only while the frame polls from there (so it is awake)."""
        if config.frame_token and config.frame_address and player.frame_seen() == config.frame_address:
            frame_agent.send_later(config.frame_address, config.frame_token, "poll")

    def wake_frame(seconds: float) -> None:
        """An urgent one: the frame lights a dark screen for this long, then lets it go dark again if it should
        (frame/build.py's agent patch); a frame that is on just looks at once. A dark frame does not poll, so
        this goes to FRAME_ADDRESS whether or not the frame polled lately."""
        if config.frame_token and config.frame_address:
            frame_agent.send_later(config.frame_address, config.frame_token, "wake", seconds=str(round(seconds)))

    @app.post("/api/notify", dependencies=[Depends(notify_key)])
    def notify_post(body: NotificationPost, d: Device = the_notified) -> Response:
        return queue(
            d,
            body.message,
            title=body.title,
            seconds=body.seconds,
            urgent=body.urgent,
            tag=body.tag,
            picture=body.picture_bytes(),
        )

    @app.post("/api/weather", dependencies=[Depends(notify_key)])
    def weather_post(body: WeatherPost, d: Device = the_notified) -> Response:
        """The weather picture (weathercard.py) from Home Assistant's numbers, shown like a notification."""
        latest_weather.set(body.weather())
        picture = weathercard.card(body.weather(), card_size(d))
        return queue(d, "", seconds=body.seconds, urgent=body.urgent, tag=body.tag, picture=picture)

    @app.put("/api/weather", dependencies=[Depends(notify_key)])
    def weather_put(body: WeatherPost) -> Response:
        """The same numbers, only for the player page's overlay: no frame shows the weather picture."""
        latest_weather.set(body.weather())
        return _json({"ok": True})

    @app.post("/api/sky", dependencies=[Depends(notify_key)])
    def sky_post(body: SkyPost, d: Device = the_notified) -> Response:
        """The sky right now (skycard.py), shown like a notification."""
        view = skycard.View(body.latitude, body.longitude, body.now, body.direction, body.location)
        return queue(
            d, "", seconds=body.seconds, urgent=body.urgent, tag=body.tag, picture=skycard.card(view, card_size(d))
        )

    def card_size(d: Device) -> tuple[int, int]:
        """The size of a picture the server draws for this device: its screen's shape."""
        return LANDSCAPE_PICTURE if d.player.orientation is Orientation.LANDSCAPE else (W, H)

    def queue(d: Device, message: str, *, urgent: bool, **fields: Any) -> Response:
        show = d.player
        if not show.has("notifications"):  # switched off in the web UI: no error, so automations carry on
            return _json({"tag": fields.get("tag", ""), "place": None})
        try:
            note, place = show.notes.post(message, urgent=urgent, **fields)
        except notify.QueueFull:
            raise HTTPException(429, f"{notify.MAX_WAITING} notifications are waiting already") from None
        show.note_changed()
        if show is not player:
            pass  # only the EO1 can be told; the others see it at their next poll
        elif urgent:
            wake_frame(player.notes.seconds_until_done(note.tag) + 10)  # + the moment the frame takes to wake
        else:
            poke_frame()
        return _json({"tag": note.tag, "place": place})

    class ReminderFrame:
        """A frame as family/reminders.py sees it. Those that only show the calendar have reminders on the page."""

        def __init__(self, d: Device) -> None:
            self.id, self._d = d.id, d

        def post(self, tag: str, title: str, message: str, seconds: float) -> bool:
            try:
                queue(self._d, message, urgent=False, title=title[:200], seconds=seconds, tag=tag)
                return True
            except HTTPException:  # too many are waiting
                return False

        def waiting(self, tag: str) -> bool:
            return any(n.tag == tag for n in self._d.player.notes.waiting())

        def showing(self, tag: str) -> bool:
            note = self._d.player.notes.showing()
            return note is not None and note.tag == tag

        def clear(self, tag: str) -> None:
            self._d.player.notes.clear(tag)
            self._d.player.note_changed()

    def reminder_frames() -> list[ReminderFrame]:
        return [
            ReminderFrame(d)
            for d in devices.all()
            if d.player.has("reminders") and d.player.on_screen is not Shows.CALENDAR
        ]

    calendar = _family(
        config,
        family_ready,
        family_anew,
        clock or time.time,
        lambda r: _for_phones(r.headers.get("host", "")) or _for_phones(*reached_at.values()),
    )
    if calendar:
        app.router.routes.append(calendar.route)

    @app.delete("/api/notify", dependencies=[Depends(notify_key)])
    def notify_clear_all(device: str | None = None) -> Response:
        return clear(device, None)

    @app.delete("/api/notify/{tag}", dependencies=[Depends(notify_key)])
    def notify_clear(tag: str, device: str | None = None) -> Response:
        return clear(device, tag)

    def clear(device: str | None, tag: str | None) -> Response:
        """On one device, or on every one."""
        cleared = 0
        for d in devices.all() if device is None else [chosen(device)]:
            n = d.player.notes.clear(tag)
            d.player.note_changed()
            cleared += n
            if n and d.player is player:
                poke_frame()
        return _json({"cleared": cleared})

    # ---- adding photos (docs/uploads.md) ----

    def may_add(authorization: str = Header(""), x_add_code: str = Header("")) -> str | None:
        """The key, or the code from a QR code. The code can only add: not replace, see what is there, or delete.
        Answers the one album it is for, or None: any."""
        if not x_add_code:
            notify_key(authorization)
            return None
        found = codes.get(x_add_code)
        if found is None:
            raise HTTPException(401, "this code is too old: scan a new one")
        return found.album

    the_only_album = Depends(may_add)

    def album_of(album: str) -> str:
        try:
            return sent_here.album(album)
        except uploads.NoSuchAlbum:
            raise HTTPException(404, f"no album called {album!r}: create it first") from None
        except uploads.BadUpload as e:
            raise HTTPException(422, str(e)) from None

    def upload_view(s: uploads.Stored) -> dict[str, Any]:
        sf, e, label = s.source, catalog.get(s.source.key), s.label
        kind, shape = (s.info.kind, s.info.orientation) if s.info else (None, None)
        if e and e.rendition:
            kind, shape = e.rendition.kind, e.rendition.orientation
        frames = []
        if kind and shape:
            frames = [
                {"id": d.id, "name": d.name}
                for d in devices.all()
                if (d.screen or not d.builtin or d.player is player)
                and d.player.would_play(kind, shape, sf.album, label.shape)
            ]
        return {
            "id": sf.key,
            "album": sf.album,
            "name": sf.path.split("/", 1)[1],
            "title": label.title or sf.title,
            "own_title": label.title,
            "shape": str(label.shape) if label.shape else None,
            "size": sf.size,
            "sha256": s.sha256,
            "status": (e.status if e else Status.WAITING).value,
            "detail": e.rejection.detail if e and e.rejection else None,
            "kind": kind.value if kind else None,
            "orientation": shape.value if shape else None,
            "preview": f"/media/{e.rendition.poster or e.rendition.file}" if e and e.rendition else None,
            "frames": frames,
        }

    async def receive(request: Request, album: str, name: str, *, replace: bool, label: Label | None) -> Response:
        """The body is the file itself. label None: keep the one the same file has already."""
        try:
            name = uploads.photo_name(name)
            album = await run_in_threadpool(album_of, album)
            size = int(request.headers.get("content-length") or 0)
            await run_in_threadpool(sent_here.room_for, size)
            most, got, digest = config.limits.max_upload_bytes, 0, hashlib.sha256()
            with sent_here.receiving(name) as path:
                with path.open("wb") as f:
                    async for chunk in request.stream():
                        got += len(chunk)
                        if got > most:
                            raise HTTPException(413, f"too big: the limit is {most // 1024**2} MB")
                        digest.update(chunk)
                        await run_in_threadpool(f.write, chunk)
                if not got:
                    raise HTTPException(422, "the body is empty: send the file itself")
                stored = await run_in_threadpool(
                    partial(sent_here.store, album, path, digest.hexdigest(), replace=replace, label=label)
                )
        except uploads.BadUpload as e:
            raise HTTPException(413 if str(e).startswith("too big") else 422, str(e)) from None
        except (uploads.NoRoom, OSError) as e:
            log.error("cannot keep an upload: %s", e or "the disk is nearly full")
            raise HTTPException(507, "there is no room for it on the server") from None
        r = _json((await run_in_threadpool(upload_view, stored)) | {"unchanged": stored.unchanged})
        r.status_code = 200 if stored.unchanged else 201
        return r

    def albums_view(only: str | None = None) -> Response:
        owners = occasions.album_owners()
        names = sent_here.albums() if only is None else [only]
        return _json({"albums": [{"name": a, "occasion": owners.get(a)} for a in names], "only": only})

    @app.get("/api/albums")
    def albums_list(only: str | None = the_only_album) -> Response:
        return albums_view(only)

    @app.get("/api/ui/albums")
    def ui_albums() -> Response:
        return albums_view()

    @app.post("/api/albums")
    def album_create(body: AlbumNew, only: str | None = the_only_album) -> Response:
        if only is not None:
            raise HTTPException(403, f"this code is only for the album {only}")
        try:
            name, new = sent_here.create(body.name)
        except uploads.BadUpload as e:
            raise HTTPException(422, str(e)) from None
        r = _json({"name": name, "new": new})
        r.status_code = 201 if new else 200
        return r

    def label_of(shape: str | None, title: str | None) -> Label:
        try:
            return uploads.label(shape, title)
        except uploads.BadUpload as e:
            raise HTTPException(422, str(e)) from None

    @app.post("/api/albums/{album}/photos")
    async def photo_add(
        request: Request,
        album: str,
        name: str,
        shape: str | None = None,
        title: str | None = None,
        only: str | None = the_only_album,
    ) -> Response:
        if only is not None and album != only:
            raise HTTPException(403, f"this code is only for the album {only}")
        label = label_of(shape, title)
        # The same file again: what it was sent with before stays, unless this says something.
        return await receive(request, album, name, replace=False, label=None if label == NO_LABEL else label)

    @app.get("/api/albums/{album}/photos", dependencies=[Depends(notify_key)])
    def photos_list(album: str) -> Response:
        return _json({"photos": [upload_view(s) for s in sent_here.photos(album_of(album))]})

    @app.put("/api/albums/{album}/photos/{name}", dependencies=[Depends(notify_key)])
    async def photo_put(
        request: Request, album: str, name: str, shape: str | None = None, title: str | None = None
    ) -> Response:
        """Each PUT says everything about the file: without a shape or a title, it has none."""
        return await receive(request, album, name, replace=True, label=label_of(shape, title))

    @app.delete("/api/albums/{album}/photos/{name}", dependencies=[Depends(notify_key)])
    def photo_delete(album: str, name: str) -> Response:
        try:
            name = uploads.photo_name(name)
        except uploads.BadUpload as e:
            raise HTTPException(422, str(e)) from None
        return _json({"deleted": sent_here.delete(album_of(album), name)})

    @app.get("/add", response_class=HTMLResponse)
    def add_page() -> Response:
        """The page the QR code opens on a phone. Its code is behind the #, so it is in no log."""
        return Response(
            (static / "add.html").read_bytes(),
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"},
        )

    @app.post("/api/ui/add-code")
    def ui_add_code() -> Response:
        """For the web UI's own link to that page. Another site cannot read the answer."""
        return _json({"url": f"/add#{codes.new()}"})

    @app.post("/api/ui/devices/{id_}/qr")
    def ui_qr(request: Request, id_: str, body: QrPost | None = None) -> Response:
        """Shows the QR code on this frame. The code itself is only on its screen, not in the answer."""
        body = body or QrPost()
        d = notified(id_)
        host = _for_phones(reached_at.get(d.id, ""), request.headers.get("host", ""))
        if host is None:
            raise HTTPException(409, "open this page at the server's address on the network, not localhost")
        if not d.player.has("notifications"):
            raise HTTPException(409, "notifications are switched off for this frame")
        try:
            album = sent_here.create(body.album)[0] if body.album is not None else None
        except uploads.BadUpload as e:
            raise HTTPException(422, str(e)) from None
        picture = qrcard.card(f"http://{host}/add#{codes.new(album)}", card_size(d), album)
        d.player.notes.clear("qr")  # an earlier code: the new one gets its full time
        queue(d, "", seconds=body.seconds, urgent=True, tag="qr", picture=picture)
        return _json({"seconds": body.seconds, "album": album})

    @app.get("/api/ui/uploads")
    def ui_uploads() -> Response:
        return _json({"photos": [upload_view(s) for s in sent_here.photos()]})

    @app.delete("/api/ui/uploads/{key}")
    def ui_upload_delete(key: str) -> Response:
        for s in sent_here.photos():
            if s.source.key == key:
                sent_here.delete(*s.source.path.split("/", 1))
                return ui_uploads()
        raise HTTPException(404, "no such photo")

    # ---- a page on a frame (Home Assistant; docs/web-api.md) ----

    @app.put("/api/devices/{id_}/page", dependencies=[Depends(notify_key)])
    def page_show(id_: str, body: PagePost) -> Response:
        try:
            page = devices.show_page(id_, body.url, body.tag, body.seconds)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        except BadDevice as e:
            raise HTTPException(409, str(e)) from None
        return _json({"id": page.id, "until": page.until})

    @app.delete("/api/devices/{id_}/page", dependencies=[Depends(notify_key)])
    def page_clear(id_: str, tag: str | None = None) -> Response:
        try:
            return _json({"cleared": devices.clear_page(id_, tag)})
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None

    # ---- the web UI ----

    @app.get("/", response_class=HTMLResponse)
    def index() -> Response:
        return Response(
            (static / "index.html").read_bytes(),
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/play", response_class=HTMLResponse)
    def play() -> Response:
        """The player for frames with a web browser (docs/play.md)."""
        return Response(
            play_page,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/icon.svg")
    def icon() -> Response:
        return Response(
            (static / "icon.svg").read_bytes(),
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/ui/status")
    def ui_status(d: Device = the_chosen) -> Response:
        return status_of(d)

    # ---- devices (devices.py) ----

    @app.get("/api/ui/info")
    def ui_info() -> Response:
        """What this server is and can do, for programs that work with older ones too (docs/web-api.md)."""
        return _json({"name": "ChairFrame-Server", "version": __version__, "features": list(SERVER_FEATURES)})

    @app.get("/api/ui/devices")
    def ui_devices() -> Response:
        return _json(described())

    @app.post("/api/ui/devices", status_code=201)
    def ui_device_add(body: DeviceNew) -> Response:
        try:
            d = devices.add(body.name, body.type, body.orientation)
        except BadDevice as e:
            raise HTTPException(422, str(e)) from None
        r = _json(described() | {"added": d.id})
        r.status_code = 201
        return r

    @app.put("/api/ui/devices/{id_}")
    def ui_device_change(id_: str, body: DeviceChange) -> Response:
        try:
            devices.change(id_, body.name, body.type, body.orientation)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        except BadDevice as e:
            raise HTTPException(422, str(e)) from None
        return _json(described())

    @app.delete("/api/ui/devices/{id_}/page")
    def ui_page_stop(id_: str) -> Response:
        try:
            devices.clear_page(id_)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        return _json(described())

    @app.delete("/api/ui/devices/{id_}")
    def ui_device_remove(id_: str) -> Response:
        try:
            d = devices.get(id_)
            devices.remove(id_)
            takes_eink_out(d)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        except BadDevice as e:
            raise HTTPException(409, str(e)) from None
        return _json(described())

    @app.post("/api/ui/albums/{name:path}")
    def ui_album(name: str, body: AlbumSwitch, d: Device = the_chosen) -> Response:
        try:
            d.player.set_album(name, body.enabled)
        except UnknownAlbum:
            raise HTTPException(404, f"no album called {name!r}") from None
        return status_of(d)

    @app.get("/api/ui/photos")
    def ui_photos() -> Response:
        return _json(player.photos())

    @app.put("/api/ui/photos/{key}/living")
    def ui_living(key: str, body: LivingSwitch) -> Response:
        if body.on and not catalog.living_available:
            raise HTTPException(503, "living photos are off: the server has no depth model (DEPTH_MODEL)")
        try:
            catalog.set_living(key, body.on)
        except KeyError:
            raise HTTPException(404, "no such photo") from None
        except NotAPhoto:
            raise HTTPException(409, "only portrait pictures that are ready can be living photos") from None
        return _json(player.photos())

    # ---- occasions (occasions.py) ----

    def occasions_view() -> Response:
        return _json(occasions.describe(catalog.albums()))

    @app.get("/api/ui/occasions")
    def ui_occasions() -> Response:
        return occasions_view()

    @app.post("/api/ui/occasions", status_code=201)
    def ui_occasion_add(body: OccasionNew) -> Response:
        try:
            occasions.add(body.name, body.rule, scene=body.scene, album=body.album, born=body.born)
        except BadOccasion as e:
            raise HTTPException(422, str(e)) from None
        r = occasions_view()
        r.status_code = 201
        return r

    @app.put("/api/ui/occasions/{oid}")
    def ui_occasion_change(oid: str, body: OccasionChange) -> Response:
        try:
            occasions.update(oid, **body.model_dump(exclude_unset=True))
        except KeyError:
            raise HTTPException(404, "no such occasion") from None
        except BadOccasion as e:
            raise HTTPException(422, str(e)) from None
        return occasions_view()

    @app.delete("/api/ui/occasions/{oid}")
    def ui_occasion_delete(oid: str) -> Response:
        try:
            occasions.delete(oid)
        except KeyError:
            raise HTTPException(404, "no such occasion") from None
        except BadOccasion as e:
            raise HTTPException(409, str(e)) from None
        return occasions_view()

    @app.post("/api/ui/occasions/{oid}/preview")
    def ui_occasion_preview(oid: str) -> Response:
        try:
            occasions.preview(oid)
        except KeyError:
            raise HTTPException(404, "no such occasion") from None
        poke_frame()
        return occasions_view()

    @app.delete("/api/ui/occasions-preview")
    def ui_occasion_preview_stop() -> Response:
        occasions.preview(None)
        poke_frame()
        return occasions_view()

    @app.put("/api/ui/settings")
    def ui_settings(request: Request, body: Settings, d: Device = the_chosen) -> Response:
        if body.reminders and not d.player.reminders_on:
            only_let_in(request)
        if body.shows is not None:
            choose_shows(request, d, body.shows)
        d.player.set_settings(**body.model_dump())
        return status_of(d)

    @app.post("/api/ui/rescan")
    def ui_rescan() -> Response:
        return _json({"started": catalog.request_rescan()})

    return app


def _family(
    config: Config,
    ready: Callable[[Any], None],
    anew: Callable[[], None],
    clock: Callable[[], float],
    phone_host: Callable[[Request], str | None],
) -> Any:
    """The family calendar (family/opening.py). Whatever is wrong with it, the photos go on."""
    try:
        from .family.opening import Opening

        return Opening(
            config.data_dir,
            ready=ready,
            anew=anew,
            open_=config.family_open,
            hosts=config.family_hosts,
            clock=clock,
            phone_host=phone_host,
        )
    except Exception:
        log.exception("no family calendar")
        return None


def _age(path: Path) -> float:
    """Seconds since the file was made, by the clock that made it; one that is gone is as old as can be."""
    try:
        return abs(time.time() - path.stat().st_mtime)
    except OSError:
        return float("inf")


def _for_phones(*hosts: str) -> str | None:
    """The first of these addresses (from Host headers) that works on a phone; one with an IP address before a name,
    which a phone may not be able to look up."""
    good = []
    for host in hosts:
        m = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?", host)
        if not m:
            continue
        try:
            ip = ipaddress.ip_address(m[1].strip("[]"))
        except ValueError:
            if m[1] != "localhost":
                good.append((1, host))
        else:
            if not ip.is_loopback:
                good.append((0, host))
    return min(good, key=lambda g: g[0])[1] if good else None


def _json(data: Any) -> Response:
    return Response(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), media_type="application/json", headers=_NO_STORE
    )
