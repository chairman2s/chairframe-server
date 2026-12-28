"""Bloomin8 e-ink frames (docs/bloomin8.md). The frame sleeps nearly always. It wakes at the time it was told, asks
`GET /eink_pull` for a picture, shows it, reports to `GET /eink_signal`, and sleeps until the next time it was told.
Here: what the frame is told, connecting one that is awake, Show now, and pictures made for its panel.

The maker's description of both sides, which is strict about the JPEG and the answers' headers:
https://github.com/ARPOBOT-BLOOMIN8/eink_canvas_home_assistant_component/blob/main/docs/Schedule_Pull_API.md
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageEnhance, ImageFilter

from .media import exif_orientation
from .models import Orientation
from .render import _fit_picture, _temp

log = logging.getLogger(__name__)

RECIPE = 1  # bump when picture() changes, so the frame gets its pictures again
FIRST_WAKE = 90.0  # seconds after connecting: the first picture comes soon, and one sees that it works
MIN_WAKE = 600.0  # every wake costs battery, and a new picture takes the panel half a minute
EMPTY_WAKE = 3600.0  # nothing to show yet
UNKNOWN_WAKE = 86_400.0  # a frame that was removed here: never "stop", which only its app can undo
AFTER_CHANGE = 15.0  # wake just after the show changes, not just before
DISPLAY_SECONDS = 6 * 3600  # how long a picture stays, until someone chooses
PAGE_QUALITY = 98  # of a morning page
PAGE_FULL, PAGE_HALVED = 10, 11  # RECIPE for a page as 4:4:4, and as 4:2:0
MAX_CROP = 0.15  # crop up to this much to fill the panel; a picture that needs more is shown whole
MAX_PANEL = 8_000_000  # pixels: a picture takes some 200 bytes of memory for each while it is made
TIMEOUT = 6.0
SHOW_FOR = 120.0  # Show now: how long to wait for the frame to wake
SHOW_EVERY = 2.0
UPLOAD_TIMEOUT = 45.0  # it may answer only when the panel is done


class CannotConnect(Exception):
    """For people: why."""


class Asleep(CannotConnect):
    """Nothing answers there."""


@dataclass(frozen=True, slots=True)
class Show:
    """How far Show now has come. `id` is new each time, so Home Assistant knows when to wake the frame again."""

    id: str
    state: Literal["waking", "sending", "sent", "failed"] = "waking"
    detail: str | None = None  # for people: why it failed


@dataclass(slots=True)
class Link:
    """What the server remembers about one frame."""

    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))  # how the frame says who it is
    serial: str = ""
    battery: int | None = None
    wakes_at: float | None = None
    offered: tuple[str, str] | None = None  # (pull id, picture) it has not reported on yet
    shown: str = ""  # the picture on its panel
    address: str = ""  # where it answered
    asked_from: str = ""  # where it last asked from: its new address, or that of something in between
    show: Show | None = None  # not saved
    # Whether it reads a JPEG with full colour (4:4:4), which the maker says nothing about. "": not known yet.
    full: Literal["", "yes", "no"] = ""
    misses: int = 0  # 4:4:4 pages in a row that it did not show
    fetched: bool = False  # it has downloaded what it was offered
    tried: str = ""  # the page, and the misses before it, for which it was told to come back soon

    def came_back(self) -> None:
        """It asks again. A frame that cannot read a picture does not say so: it only never reports."""
        if self.offered and self.fetched and is_full(self.offered[1]):
            self.reported(False)
            self.offered = None
        self.fetched = False

    def reported(self, success: bool) -> None:
        """About a 4:4:4 page. Two failures in a row decide: one can be the network, also when the server saw the whole
        file go out, since the last part of it may never have arrived."""
        if success:
            self.misses = 0
            if not self.full:
                self.full = "yes"
            return
        self.misses += 1
        if self.full != "no" and self.misses > 1:
            self.full = "no"
            log.warning("the frame %s does not show 4:4:4 pages: it gets them as 4:2:0 from now on", self.serial)

    def on_trial(self, page: str) -> bool:
        """Whether it should come back soon after this page, so that it need not be without one all day. Once for a
        page, and once more when it did not show it."""
        this = f"{page} {self.misses}"
        if self.full == "no" or (self.full == "yes" and not self.misses) or self.tried == this:
            return False
        self.tried = this
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "serial": self.serial,
            "battery": self.battery,
            "wakes_at": self.wakes_at,
            "offered": self.offered,
            "shown": self.shown,
            "address": self.address,
            "asked_from": self.asked_from,
            "full": self.full,
            "misses": self.misses,
            "fetched": self.fetched,
            "tried": self.tried,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Link:
        if not d["token"]:
            raise ValueError("a frame without a token")
        offered = d.get("offered")
        return cls(
            str(d["token"]),
            str(d.get("serial", "")),
            d.get("battery"),
            d.get("wakes_at"),
            (str(offered[0]), str(offered[1])) if offered else None,
            str(d.get("shown", "")),
            str(d.get("address", "")),
            str(d.get("asked_from", "")),
            full=full if (full := d.get("full")) in ("yes", "no") else "",
            misses=int(d.get("misses", 0)),
            fetched=bool(d.get("fetched")),
            tried=str(d.get("tried", "")),
        )

    def view(self) -> dict[str, Any]:
        """For the web UI and Home Assistant. Never the token."""
        return {
            "battery": self.battery,
            "wakes_at": self.wakes_at,
            "shown": self.shown.split("-", 1)[0] or None,  # the id of what is on its panel
            "serial": self.serial,
            "address": self.address or None,
            "show": {"id": self.show.id, "state": self.show.state, "detail": self.show.detail} if self.show else None,
        }


# ---- what the frame is told ----


def utc(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def answer(status: int, message: str, wake_at: float, image_url: str | None = None) -> dict[str, Any]:
    """The HTTP status is always 200: the frame reads `status`, and without the next time it would not wake again."""
    data: dict[str, Any] = {"next_cron_time": utc(wake_at)}
    body: dict[str, Any] = {"status": status, "message": message, "data": data}
    if image_url:
        body["type"] = "SHOW"
        data["image_url"] = image_url
    return body


def early(display_seconds: float) -> float:
    """A frame that wakes this many seconds before the change gets the next picture now: its clock is not exact."""
    return min(1800.0, display_seconds * 0.1)


# ---- connecting one ----


def connect(address: str, server: str, token: str, now: float) -> tuple[str, tuple[int, int], int | None]:
    """Tells the frame at this address to ask us for its pictures. It must be awake. Answers its serial number, its
    panel in pixels, upright, and its battery."""
    try:
        ip = ipaddress.IPv4Address(address.strip())
    except ValueError:
        raise CannotConnect("type the frame's IP address, like 192.168.1.50") from None
    if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        raise CannotConnect("that is not an address on the home network")
    info = _ask(str(ip), "GET", "/deviceInfo")
    try:
        serial, size = str(info["sn"]), (int(info["width"]), int(info["height"]))
    except (KeyError, TypeError, ValueError):
        raise CannotConnect("something else than a Bloomin8 frame answers there") from None
    if not serial or not all(100 <= n <= 5000 for n in size) or size[0] * size[1] > MAX_PANEL:
        raise CannotConnect("something else than a Bloomin8 frame answers there")
    wanted = {"upstream_on": True, "upstream_url": server, "token": token, "cron_time": utc(now + FIRST_WAKE)}
    if _ask(str(ip), "PUT", "/upstream/pull_settings", wanted).get("upstream_on") is not True:
        raise CannotConnect("the frame did not accept this server")
    return serial, (min(size), max(size)), battery(info.get("battery"))


def battery(value: Any) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 100 else None


def _ask(
    ip: str,
    method: str,
    path: str,
    body: dict[str, Any] | bytes | None = None,
    kind: str = "application/json",
    timeout: float = TIMEOUT,
) -> dict[str, Any]:
    c = http.client.HTTPConnection(ip, 80, timeout=timeout)  # follows no redirect and uses no proxy
    try:
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        c.request(method, path, data, {"Content-Type": kind} if data else {})
        r = c.getresponse()
        got = r.read(64 * 1024)
    except (OSError, http.client.HTTPException):
        raise Asleep("the frame does not answer: wake it with its button or its app, and try again") from None
    finally:
        c.close()
    try:
        answer = json.loads(got)
    except ValueError:
        answer = None
    if r.status == 503:  # it is storing or drawing a picture
        raise Asleep("the frame is busy: try again in a minute")
    if r.status != 200 or not isinstance(answer, dict):
        raise CannotConnect("something else than a Bloomin8 frame answers there")
    return answer


# ---- show now ----


class ShowNow:
    """Sends a frame its picture without waiting for the time it was told. Someone has to wake it meanwhile: its button,
    its app, or Home Assistant, which has Bluetooth and sees `show` in the list of devices."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: set[str] = set()  # serial numbers

    def start(self, link: Link, picture: Callable[[], Path | None], sent: Callable[[str], None]) -> None:
        """`picture`: what to send, asked for when the frame is awake. `sent`: it has this one now."""
        with self._lock:
            if link.serial in self._running:
                return  # what is on then is what it gets
            self._running.add(link.serial)
            link.show = Show(uuid.uuid4().hex[:12])
        threading.Thread(target=self._run, args=(link, link.show, picture, sent), name="show-now", daemon=True).start()

    def _run(self, link: Link, show: Show, picture: Callable[[], Path | None], sent: Callable[[str], None]) -> None:
        try:
            sent(self._deliver(link, show, picture))
            end = replace(show, state="sent")
        except CannotConnect as e:
            end = replace(show, state="failed", detail=str(e))
        except Exception:
            log.exception("show now")
            end = replace(show, state="failed", detail="something went wrong: see the server's log")
        with self._lock:  # together: whoever sees that it is done can start the next one
            link.show = end
            self._running.discard(link.serial)

    def _deliver(self, link: Link, show: Show, picture: Callable[[], Path | None]) -> str:
        end = time.monotonic() + SHOW_FOR
        while True:
            try:
                link.address = self._find(link)
                link.show = replace(show, state="sending")
                path = picture()
                if path is None:
                    raise CannotConnect("there is nothing to show")
                send(link.address, path)
                return path.name
            except Asleep:
                link.show = show
                if time.monotonic() > end:
                    raise CannotConnect("the frame did not wake: wake it with its button, and try again") from None
                time.sleep(SHOW_EVERY)

    @staticmethod
    def _find(link: Link) -> str:
        """Where it is awake."""
        other = False
        for ip in dict.fromkeys(a for a in (link.address, link.asked_from) if a):
            try:
                if _ask(ip, "GET", "/deviceInfo", timeout=3.0).get("sn") == link.serial:
                    return ip
                other = True
            except Asleep:
                pass
            except CannotConnect:
                other = True
        if other and link.address == link.asked_from:
            raise CannotConnect("another device has the frame's address now: connect the frame again")
        raise Asleep("it does not answer")


def send(ip: str, path: Path) -> None:
    """Puts the picture on the panel of a frame that is awake."""
    name = f"chairframe{path.name[-6:]}"  # with _P.jpg or _L.jpg; one name, so they do not pile up on the frame
    edge = uuid.uuid4().hex
    head = f'--{edge}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
    head += "Content-Type: image/jpeg\r\n\r\n"
    body = head.encode() + path.read_bytes() + f"\r\n--{edge}--\r\n".encode()
    where = f"/upload?filename={name}&gallery=default&show_now=1"
    _ask(ip, "POST", where, body, f"multipart/form-data; boundary={edge}", UPLOAD_TIMEOUT)


# ---- pictures for its panel ----


def is_full(name: str) -> bool:
    return name.split("-")[1:2] == [str(PAGE_FULL)]


def picture_name(key: str, size: tuple[int, int], orientation: Orientation, recipe: int = RECIPE) -> str:
    """The ending is how the frame knows which way up the picture goes."""
    end = "L" if orientation is Orientation.LANDSCAPE else "P"
    return f"{key}-{recipe}-{size[0]}x{size[1]}_{end}.jpg"


def make_picture(src: Path, dst: Path, size: tuple[int, int], orientation: Orientation) -> None:
    """`size`: the panel, upright. Raises OSError or what Pillow raises when the source cannot be read."""
    landscape = orientation is Orientation.LANDSCAPE
    with Image.open(src) as im:
        out = for_panel(im, exif_orientation(im), (size[1], size[0]) if landscape else size)
    if landscape:  # always stored upright; the frame turns an _L picture back
        out = out.transpose(Image.Transpose.ROTATE_270)
    buf = io.BytesIO()
    # Baseline: the frame cannot read a progressive one. Full colour: it makes the dots for its six inks itself, and
    # dots made here would be smeared by the JPEG.
    out.save(buf, "JPEG", quality=92, subsampling=2, progressive=False)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with _temp(dst.parent, dst.stem, ".jpg") as tmp:
        tmp.write_bytes(buf.getvalue())
        os.replace(tmp, dst)


def make_page(im: Image.Image, dst: Path, orientation: Orientation, full: bool) -> None:
    """A morning page, which is in pure inks already. Hardly compressed, and with full colour (4:4:4) if the frame can
    read it: what is left between a letter and the ink the frame looks for is what it makes stray dots from (measured
    in docs/bloomin8.md)."""
    out = im.convert("RGB")
    if orientation is Orientation.LANDSCAPE:
        out = out.transpose(Image.Transpose.ROTATE_270)
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=PAGE_QUALITY, subsampling=0 if full else 2, progressive=False)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with _temp(dst.parent, dst.stem, ".jpg") as tmp:
        tmp.write_bytes(buf.getvalue())
        os.replace(tmp, dst)


def for_panel(im: Image.Image, exif: int, size: tuple[int, int]) -> Image.Image:
    """Fills the panel exactly: cropped a little, or, when that would cut too much, whole over its own blurred edges."""
    w, h = size
    full = _fit_picture(im, exif, size, cover=True)
    full = full.resize((max(w, full.width), max(h, full.height)))  # rounding
    x, y = (full.width - w) // 2, (full.height - h) // 2
    out = full.crop((x, y, x + w, y + h))
    if 1 - (w * h) / (full.width * full.height) > MAX_CROP:
        s = min(w / full.width, h / full.height)
        whole = full.resize((max(1, round(full.width * s)), max(1, round(full.height * s))), Image.Resampling.LANCZOS)
        small = out.resize((max(1, w // 8), max(1, h // 8)))
        out = small.filter(ImageFilter.GaussianBlur(8)).resize(size, Image.Resampling.BICUBIC)
        out = ImageEnhance.Brightness(out).enhance(0.8)
        out.paste(whole, ((w - whole.width) // 2, (h - whole.height) // 2))
    return _brighter(out)


# The panel has no light of its own and its white is light grey, so an ordinary photo looks dark and flat on it.
# These values are from someone who tuned them by eye on this frame (github.com/fwmone/eink-optimize).
_GAMMA, _SATURATION, _LIFT, _LIFT_BELOW = 0.85, 1.15, 13, 90


def _brighter(im: Image.Image) -> Image.Image:
    curve = []
    for v in range(256):
        out = 255 * (v / 255) ** _GAMMA
        if 0 < v < _LIFT_BELOW:  # shadows up, black stays black
            t = v / _LIFT_BELOW
            out += _LIFT * 4 * t * (1 - t)
        curve.append(min(255, round(out)))
    return ImageEnhance.Color(im.point(curve * 3)).enhance(_SATURATION)
