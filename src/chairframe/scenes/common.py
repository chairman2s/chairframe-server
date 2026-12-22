"""What the scenes share: the loop's timing, light that adds up in linear RGB, candle flames, text and fonts.

Scenes compose in linear light (0 = black, 1 = white, more = brighter than white before tone()), so glows add up
the way light does, and tone() turns the sum into the sRGB bytes the video gets.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from functools import cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
FPS = 30
SECONDS = 12
N = FPS * SECONDS  # frames in one loop

_FONTS = Path(__file__).parent / "fonts"
SERIF_ITALIC = "NotoSerifDisplay-LightItalic.ttf"
SERIF = "NotoSerifDisplay-Regular.ttf"
SS = 2  # painted layers are drawn this much larger, then scaled down: smooth edges
WARM = np.array([1.0, 0.62, 0.30], np.float32)  # candlelight
GOLD = np.array([1.0, 0.72, 0.38], np.float32)  # text


@cache
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_FONTS / name), size)


@cache
def grid() -> tuple[np.ndarray, np.ndarray]:
    """(yy, xx): each pixel's row and column, as float32."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    return yy, xx


def ss(a: float, b: float, x: np.ndarray) -> np.ndarray:
    """Smoothstep from a to b (b may be below a: then it falls)."""
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def wave(i: float, seed: int, ks: Sequence[int]) -> float:
    """A wandering value, about -1..1, that is the same at frame i and i + N: a sum of sines that each turn a
    whole number of times (ks) per loop, with phases and weights chosen by the seed."""
    rng = np.random.default_rng(seed)
    v = 0.0
    for j, k in enumerate(ks):
        amp, phase = rng.uniform(0.4, 1.0) / (j + 1) ** 0.6, rng.uniform(0, 2 * np.pi)
        v += amp * np.sin(2 * np.pi * k * i / N + phase)
    return float(v / 1.8)


def linear(rgb: Iterable[float]) -> np.ndarray:
    return np.asarray(list(rgb), np.float32)


def to_linear(im: Image.Image) -> np.ndarray:
    return (np.asarray(im.convert("RGB"), np.float32) / 255) ** 2.2


def srgb8(rgb: Sequence[float], a: int = 255) -> tuple[int, int, int, int]:
    """A linear colour as 8-bit sRGB, for drawing with Pillow."""
    r, g, b = (int(255 * min(1.0, max(0.0, c)) ** (1 / 2.2)) for c in rgb)
    return r, g, b, a


def tone(img: np.ndarray, i: int, exposure: float = 1.35) -> np.ndarray:
    """Linear light to sRGB bytes: soft roll-off of highlights, and a fixed dither (no banding in dark gradients)
    that depends on the frame number modulo the loop, so the loop stays seamless."""
    x = 1 - np.exp(-exposure * img)
    dither = np.random.default_rng(i % N).random(x.shape[:2], np.float32)[..., None] * 0.8
    return (np.clip(x, 0, 1) ** (1 / 2.2) * 255 + dither).astype(np.uint8)


class Layer:
    """A transparent layer drawn with Pillow at SS× size, for smooth edges."""

    def __init__(self) -> None:
        self.im = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def done(self) -> Image.Image:
        return self.im.resize((W, H), Image.Resampling.LANCZOS)


def over(base: np.ndarray, layer: Image.Image) -> np.ndarray:
    """A painted RGBA layer over a linear picture."""
    rgba = np.asarray(layer, np.float32) / 255
    a = rgba[..., 3:4]
    return base * (1 - a) + (rgba[..., :3] ** 2.2) * a


def text_mask(lines: Sequence[tuple[str, str, int, float, float]], blur: float = 14) -> tuple[np.ndarray, np.ndarray]:
    """(mask, glow) for lines of (text, font name, size, centre y, strength), centred across."""
    im = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(im)
    for text, name, size, y, strength in lines:
        f = font(name, size)
        while d.textlength(text, font=f) > W - 80 and size > 24:  # a long name: smaller, never cut off
            size -= 4
            f = font(name, size)
        d.text((W / 2, y), text, font=f, anchor="mm", fill=int(255 * strength))
    glow = im.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(im, np.float32)[..., None] / 255, np.asarray(glow, np.float32)[..., None] / 255


def falloff(x: float, y: float, radius: float, strength: float, stretch: float = 1.0) -> np.ndarray:
    """Light from a point: strength / (1 + (d / radius)²), optionally stretched up and down."""
    yy, xx = grid()
    return (strength / (1 + ((xx - x) ** 2 + ((yy - y) / stretch) ** 2) / radius**2)).astype(np.float32)


class Flicker:
    """How one candle flame moves at frame i: brightness, sideways lean and height, all looping."""

    def __init__(self, seed: int) -> None:
        self.seed = seed

    def at(self, i: int) -> tuple[float, float, float]:
        s = self.seed * 7
        inten = 1 + 0.09 * wave(i, s, [3, 7, 11, 19, 29, 43, 61])
        sway = 0.10 * wave(i, s + 1, [2, 5, 9, 13, 23])
        height = 1 + 0.10 * wave(i, s + 2, [4, 7, 17, 31, 53])
        return inten, sway, height


def flame(img: np.ndarray, fx: float, fy: float, hgt: float, sway: float, inten: float, width: float = 20) -> None:
    """Adds a candle flame to img: its base just above (fx, fy), hgt tall, leaning by sway."""
    x0, x1 = int(fx - 3.5 * width), int(fx + 3.5 * width)
    y0, y1 = int(fy - hgt - 20), int(fy + hgt * 0.5)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if x1 <= x0 or y1 <= y0:
        return
    py, px = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    v = (fy + hgt * 0.26 - py) / hgt  # 0 at the bottom, 1 at the tip
    vc = np.clip(v, 0, 1)
    u = px - fx - sway * hgt * vc**2
    wf = width * np.sqrt(np.clip(v + 0.05, 0, None)) * np.clip(1 - v, 0, None) ** 0.75 / 0.58 + 0.01
    r = np.abs(u) / wf
    outer = ss(1.0, 0.55, r) * ss(-0.05, 0.08, v) * ss(1.0, 0.85, v)
    core = ss(0.6, 0.1, r) * ss(0.05, 0.25, v) * ss(0.75, 0.35, v)
    blue = ss(1.0, 0.4, r) * ss(-0.05, 0.05, v) * ss(0.28, 0.08, v)
    img[y0:y1, x0:x1] += inten * (
        outer[..., None] * np.array([1.6, 0.62, 0.12], np.float32)
        + core[..., None] * np.array([2.2, 2.0, 1.5], np.float32)
        + blue[..., None] * np.array([0.08, 0.12, 0.45], np.float32)
    )


MONTHS = [
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
]


def day_text(d) -> str:
    """13. desember"""
    return f"{d.day}. {MONTHS[d.month - 1]}"


def spruce(
    d: ImageDraw.ImageDraw,
    rng: np.random.Generator,
    x0: float,
    y0: float,
    ang: float,
    length: float,
    shade: float = 1.0,
) -> None:
    """A spruce sprig on a Layer's drawing (coordinates in screen pixels)."""
    dx, dy = np.cos(ang), np.sin(ang)
    steps = int(length / 5)
    end = (SS * (x0 + dx * length), SS * (y0 + dy * length))
    d.line([(SS * x0, SS * y0), end], fill=srgb8([0.12, 0.07, 0.04]), width=SS * 3)
    for k in range(steps):
        t = k / steps
        px, py = x0 + dx * length * t, y0 + dy * length * t
        nl = (26 - 12 * t) * rng.uniform(0.8, 1.1)
        for side in (-1, 1):
            a = ang + side * rng.uniform(0.75, 1.05)
            g = rng.uniform(0.75, 1.15) * shade * (0.8 + 0.35 * t)
            tip = (SS * (px + np.cos(a) * nl), SS * (py + np.sin(a) * nl))
            d.line([(SS * px, SS * py), tip], fill=srgb8([0.05 * g, 0.20 * g, 0.09 * g]), width=int(SS * 3.2))


def berries(d: ImageDraw.ImageDraw, rng: np.random.Generator, bx: float, by: float) -> None:
    for _ in range(rng.integers(2, 5)):
        x, y, r = bx + rng.uniform(-14, 14), by + rng.uniform(-10, 10), rng.uniform(7, 10)
        d.ellipse([SS * (x - r), SS * (y - r), SS * (x + r), SS * (y + r)], fill=srgb8([0.55, 0.03, 0.04]))
        hl = [SS * (x - r * 0.5), SS * (y - r * 0.6), SS * (x - r * 0.1), SS * (y - r * 0.2)]
        d.ellipse(hl, fill=srgb8([0.95, 0.6, 0.6]))


def cone(d: ImageDraw.ImageDraw, cx: float, cy: float) -> None:
    d.ellipse([SS * (cx - 34), SS * (cy - 22), SS * (cx + 34), SS * (cy + 22)], fill=srgb8([0.22, 0.12, 0.06]))
    for r in range(5):
        for k in range(7):
            a = k / 7 * 2 * np.pi + r
            px, py = cx + np.cos(a) * (30 - r * 5), cy + np.sin(a) * (18 - r * 3)
            box = [SS * (px - 6), SS * (py - 4), SS * (px + 6), SS * (py + 4)]
            d.ellipse(box, fill=srgb8([0.33, 0.19, 0.09]))
            d.arc(box, 20, 160, fill=srgb8([0.12, 0.06, 0.03]), width=SS * 2)


def bokeh(
    rng: np.random.Generator, count: int, top: float, bottom: float, colour: Sequence[float], strength: float = 0.5
) -> np.ndarray:
    """Out-of-focus lights far behind: soft discs, linear light."""
    im = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(im)
    for _ in range(count):
        x, y, r = rng.uniform(0, W), rng.uniform(top, bottom), rng.uniform(18, 46)
        v = rng.uniform(0.3, 1.0)
        d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(int(255 * c * v) for c in colour))
    return (np.asarray(im.filter(ImageFilter.GaussianBlur(6)), np.float32) / 255) ** 2.2 * strength


def halo(img: np.ndarray, x: float, y: float, strength: float, radius: float, colour: np.ndarray = WARM) -> None:
    """Adds the glow around a small light, only near it (cheaper than a whole-picture falloff)."""
    reach = int(radius * 6)
    x0, x1, y0, y1 = max(0, int(x) - reach), min(W, int(x) + reach), max(0, int(y) - reach), min(H, int(y) + reach)
    py, px = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    g = 1 / (1 + ((px - x) ** 2 + ((py - y) / 1.4) ** 2) / radius**2) ** 1.5
    edge = 1 / (1 + (reach / radius) ** 2) ** 1.5  # down to nothing at the reach: no visible box in the dark
    g = strength * np.clip(g - edge, 0, None) / (1 - edge)
    img[y0:y1, x0:x1] += g[..., None] * colour


def wood_table(
    rng: np.random.Generator, top: float, colour: Sequence[float] = (0.20, 0.11, 0.06)
) -> tuple[np.ndarray, np.ndarray]:
    """(wood, mask): a wooden table top from row `top` down, as linear albedo."""
    yy, xx = grid()
    grain = np.sin(yy * 0.09 + 3 * np.sin(xx * 0.004 + yy * 0.01)) * 0.5 + 0.5
    small = Image.fromarray((rng.random((H // 8, W // 8)) * 255).astype(np.uint8))
    noise = np.asarray(small.resize((W, H), Image.Resampling.BICUBIC), np.float32) / 255
    wood = linear(colour) * (0.8 + 0.15 * grain[..., None] + 0.1 * noise[..., None])
    wood += np.exp(-(((yy - top) / 4) ** 2))[..., None] * linear([0.12, 0.08, 0.05])
    return wood, (yy >= top)[..., None]
