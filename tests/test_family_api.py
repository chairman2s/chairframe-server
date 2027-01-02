import json
import random
import re
import threading
import time
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chairframe.config import Config
from chairframe.family import api, ocr
from chairframe.family.store import Store
from chairframe.family.view import View

NOW = 1_798_466_400.0  # Monday 2026-12-28 15:00 in Oslo
SETUP = {
    "name": "Hansen",
    "tz": "Europe/Oslo",
    "lang": "nb",
    "week_start": 0,
    "people": [{"name": "Ida", "color": "#d6336c", "child": False}, {"name": "Bo", "color": "#1971c2", "child": True}],
    "device": "wall",
}
WEEK = "/api/family/view?from=2026-12-28&to=2027-01-04"


class House:
    def __init__(self, tmp_path, **more):
        self.now = NOW
        self.family = api.Family(tmp_path, clock=lambda: self.now, durable=False, **more)
        self.app = FastAPI()
        self.app.include_router(self.family.router)

    def client(self, **more):
        return TestClient(self.app, base_url="http://192.168.1.13:8090", follow_redirects=False, **more)


@pytest.fixture
def make(tmp_path):
    made = []

    def f(**more):
        made.append(House(tmp_path / str(len(made)), **more))
        return made[-1]

    yield f
    for h in made:
        h.family.stop()


@pytest.fixture
def house(make):
    return make()


@pytest.fixture
def wall(house):
    c = house.client()
    assert c.post("/api/family/setup", json=SETUP).status_code == 200
    return c


def ops(client, *todo):
    todo = [{"id": f"o{random.random()}".replace("0.", "")} | op for op in todo]
    r = client.post("/api/family/ops", json={"client": "wall", "ops": todo})
    assert r.status_code == 200, r.text
    assert not [a for a in r.json()["results"] if "error" in a], r.text
    return r.json()


def test_the_first_start(house):
    c = house.client()
    hello = c.get("/api/family/hello").json()
    assert (hello["set_up"], hello["known"]) == (False, False)
    r = c.post("/api/family/setup", json=SETUP)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    hello = c.get("/api/family/hello").json()
    assert (hello["set_up"], hello["known"], hello["today"], hello["week_start"]) == (True, True, "2026-12-28", 0)
    v = c.get(WEEK).json()
    assert [(p["name"], p["child"], p["stars"]) for p in v["people"]] == [("Ida", False, 0), ("Bo", True, 0)]
    assert [x["title"] for x in v["lists"]] == ["Handleliste"]
    more = {"holidays": "", "place": None, "dark": "auto"}
    assert v["settings"] == {"name": "Hansen", "tz": "Europe/Oslo", "lang": "nb", "week_start": 0} | more
    assert (v["now"], v["today"]) == ("2026-12-28T15:00", "2026-12-28")
    assert house.client().post("/api/family/setup", json=SETUP | {"name": "Thief"}).status_code == 409


def test_a_setup_whose_answer_got_lost(house, wall):
    again = house.client()
    assert again.post("/api/family/setup", json=SETUP).status_code == 200
    assert len(again.get(WEEK).json()["people"]) == 2
    house.now += 700
    assert house.client().post("/api/family/setup", json=SETUP).status_code == 409


@pytest.mark.parametrize(
    "bad", [{"people": []}, {"people": [{"name": " "}]}, {"people": [{"name": "Ida", "color": "red"}]}, {"people": 5}]
)
def test_a_bad_setup_sets_nothing_up(house, bad):
    c = house.client()
    assert c.post("/api/family/setup", json=SETUP | bad).status_code == 422
    assert c.get("/api/family/hello").json()["set_up"] is False
    assert c.post("/api/family/setup", json=SETUP | {"tz": "Nowhere/At_All"}).status_code == 200


def test_closed_to_strangers(house, wall):
    c = house.client()
    c.cookies.set("chairframe_family", "guess")
    for method, path in [
        ("GET", WEEK),
        ("GET", "/api/family/rev"),
        ("POST", "/api/family/ops"),
        ("POST", "/api/family/join"),
        ("GET", "/api/family/join.svg"),
        ("POST", "/api/family/let-in"),
        ("GET", "/api/family/devices"),
        ("DELETE", "/api/family/devices/x"),
        ("POST", "/api/family/notes"),
    ]:
        assert c.request(method, path, json={} if method == "POST" else None).status_code == 401, path


def addresses(router):
    for route in router.routes:
        if inner := getattr(route, "original_router", None):  # included: FastAPI keeps it whole
            yield from addresses(inner)
        else:
            yield from ((method, route.path) for method in route.methods)


def test_every_address_is_guarded(house, wall):
    """Also those that others add."""
    free = {"/api/family/hello", "/api/family/setup", "/api/family/ask", "/api/family/ask/{code}"}
    free |= {"/family", "/family/join/{code}", "/family/static/{name:path}"}
    found = set(addresses(house.family.router))
    assert ("GET", "/api/family/view") in found and len(found) > 15
    for method, path in found:
        if path not in free:
            r = house.client().request(method, re.sub(r"\{.*?\}", "x", path), json={} if method != "GET" else None)
            assert r.status_code == 401, (method, path)


def test_a_phone_joins(house, wall):
    r = wall.post("/api/family/join", json={"host": "192.168.1.13:8090"}).json()
    assert r["url"].startswith("http://192.168.1.13:8090/family/join/") and r["qr"].startswith("data:image/svg+xml")
    assert wall.post("/api/family/join").json()["url"] == r["url"]
    assert wall.get("/api/family/join.svg").text.startswith("<?xml")
    phone = house.client(headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X)"})
    path = r["url"].removeprefix("http://192.168.1.13:8090")
    r = phone.get(path)
    assert (r.status_code, r.headers["location"]) == (303, "/family")
    assert phone.get(WEEK).status_code == 200
    phone.get(path)  # once more: the same phone
    found = phone.get("/api/family/devices").json()["devices"]
    assert [(d["name"], d["me"]) for d in found] == [("wall", False), ("iPhone", True)]
    house.now += 601
    late = house.client()
    r = late.get(path)
    assert r.status_code == 404 and "too old" in r.text and "set-cookie" not in r.headers
    # and out again
    assert wall.delete(f"/api/family/devices/{found[1]['id']}").status_code == 200
    assert phone.get(WEEK).status_code == 401
    assert wall.delete(f"/api/family/devices/{found[0]['id']}").status_code == 409  # nobody could get in


def test_guessing_codes(house, wall):
    c = house.client()
    codes = [c.get(f"/family/join/AAAAAAAA{i:02}").status_code for i in range(25)]
    assert codes == [404] * 20 + [429] * 5
    path = wall.post("/api/family/join").json()["url"].partition(":8090")[2]
    assert c.get(path).status_code == 429
    house.now += 601
    path = wall.post("/api/family/join").json()["url"].partition(":8090")[2]
    assert c.get(path).status_code == 303


def test_strangers_guessing_do_not_stop_the_family(house, wall):
    code = house.client().post("/api/family/ask", json={"name": "TV"}).json()["ask"]
    for n in range(25):
        c = house.client(client=(f"10.0.0.{n + 1}", 1))
        assert [c.get("/family/join/AAAAAAAAAA").status_code for _ in range(20)] == [404] * 20
    assert house.client(client=("10.0.1.1", 1)).get("/family/join/AAAAAAAAAA").status_code == 429
    assert wall.post("/api/family/let-in", json={"code": code}).status_code == 200


def test_the_stars_a_tick_gave_are_told(wall):
    ops(wall, {"coll": "chores", "key": "cat", "set": {"title": "Cat", "stars": 2}})
    ops(wall, {"coll": "done", "key": "cat@2026-12-28", "set": {"person": "", "stars": 2}})
    assert wall.get(WEEK).json()["chores"][0]["gave"] == {}
    ops(wall, {"coll": "chores", "key": "cat", "set": {"stars": 5}})
    assert wall.get(WEEK).json()["chores"][0]["gave"] == {"2026-12-28": 2}


def test_a_frame_is_let_in(house, wall):
    frame, thief = house.client(), house.client()
    code = frame.post("/api/family/ask", json={"name": "Kitchen"}).json()["ask"]
    assert frame.get(f"/api/family/ask/{code}").json() == {"known": False}
    assert wall.post("/api/family/let-in", json={"code": "nope"}).status_code == 404
    r = wall.post("/api/family/let-in", json={"code": f" {code[:3].lower()}-{code[3:]}"})
    assert r.json() == {"ok": True, "name": "Kitchen"}
    assert thief.get(f"/api/family/ask/{code}").status_code == 404  # saw the code, but did not ask
    assert frame.get(WEEK).status_code == 401
    assert frame.get(f"/api/family/ask/{code}").json() == {"known": True}
    assert frame.get(WEEK).status_code == 200
    house.now += 601
    assert frame.get(f"/api/family/ask/{code}").status_code == 404


def test_other_sites_are_kept_out(house, wall):
    body = {"client": "x", "ops": []}
    post = lambda **headers: wall.post("/api/family/ops", content=json.dumps(body), headers=headers).status_code  # noqa: E731
    ours = {"content-type": "application/json"}
    assert post(**ours) == 200
    assert post(**ours, origin="http://192.168.1.13:8090") == 200
    assert post(**ours, origin="http://evil.example") == 403
    assert post(**ours, origin="http://192.168.1.13:9000") == 403
    assert post(**ours, origin="null") == 403
    assert post(**ours, **{"sec-fetch-site": "cross-site"}) == 403
    assert post(**{"content-type": "text/plain"}) == 415
    assert post() == 415
    assert post(**ours, host="evil.example") == 403
    assert wall.get("/api/family/hello", headers={"host": "192.168.1.13.evil.example"}).status_code == 403
    assert house.client().post("/api/family/setup", json=SETUP, headers={"host": "evil.example"}).status_code == 403


def test_hosts(make):
    ok = make(hosts=["Family.example.com"]).family.access.host_ok
    good = [
        "192.168.1.13:8090",
        "[fe80::1]:8090",
        "localhost",
        "zimacube",
        "zimacube.local:8090",
        "nas.lan",
        "a.home.arpa",
    ]
    assert all(map(ok, [*good, "family.example.com"]))
    assert not any(
        map(ok, ["", "example.com", "local.example.com", "x.local.evil.com", "a b", "x/y", "a..local", ".lan"])
    )


def test_open_to_all(make):
    house = make(open_=True)
    c = house.client()
    assert c.get("/api/family/hello").json()["set_up"] is False
    c.post("/api/family/setup", json=SETUP)
    other = house.client()
    assert other.get("/api/family/hello").json()["known"] and other.get(WEEK).status_code == 200
    assert other.get("/family").status_code == 200
    house.family.access.open = False  # it got a cookie, and stays in
    assert other.get(WEEK).status_code == 200 and house.client().get(WEEK).status_code == 401


def test_devices_survive_a_restart_and_only_hashes_are_kept(tmp_path):
    house = House(tmp_path)
    c = house.client()
    c.post("/api/family/setup", json=SETUP)
    token = c.cookies["chairframe_family"]
    house.family.stop()
    assert token.encode() not in b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    house = House(tmp_path)
    c = house.client(cookies={"chairframe_family": token})
    assert c.get(WEEK).status_code == 200
    assert "set-cookie" not in c.get("/api/family/rev").headers
    house.now += 31 * 86_400
    assert token in c.get("/api/family/rev").headers["set-cookie"]
    house.family.stop()


def test_the_view(wall):
    v = wall.get(WEEK).json()
    ida, bo = (p["key"] for p in v["people"])
    groceries = v["lists"][0]["key"]
    football = {"title": "Football", "start": "2026-12-01T17:00", "end": "2026-12-01T18:30", "people": [bo, "gone"]}
    ops(
        wall,
        {"coll": "events", "key": "e", "set": football | {"rrule": "FREQ=WEEKLY;BYDAY=TU;UNTIL=20270309T235959"}},
        {"coll": "overrides", "key": "e@2026-12-29", "set": {"location": "Hall", "start": "2026-12-29T18:00"}},
        {"coll": "events", "key": "d", "set": {"title": "Holiday", "start": "2026-12-20", "end": "2027-01-02"}},
        {"coll": "events", "key": "x", "set": {"title": "Past", "start": "2026-12-20"}},
        {"coll": "chores", "key": "c", "set": {"title": "Cat", "person": bo, "stars": 3}},
        {"coll": "chores", "key": "c2", "set": {"title": "Old", "until": "2026-12-01"}},
        {"coll": "done", "key": "c@2026-12-28", "set": {}},
        {"coll": "done", "key": "c@2026-12-01", "set": {"person": ida, "stars": 5}},
        {"coll": "rewards", "key": "r", "set": {"title": "Film night", "cost": 2}},
        {"coll": "spent", "key": "s", "set": {"reward": "r", "cost": 2, "person": bo}},
        {"coll": "meals", "key": "2026-12-28", "set": {"title": "Fish soup"}},
        {"coll": "meals", "key": "2027-01-04", "set": {"title": "Not yet"}},
        {"coll": "items", "key": "i2", "set": {"list": groceries, "text": "Bread", "order": 2}},
        {"coll": "items", "key": "i1", "set": {"list": groceries, "text": "Milk", "order": 1}},
    )
    v = wall.get(WEEK).json()
    assert [e["id"] for e in v["events"]] == ["d", "e@2026-12-29"]
    assert v["events"][0]["date"] is None and v["events"][0]["repeats"] is False
    assert v["events"][1] == {
        "id": "e@2026-12-29",
        "event": "e",
        "date": "2026-12-29",
        "repeats": True,
        "rrule": "FREQ=WEEKLY;BYDAY=TU;UNTIL=20270309T235959",
        "changed": True,
        "title": "Football",
        "start": "2026-12-29T18:00",
        "end": "2026-12-29T19:30",
        "all_day": False,
        "location": "Hall",
        "notes": "",
        "people": [bo],
        "tz": "Europe/Oslo",
        "remind": [],
        "countdown": False,
        "feed": "",
    }
    assert [(c["key"], c["done"]) for c in v["chores"]] == [("c", {"2026-12-28": bo})]
    assert [p["stars"] for p in v["people"]] == [5, 1]
    assert v["rewards"] == [{"key": "r", "title": "Film night", "cost": 2, "person": ""}]
    assert v["meals"] == {"2026-12-28": {"title": "Fish soup", "notes": "", "shopping": [], "recipe": ""}}
    assert [i["text"] for i in v["lists"][0]["items"]] == ["Milk", "Bread"]
    assert v["accounts"] == []


def test_what_the_edit_sheet_sends(wall):
    """An event of another zone, edited on the wall in the family's."""
    call = {"title": "Call", "start": "2026-12-01T12:00", "end": "2026-12-01T13:00", "tz": "America/New_York"}
    ops(wall, {"coll": "events", "key": "e", "set": call | {"rrule": "FREQ=WEEKLY"}})
    e = wall.get(WEEK).json()["events"][0]
    assert (e["start"], e["end"]) == ("2026-12-29T18:00", "2026-12-29T19:00")
    new = {"start": "2026-12-30T19:00", "end": "2026-12-30T20:00"}
    ops(wall, {"coll": "events", "key": "e", "occurrence": e["date"], "set": new})
    e = wall.get(WEEK).json()["events"][0]
    assert (e["id"], e["start"], e["end"]) == ("e@2026-12-30", new["start"], new["end"])
    ops(wall, {"coll": "overrides", "key": e["id"], "set": {"start": "2026-12-31T08:00", "end": "2026-12-31T09:00"}})
    assert wall.get(WEEK).json()["events"][0]["start"] == "2026-12-31T08:00"


@pytest.mark.parametrize("q", ["", "?from=x&to=y", "?from=2026-12-28&to=2026-12-28", "?from=2026-01-01&to=2026-12-28"])
def test_bad_windows(wall, q):
    assert wall.get("/api/family/view" + q).status_code == 422


def test_bad_ops(wall):
    post = lambda content: wall.post("/api/family/ops", content=content, headers={"content-type": "application/json"})  # noqa: E731
    assert post(b"{").status_code == 400
    assert post(b"[" * 100_000).status_code == 400
    assert post(b"[]").status_code == 422
    assert post(json.dumps({"client": "sync:a", "ops": []})).status_code == 422
    assert post(json.dumps({"client": "x", "ops": [{}] * 1001})).status_code == 422
    assert post(b" " * (9 * 1024 * 1024)).status_code == 413
    r = post(json.dumps({"client": "x", "ops": [{"coll": "lists", "key": "l", "set": {"title": "x"}}, 7]}))
    assert all("error" in a for a in r.json()["results"])
    r = post(
        '{"client": "x", "ops": [{"id": "a", "coll": "lists", "key": "l", "set": {"title": "\\ud800", "n": NaN}}]}'
    )
    assert "error" in r.json()["results"][0]


def test_waiting_for_news(wall):
    r = wall.get("/api/family/rev").json()
    assert set(r) == {"rev", "time", "page"} and r["page"]
    began = time.perf_counter()
    assert wall.get(f"/api/family/rev?after={r['rev'] - 1}&wait=25").json() == r
    assert wall.get(f"/api/family/rev?after={r['rev']}&wait=0.05").json() == r
    assert time.perf_counter() - began < 2
    edit = {"coll": "lists", "key": "l", "set": {"title": "x"}}
    threading.Timer(0.1, lambda: ops(wall, edit)).start()
    assert wall.get(f"/api/family/rev?after={r['rev']}&wait=25").json()["rev"] == r["rev"] + 1
    assert 0.09 < time.perf_counter() - began < 5


def test_a_full_disk_is_no_reason_to_forget_an_edit(house, wall, monkeypatch):
    def full(*args, **more):
        raise api.sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(house.family.store, "apply", full)
    r = wall.post("/api/family/ops", json={"client": "x", "ops": []})
    assert r.status_code == 503


def test_a_school_note(wall, monkeypatch):
    seen = []
    monkeypatch.setattr(ocr, "read", lambda photo, lang: seen.append((photo, lang)) or {"text": "Fri 8", "lines": []})
    photo = {"content-type": "image/jpeg"}
    assert wall.post("/api/family/notes?lang=nb", content=b"jpeg", headers=photo).json()["text"] == "Fri 8"
    assert seen == [(b"jpeg", "nb")]
    for error, status in ((ocr.NotInstalled, 501), (ocr.Busy, 429), (ocr.BadPicture, 422)):

        def fails(photo, lang, error=error):
            raise error("words for people")

        monkeypatch.setattr(ocr, "read", fails)
        r = wall.post("/api/family/notes", content=b"x", headers=photo)
        assert (r.status_code, r.json()) == (status, {"detail": "words for people"})
    assert wall.post("/api/family/notes", json={}).status_code == 415


def test_the_pages(tmp_path):
    folder = tmp_path / "pages"
    (folder / "fonts").mkdir(parents=True)
    app = FastAPI()
    store = Store(tmp_path / "f.sqlite3", durable=False)
    access = api.Access(store)
    app.include_router(api.router(store, access, View(store), pages=folder))
    c = TestClient(app)
    assert c.get("/family").status_code == 503
    (folder / "index.html").write_text("<script src=/family/static/a.js?v={{VERSION}}></script>")
    (folder / "a.js").write_text("1")
    (folder / "fonts" / "f.woff2").write_bytes(b"font")
    (tmp_path / "secret").write_text("no")
    app = FastAPI()
    app.include_router(api.router(store, access, View(store), pages=folder))
    c = TestClient(app)
    r = c.get("/family")
    src = r.text.split("src=")[1].split(">")[0]
    assert "{{" not in src and "no-cache" in r.headers["cache-control"]
    assert c.get("/family", headers={"if-none-match": r.headers["etag"]}).status_code == 304
    r = c.get(src)
    assert "immutable" in r.headers["cache-control"] and r.headers["content-type"].startswith("text/javascript")
    assert c.get("/family/static/a.js?v=old").headers["cache-control"] == "no-cache"
    assert c.get("/family/static/fonts/f.woff2").headers["content-type"] == "font/woff2"
    for name in ("../secret", "%2e%2e/secret", "nothing.js", "index.html", "fonts"):
        assert c.get(f"/family/static/{name}").status_code == 404
    store.close()


def test_the_settings():
    assert Config().family_open is False and Config.from_env().family_hosts == ()


def test_a_week_of_a_busy_family_is_quick(tmp_path):
    store, rng = Store(tmp_path / "f.sqlite3", durable=False), random.Random(1)
    todo = [{"coll": "settings", "key": "family", "set": {"tz": "Europe/Oslo"}}]
    rules = ["FREQ=DAILY", "FREQ=WEEKLY;BYDAY=MO,WE", "FREQ=MONTHLY;BYDAY=2TU", "FREQ=YEARLY", "FREQ=WEEKLY;COUNT=400"]
    for i in range(3000):
        day = f"20{rng.randint(16, 27)}-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}T{rng.randint(0, 23):02}:00"
        fields = {"title": f"E{i}", "start": day, "rrule": rng.choice(rules) if i % 10 == 0 else ""}
        todo.append(
            {"coll": "events", "key": f"e{i}", "set": fields | {"tz": rng.choice(["Europe/Oslo", "Asia/Tokyo"])}}
        )
    store.apply("x", todo)
    view = View(store, lambda: NOW)
    week = date(2026, 12, 28), date(2027, 1, 4)
    assert len(view.read(*week)["events"]) > 100
    best = {}
    for what in ("nothing changed", "an event changed", "another week"):
        times = []
        for i in range(5):
            if what == "an event changed":
                store.apply("x", [{"coll": "events", "key": "e7", "set": {"title": f"T{i}"}}])
            if what == "another week":
                week = date(2026, 1, 1 + i), date(2026, 1, 8 + i)
            began = time.thread_time()
            view.read(*week)
            times.append(time.thread_time() - began)
        best[what] = min(times)
    print({k: f"{v * 1000:.1f} ms" for k, v in best.items()})
    assert max(best.values()) < 0.1, best
    store.close()
