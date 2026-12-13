"""A birthday: a cake with burning candles (one per year up to twelve, number candles after that), the name, the
age, and confetti drifting down."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image, ImageDraw

from . import common as c

ID = "birthday"
TITLE = "Bursdagskake"
VERSION = 1

TABLE_Y = 1520
CX = 540
CAKE_TOP, CAKE_BOTTOM = 1150, 1420
RX, RY = 320, 70  # the cake's top, an ellipse
MAX_SINGLE = 12
AMBIENT = 0.06
CONFETTI = 80
PALETTE = [(0.9, 0.2, 0.3), (0.2, 0.55, 0.95), (1.0, 0.8, 0.15), (0.3, 0.8, 0.45), (0.85, 0.35, 0.85), (1, 1, 1)]


def inputs(ctx) -> dict:
    return {"name": ctx.name, "age": ctx.age}


def _candles(age: int | None) -> list[tuple[float, float, str]]:
    """Where the candles stand on the cake's top: (x, y of the foot, what: "" thin candle or a digit)."""
    if age is not None and age > MAX_SINGLE:
        digits = str(age)
        step = 190
        x0 = CX - step * (len(digits) - 1) / 2
        return [(x0 + k * step, CAKE_TOP + 10, ch) for k, ch in enumerate(digits)]
    n = age if age is not None and age > 0 else 5
    out = []
    rows = [n] if n <= 6 else [n - n // 2, n // 2]  # two rings when many: back then front
    for r, count in enumerate(rows):
        ry = (0.55 if len(rows) == 1 else (0.75 if r == 0 else 0.25)) * RY
        sign = -1 if (len(rows) > 1 and r == 0) else 1
        for k in range(count):
            a = np.pi * (k + 0.5) / count
            x = CX - np.cos(a) * RX * (0.72 if len(rows) == 1 else 0.78 - 0.2 * r)
            y = CAKE_TOP + sign * np.sin(a) * ry * (1 if len(rows) > 1 else 0.6)
            out.append((float(x), float(y), ""))
    return sorted(out, key=lambda t: t[1])  # back ones first


def painter(ctx) -> Callable[[int], np.ndarray]:
    rng = np.random.default_rng(7)
    yy, _xx = c.grid()
    g = (yy / c.H)[..., None]
    alb = c.linear([0.05, 0.04, 0.09]) * (1 - g) + c.linear([0.10, 0.06, 0.08]) * g
    wood, table = c.wood_table(rng, TABLE_Y)
    alb = np.where(table, wood, alb)

    layer = c.Layer()
    d, S = layer.d, c.SS

    def box(x0: float, y0: float, x1: float, y1: float) -> list[float]:
        return [S * x0, S * y0, S * x1, S * y1]

    # plate
    d.ellipse(box(CX - 410, CAKE_BOTTOM - 40, CX + 410, CAKE_BOTTOM + 70), fill=c.srgb8([0.55, 0.55, 0.58]))
    d.ellipse(box(CX - 380, CAKE_BOTTOM - 30, CX + 380, CAKE_BOTTOM + 50), fill=c.srgb8([0.85, 0.85, 0.88]))
    # cake body: a cylinder, shaded across, a sponge-coloured band at the bottom, pink frosting with drips
    body = Image.new("RGBA", (c.W * S, c.H * S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    for x in range(CX - RX, CX + RX):
        u = (x - CX) / RX
        sh = 0.55 + 0.45 * np.sqrt(max(0.0, 1 - u * u)) * (1 - 0.2 * u)
        foot = CAKE_BOTTOM + RY * np.sqrt(max(0.0, 1 - u * u))
        bd.line(box(x, CAKE_TOP, x, foot), fill=c.srgb8([0.95 * sh, 0.62 * sh, 0.70 * sh]), width=S + 1)
    bottom_ry = RY
    layer.im.alpha_composite(body)
    for k in range(18):  # white icing drips over the edge
        a = np.pi * (k + 0.5) / 18
        x = CX - np.cos(a) * RX * 0.98
        ln = rng.uniform(30, 90)
        y = CAKE_TOP + np.sin(a) * RY
        w = rng.uniform(22, 34)
        d.rounded_rectangle(
            box(x - w / 2, y - 10, x + w / 2, y + ln), radius=S * w / 2, fill=c.srgb8([0.97, 0.95, 0.93])
        )
    d.ellipse(box(CX - RX, CAKE_TOP - RY, CX + RX, CAKE_TOP + RY), fill=c.srgb8([0.97, 0.95, 0.93]))
    for _ in range(140):  # sprinkles on the top
        a, rr = rng.uniform(0, 2 * np.pi), np.sqrt(rng.uniform(0, 0.9))
        x, y = CX + np.cos(a) * RX * rr, CAKE_TOP + np.sin(a) * RY * rr
        col = PALETTE[rng.integers(0, len(PALETTE) - 1)]
        ang = rng.uniform(0, np.pi)
        dx, dy = np.cos(ang) * 7, np.sin(ang) * 3
        d.line(box(x - dx, y - dy, x + dx, y + dy), fill=c.srgb8(col), width=S * 4)
    for k in range(16):  # pearls around the bottom
        a = np.pi * (k + 0.5) / 16
        x, y = CX - np.cos(a) * RX * 0.97, CAKE_BOTTOM + np.sin(a) * bottom_ry * 0.9
        d.ellipse(box(x - 13, y - 13, x + 13, y + 13), fill=c.srgb8([0.97, 0.95, 0.93]))

    flames: list[tuple[float, float, float, float]] = []  # (x, y of the flame's base, height, width)
    for x, foot, digit in _candles(ctx.age):
        if digit:
            f = c.font(c.SERIF, 230 * S)
            col = PALETTE[int(digit) % 5]
            d.text(
                (S * x, S * (foot + 20)),
                digit,
                font=f,
                anchor="ms",
                fill=c.srgb8(col),
                stroke_width=S * 9,
                stroke_fill=c.srgb8([0.97, 0.95, 0.93]),
            )
            top = foot + 20 - 165
            d.line(box(x, top - 22, x + 2, top), fill=(25, 18, 14, 255), width=S * 3)
            flames.append((x + 1, top - 14, 58, 11))
        else:
            hgt, w = 150, 18
            col = PALETTE[len(flames) % 5]
            d.rectangle(box(x - w / 2, foot - hgt, x + w / 2, foot), fill=c.srgb8([0.97, 0.95, 0.93]))
            for s in range(6):  # a spiral stripe
                y0 = foot - hgt + s * 26
                d.polygon(
                    [
                        (S * (x - w / 2), S * (y0 + 14)),
                        (S * (x + w / 2), S * y0),
                        (S * (x + w / 2), S * (y0 + 9)),
                        (S * (x - w / 2), S * (y0 + 23)),
                    ],
                    fill=c.srgb8(col),
                )
            d.line(box(x, foot - hgt - 16, x + 1, foot - hgt), fill=(25, 18, 14, 255), width=S * 3)
            flames.append((x + 1, foot - hgt - 8, 52, 10))
    alb = c.over(alb, layer.done())

    lights = c.bokeh(rng, 26, 60, 1100, (0.35, 0.2, 0.3), 0.45)
    title = [("Gratulerer med dagen", c.SERIF_ITALIC, 80, 250, 0.85), (ctx.name, c.SERIF_ITALIC, 150, 410, 1.0)]
    if ctx.age is not None:
        title.append((f"{ctx.age} år", c.SERIF_ITALIC, 70, 560, 0.85))
    txt, glow = c.text_mask(title)
    flame_top = min(f[1] for f in flames) - 30
    light = c.falloff(CX, flame_top, 420, 0.55 * min(2.2, np.sqrt(len(flames))))
    flicker = [c.Flicker(i + 3) for i in range(len(flames))]

    # confetti: each falls one screen height per loop (so the loop closes), drifting and turning
    conf = []
    for _ in range(CONFETTI):
        conf.append(
            (
                rng.uniform(0, c.W),
                rng.uniform(0, c.H + 120),
                rng.integers(1, 3),
                rng.uniform(15, 60),
                rng.integers(1, 4),
                rng.uniform(0, 2 * np.pi),
                rng.integers(2, 6),
                rng.uniform(10, 18),
                PALETTE[rng.integers(0, len(PALETTE))],
            )
        )

    def paint(f: int) -> np.ndarray:
        moves = [fl.at(f) for fl in flicker]
        mean = sum(m[0] for m in moves) / len(moves)
        img = alb * (AMBIENT + (light * mean)[..., None] * c.WARM)
        img += lights * (0.85 + 0.15 * np.sin(2 * np.pi * 3 * f / c.N))
        img += c.GOLD * (txt * 0.95 + glow * 0.3) * (0.9 + 0.1 * mean)
        for (x, y, hgt, w), (inten, sway, h) in zip(flames, moves, strict=True):
            c.halo(img, x, y - hgt * 0.3, 0.22 * inten, 30)
            c.flame(img, x, y, hgt * h, sway, inten, width=w)
        t = f / c.N
        pieces = Image.new("RGBA", (c.W, c.H), (0, 0, 0, 0))
        pd = ImageDraw.Draw(pieces)
        for x0, y0, laps, drift, dk, ph, spin, size, col in conf:
            y = (y0 + laps * (c.H + 120) * t) % (c.H + 120) - 60
            x = x0 + drift * np.sin(2 * np.pi * dk * t + ph)
            turn = np.cos(2 * np.pi * spin * t + ph)
            a = ph + 2 * np.pi * t * (1 if spin % 2 else -1)
            hw, hh = size * 0.5, size * 0.3 * abs(turn) + 1
            ca, sa = np.cos(a), np.sin(a)
            pts = [
                (x + ca * px - sa * py, y + sa * px + ca * py)
                for px, py in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
            ]
            bright = 0.55 + 0.45 * abs(turn)
            pd.polygon(pts, fill=c.srgb8([v * bright * 0.8 for v in col]))
        img = c.over(img, pieces)
        return c.tone(img, f)

    return paint
