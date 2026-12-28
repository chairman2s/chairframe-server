"""Pictures in ink for the morning page: weather, special days, landscapes and photographs, all in pure inks.

cut.py        a woodcutter's tools: flat inks, carved lines
landscape.py  a Nordic landscape for season and weather
festive.py    special days
dots.py       photographs and paintings, and which of them suit the inks
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ..weathercard import CONDITIONS, Weather
from . import dots, festive, ink, landscape
from .cut import Block, arc, curve, stroke
from .model import Inks, Special

# ---- weather ----


class _Icon(Block):
    """Weather signs on a square block; lengths are parts of its side."""

    def __init__(self, size: int, inks: Inks) -> None:
        super().__init__(size, size, inks, over=max(4, min(10, round(900 / size))), pitch=max(3.4, size * 0.042))
        self.edge = size * 0.03 + 1  # stays white all round
        self.x, self.y = self.x - self.edge, self.y - self.edge
        self.s = size - 2 * self.edge
        self.line = max(1.7 / size, 0.026)  # half of an outline's width shows outside the shape
        self.fine = size >= 64  # room for carved lines inside the shapes

    def shape(self, *polygons, round_=()) -> np.ndarray:
        e = self.edge
        moved = [[(x + e, y + e) for x, y in p] for p in polygons]
        return super().shape(*moved, round_=[(x + e, y + e, r) for x, y, r in round_])

    def colour_of(self, name: str) -> str:
        """Small marks stay solid where there is no colour."""
        return name if self.colour else "black"

    def cut(self, name: str, *polygons, round_=()) -> np.ndarray:
        s = self.s
        shapes = [[(x * s, y * s) for x, y in p] for p in polygons]
        return self.draw(name, *shapes, round_=[(x * s, y * s, r * s) for x, y, r in round_])

    def mask(self, *polygons, round_=()) -> np.ndarray:
        s = self.s
        shapes = [[(x * s, y * s) for x, y in p] for p in polygons]
        return self.shape(*shapes, round_=[(x * s, y * s, r * s) for x, y, r in round_])

    def sun(self, x: float, y: float, r: float, rays: int = 16) -> None:
        line = self.line
        rays = rays if self.s * r > 13 else 12 if self.s * r > 8 else 8
        for grow, name in ((line, "black"), (0.0, "yellow")):
            if name == "yellow" and not (self.colour and self.s * r > 12):
                continue
            for i in range(rays):
                a = 2 * math.pi * i / rays - math.pi / 2
                long = i % 2 == 0
                foot, tip = r * 1.26 - grow * 0.4, r * (2.05 if long else 1.72) + grow * 1.6
                half = r * (0.17 if long else 0.1) * (16 / rays) ** 0.6 + grow * 0.75
                c, d = math.cos(a), math.sin(a)
                if long or rays < 12:
                    ray = [(foot, -half), (tip, 0), (foot, half)]
                else:  # a flame between the straight ones
                    ray = [
                        (foot, -half),
                        (r * 1.5, -half * 0.2 - r * 0.07),
                        (tip, 0),
                        (r * 1.5, half * 1.6 - r * 0.07),
                        (foot, half),
                    ]
                self.cut(name, [(x + u * c - v * d, y + u * d + v * c) for u, v in ray])
        self.cut("black", round_=[(x, y, r + line)])
        disc = self.cut("yellow", round_=[(x, y, r)])
        if self.fine and self.s * r > 12:
            shade = disc & ~self.mask(round_=[(x - r * 0.42, y - r * 0.42, r * 1.12)])
            dist = np.hypot(self.x - (x - r * 0.42) * self.s, self.y - (y - r * 0.42) * self.s)
            deep = np.clip((dist / (r * self.s) - 1.0) * 1.35, 0, 0.62)
            self.put(shade & self.lines(deep, dist, wobble=0.1), "black")

    def moon(self, x: float, y: float, r: float) -> None:
        line = self.line
        bite = (x + r * 0.46, y - r * 0.3, r * 0.86)
        outer = self.mask(round_=[(x, y, r + line)]) & ~self.mask(round_=[(bite[0], bite[1], bite[2] - line)])
        inner = self.mask(round_=[(x, y, r)]) & ~self.mask(round_=[bite])
        self.put(outer, "black")
        self.put(inner, "yellow")
        if self.fine:
            dist = np.hypot(self.x - bite[0] * self.s, self.y - bite[1] * self.s) / (r * self.s)
            deep = np.clip((dist - 1.08) * 1.1, 0, 0.75)
            self.put(inner & self.lines(deep, dist * r * self.s, wobble=0.1), "black")

    def star(self, x: float, y: float, r: float) -> None:
        def points(q: float) -> list[tuple[float, float]]:
            return [
                (x + q * k * math.cos(t), y + q * k * math.sin(t))
                for i in range(8)
                for k, t in [((1, 0.3)[i % 2], math.pi * (i / 4 - 0.5))]
            ]

        if self.colour and self.s * r > 6:
            self.cut("black", points(r + self.line * 2.4))
            self.cut("yellow", points(r))
        else:
            self.cut("black", points(r + self.line))

    def cloud(self, x: float, y: float, w: float, dark: bool = False) -> None:
        """A cloud w wide with its top left at (x, y); about 0.62 w tall."""
        puffs = [(0.17, 0.44, 0.17), (0.35, 0.27, 0.2), (0.6, 0.23, 0.23), (0.83, 0.42, 0.18), (0.5, 0.4, 0.19)]
        puffs = [(x + a * w, y + b * w, r * w) for a, b, r in puffs]
        base = [
            (x + 0.17 * w, y + 0.4 * w),
            (x + 0.83 * w, y + 0.4 * w),
            (x + 0.83 * w, y + 0.6 * w),
            (x + 0.17 * w, y + 0.6 * w),
        ]

        def body(grow: float = 0, dx: float = 0, dy: float = 0) -> np.ndarray:
            flat = [
                (base[0][0] + dx, base[0][1] + dy),
                (base[1][0] + dx, base[1][1] + dy),
                (base[2][0] + dx, base[2][1] + dy + grow),
                (base[3][0] + dx, base[3][1] + dy + grow),
            ]
            return self.mask(flat, round_=[(a + dx, b + dy, r + grow) for a, b, r in puffs])

        line = self.line
        self.put(body(line) | body(line, line * 0.5, line * 0.7), "black")
        inside = body()
        if dark:
            light = inside & ~body(0, w * 0.045, w * 0.06)
            if self.fine:  # white cuts along the lit side of every puff
                near = np.min(
                    [
                        np.abs(np.hypot(self.x - (a - w * 0.01) * self.s, self.y - b * self.s) - r * self.s * 0.62)
                        for a, b, r in puffs[:4]
                    ],
                    0,
                )
                lit = body(-w * 0.03) & ~self.mask(
                    round_=[(a + w * 0.05, b + w * 0.05, r * 0.86) for a, b, r in puffs[:4]]
                )
                self.put(lit & (near < self.s * w * 0.014) & ~body(-w * 0.085), "white")
                y1 = (y + 0.6 * w) * self.s  # and level ones along the foot
                foot = np.clip((self.y - y1) / (0.13 * w * self.s) + 0.62, 0, 0.5) * (self.x > (x + 0.12 * w) * self.s)
                self.put(inside & (self.x < (x + 0.93 * w) * self.s) & self.lines(foot, wobble=0.1), "white")
            self.put(light, "white")
            return
        self.put(inside, "white")
        shade = inside & ~body(0, -w * 0.05, -w * 0.1)
        if self.fine:
            low = np.clip((self.y / self.s - (y + 0.22 * w)) / (0.4 * w), 0.25, 0.85)
            shade |= inside & (self.y > (y + 0.47 * w) * self.s)
            self.put(shade & self.lines(low, wobble=0.1), "black")
            for a, b, r in (puffs[1], puffs[2]):  # the round of the puffs
                self.put(
                    inside
                    & self.mask(
                        [
                            (u / self.s, v / self.s)
                            for u, v in stroke(
                                [(p * self.s, q * self.s) for p, q in arc(a, b, r * 0.72, 285, 365)], self.s * w * 0.022
                            )
                        ]
                    ),
                    "black",
                )
        else:
            self.put(inside & ~body(0, 0, -w * 0.075), "black")

    def drops(self, spots: list[tuple[float, float]], length: float, width: float) -> None:
        name = self.colour_of("blue")
        width = max(width, 2.6 / self.s)
        for x, y in spots:
            self.cut(
                name,
                [
                    (x + length * 0.36, y - length * 0.5),
                    (x + width * 0.25, y + length * 0.32),
                    (x - width * 0.12, y + length * 0.5),
                    (x - width * 0.55, y + length * 0.42),
                    (x - width * 0.6, y + length * 0.18),
                ],
            )

    def flake(self, x: float, y: float, r: float) -> None:
        name = self.colour_of("blue")
        w = max(r * 0.2, 0.95 / self.s)
        arms = []
        for i in range(6):
            a = math.pi * i / 3 + math.pi / 6
            c, d = math.cos(a), math.sin(a)
            arms.append(
                [
                    (x - d * w * 0.6, y + c * w * 0.6),
                    (x + c * r - d * w * 0.8, y + d * r + c * w * 0.8),
                    (x + c * r * 1.12, y + d * r * 1.12),
                    (x + c * r + d * w * 0.8, y + d * r - c * w * 0.8),
                    (x + d * w * 0.6, y - c * w * 0.6),
                ]
            )
            if self.s * r > 9:
                for turn in (-1, 1):
                    b = a + turn * 0.95
                    p, q = x + c * r * 0.52, y + d * r * 0.52
                    e, f = math.cos(b) * r * 0.42, math.sin(b) * r * 0.42
                    n = w * 0.62
                    arms.append([(p - f / r * n, q + e / r * n), (p + e, q + f), (p + f / r * n, q - e / r * n)])
        self.cut(name, *arms, round_=[(x, y, w * 1.3)])

    def stone(self, x: float, y: float, r: float) -> None:
        r = max(r, 2.6 / self.s)
        self.cut(self.colour_of("blue"), round_=[(x, y, r)])
        self.cut("white", round_=[(x - r * 0.18, y - r * 0.18, r * 0.55)])

    def bolt(self, x: float, y: float, h: float) -> None:
        p = [(0.16, 0), (0.44, 0), (0.3, 0.36), (0.52, 0.36), (0.06, 1.0), (0.18, 0.52), (-0.04, 0.52)]
        q = [(x + (a - 0.24) * h, y + b * h) for a, b in p]
        edge = stroke([*q, q[0], q[1]], self.line * 2.6, (1, 1))
        self.cut("black", q, edge, round_=[(a, b, self.line * 1.3) for a, b in [*q[:4], *q[5:]]])
        self.cut("yellow", q)

    def gust(self, x0: float, x1: float, y: float, r: float, up: bool = True, name: str = "black") -> None:
        """A streak of wind that curls at its end."""
        turn = -1 if up else 1
        run = curve((x0, y + 0.012 * turn), (x0 + (x1 - x0) * 0.35, y - 0.012), (x1 - r * 0.6, y), n=20)
        t = np.linspace(0, 1, 30)
        angle = math.pi / 2 - t * math.pi * 1.62
        rr = r * (1 - 0.42 * t)
        cx, cy = x1 - r * 0.6, y + turn * r
        curl = [(cx + q * math.cos(a), cy - turn * q * math.sin(a)) for q, a in zip(rr, angle, strict=True)]
        pts = [(a * self.s, b * self.s) for a, b in [*run, *curl[1:]]]
        self.put(self.shape(stroke(pts, max(2.6, self.s * 0.052), (0.05, 0.45))), name)


def weather_icon(condition: str, size: int, inks: Inks, daytime: bool = True) -> Image.Image:
    """The weather as a small woodcut on white; legible from 40 dots."""
    c = condition if condition in CONDITIONS else "cloudy"
    b = _Icon(size, inks)
    if c == "sunny" and daytime:
        b.sun(0.5, 0.5, 0.225)
    elif c in ("sunny", "clear-night"):
        b.moon(0.46, 0.53, 0.36)
        for x, y, r in ((0.78, 0.2, 0.1), (0.68, 0.46, 0.065), (0.9, 0.5, 0.05)):
            b.star(x, y, r)
    elif c == "partlycloudy":
        if daytime:
            b.sun(0.63, 0.35, 0.155)
        else:
            b.moon(0.66, 0.32, 0.25)
            b.star(0.2, 0.2, 0.07)
        b.cloud(0.05, 0.42, 0.76)
    elif c == "cloudy":
        b.cloud(0.3, 0.08, 0.64, dark=True)
        b.cloud(0.05, 0.3, 0.84)
    elif c == "exceptional":
        b.cloud(0.07, 0.24, 0.86, dark=True)
        for grow, name in ((b.line * 1.6, "white"), (0, "red" if b.colour else "black")):
            b.cut(
                name,
                [
                    (0.44 - grow, 0.3 - grow),
                    (0.56 + grow, 0.3 - grow),
                    (0.53 + grow, 0.62 + grow),
                    (0.47 - grow, 0.62 + grow),
                ],
                round_=[(0.5, 0.71, 0.055 + grow)],
            )
    elif c == "fog":
        b.cloud(0.12, 0.05, 0.76)
        for i, (x0, x1) in enumerate(((0.04, 0.84), (0.16, 0.97), (0.07, 0.8))):
            y = 0.655 + i * 0.13
            s = b.s
            pts = curve(
                (x0 * s, y * s), (x0 * s + 0.2 * s, (y - 0.02) * s), (0.5 * s, (y + 0.012) * s), (x1 * s, y * s)
            )
            b.put(b.shape(stroke(pts, max(2.6, s * 0.06), (0.1, 0.1))), "black")
    elif c == "windy":
        b.gust(0.05, 0.8, 0.42, 0.15)
        b.gust(0.12, 0.93, 0.58, 0.12, name=b.colour_of("blue"))
        b.gust(0.05, 0.68, 0.72, 0.1, up=False)
    elif c == "windy-variant":
        b.cloud(0.1, 0.05, 0.78, dark=True)
        b.gust(0.05, 0.92, 0.7, 0.09, name=b.colour_of("blue"))
        b.gust(0.14, 0.72, 0.83, 0.07, up=False)
    else:
        dark = c in ("pouring", "hail", "lightning", "lightning-rainy")
        b.cloud(0.07, 0.04, 0.86, dark=dark)
        if c == "rainy":
            b.drops([(0.24, 0.78), (0.49, 0.84), (0.74, 0.78)], 0.24, 0.08)
        elif c == "pouring":
            if size < 80:
                b.drops([(0.15, 0.8), (0.37, 0.84), (0.59, 0.8), (0.81, 0.84)], 0.28, 0.085)
            else:
                rows = [(0.16, 0.74), (0.36, 0.74), (0.56, 0.74), (0.76, 0.74), (0.25, 0.9), (0.45, 0.9), (0.65, 0.9)]
                b.drops(rows, 0.18, 0.066)
        elif c == "snowy":
            for x, y in ((0.22, 0.78), (0.5, 0.86), (0.78, 0.78)):
                b.flake(x, y, 0.115)
        elif c == "snowy-rainy":
            b.flake(0.27, 0.82, 0.115)
            b.flake(0.74, 0.82, 0.115)
            b.drops([(0.5, 0.8)], 0.22, 0.07)
        elif c == "hail":
            for x, y in ((0.2, 0.74), (0.42, 0.8), (0.64, 0.74), (0.82, 0.83), (0.3, 0.92), (0.55, 0.93)):
                b.stone(x, y, 0.047)
        elif c == "lightning":
            b.bolt(0.5, 0.44, 0.49)
        else:
            b.bolt(0.54, 0.44, 0.48)
            b.drops([(0.2, 0.76), (0.33, 0.88), (0.78, 0.76), (0.88, 0.88)], 0.17, 0.06)
    return b.print()


# ---- pictures ----


def special(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """The picture for a special day: flags, a cake with the right age, Advent candles, Christmas, fireworks, or an
    ornament of the season with the day's own sign."""
    return festive.special(sp, day, size, inks)


def scenery(weather: Weather | None, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """A woodcut landscape in the day's season and weather; the same all day, another one tomorrow."""
    return landscape.landscape(weather, day, size, inks)


def photo(path: Path, size: tuple[int, int], inks: Inks, ppi: int = 150, engrave: bool = False) -> Image.Image:
    """A photograph or painting in dots of pure ink, cropped to the size; white at the sides if the crop would lose too
    much. `engrave` draws it in strokes on a black-ink panel: only for pictures known to have no people in them."""
    with Image.open(path) as f:
        f.draft("RGB", (size[0] * 2, size[1] * 2))
        im = ImageOps.exif_transpose(f).convert("RGB")
    im = dots.cropped(dots.trimmed(im), size)
    made = dots.picture(im, inks, ppi, engrave=engrave)
    if made.size == size:
        return made
    page = Image.new("RGB", size, ink.WHITE)
    page.paste(made, ((size[0] - made.width) // 2, (size[1] - made.height) // 2))
    return page


def suits(path: Path, inks: Inks) -> float:
    """How well a picture will look in these inks, 0 to 1: dark, soft ones low, prints and clear shapes high."""
    with Image.open(path) as f:
        f.draft("RGB", (400, 400))
        f.thumbnail((400, 400))
        return dots.promise(f.convert("RGB"), inks)
