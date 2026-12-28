"""The weather for the chosen place, from Open-Meteo (docs/family-more.md). Without a place nothing is asked.

Weather(store, file, clock, fetch)      .step() asks when it is time; .days() -> {"2026-12-28": {icon, max, min, rain}}
places(q, lang, fetch)                  what a person may choose from
fetch(url, params) -> dict              the only line to the outside; tests give a pretend one
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .outside import keep, kept
from .store import Store

log = logging.getLogger(__name__)

FORECAST = "https://api.open-meteo.com/v1/forecast"
SEARCH = "https://geocoding-api.open-meteo.com/v1/search"
DAYS = 14
EVERY = 3600.0
AGAIN = 300.0  # after no answer, doubling to EVERY
TOO_OLD = 12 * 3600.0
MAX_BYTES = 1024 * 1024

Fetch = Callable[[str, dict[str, Any]], dict[str, Any]]


class NoAnswer(Exception):
    """Open-Meteo is away, or said something else than it should."""


def fetch(url: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        with httpx.stream("GET", url, params=params, timeout=15, headers={"User-Agent": "ChairFrame"}) as r:
            r.raise_for_status()
            until = time.monotonic() + 30
            raw = b""
            for chunk in r.iter_bytes():
                raw += chunk
                if len(raw) > MAX_BYTES or time.monotonic() > until:
                    raise NoAnswer("too long an answer")
        out = httpx.Response(200, content=raw).json()
    except (httpx.HTTPError, ValueError) as e:
        raise NoAnswer(type(e).__name__) from None  # the message has the address in it, and so the place
    if not isinstance(out, dict):
        raise NoAnswer("not an object")
    return out


def icon(code: int) -> str:
    """For a WMO code (table 4677, those that Open-Meteo uses); empty for one we do not know."""
    for name, codes in _ICONS.items():
        if code in codes:
            return name
    return ""


_ICONS = {
    "sun": (0, 1),
    "partly": (2,),
    "cloud": (3,),
    "fog": (45, 48),
    "rain": (51, 53, 55, 61, 63, 65, 80, 81, 82),
    "sleet": (56, 57, 66, 67),  # freezing rain: what matters is that it is slippery
    "snow": (71, 73, 75, 77, 85, 86),
    "thunder": (95, 96, 97, 99),
}


def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) else None


def read(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The forecast by date. A day that lacks something is left out."""
    daily = answer.get("daily")
    names = ("time", "weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum")
    if not isinstance(daily, dict) or not all(isinstance(daily.get(n), list) for n in names):
        raise NoAnswer("no days in it")
    out = {}
    for day, *values in zip(*(daily[n] for n in names), strict=False):
        code, high, low, rain = map(_number, values)
        if not isinstance(day, str) or code is None or high is None or low is None or not (name := icon(int(code))):
            continue
        out[day] = {"icon": name, "max": round(high), "min": round(low), "rain": round(rain or 0.0, 1)}
    return out


def places(q: str, lang: str = "en", fetch: Fetch | None = None) -> list[dict[str, Any]]:
    """Raises NoAnswer. Open-Meteo knows Norwegian names as `no`."""
    params = {"name": q, "count": 10, "language": "no" if lang == "nb" else lang, "format": "json"}
    out = []
    found = (fetch or globals()["fetch"])(SEARCH, params).get("results")
    for p in found if isinstance(found, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        lat, lon = _number(p.get("latitude")), _number(p.get("longitude"))
        if lat is None or lon is None:
            continue
        parts = [v for k in ("admin2", "admin1", "country") if isinstance(v := p.get(k), str) and v != p["name"]]
        region = ", ".join(dict.fromkeys(parts))
        out.append({"name": p["name"], "region": region, "lat": round(lat, 2), "lon": round(lon, 2)})
    return out


class Weather:
    colls = ("settings",)

    def __init__(
        self, store: Store, file: Path, clock: Callable[[], float] = time.time, fetch: Fetch | None = None
    ) -> None:
        self._store, self._file, self._clock = store, file, clock
        self._fetch = fetch or globals()["fetch"]
        self._has = kept(file) or {}  # {where, at, days}
        self._failed: tuple[Any, int, float] = (None, 0, 0.0)  # (where, how many times, when)
        self._shown: Any = None

    def _where(self) -> list[Any] | None:
        s = self._store.settings()
        place = s.get("place")
        return [place["lat"], place["lon"], s["tz"]] if place else None

    def days(self) -> dict[str, dict[str, Any]]:
        has, where = self._has, self._where()
        if not where or has.get("where") != where or not 0 <= self._clock() - has["at"] + 60 < TOO_OLD:
            return {}
        return has["days"]

    def step(self) -> float:
        try:
            return self._ask()
        finally:
            if (now := self.days()) != self._shown:
                was, self._shown = self._shown, now
                if was is not None or now:
                    self._store.touch()

    def _ask(self) -> float:
        now, where = self._clock(), self._where()
        if where is None:
            if self._has:
                self._has = {}
                self._file.unlink(missing_ok=True)
            return EVERY
        if self._has.get("where") == where and 0 <= (age := now - self._has["at"]) < EVERY:
            return EVERY - age
        which, times, last = self._failed
        times = times if which == where else 0
        wait = min(EVERY, AGAIN * 2 ** (times - 1)) if times else 0.0
        if times and 0 <= now - last < wait:
            return wait - (now - last)
        lat, lon, tz = where
        daily = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum"
        params = {"latitude": lat, "longitude": lon, "daily": daily, "timezone": tz, "forecast_days": DAYS}
        try:
            days = read(self._fetch(FORECAST, params))
        except NoAnswer as e:
            log.info("no weather from Open-Meteo: %s", e)
            self._failed = (where, times + 1, now)
            return min(EVERY, AGAIN * 2**times)
        self._failed = (None, 0, 0.0)
        self._has = {"where": where, "at": now, "days": days}
        keep(self._file, self._has)
        return EVERY
