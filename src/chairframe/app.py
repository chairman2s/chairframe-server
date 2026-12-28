"""The HTTP side: the frame's endpoints (docs/frame-contract.md), the web UI and its API (docs/web-api.md), and the
renditions themselves."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future, wait
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from starlette.background import BackgroundTask

from . import __version__, bloomin8, frame_agent, notify, overlay, qrcard, skycard, trmnl, uploads, weathercard
from .catalog import Catalog, Entry, NotAPhoto, Status
from .config import Config
from .daily import editions as morning
from .daily import sheet
from .daily.model import Inks, Panel
from .devices import BadDevice, Device, Devices, UnknownDevice
from .features import SERVER_FEATURES, DeviceType, why_not
from .models import NO_LABEL, Label, Orientation
from .notifiers import NOTIFIERS
from .occasions import BadOccasion
from .player import MAX_DISPLAY, MAX_TRANSITION, MIN_DISPLAY, MIN_TRANSITION, Player, UnknownAlbum
from .render import LANDSCAPE_PICTURE, H, W

log = logging.getLogger(__name__)

_RENDITION_NAME = re.compile(r"^[0-9a-f]{20}(?:\.poster)?\.(?:jpg|mp4)$")
_PAGE_NAME = re.compile(
    rf"^([0-9a-f]{{20}})-(six|bw|grey4)(-turned)?(-8)?(?:-under({'|'.join(map(str, trmnl.LIMITS))}))?\.(png|bmp)$"
)
_EINK_NAME = re.compile(r"^[0-9a-f]{20}-\d+-\d{3,4}x\d{3,4}_[PL]\.jpg$")
_TIME = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_WEB_ADDRESS = r"^(https?://[^\s/]+\S*)?$"  # or none
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_NO_STORE = {"Cache-Control": "no-store"}


class AlbumSwitch(BaseModel):
    enabled: bool


MAX_PICTURE_BYTES = 10 * 1024 * 1024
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
    videos: bool | None = None
    living: bool | None = None
    special_days: bool | None = None
    notifications: bool | None = None
    morning_page: bool | None = None


class CalendarPost(BaseModel):
    """docs/web-api.md: `url` only to set or replace the address of the calendar's link."""

    id: str | None = Field(None, max_length=20)
    name: str = Field(max_length=40)
    ink: str = Field("blue", max_length=10)
    url: str | None = Field(None, max_length=2000)


class MorningPost(BaseModel):
    """docs/web-api.md: a frame's morning page. Only what is there is changed."""

    on: bool | None = None
    time: str | None = Field(None, pattern=morning.TIME)
    language: Literal["nb", "en"] | None = None
    place: str | None = Field(None, max_length=60)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    calendars: list[CalendarPost] | None = None
    photo: bool | None = None

    def changes(self) -> dict[str, Any]:
        new = self.model_dump(exclude_unset=True, exclude={"on"})
        return {k: v for k, v in new.items() if v is not None or k in ("latitude", "longitude")}


class SheetPost(BaseModel):
    like: Literal["full", "halved"] | None = None


class EventPost(BaseModel):
    """An event for the morning page. All-day: two dates, the last one not included."""

    title: str = Field(min_length=1, max_length=200)
    start: AwareDatetime | date
    end: AwareDatetime | date | None = None
    calendar: str = Field("", max_length=40)
    place: str = Field("", max_length=200)
    ink: Literal["blue", "red", "green", "black"] = "blue"

    @model_validator(mode="after")
    def _one_kind(self) -> EventPost:
        if self.end is not None and isinstance(self.start, datetime) != isinstance(self.end, datetime):
            raise ValueError("start and end: both a time, or both a date")
        return self

    def event(self) -> morning.Event:
        end = self.end or self.start
        return morning.Event(self.title, self.start, end, self.calendar, self.place, self.ink)


class PageContent(BaseModel):
    """docs/web-api.md: what Home Assistant sends for the morning pages."""

    weather: WeatherPost | None = None
    events: list[EventPost] | None = Field(None, max_length=500)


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

    now_is = clock or time.time
    editions = morning.Editions(config, devices, occasions, clock=now_is)
    ink_jobs, closing = trmnl.Jobs(morning.WAIT), threading.Event()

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

    def notify_key(authorization: str = Header("")) -> None:
        if not config.notify_key:
            raise HTTPException(503, "this is off: set NOTIFY_KEY on the server")
        scheme, _, key = authorization.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(key.strip().encode(), config.notify_key.encode()):
            raise HTTPException(401, "wrong or missing key", headers={"WWW-Authenticate": "Bearer"})

    def status_of(d: Device) -> Response:
        page = editions.view(d) if d.has("morning_page") else None
        return _json(d.player.status() | {"device": devices.view(d), "morning": page})

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        config.cache_dir.mkdir(parents=True, exist_ok=True)
        sent_here.clean()
        catalog.load()
        occasions.load()
        devices.load()
        editions.load()
        if background:
            catalog.start()
            occasions.start()
            editions.start()
            threading.Thread(target=keep_ahead, name="photos-in-ink", daemon=True).start()
        log.info("serving %s on port %d", config.photos_dir, config.port)
        try:
            yield
        finally:
            closing.set()
            ink_jobs.stop()
            editions.stop()
            occasions.stop()
            catalog.stop()  # joins the threads (if any) and saves the catalog
            devices.save()

    app = FastAPI(title="ChairFrame-Server", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.catalog, app.state.player, app.state.devices = catalog, player, devices
    app.state.editions, app.state.ink_jobs = editions, ink_jobs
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
        return _json(
            {
                "night": {"from": s.night_from, "to": s.night_to} if s.has("night") else None,
                "dashboard": s.dashboard if s.has("dashboard") else None,
                "page": {"id": page.id, "url": page.url} if page else None,
            }
        )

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
        r = _rendition_file(config.cache_dir / "eink" / name)
        r.background = BackgroundTask(fetched, name)  # after all of it was sent
        return r

    def fetched(name: str) -> None:
        for d in devices.all():
            if d.bloomin8 and d.bloomin8.offered and d.bloomin8.offered[1] == name:
                d.bloomin8.fetched = True
                devices.remember()

    @app.get("/media/page/{name}")
    def page_picture(name: str) -> Response:
        data, kind = page_bytes(name)
        return Response(data, media_type=kind, headers=_IMMUTABLE)

    @app.get("/media/{folder}/{name}")
    def rendition(folder: str, name: str) -> FileResponse:
        if folder not in ("img", "vid", "note") or not _RENDITION_NAME.match(name):
            raise HTTPException(404)
        return _rendition_file(config.cache_dir / folder / name)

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
        link.came_back()
        page = editions.offer(d, morning.WAIT_BLOOMIN8) if d.has("morning_page") else None
        if page and page.issue:
            on_it = link.shown.split("-", 1)[0] == page.issue.id  # either kind of file
            found = link.shown if on_it else page_jpeg(d, page.issue, link.full != "no"), 0.0
        elif page and (page.state == "late" or morning_page_on(link.shown)):
            found = link.shown, 0.0  # better yesterday's page, which says its day, than another refresh
        else:
            found = eink_offer(d)
        if found is None:
            link.wakes_at = page.wake_at if page else now + bloomin8.EMPTY_WAKE
            body = bloomin8.answer(204, "nothing to show", link.wakes_at)
        else:
            name, left = found
            link.wakes_at = page.wake_at if page else now + max(bloomin8.MIN_WAKE, left + bloomin8.AFTER_CHANGE)
            if name == link.shown:
                body = bloomin8.answer(204, "nothing new", link.wakes_at)
            else:
                link.offered = (pull_id[:100], name)
                if page and page.issue and link.on_trial(page.issue.id):
                    link.wakes_at = min(link.wakes_at, now + bloomin8.MIN_WAKE)
                host = request.headers.get("host", "")
                body = bloomin8.answer(200, "a picture", link.wakes_at, f"http://{host}/media/eink/{name}")
        devices.remember()
        return _json(body)

    def page_jpeg(d: Device, issue: morning.Issue, full: bool) -> str:
        """The morning page as a Bloomin8 reads it. Answers the file's name."""
        w, h = sorted(int(n) for n in d.screen.split("x"))
        recipe = bloomin8.PAGE_FULL if full else bloomin8.PAGE_HALVED
        name = bloomin8.picture_name(issue.id, (w, h), d.player.orientation, recipe)
        path = config.cache_dir / "eink" / name
        if not path.is_file():
            with Image.open(editions.path(issue)) as im:
                bloomin8.make_page(im, path, d.player.orientation, full)
            tidy_eink(name)
        return name

    def tidy_eink(but: str) -> None:
        """Removes earlier pictures: the frame has long fetched them."""
        for old in (config.cache_dir / "eink").glob("*.jpg"):
            if old.name != but and time.time() - old.stat().st_mtime > 2 * 86_400:
                old.unlink(missing_ok=True)

    def morning_page_on(shown: str) -> bool:
        """Whether the picture with this name is a morning page."""
        return editions.find(shown.split("-", 1)[0]) is not None

    def eink_offer(d: Device) -> tuple[str, float] | None:
        """The picture for the frame now, made for its panel, and how many seconds it stays."""
        folder, show = config.cache_dir / "eink", d.player
        w, h = sorted(int(n) for n in d.screen.split("x"))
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
                    tidy_eink(name)
                    return name, left
            show.next()
        return None

    @app.get("/eink_signal")
    def eink_signal(pull_id: str = "", success: str = "", x_access_token: str = Header("")) -> Response:
        """The frame shows the picture, or could not."""
        d = devices.with_token(x_access_token)
        if d and d.bloomin8 and d.bloomin8.offered and d.bloomin8.offered[0] == pull_id[:100]:
            if bloomin8.is_full(d.bloomin8.offered[1]):
                d.bloomin8.reported(success == "1")
            if success == "1":
                d.bloomin8.shown = d.bloomin8.offered[1]
            else:
                log.warning("%s could not show %s", d.name, d.bloomin8.offered[1])
            d.bloomin8.offered = None
            devices.remember()
        return _json({"status": 200, "message": "ok"})

    @app.post("/api/ui/devices/{id_}/bloomin8")
    def ui_bloomin8(request: Request, id_: str, body: Bloomin8Post) -> Response:
        """Connects the frame that is awake at this address to this device."""
        d = chosen(id_)
        if d.player.kind is not DeviceType.EINK:
            raise HTTPException(409, "save it as an E-ink frame first")
        host = _for_phones(request.headers.get("host", ""))
        if host is None or not re.match(r"\d+\.\d+\.\d+\.\d+(:|$)", host):
            raise HTTPException(409, "open this page with the server's IP address: the frame cannot look up names")
        link = bloomin8.Link()
        try:
            link.serial, size, link.battery = bloomin8.connect(body.address, f"http://{host}", link.token, now_is())
        except bloomin8.CannotConnect as e:
            raise HTTPException(409, str(e)) from None
        link.address = body.address.strip()
        link.wakes_at = now_is() + bloomin8.FIRST_WAKE
        if d.bloomin8 is None and d.player.cycle.display_seconds == config.default_display_seconds:
            d.player.set_settings(display_seconds=bloomin8.DISPLAY_SECONDS)
        devices.connected(id_, link, size)
        return _json(devices.describe())

    show_now = bloomin8.ShowNow()

    @app.post("/api/ui/devices/{id_}/show", status_code=202)
    def ui_show(id_: str) -> Response:
        """Show now: sends the frame what its show is at, as soon as it is awake. A morning page is made again, with
        what people changed since. A screen that nobody can call gets that when it asks next."""
        d = chosen(id_)
        page = editions.again(d) if d.has("morning_page") and (d.pull or reachable(d)) else None
        if d.pull:
            if page is None:
                raise HTTPException(409, "it shows the next picture by itself: wake it with its button")
            return shown_soon()  # it is made meanwhile; a screen that asks waits for it

        def picture() -> Path | None:
            issue = page() if page else None
            # Sent this way, nobody learns whether it was shown: 4:4:4 only when that is known to work.
            full = d.bloomin8 is not None and d.bloomin8.full == "yes"
            found = (page_jpeg(d, issue, full), 0.0) if issue else eink_offer(d)
            return config.cache_dir / "eink" / found[0] if found else None

        send_now(d, picture)
        return shown_soon()

    def shown_soon() -> Response:
        r = _json(devices.describe())
        r.status_code = 202
        return r

    def reachable(d: Device) -> bool:
        """A Bloomin8 frame that can be sent something, or the reason why not."""
        if d.bloomin8 is None:
            raise HTTPException(409, "only a connected Bloomin8 frame needs this")
        if not (d.bloomin8.address or d.bloomin8.asked_from):  # connected before the server remembered it
            raise HTTPException(409, "the server does not know the frame's address yet: connect it again")
        return True

    def send_now(d: Device, picture: Callable[[], Path | None]) -> None:
        reachable(d)
        assert d.bloomin8 is not None

        def sent(name: str) -> None:
            if d.bloomin8:
                d.bloomin8.shown, d.bloomin8.offered = name, None
                devices.remember()

        show_now.start(d.bloomin8, picture, sent)

    # ---- screens that fetch their pictures: TRMNL-type ones and boards (docs/boards-protocol.md) ----

    def pulled(d: Device) -> tuple[str | None, float, date | None]:
        """What such a screen shows now: the picture's id (None: keep what is there), when to wake, and the day when it
        is a morning page."""
        assert d.pull is not None
        now, page, until = now_is(), None, time.monotonic() + ink_jobs.wait
        if d.has("morning_page"):
            page = editions.offer(d)
        if d.pull.sheet:
            try:
                id_ = the_sheet(d)
                done = made(id_, partial(draw_sheet, d, id_), until)
            except Exception:
                log.exception("no test sheet for %s", d.name)
                d.pull.sheet = False
            else:
                if not done:
                    return None, now_is() + morning.SOON, None
                d.pull.sheet = False
                sheets.pop(d.id, None)
                return id_, page.wake_at if page else now + bloomin8.DISPLAY_SECONDS, None
        if page and page.issue:
            return page.issue.id, page.wake_at, page.issue.day
        if page and (page.state == "late" or editions.find(d.pull.offered)):
            return None, page.wake_at, None
        found = ink_photo(d, until)
        if found:
            if found[0] is None:
                log.info("%s: its photo is not ready yet", d.name)
                return None, now_is() + morning.SOON, None
            left = max(bloomin8.MIN_WAKE, found[1] + bloomin8.AFTER_CHANGE)
            return found[0], page.wake_at if page else now + left, None
        return notice(d), page.wake_at if page else now + trmnl.NOTHING_WAKE, None

    def made(id_: str, make: Callable[[], None], until: float) -> bool:
        """Whether this picture is there, or is before `until`, by time.monotonic(). Raises what went wrong. When
        there is no time left it is still made, for the next time."""
        if page_file(id_):
            return True
        job = ink_jobs.start(id_, make)
        wait([job], max(0.0, until - time.monotonic()))
        if not job.done():
            return False
        job.result()
        return True

    def ink_photo(d: Device, until: float) -> tuple[str | None, float] | None:
        """The picture the show is at, in the panel's inks (None: it is still being made), and how many seconds it
        stays."""
        panel = morning.panel_of(d)
        assert panel is not None
        for _ in range(5):  # past files that cannot be made into a picture
            found = d.player.for_sleeper(bloomin8.early(d.player.cycle.display_seconds))
            if found is None:
                return None
            entry, left = found
            assert entry.rendition is not None
            id_ = trmnl.picture_id(entry.key, trmnl.RECIPE, panel)
            try:
                return id_ if made(id_, partial(draw_photo, id_, entry, panel), until) else None, left
            except Exception as e:
                log.info("%s: on to the next photo: %r", d.name, e)
                d.player.next()
        return None

    def draw_photo(id_: str, entry: Entry, panel: Panel) -> None:
        from .daily.art import photo

        assert entry.rendition is not None
        if page_file(id_):  # made since it was asked for
            return None
        for src in (catalog.original(entry), config.cache_dir / entry.rendition.file):
            if src is None:
                continue
            try:
                im = photo(src, (panel.width, panel.height), panel.inks, panel.ppi)
            except Exception as e:  # a one-frame video, gone, damaged
                log.info("no picture in ink from %s: %r", src, e)
            else:
                return keep_page(id_, im)
        raise ValueError("no picture in ink")

    def photos_ahead() -> list[Future[None]]:
        """Starts the photos that screens will soon wake for."""
        now, out = now_is(), []
        for d in devices.all():
            panel = morning.panel_of(d)
            if panel is None or d.pull is None or d.pull.wakes_at is None or d.has("morning_page"):
                continue
            if not -86_400 < d.pull.wakes_at - now <= trmnl.AHEAD:
                continue
            entry = d.player.for_sleeper_at(max(now, d.pull.wakes_at), bloomin8.early(d.player.cycle.display_seconds))
            id_ = trmnl.picture_id(entry.key, trmnl.RECIPE, panel) if entry else ""
            if entry and id_ not in ink_jobs.failed and not page_file(id_):
                out.append(ink_jobs.start(id_, partial(draw_photo, id_, entry, panel)))
        return out

    app.state.photos_ahead = photos_ahead

    def keep_ahead() -> None:
        while not closing.wait(60.0):
            try:
                photos_ahead()
            except Exception:
                log.exception("photos in ink")

    sheets: dict[str, tuple[Panel | None, str]] = {}  # device -> the test sheet it is to get

    def the_sheet(d: Device) -> str:
        """The id of the test sheet this screen waits for: the same one until it has it."""
        panel = morning.panel_of(d)
        if d.id not in sheets or sheets[d.id][0] != panel:
            sheets[d.id] = panel, trmnl.picture_id("sheet", d.id, d.name, panel, now_is())
        return sheets[d.id][1]

    def draw_sheet(d: Device, id_: str) -> None:
        panel = morning.panel_of(d)
        assert panel is not None
        now = datetime.fromtimestamp(now_is())
        keep_page(id_, sheet.test_sheet(panel, "exact inks", now, sheet_photo(d), exact=True))

    def notice(d: Device) -> str:
        """What a screen shows when there is nothing for it yet: what to do."""
        panel = morning.panel_of(d)
        assert panel is not None
        id_ = trmnl.picture_id("notice", d.id, d.name, panel)
        if not page_file(id_):
            host = reached_at.get(d.id, "")
            where = f"http://{host}" if host else "ChairFrame's web page"
            lines = [f"This screen is called {d.name}.", f"Open {where} and choose Devices to say what it shows."]
            keep_page(id_, sheet.notice(panel, "Welcome to ChairFrame", lines))
        return id_

    def sheet_photo(d: Device) -> Path | None:
        return next((path for p in d.player.page_photos() for path in p.paths if path.is_file()), None)

    def page_file(id_: str) -> Path | None:
        """A picture as people read it: a morning page, or another one for a pulling screen."""
        issue = editions.find(id_)
        path = editions.path(issue) if issue else config.cache_dir / "page" / f"{id_}.png"
        return path if path.is_file() else None

    def keep_page(id_: str, im: Image.Image) -> None:
        folder = config.cache_dir / "page"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*"):  # earlier ones: the screen has long fetched them
            with suppress(FileNotFoundError):  # another one was faster
                if time.time() - old.stat().st_mtime > 3 * 86_400:
                    old.unlink()
        tmp = folder / f"{id_}.{threading.get_ident()}.tmp"
        im.save(tmp, "PNG")
        os.replace(tmp, folder / f"{id_}.png")

    def page_name(d: Device, id_: str, kind: str = "png") -> str:
        """How the file for this screen's panel is called: which inks, whether it is turned, 8-bit grey, and how
        big it may be."""
        assert d.pull is not None
        w, h = (int(n) for n in d.screen.split("x"))
        turned = (w > h) != (d.player.orientation is Orientation.LANDSCAPE)
        most = trmnl.most_bytes(d.pull)
        end = f"{'-turned' if turned else ''}{'-8' if d.pull.grey8 else ''}{f'-under{most}' if most else ''}"
        return f"{id_}-{d.pull.inks}{end}.{kind}"

    def page_bytes(name: str) -> tuple[bytes, str]:
        m = _PAGE_NAME.match(name)
        path = page_file(m[1]) if m else None
        if m is None or path is None:
            raise HTTPException(404)
        with Image.open(path) as src:
            im = src.convert("RGB")
        if m[3]:
            im = trmnl.for_panel(im, im.size[::-1])
        if m[6] == "bmp":
            return trmnl.bmp(im), "image/bmp"
        return trmnl.fitted(im, Inks(m[2]), bool(m[4]), int(m[5]) if m[5] else None), "image/png"

    def that_can_be(size: tuple[int, int]) -> tuple[int, int]:
        if not trmnl.makes_sense(size):
            limits = f"at least {trmnl.MIN_SIDE} a side, at most {trmnl.MAX_PIXELS // 1_000_000} million pixels"
            raise HTTPException(422, f"no panel of {size[0]}x{size[1]}: {limits}")
        return size

    def board(
        request: Request,
        device: str = Query(pattern=trmnl.ID),
        size: str = Query(pattern=r"^\d{2,4}x\d{2,4}$"),
        inks: Inks = Inks.SIX,
        name: str = Query("", max_length=60),
        battery: str | None = None,
        ppi: int = Query(0, ge=0, le=600),
        why: str = "",
        slept: int | None = None,
    ) -> Device:
        """The board that asks, which is added when it is new."""
        w, h = (int(n) for n in size.split("x"))
        that_can_be((w, h))
        if 0 < ppi < 50:
            raise HTTPException(422, "ppi: 50 to 600, or 0 when it is not known")
        says = trmnl.Pull("board", inks, ppi, battery=bloomin8.battery(battery))
        try:
            d = devices.pulling(device, (w, h), says, name, request.client.host if request.client else None)
        except BadDevice as e:
            raise HTTPException(409, str(e), headers={"X-Sleep-Seconds": str(round(trmnl.NOTHING_WAKE))}) from None
        reached_at[d.id] = request.headers.get("host", "")
        if why == "timer" and d.pull:
            d.pull.learn(now_is(), slept)
        return d

    the_board = Depends(board)

    def for_board(d: Device, has: str) -> tuple[str | None, int, date | None]:
        """The picture's id, how long to sleep, and the day. `has`: the picture on its panel."""
        assert d.pull is not None
        d.pull.shown = has if re.fullmatch(r"[0-9a-f]{20}", has) else ""
        id_, wake_at, day = pulled(d)
        if id_ is None and page_file(d.pull.shown):  # it keeps what it has
            id_ = d.pull.shown
        d.pull.offered = id_ or ""
        d.pull.shown = id_ or d.pull.shown  # until it says something else
        sleep = d.pull.sleep_until(wake_at, now_is())
        devices.remember()
        return id_, sleep, day

    @app.get("/api/page")
    def board_page(d: Device = the_board, if_none_match: str = Header("")) -> Response:
        """The picture itself, or 304 when it is on the panel already."""
        has = if_none_match.strip().removeprefix("W/").strip('"')
        id_, sleep, day = for_board(d, has)
        headers = _NO_STORE | {"X-Sleep-Seconds": str(sleep)}
        if id_ is None:
            return Response(status_code=503, headers=headers)
        headers["ETag"] = f'"{id_}"'
        if day:
            headers["X-Page-Day"] = day.isoformat()
        if id_ == has:
            return Response(status_code=304, headers=headers)
        data, kind = page_bytes(page_name(d, id_))
        return Response(data, media_type=kind, headers=headers)

    @app.get("/api/page.json")
    def board_page_json(request: Request, d: Device = the_board, page: str = "") -> Response:
        id_, sleep, day = for_board(d, page)
        host = request.headers.get("host", "")
        return _json(
            {
                "new": id_ is not None and id_ != page,
                "page": id_,
                "image_url": f"http://{host}/media/page/{page_name(d, id_)}" if id_ else None,
                "sleep_seconds": sleep,
                "day": day.isoformat() if day else None,
            }
        )

    # The three paths are TRMNL's own (trmnl.py).

    def trmnl_says(request: Request) -> tuple[str, tuple[int, int], trmnl.Pull, str]:
        """Who asks: its id here, its panel, what it says about itself, and a name for it."""
        h = request.headers
        mac, token, model = trmnl.mac_of(h.get("id", "")), h.get("access-token", "").strip()[:100], h.get("model", "")
        if not mac and not token:
            raise HTTPException(401, "no ID header: which screen is this?")
        client = "png-width" in h  # a program on a Kindle or in KOReader
        size = devices_size(h.get("width") or h.get("png-width"), h.get("height") or h.get("png-height"))
        who = mac or hashlib.sha256(token.encode()).hexdigest()[:12]
        inks = trmnl.inks_of(model, client)
        level = trmnl.percent(h.get("percent-charged"), h.get("battery-voltage"))
        says = trmnl.Pull("trmnl", inks, 0, token, model[:40], client, level)
        return f"trmnl-{who}", size, says, trmnl.name_of(model, client, who)

    def devices_size(width: str | None, height: str | None) -> tuple[int, int]:
        if re.fullmatch(r"\d+", width or "") and re.fullmatch(r"\d+", height or ""):
            return that_can_be((int((width or "")[:6]), int((height or "")[:6])))
        return 800, 480  # firmware from before it said its size, which was for one panel only

    def trmnl_device(request: Request, says: tuple[str, tuple[int, int], trmnl.Pull, str]) -> Device:
        key, size, pull, name = says
        d = devices.pulling(key, size, pull, name, request.client.host if request.client else None)
        reached_at[d.id] = request.headers.get("host", "")
        return d

    @app.get("/api/setup")
    @app.get("/api/setup/")
    def trmnl_setup(request: Request) -> Response:
        """A screen's first call. It is added, and gets the token it says who it is with from now on. One that was reset
        asks again and gets the same: there is no login here, the token only tells screens apart."""
        key, size, pull, name = trmnl_says(request)
        pull.token = trmnl.new_token()
        try:
            d = trmnl_device(request, (key, size, pull, name))
        except BadDevice as e:
            r = _json({"status": 404, "message": str(e)})
            r.status_code = 404
            return r
        assert d.pull is not None
        host = request.headers.get("host", "")
        return _json(
            {
                "status": 200,
                "api_key": d.pull.token,
                "friendly_id": key[-6:].upper(),
                "image_url": f"http://{host}/media/trmnl-setup.bmp",  # older firmware wants one of exactly this size
                "message": f"This screen is in ChairFrame now, as {d.name}."[:120],
                "is_paired": True,  # nothing more to do: newer firmware goes on to its first picture
            }
        )

    @app.get("/media/trmnl-setup.bmp")
    def trmnl_setup_picture() -> Response:
        im = sheet.notice(Panel(800, 480, Inks.BW, 125), "ChairFrame", ["This screen is connected."])
        return Response(trmnl.bmp(im), media_type="image/bmp", headers=_IMMUTABLE)

    @app.get("/api/display")
    def trmnl_display(request: Request) -> Response:
        """What to show now, and how long to sleep."""
        says = trmnl_says(request)
        known = devices.known(says[0])
        if known and known.pull and not hmac.compare_digest(known.pull.token.encode(), says[2].token.encode()):
            raise HTTPException(401, "wrong token: reset the screen, or remove it from ChairFrame's Devices")
        if known is None and not says[2].token:
            raise HTTPException(401, "no token: ask /api/setup first")
        try:
            d = trmnl_device(request, says)  # one that was removed here comes back with the token it has
        except BadDevice as e:
            raise HTTPException(409, str(e)) from None
        assert d.pull is not None
        h = request.headers
        if h.get("update-source") == "timer" and re.fullmatch(r"\d{1,6}", h.get("refresh-rate", "")):
            d.pull.learn(now_is(), int(h["refresh-rate"]))
        id_, wake_at, _ = pulled(d)
        if id_ is None:  # it keeps what it has: the same name again
            id_ = d.pull.offered if page_file(d.pull.offered) else notice(d)
        d.pull.offered = d.pull.shown = id_
        sleep = d.pull.sleep_until(wake_at, now_is())
        devices.remember()
        only_bmp = d.pull.inks is Inks.BW and d.screen == "800x480" and trmnl.is_old(h.get("fw-version", ""))
        return _json(
            {
                "status": 0,
                "image_url": f"http://{h.get('host', '')}/media/page/{page_name(d, id_, 'bmp' if only_bmp else 'png')}",
                "filename": f"page-{id_}",
                "refresh_rate": sleep,
                "update_firmware": False,
                "firmware_url": None,
                "reset_firmware": False,
                "special_function": "none",
            }
        )

    @app.post("/api/log")
    async def trmnl_log(request: Request) -> Response:
        """What went wrong at the screen, for the server's log."""
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 256 * 1024:
                raise HTTPException(413)
        key, _, says, _ = trmnl_says(request)
        d = devices.known(key)
        if d and d.pull and hmac.compare_digest(d.pull.token.encode(), says.token.encode()):
            trmnl.write_log(d.name, body)
        return Response(status_code=204)

    # ---- the morning page (docs/morning-page.md) ----

    def printing(id_: str) -> Device:
        d = chosen(id_)
        if why := d.cannot("morning_page"):
            raise HTTPException(409, why)
        return d

    the_printing = Depends(printing)

    def morning_view(d: Device) -> Response:
        panel = morning.panel_of(d)
        return _json(
            {
                "on": d.has("morning_page"),
                **d.morning.view(),
                "panel": {"width": panel.width, "height": panel.height, "inks": panel.inks.value} if panel else None,
                "page": editions.view(d),
                "colour": (d.bloomin8.full or "untried") if d.bloomin8 else None,
                "zone": morning.zone(),
                "server_time": now_is(),
            }
        )

    @app.get("/api/ui/devices/{id_}/morning")
    def ui_morning(d: Device = the_printing) -> Response:
        return morning_view(d)

    @app.put("/api/ui/devices/{id_}/morning")
    def ui_morning_change(body: MorningPost, d: Device = the_printing) -> Response:
        before = d.morning.calendars
        try:
            devices.set_morning(d.id, **body.changes())
        except morning.BadMorning as e:
            raise HTTPException(422, str(e)) from None
        editions.forget_calendars(before)
        if body.on is not None:
            d.player.set_settings(morning_page=body.on)
        editions.look()
        return morning_view(d)

    @app.get("/api/ui/devices/{id_}/morning/{issue}.png")
    def ui_morning_page(issue: str, d: Device = the_printing) -> Response:
        """A page that was made, in the colours of a real panel. `issue`: `page.id`."""
        found = editions.find(issue)
        if found is None:
            raise HTTPException(404)
        return as_png(editions.seen(found), _IMMUTABLE)

    def as_png(im: Image.Image, headers: dict[str, str]) -> Response:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return Response(buf.getvalue(), media_type="image/png", headers=headers)

    @app.post("/api/ui/devices/{id_}/morning/preview")
    def ui_morning_preview(body: MorningPost, d: Device = the_printing) -> Response:
        """A picture of the next page with these settings, which are not saved. In the colours of a real panel."""
        try:
            im = editions.preview(d, d.morning.changed(**body.changes()))
        except morning.BadMorning as e:
            raise HTTPException(422, str(e)) from None
        except Exception:
            log.exception("no preview of the morning page")
            raise HTTPException(503, "the page could not be made: see the server's log") from None
        return as_png(im, _NO_STORE)

    @app.put("/api/morning", dependencies=[Depends(notify_key)])
    def morning_content(body: PageContent, device: str | None = None) -> Response:
        """Home Assistant's weather and events, for every frame's page or for one frame's. They are on the next page."""
        if device is not None:
            printing(device)
        weather = body.weather.weather() if body.weather else None
        events = None if body.events is None else [e.event() for e in body.events]
        editions.push(device or "", weather, events)
        return _json({"ok": True, "events": None if events is None else len(events)})

    # ---- the test sheet: what a frame does with type, pure inks and a picture ----

    def bloomin8_sheet(d: Device, like: str | None) -> Path:
        """`like`: full or halved colour. None: as the frame gets its pages."""
        panel = morning.panel_of(d)
        if panel is None:
            raise HTTPException(409, "connect the frame first: the server does not know its size")
        w, h = sorted((panel.width, panel.height))
        now = datetime.fromtimestamp(now_is())
        full = like == "full" if like else bool(d.bloomin8 and d.bloomin8.full != "no")
        kind = "4:4:4, full colour" if full else "4:2:0, halved colour"
        how = f"JPEG quality {bloomin8.PAGE_QUALITY}"
        name = bloomin8.picture_name(trmnl.picture_id("sheet", d.id, panel, full, now), (w, h), d.player.orientation)
        path = config.cache_dir / "eink" / name
        im = sheet.test_sheet(panel, how, now, sheet_photo(d), exact=False, kind=kind)
        bloomin8.make_page(im, path, d.player.orientation, full)
        return path

    @app.get("/api/ui/devices/{id_}/test-sheet")
    def ui_sheet(d: Device = the_printing, like: Literal["full", "halved"] | None = None) -> Response:
        """The file itself, as the frame would get it."""
        if d.pull:
            id_ = trmnl.picture_id("sheet", d.id, d.name, morning.panel_of(d), now_is())
            draw_sheet(d, id_)
            data, kind = page_bytes(page_name(d, id_))
            return Response(data, media_type=kind, headers=_NO_STORE)
        return FileResponse(bloomin8_sheet(d, like), media_type="image/jpeg", headers=_NO_STORE)

    @app.post("/api/ui/devices/{id_}/test-sheet", status_code=202)
    def ui_sheet_send(d: Device = the_printing, body: SheetPost | None = None) -> Response:
        """Puts it on the frame, until its next picture."""
        if d.pull:
            sheets.pop(d.id, None)
            id_ = the_sheet(d)
            ink_jobs.start(id_, partial(draw_sheet, d, id_))
            d.pull.sheet = True
            devices.remember()
        else:
            reachable(d)
            path = bloomin8_sheet(d, (body or SheetPost()).like)
            send_now(d, lambda: path)
        return shown_soon()

    # ---- notifications (Home Assistant; docs/notifications.md) ----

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
        return _json(devices.describe())

    @app.post("/api/ui/devices", status_code=201)
    def ui_device_add(body: DeviceNew) -> Response:
        try:
            d = devices.add(body.name, body.type, body.orientation)
        except BadDevice as e:
            raise HTTPException(422, str(e)) from None
        r = _json(devices.describe() | {"added": d.id})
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
        return _json(devices.describe())

    @app.delete("/api/ui/devices/{id_}/page")
    def ui_page_stop(id_: str) -> Response:
        try:
            devices.clear_page(id_)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        return _json(devices.describe())

    @app.delete("/api/ui/devices/{id_}")
    def ui_device_remove(id_: str) -> Response:
        try:
            before = chosen(id_).morning.calendars
            devices.remove(id_)
            editions.forget(id_)
            editions.forget_calendars(before)
        except UnknownDevice:
            raise HTTPException(404, "no such device") from None
        except BadDevice as e:
            raise HTTPException(409, str(e)) from None
        return _json(devices.describe())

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
    def ui_settings(body: Settings, d: Device = the_chosen) -> Response:
        if body.morning_page and (why := d.cannot("morning_page")):
            raise HTTPException(409, why)
        d.player.set_settings(**body.model_dump())
        return status_of(d)

    @app.post("/api/ui/rescan")
    def ui_rescan() -> Response:
        return _json({"started": catalog.request_rescan()})

    return app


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
