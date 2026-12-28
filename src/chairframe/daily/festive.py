"""Special days in wood and ink: the flag on 17 May, a cake with the right age, Advent candles, Christmas, fireworks,
and an ornament for the other ones. Each picture finds room in anything from a wide strip to a tall column."""

from __future__ import annotations

import itertools
import math
from datetime import date, timedelta

import numpy as np
from PIL import Image

from .cut import Block, Point, arc, curve, gouge, scatter, stroke
from .landscape import Mood, Scene, season
from .model import Inks, Special


def special(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    draw = {"flags": flags, "birthday": birthday, "advent": advent, "christmas": christmas, "fireworks": fireworks}
    return draw.get(sp.scene or "", ornament)(sp, day, size, inks)


def _block(size: tuple[int, int], inks: Inks, seed: int) -> tuple[Block, float]:
    """A block, and a hundredth of its short side (a little more when it is long)."""
    w, h = size
    s = min(w, h) ** 0.75 * max(w, h) ** 0.25
    return Block(w, h, inks, seed, pitch=max(3.8, s / 95)), s / 100


# ---- 17 May ----


def flag(b: Block, x: float, y: float, wide: float, wave: float = 0.0, line: float = 0.0, lean: float = 0.0) -> None:
    """The Norwegian flag, 22 by 16 parts (6-1-2-1-12 across, 6-1-2-1-6 down), its top left at (x, y). Waves
    move it up and down only, so the parts keep their size. Without colour the blue is black and the red a grey of
    upright lines, as old engravers wrote red."""
    p = wide / 22

    def part(a: float, c: float, d: float, e: float, grow: float = 0) -> list[Point]:
        xs = np.linspace(a * p - grow, d * p + grow, 26)
        lift = wave * np.sin(xs / wide * 5.4) * (0.35 + 0.65 * xs / wide) + lean * xs
        top = [(x + q, y + c * p - grow + v) for q, v in zip(xs, lift, strict=True)]
        low = [(x + q, y + e * p + grow + v) for q, v in zip(xs, lift, strict=True)]
        return [*top, *low[::-1]]

    if line:
        b.draw("black", part(0, 0, 22, 16, line))
    cloth = b.shape(part(0, 0, 22, 16))
    if b.inks == Inks.BW:
        b.put(cloth, "white")
        b.put(cloth & b.lines(0.5, b.x, pitch=max(3.0, min(b.pitch, p * 0.95)), wobble=0), "black")
    else:
        b.put(cloth, "red")
    b.draw("white", part(6, 0, 10, 16), part(0, 6, 22, 10))
    b.draw("blue" if b.colour else "black", part(7, 0, 9, 16), part(0, 7, 22, 9))


def _twig(b: Block, points: list[Point], leaf: float, line: float, tint: str = "green", berries: str = "") -> None:
    """A twig with leaves on both sides, each with a carved vein."""
    path = curve(*points, n=40)
    long = sum(math.dist(p, q) for p, q in itertools.pairwise(path))
    leaves = []
    n = max(3, int(long / (leaf * 0.62)))
    for i in range(1, n + 1):
        k = min(len(path) - 2, int(i / n * (len(path) - 1)))
        (x, y), (u, v) = path[k], path[k + 1]
        a = math.atan2(v - y, u - x)
        size = leaf * (1.05 - 0.45 * i / n)
        for side in (-1, 1) if i < n else (0,):
            t = a + side * 0.85
            leaves.append((x + math.cos(t) * size * 0.55, y + math.sin(t) * size * 0.55, size, t))
    b.draw(
        "black",
        stroke(path, line * 1.6, (1, 0.3)),
        *[_leaf(x, y, s + line * 2, s * 0.5 + line * 1.6, t) for x, y, s, t in leaves],
    )
    b.draw(tint if b.colour else "white", *[_leaf(x, y, s, s * 0.5, t) for x, y, s, t in leaves])
    vein = [
        stroke(
            [
                (x - math.cos(t) * s * 0.5, y - math.sin(t) * s * 0.5),
                (x + math.cos(t) * s * 0.3, y + math.sin(t) * s * 0.3),
            ],
            max(1.2, line * 0.8),
            (1, 0),
        )
        for x, y, s, t in leaves
    ]
    b.draw("black", *vein)
    if not b.colour and leaf > 9:  # one half in shade
        for x, y, s, t in leaves:
            half = b.shape(_leaf(x - math.sin(t) * s * 0.13, y + math.cos(t) * s * 0.13, s * 0.86, s * 0.26, t))
            b.put(half, "black")
    if berries:
        spots = [(path[int(v * (len(path) - 1))], side) for v in (0.2, 0.5, 0.8) for side in (-1, 1)]
        for (x, y), side in spots:
            _berry(b, x + side * leaf * 0.2, y - side * leaf * 0.24, leaf * 0.2, line, berries)


def _leaf(x: float, y: float, long: float, wide: float, a: float) -> list[Point]:
    t = np.linspace(0, 1, 12)
    half = wide / 2 * np.sin(math.pi * t**0.8)
    c, s = math.cos(a), math.sin(a)
    pts = [*zip((t - 0.5) * long, half, strict=True), *zip((t[::-1] - 0.5) * long, -half[::-1], strict=True)]
    return [(x + u * c - v * s, y + u * s + v * c) for u, v in pts]


def _berry(b: Block, x: float, y: float, r: float, line: float, tint: str = "red") -> None:
    b.draw("black", round_=[(x, y, r + line)])
    b.mark(b.shape(round_=[(x, y, r)]), tint)
    b.draw("white", round_=[(x - r * 0.3, y - r * 0.35, max(0.7, r * 0.28))])


def _pole(b: Block, x: float, y0: float, y1: float, wide: float, line: float, knob: bool = True) -> None:
    def bar(q: float) -> list[Point]:
        return [(x - q / 2, y0), (x + q / 2, y0), (x + q * 0.62, y1), (x - q * 0.62, y1)]

    b.draw("black", bar(wide + 2 * line))
    pole = b.draw("white", bar(wide))
    if wide > 4:
        b.put(pole & (b.x > x + wide * 0.12), "black")
    if knob:
        b.draw("black", round_=[(x, y0 - wide * 0.5, wide * 0.95 + line)])
        b.draw("yellow", round_=[(x, y0 - wide * 0.5, wide * 0.95)])


def flags(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """The flag on its pole before a spring sky, and a row of small ones, as in the children's parade."""
    w, h = size
    b, u = _block(size, inks, day.year)
    line = max(1.3, u * 0.5)
    small = max(18.0, min(w / 6.5, h * 0.2, u * 25))  # the parade
    low = h - small * 1.12
    wide = min(w * (0.66 if w > 1.5 * h else 0.8), (low - h * 0.15) * 22 / 16 * 0.94)
    tall = wide * 16 / 22
    x = (w - wide) / 2 + u * 1.5
    y = max(h * 0.08, u * 6, min(h * 0.2, (low - tall) * 0.42))
    # sky: level cuts that leave a light field round the flag
    cx, cy = x + wide / 2, y + tall / 2
    near = np.maximum(np.abs(b.x - cx) / (wide / 2), np.abs(b.y - cy) / (tall / 2))
    deep = (
        np.clip((near - 1.16) * 1.6, 0, 0.5)
        * np.clip((low + small * 0.55 - b.y) / (h * 0.45), 0, 1)
        * (1 if b.colour else 0.5)
    )
    b.mark(b.lines(deep, b.y + u * 1.4 * b.noise(u * 22, 3), wobble=0.3), "blue")
    # ground
    ground = [
        (0, h),
        *curve((0, h - small * 0.42), (w * 0.3, h - small * 0.55), (w * 0.7, h - small * 0.5), (w, h - small * 0.4)),
        (w, h),
    ]
    grass = b.shape(ground)
    b.put(grass, "green" if b.colour else "white")
    b.put(grass & b.lines(np.clip(0.25 + 0.3 * b.noise(u * 9, 3), 0, 0.6), b.y - u * 2 * np.sin(b.x / w * 5)), "black")
    b.draw("black", stroke(ground[1:-1], line * 1.3, (1, 1)))
    _pole(b, x - u * 1.5, y - u * 2.5, h - small * 0.46, max(2.4, u * 1.9), line)
    flag(b, x, y, wide, wave=tall * 0.03, line=line)
    # birch sprigs with new leaves
    if w > 1.5 * h or h > 1.25 * w:
        reach = min(u * 34, (w - wide) * 0.5) if w > h else min(u * 30, (low - y - tall) * 1.0)
        if reach > u * 13:
            for side in (-1, 1):
                if w > h:
                    foot, tip = (
                        (w / 2 + side * (w / 2 - u * 2), h - small * 0.9),
                        (w / 2 + side * (w / 2 - reach * 0.72), h * 0.24),
                    )
                    mid = (w / 2 + side * (w / 2 - reach * 0.12), h * 0.55)
                else:
                    foot, tip = (w / 2 + side * u * 4, low - u * 4), (w / 2 + side * w * 0.42, low - reach * 0.85)
                    mid = (w / 2 + side * w * 0.26, low - reach * 0.28)
                _twig(b, [foot, mid, tip], u * 10, line * 0.8)
    n = max(3, round(w / (small * 1.25)))
    for i in range(n):  # the small flags, on sticks
        fx = w * (i + 0.5) / n - small * 0.4
        fy = h - small * (1.08 if i % 2 else 0.92)
        b.draw(
            "black",
            [(fx - line * 0.8, fy - line), (fx + line * 0.4, fy - line), (fx + line * 0.4, h), (fx - line * 0.8, h)],
        )
        flag(b, fx + line * 0.4, fy, small * 0.82, wave=small * 0.018 * (1 if i % 2 else -1), line=max(1.0, line * 0.7))
    return b.print()


# ---- birthdays ----

_DIGITS: dict[str, list[list[Point]]] = {  # strokes in a box 0.6 wide and 1 tall
    "0": [arc(0.3, 0.5, 0.29, -90, 270, 48, 1.72)],
    "1": [[(0.08, 0.2), (0.32, 0.0), (0.32, 1.0)]],
    "2": [[*arc(0.3, 0.28, 0.28, 190, 390, 24), (0.02, 1.0), (0.6, 1.0)]],
    "3": [[*arc(0.29, 0.26, 0.26, 200, 440, 24), *arc(0.29, 0.73, 0.28, -80, 160, 24)]],
    "4": [[(0.4, 1.0), (0.4, 0.0), (0.0, 0.68), (0.51, 0.68)]],
    "5": [[(0.55, 0.0), (0.1, 0.0), (0.06, 0.46), *arc(0.28, 0.69, 0.31, 230, 510, 28)]],
    "6": [[(0.48, 0.0), (0.16, 0.4), *arc(0.3, 0.7, 0.3, 200, 560, 36)]],
    "7": [[(0.0, 0.0), (0.58, 0.0), (0.2, 1.0)]],
    "8": [arc(0.3, 0.25, 0.25, 90, 450, 32), arc(0.3, 0.73, 0.28, -90, 270, 32)],
    "9": [[*arc(0.3, 0.3, 0.3, 20, 380, 36), (0.58, 0.45), (0.36, 1.0)]],
}


def _flame(b: Block, x: float, y: float, tall: float, line: float) -> None:
    """A flame standing on (x, y)."""

    def drop(q: float, low: float, side: float) -> list[Point]:
        return curve(
            (x + side * q * 0.12, y - q),
            (x + q * 0.3, y - q * 0.4),
            (x + q * 0.2, y - q * 0.04 + low),
            (x, y + low),
            (x - q * 0.2, y - q * 0.04 + low),
            (x - q * 0.3, y - q * 0.4),
            (x + side * q * 0.12, y - q),
        )

    b.draw(
        "black",
        [
            (x + (p - x) * (1 + line * 3.2 / tall), y - tall * 0.45 + (q - y + tall * 0.45) * (1 + line * 2.2 / tall))
            for p, q in drop(tall, 0, 0.6)
        ],
    )
    b.draw("yellow", drop(tall, 0, 0.6))
    if tall > 11:
        b.draw(
            "red" if b.colour else "black",
            [(x + (p - x) * 0.45, y - tall * 0.05 + (q - y) * 0.5) for p, q in drop(tall, 0, 0.6)],
        )


def _candle(
    b: Block, x: float, y: float, wide: float, tall: float, line: float, lit: bool = True, tint: str = "white"
) -> None:
    """A candle standing on (x, y)."""
    body = [(x - wide / 2, y), (x - wide / 2, y - tall), (x + wide / 2, y - tall), (x + wide / 2, y)]
    b.draw(
        "black",
        [
            (x - wide / 2 - line, y),
            (x - wide / 2 - line, y - tall - line),
            (x + wide / 2 + line, y - tall - line),
            (x + wide / 2 + line, y),
        ],
    )
    wax = b.shape(body)
    b.put(wax, "white")
    if tint == "violet":  # red and blue cuts side by side
        b.mark(wax & b.lines(0.5, b.y + b.x * 0.4, pitch=3.0, wobble=0), "blue")
        b.put(wax & ~b.lines(0.5, b.y + b.x * 0.4, pitch=3.0, wobble=0), "red" if b.colour else "white")
        b.draw(
            "white",
            stroke(
                [(x - wide * 0.24, y - tall * 0.08), (x - wide * 0.24, y - tall * 0.9)],
                max(1.4, wide * 0.16),
                (0.2, 0.2),
            ),
        )
    elif tint != "white":
        b.mark(wax & (np.floor((b.y - y + (b.x - x) * 0.9) / (wide * 0.62)) % 2 == 0), tint)
    if tint == "white" or wide > 9:
        b.put(wax & (b.x > x + wide * 0.26), "black")
    b.draw("black", stroke([(x, y - tall), (x, y - tall - wide * 0.45)], max(1.5, wide * 0.13), (1, 1)))
    if lit:
        _flame(b, x, y - tall - wide * 0.28, max(wide * 1.5, 7), line)


def birthday(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """A cake: one candle a year up to twelve, after that the age itself stands on it as burning numbers."""
    w, h = size
    b, u = _block(size, inks, day.toordinal())
    line = max(1.4, u * 0.55)
    wide = min(w * 0.8, h * 1.02, u * 100)
    layer = min(wide * (0.23 if h < 1.3 * w else 0.29), h * 0.17)
    x, foot = w / 2, h - max(u * 4, h * 0.05)
    tier = layer * 2.05  # both layers
    top = foot - tier - u * 2
    # light behind, in cuts that run out from the candles
    cy = top - min(top * 0.42, wide * 0.36)
    angle = np.arctan2(b.y - cy, b.x - x)
    away = np.hypot(b.x - x, b.y - cy)
    rays = np.abs((angle / (2 * math.pi) * 44) % 1 - 0.5) * 2
    fade = np.clip((away - u * 27) / (u * 30), 0, 0.42)
    b.mark(rays < fade, "yellow" if b.colour else "black")
    # the dish
    plate = curve(
        (x - wide * 0.56, foot - u * 2),
        (x - wide * 0.3, foot + u * 1.6),
        (x + wide * 0.3, foot + u * 1.6),
        (x + wide * 0.56, foot - u * 2),
    )
    b.draw(
        "black",
        [
            *[(p, q + line) for p, q in plate],
            (x + wide * 0.56 + line, foot - u * 2 - line),
            (x - wide * 0.56 - line, foot - u * 2 - line),
        ],
    )
    b.draw("white", [*plate])
    for i, (half, y1, tall) in enumerate(
        ((wide * 0.46, foot - u * 1.2, layer), (wide * 0.33, foot - u * 1.2 - layer, layer))
    ):
        y0 = y1 - tall
        dip = half * 0.075
        body = [
            (x - half, y0),
            (x - half, y1 - dip),
            *curve((x - half, y1 - dip), (x, y1 + dip * 0.4), (x + half, y1 - dip)),
            (x + half, y0),
        ]
        grown = [
            (x - half - line, y0 - line),
            *[(x + (p - x) * (1 + line / half), q + line) for p, q in body[1:-1]],
            (x + half + line, y0 - line),
        ]
        b.draw("black", grown)
        side = b.draw("white", body)
        b.put(
            side
            & (b.x > x + half * 0.35)
            & b.lines(np.clip((b.x - x - half * 0.3) / half * 0.8, 0, 0.62), wobble=0.25),
            "black",
        )
        band = side & (np.abs(b.y - (y1 - tall * 0.3) - dip * (1 - ((b.x - x) / half) ** 2)) < tall * 0.09)  # jam
        b.mark(band, "red")
        # icing: runs down in drops of different length
        n = max(6, round(half * 2 / (layer * 0.42)))
        step = 2 * half / n
        drops = [(x - half + step * (j + 0.5), y0 + tall * (0.2 + 0.24 * ((j * 7 + i * 3) % 5) / 4)) for j in range(n)]
        tint = "red" if i else "blue"
        for grow, name in ((line, "black"), (0.0, tint)):
            q = step * 0.47 + grow
            shapes = [[(a - q, y0 - 1), (a - q, c), (a + q, c), (a + q, y0 - 1)] for a, c in drops]
            icing = b.shape(
                *shapes,
                [
                    (x - half - grow * 0, y0 - grow),
                    (x + half, y0 - grow),
                    (x + half, y0 + tall * 0.17 + grow),
                    (x - half, y0 + tall * 0.17 + grow),
                ],
                round_=[(a, c, q) for a, c in drops],
            )
            b.put(icing, name)
        b.draw(
            "white",
            *[
                gouge(a - step * 0.16, c - tall * 0.04, tall * 0.26, max(1.4, step * 0.15), math.pi / 2)
                for a, c in drops[: n * 2 // 3]
            ],
        )
        lid = curve(
            (x - half, y0),
            (x - half * 0.6, y0 - dip * 1.5),
            (x, y0 - dip * 2.1),
            (x + half * 0.6, y0 - dip * 1.5),
            (x + half, y0),
        )
        b.draw("black", [(p, q - line) for p, q in lid] + [(x + half + line, y0 + line), (x - half - line, y0 + line)])
        b.draw(tint, lid)
        if not i:
            n2 = max(6, round(half * 2 / (layer * 0.34)))
            for j in range(n2):  # cream round the foot of the upper layer
                a = x - half * 0.8 + 1.6 * half * (j + 0.5) / n2
                b.draw("black", round_=[(a, y0 - dip * 0.5, layer * 0.11 + line)])
                b.draw("white", round_=[(a, y0 - dip * 0.6, layer * 0.1)])
    stand = top + layer * 0.02
    room = stand - max(h * 0.05, u * 4)
    age = sp.age
    if age is not None and age > 12:
        digits = str(age)
        tall = min(room / 1.5, wide * 0.62 / (len(digits) * 0.74), u * 48)
        thick = tall * 0.17
        gap = tall * 0.2
        left = x - (len(digits) * tall * 0.6 + (len(digits) - 1) * gap) / 2
        for i, c in enumerate(digits):
            ox, oy = left + i * (tall * 0.6 + gap), stand - tall - thick * 0.45
            paths = [[(ox + p * tall, oy + q * tall) for p, q in s] for s in _DIGITS[c]]
            heads = [(p, q, 1.0) for s in paths for p, q in s]
            shapes = [stroke(s, thick, (1, 1)) for s in paths]
            b.draw(
                "black",
                *[stroke(s, thick + 2.4 * line, (1, 1)) for s in paths],
                round_=[(p, q, thick / 2 + 1.2 * line) for p, q, _ in heads],
            )
            body = b.shape(*shapes, round_=[(p, q, thick / 2) for p, q, _ in heads])
            b.put(body, "white")
            if b.colour:
                b.put(body & (np.floor((b.y + b.x * 0.9) / (thick * 0.7)) % 2 == 0), "red" if i % 2 == 0 else "blue")
            tip = min((q, p) for s in paths for p, q in s)
            b.draw(
                "black",
                stroke(
                    [(tip[1], tip[0] - thick * 0.4), (tip[1], tip[0] - thick * 1.0)], max(1.6, thick * 0.14), (1, 1)
                ),
            )
            _flame(b, tip[1], tip[0] - thick * 0.75, tall * 0.27, line)
    else:
        n = age if age else 5
        span = wide * 0.52
        thick = min(span / max(n, 3) * 0.42, wide * 0.05)
        tall = min(room * 0.58, wide * 0.3)
        for i in range(n):
            a = x + (span * ((i + 0.5) / n - 0.5) if n > 1 else 0)
            _candle(
                b,
                a,
                stand + (layer * 0.05 if i % 2 else -layer * 0.02),
                max(3.2, thick),
                tall * (0.95 if i % 2 else 1.0),
                line * 0.8,
                tint=("red", "blue", "green")[i % 3],
            )
    # what flies in the air at the sides
    side = (w - wide * 1.16) / 2
    if side > u * 12:
        for s in (-1, 1):
            _balloons(b, x + s * (wide * 0.58 + side * 0.5), h * 0.36, min(side * 0.3, h * 0.17), h - u * 5, line, s)
    elif h > 1.25 * w:
        _bunting(b, w, h * 0.04, u * 9, line)
        if top - wide * 0.62 > h * 0.3:
            for s in (-1, 1):
                _balloons(b, x + s * w * 0.27, h * 0.27, min(w * 0.11, h * 0.07), h * 0.5, line, s)
    return b.print()


def _balloons(b: Block, x: float, y: float, r: float, foot: float, line: float, side: int) -> None:
    spots = [(-0.85 * side, 0.5, "blue"), (0.8 * side, 0.15, "yellow"), (0, -0.75, "red")]
    for dx, dy, _ in spots:
        b.draw(
            "black",
            stroke(
                curve((x + dx * r, y + dy * r + r), (x + dx * r * 0.2, y + r * 3.2), (x, foot), n=20),
                max(1.4, line * 0.8),
                (1, 1),
            ),
        )
    for dx, dy, tint in spots:
        a, c = x + dx * r, y + dy * r
        shape = arc(a, c, r, 0, 360, 40, 1.14)
        b.draw(
            "black",
            [(a + (p - a) * (1 + line / r), c + (q - c) * (1 + line / r)) for p, q in shape],
            [(a, c + r * 1.05), (a - r * 0.14, c + r * 1.36), (a + r * 0.14, c + r * 1.36)],
        )
        body = b.shape(shape)
        b.put(body, tint)
        dist = np.hypot(b.x - a + r * 0.4, (b.y - c) / 1.14 + r * 0.4)
        if b.colour or tint == "yellow":
            b.put(body & b.lines(np.clip((dist / r - 0.95) * 0.9, 0, 0.6), dist, wobble=0.1), "black")
        b.draw("white", stroke(arc(a, c, r * 0.68, 185, 250, 12, 1.1), max(1.6, r * 0.13)))


def _bunting(b: Block, w: float, y: float, size: float, line: float) -> None:
    rope = curve(
        (-2, y), (w * 0.25, y + size * 0.9), (w * 0.5, y + size * 1.1), (w * 0.75, y + size * 0.9), (w + 2, y), n=60
    )
    n = max(5, round(w / (size * 1.5)))
    for i in range(n):
        x, c = rope[int((i + 0.5) / n * (len(rope) - 1))]
        tri = [(x - size * 0.5, c), (x + size * 0.5, c), (x, c + size * 1.15)]
        b.draw(
            "black",
            [
                (x - size * 0.5 - line * 1.4, c - line),
                (x + size * 0.5 + line * 1.4, c - line),
                (x, c + size * 1.15 + line * 2.2),
            ],
        )
        b.draw(("red", "yellow", "blue")[i % 3], tri)
    b.draw("black", stroke(rope, line * 1.5, (1, 1)))


# ---- Advent and Christmas ----


def _sunday(sp: Special, day: date) -> int:
    if sp.number:
        return max(1, min(4, sp.number))
    christmas = date(day.year, 12, 25)
    fourth = christmas - timedelta(days=(christmas.weekday() + 1) % 7 or 7)
    return max(1, min(4, 4 - max(0, (fourth - day).days + 6) // 7))


def advent(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """Four candles in spruce and berries, as many burning as there have been Sundays; the first burnt down most."""
    w, h = size
    b, u = _block(size, inks, day.year)
    line = max(1.4, u * 0.5)
    lit = _sunday(sp, day)
    span = min(w * 0.8, h * 1.5, u * 130)
    gap = span / 4
    thick = min(gap * 0.36, u * 10)
    base = h - max(u * 17, h * 0.16)
    full = min((base - h * 0.1) * 0.66, thick * (6.5 if h < 1.3 * w else 9))
    talls = [full * (1 - 0.13 * max(0, lit - i)) for i in range(4)]
    xs = [w / 2 + gap * (i - 1.5) for i in range(4)]
    b.put(np.ones_like(b.a, bool), "black")
    glow = np.zeros(b.a.shape, np.float32)
    dist = np.full(b.a.shape, 1e9, np.float32)
    for i in range(lit):
        fy = base - talls[i] - thick * 1.2
        d = np.hypot(b.x - xs[i], (b.y - fy) * 0.94)
        dist = np.minimum(dist, d)
        glow = np.maximum(glow, np.clip(0.66 - d / (u * 58), 0, 0.62))
    rings = b.lines(glow * (dist > thick * 1.15), dist, wobble=0.25)
    b.put(rings, "yellow" if b.colour else "white")
    if b.colour:
        b.put(rings & (dist > u * 19), "blue")
        b.put(dist < thick * 1.3, "black")
    for x, y in scatter(b.rng, (0, 0, w, base), (u * 17, u * 14)):
        if min(math.hypot(x - xs[i], y - base + talls[i]) for i in range(lit)) > u * 34:
            q = max(1.5, u * 0.8)
            b.draw("white", [(x - q, y), (x, y - q), (x + q, y), (x, y + q)])
    # the table
    b.put(np.broadcast_to(b.y > base + u * 5, b.a.shape), "red" if b.colour else "white")
    b.put((b.y > base + u * 5) & b.lines(np.clip(0.3 + 0.3 * b.noise(u * 9, 4), 0, 0.7), b.y), "black")
    for i, x in enumerate(xs):
        halo = [
            (x - thick / 2 - 2 * line, base),
            (x - thick / 2 - 2 * line, base - talls[i] - 2 * line),
            (x + thick / 2 + 2 * line, base - talls[i] - 2 * line),
            (x + thick / 2 + 2 * line, base),
        ]
        b.draw("white", halo)
        _candle(b, x, base, thick, talls[i], line, lit=i < lit, tint="violet")
    # spruce twigs, needles and all, and berries
    rng = b.rng
    needles, bright = [], []
    reach = span * 0.62
    for j in range(int(reach * 2 / (u * 1.15))):
        x = w / 2 - reach + j * u * 1.15
        edge = 1 - ((x - w / 2) / reach) ** 4
        for _ in range(3):
            y = base + u * rng.uniform(-3.5, 6) * edge
            a = (0.35 if x > w / 2 else math.pi - 0.35) + rng.uniform(-1.1, 0.5) * (1 if x > w / 2 else -1)
            (bright if rng.random() < 0.55 else needles).append(
                gouge(x, y, u * rng.uniform(5.5, 9), max(1.7, u * 0.95), a)
            )
    b.draw("black", *[[(p, q + u * 0.7) for p, q in n] for n in needles + bright])
    for n in range(0, len(bright), 40):
        b.draw("black", *[[(p + 0.4 * u, q + 0.5 * u) for p, q in v] for v in bright[n : n + 40]])
        b.draw("green" if b.colour else "white", *bright[n : n + 40])
        b.draw("black", *needles[n : n + 40])
    for i in range(7):
        x = w / 2 + reach * 0.86 * (i / 3 - 1)
        for dx, dy in ((-1.5, 0.4), (1.3, 0.9), (0, -1.4)):
            _berry(b, x + dx * u * 1.2, base + u * 1.6 + dy * u * 1.1, u * 1.75, line * 0.8)
    return b.print(wobble=min(0.6, u * 0.09))


class _Christmas(Scene):
    """The winter night with a lit tree before the cottage."""

    def cut(self) -> Image.Image:
        b, u, w, h = self.b, self.u, self.w, self.h
        self.horizon = h * 0.6
        self.light = (w * (0.17 if w > h else 0.2), h * 0.17)
        self.sky()
        self.mountain(self.horizon, h * 0.25, far=True, rough=0.8)
        self.wood(self.horizon + h * 0.015, h * 0.09)
        shore = self.hill(h * 0.66, h * 0.05, side=1)
        house = min(u * 30, w * 0.34)
        self.house(w * (0.76 if w > 0.8 * h else 0.74), shore, house)
        near = self.hill(h * 0.86, h * 0.05, side=-1)
        self.fall()
        x = w * (0.42 if w > 0.8 * h else 0.36)
        tall = min(h * 0.74, w * 1.05)
        self.tree(x, near(x) + u * 2, tall)
        if w > 1.7 * h:
            for at, part in ((0.08, 0.5), (0.2, 0.36)):
                self.spruce(w * at, near(w * at) + u, h * part)
        return b.print(wobble=min(0.8, u * 0.12))

    def aurora(self) -> None:
        """Not tonight: the star is on the tree."""

    def tree(self, x: float, base: float, tall: float) -> None:
        b, u, f = self.b, self.u, self.fine
        half = tall * 0.34
        levels = 6
        b.draw(
            "black",
            [
                (x - tall * 0.03, base),
                (x - tall * 0.03, base - tall * 0.12),
                (x + tall * 0.03, base - tall * 0.12),
                (x + tall * 0.03, base),
            ],
        )
        body, edge = [(x, base - tall)], []
        for side in (1, -1):
            run = []
            for i in range(1, levels + 1):
                t = i / levels
                y = base - tall * 0.07 - tall * 0.9 * (1 - t)
                q = half * t**0.9
                run += [
                    (x + side * q, y),
                    *[
                        (x + side * q * v, y - tall * 0.018 * (1 if j % 2 else -0.6))
                        for j, v in enumerate((0.86, 0.76, 0.66, 0.57))
                    ],
                    (x + side * q * 0.52, y - tall * 0.02),
                ]
                edge.append((x + side * q, y))
            body = body + run if side > 0 else body + run[::-1]
        b.draw(
            "white",
            [
                (p + math.copysign(f * 1.2, p - x) if p != x else p, q + (f if q > base - tall * 0.9 else -f * 2))
                for p, q in body
            ],
        )
        whole = b.draw("black", body)
        cuts = []
        for i in range(1, levels + 1):  # needles hanging from every branch
            t = i / levels
            y = base - tall * 0.07 - tall * 0.9 * (1 - t)
            q = half * t**0.9
            n = max(4, int(q * 2 / (u * 1.7)))
            for j in range(n):
                v = (j + 0.5) / n * 2 - 1
                long = tall * 0.085 * self.r(0.75, 1.1)
                cuts.append(
                    gouge(
                        x + v * q * 0.84,
                        y - tall * 0.07 + abs(v) * tall * 0.032,
                        long,
                        max(1.5, u * 0.6),
                        math.pi / 2 - v * 0.75,
                    )
                )
        needles = b.shape(*cuts) & whole
        b.put(needles, "green" if b.colour else "white")
        for i in range(1, levels):  # strings of lights
            t = (i + 0.45) / levels
            y = base - tall * 0.07 - tall * 0.9 * (1 - t)
            q = half * t * 0.8
            rope = curve((x - q, y - tall * 0.035), (x, y + tall * 0.012), (x + q, y - tall * 0.055), n=20)
            b.put(b.shape(stroke(rope, max(3.0, u * 1.3), (1, 1))) & whole, "black")
            b.put(b.shape(stroke(rope, max(1.3, u * 0.5), (1, 1))) & whole, "white")
            n = max(2, i + 1)
            for j in range(n):
                p, c = rope[int((j + 0.5) / n * (len(rope) - 1))]
                r = max(2.4, u * 1.25)
                if (i + j) % 2 and b.colour:
                    b.draw("black", round_=[(p, c + r, r + f)])
                    b.draw("red", round_=[(p, c + r, r)])
                    b.draw("white", round_=[(p - r * 0.3, c + r * 0.7, r * 0.3)])
                else:
                    b.draw("black", round_=[(p, c, r + f * 1.3)])
                    b.draw("yellow", round_=[(p, c, r * 0.95)])
        r = tall * 0.075
        star = [
            (x + r * k * math.cos(a), base - tall + r * k * math.sin(a))
            for i in range(10)
            for k, a in [((1, 0.42)[i % 2], math.pi * (i / 5 - 0.5))]
        ]
        b.draw(
            "black",
            [(x + (p - x) * (1 + 2.4 * f / r), base - tall + (q - base + tall) * (1 + 2.4 * f / r)) for p, q in star],
        )
        b.draw("yellow", star)
        b.draw(
            "white",
            [
                (x - half * 1.1, base + u * 3),
                *curve(
                    (x - half * 1.1, base + u * 3),
                    (x - half * 0.3, base - u * 0.8),
                    (x + half * 0.5, base - u * 0.5),
                    (x + half * 1.1, base + u * 3),
                ),
            ],
        )


def christmas(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    return _Christmas(
        Mood("winter", "clear", night=True, falling="snow", snow=True), day.year, size, inks, "fell"
    ).cut()


# ---- New Year ----


def fireworks(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """Bursts over the roofs of a small town by the water."""
    w, h = size
    b, u = _block(size, inks, day.toordinal())
    rng = b.rng
    line = max(1.3, u * 0.5)
    b.put(np.ones_like(b.a, bool), "black")
    shore = h * 0.8
    if w >= h:
        n = max(2, min(5, round(w / h * 1.9)))
        spots = [
            (
                w * (i + 0.5) / n + rng.uniform(-0.04, 0.04) * w / n,
                h * (0.27 if i % 2 else 0.4),
                min(w / n * 0.62, h * (0.3 if i % 2 else 0.36)),
            )
            for i in range(n)
        ]
    else:
        spots = [(w * 0.38, h * 0.2, w * 0.36), (w * 0.68, h * 0.4, w * 0.3), (w * 0.27, h * 0.52, w * 0.22)]
    for x, y in scatter(rng, (0, 0, w, shore), (u * 12, u * 11)):
        if all(math.hypot(x - a, y - c) > r * 0.95 for a, c, r in spots):
            q = max(1.3, u * 0.55)
            b.draw("white", [(x - q, y), (x, y - q), (x + q, y), (x, y + q)])
    tints = [("yellow", "red"), ("white", "blue"), ("red", "yellow"), ("green", "white"), ("yellow", "white")]
    for i, (x, y, r) in enumerate(spots):
        first, second = tints[i % len(tints)]
        if not b.colour:
            first = second = "white"
        trail = curve((x + r * 0.25, shore), (x + r * 0.16, y + r * 1.4), (x, y + r * 0.35), n=16)
        b.draw("yellow", stroke(trail, max(1.5, u * 0.6), (0, 0.6)))
        b.draw("black", round_=[(x, y, r)])
        count = 26 if r > u * 20 else 18
        for ring, (inner, outer, tint) in enumerate(((0.62, 1.0, first), (0.3, 0.66, second), (0.09, 0.34, first))):
            many = count if ring == 0 else round(count * 0.66) if ring == 1 else 10
            for j in range(many):
                a = 2 * math.pi * (j + 0.5 * (ring % 2)) / many + 0.05 * rng.normal()
                k = r * outer * rng.uniform(0.9, 1.05)
                x0, y0 = x + math.cos(a) * r * inner, y + math.sin(a) * r * inner
                x1, y1 = x + math.cos(a) * k, y + math.sin(a) * k + r * 0.1 * outer**2
                mid = ((x0 + x1) / 2, (y0 + y1) / 2 - r * 0.02)
                b.draw(tint, stroke(curve((x0, y0), mid, (x1, y1), n=8), max(1.6, r * 0.045), (0, 0.75)))
                if ring == 0 and j % 2 == 0:
                    b.draw(
                        second,
                        round_=[
                            (x + math.cos(a) * k * 1.09, y + math.sin(a) * k * 1.09 + r * 0.12, max(1.4, r * 0.032))
                        ],
                    )
        b.draw("white", round_=[(x, y, max(1.6, r * 0.05))])
    _town(b, shore, u, line)
    # the lights lie on the water
    depth = np.maximum(b.y - shore, 0)
    sea = b.y > shore
    b.put(sea, "black")
    cuts = b.lines(np.clip(0.16 + 0.36 * b.noise(u * 3, 6), 0, 0.5), b.y + u * 0.4 * b.noise(u * 5, 4))
    b.mark(sea & cuts, "blue" if b.colour else "white")
    for i, (x, _, r) in enumerate(spots):
        path = (
            sea & (np.abs(b.x - x) < (r * 0.28 + depth * 0.25) * (0.7 + 0.8 * b.noise(u * 2.5, 2))) & b.lines(0.46, b.y)
        )
        b.put(path, tints[i % len(tints)][0] if b.colour else "white")
    b.put(sea & (depth < line), "white")
    return b.print(wobble=min(0.5, u * 0.08))


def _town(b: Block, y: float, u: float, line: float) -> None:
    rng, w = b.rng, b.w
    x = -u * 3
    church = w * 0.62
    i = 0
    while x < w:
        wide = u * rng.uniform(9, 14)
        tall = u * rng.uniform(6, 10)
        peak = tall + wide * rng.uniform(0.34, 0.5)
        near = abs(x + wide / 2 - church) < wide * 0.55
        if near:
            church = -1e9
            tall, wide, peak = u * 14, u * 10, u * 34
        front = [(x, y), (x, y - tall), (x + wide / 2, y - peak), (x + wide, y - tall), (x + wide, y)]
        b.draw(
            "white",
            [
                (x - line, y),
                (x - line, y - tall - line),
                (x + wide / 2, y - peak - line * 2),
                (x + wide + line, y - tall - line),
                (x + wide + line, y),
            ],
        )
        wall = b.shape(front)
        b.put(wall, "black")
        if b.colour and not near:
            b.put(wall & (b.y > y - tall), ("red", "blue", "red", "black")[i % 4])
        elif not near:
            b.put(wall & (b.y > y - tall) & b.lines(0.3, angle=90 if i % 2 else 0, wobble=0.1), "white")
        if near:
            b.draw("yellow", round_=[(x + wide / 2, y - tall * 1.12, max(1.6, u * 1.2))])
        s = max(1.7, u * 1.5)
        rows = 2 if tall > u * 7.5 else 1
        for row in range(rows):
            for k in (0.28, 0.72):
                a, c = x + wide * k, y - tall * (0.32 + 0.4 * row)
                if rng.random() < 0.85:
                    b.draw(
                        "yellow",
                        [
                            (a - s / 2, c - s * 0.6),
                            (a + s / 2, c - s * 0.6),
                            (a + s / 2, c + s * 0.6),
                            (a - s / 2, c + s * 0.6),
                        ],
                    )
        x += wide + line * 1.5
        i += 1


# ---- other days ----


def _motif(name: str, day: date) -> str:
    low = name.lower()
    for words, motif in (
        (
            ("valentin", "morsdag", "mother", "farsdag", "father", "bryllup", "wedding", "forlov", "kjær", "love"),
            "heart",
        ),
        (("påske", "easter", "palme", "skjærtors"), "egg"),
        (("halloween",), "pumpkin"),
        (("hans", "midsummer"), "fire"),
        (("nyttår", "new year"), "star"),
        (("samefolk", "sami"), "sun"),
    ):
        if any(v in low for v in words):
            return motif
    return {"winter": "crystal", "spring": "anemone", "summer": "daisy", "autumn": "rowan"}[season(day)]


def ornament(sp: Special, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    """A mirrored ornament: the day's own sign in the middle, twigs of the season to both sides."""
    w, h = size
    b, _u = _block(size, inks, day.toordinal())
    s = min(w, h)
    line = max(1.4, s * 0.006)
    motif = _motif(sp.name, day)
    x, y = w / 2, h / 2
    wide = w >= h
    kind = season(day)
    tint = "red" if kind == "autumn" else "green"
    berries = "red" if kind == "winter" else "yellow" if kind == "autumn" else ""
    r = s * 0.29
    span = r * 1.5
    long = max(w, h) / 2 - span - s * 0.05
    if long > r * 0.7:  # twigs on both sides
        leaf = min(r * 0.42, long * 0.42)
        for side in (-1, 1):
            for up in (-1, 1):
                pts = [
                    (span + leaf * 0.5, up * r * 0.16),
                    (span + long * 0.35, up * r * 0.75),
                    (span + long * 0.7, up * r * 0.6),
                    (span + long * 0.93, up * r * 0.14),
                ]
                path = [(x + side * a, y + c) if wide else (x + c, y + side * a) for a, c in pts]
                _twig(b, path, leaf, line, tint, berries)
            for at in (0.08, 0.98):
                q = span + long * at
                _berry(b, *((x + side * q, y) if wide else (x, y + side * q)), r * 0.08, line)
    # a wreath of short cuts round the sign
    cuts = [
        gouge(x + span * 0.93 * math.cos(a), y + span * 0.93 * math.sin(a), r * 0.2, max(1.8, r * 0.055), a + math.pi)
        for a in np.linspace(0, 2 * math.pi, 56, endpoint=False)
    ]
    b.draw("yellow" if b.colour else "black", *cuts[1::2])
    b.draw("black", *cuts[::2])
    _MOTIFS[motif](b, x, y, r, line)
    return b.print(wobble=min(0.5, s * 0.0012))


def _outlined(b: Block, p: list[Point], tint: str, line: float) -> np.ndarray:
    b.draw("black", p, stroke([*p, p[0], p[1]], line * 2, (1, 1)), round_=[(u, v, line) for u, v in p])
    body = b.shape(p)
    b.put(body, tint)
    return body


def _shade(b: Block, body: np.ndarray, x: float, y: float, r: float, name: str = "black") -> None:
    """Cuts round the lower right, as light falls from the upper left."""
    dist = np.hypot(b.x - x + r * 0.45, b.y - y + r * 0.45)
    b.put(body & b.lines(np.clip((dist / r - 0.85) * 0.9, 0, 0.7), dist, wobble=0.2), name)


def _heart(b: Block, x: float, y: float, r: float, line: float) -> None:
    t = np.linspace(0, 2 * math.pi, 80, endpoint=False)
    p = [
        (
            x + r * 0.06 * 16 * math.sin(v) ** 3,
            y - r * 0.06 * (13 * math.cos(v) - 5 * math.cos(2 * v) - 2 * math.cos(3 * v) - math.cos(4 * v)),
        )
        for v in t
    ]
    body = _outlined(b, p, "red", line * 1.4)
    if b.colour:
        _shade(b, body, x, y, r)
    b.draw("white", stroke(arc(x - r * 0.45, y - r * 0.3, r * 0.3, 170, 290), r * 0.09))
    inner = [(x + (p0 - x) * 0.55, y + r * 0.06 + (q0 - y) * 0.55) for p0, q0 in p]
    b.draw("white", stroke([*inner, inner[0], inner[1]], max(1.6, r * 0.035), (1, 1)))
    b.draw(
        "white",
        *[
            _leaf(x + dx * r, y + dy * r, r * 0.3, r * 0.12, a)
            for dx, dy, a in ((0, 0.02, math.pi / 2), (-0.16, -0.05, 0.6), (0.16, -0.05, math.pi - 0.6))
        ],
    )


def _egg(b: Block, x: float, y: float, r: float, line: float) -> None:
    t = np.linspace(0, 2 * math.pi, 60, endpoint=False)
    p = [(x + r * 0.76 * math.sin(v) * (1 - 0.14 * math.cos(v)), y - r * math.cos(v)) for v in t]
    body = _outlined(b, p, "yellow", line * 1.4)
    for at, name in ((-0.42, "red"), (0.5, "red")):
        b.mark(body & (np.abs(b.y - y - at * r - r * 0.05 * np.sin(b.x / r * 14)) < r * 0.055), name)
    middle = body & (np.abs(b.y - y - r * 0.04) < r * 0.27)
    b.put(middle, "white")
    b.put(body & (np.abs(np.abs(b.y - y - r * 0.04) - r * 0.27) < line), "black")
    for i in range(3):
        a = x + (i - 1) * r * 0.46
        for k in range(6):
            v = k * math.pi / 3
            b.mark(
                b.shape(_leaf(a + math.cos(v) * r * 0.11, y + r * 0.04 + math.sin(v) * r * 0.11, r * 0.17, r * 0.1, v))
                & middle,
                "blue",
            )
        b.draw("yellow" if b.colour else "white", round_=[(a, y + r * 0.04, r * 0.045)])
    _shade(b, body, x, y, r)
    blades = [
        stroke(
            curve(
                (x + d * r, y + r * 1.12),
                (x + d * r * 1.04, y + r * 0.9),
                (x + d * r * 1.16 + r * 0.05 * (-1) ** i, y + r * (0.6 + 0.12 * (i % 3))),
                n=10,
            ),
            r * 0.1,
            (1, 0),
        )
        for i, d in enumerate(np.linspace(-0.95, 0.95, 21))
    ]
    b.draw("black", *[[(p0 + line * 0.7, q0 + line * 0.7) for p0, q0 in v] for v in blades])
    b.draw("green" if b.colour else "black", *blades)


def _flower(
    b: Block, x: float, y: float, r: float, line: float, petals: int, tint: str, wide: float, rows: int = 2
) -> None:
    for turn, size in ((0.5, 1.0), (0.0, 1.0))[-rows:]:
        for i in range(petals):
            a = 2 * math.pi * (i + turn) / petals - math.pi / 2
            c, s = math.cos(a), math.sin(a)
            body = _outlined(
                b,
                _leaf(x + c * r * 0.56 * size, y + s * r * 0.56 * size, r * 0.94 * size, r * wide, a + math.pi),
                tint,
                line,
            )
            along = (b.x - x) * c + (b.y - y) * s
            side = -(b.x - x) * s + (b.y - y) * c
            b.mark(
                body
                & b.lines(
                    np.clip(0.62 - along / r * 0.9, 0, 0.6),
                    side - along * 0.12 * np.sign(side),
                    pitch=max(3.6, r * 0.07),
                    wobble=0.1,
                ),
                "blue" if tint == "white" else "black",
            )
    core = _outlined(b, arc(x, y, r * 0.23, 0, 360, 40), "yellow", line)
    _shade(b, core, x, y, r * 0.23)
    b.draw(
        "black",
        round_=[
            (x + r * k * math.cos(a), y + r * k * math.sin(a), max(0.9, r * 0.014))
            for k, n in ((0.07, 6), (0.15, 11))
            for a in np.linspace(0, 6.28, n, endpoint=False)
        ],
    )


def _anemone(b: Block, x: float, y: float, r: float, line: float) -> None:
    for i in range(3):
        a = 2 * math.pi * i / 3 + math.pi / 6
        for d in (-0.42, 0.42, 0):
            _outlined(
                b,
                _leaf(x + math.cos(a + d) * r * 0.8, y + math.sin(a + d) * r * 0.8, r * 0.72, r * 0.3, a + d),
                "green",
                line,
            )
    _flower(b, x, y, r * 0.86, line, 6, "blue" if b.colour else "white", 0.42)


def _daisy(b: Block, x: float, y: float, r: float, line: float) -> None:
    _flower(b, x, y, r, line, 15, "white", 0.25, rows=1)


def _crystal(b: Block, x: float, y: float, r: float, line: float) -> None:
    shapes: list[list[Point]] = []
    w = r * 0.1
    for i in range(6):
        a = math.pi * i / 3 - math.pi / 2
        c, s = math.cos(a), math.sin(a)
        shapes.append(stroke([(x, y), (x + c * r, y + s * r)], w, (1, 1)))
        tip = (x + c * r * 1.02, y + s * r * 1.02)
        shapes.append(_leaf(*tip, r * 0.2, r * 0.13, a))
        for at, long in ((0.36, 0.2), (0.58, 0.32), (0.79, 0.18)):
            for turn in (-1, 1):
                v = a + turn * 1.0
                p = (x + c * r * at, y + s * r * at)
                shapes.append(
                    stroke([p, (p[0] + math.cos(v) * r * long, p[1] + math.sin(v) * r * long)], w * 0.72, (1, 0.5))
                )
    hexagon = [(x + r * 0.26 * math.cos(math.pi * i / 3), y + r * 0.26 * math.sin(math.pi * i / 3)) for i in range(6)]
    b.draw("blue" if b.colour else "black", *shapes, hexagon)
    b.draw("white", [(x + (p - x) * 0.72, y + (q - y) * 0.72) for p, q in hexagon])
    b.draw(
        "blue" if b.colour else "black",
        *[
            _leaf(x + r * 0.085 * math.cos(v), y + r * 0.085 * math.sin(v), r * 0.15, r * 0.06, v)
            for v in np.arange(6) * math.pi / 3
        ],
    )
    b.draw(
        "white",
        *[
            stroke(
                [
                    (x + math.cos(v) * r * 0.32, y + math.sin(v) * r * 0.32),
                    (x + math.cos(v) * r * 0.9, y + math.sin(v) * r * 0.9),
                ],
                max(1.2, w * 0.24),
                (0, 0),
            )
            for v in np.arange(6) * math.pi / 3 - math.pi / 2
        ],
    )


def _rowan(b: Block, x: float, y: float, r: float, line: float) -> None:
    """Rowan berries under their leaf."""
    for side in (-1, 1):
        for i in range(5):
            a = -math.pi / 2 + side * (0.25 + i * 0.42)
            _outlined(
                b,
                _leaf(x + math.cos(a) * r * 0.55, y - r * 0.1 + math.sin(a) * r * 0.55, r * 0.95, r * 0.27, a),
                "yellow" if i % 2 else "red",
                line,
            )
            b.draw(
                "black",
                stroke(
                    [
                        (x + math.cos(a) * r * 0.28, y - r * 0.1 + math.sin(a) * r * 0.28),
                        (x + math.cos(a) * r * 0.9, y - r * 0.1 + math.sin(a) * r * 0.9),
                    ],
                    max(1.3, r * 0.025),
                    (1, 0),
                ),
            )
    spots = [
        (0, 0.9),
        (-0.28, 0.72),
        (0.28, 0.72),
        (-0.5, 0.45),
        (0.5, 0.45),
        (-0.17, 0.48),
        (0.17, 0.5),
        (-0.33, 0.2),
        (0.34, 0.2),
        (0, 0.2),
        (0, 0.7),
        (-0.15, -0.02),
        (0.16, -0.02),
    ]
    for dx, dy in spots:
        q = r * 0.165
        cx, cy = x + dx * r * 0.95, y + dy * r * 0.95
        if b.colour:
            _shade(b, _outlined(b, arc(cx, cy, q, 0, 360, 24), "red", line), cx, cy, q * 1.15)
        else:
            b.draw("white", round_=[(cx, cy, q + line * 1.4)])
            b.draw("black", round_=[(cx, cy, q)])
        b.draw("white", round_=[(cx - q * 0.35, cy - q * 0.35, max(1.0, q * 0.22))])


def _pumpkin(b: Block, x: float, y: float, r: float, line: float) -> None:
    _outlined(
        b,
        [
            (x - r * 0.08, y - r * 0.62),
            (x - r * 0.02, y - r * 1.02),
            (x + r * 0.2, y - r * 1.0),
            (x + r * 0.12, y - r * 0.62),
        ],
        "green",
        line,
    )
    for dx, q in ((-0.62, 0.42), (0.62, 0.42), (-0.33, 0.48), (0.33, 0.48), (0, 0.42)):
        cx = x + dx * r
        body = _outlined(
            b,
            [(cx + (p - cx) * q / 0.5, c) for p, c in arc(cx, y + r * 0.1, r * 0.75 * 0.62, 0, 360, 40, 1.55)],
            "yellow",
            line,
        )
        if b.colour:  # yellow and red cuts: orange
            b.put(
                body
                & b.lines(0.46, (b.x - cx) * (1.0 + 0.3 * ((b.y - y) / r) ** 2), pitch=max(3.0, r * 0.05), wobble=0.1),
                "red",
            )
        else:
            _shade(b, body, cx, y, r * 0.7)
    eye = [
        [(x + s * r * 0.55, y + r * 0.02), (x + s * r * 0.36, y - r * 0.3), (x + s * r * 0.16, y + r * 0.02)]
        for s in (-1, 1)
    ]
    mouth = [
        (x - r * 0.62, y + r * 0.24),
        (x - r * 0.4, y + r * 0.38),
        (x - r * 0.3, y + r * 0.28),
        (x - r * 0.18, y + r * 0.43),
        (x, y + r * 0.45),
        (x + r * 0.12, y + r * 0.32),
        (x + r * 0.24, y + r * 0.42),
        (x + r * 0.4, y + r * 0.38),
        (x + r * 0.62, y + r * 0.24),
        (x + r * 0.42, y + r * 0.62),
        (x + r * 0.14, y + r * 0.7),
        (x, y + r * 0.6),
        (x - r * 0.16, y + r * 0.7),
        (x - r * 0.42, y + r * 0.6),
    ]
    b.draw("black", *eye, mouth, [(x, y + r * 0.02), (x - r * 0.08, y + r * 0.18), (x + r * 0.08, y + r * 0.18)])


def _fire(b: Block, x: float, y: float, r: float, line: float) -> None:
    """A midsummer bonfire."""
    for turn in (-0.35, 0.35, -0.12, 0.12):
        c, s = math.cos(turn), math.sin(turn)
        log = [(x - r * 0.85 * c, y + r * 0.82 - r * 0.85 * s), (x + r * 0.85 * c, y + r * 0.82 + r * 0.85 * s)]
        b.draw("black", stroke(log, r * 0.17, (1, 1)))
        b.draw("white", stroke([(p, q - r * 0.03) for p, q in log], max(1.4, r * 0.03), (0, 0)))
    for k, tint in ((1.0, "red"), (0.68, "yellow"), (0.36, "white")):
        p = [
            (0, -1.05),
            (0.18, -0.62),
            (0.4, -0.78),
            (0.42, -0.36),
            (0.66, -0.42),
            (0.6, 0.2),
            (0.36, 0.62),
            (0, 0.72),
            (-0.36, 0.62),
            (-0.62, 0.2),
            (-0.58, -0.3),
            (-0.36, -0.2),
            (-0.3, -0.66),
            (-0.1, -0.5),
        ]
        q = curve(*[(x + a * r * k, y + r * 0.7 + (c - 0.7) * r * k) for a, c in [*p, p[0]]], n=90)
        _outlined(b, q, tint, line)
    b.draw(
        "red" if b.colour else "black",
        *[
            gouge(x + dx * r, y + dy * r, r * 0.12, r * 0.04, -1.3)
            for dx, dy in ((-0.5, -0.75), (0.62, -0.85), (0.3, -1.05), (-0.75, -0.45))
        ],
    )


def _star(b: Block, x: float, y: float, r: float, line: float) -> None:
    count = 4
    for size, turn, tint in ((1.0, 0.5, "red"), (1.08, 0.0, "yellow")):
        for i in range(count):
            a = 2 * math.pi * (i + turn) / count - math.pi / 2
            tip = (x + math.cos(a) * r * size, y + math.sin(a) * r * size)
            left, right = [
                (x + math.cos(a + s * math.pi / 4) * r * 0.36, y + math.sin(a + s * math.pi / 4) * r * 0.36)
                for s in (-1, 1)
            ]
            _outlined(b, [(x, y), left, tip, right], tint, line)
            b.draw("black", [(x, y), tip, right])


def _sun(b: Block, x: float, y: float, r: float, line: float) -> None:
    for i in range(16):
        a = math.pi * i / 8
        k = r * (1.05 if i % 2 == 0 else 0.85)
        _outlined(
            b,
            gouge(
                x + math.cos(a) * (r * 0.55 + k) / 2,
                y + math.sin(a) * (r * 0.55 + k) / 2,
                k - r * 0.5,
                r * 0.16,
                a + math.pi,
            ),
            ("red", "yellow")[i % 2],
            line * 0.8,
        )
    body = _outlined(b, arc(x, y, r * 0.48, 0, 360, 48), "yellow", line)
    _shade(b, body, x, y, r * 0.48)


_MOTIFS = {
    "heart": _heart,
    "egg": _egg,
    "anemone": _anemone,
    "daisy": _daisy,
    "crystal": _crystal,
    "rowan": _rowan,
    "pumpkin": _pumpkin,
    "fire": _fire,
    "star": _star,
    "sun": _sun,
}
