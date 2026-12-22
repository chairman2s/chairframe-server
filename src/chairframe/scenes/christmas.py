"""Christmas: a spruce with twinkling string lights, baubles and a glowing star, presents underneath."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from . import common as c

ID = "christmas"
TITLE = "Juletre"
VERSION = 1

CX = 540
TOP, BOTTOM = 400, 1470
HALF = 420  # the tree's half width at the bottom
FLOOR_Y = 1580
AMBIENT = 0.05


def inputs(ctx) -> dict:
    return {}


def _env(y: float) -> float:
    """The tree's half width at row y: tiers that each flare out a little."""
    t = (y - TOP) / (BOTTOM - TOP)
    tier = (t * 6) % 1
    return HALF * t**0.95 * (0.78 + 0.22 * tier) + 12


def painter(ctx) -> Callable[[int], np.ndarray]:
    rng = np.random.default_rng(2412)
    yy, _xx = c.grid()
    g = (yy / c.H)[..., None]
    alb = c.linear([0.03, 0.05, 0.07]) * (1 - g) + c.linear([0.06, 0.06, 0.07]) * g
    wood, floor = c.wood_table(rng, FLOOR_Y, (0.17, 0.09, 0.05))
    alb = np.where(floor, wood, alb)

    layer = c.Layer()
    d, S = layer.d, c.SS

    def box(x0: float, y0: float, x1: float, y1: float) -> list[float]:
        return [S * x0, S * y0, S * x1, S * y1]

    d.rectangle(box(CX - 22, BOTTOM - 40, CX + 22, BOTTOM + 70), fill=c.srgb8([0.18, 0.1, 0.05]))
    pot = [(CX - 90, BOTTOM + 60), (CX + 90, BOTTOM + 60), (CX + 70, BOTTOM + 130), (CX - 70, BOTTOM + 130)]
    d.polygon([(S * x, S * y) for x, y in pot], fill=c.srgb8([0.45, 0.06, 0.05]))
    # the branches, inner and darker ones first
    for shade in (0.45, 0.65, 0.85, 1.05):
        for _ in range(170):
            y = rng.uniform(TOP + 10, BOTTOM)
            env = _env(y)
            side = 1 if rng.random() < 0.5 else -1
            x = CX + side * rng.uniform(0, 0.35) * env
            ang = np.pi / 2 - side * (np.pi / 2 - rng.uniform(0.3, 0.65))
            length = max(30.0, env * rng.uniform(0.55, 0.95) - abs(x - CX) * 0.6)
            length = min(length, (BOTTOM + 30 - y) / max(0.2, np.sin(ang)))  # nothing hangs below the tree
            c.spruce(d, rng, x, y, ang, length, shade)
        for _ in range(40):  # the middle, where the side branches leave a gap
            y = rng.uniform(TOP, BOTTOM - 30)
            ang = np.pi / 2 + rng.uniform(-0.6, 0.6)
            c.spruce(d, rng, CX + rng.uniform(-10, 10), y, ang, min(rng.uniform(40, 90), BOTTOM - y), shade)

    # baubles, lit from the front
    for _ in range(26):
        y = rng.uniform(TOP + 120, BOTTOM - 40)
        x = CX + rng.uniform(-0.75, 0.75) * _env(y)
        r = rng.uniform(14, 22)
        col = [[0.6, 0.03, 0.04], [0.75, 0.5, 0.12], [0.6, 0.62, 0.66], [0.05, 0.12, 0.45]][rng.integers(0, 4)]
        d.ellipse(box(x - r, y - r, x + r, y + r), fill=c.srgb8(col))
        d.ellipse(box(x - r * 0.75, y - r * 0.75, x + r * 0.55, y + r * 0.55), fill=c.srgb8([v * 1.4 for v in col]))
        d.ellipse(box(x - r * 0.5, y - r * 0.55, x - r * 0.15, y - r * 0.2), fill=(255, 245, 230, 220))
        d.rectangle(box(x - 4, y - r - 6, x + 4, y - r + 1), fill=c.srgb8([0.7, 0.55, 0.2]))
    # presents
    for x0, w, h, col, rib in (
        (260, 190, 130, [0.5, 0.04, 0.05], [0.9, 0.75, 0.3]),
        (690, 170, 150, [0.05, 0.25, 0.12], [0.85, 0.1, 0.1]),
        (430, 150, 95, [0.75, 0.7, 0.6], [0.6, 0.05, 0.08]),
        (820, 120, 85, [0.1, 0.15, 0.4], [0.9, 0.85, 0.8]),
    ):
        y1 = FLOOR_Y + 70
        y0 = y1 - h
        d.rectangle(box(x0, y0, x0 + w, y1), fill=c.srgb8(col))
        d.rectangle(box(x0 + w - 18, y0, x0 + w, y1), fill=c.srgb8([v * 0.6 for v in col]))
        d.rectangle(box(x0 + w / 2 - 9, y0, x0 + w / 2 + 9, y1), fill=c.srgb8(rib))
        d.ellipse(box(x0 + w / 2 - 36, y0 - 24, x0 + w / 2, y0 + 4), outline=c.srgb8(rib), width=S * 7)
        d.ellipse(box(x0 + w / 2, y0 - 24, x0 + w / 2 + 36, y0 + 4), outline=c.srgb8(rib), width=S * 7)
    # the star
    star_y = TOP - 30
    pts = []
    for k in range(10):
        a = -np.pi / 2 + k * np.pi / 5
        r = 62 if k % 2 == 0 else 26
        pts.append((S * (CX + r * np.cos(a)), S * (star_y + r * np.sin(a))))
    d.polygon(pts, fill=c.srgb8([1.0, 0.8, 0.35]))
    alb = c.over(alb, layer.done())

    # string lights: garlands looping across the tree
    bulbs = []
    for j in range(7):
        yc = TOP + (j + 0.8) * (BOTTOM - TOP) / 7.6
        n = 6 + 2 * j
        for s in np.linspace(-0.92, 0.92, n):
            y = yc + 38 * (1 - s * s) + 22 * s * (1 if j % 2 else -1)
            x = CX + s * _env(y) * 0.95
            bulbs.append((float(x), float(y), int(rng.integers(1, 5)), float(rng.uniform(0, 2 * np.pi))))
    tree_light = c.falloff(CX, 950, 520, 0.55, 1.6)
    star_light = c.falloff(CX, star_y, 120, 0.25)
    lights = c.bokeh(rng, 18, 80, 1300, (0.3, 0.25, 0.15), 0.35)
    txt, glow = c.text_mask([("God jul", c.SERIF_ITALIC, 150, 190, 1.0)])

    def paint(f: int) -> np.ndarray:
        t = f / c.N
        tw = [0.65 + 0.35 * np.sin(2 * np.pi * k * t + ph) ** 2 for _, _, k, ph in bulbs]
        mean = float(np.mean(tw))
        pulse = 1 + 0.12 * np.sin(2 * np.pi * 2 * t)
        img = alb * (AMBIENT + (tree_light * mean + star_light * pulse)[..., None] * c.WARM)
        img += lights * (0.85 + 0.15 * np.sin(2 * np.pi * 2 * t + 1))
        img += c.GOLD * (txt * 0.95 + glow * 0.3)
        img += star_light[..., None] * 0.6 * pulse * c.linear([1.0, 0.8, 0.45])
        c.halo(img, CX, star_y, 0.5 * pulse, 40, c.linear([1.0, 0.8, 0.45]))
        for (x, y, _, _), b in zip(bulbs, tw, strict=True):
            c.halo(img, x, y, 0.35 * b, 9, c.linear([1.0, 0.7, 0.35]))
            c.halo(img, x, y, 1.2 * b, 2.5, c.linear([1.0, 0.9, 0.7]))
        return c.tone(img, f)

    return paint
