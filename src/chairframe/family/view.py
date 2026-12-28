"""What the pages read (docs/family.md, What the pages read).

View(store, clock, accounts).read(first, last) -> dict      `last` is not in it
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from datetime import date, datetime
from datetime import time as clock_time
from typing import Any

from . import recur
from .store import Store

MAX_DAYS = 62


class View:
    def __init__(
        self,
        store: Store,
        clock: Callable[[], float] = time.time,
        accounts: Callable[[], list[dict[str, Any]]] = lambda: [],
    ) -> None:
        self._store, self._clock, self._accounts = store, clock, accounts
        self._lock = threading.Lock()
        self._rev, self._tz = 0, ""  # what is below was made for these
        # event -> itself ready for windows, and what every occurrence of it has
        self._ready: dict[str, tuple[recur.Expanded, dict[str, Any]]] = {}
        self._windows: OrderedDict[tuple[date, date], dict[str, list[dict[str, Any]]]] = OrderedDict()

    def now(self) -> datetime:
        """The household's wall clock."""
        tz = recur.zone(self._store.settings()["tz"])
        return datetime.fromtimestamp(self._clock(), tz).replace(tzinfo=None)

    def read(self, first: date, last: date) -> dict[str, Any]:
        store = self._store
        accounts = self._accounts()  # may wait for the sync: not with the store locked
        with self._lock, store.reading():
            now = self.now()
            settings = store.settings()
            return {
                "rev": store.rev,
                "now": now.isoformat(timespec="minutes"),
                "today": now.date().isoformat(),
                "settings": {k: settings[k] for k in ("name", "tz", "lang", "week_start")},
                "people": self._people(),
                "events": self._events(first, last, settings["tz"]),
                "chores": self._chores(first, last),
                "rewards": [
                    {"key": k, "title": r["title"], "cost": r.get("cost", 0), "person": self._person(r)}
                    for k, r in self._sorted("rewards")
                ],
                "meals": {
                    k: {"title": m.get("title", ""), "notes": m.get("notes", ""), "shopping": m.get("shopping", [])}
                    for k, m in sorted(store.all("meals").items())
                    if first.isoformat() <= k < last.isoformat()
                },
                "lists": self._lists(),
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
                "order": p.get("order", 0),
                "stars": stars.get(k, 0),
            }
            for k, p in self._sorted("people")
        ]

    def _chores(self, first: date, last: date) -> list[dict[str, Any]]:
        a, b = first.isoformat(), last.isoformat()
        done: dict[str, dict[str, str]] = {}
        for key, d in self._store.all("done").items():
            if a <= key[-10:] < b:
                done.setdefault(key[:-11], {})[key[-10:]] = d.get("person", "")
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
                "done": done.get(k, {}),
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
                item = {"key": k, "text": i["text"], "done": i.get("done", False), "order": i.get("order", 0)}
                lists[i["list"]]["items"].append(item)
        return list(lists.values())

    # ---- events ----

    def _events(self, first: date, last: date, tz: str) -> list[dict[str, Any]]:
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
                self._ready[key] = _made_ready(key, f, store.overrides(key), tz)
        for (a, b), shown in self._windows.items():
            self._look(shown, changed, a, b)
        if (shown := self._windows.get((first, last))) is None:
            shown = self._windows[first, last] = {}
            self._look(shown, self._ready, first, last)
            if len(self._windows) > 16:
                self._windows.popitem(last=False)
        there = store.all("people")
        out = [e | {"people": [p for p in e["people"] if p in there]} for found in shown.values() for e in found]
        return sorted(out, key=lambda e: (e["start"], e["title"], e["id"]))

    def _look(self, shown: dict[str, list[dict[str, Any]]], keys: Iterable[str], first: date, last: date) -> None:
        """Puts what these events have in the window there, or takes it out."""
        a, b = datetime.combine(first, clock_time()), datetime.combine(last, clock_time())
        for key in keys:
            event, common = self._ready.get(key, (None, {}))
            if event and (found := event.window(a, b)):
                shown[key] = [_shown(key, common, occ) for occ in found]
            else:
                shown.pop(key, None)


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
    for name in ("title", "location", "notes", "people"):
        if name in occ.change:
            out[name] = occ.change[name]
    return out
