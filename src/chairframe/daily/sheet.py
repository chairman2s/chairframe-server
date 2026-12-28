"""Pages that are not a morning page: the test sheet, which shows what a frame does with type, pure inks, fine lines
and a picture, and the notice on a screen that has nothing to show yet."""

from __future__ import annotations

from datetime import datetime
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import ink
from .model import Inks, Panel

_FONTS = Path(__file__).parent / "fonts"
SIZES = (12, 14, 16, 18, 20, 24, 28, 34, 42)
NEARLY = ((8, 8, 8), (247, 247, 247), (247, 8, 8), (247, 247, 8), (8, 8, 247), (8, 247, 8))


@cache
def _font(px: int, name: str = "Sans") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _FONTS / f"ChairFrame{name}.ttf"
    return ImageFont.truetype(str(path), px) if path.is_file() else ImageFont.load_default(px)


def _canvas(size: tuple[int, int]) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    im = Image.new("RGB", size, ink.WHITE)
    draw = ImageDraw.Draw(im)
    draw.fontmode = "1"  # no greys at the edges of letters
    return im, draw


def notice(panel: Panel, title: str, lines: list[str]) -> Image.Image:
    im, draw = _canvas((panel.width, panel.height))
    side = min(im.size)
    big, small = max(24, side // 14), max(16, side // 27)
    left, room = side // 12, im.width - side // 6
    rows = [(t, _font(big, "SansStrong"), big) for t in _wrap(title, _font(big, "SansStrong"), room)]
    rows += [(t, _font(small), small) for line in lines for t in _wrap(line, _font(small), room)]
    y = (im.height - sum(round(px * 1.45) for *_, px in rows)) // 2
    for text, font, px in rows:
        draw.text((left, y), text, ink.BLACK, font)
        y += round(px * 1.45)
    edge = side // 40
    border = (edge, edge, im.width - edge - 1, im.height - edge - 1)
    draw.rectangle(border, outline=ink.BLACK, width=max(2, side // 200))
    return im


def _wrap(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, room: int) -> list[str]:
    out, row = [], ""
    for word in text.split():
        longer = f"{row} {word}".strip()
        if row and font.getlength(longer) > room:
            out.append(row)
            row = word
        else:
            row = longer
    return [*out, row]


def test_sheet(panel: Panel, how: str, now: datetime, picture: Path | None, exact: bool, kind: str = "") -> Image.Image:
    """`kind` and `how`: how it is sent, printed on it. `exact`: the frame gets the inks themselves, so everything is
    in inks; otherwise it makes dots of its own, and the picture is there in full colour too."""
    im, draw = _canvas((panel.width, panel.height))
    m = min(im.size) // 30
    head = max(18, min(im.size) // 34)
    draw.text((m, m), f"Test sheet {kind}".strip(), ink.BLACK, _font(head, "SansStrong"))
    small = _font(max(12, head * 6 // 10))
    draw.text((m, m + head * 5 // 4), f"{how}  {panel.width}×{panel.height}  {now:%Y-%m-%d %H:%M}", ink.BLACK, small)
    top = m + head * 9 // 4
    draw.line((m, top, im.width - m, top), ink.BLACK, 2)
    top += m // 2
    if panel.landscape:
        half = im.width // 2
        _type(draw, (m, top, half - m // 2, im.height - m), panel)
        _rest(im, draw, (half + m // 2, top, im.width - m, im.height - m), panel, picture, exact)
    else:
        middle = top + (im.height - top) * 47 // 100
        _type(draw, (m, top, im.width - m, middle), panel)
        _rest(im, draw, (m, middle + m // 2, im.width - m, im.height - m), panel, picture, exact)
    return im


def _colours(inks: Inks) -> list[ink.RGB]:
    return [ink.NAMES[n] for n in ink.OF[inks]]


def _type(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], panel: Panel) -> None:
    """The same words smaller and smaller, then in each ink on white, and white on each ink."""
    x0, y, x1, y1 = box
    on_ink = max(20, min(panel.width, panel.height) // 40)
    rows = [c for c in _colours(panel.inks) if c != ink.WHITE]
    floor = y1 - round(on_ink * 1.6) * -(-len(rows) // 2)
    for px in reversed(SIZES):
        if y + px * 13 // 10 > floor:
            continue
        for face in ("Serif", "Sans"):
            x = x0 if face == "Serif" else (x0 + x1) // 2
            mm = px / panel.ppi * 25.4
            text = f"{px} px  Blåbær 07:45 æøå" if face == "Serif" else f"{mm:.1f} mm  Tannlege 13:30"
            while text and draw.textlength(text, _font(px, face)) > (x1 - x0) // 2 - 6:
                text = text[:-1]
            draw.text((x, y), text, ink.BLACK, _font(px, face))
        y += px * 13 // 10
    y, half, high = floor, (x1 - x0) // 2, round(on_ink * 1.6)
    for n, c in enumerate(rows):
        x, row = x0 + (n % 2) * half, y + (n // 2) * high
        draw.text((x, row + on_ink // 5), "Aa 123", c, _font(on_ink, "SansStrong"))
        patch = (x + half // 2, row, x + half - 6, row + high - 4)
        draw.rectangle(patch, c)
        on = ink.BLACK if c in (ink.YELLOW, ink.GREEN, ink.LIGHT) else ink.WHITE
        draw.text((patch[0] + 6, row + on_ink // 5), "Aa 123", on, _font(on_ink, "SansStrong"))


def _rest(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    panel: Panel,
    picture: Path | None,
    exact: bool,
) -> None:
    x0, y, x1, y1 = box
    wide, small = x1 - x0, max(12, min(panel.width, panel.height) // 60)
    font, high = _font(small), (y1 - y) // 9

    def label(text: str, x: int, at: int) -> None:
        draw.text((x, at), text, ink.BLACK, font)

    label("1  Pure inks: each should be even, without dots", x0, y)
    y += small * 14 // 10
    colours = _colours(panel.inks)
    each = wide // len(colours)
    for n, c in enumerate(colours):
        draw.rectangle((x0 + n * each, y, x0 + (n + 1) * each - 5, y + high), c, ink.BLACK)
    y += high + small // 2
    if not exact:
        label("2  Nearly those inks: are there dots?", x0, y)
        y += small * 14 // 10
        for n, c in enumerate(NEARLY):
            draw.rectangle((x0 + n * (wide // 6), y, x0 + (n + 1) * (wide // 6) - 5, y + high * 2 // 3), c)
        y += high * 2 // 3 + small // 2
    label("3  Lines and squares of 1, 2 and 3 pixels", x0, y)
    y += small * 14 // 10
    each, deep = wide // 6, high * 2 // 3
    for n in range(3):
        px = n + 1
        for x in range(0, each - 6, 2 * px):
            draw.rectangle((x0 + n * each + x, y, x0 + n * each + x + px - 1, y + deep), ink.BLACK)
        tile = Image.new("1", (each - 6, deep), 1)
        dots = tile.load()
        for v in range(deep):
            for u in range(each - 6):
                dots[u, v] = (u // px + v // px) % 2
        im.paste(tile.convert("RGB"), (x0 + (n + 3) * each, y))
    y += deep + small // 2
    if picture is None:
        return
    from .art import photo

    half = (wide - 8) // 2 if not exact else wide
    y += small * 14 // 10
    size = (half, y1 - y)
    label("4  A picture, dots made by the server", x0, y - small * 14 // 10)
    im.paste(photo(picture, size, panel.inks, panel.ppi), (x0, y))
    if not exact:
        label("5  The same, dots made by the frame", x0 + half + 8, y - small * 14 // 10)
        with Image.open(picture) as src:
            im.paste(ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), size), (x0 + half + 8, y))
