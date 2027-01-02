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
store.lost                                    (coll, key) that could not be read at this start (docs/family.md, Records)

What it hands out is the store's own: do not change it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import chores, recur
from . import fields as f
from .fields import Bad
from .whose import same_time

log = logging.getLogger(__name__)

KEEP_ANSWERS = 30 * 86_400  # an edit sent again after this is a new one
KEEP_BACKUPS = 7
KEEP_HISTORY = 90 * 86_400
DAY = 86_400
STEADY = DAY  # the server has to be up so long with a clock that goes evenly, after its date has made a leap
LEAP = 7 * DAY  # a date further than this after the last one we were sure of is such a leap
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
CREATE TABLE IF NOT EXISTS splits ( -- `back`: the revision since which the event has had dates there again
    event TEXT NOT NULL, day TEXT NOT NULL, dest TEXT NOT NULL, rev INTEGER NOT NULL, client TEXT NOT NULL,
    back INTEGER NOT NULL DEFAULT 0, back_client TEXT NOT NULL DEFAULT '', PRIMARY KEY (event, day, rev)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS became (event TEXT PRIMARY KEY, dest TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS aside (
    coll, key, fields, times, rev, at, client, other, gone, created, why TEXT, PRIMARY KEY (coll, key)
);
"""
_COLUMNS = "coll, key, fields, times, rev, at, client, other, gone, created"
# Every change, for history.py: the records of one edit in their order, the one it was about first (n = 0). `before` and
# `after` are the fields as JSON; NULL: it was not there. `who` is the device's or the linked calendar's name.
_HISTORY = """
CREATE TABLE history (
    rev INTEGER NOT NULL, n INTEGER NOT NULL, at REAL NOT NULL, size INTEGER NOT NULL, client TEXT NOT NULL,
    who TEXT NOT NULL, coll TEXT NOT NULL, key TEXT NOT NULL, before TEXT, after TEXT, PRIMARY KEY (rev, n)
) WITHOUT ROWID;
CREATE INDEX history_first ON history (rev) WHERE n = 0;
"""


_WHEN = ("start", "end", "all_day", "tz", "second", "rrule")  # of an event, what goes together


def _when(e: Mapping[str, Any]) -> dict[str, Any]:
    """For whose.same_time."""
    second = [e["second"]] if e.get("second") else []
    return {"when": [e.get("start"), e.get("end"), e.get("tz") or "", *second], "rrule": e.get("rrule") or ""}


def _reads(value: Any) -> Any:
    return unicodedata.normalize("NFC", value) if isinstance(value, str) else value or ""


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
        db.text_factory = _text
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA synchronous={'FULL' if durable else 'OFF'}")
            old = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            before = db.execute("SELECT sql FROM sqlite_master WHERE name = 'splits'").fetchone()
            if before and "rev" not in before[0]:  # from when each date of an event was known for one split
                db.executescript(
                    "BEGIN; DROP TABLE IF EXISTS splits_old; ALTER TABLE splits RENAME TO splits_old; COMMIT"
                )
            db.executescript(_SCHEMA)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'splits_old'").fetchone():
                db.executescript(
                    "BEGIN; INSERT OR IGNORE INTO splits (event, day, dest, rev, client)"
                    " SELECT event, day, dest, 0, '' FROM splits_old; DROP TABLE splits_old; COMMIT"
                )
            if "splits" in old and "became" not in old:  # it was not written down then: only the date says it
                db.execute(
                    "INSERT OR REPLACE INTO became SELECT s.event, s.dest FROM splits s JOIN records r"
                    " ON r.coll = 'events' AND r.key = s.event AND r.gone > 0"
                    " AND CASE WHEN json_valid(r.fields)"
                    " THEN substr(json_extract(r.fields, '$.start'), 1, 10) END = s.day"
                )
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'history'").fetchone():
                _begin_history(db, clock())
            self._data: dict[str, dict[str, Record]] = {coll: {} for coll in f.FIELDS}
            self._changed = dict.fromkeys(f.FIELDS, 0)
            self._under: dict[str, set[str]] = {}  # event -> keys of its overrides, deleted ones too
            self.lost: list[tuple[str, str]] = []
            self._load(db)
            # Never lower than something that has it: pages and linked calendars remember revisions.
            self._rev: int = max(
                row[0] if isinstance(row[0], int) else 0
                for row in db.execute(
                    "SELECT (SELECT value FROM meta WHERE name = 'rev') UNION ALL SELECT MAX(rev) FROM records"
                    " UNION ALL SELECT MAX(rev) FROM aside UNION ALL SELECT MAX(rev) FROM history"
                )
            )
            # event -> (day, revision) -> what it gave its dates from that day on to, and who did it. `_back`: since
            # when, and by whom, it has had dates from that day on once more
            self._splits: dict[str, dict[tuple[str, int], str]] = {}
            self._split_by: dict[tuple[str, str, int], str] = {}
            self._back: dict[tuple[str, str, int], tuple[int, str]] = {}
            for event, day, dest, rev, client, back, by in db.execute(
                "SELECT event, day, dest, rev, client, back, back_client FROM splits ORDER BY rev"
            ):
                self._splits.setdefault(event, {})[day, rev] = dest
                self._split_by[event, day, rev] = client
                if back:
                    self._back[event, day, rev] = back, by
            for event in self._splits:
                self._has_again(event, self._rev, "")  # from before that was written down
            self._became: dict[str, str] = dict(db.execute("SELECT event, dest FROM became"))
            rows, size = db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM history").fetchone()
            self._history: tuple[int, int] = (rows, size)
        except BaseException:
            db.close()
            raise
        self._depth, self._doomed = 0, False
        self._undo: list[tuple[str, str, Record | None]] = []
        self._before = (self._rev, dict(self._changed), self._history)
        self.name_of: Callable[[str], str] = lambda client: ""  # who a client is, when an edit does not say
        today = _day(clock())
        self._backed_up = today if (self._backups / f"family-{today}.sqlite3").exists() else ""
        self._even = (clock(), _ticks())  # since when the clock has gone evenly
        self._backup: threading.Thread | None = None

    def close(self) -> None:
        if self._backup:
            self._backup.join()
        with self._lock:
            self._db.close()

    def _load(self, db: sqlite3.Connection) -> None:
        """One that cannot be read costs only itself: it is as it was in the history or a copy, else it is set aside,
        whole, and tried again at each start. A newer version may have made it, or a disk that fails."""
        bad: list[tuple[Any, ...]] = []
        for row in db.execute(f"SELECT {_COLUMNS} FROM records"):
            try:
                self._put(row[0], row[1], _record(row))
            except Exception as e:
                bad.append((*row, str(e)[:200] or type(e).__name__))
        waiting = db.execute(f"SELECT {_COLUMNS} FROM aside").fetchall()
        back = []
        for row in waiting:
            try:
                r = _record(row)
            except Exception:
                continue
            if row[1] not in self._data[row[0]]:
                self._put(row[0], row[1], r)
                back.append(row)
                log.info("family calendar: %s %s can be read again", row[0], row[1])
        if not bad and not back:
            return
        found = self._as_it_was(db, bad)
        try:
            db.execute("BEGIN IMMEDIATE")
            for row in bad:
                if better := found.get(row[:2]):
                    log.warning("family calendar: %s %s could not be read (%s): taken from a copy", *row[:2], row[-1])
                    db.execute("DELETE FROM records WHERE coll IS ? AND key IS ?", row[:2])
                    db.execute("INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?)", better)
                    continue
                log.error("family calendar: %s %s cannot be read and is set aside: %s", *row[:2], row[-1])
                db.execute("INSERT OR REPLACE INTO aside VALUES (?,?,?,?,?,?,?,?,?,?,?)", row)
                db.execute("DELETE FROM records WHERE coll IS ? AND key IS ?", row[:2])
            for row in back:
                db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?,?,?,?,?)", row)
                db.execute("DELETE FROM aside WHERE coll IS ? AND key IS ?", row[:2])
            db.execute("COMMIT")
        except sqlite3.Error as e:  # they stay where they are, and are not shown
            log.error("family calendar: what cannot be read could not be moved: %s", e)
            if db.in_transaction:
                db.execute("ROLLBACK")
        self.lost = [row[:2] for row in bad if row[:2] not in found]

    def _as_it_was(self, db: sqlite3.Connection, bad: list[tuple[Any, ...]]) -> dict[Any, tuple[Any, ...]]:
        """The same revision of these from the history or a copy, so nothing older comes back. Only the household's
        settings may be older: without them, all times would be wrong."""
        out: dict[Any, tuple[Any, ...]] = {}
        want = [row[:10] for row in bad if row[0] in f.FIELDS]

        def take(row: tuple[Any, ...]) -> None:
            try:
                self._put(row[0], row[1], _record(row))
                out[row[:2]] = row
            except Exception:  # no better than what we have
                pass

        for row in want:
            sql = "SELECT COALESCE(after, before) FROM history WHERE rev = ? AND coll = ? AND key = ?"
            if isinstance(row[4], int) and (had := db.execute(sql, (row[4], *row[:2])).fetchone()):
                take((*row[:2], had[0], *row[3:]))
        for path in copies(self._backups) if len(out) < len(want) else ():
            try:
                old = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)
            except sqlite3.Error:
                continue
            try:
                for row in want:
                    if row[:2] in out:
                        continue
                    had = old.execute(f"SELECT {_COLUMNS} FROM records WHERE coll = ? AND key = ?", row[:2]).fetchone()
                    if had and (had[4] == row[4] or row[0] == "settings"):
                        take(had)
            except sqlite3.Error as e:
                log.warning("family calendar: %s cannot be read: %s", path.name, e)
            finally:
                old.close()
        return out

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

    def field_rev(self, coll: str, key: str, names: Iterable[str]) -> int:
        """The revision that last changed one of these fields. 0: none did."""
        r = self._data[coll].get(key)
        return max((r.times[n][1] for n in names if n in r.times), default=0) if r else 0

    def all(self, coll: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {key: r.fields for key, r in self._data[coll].items() if not r.gone}

    def records(self, coll: str) -> dict[str, Record]:
        with self._lock:
            return {key: r for key, r in self._data[coll].items() if not r.gone}

    def overrides(self, event: str, gone: int = 0) -> dict[str, dict[str, Any]]:
        """The single-date changes of an event, by date. `gone`: those that were deleted with this revision."""
        with self._lock:
            there = self._data["overrides"]
            return {k[-10:]: there[k].fields for k in sorted(self._under.get(event, ())) if there[k].gone == gone}

    def back_since(self, coll: str, key: str, rev: int) -> bool:
        """Whether it was made or put back after this revision."""
        r = self.record(coll, key)
        if r is None or r.gone or r.rev <= rev:
            return False
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM history WHERE rev>? AND coll=? AND key=? AND before IS NULL AND after IS NOT NULL",
                (rev, coll, key),
            )
            return row.fetchone() is not None

    def moved_since(self, key: str, rev: int) -> bool:
        """Whether somebody has given the event another time after this revision, and not only written the same one by
        the clocks of another zone (`same_time`). One that is as it was by now was moved and put back."""
        home = self.settings()["tz"]
        with self._lock:
            rows = self._db.execute(
                "SELECT before, after FROM history WHERE rev>? AND coll='events' AND key=? ORDER BY rev, n", (rev, key)
            ).fetchall()
        known = [json.loads(x) for row in rows for x in row if x]
        # What is no longer kept tells nothing
        return not known or any(not same_time(_when(known[0]), _when(x), home) for x in known[1:])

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
                became, back, by = dict(self._became), dict(self._back), dict(self._split_by)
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
                    self._splits, self._became, self._back, self._split_by = splits, became, back, by
                raise
            finally:
                self._depth -= 1
            news = outer and self._rev != self._before[0]
            if news:
                try:
                    self._back_up()
                except sqlite3.Error:  # the edit itself is saved
                    log.exception("no backup of the family calendar today")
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
                        out.append({"id": None, "error": "id: not a key", "code": "key", "code_args": {"field": "id"}})
                        continue
                    if row := db.execute("SELECT answer FROM answers WHERE id = ?", (id_,)).fetchone():
                        out.append({"id": id_} | self._answered(row[0]))
                        continue
                work = _Work(self, client, wall if now is None else now, tz, who)
                try:
                    work.do(op)
                    answer: dict[str, Any] = {"rev": self._save(work)}
                    if work.kept:
                        answer["kept"] = True
                except Bad as e:
                    answer = {"error": str(e), "code": e.code, "code_args": e.code_args}
                if id_ is not None:
                    db.execute("INSERT INTO answers VALUES (?, ?, ?)", (id_, wall, json.dumps(answer)))
                out.append({"id": id_} | answer)
        return out

    def _answered(self, answer: Any) -> dict[str, Any]:
        with contextlib.suppress(ValueError, TypeError):
            if isinstance(said := json.loads(answer), dict):
                return said
        return {"rev": self._rev}  # it was done; what was said of it is damaged

    def mend(self) -> None:
        """Items whose list is not there were taken once and never shown: their lists come back."""
        with self.transaction():
            lists = self._data["lists"]
            lost = {r.fields["list"] for r in self._data["items"].values() if not r.gone}
            lost = {k for k in lost if k not in lists or lists[k].gone}
            if lost:
                with self.work("server") as work:
                    for key in sorted(lost):
                        work.shelter("lists", key, self._rev)

    @contextmanager
    def work(self, client: str, who: str = "") -> Iterator[_Work]:
        """One edit under one revision, made with `write` of whole records, which must be good ones."""
        with self.transaction():
            work = _Work(self, client, self._clock(), None, who)
            yield work
            self._save(work)

    def _save(self, work: _Work) -> int:
        work.fit_ends()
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
        for coll, key in work.new:
            if coll == "events" and key in self._splits:
                self._has_again(key, work.rev, work.client)
        for event, day, dest in work.splits:
            self._db.execute(
                "INSERT INTO splits (event, day, dest, rev, client) VALUES (?, ?, ?, ?, ?)",
                (event, day, dest, work.rev, work.client),
            )
            self._splits.setdefault(event, {})[day, work.rev] = dest
            self._split_by[event, day, work.rev] = work.client
        for (coll, key), r in work.new.items():
            if coll == "events" and not r.gone and key in self._became:  # it is there again, as itself
                self._db.execute("DELETE FROM became WHERE event = ?", (key,))
                del self._became[key]
        for event, dest in work.became:
            self.became(event, dest)
        return self._rev

    def _has_again(self, event: str, rev: int, client: str) -> None:
        """Writes down when an event has dates again where a split once took them away."""
        r = self._data["events"].get(event)
        if r is None or r.gone:
            return
        for day, at in self._splits[event]:
            if (event, day, at) in self._back:
                continue
            try:
                rule = recur.rule_of(r.fields)
                there = rule.next(date.fromisoformat(day)) if rule else r.fields["start"][:10] >= day
            except (ValueError, KeyError):
                continue
            if there:
                self._back[event, day, at] = rev, client
                self._db.execute(
                    "UPDATE splits SET back = ?, back_client = ? WHERE event = ? AND day = ? AND rev = ?",
                    (rev, client, event, day, at),
                )

    def given(self, event: str, on: date, knows: Callable[[int, str], bool]) -> str:
        """The event that a split gave this date to, for someone who `knows` some of the edits (revision, client). The
        first split that one has not heard of took the date they mean. Empty: the event has had a date there of its own
        since, and they know that: they mean that one, and never spoke of the other event."""
        for (day, rev), dest in self._splits.get(event, {}).items():
            back, by = self._back.get((event, day, rev), (0, ""))
            known = knows(rev, self._split_by[event, day, rev]) and back > 0 and knows(back, by)
            if day <= on.isoformat() and not known:
                return dest
        return ""

    def became(self, event: str, dest: str) -> None:
        """A deleted event goes on as `dest`: edits of it go there from now on, putting it back too."""
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO became VALUES (?, ?)", (event, dest))
            self._became[event] = dest

    def origins(self, event: str) -> list[str]:
        """The events it comes from, the nearest first: those that were split, or went on, as it."""
        with self._lock:
            out = [event]
            for there in out:  # it grows
                before = [e for e, dest in self._became.items() if dest == there]
                before += [e for e, days in self._splits.items() if there in days.values()]
                out += [e for e in dict.fromkeys(before) if e not in out]
            return out[1:]

    def heir(self, event: str) -> str:
        """The event a deleted one goes on as. Empty: it was only deleted, or that one is gone as well. This is written
        down when it happens; that a deleted event and another begin on the same date says nothing."""
        with self._lock:
            return self._heir(event, self.record)

    def _heir(self, event: str, find: Callable[[str, str], Record | None]) -> str:
        for _ in range(100):
            r = find("events", event)
            if r is None:
                return ""
            if not r.gone:
                return event
            if event not in self._became:
                return ""
            event = self._became[event]
        return ""

    def _forget(self, newest: int, now: float | None = None) -> None:
        """Takes the oldest edits out of the history: those that are KEEP_HISTORY old at `now`, or enough to be a tenth
        below its bounds. The newest stays, however big. Holding a transaction."""
        rows, size = left = self._history
        last = 0
        for rev, at, n, big in self._db.execute(
            "SELECT rev, MAX(at), COUNT(*), SUM(size) FROM history WHERE rev < ? GROUP BY rev ORDER BY rev", (newest,)
        ):
            if now is None:
                if rows <= MAX_HISTORY[0] * 0.9 and size <= MAX_HISTORY[1] * 0.9:
                    break
            elif now - KEEP_HISTORY <= at <= now + DAY:
                break
            rows, size = rows - n, size - big
            if (
                now is None or at <= now
            ):  # one from a day to come was made by a wrong clock: it goes with its neighbours
                last, left = rev, (rows, size)
        if last:
            self._db.execute("DELETE FROM history WHERE rev <= ?", (last,))
            self._history = left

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
        now, ticks = self._time()
        today = _day(now)
        if today == self._backed_up:
            return
        self._backed_up = today
        if sure := self._sure(now, ticks):
            self._db.execute("DELETE FROM answers WHERE at < ?", (now - KEEP_ANSWERS,))
            self._forget(self._rev + 1, now)
        if self._backup:
            self._backup.join()
        self._backup = threading.Thread(target=self._copy, args=(today, sure), name="family-backup")
        self._backup.start()

    def sure(self) -> bool:
        """Whether this is the time, so that what is old by it may go. A server can have a wrong clock for a while, as
        after a power cut: a date far from the last one is believed only after a day."""
        with self.transaction():
            return self._sure(*self._time())

    def _time(self) -> tuple[float, float]:
        now, ticks = self._clock(), _ticks()
        if abs((now - self._even[0]) - (ticks - self._even[1])) > 600:
            self._even = (now, ticks)
        return now, ticks

    def _sure(self, now: float, ticks: float) -> bool:
        row = self._db.execute("SELECT value FROM meta WHERE name = 'clock'").fetchone()
        known = row[0] if row and isinstance(row[0], int | float) else None
        sure = (known is not None and 0 <= now - known <= LEAP) or ticks - self._even[1] >= STEADY
        if sure or known is None:
            self._db.execute("INSERT OR REPLACE INTO meta VALUES ('clock', ?)", (now,))
        return sure

    def _copy(self, today: str, sure: bool) -> None:
        try:
            made = self.copy(f"family-{today}", check=True)
            if not sure:
                return
            # One from a day to come was made while the clock was wrong: it goes before the others.
            old = sorted(self._backups.glob("family-*.sqlite3"), key=lambda p: (p.stem <= made.stem, p.stem))
            for path in old[:-KEEP_BACKUPS]:
                path.unlink(missing_ok=True)
        except Exception:
            log.exception("no backup of the family calendar today")

    def copy(self, name: str, check: bool = False) -> Path:
        """A copy of what is saved, whole by itself, among the daily ones. `check`: raises when it is damaged."""
        part, to = self._backups / f"{name}.tmp", self._backups / f"{name}.sqlite3"
        self._backups.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        src, dst = sqlite3.connect(self.path, timeout=30), sqlite3.connect(part)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one file
            if check and (said := dst.execute("PRAGMA quick_check(1)").fetchone()[0]) != "ok":
                raise sqlite3.DatabaseError(f"family.sqlite3 is damaged: {said}")
        finally:
            src.close()
            dst.close()
        part.replace(to)
        return to


def copies(folder: Path) -> list[Path]:
    """The daily ones, the newest first."""
    return sorted(folder.glob("family-????-??-??.sqlite3"), reverse=True)


def _day(now: float) -> str:
    return datetime.fromtimestamp(now).date().isoformat()


def _ticks() -> float:
    """Seconds that no one can set, and that go on while the machine sleeps."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, "CLOCK_BOOTTIME") else time.monotonic()


def _text(raw: bytes) -> str:
    """A letter that is damaged is no reason to lose the rest."""
    return raw.decode("utf-8", "replace")


def _record(row: tuple[Any, ...]) -> Record:
    """Raises whatever, when it is not a good one."""
    coll, key, fields, times, *rest = row
    rev, at, client, other, gone, created = rest
    fields = json.loads(fields)
    f.sound(coll, key, fields)
    if not all(type(n) is int for n in (rev, other, gone, created)) or not isinstance(client, str):
        raise Bad("its revision is damaged", "damaged")
    at = float(at)
    try:
        when = {k: (float(t[0]), int(t[1])) for k, t in json.loads(times).items()}
    except (ValueError, TypeError, LookupError, AttributeError):
        when = dict.fromkeys(fields, (at, rev))
    return Record(fields, when, rev, at, client, other, gone, created)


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
        divided = {row[0] for row in db.execute("SELECT event FROM became")}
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
        self.became: list[tuple[str, str]] = []
        # A linked calendar is merged with what is here, and tells its dates before or after their event: what it writes
        # is not somebody's text that could get lost, and must bring back nothing by itself.
        self.merging = client.startswith("sync:")
        self.kept = False  # a delete that gave way to an edit

    def find(self, coll: str, key: str) -> Record | None:
        return self.new.get((coll, key)) or self.store._data[coll].get(key)

    def do(self, op: Mapping[str, Any]) -> None:
        coll, key, base = op.get("coll"), op.get("key"), op.get("base")
        f.check(coll, key)
        if base is not None and (isinstance(base, bool) or not isinstance(base, int)):
            raise Bad("base: not a revision", "revision", field="base")
        delete, values = op.get("delete"), op.get("set")
        if delete is not None and not isinstance(delete, bool):
            raise Bad("delete: is not true or false", "flag", field="delete")
        if delete and values:
            raise Bad("set and delete do not go together", "both")
        if not delete and values is None:
            raise Bad("nothing to do: set or delete", "nothing")
        new = {} if delete else f.clean(coll, values)
        day, whole = op.get("split"), op.get("occurrence")
        if (day is not None or whole is not None) and coll != "events":
            raise Bad("split and occurrence are for events", "events_only")
        if day is not None:
            self.split(key, f._named("split", f.day, day), op.get("to"), new, bool(delete), base)
        elif delete:
            self.delete(coll, self.follow(coll, key, self.knows(base)), base)
        elif whole is not None:
            on = date.fromisoformat(f._named("occurrence", f.day, whole))
            self.set_all(self.follow_day(key, on, self.knows(base)), on, new, base)
        else:
            knew = op.get("knew") if self.merging else None
            to = self.follow(coll, key, self.knows(base if knew is None else knew))
            if knew is not None and to != key and new.get("cancelled") and self.unheard((key, to), knew):
                self.kept = True  # an edit beats it
                return
            self.set(coll, to, new, base)

    # ---- one record ----

    def unheard(self, keys: Iterable[str], knew: int) -> bool:
        """Whether one of these, a date before and after a split of its series, was given something after `knew`. The
        split itself has written it anew, and gave it nothing."""
        splits = {rev for given in self.store._splits.values() for _, rev in given}
        there = [r for r in (self.find("overrides", k) for k in keys) if r and not r.fields.get("cancelled")]
        return any(
            r.fields.get(n) is not None and rev > knew and rev not in splits
            for r in there
            for n, (_, rev) in r.times.items()
        )

    def write(self, coll: str, key: str, fields: dict[str, Any], gone: bool = False, said: bool = True) -> None:
        """`said` False: it only says in another way what it said, so nobody has changed it now."""
        old = self.find(coll, key)
        if old and bool(old.gone) == gone and all(
            f.same(old.fields.get(k), fields.get(k)) for k in old.fields.keys() | fields.keys()
        ):  # fmt: skip
            return
        times = dict(old.times) if old else {}
        was = old.fields if old else {}
        for name in was.keys() | fields.keys() if said else ():
            if old and coll == "events" and _reads(was.get(name)) == _reads(fields.get(name)):
                continue  # none to an event without a place, or an "é" made of other signs: nobody has said anything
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
            if old and self.only_zone(key, new, old, base):
                new = {k: v for k, v in new.items() if k not in _WHEN}
                if old.gone and all(_reads(old.fields.get(k)) == _reads(v) for k, v in new.items()):
                    return  # and it was deleted: that is no edit to keep it for
            new = self.in_zone(new, before.get("tz"), before, bool(new.get("rrule", before.get("rrule"))))
        elif coll == "overrides":
            event = self.find("events", key[:-11])
            tz = self.zone_of(event.fields if event else {})
            new = self.in_zone(new, tz, before)
            if new.get("start") and new.get("end") and tz:
                said = recur.second(new["start"], new["end"], tz, new.get("second") or ())
                new = {k: v for k, v in new.items() if k != "second"} | ({"second": said} if said else {})
            others = new.keys() - {"cancelled"}
            if new.get("cancelled") and not others:
                if old and not old.gone and before.keys() - {"cancelled"} and not old.seen(base, self.client):
                    self.kept = True  # taking one date away is a delete, and an edit beats it
                    return
            elif others and "cancelled" not in new and not (self.merging and (not old or old.seen(base, self.client))):
                new = new | {"cancelled": None}
            if event is None and not others and not self.merging:
                return  # there is nothing to take away
        elif coll == "done":
            new = self.done(key, before, new)
        elif coll == "spent":
            new = self.taken(key, before if old and not old.gone else {}, new)
        elif coll == "meals" and (to := new.get("recipe")) and not (before | new).get("title"):
            there = self.lives("recipes", to)
            if not there:  # nothing of the dinner would be seen
                raise Bad("recipe: there is no such recipe", "gone", field="recipe")
        out = f.whole(coll, before, new, self.household())
        if coll == "overrides" and out.get("cancelled") is False:
            del out["cancelled"]
        was = self.household()
        self.write(coll, key, out)
        if old and old.gone:
            self.revive_under(coll, key, old.gone)
        if coll == "events" and old:
            self.rezone(key, old.fields.get("tz") or was)
        elif coll == "settings" and was != self.household():
            for k, r in self.store._data["events"].items():
                if not r.gone and not r.fields.get("tz"):
                    self.rezone(k, was)
        if coll == "items":
            self.shelter("lists", out["list"], base)
        elif coll == "overrides" and not new.get("cancelled"):
            above = self.find("events", key[:-11])
            if self.merging and (above is None or not above.gone or above.seen(base, self.client)):
                return
            self.shelter("events", key[:-11], base)
            if self.merging:
                return
            above = self.find("events", key[:-11])
            if above is None or not above.fields.get("rrule") or not recur.occurs_on(above.fields, key[-10:]):
                raise Bad("key: the event is not on this date any more", "no_date", field="key")

    def only_zone(self, key: str, new: dict[str, Any], old: Record, base: int | None) -> bool:
        """Whether somebody saves the time that their screen has, only in another zone, while the event was moved or
        deleted: they have said nothing of that (docs/family.md, Sync, `same_time`)."""
        if self.merging or base is None or not new.get("tz") or old.seen(base, self.client):
            return False
        # As it was before the first change that they have not seen
        was = self.store._db.execute(
            "SELECT before FROM history WHERE rev>? AND client!=? AND coll='events' AND key=? ORDER BY rev, n LIMIT 1",
            (base, self.client, key),
        ).fetchone()
        if not was or not was[0]:
            return False
        had = json.loads(was[0])
        moved = old.gone or any(not f.same(old.fields.get(k), had.get(k)) for k in _WHEN)
        return bool(moved) and new["tz"] != had.get("tz") and same_time(_when(had | new), _when(had), self.household())

    def lives(self, coll: str, key: str) -> bool:
        return (r := self.find(coll, key)) is not None and not r.gone

    def shelter(self, coll: str, key: str, base: int | None = None) -> None:
        """What was just written belongs to this, and is seen only with it (docs/family.md, What belongs to something).
        A deleted one comes back: with all that went with it, or alone when the client knew that it was deleted. A list
        that was never here, as after going back to a copy, is made."""
        above = self.find(coll, key)
        if above is None:
            if coll == "events":
                raise Bad("key: no such event", "gone", field="key")
            title = {"nb": "Liste"}.get(self.store.settings()["lang"], "List")
            self.write(coll, key, f.whole(coll, {}, {"title": title}, self.household()))
        elif above.gone:
            self.write(coll, key, above.fields)
            if not above.seen(base, self.client):
                self.revive_under(coll, key, above.gone)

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
        out = {k: v for k, v in fill.items() if k not in old} | new
        # Of a chore that was deleted meanwhile the stars are still earned, and seen; else nothing would be.
        if chore is None or (chore.gone and not (out.get("stars") and self.lives("people", out.get("person") or ""))):
            raise Bad("key: no such chore", "gone", field="key")
        return out

    def taken(self, key: str, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        """A reward is paid for with stars that are there, also when two take one at the same moment."""
        reward = self.find("rewards", new.get("reward") or "")
        if reward and not old:
            new = {k: reward.fields[k] for k in ("title", "cost") if k in reward.fields} | new
        whose, cost = ((new.get(k) if k in new else old.get(k)) for k in ("person", "cost"))
        if not cost and not self.lives("rewards", new.get("reward") or old.get("reward") or ""):
            raise Bad("reward: there is no such reward", "gone", field="reward")
        if not cost or (old.get("person") == whose and old.get("cost", 0) >= cost):
            return new
        data = self.store._data
        have = sum(
            r.fields.get("stars", 0) for r in data["done"].values() if not r.gone and r.fields.get("person") == whose
        )
        have -= sum(
            r.fields.get("cost", 0)
            for k, r in data["spent"].items()
            if k != key and not r.gone and r.fields.get("person") == whose
        )
        if have < cost:
            raise Bad(f"there are not enough stars: {max(have, 0)} of {cost}", "stars", have=max(have, 0), cost=cost)
        return new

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
        r = self.find("settings", "family")
        return (r.fields.get("tz") if r and not r.gone else "") or DEFAULTS["tz"]

    def zone_of(self, event: Mapping[str, Any]) -> str:
        """The clocks that the hours of its single dates are on: of a series of whole days the household's."""
        return event.get("tz") or self.household()

    def rezone(self, key: str, was: str) -> None:
        """After every change of an event whose clocks were those of `was`: a date with hours of its own stays at its
        moment when the series gets another zone, or becomes one of whole days, or of hours, and in one of whole days
        when the household moves. Asleep or not: nobody has said a word about that date."""
        now = self.zone_of(self.find("events", key).fields)
        for c, k, r in self.under("events", key) if was != now else ():
            if not r.gone:
                self.write(c, k, recur.rezoned(r.fields, was, now), said=False)

    def fit_ends(self) -> None:
        """A date that has only an end of its own, and now begins after it, ends as its series does again. That is what
        everybody is shown, and so no time that it has of its own."""
        for event in {k if c == "events" else k[:-11] for c, k in self.new if c in ("events", "overrides")}:
            above = self.find("events", event)
            for c, k, r in self.under("events", event) if above and not above.gone else ():
                own, e = r.fields, above.fields
                if r.gone or not own.get("end") or own.get("start"):
                    continue
                if own.get("all_day") not in (None, bool(e.get("all_day"))):  # of another kind: judged by itself
                    continue
                if recur.ends_first(k[-10:] + e["start"][10:], own["end"], self.zone_of(e), own.get("second") or ()):
                    self.write(c, k, {n: v for n, v in own.items() if n not in ("end", "second")}, said=False)

    def in_zone(
        self, new: dict[str, Any], tz: str | None, old: Mapping[str, Any] | None = None, repeats: bool = False
    ) -> dict[str, Any]:
        """Times said in the zone of whoever says them, in that of what they are for. `old`: what it has now. Naming
        its times again as they were shown changes nothing: 02:30 to 03:00 can be 02:30 to the second 02:00, and what a
        calendar said must stay as it was. Of a series that is the first date. A series has no `second`: one that
        `repeats` and would end in the second of the hours that come twice is as long by the clock as was said."""
        said = [k for k in ("start", "end") if new.get(k)]
        if not self.tz or not said or "tz" in new:
            return new
        tz, old = tz or self.household(), old or {}
        if "second" not in new and old.get("start") and old.get("end"):
            shown = recur.Expanded(old | {"tz": old.get("tz") or tz, "rrule": ""}, {}, self.tz).once
            if all(new[k] == recur.show(getattr(shown, k), shown.all_day) for k in said):
                return new | {k: old[k] for k in said} | ({"second": old["second"]} if old.get("second") else {})
        out = recur.rezoned(new, self.tz, tz)
        if repeats and len(said) == 2 and "end" in (out.get("second") or ()) and new["end"] > new["start"]:
            out["end"] = self.as_long(out["start"], new | {"second": None})
        if said == ["end"] and not repeats and "end" not in (out.get("second") or ()):
            # A start in the hour that the clocks skip is an hour later than it says, and its end goes along with it
            out["end"] = recur.before_a_jump(old.get("start") or "", out["end"], tz)
        return out | {"second": out.get("second", [])} if "second" in new else out

    def live(self, key: str, base: int | None) -> Record:
        """The event an edit is about; one that was deleted without knowing of the edit comes back."""
        old = self.find("events", key)
        if old is None:
            raise Bad("key: no such event", "gone", field="key")
        if old.gone:
            self.write("events", key, old.fields)
            self.revive_under("events", key, old.gone)
            old = self.find("events", key)
            assert old
        return old

    def knows(self, base: int | None) -> Callable[[int, str], bool]:
        """Whether whoever makes this edit had heard of another one. One knows one's own."""
        return lambda rev, client: base is None or rev <= base or client == self.client

    def follow(self, coll: str, key: str, knows: Callable[[int, str], bool], itself: bool = False) -> str:
        """What a split has given to another event since: one date, or, when it was from the first date, all of it.
        `itself`: the very record that was meant, although its series has another of that date now."""
        if coll == "events" and key in self.store._became:
            return self.store._heir(key, self.find) or key
        if coll != "overrides":
            return key
        event = self.follow_day(key[:-11], date.fromisoformat(key[-10:]), knows, itself)
        to = f"{event}@{key[-10:]}"
        return to if f.KEY.fullmatch(to) else key

    def follow_day(self, event: str, on: date, knows: Callable[[int, str], bool], itself: bool = False) -> str:
        store, there = self.store, event
        for _ in range(100):
            r = self.find("events", there)
            if r is None:
                break
            if not r.gone:
                event = there
            on_as = store._became.get(there, "") if r.gone else ""
            if not on_as and not itself and recur.occurs_on(r.fields, on):  # its own date, though it was deleted
                break
            if on_as and on_as not in store._splits.get(there, {}).values():  # not by a split: all of it
                there = on_as
            else:
                there = store.given(there, on, knows) or on_as
        return event

    def split(self, key: str, day: str, to: Any, new: dict[str, Any], delete: bool, base: int | None) -> None:
        on = date.fromisoformat(day)
        if not delete:
            f.check("events", to)
            if self.find("events", to):
                raise Bad("to: there is one already", "there_already", field="to")
        key = self.follow_day(key, on, self.knows(base))
        if delete and ((r := self.find("events", key)) is None or r.gone):
            return
        old = self.live(key, base).fields
        r = recur.rule_of(old)
        if r is None:
            raise Bad("split: the event does not repeat", "no_repeat", field="split")
        first = r.next(on)
        if first is None:
            if delete:
                return
            raise Bad("split: the series has no later dates", "no_later", field="split")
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
        new = self.in_zone(new, old["tz"], repeats=bool(new.get("rrule", old["rrule"])))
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
        if first == r.start:
            self.became.append((key, to))

    def set_all(self, key: str, on: date, new: dict[str, Any], base: int | None) -> None:
        """Said of one date, meant for all: start and end are what that occurrence becomes."""
        old = self.live(key, base).fields
        if not old.get("rrule"):
            self.set("events", key, new, base)  # puts the times in its zone itself
            return
        new = self.in_zone(new, old["tz"], repeats=bool(new.get("rrule", old["rrule"])))
        there = {k[-10:]: r.fields for _, k, r in self.under("events", key) if not r.gone}
        this = there.get(on.isoformat(), {})
        now = _at(old, on)
        shown = {"start": this.get("start") or now["start"], "tz": old["tz"], "second": this.get("second")}
        shown["end"] = this.get("end") or self.as_long(shown["start"], now)
        if new.keys() & {"start", "end"}:
            if not new.get("start"):
                new = new | {"start": shown["start"]}
            elif not new.get("end"):
                new = new | {"end": self.as_long(new["start"], shown)}
        said = new.keys() | ({"all_day", "second"} if new.get("start") else set())  # of the times that it had
        if own := {k: v for k, v in this.items() if k not in said}:
            there[on.isoformat()] = own
        else:
            there.pop(on.isoformat(), None)
        self.shift(key, old, on, new, there)

    @staticmethod
    def as_long(start: str, as_: Mapping[str, Any]) -> str:
        """The end for this start, as far from it as that of `as_`."""
        a, b = (datetime.fromisoformat(as_[k]) for k in ("start", "end"))
        length = b - a
        if as_.get("second") and as_.get("tz"):
            a, b = recur.moments(a, b, as_["tz"], as_["second"])
            length = b - a
        return recur.show(datetime.fromisoformat(start) + length, len(start) == 10)

    @staticmethod
    def moved_to(old: dict[str, Any], on: date, day: date, named: bool) -> recur.Move:
        """The series `old` when its date `on` goes to `day`. `named`: it gets another rule with that."""
        start = date.fromisoformat(old["start"][:10])
        if move := recur.moved(old["rrule"], start, on, day):
            return move
        alone = on == start and not recur.fits(
            old["rrule"], on
        )  # its first date is none of its rule: it goes by itself
        if alone or named:
            return recur.Move(old["rrule"], day if on == start else start, lambda d: d)
        if not recur.occurs_on(old, on):
            raise Bad("occurrence: the event is not on this date any more", "no_date", field="occurrence")
        raise Bad("start: for all dates only the time can be changed here, not the day", "day_fixed", field="start")

    def shift(
        self, key: str, old: dict[str, Any], on: date, new: dict[str, Any], there: dict[str, dict[str, Any]]
    ) -> None:
        """Writes the series `old` with `new` on it, whose start and end are for its date `on`; its single dates
        (`there`) move as far as the series does."""
        start = date.fromisoformat(old["start"][:10])
        move = recur.Move(old["rrule"], start, lambda d: d)
        if new.get("start"):
            day = date.fromisoformat(new["start"][:10])
            move = self.moved_to(old, on, day, named=new.get("rrule") is not None)
            begin = move.start.isoformat() + new["start"][10:]
            new = new | {"start": begin}
            if new.get("end"):
                end = datetime.fromisoformat(new["end"]) + (move.start - day)
                new["end"] = recur.show(end, len(new["end"]) == 10)
            if new.get("rrule") is None:
                all_day = new["all_day"] if new.get("all_day") is not None else len(begin) == 10
                tz = "" if all_day else new.get("tz") or old["tz"] or self.household()
                begin = f.as_kind(begin, all_day)
                rrule, days = recur.ended(old["rrule"], old["start"], old["tz"], move)
                new["rrule"] = recur.refit(rrule, old["start"], old["tz"], begin, tz, days)
        self.write("events", key, f.whole("events", old, new, self.household()))
        zone = self.zone_of(old)
        moved: dict[str, dict[str, Any]] = {}
        for d, change in there.items():
            try:
                to = move.where(date.fromisoformat(d))
            except OverflowError:
                to = None
            if to is None:
                continue
            if change.get("second"):  # a time that is no longer its own is not the second of anything
                names = [n for n in change["second"] if change.get(n)]
                change = {k: v for k, v in change.items() if k != "second"} | ({"second": names} if names else {})
            by = to - date.fromisoformat(d)
            if by:
                change = dict(change)
                if change.pop("second", None) and change.get("start") and change.get("end"):
                    a, b = (datetime.fromisoformat(change[k]) for k in ("start", "end"))
                    a_, b_ = recur.moments(a, b, zone, there[d]["second"])
                    change["end"] = recur.show(a + (b_ - a_), False)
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
        self.rezone(key, zone)


def _at(old: dict[str, Any], on: date) -> dict[str, Any]:
    """The event as it is on this date of its pattern."""
    by = on - date.fromisoformat(old["start"][:10])
    return old | {k: recur.show(datetime.fromisoformat(old[k]) + by, len(old[k]) == 10) for k in ("start", "end")}
