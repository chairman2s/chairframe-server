"""What each kind of record may hold (docs/family.md, Records). No I/O here.

check(coll, key)              raises Bad when there is no such kind of record, or it cannot have this key
clean(coll, set)              the values of an edit, each checked and in one form; None takes a field away
whole(coll, old, new, named)  the record an edit makes, with what follows from it (an end after the start, ...)
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from . import recur

KEY = re.compile(r"^[A-Za-z0-9_@.:-]{1,120}$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]{0,63}$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?$")
_BIRTHDAY = re.compile(r"^--([0-9]{2}-[0-9]{2})$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
MAX_RECORD = 256 * 1024
MAX_LENGTH = timedelta(days=3700)


class Bad(ValueError):
    """This edit cannot be done; the text says why. `code` and `args` say the same to a page that has its own words
    (docs/family.md, What an op can be refused for)."""

    def __init__(self, text: str, code: str, **args: Any) -> None:
        super().__init__(text)
        self.code, self.code_args = code, args


# ---- values ----


def text(limit: int, needed: bool = False) -> Callable[[Any], str]:
    def f(v: Any) -> str:
        if not isinstance(v, str):
            raise Bad("is not a text", "text")
        v = _CONTROL.sub("", v.replace("\r\n", "\n").replace("\r", "\n"))
        if len(v) > limit:
            raise Bad("is too long", "too_long", max=limit)
        if needed and not v.strip():
            raise Bad("is empty", "empty")
        return v

    return f


def flag(v: Any) -> bool:
    if not isinstance(v, bool):
        raise Bad("is not true or false", "flag")
    return v


def number(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or abs(v) > 1e15:
        raise Bad("is not a number", "number")
    return v


def whole_number(low: int, high: int) -> Callable[[Any], int]:
    def f(v: Any) -> int:
        if number(v) != int(v) or not low <= v <= high:
            raise Bad(f"is not a whole number from {low} to {high}", "whole_number", min=low, max=high)
        return int(v)

    return f


def ref(v: Any) -> str:
    if v != "" and not (isinstance(v, str) and KEY.fullmatch(v)):
        raise Bad("is not a key", "key")
    return v


def many(of: Callable[[Any], Any], limit: int, twice: bool = False) -> Callable[[Any], list]:
    """`twice`: the same one may be there more than once."""

    def f(v: Any) -> list:
        if not isinstance(v, list) or len(v) > limit:
            raise Bad(f"is not a list of at most {limit}", "list", max=limit)
        out = [of(x) for x in v]
        return out if twice else list(dict.fromkeys(out))

    return f


def day(v: Any) -> str:
    try:
        if not isinstance(v, str) or not _DATE.fullmatch(v):
            raise ValueError
        if not recur.FIRST_DAY <= date.fromisoformat(v) < recur.LAST_DAY:
            raise ValueError
    except ValueError:
        raise Bad("is not a date", "date") from None
    return v


def moment(v: Any) -> str:
    """A date, or a time to the minute."""
    if isinstance(v, str) and _TIME.fullmatch(v):
        try:
            datetime.fromisoformat(v)
        except ValueError:
            raise Bad("is not a time", "time") from None
        day(v[:10])
        return v[:16]
    return day(v)


def _day_or_none(v: Any) -> str:
    return "" if v == "" else day(v)


def _birthday(v: Any) -> str:
    """YYYY-MM-DD, or --MM-DD when the year is not known."""
    if isinstance(v, str) and (m := _BIRTHDAY.fullmatch(v)):
        day(f"2000-{m[1]}")  # a leap year
        return v
    return _day_or_none(v)


def _second(v: Any) -> list[str]:
    """Of the times that come twice, the night the clocks go back, those that are the second."""
    return sorted(many(_one_of("start", "end"), 2)(v), reverse=True)


def _remind(v: Any) -> list[int]:
    return sorted(many(whole_number(0, 40_320), 5)(v))


def link(v: Any) -> str:
    """An address on the web. webcal: is how calendars write https: in a link that is to open a calendar program."""
    v = text(2000)(v).strip()
    v = re.sub(r"^webcals?:", "https:", v, flags=re.I)
    try:
        parts = urlsplit(v)
        ok = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.port != 0
    except ValueError:  # the port, or half an IPv6 address
        ok = False
    if not ok or re.search(r"[\s\\\x7f]", v):
        raise Bad("is not a link (http or https)", "link")
    return v


def _link_or_none(v: Any) -> str:
    return "" if v == "" else link(v)


def _degrees(v: Any, high: int) -> float:
    if abs(number(v)) > high:
        raise Bad(f"is not from -{high} to {high}", "range", min=-high, max=high)
    return round(float(v), 2) + 0.0  # a kilometre is near enough for the weather, and tells nobody the house


def _place(v: Any) -> dict[str, Any]:
    if not isinstance(v, dict):
        raise Bad("is not {name, lat, lon}", "place")
    lat, lon = (_named(k, lambda x, high=high: _degrees(x, high), v.get(k)) for k, high in (("lat", 90), ("lon", 180)))
    return {"name": _named("name", text(200), v.get("name", "")), "lat": lat, "lon": lon}


def _color(v: Any) -> str:
    if not isinstance(v, str) or not _COLOR.fullmatch(v):
        raise Bad("is not a colour (#rrggbb)", "color")
    return v


def _tz(v: Any) -> str:
    if v == "":
        return v
    try:
        recur.zone(v)
    except ValueError as e:
        raise Bad(str(e), "zone") from None
    return v


def _rrule(v: Any) -> str:
    v = text(500)(v).strip()
    v = v[6:] if v.upper().startswith("RRULE:") else v
    if v:
        try:
            recur.parse(v)
        except recur.BadRule as e:
            raise Bad(str(e).removeprefix("rrule: "), "rule") from None
    return v


def _one_of(*allowed: Any) -> Callable[[Any], Any]:
    def f(v: Any) -> Any:
        if isinstance(v, bool) or v not in allowed:
            raise Bad("is not one of " + ", ".join(str(a) for a in allowed), "one_of", allowed=list(allowed))
        return v

    return f


def _anything(v: Any) -> Any:
    return v


_EVENT = {
    "title": text(2000),
    "start": moment,
    "end": moment,
    "all_day": flag,
    "second": _second,
    "location": text(2000),
    "notes": text(100_000),
    "people": many(ref, 50),
    "remind": _remind,
    "countdown": flag,
}
FIELDS: dict[str, dict[str, Callable[[Any], Any]]] = {
    "people": {"name": text(100, True), "color": _color, "order": number, "child": flag, "birthday": _birthday},
    "events": _EVENT | {"tz": _tz, "rrule": _rrule},
    "overrides": _EVENT | {"cancelled": flag},
    "chores": {
        "title": text(300, True),
        "person": ref,
        "days": many(whole_number(0, 6), 7),
        "stars": whole_number(0, 1000),
        "order": number,
        "from": _day_or_none,
        "until": _day_or_none,
        "every": whole_number(1, 8),
        "turns": many(ref, 50),
        "part": _one_of("", "morning", "afternoon", "evening"),
    },
    "done": {"person": ref, "stars": whole_number(0, 1000), "at": number},
    "rewards": {"title": text(300, True), "cost": whole_number(0, 1_000_000), "person": ref, "order": number},
    "spent": {
        "reward": ref,
        "title": text(300),
        "cost": whole_number(0, 1_000_000),
        "person": ref,
        "at": number,
    },
    "meals": {"title": text(500), "notes": text(20_000), "shopping": many(text(300), 200), "recipe": ref},
    "recipes": {
        "title": text(300, True),
        "servings": whole_number(1, 1000),
        "ingredients": many(text(300), 200, twice=True),
        "steps": text(50_000),
        "link": _link_or_none,
    },
    "lists": {"title": text(300, True), "order": number},
    "items": {
        "list": ref,
        "text": text(500, True),
        "done": flag,
        "order": number,
        "person": ref,
        "due": _day_or_none,
        "shelf": text(40),
    },
    "messages": {"text": text(280, True), "person": ref, "until": _day_or_none},
    "feeds": {"name": text(100), "url": link, "color": _color, "person": ref},
    "settings": {
        "name": text(100),
        "tz": lambda v: _tz(v) or _missing(),
        "lang": _one_of("en", "nb"),
        "week_start": whole_number(0, 6),
        "holidays": _one_of("", "NO", "SE", "DK", "GB", "US"),
        "place": _place,
        "dark": _one_of("auto", "on", "off"),
    },
}
# Without these there is no record.
NEEDED = {
    "people": ("name",),
    "events": ("start",),
    "chores": ("title",),
    "rewards": ("title",),
    "lists": ("title",),
    "items": ("list", "text"),
    "recipes": ("title",),
    "messages": ("text",),
    "feeds": ("url",),
}


def _missing() -> str:
    raise Bad("is empty", "empty")


def check(coll: Any, key: Any) -> None:
    if not isinstance(coll, str) or coll not in FIELDS:
        raise Bad("coll: no such kind of record", "kind", field="coll")
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Bad("key: not a key", "key", field="key")
    if coll in ("events", "chores") and len(key) > 109:  # with a date behind it, it is a key too
        raise Bad("key: too long", "too_long", field="key", max=109)
    if coll in ("overrides", "done"):
        parent, _, on = key.rpartition("@")
        if not parent:
            raise Bad("key: not <key>@<date>", "key", field="key")
        _named("key", day, on)
    elif coll == "meals":
        _named("key", day, key)
    elif coll == "settings" and key != "family":
        raise Bad("key: settings are for the family", "key", field="key")


def _named(name: str, f: Callable[[Any], Any], v: Any) -> Any:
    try:
        return f(v)
    except Bad as e:
        inner = e.code_args.get("field")
        said = e.code_args | {"field": f"{name}.{inner}" if inner else name}
        raise Bad(f"{name}: {e}", e.code, **said) from None


def clean(coll: str, values: Any) -> dict[str, Any]:
    if not isinstance(values, dict) or len(values) > 100:
        raise Bad("set: not an object with at most 100 fields", "object", field="set")
    known, out = FIELDS[coll], {}
    for name, v in values.items():
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise Bad("set: a field has a name we cannot take", "name", field="set")
        if coll == "overrides" and name in ("rrule", "tz"):
            raise Bad(f"{name}: is for the whole series", "series_only", field=name)
        out[name] = None if v is None else _named(name, known.get(name, _anything), v)
    return out


def sound(coll: Any, key: Any, fields: Any) -> None:
    """For a record from the disk: raises Bad when it is not one that an edit here could have made."""
    check(coll, key)
    if not isinstance(fields, dict):
        raise Bad("not an object", "object")
    names = list(fields)
    for i in range(0, len(names), 100):
        clean(coll, {n: fields[n] for n in names[i : i + 100]})
    for name in (*NEEDED.get(coll, ()), *(("end",) if coll == "events" else ())):
        if fields.get(name) in (None, ""):
            raise Bad(f"{name}: is missing", "missing", field=name)
    if coll == "events" and len(fields["start"]) != len(fields["end"]):
        raise Bad("end: is not of the same kind as the start", "end_kind", field="end")


def dump(fields: dict[str, Any]) -> str:
    """As JSON; raises Bad for what JSON or a text file cannot hold."""
    try:
        out = json.dumps(fields, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        size = len(out.encode())
    except (ValueError, TypeError, RecursionError):  # NaN, half a surrogate pair, too deep
        raise Bad("set: holds something that cannot be kept", "unkept", field="set") from None
    if size > MAX_RECORD:
        raise Bad("set: the record would be too big", "too_big", field="set", max=MAX_RECORD)
    return out


def same(a: Any, b: Any) -> bool:
    if a is b:
        return True
    return type(a) is type(b) and (a == b if not isinstance(a, list | dict) else json.dumps(a) == json.dumps(b))


# ---- the whole record ----


def merged(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    out = old | new
    return {k: v for k, v in out.items() if v is not None}


def whole(coll: str, old: dict[str, Any], new: dict[str, Any], tz: str) -> dict[str, Any]:
    """`old` with the cleaned values `new` on it. `tz`: the household's, for an event that says none."""
    out = merged(old, new)
    for name in NEEDED.get(coll, ()):
        if out.get(name) in (None, ""):
            raise Bad(f"{name}: is missing", "missing", field=name)
    if coll == "events":
        _event(old, out, {k for k, v in new.items() if v is not None}, tz)
    elif coll == "overrides":
        _override(out, {k for k, v in new.items() if v is not None})
    elif coll == "chores" and out.get("from") and out.get("until") and out["until"] < out["from"]:
        out["until" if "from" in new and "until" not in new else "from"] = ""
    return out


def as_kind(v: str, all_day: bool, end: bool = False) -> str:
    """A date as a time, or the other way round. An end is the first moment after."""
    if all_day and len(v) > 10:
        d = date.fromisoformat(v[:10])
        return (d + recur.DAY if end and v[11:] != "00:00" else d).isoformat()
    return v if all_day or len(v) > 10 else v + "T00:00"


def _event(old: dict[str, Any], out: dict[str, Any], named: set[str], tz: str) -> None:
    """Edits to different fields can meet in ways nobody asked for: an end before a start that was moved, a time in an
    event that has become all day. The one who came last gets what they named; the rest is made to fit."""
    if "all_day" in named:
        all_day = out["all_day"]
    elif "start" in named or not old:
        all_day = len(out["start"]) == 10
    else:
        all_day = bool(old.get("all_day"))
    start = as_kind(out["start"], all_day)
    default = recur.DAY if all_day else timedelta(hours=1)
    length = default
    if old.get("start") and old.get("end") and bool(old.get("all_day")) == all_day:
        length = datetime.fromisoformat(old["end"]) - datetime.fromisoformat(old["start"])
        if old.get("second"):
            a, b = recur.moments(*(datetime.fromisoformat(old[k]) for k in ("start", "end")), old["tz"], old["second"])
            length = b - a
    begin, zone = datetime.fromisoformat(start), "" if all_day else out.get("tz") or tz
    # The second 02:30 of the night the clocks go back: for as long as nobody names another time.
    second: list[str] = []
    if not all_day and not out.get("rrule"):
        said = out.get("second") or () if "second" in named else set(old.get("second") or ()) - named
        if out.get("end") and ("end" in named or "end" in said):
            second = recur.second(start, as_kind(out["end"], False, end=True), zone, said)
        elif "start" in said:
            second = recur.second(start, start, zone, said)
    if out.get("end") is None:
        end = begin + length
    else:
        end = datetime.fromisoformat(as_kind(out["end"], all_day, end=True))
        if all_day and end == begin:
            end = begin + recur.DAY
        if end < begin and "end" not in second:
            if "start" in named and "end" in named:
                raise Bad("end: is before the start", "end_first", field="end")
            if "end" in named:  # said of another day: the time of day is what was meant
                end = datetime.combine(begin, end.time())
            if end < begin or "end" not in named or (all_day and end == begin):
                end = begin + max(length, default if all_day else timedelta())
    if end - begin > MAX_LENGTH:
        raise Bad("end: is too long after the start", "end_far", field="end", max=MAX_LENGTH.days)
    out |= {"start": start, "end": _named("end", moment, recur.show(end, all_day)), "all_day": all_day}
    out["tz"] = zone
    out.pop("second", None)
    if second and (second := recur.second(start, out["end"], zone, second)):  # an end that comes once is not the second
        out["second"] = second
    if not (rrule := out.get("rrule")):
        return
    new_day = begin.date()
    if old.get("rrule") and "rrule" not in named:
        old_day = date.fromisoformat(old["start"][:10])
        if new_day != old_day and not recur.fits(rrule, new_day):
            move = recur.moved(rrule, old_day, old_day, new_day)
            rrule = move.rrule if move else rrule
        rrule = recur.refit(rrule, old["start"], old.get("tz") or "", start, out["tz"])
    else:
        rrule = recur.refit(rrule, start, out["tz"], start, out["tz"])
    out["rrule"] = rrule


def _override(out: dict[str, Any], named: set[str]) -> None:
    """The series is not known here; what is not said comes from it later (recur.Expanded)."""
    start, end = out.get("start"), out.get("end")
    if "all_day" not in named and named & {"start", "end"}:
        out.pop("all_day", None)
        if start and end and (len(start) == 10) != (len(end) == 10):  # what was not said now comes from the series
            out.pop("end" if "start" in named else "start")
            start, end = out.get("start"), out.get("end")
    if out.get("all_day") is not None:
        start = out["start"] = as_kind(start, out["all_day"]) if start else None
        end = out["end"] = as_kind(end, out["all_day"], end=True) if end else None
    if out.get("all_day") or not start or len(start) == 10:
        out.pop("second", None)
    elif "second" not in named and out.get("second"):
        out["second"] = [name for name in out["second"] if name not in named and out.get(name)]
    if not out.get("second"):
        out.pop("second", None)
    if start and end and end < start and "end" not in out.get("second", ()):
        if "start" in named and "end" in named:
            raise Bad("end: is before the start", "end_first", field="end")
        out["end" if "start" in named else "start"] = None
    if start and end and datetime.fromisoformat(end) - datetime.fromisoformat(start) > MAX_LENGTH:
        raise Bad("end: is too long after the start", "end_far", field="end", max=MAX_LENGTH.days)
    for name in ("start", "end"):
        if out.get(name) is None:
            out.pop(name, None)
