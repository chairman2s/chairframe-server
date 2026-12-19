"""Bloomin8 e-ink frames (docs/bloomin8.md). The frame sleeps nearly always. It wakes at the time it was told, asks
`GET /eink_pull` for a picture, shows it, reports to `GET /eink_signal`, and sleeps until the next time it was told.
Here: what the frame is told, connecting one that is awake, and pictures made for its panel.

The maker's description of both sides, which is strict about the JPEG and the answers' headers:
https://github.com/ARPOBOT-BLOOMIN8/eink_canvas_home_assistant_component/blob/main/docs/Schedule_Pull_API.md
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance, ImageFilter

from .media import exif_orientation
from .models import Orientation
from .render import _fit_picture, _temp

RECIPE = 1  # bump when picture() changes, so the frame gets its pictures again
FIRST_WAKE = 90.0  # seconds after connecting: the first picture comes soon, and one sees that it works
MIN_WAKE = 600.0  # every wake costs battery, and a new picture takes the panel half a minute
EMPTY_WAKE = 3600.0  # nothing to show yet
UNKNOWN_WAKE = 86_400.0  # a frame that was removed here: never "stop", which only its app can undo
AFTER_CHANGE = 15.0  # wake just after the show changes, not just before
DISPLAY_SECONDS = 6 * 3600  # how long a picture stays, until someone chooses
MAX_CROP = 0.15  # crop up to this much to fill the panel; a picture that needs more is shown whole
TIMEOUT = 6.0


class CannotConnect(Exception):
    """For people: why."""


@dataclass(slots=True)
class Link:
    """What the server remembers about one frame."""

    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))  # how the frame says who it is
    serial: str = ""
    battery: int | None = None
    wakes_at: float | None = None
    offered: tuple[str, str] | None = None  # (pull id, picture) it has not reported on yet
    shown: str = ""  # the picture on its panel

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "serial": self.serial,
            "battery": self.battery,
            "wakes_at": self.wakes_at,
            "offered": self.offered,
            "shown": self.shown,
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
        )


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
    if not serial or not all(100 <= n <= 5000 for n in size):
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


def _ask(ip: str, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    c = http.client.HTTPConnection(ip, 80, timeout=TIMEOUT)  # follows no redirect and uses no proxy
    try:
        data = None if body is None else json.dumps(body).encode()
        c.request(method, path, data, {"Content-Type": "application/json"} if data else {})
        r = c.getresponse()
        got = r.read(64 * 1024)
    except (OSError, http.client.HTTPException):
        raise CannotConnect("the frame does not answer: wake it with its button or its app, and try again") from None
    finally:
        c.close()
    try:
        answer = json.loads(got)
    except ValueError:
        answer = None
    if r.status != 200 or not isinstance(answer, dict):
        raise CannotConnect("something else than a Bloomin8 frame answers there")
    return answer


# ---- pictures for its panel ----


def picture_name(key: str, size: tuple[int, int], orientation: Orientation) -> str:
    """The ending is how the frame knows which way up the picture goes."""
    end = "L" if orientation is Orientation.LANDSCAPE else "P"
    return f"{key}-{RECIPE}-{size[0]}x{size[1]}_{end}.jpg"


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
