"""The calendar as a file and back (family/backup.py), and what the linked calendars make of it."""

import json
import random
import sqlite3

import pytest
from test_family_api import SETUP, WEEK, ops
from test_family_api import House as WebHouse
from test_family_sync import House, set_

from chairframe.family import backup as backup_module
from chairframe.family.backup import Backup, BadFile, NotNow, _sum, read
from chairframe.family.history import History


@pytest.fixture
def house(tmp_path):
    h = House(tmp_path)
    h.backup = Backup(h.store, h.sync, h.clock)
    yield h
    h.store.close()


def everything(store):
    return {c: dict(store.all(c)) for c in backup_module.f.FIELDS}


def changed(raw, **new):
    file = json.loads(raw) | new
    return json.dumps(file | ({"sha256": _sum(file["records"])} if "records" in new else {})).encode()


def test_everything_becomes_as_in_the_file(house):
    house.football()
    house.edit("overrides", "e1@2027-01-12", title="Match")
    house.edit("lists", "l", title="Groceries")
    house.edit("items", "i", list="l", text="Milk", odd={"a": [1, None]})
    raw, name = house.backup.make()
    assert name == "chairframe-calendar-2026-12-28.json"
    before = everything(house.store)
    house.edit("events", "e1", title="Fotball", start="2027-01-06T17:00")
    house.edit("events", "e2", title="New", start="2027-01-06T17:00")
    house.delete("lists", "l")
    after = everything(house.store)
    answer = house.backup.put_back(raw, "device:1", "Phone")
    assert everything(house.store) == before
    assert answer == {"ok": True, "rev": house.store.rev, "feeds_left_out": [], "accounts": []}
    # one entry in the history, which can be taken back
    history = History(house.store)
    (e,) = history.entries(limit=1)
    assert (e["coll"], e["what"], e["by"], e["rev"]) == ("backup", "change", "Phone", answer["rev"])
    history.restore(e["rev"], "device:1")
    assert everything(house.store) == after
    # and the present was copied first
    (copy,) = (house.path / "family-backups").glob("before-backup-*.sqlite3")
    db = sqlite3.connect(copy)
    assert db.execute("SELECT COUNT(*) FROM records WHERE key = 'e2' AND gone = 0").fetchone() == (1,)
    db.close()
    rev = house.store.rev
    house.backup.put_back(house.backup.make()[0], "device:1")
    assert house.store.rev == rev  # nothing to do


@pytest.mark.parametrize("seed", range(3))
def test_what_many_edits_made_comes_back_the_same(house, seed):
    """Every record the store can come to hold is one the file can bring back, as it was."""
    rng = random.Random(seed)
    days = [f"2027-01-{d:02}" for d in range(4, 25)]
    for n in range(300):
        key, day, other = f"e{n % 9}", rng.choice(days), rng.choice(days)
        time = rng.choice(["", "T17:00", "T02:30"])
        rrule = rng.choice(["", "FREQ=WEEKLY", "FREQ=DAILY;UNTIL=20270301", "FREQ=MONTHLY;COUNT=5"])
        sets = [
            {"title": f"t{n}"},
            {"start": day + time},
            {"end": day + time},
            {"rrule": rrule},
            {"all_day": n % 2 > 0},
        ]
        op = rng.choice(
            [
                {"coll": "events", "key": key, "set": {"start": day + time} | rng.choice(sets) | rng.choice(sets)},
                {"coll": "events", "key": key, "occurrence": day, "set": {"start": other + time}},
                {"coll": "events", "key": key, "split": day, "to": f"s{n}", "set": rng.choice(sets)},
                {"coll": "overrides", "key": f"{key}@{day}", "set": rng.choice(sets[:3]) | {"end": other + "T19:00"}},
                {"coll": "chores", "key": key, "set": {"title": "c", "from": day, "until": other, "days": [1, 0]}},
                {"coll": "people", "key": key, "set": {"name": f" p{n}\n"}},
            ]
        )
        house.store.apply("wall", [op], tz="America/New_York")
    before = everything(house.store)
    assert read(house.backup.make()[0]) == before


def test_no_secrets(house):
    house.edit("feeds", "f1", name="School", url="https://school.example/key-7f3a")
    house.edit("feeds", "f2", name="Club", url="https://club.example/key-99")
    raw, _ = house.backup.make()
    assert b"key-" not in raw and b"School" in raw
    house.edit("feeds", "f1", name="Skole")
    house.delete("feeds", "f1")  # still known here
    assert house.backup.put_back(raw, "device:1")["feeds_left_out"] == []
    assert house.store.get("feeds", "f1") == {"name": "School", "url": "https://school.example/key-7f3a"}
    file = json.loads(raw)
    file["records"]["feeds"]["f3"] = {"name": "Choir"}  # as on another server: its link is not known
    assert house.backup.put_back(changed(raw, records=file["records"]), "device:1")["feeds_left_out"] == ["Choir"]
    assert set(house.store.all("feeds")) == {"f1", "f2"}


def test_a_file_we_cannot_use_changes_nothing(house, monkeypatch):
    house.football()
    raw, _ = house.backup.make()
    file = json.loads(raw)
    house.edit("events", "e1", title="Now")
    rev = house.store.rev
    records = file["records"]
    bad = {
        "damaged": [
            b"",
            raw[:-9],
            raw.replace(b"Football", b"Fotball"),
            changed(raw, sha256=""),
            changed(raw, version="1"),
            changed(raw, version=0),
            b"[" * 100_000,
            changed(raw, records=records | {"events": []}),
        ],
        "not a backup": [b"[]", b"{}", b'{"records": {}}', b"BEGIN:VCALENDAR", b"\xff\xd8\xff"],
        "newer": [changed(raw, version=2), changed(raw, records=records | {"pets": {}})],
        "cannot take": [
            changed(raw, records=records | {"events": {"e1": {"start": "tomorrow"}}}),
            changed(raw, records=records | {"events": {"e1": {}}}),
            changed(raw, records=records | {"events": {"e/1": {"start": "2027-01-01"}}}),
            changed(raw, records=records | {"events": {"e1": 5}}),
            changed(raw, records=records | {"settings": {"family": {"tz": "Mars/Base"}}}),
        ],
        "never set up": [changed(raw, records=records | {"settings": {}})],
    }
    for why, files in bad.items():
        for one in files:
            with pytest.raises(BadFile, match=why):
                house.backup.put_back(one, "device:1")
    assert house.store.rev == rev and not list(house.path.glob("family-backups/before-*"))

    def full(name):
        raise OSError("disk full")

    monkeypatch.setattr(house.store, "copy", full)
    with pytest.raises(OSError):  # without a copy of the present it does not go on
        house.backup.put_back(raw, "device:1")
    assert house.store.rev == rev


# -- linked calendars --------------------------------------------------------------------------------------------------


def older(house, n=4, person=""):
    """A backup of `n` events, all in a linked calendar too; then two more, one from each side, and a change."""
    for i in range(n):
        house.football(f"e{i}", title=f"T{i}")
    dav, key = house.link(person=person)
    house.same()
    raw, _ = house.backup.make()
    house.football("late", title="Late")
    dav.put(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:u1\r\nSUMMARY:Dentist\r\n"
        "DTSTART:20270107T090000Z\r\nDTEND:20270107T093000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    house.edit("events", "e0", title="Changed")
    house.edit("overrides", "e1@2027-01-12", cancelled=True)
    house.same()
    assert len(house.there()) == n + 2
    return dav, key, raw


def titles(house):
    return sorted(s.title for s in house.there())


@pytest.mark.parametrize("n", [3, 30])
def test_a_linked_calendar_is_asked_about_first(house, n):
    dav, key, raw = older(house, n)
    writes = dav.writes
    assert house.backup.put_back(raw, "device:1")["accounts"] == ["A"]
    (a,) = house.sync.accounts()
    assert a["state"] == "check" and "2 events in A" in a["problem"]
    for _ in range(3):
        house.now += 10_000
        assert house.step(key).state == "check"
    house.sync.wake(key)
    house.step(key)
    assert dav.writes == writes


@pytest.mark.parametrize("n", [3, 30])
def test_put_back_there_too(house, n):
    """`restore`: what is in the calendar and not in the backup comes here again; what the backup says else counts."""
    _dav, key, raw = older(house, n)
    house.backup.put_back(raw, "device:1")
    house.sync.answer(key, "restore")
    same = house.same()
    assert sorted(s.title for s in same) == sorted(["Dentist", "Late", *(f"T{i}" for i in range(n))])
    assert len(house.store.all("events")) == n + 2


@pytest.mark.parametrize("n", [3, 30])
def test_deleted_there_too(house, n):
    dav, key, raw = older(house, n)
    house.backup.put_back(raw, "device:1")
    dav.edit(next(h for h, s in dav.series().items() if s.title == "T2"), set_(location="Hall"))
    house.sync.answer(key, "accept")
    same = house.same()
    assert titles(house) == sorted(f"T{i}" for i in range(n))
    assert next(s for s in same if s.title == "T2").location == "Hall"  # an edit there since is not lost
    assert not any(s.overrides for s in same)


def test_nothing_is_deleted_without_an_answer(house):
    """Logging in again, or linking once more, makes it go on: then the two only come together."""
    _dav, _key, raw = older(house)
    house.backup.put_back(raw, "device:1")
    house.backup.put_back(raw, "device:1")  # twice, as an impatient finger does
    house.sync.logged_in("")
    house.same()
    assert "Late" in titles(house) and "Dentist" in titles(house)


def test_two_backups_before_the_answer(house):
    _dav, key, raw = older(house)
    newer, _ = house.backup.make()
    house.backup.put_back(raw, "device:1")
    house.backup.put_back(newer, "device:1")
    house.backup.put_back(raw, "device:1")
    house.sync.answer(key, "accept")
    house.same()
    assert titles(house) == ["T0", "T1", "T2", "T3"]


def test_an_ordinary_check_is_as_before(house):
    for i in range(30):
        house.football(f"e{i}", title=f"T{i}")
    dav, key = house.link()
    house.same()
    for h in list(dav.events())[:20]:
        dav.remove(h)
    assert house.step(key).state == "check"
    house.sync.answer(key, "accept")
    assert len(house.same()) == 10


def test_not_while_a_calendar_is_read(house, monkeypatch):
    _dav, key, raw = older(house)
    monkeypatch.setattr(backup_module, "WAIT_SECONDS", 0.05)
    rev = house.store.rev
    with house.sync._lock(key), pytest.raises(NotNow):
        house.backup.put_back(raw, "device:1")
    assert house.store.rev == rev and house.sync.accounts()[0]["state"] == "ok"
    house.backup.put_back(raw, "device:1")  # and the locks are free again
    house.backup.put_back(raw, "device:1")


# -- over HTTP ---------------------------------------------------------------------------------------------------------


def test_over_http(tmp_path):
    old, new = WebHouse(tmp_path / "old"), WebHouse(tmp_path / "new")
    try:
        wall = old.client()
        assert wall.post("/api/family/setup", json=SETUP).status_code == 200
        ops(wall, {"coll": "events", "key": "e", "set": {"title": "Football", "start": "2026-12-29T17:00"}})
        r = wall.get("/api/family/backup")
        assert r.headers["content-disposition"] == 'attachment; filename="chairframe-calendar-2026-12-28.json"'
        for secret in (wall.cookies["chairframe_family"], old.family.access.devices()[0].id):
            assert secret not in r.text
        # on another server, which has to be set up first
        phone = new.client()
        send = {"content": r.content, "headers": {"Content-Type": "application/json"}}
        assert phone.post("/api/family/backup", **send).status_code == 401
        assert phone.get("/api/family/backup").status_code == 401
        assert phone.post("/api/family/setup", json=SETUP | {"name": "Tmp"}).status_code == 200
        assert phone.post("/api/family/backup", content=b"{", headers=send["headers"]).status_code == 422
        assert phone.post("/api/family/backup", **send).json()["ok"] is True
        mine, theirs = (c.get(WEEK).json() for c in (wall, phone))
        assert {k: v for k, v in mine.items() if k != "rev"} == {k: v for k, v in theirs.items() if k != "rev"}
        assert phone.get("/api/family/devices").json()["devices"][0]["me"]  # still let in
    finally:
        old.family.stop()
        new.family.stop()
