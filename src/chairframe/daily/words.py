"""The words of the morning page, in Norwegian (nb) and English (en): dates, the weather in a sentence, birthdays,
special days, the Moon. Clock times are written as each language does: 08.30 and 08:30.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

from ..weathercard import CONDITIONS, Hour, Weather
from .model import Birthday, Language, Plan, Special

WEEKDAYS = {
    "nb": ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}
MONTHS = {
    "nb": ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober", "november",
           "desember"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"],
}  # fmt: skip
WEATHER = {
    "nb": CONDITIONS,
    "en": {
        "clear-night": "Clear", "cloudy": "Cloudy", "exceptional": "Unusual weather", "fog": "Fog", "hail": "Hail",
        "lightning": "Thunder", "lightning-rainy": "Thunder and rain", "partlycloudy": "Partly cloudy",
        "pouring": "Heavy rain", "rainy": "Rain", "snowy": "Snow", "snowy-rainy": "Sleet", "sunny": "Sunny",
        "windy": "Wind", "windy-variant": "Wind and clouds",
    },
}  # fmt: skip
_WORDS = {
    "nb": {
        "all_day": "Hele dagen", "tomorrow": "I morgen", "nothing": "Ingen planer i dag", "birthdays": "Bursdager",
        "birthday": "Bursdag", "nothing_shown": "Ingen planer å vise",
        "untitled": "Avtale", "week": "Uke {n}", "made": "Laget kl. {t}", "made_on": "Laget {d} kl. {t}",
        "more": "og {n} til", "until": "til {t}", "from": "fra {t}", "low": "ned til {t}", "wind": "vind {n} {u}",
        "days": "De neste dagene", "also": "Også i dag: {what}", "today": "i dag",
        "and": "og", "someone": "Noen",
    },
    "en": {
        "all_day": "All day", "tomorrow": "Tomorrow", "nothing": "No plans today", "birthdays": "Birthdays",
        "birthday": "Birthday", "nothing_shown": "No plans to show",
        "untitled": "Plan", "week": "Week {n}", "made": "Made at {t}", "made_on": "Made {d} at {t}",
        "more": "and {n} more", "until": "until {t}", "from": "from {t}", "low": "down to {t}", "wind": "wind {n} {u}",
        "days": "The next days", "also": "Also today: {what}", "today": "today",
        "and": "and", "someone": "Someone",
    },
}  # fmt: skip
# The built-in days (occasions.py) have Norwegian names; other names stay as people wrote them.
_IN_ENGLISH = {
    "Nyttårsdag": "New Year's Day", "Morsdag": "Mother's Day", "Valentinsdag": "Valentine's Day",
    "Palmesøndag": "Palm Sunday", "Skjærtorsdag": "Maundy Thursday", "Langfredag": "Good Friday",
    "1. påskedag": "Easter Sunday", "2. påskedag": "Easter Monday", "1. mai": "1 May", "17. mai": "17 May",
    "Kristi himmelfartsdag": "Ascension Day", "1. pinsedag": "Whit Sunday", "2. pinsedag": "Whit Monday",
    "Sankthansaften": "Midsummer Eve", "Farsdag": "Father's Day", "Lille julaften": "The day before Christmas Eve",
    "1. søndag i advent": "First Sunday in Advent", "2. søndag i advent": "Second Sunday in Advent",
    "3. søndag i advent": "Third Sunday in Advent", "4. søndag i advent": "Fourth Sunday in Advent",
    "Julaften": "Christmas Eve", "1. juledag": "Christmas Day", "2. juledag": "Boxing Day",
    "Nyttårsaften": "New Year's Eve",
}  # fmt: skip


def say(key: str, lang: Language, **values: object) -> str:
    return _WORDS[lang][key].format(**values)


# ---- dates and times ----


def weekday(day: date, lang: Language) -> str:
    return WEEKDAYS[lang][day.weekday()].capitalize()


def day_month(day: date, lang: Language, short: bool = False) -> str:
    month = MONTHS[lang][day.month - 1]
    if short and len(month) > 4:
        month = month[:3] + ("." if lang == "nb" else "")
    return f"{day.day}. {month}" if lang == "nb" else f"{day.day} {month}"


def clock(t: datetime | time, lang: Language) -> str:
    return f"{t.hour:02d}{'.' if lang == 'nb' else ':'}{t.minute:02d}"


def made(at: datetime, day: date, lang: Language) -> str:
    """When the page was made; with the date too when that was another day."""
    if at.date() == day:
        return say("made", lang, t=clock(at, lang))
    return say("made_on", lang, d=day_month(at.date(), lang, short=True), t=clock(at, lang))


def near_day(day: date, today: date, lang: Language) -> str:
    """A day close by, inside a sentence: "i morgen", "på fredag", "14. januar"."""
    n = (day - today).days
    if n == 0:
        return "i dag" if lang == "nb" else "today"
    if n == 1:
        return "i morgen" if lang == "nb" else "tomorrow"
    if 1 < n < 7:
        return ("på " if lang == "nb" else "on ") + WEEKDAYS[lang][day.weekday()]
    return ("" if lang == "nb" else "on ") + day_month(day, lang)


def _local(t: datetime, like: datetime | None) -> datetime:
    """Naive and aware times can meet (a calendar without a time zone): compare them as wall-clock times."""
    if like is not None and t.tzinfo and like.tzinfo:
        t = t.astimezone(like.tzinfo)
    return t.replace(tzinfo=None)


def when(plan: Plan, day: date, made_at: datetime, lang: Language) -> tuple[str, str]:
    """A plan's time in two parts: when it starts, and when it ends ("08.30", "til 09.15"). An all-day plan, and one
    that goes on all through the day, has none. One that began before today has only its end."""
    if plan.start is None:
        return "", ""
    start = _local(plan.start, made_at)
    end = _local(plan.end, made_at) if plan.end else None
    midnight = datetime.combine(day, time())
    if end is not None and end <= start:
        end = None
    if start.date() < day:
        if end is None or end >= midnight + timedelta(days=1) or end <= midnight:
            return "", ""
        return "", say("until", lang, t=clock(end, lang))
    if end is None or end > midnight + timedelta(hours=36):  # ends another day: its clock time would mislead
        return clock(start, lang), ""
    return clock(start, lang), say("until", lang, t=clock(end, lang))


# ---- the weather ----


def degrees(t: float | None) -> str:
    if t is None or not math.isfinite(t):
        return "–"
    n = round(t)
    return f"{'−' if n < 0 else ''}{abs(n)}°"


def condition(c: str, lang: Language) -> str:
    return WEATHER[lang].get(c, "")


_FALL = {
    "rainy": ("regn", "rain"), "pouring": ("kraftig regn", "heavy rain"), "snowy": ("snø", "snow"),
    "snowy-rainy": ("sludd", "sleet"), "hail": ("hagl", "hail"), "lightning-rainy": ("torden og regn", "thunder"),
}  # fmt: skip


def todays_hours(w: Weather, day: date) -> list[Hour]:
    return [h for h in w.hours if h.time.date() == day and h.time.hour >= 5]


def _wet(h: Hour) -> bool:
    return h.precipitation >= 0.1 if h.precipitation is not None else h.condition in _FALL


def _seen(c: str, t: float | None, mm: float | None) -> str:
    """The weather as the page shows it, so that words, symbols and amounts agree: no rain without a drop, drops from
    a cloud are rain or snow, and what falls when it is colder than -2 degrees is snow."""
    cold = t is not None and math.isfinite(t)
    if mm is not None and mm < 0.1 and c in _FALL:
        c = "cloudy"
    elif mm is not None and mm >= 0.1 and c not in _FALL:
        c = "lightning-rainy" if c == "lightning" else "snowy" if cold and t < 0.5 else "rainy"
    return "snowy" if c in ("rainy", "pouring", "snowy-rainy") and cold and t < -2 else c


def settled(w: Weather, day: date) -> Weather:
    """The forecast with one story: its symbol for the day is the one of the sentence."""
    hours = [replace(h, condition=_seen(h.condition, h.temperature, h.precipitation)) for h in w.hours]
    days = [replace(d, condition=_seen(d.condition, d.high, None)) for d in w.days]
    w = replace(w, hours=hours, days=days,
                condition=_seen(w.condition, w.high if w.high is not None else w.temperature, None))  # fmt: skip
    return replace(w, condition=_told(w, day, "en")[0])


def weather_line(w: Weather, day: date, lang: Language) -> str:
    """The day's weather as a person would say it: "Snø fram til kl. 14"."""
    return _told(w, day, lang)[1]


def _told(w: Weather, day: date, lang: Language) -> tuple[str, str]:
    """The day's weather as a symbol and as a sentence. From the hours when there are enough of them, otherwise the
    condition alone."""
    hours = todays_hours(w, day)
    if len(hours) < 5 or (hours[-1].time - hours[0].time) < timedelta(hours=8):
        return w.condition, condition(w.condition, lang)
    wet = [_wet(h) for h in hours]
    nb = lang == "nb"
    if not any(wet):
        most = Counter(h.condition for h in hours).most_common(1)[0][0]
        most = "sunny" if most == "clear-night" else most
        sky = condition(most, lang) if most not in _FALL else ""
        if not sky:
            return "partlycloudy", "Tørt hele dagen" if nb else "Dry all day"
        dry = most in ("cloudy", "partlycloudy", "windy", "windy-variant")
        return most, sky + ((", men tørt" if nb else ", but dry") if dry else (" hele dagen" if nb else " all day"))
    falls = Counter(h.condition for h, x in zip(hours, wet, strict=True) if x and h.condition in _FALL)
    kind = falls.most_common(1)[0][0] if falls else "rainy"
    what = _FALL[kind][0 if nb else 1].capitalize()
    first = wet.index(True)
    last = len(wet) - 1 - wet[::-1].index(True)
    step = hours[1].time - hours[0].time
    a, b = f"{hours[first].time.hour:02d}", f"{(hours[last].time + step).hour:02d}"
    if not all(wet[first : last + 1]):
        return kind, f"{what} av og til" if nb else f"{what} now and then"
    if first == 0 and last == len(wet) - 1:
        return kind, f"{what} hele dagen" if nb else f"{what} all day"
    if first == 0:
        return kind, f"{what} fram til kl. {b}" if nb else f"{what} until {b}:00"
    if last == len(wet) - 1:
        return kind, f"{what} fra kl. {a}" if nb else f"{what} from {a}:00"
    return kind, f"{what} mellom kl. {a} og {b}" if nb else f"{what} between {a}:00 and {b}:00"


def amount(mm: float | None, lang: Language) -> str:
    if mm is None or not math.isfinite(mm) or mm < 0.1:
        return ""
    text = f"{mm:.1f}" if mm < 10 else str(round(mm))
    return (text.replace(".", ",") if lang == "nb" else text) + " mm"


# ---- birthdays and special days ----


def birthday_line(b: Birthday, today: date, lang: Language, name: str | None = None) -> str:
    who = name or b.name or say("someone", lang)
    if lang == "nb":
        told = f"{who} fyller {b.age} år" if b.age else f"{who} har bursdag"
    else:
        told = f"{who} turns {b.age}" if b.age else f"{who} has a birthday"
    return f"{told} {near_day(b.day, today, lang)}"


def special_name(s: Special, day: date, lang: Language) -> str:
    """What the banner says: the day's name, or for a birthday who turns how much."""
    name = s.name.strip()
    if s.scene == "birthday" and not any(x in name.lower() for x in ("dag", "day")):  # "Emma", not "Emmas bursdag"
        return birthday_line(Birthday(name, day, s.age), day, lang)
    if s.scene == "birthday" and s.age:
        return f"{name}: {s.age} {'år' if lang == 'nb' else 'years'}"
    return _IN_ENGLISH.get(name, name) if lang == "en" else name


def unnamed(s: Special, lang: Language) -> str:
    """A special day whose name has no letters to print."""
    nb = lang == "nb"
    names = {"flags": ("Flaggdag", "Flag day"), "christmas": ("Jul", "Christmas"), "advent": ("Advent", "Advent"),
             "fireworks": ("Nyttår", "New Year")}  # fmt: skip
    return names.get(s.scene or "", ("Merkedag", "A special day"))[0 if nb else 1]


def greeting(s: Special, day: date, lang: Language) -> str:
    """A few words under the name, or none."""
    nb = lang == "nb"
    if s.scene == "birthday" or (s.scene == "flags" and (day.month, day.day) == (5, 17)):
        return "Gratulerer med dagen!" if nb else "Congratulations!"
    if s.scene == "christmas":
        return "God jul!" if nb else "Merry Christmas!"
    if s.scene == "fireworks" and (day.month, day.day) in ((12, 31), (1, 1)):
        return "Godt nytt år!" if nb else "Happy New Year!"
    if s.scene == "advent" and s.number in (1, 2, 3, 4):
        n = s.number
        if nb:
            return "Det første lyset tennes" if n == 1 else f"{['To', 'Tre', 'Fire'][n - 2]} lys tennes"
        return "Light the first candle" if n == 1 else f"Light {['two', 'three', 'four'][n - 2]} candles"
    return ""


def join(parts: list[str], lang: Language) -> str:
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" {say('and', lang)} {parts[-1]}"


# ---- the Moon ----


def moon(day: date, lang: Language) -> tuple[float, str, str]:
    """(degrees past new moon, its phase, when it is full next)."""
    import astronomy as astro

    at = astro.Time.Make(day.year, day.month, day.day, 12, 0, 0.0)
    angle = astro.MoonPhase(at)
    nb = lang == "nb"
    marks = ((0, "Nymåne", "New moon"), (90, "Halvmåne, voksende", "First quarter"), (180, "Fullmåne", "Full moon"),
             (270, "Halvmåne, minkende", "Last quarter"), (360, "Nymåne", "New moon"))  # fmt: skip
    phase = next((m[1 if nb else 2] for m in marks if abs(angle - m[0]) < 8), "")
    if not phase:
        phase = ("Voksende måne" if nb else "Waxing moon") if angle < 180 else "Minkende måne" if nb else "Waning moon"
    full = astro.SearchMoonPhase(180, at.AddDays(-0.5), 40)
    if full is None:
        return angle, phase, ""
    on = full.Utc().replace(tzinfo=UTC).astimezone().date()
    when_full = near_day(on, day, lang) if (on - day).days < 7 else day_month(on, lang, short=True)
    return angle, phase, f"{'Fullmåne' if nb else 'Full moon'} {when_full}" if on != day else ""
