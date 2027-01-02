"""Reminders (family/reminders.py): when they are due, and that each is told once, whatever happens meanwhile."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from test_devices import ask, serve, settings
from test_family_api import SETUP, ops
from test_family_api import House as WebHouse

from chairframe.family.reminders import Reminders
from chairframe.family.store import Store
from chairframe.notify import Notes, QueueFull

OSLO = ZoneInfo("Europe/Oslo")


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=OSLO).timestamp()


class Screen:
    """A frame's queue, and all that was ever on it."""

    def __init__(self, id_, clock):
        self.id, self.notes, self.on, self.seen, self._last = id_, Notes(clock), True, [], None

    def post(self, tag, title, message, seconds):
        try:
            self.notes.post(message, title=title, seconds=seconds, tag=tag)
            return True
        except QueueFull:
            return False

    def waiting(self, tag):
        return any(n.tag == tag for n in self.notes.waiting())

    def showing(self, tag):
        n = self.notes.showing()
        return n is not None and n.tag == tag

    def clear(self, tag):
        self.notes.clear(tag)

    def look(self):
        n = self.notes.showing(start=self.on)
        if n and n.tag != self._last:
            self._last = n.tag
            self.seen.append((n.title, n.message))


class Home:
    def __init__(self, path):
        self.path, self.clock, self.n = path, Clock(at("2026-12-28T15:00")), 0
        self.screens = {}
        self.open()
        self.do("settings", "family", set={"tz": "Europe/Oslo"})
        self.screen("wall")

    def open(self):
        self.store = Store(self.path / "family.sqlite3", clock=self.clock, durable=False)
        self.reminders = Reminders(self.store, self.clock)
        self.reminders.frames = lambda: list(self.screens.values())

    def screen(self, id_):
        self.screens[id_] = Screen(id_, self.clock)
        return self.screens[id_]

    def restart(self, killed=False, away=0):
        if not killed:
            self.reminders.stop()
        self.store.close()
        for id_ in list(self.screens):  # the queues are not kept
            seen, on = self.screens[id_].seen, self.screens[id_].on
            self.screen(id_)
            self.screens[id_].seen, self.screens[id_].on = seen, on
        self.clock.advance(away)
        self.open()

    def do(self, coll, key, **op):
        (answer,) = self.store.apply("wall", [{"coll": coll, "key": key} | op], tz="Europe/Oslo")
        assert "error" not in answer, answer

    def event(self, key="e", start="2026-12-28T17:00", remind=(15,), **more):
        self.do("events", key, set={"title": "Football", "start": start, "remind": list(remind)} | more)

    def until(self, text):
        """Goes on to this time, looking as often as the thread would."""
        end = at(text)
        while self.clock() < end:
            wait = self.reminders.step()
            for s in self.screens.values():
                s.look()
            self.clock.t = min(end, self.clock() + wait)
        self.reminders.step()
        for s in self.screens.values():
            s.look()

    def told(self, id_="wall"):
        return self.screens[id_].seen

    def due(self):
        said = self.reminders.upcoming()
        return [(datetime.fromtimestamp(r["at"], OSLO).isoformat()[:16], r["id"], r["start"]) for r in said]


@pytest.fixture
def home(tmp_path):
    h = Home(tmp_path)
    yield h
    h.store.close()


def test_when(home):
    home.do("people", "p", set={"name": "Ida"})
    home.event(remind=[15, 120], people=["p", "gone"], location="Hall")
    home.event("far", "2026-12-30T17:00", remind=[15, 1440 + 60])
    home.event("day", "2026-12-29", remind=[0, 960])  # from 09:00
    home.event("none", remind=[])
    assert home.due() == [
        ("2026-12-28T15:00", "e", "2026-12-28T17:00"),
        ("2026-12-28T16:45", "e", "2026-12-28T17:00"),
        ("2026-12-28T17:00", "day", "2026-12-29"),
        ("2026-12-29T09:00", "day", "2026-12-29"),
    ]
    r = home.reminders.upcoming()[1]
    assert (r["title"], r["people"], r["location"], r["minutes"]) == ("Football", ["p"], "Hall", 15)
    home.clock.advance(2 * 3600)
    assert ("2026-12-29T16:00", "far", "2026-12-30T17:00") in home.due()


def test_it_is_told_once_and_at_its_time(home):
    home.event(location="Hall")
    home.until("2026-12-28T16:44")
    assert home.told() == []
    home.until("2026-12-28T16:45")
    assert home.told() == [("Football", "17:00 · Hall")]
    home.until("2026-12-28T18:00")
    assert len(home.told()) == 1


def test_a_series_with_other_dates(home):
    home.event(rrule="FREQ=DAILY", start="2026-12-01T17:00")
    home.do("overrides", "e@2026-12-29", set={"cancelled": True})
    home.do("overrides", "e@2026-12-30", set={"start": "2026-12-30T12:00"})
    home.do("overrides", "e@2026-12-31", set={"remind": []})
    home.do("overrides", "e@2027-01-01", set={"remind": [60], "title": "Cup"})
    told = []
    for day in ("28", "29", "30", "31"):
        home.until(f"2026-12-{day}T23:00")
        told.append([m for _, m in home.told()])
    assert told == [["17:00"], ["17:00"], ["17:00", "12:00"], ["17:00", "12:00"]]
    home.until("2027-01-01T15:59")
    assert len(home.told()) == 2
    home.until("2027-01-01T16:01")
    assert home.told()[-1] == ("Cup", "17:00")


def test_only_one_date_has_one(home):
    home.event(rrule="FREQ=DAILY", start="2026-12-01T17:00", remind=[])
    home.do("overrides", "e@2026-12-29", set={"remind": [15]})
    home.until("2026-12-31T00:00")
    assert len(home.told()) == 1


# ---- the clocks change ----


@pytest.mark.parametrize("day, before", [("2027-03-28", "2027-03-27"), ("2027-10-31", "2027-10-30")])
def test_a_day_before_is_the_same_time_of_day(home, day, before):
    home.event("e", f"{day}T17:00", remind=[1440, 60])
    home.event("a", day, remind=[1440])
    home.event("early", f"{day}T04:00", remind=[180])  # three hours before, as they pass
    home.clock.t = at(f"{before}T08:00")
    due = home.due()
    assert (f"{before}T09:00", "a", day) in due and (f"{before}T17:00", "e", f"{day}T17:00") in due
    home.clock.t = at(f"{before}T18:00")
    due = {id_: when for when, id_, _ in home.due()}
    assert due["e"] == f"{day}T16:00"
    assert due["early"] == (f"{day}T00:00" if "-03-" in day else f"{day}T02:00")


def test_a_start_that_the_clocks_skip(home):
    home.event("e", "2027-03-28T02:30", remind=[0])
    home.clock.t = at("2027-03-28T01:00")
    assert home.due() == [("2027-03-28T03:30", "e", "2027-03-28T03:30")]


def test_every_day_is_told_over_a_change(home):
    home.clock.t = at("2027-03-26T12:00")
    home.event(rrule="FREQ=DAILY", start="2027-03-01T17:00")
    home.until("2027-03-30T12:00")
    assert len(home.told()) == 4


# ---- edits ----


def test_an_edit_just_before(home):
    home.event()
    home.until("2026-12-28T16:44")
    home.do("events", "e", set={"title": "Match"})
    home.until("2026-12-28T16:45")
    home.do("events", "e", set={"title": "Cup"})
    home.until("2026-12-28T17:30")
    assert home.told() == [("Match", "17:00")]


def test_moved_just_before_and_after(home):
    home.event()
    home.until("2026-12-28T16:44")
    home.do("events", "e", set={"start": "2026-12-28T18:00"})
    home.until("2026-12-28T17:46")
    assert home.told() == [("Football", "18:00")]
    home.do("events", "e", set={"start": "2026-12-28T19:00"})  # another time: people must know
    home.until("2026-12-28T17:47")
    home.do("events", "e", set={"start": "2026-12-28T18:00"})  # and back: they do know
    home.until("2026-12-28T20:00")
    assert home.told() == [("Football", "18:00")]


def test_moved_earlier_so_that_its_time_has_just_passed(home):
    home.event()
    home.until("2026-12-28T16:00")
    home.do("events", "e", set={"start": "2026-12-28T16:10"})
    home.until("2026-12-28T16:30")
    assert home.told() == [("Football", "16:10")]


def test_deleted_or_cancelled(home):
    home.event()
    home.event("s", rrule="FREQ=DAILY")
    home.until("2026-12-28T16:40")
    home.do("events", "e", delete=True)
    home.do("overrides", "s@2026-12-28", set={"cancelled": True})
    home.until("2026-12-28T18:00")
    assert home.told() == []


def test_divided_just_after(home):
    home.event(rrule="FREQ=DAILY")
    home.until("2026-12-28T16:46")
    home.do("events", "e", split="2026-12-28", to="f", set={"title": "Cup"})
    home.until("2026-12-28T18:00")
    assert len(home.told()) == 1
    home.until("2026-12-29T18:00")
    assert home.told()[1:] == [("Cup", "17:00")]


def test_two_for_the_same_moment(home):
    home.event(rrule="FREQ=DAILY", remind=[0, 1440])
    home.until("2026-12-28T17:10")
    assert sorted(home.told()) == [("Football", "17:00"), ("Football", "Tomorrow 17:00")]


# ---- a screen that is off, or full ----


def test_a_dark_screen_shows_it_when_it_wakes(home):
    home.event()
    wall = home.screens["wall"]
    wall.on = False
    home.until("2026-12-28T16:58")
    home.do("events", "e", set={"title": "Match"})
    home.until("2026-12-28T16:59")
    wall.on = True
    home.until("2026-12-28T17:30")
    assert home.told() == [("Match", "17:00")]


@pytest.mark.parametrize("why", ["late", "moved", "deleted"])
def test_not_when_it_is_no_longer_true(home, why):
    home.event()
    wall = home.screens["wall"]
    wall.on = False
    home.until("2026-12-28T16:50")
    if why == "moved":
        home.do("events", "e", set={"start": "2026-12-29T17:00"})
    if why == "deleted":
        home.do("events", "e", delete=True)
    home.until("2026-12-28T17:01" if why == "late" else "2026-12-28T16:51")
    assert wall.notes.waiting() == []
    wall.on = True
    home.until("2026-12-28T18:00")
    assert home.told() == []


def test_one_is_enough_when_several_are_late(home):
    home.event(remind=[20, 15, 1])
    home.until("2026-12-28T16:39")
    home.restart(away=7 * 60)
    home.until("2026-12-28T16:50")
    assert home.told() == [("Football", "17:00")]
    home.until("2026-12-28T17:30")
    assert len(home.told()) == 2


def test_a_dark_screen_keeps_only_the_last(home):
    home.event(remind=[60, 30, 15])
    home.event("other", title="Choir", remind=[20])
    wall = home.screens["wall"]
    wall.on = False
    home.until("2026-12-28T16:50")
    assert [n.title for n in wall.notes.waiting()] == ["Choir", "Football"]
    home.restart()
    wall = home.screens["wall"]
    assert not wall.notes.waiting()
    wall.on = True
    home.until("2026-12-28T17:30")
    assert sorted(t for t, _ in home.told()) == ["Football"]  # the other was more than ten minutes late by then


def test_a_full_queue(home):
    wall = home.screens["wall"]
    for i in range(5):
        wall.notes.post(f"n{i}", seconds=60)
    home.event()
    home.until("2026-12-28T16:44")
    for i in range(5):
        wall.notes.post(f"m{i}", seconds=60)
    home.until("2026-12-28T17:30")
    assert home.told().count(("Football", "17:00")) == 1


def test_each_frame_once(home):
    home.screen("kitchen")
    home.event()
    home.until("2026-12-28T16:46")
    home.screen("hall")  # switched on a moment later
    home.until("2026-12-28T17:30")
    assert [len(home.told(s)) for s in ("wall", "kitchen", "hall")] == [1, 1, 1]


# ---- restarts ----


@pytest.mark.parametrize("killed", [False, True])
def test_a_restart_repeats_nothing(home, killed):
    home.event()
    home.until("2026-12-28T16:46")
    home.restart(killed)
    home.until("2026-12-28T17:30")
    assert len(home.told()) == 1


def test_shown_a_moment_before_the_server_stops(home):
    home.event()
    home.until("2026-12-28T16:45")
    assert len(home.told()) == 1  # and no look since
    home.restart()
    home.until("2026-12-28T17:30")
    assert len(home.told()) == 1


@pytest.mark.parametrize("killed", [False, True])
def test_a_restart_while_it_waits(home, killed):
    home.event()
    home.screens["wall"].on = False
    home.until("2026-12-28T16:46")
    home.restart(killed)
    home.screens["wall"].on = True
    home.until("2026-12-28T17:30")
    assert len(home.told()) == 1


@pytest.mark.parametrize("minutes, told", [(5, 1), (12, 0)])
def test_away_when_it_was_due(home, minutes, told):
    home.event(remind=[60])
    home.until("2026-12-28T15:59")
    home.restart(away=(minutes + 1) * 60)
    home.until("2026-12-28T17:30")
    assert len(home.told()) == told


# ---- the thread, HTTP and the frames ----


def test_the_thread_wakes_for_an_edit(tmp_path):
    home = Home(tmp_path)
    wall = home.screens["wall"]
    home.reminders.start()
    try:
        time.sleep(0.05)
        home.event(start="2026-12-28T15:05", remind=[5])
        end = time.monotonic() + 5
        while not wall.notes.waiting() and time.monotonic() < end:
            time.sleep(0.02)
        assert [n.title for n in wall.notes.waiting()] == ["Football"]
    finally:
        home.reminders.stop()
        home.store.close()


def test_one_on_the_screen_goes_with_its_event(tmp_path):
    home = Home(tmp_path)
    wall = home.screens["wall"]
    for key, change in (("gone", {"delete": True}), ("moved", {"set": {"start": "2026-12-28T20:00"}}), ("same", None)):
        home.event(key)
        home.clock.t = at("2026-12-28T16:45")
        home.reminders.step()
        wall.look()
        home.clock.advance(20)
        home.reminders.step()
        assert wall.notes.showing()
        if change:
            home.do("events", key, **change)
        home.reminders.step()
        assert bool(wall.notes.showing()) == (change is None), key
    home.store.close()


def test_over_http(tmp_path):
    house = WebHouse(tmp_path)
    wall = house.client()
    wall.post("/api/family/setup", json=SETUP)
    ops(wall, {"coll": "events", "key": "e", "set": {"title": "A", "start": "2026-12-28T17:00", "remind": [15]}})
    (r,) = wall.get("/api/family/reminders").json()["reminders"]
    assert (r["at"], r["id"], r["title"]) == (at("2026-12-28T16:45"), "e", "A")
    assert (r["start"], r["people"]) == ("2026-12-28T17:00", [])
    assert house.client().get("/api/family/reminders").status_code == 401
    house.family.stop()


def test_on_the_frames_that_show_pictures(tmp_path):
    clock = Clock(at("2026-12-28T16:45"))
    app = serve(make_config(tmp_path, notify_key="k", family_open=True), clock)
    with TestClient(app, base_url="http://192.168.1.13:8090") as client:
        app.state.fill("Trip/land1.jpg")
        for name, shows in (("photos", "photos"), ("both", "both"), ("cal", "calendar"), ("quiet", "photos")):
            ask(client, name)
            settings(client, name, shows=shows)
        settings(client, "quiet", notifications=False)
        assert client.post("/api/family/setup", json=SETUP | {"lang": "nb"}).status_code == 200
        for name in ("photos", "both", "cal", "quiet"):
            settings(client, name, reminders=True)
        ask(client, "off")
        event = {"title": "Football", "start": "2026-12-28T17:00", "remind": [15], "location": "Hall"}
        ops(client, {"coll": "events", "key": "e", "set": event})
        app.state.family.reminders.step()
        for name, there in (("photos", True), ("both", True), ("cal", False), ("quiet", False), ("off", False)):
            note = ask(client, name, notes=1).get("notification")
            assert (note is not None) == there, name
            assert not note or (note["title"], note["message"]) == ("Football", "17:00 · Hall")
