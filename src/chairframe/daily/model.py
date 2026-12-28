"""What is on a morning page, and the panels it is made for. Times are local, with their offset."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from PIL import Image

from ..weathercard import Weather

Language = Literal["nb", "en"]
Kind = Literal["title", "text", "small", "banner"]


class Inks(StrEnum):
    SIX = "six"  # black, white, red, yellow, blue, green (Spectra 6)
    BW = "bw"  # black and white
    GREY4 = "grey4"  # black, two greys, white


@dataclass(frozen=True, slots=True)
class Panel:
    width: int  # as the page is read: a landscape panel is wider than tall
    height: int
    inks: Inks = Inks.SIX
    ppi: int = 150

    @property
    def landscape(self) -> bool:
        return self.width > self.height


# The panels the page is checked on; others work when they are at least 400 pixels on the short side.
PANELS = {
    "bloomin8-13": Panel(1200, 1600, Inks.SIX, 150),
    "bloomin8-13-wide": Panel(1600, 1200, Inks.SIX, 150),
    "colour-7": Panel(800, 480, Inks.SIX, 127),
    "colour-7-tall": Panel(480, 800, Inks.SIX, 127),
    "trmnl": Panel(800, 480, Inks.BW, 125),
    "trmnl-tall": Panel(480, 800, Inks.BW, 125),
    "kindle": Panel(758, 1024, Inks.GREY4, 212),
}


@dataclass(frozen=True, slots=True)
class Plan:
    title: str
    start: datetime | None = None  # None: all day
    end: datetime | None = None
    place: str = ""
    who: str = ""  # the calendar's name, as a person knows it: "Emma"
    ink: str = "blue"  # the calendar's colour: red, blue, green or black


@dataclass(frozen=True, slots=True)
class Birthday:
    name: str
    day: date  # the next one
    age: int | None = None  # what they turn


@dataclass(frozen=True, slots=True)
class Special:
    """A special day (occasions.py): it takes over the front page."""

    name: str  # as people wrote it
    scene: str | None = None  # flags, birthday, advent, christmas, fireworks, or none
    age: int | None = None
    number: int | None = None  # which Sunday in Advent


@dataclass(frozen=True, slots=True)
class Photo:
    path: Path
    title: str = ""
    credit: str = ""


@dataclass(slots=True)
class Edition:
    """All that goes on one page. Every part can be missing, and the page is still whole."""

    day: date
    made: datetime
    language: Language = "nb"
    place: str = ""
    plans: list[Plan] = field(default_factory=list)  # today's: all-day ones first, then by start
    tomorrow: list[Plan] = field(default_factory=list)
    weather: Weather | None = None
    birthdays: list[Birthday] = field(default_factory=list)  # today and the next days, nearest first
    special: list[Special] = field(default_factory=list)
    photo: Photo | None = None
    trouble: list[str] = field(default_factory=list)  # for people: "Emma's calendar did not answer"


@dataclass(frozen=True, slots=True)
class Placed:
    """One line of type on the page, so a test can see that nothing is cut or lies over something else."""

    text: str  # as drawn
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 of the ink
    kind: Kind
    ink: str
    whole: str = ""  # the full text, when what is drawn was shortened with "…"


@dataclass(slots=True)
class Page:
    image: Image.Image  # RGB, only the panel's exact ink colours (ink.py)
    placed: list[Placed]
    picture: tuple[int, int, int, int] | None = None  # where the picture is: the only place with dots or lines
    left_out: int = 0  # plans that did not fit; the page says "and 4 more"
