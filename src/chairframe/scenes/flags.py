"""17. mai: the Norwegian flag waving on its pole against a spring sky, clouds drifting, and small flags below
like a children's parade."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import common as c

ID = "flags"
TITLE = "Norske flagg"
VERSION = 1

RED = c.linear([0.49, 0.004, 0.028])  # #BA0C2F
BLUE = c.linear([0.0, 0.014, 0.105])  # #00205B
WHITE = c.linear([0.92, 0.92, 0.92])
EXPOSURE = 2.2
POLE_X, POLE_TOP = 120, 200
GROUND_Y = 1660


def inputs(ctx) -> dict:
    return {"name": ctx.name, "day": c.day_text(ctx.day)}


def flag_texture(w: int) -> np.ndarray:
    """The flag, w wide, in its 22:16 proportions (linear RGB)."""
    h = round(w * 16 / 22)
    u = w / 22
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    tex = np.empty((h, w, 3), np.float32)
    tex[:] = RED
    white = ((xx >= 6 * u) & (xx < 10 * u)) | ((yy >= 6 * u) & (yy < 10 * u))
    blue = ((xx >= 7 * u) & (xx < 9 * u)) | ((yy >= 7 * u) & (yy < 9 * u))
    tex[white] = WHITE
    tex[blue] = BLUE
    return tex


def wave_flag(img: np.ndarray, tex: np.ndarray, x0: int, y0: int, phase: float, amp: float, waves: float) -> None:
    """Draws tex on img with its left edge at (x0, y0), rippling: rows shift up and down more towards the free end,
    and the slopes catch the light."""
    h, w = tex.shape[:2]
    reach = int(amp) + 2
    ys = np.arange(-reach, h + reach, dtype=np.float32)[:, None]
    xs = np.arange(w, dtype=np.float32)[None, :]
    k = 2 * np.pi * waves / w
    grow = (xs / w) ** 1.2
    dy = amp * grow * np.sin(k * xs - phase)
    slope = amp * grow * k * np.cos(k * xs - phase)
    sy = ys - dy
    iy = np.floor(sy).astype(np.int32)
    fy = (sy - iy)[..., None]
    ok0 = (iy >= 0) & (iy < h)
    ok1 = (iy + 1 >= 0) & (iy + 1 < h)
    i0, i1 = np.clip(iy, 0, h - 1), np.clip(iy + 1, 0, h - 1)
    cols = np.broadcast_to(np.arange(w), iy.shape)
    a = tex[i0, cols] * (1 - fy) + tex[i1, cols] * fy
    alpha = (ok0 * (1 - fy[..., 0]) + ok1 * fy[..., 0])[..., None]
    shade = (1 + 1.6 * slope)[..., None] * np.ones_like(sy)[..., None]
    shade = np.clip(shade, 0.45, 1.35)
    top, left = y0 - reach, x0
    t0, l0 = max(0, top), max(0, left)
    t1, l1 = min(c.H, top + h + 2 * reach), min(c.W, left + w)
    if t1 <= t0 or l1 <= l0:
        return
    sl = (slice(t0 - top, t1 - top), slice(l0 - left, l1 - left))
    region = img[t0:t1, l0:l1]
    region[:] = region * (1 - alpha[sl]) + (a * shade)[sl] * alpha[sl]


def painter(ctx) -> Callable[[int], np.ndarray]:
    rng = np.random.default_rng(1814)
    yy, _xx = c.grid()
    g = (yy / GROUND_Y)[..., None]
    sky = c.linear([0.10, 0.28, 0.75]) * (1 - g) + c.linear([0.50, 0.70, 0.95]) * g

    # clouds on a strip twice the screen's width that wraps around; it moves one strip-width per loop
    strip_w = 2 * c.W
    clouds = Image.new("L", (strip_w, 900), 0)
    cd = ImageDraw.Draw(clouds)
    for _ in range(14):
        cx, cy, size = rng.uniform(0, strip_w), rng.uniform(150, 800), rng.uniform(70, 150)
        for _ in range(9):
            ox, oy, r = rng.uniform(-1.6, 1.6) * size, rng.uniform(-0.35, 0.25) * size, rng.uniform(0.45, 0.85) * size
            for shift in (-strip_w, 0, strip_w):
                cd.ellipse([cx + ox - r + shift, cy + oy - r, cx + ox + r + shift, cy + oy + r * 0.8], fill=255)
    clouds = np.asarray(clouds.filter(ImageFilter.GaussianBlur(18)), np.float32) / 255 * 0.85

    # ground: fresh green grass, a little lighter at the horizon
    gy = np.clip((yy - GROUND_Y) / (c.H - GROUND_Y), 0, 1)[..., None]
    grass = c.linear([0.20, 0.45, 0.12]) * (1 - gy) + c.linear([0.08, 0.25, 0.05]) * gy
    ground = (yy >= GROUND_Y)[..., None]
    base = np.where(ground, grass, sky)

    layer = c.Layer()
    d, S = layer.d, c.SS
    d.rectangle(
        [S * (POLE_X - 7), S * POLE_TOP, S * (POLE_X + 7), S * (GROUND_Y + 40)], fill=c.srgb8([0.85, 0.85, 0.85])
    )
    d.rectangle([S * (POLE_X + 2), S * POLE_TOP, S * (POLE_X + 7), S * (GROUND_Y + 40)], fill=c.srgb8([0.6, 0.6, 0.62]))
    d.ellipse(
        [S * (POLE_X - 17), S * (POLE_TOP - 30), S * (POLE_X + 17), S * (POLE_TOP + 4)], fill=c.srgb8([0.8, 0.6, 0.15])
    )
    for _ in range(500):  # tufts of grass
        x, y = rng.uniform(0, c.W), rng.uniform(GROUND_Y - 6, c.H)
        ln = 10 + 30 * (y - GROUND_Y) / (c.H - GROUND_Y)
        lean = rng.uniform(-0.4, 0.4)
        shade = rng.uniform(0.7, 1.3)
        d.line(
            [S * x, S * y, S * (x + lean * ln), S * (y - ln)],
            fill=c.srgb8([0.15 * shade, 0.38 * shade, 0.08 * shade]),
            width=S * 3,
        )
    for _ in range(40):  # dandelions and daisies in the grass
        x, y = rng.uniform(0, c.W), rng.uniform(GROUND_Y + 30, c.H - 20)
        r = 5 + 8 * (y - GROUND_Y) / (c.H - GROUND_Y)
        col = [1.0, 0.8, 0.05] if rng.random() < 0.5 else [0.95, 0.95, 0.9]
        d.ellipse([S * (x - r), S * (y - r), S * (x + r), S * (y + r)], fill=c.srgb8(col))
    fixed = layer.done()

    big = flag_texture(700)
    small = flag_texture(190)
    parade = [  # (x of the stick, top of the flag, phase offset, waves); back ones first
        (250, 1330, 0.7, 1.1),
        (520, 1300, 2.1, 1.0),
        (800, 1340, 3.9, 1.2),
        (120, 1460, 5.0, 1.0),
        (400, 1450, 1.3, 1.15),
        (690, 1470, 4.4, 1.05),
        (950, 1440, 2.8, 1.0),
    ]
    sticks = c.Layer()
    for x, top, _, _ in parade:
        sticks.d.line(
            [c.SS * x, c.SS * (top - 10), c.SS * x, c.SS * (top + 330)], fill=c.srgb8([0.45, 0.3, 0.15]), width=c.SS * 6
        )
    sticks_im = sticks.done()

    txt, glow = c.text_mask(
        [("17. mai", c.SERIF_ITALIC, 220, 1000, 1.0), ("Gratulerer med dagen, Norge!", c.SERIF_ITALIC, 66, 1170, 1.0)],
        blur=10,
    )

    def paint(f: int) -> np.ndarray:
        t = f / c.N
        img = base.copy()
        shift = round(strip_w * t) % strip_w
        strip = np.roll(clouds, -shift, axis=1)[:, : c.W, None]
        img[100:1000] = img[100:1000] * (1 - strip) + c.linear([0.95, 0.96, 0.98]) * strip
        img = c.over(img, fixed)
        amp = 34 * (1 + 0.25 * c.wave(f, 5, [1, 2, 3]))
        wave_flag(img, big, POLE_X + 7, POLE_TOP + 4, 2 * np.pi * 7 * t, amp, 1.6)
        img = img * (1 - 0.25 * glow) + c.linear([1.0, 1.0, 1.0]) * 0.25 * glow  # a light halo behind the letters
        img = img * (1 - txt) + BLUE * 1.6 * txt
        img = c.over(img, sticks_im)
        for k, (x, top, ph, waves) in enumerate(parade):
            wave_flag(img, small, x + 3, top, 2 * np.pi * (5 + k % 3) * t + ph, 9 + 3 * (k % 2), waves)
        return c.tone(img, f, EXPOSURE)

    return paint
