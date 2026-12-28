"""Which chore is whose, and when (docs/family-more.md). No I/O here.

who(chore, first, last, people, week_start) -> {"2026-12-28": "p1"}      `last` is not in it; "": anyone
"""

from __future__ import annotations

from collections.abc import Container, Mapping
from datetime import date, timedelta
from typing import Any

_SOME_MONDAY = date(2001, 1, 1)  # weeks are counted from here when the chore does not say from when


def _week(day: date, week_start: int) -> date:
    """The day this week began, on the household's calendar."""
    return day - timedelta(days=(day.weekday() - week_start) % 7)


def who(
    chore: Mapping[str, Any], first: date, last: date, people: Container[str], week_start: int = 0
) -> dict[str, str]:
    """With `every` 2 and two people in `turns`, each has every other of the weeks it is due: not one of them always.
    Someone who is gone is left out of the turns; when nobody is left, or `person` is gone, it is anyone's."""
    since = date.fromisoformat(chore["from"]) if chore.get("from") else None
    until = date.fromisoformat(chore["until"]) if chore.get("until") else None
    begin = _week(since or _SOME_MONDAY, week_start)
    days, every, turns = chore.get("days") or range(7), chore.get("every") or 1, chore.get("turns") or []
    here = [p for p in turns if p in people]
    alone = chore.get("person", "")
    alone = alone if not turns and alone in people else ""
    out = {}
    day, end = max(first, since or first), min(last, until + timedelta(days=1) if until else last)
    while day < end:
        weeks = (day - begin).days // 7
        if day.weekday() in days and weeks % every == 0:
            out[day.isoformat()] = here[weeks // every % len(here)] if here else alone
        day += timedelta(days=1)
    return out
