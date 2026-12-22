"""The picture with the QR code for adding photos from a phone, in the frame's own shape.

card(url: str, size: tuple[int, int], album: str | None = None) -> bytes      a JPEG
    album: the one the photos go to, when the code is for one
"""

from __future__ import annotations

import io

import segno
from PIL import Image, ImageDraw

from .notecard import _font

BACK, INK, MUTED, WARM = (18, 22, 28), (255, 255, 255), (178, 187, 197), (245, 200, 120)
TITLE = "Legg til bilder"
LINES = ("Skann koden med kameraet på mobilen.", "Mobilen må være på samme wifi som rammen.")


def card(url: str, size: tuple[int, int], album: str | None = None) -> bytes:
    w, h = size
    im = Image.new("RGB", size, BACK)
    d = ImageDraw.Draw(im)
    side = round(min(w, h) * 0.62)
    small = min(w, h) // 1080 or 1
    title, text = _font(84 * small, True), _font(42 * small, False)
    if w > h:  # the code to the left, the text beside it
        left, top = round(w * 0.07), (h - side) // 2
        x, y, anchor = left + side + round(w * 0.05), h // 2 - 110 * small, "lm"
        room = w - x - round(w * 0.04)
        lines = [part for line in LINES for part in _halves(line)]
    else:
        left, top = (w - side) // 2, round(h * 0.22)
        x, y, anchor = w // 2, top + side + 150 * small, "mm"
        room = round(w * 0.9)
        lines = list(LINES)
    im.paste(_code(url, side), (left, top))
    d.text((x, y), TITLE, font=title, fill=INK, anchor=anchor)
    if album:
        y += 100 * small
        d.text((x, y), _cut(d, album, title, room), font=title, fill=WARM, anchor=anchor)
    for i, line in enumerate(lines):
        d.text((x, y + (100 + 58 * i) * small), line, font=text, fill=MUTED, anchor=anchor)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92, subsampling=0)
    return out.getvalue()


def _cut(d: ImageDraw.ImageDraw, text: str, font, room: int) -> str:
    if d.textlength(text, font=font) <= room:
        return text
    while text and d.textlength(text + "…", font=font) > room:
        text = text[:-1].rstrip()
    return text + "…"


def _halves(line: str) -> tuple[str, str]:
    """In two lines, cut at the space nearest the middle."""
    at = min((i for i, c in enumerate(line) if c == " "), key=lambda i: abs(i - len(line) / 2))
    return line[:at], line[at + 1 :]


def _code(url: str, side: int) -> Image.Image:
    """Whole pixels per module, so that its edges are sharp, on a white square of exactly this side."""
    qr = segno.make(url, error="m", micro=False)
    n = len(qr.matrix)
    scale = side // (n + 8)  # 4 modules of white around it, as the standard asks for
    im = Image.new("RGB", (side, side), "white")
    d, at = ImageDraw.Draw(im), (side - n * scale) // 2
    for r, row in enumerate(qr.matrix):
        for c, dark in enumerate(row):
            if dark:
                x, y = at + c * scale, at + r * scale
                d.rectangle([x, y, x + scale - 1, y + scale - 1], fill="black")
    return im
