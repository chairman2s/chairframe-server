"""The inks. A page is drawn in the exact colours below, one per ink, so the frame has nothing left to guess."""

from __future__ import annotations

import numpy as np
from PIL import Image

from .model import Inks

RGB = tuple[int, int, int]

BLACK: RGB = (0, 0, 0)
WHITE: RGB = (255, 255, 255)
RED: RGB = (255, 0, 0)
YELLOW: RGB = (255, 255, 0)
BLUE: RGB = (0, 0, 255)
GREEN: RGB = (0, 255, 0)
DARK: RGB = (85, 85, 85)
LIGHT: RGB = (170, 170, 170)

NAMES: dict[str, RGB] = {
    "black": BLACK,
    "white": WHITE,
    "red": RED,
    "yellow": YELLOW,
    "blue": BLUE,
    "green": GREEN,
    "dark": DARK,
    "light": LIGHT,
}
OF: dict[Inks, tuple[str, ...]] = {
    Inks.SIX: ("black", "white", "red", "yellow", "blue", "green"),
    Inks.BW: ("black", "white"),
    Inks.GREY4: ("black", "dark", "light", "white"),
}

# How the inks look on a real 13.3" Spectra 6 panel (docs.paperlesspaper.de/panels/dke-13-3-inch); greys are guesses.
# For previews and for choosing dots, never for what is sent to a frame.
REAL: dict[str, RGB] = {
    "black": (33, 42, 57),
    "white": (192, 192, 197),
    "red": (163, 33, 44),
    "yellow": (207, 191, 33),
    "blue": (7, 87, 173),
    "green": (78, 107, 88),
    "dark": (85, 90, 98),
    "light": (140, 143, 149),
}


def only_inks(im: Image.Image, inks: Inks) -> bool:
    """Whether every pixel is exactly one of the panel's inks."""
    a = np.asarray(im.convert("RGB")).reshape(-1, 3)
    code = a[:, 0].astype(np.uint32) << 16 | a[:, 1].astype(np.uint32) << 8 | a[:, 2]
    allowed = [r << 16 | g << 8 | b for r, g, b in (NAMES[n] for n in OF[inks])]
    return bool(np.isin(code, allowed).all())


def nearest(im: Image.Image, inks: Inks) -> Image.Image:
    """Every pixel as the nearest ink, without dots."""
    a = np.asarray(im.convert("RGB")).astype(np.int32)
    palette = np.array([NAMES[n] for n in OF[inks]], np.int32)
    d = ((a[:, :, None, :] - palette[None, None]) ** 2).sum(-1)
    return Image.fromarray(palette[d.argmin(-1)].astype(np.uint8), "RGB")


def as_seen(im: Image.Image) -> Image.Image:
    """A page in exact inks, in the colours of a real panel: for previews."""
    a = np.asarray(im.convert("RGB"))
    out = a.copy()
    for name, rgb in NAMES.items():
        out[(a == np.array(rgb, np.uint8)).all(-1)] = REAL[name]
    return Image.fromarray(out, "RGB")
