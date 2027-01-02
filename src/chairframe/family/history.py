"""What was changed, by whom, and how to take it back (docs/family-more.md). store.py writes it down.

History(store).entries(before, limit)      for the pages, newest first
history.restore(rev, client, who) -> rev            puts everything that edit touched back as it was before it
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from .fields import sound
from .store import Store

log = logging.getLogger(__name__)

BACKUP = "backup"  # the `coll` of the edit that put a backup in
# When these are other ones, an event's single dates belong to other days.
_WHEN = ("start", "all_day", "tz", "rrule")


class NotThere(LookupError):
    """There is no such change, or it is too long ago."""


class CannotUndo(Exception):
    """The text says why."""


class History:
    def __init__(self, store: Store) -> None:
        self._store = store
        store.name_of = self._name_of

    def _name_of(self, client: str) -> str:
        """A linked calendar's name; other clients say who they are with each edit. The store asks while it saves."""
        if not client.startswith("sync:"):
            return ""
        with self._store.transaction() as db:
            try:
                row = db.execute("SELECT name FROM sync_accounts WHERE key = ?", (client[5:],)).fetchone()
            except sqlite3.OperationalError:  # this server runs without the sync
                return ""
        return row[0] if row else ""

    def entries(self, before: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._store.transaction() as db:
            found = db.execute(
                "SELECT rev, at, who, coll, key, before, after FROM history WHERE n = 0 AND rev < ?"
                " ORDER BY rev DESC LIMIT ?",
                (2**62 if before is None else before, limit),
            ).fetchall()
            out = []
            for row in found:
                try:
                    out.append(self._entry(*row))
                except (ValueError, TypeError, AttributeError):
                    log.warning("family calendar: change %s in the history cannot be read", row[0])
            return out

    def _entry(
        self, rev: int, at: float, who: str, coll: str, key: str, before: str | None, after: str | None
    ) -> dict[str, Any]:
        old, new = json.loads(before) if before else {}, json.loads(after) if after else {}
        if coll == BACKUP:
            what = "change"
        elif coll == "overrides":  # the date was there before, and is there after it has become like the others again
            what = "delete" if new.get("cancelled") else "change"
        else:
            what = "new" if before is None else "delete" if after is None else "change"
        parts = [k for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)] if what == "change" else []
        title = self._title(coll, key, new or old)
        return {
            "rev": rev,
            "at": at,
            "by": who,
            "coll": coll,
            "key": key,
            "what": what,
            "title": title,
            "fields": parts,
        }

    def _title(self, coll: str, key: str, fields: dict[str, Any]) -> str:
        title = fields.get("title") or fields.get("name") or fields.get("text") or ""
        above = {"overrides": "events", "done": "chores"}.get(coll)
        if not title and above and (r := self._store.record(above, key[:-11])):
            title = r.fields.get("title", "")
        return str(title)

    def restore(self, rev: int, client: str, who: str = "") -> int:
        store = self._store
        with store.transaction() as db:
            try:
                rows = [
                    (coll, key, json.loads(before) if before else None)
                    for coll, key, before in db.execute(
                        "SELECT coll, key, before FROM history WHERE rev = ? ORDER BY n", (rev,)
                    )
                ]
                for coll, key, fields in rows:
                    if fields is not None and coll != BACKUP:
                        sound(coll, key, fields)
            except ValueError:
                raise CannotUndo("what was there before cannot be read any more") from None
            if not rows:
                raise NotThere("this change is not remembered any more")
            events = {key: fields for coll, key, fields in rows if coll == "events"}
            for key in events:
                self._not_divided_since(db, key, rev)
            if any(coll == "settings" and fields is None for coll, _, fields in rows):
                raise CannotUndo("this is how the calendar began: it cannot be taken back")
            with store.work(client, who) as work:
                if rows[0][0] == BACKUP:
                    work.about = BACKUP
                    for coll, key, fields in rows[1:]:
                        _put(work, coll, key, fields)
                    return work.rev if work.new else store.rev
                whole = set()  # events whose dates are all put back already
                for coll, key, fields in rows:
                    if coll == "events":
                        if self._event(db, work, rev, key, fields):
                            whole.add(key)
                    elif coll == "overrides":
                        if key[:-11] in whole:
                            continue
                        if key[:-11] not in events:
                            # "This and all later dates" has given it to another event since that change
                            key = work.follow(coll, key, lambda at, _: at <= rev, itself=True)
                            _put(work, coll, key, fields)
                            _wake(work, "events", key[:-11])
                        else:
                            _put(work, coll, key, fields)
                    else:
                        _put(work, coll, key, fields)
                        if coll == "lists" and fields is None:
                            for _, k, _ in work.under(coll, key):
                                _put(work, "items", k, None)
                        if coll == "items" and fields:
                            _wake(work, "lists", fields["list"])
                return work.rev if work.new else store.rev

    def _not_divided_since(self, db: sqlite3.Connection, key: str, rev: int) -> None:
        """Else its later dates would be there twice: in it, and in the event they were given to."""
        there = "SELECT dest FROM splits WHERE event = ? UNION SELECT dest FROM became WHERE event = ?"
        for (dest,) in db.execute(there, (key, key)).fetchall():
            r = self._store.record("events", dest)
            if r and not r.gone and r.created > rev:
                raise CannotUndo("the later dates have become an event of their own since: undo that first")

    def _event(self, db: sqlite3.Connection, work: Any, rev: int, key: str, fields: dict[str, Any] | None) -> bool:
        """Whether its single dates are done too."""
        if fields is None:
            _put(work, "events", key, None)
            for _, k, _ in work.under("events", key):
                _put(work, "overrides", k, None)
            return True
        _wake(work, "events", key)
        now = work.find("events", key)
        _put(work, "events", key, fields)
        if now and all(now.fields.get(name) == fields.get(name) for name in _WHEN):
            return False
        # Its dates go back to other days, and what was said of each of them with them: as it was then.
        there = {k: None if r.gone else r.fields for _, k, r in work.under("events", key)}
        then: dict[str, dict[str, Any] | None] = {}
        for k, before in db.execute(
            "SELECT key, before FROM history WHERE rev >= ? AND coll = 'overrides' AND substr(key, 1, ?) = ?"
            " ORDER BY rev",
            (rev, len(key) + 1, key + "@"),
        ):
            if len(k) == len(key) + 11:
                then.setdefault(k, json.loads(before) if before else None)
        for k, change in (there | then).items():
            _put(work, "overrides", k, change)
        return True


def _put(work: Any, coll: str, key: str, fields: dict[str, Any] | None) -> None:
    """The record as it was; None: it was not there."""
    if fields is not None:
        work.write(coll, key, fields)
    elif (old := work.find(coll, key)) and not old.gone:
        work.write(coll, key, old.fields, gone=True)


def _wake(work: Any, coll: str, key: str) -> None:
    """An event or a list that is gone comes back, with what went with it."""
    if (old := work.find(coll, key)) and old.gone:
        work.write(coll, key, old.fields)
        work.revive_under(coll, key, old.gone)
