"""The morning page: an Edition set in type for one exact panel, like a small newspaper.

    render(edition, panel) -> Page

Each kind of panel has its own layout (the _LAYOUTS at the end), made from the same parts: the plans, the weather,
tomorrow, birthdays, the Moon. A part is a Block: it knows its height before it is drawn, so a layout first finds out
what fits, then gives the picture the room that is left. Type is solid ink without grey edges; only a panel with greys
has them. Every line goes through Sheet.write, which records where its ink is.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from ..weathercard import CONDITIONS
from . import art, dots, ink, words
from .model import Birthday, Edition, Inks, Kind, Page, Panel, Placed, Plan, Special

log = logging.getLogger(__name__)

HEAD, SERIF, SANS, STRONG = "Headline", "Serif", "Sans", "SansStrong"
_FONTS = Path(__file__).parent / "fonts"
# Millimetres on the glass, whatever the panel's size: capitals to be read across a room, and an x to be read at 60 cm.
CAPS, CAPS_LARGE = 10.5, 14.0  # the largest line, on panels under and from LARGE inches
KEPT, KEPT_UPRIGHT = 0.46, 0.56  # so much of a photo must be left when it is cropped to its place
LARGE = 12.5
TITLES, TEXT, FINE = 2.1, 1.75, 1.4  # titles on a day with few plans; all that people need; the small print
_X = {HEAD: 0.47, SERIF: 0.5, SANS: 0.5, STRONG: 0.5}  # the height of an x and of a capital, as parts of the type size
_CAP = 0.66
_LINE, _BASE = 1.24, 0.96  # a line's height and its baseline, as parts of the type size: Å never touches a g above

# ---- type ----


@lru_cache(maxsize=256)
def _font(face: str, px: int) -> ImageFont.FreeTypeFont:
    # The basic layout puts every letter on a whole pixel, which keeps small type even, and is the same everywhere.
    return ImageFont.truetype(str(_FONTS / f"ChairFrame{face}.ttf"), px, layout_engine=ImageFont.Layout.BASIC)


@lru_cache(maxsize=8)
def _missing(face: str) -> tuple[tuple[int, int], bytes]:
    m = _font(face, 40).getmask("\U0010fffd")
    return m.size, bytes(m)


@lru_cache(maxsize=4096)
def _has(face: str, c: str) -> bool:
    if c == " ":
        return True
    m = _font(face, 40).getmask(c)
    return (m.size, bytes(m)) != _missing(face)


_SWAP = {"\u2011": "-", "\u2010": "-", "\u2015": "–", "\u00ad": "", "\u2043": "-", "\u25cf": "•", "\u2715": "×"}


@lru_cache(maxsize=2048)
def _clean(text: str, face: str) -> tuple[str, str]:
    """The text in letters the typeface has, and the typeface for it: Headline has no Cyrillic, the others no Sami ŋ.
    Emoji and other signs without a letter form are dropped, never drawn as a box."""
    text = unicodedata.normalize("NFC", text)
    text = "".join(_SWAP.get(c, " " if c.isspace() else c) for c in text)
    text = "".join(c for c in text if c == " " or unicodedata.category(c)[0] not in "CZ")
    face = min((face, SERIF, HEAD), key=lambda f: sum(c.isalpha() and not _has(f, c) for c in text))
    out, dropped = [], False
    for c in text:
        if _has(face, c):
            out.append(c)
            continue
        simple = "".join(p for p in unicodedata.normalize("NFKD", c) if not unicodedata.combining(p) and _has(face, p))
        out.append(simple)
        dropped = dropped or not simple
    text = "".join(out)
    if dropped:
        text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
        text = re.sub(r"\s+([,.;:!?)])", r"\1", text).strip(" -–·,:;/")
    text = re.sub(r"\s+", " ", text).strip()
    return (text if any(c.isalnum() for c in text) else ""), face


@lru_cache(maxsize=4096)
def _over(c: str, face: str, px: int) -> float:
    """How far a letter's ink can reach past its own width."""
    f = _font(face, px)
    return max(0, *(f.getbbox(c, m)[2] - f.getlength(c, m) for m in ("1", "L")))


@lru_cache(maxsize=8192)
def _wide(text: str, face: str, px: int) -> int:
    """How wide the text can be: letters are a little wider or narrower without grey edges (mode 1) than with them."""
    if not text:
        return 0
    f = _font(face, px)
    return math.ceil(max(f.getlength(text, "1"), f.getlength(text, "L")) + _over(text[-1], face, px))


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    face: str
    px: int
    whole: str = ""

    @property
    def width(self) -> int:
        return _wide(self.text, self.face, self.px)


def _high(px: int) -> int:
    return round(px * _LINE)


# Second parts of long Norwegian words: the best places to divide them ("foreldre-samtale").
_PARTS = ("avslutning", "forberedelse", "undersøkelse", "konferanse", "forestilling", "konsultasjon", "behandling",
          "generalforsamling", "forsamling", "samtale", "innsamling", "samling", "trening", "øvelse", "øving", "møte",
          "skole", "barnehage", "kontroll", "time", "besøk", "middag", "lunsj", "frokost", "konsert", "turnering",
          "kamp", "stevne", "dugnad", "bursdag", "selskap", "feiring", "fest", "gruppe", "kommunal", "kommune",
          "arbeid", "prøve", "eksamen", "undervisning", "oppgave", "levering", "henting", "reise", "tur", "utvalg",
          "styre", "tannlege", "lege", "vakt", "permisjon", "ferie", "dag", "kveld", "morgen", "plan", "program",
          "senter", "organisasjon", "kontor", "kurs", "service", "sending", "tømming", "vask", "reparasjon",
          "assistent", "assistanse", "ordning", "tjeneste", "hjelp", "bygg", "hall", "bane", "park", "plass",
          "rettighet", "tilskudd", "trafikk", "ansvarlig", "utdanning", "opplæring")  # fmt: skip
_VOWELS = "aeiouyæøåéèêóòôäöüAEIOUYÆØÅÄÖÜ"


def _divide(word: str, most: int) -> int:
    """Where to divide a long word so that at most this many letters come first."""
    least = max(3, most // 2)
    low = word.lower()
    for i in range(most, max(3, most // 3) - 1, -1):
        if len(word) - i >= 3 and low.startswith(_PARTS, i) and low[i - 1].isalpha():
            return i
    for i in range(most, least - 1, -1):  # between two syllables: a consonant and a vowel come next
        rest = word[i : i + 2]
        good = len(word) - i >= 3 and len(rest) == 2 and rest[0] not in _VOWELS and rest[1] in _VOWELS
        if good and word[i - 1].isalpha() and rest.isalpha():
            return i
    return max(1, most)


@lru_cache(4096)
def _longest(text: str, face: str, px: int, width: int, tail: str = "") -> int:
    """How many letters fit in this width, with the tail after them."""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _wide(text[:mid] + tail, face, px) <= width:
            lo = mid
        else:
            hi = mid - 1
    return lo


_SMALL_WORDS = {"og", "på", "i", "til", "med", "for", "av", "en", "et", "ei", "den", "det", "hos", "fra", "om", "ved",
                "and", "at", "to", "with", "the", "a", "of", "in", "on", "from", "by", "&", "–", "-", "·"}  # fmt: skip


def _shorten(text: str, face: str, px: int, width: int) -> str:
    """The start of the text with "…": after a whole word when that keeps most of it, never after "and" or "with"."""
    n = _longest(text, face, px, width, "…")
    if n >= len(text) and _wide(text + "…", face, px) <= width:
        return text + "…"
    cut = text[:n]
    space = cut.rfind(" ") if n < len(text) and text[n] != " " else len(cut)
    if space >= max(3, n * 0.5):
        parts = cut[:space].split()
        while len(parts) > 1 and parts[-1].lower() in _SMALL_WORDS:
            parts.pop()
        cut = " ".join(parts) if len(" ".join(parts)) >= n * 0.45 or n - space < 3 else cut
    return cut.rstrip(" ,.;:-–·/(") + "…"


_TOGETHER = re.compile(  # never divided between two lines: "and 2 more", "1 May", "22 Mar"
    r"\b(?:(?:og|and) \d+ (?:til|more)|\d+\.? (?:"
    + "|".join(n for ms in words.MONTHS.values() for m in ms for n in (m, m[:3]))
    + r"))\b"
)


def _wrap(raw: str, face: str, px: int, width: int, lines: int = 1, default: str = "") -> list[Line]:
    """The text on at most this many lines. The last one is shortened when there is more (and then has the whole)."""
    return list(_wrapped(raw, face, px, width, lines, default))


@lru_cache(maxsize=8192)
def _wrapped(raw: str, face: str, px: int, width: int, lines: int, default: str) -> Sequence[Line]:
    text, face = _clean(raw, face)
    if not text:
        if not default:
            return []
        text, face = _clean(default, face)
    out: list[str] = []
    rest = text
    while rest and len(out) < lines:
        if _wide(rest, face, px) <= width:
            out.append(rest)
            rest = ""
            break
        if len(out) == lines - 1:
            break
        n = _longest(rest, face, px, width)
        at = rest.rfind(" ", 1, n + 1)
        at = next((m.start() - 1 for m in _TOGETHER.finditer(rest) if 1 < m.start() < at < m.end()), at)
        first = rest.split(" ", 1)[0]
        nxt = rest[at + 1 :].split(" ", 1)[0] if at > 0 else ""
        if at > 0 and (_wide(nxt, face, px) <= width or _wide(rest[:at], face, px) > width * 0.6):
            out.append(rest[:at])
            rest = rest[at + 1 :]
            continue
        start = 0 if at <= 0 else at + 1  # divide a word that is wider than the column
        long = first if at <= 0 else nxt
        room = _longest(long, face, px, width - (_wide(rest[:start], face, px) if start else 0), "-")
        marks = [i + 1 for i, c in enumerate(long[: room + 1]) if c in "-/_@" and 2 <= i < room]
        if marks:
            cut, sign = marks[-1], ""
        elif room >= 3:
            cut = _divide(long, min(room, len(long) - 1))
            sign = "-" if long[cut - 1].isalpha() and long[cut].isalpha() else ""
        else:
            cut, sign = max(1, room), ""
        out.append(rest[: start + cut] + sign)
        rest = rest[start + cut :]
    whole = ""
    if rest:
        out.append(_shorten(rest, face, px, width))
        whole = text
    return [Line(t, face, px, whole if i == len(out) - 1 else "") for i, t in enumerate(out)]


def _balance(raw: str, face: str, px: int, width: int, lines: int, default: str = "") -> list[Line]:
    """Wrapped, with lines about as long as each other: for headlines."""
    full = _wrap(raw, face, px, width, lines, default)
    if len(full) < 2 or full[-1].whole or any(x.text.endswith("-") for x in full):
        return full
    lo, hi = width // 2, width
    while hi - lo > max(4, px // 6):
        mid = (lo + hi) // 2
        trial = _wrap(raw, face, px, mid, lines, default)
        if len(trial) == len(full) and not trial[-1].whole and not any(x.text.endswith("-") for x in trial):
            hi = mid
        else:
            lo = mid
    return _wrap(raw, face, px, hi, lines, default)


def _biggest(raw: str, face: str, sizes: Sequence[int], width: int, lines: int, default: str = "") -> list[Line]:
    """In the largest of the sizes that shows all of it without dividing words; otherwise the smallest."""
    for px in sizes:
        got = _balance(raw, face, px, width, lines, default)
        if got and not got[-1].whole and not any(x.text.endswith("-") for x in got[:-1]):
            return got
    return _balance(raw, face, sizes[-1], width, lines, default)


def _lead(raw: str, face: str, sizes: Sequence[int], width: int, lines: int, default: str = "") -> list[Line]:
    """The size at which a headline breaks best: large, but rather a little smaller than on one more line. When no
    size shows all of it, the smallest shows the most."""
    tries = [_balance(raw, face, px, width, lines, default) for px in sizes]
    whole = [t for t in tries if not t[-1].whole and not any(x.text.endswith("-") for x in t[:-1])]
    whole = [t for t in whole if len(t) < 2 or not t[-1].text.startswith("×")] or whole
    if whole:
        return max(whole, key=lambda t: t[0].px * (1 - 0.18 * (len(t) - 1)))
    return tries[-1]


# ---- the sheet ----


class Sheet:
    """The page while it is made."""

    def __init__(self, edition: Edition, panel: Panel) -> None:
        weather = words.settled(edition.weather, edition.day) if edition.weather else None
        self.e, self.panel = replace(edition, weather=weather), panel
        self.w, self.h = panel.width, panel.height
        self.lang = edition.language
        self.im = Image.new("RGB", (self.w, self.h), ink.WHITE)
        self.d = ImageDraw.Draw(self.im)
        self.placed: list[Placed] = []
        self.type: list[tuple[Image.Image, int, int, str]] = []  # goes on last, over everything else
        self.e.plans, self.count, self.stands = _gathered(edition.plans)
        self.e.tomorrow, _, more = _gathered(edition.tomorrow)
        self.stands_next = more
        self.picture: tuple[int, int, int, int] | None = None
        self.left_out = 0
        self.birthdays_told = not _coming(self)
        self.must_tell = False  # the birthdays did not fit in the usual place: they go with what is missing

    @property
    def colour(self) -> bool:
        return self.panel.inks == Inks.SIX

    def u(self, v: float) -> int:
        """Pixels for a fifth of a millimetre: about one pixel on a panel of 7 inches."""
        return round(v * self.panel.ppi / 127)

    def x(self, mm: float, face: str = SANS) -> int:
        """The type size at which an x is this high, and a little more; whole pixels never make it less."""
        px = round(mm * 1.025 * self.panel.ppi / 25.4 / _X[face] + 0.02)
        while _rise(Line("x", face, px)) * 25.4 / self.panel.ppi < mm:
            px += 1
        return px

    def caps(self, mm: float) -> int:
        """The size of Headline at which capitals are this high, and a little more."""
        return round(mm * 1.05 * self.panel.ppi / 25.4 / _CAP)

    def ink(self, name: str) -> str:
        """The ink for type: a colour the panel has, and dark enough to read."""
        if self.colour and name in ("red", "blue", "green", "white"):
            return name
        return "white" if name == "white" else "black"

    def say(self, key: str, **values: object) -> str:
        return words.say(key, self.lang, **values)

    def write(self, line: Line, x: int, top: int, *, ink_name: str = "black", anchor: str = "l",
              kind: Kind = "text") -> int:  # fmt: skip
        """One line of type; x is its left edge, middle (m) or right edge (r), top the top of its line. Its width."""
        px, name = line.px, self.ink(ink_name)
        pad = px
        tile = Image.new("L", (line.width + 2 * pad, 2 * px + pad), 0)
        d = ImageDraw.Draw(tile)
        d.fontmode = "L" if self.panel.inks == Inks.GREY4 else "1"
        d.text((pad, px + pad // 2), line.text, font=_font(line.face, px), fill=255, anchor="ls")
        if self.panel.inks == Inks.GREY4:
            tile = tile.point([round(v / 85) * 85 for v in range(256)])
        box = tile.getbbox()
        if box is None:
            return 0
        glyphs = tile.crop(box)
        if anchor == "m":
            left = x - glyphs.width // 2
        elif anchor == "r":
            left = x - glyphs.width
        else:
            left = x + (0 if px >= 30 else box[0] - pad)  # large type stands exactly on the margin
        y = top + round(px * _BASE) + box[1] - px - pad // 2
        self.type.append((glyphs, left, y, name))
        at = (left, y, left + glyphs.width, y + glyphs.height)
        self.placed.append(Placed(line.text, at, kind, name, line.whole))
        return line.width

    def finish(self) -> None:
        """Puts the type on the page, after all else, and always on one even ink: nothing can lie over or in it."""
        for glyphs, x, y, _ in self.type:
            box = (x, y, x + glyphs.width, y + glyphs.height)
            under = self.im.crop(box).getcolors(maxcolors=glyphs.width * glyphs.height)
            if under and len(under) > 1:
                self.im.paste(max(under)[1], box)
        for glyphs, x, y, name in self.type:
            if self.panel.inks == Inks.GREY4:
                shades = ("light", "dark", "black") if name == "black" else ("dark", "light", "white")
                for level, shade in enumerate(shades, 1):
                    some = glyphs.point([255 * (v == level * 85) for v in range(256)])
                    self.im.paste(ink.NAMES[shade], (x, y), some)
            else:
                self.im.paste(ink.NAMES[name], (x, y), glyphs)

    def rule(self, x0: int, y: int, x1: int, thick: int, name: str = "black") -> None:
        self.d.rectangle((x0, y, x1 - 1, y + thick - 1), fill=ink.NAMES[name])

    def mark(self, x: int, y0: int, y1: int, thick: int, name: str) -> None:
        """The bar beside a plan in its calendar's ink. Without colours each ink has its own pattern."""
        if self.colour:
            self.d.rectangle((x, y0, x + thick - 1, y1 - 1), fill=ink.NAMES.get(name, ink.BLACK))
        elif name == "blue" and thick >= 4:
            edge = max(1, thick // 4)
            self.d.rectangle((x, y0, x + thick - 1, y1 - 1), outline=ink.BLACK, width=edge)
        elif name == "green":
            step = max(2, thick // 2)
            for y in range(y0, y1, 2 * step):
                self.d.rectangle((x, y, x + thick - 1, min(y + step, y1) - 1), fill=ink.BLACK)
        elif name == "black":
            self.d.rectangle((x, y0, x + max(2, thick // 2) - 1, y1 - 1), fill=ink.BLACK)
        else:
            self.d.rectangle((x, y0, x + thick - 1, y1 - 1), fill=ink.BLACK)

    def icon(self, condition: str, x: int, y: int, size: int, daytime: bool = True, inverted: bool = False) -> None:
        inks = Inks.BW if inverted and self.colour else self.panel.inks  # turned around, colours are other colours
        im = art.weather_icon(condition, size, inks, daytime)
        self.im.paste(ImageChops.invert(im) if inverted else im, (x, y))


# ---- blocks ----


@dataclass(slots=True)
class Block:
    height: int
    draw: Callable[[int, int], None]
    left_out: int = 0
    flaws: int = 0  # titles shortened (3 each), or with a word divided (1)
    tight: bool = False  # everything about a plan on one line
    gaps: int = 0  # places where the block can be opened a little, when there is height to spare
    extra: int = 0  # pixels more in each of them
    cut: bool = False  # the title, or the place, would show more on one more line


@dataclass(frozen=True, slots=True)
class Look:
    """Sizes in pixels for one layout."""

    small: int  # captions, places, names
    text: int  # titles of plans
    lead: int  # the first plan
    gap: int  # between blocks
    bar: int  # a calendar's mark
    thin: int = 1
    thick: int = 4
    fine: int = 0  # who made the forecast, and when the page was made
    least: int = 0  # no title of a plan is smaller
    head: int = 30  # titles from this size are in Headline


@dataclass(frozen=True, slots=True)
class Setting:
    """How the plans are set, from roomy to tight."""

    lead: float
    title: float
    lines: int
    between: float  # the space between two plans, as a part of the title's size
    single: bool = False  # everything about a plan on one line


SETTINGS = (
    Setting(1.3, 1.3, 3, 0.8),
    Setting(1.15, 1.15, 3, 0.65),
    Setting(1.0, 1.0, 2, 0.5),
    Setting(0.9, 0.95, 2, 0.36),
    Setting(0.88, 0.95, 2, 0.34, single=True),
    Setting(0.85, 0.95, 1, 0.3, single=True),
    Setting(0.75, 0.86, 2, 0.2, single=True),
    Setting(0.75, 0.86, 1, 0.14, single=True),
)


def _meta(s: Sheet, plan: Plan, width: int, px: int, lines: int = 1) -> list[list[tuple[Line, str]]]:
    """Whose plan, and where: "Emma  Bjølsen skole". With more lines a long place goes under the name."""
    who = _names(plan.who, px, width // 2)
    first = [(who[0], plan.ink)] if who else []
    room = width - (who[0].width + px // 2 if who else 0)
    place = _wrap(plan.place, SANS, px, room)
    if place and place[0].whole and lines > 1:
        under = _wrap(plan.place, SANS, px, width, lines - 1)
        return [first, *([(x, "black")] for x in under)] if first else [[(x, "black")] for x in under]
    first += [(x, "black") for x in place]
    return [first] if first else []


FULL, INITIAL, LEGEND, NONE = "full", "initial", "legend", "none"  # how a plan on one line says whose it is


def _plan_row(s: Sheet, plan: Plan, width: int, look: Look, st: Setting, column: int, lead: bool,
              names: str = FULL, extra: int = 0) -> Block:  # fmt: skip
    """One plan. `extra` lines are for a title or a place that is too long for its setting."""
    start, end = words.when(plan, s.e.day, s.e.made, s.lang)
    title_px = max(round((look.lead * st.lead) if lead else look.text * st.title), look.small + 1, look.least)
    small, single = look.small, st.single and not lead
    if not start:  # "all day" can be wider than the column of times
        column = max(column, _wide(end or s.say("all_day"), STRONG, small))
    indent = look.bar + round(look.bar * 1.9) + column + round(look.text * 0.45)
    room = width - indent
    face = HEAD if title_px >= look.head else SERIF
    default = s.say("untitled")
    name = _whose(s, plan, small, room, names) if single else None
    name = None if name and room - name.width - small < title_px * 5 else name  # the title comes first
    space = room - (name.width + small if name else 0)
    lines = (2 if st.single else st.lines + 1) if lead else st.lines
    count = f" ×{n}" if (n := _times(s, plan)) > 1 else ""

    def titles_on(lines: int) -> list[Line]:
        if lead:
            least = min(title_px, max(look.least, round(look.text * st.title * 1.1)))  # larger than the other plans
            sizes = [max(least, round(title_px * f)) for f in (1, 0.92, 0.84, 0.76, 0.66)]
            got = _lead(plan.title + count, face, sizes, space, lines, default)
        else:
            got = _wrap(plan.title + count, face, title_px, space, lines, default)
        last = got[-1]
        if count and last.whole:  # the number is never cut
            text = _shorten(last.text.rstrip("…"), last.face, last.px, space - _wide("…" + count, last.face, last.px))
            got[-1] = replace(last, text=text.rstrip("…") + "…" + count)
        return got

    titles = titles_on(lines)
    longer = 0
    while longer < extra and titles[-1].whole:
        longer += 1
        titles = titles_on(lines + longer)
    meta = [] if single else _meta(s, plan, room, small, 1 + min(2, extra - longer))
    used = titles[0].px
    high = _high(used) * len(titles)
    below = bool(meta)
    height = high + _high(small) * len(meta)
    time_px = used if lead else max(small, round(used * 0.92))

    def draw(x: int, y: int) -> None:
        s.mark(x, y + round(used * 0.2), y + height - round((small if below else used) * 0.2), look.bar, plan.ink)
        tx = x + look.bar + round(look.bar * 1.9)
        first = Line(start, HEAD if lead else STRONG, time_px)
        base = round(used * _BASE)  # every line of a row stands on the title's baseline
        if start:
            s.write(first, tx, y + base - round(time_px * _BASE), kind="title" if lead else "text")
            if end and not single and height - _high(used) >= _high(small) * 0.9:
                s.write(Line(end, SANS, small), tx, y + _high(used), kind="small")
        else:
            other = Line(end or s.say("all_day"), STRONG, small)
            s.write(other, tx, y + base - round(small * _BASE), kind="small")
        for i, line in enumerate(titles):
            s.write(line, x + indent, y + i * _high(used), kind="title" if lead else "text")
        if name:
            s.write(name, x + width, y + base - round(small * _BASE), ink_name=plan.ink, anchor="r", kind="small")
        for i, parts in enumerate(meta):
            mx = x + indent
            for line, colour in parts:
                mx += s.write(line, mx, y + high + i * _high(small), ink_name=colour, kind="small") + small // 2

    flaws = 3 if titles[-1].whole else min(1, sum(x.text.endswith("-") for x in titles))
    return Block(height, draw, flaws=flaws, cut=bool(titles[-1].whole or (meta and meta[-1][-1][0].whole)))


def _times(s: Sheet, plan: Plan) -> int:
    """How often this very plan is there today, apart from who has it."""
    return s.count.get(plan, 1)


def _names(who: str, px: int, width: int) -> list[Line]:
    """Whose a plan is, on one line. Nobody who shares it is cut away: "Emma, Jonas", "E. J.", "Emma +1"."""
    got = _wrap(who, STRONG, px, width)
    people = [x for x in (x.strip() for x in _clean(who, STRONG)[0].split(",")) if x]
    if len(people) < 2 or not got or not got[0].whole:
        return got
    short, rest = _initials(who), f" +{len(people) - 1}"
    if len(set(short.split())) == len(people) and _wide(short, STRONG, px) <= width:
        return [Line(short, STRONG, px)]
    first = _wrap(people[0], STRONG, px, width - _wide(rest, STRONG, px))
    return [replace(first[0], text=first[0].text + rest)] if first else got


def _whose(s: Sheet, plan: Plan, px: int, room: int, names: str) -> Line | None:
    """The name at the end of a plan on one line; none when only a stump of it would fit."""
    if names in (LEGEND, NONE):
        return None
    if names == INITIAL:
        return Line(_initials(plan.who), STRONG, px) if _initials(plan.who) else None
    name = next(iter(_names(plan.who, px, room // 4)), None)
    return None if name and name.whole and len(name.text) < 6 else name


def _initials(who: str) -> str:
    """ "Emma" is "E.", "Emma, Jonas" is "E. J."."""
    parts = [x.strip() for x in _clean(who, STRONG)[0].split(",")]
    return " ".join(x[0].upper() + "." for x in parts if x and x[0].isalpha())


def _ways(s: Sheet, plans: list[Plan], px: int, room: int) -> list[str]:
    """How the names can be told when each plan has one line, the clearest first."""
    whose = {(p.who, p.ink) for p in plans if _clean(p.who, STRONG)[0]}
    people = {_clean(w, STRONG)[0] for w, _ in whose}
    if not people:
        return [NONE]
    ways = []
    if all(_whose(s, p, px, room, FULL) for p in plans if _clean(p.who, STRONG)[0]):
        ways.append(FULL)
    clear = len({i for _, i in whose}) == len(whose) == len(people) and not any("," in w for w in people)
    if clear and all(_clean(p.who, STRONG)[0] for p in plans):
        ways.append(LEGEND)
    single = {x.strip() for w in people for x in w.split(",")}
    if len({_initials(x) for x in single}) == len(single) and all(_initials(x) for x in single):
        ways.append(INITIAL)
    return ways or [NONE]


def _legend(s: Sheet, plans: list[Plan], width: int, look: Look) -> Block | None:
    """Whose colour is which, on one line."""
    whose = list(dict.fromkeys((_clean(p.who, STRONG)[0], p.ink) for p in plans))
    px, step = look.small, look.bar + round(look.bar * 0.9)
    lines = [(Line(who, _clean(who, STRONG)[1], px), name) for who, name in whose]
    if sum(x.width + step for x, _ in lines) + px * (len(lines) - 1) > width:
        return None

    def draw(x: int, y: int) -> None:
        for line, name in lines:
            s.mark(x, y + round(px * 0.2), y + _high(px) - round(px * 0.14), look.bar, name)
            x += step + s.write(line, x + step, y, ink_name=name, kind="small") + px

    return Block(_high(px), draw)


def _split(e: Edition, lang) -> tuple[list[Plan], int]:
    """The plans in the order they are shown, and which of them leads: the first with a clock time."""
    times = [words.when(p, e.day, e.made, lang) for p in e.plans]
    lead = next((i for i, t in enumerate(times) if t[0]), None)
    if lead is None:
        lead = next((i for i, t in enumerate(times) if t[1]), 0)
    return list(e.plans), lead


def _column(s: Sheet, plans: list[Plan], look: Look, st: Setting, lead: int | None, snug: bool = False) -> int:
    """How wide the column of times is; snug: only for clock times, plans for all of the day begin further in."""
    most = 0
    for i, p in enumerate(plans):
        start, end = words.when(p, s.e.day, s.e.made, s.lang)
        if start:
            px = round(look.lead * st.lead) if i == lead else round(look.text * st.title * 0.92)
            most = max(most, _wide(start, HEAD if i == lead else STRONG, max(px, look.small)))
            if end and (i == lead or not st.single):
                most = max(most, _wide(end, SANS, look.small))
        elif not snug:
            most = max(most, _wide(end or s.say("all_day"), STRONG, look.small))
    return most


@dataclass(slots=True)
class _Set:
    """One way to set all the plans that fits its room."""

    flaws: int
    between: int
    column: int
    rows: list[Block]
    parts: list[int]
    legend: Block | None


def _set(s: Sheet, plans: list[Plan], lead: int, each: int, width: int, room: int, look: Look, st: Setting,
         columns: int, names: str, snug: bool) -> _Set | None:  # fmt: skip
    """The plans in this setting, or None when they do not fit. Lines that are free go to titles that are cut."""
    legend = _legend(s, plans, width, look) if names == LEGEND else None
    if names == LEGEND:
        if legend is None:
            return None
        room -= legend.height + look.small // 2
    between = round(look.text * st.title * st.between)
    col = _column(s, plans, look, st, lead, snug)
    rows = [_plan_row(s, p, each, look, st, col, i == lead, names) for i, p in enumerate(plans)]
    parts = _flow([r.height for r in rows], between, room, columns)
    if parts is None:
        return None
    for extra in (1, 2, 3):
        for i, p in enumerate(plans):
            if not rows[i].cut:
                continue
            row = _plan_row(s, p, each, look, st, col, i == lead, names, extra)
            trial = _flow([row.height if k == i else x.height for k, x in enumerate(rows)], between, room, columns)
            if trial is not None and row.flaws <= rows[i].flaws:
                rows[i], parts = row, trial
    return _Set(sum(r.flaws for r in rows), between, col, rows, parts, legend)


def _plans(s: Sheet, width: int, room: int, look: Look, settings: Sequence[Setting] = SETTINGS,
           columns: int = 1) -> Block:  # fmt: skip
    """Today's plans in the roomiest setting that fits. When none does: as many as fit, and "and 4 more". Look at
    left_out: with one plan and no room at all, the block is higher than the room."""
    if not s.e.plans:
        said = s.say("nothing_shown" if s.e.trouble else "nothing")  # with a silent calendar nobody knows
        lines = _biggest(said, HEAD, [round(look.lead * k) for k in (1.2, 1.0, 0.85)], width, 2)
        px = lines[0].px

        def nothing(x: int, y: int) -> None:
            for i, line in enumerate(lines):
                s.write(line, x, y + i * _high(px), kind="title")

        return Block(_high(px) * len(lines), nothing)

    plans, lead = _split(s.e, s.lang)
    gutter = look.gap
    each = (width - gutter * (columns - 1)) // columns
    best: _Set | None = None  # the roomiest where every title is whole; or else where most are
    single = False
    for st in settings:
        col = _column(s, plans, look, st, lead)
        room_for = each - look.bar - round(look.bar * 1.9) - col - round(look.text * 0.45)
        ways = [(way, False) for way in _ways(s, plans, look.small, room_for)] if st.single else [(FULL, False)]
        if st.single and _column(s, plans, look, st, lead, True) < col * 0.9:
            ways.insert(1, (ways[0][0], True))
            ways[2:] = [(way, True) for way, _ in ways[2:]]
        for way, snug in ways:
            got = _set(s, plans, lead, each, width, room, look, st, columns, way, snug)
            if got and (best is None or (got.flaws < best.flaws and (st.single == single or best.flaws >= 3))):
                best, single = got, st.single
            if best and not best.flaws:
                break
        if best and not best.flaws:
            break
    more, legend = 0, None
    if best:
        flaws, between, rows, parts, legend = best.flaws, best.between, best.rows, best.parts, best.legend
    else:  # keep the lead; leave out from the end, and more than a few all-day plans
        st = settings[-1]
        between = round(look.text * st.title * st.between)
        col = _column(s, plans, look, st, lead)
        room_for = each - look.bar - round(look.bar * 1.9) - col - round(look.text * 0.45)
        way = next((w for w in _ways(s, plans, look.small, room_for) if w != LEGEND), NONE)
        rows = [_plan_row(s, p, each, look, st, col, i == lead, way) for i, p in enumerate(plans)]
        flaws = sum(r.flaws for r in rows)
        if rows[lead].height + (between + _high(look.small) if len(plans) > 1 else 0) > room:  # hardly room for one
            rows[lead] = _plan_row(s, plans[lead], each, look, replace(st, lines=1, single=True), col, False, way)
            flaws += 100
        order = [i for i in range(len(plans)) if i != lead]
        kept = [lead]
        line_h = _high(look.small) + between
        for i in order:
            trial = sorted([*kept, i])
            if _flow([rows[k].height for k in trial] + [line_h - between], between, room, columns) is None:
                break
            kept = trial
        more = sum(_many(s, p) for i, p in enumerate(plans) if i not in kept)
        rows = [rows[k] for k in kept]
        if more:
            rows.append(_more(s, more, look, look.bar + round(look.bar * 1.9) + col + round(look.text * 0.45)))
        parts = _flow([r.height for r in rows], between, room, columns) or [len(rows)]

    heights, i = [], 0
    for n in parts:
        heights.append(sum(r.height for r in rows[i : i + n]) + between * max(0, n - 1))
        i += n
    high = max(heights) + (legend.height + look.small // 2 if legend else 0)
    block = Block(high, lambda x, y: draw(x, y), more, flaws, tight=single, gaps=max(parts) - 1)

    def draw(x: int, y: int) -> None:
        i = 0
        for c, n in enumerate(parts):
            cy = y
            for r in rows[i : i + n]:
                r.draw(x + c * (each + gutter), cy)
                cy += r.height + between + block.extra
            i += n
            if c:
                mid = x + c * (each + gutter) - gutter // 2
                s.rule(mid, y, mid + look.thin, max(heights) + block.extra * block.gaps)
        if legend:
            legend.draw(x, y + high + block.extra * block.gaps - legend.height)

    return block


def _many(s: Sheet, plan: Plan) -> int:
    """How many of the calendars' plans this line stands for."""
    return s.stands.get(plan, 1)


def _gathered(plans: list[Plan]) -> tuple[list[Plan], dict[Plan, int], dict[Plan, int]]:
    """Every plan once. The same title at the same time is one line: with all who have it, and "×2" when one person
    has it more than once (at two places, say). Also how often, and how many plans each line stands for."""
    groups: dict[tuple, list[Plan]] = {}
    for p in plans:
        groups.setdefault((" ".join(p.title.split()).casefold(), p.start), []).append(p)
    out, count, stands = [], {}, {}
    for group in groups.values():
        real = list(dict.fromkeys(group))
        people = list(dict.fromkeys(p.who.strip() for p in real if p.who.strip()))
        most = max(sum(p.who.strip() == w for p in real) for w in people or [""])
        first = real[0]
        if len(real) > 1:
            ends = {p.end for p in real}
            places = {p.place for p in real if p.place.strip()}
            first = replace(first, who=", ".join(people), end=first.end if len(ends) == 1 else None,
                            place=places.pop() if len(places) == 1 else "")  # fmt: skip
        out.append(first)
        count[first], stands[first] = most, len(group)
    return out, count, stands


def _more(s: Sheet, n: int, look: Look, indent: int) -> Block:
    line = Line(s.say("more", n=n), STRONG, look.small)
    return Block(_high(look.small), lambda x, y: s.write(line, x + indent, y, kind="small") and None)


def _flow(heights: list[int], between: int, room: int, columns: int) -> list[int] | None:
    """How many rows go in each column, evenly, or None when they do not fit."""
    total = sum(heights) + between * max(0, len(heights) - 1)
    if columns == 1:
        return [len(heights)] if total <= room else None
    for limit in range(total // columns, room + 1, 6):
        parts, n, used = [], 0, 0
        for h in heights:
            if n and used + between + h > limit:
                parts.append(n)
                n, used = 0, 0
            used += h + (between if n else 0)
            n += 1
        parts.append(n)
        if len(parts) <= columns and max(heights) <= limit:
            return parts
    return None


def _heading(s: Sheet, text: str, width: int, px: int, lines: int = 1) -> Block:
    got = _balance(text, HEAD if px >= 24 else SERIF, px, width, lines)

    def draw(x: int, y: int) -> None:
        for i, line in enumerate(got):
            s.write(line, x, y + i * _high(px), kind="title")

    return Block(_high(px) * len(got), draw)


def _tomorrow(s: Sheet, width: int, look: Look, most: int) -> Block | None:
    """Tomorrow's first plans, small."""
    plans = s.e.tomorrow
    if not plans or most < 1:
        return None
    head = _heading(s, s.say("tomorrow"), width, look.text)
    shown = plans[:most]
    day = replace(s.e, day=s.e.day.fromordinal(s.e.day.toordinal() + 1))
    times = [words.when(p, day.day, s.e.made, s.lang) for p in shown]
    px = look.small
    labels = [Line(a or b or s.say("all_day"), STRONG, px) for a, b in times]
    col = max(x.width for x in labels) + px // 2
    more = sum(s.stands_next.get(p, 1) for p in plans[most:])
    tail = Line(s.say("more", n=more), STRONG, px) if more else None
    step = round(px * 1.42)
    rows = []
    for i, p in enumerate(shown):
        room = width - col - look.bar * 2 - (tail.width + px if tail and i == len(shown) - 1 else 0)
        rows.append(_wrap(p.title, SANS, px, room, 1, s.say("untitled"))[0])

    def draw(x: int, y: int) -> None:
        head.draw(x, y)
        cy = y + head.height + px // 5
        for p, label, title in zip(shown, labels, rows, strict=True):
            s.mark(x, cy + px // 6, cy + _high(px) - px // 8, max(3, look.bar * 2 // 3), p.ink)
            s.write(label, x + look.bar * 2, cy, kind="small")
            s.write(title, x + look.bar * 2 + col, cy, kind="small")
            cy += step
        if tail:
            s.write(tail, x + width, cy - step, anchor="r", kind="small")

    return Block(head.height + px // 5 + step * len(shown), draw)


def _coming(s: Sheet) -> list[Birthday]:
    """The birthdays to come. Today's are in the banner."""
    return [b for b in s.e.birthdays if b.day > s.e.day]


def _born(s: Sheet, b: Birthday, px: int, width: int, lines: int = 2) -> list[Line]:
    """Who turns how much and when, on one line or two. A long name is shortened, never the rest."""
    name, face = _clean(b.name, SANS)
    name = name or s.say("someone")
    full = words.birthday_line(b, s.e.day, s.lang, name)
    rest = _wide(full, face, px) - _wide(name, face, px)
    if _wide(full, face, px) <= width:
        return [Line(full, face, px)]
    got: list[Line] = []
    if lines == 1 or width - rest >= px * 6:
        cut = _shorten(name, face, px, max(px * 2, width - rest - 2))
        got = _wrap(words.birthday_line(b, s.e.day, s.lang, cut), face, px, width)
    else:
        for most in (1000, 60, 45, 34, 26, 20, 15, 11, 8):
            got = _wrap(words.birthday_line(b, s.e.day, s.lang, _clip(name, most)), face, px, width, lines)
            if not got[-1].whole and not any(x.text.endswith("-") for x in got):
                break
    return [replace(x, whole=full if "…" in x.text else "") for x in got]


def _birthdays(s: Sheet, width: int, look: Look, most: int) -> Block | None:
    """The birthdays to come, and how many more there are."""
    lines: list[Line] = []
    coming = _coming(s)
    for b in coming[:most]:
        lines += _born(s, b, look.small, width)
    if not lines:
        return None
    if len(coming) > most:
        lines.append(Line(s.say("more", n=len(coming) - most), STRONG, look.small))
    head = _heading(s, s.say("birthdays"), width, look.text)

    def draw(x: int, y: int) -> None:
        head.draw(x, y)
        for i, line in enumerate(lines):
            s.write(line, x, y + head.height + look.small // 5 + i * _high(look.small), kind="small")
        s.birthdays_told = True

    return Block(head.height + look.small // 5 + _high(look.small) * len(lines), draw)


def _moon(s: Sheet, width: int, look: Look) -> Block:
    """The Moon tonight: its disc as it looks from the north, and when it is full."""
    angle, phase, full = words.moon(s.e.day, s.lang)
    size = round(look.small * 2.6)
    x_text = size + look.small * 2 // 3
    lines = _wrap(phase, STRONG, look.small, width - x_text, 1) + _wrap(full, SANS, look.small, width - x_text, 2)
    height = max(size, _high(look.small) * len(lines))

    def draw(x: int, y: int) -> None:
        r, cy = size / 2, y + height // 2
        k = math.cos(math.radians(angle))
        for row in range(size):
            v = row + 0.5 - r
            half = math.sqrt(max(0.0, r * r - v * v))
            edge = half * k  # where light meets shadow on this row
            lit = (edge, half) if angle < 180 else (-half, -edge)
            yy = cy - size // 2 + row
            s.d.line((x + round(r - half), yy, x + round(r + half) - 1, yy), fill=ink.BLACK)
            a, b = x + round(r + lit[0]), x + round(r + lit[1]) - 1
            inset = max(1, look.thin)
            a, b = max(a, x + round(r - half) + inset), min(b, x + round(r + half) - 1 - inset)
            if b >= a and inset <= row < size - inset:
                s.d.line((a, yy, b, yy), fill=ink.YELLOW if s.colour else ink.WHITE)
        ty = y + (height - _high(look.small) * len(lines)) // 2
        for i, line in enumerate(lines):
            s.write(line, x + x_text, ty + i * _high(look.small), kind="small")

    return Block(height, draw)


def _temperatures(s: Sheet) -> tuple[float | None, float | None]:
    """The day's highest and lowest, from what there is."""
    w = s.e.weather
    if w is None:
        return None, None
    hours = [h.temperature for h in words.todays_hours(w, s.e.day)]
    day = next((d for d in w.days if d.time.date() == s.e.day), None)
    high = w.high if w.high is not None else day.high if day else max(hours) if len(hours) > 3 else w.temperature
    low = w.low if w.low is not None else day.low if day else min(hours) if len(hours) > 3 else None
    return high, low


def _details(s: Sheet) -> str:
    """The lowest temperature and the wind."""
    w = s.e.weather
    high, low = _temperatures(s)
    parts = []
    if low is not None and high is not None and round(low) != round(high):
        parts.append(s.say("low", t=words.degrees(low)))
    if w is not None and w.wind_speed is not None and math.isfinite(w.wind_speed) and w.wind_speed >= 1:
        parts.append(s.say("wind", n=round(w.wind_speed), u=w.wind_unit))
    return ", ".join(parts)


def _known(condition: str) -> bool:
    return condition in CONDITIONS


def _pick_hours(s: Sheet, most: int) -> list:
    """Up to this many of today's hours, evenly apart."""
    w = s.e.weather
    hours = words.todays_hours(w, s.e.day) if w else []
    hours = [h for h in hours if h.time.hour >= 6]
    if len(hours) < 3 or most < 3:
        return []
    last = max(1, sum(h.time.hour <= 21 for h in hours) - 1)  # late evening matters less than even steps
    return hours[:: max(1, math.ceil(last / (most - 1)))][:most]


def _hour_rows(s: Sheet, width: int, look: Look, most: int, high: int = 0) -> Block | None:
    """The day's hours as a table: the hour, the weather, the temperature and the rain. It can be opened to a height."""
    hours = _pick_hours(s, most)
    if not hours:
        return None
    px = look.small
    size = round(px * 1.75)
    step = max(round(px * 1.95), min(round(px * 3.4), high // len(hours)))

    def draw(x: int, y: int) -> None:
        for i, h in enumerate(hours):
            top = y + i * step
            ty = top + (step - _high(px)) // 2
            if i:
                s.rule(x, top, x + width, look.thin)
            s.write(Line(f"{h.time.hour:02d}", STRONG, px), x, ty, kind="small")
            if _known(h.condition):
                s.icon(h.condition, x + round(px * 1.9), top + (step - size) // 2 + look.thin, size - look.thin,
                       h.daytime is not False)  # fmt: skip
            s.write(Line(words.degrees(h.temperature), STRONG, px), x + round(px * 6.2), ty, anchor="r", kind="small")
            if mm := words.amount(h.precipitation, s.lang):
                s.write(Line(mm, SANS, px), x + width, ty, ink_name="blue", anchor="r", kind="small")

    return Block(step * len(hours), draw)


def _hours(s: Sheet, width: int, look: Look) -> Block | None:
    """The hours as a table, under the lowest temperature and the wind."""
    said = _wrap(_details(s).capitalize(), STRONG, look.small, width, 2)
    table = _hour_rows(s, width, look, 7)
    if not said:
        return table
    head = _high(look.small) * len(said) + (look.small // 3 if table else 0)

    def draw(x: int, y: int) -> None:
        for i, line in enumerate(said):
            s.write(line, x, y + i * _high(look.small), kind="small")
        if table:
            s.rule(x, y + head - look.thin, x + width, look.thin)
            table.draw(x, y + head)

    return Block(head + (table.height if table else 0), draw)


def _hour_strip(s: Sheet, width: int, look: Look, most: int, white: bool = False) -> Block | None:
    """The day's hours side by side."""
    hours = _pick_hours(s, min(most, width // round(look.small * 2.7)))
    if not hours:
        return None
    px = look.small
    col = width / len(hours)
    size = min(round(px * 2.1), round(col * 0.8))
    rain = any(words.amount(h.precipitation, s.lang) for h in hours)
    name = "white" if white else "black"

    def draw(x: int, y: int) -> None:
        for i, h in enumerate(hours):
            cx = x + round(col * (i + 0.5))
            s.write(Line(f"{h.time.hour:02d}", SANS, px), cx, y, anchor="m", kind="small", ink_name=name)
            if _known(h.condition):
                s.icon(h.condition, cx - size // 2, y + _high(px), size, h.daytime is not False, inverted=white)
            s.write(Line(words.degrees(h.temperature), STRONG, px), cx, y + _high(px) + size, anchor="m", kind="small",
                    ink_name=name)  # fmt: skip
            if mm := words.amount(h.precipitation, s.lang):
                s.write(Line(mm.split()[0], SANS, px), cx, y + 2 * _high(px) + size, anchor="m", kind="small",
                        ink_name="white" if white else "blue")  # fmt: skip

    return Block((3 if rain else 2) * _high(px) + size, draw)


def _day_rows(s: Sheet, width: int, look: Look, most: int) -> Block | None:
    """The next days: name, weather, lowest and highest."""
    w = s.e.weather
    days = [d for d in w.days if d.time.date() > s.e.day][:most] if w else []
    if not days:
        return None
    px = look.small
    size, step = round(px * 1.75), round(px * 1.95)
    head = _heading(s, s.say("days"), width, look.text)
    # the lowest stands clear of the widest highest ("−15°  −10°"), in one column for all the days
    gap = max(round(px * 2.3), *(Line(words.degrees(d.high), STRONG, px).width + round(px * 0.6) for d in days))
    lows = max((Line(words.degrees(d.low), SANS, px).width for d in days if d.low is not None), default=0)
    room = width - max(round(px * 12.6), round(px * 8.3) + gap + lows)

    def draw(x: int, y: int) -> None:
        head.draw(x, y)
        for i, d in enumerate(days):
            top = y + head.height + px // 5 + i * step
            ty = top + (step - _high(px)) // 2
            if i:
                s.rule(x, top, x + width, look.thin)
            name = words.weekday(d.time.date(), s.lang)
            s.write(Line(name, STRONG, px), x, ty, kind="small")
            if _known(d.condition):
                s.icon(d.condition, x + round(px * 5.6), top + (step - size) // 2 + look.thin, size - look.thin)
            if width > px * 17:
                word = _wrap(words.condition(d.condition, s.lang), SANS, px, room)
                if word:
                    s.write(word[0], x + round(px * 7.8), ty, kind="small")
            s.write(Line(words.degrees(d.high), STRONG, px), x + width, ty, anchor="r", kind="small")
            if d.low is not None and width >= px * 12:
                s.write(Line(words.degrees(d.low), SANS, px), x + width - gap, ty, anchor="r", kind="small")

    return Block(head.height + px // 5 + step * len(days), draw)


def _credit(s: Sheet, px: int, width: float) -> Line | None:
    """Who made the forecast, never cut: all of it, or only the name when that is all there is room for."""
    text, face = _clean(getattr(s.e.weather, "credit", "") or "", SANS)
    for said in (text, re.split(r" (?:fra|from) ", text)[-1]):
        line = Line(said, face, px)
        if said and line.width <= width:
            return line
    return None


def _folio(s: Sheet, x0: int, x1: int, y: int, px: int, ink_name: str = "black") -> int:
    """The line of small facts: place and week on the left, when the page was made on the right. Its height."""
    made = Line(words.made(s.e.made, s.e.day, s.lang), STRONG, px)
    s.write(made, x1, y, anchor="r", kind="small", ink_name=ink_name)
    week = Line(s.say("week", n=s.e.day.isocalendar().week), SANS, px)
    room = x1 - x0 - made.width - px
    if credit := _credit(s, px, room):  # the weather service asks for it, so it goes before place and week
        s.write(credit, x1 - made.width - px, y, anchor="r", kind="small", ink_name=ink_name)
        room -= credit.width + px
    left = room - week.width - px
    place = _wrap(s.e.place, STRONG, px, left) if left > 3 * px else []
    if place:
        s.write(place[0], x0, y, kind="small", ink_name=ink_name)
        x0 += place[0].width + px
        room -= place[0].width + px
    if week.width <= room:
        s.write(week, x0, y, kind="small", ink_name=ink_name)
    return _high(px)


def _trouble(s: Sheet, width: int, look: Look) -> Block | None:
    """What is missing, in small print beside a small warning sign: all of it on one line, or the first and how many
    more there are. The texts come finished, in the page's language (sources.py, editions.py)."""
    px, small = s.x(FINE), look.small
    indent = round(px * 1.3)
    room = width - indent
    told = list(dict.fromkeys(x for x in (" ".join(t.split()) for t in s.e.trouble) if x))
    line = more = None
    if told:
        line = _wrap(" · ".join(told), SANS, px, room)[0]
        if line.whole and len(told) > 1:
            more = Line(s.say("more", n=len(told) - 1), STRONG, px)
            line = _wrap(told[0], SANS, px, room - more.width - px // 2)[0]
        if line.whole and ". " in told[0]:  # whole sentences rather than half of the next one
            first = told[0].split(". ")[0] + "."
            if _wide(first, SANS, px) <= room - (more.width + px // 2 if more else 0):
                line = Line(first, SANS, px)
    born = [_born(s, b, small, width, 1)[0] for b in _coming(s)[:2]] if s.must_tell else []
    rest = Line(s.say("more", n=len(_coming(s)) - 2), STRONG, small) if len(_coming(s)) > 2 and born else None
    if rest:
        born[-1] = _born(s, _coming(s)[1], small, width - rest.width - small // 2, 1)[0]
        if born[-1].text.endswith("…"):  # not even when it is has room
            born[-1], rest = Line(s.say("more", n=len(_coming(s)) - 1), STRONG, small), None
    if not line and not born:
        return None

    def draw(x: int, y: int) -> None:
        for i, name in enumerate(born):
            used = s.write(name, x, y, kind="small")
            if rest and i == len(born) - 1:
                s.write(rest, x + used + small // 2, y, kind="small")
            y += _high(small)
        if line:
            base, side = y + round(px * _BASE), round(px * 0.74)
            s.d.polygon([(x, base), (x + side, base), (x + side // 2, base - side)], fill=ink.NAMES[s.ink("red")])
            used = s.write(line, x + indent, y, kind="small")
            if more:
                s.write(more, x + indent + used + px // 2, y, kind="small")
        s.birthdays_told = s.birthdays_told or bool(born)

    return Block(_high(small) * len(born) + (_high(px) if line else 0), draw)


def _clip(name: str, most: int) -> str:
    """The start of a long name."""
    if len(name) <= most:
        return name
    cut = name[:most]
    space = cut.rfind(" ")
    return (cut[:space] if space > most // 3 else cut).rstrip(" ,.;:-–·/(") + "…"


def _banner_parts(s: Sheet, most: int = 1000) -> tuple[str, list[str], str]:
    """What matters today: the first thing, the others, and a greeting. Special days first, then birthdays. Names of
    people are not longer than this."""
    e = s.e
    names = []
    for sp in e.special:
        name = _clean(sp.name, HEAD)[0]
        known = words.special_name(Special(name), e.day, s.lang) != name  # a day with an English name of its own
        name = _clip(name, most) if sp.scene == "birthday" and not known else name
        names.append((sp, words.special_name(replace(sp, name=name), e.day, s.lang) or words.unnamed(sp, s.lang)))
    born = [b for b in e.birthdays if b.day == e.day]
    told = " ".join(sp.name.lower() for sp in e.special if sp.scene == "birthday")
    born = [b for b in born if not (b.name and b.name.lower() in told)]
    people = [_clip(_clean(b.name, HEAD)[0], most) or s.say("someone") for b in born]
    parties = [words.birthday_line(b, e.day, s.lang, name) for b, name in zip(born, people, strict=True)]
    if names:
        first, large = names[0]
        rest = [n for _, n in names[1:]] + parties
        return large, rest, "" if rest else words.greeting(first, e.day, s.lang)
    if parties:
        greeting = words.greeting(Special("", scene="birthday"), e.day, s.lang) if len(parties) == 1 else ""
        return parties[0], parties[1:], greeting
    return "", [], ""


def _banner_words(s: Sheet) -> tuple[str, str]:
    """The banner in large and in small letters, when there is room for all of it."""
    large, rest, greeting = _banner_parts(s)
    if rest and not s.e.special:
        return words.join([large, *rest], s.lang), ""
    return large, s.say("also", what=words.join(rest, s.lang)) if rest else greeting


def _banner(s: Sheet, width: int, look: Look, px: int, lines: int = 2) -> Block | None:
    """The one red thing on the page (black without colours): what matters today. Nothing is left out in silence: long
    names of people are shortened, and what still has no room is counted."""
    large, small = _banner_words(s)
    if not large:
        return None
    pad = round(px * 0.5)
    inner = width - 2 * pad
    sizes = [px, round(px * 0.85), max(look.small, round(px * 0.7))]
    if look.fine:
        sizes = [max(z, s.x(TEXT, HEAD)) for z in sizes]
    under_px, under_lines = max(look.small, round(px * 0.42)), 2 if lines > 1 else 1

    def cut(got: list[Line]) -> bool:
        return bool(got) and bool(got[-1].whole)

    top = _biggest(large, HEAD, sizes, inner, lines)
    under = _wrap(small, STRONG, under_px, inner, under_lines)
    flaws = int(cut(top) or cut(under))
    if flaws and (cut(top) or not s.e.special):
        for most in (1000, 40, 28, 20, 14, 9):
            large, rest, small = _banner_parts(s, most)
            top = _biggest(large, HEAD, sizes, inner, lines)
            if not cut(top):
                break
        top = [Line(x.text, x.face, x.px, x.whole or (_banner_words(s)[0] if "…" in x.text else "")) for x in top]
        under = _wrap(small, STRONG, under_px, inner, under_lines)
    rest = _banner_parts(s)[1]
    if (rest and cut(under)) or (rest and not under and flaws):
        full = s.say("also", what=words.join(rest, s.lang))
        for n, most in [(n, 1000) for n in range(len(rest), 0, -1)] + [(1, m) for m in (40, 28, 20, 14, 9)]:
            some = [_clip(x, 1000) for x in _banner_parts(s, most)[1][:n]]
            if most < 1000:
                some = [_clip(some[0], most + 24)]
            left = len(rest) - n
            told = ", ".join(some) + " " + s.say("more", n=left) if left else words.join(some, s.lang)
            under = _wrap(s.say("also", what=told), STRONG, under_px, inner, under_lines)
            if not cut(under):
                break
        else:
            under = _wrap(s.say("more", n=len(rest)), STRONG, under_px, inner, 1)
        under = [Line(x.text, x.face, x.px, x.whole or (full if "…" in x.text else "")) for x in under]
    beside = bool(under) and len(top) == 1 and len(under) == 1 and top[0].width + under[0].width + pad <= inner
    tpx = top[0].px
    height = _high(tpx) * len(top) + (0 if beside else sum(_high(x.px) for x in under)) + round(tpx * 0.42)

    def draw(x: int, y: int) -> None:
        s.d.rectangle((x, y, x + width - 1, y + height - 1), fill=ink.NAMES[s.ink("red")])
        cy = y + round(tpx * 0.16)
        for line in top:
            s.write(line, x + pad, cy, ink_name="white", kind="banner")
            cy += _high(tpx)
        for line in under:
            if beside:
                at = cy - _high(tpx) + round(tpx * _BASE) - round(line.px * _BASE)
                s.write(line, x + width - pad, at, ink_name="white", anchor="r", kind="banner")
            else:
                s.write(line, x + pad, cy, ink_name="white", kind="banner")
                cy += _high(line.px)

    return Block(height, draw, flaws=flaws)


def _has_scene(s: Sheet) -> bool:
    return bool(s.e.special) and (s.e.photo is None or any(sp.scene for sp in s.e.special))


def _photo(s: Sheet, size: tuple[int, int]) -> Image.Image:
    """The photo in ink, cropped to its place. An upright photo is mostly of people: they stand in the middle with their
    heads in the upper part, so when height has to go, most of it goes at the foot."""
    photo, aspect = s.e.photo, _aspect(s)
    assert photo is not None and aspect is not None
    source: Path | BytesIO = photo.path
    if aspect < 0.95:
        with Image.open(photo.path) as f:
            f.draft("RGB", (size[0] * 2, size[1] * 2))
            im = dots.trimmed(ImageOps.exif_transpose(f).convert("RGB"))
        high = min(im.height, round(im.width * size[1] / size[0]))
        wide = min(im.width, round(im.height * size[0] / size[1]))
        left, top = (im.width - wide) // 2, round((im.height - high) * 0.15)
        source = BytesIO()
        im.crop((left, top, left + wide, top + high)).save(source, "PNG", compress_level=1)
    return art.photo(source, size, s.panel.inks, s.panel.ppi)


class _WrongShape(Exception):
    """The photo cannot fill the place for the picture without losing too much: a drawn one can have any shape."""


@lru_cache(maxsize=64)
def _aspect_of(path: Path, changed: int) -> float:
    with Image.open(path) as f:
        f.draft("RGB", (480, 480))
        im = ImageOps.exif_transpose(f).convert("RGB")
    im.thumbnail((480, 480))
    im = dots.trimmed(im)
    return im.width / im.height


def _aspect(s: Sheet) -> float | None:
    """The photo's width for a height of one, or None when the picture is a drawn one."""
    if s.e.photo is None or _has_scene(s):
        return None
    return _aspect_of(s.e.photo.path, s.e.photo.path.stat().st_mtime_ns)


def _kept(aspect: float) -> float:
    return KEPT_UPRIGHT if aspect < 0.95 else KEPT


def _tall_enough(s: Sheet, width: int) -> int:
    """How high the picture has to be at this width, so that a photo keeps most of itself (and people their heads)."""
    aspect = _aspect(s)
    return 0 if aspect is None else math.ceil(width * _kept(aspect) / aspect)


def _low_enough(s: Sheet, width: int) -> int:
    """How high the picture can be at this width, for the same reason."""
    aspect = _aspect(s)
    return 10**6 if aspect is None else math.floor(width / (_kept(aspect) * aspect))


def _wide_enough(s: Sheet, height: int) -> int:
    """How wide the picture has to be at this height."""
    aspect = _aspect(s)
    return 0 if aspect is None else math.ceil(height * _kept(aspect) * aspect)


def _widest(s: Sheet, height: int) -> int:
    """How wide the picture can be at this height."""
    aspect = _aspect(s)
    return 10**6 if aspect is None else math.floor(height * aspect / _kept(aspect))


def _draw_picture(s: Sheet, box: tuple[int, int, int, int]) -> None:
    """The one picture, always from edge to edge of its place: the special day's own, a photo, or a landscape for the
    season and the weather."""
    e = s.e
    size = (box[2] - box[0], box[3] - box[1])
    if _has_scene(s):
        im = art.special(next((sp for sp in e.special if sp.scene), e.special[0]), e.day, size, s.panel.inks)
    elif e.photo is not None:
        if not _tall_enough(s, size[0]) <= size[1] <= _low_enough(s, size[0]):
            raise _WrongShape
        im = _photo(s, size)
    else:
        im = art.scenery(e.weather, e.day, size, s.panel.inks)
    s.im.paste(im, box[:2])
    s.picture = box


def _caption(s: Sheet, width: int, px: int, fine: int = 0) -> Block | None:
    """The photo's title and who made it."""
    p = s.e.photo
    if p is None or _has_scene(s):
        return None
    title, credit = _wrap(p.title, STRONG, px, width), _wrap(p.credit, SANS, fine or px, width)
    if not title and not credit:
        return None
    space = px * 2 // 3
    beside = bool(title and credit) and title[0].width + space + credit[0].width <= width

    def draw(x: int, y: int) -> None:
        for line in title + credit:
            s.write(line, x, y + round((px - line.px) * _BASE), kind="small")
            x, y = (x + line.width + space, y) if beside else (x, y + _high(px))

    return Block(_high(px) * (1 if beside else len(title + credit)), draw)


def _day_size(s: Sheet, width: int, most: int) -> int:
    """The size of the weekday: the same for all days of a language, so the page keeps its shape."""
    longest = max(_wide(words.weekday(s.e.day.fromordinal(7 + i), s.lang), HEAD, 100) for i in range(7))
    return min(most, width * 100 // longest)


def _stack(s: Sheet, blocks: Sequence[Block | None], x: int, y: int, bottom: int, width: int, look: Look,
           most: float = 2.0, pinned: int = 0) -> int:  # fmt: skip
    """Blocks under each other with a thin rule between them, spread out a little when there is room; the last ones
    can be pinned to the bottom. The end."""
    real = [b for b in blocks if b is not None]
    if not real:
        return y
    free = bottom - y - sum(b.height for b in real)
    gap = look.gap if len(real) < 2 else max(0, min(round(look.gap * most), free // (len(real) - 1)))
    spare = max(0, free - gap * (len(real) - 1))
    for b in real:
        if b.gaps:
            b.extra = min(spare // b.gaps, round(look.text * 0.7))
            b.height += b.extra * b.gaps
            spare -= b.extra * b.gaps
    spare = spare if pinned < len(real) else 0
    for i, b in enumerate(real):
        if i:
            if i == len(real) - pinned:
                y += spare
            if gap >= 6:
                s.rule(x, y + gap // 2, x + width, look.thin)
            y += gap
        b.draw(x, y)
        s.left_out += b.left_out
        y += b.height
    return y


def _fill(makers: Sequence[Callable[[], Block | None]], room: int, gap: int,
          instead: dict[int, int] | None = None) -> list[Block | None]:  # fmt: skip
    """The blocks that fit, tried in order of importance; None for the others. One can stand in for an earlier one."""
    out: list[Block | None] = []
    for i, make in enumerate(makers):
        b = None if instead and i in instead and out[instead[i]] else make()
        need = 0 if b is None else b.height + (gap if any(out) else 0)
        if need > room:
            b, need = None, 0
        out.append(b)
        room -= need
    return out


def _tall(blocks: Sequence[Block | None], gap: int) -> int:
    real = [b for b in blocks if b is not None]
    return sum(b.height for b in real) + gap * max(0, len(real) - 1)


# ---- layouts ----


def _sheet_look(s: Sheet, scale: float, small: float, text: float, lead: float) -> Look:
    """Sizes for a large panel: made for 13 inches, scaled to panels a little larger or smaller."""
    least = s.x(TITLES if len(s.e.plans) <= FEW else TEXT, HEAD)
    return Look(max(s.x(TEXT), round(small * scale)), round(text * scale), round(lead * scale), round(44 * scale),
                max(4, round(9 * scale)), max(1, round(2 * scale)), max(3, round(7 * scale)), least=least)  # fmt: skip


def _broadsheet(s: Sheet) -> None:
    """13 inches upright: a front page. Weekday and temperature across the top, the picture under them, the plans in
    the wide column and the weather in the narrow one. An upright photo has a column of its own; on a packed day the
    picture moves into the narrow column."""
    k = min(s.w / 1200, s.h / 1600)
    look = _sheet_look(s, k, 24, 36, 60)
    m, gap = round(66 * k), look.gap
    x0, x1, bottom = m, s.w - m, s.h - m
    width = x1 - x0
    y = round(50 * k)
    y += _folio(s, x0, x1, y, look.small) + round(8 * k)
    s.rule(x0, y, x1, look.thin)
    y = _nameplate(s, x0, x1, y + round(14 * k), round(190 * k), round(66 * k), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(26 * k)
    if banner := _banner(s, width, look, round(64 * k)):
        banner.draw(x0, y - round(4 * k))
        y += banner.height + round(22 * k)
    if trouble := _trouble(s, width, look):
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= gap // 3

    aspect = _aspect(s)
    side = max(round(306 * k), round(look.small * 12.75))
    main = width - side - gap
    column = _plans(s, main, bottom - y, look)
    if aspect is not None and aspect < 1.2:
        for part in (0.54, 0.48, 0.42) if s.e.plans else (0.62,):
            wide = round(width * part)
            plans = _plans(s, width - wide - gap, bottom - y, look)
            if not plans.left_out and plans.flaws <= column.flaws:
                return _hero(s, look, x0, wide, x1, y, y, bottom)
    if column.left_out:  # more plans than one column holds
        return _all_across(s, look, x0, width, y, bottom, k)
    caption = _caption(s, width, look.small)
    under = (caption.height + round(8 * k) if caption else 0) + round(34 * k)
    scene, floor = _has_scene(s), _tall_enough(s, width)
    least, most = max(floor, round((490 if scene else 420) * k)), min(round(900 * k), _low_enough(s, width))
    beside = round((430 if s.e.plans else 330 if s.e.weather else 170) * k)  # the weather column wants this much
    # the picture across the page, as long as no plan loses by it
    tries = [(least, st) for st in SETTINGS[:4]]
    if scene:  # a special day keeps it as a strip before it moves into the narrow column
        tries += [(round(260 * k), st) for st in SETTINGS[1:4]]
    for low, st in tries:
        plans = _plans(s, main, 10**6, look, (st,))
        need = _tall([plans, _tomorrow(s, main, look, 3)], gap)
        if plans.flaws <= column.flaws and y + low + under + need <= bottom:
            space = min(most, max(low, bottom - y - under - max(need, beside)))
            _draw_picture(s, (x0, y, x1, y + space))
            y += space
            if caption:
                caption.draw(x0, y + round(8 * k))
            return _columns(s, look, x0, main, side, y + under, bottom, SETTINGS[SETTINGS.index(st) :], False)
    _columns(s, look, x0, main, side, y, bottom, SETTINGS, True)


def _hero(s: Sheet, look: Look, x0: int, wide: int, x1: int, y: int, top: int, bottom: int) -> None:
    """The picture is the largest thing on the page: a column of its own from y on, with the hours under it. The
    plans and the rest stand beside it, from `top` on, and both columns end at the foot."""
    gap = look.gap
    end = bottom
    strip = _hour_strip(s, wide, look, 9)
    caption = _caption(s, wide, look.small)
    under = caption.height + look.small // 3 if caption else 0
    if strip and end - strip.height - gap // 2 - under - y >= max(_tall_enough(s, wide), wide * 0.6):
        end -= strip.height
        strip.draw(x0, end)
        end -= gap // 2
    if caption:
        end -= caption.height
        caption.draw(x0, end)
        end -= look.small // 3
    _draw_picture(s, (x0, y, x0 + wide, end))
    x = x0 + wide + gap
    s.rule(x - gap // 2, top, x - gap // 2 + look.thin, bottom - top)
    width = x1 - x
    main = _plans_and_tomorrow(s, width, bottom - top, look)
    hours = None if strip else _hours(s, width, look)
    if not s.e.plans:  # little to tell: a little larger
        look = replace(look, small=round(look.small * 1.25), text=round(look.text * 1.15))
    makers = [lambda: _birthdays(s, width, look, 3), lambda: hours, lambda: _day_rows(s, width, look, 5),
              lambda: _day_rows(s, width, look, 3), lambda: _moon(s, width, look)]  # fmt: skip
    got = _fill(makers, bottom - top - _tall(main, gap) - gap, gap, {3: 2})
    _stack(s, [*main, got[1], got[2] or got[3], got[0], got[4]], x, top, bottom, width, look, 2.6, pinned=1)


def _all_across(s: Sheet, look: Look, x0: int, width: int, y: int, bottom: int, k: float) -> None:
    """A day with very many plans: two columns of them over the whole page, and a strip of a picture if that hides
    none. The hours have to go."""
    caption = _caption(s, width, look.small)
    under = (caption.height + round(8 * k) if caption else 0) + round(34 * k)
    strip = max(round(190 * k), _tall_enough(s, width))
    plans = _plans(s, width, bottom - y - strip - under, look, SETTINGS[2:], 2)
    alone = _plans(s, width, bottom - y, look, SETTINGS[2:], 2)
    if plans.left_out or plans.flaws > alone.flaws:
        if caption:
            raise _WrongShape
        plans = alone
    else:
        strip = min(round(600 * k), bottom - y - under - plans.height)
        _draw_picture(s, (x0, y, x0 + width, y + strip))
        if caption:
            caption.draw(x0, y + strip + round(8 * k))
        y += strip + under
    _stack(s, [plans], x0, y, bottom, width, look)


def _columns(s: Sheet, look: Look, x0: int, main: int, side: int, y: int, bottom: int, settings: Sequence[Setting],
             picture: bool) -> None:  # fmt: skip
    """The plans in the wide column, and beside them the weather (under the picture, when that is here too). What the
    narrow column has no room for goes under the plans, and both end near the foot."""
    if picture and _low_enough(s, side) < side * 1.1:  # a very wide photo would be a stamp here
        raise _WrongShape
    gap = look.gap
    sx = x0 + main + gap
    s.rule(x0 + main + gap // 2, y, x0 + main + gap // 2 + look.thin, bottom - y)
    left = _plans_and_tomorrow(s, main, bottom - y, look, settings)
    room = bottom - y - _tall(left, gap) - gap
    days = next((d for n in (5, 4, 3) if (d := _day_rows(s, main, look, n)) and d.height <= room), None)
    if days:
        left.append(days)
        room -= days.height + gap
    caption = _caption(s, side, look.small) if picture else None
    under = (caption.height + look.small // 3 if caption else 0) + gap * 2 // 3
    high = max(side, _tall_enough(s, side)) + under if picture else 0
    makers = [lambda: _hours(s, side, look), lambda: _birthdays(s, side, look, 3),
              lambda: None if days else _day_rows(s, side, look, 4), lambda: _moon(s, side, look)]  # fmt: skip
    got = _fill(makers, bottom - y - high, gap)
    if not got[1] and (born := _birthdays(s, main, look, 2)) and born.height <= room:
        left.append(born)
    _stack(s, left, x0, y, bottom, main, look, 2.4, pinned=1 if len(left) > 1 else 0)
    if picture:  # as high as there is room for
        free = bottom - y - high - _tall(got, gap)
        high = min(high - under + max(0, free), _low_enough(s, side), round(side * 1.9))
        _draw_picture(s, (sx, y, sx + side, y + high))
        if caption:
            caption.draw(sx, y + high + look.small // 3)
        y += high + under
    _stack(s, [got[i] for i in (0, 2, 1, 3)], sx, y, bottom, side, look, 2.4, pinned=1)


def _plans_and_tomorrow(s: Sheet, width: int, room: int, look: Look, settings: Sequence[Setting] = SETTINGS,
                        most: int = 3) -> list[Block | None]:  # fmt: skip
    """Today's plans as large as they can be with a little of tomorrow under them; alone when there is no room."""
    alone = _plans(s, width, room, look, settings)
    for n in range(min(most, len(s.e.tomorrow)), 0, -1):
        tomorrow = _tomorrow(s, width, look, n)
        assert tomorrow is not None
        plans = _plans(s, width, room - look.gap - tomorrow.height, look, settings)
        fits = not plans.left_out and plans.height + look.gap + tomorrow.height <= room
        if fits and plans.flaws <= alone.flaws:
            return [plans, tomorrow]
    return [alone]


def _nameplate(s: Sheet, x0: int, x1: int, y: int, most: int, date_px: int, look: Look) -> int:
    """Weekday and date on the left, the day's temperature and weather on the right: to be read across a room.
    Its end."""
    width, date_px = x1 - x0, max(date_px, look.small)
    high, _ = _temperatures(s)
    temp = Line(words.degrees(high), HEAD, round(most * 0.94)) if high is not None else None
    day_px = _day_size(s, width - (temp.width + look.gap if temp else 0), most)
    s.write(Line(words.weekday(s.e.day, s.lang), HEAD, day_px), x0, y + round((most - day_px) * _BASE), kind="title")
    if temp:
        s.write(temp, x1, y + round((most - temp.px) * _BASE), anchor="r", kind="title")
    y += round(most * 1.14)
    said = None
    for size in (date_px, round(date_px * 0.86)):  # a long date gives the weather a little room
        date = Line(f"{words.day_month(s.e.day, s.lang)} {s.e.day.year}", HEAD, size)
        said = said or _said(s, width - date.width - look.gap, look, date_px)
        if said or s.e.weather is None:
            break
    s.write(date, x0, y + round((date_px - date.px) * _BASE), kind="title")
    if said:
        s.write(said, x1, y + round((date_px - said.px) * _BASE), anchor="r", kind="title")
    elif s.e.weather:  # a line of its own
        text = words.weather_line(s.e.weather, s.e.day, s.lang)
        for line in _biggest(text, SERIF, [round(look.text * f) for f in (1.05, 0.95, 0.85, 0.75)], width, 1):
            y += round(date_px * 1.3)
            s.write(line, x0, y, kind="text")
            return y + round(line.px * 1.6)
    return y + round(date_px * 1.4)


def _said(s: Sheet, room: int, look: Look, most: int) -> Line | None:
    """The weather in a sentence, as large as there is room for on the date's line."""
    w = s.e.weather
    if w is None:
        return None
    text = words.weather_line(w, s.e.day, s.lang)
    sizes = [max(look.small, min(most, round(look.text * f))) for f in (1.1, 1.0, 0.9, 0.8, 0.7)]
    lines = _biggest(text, HEAD if sizes[0] >= 30 else SERIF, sizes, room, 1)
    return lines[0] if lines and not lines[0].whole else None


def _spread(s: Sheet) -> None:
    """13 inches lying: two pages side by side. Weekday, weather and the picture on the left; the plans have all of
    the right one."""
    aspect = _aspect(s)
    if aspect is not None and aspect < (0.95 if s.e.plans else 2.2) and _facing(s):
        return None
    if not s.e.plans:
        return _panorama(s)
    k = min(s.w / 1600, s.h / 1200)
    look = _sheet_look(s, k, 24, 36, 60)
    m, gap = round(66 * k), look.gap
    x0, x1, bottom = m, s.w - m, s.h - round(60 * k)
    y = round(46 * k)
    y += _folio(s, x0, x1, y, look.small) + round(8 * k)
    s.rule(x0, y, x1, look.thick)
    top = y + look.thick + round(20 * k)
    gutter, columns = round(72 * k), 1
    left = round((x1 - x0) * (0.5 if len(s.e.plans) > 9 else 0.54))
    if _plans(s, x1 - x0 - left - gutter, bottom - top, look).left_out:  # very many: they need most of the page
        left, columns = round((x1 - x0) * 0.36), 2
        longest = max(_wide(words.weekday(s.e.day.fromordinal(7 + i), s.lang), HEAD, 100) for i in range(7))
        if _temperatures(s)[0] is None:  # then the weekday has to be large enough
            left = max(left, longest * s.caps(CAPS_LARGE) // 100 + 2)
    rx = x0 + left + gutter
    right = x1 - rx
    s.rule(rx - gutter // 2, top, rx - gutter // 2 + look.thin, bottom - top)

    y = _nameplate(s, x0, x0 + left, top - round(14 * k), round(158 * k), round(56 * k), look)
    if banner := _banner(s, left, look, round(56 * k)):
        banner.draw(x0, y)
        y += banner.height + round(20 * k)
    low = bottom
    if trouble := _trouble(s, left, look):
        low -= trouble.height
        trouble.draw(x0, low)
        low -= gap // 3
    strip = _hour_strip(s, left, look, 9 if columns == 1 else 6)
    if strip and low - strip.height - y > 300 * k:  # the picture comes first
        low -= strip.height
        strip.draw(x0, low)
        low -= round(24 * k)
    if caption := _caption(s, left, look.small):
        low -= caption.height
        caption.draw(x0, low)
        low -= round(8 * k)
    _draw_picture(s, (x0, y, x0 + left, low))

    main = _plans_and_tomorrow(s, right, bottom - top, look)
    if columns > 1:
        main = [_plans(s, right, bottom - top, look, SETTINGS[2:], columns)]
    room = bottom - top - _tall(main, gap) - gap
    wide = round((right - gap) * 0.57)
    born = _birthdays(s, wide, look, 3)
    feet = _beside(born, wide + gap, _moon(s, right - gap - wide if born else right, look))
    days = _day_rows(s, right, look, 4)
    under = [feet] if feet and feet.height <= room else []
    if under and days and days.height + feet.height + gap <= room:
        under.insert(0, days)
    _stack(s, [*main, *under], rx, top, bottom, right, look, 2.2, pinned=len(under))


def _facing(s: Sheet) -> bool:
    """13 inches lying, for a picture that is not wide: it has the left side from top to foot, and all the words are
    on the right. False when the plans need more room than that leaves."""
    k = min(s.w / 1600, s.h / 1200)
    look = _sheet_look(s, k, 24, 36, 60)
    m, gap = round(66 * k), look.gap
    x0, x1, bottom = m, s.w - m, s.h - round(60 * k)
    aspect = _aspect(s) or 1
    alone = _plans(s, round((x1 - x0) * 0.46), bottom - round(120 * k), look)
    for part in (0.56, 0.5, 0.45, 0.4, 0.35):
        wide = round((x1 - x0) * part)
        if not s.e.plans and aspect < 0.9 and part > 0.5:
            continue
        right = x1 - x0 - wide - gap
        if _temperatures(s)[0] is None and _day_size(s, right, 10**6) < s.caps(CAPS_LARGE):
            continue
        trial = Sheet(s.e, s.panel)
        top = round(46 * k) + _high(look.small) + round(8 * k) + look.thick + round(20 * k)
        y = _nameplate(trial, x0, x0 + right, top - round(14 * k), round(158 * k), round(56 * k), look)
        banner = _banner(s, right, look, round(56 * k))
        y += banner.height + round(26 * k) if banner else round(4 * k)
        trouble = _trouble(s, right, look)
        low = bottom - (trouble.height + gap // 3 if trouble else 0)
        plans = _plans(s, right, low - y, look)
        if plans.left_out or plans.flaws > alone.flaws or (plans.tight and part > 0.35):
            continue
        if _tall_enough(s, wide) > bottom - top - round(60 * k):
            continue
        at = round(46 * k)
        _folio(s, x0, x1, at, look.small)
        s.rule(x0, at + _high(look.small) + round(8 * k), x1, look.thick)
        x = x0 + wide + gap
        _nameplate(s, x, x1, top - round(14 * k), round(158 * k), round(56 * k), look)
        if banner:
            banner.draw(x, y - banner.height - round(26 * k))
        if trouble:
            trouble.draw(x, bottom - trouble.height)
        _hero(s, look, x0, wide, x1, top, y, low)
        return True
    return False


def _panorama(s: Sheet) -> None:
    """13 inches lying on a day without plans: the picture across the whole page, a few quiet columns under it."""
    k = min(s.w / 1600, s.h / 1200)
    look = _sheet_look(s, k, 24, 36, 60)
    m, gap = round(66 * k), round(64 * k)
    x0, x1, bottom = m, s.w - m, s.h - round(60 * k)
    y = round(46 * k)
    y += _folio(s, x0, x1, y, look.small) + round(8 * k)
    s.rule(x0, y, x1, look.thin)
    y = _nameplate(s, x0, x1, y + round(6 * k), round(180 * k), round(62 * k), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(22 * k)
    if banner := _banner(s, x1 - x0, look, round(60 * k)):
        banner.draw(x0, y)
        y += banner.height + round(22 * k)
    if trouble := _trouble(s, x1 - x0, look):
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= look.gap // 2
    first = round(500 * k)
    rest = x1 - x0 - first - gap
    middle = round(rest * 0.56)
    under = [_tomorrow(s, first, look, 2), _birthdays(s, first, look, 2), _moon(s, first, look)]
    nothing = _plans(s, first, 10**6, look, SETTINGS[2:3])
    aside = [b for b in under if b][:2]
    while aside and bottom - y - _tall([nothing, *aside], look.gap // 2) < 380 * k:  # the picture comes first
        aside.pop()
    columns = [(_pile([nothing, *aside], look.gap // 2), first)]
    if strip := _hour_strip(s, middle, look, 7):
        columns.append((strip, middle))
    if days := _day_rows(s, rest - (middle + gap if strip else 0), look, 3):
        columns.append((days, rest - (middle + gap if strip else 0)))
    if len(columns) == 1 and not any(under[:2]):  # nothing else to tell: one calm line
        nothing = _plans(s, round(1000 * k), 10**6, look, SETTINGS[:1])
        columns = [(_beside(nothing, x1 - x0 - round(380 * k), _moon(s, round(380 * k), look)), x1 - x0)]
    low = bottom - max(b.height for b, _ in columns)
    caption = _caption(s, x1 - x0, look.small)
    end = low - round(34 * k) - (caption.height + round(8 * k) if caption else 0)
    _draw_picture(s, (x0, y, x1, end))
    if caption:
        caption.draw(x0, end + round(8 * k))
    x = x0
    for i, (block, width) in enumerate(columns):
        if i:
            s.rule(x - gap // 2, low, x - gap // 2 + look.thin, bottom - low)
        block.draw(x, low)
        x += width + gap


def _pile(blocks: Sequence[Block], gap: int) -> Block:
    """Blocks under each other as one."""

    def draw(x: int, y: int) -> None:
        for b in blocks:
            b.draw(x, y)
            y += b.height + gap

    return Block(_tall(blocks, gap), draw)


def _beside(left: Block | None, step: int, right: Block) -> Block:
    """Two blocks next to each other, the second one this far to the right; it takes the place of a missing first."""

    def draw(x: int, y: int) -> None:
        if left:
            left.draw(x, y)
        right.draw(x + step if left else x, y)

    return Block(max(left.height if left else 0, right.height), draw)


# ---- small panels ----

# From roomy to tight. No title gets smaller than Look.least, whatever the numbers say.
_FEW = (
    Setting(1.5, 1.45, 3, 0.9),
    Setting(1.25, 1.25, 3, 0.7),
    Setting(1.1, 1.1, 3, 0.5),
    Setting(0.95, 1.0, 3, 0.36),
    Setting(0.85, 1.0, 2, 0.24),
    Setting(0.8, 1.0, 2, 0.24, single=True),
    Setting(0.72, 1.0, 1, 0.14, single=True),
)
_MANY = (
    Setting(1.0, 1.0, 2, 0.36),
    Setting(0.88, 0.91, 2, 0.26),
    Setting(0.85, 0.91, 2, 0.28, single=True),
    Setting(0.75, 0.82, 2, 0.2, single=True),
    Setting(0.7, 0.82, 1, 0.12, single=True),
)
FEW = 5  # up to this many plans the titles are larger


def _small_look(s: Sheet) -> Look:
    """Sizes in millimetres: a panel of 6 or 7 inches is read from as far away as a large one."""
    small, text = s.x(1.75), s.x(2.1)
    return Look(small, text, s.u(33), s.u(16), max(4, s.u(5)), max(1, s.u(1)), max(2, s.u(3)), fine=s.x(1.4),
                least=text if len(s.e.plans) <= FEW else small, head=s.u(30))  # fmt: skip


def _on(s: Sheet, line: Line, x: int, base: int, **how) -> int:
    """A line of type standing on this height."""
    return s.write(line, x, base - round(line.px * _BASE), **how)


def _rise(line: Line) -> int:
    """How far the ink reaches over the line it stands on."""
    return -_font(line.face, line.px).getbbox(line.text, anchor="ls")[1]


def _masthead(s: Sheet, x0: int, x1: int, top: int, look: Look) -> int:
    """The name of the day, to be read across the room, with the highest temperature beside it; under it the date and
    the weather. When the longest weekday has no room at that size, the number of the date takes its place, with the
    weekday and the month beside it: the same for all days of a language, so the page keeps its shape. Its end."""
    width, big, gap = x1 - x0, s.caps(CAPS), s.u(16)
    high, _ = _temperatures(s)
    degrees = words.degrees(high) if high is not None else ""
    longest = max(_wide(words.weekday(s.e.day.fromordinal(7 + i), s.lang), HEAD, big) for i in range(7))
    named = longest + (gap + _wide("−12°", HEAD, s.u(40)) if degrees else 0) <= width
    day = Line(words.weekday(s.e.day, s.lang), HEAD, big)
    number = Line(str(s.e.day.day), HEAD, big)
    month = f"{words.MONTHS[s.lang][s.e.day.month - 1]} {s.e.day.year}"
    if named:
        used = day.width
    else:
        month_line = Line(month, HEAD, s.u(22))
        for size in range(44, 21, -2):  # the weekday gives way until the temperature is large enough
            day = Line(day.text, HEAD, s.u(size))
            month_line = Line(month, HEAD, min(day.px, s.u(22)))
            used = number.width + s.u(10) + max(day.width, month_line.width)
            if not degrees or used + gap + _wide(degrees, HEAD, s.u(60 if size > 30 else 40)) <= width:
                break
    temp = None
    for part in (1, 0.92, 0.84, 0.76, 0.68, 0.6, 0.54, 0.48, 0.42, 0.36):
        temp = Line(degrees, HEAD, round(big * part))
        if used + s.u(24 if named else 16) + temp.width <= width:
            break
    first = max(_rise(day if named else number), _rise(temp) if degrees else 0) + 1
    base = top + first
    if named:
        _on(s, day, x0, base, kind="title")
    else:
        x = x0 + number.width + s.u(10)
        _on(s, number, x0, base, kind="title")
        _on(s, day, x, base - _rise(number) + round(day.px * 0.67), kind="title")
        _on(s, month_line, x, base, kind="title")
    if degrees:
        _on(s, temp, x1, base, anchor="r", kind="title")

    said = words.weather_line(s.e.weather, s.e.day, s.lang) if s.e.weather else ""
    sizes = [s.u(22), s.u(20), look.small]
    if not named:
        if not said:
            return base + s.u(12)
        line = _biggest(said, SERIF, sizes, width, 1)[0]
        base += s.u(14) + round(line.px * 0.72)
        _on(s, line, x0, base, kind="text")
        more = Line(_details(s).capitalize(), SANS, look.small)
        if more.text and line.width + gap + more.width <= width:
            _on(s, more, x1, base, anchor="r", kind="small")
        return base + s.u(9)
    base += round(big * 0.2)
    short = words.day_month(s.e.day, s.lang)
    full = f"{short} {s.e.day.year}"
    for text, size in ((full, 24), (full, 22), (short, 24), (short, 21)):
        date = Line(text, HEAD, s.u(size))
        fit = _biggest(said, SERIF, sizes, width - date.width - gap, 1) if said else []
        if fit and not fit[0].whole:
            break
    else:
        date = Line(full, HEAD, s.u(24))
        fit = []
    base += round(date.px * 0.86)
    _on(s, date, x0, base, kind="title")
    if fit:
        _on(s, fit[0], x1, base, anchor="r", kind="text")
    elif said:  # a long sentence gets a line of its own
        line = _biggest(said, SERIF, sizes, width, 1)[0]
        base += s.u(8) + round(line.px * 0.86)
        _on(s, line, x0, base, kind="text")
    return base + s.u(9)


def _imprint(s: Sheet, x0: int, x1: int, base: int, look: Look) -> None:
    """Place and week on the left; in small print who made the forecast and when the page was made."""
    made = Line(words.made(s.e.made, s.e.day, s.lang), STRONG, look.fine)
    _on(s, made, x1, base, anchor="r", kind="small")
    room = x1 - x0 - made.width - look.fine
    if credit := _credit(s, look.fine, room):
        _on(s, credit, x1 - made.width - look.fine, base, anchor="r", kind="small")
        room -= credit.width + look.fine
    week = Line(s.say("week", n=s.e.day.isocalendar().week), SANS, look.small)
    if week.width <= room:
        place, face = _clean(s.e.place, STRONG)
        line = Line(place, face, look.small)
        if place and line.width + look.small + week.width <= room:
            _on(s, line, x0, base, kind="small")
            x0 += line.width + look.small * 2 // 3
        _on(s, week, x0, base, kind="small")


def _foot(s: Sheet, x0: int, x1: int, look: Look) -> int:
    """The imprint at the bottom, with what is missing above it. Where the room above it ends."""
    base = s.h - s.u(14) - round(look.fine * 0.22)
    _imprint(s, x0, x1, base, look)
    y = base - s.u(20)
    s.rule(x0, y, x1, look.thin)
    if trouble := _trouble(s, x1 - x0, look):
        y -= trouble.height + s.u(3)
        trouble.draw(x0, y)
    return y - s.u(6)


def _notes(s: Sheet, width: int, look: Look, tomorrow: bool = True, rows: int = 2) -> Block | None:
    """Tomorrow on one line, and the birthdays to come on so many. What has no room is counted."""
    px = look.small
    told: list[tuple[str, Line, Line | None]] = []
    coming = _coming(s)
    labels = [s.say("tomorrow")] if tomorrow and s.e.tomorrow else []
    labels += [s.say("birthday")] if coming else []
    if not labels:
        return None
    column = max(_wide(a, STRONG, px) for a in labels) + round(px * 0.6)
    if tomorrow and s.e.tomorrow:
        p = s.e.tomorrow[0]
        start, _ = words.when(p, s.e.day.fromordinal(s.e.day.toordinal() + 1), s.e.made, s.lang)
        title = _clean(p.title, SANS)[0] or s.say("untitled")
        n = sum(s.stands_next.get(p, 1) for p in s.e.tomorrow[1:])
        more = Line(s.say("more", n=n), STRONG, px) if n else None
        room = width - column - (more.width + px // 2 if more else 0)
        told.append((s.say("tomorrow"), _wrap(f"{start} {title}".strip(), SANS, px, room, 1)[0], more))
    indent = column if width >= s.u(320) else 0  # "Emma fyller 8 år" says what it is
    for i, b in enumerate(coming[:rows]):
        n = len(coming) - rows if i == rows - 1 else 0
        more = Line(s.say("more", n=n), STRONG, px) if n > 0 else None
        got = _born(s, b, px, width - indent - (more.width + px // 2 if more else 0))
        for j, line in enumerate(got):
            told.append((s.say("birthday") if not i + j and indent else "", line, more if line is got[-1] else None))
    step = round(px * 1.36)

    def draw(x: int, y: int) -> None:
        for i, (label, line, more) in enumerate(told):
            if label:
                s.write(Line(label, STRONG, px), x, y + i * step, kind="small")
            tx = x + (column if label == s.say("tomorrow") else indent)
            used = s.write(line, tx, y + i * step, kind="small")
            if more:
                s.write(more, tx + used + px // 2, y + i * step, kind="small")
        s.birthdays_told = s.birthdays_told or bool(coming and rows)

    return Block(step * len(told), draw) if told else None


@dataclass(slots=True)
class Body:
    """What goes under the masthead of a small panel, and how much of the height is left for the picture."""

    blocks: list[Block]
    notes: Block | None
    picture: int
    rank: int  # how much had to go: 0 nothing
    lost: bool  # not even tomorrow has room, or plans are hidden


def _compose(s: Sheet, width: int, room: int, look: Look, hours: Block | None, pictures: bool = True,
             under: int = 0, columns: int = 1, floor: int = 0) -> Body:  # fmt: skip
    """The most that fits. The hours go first, then the picture, then tomorrow; the plans go last. The picture is not
    lower than the floor. Without one, what is left at the end is for the next days."""
    gap = look.gap
    settings = _FEW if len(s.e.plans) <= FEW else _MANY
    everything, born, least = (_notes(s, width, look, *a) for a in ((True, 2), (False, 2), (False, 1)))
    if not s.e.plans:
        nothing = _plans(s, width, room, look, settings)
        moon = _moon(s, width, look)
        if not pictures:
            for n in (5, 4, 3, 2):
                days = _day_rows(s, width, look, n)
                for some in ([nothing, days, moon, hours], [nothing, days, hours], [nothing, days]):
                    if days and _tall([*some, everything], gap) <= room:
                        return Body([b for b in some if b], everything, 0, 0, False)
        tries = [([nothing, moon, hours], everything, 120), ([nothing, hours], everything, 120),
                 ([nothing, moon], everything, 100), ([nothing], everything, 90), ([nothing], everything, 0),
                 ([nothing], born, 0), ([nothing], least, 0)]  # fmt: skip
        plain = _plans(s, width, room, replace(look, lead=look.text), settings)
        tries += [([plain], least, 0), ([plain], _notes(s, width, look, False, 0), 0)]
        for rank, (some, notes, picture) in enumerate(tries):
            blocks = [b for b in some if b]
            left = room - _tall([*blocks, notes], gap)
            if not picture or not pictures:
                if left >= 0:
                    return Body(blocks, notes, 0, rank, False)
            elif left - gap - under >= max(floor, s.u(picture)):
                return Body(blocks, notes, left - gap - under, rank, False)
        return Body([plain] if plain.height <= room else [], None, 0, 9, True)

    def fits(strip: Block | None, notes: Block | None, picture: int, some: Sequence[Setting]) -> Block:
        used = sum(b.height + gap for b in (strip, notes) if b) + (picture + gap + under if picture else 0)
        return _plans(s, width, room - used, look, some, columns)

    best = fits(None, least, 0, settings)
    pics = (190, 130, 95) if pictures else (0,)
    tries = [(hours, everything, pics[0], settings[:3]), (hours, everything, pics[min(1, len(pics) - 1)], settings[:4]),
             *([(None, everything, 190, settings[:3]), (None, everything, 130, settings[:5])] if pictures else []),
             (None, everything, pics[-1], settings[:5]), (None, everything, 0, settings),
             (None, born, 0, settings)]  # fmt: skip
    for rank, (strip, notes, picture, some) in enumerate(tries):
        low = max(floor, s.u(picture)) if picture else 0
        plans = fits(strip, notes, low, some)
        if not plans.left_out and plans.flaws <= best.flaws:
            blocks = [b for b in (strip, plans) if b]
            free = room - _tall([*blocks, notes], gap) - (gap + under if picture else 0)
            if free < low:
                continue
            if not pictures and columns == 1:
                days = (_day_rows(s, width, look, n) for n in (4, 3, 2))
                blocks += [d for d in days if d and d.height + gap <= free][:1]
            return Body(blocks, notes, free if picture else 0, rank, notes is not everything)
    return Body([best], least, 0, 9, bool(best.left_out) or least is not everything)


def _lay(s: Sheet, body: Body, x: int, y: int, bottom: int, width: int, look: Look) -> None:
    """The body between these two heights; notes stand at the foot of it."""
    blocks = [*body.blocks, *([body.notes] if body.notes else [])]
    pinned = 1 if len(blocks) > 1 and not body.picture else 0
    _stack(s, blocks, x, y, bottom, width, look, 1.7, pinned=pinned)


def _small_banner(s: Sheet, width: int, look: Look, px: int) -> Block | None:
    """On one line when all of it can be read there, otherwise on two."""
    one = _banner(s, width, look, px, 1)
    return one if one is None or not one.flaws else _banner(s, width, look, px, 2)


def _poster_wide(s: Sheet) -> None:
    """7 inches lying, in colour: the picture fills the left side to the edges, the day is on the right. On a full day
    the plans have the whole page, in two columns."""
    look = _small_look(s)
    n, u = len(s.e.plans), s.u
    need = _wide_enough(s, s.h)  # a photo that lies takes a wider place
    if n <= FEW and need > s.w * (0.5 if n <= 3 else 0.45):
        raise _WrongShape
    if need > s.w * 0.45 and n > FEW:  # a panorama leaves no room for so many plans
        return _timetable(s, look)
    for pw in (340,) if not n else (310 if n <= 3 else 290, 262) if n <= FEW else (262,):
        pw = max(need, min(u(pw), round(s.w * (0.4 if n else 0.44))))
        x0, x1 = pw + u(24), s.w - u(20)
        width = x1 - x0
        trial = Sheet(s.e, s.panel)
        y = _masthead(trial, x0, x1, u(14), look) + look.thick + u(9)
        bottom = _foot(trial, x0, x1, look)
        banner, caption = _small_banner(s, width, look, u(30)), _caption(s, width, look.small, look.fine)
        y += banner.height + u(8) if banner else 0
        bottom -= caption.height + u(6) if caption else 0
        body = _compose(s, width, bottom - y, look, _hour_strip(s, width, look, 9), pictures=False)
        if not body.lost and not (n > FEW and body.blocks[-1].flaws):
            break
    else:
        if n <= FEW and need > u(262):  # it takes too much: a drawn picture can be narrower
            raise _WrongShape
        return _timetable(s, look)
    _draw_picture(s, (0, 0, pw, s.h))
    y = _masthead(s, x0, x1, u(14), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + u(9)
    if banner:
        banner.draw(x0, y)
        y += banner.height + u(8)
    _foot(s, x0, x1, look)
    if caption:
        caption.draw(x0, bottom + u(4))
    _lay(s, body, x0, y, bottom, width, look)


def _timetable(s: Sheet, look: Look) -> None:
    """7 inches lying, in colour, on a full day: no picture, the plans across the whole page."""
    u = s.u
    x0, x1 = u(20), s.w - u(20)
    width = x1 - x0
    y = _masthead(s, x0, x1, u(14), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + u(8)
    if banner := _small_banner(s, width, look, u(28)):
        banner.draw(x0, y)
        y += banner.height + u(8)
    bottom = _foot(s, x0, x1, look)
    body = _compose(s, width, bottom - y, look, None, pictures=False, columns=2 if len(s.e.plans) > FEW else 1)
    _lay(s, body, x0, y, bottom, width, look)


def _poster_tall(s: Sheet) -> None:
    """7 inches upright, in colour: the picture fills the top to the edges, the day is under it."""
    look, u = _small_look(s), s.u
    x0, x1 = u(22), s.w - u(22)
    width = x1 - x0
    bottom = _foot(s, x0, x1, look)
    caption = _caption(s, width, look.small, look.fine)
    under = caption.height + u(6) if caption else 0
    banner = _small_banner(s, width, look, u(32))
    high = _masthead(Sheet(s.e, s.panel), x0, x1, 0, look) + look.thick + u(9) + (banner.height + u(8) if banner else 0)
    body = _compose(s, width, bottom - high - u(14), look, _hour_strip(s, width, look, 9), under=under,
                    floor=_tall_enough(s, s.w))  # fmt: skip
    if caption and not body.picture:
        raise _WrongShape
    y = 0
    if body.picture:
        y = min(body.picture + look.gap, max(round(s.h * 0.6), _tall_enough(s, s.w)), _low_enough(s, s.w))
        _draw_picture(s, (0, 0, s.w, y))
        if caption:
            caption.draw(x0, y + u(4))
            y += under
    y = _masthead(s, x0, x1, y + u(14), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + u(9)
    if banner:
        banner.draw(x0, y)
        y += banner.height + u(8)
    _lay(s, body, x0, y, bottom, width, look)


def _slab(s: Sheet) -> None:
    """Lying, without colour or very small: the day, the temperature and the weather in white on a black slab; the
    plans on the paper beside it, with an engraving under them when there is room."""
    look, u = _small_look(s), s.u
    sw, pad = min(u(262), round(s.w * 0.48)), u(20)
    s.d.rectangle((0, 0, sw - 1, s.h - 1), fill=ink.BLACK)
    inner = sw - 2 * pad
    day = Line(words.weekday(s.e.day, s.lang), HEAD, _day_size(s, inner, u(60)))
    base = u(15) + max(_rise(day), round(day.px * 0.7))
    _on(s, day, pad, base, ink_name="white", kind="title")
    base += round(day.px * 0.2)
    sizes = [u(z) for z in (26, 24, 22, 20)]
    date = _biggest(f"{words.day_month(s.e.day, s.lang)} {s.e.day.year}", HEAD, sizes, inner, 1)[0]
    if date.whole:
        date = _biggest(words.day_month(s.e.day, s.lang), HEAD, sizes, inner, 1)[0]
    base += round(date.px * 0.9)
    _on(s, date, pad, base, ink_name="white", kind="title")
    y = base + u(11)

    low = s.h - u(14) - round(look.fine * 0.22)
    made = Line(words.made(s.e.made, s.e.day, s.lang), STRONG, look.fine)
    _on(s, made, pad, low, ink_name="white", kind="small")
    if credit := _credit(s, look.fine, inner):
        low -= round(look.fine * 1.25)
        _on(s, credit, pad, low, ink_name="white", kind="small")
    low -= round(look.fine * 0.95)

    big = s.caps(CAPS)
    if w := s.e.weather:
        s.rule(pad, y, sw - pad, look.thin, "white")
        high, _ = _temperatures(s)
        for large in (1.1, 1.0):
            temp = Line(words.degrees(high), HEAD, round(big * large))
            size = min(u(92), inner - temp.width - u(4))
            if size >= u(66):
                break
        base = y + u(13) + round(temp.px * 0.69)
        if _known(w.condition) and size >= u(40):
            s.icon(w.condition, sw - pad - size, base - round(temp.px * 0.34) - size // 2, size, True, True)
        _on(s, temp, pad, base, ink_name="white", kind="title")
        y = base + u(14)
        for line in _balance(words.weather_line(w, s.e.day, s.lang), SERIF, max(look.small, u(20)), inner, 2):
            if y + _high(line.px) <= low:
                s.write(line, pad, y, ink_name="white", kind="text")
                y += _high(line.px)
    else:  # the empty slab carries the number of the date
        s.rule(pad, y, sw - pad, look.thin, "white")
    week = Line(s.say("week", n=s.e.day.isocalendar().week), SANS, look.small)
    if y + u(6) + _high(look.small) <= low:
        low -= round(look.small * 0.3)
        place, face = _clean(s.e.place, STRONG)
        line = Line(place, face, look.small)
        x = pad
        if place and line.width + look.small + week.width <= inner:
            _on(s, line, x, low, ink_name="white", kind="small")
            x += line.width + look.small * 2 // 3
        _on(s, week, x, low, ink_name="white", kind="small")
        low -= look.small + u(3)
        s.rule(pad, low, sw - pad, look.thin, "white")
        low -= u(8)
    if not s.e.weather:
        number = Line(str(s.e.day.day), HEAD, max(big, min(u(190), round((low - y) / 0.95))))
        base = y + (low - y + round(number.px * 0.68)) // 2
        _on(s, number, sw // 2, base, ink_name="white", anchor="m", kind="title")
    strip = _hour_strip(s, inner, look, 5, white=True)
    if strip and y + strip.height + u(6) <= low:
        strip.draw(pad, low - strip.height)

    x0, x1 = sw + u(22), s.w - u(18)
    width = x1 - x0
    y, bottom = u(14), s.h - u(14)
    if (_aspect(s) or 9) < 0.95 and len(s.e.plans) <= 3:  # an upright photo stands at the edge, as high as the page
        for wide in (330, 270, 230) if not s.e.plans else (220,):
            wide = min(max(u(wide), _wide_enough(s, s.h)), _widest(s, s.h))
            if _slab_words(s, look, x0, width + u(18) - wide - u(20), y, bottom, True):
                return _draw_picture(s, (s.w - wide, 0, s.w, s.h))
    _slab_words(s, look, x0, width, y, bottom, False)


def _slab_words(s: Sheet, look: Look, x0: int, width: int, y: int, bottom: int, beside: bool) -> bool:
    """What stands on the paper: beside an upright photo, when there is room for all of it there, or over a picture."""
    u = s.u
    if beside and width < u(230):
        return False
    banner, trouble = _small_banner(s, width, look, u(32)), _trouble(s, width, look)
    top = y + (banner.height + u(10) if banner else 0)
    low = bottom - (trouble.height + u(8) if trouble else 0)
    if beside:
        caption = _caption(s, width, look.small, look.fine)
        end = low - (caption.height + u(6) if caption else 0)
        body = _compose(s, width, end - top, look, None, pictures=False)
        if body.lost or (s.e.plans and body.blocks[0].flaws) or (banner and banner.flaws):
            return False
        if caption:
            caption.draw(x0, end + u(6))
        _lay(s, body, x0, top, end, width, look)
    else:
        _with_engraving(s, x0, top, low, width, look, None)
    if banner:
        banner.draw(x0, y)
    if trouble:
        trouble.draw(x0, bottom - trouble.height)
    return True


def _with_engraving(s: Sheet, x0: int, y: int, bottom: int, width: int, look: Look, hours: Block | None,
                    body: Body | None = None) -> None:  # fmt: skip
    """The plans and notes, and the picture at the foot when there is room for it."""
    caption = _caption(s, width, look.small, look.fine)
    under = caption.height + s.u(4) if caption else 0
    body = body or _compose(s, width, bottom - y, look, hours, under=under, floor=_tall_enough(s, width))
    if _aspect(s) is not None and not body.picture:
        if len(s.e.plans) <= 3 and _photo_and_hours(s, x0, y, bottom, width, look):
            return
        raise _WrongShape
    if body.picture:
        ph = min(body.picture, _low_enough(s, width))
        end = bottom - under
        _draw_picture(s, (x0, end - ph, x0 + width, end))
        if caption:
            caption.draw(x0, end + s.u(4))
        bottom = end - ph - look.gap // 2
    _lay(s, body, x0, y, bottom, width, look)


def _photo_and_hours(s: Sheet, x0: int, y: int, bottom: int, width: int, look: Look) -> bool:
    """An upright photo that would be too high across the page: the day's hours stand beside it, equally high."""
    aspect, gutter = _aspect(s), s.u(16)
    if aspect is None or aspect >= 0.95:
        return False
    caption = _caption(s, width, look.small, look.fine)
    low = bottom - (caption.height + s.u(4) if caption else 0)
    notes = _notes(s, width, look)
    for setting in _FEW:
        plans = _plans(s, width, low - y, look, (setting,))
        top = [b for b in (plans, notes) if b]
        high = low - y - _tall(top, look.gap) - look.gap
        pw = min(width - gutter - round(look.small * 10.4), _widest(s, high))
        if plans.left_out or plans.flaws or pw < _wide_enough(s, high) or pw * high < s.w * s.h * 0.16:
            continue
        side = width - pw - gutter
        table = _hour_rows(s, side, look, high // round(look.small * 1.95), high)
        if table is None or side > width * 0.45 or not high * 0.8 <= table.height <= high:
            continue
        _stack(s, top, x0, y, low - high - look.gap, width, look, 1.7)
        s.rule(x0, low - high - look.gap // 2, x0 + width, look.thin)
        _draw_picture(s, (x0, low - high, x0 + pw, low))
        table.draw(x0 + pw + gutter, low - high)
        if caption:
            caption.draw(x0, low + s.u(4))
        return True
    return False


def _gazette(s: Sheet) -> None:
    """Black and white or grey, upright: a small paper in one column. The weekday in the middle between rules, a band
    with the weather, the plans, and an engraving at the foot. A full day gets the shorter masthead of the posters."""
    look, u = _small_look(s), s.u
    x0, x1 = u(18), s.w - u(18)
    width, mid = x1 - x0, s.w // 2
    big = s.caps(CAPS)
    bottom = s.h - u(14)
    trouble = _trouble(s, width, look)
    if trouble:
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= u(8)
    banner = _small_banner(s, width, look, u(32))
    caption = _caption(s, width, look.small, look.fine)
    under = caption.height + u(4) if caption else 0
    hours = _hour_strip(s, width, look, 9)

    base = u(14) + round(look.small * 0.72)
    _imprint(s, x0, x1, base, look)
    y = base + u(7)
    s.rule(x0, y, x1, look.thin)
    y += look.thin
    extra = banner.height + u(10) if banner else 0
    w = s.e.weather
    px = _day_size(s, width, u(94))
    day = Line(words.weekday(s.e.day, s.lang), HEAD, px)
    grand = u(10) + _rise(day) + round(px * 0.2) + u(24) + u(14) + look.thick + look.thin + u(3)
    grand += u(82) if w else u(8)
    body = _compose(s, width, bottom - y - grand - extra, look, hours, under=under, floor=_tall_enough(s, width))
    if (body.picture or not (s.e.plans or caption)) and px >= big * 0.97:
        base = y + u(10) + _rise(day)
        _on(s, day, mid, base, anchor="m", kind="title")
        date = Line(f"{words.day_month(s.e.day, s.lang)} {s.e.day.year}", HEAD, u(26))
        base += round(px * 0.2) + round(date.px * 0.84)
        _on(s, date, mid, base, anchor="m", kind="title")
        y = base + u(10)
        s.rule(x0, y, x1, look.thick)
        y += look.thick + max(1, u(2))
        s.rule(x0, y, x1, look.thin)
        y += look.thin
        if w:
            _weather_band(s, x0, x1, y, u(74), look)
            y += u(74)
            s.rule(x0, y, x1, look.thin)
        y += u(8)
    else:
        y = _masthead(s, x0, x1, y + u(11), look)
        s.rule(x0, y, x1, look.thick)
        y += look.thick + u(8)
        body = _compose(s, width, bottom - y - extra, look, hours, under=under, floor=_tall_enough(s, width))
    if banner:
        banner.draw(x0, y)
        y += extra
    _with_engraving(s, x0, y, bottom, width, look, hours, body)


def _weather_band(s: Sheet, x0: int, x1: int, y: int, height: int, look: Look) -> None:
    """A picture of the weather, the highest temperature, and the weather in words."""
    w, u, mid = s.e.weather, s.u, y + height // 2
    high, _ = _temperatures(s)
    temp = Line(words.degrees(high), HEAD, s.caps(CAPS))
    size = u(70) if _known(w.condition) else 0
    if size:
        s.icon(w.condition, x0, mid - size // 2, size)
    _on(s, temp, x0 + (size + u(8) if size else 0), mid + round(temp.px * 0.34), kind="title")
    tx = x0 + size + temp.width + u(24)
    room = x1 - tx
    said = _balance(words.weather_line(w, s.e.day, s.lang), SERIF, max(look.small, u(20)), room, 2)
    if said and said[-1].whole:
        said = _balance(words.weather_line(w, s.e.day, s.lang), SERIF, look.small, room, 3)
    more = _wrap(_details(s).capitalize(), SANS, look.small, room, 1)
    more = [] if (more and more[0].whole) or len(said) > 2 else more
    ty = mid - sum(_high(x.px) for x in said + more) // 2
    for line in said + more:
        s.write(line, tx, ty, kind="text")
        ty += _high(line.px)


def _inches(panel: Panel) -> float:
    return math.hypot(panel.width, panel.height) / panel.ppi


def _layout(panel: Panel) -> Callable[[Sheet], None]:
    if _inches(panel) >= 9.5:
        return _spread if panel.landscape else _broadsheet
    if panel.landscape and min(panel.width / 720, panel.height / 420) * 127 < panel.ppi:
        return _slab
    if panel.inks == Inks.SIX:
        return _poster_wide if panel.landscape else _poster_tall
    return _slab if panel.landscape else _gazette


def render(edition: Edition, panel: Panel, again: bool = False) -> Page:
    """The morning page for this panel. When a birthday found no room, the page is made again with it at the foot;
    without the photo when that cannot be read, or cannot fill any place on the page."""
    s = Sheet(edition, panel)
    s.must_tell = again
    try:
        _layout(panel)(s)
    except _WrongShape:
        return render(replace(edition, photo=None), panel, again)
    except (OSError, ValueError, SyntaxError):
        if edition.photo is None:
            raise
        log.warning("The photo for the morning page can not be read: %s", edition.photo.path, exc_info=True)
        return render(replace(edition, photo=None), panel, again)
    if not s.birthdays_told and not again:
        return render(edition, panel, again=True)
    s.finish()
    return Page(s.im, s.placed, s.picture, s.left_out)
