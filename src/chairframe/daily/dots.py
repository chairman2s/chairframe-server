"""Photographs and paintings in ink: which dot goes where, so that from the wall's distance they melt into the picture.

The work is done in a space where ink mixtures are straight lines. On a real panel, dots side by side look darker than
the average of their inks (light gets caught at the edges of the dots). With the square root of the eye's three cone
signals, a mixture lands where 45 measured ones did, about as well as the measuring itself allows. The first axis is
lightness (0 black, 1 the panel's white), the others red-green and blue-yellow.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import numpy as np
from PIL import Image

from . import ink
from .model import Inks

F32 = np.float32
_CONES = np.array(
    [
        [0.8189330101, 0.3618667424, -0.1288597137],
        [0.0329845436, 0.9293118715, 0.0361456387],
        [0.0482003018, 0.2643662691, 0.6338517070],
    ]
) @ np.array(
    [[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]]
)  # fmt: skip  (linear sRGB to cone signals)
_AXES = np.array(
    [[0.2104542553, 0.7936177850, -0.0040720468],
     [1.9779984951, -2.4285922050, 0.4505937099],
     [0.0259040371, 0.7827717662, -0.8086757660]]
)  # fmt: skip
_LINEAR = np.array([v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in np.arange(256) / 255], F32)


def _times(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a @ b for a small a and a very long b, a piece at a time. In one go numpy would start a thread per core, and on
    a busy machine those wait for each other for up to a hundred times as long as the sum takes."""
    step = max(1, 250_000 // (a.shape[0] * a.shape[1]))
    out = np.empty((a.shape[0], b.shape[1]), F32)
    for i in range(0, b.shape[1], step):
        out[:, i : i + step] = a @ b[:, i : i + step]
    return out


def _turned(x: np.ndarray, m: np.ndarray) -> np.ndarray:
    """x @ m, for a picture x."""
    return _times(m.T.astype(F32), x.reshape(-1, x.shape[-1]).T.astype(F32)).T.reshape(*x.shape[:-1], m.shape[1])


def _axes(rgb: np.ndarray, white=(255, 255, 255)) -> np.ndarray:
    """8-bit sRGB as (lightness, red-green, blue-yellow), where `white` is (1, 0, 0)."""
    m = _CONES / (_CONES @ _LINEAR[list(white)])[:, None]
    return _turned(np.sqrt(np.maximum(_turned(_LINEAR[rgb], m.T), 0)), _AXES.T)


def seen_colour(axes: np.ndarray) -> np.ndarray:
    """The way back: axes as 8-bit sRGB on the panel's own white. For previews."""
    m = _CONES / (_CONES @ _LINEAR[list(ink.REAL["white"])])[:, None]
    lin = np.clip((np.maximum(axes @ np.linalg.inv(_AXES).T, 0) ** 2) @ np.linalg.inv(m).T, 0, 1)
    return (np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055) * 255 + 0.5).astype(np.uint8)


def melted(im: Image.Image, sigma: float = 1.6) -> Image.Image:
    """A picture in inks as the eye melts it together from the wall's distance, with the panel's real inks."""
    a = _axes(np.asarray(ink.as_seen(im)), ink.REAL["white"])
    return Image.fromarray(seen_colour(np.stack([blur(a[..., i], sigma) for i in range(3)], -1)))


def blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur of one plane; wide ones on a smaller copy."""
    a = np.asarray(a, F32)
    h, w = a.shape
    if sigma > 5:
        k = max(2, int(sigma / 2.5))
        small = Image.fromarray(a).resize((max(1, round(w / k)), max(1, round(h / k))), Image.Resampling.BOX)
        soft = blur(np.asarray(small), sigma / k)
        return np.asarray(Image.fromarray(soft).resize((w, h), Image.Resampling.BICUBIC))
    r = int(np.ceil(sigma * 3))
    g = np.exp(-(np.arange(r + 1) ** 2) / (2 * sigma * sigma)).astype(F32)
    g /= g[0] + 2 * g[1:].sum()
    for _ in range(2):  # down the columns, turned: then the rows
        p = np.pad(a, ((r, r), (0, 0)), mode="edge")
        n = a.shape[0]
        a = p[r : r + n] * g[0]
        for i in range(1, r + 1):
            a += (p[r - i : r - i + n] + p[r + i : r + i + n]) * g[i]
        a = a.T.copy()
    return a


@lru_cache
def palette(inks: Inks) -> np.ndarray:
    p = _axes(np.array([ink.REAL[n] for n in ink.OF[inks]], np.uint8), ink.REAL["white"])
    if inks != Inks.SIX:
        p[:, 1:] = 0  # one hue: the picture is grey, so is the paper
    return p


@lru_cache
def _hull() -> np.ndarray:
    """The faces of the solid of all colours the six inks can mix: rows n, d with n·x <= d inside."""
    p = palette(Inks.SIX).astype(float)
    out = []
    for i, j, k in combinations(range(len(p)), 3):
        n = np.cross(p[j] - p[i], p[k] - p[i])
        n /= np.linalg.norm(n)
        side = (p - p[i]) @ n
        if side.max() < 1e-9:
            out.append([*n, p[i] @ n])
        elif side.min() > -1e-9:
            out.append([*-n, -p[i] @ n])
    return np.array(out, F32)


@lru_cache
def _black_slope() -> tuple[float, np.ndarray]:
    p = palette(Inks.SIX)[0]
    return float(p[0]), p[1:] / (1 - p[0])


def in_reach(a: np.ndarray) -> np.ndarray:
    """The nearest colours the inks can mix. A strong orange is allowed to get darker, so that it stays orange. A strip
    at a time: a large picture would take a gigabyte in one go."""
    return np.concatenate([_in_reach(a[y : y + 32]) for y in range(0, len(a), 32)])


def _in_reach(a: np.ndarray) -> np.ndarray:
    total, weights = np.zeros_like(a), np.zeros(a.shape[:-1], F32)
    for step in (-0.18, -0.09, 0.0, 0.08):
        tried = a.copy()
        tried[..., 0] += step
        tried = _towards_grey(tried)
        far = ((tried - a) ** 2).sum(-1) + 0.02 * step * step
        weight = np.exp(-far / 0.0012) + 1e-9
        total += tried * weight[..., None]
        weights += weight
    return total / weights[..., None]


def _towards_grey(a: np.ndarray) -> np.ndarray:
    """Colours pulled towards grey of the same lightness until the inks can mix them; the strongest ones most."""
    faces = _hull()
    black, slope = _black_slope()
    light = np.clip(a[..., 0], black, 1)
    grey = np.empty_like(a)
    grey[..., 0] = light
    grey[..., 1:] = (1 - light)[..., None] * slope  # black ink is a little blue: grey made of it is, too
    away = a - grey
    away[..., 0] = 0
    room = faces[:, 3] - _turned(grey, faces[:, :3].T)
    push = _turned(away, faces[:, :3].T)
    ratio = (push / np.maximum(room, 1e-4)).max(-1)  # 1: on the surface
    knee = 0.7
    over = np.maximum(ratio - knee, 0) / (1 - knee)
    kept = np.where(ratio > knee, knee + (1 - knee) * over / (1 + over), ratio)
    return grey + away * (kept / np.maximum(ratio, 1e-6))[..., None]


@lru_cache
def blue_noise(n: int = 128) -> np.ndarray:
    """A tile of even noise, 0..1, with no lumps: every level alone is evenly spread (high frequencies only)."""
    rng = np.random.default_rng(5)
    a = rng.random((n, n))
    f = np.fft.fftfreq(n)
    r = np.hypot(f[:, None], f[None])
    gain = 1 - np.exp(-((r / 0.33) ** 4))
    order = np.empty(n * n)
    for _ in range(24):
        a = np.fft.ifft2(np.fft.fft2(a) * gain).real
        order[np.argsort(a, None)] = np.arange(n * n)
        a = (order.reshape(n, n) + 0.5) / (n * n)
    return a.astype(F32)


def noise_field(h: int, w: int) -> np.ndarray:
    t = blue_noise()
    n = len(t)
    return np.tile(t, (h // n + 1, w // n + 1))[:h, :w]


def spread(target: np.ndarray, pal: np.ndarray, noise: np.ndarray, colour: float = 0.75) -> np.ndarray:
    """Which ink each dot gets: every dot's error is handed to its neighbours (Floyd-Steinberg), all dots of a
    slanting line at a time. `noise` moves the choice a little, so that no worms and rows form."""
    h, w = target.shape[:2]
    weigh = np.array([1, colour, colour], F32)
    pal = (pal * weigh).astype(F32)
    half = (pal**2).sum(1) / 2
    n = w + 2 * h
    ys, xs = np.mgrid[0:h, 0:w]
    ts = xs + 2 * ys
    buf = np.zeros((n + 4, h + 2, 3), F32)
    buf[ts, ys + 1] = target * weigh
    grain = np.zeros((n, h + 2), F32)
    grain[ts, ys + 1] = noise
    out = np.zeros((n, h + 2), np.uint8)
    inside = np.zeros((n + 4, h + 2, 1), F32)
    inside[ts, ys + 1] = 1
    lo_c, hi_c = pal.min(0) - 0.25, pal.max(0) + 0.25
    for t in range(n):
        a = max(0, (t - w + 2) // 2) + 1
        b = min(h, t // 2 + 1) + 1
        if b <= a:
            continue
        v = np.clip(buf[t, a:b], lo_c, hi_c)
        q = v.copy()
        q[:, 0] += grain[t, a:b]
        k = (q @ pal.T - half).argmax(1)
        out[t, a:b] = k
        e = (v - pal[k]) * inside[t, a:b]
        buf[t + 1, a:b] += e * 0.4375
        buf[t + 1, a + 1 : b + 1] += e * 0.1875
        buf[t + 2, a + 1 : b + 1] += e * 0.3125
        buf[t + 3, a + 1 : b + 1] += e * 0.0625
    return out[ts, ys + 1]


@dataclass(frozen=True, slots=True)
class Look:
    """What kind of picture it is."""

    paper: tuple[int, int, int] | None  # the colour of its paper, for prints and drawings
    plain: bool  # one ink on paper, or a black-and-white or brown photograph


def look(im: Image.Image) -> Look:
    w, h = im.size
    a = np.asarray(im.convert("RGB").resize((160, max(8, min(400, round(160 * h / w)))), Image.Resampling.BOX))
    lum = a @ np.array([0.3, 0.59, 0.11])
    near = a[lum > np.percentile(lum, 97) - 34]
    middle = np.median(near, 0)
    # one hue: every colour lies on one line from dark to light
    x = _axes(a).reshape(-1, 3)
    fit = np.stack([np.ones(len(x)), x[:, 0], x[:, 0] ** 2], 1)
    line = fit @ np.linalg.lstsq(fit, x[:, 1:], rcond=None)[0]
    left = np.hypot(*(x[:, 1:] - line).T)
    plain = bool(left.mean() < 0.0075 and np.percentile(left, 99) < 0.03 and np.hypot(*line.T).max() < 0.13)
    paper = None
    if middle.min() > 120 and middle.max() - middle.min() < 80:
        same = np.abs(a - middle).max(-1) < 26
        m, n = same.shape
        parts = [
            same[m * i // 4 : m * (i + 1) // 4, n * j // 4 : n * (j + 1) // 4].mean()
            for i in range(4)
            for j in range(4)
        ]
        tinted = middle[0] - middle[2] > 12 or middle.min() > 228  # old paper or a white sheet, not a grey sky
        if (
            tinted
            and same.mean() > (0.12 if plain else 0.3)
            and np.mean(np.array(parts) > 0.1) >= (0.4 if plain else 0.75)
        ):
            paper = tuple(int(v) for v in np.percentile(a[same], 50, axis=0))
    return Look(paper, plain)


def tones(im: Image.Image, inks: Inks, kind: Look) -> np.ndarray:
    """The picture as the inks should show it: its light stretched over what the panel has, small shapes made clearer
    (the panel has a third of a screen's contrast), its colours within reach."""
    white = kind.paper or (255, 255, 255)
    x = _axes(np.asarray(im.convert("RGB")), white)
    h, w = x.shape[:2]
    light = x[..., 0]
    if inks != Inks.SIX:  # as through an orange glass: skin and brick lighter, blue skies darker
        light = light + 0.45 * x[..., 1] + 0.12 * x[..., 2]
    lo, mid, hi = np.percentile(light[:: max(1, h // 200), :: max(1, w // 200)], (0.7, 50, 99.3))
    lo, hi = min(lo, 0.35 if kind.paper else 0.3), 0.98 if kind.paper else max(hi, 0.75)
    t = np.clip((light - lo) / (hi - lo), 0, 1.05)
    m = float(np.clip((mid - lo) / (hi - lo), 0.05, 0.95))
    bend = 1.0 if kind.paper else float(np.clip(np.log(0.5) / np.log(m), 0.68, 1.2))
    t = np.maximum(t, 1e-4) ** bend
    s = min(h, w)
    wide, fine = blur(t, s / 22), blur(t, max(0.8, s / 420))
    near = blur(t, max(2.0, s / 110))
    calm = 0.2 if kind.paper else 1.0
    t = t + calm * 0.38 * (near - wide) + 0.4 * (fine - near) + 0.9 * (t - fine)
    t = np.clip(t, 0, 1)
    curve = 0.25 * calm
    if kind.paper and kind.plain:  # lines grown thin and grey in the smaller picture: black again
        t, curve = t**1.25, 0.9
    t = t + curve * (t * t * (3 - 2 * t) - t)
    clean = 0.93 if kind.paper else 0.97  # no lonely dots on paper, few in clouds
    t = np.where(t > clean, 1, np.minimum(t, clean) * (1 - 0.3 * (1 - clean)) / clean)
    pal = palette(inks)
    black = pal[0, 0]
    out = np.zeros_like(x)
    out[..., 0] = black + (1 - black) * t
    if inks != Inks.SIX or kind.plain:
        return out
    gain = (out[..., 0] / np.maximum(light, 0.05)).clip(0.6, 1.5)
    out[..., 1:] = x[..., 1:] * (gain * 1.25 * np.clip((1 - t) / 0.03, 0, 1))[..., None]
    out[..., 1:] += ((1 - out[..., 0])[..., None]) * _black_slope()[1]
    return in_reach(out)


def _eye(sigma: float) -> np.ndarray:
    """How much two dots at a distance along one axis are seen as one, for an eye that blurs by sigma pixels: 0 beyond
    STEP. Down times across gives it for any two dots."""
    k = np.exp(-(np.arange(-STEP, STEP + 1) ** 2) / (4 * sigma * sigma))
    return (k / k.sum()).astype(F32)


STEP = 6  # dots this far apart hardly disturb each other
BAND = 16  # rows of squares worked on at a time: what they need stays in the processor's fast memory
_NEAR = [(0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, -1), (-1, 1)]


def settle(k: np.ndarray, target: np.ndarray, pal: np.ndarray, rounds: int = 4, colour: float = 0.6) -> np.ndarray:
    """Dots changed or traded with a neighbour wherever that brings the picture, seen from a distance, nearer to what
    it should be (direct binary search). One dot in every six-by-six square at a time, in a band of squares at once: the
    arrays are kept as 36 small pictures, [row in square, column in square, square down, square across]."""
    h, w = k.shape
    weigh = np.array([1, colour, colour], F32)
    pal = (pal * weigh).astype(F32)
    axes = [c for c in range(3) if np.ptp(pal[:, c]) > 0]  # black ink has nothing to say about colour
    sigmas = [(1.35, 1.9, 1.9)[c] for c in axes]  # the eye is less sharp for colour
    eyes = [_eye(v) for v in sigmas]
    off = (pal[k] - target * weigh)[..., axes]
    off = np.pad(off, ((STEP, STEP), (STEP, STEP), (0, 0)))  # nothing outside the picture
    seen = np.stack([_squares(blur(off[..., i], v * 2**0.5)[STEP:-STEP, STEP:-STEP], 0) for i, v in enumerate(sigmas)])
    pal = pal[:, axes]
    out = len(pal)  # the number of what is outside the picture: a change there costs too much
    k = _squares(k, out)
    m, n = k.shape[2] - 2, k.shape[3] - 2

    apart = ((pal[:, None] - pal[None]) ** 2).astype(F32)  # between two inks, by axis
    centre = np.array([e[STEP] ** 2 for e in eyes])
    alone = np.full((out, out + 1), 1e9, F32)  # [new ink, old ink]
    alone[:, :out] = (apart * centre).sum(-1).T
    gap = np.zeros((len(axes), out + 1, out + 1), F32)  # [axis, my ink, the neighbour's]
    gap[:, :out, :out] = np.moveaxis(2 * (pal[None] - pal[:, None]), -1, 0)
    trade = np.full((len(_NEAR), out + 1, out + 1), 1e9, F32)
    for j, (dy, dx) in enumerate(_NEAR):
        both = np.array([e[STEP + dy] * e[STEP + dx] for e in eyes])
        trade[j, :out, :out] = 2 * (apart * (centre - both)).sum(-1)
    gap, trade = gap.reshape(len(axes), -1), trade.reshape(len(_NEAR), -1)
    inks = np.vstack([pal, np.zeros((1, len(axes)), F32)]).T  # [axis, ink]

    order = np.random.default_rng(3).permutation(STEP * STEP)
    bands = [(top, min(BAND, m - top)) for top in range(0, m, BAND)]
    for _ in range(rounds):
        moved = 0
        for top, high in bands:
            for y, x in ((int(v) // STEP, int(v) % STEP) for v in order):
                here = _part(y, x, top, high, n)
                a, mine = k[here], seen[(slice(None), *here)]
                old = a.astype(np.intp)
                pull = (2 * pal @ mine.reshape(len(axes), -1)).reshape(out, high, n)
                now = (inks.take(old, 1) * mine).sum(0) * 2
                pull += alone.take(old, 1)
                best = pull.argmin(0)
                low = pull.min(0) - now
                which = np.full(a.shape, -1, np.int8)
                row = old * (out + 1)
                for j, (dy, dx) in enumerate(_NEAR):
                    there = _part(y + dy, x + dx, top, high, n)
                    b = k[there]
                    pair = row + b
                    g = trade[j].take(pair)
                    for i in range(len(axes)):
                        g += gap[i].take(pair) * (mine[i] - seen[(i, *there)])
                    better = g < low
                    np.copyto(low, g, where=better)
                    np.copyto(best, b, where=better)
                    np.copyto(which, j, where=better)
                go = low < -1e-5
                count = int(np.count_nonzero(go))
                if not count:
                    continue
                moved += count
                change = np.zeros((len(axes), 3, 3, high, n), F32)  # [axis, across, down]: the dot and its neighbours
                change[:, 1, 1] = (inks.take(best, 1) - inks.take(old, 1)) * go
                np.copyto(a, best, where=go, casting="unsafe")
                for j, (dy, dx) in enumerate(_NEAR):
                    swapped = go & (which == j)
                    change[:, 1 + dx, 1 + dy] = -change[:, 1, 1] * swapped
                    np.copyto(k[_part(y + dy, x + dx, top, high, n)], old, where=swapped, casting="unsafe")
                for i, eye in enumerate(eyes):
                    _press(seen[i], change[i], eye, y, x, top)
        if moved < h * w * 0.004:
            break
    return np.moveaxis(k[:, :, 1:-1, 1:-1], (0, 1), (1, 3)).reshape(m * STEP, n * STEP)[:h, :w]


def _squares(a: np.ndarray, fill) -> np.ndarray:
    """A picture as 36 small ones, with one more square on each side."""
    h, w = a.shape
    m, n = -(-h // STEP), -(-w // STEP)
    a = np.pad(a, ((STEP, m * STEP - h + STEP), (STEP, n * STEP - w + STEP)), constant_values=fill)
    return np.ascontiguousarray(np.moveaxis(a.reshape(m + 2, STEP, n + 2, STEP), (1, 3), (0, 1)))


def _part(y: int, x: int, top: int, high: int, n: int) -> tuple:
    """Where the dots (y, x) of a band of squares are; y and x may point into the next square."""
    down, across = 1 + top + y // STEP, 1 + x // STEP
    return y % STEP, x % STEP, slice(down, down + high), slice(across, across + n)


def _spill(eye: np.ndarray, at: int) -> list[tuple[int, np.ndarray]]:
    """What changes at `at` and on both sides of it do along one axis: [to place in square, from], by square."""
    far = STEP + 1
    out = []
    for square in range((at - far) // STEP, (at + far) // STEP + 1):
        d = square * STEP + np.arange(STEP)[:, None] - at - np.arange(-1, 2)
        out.append((square, np.where(abs(d) <= STEP, eye[np.clip(d, -STEP, STEP) + STEP], 0).astype(F32)))
    return out


def _press(seen: np.ndarray, change: np.ndarray, eye: np.ndarray, y: int, x: int, top: int) -> None:
    """Adds what changed dots at (y, x) of a band of squares, and their neighbours, do to the dots around them: first
    across, then down."""
    high, n = change.shape[2:]
    rows, columns = seen.shape[2:]
    wide = np.zeros((STEP, 3, high, columns), F32)
    for square, m in _spill(eye, x):
        part = (m @ change.reshape(3, -1)).reshape(STEP, 3, high, n)
        a, b = max(0, 1 + square), min(columns, 1 + square + n)
        wide[..., a:b] += part[..., a - 1 - square : b - 1 - square]
    wide = np.moveaxis(wide, 1, 0).reshape(3, -1)
    for square, m in _spill(eye, y):
        part = (m @ wide).reshape(STEP, STEP, high, columns)
        a, b = max(0, 1 + top + square), min(rows, 1 + top + square + high)
        seen[:, :, a:b] += part[:, :, a - 1 - top - square : b - 1 - top - square]


def _skin(x: np.ndarray) -> np.ndarray:
    """Where the colour could be skin, light or dark: 0 or 1. It also finds sand and wood; that does no harm."""
    red, yellow = x[..., 1], x[..., 2]
    return ((red > 0.008) & (red < 0.095) & (yellow > 0.004) & (yellow < 0.095) & (x[..., 0] > 0.2)).astype(F32)


def _grain(light: np.ndarray, coarse: float) -> np.ndarray:
    """Fine strokes that follow the shapes in a picture, as an engraver's do, each level 0..1 equally common. Noise is
    drawn out along the direction in which the picture changes least; where nothing leads, the strokes slant."""
    h, w = light.shape
    s = min(h, w)
    gy, gx = np.gradient(blur(light, max(1.2, s / 220)))
    reach = max(3.0, s / 45)
    a, b, c = (blur(v, reach) for v in (gx * gx, gy * gy, gx * gy))
    along = 0.5 * np.arctan2(2 * c, a - b) + np.pi / 2
    sure = np.sqrt((a - b) ** 2 + 4 * c * c) / (a + b + 1e-5) * np.minimum(1, (a + b) / 4e-5)
    slant = np.radians(-28)
    u = blur(sure * np.cos(2 * along) + (1 - sure) * 0.35 * np.cos(2 * slant), reach)
    v = blur(sure * np.sin(2 * along) + (1 - sure) * 0.35 * np.sin(2 * slant), reach)
    along = 0.5 * np.arctan2(v, u)
    dx, dy = np.cos(along).astype(F32), np.sin(along).astype(F32)
    noise = blur(np.random.default_rng(1).random((h, w)), coarse)
    total = noise.copy()
    ys, xs = np.mgrid[0:h, 0:w].astype(F32)
    for way in (1, -1):
        x, y, ux, uy = xs + 0.5, ys + 0.5, dx * way, dy * way
        for _ in range(round(14 * coarse)):
            x, y = x + ux, y + uy
            at = np.clip(y, 0, h - 1).astype(np.int32) * w + np.clip(x, 0, w - 1).astype(np.int32)
            total += noise.ravel()[at]
            nx, ny = dx.ravel()[at], dy.ravel()[at]
            turn = np.where(nx * ux + ny * uy < 0, -1, 1).astype(
                F32
            )  # a direction has no front: keep going the same way
            ux, uy = nx * turn, ny * turn
    total -= blur(total, 3 * coarse + 1)
    out = np.empty(h * w, F32)
    out[np.argsort(total, None)] = np.arange(h * w, dtype=F32) / (h * w)
    return out.reshape(h, w)


def picture(im: Image.Image, inks: Inks, ppi: int = 150, rounds: int = 4, engrave: bool = False) -> Image.Image:
    """A picture of the right size, in dots. With `engrave`, a coloured picture on a panel with black ink only is drawn
    in strokes that follow its shapes. Only for pictures without people: strokes keep off what has the colour of skin,
    but in cold light a face has not, and strokes across it change it."""
    kind = look(im)
    if inks == Inks.SIX and kind.plain:
        inks = Inks.BW  # black dots only: no colours that were not there
    want = tones(im, inks, kind)
    h, w = want.shape[:2]
    pal = palette(inks)
    k = spread(want, pal, (noise_field(h, w) - 0.5) * 0.3)
    if rounds:
        k = settle(k, want, pal, rounds)
    if engrave and inks == Inks.BW and not kind.plain and not kind.paper:
        near = blur(_skin(_axes(np.asarray(im.convert("RGB")))), max(2.0, min(h, w) / 40))
        drawn = near < 0.1
        if drawn.mean() > 0.25:
            strokes = spread(want, pal, (_grain(want[..., 0], float(np.clip(ppi / 135, 0.95, 1.6))) - 0.5) * 1.1)
            k = np.where(drawn, strokes, k)
    return Image.fromarray(np.array([ink.NAMES[n] for n in ink.OF[inks]], np.uint8)[k])


def trimmed(im: Image.Image) -> Image.Image:
    """Without the plain edge of a scan or a print: even strips that end in a straight line."""
    for _ in range(3):
        w, h = im.size
        k = 240 / max(w, h)
        small = np.asarray(
            im.convert("RGB").resize((max(16, round(w * k)), max(16, round(h * k))), Image.Resampling.BOX)
        )
        cut = [_edge(np.moveaxis(small, 1, 0)), _edge(small), _edge(np.moveaxis(small, 1, 0)[::-1]), _edge(small[::-1])]
        if not any(cut):
            break
        more = [(c + 0.8) / k if c else 0 for c in cut]
        im = im.crop((round(more[0]), round(more[1]), w - round(more[2]), h - round(more[3])))
    return im


def _edge(rows: np.ndarray) -> int:
    """How many of the first rows are a plain strip that ends all along one line. A dark background that slowly gives
    way to a head is no such strip."""
    rows = rows.astype(np.int16)
    first = np.median(rows[0], 0)
    seen = []
    for i in range(max(3, len(rows) // 7)):
        differs = (np.abs(rows[i] - first).max(-1) > 16).mean()
        seen.append(differs)
        if differs > 0.7:
            return i + 1 if seen[max(0, i - 2)] <= 0.25 or i == 0 else 0
        if differs > 0.25 and i == 0:
            return 0
    return 0


def cropped(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    """The part of the picture that fits the size best: where there is most to see, faces above all. If about
    half would be lost, less is cut and the rest is left as white paper at the sides."""
    w, h = im.size
    want = size[0] / size[1]
    have = w / h
    keep = min(want / have, have / want)
    aim = want if keep >= 0.45 else have * (0.6 if want < have else 1 / 0.6)
    if aim < have:
        cw, ch = round(h * aim), h
    else:
        cw, ch = w, round(w / aim)
    cw, ch = max(1, min(w, cw)), max(1, min(h, ch))
    if (cw, ch) != (w, h):
        k = 160 / max(w, h)
        small = np.asarray(im.convert("RGB").resize((max(4, round(w * k)), max(4, round(h * k))), Image.Resampling.BOX))
        x = _axes(small)
        gy, gx = np.gradient(x[..., 0])
        busy = np.minimum(np.hypot(gx, gy), 0.12)
        worth = busy * (1 + 1.6 * blur(_skin(x), 2.5)) + 0.004
        across = cw < w
        line = worth.sum(0 if across else 1)
        n = len(line)
        span = max(1, min(n, round(n * (cw / w if across else ch / h))))
        total = np.concatenate([[0], np.cumsum(line)])
        score = (total[span:] - total[:-span]) / total[-1]
        place = np.linspace(0, 1, len(score)) if len(score) > 1 else np.zeros(1)
        middle = 0.5 if across else 0.36  # heads are in the upper part
        at = float(place[(score - 0.35 * (place - middle) ** 2).argmax()])
        left, top = round((w - cw) * at) if across else 0, 0 if across else round((h - ch) * at)
        im = im.crop((left, top, left + cw, top + ch))
    k = min(size[0] / cw, size[1] / ch)
    inner = (min(size[0], max(1, round(cw * k))), min(size[1], max(1, round(ch * k))))
    if abs(inner[0] - size[0]) <= 2 and abs(inner[1] - size[1]) <= 2:
        inner = size
    return im.convert("RGB").resize(inner, Image.Resampling.LANCZOS)


def promise(im: Image.Image, inks: Inks) -> float:
    """How well a (small) picture will look in ink, 0 to 1. Three things tell, by a fit to 42 finished pictures ranked
    by eye: light (the panel's black is a dark grey), clear large shapes, and calm areas between them."""
    im = trimmed(im)
    im.thumbnail((200, 200))
    x = _axes(np.asarray(im.convert("RGB")), look(im).paper or (255, 255, 255))
    light = x[..., 0] if inks == Inks.SIX else x[..., 0] + 0.45 * x[..., 1] + 0.12 * x[..., 2]
    shapes = sum(np.abs(g).mean() for g in np.gradient(blur(light, 3)))
    calm = (np.hypot(*np.gradient(blur(light, 1))) < 0.006).mean()
    return float(np.clip(0.07 + 0.54 * light.mean() + 14.3 * shapes + 0.26 * calm, 0, 1))
