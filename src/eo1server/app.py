"""The HTTP side: the frame's endpoints (docs/frame-contract.md), the web UI and its API (docs/web-api.md), and the
renditions themselves."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from . import frame_agent, notify, overlay, skycard, weathercard
from .catalog import Catalog, NotAPhoto
from .config import Config
from .devices import BadDevice, Device, Devices, UnknownDevice
from .features import DeviceType, why_not
from .models import Orientation
from .notifiers import NOTIFIERS
from .occasions import BadOccasion
from .player import MAX_DISPLAY, MAX_TRANSITION, MIN_DISPLAY, MIN_TRANSITION, Player, UnknownAlbum

log = logging.getLogger(__name__)

_RENDITION_NAME = re.compile(r"^[0-9a-f]{20}(?:\.poster)?\.(?:jpg|mp4)$")
_TIME = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_WEB_ADDRESS = r"^(https?://[^\s/]+\S*)?$"  # or none
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_NO_STORE = {"Cache-Control": "no-store"}


class AlbumSwitch(BaseModel):
    enabled: bool


MAX_PICTURE_BYTES = 10 * 1024 * 1024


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


class PagePost(BaseModel):
    """docs/web-api.md: a web page on a frame instead of its pictures."""

    url: str = Field(min_length=1, max_length=500, pattern=_WEB_ADDRESS)
    tag: str = Field("", max_length=100)
    seconds: float | None = Field(None, ge=notify.MIN_SECONDS, le=7 * 86_400)


class DeviceNew(BaseModel):
    name: str
    type: DeviceType = DeviceType.LCD
    orientation: Orientation = Orientation.LANDSCAPE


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

    def status_of(d: Device) -> Response:
        return _json(d.player.status() | {"device": devices.view(d)})

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        config.cache_dir.mkdir(parents=True, exist_ok=True)
        catalog.load()
        occasions.load()
        devices.load()
        if background:
            catalog.start()
            occasions.start()
        log.info("serving %s on port %d", config.photos_dir, config.port)
        try:
            yield
        finally:
            occasions.stop()
            catalog.stop()  # joins the threads (if any) and saves the catalog
            devices.save()

    app = FastAPI(title="ChairFrame-Server", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.catalog, app.state.player = catalog, player
    static = files("eo1server") / "static"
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
        frame_show, page = devices.asking(device, scr, name, address).player, client == "page"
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

    # ---- notifications (Home Assistant; docs/notifications.md) ----

    def notify_key(authorization: str = Header("")) -> None:
        if not config.notify_key:
            raise HTTPException(503, "notifications are off: set NOTIFY_KEY on the server")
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
        picture = weathercard.card(body.weather())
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
        return queue(d, "", seconds=body.seconds, urgent=body.urgent, tag=body.tag, picture=skycard.card(view))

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
            devices.remove(id_)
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
        d.player.set_settings(**body.model_dump())
        return status_of(d)

    @app.post("/api/ui/rescan")
    def ui_rescan() -> Response:
        return _json({"started": catalog.request_rescan()})

    return app


def _json(data: Any) -> Response:
    return Response(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), media_type="application/json", headers=_NO_STORE
    )
