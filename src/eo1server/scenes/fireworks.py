"""New Year: fireworks over a town by the water, mirrored in it, with the new year's number."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image

from . import common as c

ID = "fireworks"
TITLE = "Fyrverkeri"
VERSION = 1

HORIZON = 1560  # where the water begins
RISE = 0.9  # seconds a rocket climbs
LIFE = 2.8  # seconds the sparks live
DRAG, GRAVITY = 1.3, 110.0
BURSTS = 11
SPARKS = 140
COLOURS = [(1.0, 0.35, 0.25), (1.0, 0.8, 0.35), (0.4, 0.75, 1.0), (0.6, 1.0, 0.5), (1.0, 0.5, 0.9), (1.0, 1.0, 0.95)]
GLOW_SCALE = 8


def inputs(ctx) -> dict:
    return {"year": _year(ctx)}


def _year(ctx) -> int:
    return ctx.day.year + 1 if ctx.day.month == 12 else ctx.day.year


def painter(ctx) -> Callable[[int], np.ndarray]:
    rng = np.random.default_rng(2027)
    yy, _ = c.grid()
    g = np.clip(yy / HORIZON, 0, 1)[..., None]
    sky = c.linear([0.005, 0.008, 0.03]) * (1 - g) + c.linear([0.025, 0.02, 0.05]) * g

    # the town: hills, then houses with lit windows, on the shore
    town = c.Layer()
    d, S = town.d, c.SS
    hill = [(0, S * 1430)]
    for x in range(0, c.W + 40, 40):
        hill.append((S * x, S * (1430 - 60 * np.sin(x / 260) - 30 * np.sin(x / 97 + 1))))
    hill += [(S * c.W, S * HORIZON), (0, S * HORIZON)]
    d.polygon(hill, fill=c.srgb8([0.012, 0.014, 0.025]))
    x = -20.0
    while x < c.W:
        w, h = rng.uniform(60, 130), rng.uniform(70, 190)
        top = HORIZON - h
        d.rectangle([S * x, S * top, S * (x + w), S * HORIZON], fill=c.srgb8([0.02, 0.02, 0.03]))
        if rng.random() < 0.6:  # a pitched roof
            d.polygon(
                [(S * (x - 6), S * top), (S * (x + w / 2), S * (top - w * 0.35)), (S * (x + w + 6), S * top)],
                fill=c.srgb8([0.02, 0.02, 0.03]),
            )
        for wy in np.arange(top + 18, HORIZON - 20, 32):
            for wx in np.arange(x + 12, x + w - 18, 26):
                if rng.random() < 0.35:
                    d.rectangle([S * wx, S * wy, S * (wx + 11), S * (wy + 15)], fill=c.srgb8([0.9, 0.6, 0.25]))
        x += w + rng.uniform(-10, 25)
    town_im = town.done()

    bursts = []
    for k in range(BURSTS):
        t0 = c.SECONDS * (k + rng.uniform(0, 0.6)) / BURSTS
        x0 = rng.uniform(160, c.W - 160)
        top = rng.uniform(450, 1050)
        speed = rng.uniform(260, 420)
        a = rng.uniform(0, 2 * np.pi, SPARKS)
        s = speed * np.sqrt(1 - rng.uniform(-1, 1, SPARKS) ** 2)  # a ball of sparks seen from the side
        cols = [COLOURS[rng.integers(0, len(COLOURS))]]
        if rng.random() < 0.35:
            cols.append(COLOURS[rng.integers(0, len(COLOURS))])
        col = np.array([cols[i % len(cols)] for i in range(SPARKS)], np.float32)
        twinkle = rng.random() < 0.4
        bursts.append((t0, x0 + rng.uniform(-40, 40), x0, top, np.cos(a) * s, np.sin(a) * s, col, twinkle))

    txt, glow = c.text_mask(
        [("Godt nytt år", c.SERIF_ITALIC, 120, 190, 1.0), (str(_year(ctx)), c.SERIF_ITALIC, 96, 320, 0.9)]
    )
    gh, gw = c.H // GLOW_SCALE, c.W // GLOW_SCALE

    def sparks(t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(x, y, linear colour × brightness) of every bright point at time t."""
        xs, ys, cs = [], [], []
        for t0, xr, x0, top, vx, vy, col, twinkle in bursts:
            age = (t - t0) % c.SECONDS
            if age < RISE:  # the rocket going up
                p = age / RISE
                for j in range(6):
                    q = max(0.0, p - j * 0.025)
                    xs.append(np.array([xr + (x0 - xr) * q]))
                    ys.append(np.array([HORIZON - 60 - (HORIZON - 60 - top) * (1 - (1 - q) ** 2)]))
                    cs.append(np.array([[1.0, 0.75, 0.4]], np.float32) * (0.9 - j * 0.14))
                continue
            a = age - RISE
            if a >= LIFE:
                continue
            fade = (1 - a / LIFE) ** 1.6
            if a < 0.12:
                fade *= 1 + 4 * (0.12 - a) / 0.12  # the bang
            for j in range(6):  # a short trail behind each spark
                b = max(0.0, a - j * 0.03)
                spread = (1 - np.exp(-DRAG * b)) / DRAG
                px = x0 + vx * spread
                py = top + vy * spread + 0.5 * GRAVITY * b * b
                bright = fade * (1 - j * 0.16)
                if twinkle and a > LIFE * 0.45:
                    bright = bright * (0.4 + 0.6 * (np.sin(np.arange(SPARKS) * 7.3 + a * 40) > 0))
                xs.append(px)
                ys.append(py)
                cs.append(col * np.asarray(bright, np.float32).reshape(-1, 1))
        if not xs:
            return np.zeros(0), np.zeros(0), np.zeros((0, 3), np.float32)
        return np.concatenate(xs), np.concatenate(ys), np.concatenate(cs)

    def paint(f: int) -> np.ndarray:
        t = f / c.FPS
        px, py, pc = sparks(t)
        dots = np.zeros((c.H, c.W, 3), np.float32)
        ok = (px >= 1) & (px < c.W - 1) & (py >= 1) & (py < HORIZON - 1)
        ix, iy, pcol = px[ok].astype(np.int32), py[ok].astype(np.int32), pc[ok]
        for dx, dy, w in ((0, 0, 1.6), (1, 0, 0.5), (-1, 0, 0.5), (0, 1, 0.5), (0, -1, 0.5)):
            np.add.at(dots, (iy + dy, ix + dx), pcol * w)
        small = dots.reshape(gh, GLOW_SCALE, gw, GLOW_SCALE, 3).sum(axis=(1, 3)) / GLOW_SCALE**2
        small = _blur(_blur(small, 0), 1)
        bloom = np.stack(
            [
                np.asarray(Image.fromarray(small[..., ch], "F").resize((c.W, c.H), Image.Resampling.BILINEAR))
                for ch in range(3)
            ],
            axis=-1,
        )
        flash = min(0.5, float(pc.sum()) / 15000) if len(pc) else 0.0  # bursts light the sky a little
        img = sky * (1 + 2.5 * flash) + dots * 3 + bloom * 9
        img += c.GOLD * (txt * 0.95 + glow * 0.3)
        img = c.over(img, town_im)
        # the water: the sky and the town upside down, darker, rippling
        below = c.H - HORIZON
        src = img[HORIZON - below : HORIZON][::-1]
        rows = np.arange(below)
        shift = (6 * np.sin(rows * 0.15 + 2 * np.pi * 4 * f / c.N) * (rows / below + 0.2)).astype(np.int32)
        cols = (np.arange(c.W)[None, :] + shift[:, None]) % c.W
        water = src[rows[:, None], cols] * 0.45 + c.linear([0.004, 0.006, 0.015])
        img[HORIZON:] = water
        return c.tone(img, f)

    return paint


_KERNEL = np.exp(-0.5 * (np.arange(-6, 7) / 3.0) ** 2).astype(np.float32)
_KERNEL /= _KERNEL.sum()


def _blur(a: np.ndarray, axis: int) -> np.ndarray:
    """A Gaussian blur along one axis (sigma 3), the edges held."""
    pad = [(0, 0)] * a.ndim
    pad[axis] = (6, 6)
    p = np.pad(a, pad, mode="edge")
    n = a.shape[axis]
    return sum(w * np.take(p, np.arange(k, k + n), axis=axis) for k, w in enumerate(_KERNEL))
