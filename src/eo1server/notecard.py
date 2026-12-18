"""The picture the frame shows for a notification: the art on screen, with a dark band over its bottom third that
holds the title and the message.

    card(art: Path | None, title: str, message: str, picture: bytes | None = None) -> bytes
        a 1080×1920 JPEG, upright. With a picture (a doorbell snapshot) that is shown instead of the art, fitted
        the same way; the band is drawn only when there is a title or a message.

    fitted(picture: bytes, size: tuple[int, int]) -> bytes
        Only the picture, as a JPEG of that size: for the player page, which draws the text itself.
"""

from __future__ import annotations

import io
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .render import H, W

MARGIN = 72
BAND = H // 3
TITLE_PX, MESSAGE_PX = 66, 48
LINE = 1.28  # line height, times the font size

# DejaVu in the Docker image (fonts-dejavu-core); Noto on many desktops; Pillow's own font as the last resort
_FONTS = {
    True: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    ],
    False: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
    ],
}


@cache
def _font(size: int, bold: bool) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONTS[bold]:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _background(art: Path | bytes | None, size: tuple[int, int] = (W, H)) -> Image.Image:
    """The art (or a notification's picture) as the frame shows it: fitted, with its edges filled by a blurred,
    darker copy of itself."""
    w, h = size
    canvas = Image.new("RGB", size, (0, 0, 0))
    if art is None:
        return canvas
    try:
        with Image.open(io.BytesIO(art) if isinstance(art, bytes) else art) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return canvas
    scale = max(w / im.width, h / im.height)
    fill = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.BILINEAR)
    fill = fill.crop(
        ((fill.width - w) // 2, (fill.height - h) // 2, (fill.width - w) // 2 + w, (fill.height - h) // 2 + h)
    )
    canvas = Image.blend(fill.filter(ImageFilter.GaussianBlur(40)), canvas, 0.45)
    fit = min(w / im.width, h / im.height)
    pic = im.resize((max(1, round(im.width * fit)), max(1, round(im.height * fit))), Image.Resampling.LANCZOS)
    canvas.paste(pic, ((w - pic.width) // 2, (h - pic.height) // 2))
    return canvas


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int, max_lines: int) -> list[str]:
    """Words onto lines no wider than `width`; a word too long for a line is cut; the last line ends in … when
    the text does not fit."""
    lines: list[str] = []
    for para in text.splitlines() or [""]:
        line = ""
        for word in para.split():
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width:
                line = trial
                continue
            if line:
                lines.append(line)
            while draw.textlength(word, font=font) > width:  # one very long word (a URL)
                cut = len(word)
                while cut > 1 and draw.textlength(word[:cut], font=font) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1].rstrip()
        lines = [*lines[: max_lines - 1], last + "…"]
    return lines


def card(art: Path | None, title: str, message: str, picture: bytes | None = None) -> bytes:
    im = _background(picture if picture is not None else art)
    if not (title.strip() or message.strip()):
        return _jpeg(im)
    band = Image.new("L", (W, BAND), 0)
    shade = ImageDraw.Draw(band)
    fade = 90  # the band's top edge fades in, so it sits on the art instead of cutting it
    for y in range(BAND):
        shade.line([(0, y), (W, y)], fill=min(200, round(200 * y / fade)) if y < fade else 200)
    im.paste((8, 10, 12), (0, H - BAND), band)

    draw = ImageDraw.Draw(im)
    tf, mf = _font(TITLE_PX, True), _font(MESSAGE_PX, False)
    width = W - 2 * MARGIN
    room = BAND - fade // 2 - MARGIN  # height for text, below the fade and above the bottom margin
    t_lines = _wrap(draw, title, tf, width, 2) if title.strip() else []
    t_height = round(len(t_lines) * TITLE_PX * LINE) + (24 if t_lines else 0)
    m_lines = _wrap(draw, message, mf, width, max(1, int((room - t_height) // (MESSAGE_PX * LINE))))
    y = H - BAND + fade // 2 + 10
    for line in t_lines:
        draw.text((MARGIN, y), line, font=tf, fill=(255, 255, 255))
        y += round(TITLE_PX * LINE)
    if t_lines:
        y += 24
    for line in m_lines:
        draw.text((MARGIN, y), line, font=mf, fill=(222, 226, 230))
        y += round(MESSAGE_PX * LINE)
    return _jpeg(im)


def fitted(picture: bytes, size: tuple[int, int]) -> bytes:
    return _jpeg(_background(picture, size))


def _jpeg(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90, subsampling=0)
    return out.getvalue()
