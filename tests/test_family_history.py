"""What was changed, by whom, and taking it back (family/history.py)."""

import random
import sqlite3

import pytest
from test_family_api import SETUP, WEEK, House, ops

from chairframe.family import store as store_module
from chairframe.family.history import CannotUndo, History, NotThere
from chairframe.family.store import Store
from chairframe.family.sync import Syncer

OSLO = "Europe/Oslo"
NOW = 1_798_466_400.0


class Home:
    def __init__(self, path):
        self.path, self.now = path, NOW
        self.open()

    def open(self):
        self.store = Store(self.path / "family.sqlite3", clock=lambda: self.now, durable=False)
        self.history = History(self.store)

    def do(self, coll, key, client="wall", **op):
        (answer,) = self.store.apply(client, [{"coll": coll, "key": key} | op], tz=OSLO, who=client.title())
        assert "error" not in answer, answer
        return answer["rev"]

    def restore(self, rev):
        return self.history.restore(rev, "device:1", "Phone")

    def all(self, *colls):
        return {c: dict(self.store.all(c)) for c in colls or store_module.f.FIELDS}


@pytest.fixture
def home(tmp_path):
    h = Home(tmp_path)
    h.do("settings", "family", set={"tz": OSLO})
    yield h
    h.store.close()


def weekly(h, key="e", **more):
    fields = {"title": "Football", "start": "2026-12-01T17:00", "end": "2026-12-01T18:30", "rrule": "FREQ=WEEKLY"}
    return h.do("events", key, set=fields | more)


def last(h, n=1):
    return [(e["what"], e["coll"], e["key"], e["title"], e["by"]) for e in h.history.entries(limit=n)]


def test_what_it_says(home):
    weekly(home)
    assert last(home) == [("new", "events", "e", "Football", "Wall")]
    home.do("events", "e", client="phone", set={"location": "Hall"})
    (e,) = home.history.entries(limit=1)
    assert (e["what"], e["by"], e["fields"], e["at"]) == ("change", "Phone", ["location"], NOW)
    home.do("overrides", "e@2026-12-08", set={"cancelled": True})
    assert last(home) == [("delete", "overrides", "e@2026-12-08", "Football", "Wall")]
    home.do("overrides", "e@2026-12-15", set={"title": "Match"})
    assert last(home) == [("change", "overrides", "e@2026-12-15", "Match", "Wall")]
    rev = home.do("events", "e", delete=True)
    assert last(home) == [("delete", "events", "e", "Football", "Wall")]  # one entry, whatever went with it
    assert [e["rev"] for e in home.history.entries(before=rev, limit=2)] == [rev - 1, rev - 2]


def test_an_edit_that_changes_nothing_is_no_entry(home):
    rev = weekly(home)
    home.do("events", "e", set={"title": "Football"})
    assert home.history.entries(limit=1)[0]["rev"] == rev


def test_a_deleted_event_comes_back_with_its_dates(home):
    weekly(home)
    home.do("overrides", "e@2026-12-08", set={"cancelled": True})
    home.do("overrides", "e@2026-12-15", set={"start": "2026-12-15T19:00"})
    home.do("overrides", "e@2026-12-22", set={"title": "Match"})
    home.do("overrides", "e@2026-12-22", delete=True)  # not at the same time: that one stays away
    before = home.all()
    rev = home.do("events", "e", delete=True)
    assert not home.store.all("events") and not home.store.all("overrides")
    done = home.restore(rev)
    assert home.all() == before and done == home.store.rev
    assert last(home) == [("new", "events", "e", "Football", "Phone")]
    home.restore(done)  # and taken back itself
    assert not home.store.all("events") and not home.store.all("overrides")
    home.restore(home.store.rev)
    assert home.all() == before


def test_a_deleted_list_comes_back_with_its_items(home):
    home.do("lists", "l", set={"title": "Groceries"})
    for i in range(4):
        home.do("items", f"i{i}", set={"list": "l", "text": f"t{i}"})
    home.do("items", "i3", delete=True)
    before = home.all()
    rev = home.do("lists", "l", delete=True)
    assert last(home) == [("delete", "lists", "l", "Groceries", "Wall")]
    home.restore(rev)
    assert home.all() == before
    # an item of a list that is gone brings the list along
    gone = next(e["rev"] for e in home.history.entries() if e["key"] == "i3" and e["what"] == "delete")
    home.do("lists", "l", delete=True)
    home.restore(gone)
    assert set(home.store.all("items")) == {"i0", "i1", "i2", "i3"} and home.store.get("lists", "l")


def test_a_moved_series_goes_back_with_its_dates(home):
    weekly(home)
    home.do("overrides", "e@2026-12-15", set={"title": "Match"})
    before = home.all()
    rev = home.do("events", "e", occurrence="2026-12-08", set={"start": "2026-12-09T18:00"})
    assert set(home.store.all("overrides")) == {"e@2026-12-16"}
    home.do("overrides", "e@2026-12-23", set={"title": "Final"})
    home.restore(rev)
    assert home.all() == before


def test_an_old_title_keeps_what_was_said_of_single_dates_since(home):
    weekly(home)
    rev = home.do("events", "e", set={"title": "Fotball"})
    home.do("overrides", "e@2026-12-15", set={"cancelled": True})
    home.do("events", "e", delete=True)
    home.restore(rev)
    assert home.store.get("events", "e")["title"] == "Football"
    assert set(home.store.all("overrides")) == {"e@2026-12-15"}


@pytest.mark.parametrize("day", ["2026-12-01", "2026-12-15"])
def test_a_divided_series_is_whole_again(home, day):
    first = weekly(home)
    title = home.do("events", "e", set={"title": "Fotball"})
    home.do("overrides", "e@2026-12-22", set={"title": "Match"})
    before = home.all()
    rev = home.do("events", "e", split=day, to="e2", set={"start": f"{day}T20:00"})
    home.do("overrides", "e2@2026-12-29", set={"cancelled": True})
    for older in (first, title):  # else the later dates would be there twice
        with pytest.raises(CannotUndo):
            home.restore(older)
    single = home.do("overrides", "e2@2027-01-05", set={"title": "Cup"})
    home.restore(single)
    assert "e2@2027-01-05" not in home.store.all("overrides")
    home.restore(rev)
    assert home.all() == before
    home.restore(title)
    assert home.store.get("events", "e")["title"] == "Football"


def test_an_old_change_of_a_date_that_its_event_has_once_more(home):
    """The series ran on again after the split, so there are two of that date. The change was of the one that went."""
    weekly(home)
    rev = home.do("overrides", "e@2026-12-22", set={"title": "Match"})
    home.do("events", "e", split="2026-12-15", to="e2", set={"location": "Hall"})
    home.do("events", "e", set={"rrule": "FREQ=WEEKLY"})
    home.do("overrides", "e@2026-12-22", set={"title": "Cup"})
    home.restore(rev)
    assert {k: o["title"] for k, o in home.store.all("overrides").items()} == {"e@2026-12-22": "Cup"}


def test_an_old_change_of_a_date_that_belongs_to_another_event_now(home):
    weekly(home)
    rev = home.do("overrides", "e@2026-12-22", set={"title": "Match"})
    home.do("events", "e", split="2026-12-15", to="e2", set={"location": "Hall"})
    assert set(home.store.all("overrides")) == {"e2@2026-12-22"}
    home.restore(rev)
    assert not home.store.all("overrides")


def test_what_cannot_be_taken_back(home):
    with pytest.raises(NotThere):
        home.restore(999)
    with pytest.raises(CannotUndo):
        home.restore(1)


@pytest.mark.parametrize("seed", range(6))
def test_the_last_edits_come_back_one_by_one(home, seed):
    """Undoing every edit, newest first, passes through every state there was."""
    rng = random.Random(seed)
    keys, days = ["a", "b"], ["2026-12-01", "2026-12-08", "2026-12-15", "2026-12-22"]
    states = []
    for n in range(120):
        states.append((home.store.rev, home.all()))
        key, day = rng.choice(keys), rng.choice(days)
        event = {"title": f"t{n}", "start": f"{day}T17:00", "rrule": rng.choice(["FREQ=WEEKLY", "FREQ=DAILY;COUNT=30"])}
        op = rng.choice(
            [
                {"coll": "events", "key": key, "set": event},
                {"coll": "events", "key": key, "set": {"title": f"x{n}"}},
                {"coll": "events", "key": key, "delete": True},
                {"coll": "events", "key": key, "occurrence": day, "set": {"start": f"{day[:-2]}23T10:00"}},
                {"coll": "events", "key": key, "split": day, "to": f"s{n}", "set": {"title": f"s{n}"}},
                {"coll": "overrides", "key": f"{key}@{day}", "set": {"title": f"o{n}"}},
                {"coll": "overrides", "key": f"{key}@{day}", "set": {"cancelled": True}},
                {"coll": "lists", "key": key, "set": {"title": f"l{n}"}},
                {"coll": "lists", "key": key, "delete": True},
                {"coll": "items", "key": f"i{n % 7}", "set": {"list": key, "text": f"i{n}"}},
                {"coll": "meals", "key": day, "set": {"title": f"m{n}"}},
            ]
        )
        above = ("events", key) if op["coll"] == "overrides" else ("lists", key) if op["coll"] == "items" else None
        if above and not home.store.get(*above):
            continue  # a date or an item of nothing: taking back brings what it belongs to along
        home.store.apply("wall", [op], tz=OSLO)
        if n % 20 == 0:
            keys.append(f"s{n}")
    edits = home.store.rev
    for before, state in reversed(states):
        if before < edits and before >= 1:
            home.restore(before + 1)
            assert home.all() == state, before
            edits = before


def test_a_database_from_before(tmp_path):
    h = Home(tmp_path)
    h.do("settings", "family", set={"tz": OSLO})
    weekly(h)
    h.do("overrides", "e@2026-12-15", set={"title": "Match"})
    weekly(h, "old")
    weekly(h, "divided")
    h.do("events", "divided", split="2026-12-01", to="new", set={"title": "Later"})
    h.do("lists", "l", set={"title": "Groceries"})
    h.do("items", "i", set={"list": "l", "text": "Milk"})
    before = h.all()
    h.now -= 100 * 86_400
    h.do("events", "old", delete=True)
    h.now = NOW
    h.do("events", "e", delete=True)
    h.do("lists", "l", delete=True)
    h.store.close()
    db = sqlite3.connect(tmp_path / "family.sqlite3")
    db.executescript("DROP TABLE history")
    db.close()
    h.open()
    found = h.history.entries()
    assert [(e["coll"], e["key"], e["what"]) for e in found] == [("lists", "l", "delete"), ("events", "e", "delete")]
    for e in found:
        h.restore(e["rev"])
    after = h.all()
    del before["events"]["old"]
    assert after == before
    h.store.close()
    h.open()  # only once
    assert len(h.history.entries()) == 4
    h.store.close()


def test_it_is_bounded(home, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_HISTORY", (50, 10**9))
    for n in range(200):
        home.do("meals", "2026-12-28", set={"title": f"m{n}"})
    assert 40 <= len(home.history.entries(limit=200)) <= 50
    monkeypatch.setattr(store_module, "MAX_HISTORY", (10**9, 20_000))
    home.do("meals", "2026-12-28", set={"notes": "x" * 15_000})
    home.do("meals", "2026-12-28", set={"notes": "y" * 15_000})
    assert len(home.history.entries(limit=200)) == 1  # the newest stays, however big
    rows, size = home.store._db.execute("SELECT COUNT(*), SUM(size) FROM history").fetchone()
    assert home.store._history == (rows, size)


def test_ninety_days(home):
    home.do("meals", "2026-12-28", set={"title": "Soup"})
    for n in range(30):  # the days go by: a leap of 90 is a wrong clock until it has lasted
        home.now += (3 if n else 2) * 86_400
        home.do("meals", "2026-12-29", set={"title": "Fish" if n == 29 else f"Fish {n}"})
    assert len(home.history.entries()) == 32
    home.now += 2 * 86_400
    home.do("meals", "2026-12-30", set={"title": "Rice"})
    assert [e["title"] for e in home.history.entries()] == ["Rice", "Fish"] + [f"Fish {n}" for n in range(28, -1, -1)]


def test_a_transaction_that_fails_leaves_no_history(home):
    before = home.store._history
    with pytest.raises(ZeroDivisionError), home.store.transaction():
        weekly(home)
        raise ZeroDivisionError
    assert home.store._history == before and len(home.history.entries()) == 1


def test_a_linked_calendar_has_its_name(home, tmp_path):
    key = Syncer(home.store, tmp_path, {}).add_account("google", "c", "Ida's work")
    home.store.apply(f"sync:{key}", [{"coll": "events", "key": "x", "set": {"title": "A", "start": "2026-12-01"}}])
    assert home.history.entries()[0]["by"] == "Ida's work"


def test_over_http(tmp_path):
    house = House(tmp_path)
    wall = house.client()
    assert wall.post("/api/family/setup", json=SETUP).status_code == 200
    ops(wall, {"coll": "events", "key": "e", "set": {"title": "Football", "start": "2026-12-29T17:00"}})
    rev = ops(wall, {"coll": "events", "key": "e", "delete": True})["rev"]
    entries = wall.get("/api/family/history?limit=1").json()["entries"]
    assert [(e["rev"], e["by"], e["what"], e["title"]) for e in entries] == [(rev, "wall", "delete", "Football")]
    assert wall.post("/api/family/history/restore", json={"rev": rev}).json() == {"ok": True, "rev": rev + 1}
    assert [e["title"] for e in wall.get(WEEK).json()["events"]] == ["Football"]
    assert wall.post("/api/family/history/restore", json={"rev": 10**6}).status_code == 404
    assert wall.post("/api/family/history/restore", json={"rev": "1"}).status_code == 422
    assert wall.post("/api/family/history/restore", json={"rev": 1}).status_code == 409
    stranger = house.client()
    assert stranger.get("/api/family/history").status_code == 401
    assert stranger.post("/api/family/history/restore", json={"rev": rev}).status_code == 401
    ops(wall, {"coll": "feeds", "key": "f", "set": {"name": "School", "url": "https://x.example/secret"}})
    assert "secret" not in wall.get("/api/family/history").text
    house.family.stop()
