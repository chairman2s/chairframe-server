"""A woodcutter's tools: flat inks, carved lines that swell and taper, and tone made only of lines.

Everything is drawn a few times larger on a block, one ink number per point, and printed at the end: each dot of the
panel gets the ink that covers most of it. On panels without colour, a colour becomes lines (or a grey ink) of about
the same darkness, and the black key block stays as it is.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw

from . import ink
from .model import Inks

F32 = np.float32
INK = {name: i for i, name in enumerate(("white", "black", "red", "yellow", "blue", "green", "light", "dark"))}
_COLOUR = np.array([ink.NAMES[n] for n in INK], np.uint8)
# without colour: how much of the area becomes black lines, and which way they run (degrees)
_LINES = {
    "red": (0.62, 45),
    "yellow": (0.0, 0),
    "blue": (0.5, 0),
    "green": (0.6, 90),
    "light": (0.25, 0),
    "dark": (0.6, 0),
}
_GREYS = {"red": "dark", "yellow": "white", "blue": "dark", "green": "dark"}
Point = tuple[float, float]


class Block:
    """A block of wood, w x h dots of the panel; all lengths below are in those dots."""

    def __init__(self, w: int, h: int, inks: Inks, seed: int = 1, over: int | None = None, pitch: float | None = None):
        self.w, self.h, self.inks = w, h, inks
        self.k = over or (5 if w * h < 20_000 else 4 if w * h < 160_000 else 3 if w * h < 600_000 else 2)
        self.rng = np.random.default_rng(seed)
        self.pitch = pitch or max(4.2, min(w, h) / 85)  # between two carved lines
        self.a = np.zeros((h * self.k, w * self.k), np.uint8)
        self.x = ((np.arange(w * self.k, dtype=F32) + 0.5) / self.k)[None, :]
        self.y = ((np.arange(h * self.k, dtype=F32) + 0.5) / self.k)[:, None]
        self.colour = inks == Inks.SIX

    # ---- masks ----

    def shape(self, *polygons: Sequence[Point], round_: Iterable[tuple[float, float, float]] = ()) -> np.ndarray:
        """Polygons and discs (x, y, radius) together."""
        im = Image.new("1", (self.w * self.k, self.h * self.k))
        d = ImageDraw.Draw(im)
        k = self.k
        for p in polygons:
            if len(p) > 2:
                d.polygon([(x * k, y * k) for x, y in p], fill=1)
        for x, y, r in round_:
            d.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=1)
        return np.asarray(im)

    def noise(self, size: float, stretch: float = 1.0) -> np.ndarray:
        """A soft field, about -1..1, with lumps of the given size (`stretch` times as wide)."""
        m, n = int(self.h / size) + 4, int(self.w / size / stretch) + 4
        im = Image.fromarray(self.rng.normal(0, 0.55, (m, n)).astype(F32))
        box = (1, 1, 1 + self.w / size / stretch, 1 + self.h / size)
        return np.asarray(im.resize((self.w * self.k, self.h * self.k), Image.Resampling.BICUBIC, box=box))

    def lines(
        self,
        weight,
        across: np.ndarray | None = None,
        *,
        angle: float = 0,
        pitch: float | None = None,
        wobble: float = 0.35,
    ) -> np.ndarray:
        """Carved lines: `weight` 0..1 of the area (a number or a field). They run along `angle` (degrees, 0 is
        level), or where the field `across` (in dots) is constant."""
        pitch = pitch or self.pitch
        if across is None:
            t = math.radians(angle)
            across = self.y * math.cos(t) - self.x * math.sin(t)
        phase = across / pitch
        if wobble:
            phase = phase + wobble * 0.5 * self.noise(pitch * 9, 2)
            weight = weight + wobble * 0.22 * self.noise(pitch * 2.2, 3) * (np.asarray(weight) > 0.02)
        return np.abs(phase - np.floor(phase) - 0.5) * 2 < weight

    # ---- printing ----

    def put(self, mask: np.ndarray, name: str) -> None:
        """An ink on part of the block."""
        mask = np.broadcast_to(mask, self.a.shape)
        if self.colour or name in ("black", "white"):
            self.a[mask] = INK[name]
        elif self.inks == Inks.GREY4:
            self.a[mask] = INK[_GREYS.get(name, name)]
        else:
            weight, angle = _LINES[name]
            self.a[mask] = INK["white"]
            if weight:
                self.a[mask & self.lines(weight, angle=angle)] = INK["black"]

    def mark(self, mask: np.ndarray, name: str) -> None:
        """Thin lines and small spots: solid also where there is no colour."""
        self.put(
            mask,
            name
            if self.colour or name == "white"
            else "dark"
            if self.inks == Inks.GREY4 and name != "black"
            else "black",
        )

    def draw(
        self, name: str, *polygons: Sequence[Point], round_: Iterable[tuple[float, float, float]] = ()
    ) -> np.ndarray:
        mask = self.shape(*polygons, round_=round_)
        self.put(mask, name)
        return mask

    def print(self, wobble: float = 0.0) -> Image.Image:
        """The finished picture; `wobble` (dots) makes every edge a little uneven, as cut by hand."""
        a = self.a
        if wobble:
            H, W = a.shape
            size = max(5.0, self.pitch * 1.6)
            dy = (np.arange(H)[:, None] + self.noise(size) * wobble * self.k).round().astype(np.int32).clip(0, H - 1)
            dx = (np.arange(W)[None, :] + self.noise(size) * wobble * self.k).round().astype(np.int32).clip(0, W - 1)
            a = a[dy, dx]
        k = self.k
        used = np.unique(a)
        cover = [np.asarray(Image.fromarray((a == i).astype(np.uint8) * 255).reduce(k)).astype(np.int16) for i in used]
        # a thin black line keeps its place against the larger areas beside it
        cover = np.stack([c * 1.12 if i == INK["black"] else c for c, i in zip(cover, used, strict=True)])
        return Image.fromarray(_COLOUR[used[cover.argmax(0)]])


# ---- strokes: outlines as lists of points ----


def stroke(points: Sequence[Point], width: float, taper: tuple[float, float] = (0.0, 0.0)) -> list[Point]:
    """A line through the points as an outline that swells in the middle; `taper` is the width at each end, of 1."""
    p = np.asarray(points, float)
    if len(p) < 8:  # corners stay corners
        at = np.linspace(0, len(p) - 1, 6 * (len(p) - 1) + 1)
        p = np.stack([np.interp(at, range(len(p)), p[:, i]) for i in (0, 1)], 1)
    d = np.gradient(p, axis=0)
    d /= np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    side = np.stack([-d[:, 1], d[:, 0]], 1)
    t = np.linspace(0, 1, len(p))
    a, b = taper
    full = np.minimum(1, np.minimum(a + (1 - a) * t / 0.35, b + (1 - b) * (1 - t) / 0.45))
    half = (np.sin(full * math.pi / 2) * width / 2)[:, None]
    return [tuple(v) for v in np.concatenate([p + side * half, (p - side * half)[::-1]])]


def curve(*points: Point, n: int = 24) -> list[Point]:
    """A smooth line through the points (Catmull-Rom)."""
    p = np.asarray(points, float)
    if len(p) == 2:
        return [tuple(v) for v in p[0] + (p[1] - p[0]) * np.linspace(0, 1, n)[:, None]]
    p = np.concatenate([[2 * p[0] - p[1]], p, [2 * p[-1] - p[-2]]])
    out = []
    t = np.linspace(0, 1, max(3, n // (len(p) - 3)), endpoint=False)[:, None]
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:], strict=False):
        out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t**2 + (3 * b - a - 3 * c + d) * t**3))
    return [tuple(v) for v in np.concatenate([*out, p[-2:-1]])]


def arc(x: float, y: float, r: float, start: float, end: float, n: int = 24, flat: float = 1.0) -> list[Point]:
    """Part of a circle, degrees clockwise from the right."""
    t = np.radians(np.linspace(start, end, n))
    return [(x + r * math.cos(v), y + r * flat * math.sin(v)) for v in t]


def gouge(x: float, y: float, length: float, width: float, angle: float = 0.0, bend: float = 0.0) -> list[Point]:
    """One push of the gouge: a sliver, pointed at both ends, thickest a third of the way."""
    t = np.array([0, 0.12, 0.3, 0.5, 0.75, 1.0])
    half = np.array([0, 0.36, 0.5, 0.44, 0.22, 0]) * width
    along = (t - 0.5) * length
    mid = bend * length * (0.25 - (t - 0.5) ** 2) * 4
    c, s = math.cos(angle), math.sin(angle)
    pts = [*zip(along, mid - half, strict=True), *zip(along[::-1], (mid + half)[::-1], strict=True)]
    return [(x + a * c - b * s, y + a * s + b * c) for a, b in pts]


def scatter(rng: np.random.Generator, box: tuple[float, float, float, float], gap: Point) -> list[Point]:
    """Places over a box, evenly but not in rows."""
    x0, y0, x1, y1 = box
    out = []
    for i in range(int((y1 - y0) / gap[1]) + 1):
        for j in range(int((x1 - x0) / gap[0]) + 2):
            u, v = rng.uniform(-0.38, 0.38, 2)
            out.append((x0 + (j + 0.5 * (i % 2) + u) * gap[0], y0 + (i + 0.5 + v) * gap[1]))
    return out
