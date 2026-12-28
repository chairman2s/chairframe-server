"""The weather for one page: from MET Norway's Locationforecast 2.0, or from the numbers Home Assistant sent.

Both become a Forecast for the day of the page, also when it is made at 05:00 or the evening before: the day's high and
low from midnight to midnight, its hours, its weather in daylight, and the days after it.

MET's terms (api.met.no/doc/TermsOfService): say who asks, no more than 4 decimals, not again before Expires, then
with If-Modified-Since, and give them credit (Forecast.credit).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from ..weathercard import CONDITIONS, Day, Hour, Weather

URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete?lat={lat:.3f}&lon={lon:.3f}"  # about 100 m
CREDIT = {"nb": "Værdata fra MET Norge", "en": "Weather data from MET Norway"}
FROM_HOUR, DAYS = 5, 5
HOUR = timedelta(hours=1)

_SYMBOLS = {
    "clearsky": "sunny", "fair": "sunny", "partlycloudy": "partlycloudy", "cloudy": "cloudy", "fog": "fog",
}  # fmt: skip


@dataclass
class Forecast(Weather):
    """The weather of the page's day. `condition` and `temperature` are for the middle of that day, not for now."""

    credit: str = ""  # to print by the weather, when it is not empty


def condition(symbol: str) -> tuple[str, bool | None]:
    """MET's symbol as one of ours, and whether it is one for day or night (None: the same for both)."""
    name, _, when = symbol.partition("_")
    daytime = {"day": True, "polartwilight": True, "night": False}.get(when)
    if name in ("clearsky", "fair") and daytime is False:
        return "clear-night", False
    if name in _SYMBOLS:
        return _SYMBOLS[name], daytime
    if "thunder" in name:
        return "lightning-rainy", daytime
    if "sleet" in name:
        return "snowy-rainy", daytime
    if "snow" in name:
        return "snowy", daytime
    if "rain" in name:
        return "pouring" if name.startswith("heavy") else "rainy", daytime
    return "cloudy", daytime


@dataclass(slots=True)
class _Point:
    time: datetime  # local
    temperature: float
    wind: float | None
    symbols: dict[int, str]  # for the next 1, 6 and 12 hours
    rain: dict[int, float]
    high: float | None  # of the next 6 hours
    low: float | None


def points(series: list[dict[str, Any]], home: tzinfo) -> list[_Point]:
    out = {}
    for p in series:
        try:
            at = datetime.fromisoformat(p["time"])
            data = p["data"]
            now = data["instant"]["details"]
            temperature = float(now["air_temperature"])
            symbols, rain = {}, {}
            for n in (1, 6, 12):
                part = data.get(f"next_{n}_hours") or {}
                if code := (part.get("summary") or {}).get("symbol_code"):
                    symbols[n] = str(code)
                if (mm := (part.get("details") or {}).get("precipitation_amount")) is not None:
                    rain[n] = float(mm)
            six = (data.get("next_6_hours") or {}).get("details") or {}
            hi, lo = six.get("air_temperature_max"), six.get("air_temperature_min")
            wind = now.get("wind_speed")
            if not math.isfinite(temperature) or at.tzinfo is None:
                continue
            out[at.astimezone(UTC)] = _Point(at.astimezone(home), temperature, None if wind is None else float(wind),
                                             symbols, rain, None if hi is None else float(hi),
                                             None if lo is None else float(lo))  # fmt: skip
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return [out[k] for k in sorted(out)]


def _bounds(day: date, home: tzinfo) -> tuple[datetime, datetime]:
    """Midnight to midnight; compared in UTC, so days of 23 and 25 hours are right."""
    a, b = (datetime.combine(d, time(), home).astimezone(UTC) for d in (day, day + timedelta(days=1)))
    return a, b


def _one_day(pts: list[_Point], day: date, home: tzinfo) -> tuple[Day, list[_Point], str] | None:
    """The numbers of one day, its points, and its weather; None when the forecast does not reach to its evening."""
    a, b = _bounds(day, home)
    mine = [p for p in pts if a <= p.time.astimezone(UTC) < b]
    if not mine or (mine[-1].time.hour < 18 and pts[-1].time.astimezone(UTC) < b):
        return None
    temps = [p.temperature for p in mine]
    rain, done = 0.0, a
    known = False
    for p in mine:
        at = p.time.astimezone(UTC)
        n = 1 if 1 in p.rain else 6 if 6 in p.rain else 0
        if n == 6 and at + 3 * HOUR < b:  # hours far ahead come six at a time, with the highest and lowest in them
            temps += [t for t in (p.high, p.low) if t is not None]
        if n and at >= done:
            rain, done, known = rain + p.rain[n], at + n * HOUR, True
    noon = datetime.combine(day, time(13), home).astimezone(UTC)
    best: tuple[float, str] | None = None
    for n in (12, 6, 1):
        for p in mine:
            if n in p.symbols:
                away = abs((p.time.astimezone(UTC) + n * HOUR / 2 - noon).total_seconds()) / 3600
                if best is None or away < best[0]:
                    best = (away, p.symbols[n])
        if best and best[0] <= 4:
            break
    kind = condition(best[1])[0] if best else "cloudy"
    kind = "sunny" if kind == "clear-night" else kind
    at = datetime.combine(day, time(12), home)
    return Day(at, kind, max(temps), min(temps), round(rain, 1) if known else None), mine, kind


def forecast(series: list[dict[str, Any]], day: date, home: tzinfo, *, place: str = "", language: str = "nb",
             made: datetime | None = None) -> Forecast | None:  # fmt: skip
    """The page's weather from MET's time series, or None when it does not cover the day."""
    pts = points(series, home)
    if not pts or not (got := _one_day(pts, day, home)):
        return None
    today, mine, kind = got
    hours = []
    for p in mine:
        n = 1 if 1 in p.symbols else 6 if 6 in p.symbols else 0
        if n and p.time.hour >= FROM_HOUR:
            c, daytime = condition(p.symbols[n])
            hours.append(Hour(p.time, c, p.temperature, p.rain.get(n), daytime))
    noon = datetime.combine(day, time(12), home)
    middle = min(mine, key=lambda p: abs(p.time - noon))
    winds = [p.wind for p in mine if p.wind is not None and 6 <= p.time.hour <= 21]
    after = [d[0] for i in range(1, DAYS + 1) if (d := _one_day(pts, day + timedelta(days=i), home))]
    now = made if made and made.date() == day else noon
    return Forecast(kind, middle.temperature, now, location=place, daytime=True, high=today.high, low=today.low,
                    wind_speed=max(winds, default=None), hours=hours, days=[today, *after],
                    credit=CREDIT.get(language, CREDIT["en"]))  # fmt: skip


def _finite(*numbers: float | None) -> bool:
    return all(n is None or math.isfinite(n) for n in numbers)


def pushed(w: Weather, day: date, home: tzinfo, *, place: str = "", made: datetime | None = None) -> Forecast | None:
    """The page's weather from Home Assistant's numbers, or None when they do not say how that day will be."""

    def local(t: datetime) -> datetime:
        return t.astimezone(home) if t.tzinfo else t.replace(tzinfo=home)

    def known(c: str) -> str:
        return c if c in CONDITIONS else "cloudy"

    days = sorted((replace(d, time=local(d.time), condition=known(d.condition)) for d in w.days
                   if _finite(d.high, d.low, d.precipitation)), key=lambda d: d.time)  # fmt: skip
    all_hours = sorted((replace(h, time=local(h.time), condition=known(h.condition)) for h in w.hours
                        if _finite(h.temperature, h.precipitation)), key=lambda h: h.time)  # fmt: skip
    hours = [h for h in all_hours if h.time.date() == day]
    today = next((d for d in days if d.time.date() == day), None)
    if today is None:
        if not full(hours):
            return None
        daylight = [h for h in hours if 8 <= h.time.hour <= 18]
        middle = min(daylight, key=lambda h: abs(h.time.hour - 13))
        temps = [h.temperature for h in hours]
        today = Day(datetime.combine(day, time(12), home), middle.condition, max(temps), min(temps))
    temps = [h.temperature for h in hours]
    high = max([today.high, *temps])  # what the hours say must fit between the day's high and low
    low = min([x for x in (today.low, *temps) if x is not None], default=None)
    kind = "sunny" if today.condition == "clear-night" else today.condition
    today = replace(today, high=high, low=low, condition=kind)
    noon = datetime.combine(day, time(12), home)
    middle_of = min(hours, key=lambda h: abs(h.time - noon), default=None)
    near = middle_of is not None and abs(middle_of.time - noon) <= 3 * HOUR
    now = made if made and made.date() == day else noon
    wind = w.wind_speed if local(w.now).date() == day and _finite(w.wind_speed) else None
    after = [d for d in days if d.time.date() > day][:DAYS]
    return Forecast(kind, middle_of.temperature if near and middle_of else high, now, unit=w.unit,
                    location=place or w.location, daytime=True, high=high, low=low, wind_speed=wind,
                    wind_unit=w.wind_unit, hours=[h for h in hours if h.time.hour >= FROM_HOUR],
                    days=[today, *after])  # fmt: skip


def full(hours: list[Hour]) -> bool:
    """Whether the hours tell of the whole day, from the morning to the evening."""
    return len(hours) >= 4 and hours[0].time.hour <= 9 and hours[-1].time.hour >= 18


def with_hours(w: Forecast, other: Forecast) -> Forecast:
    """Home Assistant sends only the next few hours: the rest of the day's from MET, whose credit then follows."""
    if full(w.hours) or not full(other.hours) or abs((w.high or 0) - (other.high or 0)) > 12:
        return w  # so far apart: Home Assistant counts in Fahrenheit, or is about another place
    temps = [h.temperature for h in other.hours]
    high = max(x for x in (w.high, *temps) if x is not None)
    low = min(x for x in (w.low, *temps) if x is not None)
    days = [replace(w.days[0], high=high, low=low), *w.days[1:]]
    wind, unit = (w.wind_speed, w.wind_unit) if w.wind_speed is not None else (other.wind_speed, other.wind_unit)
    return replace(w, hours=other.hours, high=high, low=low, days=days, wind_speed=wind, wind_unit=unit,
                   credit=other.credit)  # fmt: skip
