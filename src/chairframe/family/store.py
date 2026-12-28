"""The family's records and the order of the edits (docs/family.md, Edits).

One SQLite file and a copy of it in memory: reading never waits for a disk, and an edit is on disk before it is
answered. One lock, held by whoever writes; `transaction()` holds it longer, for reading and writing in one piece.

store = Store(path)
store.apply(client, ops, now=None, tz=None) -> [{"id", "rev"} | {"id", "error"}]
store.rev, store.get(coll, key), store.all(coll), store.record(coll, key), store.field_times(coll, key)
store.changes_since(rev) -> [(coll, key)]     deletions included
with store.work(client) as w: ...             one edit made of whole records (history.py, backup.py)
with store.transaction() as db: ...           all of it or nothing, `db`: the connection, for tables of one's own
store.wait(after, timeout), store.listen(f)   when something is newer
store.touch()                                 something that is no record is newer

What it hands out is the store's own: do not change it.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import chores, recur
from . import fields as f
from .fields import Bad

log = logging.getLogger(__name__)

KEEP_ANSWERS = 30 * 86_400  # an edit sent again after this is a new one
KEEP_BACKUPS = 7
KEEP_HISTORY = 90 * 86_400
MAX_HISTORY = 100_000, 48 * 1024 * 1024  # records and bytes; the oldest go first
DEFAULTS = {"name": "", "tz": "UTC", "lang": "en", "week_start": 0}
# Known by a date or the like, not by a made-up key: after a delete, the next one there has nothing to do with it.
_BY_DATE = ("overrides", "meals", "done")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS records (
    coll TEXT NOT NULL, key TEXT NOT NULL, fields TEXT NOT NULL, times TEXT NOT NULL,
    rev INTEGER NOT NULL, at REAL NOT NULL, client TEXT NOT NULL, other INTEGER NOT NULL,
    gone INTEGER NOT NULL, created INTEGER NOT NULL, PRIMARY KEY (coll, key)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS records_rev ON records (rev);
CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, at REAL NOT NULL, answer TEXT NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS answers_at ON answers (at);
CREATE TABLE IF NOT EXISTS splits (event TEXT NOT NULL, day TEXT NOT NULL, dest TEXT NOT NULL, PRIMARY KEY (event, day))
WITHOUT ROWID;
"""
# Every change, for history.py: the records of one edit in their order, the one it was about first (n = 0). `before` and
# `after` are the fields as JSON; NULL: it was not there. `who` is the device's or the linked calendar's name.
_HISTORY = """
CREATE TABLE history (
    rev INTEGER NOT NULL, n INTEGER NOT NULL, at REAL NOT NULL, size INTEGER NOT NULL, client TEXT NOT NULL,
    who TEXT NOT NULL, coll TEXT NOT NULL, key TEXT NOT NULL, before TEXT, after TEXT, PRIMARY KEY (rev, n)
) WITHOUT ROWID;
CREATE INDEX history_first ON history (rev) WHERE n = 0;
"""


@dataclass(frozen=True, slots=True)
class Record:
    fields: dict[str, Any]
    times: dict[str, tuple[float, int]]  # field -> when it got its value, and the revision
    rev: int
    at: float  # of the last change, a delete too
    client: str  # who made it
    other: int  # the last revision by anyone else
    gone: int  # the revision that deleted it; 0: it is there
    created: int

    def seen(self, base: int | None, client: str) -> bool:
        """Whether this client, having seen `base`, knew all of it. One knows one's own edits."""
        return base is None or (self.other if self.client == client else self.rev) <= base


class Store:
    def __init__(
        self,
        path: Path | str,
        *,
        clock: Callable[[], float] = time.time,
        backups: Path | None = None,
        durable: bool = True,
    ) -> None:
        """`durable` False: a power cut may take the last edits (for tests)."""
        self.path = Path(path)
        self._clock = clock
        self._backups = backups or self.path.parent / "family-backups"
        self._lock = threading.RLock()
        self._news = threading.Condition()
        self._listeners: list[Callable[[], None]] = []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA synchronous={'FULL' if durable else 'OFF'}")
            db.executescript(_SCHEMA)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'history'").fetchone():
                _begin_history(db, clock())
            self._data: dict[str, dict[str, Record]] = {coll: {} for coll in f.FIELDS}
            self._changed = dict.fromkeys(f.FIELDS, 0)
            self._under: dict[str, set[str]] = {}  # event -> keys of its overrides, deleted ones too
            for coll, key, fields, times, *rest in db.execute(
                "SELECT coll, key, fields, times, rev, at, client, other, gone, created FROM records"
            ):
                r = Record(json.loads(fields), {k: (t[0], t[1]) for k, t in json.loads(times).items()}, *rest)
                self._put(coll, key, r)
            row = db.execute("SELECT value FROM meta WHERE name = 'rev'").fetchone()
            self._rev: int = row[0] if row else 0
            self._splits: dict[str, dict[str, str]] = {}
            for event, day, dest in db.execute("SELECT event, day, dest FROM splits"):
                self._splits.setdefault(event, {})[day] = dest
            rows, size = db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM history").fetchone()
            self._history: tuple[int, int] = (rows, size)
        except BaseException:
            db.close()
            raise
        self._depth, self._doomed = 0, False
        self._undo: list[tuple[str, str, Record | None]] = []
        self._before = (self._rev, dict(self._changed), self._history)
        self.name_of: Callable[[str], str] = lambda client: ""  # who a client is, when an edit does not say
        self._backed_up = max((p.stem[-10:] for p in self._backups.glob("family-*.sqlite3")), default="")
        self._backup: threading.Thread | None = None

    def close(self) -> None:
        if self._backup:
            self._backup.join()
        with self._lock:
            self._db.close()

    # ---- reading ----

    @property
    def rev(self) -> int:
        return self._rev

    def changed(self, *colls: str) -> tuple[int, ...]:
        """The revisions of the last change to these: equal means nothing there is new."""
        return tuple(self._changed[c] for c in colls)

    def get(self, coll: str, key: str) -> dict[str, Any] | None:
        r = self._data[coll].get(key)
        return r.fields if r and not r.gone else None

    def record(self, coll: str, key: str) -> Record | None:
        """Also of a deleted one, with what it held."""
        return self._data[coll].get(key)

    def field_times(self, coll: str, key: str) -> dict[str, float]:
        """When each field got its value, by the server's clock (or the `now` it was given)."""
        r = self._data[coll].get(key)
        return {name: at for name, (at, _) in r.times.items()} if r else {}

    def all(self, coll: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {key: r.fields for key, r in self._data[coll].items() if not r.gone}

    def records(self, coll: str) -> dict[str, Record]:
        with self._lock:
            return {key: r for key, r in self._data[coll].items() if not r.gone}

    def overrides(self, event: str) -> dict[str, dict[str, Any]]:
        """The single-date changes of an event, by date."""
        with self._lock:
            there = self._data["overrides"]
            return {k[-10:]: there[k].fields for k in sorted(self._under.get(event, ())) if not there[k].gone}

    def settings(self) -> dict[str, Any]:
        return DEFAULTS | (self.get("settings", "family") or {})

    def changes_since(self, rev: int) -> list[tuple[str, str]]:
        with self._lock:
            return self._db.execute("SELECT coll, key FROM records WHERE rev > ? ORDER BY rev", (rev,)).fetchall()

    def wait(self, after: int, timeout: float) -> int:
        """Until the revision is another than `after`, or the time is up. Not while holding a transaction."""
        with self._news:
            self._news.wait_for(lambda: self._rev != after, timeout)
        return self._rev

    def touch(self) -> None:
        """Something the pages show has changed that is not a record (the weather, a calendar by link): a new revision,
        so that they read again."""
        with self.transaction():
            self._rev += 1

    def listen(self, f: Callable[[], None]) -> None:
        """Calls f after each change that was saved, in the thread that made it."""
        self._listeners.append(f)

    def reading(self) -> threading.RLock:
        """`with store.reading():` everything read is of one revision."""
        return self._lock

    # ---- writing ----

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._db.execute("BEGIN IMMEDIATE")
                self._undo, self._doomed = [], False
                self._before = (self._rev, dict(self._changed), self._history)
                splits = {event: dict(days) for event, days in self._splits.items()}
            self._depth += 1
            try:
                yield self._db
                if outer:
                    if self._doomed:
                        raise RuntimeError("a part of this transaction failed")
                    if self._rev != self._before[0]:
                        self._db.execute("INSERT OR REPLACE INTO meta VALUES ('rev', ?)", (self._rev,))
                    self._db.execute("COMMIT")
            except BaseException:
                self._doomed = True
                if outer:
                    if self._db.in_transaction:
                        self._db.execute("ROLLBACK")
                    for coll, key, was in reversed(self._undo):
                        self._put(coll, key, was)
                    self._rev, self._changed, self._history = self._before
                    self._splits = splits
                raise
            finally:
                self._depth -= 1
            news = outer and self._rev != self._before[0]
            if news:
                self._back_up()
        if news:
            with self._news:
                self._news.notify_all()
            for listener in self._listeners:
                listener()

    def apply(
        self,
        client: str,
        ops: Iterable[Mapping[str, Any]],
        now: float | None = None,
        tz: str | None = None,
        who: str = "",
    ) -> list[dict[str, Any]]:
        """Each op in turn; one that cannot be done gives an error and leaves nothing behind. All are saved together.

        `now`: when the edits were made, for the times of the fields. `tz`: `start` and `end` are in this zone when the
        op names no other (the pages know only the household's); None: they are in the event's own.
        `who`: the name of the one who makes them, for the history.
        An op without an `id` is not remembered."""
        out = []
        with self.transaction() as db:
            wall = self._clock()
            for op in ops:
                op = op if isinstance(op, Mapping) else {}
                id_ = op.get("id")
                if id_ is not None:
                    if not isinstance(id_, str) or not f.KEY.fullmatch(id_):
                        out.append({"id": None, "error": "id: not a key"})
                        continue
                    if row := db.execute("SELECT answer FROM answers WHERE id = ?", (id_,)).fetchone():
                        out.append({"id": id_} | json.loads(row[0]))
                        continue
                work = _Work(self, client, wall if now is None else now, tz, who)
                try:
                    work.do(op)
                    answer: dict[str, Any] = {"rev": self._save(work)}
                    if work.kept:
                        answer["kept"] = True
                except Bad as e:
                    answer = {"error": str(e)}
                if id_ is not None:
                    db.execute("INSERT INTO answers VALUES (?, ?, ?)", (id_, wall, json.dumps(answer)))
                out.append({"id": id_} | answer)
        return out

    @contextmanager
    def work(self, client: str, who: str = "") -> Iterator[_Work]:
        """One edit under one revision, made with `write` of whole records, which must be good ones."""
        with self.transaction():
            work = _Work(self, client, self._clock(), None, who)
            yield work
            self._save(work)

    def _save(self, work: _Work) -> int:
        if work.new:
            rows, past = [], []
            wall, who = self._clock(), work.who or self.name_of(work.client)
            count, size = self._history
            if work.about:
                past.append((work.rev, 0, wall, 0, work.client, who, work.about, "", None, None))
            for (coll, key), r in work.new.items():
                times = json.dumps(r.times, separators=(",", ":"))
                text = f.dump(r.fields)
                rows.append((coll, key, text, times, r.rev, r.at, r.client, r.other, r.gone, r.created))
                old = self._data[coll].get(key)
                before, after = f.dump(old.fields) if old and not old.gone else None, None if r.gone else text
                if before != after:
                    big = len(before or "") + len(after or "") + 100
                    past.append((work.rev, len(past), wall, big, work.client, who, coll, key, before, after))
                    size += big
            self._db.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            self._db.executemany("INSERT OR REPLACE INTO history VALUES (?,?,?,?,?,?,?,?,?,?)", past)
            self._history = (count + len(past), size)
            if self._history[0] > MAX_HISTORY[0] or size > MAX_HISTORY[1]:
                self._forget(work.rev)
            self._rev = work.rev
            for (coll, key), r in work.new.items():
                self._undo.append((coll, key, self._data[coll].get(key)))
                self._put(coll, key, r)
                self._changed[coll] = work.rev
        for event, day, dest in work.splits:
            self._db.execute("INSERT OR REPLACE INTO splits VALUES (?, ?, ?)", (event, day, dest))
            self._splits.setdefault(event, {})[day] = dest
        return self._rev

    def _forget(self, newest: int, before: float | None = None) -> None:
        """Takes the oldest edits out of the history: those made `before`, or enough to be a tenth below its bounds.
        The newest stays, however big. Holding a transaction."""
        rows, size = self._history
        last = 0
        for rev, at, n, big in self._db.execute(
            "SELECT rev, MAX(at), COUNT(*), SUM(size) FROM history WHERE rev < ? GROUP BY rev ORDER BY rev", (newest,)
        ):
            if at >= before if before is not None else rows <= MAX_HISTORY[0] * 0.9 and size <= MAX_HISTORY[1] * 0.9:
                break
            last, rows, size = rev, rows - n, size - big
        if last:
            self._db.execute("DELETE FROM history WHERE rev <= ?", (last,))
            self._history = (rows, size)

    def _put(self, coll: str, key: str, r: Record | None) -> None:
        if r is None:
            self._data[coll].pop(key, None)
        else:
            self._data[coll][key] = r
        if coll == "overrides":
            under = self._under.setdefault(key.rpartition("@")[0], set())
            under.discard(key) if r is None else under.add(key)

    # ---- copies ----

    def _back_up(self) -> None:
        """Once a day, beside the work. Holding the lock."""
        now = self._clock()
        today = datetime.fromtimestamp(now).date().isoformat()
        if today == self._backed_up:
            return
        self._backed_up = today
        self._db.execute("DELETE FROM answers WHERE at < ?", (now - KEEP_ANSWERS,))
        self._forget(self._rev + 1, now - KEEP_HISTORY)
        if self._backup:
            self._backup.join()
        self._backup = threading.Thread(target=self._copy, args=(today,), name="family-backup")
        self._backup.start()

    def _copy(self, today: str) -> None:
        try:
            self.copy(f"family-{today}")
            for old in sorted(self._backups.glob("family-*.sqlite3"))[:-KEEP_BACKUPS]:
                old.unlink(missing_ok=True)
        except Exception:
            log.exception("no backup of the family calendar today")

    def copy(self, name: str) -> Path:
        """A copy of what is saved, whole by itself, among the daily ones."""
        part, to = self._backups / f"{name}.tmp", self._backups / f"{name}.sqlite3"
        self._backups.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        src, dst = sqlite3.connect(self.path, timeout=30), sqlite3.connect(part)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one file
        finally:
            src.close()
            dst.close()
        part.replace(to)
        return to


def _begin_history(db: sqlite3.Connection, now: float) -> None:
    """A database from before there was one, or a new one. What was deleted lately is still in it, so that can be put
    back: with what went along. Not an event that "this and all later dates" has made into another."""
    db.executescript("BEGIN IMMEDIATE;" + _HISTORY)
    try:
        found = db.execute(
            "SELECT gone, at, client, coll, key, fields FROM records WHERE gone > 0 AND at > ?"
            " ORDER BY gone, coll NOT IN ('events', 'lists'), coll, key",
            (now - KEEP_HISTORY,),
        ).fetchall()
        divided = {row[0] for row in db.execute("SELECT DISTINCT event FROM splits")}
        whole = {(rev, coll, key) for rev, _, _, coll, key, _ in found if coll == "events" and key not in divided}
        rows: list[tuple[Any, ...]] = []
        for rev, at, client, coll, key, fields in found:
            event = key[:-11] if coll == "overrides" else key
            if coll in ("events", "overrides") and (rev, "events", event) not in whole:
                continue
            n = rows[-1][1] + 1 if rows and rows[-1][0] == rev else 0
            rows.append((rev, n, at, len(fields) + 100, client, "", coll, key, fields, None))
        db.executemany("INSERT INTO history VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


class _Work:
    """One op: what it changes, all under one revision, kept apart until the whole op has worked."""

    def __init__(self, store: Store, client: str, now: float, tz: str | None, who: str = "") -> None:
        self.store, self.client, self.now, self.tz, self.who = store, client, now, tz, who
        self.about = ""  # what the history calls it, when it is about no record in particular
        self.rev = store._rev + 1
        self.new: dict[tuple[str, str], Record] = {}
        self.splits: list[tuple[str, str, str]] = []
        self.kept = False  # a delete that gave way to an edit

    def find(self, coll: str, key: str) -> Record | None:
        return self.new.get((coll, key)) or self.store._data[coll].get(key)

    def do(self, op: Mapping[str, Any]) -> None:
        coll, key, base = op.get("coll"), op.get("key"), op.get("base")
        f.check(coll, key)
        if base is not None and (isinstance(base, bool) or not isinstance(base, int)):
            raise Bad("base: not a revision")
        delete, values = op.get("delete"), op.get("set")
        if delete is not None and not isinstance(delete, bool):
            raise Bad("delete: is not true or false")
        if delete and values:
            raise Bad("set and delete do not go together")
        if not delete and values is None:
            raise Bad("nothing to do: set or delete")
        new = {} if delete else f.clean(coll, values)
        day, whole = op.get("split"), op.get("occurrence")
        if (day is not None or whole is not None) and coll != "events":
            raise Bad("split and occurrence are for events")
        if day is not None:
            self.split(key, f._named("split", f.day, day), op.get("to"), new, bool(delete), base)
        elif delete:
            self.delete(coll, self.follow(coll, key), base)
        elif whole is not None:
            on = date.fromisoformat(f._named("occurrence", f.day, whole))
            self.set_all(self.follow_day(key, on), on, new, base)
        else:
            self.set(coll, self.follow(coll, key), new, base)

    # ---- one record ----

    def write(self, coll: str, key: str, fields: dict[str, Any], gone: bool = False) -> None:
        old = self.find(coll, key)
        if old and bool(old.gone) == gone and all(
            f.same(old.fields.get(k), fields.get(k)) for k in old.fields.keys() | fields.keys()
        ):  # fmt: skip
            return
        times = dict(old.times) if old else {}
        was = old.fields if old else {}
        for name in was.keys() | fields.keys():
            if not f.same(was.get(name), fields.get(name)):
                times[name] = (self.now, self.rev)
        if old is None:
            other = 0
        elif old.rev == self.rev:  # twice in one op
            other = old.other
        else:
            other = old.other if old.client == self.client else old.rev
        self.new[coll, key] = Record(
            fields,
            times,
            self.rev,
            self.now,
            self.client,
            other,
            self.rev if gone else 0,
            old.created if old else self.rev,
        )

    def set(self, coll: str, key: str, new: dict[str, Any], base: int | None) -> None:
        old = self.find(coll, key)
        before = old.fields if old else {}
        if old and old.gone and coll in _BY_DATE and old.seen(base, self.client):
            before = {}
        if coll == "events":
            new = self.in_zone(new, before.get("tz"))
        elif coll == "overrides":
            event = self.find("events", key[:-11])
            new = self.in_zone(new, event.fields.get("tz") if event else None)
            others = new.keys() - {"cancelled"}
            if new.get("cancelled") and not others:
                if old and not old.gone and before.keys() - {"cancelled"} and not old.seen(base, self.client):
                    self.kept = True  # taking one date away is a delete, and an edit beats it
                    return
            elif others and "cancelled" not in new and old and not old.seen(base, self.client):
                new = new | {"cancelled": None}
        elif coll == "done":
            new = self.done(key, before, new)
        out = f.whole(coll, before, new, self.household())
        if coll == "overrides" and out.get("cancelled") is False:
            del out["cancelled"]
        self.write(coll, key, out)
        if old and old.gone:
            self.revive_under(coll, key, old.gone)
        only_away = coll == "overrides" and new.get("cancelled")
        if coll in ("overrides", "items") and not only_away:
            parent = ("events", key[:-11]) if coll == "overrides" else ("lists", out["list"])
            above = self.find(*parent)
            if above and above.gone and not above.seen(base, self.client):
                self.write(*parent, above.fields)
                self.revive_under(*parent, above.gone)

    def done(self, key: str, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        chore = self.find("chores", key[:-11])
        fill = {"at": self.now}
        if chore:
            whose = chore.fields.get("person", "")
            if chore.fields.get("turns"):
                on, week_start = date.fromisoformat(key[-10:]), self.store.settings()["week_start"]
                due = chores.who(chore.fields, on, on + recur.DAY, self.store.all("people"), week_start)
                whose = due.get(on.isoformat(), "")
            fill |= {"person": whose, "stars": chore.fields.get("stars", 1)}
        return {k: v for k, v in fill.items() if k not in old} | new

    def under(self, coll: str, key: str) -> list[tuple[str, str, Record]]:
        """What goes when this goes: an event's single dates, a list's items."""
        if coll == "events":
            keys = {("overrides", k) for k in self.store._under.get(key, ())}
            keys |= {(c, k) for c, k in self.new if c == "overrides" and k[:-11] == key}
            return [(c, k, r) for c, k in sorted(keys) if (r := self.find(c, k))]
        if coll == "lists":
            return [("items", k, r) for k, r in self.store._data["items"].items() if r.fields.get("list") == key]
        return []

    def revive_under(self, coll: str, key: str, gone: int) -> None:
        for c, k, r in self.under(coll, key):
            if r.gone == gone:
                self.write(c, k, r.fields)

    def delete(self, coll: str, key: str, base: int | None) -> None:
        old = self.find(coll, key)
        if not old or old.gone:
            return
        under = [(c, k, r) for c, k, r in self.under(coll, key) if not r.gone]
        if not all(r.seen(base, self.client) for r in [old, *(r for *_, r in under)]):
            self.kept = True
            return
        self.write(coll, key, old.fields, gone=True)
        for c, k, r in under:
            self.write(c, k, r.fields, gone=True)

    # ---- a series ----

    def household(self) -> str:
        return self.store.settings()["tz"]

    def in_zone(self, new: dict[str, Any], tz: str | None) -> dict[str, Any]:
        """Times said in the household's zone, in the event's own."""
        if not self.tz or not tz or tz == self.tz or "tz" in new:
            return new
        return new | {k: recur.convert(new[k], self.tz, tz) for k in ("start", "end") if new.get(k)}

    def live(self, key: str, base: int | None) -> Record:
        """The event an edit is about; one that was deleted without knowing of the edit comes back."""
        old = self.find("events", key)
        if old is None:
            raise Bad("key: no such event")
        if old.gone:
            self.write("events", key, old.fields)
            self.revive_under("events", key, old.gone)
            old = self.find("events", key)
            assert old
        return old

    def follow(self, coll: str, key: str) -> str:
        """What a split has given to another event since: one date, or, when it was from the first date, all of it."""
        if coll == "events" and key in self.store._splits and (r := self.find(coll, key)) and r.gone:
            return self.follow_day(key, date.fromisoformat(r.fields["start"][:10]))
        if coll != "overrides":
            return key
        event = self.follow_day(key[:-11], date.fromisoformat(key[-10:]))
        to = f"{event}@{key[-10:]}"
        return to if f.KEY.fullmatch(to) else key

    def follow_day(self, event: str, on: date) -> str:
        for _ in range(100):
            r = self.find("events", event)
            days = [d for d in self.store._splits.get(event, ()) if d <= on.isoformat()]
            if not r or not days or (not r.gone and recur.occurs_on(r.fields, on)):
                break
            there = self.store._splits[event][max(days)]
            r = self.find("events", there)
            if r is None or r.gone:
                break
            event = there
        return event

    def split(self, key: str, day: str, to: Any, new: dict[str, Any], delete: bool, base: int | None) -> None:
        on = date.fromisoformat(day)
        if not delete:
            f.check("events", to)
            if self.find("events", to):
                raise Bad("to: there is one already")
        key = self.follow_day(key, on)
        if delete and ((r := self.find("events", key)) is None or r.gone):
            return
        old = self.live(key, base).fields
        r = recur.rule_of(old)
        if r is None:
            raise Bad("split: the event does not repeat")
        first = r.next(on)
        if first is None:
            if delete:
                return
            raise Bad("split: the series has no later dates")
        if delete and first == r.start:
            self.delete("events", key, base)
            return
        later = {k[-10:]: v for _, k, v in self.under("events", key) if not v.gone and k[-10:] >= first.isoformat()}
        if first == r.start:
            whole = old
            self.write("events", key, old, gone=True)
            for _, k, v in self.under("events", key):
                if not v.gone:
                    self.write("overrides", k, v.fields, gone=True)
        else:
            rrule = recur.end_before(old["rrule"], old["start"], first, old["tz"])
            self.write("events", key, old | {"rrule": rrule})
            for d, v in later.items():
                self.write("overrides", f"{key}@{d}", v.fields, gone=True)
            whole = _at(old, first) | {"rrule": recur.rest_from(old["rrule"], old["start"], first, old["tz"])}
        if delete:
            return
        new = self.in_zone(new, old["tz"])
        if rrule := new.get("rrule"):
            # A COUNT that is the series' own counts from its beginning: what is left of it is meant.
            count = recur.parse(rrule).count
            if count is not None and count == recur.parse(old["rrule"]).count:
                left = recur.parse(whole["rrule"]).count
                new = new | {"rrule": recur.written(rrule, COUNT=str(left))}
        if new.get("start") and new.get("end") is None:
            new = new | {"end": self.as_long(new["start"], whole)}
        self.shift(to, whole, first, new, {d: v.fields for d, v in later.items()})
        self.splits.append((key, first.isoformat(), to))

    def set_all(self, key: str, on: date, new: dict[str, Any], base: int | None) -> None:
        """Said of one date, meant for all: start and end are what that occurrence becomes."""
        old = self.live(key, base).fields
        new = self.in_zone(new, old["tz"])
        if not old.get("rrule"):
            self.set("events", key, new, base)
            return
        there = {k[-10:]: r.fields for _, k, r in self.under("events", key) if not r.gone}
        this = there.get(on.isoformat(), {})
        now = _at(old, on)
        shown = {"start": this.get("start") or now["start"]}
        shown["end"] = this.get("end") or self.as_long(shown["start"], now)
        if new.keys() & {"start", "end"}:
            if not new.get("start"):
                new = new | {"start": shown["start"]}
            elif not new.get("end"):
                new = new | {"end": self.as_long(new["start"], shown)}
        if own := {k: v for k, v in this.items() if k not in new}:
            there[on.isoformat()] = own
        else:
            there.pop(on.isoformat(), None)
        self.shift(key, old, on, new, there)

    @staticmethod
    def as_long(start: str, as_: Mapping[str, Any]) -> str:
        """The end for this start, as far from it as that of `as_`."""
        length = datetime.fromisoformat(as_["end"]) - datetime.fromisoformat(as_["start"])
        return recur.show(datetime.fromisoformat(start) + length, len(start) == 10)

    def shift(
        self, key: str, old: dict[str, Any], on: date, new: dict[str, Any], there: dict[str, dict[str, Any]]
    ) -> None:
        """Writes the series `old` with `new` on it, whose start and end are for its date `on`; its single dates
        (`there`) move as far as the series does."""
        start = date.fromisoformat(old["start"][:10])
        move = recur.Move(old["rrule"], start, lambda d: d)
        if new.get("start"):
            day = date.fromisoformat(new["start"][:10])
            move = recur.moved(old["rrule"], start, on, day)
            if on == start and move.start != day:  # not a rule to move, but this date is the series' own first
                move.start = day
            begin, days = move.start.isoformat() + new["start"][10:], (day - on).days
            new = new | {"start": begin}
            if new.get("end"):
                end = datetime.fromisoformat(new["end"]) + (move.start - day)
                new["end"] = recur.show(end, len(new["end"]) == 10)
            if new.get("rrule") is None:
                all_day = new["all_day"] if new.get("all_day") is not None else len(begin) == 10
                tz = "" if all_day else new.get("tz") or old["tz"] or self.household()
                begin = f.as_kind(begin, all_day)
                new["rrule"] = recur.refit(move.rrule, old["start"], old["tz"], begin, tz, days)
        self.write("events", key, f.whole("events", old, new, self.household()))
        moved: dict[str, dict[str, Any]] = {}
        for d, change in there.items():
            try:
                to = move.where(date.fromisoformat(d))
            except OverflowError:
                to = None
            if to is None:
                continue
            by = to - date.fromisoformat(d)
            if by:
                change = dict(change)
                for name in ("start", "end"):
                    if v := change.get(name):
                        change[name] = recur.show(datetime.fromisoformat(v) + by, len(v) == 10)
            moved[to.isoformat()] = change
        for _, k, r in self.under("events", key):
            if not r.gone and k[-10:] not in moved:
                self.write("overrides", k, r.fields, gone=True)
        for d, change in moved.items():
            f.check("overrides", f"{key}@{d}")
            self.write("overrides", f"{key}@{d}", change)


def _at(old: dict[str, Any], on: date) -> dict[str, Any]:
    """The event as it is on this date of its pattern."""
    by = on - date.fromisoformat(old["start"][:10])
    return old | {k: recur.show(datetime.fromisoformat(old[k]) + by, len(old[k]) == 10) for k in ("start", "end")}
