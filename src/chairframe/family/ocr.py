"""Reads the text in a photo of a school note: picture → lines of text, with where they are and how clear they were.

The photo is straightened and evened out first, since a note photographed at the kitchen table is a little crooked and
half in shadow, and then given to the `tesseract` program on this machine. Nothing is kept.
"""

import contextlib
import io
import itertools
import math
import os
import re
import shutil
import statistics
import subprocess
import threading
import time

import numpy as np
from PIL import Image, ImageFilter, ImageOps

MAX_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 60_000_000  # a 48 megapixel phone fits; a decompression bomb does not
MIN_SIDE = 40
LONG_SIDE = 2800
"""Pixels along the page: about 240 dpi for A4. More is slower and reads no better."""
TEXT_HEIGHT = 24
"""The height of small letters (x-height) that Tesseract reads best is some 20–30 pixels."""
TIMEOUT = 60.0
EXTRA = 8.0
"""Seconds for each further look at an unclear photo; the first may take what is left of TIMEOUT on a busy machine."""
ENOUGH = 14.0
"""After this many seconds no further look is begun."""
WAIT = 60.0
FORMATS = ("JPEG", "PNG", "WEBP", "HEIF", "MPO")

_one_at_a_time = threading.Lock()


class ReadError(Exception):
    """The note could not be read. The message can be shown to the person."""


class NotInstalled(ReadError):
    """There is no `tesseract` on this machine."""


class BadPicture(ReadError):
    """Not a picture, or one too large or too small."""


class Unreadable(BadPicture):
    """A picture, but no words could be made out in it."""


class Busy(ReadError):
    """Other notes are being read, or this one took too long."""


FLATTER = {
    "nb": "Fant ingen tekst det går an å lese. Legg lappen flatt i godt lys, og ta et skarpt bilde rett ovenfra.",
    "en": "No text could be read. Lay the note flat in good light, and take a sharp photo from straight above.",
}
UNCLEAR = {
    "nb": "Bildet er utydelig, og noe av teksten kan mangle. Et flatere og skarpere bilde gir flere datoer.",
    "en": "The photo is not clear, and some of the text may be missing. A flatter, sharper photo gives more dates.",
}


def available() -> bool:
    return shutil.which("tesseract") is not None


def read(jpeg: bytes, lang: str = "") -> dict:
    """The text in a photo.

    → {"text": "…", "lines": [{"text", "x", "y", "w", "h", "conf", "digits", "n", "cells"}]}: the box as parts (0–1) of
    the upright photo's width and height, `conf` 0–100, `digits` the same for the least clear number on the
    line (-1: no number), and `n` the line's place in `text`, which also has empty lines between paragraphs.
    `cells` are the parts of the line that stand apart, as in a table: [place in "text", left, right,
    middle from the top], all as parts of the width of the levelled page.
    A photo that was hard to read also has "warning", a sentence for the person. None read at all raises `Unreadable`.
    """
    if not available():
        raise NotInstalled("Reading photos needs the program tesseract, which is not installed on the server.")
    picture = decode(jpeg)
    if not _one_at_a_time.acquire(timeout=WAIT):
        raise Busy("Another note is being read. Try again in a minute.")
    try:
        found = _read(picture, languages(lang), time.monotonic() + TIMEOUT)
    finally:
        _one_at_a_time.release()
    say = lang if lang in FLATTER else "en"
    clear = [n for n in found["lines"] if n["conf"] >= 60]
    if not clear:
        raise Unreadable(FLATTER[say])
    if statistics.fmean(n["conf"] for n in found["lines"]) < 80:
        found["warning"] = UNCLEAR[say]
    return found


# --- the picture --------------------------------------------------------------------------------------------------


def decode(data: bytes) -> Image.Image:
    """The photo, upright and grey, no larger than needed."""
    if len(data) > MAX_BYTES:
        raise BadPicture("The photo is too large.")
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as im:
            if im.width * im.height > MAX_PIXELS:
                raise BadPicture("The photo is too large.")
            if min(im.size) < MIN_SIDE:
                raise BadPicture("The photo is too small.")
            im.draft("L", (LONG_SIDE, LONG_SIDE))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P", "PA"):
                im = im.convert("RGBA")
                paper = Image.new("RGBA", im.size, "white")
                im = Image.alpha_composite(paper, im)
            im = im.convert("L")
    except BadPicture:
        raise
    except Image.DecompressionBombError as e:
        raise BadPicture("The photo is too large.") from e
    except Exception as e:  # Pillow raises many kinds for a broken file
        raise BadPicture("This is not a picture that can be read.") from e
    if max(im.size) > LONG_SIDE:
        im.thumbnail((LONG_SIDE, LONG_SIDE), Image.Resampling.LANCZOS)
    return im


def grain(im: Image.Image) -> float:
    """How noisy the smooth parts of the picture are, in steps of grey."""
    middle = im.crop((im.width // 4, im.height // 4, im.width * 3 // 4, im.height * 3 // 4))
    pixels = np.asarray(middle, dtype=np.float32)
    if min(pixels.shape) < 3:
        return 0.0
    across = pixels[:, 1:-1] - (pixels[:, :-2] + pixels[:, 2:]) / 2
    return float(np.median(np.abs(across)))


def even_light(im: Image.Image) -> Image.Image:
    """Paper made white everywhere: the picture divided by the light that falls on it."""
    if grain(im) > 2:  # Tesseract takes three times as long over a grainy photo, and finds letters in the grain
        im = im.filter(ImageFilter.MedianFilter(3))
    small = im.resize((max(8, im.width // 8), max(8, im.height // 8)), Image.Resampling.BOX)
    # the brightest near each spot is the paper between the letters
    for smooth in (ImageFilter.MaxFilter(9), ImageFilter.MedianFilter(9), ImageFilter.GaussianBlur(6)):
        small = small.filter(smooth)
    light = np.asarray(small.resize(im.size, Image.Resampling.BICUBIC), dtype=np.float32)
    flat = np.asarray(im, dtype=np.float32) / np.maximum(light, 24)
    ink = float(np.percentile(flat, 1))
    flat = (flat - ink) / max(0.15, 0.97 - ink)
    return Image.fromarray((np.clip(flat, 0, 1) * 255).astype(np.uint8))


def creased_light(im: Image.Image) -> Image.Image:
    """The same for creased paper, where the light changes within a word: only thin strokes stay dark."""
    im = im.filter(ImageFilter.MedianFilter(3))
    small = im.resize((max(8, im.width // 3), max(8, im.height // 3)), Image.Resampling.BOX)
    for smooth in (ImageFilter.MaxFilter(15), ImageFilter.MinFilter(15), ImageFilter.GaussianBlur(3)):
        small = small.filter(smooth)
    light = np.asarray(small.resize(im.size, Image.Resampling.BICUBIC), dtype=np.float32)
    flat = (np.asarray(im, dtype=np.float32) / np.maximum(light, 16) - 0.35) / 0.55
    return Image.fromarray((np.clip(flat, 0, 1) * 255).astype(np.uint8))


def _rows(dark: np.ndarray) -> float:
    """How sharply rows of text and the space between them differ: greatest when the lines are level."""
    rows = dark.sum(axis=1)
    return float(((rows[1:] - rows[:-1]) ** 2).sum())


def skew(im: Image.Image, most: float = 15.0) -> float:
    """The degrees to turn the picture for its lines to be level."""
    small = im.copy()
    small.thumbnail((900, 900), Image.Resampling.BOX)
    ink = ImageOps.invert(small)
    # the rim of the photo is often the table
    ink = ink.crop((ink.width // 20, ink.height // 20, ink.width - ink.width // 20, ink.height - ink.height // 20))

    def score(angle: float) -> float:
        turned = ink.rotate(angle, Image.Resampling.BILINEAR, fillcolor=0) if angle else ink
        return _rows(np.asarray(turned, dtype=np.float32))

    best, step = 0.0, 1.0
    level = score(0.0)
    top = level
    for angle in np.arange(-most, most + step, step):
        s = score(float(angle))
        if s > top:
            best, top = float(angle), s
    for step in (0.5, 0.25, 0.1):
        for angle in (best - step, best + step):
            s = score(angle)
            if s > top:
                best, top = angle, s
    return best if abs(best) >= 0.2 and top > level * 1.03 else 0.0


def text_height(im: Image.Image) -> float | None:
    """The usual height of a line's small letters in pixels, for a picture with level lines."""
    ink = 255 - np.asarray(im, dtype=np.float32)
    ink[ink < 90] = 0
    heights: list[int] = []
    # in strips, since a slight tilt is enough to join the lines of a whole page
    for strip in np.array_split(ink, 5, axis=1):
        rows = strip.mean(axis=1)
        if rows.max() <= 2:
            continue
        on = rows > max(2.0, float(np.percentile(rows[rows > 1], 60)) if (rows > 1).any() else 2.0)
        edges = np.flatnonzero(np.diff(np.concatenate(([0], on.astype(np.int8), [0]))))
        heights += [int(b - a) for a, b in zip(edges[::2], edges[1::2], strict=True) if 4 <= b - a <= im.height / 8]
    return float(statistics.median(heights)) if len(heights) >= 3 else None


# --- Tesseract ----------------------------------------------------------------------------------------------------


def languages(lang: str) -> str:
    """Notes come in both languages, whichever the family's is, so both are used where both are installed."""
    want = ["eng", "nor"] if lang.lower().startswith("en") else ["nor", "eng"]
    try:
        done = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise NotInstalled("The program tesseract does not answer.") from e
    have = set((done.stdout + done.stderr).split())
    found = [x for x in want if x in have]
    if not found:
        raise NotInstalled("Tesseract has no Norwegian or English on this server.")
    return "+".join(found)


def _run(im: Image.Image, args: list[str], until: float) -> str:
    left = until - time.monotonic()
    if left < 1:
        raise Busy("The photo took too long to read. Take it closer, with only the note in it.")
    data = io.BytesIO()
    im.save(data, "PNG", compress_level=1, dpi=(300, 300))
    try:
        done = subprocess.run(
            [*(["nice", "-n", "10"] if shutil.which("nice") else []), "tesseract", "stdin", "stdout", *args],
            input=data.getvalue(),
            capture_output=True,
            timeout=left,
            check=False,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except FileNotFoundError as e:
        raise NotInstalled("Reading photos needs the program tesseract, which is not installed on the server.") from e
    except subprocess.TimeoutExpired as e:
        raise Busy("The photo took too long to read. Take it closer, with only the note in it.") from e
    if done.returncode != 0:
        raise ReadError("The photo could not be read.")
    return done.stdout.decode("utf-8", "replace")


def _words(tsv: str) -> list[dict]:
    words = []
    for row in tsv.splitlines()[1:]:
        cell = row.split("\t")
        text = cell[-1].strip()
        if len(cell) == 12 and cell[0] == "5" and text:
            x, y, w, h = map(int, cell[6:10])
            where = {"line": tuple(cell[2:5]), "x": x, "y": y, "w": w, "h": h}
            words.append({**where, "conf": float(cell[10]), "text": text})
    return words


def _clear(w: dict) -> bool:
    return w["conf"] >= 75 and sum(c.isalpha() for c in w["text"]) >= 3


def _quality(words: list[dict]) -> float:
    """How much was read clearly: letters weighted by how sure Tesseract was."""
    return sum(len(w["text"]) * max(0.0, w["conf"] - 40) for w in words if any(c.isalnum() for c in w["text"]))


def _sure(words: list[dict]) -> float:
    """0–100: a clear page gives 94 or more, and nothing at all gives 0."""
    seen = [w["conf"] for w in words if any(c.isalnum() for c in w["text"])]
    return statistics.fmean(seen) if len(seen) > 3 else 0.0


def _unread(im: Image.Image, words: list[dict]) -> float:
    """The part of the ink that no word covers. Creases can hide a whole column without a trace in the confidence."""
    ink = np.asarray(im.convert("L")) < 100
    # the rim is often the table
    ink[: im.height // 12] = ink[-(im.height // 12) :] = False
    ink[:, : im.width // 12] = ink[:, -(im.width // 12) :] = False
    total = int(ink.sum())
    if not total:
        return 0.0
    for w in words:
        ink[max(0, w["y"] - 6) : w["y"] + w["h"] + 6, max(0, w["x"] - 6) : w["x"] + w["w"] + 6] = False
    return float(ink.sum()) / total


def _month(words: list[dict]) -> bool:
    """A month drawn as a table: a good part of the numbers 1–31, and little else."""
    days = {w["text"].strip(".|") for w in words} & {str(n) for n in range(1, 32)}
    if sum(re.match(r"\d{1,2}[./]\d", w["text"]) is not None for w in words) > 2:
        return False  # a list of whole dates
    return len(days) >= 9 and sum(w["conf"] > 50 for w in words) < 5 * len(days)


def _read(picture: Image.Image, lang: str, until: float) -> dict:
    flat = even_light(picture)
    begun = time.monotonic()

    def attempt(
        im: Image.Image,
        layout: str = "4",
        creased: bool = False,
        limit: float = TIMEOUT,
        own_size: bool = False,
        most: float = 10e6,
    ) -> tuple[list[dict], float, float]:
        nonlocal unread
        angle = skew(im)
        if creased and abs(angle) < 2:  # bent lines have no common slope, and creases no letter height
            angle = 0.0
        level = im.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=255) if angle else im
        height = text_height(level) if not creased else TEXT_HEIGHT if max(im.size) > 1500 else TEXT_HEIGHT / 2
        if own_size:
            height = None
        scale = min(3.0, max(0.5, TEXT_HEIGHT / height)) if height else 1.0
        scale = min(scale, 4200 / max(level.size), max(1.0, math.sqrt(most / (level.width * level.height))))
        if abs(scale - 1) > 0.15:
            level = level.resize((round(level.width * scale), round(level.height * scale)), Image.Resampling.LANCZOS)
        else:
            scale = 1.0
        args = ["-l", lang, "--oem", "1", "--psm", layout, "-c", "preserve_interword_spaces=1", "tsv"]
        words = _words(_run(level, args, min(until, time.monotonic() + limit)))
        if not creased and not own_size:
            unread = _unread(level, words)
        return words, angle, scale

    def poor() -> bool:
        return _sure(words) < 90 or unread >= 0.2

    def spent() -> bool:
        return time.monotonic() - begun > ENOUGH

    def table() -> tuple | None:
        # the lines of a table hide its numbers from a reader that looks for lines of text; this one looks for words
        try:
            seen = attempt(flat.rotate(turned, expand=True), "11", limit=EXTRA, own_size=True)
        except ReadError:
            return None
        # it is also right when the height of the letters was misjudged, and the first look saw next to nothing
        clear = sum(_clear(w) for w in seen[0])
        return seen if _month(seen[0]) or clear > max(3, 2 * sum(_clear(w) for w in words)) else None

    turned, unread = 0, 0.0
    words, angle, scale = attempt(flat)
    better = table() if poor() else None
    if not better and sum(_clear(w) for w in words) < min(8, 0.3 * len(words) + 2):
        # taken from above, a phone does not always know which way is up
        for quarter in _turns(flat, until):
            if spent():
                break
            try:
                other = attempt(flat.rotate(quarter, expand=True), limit=EXTRA, most=5e6)
            except Busy:
                continue
            if _quality(other[0]) > 1.5 * _quality(words):
                (words, angle, scale), turned = other, quarter
                if _sure(words) < 90 and not spent():  # that was a quick look
                    with contextlib.suppress(Busy):
                        words, angle, scale = attempt(flat.rotate(quarter, expand=True), limit=2 * EXTRA)
                better = table() if poor() and not spent() else None
                break
    if better:
        words, angle, scale = better
    unclear = not better and poor()
    # creased or folded paper: another way to take the light away, and lines that need not be straight
    for layout in ("4", "11"):
        if not unclear or spent():  # better what there is than nothing at all
            break
        try:
            other = attempt(creased_light(picture.rotate(turned, expand=True)), layout, creased=True, limit=EXTRA)
        except ReadError:
            break
        if _quality(other[0]) > 1.05 * _quality(words):
            (words, angle, scale), unclear = other, _sure(other[0]) < 90
        elif _sure(words) >= 90:
            break  # what is left dark is no text
    upright = flat.rotate(turned, expand=True).size if turned else flat.size
    return _result(_lines(words), upright, angle, scale, turned)


def _turns(im: Image.Image, until: float) -> list[int]:
    """The quarter turns worth trying, the likeliest first (degrees counter-clockwise)."""
    try:
        said = _run(im, ["--psm", "0", "-l", "osd"], until)
    except ReadError:
        return [180, 90, 270]
    for line in said.splitlines():
        if line.startswith("Rotate:"):
            first = (360 - int(line.split(":")[1])) % 360
            return sorted((180, 90, 270), key=lambda q: q != first)
    return [180, 90, 270]


def _lines(words: list[dict]) -> list[list[dict]]:
    """Words → lines from the top. Cells of a table that were read as columns become rows again."""
    groups: dict[tuple, list[dict]] = {}
    for w in words:
        if w["conf"] < 15 or not any(c.isprintable() for c in w["text"]):
            continue
        groups.setdefault(w["line"], []).append(w)
    lines = []
    for group in groups.values():
        group.sort(key=lambda w: w["x"])
        text = "".join(w["text"] for w in group)
        letters = sum(c.isalnum() for c in text)
        if not letters or letters < len(text) * 0.4:
            continue
        # the table's edge, a drawing or a crease reads as noise
        if statistics.fmean(w["conf"] for w in group) < (30 if any(_clear(w) for w in group) else 55):
            continue
        lines.append(group)
    lines.sort(key=lambda g: statistics.median(w["y"] + w["h"] / 2 for w in g))
    rows: list[list[dict]] = []
    for line in lines:
        prev = rows[-1] if rows else None
        if prev and _same_row(prev, line):
            prev.extend(line)
            prev.sort(key=lambda w: w["x"])
        else:
            rows.append(line)
    return rows


def _box(line: list[dict]) -> tuple[int, int, int, int]:
    return (
        min(w["x"] for w in line),
        min(w["y"] for w in line),
        max(w["x"] + w["w"] for w in line),
        max(w["y"] + w["h"] for w in line),
    )


def _middle(w: dict) -> float:
    return w["y"] + w["h"] / 2


def _same_row(a: list[dict], b: list[dict]) -> bool:
    ax0, ay0, ax1, ay1 = _box(a)
    bx0, by0, bx1, by1 = _box(b)
    beside = ax1 <= bx0 or bx1 <= ax0
    shared = min(ay1, by1) - max(ay0, by0)
    # two columns of running text also lie side by side; the cells of a table are short
    return beside and shared > 0.6 * min(ay1 - ay0, by1 - by0) and min(len(a), len(b)) <= 5


def _result(lines: list[list[dict]], size: tuple[int, int], angle: float, scale: float, turned: int) -> dict:
    width, height = size
    level = _expanded(width, height, angle)
    out, text, bottom = [], [], None
    tall = statistics.median(_box(g)[3] - _box(g)[1] for g in lines) if lines else 0
    for group in lines:
        x0, y0, x1, y1 = _box(group)
        if bottom is not None and y0 - bottom > 0.9 * tall:
            text.append("")
        bottom = y1
        words = group[0]["text"]
        cells = [[0, x0, group[0]["x"] + group[0]["w"], _middle(group[0])]]
        for a, b in itertools.pairwise(group):
            gap = b["x"] - (a["x"] + a["w"])
            words += "   " if gap > 1.6 * tall else " "
            if gap > 1.6 * tall:
                cells.append([len(words), b["x"], 0, _middle(b)])
            cells[-1][2] = b["x"] + b["w"]
            words += b["text"]
        # the box in the photo as it was taken: turn the corners back
        corners = [_back(x / scale, y / scale, level, (width, height), angle) for x in (x0, x1) for y in (y0, y1)]
        corners = [_quarter(x / width, y / height, turned) for x, y in corners]
        left, right = min(c[0] for c in corners), max(c[0] for c in corners)
        top, low = min(c[1] for c in corners), max(c[1] for c in corners)
        left, top, right, low = (min(1.0, max(0.0, v)) for v in (left, top, right, low))
        numbers = [w["conf"] for w in group if any(c.isdigit() for c in w["text"])]
        out.append(
            {
                "text": words,
                "x": round(left, 4),
                "y": round(top, 4),
                "w": round(right - left, 4),
                "h": round(low - top, 4),
                "conf": round(statistics.fmean(w["conf"] for w in group)),
                "digits": round(min(numbers)) if numbers else -1,
                "n": len(text),
                "cells": [[at, *(round(v / scale / level[0], 4) for v in where)] for at, *where in cells],
            }
        )
        text.append(words)
    return {"text": "\n".join(text), "lines": out}


def _expanded(w: int, h: int, angle: float) -> tuple[float, float]:
    a = math.radians(angle)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    return w * c + h * s, w * s + h * c


def _back(x: float, y: float, level: tuple[float, float], size: tuple[int, int], angle: float) -> tuple[float, float]:
    """A point in the levelled picture → the same point before it was turned."""
    a = math.radians(angle)
    dx, dy = x - level[0] / 2, y - level[1] / 2
    return dx * math.cos(a) - dy * math.sin(a) + size[0] / 2, dx * math.sin(a) + dy * math.cos(a) + size[1] / 2


def _quarter(x: float, y: float, turned: int) -> tuple[float, float]:
    """A point (0–1) in the picture turned a quarter or more counter-clockwise → in the photo as it was sent."""
    return {0: (x, y), 90: (1 - y, x), 180: (1 - x, 1 - y), 270: (y, 1 - x)}[turned]
