"""The family calendar on e-ink (docs/family-screens.md): today large, then the week, on one page without scrolling.

    page(view, size, orientation, made_at, lang, next_at) -> Image      upright as people see it, in pure ink colours

`view` is the answer of GET /api/family/view for today and the six days after it. The panel changes a few times a day
and cannot say that it is old, so the page always says when it was made. What does not fit is counted: "+3 more".

Everything is black on white. The panel's few colours are only for the people, who also have their initials. No greys
and no soft edges: the frame would make dots of them.
"""

from __future__ import annotations

import colorsys
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import segno
from PIL import Image, ImageDraw, ImageFont

from ..models import Orientation

FONT = Path(__file__).parent / "fonts" / "FamiljenGrotesk.ttf"

# Just after midnight, or the page says yesterday; before anyone is up; and before the parts of a family's day.
UPDATES = (time(0, 5), time(6, 0), time(12, 0), time(16, 0), time(19, 0))
EARLY = 20 * 60.0  # seconds: a frame that wakes this much before an update gets the page of that update

DAYS_AFTER = 6

Colour = tuple[int, int, int]
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
RED, YELLOW, GREEN, BLUE = (255, 0, 0), (255, 255, 0), (0, 255, 0), (0, 0, 255)
REGULAR, MEDIUM, BOLD = 400, 550, 700
DINNER, CHORE = 112.0, 58.0  # heights
FINE = 4

WORDS: dict[str, dict[str, Any]] = {
    "en": {
        "days": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
        "months": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                   "November", "December"),
        "date": "{day} {month}",
        "nothing": "Nothing planned today",
        "all_day": "All day",
        "until": "until {}",
        "dinner": "Dinner",
        "more": "+{} more",
        "earlier": "+{} earlier",
        "made": "Made at {time}, {weekday} {date}",
        "next": "Next update {}",
        "all": "All",
        "behind": "{}: not up to date",
        "start": "Set up the family calendar",
        "start_how": "Open this address on a phone at home:",
        "let_in": "Let this frame in",
        "let_in_how": "On a phone with the calendar, choose Devices here:",
    },
    "nb": {
        "days": ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"),
        "months": ("januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
                   "november", "desember"),
        "date": "{day}. {month}",
        "nothing": "Ingenting planlagt i dag",
        "all_day": "Hele dagen",
        "until": "til {}",
        "dinner": "Middag",
        "more": "+{} til",
        "earlier": "+{} tidligere",
        "made": "Laget kl. {time}, {weekday} {date}",
        "next": "Neste oppdatering {}",
        "all": "Alle",
        "behind": "{}: ikke oppdatert",
        "start": "Sett opp familiekalenderen",
        "start_how": "Åpne denne adressen på en telefon hjemme:",
        "let_in": "Slipp inn denne rammen",
        "let_in_how": "På en mobil med kalenderen, velg Devices her:",
    },
}  # fmt: skip


# ---- when ----


def next_update(now: float, tz: ZoneInfo) -> float:
    """When the frame should wake for its next page. An update that is only EARLY away is this one."""
    from_ = datetime.fromtimestamp(now + EARLY, tz)
    for days in (0, 1, 2):
        for at in UPDATES:
            t = datetime.combine(from_.date() + timedelta(days=days), at, tz).timestamp()
            if t > from_.timestamp():
                return t
    raise AssertionError("there is always another day")


def page_day(now: float, tz: ZoneInfo) -> date:
    """The day the page is for: a frame that wakes a little before midnight shows the new day."""
    first = datetime.fromtimestamp(now, tz)
    midnight = datetime.combine(first.date() + timedelta(days=1), UPDATES[0], tz).timestamp()
    return first.date() + timedelta(days=1) if midnight - now <= EARLY else first.date()


# ---- who ----


@dataclass(frozen=True, slots=True)
class Mark:
    """A person: an ink, filled or as a ring, and one or two letters. No two people have the same."""

    letters: str
    ink: Colour
    ring: bool = False


def marks(people: Sequence[Mapping[str, Any]]) -> dict[str, Mark]:
    out: dict[str, Mark] = {}
    letters: set[str] = set()
    free = {ring: [BLUE, RED, GREEN, YELLOW, BLACK] for ring in (False, True)}
    for p in people:
        ring = not free[False]
        inks = free[ring] or [BLACK]
        ink = min(inks, key=lambda i: _far(str(p.get("color", "")), i))
        if ink in free[ring]:
            free[ring].remove(ink)
        name = "".join(str(p.get("name", "")).split()) or "?"
        tries = [name[0], *(name[0] + c.lower() for c in name[1:]), *(f"{name[0]}{n}" for n in range(2, 100))]
        found = next(t for t in tries if t.upper() not in letters)
        letters.add(found.upper())
        out[str(p["key"])] = Mark(found[0].upper() + found[1:], ink, ring)
    return out


def _far(color: str, ink: Colour) -> float:
    try:
        rgb = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    except ValueError:
        rgb = [0.0, 0.0, 0.0]
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if ink == BLACK:
        return 0.0 if s < 0.2 or v < 0.2 else 0.4  # what is left, for a colour that has a hue
    if s < 0.2 or v < 0.2:
        return 1.0
    d = abs(h - colorsys.rgb_to_hsv(*(c / 255 for c in ink))[0])
    return min(d, 1 - d)


# ---- drawing ----


@lru_cache(maxsize=64)
def _font(px: int, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT), px)
    f.set_variation_by_axes([weight])
    return f


class Sheet:
    """Drawing in units: 1200 across a 13.3" panel. Letters on a small panel are relatively larger, to stay readable."""

    def __init__(self, size: tuple[int, int]) -> None:
        self.im = Image.new("RGB", size, WHITE)
        self.d = ImageDraw.Draw(self.im)
        self.u = max(0.55, min(size) / 1200)
        self.w, self.h = size[0] / self.u, size[1] / self.u

    def px(self, v: float) -> int:
        return round(v * self.u)

    def width(self, text: str, size: float, weight: int) -> float:
        return _font(self.px(size) * FINE, weight).getlength(text) / FINE / self.u

    def text(
        self, x: float, base: float, text: str, size: float, weight: int, ink: Colour = BLACK, anchor: str = "l"
    ) -> None:
        """`base`: the line the letters stand on."""
        if not text:
            return
        # Drawn FINE times larger and made smaller: at the size itself, Pillow rounds the space between letters
        f = _font(self.px(size) * FINE, weight)
        x0, y0, x1, y1 = (v / FINE for v in f.getbbox(text, anchor=anchor + "s"))
        left, top = math.floor(x0) - 1, math.floor(y0) - 1
        w, h = math.ceil(x1) + 1 - left, math.ceil(y1) + 1 - top
        mask = Image.new("L", (w * FINE, h * FINE), 0)
        ImageDraw.Draw(mask).text((-left * FINE, -top * FINE), text, font=f, fill=255, anchor=anchor + "s")
        hard = mask.reduce(FINE).point([255 if v >= 112 else 0 for v in range(256)])
        self.im.paste(ink, (self.px(x) + left, self.px(base) + top), hard)

    def cut(self, text: str, size: float, weight: int, room: float) -> str:
        """The text, or as much as there is room for."""
        text = " ".join(text.split())
        if self.width(text, size, weight) <= room:
            return text
        while text and self.width(text + "…", size, weight) > room:
            text = text[:-1]
        return text.rstrip(" ,.;:–-") + "…"

    def fit(self, text: str, size: float, weight: int, room: float) -> tuple[str, float]:
        """A little smaller rather than cut."""
        text = " ".join(text.split())
        for s in (size, size * 0.92, size * 0.85):
            if self.width(text, s, weight) <= room:
                return text, s
        return self.cut(text, size * 0.85, weight, room), size * 0.85

    def wrap(self, text: str, size: float, weight: int, room: float, lines: int) -> list[str]:
        out, words = [""], text.split()
        for i, word in enumerate(words):
            longer = f"{out[-1]} {word}".strip()
            if self.width(longer, size, weight) <= room or not out[-1]:
                out[-1] = longer
            elif len(out) == lines:
                out[-1] = " ".join([out[-1], *words[i:]])
                break
            else:
                out.append(word)
        return [self.cut(line, size, weight, room) for line in out]

    def rule(self, x: float, y: float, x1: float, thick: float) -> None:
        self.d.rectangle((self.px(x), self.px(y), self.px(x1) - 1, self.px(y) + max(1, self.px(thick)) - 1), BLACK)

    def mark(self, x: float, middle: float, m: Mark, across: float) -> None:
        """`x`: its left edge."""
        n = self.px(across) | 1
        left, top = self.px(x), self.px(middle) - n // 2
        box = (left, top, left + n - 1, top + n - 1)
        ring = max(2, round(n * 0.11))
        if m.ring:
            self.d.ellipse(box, WHITE, m.ink, ring)
        else:
            self.d.ellipse(box, m.ink)
            if m.ink == YELLOW:
                self.d.ellipse(box, None, BLACK, max(1, round(n * 0.045)))  # light on a light panel
        ink = BLACK if m.ring or m.ink == YELLOW else WHITE
        size = across * (0.66 if len(m.letters) == 1 else 0.5)
        self._centred((left + n / 2), (top + n / 2), m.letters, size, ink)

    def _centred(self, cx: float, cy: float, text: str, size: float, ink: Colour) -> None:
        """In pixels, by the height of the capitals and not of the letters that hang below the line."""
        cap = _font(self.px(size) * FINE, BOLD).getbbox("H", anchor="ls")[1] / FINE
        self.text(cx / self.u, (cy - cap / 2) / self.u, text, size, BOLD, ink, "m")

    def pill(self, x1: float, middle: float, text: str, across: float) -> float:
        """For everyone. Ends at `x1`; answers where it starts."""
        x = x1 - max(across, self.width(text, across * 0.56, BOLD) + across * 0.7)
        box = (self.px(x), self.px(middle - across / 2), self.px(x1), self.px(middle + across / 2))
        self.d.rounded_rectangle(box, self.px(across / 2), WHITE, BLACK, max(2, self.px(across * 0.07)))
        self._centred(self.px(x) + (self.px(x1) - self.px(x)) / 2, self.px(middle), text, across * 0.56, BLACK)
        return x

    def box(self, x: float, middle: float, across: float, ticked: bool) -> None:
        n, left = self.px(across), self.px(x)
        top = self.px(middle) - n // 2
        self.d.rectangle((left, top, left + n, top + n), WHITE, BLACK, max(2, round(n * 0.1)))
        if ticked:
            pts = [(left + n * a, top + n * b) for a, b in ((0.2, 0.52), (0.43, 0.76), (0.98, -0.02))]
            self.d.line(pts, BLACK, max(3, round(n * 0.17)), joint="curve")

    def star(self, x: float, middle: float, across: float) -> None:
        r, cx, cy = across / 2, x + across / 2, middle
        pts = []
        for i in range(10):
            a, far = math.pi * i / 5 - math.pi / 2, r if i % 2 == 0 else r * 0.45
            pts.append(((cx + far * math.cos(a)) * self.u, (cy + far * math.sin(a)) * self.u))
        self.d.polygon(pts, BLACK)


# ---- what is on it ----


@dataclass(frozen=True, slots=True)
class Item:
    """An event on one day."""

    title: str
    at: str  # "17:00", or "" for all day
    until: str  # "18:30", or ""
    place: str
    people: tuple[str, ...]
    over: bool  # when the page was made


def on_day(view: Mapping[str, Any], day: date, made_at: datetime) -> list[Item]:
    d, now, out = day.isoformat(), made_at.strftime("%Y-%m-%dT%H:%M"), []
    for e in view.get("events", ()):
        start, end = str(e["start"]), str(e["end"])
        people = tuple(e.get("people") or ())
        title, place = str(e.get("title", "")), str(e.get("location") or "")
        if e.get("all_day"):
            if start <= d < end or start == d:
                out.append(Item(title, "", "", place, people, False))
            continue
        first, last = start[:10], end[:10]
        if not (first == d or (first < d <= last and end > d + "T00:00")):
            continue
        ends_here = last == d and end != start
        out.append(
            Item(title, start[11:16] if first == d else "", end[11:16] if ends_here else "", place, people, end <= now)
        )
    return sorted(out, key=lambda i: (i.at != "", i.at))  # what is there all day comes first


@dataclass(frozen=True, slots=True)
class Chore:
    title: str
    person: str
    stars: int
    done: bool


def chores_on(view: Mapping[str, Any], day: date) -> list[Chore]:
    d, out = day.isoformat(), []
    order = {str(p["key"]): i for i, p in enumerate(view.get("people", ()))}
    for c in view.get("chores", ()):
        if (
            (c.get("days") and day.weekday() not in c["days"])
            or d < (c.get("from") or "")
            or d > (c.get("until") or "~")
        ):
            continue
        out.append(
            Chore(str(c["title"]), str(c.get("person") or ""), int(c.get("stars") or 0), d in (c.get("done") or {}))
        )
    return sorted(out, key=lambda c: (c.done, order.get(c.person, 99)))


def behind_(account: Mapping[str, Any]) -> bool:
    return account.get("state") not in (None, "", "ok")


# ---- the page ----


@dataclass(frozen=True, slots=True)
class Plan:
    """How much of everything. The first of PLANS that fits is the page."""

    scale: float  # the letters of today's events
    chores: int  # lines
    week: int  # lines a day, at most
    short: bool = False  # events on one line, without the place and the end
    air: float = 0.0  # more height for each event


PLANS = (
    Plan(1.3, 5, 4), Plan(1.15, 4, 3), Plan(1.0, 4, 3), Plan(1.0, 3, 2), Plan(0.9, 3, 2), Plan(0.85, 2, 2),
    Plan(0.9, 3, 2, True), Plan(0.85, 2, 2, True), Plan(0.85, 2, 1, True), Plan(0.8, 1, 1, True),
)  # fmt: skip


class Page(Sheet):
    def __init__(
        self,
        view: Mapping[str, Any],
        size: tuple[int, int],
        made_at: datetime,
        lang: str,
        next_at: datetime | None,
        day: date,
    ) -> None:
        super().__init__(size)
        self.view, self.made_at, self.next_at, self.day = view, made_at, next_at, day
        self.say = WORDS.get(lang, WORDS["en"])
        self.marks = marks(view.get("people", ()))
        self.margin = 56.0 if self.w > 1000 else 44.0
        self.today = on_day(view, day, made_at)
        self.chores = chores_on(view, day)
        self.dinner = " ".join(str((view.get("meals") or {}).get(day.isoformat(), {}).get("title", "")).split())

    def date_text(self, day: date) -> str:
        return self.say["date"].format(day=day.day, month=self.say["months"][day.month - 1])

    def draw(self) -> Image.Image:
        bottom = self.footer()
        if self.w > self.h:
            # Today to the left, the week to the right
            split = self.w * 0.47
            y = self.header(self.margin, split - 40)
            plan = self.plan(split - 40 - self.margin, bottom - 20 - y, with_week=False)
            self.today_block(self.margin, y, split - 40, bottom - 20, plan)
            self.d.rectangle((self.px(split), 0, self.px(split) + max(2, self.px(3)) - 1, self.px(bottom)), BLACK)
            self.week(split + 36, self.margin - 30, self.w - self.margin, bottom, first_rule=False)
        else:
            x1 = self.w - self.margin
            y = self.header(self.margin, x1)
            plan = self.plan(x1 - self.margin, bottom - 20 - y, with_week=True)
            week = self.week_height(plan.week)
            used = self.today_block(self.margin, y, x1, bottom - week - 20, plan) + 20
            # What is left over is shared: the week does not grow into a table of empty lines
            self.week(self.margin, max(used, bottom - week - (bottom - week - used) * 0.6), x1, bottom)
        return self.im

    def header(self, x: float, x1: float) -> float:
        name = self.say["days"][self.day.weekday()].capitalize()
        size = 168.0 if self.w > 1000 else 140.0
        text = self.date_text(self.day)
        low = self.h < 1000  # a small panel on its side: the date goes beside the day
        if low:
            size, room = 104.0, self.width(text, 44, REGULAR) + 24
            x1 -= room
        while self.width(name, size, BOLD) > x1 - x:
            size -= 4
        base = self.margin + size * 0.72
        self.text(x - size * 0.05, base, name, size, BOLD)
        if low:
            x1 += room
            self.text(x1, base, text, 44, REGULAR, anchor="r")
        else:
            base += 78
            self.text(x, base, text, 58, REGULAR)
        # Who is who
        left = x1 if low else x + self.width(text, 58, REGULAR) + 40
        people = [(self.marks[str(p["key"])], str(p.get("name", ""))) for p in self.view.get("people", ())]
        across, small, gap = 42.0, 30.0, 26.0
        wide = [across + 10 + self.width(n, small, MEDIUM) + gap for _, n in people]
        if people:
            if sum(wide) - gap <= x1 - left:  # beside the date, else on a line of their own
                at = x1 - (sum(wide) - gap)
            else:
                at, base = x, base + 62
            for (m, n), w in zip(people, wide, strict=True):
                if at + w - gap > x1 + 1:
                    w = across + 12  # no room for the name
                if at + across > x1:
                    break
                self.mark(at, base - 12, m, across)
                if w > across + 12:
                    self.text(at + across + 10, base - 2, n, small, MEDIUM)
                at += w
        self.rule(x, base + 32, x1, 8)
        return base + 40

    def footer(self) -> float:
        """Answers where it starts. A page that is hours old must say so before anything else is believed."""
        made = self.say["made"].format(
            time=self.made_at.strftime("%H:%M"),
            weekday=self.say["days"][self.made_at.weekday()],
            date=self.date_text(self.made_at.date()),
        )
        nxt = self.say["next"].format(self.next_at.strftime("%H:%M")) if self.next_at else ""
        behind = [str(a.get("name") or a.get("service", "")) for a in self.view.get("accounts", ()) if behind_(a)]
        room, size = self.w - 2 * self.margin, 34.0
        while size > 28 and self.width(made, size, BOLD) + self.width(nxt, size, REGULAR) + 30 > room:
            size -= 1
        lines = [(made, nxt)]
        if self.width(made, size, BOLD) + self.width(nxt, size, REGULAR) + 30 > room:
            lines = [(made, ""), (nxt, "")]
        if behind:
            lines.append((self.say["behind"].format(", ".join(behind)), ""))
        top = self.h - 26 - 46 * len(lines)
        self.d.rectangle((0, self.px(top), self.im.width, self.im.height), BLACK)
        for n, (left, right) in enumerate(lines):
            base = top + 47 + 44 * n
            self.text(self.margin, base, self.cut(left, size, BOLD, room), size, BOLD, WHITE)
            self.text(self.w - self.margin, base, right, size, REGULAR, WHITE, "r")
        return top

    # -- people at the end of a line --

    def people(self, x1: float, middle: float, keys: Sequence[str], across: float) -> float:
        """Right-aligned at `x1`; answers where they start."""
        known = [k for k in self.marks if k in keys]
        if len(known) > 1 and len(known) == len(self.marks):
            return self.pill(x1, middle, self.say["all"], across)
        for k in reversed(known):
            x1 -= across
            self.mark(x1, middle, self.marks[k], across)
            x1 -= across * 0.12
        return x1 + (across * 0.12 if known else 0)

    # -- today --

    def columns(self, width: float) -> int:
        return 2 if width > 760 else 1

    def chore_lines(self, width: float, plan: Plan) -> int:
        cols = self.columns(width)
        return min(plan.chores * (2 if cols == 1 and plan.chores > 1 else 1), math.ceil(len(self.chores) / cols))

    def below(self, width: float, plan: Plan) -> float:
        """The dinner and the chores."""
        lines = self.chore_lines(width, plan)
        return (DINNER if self.dinner else 0) + (lines * CHORE + 34 if lines else 0)

    def plan(self, width: float, room: float, *, with_week: bool) -> Plan:
        for plan in PLANS:
            events = sum(self.event_height(i, plan) for i in self.today) or 96
            if 16 + events + self.below(width, plan) + (self.week_height(plan.week) if with_week else 0) <= room:
                break
        if not with_week and self.today:
            left = room - 16 - events - self.below(width, plan)
            plan = replace(plan, air=max(0.0, min(28.0, left / len(self.today) - 6)))
        return plan

    def today_block(self, x: float, y: float, x1: float, y1: float, plan: Plan) -> float:
        """The events, then dinner and chores. Answers where it ends."""
        y = self.events(x, y + 16, x1, y1 - self.below(x1 - x, plan), plan)
        if self.dinner:
            self.d.rectangle((self.px(x), self.px(y + 12), self.px(x1) - 1, self.px(y + 100)), BLACK)
            word = self.say["dinner"]
            self.text(x + 24, y + 73, word, 34, REGULAR, WHITE)
            left = x + 24 + self.width(word, 34, REGULAR) + 22
            title, size = self.fit(self.dinner, 52, BOLD, x1 - left - 20)
            self.text(left, y + 73, title, size, BOLD, WHITE)
            y += DINNER
        if lines := self.chore_lines(x1 - x, plan):
            y = self.chore_block(x, y + 26, x1, lines, self.columns(x1 - x))
        return y

    def event_height(self, i: Item, plan: Plan) -> float:
        if plan.short:
            return 72 * plan.scale + plan.air
        return (112 if i.place or i.until else 88) * plan.scale + plan.air

    def events(self, x: float, y: float, x1: float, y1: float, plan: Plan) -> float:
        s = plan.scale
        if not self.today:
            self.text(x, y + 62, self.say["nothing"], 50, REGULAR)
            return y + 96
        show = list(self.today)
        left_out = earlier = 0
        while show and y + sum(self.event_height(i, plan) for i in show) + (52 if left_out or earlier else 0) > y1:
            past = next((i for i in show if i.over), None)  # what is over goes first
            if past is not None:
                show.remove(past)
                earlier += 1
            else:
                show.pop()
                left_out += 1
        size, across = 58 * s, (54 if plan.short else 62) * s
        column = max(self.width("00:00", size, BOLD), self.width(self.say["all_day"], 36 * s, MEDIUM)) + 28 * s
        for n, i in enumerate(show):
            height = self.event_height(i, plan)
            two = not plan.short and bool(i.place or i.until)
            if n:
                self.rule(x + column, y, x1, 2)
            base = y + plan.air / 2 + (60 if two else 54 if plan.short else 64) * s
            if i.at:
                self.text(x, base, i.at, size, BOLD)
            elif i.until:
                self.text(x, base, self.say["until"].format(i.until), 36 * s, MEDIUM)
            else:
                self.text(x, base - 4 * s, self.say["all_day"], 36 * s, MEDIUM)
            end = self.people(x1, y + height / 2, i.people, across) - 20
            small, room = 34 * s, end - x - column
            title, title_size = self.fit(i.title, size, MEDIUM, room)
            if two and not i.place and title.endswith("…"):  # the line below is free
                one, *rest = self.wrap(i.title, size * 0.8, MEDIUM, room, 2)
                self.text(x + column, base - 6 * s, one, size * 0.8, MEDIUM)
                self.text(x + column, base + 38 * s, "".join(rest), size * 0.8, MEDIUM)
            else:
                self.text(x + column, base, title, title_size, MEDIUM)
            if two and i.at and i.until:
                self.text(x, base + 40 * s, self.say["until"].format(i.until), small, REGULAR)
            if two and i.place:
                self.text(x + column, base + 40 * s, self.cut(i.place, small, REGULAR, room), small, REGULAR)
            y += height
        notes = [self.say["earlier"].format(earlier)] * bool(earlier) + [self.say["more"].format(left_out)] * bool(
            left_out
        )
        if notes:
            self.text(x + column if show else x, y + 34, "   ".join(notes), 36, BOLD)
            y += 52
        return y

    def chore_block(self, x: float, y: float, x1: float, lines: int, columns: int) -> float:
        show = self.chores[: lines * columns]
        more = self.say["more"].format(len(self.chores) - len(show)) if len(self.chores) > len(show) else ""
        wide = (x1 - x + 36) / columns
        for n, c in enumerate(show):
            left, middle = x + (n // lines) * wide, y + (n % lines) * CHORE + 24
            end = left + wide - 36
            self.box(left, middle, 36, c.done)
            if more and n == len(show) - 1:
                self.text(end, middle + 12, more, 34, BOLD, anchor="r")
                end -= self.width(more, 34, BOLD) + 20
            elif c.stars:
                stars = str(c.stars)
                end -= self.width(stars, 32, MEDIUM)
                self.text(end, middle + 11, stars, 32, MEDIUM)
                end -= 34
                self.star(end, middle, 30)
                end -= 14
            if c.person in self.marks:
                self.mark(left + 54, middle, self.marks[c.person], 42)
                left += 52
            left += 56
            title, size = self.fit(c.title, 38, MEDIUM, end - left)
            self.text(left, middle + 13, title, size, MEDIUM)
        return y + lines * CHORE + 8

    # -- the days after --

    LINE, PAD = 46.0, 11.0

    def week_days(self) -> list[tuple[date, list[Item]]]:
        days = [self.day + timedelta(days=n) for n in range(1, DAYS_AFTER + 1)]
        return [(d, on_day(self.view, d, self.made_at)) for d in days]

    def week_columns(self, width: float) -> int:
        return 2 if width > 1000 else 1

    def week_height(self, most: int) -> float:
        """What it would like, with at most this many lines a day."""
        cols = self.week_columns(self.w - 2 * self.margin)
        return sum(
            max(1, min(most, math.ceil(len(items) / cols))) * self.LINE + 2 * self.PAD for _, items in self.week_days()
        )

    def week(self, left: float, y: float, right: float, y1: float, *, first_rule: bool = True) -> None:
        days = self.week_days()
        cols = self.week_columns(right - left)
        need = [max(1, math.ceil(len(items) / cols)) for _, items in days]
        # Every day one line; the lines left go to the fullest day, one at a time
        room = int((y1 - y - len(days) * 2 * self.PAD) // self.LINE)
        lines = [1] * len(days)
        while sum(lines) < room:
            short = [n for n in range(len(days)) if lines[n] < need[n]]
            if not short:
                break
            lines[max(short, key=lambda n: need[n] - lines[n])] += 1
        spare = max(0.0, (y1 - y - sum(lines) * self.LINE - len(days) * 2 * self.PAD) / len(days))
        names = [self.say["days"][d.weekday()][:3].capitalize() for d, _ in days]
        label = max(self.width(n, 42, BOLD) for n in names)
        column = label + 14 + self.width("00", 42, REGULAR) + 30
        for (day, items), n, name in zip(days, lines, names, strict=True):
            height = n * self.LINE + 2 * self.PAD + spare
            if first_rule or day != days[0][0]:
                self.rule(left, y, right, 3)
            top = y + (height - n * self.LINE) / 2
            self.text(left, top + 36, name, 42, BOLD)
            self.text(left + label + 14, top + 36, str(day.day), 42, REGULAR)
            self.day_items(left + column, top, right, day, items, n, cols)
            y += height

    def day_items(self, x: float, y: float, x1: float, day: date, items: list[Item], lines: int, cols: int) -> None:
        show = items[: lines * cols]
        more = self.say["more"].format(len(items) - len(show)) if len(items) > len(show) else ""
        wide = (x1 - x + 32) / cols
        for n, i in enumerate(show):
            left, base = x + (n % cols) * wide, y + (n // cols) * self.LINE + 35
            end = left + wide - 32
            if more and n == len(show) - 1:
                self.text(end, base, more, 34, BOLD, anchor="r")
                end -= self.width(more, 34, BOLD) + 20
            if i.at:
                self.text(left, base, i.at, 34, BOLD)
                left += self.width("00:00", 34, BOLD) + 14
            elif i.until:
                until = self.say["until"].format(i.until)
                self.text(left, base, until, 34, REGULAR)
                left += self.width(until, 34, REGULAR) + 14
            known = [k for k in self.marks if k in i.people]
            everyone = len(known) > 1 and len(known) == len(self.marks)
            wanted = self.width(self.say["all"], 20, BOLD) + 26 if everyone else len(known) * 40.0
            title, size = self.fit(i.title, 36, MEDIUM, end - left - wanted - (14 if known else 0))
            self.text(left, base, title, size, MEDIUM)
            if known:  # just after the title: across the column the eye would lose the line
                at = left + self.width(title, size, MEDIUM) + 14
                self.people(at + wanted - (0 if everyone else 4), base - 12, i.people, 36)
        n = len(show)
        if n < lines * cols:  # room for the dinner
            dinner = " ".join(str((self.view.get("meals") or {}).get(day.isoformat(), {}).get("title", "")).split())
            if dinner:
                left, base = x + (n % cols) * wide, y + (n // cols) * self.LINE + 35
                text, size = self.fit(f"{self.say['dinner']}: {dinner}", 34, REGULAR, wide - 32)
                self.text(left, base, text, size, REGULAR)


def page(
    view: Mapping[str, Any],
    size: tuple[int, int],
    orientation: Orientation,
    made_at: datetime,
    lang: str | None = None,
    next_at: datetime | None = None,
    day: date | None = None,
) -> Image.Image:
    """`size`: the panel, in any order of its sides. `made_at` and `next_at`: in the household's time. `day`: today,
    when that is not the date of `made_at` (a frame that wakes just before midnight)."""
    lang = lang or str((view.get("settings") or {}).get("lang") or "en")
    return Page(view, _way_up(size, orientation), made_at, lang, next_at, day or made_at.date()).draw()


def start_page(
    address: str, size: tuple[int, int], orientation: Orientation, lang: str = "en", let_in: bool = False
) -> Image.Image:
    """Before the family has set the calendar up; `let_in`: it has, but nobody has said that this frame may have it."""
    s, say = Sheet(_way_up(size, orientation)), WORDS.get(lang, WORDS["en"])
    room, y = s.w - 128, s.h * 0.34
    for line in s.wrap(say["let_in" if let_in else "start"], 110, BOLD, room, 3):
        s.text(64, y, line, 110, BOLD)
        y += 118
    s.text(64, y + 10, say["let_in_how" if let_in else "start_how"], 44, REGULAR)
    size_ = 60.0
    while s.width(address, size_, BOLD) > room and size_ > 28:
        size_ -= 2
    s.text(64, y + 100, address, size_, BOLD)
    code = [row for row in segno.make(address, error="m", micro=False).matrix_iter(border=0)]
    dot = max(2, s.px(300) // len(code))
    left, top = s.px(64), min(s.px(y + 160), s.im.height - dot * len(code) - s.px(50))
    if s.w > s.h:
        left, top = s.im.width - dot * len(code) - s.px(64), s.im.height - dot * len(code) - s.px(64)
    for n, row in enumerate(code):
        for m, dark in enumerate(row):
            if dark:
                s.d.rectangle((left + m * dot, top + n * dot, left + (m + 1) * dot - 1, top + (n + 1) * dot - 1), BLACK)
    return s.im


def _way_up(size: tuple[int, int], orientation: Orientation) -> tuple[int, int]:
    short, long = sorted(size)
    return (long, short) if orientation is Orientation.LANDSCAPE else (short, long)
