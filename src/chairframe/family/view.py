"""What the pages read (docs/family.md, What the pages read; docs/family-more.md).

View(store, clock, accounts, feeds, weather, invited)
    .read(first, last) -> dict      `last` is not in it
    .search(words) -> dict
"""

from __future__ import annotations

import logging
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from typing import Any

from . import chores, holidays, recur
from .feeds import Feeds
from .store import DEFAULTS, Record, Store
from .weather import Weather

log = logging.getLogger(__name__)

MAX_DAYS = 62
MAX_COUNTDOWNS = 5
MAX_FOUND = 30
MESSAGE_DAYS = 7  # shown for, when it does not say until when
SETTINGS = DEFAULTS | {"holidays": "", "place": None, "dark": "auto"}


class View:
    def __init__(
        self,
        store: Store,
        clock: Callable[[], float] = time.time,
        accounts: Callable[[], list[dict[str, Any]]] = lambda: [],
        feeds: Feeds | None = None,
        weather: Weather | None = None,
        invited: Callable[[], dict[str, str]] = dict,
    ) -> None:
        self._store, self._clock, self._accounts, self._invited = store, clock, accounts, invited
        self._feeds, self._weather = feeds, weather
        self._lock = threading.Lock()
        self._rev, self._tz = 0, ""  # what is below was made for these
        # event -> itself ready for windows, and what every occurrence of it has
        self._ready: dict[str, tuple[recur.Expanded, dict[str, Any]]] = {}
        self._windows: OrderedDict[tuple[date, date], dict[str, list[dict[str, Any]]]] = OrderedDict()
        self._countdown: tuple[Any, list[dict[str, Any]]] = (None, [])
        self._fed: tuple[Any, dict[tuple[date, date], list[dict[str, Any]]]] = (None, {})

    def time(self) -> float:
        return self._clock()

    def now(self) -> datetime:
        """The household's wall clock."""
        tz = recur.zone(self._store.settings()["tz"])
        return datetime.fromtimestamp(self._clock(), tz).replace(tzinfo=None)

    def read(self, first: date, last: date) -> dict[str, Any]:
        out = self._read(first, last)
        # After the events, so that none is here before it is known to be one
        invited = self._invited()
        out["events"] = [e | {"invited": invited[e["event"]]} if e["event"] in invited else e for e in out["events"]]
        return out

    def _read(self, first: date, last: date) -> dict[str, Any]:
        store = self._store
        accounts = self._accounts()  # may wait for the sync: not with the store locked
        with self._lock, store.reading():
            now = self.now()
            settings = SETTINGS | store.settings()
            today = now.date()
            return {
                "rev": store.rev,
                "time": self.time(),
                "now": now.isoformat(timespec="minutes"),
                "today": today.isoformat(),
                "settings": {k: settings[k] for k in SETTINGS},
                "people": self._people(),
                "events": self._events(first, last, settings["tz"]),
                "days": self._days(first, last, settings),
                "countdowns": self._countdowns(today, settings["tz"]),
                "chores": self._chores(first, last, settings["week_start"]),
                "rewards": [
                    {"key": k, "title": r["title"], "cost": r.get("cost", 0), "person": self._person(r)}
                    for k, r in self._sorted("rewards")
                ],
                "meals": {
                    k: {
                        "title": m.get("title", ""),
                        "notes": m.get("notes", ""),
                        "shopping": m.get("shopping", []),
                        "recipe": m["recipe"] if m.get("recipe") and store.get("recipes", m["recipe"]) else "",
                    }
                    for k, m in sorted(store.all("meals").items())
                    if first.isoformat() <= k < last.isoformat()
                },
                "recipes": sorted(
                    ({"key": k, "title": r["title"]} for k, r in store.all("recipes").items()),
                    key=lambda r: (r["title"].casefold(), r["key"]),
                ),
                "lists": self._lists(),
                "messages": self._messages(today, settings["tz"]),
                "feeds": self._feed_states(),
                "accounts": accounts,
            }

    def _sorted(self, coll: str) -> list[tuple[str, dict[str, Any]]]:
        """By `order`, then as they were made."""
        found = sorted(self._store.records(coll).items(), key=lambda kr: (kr[1].fields.get("order", 0), kr[1].created))
        return [(k, r.fields) for k, r in found]

    def _person(self, fields: dict[str, Any]) -> str:
        """Someone who is not there any more is no one in particular."""
        key = fields.get("person", "")
        return key if key and self._store.get("people", key) else ""

    def _people(self) -> list[dict[str, Any]]:
        stars: dict[str, int] = {}
        for d in self._store.all("done").values():
            stars[d.get("person", "")] = stars.get(d.get("person", ""), 0) + d.get("stars", 0)
        for s in self._store.all("spent").values():
            stars[s.get("person", "")] = stars.get(s.get("person", ""), 0) - s.get("cost", 0)
        return [
            {
                "key": k,
                "name": p["name"],
                "color": p.get("color", "#868e96"),
                "child": p.get("child", False),
                "birthday": p.get("birthday", ""),
                "order": p.get("order", 0),
                "stars": stars.get(k, 0),
            }
            for k, p in self._sorted("people")
        ]

    def _days(self, first: date, last: date, settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Only those that have something."""
        out: dict[str, dict[str, Any]] = {}
        for day, names in holidays.on(settings["holidays"], first, last, settings["lang"]).items():
            out.setdefault(day.isoformat(), {})["holiday"] = names
        for key, p in self._sorted("people"):
            born = p.get("birthday", "")
            for year in range(first.year, last.year + 1) if born else ():
                age = None if born.startswith("--") else year - int(born[:4])
                day = _in_year(year, born[-5:])
                if first <= day < last and (age is None or age >= 0):
                    told = {"person": key, "name": p["name"], "age": age}
                    out.setdefault(day.isoformat(), {}).setdefault("birthdays", []).append(told)
        for text, weather in (self._weather.days() if self._weather else {}).items():
            if first.isoformat() <= text < last.isoformat():
                out.setdefault(text, {})["weather"] = weather
        return dict(sorted(out.items()))

    def _countdowns(self, today: date, tz: str) -> list[dict[str, Any]]:
        self._refresh(tz)
        stamp = (self._store.rev, today, tz)
        if self._countdown[0] != stamp:
            found = []
            for key, (event, common) in self._ready.items():
                if common["countdown"]:
                    one = event.near(today, lambda occ: occ.change.get("countdown") is not False)
                    ones = [one] if one else []
                else:  # perhaps one of its dates
                    said = [d for d, change in event.overrides.items() if change.get("countdown")]
                    ones = [occ for d in said if (occ := event.on(d))]
                    ones = sorted(ones, key=lambda occ: occ.start)
                ones = [occ for occ in ones if occ.start.date() >= today][:1]
                found += [(occ.start, _shown(key, common, occ)) for occ in ones]
            found.sort(key=lambda f: (f[0], f[1]["title"], f[1]["id"]))
            there = self._store.all("people")
            out = [
                {
                    "event": e["event"],
                    "title": e["title"],
                    "date": start.date().isoformat(),
                    "days": (start.date() - today).days,
                    "people": [p for p in e["people"] if p in there],
                }
                for start, e in found[:MAX_COUNTDOWNS]
            ]
            self._countdown = (stamp, out)
        return self._countdown[1]

    def _messages(self, today: date, tz: str) -> list[dict[str, Any]]:
        """The newest first."""
        out = []
        for key, r in self._store.records("messages").items():
            if (last := until(r, tz)) >= today.isoformat():
                text, person = r.fields["text"], self._person(r.fields)
                out.append({"key": key, "text": text, "person": person, "until": last, "at": _written(r)})
        return sorted(out, key=lambda m: (-m["at"], m["key"]))

    def _feed_states(self) -> list[dict[str, Any]]:
        out = []
        for key, f in self._sorted("feeds"):
            state = self._feeds.state(key) if self._feeds else {"state": "new", "read_at": None, "problem": ""}
            name = f.get("name") or state.pop("name", "")
            shown = {"key": key, "name": name, "color": f.get("color", "#868e96"), "person": self._person(f)}
            out.append(shown | {k: state[k] for k in ("state", "read_at", "problem")})
        return out

    def _chores(self, first: date, last: date, week_start: int) -> list[dict[str, Any]]:
        a, b = first.isoformat(), last.isoformat()
        done: dict[str, dict[str, str]] = {}
        gave: dict[str, dict[str, int]] = {}
        for key, d in self._store.all("done").items():
            if a <= key[-10:] < b:
                done.setdefault(key[:-11], {})[key[-10:]] = d.get("person", "")
                gave.setdefault(key[:-11], {})[key[-10:]] = d.get("stars", 0)
        people = self._store.all("people")
        return [
            {
                "key": k,
                "title": c["title"],
                "person": self._person(c),
                "days": c.get("days", []),
                "stars": c.get("stars", 0),
                "order": c.get("order", 0),
                "from": c.get("from", ""),
                "until": c.get("until", ""),
                "every": c.get("every", 1),
                "turns": [p for p in c.get("turns", []) if p in people],
                "part": c.get("part", ""),
                "who": chores.who(c, first, last, people, week_start),
                "done": done.get(k, {}),
                "gave": {d: n for d, n in gave.get(k, {}).items() if n != c.get("stars", 0)},
            }
            for k, c in self._sorted("chores")
            if (c.get("from") or a) < b and (c.get("until") or a) >= a
        ]

    def _lists(self) -> list[dict[str, Any]]:
        lists = {
            k: {"key": k, "title": v["title"], "order": v.get("order", 0), "items": []}
            for k, v in self._sorted("lists")
        }
        for k, i in self._sorted("items"):
            if i["list"] in lists:
                item = {
                    "key": k,
                    "text": i["text"],
                    "done": i.get("done", False),
                    "order": i.get("order", 0),
                    "person": self._person(i),
                    "due": i.get("due", ""),
                    "shelf": i.get("shelf", ""),
                }
                lists[i["list"]]["items"].append(item)
        return list(lists.values())

    # ---- events ----

    def _refresh(self, tz: str) -> None:
        """Only what changed since the last time is worked out again."""
        store = self._store
        if tz != self._tz:
            self._tz, self._ready, self._windows = tz, {}, OrderedDict()
            changed = set(store.records("events"))
        elif self._rev != store.rev:
            keys = store.changes_since(self._rev)
            changed = {k for coll, k in keys if coll == "events"} | {k[:-11] for coll, k in keys if coll == "overrides"}
        else:
            changed = set()
        self._rev = store.rev
        for key in changed:
            if (f := store.get("events", key)) is None:
                self._ready.pop(key, None)
            else:
                try:
                    self._ready[key] = _made_ready(key, f, store.overrides(key), tz)
                except Exception:  # whatever is wrong with one, the others are shown
                    log.exception("family calendar: event %s cannot be shown", key)
                    self._ready.pop(key, None)
        for (a, b), shown in self._windows.items():
            self._look(shown, changed, a, b)

    def _events(self, first: date, last: date, tz: str) -> list[dict[str, Any]]:
        self._refresh(tz)
        if (shown := self._windows.get((first, last))) is None:
            shown = self._windows[first, last] = {}
            self._look(shown, self._ready, first, last)
            if len(self._windows) > 16:
                self._windows.popitem(last=False)
        there = self._store.all("people")
        out = [e | {"people": [p for p in e["people"] if p in there]} for found in shown.values() for e in found]
        out += self._feed_events(first, last)
        return sorted(out, key=lambda e: (e["start"], e["title"], e["id"]))

    def _feed_events(self, first: date, last: date) -> list[dict[str, Any]]:
        if not self._feeds:
            return []
        stamp = (self._feeds.version, *self._store.changed("feeds", "people"))
        if self._fed[0] != stamp:
            self._fed = (stamp, {})
        windows = self._fed[1]
        if (first, last) not in windows:
            a, b = datetime.combine(first, clock_time()), datetime.combine(last, clock_time())
            out = []
            for key, f in self._store.all("feeds").items():
                person = self._person(f)
                for id_, (event, common) in self._feeds.events(key).items():
                    out += [_from_feed(key, id_, person, common, occ) for occ in event.window(a, b)]
            if len(windows) > 16:
                windows.clear()
            windows[first, last] = out
        return windows[first, last]

    # ---- searching ----

    def search(self, words: str) -> dict[str, list[dict[str, Any]]]:
        """Records with all these words, or parts of words. Only when there is none, å counts as a, and é as e."""
        asked = _plain(words).split()[:10]
        none: dict[str, list[dict[str, Any]]] = {"events": [], "recipes": [], "items": []}
        if not asked:
            return none
        with self._lock, self._store.reading():
            self._refresh(self._store.settings()["tz"])
            for form in (_plain, _bare):
                want = [form(w) for w in asked]

                def has(*texts: str, form: Callable[[str], str] = form, want: list[str] = want) -> bool:
                    text = form("\n".join(texts))
                    return all(w in text for w in want)

                found = {
                    "events": self._find_events(has),
                    "recipes": [
                        {"key": k, "title": r["title"]}
                        for k, r in sorted(self._store.all("recipes").items(), key=lambda kr: kr[1]["title"].casefold())
                        if has(r["title"], *r.get("ingredients", []))
                    ][:MAX_FOUND],
                    "items": self._find_items(has),
                }
                if any(found.values()):
                    return found
        return none

    def _find_events(self, has: Callable[..., bool]) -> list[dict[str, Any]]:
        today = self.now().date()
        there = self._store.all("people")
        found = []
        for key, (event, common) in self._ready.items():
            if occ := _found(event, common, today, has):
                shown = _shown(key, common, occ)
                found.append(shown | {"people": [p for p in shown["people"] if p in there]})
        for key, f in self._store.all("feeds").items() if self._feeds else ():
            assert self._feeds
            for id_, (event, common) in self._feeds.events(key).items():
                if occ := _found(event, common, today, has):
                    found.append(_from_feed(key, id_, self._person(f), common, occ))
        text = today.isoformat()
        coming = sorted((e for e in found if e["start"] >= text), key=lambda e: (e["start"], e["id"]))
        past = sorted((e for e in found if e["start"] < text), key=lambda e: (e["start"], e["id"]), reverse=True)
        return (coming + past)[:MAX_FOUND]

    def _find_items(self, has: Callable[..., bool]) -> list[dict[str, Any]]:
        """Those still to do first."""
        lists = self._store.all("lists")
        found = [
            {
                "key": k,
                "list": i["list"],
                "title": lists[i["list"]]["title"],
                "text": i["text"],
                "done": i.get("done", False),
            }
            for k, i in self._sorted("items")
            if i["list"] in lists and has(i["text"])
        ]
        return sorted(found, key=lambda i: i["done"])[:MAX_FOUND]

    def _look(self, shown: dict[str, list[dict[str, Any]]], keys: Iterable[str], first: date, last: date) -> None:
        """Puts what these events have in the window there, or takes it out."""
        a, b = datetime.combine(first, clock_time()), datetime.combine(last, clock_time())
        for key in keys:
            event, common = self._ready.get(key, (None, {}))
            try:
                found = [_shown(key, common, occ) for occ in event.window(a, b)] if event else []
            except Exception:
                log.exception("family calendar: event %s cannot be shown", key)
                found = []
            if found:
                shown[key] = found
            else:
                shown.pop(key, None)


def _written(message: Record) -> float:
    return message.times["text"][0] if "text" in message.times else message.at


def until(message: Record, tz: str) -> str:
    """The last day a message is shown."""
    if said := message.fields.get("until"):
        return str(said)
    return (datetime.fromtimestamp(_written(message), recur.zone(tz)).date() + timedelta(days=MESSAGE_DAYS)).isoformat()


def _made_ready(
    key: str, f: dict[str, Any], overrides: dict[str, dict[str, Any]], tz: str
) -> tuple[recur.Expanded, dict[str, Any]]:
    rrule = f.get("rrule", "")
    common = {
        "event": key,
        "repeats": bool(rrule),
        "rrule": recur.for_people(rrule, f["start"], f.get("tz", "")),
        "tz": f.get("tz", ""),
        "title": f.get("title", ""),
        "location": f.get("location", ""),
        "notes": f.get("notes", ""),
        "people": f.get("people", []),
        "remind": f.get("remind", []),
        "countdown": f.get("countdown", False),
        "feed": "",
    }
    return recur.Expanded(f, overrides, tz), common


def _shown(key: str, common: dict[str, Any], occ: recur.Occurrence) -> dict[str, Any]:
    day = occ.date.isoformat() if occ.date else None
    out = common | {
        "id": f"{key}@{day}" if day else key,
        "date": day,
        "changed": bool(occ.change.keys() - {"cancelled"}),
        "start": recur.show(occ.start, occ.all_day),
        "end": recur.show(occ.end, occ.all_day),
        "all_day": occ.all_day,
    }
    if occ.minutes is not None:
        out["minutes"] = occ.minutes
    for name in ("title", "location", "notes", "people", "remind", "countdown"):
        if name in occ.change:
            out[name] = occ.change[name]
    return out


def _from_feed(feed: str, id_: str, person: str, common: dict[str, Any], occ: recur.Occurrence) -> dict[str, Any]:
    out = _shown("", common | {"people": [person] if person else [], "remind": [], "countdown": False}, occ)
    return out | {"id": f"f:{feed}:{id_}@{(occ.date or occ.start.date()).isoformat()}", "feed": feed}


def _in_year(year: int, month_day: str) -> date:
    """Someone born on 29 February has their day on the 28th in other years."""
    try:
        return date.fromisoformat(f"{year}-{month_day}")
    except ValueError:
        return date(year, 2, 28)


def _found(
    event: recur.Expanded, common: dict[str, Any], today: date, has: Callable[..., bool]
) -> recur.Occurrence | None:
    """The occurrence to show for a search: the next, else the last, of the series or of the dates that match."""
    names = ("title", "location", "notes")
    if has(*(common[n] for n in names)):
        return event.near(today)
    own = [d for d, change in event.overrides.items() if any(change.get(n) for n in names)]
    ones = [
        occ
        for d in own
        if (occ := event.on(d)) and has(*(v if (v := occ.change.get(n)) is not None else common[n] for n in names))
    ]
    coming = [occ for occ in ones if occ.start.date() >= today]
    return min(coming, key=lambda occ: occ.start) if coming else max(ones, key=lambda occ: occ.start, default=None)


def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _bare(text: str) -> str:
    """Without the marks on letters."""
    text = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c)).translate(_BARE)


_BARE = str.maketrans({"ø": "o", "æ": "ae", "đ": "d", "ð": "d", "ł": "l", "þ": "th"})
