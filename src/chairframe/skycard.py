"""The sky above you right now, as through a tall window: stars, constellations, the Moon and the planets in their
real places, over a dark landscape. Computed here (astronomy-engine); nothing is fetched. Norwegian (bokmål).

    card(v: View, size=(1080, 1920)) -> bytes      a JPEG of that size, upright. Wider than tall (a landscape frame,
        1920×1200): a wide window, lower in the sky, with more of the horizon.

The projection is stereographic: it keeps the constellations' shapes. `now` is local time with its offset.
"""

from __future__ import annotations

import io
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from importlib.resources import files

import astronomy as astro
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .notecard import _font
from .render import H, W
from .weathercard import DAYS, MONTHS

DIRECTIONS = {"north": (0, "nord"), "east": (90, "øst"), "south": (180, "sør"), "west": (270, "vest")}


@dataclass(frozen=True)
class Shape:
    """The window: its size, where the middle of the view is on it, the scale (2R pixels is one unit of the
    stereographic plane) and how high the middle of the view is above the horizon (degrees)."""

    w: int
    h: int
    cx: float
    cy: float
    r: float
    look_up: float
    captions: int  # the captions' top


TALL = Shape(W, H, W / 2, 840.0, 880.0, 42.0, 1640)


def shape(size: tuple[int, int]) -> Shape:
    w, h = size
    if w <= h:
        return TALL if size == (W, H) else Shape(w, h, w / 2, h * 0.4375, h * 0.4583, 42.0, round(h * 0.854))
    k = h / 1200  # 1920×1200, and others scaled from it: about 115° across, up to about 62°, the horizon at
    # about 0.8 h in the middle (it bends up towards the sides), the captions on the ground below it
    return Shape(w, h, w / 2, 430 * k, max(w * 0.45, 864 * k), 34.0, round(h - 250 * k))


NAMES = {
    "And": "Andromeda", "Aql": "Ørnen", "Aqr": "Vannmannen", "Ari": "Væren", "Aur": "Kusken",
    "Boo": "Bjørnevokteren", "Cam": "Sjiraffen",
    "CVn": "Jakthundene", "Cap": "Steinbukken", "Cas": "Kassiopeia", "Cep": "Kefeus", "Cet": "Hvalen",
    "CMa": "Store hund", "CMi": "Lille hund", "Cnc": "Krepsen", "CrB": "Den nordlige krone", "Cyg": "Svanen",
    "Del": "Delfinen", "Dra": "Dragen", "Eri": "Eridanus", "Gem": "Tvillingene", "Her": "Herkules", "Hya": "Hydra",
    "Leo": "Løven", "Lep": "Haren", "Lib": "Vekten", "Lyn": "Gaupa", "Lyr": "Lyren", "Oph": "Slangebæreren",
    "Ori": "Orion", "Peg": "Pegasus", "Per": "Perseus", "Psc": "Fiskene", "Sco": "Skorpionen",
    "Sgr": "Skytten", "Tau": "Tyren", "Tri": "Triangelet", "UMa": "Store bjørn", "UMi": "Lille bjørn",
    "Vir": "Jomfruen",
}  # fmt: skip
PLANETS = [
    (astro.Body.Mercury, "Merkur", (214, 200, 180)), (astro.Body.Venus, "Venus", (255, 250, 228)),
    (astro.Body.Mars, "Mars", (255, 158, 112)), (astro.Body.Jupiter, "Jupiter", (255, 236, 206)),
    (astro.Body.Saturn, "Saturn", (246, 222, 168)),
]  # fmt: skip
# the Sun's height -> colour high up, colour at the horizon
SKY = [
    (-18, (7, 13, 36), (30, 46, 88)), (-12, (9, 16, 44), (40, 54, 98)), (-6, (16, 28, 62), (92, 92, 124)),
    (-1, (44, 78, 134), (226, 152, 112)), (6, (58, 112, 182), (190, 206, 220)), (20, (52, 116, 200), (170, 206, 236)),
]  # fmt: skip
HILLS = (5, 8, 12)
WHITE, MUTED = (240, 244, 250), (168, 180, 198)


@dataclass
class View:
    latitude: float
    longitude: float
    now: datetime
    direction: str = "south"
    location: str = ""


@cache
def _data() -> dict:
    return json.loads((files("chairframe") / "skydata" / "sky.json").read_text(encoding="utf-8"))


def _vectors(ra, dec) -> np.ndarray:
    ra, dec = np.radians(np.asarray(ra, float)), np.radians(np.asarray(dec, float))
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], -1)


class _Window:
    """Where things are on the picture. Horizontal vectors: x north, y west, z up (astronomy-engine's)."""

    def __init__(self, v: View, size: tuple[int, int] = (W, H)) -> None:
        self.s = s = shape(size)
        t = v.now.astimezone(UTC)
        self.time = astro.Time.Make(t.year, t.month, t.day, t.hour, t.minute, t.second)
        self.observer = astro.Observer(v.latitude, v.longitude, 0)
        m = astro.Rotation_EQJ_HOR(self.time, self.observer).rot
        self.rot = np.array(m).T  # astronomy-engine stores it [source][target]
        az = math.radians(DIRECTIONS[v.direction][0])
        alt = math.radians(s.look_up)
        ahead = np.array([math.cos(az), -math.sin(az), 0.0])
        up = np.array([0.0, 0.0, 1.0])
        self.mid = math.cos(alt) * ahead + math.sin(alt) * up
        self.top = -math.sin(alt) * ahead + math.cos(alt) * up
        self.right = np.array([-math.sin(az), -math.cos(az), 0.0])

    def project(self, hor: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(x, y, whether it is in front of the window at all)."""
        depth = hor @ self.mid
        s = self.s
        k = 2 * s.r / np.maximum(0.05, 1 + depth)
        return s.cx + k * (hor @ self.right), s.cy - k * (hor @ self.top), depth > -0.3

    def altitudes(self) -> tuple[np.ndarray, np.ndarray]:
        """The altitude (degrees) and the unit vector of every pixel."""
        s = self.s
        x = (np.arange(s.w, dtype=np.float32)[None, :] - s.cx) / (2 * s.r)
        y = (s.cy - np.arange(s.h, dtype=np.float32)[:, None]) / (2 * s.r)
        q = x * x + y * y
        a, b, c = 2 * x / (1 + q), 2 * y / (1 + q), (1 - q) / (1 + q)
        vec = (
            a[..., None] * self.right.astype(np.float32)
            + b[..., None] * self.top.astype(np.float32)
            + c[..., None] * self.mid.astype(np.float32)
        )
        return np.degrees(np.arcsin(np.clip(vec[..., 2], -1, 1))), vec

    def body(self, body: astro.Body) -> tuple[np.ndarray, float, float]:
        """(unit vector, altitude, azimuth) in degrees, with refraction."""
        eq = astro.Equator(body, self.time, self.observer, True, True)
        h = astro.Horizon(self.time, self.observer, eq.ra, eq.dec, astro.Refraction.Normal)
        a, z = math.radians(h.altitude), math.radians(h.azimuth)
        return (
            np.array([math.cos(a) * math.cos(z), -math.cos(a) * math.sin(z), math.sin(a)]),
            h.altitude,
            h.azimuth,
        )


def _sky_colours(sun_alt: float) -> tuple[np.ndarray, np.ndarray]:
    alts = [s[0] for s in SKY]
    pick = lambda i: np.array([np.interp(sun_alt, alts, [s[i][c] for s in SKY]) for c in range(3)], np.float32)  # noqa: E731
    return pick(1), pick(2)


def _star_colour(bv: float) -> np.ndarray:
    t = [(-0.3, (170, 195, 255)), (0.0, (205, 220, 255)), (0.4, (250, 248, 255)), (0.8, (255, 238, 210)),
         (1.2, (255, 214, 168)), (1.8, (255, 188, 132))]  # fmt: skip
    return np.array([np.interp(bv, [a for a, _ in t], [c[i] for _, c in t]) for i in range(3)], np.float32)


def _glow(px: np.ndarray, x: float, y: float, colour, strength: float, sigma: float) -> None:
    rad = math.ceil(sigma * 3.5)
    h, w = px.shape[:2]
    x0, x1 = max(0, int(x) - rad), min(w, int(x) + rad + 2)
    y0, y1 = max(0, int(y) - rad), min(h, int(y) + rad + 2)
    if x0 >= x1 or y0 >= y1:
        return
    gx = np.exp(-((np.arange(x0, x1) - x) ** 2) / (2 * sigma**2))
    gy = np.exp(-((np.arange(y0, y1) - y) ** 2) / (2 * sigma**2))
    px[y0:y1, x0:x1] += (strength * gy[:, None] * gx[None, :])[..., None] * np.asarray(colour, np.float32)


def _moon(px: np.ndarray, w: _Window, moon: np.ndarray, sun: np.ndarray, radius: int = 46) -> None:
    """The Moon's disc (larger than life) with its phase, lit from the Sun's side."""
    x, y, _ = w.project(moon)
    side = sun - moon * float(sun @ moon)  # along the sky, towards the Sun
    nx, ny, _ = w.project(moon + 0.02 * side / max(1e-6, float(np.linalg.norm(side))))
    ux, uy = float(nx - x), float(ny - y)
    n = math.hypot(ux, uy) or 1.0
    elong = math.acos(max(-1.0, min(1.0, float(sun @ moon))))
    light = np.array([math.sin(elong) * ux / n, math.sin(elong) * uy / n, -math.cos(elong)])
    _glow(px, float(x), float(y), (200, 214, 255), 0.16 * (1 - math.cos(elong)), radius * 2.2)
    h, w_ = px.shape[:2]
    x0, x1 = max(0, int(x) - radius - 2), min(w_, int(x) + radius + 3)
    y0, y1 = max(0, int(y) - radius - 2), min(h, int(y) + radius + 3)
    if x0 >= x1 or y0 >= y1:
        return
    dx = (np.arange(x0, x1)[None, :] - x) / radius
    dy = (np.arange(y0, y1)[:, None] - y) / radius
    rr = np.sqrt(dx * dx + dy * dy)
    z = np.sqrt(np.clip(1 - rr * rr, 0, 1))
    lit = np.clip((dx * light[0] + dy * light[1] + z * light[2]) * 5 + 0.4, 0, 1)
    edge = np.clip((1 - rr) * radius + 0.5, 0, 1)[..., None]
    disc = 22 + lit[..., None] * np.array([222, 218, 200], np.float32)
    part = px[y0:y1, x0:x1]
    px[y0:y1, x0:x1] = part * (1 - edge) + np.maximum(disc, part) * edge


def _hills(azimuth: np.ndarray) -> np.ndarray:
    """The landscape's height in degrees, by azimuth (radians). The same every time."""
    h = 2.6 + 1.3 * np.sin(HILLS[0] * azimuth + 0.7) + 0.8 * np.sin(HILLS[1] * azimuth + 2.1)
    return h + 0.4 * np.sin(HILLS[2] * 2 * azimuth + 0.3) + 0.12 * np.sin(97 * azimuth)


def moon_phase(longitude: float) -> str:
    """The phase's name from the Moon's longitude east of the Sun, 0 to 360."""
    for end, name in ((8, "Nymåne"), (82, "Voksende månesigd"), (98, "Første kvarter"), (172, "Voksende måne"),
                      (188, "Fullmåne"), (262, "Minkende måne"), (278, "Siste kvarter"),
                      (352, "Minkende månesigd")):  # fmt: skip
        if longitude < end:
            return name
    return "Nymåne"


def _towards(azimuth: float) -> str:
    return ["nord", "nordøst", "øst", "sørøst", "sør", "sørvest", "vest", "nordvest"][round(azimuth / 45) % 8]


def card(v: View, size: tuple[int, int] = (W, H)) -> bytes:
    w = _Window(v, size)
    width, height = size
    sun, sun_alt, _ = w.body(astro.Body.Sun)
    moon, moon_alt, moon_az = w.body(astro.Body.Moon)
    planets = [(name, colour, *w.body(b), astro.Illumination(b, w.time).mag) for b, name, colour in PLANETS]

    # the sky: darker overhead, the horizon's glow on the Sun's side
    alt, vec = w.altitudes()
    high, low = _sky_colours(sun_alt)
    t = np.exp(-np.clip(alt, 0, 90) / 16)
    towards_sun = np.clip(vec @ sun.astype(np.float32), -1, 1)
    dusk = float(np.interp(sun_alt, (-16, -6, 0, 10), (0, 1, 1, 0)))
    t = t * (1 + dusk * 0.5 * towards_sun)
    px = high + np.clip(t, 0, 1)[..., None] * (low - high)

    see = float(np.interp(sun_alt, (-14, -4, 4), (1.0, 0.5, 0.12)))  # how well the stars show
    data = _data()
    if see > 0.15:
        lines = Image.new("L", (width, height), 0)
        d = ImageDraw.Draw(lines)
        for ln in data["lines"]:
            x, y, ok = w.project(_vectors(*np.array(ln).T) @ w.rot.T)
            for i in range(len(x) - 1):
                if ok[i] and ok[i + 1] and max(abs(x[i] - x[i + 1]), abs(y[i] - y[i + 1])) < 1500:
                    d.line((x[i], y[i], x[i + 1], y[i + 1]), fill=round(85 * see), width=2)
        a = np.asarray(lines.filter(ImageFilter.GaussianBlur(0.6)), np.float32)[..., None] / 255
        px = px * (1 - a) + np.array([150, 185, 235], np.float32) * a

    stars = np.array(data["stars"])
    hor = _vectors(stars[:, 0], stars[:, 1]) @ w.rot.T
    x, y, ok = w.project(hor)
    for i in np.nonzero(ok & (hor[:, 2] > -0.02) & (x > -20) & (x < width + 20) & (y > -20) & (y < height + 20))[0]:
        mag = stars[i, 2]
        faint = min(1.0, 0.3 + 0.7 * hor[i, 2] / 0.25)  # dimmer through the thick air near the horizon
        bright = see * faint * min(1.0, 10 ** (-0.2 * (mag - 2.8)))
        if bright > 0.02:
            colour = _star_colour(stars[i, 3])
            _glow(px, x[i], y[i], colour, 1.1 * bright, max(1.1, 3.4 - 0.5 * mag))
            if mag < 1.6:
                _glow(px, x[i], y[i], colour, 0.18 * bright, 12 - 2.5 * mag)

    for _, colour, pv, p_alt, _, mag in planets:
        if p_alt > -1:
            X, Y, _ = w.project(pv)
            s = max(see, 0.5 if mag < -3 else see)
            _glow(px, float(X), float(Y), colour, 1.2 * s, max(2.2, 3.6 - 0.5 * mag))
            _glow(px, float(X), float(Y), colour, 0.18 * s, 13)
    if sun_alt > -1:
        X, Y, _ = w.project(sun)
        _glow(px, float(X), float(Y), (255, 226, 160), 0.35, 120)
        _glow(px, float(X), float(Y), (255, 250, 230), 2, 24)
    if moon_alt > -1:
        _moon(px, w, moon, sun)

    # names, then the landscape over it all
    im = Image.fromarray(np.clip(px, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im, "RGBA")
    taken: list[tuple[float, float, float, float]] = []

    def label(x: float, y: float, text: str, size: int, fill, bold: bool = False) -> None:
        font = _font(size, bold)
        half = d.textlength(text, font=font) / 2
        x = max(half + 24, min(width - half - 24, x))
        box = (x - half - 10, y - size, x + half + 10, y + size)
        if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in taken):
            return
        taken.append(box)
        d.text((x, y), text, font=font, fill=fill, anchor="mm")

    def in_view(x: float, y: float, altitude: float) -> bool:
        return altitude > 5 and -10 < x < width + 10 and 20 < y < height

    for name, colour, pv, p_alt, _, mag in planets:
        X, Y, front = w.project(pv)
        if front and in_view(X, Y, p_alt) and (see > 0.3 or mag < -3):
            label(float(X), float(Y) + 38, name, 32, (*colour, 255), True)
    if moon_alt > -1:
        X, Y, front = w.project(moon)
        if front and in_view(X, Y, moon_alt):
            label(float(X), float(Y) + 78, "Månen", 32, (*WHITE, 230), True)
    if see > 0.3:
        for ident, latin, ra, dec, rank in sorted(data["names"], key=lambda n: n[4]):
            hv = _vectors(ra, dec) @ w.rot.T
            X, Y, front = w.project(hv)
            altitude = math.degrees(math.asin(max(-1.0, min(1.0, hv[2]))))
            if rank <= 2 and front and in_view(X, Y, altitude) and altitude > 8:
                label(float(X), float(Y), NAMES.get(ident, latin), 27, (165, 190, 228, round(190 * see)))

    az = np.arctan2(-vec[..., 1], vec[..., 0])
    land = np.clip((_hills(az) - alt) * 14, 0, 1)  # about a pixel of soft edge
    shade = np.array([6, 9, 14], np.float32) + np.clip((sun_alt + 10) / 40, 0, 1) * np.array([18, 30, 26])
    ground = Image.new("RGB", (width, height), tuple(int(c) for c in shade))
    im.paste(ground, (0, 0), Image.fromarray((land * 255).astype(np.uint8)))

    _captions(im, v, w.s.captions, sun_alt, moon_alt, moon_az, planets, astro.MoonPhase(w.time))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92, subsampling=0)
    return out.getvalue()


def _captions(im: Image.Image, v: View, y: int, sun_alt, moon_alt, moon_az, planets, phase: float) -> None:
    d = ImageDraw.Draw(im)
    x = 70
    d.text((x, y), f"Himmelen mot {DIRECTIONS[v.direction][1]}", font=_font(52, True), fill=WHITE)
    when = f"{DAYS[v.now.weekday()]} {v.now.day}. {MONTHS[v.now.month - 1]} kl. {v.now:%H:%M}"
    d.text((x, y + 70), f"{v.location} · {when}" if v.location else when, font=_font(34, False), fill=MUTED)
    lit = round(50 * (1 - math.cos(math.radians(phase))))
    where = f"i {_towards(moon_az)}" if moon_alt > 0 else "under horisonten"
    d.text((x, y + 126), f"{moon_phase(phase)}, {lit} % · {where}", font=_font(34, False), fill=MUTED)
    up = [f"{n} i {_towards(p_az)}" for n, _, _, p_alt, p_az, mag in planets if p_alt > 3 and mag < 2.5]
    if sun_alt > -4:
        text = "Det er lyst nå: stjernene kommer fram når det mørkner"
    else:
        text = " · ".join(up[:3]) if up else "Ingen planeter oppe nå"
    d.text((x, y + 182), text, font=_font(34, False), fill=MUTED)
