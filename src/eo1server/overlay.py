"""What the player page (docs/play.md) draws over the art: the clock, which the page keeps itself, and the weather
now, from the numbers Home Assistant sent last."""

from __future__ import annotations

import io
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from .weathercard import CONDITIONS, Weather, _deg, icon

WEATHER_LASTS = 2 * 3600  # seconds; older numbers are not "now" any more, so nothing shows instead
ICON_SIZE = 192


class LatestWeather:
    """The weather now. Kept in memory only: after a restart it is back with Home Assistant's next update."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: tuple[Weather, float] | None = None

    def set(self, weather: Weather) -> None:
        with self._lock:
            self._latest = (weather, self._clock())

    def view(self) -> dict[str, Any] | None:
        """For the page; `valid_ms` is how long it may keep showing it if the server goes away."""
        with self._lock:
            latest = self._latest
        if latest is None:
            return None
        w, at = latest
        left = at + WEATHER_LASTS - self._clock()
        if left <= 0:
            return None
        known = w.condition if w.condition in CONDITIONS else "cloudy"
        return {
            "temperature": _deg(w.temperature),
            "text": CONDITIONS.get(w.condition, ""),
            "icon": f"/media/weather/{known}-{'day' if w.daytime else 'night'}.png",
            "valid_ms": int(left * 1000),
        }


@lru_cache(maxsize=2 * len(CONDITIONS))
def icon_png(condition: str, daytime: bool) -> bytes:
    """The weather picture's icon for a condition (one of CONDITIONS), transparent around it."""
    out = io.BytesIO()
    icon(condition, ICON_SIZE, daytime).save(out, "PNG")
    return out.getvalue()
