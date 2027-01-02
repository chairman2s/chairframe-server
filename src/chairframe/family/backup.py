"""The calendar as one file, and back (docs/family-more.md).

Backup(store, syncer).make() -> bytes               JSON; no cookies, passwords, tokens or links to calendars
read(raw) -> records                                raises BadFile, before anything is changed
backup.put_back(raw, client, who) -> dict           everything becomes as in the file

The linked calendars: after an older copy was put back, "it is not here" no longer means "somebody deleted it". So what
was agreed with each calendar is laid aside in the same transaction, and the account goes to `check`. Until a person has
answered, whatever makes the sync run merges the two sides as if they met for the first time, and deletes nothing.
`accept` takes out again what was agreed, and then what is gone here goes there too; `restore` throws it away.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from . import fields as f
from .history import BACKUP
from .recur import zone
from .store import Store
from .view import MESSAGE_DAYS, until

log = logging.getLogger(__name__)

FORMAT, VERSION = "chairframe-family", 1
MAX_BYTES = 128 * 1024 * 1024
KEEP_COPIES = 5  # of the calendar as it was before a backup was put back
WAIT_SECONDS = 20.0  # for a calendar that is being read just now
# Not in the file: such a link often is the only key to a calendar.
_SECRET = {"feeds": "url"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS backup_links (
    account TEXT NOT NULL, key TEXT NOT NULL, sh TEXT NOT NULL, sr TEXT NOT NULL, etag TEXT NOT NULL,
    old_etags TEXT NOT NULL, intents TEXT NOT NULL, PRIMARY KEY (account, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS backup_tokens (account TEXT PRIMARY KEY, token TEXT) WITHOUT ROWID
"""
# What this side and a calendar had agreed on: after it the two meet as if for the first time, and nothing is deleted.
_FORGET = "UPDATE sync_links SET sh = '{}', sr = '{}', etag = '', old_etags = '[]', intents = '[]' WHERE state = 'live'"

Records = dict[str, dict[str, dict[str, Any]]]


class BadFile(ValueError):
    """This is not a backup we can put back; the text says why."""


class NotNow(Exception):
    """Try again in a moment."""


def _sum(records: Any) -> str:
    text = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def read(raw: bytes) -> Records:
    """The records in the file, each checked as an edit is."""
    try:
        file = json.loads(raw)
    except (ValueError, RecursionError):
        raise BadFile("this file is damaged, or not a backup of the calendar") from None
    if not isinstance(file, dict) or file.get("format") != FORMAT:
        raise BadFile("this is not a backup of the calendar")
    version = file.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise BadFile("this file is damaged: it does not say which version it is")
    if version > VERSION:
        raise BadFile("this backup was made by a newer version: update this server first")
    records = file.get("records")
    try:
        whole = isinstance(records, dict) and _sum(records) == file.get("sha256")
    except (ValueError, RecursionError):
        whole = False
    if not whole:
        raise BadFile("this file is damaged: a part of it is missing or was changed")
    for coll, found in records.items():
        if coll not in f.FIELDS:
            raise BadFile("this backup was made by a newer version: update this server first")
        if not isinstance(found, dict):
            raise BadFile("this file is damaged")
    tz = (records.get("settings", {}).get("family") or {}).get("tz") or "UTC"
    try:
        zone(tz)
        return {
            coll: {key: _record(coll, key, fields, tz) for key, fields in found.items()}
            for coll, found in records.items()
        }
    except ValueError as e:
        raise BadFile(f"this file holds something the calendar cannot take: {e}") from None


def _week_after(raw: bytes) -> str:
    """The day until which a message is shown at most that was there when the file was made."""
    try:
        made = datetime.fromisoformat(json.loads(raw)["made"]).date()
    except (ValueError, KeyError, TypeError):
        return ""
    return (made + timedelta(days=MESSAGE_DAYS)).isoformat()


def _record(coll: str, key: str, fields: Any, tz: str) -> dict[str, Any]:
    f.check(coll, key)
    if not isinstance(fields, dict):
        raise f.Bad(f"{coll} {key}: not a record", "object")
    names = list(fields)
    good: dict[str, Any] = {}
    for i in range(0, len(names), 100):  # an edit has at most so many; a record can have got more
        good |= f.clean(coll, {n: fields[n] for n in names[i : i + 100]})
    if (secret := _SECRET.get(coll)) and secret not in good:
        return good
    good = f.whole(coll, {}, good, tz)
    f.dump(good)
    return good


class Backup:
    def __init__(self, store: Store, syncer: Any = None, clock: Callable[[], float] = time.time) -> None:
        self._store, self._syncer, self._clock = store, syncer, clock
        with store.transaction() as db:
            for statement in _SCHEMA.split(";"):
                db.execute(statement)
            # Events that could not be read are not deleted ones: they come again from the calendars they are linked to.
            gone = {key.rpartition("@")[0] if coll == "overrides" else key for coll, key in store.lost}
            for key in gone if syncer else ():
                db.execute(
                    "UPDATE sync_accounts SET token = NULL WHERE key IN"
                    " (SELECT account FROM sync_links WHERE key = ? AND state = 'live')",
                    (key,),
                )
                db.execute(_FORGET + " AND key = ?", (key,))
        if syncer:
            self._answer = syncer.answer
            syncer.answer = self._answered

    def make(self) -> tuple[bytes, str]:
        """The file, and a name for it."""
        store = self._store
        with store.reading():
            records: Records = {coll: dict(store.all(coll)) for coll in f.FIELDS}
            rev, tz = store.rev, store.settings()["tz"]
            for key, r in store.records("messages").items():  # else it would be as if written when it is put back
                records["messages"][key] = r.fields | {"until": until(r, tz)}
        for coll, secret in _SECRET.items():
            records[coll] = {k: {n: v for n, v in r.items() if n != secret} for k, r in records[coll].items()}
        made = datetime.fromtimestamp(self._clock(), zone(tz))
        file = {
            "format": FORMAT,
            "version": VERSION,
            "made": made.isoformat(timespec="seconds"),
            "rev": rev,
            "sha256": _sum(records),
            "records": records,
        }
        data = json.dumps(file, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        return data, f"chairframe-calendar-{made.date()}.json"

    def put_back(self, raw: bytes, client: str, who: str = "") -> dict[str, Any]:
        store, records = self._store, read(raw)
        for key, message in records.get("messages", {}).items():  # an older file does not say it
            if not message.get("until") and not store.get("messages", key):
                message["until"] = _week_after(raw)
        if not records.get("settings", {}).get("family"):
            raise BadFile("this backup is of a calendar that was never set up")
        with self._quiet(), store.reading():
            self._copy()
            left_out = []
            for key, feed in list(records.get("feeds", {}).items()):
                here = store.record("feeds", key)  # also one that was taken away since
                if here and here.fields.get("url"):
                    feed["url"] = here.fields["url"]
                else:
                    left_out.append(feed.get("name") or key)
                    del records["feeds"][key]
            with store.transaction() as db:
                with store.work(client, who) as work:
                    work.about = BACKUP
                    for coll in f.FIELDS:
                        new = records.get(coll, {})
                        for key, fields in new.items():
                            work.write(coll, key, fields)
                        for key, fields in store.all(coll).items():
                            if key not in new:
                                work.write(coll, key, fields, gone=True)
                accounts = self._lay_aside(db) if work.new and self._syncer else []
        if self._syncer:
            self._syncer.wake()
        return {"ok": True, "rev": store.rev, "feeds_left_out": left_out, "accounts": accounts}

    def _copy(self) -> None:
        """The calendar as it is now, beside the daily copies. Nothing is changed when this fails."""
        stamp = datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d-%H%M%S")
        made = self._store.copy(f"before-backup-{stamp}")
        others = [p for p in made.parent.glob("before-backup-*.sqlite3") if p != made]
        for old in sorted(others)[: 1 - KEEP_COPIES]:
            old.unlink(missing_ok=True)

    # ---- the linked calendars ----

    @contextmanager
    def _quiet(self) -> Iterator[None]:
        """No calendar is being read or written meanwhile: a round under way would go on from what it knew before."""
        held = []
        try:
            for a in self._syncer.linked() if self._syncer else []:
                lock = self._syncer._lock(a.key)
                if not lock.acquire(timeout=WAIT_SECONDS):
                    raise NotNow(f"the calendar {a.name} is being read just now: try again in a minute")
                held.append(lock)
            yield
        finally:
            for lock in held:
                lock.release()

    def _lay_aside(self, db: sqlite3.Connection) -> list[str]:
        """Forgets for now what each calendar and this one had agreed on. The names of those that wait for an answer."""
        names = []
        for table in ("backup_tokens", "backup_links"):  # of calendars that were unlinked
            db.execute(f"DELETE FROM {table} WHERE account NOT IN (SELECT key FROM sync_accounts)")
        for key, name, token in db.execute("SELECT key, name, token FROM sync_accounts ORDER BY rowid").fetchall():
            gone = [
                k
                for (k,) in db.execute("SELECT key FROM sync_links WHERE account = ? AND state = 'live'", (key,))
                if self._store.get("events", k) is None
            ]
            if token is not None:  # else it is laid aside already
                db.execute("INSERT OR REPLACE INTO backup_tokens VALUES (?, ?)", (key, token))
                db.execute("DELETE FROM backup_links WHERE account = ?", (key,))
            db.execute(
                "INSERT OR IGNORE INTO backup_links SELECT account, key, sh, sr, etag, old_etags, intents"
                " FROM sync_links WHERE account = ? AND state = 'live' AND sr != '{}'",
                (key,),
            )
            db.execute(_FORGET + " AND account = ?", (key,))
            problem = (
                f"An older copy of the calendar was put back here. {len(gone)} events in {name} are not in it. "
                "Should they be deleted?"
                if gone
                else f"An older copy of the calendar was put back here. Nothing in {name} is missing from it. "
                "Either answer goes on."
            )
            db.execute(
                "UPDATE sync_accounts SET token = NULL, state = 'check', problem = ?, answer = '' WHERE key = ?",
                (problem, key),
            )
            names.append(name)
        return names

    def _answered(self, key: str, answer: str) -> None:
        """What Syncer.answer does, and before it: `accept` takes out what was laid aside."""
        with self._store.transaction() as db:
            row = db.execute(
                "SELECT b.token FROM backup_tokens b JOIN sync_accounts a ON a.key = b.account"
                " WHERE b.account = ? AND a.token IS NULL AND a.state = 'check'",
                (key,),
            ).fetchone()
            if row and answer == "accept":
                db.execute(
                    "UPDATE sync_links SET (sh, sr, etag, old_etags, intents) ="
                    " (SELECT b.sh, b.sr, b.etag, b.old_etags, b.intents FROM backup_links b"
                    " WHERE b.account = sync_links.account AND b.key = sync_links.key)"
                    " WHERE account = ? AND state = 'live' AND sr = '{}'"
                    " AND key IN (SELECT key FROM backup_links WHERE account = ?)",
                    (key, key),
                )
                db.execute("UPDATE sync_accounts SET token = ? WHERE key = ?", (row[0], key))
            db.execute("DELETE FROM backup_tokens WHERE account = ?", (key,))
            db.execute("DELETE FROM backup_links WHERE account = ?", (key,))
        self._answer(key, answer)
