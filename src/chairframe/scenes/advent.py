"""The Advent candles: four candles in spruce, as many lit as the Sunday's number. Those lit longest have burnt
furthest down."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image

from . import common as c

ID = "advent"
TITLE = "Adventslys"
VERSION = 1

TRAY_Y = 1420
TABLE_Y = 1500
CANDLE_W = 112
XS = [210, 430, 650, 870]
WICK = 20
AMBIENT = 0.05


def inputs(ctx) -> dict:
    return {"lit": _lit(ctx), "day": c.day_text(ctx.day)}


def _lit(ctx) -> int:
    return max(1, min(4, ctx.number or 1))


def painter(ctx) -> Callable[[int], np.ndarray]:
    lit = _lit(ctx)
    rng = np.random.default_rng(13)
    yy, xx = c.grid()
    heights = [560 - 85 * max(0, lit - i) for i in range(4)]
    tops = [TRAY_Y - h for h in heights]

    # what the candles light: wall, table, candles
    g = (yy / c.H)[..., None]
    alb = c.linear([0.05, 0.045, 0.06]) * (1 - g) + c.linear([0.09, 0.06, 0.05]) * g
    grain = np.sin(yy * 0.09 + 3 * np.sin(xx * 0.004 + yy * 0.01)) * 0.5 + 0.5
    small = Image.fromarray((rng.random((c.H // 8, c.W // 8)) * 255).astype(np.uint8))
    noise = np.asarray(small.resize((c.W, c.H), Image.Resampling.BICUBIC), np.float32) / 255
    wood = c.linear([0.20, 0.11, 0.06]) * (0.8 + 0.15 * grain[..., None] + 0.1 * noise[..., None])
    alb = np.where((yy >= TABLE_Y)[..., None], wood, alb)
    alb += np.exp(-(((yy - TABLE_Y) / 4) ** 2))[..., None] * c.linear([0.12, 0.08, 0.05])
    for x, top in zip(XS, tops, strict=True):
        u = (xx - x) / (CANDLE_W / 2)
        body = (np.abs(u) <= 1) & (yy >= top) & (yy <= TRAY_Y + 10)
        shade = 0.45 + 0.55 * np.sqrt(np.clip(1 - u**2, 0, 1)) * (1 - 0.25 * u)
        alb = np.where(body[..., None], c.linear([0.95, 0.90, 0.80]) * shade[..., None], alb)
        e = u**2 + ((yy - top) / 12) ** 2
        pool = 0.82 + 0.1 * np.sqrt(np.clip(e, 0, 1))
        alb = np.where((e <= 1)[..., None], c.linear([0.95, 0.9, 0.8]) * pool[..., None], alb)

    layer = c.Layer()
    d, S = layer.d, c.SS
    for i in range(lit):  # drips and a melted top on the candles that have burnt
        x, top = XS[i], tops[i]
        for _ in range(3):
            dx = rng.uniform(-0.8, 0.8) * CANDLE_W / 2
            ln, wdt = rng.uniform(25, 90), rng.uniform(7, 12)
            sh = 0.7 + 0.25 * np.sqrt(max(0, 1 - (dx / (CANDLE_W / 2)) ** 2))
            box = [S * (x + dx - wdt / 2), S * (top - 4), S * (x + dx + wdt / 2), S * (top + ln)]
            d.rounded_rectangle(box, radius=S * wdt / 2, fill=c.srgb8([0.97 * sh, 0.93 * sh, 0.84 * sh]))
        half = CANDLE_W / 2
        d.ellipse([S * (x - half), S * (top - 12), S * (x + half), S * (top + 12)], fill=c.srgb8([0.92, 0.86, 0.76]))
        d.ellipse(
            [S * (x - half + 8), S * (top - 8), S * (x + half - 8), S * (top + 8)], fill=c.srgb8([0.85, 0.78, 0.66])
        )
    for i, (x, top) in enumerate(zip(XS, tops, strict=True)):
        bend = 4 if i < lit else 2
        pts = [(S * x, S * top), (S * (x + 1.5), S * (top - WICK * 0.6)), (S * (x + bend), S * (top - WICK))]
        d.line(pts, fill=(25, 18, 14, 255), width=S * 4, joint="curve")
        cy = top + min(150, (TRAY_Y - top) * 0.45)
        d.text((S * x, S * cy), str(i + 1), font=c.font(c.SERIF, 64 * S), anchor="mm", fill=(176, 128, 52, 255))
    d.rounded_rectangle(
        [S * 70, S * (TRAY_Y - 10), S * 1010, S * (TRAY_Y + 70)], radius=S * 36, fill=c.srgb8([0.16, 0.09, 0.05])
    )
    d.rounded_rectangle(
        [S * 70, S * (TRAY_Y - 10), S * 1010, S * (TRAY_Y + 8)], radius=S * 9, fill=c.srgb8([0.28, 0.17, 0.1])
    )
    for layer_no, shade in enumerate((0.6, 0.85, 1.05)):
        for _ in range(26):
            x0, y0 = rng.uniform(150, 930), TRAY_Y + rng.uniform(-30, 30) + layer_no * 12
            right = rng.random() < 0.5
            ang = (0.0 if right else np.pi) + rng.uniform(-0.45, 0.25) * (1 if right else -1)
            c.spruce(d, rng, x0, y0, ang, rng.uniform(80, 140), shade)
    for cx, cy in ((320, TRAY_Y + 20), (760, TRAY_Y + 28), (545, TRAY_Y + 40)):
        c.cone(d, cx, cy)
    for _ in range(16):
        c.berries(d, rng, rng.uniform(100, 980), TRAY_Y + rng.uniform(-25, 45))
    alb = c.over(alb, layer.done())

    lights = c.bokeh(rng, 22, 80, 1150, (0.33, 0.21, 0.1))
    txt, glow = c.text_mask(
        [(f"{lit}. søndag i advent", c.SERIF_ITALIC, 92, 300, 1.0), (c.day_text(ctx.day), c.SERIF_ITALIC, 46, 410, 0.7)]
    )
    flame_y = [t - WICK - 17 for t in tops]
    light, add = [], []
    for i in range(lit):
        u = (xx - XS[i]) / (CANDLE_W / 2)
        body = ((np.abs(u) <= 1) & (yy >= tops[i])) | (u**2 + ((yy - tops[i]) / 12) ** 2 <= 1)
        wax = body * np.exp(-np.clip(yy - tops[i], 0, None) / 70) * (1 - 0.6 * u**2) * 0.55
        light.append(c.falloff(XS[i], flame_y[i], 240, 0.75))
        add.append((_halo(XS[i], flame_y[i]) + wax).astype(np.float32))
    flicker = [c.Flicker(i + 1) for i in range(lit)]

    def paint(f: int) -> np.ndarray:
        moves = [fl.at(f) for fl in flicker]
        illum = np.zeros((c.H, c.W), np.float32)
        extra = np.zeros((c.H, c.W), np.float32)
        for (inten, _, _), li, ad in zip(moves, light, add, strict=True):
            illum += inten * li
            extra += inten * ad
        img = alb * (AMBIENT + illum[..., None] * c.WARM) + extra[..., None] * c.WARM
        img += lights * (0.85 + 0.15 * np.sin(2 * np.pi * 2 * f / c.N))
        mean = sum(m[0] for m in moves) / lit
        img += c.GOLD * (txt * 0.9 + glow * 0.25) * (0.85 + 0.15 * mean)
        for i, (inten, sway, h) in enumerate(moves):
            c.flame(img, XS[i] + 4, flame_y[i], 95 * h, sway, inten)
        return c.tone(img, f)

    return paint


def _halo(x: float, y: float) -> np.ndarray:
    yy, xx = c.grid()
    return 0.30 / (1 + ((xx - x) ** 2 + ((yy - y) / 1.4) ** 2) / 55**2) ** 1.5
