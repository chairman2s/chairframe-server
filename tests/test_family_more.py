"""The second round of the family calendar (docs/family-more.md): fields, what /view has, searching."""

import random
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_family_sync import House as Linked

from chairframe.family import api, chores, recur, weather
from chairframe.family.store import Store
from chairframe.family.view import View

NOW = 1_798_466_400.0  # Monday 2026-12-28 15:00 in Oslo
DAY = 86_400


class House:
    def __init__(self, path):
        self.path, self.now = path, NOW
        self.store = Store(path / "family.sqlite3", clock=lambda: self.now, durable=False)
        self.view = View(self.store, lambda: self.now)

    def try_(self, coll, key, **values):
        (out,) = self.store.apply("wall", [{"coll": coll, "key": key, "set": values}])
        return out

    def edit(self, coll, key, **values):
        out = self.try_(coll, key, **values)
        assert "error" not in out, out

    def delete(self, coll, key):
        self.store.apply("wall", [{"coll": coll, "key": key, "delete": True}])

    def shown(self, first="2026-12-28", last="2027-01-04"):
        return self.view.read(date.fromisoformat(first), date.fromisoformat(last))


@pytest.fixture
def house(tmp_path):
    h = House(tmp_path)
    h.edit("settings", "family", tz="Europe/Oslo")
    for key, name in (("ida", "Ida"), ("bo", "Bo"), ("cy", "Cy")):
        h.edit("people", key, name=name)
    yield h
    h.store.close()


# ---- fields ----

EVENT = {"title": "x", "start": "2027-01-01T10:00"}


@pytest.mark.parametrize(
    ("coll", "values", "field", "kept"),
    [
        ("people", {"name": "I", "birthday": "2016-02-29"}, "birthday", "2016-02-29"),
        ("people", {"name": "I", "birthday": "--02-29"}, "birthday", "--02-29"),
        ("events", EVENT | {"remind": [60, 0, 60, 1440.0]}, "remind", [0, 60, 1440]),
        ("chores", {"title": "x", "turns": ["ida", "bo", "ida"]}, "turns", ["ida", "bo"]),
        ("recipes", {"title": "x", "ingredients": ["salt", "salt"]}, "ingredients", ["salt", "salt"]),
        ("recipes", {"title": "x", "link": ""}, "link", ""),
        ("feeds", {"url": " webcal://x.example/a?b=c "}, "url", "https://x.example/a?b=c"),
        ("feeds", {"url": "http://192.168.1.5:5232/a"}, "url", "http://192.168.1.5:5232/a"),
    ],
)
def test_taken(house, coll, values, field, kept):
    house.edit(coll, "k", **values)
    assert house.store.get(coll, "k")[field] == kept


@pytest.mark.parametrize(
    ("coll", "values"),
    [
        ("people", {"name": "I", "birthday": "--02-30"}),
        ("people", {"name": "I", "birthday": "2015-02-29"}),
        ("people", {"name": "I", "birthday": "02-28"}),
        ("events", EVENT | {"remind": [1, 2, 3, 4, 5, 6]}),
        ("events", EVENT | {"remind": [-1]}),
        ("events", EVENT | {"remind": [40_321]}),
        ("events", EVENT | {"remind": 10}),
        ("events", EVENT | {"countdown": 1}),
        ("chores", {"title": "x", "every": 0}),
        ("chores", {"title": "x", "every": 9}),
        ("chores", {"title": "x", "part": "night"}),
        ("recipes", {"ingredients": []}),
        ("recipes", {"title": "x", "link": "javascript:alert(1)"}),
        ("items", {"list": "l", "text": "x", "due": "tomorrow"}),
        ("messages", {"text": "x" * 281}),
        ("messages", {"person": "ida"}),
        ("feeds", {"name": "x"}),
        ("feeds", {"url": "file:///etc/passwd"}),
        ("feeds", {"url": "https:///nothing"}),
        ("feeds", {"url": "https://x.example:99999/"}),
        ("feeds", {"url": "https://x.example/a b"}),
    ],
)
def test_refused(house, coll, values):
    assert "error" in house.try_(coll, "k", **values)
    assert house.store.get(coll, "k") is None


def test_settings(house):
    house.edit(
        "settings", "family", holidays="NO", dark="on", place={"name": "Bergen", "lat": 60.39299, "lon": 5.3, "x": 1}
    )
    s = house.shown()["settings"]
    assert (s["holidays"], s["dark"], s["place"]) == ("NO", "on", {"name": "Bergen", "lat": 60.39, "lon": 5.3})
    bad = [{"holidays": "XX"}, {"dark": True}, {"place": {"name": "x"}}, {"place": {"name": "x", "lat": 91, "lon": 0}}]
    assert all("error" in house.try_("settings", "family", **b) for b in bad)
    house.edit("settings", "family", place=None)
    assert house.shown()["settings"]["place"] is None


def test_a_record_from_before(tmp_path):
    """What an older server wrote, opened by this one: nothing is missing in the view, and nothing is written."""
    h = House(tmp_path)
    h.edit("people", "ida", name="Ida")
    h.edit("events", "e", title="Football", start="2026-12-29T17:00", people=["ida"])
    h.edit("chores", "c", title="Cat", person="ida")
    h.edit("lists", "l", title="Groceries")
    h.edit("items", "i", list="l", text="Milk")
    h.edit("meals", "2026-12-28", title="Soup")
    rev = h.store.rev
    h.store.close()
    h = House(tmp_path)
    v = h.shown()
    assert h.store.rev == rev
    assert (v["days"], v["countdowns"], v["recipes"], v["messages"], v["feeds"]) == ({}, [], [], [], [])
    assert (v["events"][0]["remind"], v["events"][0]["countdown"], v["events"][0]["feed"]) == ([], False, "")
    assert v["people"][0]["birthday"] == "" and v["meals"]["2026-12-28"]["recipe"] == ""
    c, i = v["chores"][0], v["lists"][0]["items"][0]
    assert (c["every"], c["turns"], c["part"], set(c["who"].values()), len(c["who"])) == (1, [], "", {"ida"}, 7)
    assert (i["person"], i["due"], i["shelf"]) == ("", "", "")
    h.store.close()


# ---- days ----


def test_days(house):
    house.edit("settings", "family", holidays="NO", lang="nb")
    house.edit("people", "ida", birthday="2016-01-01")
    house.edit("people", "bo", birthday="--12-31")
    house.edit("people", "cy", birthday="2027-01-02")
    assert house.shown()["days"] == {
        "2026-12-31": {"birthdays": [{"person": "bo", "name": "Bo", "age": None}]},
        "2027-01-01": {"holiday": ["1. nyttårsdag"], "birthdays": [{"person": "ida", "name": "Ida", "age": 11}]},
        "2027-01-02": {"birthdays": [{"person": "cy", "name": "Cy", "age": 0}]},
    }
    assert "2025-12-31" in house.shown("2025-12-31", "2026-01-02")["days"]
    assert "2026-01-02" not in house.shown("2026-01-01", "2026-01-04")["days"]  # not before being born


def test_born_on_the_29th_of_february(house):
    house.edit("people", "ida", birthday="2016-02-29")
    assert list(house.shown("2027-02-25", "2027-03-05")["days"]) == ["2027-02-28"]
    assert list(house.shown("2028-02-25", "2028-03-05")["days"]) == ["2028-02-29"]


# ---- countdowns ----


def test_countdowns(house):
    house.edit("events", "past", title="Past", start="2026-12-27", countdown=True)
    house.edit("events", "today", title="Today", start="2026-12-28T08:00", countdown=True)
    house.edit("events", "far", title="Summer", start="2027-06-20", countdown=True, people=["ida", "gone"])
    house.edit("events", "no", title="Not", start="2026-12-30")
    yearly = {"start": "2020-03-01", "rrule": "FREQ=YEARLY", "countdown": True}
    house.edit("events", "year", title="Yearly", **yearly)
    house.edit("events", "over", title="Over", start="2020-03-01", rrule="FREQ=YEARLY;COUNT=3", countdown=True)
    got = house.shown("2027-03-01", "2027-03-02")["countdowns"]  # whatever is shown
    assert [(c["title"], c["date"], c["days"]) for c in got] == [
        ("Today", "2026-12-28", 0),
        ("Yearly", "2027-03-01", 63),
        ("Summer", "2027-06-20", 174),
    ]
    assert got[2] == {"event": "far", "title": "Summer", "date": "2027-06-20", "days": 174, "people": ["ida"]}
    house.now += DAY
    assert [c["days"] for c in house.shown()["countdowns"]] == [62, 173]
    house.edit("overrides", "year@2027-03-01", cancelled=True)
    assert house.shown()["countdowns"][1]["date"] == "2028-03-01"
    for i in range(6):
        house.edit("events", f"m{i}", title="m", start="2027-01-10", countdown=True)
    assert len(house.shown()["countdowns"]) == 5


def test_a_countdown_to_one_date_of_a_series(house):
    house.edit("events", "e", title="Match", start="2026-12-29T10:00", rrule="FREQ=WEEKLY")
    house.edit("overrides", "e@2027-01-12", countdown=True, title="Final", start="2027-01-13T10:00")
    (c,) = house.shown()["countdowns"]
    assert (c["title"], c["date"]) == ("Final", "2027-01-13")
    house.edit("events", "e", countdown=True)
    house.edit("overrides", "e@2026-12-29", countdown=False)
    assert house.shown()["countdowns"][0]["date"] == "2027-01-05"


def test_reminders_of_one_date(house):
    house.edit("events", "e", title="Match", start="2026-12-28T10:00", rrule="FREQ=DAILY", remind=[10])
    house.edit("overrides", "e@2026-12-29", remind=[60])
    house.edit("overrides", "e@2026-12-30", remind=[])
    assert [e["remind"] for e in house.shown()["events"]][:4] == [[10], [60], [], [10]]


def test_near_against_every_date():
    """The next occurrence, else the last, found by looking at all of them."""
    rng = random.Random(5)
    rules = ["FREQ=DAILY;INTERVAL=3;COUNT=20", "FREQ=WEEKLY;BYDAY=MO,TH;UNTIL=20270801", "FREQ=MONTHLY;COUNT=9"]
    for _ in range(60):
        fields = {"start": "2027-01-04", "end": "2027-01-06", "all_day": True, "tz": "", "rrule": rng.choice(rules)}
        days = recur.dates(fields, date(2027, 1, 1), date(2030, 1, 1))
        overrides = {}
        for d in rng.sample(days, 5):
            to = date.fromordinal(d.toordinal() + rng.randint(-40, 40)).isoformat()
            overrides[d.isoformat()] = rng.choice([{"cancelled": True}, {"start": to, "end": to}])
        e = recur.Expanded(fields, overrides, "Europe/Oslo")
        starts = sorted(occ.start.date() for d in days if (occ := e.on(d)))
        for _ in range(10):
            day = date.fromordinal(date(2026, 11, 1).toordinal() + rng.randrange(700))
            want = next((s for s in starts if s >= day), starts[-1])
            assert e.near(day).start.date() == want, (fields, overrides, day)


# ---- chores ----


def who(first="2026-12-28", last="2027-01-25", week_start=0, **chore):
    return chores.who(chore, date.fromisoformat(first), date.fromisoformat(last), {"ida", "bo"}, week_start)


def test_turns_of_a_week_each():
    got = who(days=[0, 3], turns=["ida", "bo"], **{"from": "2026-12-30"})
    assert got == {  # from a Wednesday: its week is the first, though the Monday is before it
        "2026-12-31": "ida",
        "2027-01-04": "bo",
        "2027-01-07": "bo",
        "2027-01-11": "ida",
        "2027-01-14": "ida",
        "2027-01-18": "bo",
        "2027-01-21": "bo",
    }


def test_every_other_week_and_turns():
    got = who(days=[0], every=2, turns=["ida", "bo"], last="2027-02-15", **{"from": "2026-12-28"})
    assert got == {"2026-12-28": "ida", "2027-01-11": "bo", "2027-01-25": "ida", "2027-02-08": "bo"}


def test_who_else():
    assert who(days=[1], person="bo", until="2027-01-05") == {"2026-12-29": "bo", "2027-01-05": "bo"}
    assert set(who(person="gone").values()) == {""} and set(who(turns=["gone"], person="bo").values()) == {""}
    assert set(who(turns=["gone", "bo"]).values()) == {"bo"}
    assert who(days=[0], **{"from": "2028-01-01"}) == {}
    # Whatever week one asks for, the answer is the same.
    rule = {"every": 3, "turns": ["ida", "bo"], "days": [0, 6]}
    whole = who(last="2027-06-28", **rule)
    parts = {}
    for i in range(0, 182, 7):
        a, b = (date.fromordinal(date(2026, 12, 28).toordinal() + n).isoformat() for n in (i, i + 7))
        parts |= who(a, b, **rule)
    assert whole == parts and len(whole) in range(16, 21)


def test_weeks_that_begin_on_sunday():
    sundays = {"turns": ["ida", "bo"], "days": [6, 0], "from": "2026-12-28", "last": "2027-01-05"}
    assert list(who(**sundays).values()) == ["ida", "ida", "bo"]
    assert list(who(week_start=6, **sundays).values()) == ["ida", "bo", "bo"]


def test_done_goes_to_the_one_whose_turn_it_was(house):
    house.edit("chores", "c", title="Cat", turns=["ida", "bo"], stars=2, person="cy", **{"from": "2026-12-28"})
    house.edit("done", "c@2027-01-04")
    assert house.store.get("done", "c@2027-01-04")["person"] == "bo"
    assert {p["key"]: p["stars"] for p in house.shown()["people"]} == {"ida": 0, "bo": 2, "cy": 0}
    (c,) = house.shown()["chores"]
    assert set(c["who"].values()) == {"ida"} and c["turns"] == ["ida", "bo"]


# ---- the rest of the view ----


def test_messages(house):
    house.edit("messages", "a", text="Key under the mat", person="ida")
    house.now += 60
    house.edit("messages", "b", text="Only today", until="2026-12-28", person="gone")
    got = house.shown()["messages"]
    assert [(m["key"], m["person"], m["until"]) for m in got] == [("b", "", "2026-12-28"), ("a", "ida", "2027-01-04")]
    house.now = NOW + 7 * DAY
    assert [m["key"] for m in house.shown()["messages"]] == ["a"]
    house.now += DAY
    assert house.shown()["messages"] == []


def test_a_dinner_from_a_recipe(house):
    house.edit("recipes", "r", title="Pancakes", ingredients=["milk"])
    house.edit("meals", "2026-12-28", title="Pancakes", recipe="r")
    v = house.shown()
    assert v["recipes"] == [{"key": "r", "title": "Pancakes"}] and v["meals"]["2026-12-28"]["recipe"] == "r"
    house.delete("recipes", "r")
    v = house.shown()
    assert v["recipes"] == [] and v["meals"]["2026-12-28"]["recipe"] == ""


# ---- searching ----


def test_search(house):
    house.edit("events", "e", title="Swimming", location="The Pool", start="2026-01-05T10:00", rrule="FREQ=WEEKLY")
    house.edit("events", "old", title="Pool party", start="2026-05-01", rrule="FREQ=DAILY;COUNT=3")
    house.edit("events", "one", title="Dentist", notes="ask about the pool", start="2027-02-01T10:00")
    house.edit("overrides", "e@2027-01-11", title="Gala")
    house.edit("recipes", "r", title="Fish soup", ingredients=["Salmon"])
    house.edit("lists", "l", title="Groceries")
    house.edit("items", "i1", list="l", text="Salmon", done=True)
    house.edit("items", "i2", list="l", text="Smoked salmon")
    got = house.view.search("POOL")
    assert [e["id"] for e in got["events"]] == ["e@2026-12-28", "one", "old@2026-05-03"]
    assert [e["id"] for e in house.view.search("pool swim")["events"]] == ["e@2026-12-28"]
    assert [e["id"] for e in house.view.search("gala pool")["events"]] == ["e@2027-01-11"]
    got = house.view.search("salmon")
    assert got["recipes"] == [{"key": "r", "title": "Fish soup"}]
    assert got["items"][0] == {"key": "i2", "list": "l", "title": "Groceries", "text": "Smoked salmon", "done": False}
    assert [i["key"] for i in got["items"]] == ["i2", "i1"]
    assert house.view.search("  ") == house.view.search("nothing") == {"events": [], "recipes": [], "items": []}


def test_letters_with_marks_only_as_a_last_resort(house):
    house.edit("lists", "l", title="x")
    house.edit("items", "a", list="l", text="Pålegg")
    house.edit("items", "b", list="l", text="Rømme")
    find = lambda q: [i["key"] for i in house.view.search(q)["items"]]  # noqa: E731
    assert (find("palegg"), find("pålegg"), find("romme"), find("pa\u030alegg")) == (["a"], ["a"], ["b"], ["a"])
    house.edit("items", "c", list="l", text="Palegg")
    assert (find("palegg"), find("pålegg")) == (["c"], ["a"])


# ---- over HTTP ----


@pytest.fixture
def web(tmp_path):
    family = api.Family(tmp_path, clock=lambda: NOW, durable=False)
    app = FastAPI()
    app.include_router(family.router)
    client = TestClient(app, base_url="http://192.168.1.13:8090")
    yield client
    family.stop()


def test_requests(web, monkeypatch):
    for path in ("recipes/r", "search?q=x", "places?q=oslo"):
        assert web.get(f"/api/family/{path}").status_code == 401, path
    setup = {"name": "H", "tz": "Europe/Oslo", "lang": "nb", "people": [{"name": "Ida"}]}
    assert web.post("/api/family/setup", json=setup).status_code == 200
    op = {"id": "o1", "coll": "recipes", "key": "r", "set": {"title": "Pancakes", "servings": 4}}
    web.post("/api/family/ops", json={"client": "c", "ops": [op]})
    assert web.get("/api/family/recipes/r").json() == {
        "key": "r",
        "title": "Pancakes",
        "servings": 4,
        "ingredients": [],
        "steps": "",
        "link": "",
    }
    assert web.get("/api/family/recipes/none").status_code == 404
    assert web.get("/api/family/search?q=pan").json()["recipes"] == [{"key": "r", "title": "Pancakes"}]
    asked = []

    def places(q, lang):
        asked.append((q, lang))
        if q == "away":
            raise weather.NoAnswer
        return []

    monkeypatch.setattr(weather, "places", places)
    assert web.get("/api/family/places?q=oslo").json() == {"places": []}
    assert web.get("/api/family/places?q=away").status_code == 503
    assert web.get("/api/family/places?q=o").status_code == 200
    assert asked == [("oslo", "nb"), ("away", "nb")]


def test_the_thread_reads_a_new_feed_at_once_and_stops(tmp_path, monkeypatch):
    from chairframe.family import feeds

    text = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Trip\nDTSTART:20261229T100000\nEND:VEVENT\nEND:VCALENDAR"
    monkeypatch.setattr(feeds, "get", lambda url, etag, modified: feeds.Got(text))
    family = api.Family(tmp_path, clock=lambda: NOW, durable=False)
    family.start()
    try:
        family.store.apply("w", [{"coll": "feeds", "key": "f", "set": {"url": "https://x.example/a"}}])
        rev = family.store.rev
        family.store.wait(rev, 5)
        v = family.view.read(date(2026, 12, 28), date(2027, 1, 4))
        assert [e["title"] for e in v["events"]] == ["Trip"] and v["rev"] > rev
    finally:
        family.stop()
    assert not any(t.is_alive() for t in family.outside._threads)


# ---- and the linked calendars ----


def test_reminders_and_countdowns_stay_here(tmp_path):
    """They cause no write to a linked calendar, and no change there takes them away."""
    house = Linked(tmp_path)
    dav, _ = house.link()
    house.football(remind=[30], countdown=True)
    house.edit("events", "one", title="Trip", start="2027-02-01", remind=[1440])
    house.same()
    writes = dav.writes
    assert writes and "remind" not in str(dav.series()) and "VALARM" not in str(vars(dav))

    house.edit("events", "e1", remind=[60, 10])
    house.edit("events", "one", countdown=True)
    house.edit("overrides", "e1@2027-01-12", remind=[5], countdown=False)
    house.same()
    assert dav.writes == writes

    def there(s):
        s.title, s.location = "Football 2", "Hall"
        s.overrides["2027-01-12"] = {"title": "Final"}

    (href,) = [h for h, s in dav.series().items() if s.rrule]
    dav.edit(href, there)
    house.same()
    e, own = house.store.get("events", "e1"), house.store.get("overrides", "e1@2027-01-12")
    assert (e["title"], e["remind"], e["countdown"]) == ("Football 2", [10, 60], True)
    assert (own["title"], own["remind"], own["countdown"]) == ("Final", [5], False)
    one = house.store.get("events", "one")
    assert (one["remind"], one["countdown"]) == ([1440], True)
    assert dav.writes == writes


def test_a_reminder_of_one_date_when_the_rest_of_it_is_taken_back(tmp_path):
    house = Linked(tmp_path)
    dav, _ = house.link()
    house.football()
    house.edit("overrides", "e1@2027-01-12", title="Final", remind=[5])
    house.same()
    (href,) = dav.events()
    dav.edit(href, lambda s: s.overrides.pop("2027-01-12"))
    house.same()
    own = house.store.get("overrides", "e1@2027-01-12")
    assert own and own["remind"] == [5] and "title" not in own
