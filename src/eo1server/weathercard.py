"""The weather picture: now, the next hours and the next days, on colours that follow the weather and the time
of day, with drawn icons. Norwegian (bokmål). Home Assistant sends the numbers (docs/notifications.md).

    card(w: Weather, size=(1080, 1920)) -> bytes      a JPEG of that size, upright. Wider than tall (a landscape
        frame, 1920×1200): now on the left, the next hours and days on the right; otherwise all in one column.

Times are used as they come (local time with its offset, from Home Assistant): the server needs no time zones.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from datetime import datetime

from PIL import Image, ImageDraw

from .notecard import _font
from .render import H, W

MARGIN = 80
SS = 3  # icons are drawn this many times larger, then scaled down: smooth edges

CONDITIONS = {
    "clear-night": "Klart",
    "cloudy": "Skyet",
    "exceptional": "Uvanlig vær",
    "fog": "Tåke",
    "hail": "Hagl",
    "lightning": "Torden",
    "lightning-rainy": "Torden og regn",
    "partlycloudy": "Delvis skyet",
    "pouring": "Kraftig regn",
    "rainy": "Regn",
    "snowy": "Snø",
    "snowy-rainy": "Sludd",
    "sunny": "Sol",
    "windy": "Vind",
    "windy-variant": "Vind og skyer",
}
DAYS = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
MONTHS = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
          "november", "desember"]  # fmt: skip

# top and bottom colour of the background, by weather; white text must stay readable on all of them
_SKY = {
    "sunny": ((40, 104, 190), (112, 168, 222)),
    "partlycloudy": ((52, 98, 158), (124, 154, 186)),
    "cloudy": ((70, 80, 96), (124, 133, 146)),
    "rainy": ((44, 56, 74), (92, 106, 124)),
    "pouring": ((32, 42, 58), (74, 86, 104)),
    "snowy": ((82, 102, 128), (142, 160, 182)),
    "snowy-rainy": ((66, 82, 104), (122, 138, 158)),
    "hail": ((60, 74, 96), (112, 128, 150)),
    "fog": ((92, 98, 106), (138, 143, 149)),
    "lightning": ((34, 32, 60), (82, 76, 112)),
    "lightning-rainy": ((30, 30, 54), (72, 70, 102)),
    "windy": ((52, 92, 140), (118, 148, 178)),
    "windy-variant": ((60, 84, 116), (122, 140, 162)),
    "exceptional": ((80, 60, 60), (130, 100, 96)),
}
_NIGHT = ((10, 18, 40), (36, 52, 88))
_NIGHT_CLOUDY = ((20, 24, 34), (54, 60, 74))

WHITE = (255, 255, 255)
MUTED = (226, 233, 242)
SUN = (255, 204, 77)
MOON = (236, 234, 214)
CLOUD = (244, 247, 250)
CLOUD_DARK = (196, 204, 216)
DROP = (150, 205, 255)
BOLT = (255, 214, 64)


@dataclass
class Hour:
    time: datetime
    condition: str
    temperature: float
    precipitation: float | None = None
    daytime: bool | None = None  # from the forecast when it says; otherwise as now


@dataclass
class Day:
    time: datetime
    condition: str
    high: float
    low: float | None = None
    precipitation: float | None = None


@dataclass
class Weather:
    condition: str
    temperature: float
    now: datetime
    unit: str = "°"
    location: str = ""
    daytime: bool = True
    high: float | None = None
    low: float | None = None
    wind_speed: float | None = None
    wind_unit: str = "m/s"
    hours: list[Hour] = field(default_factory=list)
    days: list[Day] = field(default_factory=list)


# ---- icons ----


def _cloud(d: ImageDraw.ImageDraw, x: float, y: float, w: float, color) -> None:
    """A cloud w wide, its flat base at y + 0.42 w, from x."""
    h = w * 0.42
    d.ellipse((x, y + h * 0.42, x + w * 0.42, y + h), fill=color)
    d.ellipse((x + w * 0.52, y + h * 0.3, x + w, y + h), fill=color)
    d.ellipse((x + w * 0.18, y - h * 0.12, x + w * 0.72, y + h * 0.95), fill=color)
    d.rounded_rectangle((x + w * 0.2, y + h * 0.55, x + w * 0.82, y + h), radius=h * 0.2, fill=color)


def _sun(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float) -> None:
    for i in range(8):
        a = i * math.pi / 4
        d.line(
            (cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35, cx + math.cos(a) * r * 1.75,
             cy + math.sin(a) * r * 1.75),
            fill=SUN, width=max(1, round(r * 0.16)),
        )  # fmt: skip
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=SUN)


def _moon(img: Image.Image, cx: float, cy: float, r: float) -> None:
    mask = Image.new("L", img.size, 0)
    m = ImageDraw.Draw(mask)
    m.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    m.ellipse((cx - r * 0.35, cy - r * 1.2, cx + r * 1.45, cy + r * 0.6), fill=0)
    img.paste(MOON, (0, 0), mask)


def icon(condition: str, size: int, daytime: bool = True) -> Image.Image:
    """The weather's icon, transparent around it, size × size."""
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = condition if condition in CONDITIONS else "cloudy"
    if c == "sunny" or (c == "clear-night" and daytime):
        _sun(d, s / 2, s / 2, s * 0.24)
    elif c == "clear-night":
        _moon(img, s / 2, s / 2, s * 0.34)
    elif c == "partlycloudy":
        if daytime:
            _sun(d, s * 0.62, s * 0.36, s * 0.17)
        else:
            _moon(img, s * 0.64, s * 0.34, s * 0.22)
        _cloud(d, s * 0.1, s * 0.42, s * 0.72, CLOUD)
    elif c in ("fog",):
        _cloud(d, s * 0.16, s * 0.16, s * 0.68, CLOUD_DARK)
        for i, (a, b) in enumerate(((0.12, 0.88), (0.2, 0.8), (0.12, 0.72))):
            y = s * (0.62 + i * 0.11)
            d.line((s * a, y, s * b, y), fill=CLOUD, width=round(s * 0.05))
    elif c in ("windy", "windy-variant"):
        if c == "windy-variant":
            _cloud(d, s * 0.3, s * 0.12, s * 0.6, CLOUD_DARK)
        for i, (a, b) in enumerate(((0.1, 0.78), (0.18, 0.9), (0.1, 0.66))):
            y = s * (0.52 + i * 0.14)
            d.line((s * a, y, s * b, y), fill=CLOUD, width=round(s * 0.045))
            if i == 1:  # a curl at the end of the middle gust
                d.arc((s * b - s * 0.08, y - s * 0.16, s * b + s * 0.08, y), 0, 270, fill=CLOUD, width=round(s * 0.045))
    else:  # a cloud, and what falls from it
        dark = c in ("pouring", "lightning", "lightning-rainy", "hail")
        if c == "cloudy":
            _cloud(d, s * 0.3, s * 0.14, s * 0.62, CLOUD_DARK)
            _cloud(d, s * 0.08, s * 0.3, s * 0.72, CLOUD)
        else:
            _cloud(d, s * 0.12, s * 0.12, s * 0.76, CLOUD_DARK if dark else CLOUD)
        top = s * 0.5
        if c in ("rainy", "pouring", "lightning-rainy", "snowy-rainy"):
            n = 4 if c == "pouring" else 3
            for i in range(n):
                x = s * (0.3 + i * 0.4 / max(1, n - 1))
                if c == "snowy-rainy" and i % 2:
                    continue
                d.line((x, top + s * 0.06, x - s * 0.06, top + s * 0.28), fill=DROP, width=round(s * 0.045))
        if c in ("snowy", "snowy-rainy", "hail"):
            r = s * (0.045 if c == "hail" else 0.04)
            spots = ((0.3, 0.62), (0.5, 0.7), (0.7, 0.62), (0.4, 0.82), (0.6, 0.82))
            if c == "snowy-rainy":
                spots = ((0.5, 0.66), (0.5, 0.86))
            for px, py in spots:
                d.ellipse((s * px - r, s * py - r, s * px + r, s * py + r), fill=CLOUD)
        if c in ("lightning", "lightning-rainy"):
            x, y = s * 0.52, top + s * 0.02
            d.polygon(
                [(x, y), (x - s * 0.12, y + s * 0.22), (x - s * 0.02, y + s * 0.22), (x - s * 0.08, y + s * 0.42),
                 (x + s * 0.12, y + s * 0.14), (x + s * 0.02, y + s * 0.14), (x + s * 0.08, y)],
                fill=BOLT,
            )  # fmt: skip
        if c == "exceptional":
            d.text((s * 0.5, s * 0.72), "!", font=_font(round(s * 0.3), True), fill=BOLT, anchor="mm")
    return img.resize((size, size), Image.Resampling.LANCZOS)


# ---- the picture ----


def _deg(t: float | None, unit: str = "°") -> str:
    if t is None:
        return "–"
    n = round(t)
    return f"{'−' if n < 0 else ''}{abs(n)}{unit}"


def _mm(p: float | None) -> str:
    if not p or p < 0.1:
        return ""
    return f"{p:.1f}".replace(".", ",") + " mm" if p < 10 else f"{round(p)} mm"


def _sky(w: Weather) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    if not w.daytime or w.condition == "clear-night":
        return _NIGHT if w.condition in ("clear-night", "sunny", "partlycloudy") else _NIGHT_CLOUDY
    return _SKY.get(w.condition, _SKY["cloudy"])


def _gradient(top, bottom, size: tuple[int, int] = (W, H)) -> Image.Image:
    w, h = size
    col = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / (h - 1)
        col.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True)))
    return col.resize((w, h))


def _panel(im: Image.Image, box, alpha: int = 34, radius: int = 36) -> None:
    """A see-through white rounded box over what is there (ImageDraw would replace the pixels, not blend)."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=(255, 255, 255, alpha))
    im.alpha_composite(layer)


def _where(d: ImageDraw.ImageDraw, w: Weather, x0: int, y: int) -> None:
    """Where and when."""
    if w.location:
        d.text((x0, y), w.location, font=_font(40, False), fill=MUTED)
        y += 58
    d.text((x0, y), f"{DAYS[w.now.weekday()]} {w.now.day}. {MONTHS[w.now.month - 1]}", font=_font(56, True),
           fill=WHITE)  # fmt: skip


def _now(im: Image.Image, d: ImageDraw.ImageDraw, w: Weather, x0: int, top: int) -> None:
    """The weather now: a big icon, the temperature, what it is, and the day's high and low and the wind."""
    big = icon(w.condition, 380, w.daytime)
    im.alpha_composite(big, (x0 - 20, top))
    tx = x0 + 400
    d.text((tx, top + 30), _deg(w.temperature), font=_font(200, True), fill=WHITE)
    d.text((tx + 6, top + 270), CONDITIONS.get(w.condition, w.condition), font=_font(52, False), fill=WHITE)
    details = []
    if w.high is not None or w.low is not None:
        details.append(f"H {_deg(w.high)}   L {_deg(w.low)}")
    if w.wind_speed is not None:
        details.append(f"Vind {round(w.wind_speed)} {w.wind_unit}")
    for i, line in enumerate(details):
        d.text((tx + 6, top + 345 + i * 54), line, font=_font(42, False), fill=MUTED)


def _hours(im: Image.Image, d: ImageDraw.ImageDraw, w: Weather, x0: int, x1: int, top: int) -> None:
    """The next hours, in a row of columns."""
    hours = w.hours[:8]
    if not hours:
        return
    bottom = top + 350
    _panel(im, (x0 - 20, top, x1 + 20, bottom))
    col = (x1 - x0) / len(hours)
    for i, h in enumerate(hours):
        cx = x0 + col * (i + 0.5)
        d.text((cx, top + 40), f"{h.time.hour:02d}", font=_font(36, False), fill=MUTED, anchor="ma")
        day = w.daytime if h.daytime is None else h.daytime
        im.alpha_composite(icon(h.condition, 92, day), (round(cx - 46), top + 96))
        d.text((cx, top + 210), _deg(h.temperature), font=_font(44, True), fill=WHITE, anchor="ma")
        if mm := _mm(h.precipitation):
            d.text((cx, top + 272), mm.replace(" mm", ""), font=_font(32, False), fill=DROP, anchor="ma")


def _days(im: Image.Image, d: ImageDraw.ImageDraw, w: Weather, x0: int, x1: int, top: int) -> None:
    """The next days: name, icon, rain, low – bar – high."""
    days = w.days[:5]
    if not days:
        return
    row = 118
    _panel(im, (x0 - 20, top, x1 + 20, top + row * len(days) + 40))
    lows = [dd.low if dd.low is not None else dd.high for dd in days]
    lo, hi = min(lows), max(dd.high for dd in days)
    span = max(1.0, hi - lo)
    bar0, bar1 = x0 + 560, x1 - 110
    for i, dd in enumerate(days):
        cy = top + 20 + row * i + row // 2
        name = "I dag" if dd.time.date() == w.now.date() else DAYS[dd.time.weekday()].capitalize()
        d.text((x0 + 10, cy), name, font=_font(44, True), fill=WHITE, anchor="lm")
        im.alpha_composite(icon(dd.condition, 84), (x0 + 240, cy - 42))
        if mm := _mm(dd.precipitation):
            d.text((x0 + 340, cy), mm, font=_font(32, False), fill=DROP, anchor="lm")
        low = lows[i]
        d.text((bar0 - 24, cy), _deg(low), font=_font(40, False), fill=MUTED, anchor="rm")
        d.text((bar1 + 24, cy), _deg(dd.high), font=_font(40, True), fill=WHITE, anchor="lm")
        _panel(im, (bar0, cy - 6, bar1, cy + 6), alpha=60, radius=6)
        a = bar0 + (bar1 - bar0) * (low - lo) / span
        b = bar0 + (bar1 - bar0) * (dd.high - lo) / span
        d.rounded_rectangle((a, cy - 6, max(a + 12, b), cy + 6), radius=6, fill=WHITE)


def card(w: Weather, size: tuple[int, int] = (W, H)) -> bytes:
    im = _gradient(*_sky(w), size).convert("RGBA")
    d = ImageDraw.Draw(im)
    width, height = size
    if width > height:
        x0, x1 = MARGIN, width - MARGIN
        _where(d, w, x0, 90)
        if not (w.hours or w.days):  # nothing beside it: in the middle
            _now(im, d, w, (width - 860) // 2, (height - 440) // 2)
            return _jpeg(im)
        _now(im, d, w, x0, max(300, (height - 440) // 2))  # the block is about 440 high, 860 wide
        hx = round(width * 0.47)
        _hours(im, d, w, hx, x1, 90)
        _days(im, d, w, hx, x1, 500)
    else:
        x0, x1 = MARGIN, width - MARGIN
        _where(d, w, x0, 110)
        _now(im, d, w, x0, 300)
        _hours(im, d, w, x0, x1, 840)
        _days(im, d, w, x0, x1, 1250)
    return _jpeg(im)


def _jpeg(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=90, subsampling=0)
    return out.getvalue()
