"""What goes wrong with the calendar stays in the calendar, and takes nothing with it (docs/family.md)."""

import sqlite3
import threading
import time

import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from test_devices import serve
from test_family_api import NOW, SETUP, WEEK, ops
from test_family_backup import older, titles
from test_family_reminders import Home
from test_family_sync import House as Linked

from chairframe.family.access import CODE_SECONDS
from chairframe.family.backup import Backup
from chairframe.family.feeds import Feeds, Got
from chairframe.family.store import DAY, Store

BASE = "http://192.168.1.13:8090"


class Server:
    def __init__(self, path):
        self.path, self.clock = path, Clock(NOW)
        self.config = make_config(path)
        self.file = self.config.data_dir / "family.sqlite3"
        self.cookies = {}

    def run(self, work, cookies=True):
        app = serve(self.config, self.clock)
        with TestClient(app, base_url=BASE) as c:
            if cookies:
                c.cookies.update(self.cookies)
            app.state.fill("A/a.jpg")
            assert c.get("/api/frame/state").json()["item"]  # the photos, whatever else
            out = work(c)
            if cookies:
                self.cookies = dict(c.cookies)
            return out

    def write(self, data):
        for end in ("-wal", "-shm"):
            self.file.with_name(self.file.name + end).unlink(missing_ok=True)
        self.file.write_bytes(data)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)

    def begin(c):
        assert c.post("/api/family/setup", json=SETUP).status_code == 200
        ops(c, {"coll": "events", "key": "e", "set": {"title": "Football", "start": "2026-12-28T17:00"}})

    s.run(begin)
    s.clock.advance(DAY)  # so that there is a copy with the event in it
    s.run(lambda c: ops(c, {"coll": "events", "key": "f", "set": {"title": "Later", "start": "2026-12-29T17:00"}}))
    return s


def shown(c):
    return [e["title"] for e in c.get(WEEK).json()["events"]]


# ---- 10: the file ----


@pytest.mark.parametrize(
    ("data", "code"), [(b"", "empty"), (None, "empty"), (b"A" * 9000, "damaged")], ids=["empty", "gone", "garbage"]
)
def test_a_lost_file_is_no_new_home(server, data, code):
    server.write(data or b"")
    if data is None:
        server.file.unlink()

    def stranger(c):
        for r in (c.get("/api/family/hello"), c.get(WEEK), c.post("/api/family/setup", json=SETUP)):
            assert r.status_code == 503 and r.json()["code"] == code
            assert r.json()["copies"] == [] and not r.json()["known"]
        page = c.get("/family")
        assert page.status_code == 503 and "<button" not in page.text
        assert c.post("/api/family/recover", json={"new": True}).status_code == 401
        name = sorted(p.stem for p in (server.config.data_dir / "family-backups").iterdir())[0]
        assert c.post("/api/family/recover", json={"copy": name}).status_code == 404

    server.run(stranger, cookies=False)

    def family(c):
        said = c.get("/api/family/hello").json()
        assert said["known"] and said["copies"] and "<button" in c.get("/family").text
        name = said["copies"][0]["name"]
        assert c.post("/api/family/recover", json={"copy": name}, headers={"Origin": "http://evil"}).status_code == 403
        assert c.post("/api/family/recover", json={"copy": "../x"}).status_code == 404
        assert c.post("/api/family/recover", json=[]).status_code == 422
        assert c.post("/api/family/recover", json={"copy": name}).status_code == 200
        assert "Football" in shown(c)
        ops(c, {"coll": "events", "key": "g", "set": {"title": "New", "start": "2026-12-30"}})

    server.run(family)
    kept = list(server.config.data_dir.glob("family-damaged-*.sqlite3"))
    assert [k.read_bytes() for k in kept] == ([] if data is None else [data])
    server.run(lambda c: shown(c).index("New"))


def test_taken_out_stays_out_whatever_copy_comes_back(server):
    """`other` is in every copy, and was taken out after them."""
    other = {}

    def let_in(c):
        code = c.post("/api/family/join", json={}).json()["code"]
        c.cookies.clear()
        r = c.get(f"/family/join/{code}", follow_redirects=False)
        c.cookies.clear()
        c.cookies.update(mine)
        other["Cookie"] = r.headers["set-cookie"].split(";")[0]
        server.clock.advance(DAY)
        ops(c, {"coll": "events", "key": "g", "set": {"title": "X", "start": "2026-12-30"}})  # a copy with it in

    # Its own client, so that the family's cookie is not mixed up with it
    mine = dict(server.cookies)
    server.run(let_in)

    def as_other(c, *a, **k):
        kept = dict(c.cookies)
        c.cookies.clear()
        r = c.request(*a, headers=other, **k)
        c.cookies.clear()
        c.cookies.update(kept)
        return r

    def take_out(c):
        assert as_other(c, "GET", WEEK).status_code == 200
        [d] = [d for d in c.get("/api/family/devices").json()["devices"] if not d["me"]]
        assert c.delete(f"/api/family/devices/{d['id']}").status_code == 200

    server.run(take_out)
    server.write(b"A" * 9000)

    def back(c):
        said = as_other(c, "GET", "/api/family/hello").json()
        assert (said["known"], said["copies"]) == (False, [])
        name = c.get("/api/family/hello").json()["copies"][0]["name"]
        assert as_other(c, "POST", "/api/family/recover", json={"copy": name}).status_code == 404
        assert as_other(c, "POST", "/api/family/recover", json={"new": True}).status_code == 401
        assert c.post("/api/family/recover", json={"copy": name}).json() == {"ok": True, "already": False}
        assert as_other(c, "GET", WEEK).status_code == 401 and c.get(WEEK).status_code == 200
        assert len(c.get("/api/family/devices").json()["devices"]) == 1
        # Pressed again, and by one who is not in
        assert c.post("/api/family/recover", json={"copy": name}).json() == {"ok": True, "already": True}
        assert as_other(c, "POST", "/api/family/recover", json={"copy": name}).status_code == 401

    server.run(back)


def test_two_go_back_at_once(server):
    server.write(b"")

    def work(c):
        name, got = c.get("/api/family/hello").json()["copies"][0]["name"], []
        ways = [{"copy": name}, {"copy": name}, {"copy": name}]
        threads = [
            threading.Thread(target=lambda b=b: got.append(c.post("/api/family/recover", json=b).json())) for b in ways
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(r["already"] for r in got) == [False, True, True]

    server.run(work)


def test_a_new_one_after_all(server):
    server.write(b"")
    server.run(lambda c: c.post("/api/family/recover", json={"new": True}).raise_for_status())
    folder = server.config.data_dir / "family-backups"
    assert [p for d in folder.glob("earlier-*") for p in d.iterdir()]
    server.cookies = {}
    server.run(lambda c: c.post("/api/family/setup", json=SETUP).raise_for_status())


def test_a_server_that_nobody_set_up_yet_can_start_again(tmp_path):
    s = Server(tmp_path)
    for _ in range(3):
        s.run(lambda c: c.get("/api/family/hello").raise_for_status())
        s.clock.advance(DAY)
    s.run(lambda c: c.post("/api/family/setup", json=SETUP).raise_for_status())


def test_no_copy_is_pushed_out_while_it_waits(server):
    server.write(b"")
    folder = server.config.data_dir / "family-backups"
    before = sorted(p.name for p in folder.iterdir())
    for _ in range(9):
        server.clock.advance(DAY)
        assert server.run(lambda c: c.get("/api/family/hello").json()["code"]) == "empty"
    assert sorted(p.name for p in folder.iterdir()) == before


def test_a_disk_that_comes_later(server, monkeypatch):
    from chairframe.family import api, opening

    real, there = api.Family, []

    def family(*a, **k):
        if not there:
            raise sqlite3.OperationalError("unable to open database file")
        return real(*a, **k)

    monkeypatch.setattr(api, "Family", family)

    def work(c):
        r = c.get("/api/family/hello")
        assert (r.status_code, r.json()["code"], r.json()["copies"]) == (503, "unavailable", r.json()["copies"])
        there.append(1)
        assert c.get("/api/family/hello").status_code == 503  # not at every question
        monkeypatch.setattr(opening, "AGAIN", 0.0)
        assert c.get("/api/family/hello").status_code == 200 and "Football" in shown(c)

    server.run(work)


def test_a_fault_of_ours_is_not_the_photos(server, monkeypatch):
    from chairframe.family import api

    monkeypatch.setattr(api.Family, "start", lambda self: 1 / 0)
    server.run(lambda c: None)
    monkeypatch.setattr(api, "View", None)
    server.run(lambda c: c.get("/api/family/hello").json()["code"] == "unavailable" or 1 / 0)


# ---- 5: a record ----


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE records SET fields = '{\"title\": \"Foo' WHERE key = 'f'",
        "UPDATE records SET fields = CAST(X'7BFF00' AS TEXT) WHERE key = 'f'",
        "INSERT INTO records SELECT 'pets', 'p', fields, times, rev, at, client, other, gone, created FROM records"
        " WHERE key = 'f'",
    ],
    ids=["cut off", "not text", "a newer kind"],
)
def test_a_record_nobody_can_read(server, sql, caplog):
    with sqlite3.connect(server.file) as db:
        assert db.execute(sql).rowcount == 1
    db.close()
    assert "Football" in server.run(shown)
    if "pets" in sql:
        assert "pets" in caplog.text
        with sqlite3.connect(server.file) as db:
            assert db.execute("SELECT coll, key FROM aside").fetchall() == [("pets", "p")]
        db.close()
    else:
        assert "Later" in server.run(shown)  # the history has it


def test_settings_that_are_lost_let_nobody_in(server):
    with sqlite3.connect(server.file) as db:
        db.execute("UPDATE records SET fields = '{' WHERE coll = 'settings'")
        db.execute("DELETE FROM history")
    db.close()
    for p in (server.config.data_dir / "family-backups").iterdir():
        p.unlink()
    server.run(lambda c: c.post("/api/family/setup", json=SETUP).status_code == 409 or 1 / 0, cookies=False)


def test_an_event_that_is_lost_comes_back_from_its_calendar(tmp_path):
    house = Linked(tmp_path)
    house.backup = Backup(house.store, house.sync, house.clock)
    older(house)
    before = titles(house)
    house.store.lost.append(("events", "e1"))
    Backup(house.store, house.sync, house.clock)
    with house.store.transaction() as db:
        account, state = db.execute("SELECT sh, etag FROM sync_links WHERE key = 'e1'").fetchone()
    assert (account, state) == ("{}", "")
    house.same()
    assert titles(house) == before
    house.store.close()


# ---- 11: the clock ----


def test_a_clock_that_is_wrong_for_a_while(server):
    entries = "/api/family/history"

    def work(c):
        ops(c, {"coll": "meals", "key": "2026-12-28", "set": {"title": "Soup"}})
        before = len(c.get(entries).json()["entries"])
        copies = {p.name for p in (server.config.data_dir / "family-backups").iterdir()}
        for wrong in (4000 * DAY, -4000 * DAY):
            server.clock.advance(wrong)
            ops(c, {"coll": "meals", "key": "2026-12-29", "set": {"title": f"Fish {wrong}"}})
            assert c.get("/api/family/devices").status_code == 200
            server.clock.advance(-wrong)
        assert len(c.get(entries).json()["entries"]) >= before
        assert copies <= {p.name for p in (server.config.data_dir / "family-backups").iterdir()}
        assert c.get("/api/family/devices").status_code == 200

    server.run(work)


def test_a_code_made_with_the_clock_ahead_does_not_stay(server):
    def work(c):
        server.clock.advance(400 * DAY)
        code = c.post("/api/family/join", json={}).json()["code"]
        server.clock.advance(-400 * DAY)
        assert c.post("/api/family/join", json={}).json()["code"] != code
        c.cookies.clear()
        assert c.get(f"/family/join/{code}", follow_redirects=False).headers.get("set-cookie") is None

    assert CODE_SECONDS < DAY
    server.run(work)


def test_reminders_after_a_clock_that_was_ahead(tmp_path):
    home = Home(tmp_path)
    home.event(start="2026-12-30T17:00")
    home.until("2026-12-28T15:30")
    home.clock.advance(4000 * DAY)
    home.reminders.step()
    home.clock.advance(-4000 * DAY)
    home.until("2026-12-30T17:00")
    assert [title for title, _ in home.told()] == ["Football"]


# ---- 13 ----


def test_a_name_that_is_no_text(server):
    def work(c):
        cookies = dict(c.cookies)
        c.cookies.clear()
        ask = c.post(
            "/api/family/ask", content=b'{"name": "\\ud800\\u0007 TV"}', headers={"Content-Type": "application/json"}
        )
        c.cookies.update(cookies)
        assert c.post("/api/family/let-in", json={"code": ask.json()["ask"]}).status_code == 200
        assert "? TV" in [d["name"] for d in c.get("/api/family/devices").json()["devices"]]

    server.run(work)


def test_a_feed_that_hangs_holds_up_nobody(tmp_path):
    go, store = threading.Event(), Store(tmp_path / "f.sqlite3", durable=False)
    text = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Trip\nDTSTART:20261229T100000\nEND:VEVENT\nEND:VCALENDAR"

    def get(url, etag, modified):
        if "slow" in url:
            go.wait(20)
        return Got(text)

    feeds = Feeds(store, tmp_path / "feeds", get=get)
    for key in ("slow", "quick"):
        store.apply("w", [{"coll": "feeds", "key": key, "set": {"url": f"https://{key}.example/a"}}])
    began = time.monotonic()
    assert feeds.step() == 1.0 and time.monotonic() - began < 5
    assert feeds.events("quick") and not feeds.events("slow")
    go.set()
    end = time.monotonic() + 5
    while not feeds.events("slow") and time.monotonic() < end:
        feeds.step()
        time.sleep(0.02)
    assert feeds.events("slow")
    store.close()


def test_a_message_that_has_run_out_stays_so_after_a_restore(tmp_path):
    a, b = (Server(tmp_path / n) for n in "ab" if not (tmp_path / n).mkdir())

    def write(c):
        c.post("/api/family/setup", json=SETUP).raise_for_status()
        ops(c, {"coll": "messages", "key": "m", "set": {"text": "old"}})
        a.clock.advance(20 * DAY)
        return c.get("/api/family/backup").content

    raw = a.run(write)
    b.clock.advance(20 * DAY)

    def read(c):
        c.post("/api/family/setup", json=SETUP).raise_for_status()
        r = c.post("/api/family/backup", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 200, r.text
        return c.get(WEEK).json()["messages"]

    assert b.run(read) == []


# ---- 6: stars ----


def test_two_at_once_cannot_spend_the_same_stars(server):
    def work(c):
        people = c.get(WEEK).json()["people"]
        child = people[1]["key"]
        ops(
            c,
            {"coll": "chores", "key": "c", "set": {"title": "Dishes", "person": child, "stars": 5}},
            {"coll": "done", "key": "c@2026-12-28", "set": {"person": child}},
            {"coll": "rewards", "key": "r", "set": {"title": "Ice cream", "cost": 5}},
        )
        got, start = [], threading.Barrier(4)

        def take(n):
            start.wait()
            op = {"id": f"t{n}", "coll": "spent", "key": f"s{n}", "set": {"reward": "r", "person": child}}
            got.extend(c.post("/api/family/ops", json={"client": f"p{n}", "ops": [op]}).json()["results"])

        threads = [threading.Thread(target=take, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        refused = [r for r in got if "error" in r]
        assert len(refused) == 3
        assert all(r["code"] == "stars" and r["code_args"] == {"have": 0, "cost": 5} for r in refused)

    server.run(work)
