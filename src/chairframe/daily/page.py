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
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from ..weathercard import CONDITIONS
from . import art, ink, words
from .model import Edition, Inks, Kind, Page, Panel, Placed, Plan, Special

log = logging.getLogger(__name__)

HEAD, SERIF, SANS, STRONG = "Headline", "Serif", "Sans", "SansStrong"
_FONTS = Path(__file__).parent / "fonts"
SMALLEST_PT = 8.2  # no type is smaller than this on any panel (1/72 inch)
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
        cut = " ".join(parts)
    return cut.rstrip(" ,.;:-–·/(") + "…"


def _wrap(raw: str, face: str, px: int, width: int, lines: int = 1, default: str = "") -> list[Line]:
    """The text on at most this many lines. The last one is shortened when there is more (and then has the whole)."""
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
    if whole:
        return max(whole, key=lambda t: t[0].px * (1 - 0.18 * (len(t) - 1)))
    return tries[-1]


# ---- the sheet ----


class Sheet:
    """The page while it is made."""

    def __init__(self, edition: Edition, panel: Panel) -> None:
        self.e, self.panel = edition, panel
        self.w, self.h = panel.width, panel.height
        self.lang = edition.language
        self.im = Image.new("RGB", (self.w, self.h), ink.WHITE)
        self.d = ImageDraw.Draw(self.im)
        self.placed: list[Placed] = []
        self.picture: tuple[int, int, int, int] | None = None
        self.left_out = 0

    @property
    def colour(self) -> bool:
        return self.panel.inks == Inks.SIX

    def pt(self, points: float) -> int:
        """Pixels for a type size in points, never under the smallest."""
        return round(max(points, SMALLEST_PT) * self.panel.ppi / 72)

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
        if self.panel.inks == Inks.GREY4:
            shades = ("light", "dark", "black") if name == "black" else ("dark", "light", "white")
            for level, shade in enumerate(shades, 1):
                self.im.paste(ink.NAMES[shade], (left, y), glyphs.point([255 * (v == level * 85) for v in range(256)]))
        else:
            self.im.paste(ink.NAMES[name], (left, y), glyphs)
        at = (left, y, left + glyphs.width, y + glyphs.height)
        self.placed.append(Placed(line.text, at, kind, name, line.whole))
        return line.width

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
        im = art.weather_icon(condition, size, self.panel.inks, daytime)
        self.im.paste(ImageChops.invert(im) if inverted else im, (x, y))


# ---- blocks ----


@dataclass(slots=True)
class Block:
    height: int
    draw: Callable[[int, int], None]
    left_out: int = 0
    flaws: int = 0  # titles shortened, or with a word divided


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


def _meta(s: Sheet, plan: Plan, width: int, px: int) -> list[tuple[Line, str]]:
    """Whose plan, and where: "Emma  Bjølsen skole"."""
    out: list[tuple[Line, str]] = []
    who = _wrap(plan.who, STRONG, px, width // 2)
    if who:
        out.append((who[0], plan.ink))
        width -= who[0].width + px // 2
    if place := _wrap(plan.place, SANS, px, width):
        out.append((place[0], "black"))
    return out


def _plan_row(s: Sheet, plan: Plan, width: int, look: Look, st: Setting, column: int, lead: bool,
              names: bool = True) -> Block:  # fmt: skip
    start, end = words.when(plan, s.e.day, s.e.made, s.lang)
    title_px = max(round((look.lead * st.lead) if lead else look.text * st.title), look.small + 1)
    small, single = look.small, st.single and not lead
    indent = look.bar + round(look.bar * 1.9) + column + round(look.text * 0.45)
    room = width - indent
    meta = [] if single else _meta(s, plan, room, small)
    face = HEAD if title_px >= 30 else SERIF
    default = s.say("untitled")
    if single:
        name = _whose(plan, small, room) if names else None
        titles = _wrap(plan.title, face, title_px, room - (name.width + small if name else 0), st.lines, default)
    elif lead:
        least = min(title_px, round(look.text * st.title * 1.1))  # always larger than the other plans
        sizes = [max(least, round(title_px * f)) for f in (1, 0.92, 0.84, 0.76, 0.66)]
        titles = _lead(plan.title, face, sizes, room, 2 if st.single else st.lines + 1, default)
    else:
        titles = _wrap(plan.title, face, title_px, room, st.lines, default)
    used = titles[0].px
    high = _high(used) * len(titles)
    below = bool(meta) and not single
    height = high + (_high(small) if below else 0)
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
        if single and name:
            s.write(name, x + width, y + base - round(small * _BASE), ink_name=plan.ink, anchor="r", kind="small")
        elif below:
            mx = x + indent
            for line, colour in meta:
                mx += s.write(line, mx, y + high, ink_name=colour, kind="small") + small // 2

    flaws = sum(bool(x.whole) or x.text.endswith("-") for x in titles)
    return Block(height, draw, flaws=min(1, flaws))


def _whose(plan: Plan, px: int, room: int) -> Line | None:
    """The name at the end of a plan on one line, or none when only a stump of it would fit."""
    name = next(iter(_wrap(plan.who, STRONG, px, room // 4)), None)
    return None if name and name.whole and len(name.text) < 6 else name


def _split(e: Edition, lang) -> tuple[list[Plan], int]:
    """The plans in the order they are shown, and which of them leads: the first with a clock time."""
    times = [words.when(p, e.day, e.made, lang) for p in e.plans]
    lead = next((i for i, t in enumerate(times) if t[0]), None)
    if lead is None:
        lead = next((i for i, t in enumerate(times) if t[1]), 0)
    return list(e.plans), lead


def _column(s: Sheet, plans: list[Plan], look: Look, st: Setting, lead: int | None) -> int:
    """How wide the column of times is."""
    most = 0
    for i, p in enumerate(plans):
        start, end = words.when(p, s.e.day, s.e.made, s.lang)
        if start:
            px = round(look.lead * st.lead) if i == lead else round(look.text * st.title * 0.92)
            most = max(most, _wide(start, HEAD if i == lead else STRONG, max(px, look.small)))
            if end and (i == lead or not st.single):
                most = max(most, _wide(end, SANS, look.small))
        else:
            most = max(most, _wide(end or s.say("all_day"), STRONG, look.small))
    return most


def _plans(s: Sheet, width: int, room: int, look: Look, settings: Sequence[Setting] = SETTINGS,
           columns: int = 1) -> Block:  # fmt: skip
    """Today's plans in the roomiest setting that fits. When none does: as many as fit, and "and 4 more"."""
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
    best = None  # the roomiest where every title is whole; or else where most are
    for st in settings:
        between = round(look.text * st.title * st.between)
        col = _column(s, plans, look, st, lead)
        room_for = each - look.bar - round(look.bar * 1.9) - col - round(look.text * 0.45)
        names = all(_whose(p, look.small, room_for) for p in plans if _clean(p.who, STRONG)[0])  # all or none
        rows = [_plan_row(s, p, each, look, st, col, i == lead, names) for i, p in enumerate(plans)]
        parts = _flow([r.height for r in rows], between, room, columns)
        flaws = sum(r.flaws for r in rows)
        if parts is not None and (best is None or (flaws < best[0] and st.single == best[5])):
            best = flaws, between, col, rows, parts, st.single
            if not flaws:
                break
    if best:
        flaws, between, col, rows, parts, _ = best
    more = 0
    if parts is None:  # keep the lead; leave out from the end, and more than a few all-day plans
        order = [i for i in range(len(plans)) if i != lead]
        kept = [lead]
        line_h = _high(look.small) + between
        for i in order:
            trial = sorted([*kept, i])
            if _flow([rows[k].height for k in trial] + [line_h - between], between, room, columns) is None:
                break
            kept = trial
        more = len(plans) - len(kept)
        rows = [rows[k] for k in kept]
        rows.append(_more(s, more, look, look.bar + round(look.bar * 1.9) + col + round(look.text * 0.45)))
        parts = _flow([r.height for r in rows], between, room, columns) or [len(rows)]

    heights, i = [], 0
    for n in parts:
        heights.append(sum(r.height for r in rows[i : i + n]) + between * max(0, n - 1))
        i += n

    def draw(x: int, y: int) -> None:
        i = 0
        for c, n in enumerate(parts):
            cy = y
            for r in rows[i : i + n]:
                r.draw(x + c * (each + gutter), cy)
                cy += r.height + between
            i += n
            if c:
                mid = x + c * (each + gutter) - gutter // 2
                s.rule(mid, y, mid + look.thin, max(heights))

    return Block(max(heights), draw, more, flaws)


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
    more = len(plans) - len(shown)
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


def _birthdays(s: Sheet, width: int, look: Look, most: int) -> Block | None:
    """The birthdays to come. Today's are in the banner."""
    lines: list[Line] = []
    for b in [b for b in s.e.birthdays if b.day > s.e.day][:most]:
        name = _clean(b.name, SANS)[0]
        lines += _wrap(words.birthday_line(b, s.e.day, s.lang, name or None), SANS, look.small, width, 2)
    if not lines:
        return None
    head = _heading(s, s.say("birthdays"), width, look.text)

    def draw(x: int, y: int) -> None:
        head.draw(x, y)
        for i, line in enumerate(lines):
            s.write(line, x, y + head.height + look.small // 5 + i * _high(look.small), kind="small")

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


def _hour_rows(s: Sheet, width: int, look: Look, most: int) -> Block | None:
    """The day's hours as a table: the hour, the weather, the temperature and the rain."""
    hours = _pick_hours(s, most)
    if not hours:
        return None
    px = look.small
    size = round(px * 1.75)
    step = round(px * 1.95)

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
                word = _wrap(words.condition(d.condition, s.lang), SANS, px, width - round(px * 12.6))
                if word:
                    s.write(word[0], x + round(px * 7.8), ty, kind="small")
            s.write(Line(words.degrees(d.high), STRONG, px), x + width, ty, anchor="r", kind="small")
            if d.low is not None:
                s.write(Line(words.degrees(d.low), SANS, px), x + width - round(px * 2.3), ty, anchor="r", kind="small")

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


def _trouble(s: Sheet, width: int, px: int, most: int) -> Block | None:
    """What is missing, in plain words, beside a small warning sign."""
    lines: list[tuple[Line, bool]] = []
    for text in s.e.trouble[:most]:  # up to two lines each: the end matters too ("The plans are from yesterday")
        told = _wrap(text, SANS, px, width - round(px * 1.4), min(2, most + 1 - len(lines)))
        lines += [(line, i == 0) for i, line in enumerate(told)]
        if len(lines) > most:
            break
    if not lines:
        return None

    def draw(x: int, y: int) -> None:
        for i, (line, first) in enumerate(lines):
            top = y + i * _high(px)
            base, side = top + round(px * _BASE), round(px * 0.86)
            if first:
                s.d.polygon([(x, base), (x + side, base), (x + side // 2, base - side)], fill=ink.NAMES[s.ink("red")])
            s.write(line, x + round(px * 1.4), top, kind="small")

    return Block(_high(px) * len(lines), draw)


def _banner_words(s: Sheet) -> tuple[str, str]:
    """What matters today, in large and in small letters: special days first, then birthdays."""
    e = s.e
    names = [(sp, words.special_name(replace(sp, name=_clean(sp.name, HEAD)[0]), e.day, s.lang)) for sp in e.special]
    names = [(sp, n) for sp, n in names if n]
    born = [b for b in e.birthdays if b.day == e.day]
    told = " ".join(sp.name.lower() for sp in e.special if sp.scene == "birthday")
    parties = [words.birthday_line(b, e.day, s.lang, _clean(b.name, HEAD)[0] or None) for b in born
               if not (b.name and b.name.lower() in told)]  # fmt: skip
    if names:
        first, large = names[0]
        rest = [n for _, n in names[1:]] + parties
        return large, s.say("also", what=words.join(rest, s.lang)) if rest else words.greeting(first, e.day, s.lang)
    if parties:
        party = Special("", scene="birthday")
        return words.join(parties, s.lang), words.greeting(party, e.day, s.lang) if len(parties) == 1 else ""
    return "", ""


def _banner(s: Sheet, width: int, look: Look, px: int, lines: int = 2) -> Block | None:
    """The one red thing on the page (black without colours): what matters today."""
    large, small = _banner_words(s)
    if not large:
        return None
    pad = round(px * 0.5)
    inner = width - 2 * pad
    top = _biggest(large, HEAD, [px, round(px * 0.85), max(look.small, round(px * 0.7))], inner, lines)
    under = _wrap(small, STRONG, max(look.small, round(px * 0.42)), inner, 2 if lines > 1 else 1)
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

    return Block(height, draw)


def _has_scene(s: Sheet) -> bool:
    return bool(s.e.special) and (s.e.photo is None or any(sp.scene for sp in s.e.special))


def _draw_picture(s: Sheet, box: tuple[int, int, int, int]) -> None:
    """The one picture: the special day's own, a photo, or a landscape for the season and the weather."""
    e = s.e
    size = (box[2] - box[0], box[3] - box[1])
    if _has_scene(s):
        im = art.special(next((sp for sp in e.special if sp.scene), e.special[0]), e.day, size, s.panel.inks)
    elif e.photo is not None:
        im = art.photo(e.photo.path, size, s.panel.inks, s.panel.ppi)
    else:
        im = art.scenery(e.weather, e.day, size, s.panel.inks)
    s.im.paste(im, box[:2])
    s.picture = box


def _caption(s: Sheet, width: int, px: int) -> Block | None:
    """The photo's title and who made it."""
    p = s.e.photo
    if p is None or _has_scene(s):
        return None
    title, credit = _wrap(p.title, STRONG, px, width), _wrap(p.credit, SANS, px, width)
    if not title and not credit:
        return None
    space = px * 2 // 3
    beside = bool(title and credit) and title[0].width + space + credit[0].width <= width

    def draw(x: int, y: int) -> None:
        for line in title + credit:
            s.write(line, x, y, kind="small")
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
    spare = max(0, free - gap * (len(real) - 1)) if pinned < len(real) else 0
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


def _fill(makers: Sequence[Callable[[], Block | None]], room: int, gap: int) -> list[Block | None]:
    """The blocks that fit, tried in order of importance; None for the others."""
    out: list[Block | None] = []
    for make in makers:
        b = make()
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
    return Look(max(s.pt(0), round(small * scale)), round(text * scale), round(lead * scale), round(44 * scale),
                max(4, round(9 * scale)), max(1, round(2 * scale)), max(3, round(7 * scale)))  # fmt: skip


def _broadsheet(s: Sheet) -> None:
    """13 inches upright: a front page. Weekday and temperature across the top, the picture under them, the plans in
    the wide column and the weather in the narrow one. On a packed day the picture moves into the narrow column."""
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
    if trouble := _trouble(s, width, look.small, 3):
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= gap // 2

    side = round(306 * k)
    main = width - side - gap
    caption = _caption(s, width, look.small)
    under = (caption.height + round(8 * k) if caption else 0) + round(34 * k)
    scene, portrait = _has_scene(s), _upright_photo(s)
    least, most = round((490 if scene else 420) * k), round((860 if scene or not s.e.plans else 700) * k)
    beside = round((430 if s.e.plans else 330 if s.e.weather else 170) * k)  # the weather column wants this much
    if portrait and not s.e.plans:  # nothing else to tell: the photo has the wide column
        words_under = _plans(s, main, 10**6, look)
        told = _caption(s, main, look.small)
        low = bottom - words_under.height - gap // 2 - (told.height + round(8 * k) if told else 0)
        _draw_picture(s, (x0, y, x0 + main, low))
        if told:
            told.draw(x0, low + round(8 * k))
        words_under.draw(x0, bottom - words_under.height)
        sx = x1 - side
        s.rule(sx - gap // 2, y, sx - gap // 2 + look.thin, bottom - y)
        makers = [lambda: _hours(s, side, look), lambda: _tomorrow(s, side, look, 3),
                  lambda: _birthdays(s, side, look, 3), lambda: _day_rows(s, side, look, 4),
                  lambda: _moon(s, side, look)]  # fmt: skip
        _stack(s, _fill(makers, bottom - y, gap), sx, y, bottom, side, look, 1.6)
        return
    if portrait:
        side = round(400 * k)
        main = width - side - gap
    column = _plans(s, main, bottom - y, look)
    if column.left_out:  # more plans than one column holds
        return _all_across(s, look, x0, width, y, bottom, under, k)
    if not portrait:  # the picture across the page, as long as no plan loses by it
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
                return _columns(s, look, x0, main, side, y + under, bottom, SETTINGS[SETTINGS.index(st) :], None)
    _columns(s, look, x0, main, side, y, bottom, SETTINGS, round(side * (1.35 if portrait else 1.0)))


def _all_across(s: Sheet, look: Look, x0: int, width: int, y: int, bottom: int, under: int, k: float) -> None:
    """A day with very many plans: two columns of them over the whole page, and a strip of a picture if that hides
    none. The hours have to go."""
    strip = round(190 * k)
    plans = _plans(s, width, bottom - y - strip - under, look, SETTINGS[2:], 2)
    alone = _plans(s, width, bottom - y, look, SETTINGS[2:], 2)
    if plans.left_out or plans.flaws > alone.flaws:
        plans = alone
    else:
        strip = min(round(480 * k), bottom - y - under - plans.height)
        _draw_picture(s, (x0, y, x0 + width, y + strip))
        if caption := _caption(s, width, look.small):
            caption.draw(x0, y + strip + round(8 * k))
        y += strip + under
    _stack(s, [plans], x0, y, bottom, width, look)


def _columns(s: Sheet, look: Look, x0: int, main: int, side: int, y: int, bottom: int, settings: Sequence[Setting],
             picture: int | None) -> None:  # fmt: skip
    """The plans in the wide column, and beside them the weather (under the picture, when that is here too)."""
    gap = look.gap
    sx = x0 + main + gap
    s.rule(x0 + main + gap // 2, y, x0 + main + gap // 2 + look.thin, bottom - y)
    left = _plans_and_tomorrow(s, main, bottom - y, look, settings)
    days = None if s.e.plans else _day_rows(s, main, look, 3)  # a quiet day has room for them here
    if days and _tall([*left, days], gap) <= bottom - y:
        left.append(days)
    else:
        days = None
    _stack(s, left, x0, y, bottom, main, look)
    if picture:
        _draw_picture(s, (sx, y, sx + side, y + picture))
        y += picture
        if caption := _caption(s, side, look.small):
            caption.draw(sx, y + look.small // 3)
            y += caption.height + look.small // 3
        y += gap * 2 // 3
    makers = [lambda: _hours(s, side, look), lambda: _birthdays(s, side, look, 3),
              lambda: None if days else _day_rows(s, side, look, 4), lambda: _moon(s, side, look)]  # fmt: skip
    got = _fill(makers, bottom - y, gap)
    _stack(s, [got[i] for i in (0, 2, 1, 3)], sx, y, bottom, side, look, 1.6)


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
    rx = x0 + left + gutter
    right = x1 - rx
    s.rule(rx - gutter // 2, top, rx - gutter // 2 + look.thin, bottom - top)

    y = _nameplate(s, x0, x0 + left, top - round(14 * k), round(158 * k), round(56 * k), look)
    if banner := _banner(s, left, look, round(56 * k)):
        banner.draw(x0, y)
        y += banner.height + round(20 * k)
    low = bottom
    if trouble := _trouble(s, left, look.small, 3):
        low -= trouble.height
        trouble.draw(x0, low)
        low -= gap // 2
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
    if trouble := _trouble(s, x1 - x0, look.small, 3):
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


def _small_look(s: Sheet, k: float) -> Look:
    return Look(s.pt(8.6), max(s.pt(11), round(21 * k)), round(33 * k), round(20 * k), max(4, round(5 * k)),
                max(1, round(k)), max(2, round(3 * k)))  # fmt: skip


def _notes(s: Sheet, width: int, look: Look, tomorrow: bool = True, birthdays: bool = True) -> Block | None:
    """Tomorrow and birthdays, one line each."""
    px, rows = look.small, []
    if tomorrow and s.e.tomorrow:
        p = s.e.tomorrow[0]
        day = replace(s.e, day=s.e.day.fromordinal(s.e.day.toordinal() + 1)).day
        start, _ = words.when(p, day, s.e.made, s.lang)
        title = _clean(p.title, SANS)[0] or s.say("untitled")
        more = len(s.e.tomorrow) - 1
        rows.append((s.say("tomorrow"), f"{start} {title}".strip(), s.say("more", n=more) if more else ""))
    if birthdays and (coming := [b for b in s.e.birthdays if b.day > s.e.day]):
        name = _clean(coming[0].name, SANS)[0]
        rows.append((s.say("birthday"), words.birthday_line(coming[0], s.e.day, s.lang, name or None), ""))
    if not rows:
        return None
    column = max(_wide(a, STRONG, px) for a, _, _ in rows) + round(px * 0.8)
    step = round(px * 1.4)

    def draw(x: int, y: int) -> None:
        for i, (label, text, more) in enumerate(rows):
            tail = Line(more, STRONG, px) if more else None
            s.write(Line(label, STRONG, px), x, y + i * step, kind="small")
            line = _wrap(text, SANS, px, width - column - (tail.width + px if tail else 0), 1)[0]
            used = s.write(line, x + column, y + i * step, kind="small")
            if tail:
                s.write(tail, x + column + used + px // 2, y + i * step, kind="small")

    return Block(step * len(rows), draw)


def _small_body(s: Sheet, x: int, y: int, bottom: int, width: int, look: Look, extras: Sequence[Block | None],
                settings: Sequence[Setting] = SETTINGS) -> None:  # fmt: skip
    """The plans and the smaller blocks under them. The extras give way from the first to the last."""
    left = [b for b in extras if b is not None]
    while True:
        room = bottom - y - _tall([None, *left], look.gap) - (look.gap if left else 0)
        plans = _plans(s, width, room, look, settings[:4] if left else settings)
        if (not plans.left_out and plans.height <= room) or not left:
            break
        left.pop(0)
    if not left and not plans.left_out:  # tight plans can leave room for the last of them after all
        left = [b for b in extras[-1:] if b and plans.height + look.gap + b.height <= bottom - y]
    _stack(s, [plans, *left], x, y, bottom, width, look, 2.0, pinned=len(left))


def _foot(s: Sheet, x0: int, x1: int, bottom: int, look: Look, most: int) -> int:
    """The folio at the bottom, with what is missing above it. Where the room above it ends."""
    y = bottom - _high(look.small)
    _folio(s, x0, x1, y, look.small)
    y -= look.small // 3
    s.rule(x0, y, x1, look.thin)
    if trouble := _trouble(s, x1 - x0, look.small, most):
        y -= trouble.height + look.small // 3
        trouble.draw(x0, y)
    return y - look.gap // 2


def _poster_wide(s: Sheet) -> None:
    """7 inches lying, in colour: the picture fills the left side to the edges, the day is on the right."""
    k = min(s.w / 800, s.h / 480)
    look = _small_look(s, k)
    n = len(s.e.plans)
    if n > 11:
        return _timetable(s, look, k)
    pw = round((400 if n == 0 else 300 if n <= 4 else 250 if n <= 8 else 190) * k)
    if _has_scene(s):
        pw = max(pw, round(270 * k))
    x0, x1 = pw + round(26 * k), s.w - round(24 * k)
    width = x1 - x0
    used = round((8 + 66 * 1.14 + 25 * 1.4 + 10) * k) + look.thick + round(12 * k) + _high(look.small) * 2
    for block in (_banner(s, width, look, round(30 * k), 1), _trouble(s, width, look.small, 2),
                  _caption(s, width, look.small)):  # fmt: skip
        used += block.height + look.gap // 2 if block else 0
    if _plans(s, width, s.h - used, look).left_out:  # the plans come before the picture
        return _timetable(s, look, k)
    _draw_picture(s, (0, 0, pw, s.h))
    y = _nameplate(s, x0, x1, round(8 * k), round(66 * k), round(25 * k), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(10 * k)
    if banner := _banner(s, width, look, round(30 * k), 1):
        banner.draw(x0, y)
        y += banner.height + round(8 * k)
    bottom = _foot(s, x0, x1, s.h - round(12 * k), look, 2)
    if caption := _caption(s, width, look.small):
        bottom -= caption.height
        caption.draw(x0, bottom)
        bottom -= look.gap // 2
    _small_body(s, x0, y, bottom, width, look, _small_extras(s, width, look))


def _small_extras(s: Sheet, width: int, look: Look) -> list[Block | None]:
    extras = [_hour_strip(s, width, look, 9), _notes(s, width, look)]
    return extras if s.e.plans else [_moon(s, width, look), *extras]


def _timetable(s: Sheet, look: Look, k: float) -> None:
    """7 inches lying, in colour, on a packed day: no picture, the plans in two columns across the whole page."""
    x0, x1 = round(24 * k), s.w - round(24 * k)
    width = x1 - x0
    y = _nameplate(s, x0, x1, round(4 * k), round(60 * k), round(24 * k), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(8 * k)
    if banner := _banner(s, width, look, round(28 * k), 1):
        banner.draw(x0, y)
        y += banner.height + round(8 * k)
    bottom = _foot(s, x0, x1, s.h - round(10 * k), look, 1)
    room = bottom - y
    plans = _plans(s, width, room, look, SETTINGS[2:], 2)
    notes = _notes(s, width, look)
    if notes and plans.left_out == 0:
        less = _plans(s, width, room - notes.height - look.gap, look, SETTINGS[2:], 2)
        if less.left_out == 0 and less.flaws <= plans.flaws:
            _stack(s, [less, notes], x0, y, bottom, width, look, 1.6, pinned=1)
            return
    _stack(s, [plans], x0, y, bottom, width, look)


def _poster_tall(s: Sheet) -> None:
    """7 inches upright, in colour: the picture fills the top to the edges, the day is under it."""
    k = min(s.w / 480, s.h / 800)
    look = _small_look(s, k)
    x0, x1 = round(26 * k), s.w - round(26 * k)
    width = x1 - x0
    caption = _caption(s, width, look.small)
    bottom = _foot(s, x0, x1, s.h - round(14 * k), look, 2)
    fixed = round(66 * k * 1.14 + 25 * k * 1.4 + 22 * k) + (caption.height + look.small // 2 if caption else 0)
    banner = _banner(s, width, look, round(34 * k), 2)
    if banner:
        fixed += banner.height + round(8 * k)
    extras = _small_extras(s, width, look)
    body = _tall([_plans(s, width, 10**6, look, SETTINGS[1:2]), *extras], look.gap)
    least, most = round((250 if _has_scene(s) else 150) * k), round(400 * k)
    if fixed + least + body > bottom:
        body = _tall([_plans(s, width, 10**6, look, SETTINGS[3:4]), extras[-1]], look.gap)
    ph = min(most, max(least, bottom - fixed - body - round(10 * k)))
    whole = _plans(s, width, bottom - fixed - round(112 * k), look).flaws  # with the smallest picture
    for smaller in (200, 150, 100, 0):  # the plans come before the picture
        plans = _plans(s, width, bottom - fixed - ph - round(12 * k), look)
        if ph > least or (not plans.left_out and (plans.flaws <= whole or ph <= 100 * k)):
            break
        ph = least = min(ph, round(smaller * k))
    if ph:
        _draw_picture(s, (0, 0, s.w, ph))
    else:
        caption = None
    y = ph
    if caption:
        caption.draw(x0, y + look.small // 2)
        y += caption.height + look.small // 2
    y = _nameplate(s, x0, x1, y + round(2 * k), round(66 * k), round(25 * k), look)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(10 * k)
    if banner:
        banner.draw(x0, y)
        y += banner.height + round(8 * k)
    _small_body(s, x0, y, bottom, width, look, extras)


def _slab(s: Sheet) -> None:
    """7 inches lying, black and white: weekday, temperature and weather in white on a black slab; the plans on the
    paper beside it, with an engraving under them on a quiet day."""
    k = min(s.w / 800, s.h / 480)
    look = _small_look(s, k)
    sw, pad = round(262 * k), round(22 * k)
    s.d.rectangle((0, 0, sw - 1, s.h - 1), fill=ink.BLACK)
    inner = sw - 2 * pad
    y = round(12 * k)
    px = _day_size(s, inner, round(60 * k))
    s.write(Line(words.weekday(s.e.day, s.lang), HEAD, px), pad, y, ink_name="white", kind="title")
    y += round(px * 1.2)
    sizes = [round(z * k) for z in (26, 24, 22, 20)]
    date = _biggest(f"{words.day_month(s.e.day, s.lang)} {s.e.day.year}", HEAD, sizes, inner, 1)[0]
    s.write(date, pad, y, ink_name="white", kind="title")
    y += round(date.px * 1.5)
    low = s.h - round(12 * k) - 2 * _high(look.small)
    s.write(Line(words.made(s.e.made, s.e.day, s.lang), STRONG, look.small), pad, low + _high(look.small),
            ink_name="white", kind="small")  # fmt: skip
    if credit := _credit(s, look.small, inner):
        s.write(credit, pad, low, ink_name="white", kind="small")
        low -= _high(look.small)
    week = Line(s.say("week", n=s.e.day.isocalendar().week), SANS, look.small)
    place = _wrap(s.e.place, SANS, look.small, inner - week.width - look.small)
    s.write(week, pad, low, ink_name="white", kind="small")
    if place:
        s.write(place[0], pad + week.width + look.small * 2 // 3, low, ink_name="white", kind="small")
    low -= round(8 * k)
    s.rule(pad, low, sw - pad, look.thin, "white")
    low -= round(10 * k)
    if w := s.e.weather:
        s.rule(pad, y, sw - pad, look.thin, "white")
        y += round(6 * k)
        high, _ = _temperatures(s)
        for large in (92, 80, 72):  # a cold day has a wide number: leave room for the icon
            temp = Line(words.degrees(high), HEAD, round(large * k))
            size = min(round(96 * k), inner - temp.width - round(4 * k))
            if size >= 62 * k or not _known(w.condition):
                break
        if _known(w.condition) and size >= 40 * k:
            s.icon(w.condition, sw - pad - size, y + round(12 * k) + (round(96 * k) - size) // 2, size, w.daytime, True)
        s.write(temp, pad, y + round((92 * k - temp.px) * _BASE * 0.7), ink_name="white", kind="title")
        y += round(110 * k)
        said = _balance(words.weather_line(w, s.e.day, s.lang), SERIF, look.text, inner, 2)
        for line in said:
            s.write(line, pad, y, ink_name="white", kind="text")
            y += _high(line.px)
        strip = _hour_strip(s, inner, look, 5, white=True)
        if strip and y + strip.height + 6 * k <= low:
            strip.draw(pad, low - strip.height)

    x0, x1 = sw + round(24 * k), s.w - round(22 * k)
    width = x1 - x0
    y, bottom = round(16 * k), s.h - round(16 * k)
    if banner := _banner(s, width, look, round(32 * k), 1):
        banner.draw(x0, y)
        y += banner.height + round(12 * k)
    if trouble := _trouble(s, width, look.small, 2):
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= look.small // 2
    _with_engraving(s, x0, y, bottom, width, look, round(110 * k), round(270 * k))


def _with_engraving(s: Sheet, x0: int, y: int, bottom: int, width: int, look: Look, least: int, most: int,
                    hours: Block | None = None) -> None:  # fmt: skip
    """Plans and notes, and the picture at the foot when at least this much is left for it; the hours above them when
    there is room for those too."""
    notes = _notes(s, width, look)
    if _has_scene(s):  # the special day's own picture is the news of the day
        least = round(least * 1.1)
    caption = _caption(s, width, look.small)
    under = caption.height + look.small // 3 if caption else 0
    fewest = min(_plans(s, width, 10**6, look, (st,)).flaws for st in SETTINGS[:4])
    tries = [(st, h) for h in ((hours, None) if hours else (None,)) for st in SETTINGS[1 if h else 0 : 4]]
    for st, strip in tries:
        plans = _plans(s, width, 10**6, look, (st,))
        free = bottom - y - _tall([strip, plans, notes], look.gap) - look.gap - under
        if free >= least * (1.3 if strip else 1) and (plans.flaws <= fewest or (st, strip) == tries[-1]):
            ph = min(most, free) if s.e.plans else free
            _draw_picture(s, (x0, bottom - under - ph, x1 := x0 + width, bottom - under))
            assert x1 <= s.w
            if caption:
                caption.draw(x0, bottom - caption.height)
            _stack(s, [strip, plans, notes], x0, y, bottom - under - ph - look.gap // 2, width, look, 2.0)
            return
    _small_body(s, x0, y, bottom, width, look, [notes])


def _gazette(s: Sheet) -> None:
    """Black and white or grey, upright: a small paper in one column. The weekday in the middle between rules, a band
    with the weather, the plans, and an engraving at the foot."""
    k = min(s.w / 480, s.h / 800, s.panel.ppi / 125)
    look = _small_look(s, k)
    x0, x1 = round(28 * k), s.w - round(28 * k)
    width, mid = x1 - x0, s.w // 2
    y = round(14 * k)
    y += _folio(s, x0, x1, y, look.small) + round(3 * k)
    s.rule(x0, y, x1, look.thin)
    y += round(2 * k)
    px = _day_size(s, width, round(92 * k))
    s.write(Line(words.weekday(s.e.day, s.lang), HEAD, px), mid, y, anchor="m", kind="title")
    y += round(px * 1.2)
    date = Line(f"{words.day_month(s.e.day, s.lang)} {s.e.day.year}", HEAD, round(30 * k))
    s.write(date, mid, y, anchor="m", kind="title")
    y += round(date.px * 1.36)
    s.rule(x0, y, x1, look.thick)
    y += look.thick + round(2 * k)
    s.rule(x0, y, x1, look.thin)
    y += round(6 * k)
    if w := s.e.weather:
        high, _ = _temperatures(s)
        temp = Line(words.degrees(high), HEAD, round(76 * k))
        size = round(84 * k) if _known(w.condition) else 0
        if size:
            s.icon(w.condition, x0, y + round(2 * k), size, w.daytime)
        s.write(temp, x0 + size + round(12 * k), y - round(4 * k), kind="title")
        tx = x0 + size + temp.width + round(32 * k)
        room = x1 - tx
        said = _balance(words.weather_line(w, s.e.day, s.lang), SERIF, look.text, room, 2)
        more = _wrap(_details(s).capitalize(), SANS, look.small, room, 1)
        ty = y + (round(88 * k) - sum(_high(x.px) for x in said + more)) // 2
        for line in said + more:
            s.write(line, tx, ty, kind="text")
            ty += _high(line.px)
        y += round(92 * k)
        s.rule(x0, y, x1, look.thin)
        y += round(8 * k)
    y += round(4 * k)
    if banner := _banner(s, width, look, round(34 * k), 2):
        banner.draw(x0, y)
        y += banner.height + round(12 * k)
    bottom = s.h - round(18 * k)
    if trouble := _trouble(s, width, look.small, 2):
        bottom -= trouble.height
        trouble.draw(x0, bottom)
        bottom -= look.small // 2
    _with_engraving(s, x0, y, bottom, width, look, round(100 * k), round(340 * k),
                    _hour_strip(s, width, look, 9))  # fmt: skip


def _upright_photo(s: Sheet) -> bool:
    p = s.e.photo
    if p is None or _has_scene(s):
        return False
    with Image.open(p.path) as im:
        w, h = im.size
        if im.getexif().get(0x0112, 1) >= 5:  # lying in the file, upright when shown
            w, h = h, w
    return h > w * 1.1


def _layout(panel: Panel) -> Callable[[Sheet], None]:
    inches = math.hypot(panel.width, panel.height) / panel.ppi
    if inches >= 9.5:
        return _spread if panel.landscape else _broadsheet
    if panel.inks == Inks.SIX:
        return _poster_wide if panel.landscape else _poster_tall
    return _slab if panel.landscape else _gazette


def render(edition: Edition, panel: Panel) -> Page:
    """The morning page for this panel."""
    s = Sheet(edition, panel)
    try:
        _layout(panel)(s)
    except (OSError, ValueError, SyntaxError):
        if edition.photo is None:
            raise
        log.warning("The photo for the morning page can not be read: %s", edition.photo.path, exc_info=True)
        s = Sheet(replace(edition, photo=None), panel)
        _layout(panel)(s)
    return Page(s.im, s.placed, s.picture, s.left_out)
