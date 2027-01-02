"""Public holidays, worked out: right for any year without internet (docs/family-more.md). No I/O here.

on(country, first, last, lang) -> {date: [names]}       `last` is not in it

Only days that are holidays by law, each on its own date. GB is England and Wales, with substitute days and the single
extra days so far; US is the federal ones, with the day they are observed on when that is another.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

from ..occasions import easter

COUNTRIES = ("NO", "SE", "DK", "GB", "US")
MON, THU, SAT = 0, 3, 5
_NB = {
    "New Year's Day": "1. nyttårsdag",
    "Epiphany": "Helligtrekongersdag",
    "Maundy Thursday": "Skjærtorsdag",
    "Good Friday": "Langfredag",
    "Easter Sunday": "1. påskedag",
    "Easter Monday": "2. påskedag",
    "Great Prayer Day": "Store bededag",
    "Labour Day": "Arbeidernes dag",
    "Constitution Day": "Grunnlovsdagen",
    "Ascension Day": "Kristi himmelfartsdag",
    "Whit Sunday": "1. pinsedag",
    "Whit Monday": "2. pinsedag",
    "National Day of Sweden": "Sveriges nasjonaldag",
    "Midsummer Day": "Midtsommerdagen",
    "All Saints' Day": "Allehelgensdag",
    "Christmas Day": "1. juledag",
    "Boxing Day": "2. juledag",
    "Early May bank holiday": "Britisk fridag i mai",
    "Spring bank holiday": "Britisk vårfridag",
    "Summer bank holiday": "Britisk sommerfridag",
    "Wedding of Charles and Diana": "Bryllupet til Charles og Diana",
    "Millennium holiday": "Tusenårsskiftet",
    "Golden Jubilee": "Dronningens 50-årsjubileum",
    "Royal wedding": "Kongelig bryllup",
    "Diamond Jubilee": "Dronningens 60-årsjubileum",
    "Platinum Jubilee": "Dronningens 70-årsjubileum",
    "State funeral of Queen Elizabeth II": "Dronning Elizabeth IIs begravelse",
    "Coronation of King Charles III": "Kroningen av kong Charles III",
    "Martin Luther King Jr. Day": "Martin Luther King-dagen",
    "Washington's Birthday": "Presidentenes dag (USA)",
    "Memorial Day": "Memorial Day (USA)",
    "Juneteenth": "Juneteenth (USA)",
    "Independence Day": "USAs uavhengighetsdag",
    "Labor Day": "Arbeidernes dag (USA)",
    "Columbus Day": "Columbusdagen",
    "Veterans Day": "Veterandagen (USA)",
    "Thanksgiving Day": "Høsttakkefest (Thanksgiving)",
}
_AFTER = {" (substitute day)": " (erstatningsdag)", " (observed)": " (fri denne dagen)"}
_GB_EXTRA = {
    date(1981, 7, 29): "Wedding of Charles and Diana",
    date(1999, 12, 31): "Millennium holiday",
    date(2002, 6, 3): "Golden Jubilee",
    date(2011, 4, 29): "Royal wedding",
    date(2012, 6, 5): "Diamond Jubilee",
    date(2022, 6, 3): "Platinum Jubilee",
    date(2022, 9, 19): "State funeral of Queen Elizabeth II",
    date(2023, 5, 8): "Coronation of King Charles III",
}
_GB_MOVED_MAY = {1995: date(1995, 5, 8), 2020: date(2020, 5, 8)}  # 50 and 75 years since the war
_GB_MOVED_SPRING = {2002: date(2002, 6, 4), 2012: date(2012, 6, 4), 2022: date(2022, 6, 2)}


def on(country: str, first: date, last: date, lang: str = "en") -> dict[date, list[str]]:
    out: dict[date, list[str]] = {}
    if country not in COUNTRIES or last <= first:
        return out
    for year in range(first.year, (last - timedelta(days=1)).year + 2):  # New Year's Day may be observed the day before
        for day, name in _year(country, year):
            if first <= day < last:
                out.setdefault(day, []).append(_in(lang, name))
    return dict(sorted(out.items()))


def _in(lang: str, name: str) -> str:
    if lang != "nb":
        return name
    for en, nb in _AFTER.items():
        if name.endswith(en):
            return _NB[name.removesuffix(en)] + nb
    return _NB[name]


def nth(year: int, month: int, weekday: int, n: int) -> date:
    """The nth weekday of a month; n -1: the last."""
    if n < 0:
        end = (date(year, month, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return end - timedelta(days=(end.weekday() - weekday) % 7)
    return _from(date(year, month, 1), weekday) + timedelta(weeks=n - 1)


def _from(day: date, weekday: int) -> date:
    """The first such weekday on or after this day."""
    return day + timedelta(days=(weekday - day.weekday()) % 7)


@lru_cache(256)
def _year(country: str, year: int) -> tuple[tuple[date, str], ...]:
    return tuple({"NO": _no, "SE": _se, "DK": _dk, "GB": _gb, "US": _us}[country](year))


def _easter(year: int, *names: str) -> list[tuple[date, str]]:
    at = {
        "Maundy Thursday": -3,
        "Good Friday": -2,
        "Easter Sunday": 0,
        "Easter Monday": 1,
        "Great Prayer Day": 26,
        "Ascension Day": 39,
        "Whit Sunday": 49,
        "Whit Monday": 50,
    }
    return [(easter(year) + timedelta(days=at[n]), n) for n in names]


def _christmas(year: int) -> list[tuple[date, str]]:
    return [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 12, 25), "Christmas Day"),
        (date(year, 12, 26), "Boxing Day"),
    ]


def _no(year: int) -> list[tuple[date, str]]:
    return [
        *_christmas(year),
        (date(year, 5, 1), "Labour Day"),
        (date(year, 5, 17), "Constitution Day"),
        *_easter(year, "Maundy Thursday", "Good Friday", "Easter Sunday", "Easter Monday"),
        *_easter(year, "Ascension Day", "Whit Sunday", "Whit Monday"),
    ]


def _se(year: int) -> list[tuple[date, str]]:
    return [
        *_christmas(year),
        (date(year, 1, 6), "Epiphany"),
        (date(year, 5, 1), "Labour Day"),
        *_easter(year, "Good Friday", "Easter Sunday", "Easter Monday", "Ascension Day", "Whit Sunday"),
        # The national day took the place of Whit Monday in 2005.
        *([(date(year, 6, 6), "National Day of Sweden")] if year >= 2005 else _easter(year, "Whit Monday")),
        (_from(date(year, 6, 20), SAT), "Midsummer Day"),
        (_from(date(year, 10, 31), SAT), "All Saints' Day"),
    ]


def _dk(year: int) -> list[tuple[date, str]]:
    return [
        *_christmas(year),
        *_easter(year, "Maundy Thursday", "Good Friday", "Easter Sunday", "Easter Monday"),
        *(_easter(year, "Great Prayer Day") if year <= 2023 else []),
        *_easter(year, "Ascension Day", "Whit Sunday", "Whit Monday"),
    ]


def _gb(year: int) -> list[tuple[date, str]]:
    out = [
        *_christmas(year),
        *_easter(year, "Good Friday", "Easter Monday"),
        (_GB_MOVED_MAY.get(year) or nth(year, 5, MON, 1), "Early May bank holiday"),
        (_GB_MOVED_SPRING.get(year) or nth(year, 5, MON, -1), "Spring bank holiday"),
        (nth(year, 8, MON, -1), "Summer bank holiday"),
        *((day, name) for day, name in _GB_EXTRA.items() if day.year == year),
    ]
    if date(year, 1, 1).weekday() >= SAT:
        out.append((_from(date(year, 1, 1), MON), "New Year's Day (substitute day)"))
    # The next weekday that is not a holiday already: 25 December on a Saturday gives the 27th, on a Sunday also the
    # 27th (the 26th is Boxing Day); 26 December on a Saturday or a Sunday the 28th.
    if date(year, 12, 25).weekday() >= SAT:
        out.append((date(year, 12, 27), "Christmas Day (substitute day)"))
    if date(year, 12, 26).weekday() >= SAT:
        out.append((date(year, 12, 28), "Boxing Day (substitute day)"))
    return out


def _us(year: int) -> list[tuple[date, str]]:
    fixed = [
        (date(year, 1, 1), "New Year's Day"),
        (date(year, 7, 4), "Independence Day"),
        (date(year, 11, 11), "Veterans Day"),
        (date(year, 12, 25), "Christmas Day"),
    ]
    if year >= 2021:
        fixed.append((date(year, 6, 19), "Juneteenth"))
    out = [
        *fixed,
        (nth(year, 2, MON, 3), "Washington's Birthday"),
        (nth(year, 5, MON, -1), "Memorial Day"),
        (nth(year, 9, MON, 1), "Labor Day"),
        (nth(year, 10, MON, 2), "Columbus Day"),
        (nth(year, 11, THU, 4), "Thanksgiving Day"),
    ]
    if year >= 1986:
        out.append((nth(year, 1, MON, 3), "Martin Luther King Jr. Day"))
    for day, name in fixed:
        if day.weekday() >= SAT:
            out.append((day + timedelta(days=-1 if day.weekday() == SAT else 1), f"{name} (observed)"))
    return out
