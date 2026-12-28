"""What is written into something that is not there any more is shown, or refused; never neither (docs/family.md)."""

from datetime import date

import pytest
from test_family_api import NOW

from chairframe.family.store import Store
from chairframe.family.view import View


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "f.sqlite3", clock=lambda: NOW, durable=False)
    do(s, "settings", "family", set={"tz": "Europe/Oslo", "lang": "nb"})
    do(s, "people", "p", set={"name": "Ida"})
    yield s
    s.close()


def do(s, coll, key, client="wall", **op):
    return s.apply(client, [{"coll": coll, "key": key} | op], tz="Europe/Oslo")[0]


def seen(s):
    return View(s, lambda: NOW).read(date(2026, 12, 28), date(2027, 1, 11))


def lists(s):
    return {v["title"]: [i["text"] for i in v["items"]] for v in seen(s)["lists"]}


def code(answer):
    return answer.get("code"), answer.get("code_args")


def test_items(store):
    for n, text in enumerate(("Pegs", "Rope")):
        assert "error" not in do(store, "items", f"i{n}", client="phone", set={"list": "trip", "text": text})
    assert lists(store) == {"Liste": ["Pegs", "Rope"]}
    base = store.rev
    do(store, "lists", "trip", delete=True, base=base)
    do(store, "items", "i2", client="phone", base=base, set={"list": "trip", "text": "Tent"})
    assert lists(store) == {"Liste": ["Pegs", "Rope", "Tent"]}
    do(store, "lists", "trip", delete=True, base=store.rev)
    do(store, "items", "i3", set={"list": "trip", "text": "Map"}, base=store.rev)  # who knew that it was gone
    assert lists(store) == {"Liste": ["Map"]}


def test_items_that_were_taken_without_a_list(store):
    with store.work("old") as work:
        work.write("items", "x", {"list": "lost", "text": "Pegs"})
    assert lists(store) == {}
    store.mend()
    assert lists(store) == {"Liste": ["Pegs"]}
    rev = store.rev
    store.mend()
    assert store.rev == rev


def test_dates_of_an_event(store):
    assert code(do(store, "overrides", "e@2026-12-29", set={"title": "A"})) == ("gone", {"field": "key"})
    rev = store.rev
    assert "error" not in do(store, "overrides", "e@2026-12-29", set={"cancelled": True}) and store.rev == rev
    do(store, "events", "e", set={"title": "E", "start": "2026-12-29T10:00", "rrule": "FREQ=WEEKLY;COUNT=2"})
    assert code(do(store, "overrides", "e@2026-12-30", set={"title": "A"})) == ("no_date", {"field": "key"})
    for client in ("wall", "phone"):  # also by one who knew
        do(store, "events", "e", delete=True, base=store.rev)
        assert "error" not in do(store, "overrides", "e@2026-12-29", client, set={"title": client}, base=store.rev)
        assert client in [e["title"] for e in seen(store)["events"]]
    do(store, "overrides", "e@2026-12-29", set={"cancelled": True}, base=store.rev)
    do(store, "overrides", "e@2026-12-29", set={"title": "After all"})
    assert "After all" in [e["title"] for e in seen(store)["events"]]
    do(store, "events", "one", set={"title": "One", "start": "2026-12-29"})
    assert code(do(store, "overrides", "one@2026-12-29", set={"title": "A"}))[0] == "no_date"


def test_the_sync_brings_nothing_back(store):
    do(store, "events", "e", "sync:a", set={"title": "E", "start": "2026-12-29T10:00", "rrule": "FREQ=WEEKLY;COUNT=2"})
    assert "error" not in do(store, "overrides", "e@2026-12-30", "sync:a", set={"title": "A"})
    do(store, "events", "e", "sync:a", delete=True, base=store.rev)
    assert "error" not in do(store, "overrides", "e@2026-12-29", "sync:a", set={"title": "A"}, base=store.rev)
    assert seen(store)["events"] == []


def test_chores_rewards_and_dinners(store):
    day = "@2026-12-28"
    assert code(do(store, "done", "c" + day, set={"person": "p"})) == ("gone", {"field": "key"})
    do(store, "chores", "c", set={"title": "Cat", "stars": 3})
    do(store, "chores", "c", delete=True)
    assert code(do(store, "done", "c" + day, set={}))[0] == "gone"  # nobody's stars
    assert "error" not in do(store, "done", "c" + day, set={"person": "p"})
    assert seen(store)["people"][0]["stars"] == 3
    assert code(do(store, "spent", "s", set={"reward": "r", "person": "p"})) == ("gone", {"field": "reward"})
    do(store, "spent", "s", set={"reward": "r", "person": "p", "title": "Film", "cost": 2})
    assert seen(store)["people"][0]["stars"] == 1
    assert code(do(store, "meals", "2026-12-28", set={"recipe": "x"})) == ("gone", {"field": "recipe"})
    do(store, "meals", "2026-12-28", set={"recipe": "x", "title": "Soup"})
    assert seen(store)["meals"]["2026-12-28"]["title"] == "Soup"
