"""E-ink screens that sleep, wake and fetch their picture: boards with TRMNL's firmware or a program that speaks its
protocol (Kindle, KOReader), and any other board through `GET /api/page` (docs/boards-protocol.md).

TRMNL's protocol, read from its firmware (github.com/usetrmnl/firmware at 8973799, December 2026) and not from a
description. What matters here:

- `GET /api/setup` once, with the MAC address in `ID`. It keeps `api_key` and `friendly_id`, and asks again only after a
  reset or when people type another server.
- `GET /api/display` at every wake: `Access-Token`, `Width`, `Height`, `Model`, `Battery-Voltage`, `Refresh-Rate` (what
  it slept for), `Update-Source` ("timer" when its time was up). It gives up after 15 s, and tries 5 times.
- `status` 0 is all well. 202 and 500 are never sent: the first makes it ask every 5 seconds, the second makes it
  forget its Wi-Fi.
- `filename` is how it knows a picture: the same name as last time is not drawn again, if it was a PNG. A BMP is drawn
  each time. Names over 31 characters are cut.
- `refresh_rate` is how many seconds it sleeps, by a clock that can be some percent wrong.
- A file over `MAX_IMAGE_SIZE` (include/config.h) is refused, and the screen shows a message about it: `most_bytes`.
- A picture is cropped to the panel. Only some panels turn an upright one, so it is turned here.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import secrets
import struct
import threading
import zlib
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import partial
from typing import Any, Literal

import numpy as np
from PIL import Image

from .daily.ink import NAMES
from .daily.model import Inks

log = logging.getLogger(__name__)

RECIPE = 1  # bump when a photo in ink is made in another way
MIN_SLEEP, MAX_SLEEP = 60, 99_000  # the Kindle's program takes six digits for a mistake
MAX_DRIFT = 0.15  # a clock that is further off than this did not run undisturbed
NOTHING_WAKE = 3600.0  # nothing to show yet
MIN_SIDE, MAX_PIXELS = 100, 4_000_000  # of a panel: more takes gigabytes to draw on, and no such screen is known
AHEAD = 1800.0  # a photo is put into dots this long before the screen wakes for it
OLD_FIRMWARE = (1, 5, 2)  # the first one that was seen to read PNG

ID = r"^[a-z0-9][a-z0-9-]{0,39}$"
_COLOUR = ("6clr", "e1002", "e1004", "photo_painter", "paper_color", "trmnl_frame")  # models with six inks
_GREY = ("x", "m5_papers3", "sensoria_s3", "sensoria_c5", "lilygo_t5pro", "reterminal_e1003")  # sixteen greys
_NAMES = {
    "og": "TRMNL",
    "og_gen2": "TRMNL",
    "x": "TRMNL X",
    "reterminal_e1001": "reTerminal E1001",
    "reterminal_e1002": "reTerminal E1002",
    "reterminal_e1003": "reTerminal E1003",
    "reterminal_e1004": "reTerminal E1004",
    "photo_painter": "PhotoPainter",
}
_FRAME, _PSRAM, _PLAIN = 5_500_000, 750_000, 90_000  # MAX_IMAGE_SIZE, the same in 1.8.23 and 1.8.24
_BOARD = 1536 * 1024  # PICTURE_MAX in boards/components/chairframe/logic.h
LIMITS = (_FRAME, _PSRAM, _PLAIN, _BOARD)
_VOLTS = ((3.0, 0), (3.4, 2), (3.6, 5), (3.7, 14), (3.75, 23), (3.8, 38), (3.85, 52), (3.9, 61), (4.0, 74), (4.1, 85),
          (4.2, 95), (4.25, 100))  # fmt: skip


@dataclass(slots=True)
class Pull:
    """What the server remembers about a screen that fetches its pictures."""

    kind: Literal["trmnl", "board"]
    inks: Inks = Inks.SIX
    ppi: int = 0  # 0: not known
    token: str = ""  # how a TRMNL screen says who it is; boards have none
    model: str = ""
    grey8: bool = False  # it reads only 8-bit greyscale: a Kindle
    battery: int | None = None
    wakes_at: float | None = None
    told_at: float | None = None
    told: int | None = None  # how long it was told to sleep
    rate: float = 1.0  # how long it sleeps for each second it is told to
    offered: str = ""  # the picture it was sent last
    shown: str = ""  # the one it said is on its panel
    sheet: bool = False  # the test sheet next time

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Pull:
        known = {k: d[k] for k in cls.__slots__ if k in d}
        return cls(**(known | {"inks": Inks(d["inks"]), "rate": float(d.get("rate", 1.0))}))

    def view(self) -> dict[str, Any]:
        """For the web UI and Home Assistant. Never the token."""
        return {
            "kind": self.kind,
            "model": self.model or None,
            "inks": self.inks.value,
            "battery": self.battery,
            "wakes_at": self.wakes_at,
            "shown": self.shown or None,  # the id of what is on its panel, as far as it said
        }

    def learn(self, now: float, slept: int | None) -> None:
        """How wrong its clock is, from a sleep that nothing disturbed. The seconds it is awake are in it too."""
        if not self.told or not self.told_at or slept != self.told or self.told < 3600:
            return
        rate = (now - self.told_at) / self.told
        if abs(rate - 1) <= MAX_DRIFT:
            self.rate = rate if self.rate == 1.0 else (self.rate + rate) / 2

    def sleep_until(self, at: float, now: float) -> int:
        self.told = max(MIN_SLEEP, min(MAX_SLEEP, round((at - now) / self.rate)))
        self.told_at, self.wakes_at = now, max(at, now + MIN_SLEEP)
        return self.told


def inks_of(model: str, clients_own: bool) -> Inks:
    """TRMNL's firmware says which board it is, and that says which panel. Screens with three or four colours get a
    black and white page."""
    if clients_own or model in _GREY:
        return Inks.GREY4
    return Inks.SIX if any(c in model for c in _COLOUR) else Inks.BW


def makes_sense(size: tuple[int, int]) -> bool:
    """Whether there can be a panel of this size."""
    return min(size) >= MIN_SIDE and size[0] * size[1] <= MAX_PIXELS


def most_bytes(pull: Pull) -> int | None:
    """How big a file this screen takes: it has to be smaller than this. None: no limit is known (e-readers).

    TRMNL's firmware takes more on boards with PSRAM. Every colour and grey model has it. Of the black and white ones
    only some do, but none of their panels needs more than the least at 1 bit, and an unknown model is safe with it."""
    if pull.kind == "board":
        return _BOARD
    if pull.grey8:
        return None
    if pull.model == "trmnl_frame":
        return _FRAME
    return _PLAIN if pull.inks is Inks.BW else _PSRAM


def name_of(model: str, clients_own: bool, mac: str) -> str:
    return f"{_NAMES.get(model, 'E-reader' if clients_own else 'E-ink screen')} {mac[-4:].upper()}"


def mac_of(text: str) -> str:
    """Twelve small hex digits, or nothing."""
    plain = re.sub(r"[:.\-\s]", "", text).lower()
    return plain if re.fullmatch(r"[0-9a-f]{12}", plain) else ""


def percent(charged: str | None, volts: str | None) -> int | None:
    """What it says, else from the voltage by the firmware's own table (battery_curve.cpp)."""
    try:
        if charged is not None and 0 <= (n := round(float(charged))) <= 100:
            return n
        v = float(volts or "")
    except (ValueError, OverflowError):
        return None
    if not 2.5 <= v <= 5.5:
        return None
    return round(float(np.interp(v, [x for x, _ in _VOLTS], [y for _, y in _VOLTS])))


def is_old(firmware: str) -> bool:
    m = re.match(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})", firmware)
    return bool(m) and tuple(map(int, m.groups())) < OLD_FIRMWARE  # type: ignore[union-attr]


def picture_id(*what: object) -> str:
    """Twenty hex digits, as an issue's id: the same for the same picture."""
    return hashlib.sha256("\0".join(map(str, what)).encode()).hexdigest()[:20]


# ---- files ----

# What a Spectra 6 panel calls its inks itself, so a board can hand the rows over as they are. 4 is not used.
SPECTRA = ("black", "white", "yellow", "red", None, "blue", "green")


def for_panel(im: Image.Image, native: tuple[int, int]) -> Image.Image:
    """The page as the panel takes it: turned clockwise when the frame hangs the other way than its panel is made."""
    if im.size == native:
        return im
    if im.size != native[::-1]:
        raise ValueError(f"a picture of {im.size} for a panel of {native}")
    return im.transpose(Image.Transpose.ROTATE_270)


def _codes(im: Image.Image, inks: Inks) -> np.ndarray:
    """The number of each pixel's ink in the file."""
    names = {Inks.SIX: SPECTRA, Inks.BW: ("black", "white"), Inks.GREY4: ("black", "dark", "light", "white")}[inks]
    a = np.asarray(im.convert("RGB"))
    code = a[..., 0].astype(np.uint32) << 16 | a[..., 1].astype(np.uint32) << 8 | a[..., 2]
    out = np.zeros(code.shape, np.uint8)
    for n, name in enumerate(names):
        if n and name:
            r, g, b = NAMES[name]
            out[code == (r << 16 | g << 8 | b)] = n
    return out


def _packed(codes: np.ndarray, bits: int) -> np.ndarray:
    """Rows of whole bytes, the left pixel in the high bits."""
    per = 8 // bits
    codes = np.pad(codes, ((0, 0), (0, -codes.shape[1] % per)))
    out = np.zeros((codes.shape[0], codes.shape[1] // per), np.uint8)
    for n in range(per):
        out |= codes[:, n::per] << (8 - bits * (n + 1))
    return out


# The first is best for type and flat areas, the second for photos in dots. PNG's own filters make such rows bigger.
_WAYS = (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FILTERED)


def _deflated(raw: bytes, how: int) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS, 9, how)
    return c.compress(raw) + c.flush()


def png(im: Image.Image, inks: Inks, grey8: bool = False) -> bytes:
    """A lossless file in exact inks, as docs/boards-protocol.md describes it."""
    codes, palette = _codes(im, inks), b""
    if grey8:
        bits, colour = 8, 0
        codes = codes * (255 // (3 if inks is Inks.GREY4 else 1))
    elif inks is Inks.SIX:
        bits, colour = 4, 3
        palette = bytes(v for name in SPECTRA for v in NAMES[name or "black"])
    else:
        bits, colour = (1, 0) if inks is Inks.BW else (2, 0)
    rows = codes if bits == 8 else _packed(codes, bits)
    raw = np.hstack([np.zeros((rows.shape[0], 1), np.uint8), rows]).tobytes()  # filter 0: rows as they are

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", im.width, im.height, bits, colour, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
    if palette:
        out += chunk(b"PLTE", palette)
    return out + chunk(b"IDAT", min((_deflated(raw, how) for how in _WAYS), key=len)) + chunk(b"IEND", b"")


def coarser(im: Image.Image, n: int) -> Image.Image:
    """In dots of n x n pixels, each with the ink of one of its pixels. Which one is by chance, so greys and mixed
    colours stay about as they were."""
    a, rng = np.asarray(im.convert("RGB")), np.random.default_rng(n)
    h, w = a.shape[:2]
    y, x = np.mgrid[0:h:n, 0:w:n]
    y = np.minimum(y + rng.integers(0, n, y.shape), h - 1)
    x = np.minimum(x + rng.integers(0, n, x.shape), w - 1)
    return Image.fromarray(a[y, x].repeat(n, 0).repeat(n, 1)[:h, :w])


def fitted(im: Image.Image, inks: Inks, grey8: bool, most: int | None) -> bytes:
    """The PNG, under `most` bytes. No panel of a known model needs more (docs/web-api.md), so this is for new ones: a
    coarse picture is better than the screen's message that the file is too big."""
    data = png(im, inks, grey8)
    if most is None or len(data) < most:
        return data
    size, full = f"{im.width}x{im.height}", len(data)
    for n in (2, 3, 4):
        data = png(coarser(im, n), inks, grey8)
        if len(data) < most:
            log.warning("a %s picture is %d bytes and the screen takes %d: sent in dots of %d", size, full, most, n)
            return data
    log.warning("a %s picture is %d bytes and the screen takes %d: it will refuse it", size, len(data), most)
    return data


def bmp(im: Image.Image) -> bytes:
    """What firmware before PNG reads: 1 bit, 800x480, black first in its table."""
    buf = io.BytesIO()
    im.convert("L").point(lambda v: 255 * (v > 127)).convert("1", dither=Image.Dither.NONE).save(buf, "BMP")
    return buf.getvalue()


class Jobs:
    """Pictures made in the background, so that no screen waits longer than it can: a photo in dots takes seconds,
    and on a small computer far more. Each one once at a time, however many ask for it."""

    def __init__(self, wait: float) -> None:
        self.wait = wait  # how long a screen may wait for its picture
        self._lock = threading.RLock()  # a job that is done at once calls _done() from start()
        self._running: dict[str, Future[None]] = {}  # picture id -> its job
        self.failed: dict[str, None] = {}  # the latest that could not be made
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="ink")  # a large one takes 300 MB while it is made

    def start(self, id_: str, make: Callable[[], None]) -> Future[None]:
        with self._lock:
            job = self._running.get(id_)
            if job is None:
                job = self._running[id_] = self._pool.submit(make)
                job.add_done_callback(partial(self._done, id_))
            return job

    def _done(self, id_: str, job: Future[None]) -> None:
        with self._lock:
            self._running.pop(id_, None)
            self.failed.pop(id_, None)
            if job.cancelled() or job.exception():
                self.failed[id_] = None
                while len(self.failed) > 100:
                    del self.failed[next(iter(self.failed))]

    def stop(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


# ---- its log ----


def write_log(name: str, body: bytes) -> None:
    """What went wrong at the screen, in the server's log: errors and warnings, a few lines at a time."""
    try:
        lines = json.loads(body)["logs"]
        lines = [x for x in lines if isinstance(x, dict)][-10:]
    except (ValueError, KeyError, TypeError):
        return
    for x in lines:
        if x.get("level") in ("warn", "error", "fatal"):
            log.warning("%s says: %s", name, re.sub(r"[^\x20-\x7e]+", " ", str(x.get("message")))[:300])


def new_token() -> str:
    return secrets.token_hex(16)
