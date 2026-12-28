"""The morning page from the server's side: when it is made, which one a frame gets, and the ways frames ask for it
(daily/editions.py, trmnl.py, bloomin8.py). What is on the page is tested elsewhere: here it is a stand-in, black at the
top and with the day of the month as that many blue rows."""

import io
import time
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from PIL import Image
from test_bloomin8 import SERVER, Frame, add, connect, photo, pull, shown, wake
from test_devices import KEY, devices, serve, settings

from chairframe import bloomin8, trmnl
from chairframe.daily import editions, ink, sheet
from chairframe.daily.model import Edition, Inks, Page, Panel
from chairframe.devices import MAX_NEW

HOUR, DAY = 3600, 86_400
SECRET = "https://calendar.example/private-abc123/emma.ics"


class Sources:
    def __init__(self):
        self.asked, self.broken, self.forgotten = [], False, []
        self.kept = self

    def forget(self, key):
        self.forgotten.append(key)

    def edition(self, day, **how):
        self.asked.append((day, how))
        if self.broken:
            raise OSError("no network")
        made = datetime.now().astimezone()
        return Edition(day, made, how["language"], how["place"], weather=how["pushed_weather"], photo=how["photo"])


class Render:
    """`broken`: "photo" fails only with a photo; `slow`: seconds."""

    def __init__(self):
        self.made, self.broken, self.slow = [], "", 0.0

    def __call__(self, edition, panel):
        time.sleep(self.slow)
        if self.broken == "all" or (self.broken == "photo" and edition.photo):
            raise ValueError("a fault in the page")
        self.made.append(edition)
        im = Image.new("RGB", (panel.width, panel.height), ink.WHITE)
        im.paste(ink.BLACK, (0, 0, panel.width, 20))
        im.paste(ink.BLUE if panel.inks is Inks.SIX else ink.BLACK, (0, 40, panel.width, 40 + edition.day.day))
        return Page(im, [])


def at(text):
    return datetime.fromisoformat(text).timestamp()


@pytest.fixture(autouse=True)
def oslo(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Oslo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def env(tmp_path, monkeypatch):
    frame, clock = Frame(monkeypatch), Clock(at("2026-12-01T12:00"))
    config = make_config(tmp_path, notify_key="k")
    app = serve(config, clock)
    app.state.editions.sources, app.state.editions.render = Sources(), Render()
    with TestClient(app, base_url=SERVER) as client:
        yield client, app, config, clock, frame
    frame.http.shutdown()
    frame.http.server_close()


def bloomin(client, orientation="portrait", full="yes"):
    """`full`: whether it is known to read 4:4:4 (bloomin8.py)."""
    id_ = add(client, orientation)
    connect(client, id_)
    client.app.state.devices.get(id_).bloomin8.full = full
    return id_


def change(client, id_, **new):
    r = client.put(f"/api/ui/devices/{id_}/morning", json=new)
    assert r.status_code == 200, r.text
    return r.json()


def ahead(app):
    for job in app.state.editions.ahead():
        job.exception()


def days(app):
    return [e.day for e in app.state.editions.render.made]


def wakes(client, frame, n=[0]):  # noqa: B006
    """A Bloomin8 that wakes, and draws what it gets."""
    n[0] += 1
    body = pull(client, frame, f"n{n[0]}")
    if body["status"] == 200:
        shown(client, frame, f"n{n[0]}")
    return body


def picture(client, body):
    r = client.get(body["data"]["image_url"])
    assert r.status_code == 200
    return Image.open(io.BytesIO(r.content))


# ---- days ----


def test_a_frame_that_wakes_early_gets_the_new_day():
    assert editions.day_at(at("2026-12-02T05:29"), "05:30") == date(2026, 12, 2)
    assert editions.day_at(at("2026-12-02T04:31"), "05:30") == date(2026, 12, 2)
    assert editions.day_at(at("2026-12-02T04:29"), "05:30") == date(2026, 12, 1)
    assert editions.day_at(at("2026-12-02T23:59"), "05:30") == date(2026, 12, 2)
    assert editions.day_at(at("2026-12-01T23:20"), "00:10") == date(2026, 12, 2)  # early is the evening before


def test_nights_when_the_clock_changes():
    for sunday, hours in ((date(2026, 3, 29), 23), (date(2026, 10, 25), 25)):
        before = editions.changes_at(sunday - timedelta(days=1), "05:30")
        assert editions.changes_at(sunday, "05:30") - before == hours * HOUR
        for t in ("00:00", "02:30", "03:00", "23:59"):  # 02:30 is not there in March, and twice in October
            stamps = [editions.changes_at(sunday + timedelta(days=n), t) for n in range(-2, 3)]
            assert stamps == sorted(set(stamps))
            for n, s in enumerate(stamps):
                assert editions.day_at(s, t) == editions.day_at(s - 1800, t) == sunday + timedelta(days=n - 2)


# ---- settings ----


def test_it_is_off_until_people_turn_it_on_and_only_for_e_ink(env):
    client, app, _config, _clock, frame = env
    id_ = bloomin(client)
    assert client.get(f"/api/ui/devices/{id_}/morning").json()["on"] is False
    ahead(app)
    assert days(app) == [] and wakes(client, frame)["status"] == 204
    assert "once a day" in devices(client)["landscape"]["cannot"]["morning_page"]
    assert "morning_page" not in devices(client)[id_]["cannot"]
    assert client.get("/api/ui/devices/eo1/morning").status_code == 409
    v = change(client, id_, on=True)
    assert v["on"] and v["time"] == "05:30" and v["language"] == "nb" and v["photo"]
    assert v["panel"] == {"width": 1200, "height": 1600, "inks": "six"}
    assert settings(client, id_)["settings"]["morning_page"] is True


def test_a_calendars_address_never_comes_back(env, caplog):
    client, app, _config, _clock, _frame = env
    id_ = bloomin(client)
    v = change(client, id_, on=True, calendars=[{"name": "Emma", "ink": "red", "url": SECRET}])
    (c,) = v["calendars"]
    assert (c["name"], c["ink"], c["from"]) == ("Emma", "red", "calendar.example")
    ahead(app)
    assert app.state.editions.sources.asked[-1][1]["calendars"][0].url == SECRET
    for path in (f"/api/ui/devices/{id_}/morning", "/api/ui/devices", f"/api/ui/status?device={id_}"):
        assert "private-abc123" not in client.get(path).text
    # a new name, with the address it has
    v = change(client, id_, calendars=[{"id": c["id"], "name": "Emma S", "ink": "blue"}])
    assert v["calendars"][0] | {"id": ""} == {"id": "", "name": "Emma S", "ink": "blue", "from": "calendar.example"}
    d = app.state.devices.get(id_)
    assert d.morning.calendars[0].url == SECRET
    for bad in ({"name": "Jonas", "ink": "red"}, {"name": " ", "ink": "red", "url": SECRET},
                {"name": "Jonas", "ink": "yellow", "url": SECRET},
                {"name": "J", "ink": "red", "url": "file:///etc/x"}):  # fmt: skip
        r = client.put(f"/api/ui/devices/{id_}/morning", json={"calendars": [bad]})
        assert r.status_code == 422 and "private-abc123" not in r.text
    assert len(d.morning.calendars) == 1 and "private-abc123" not in caplog.text


def test_a_calendar_that_is_gone_is_forgotten(env):
    client, app, config, *_ = env
    a, b = bloomin(client), add(client)
    app.state.devices.get(b).bloomin8 = bloomin8.Link(serial="S2")
    other = SECRET.replace("emma", "jonas")
    both = [{"name": "Emma", "ink": "red", "url": SECRET}, {"name": "Jonas", "ink": "blue", "url": other}]
    v = change(client, a, calendars=both)
    change(client, b, calendars=both[:1])
    emma, jonas = ({k: c[k] for k in ("id", "name", "ink")} for c in v["calendars"])
    forgotten = app.state.editions.sources.forgotten
    change(client, a, calendars=[emma, jonas | {"url": other + "?new"}])
    assert forgotten == ["ics " + other]
    change(client, a, calendars=[jonas])
    assert len(forgotten) == 1  # Emma's is on the other frame too
    client.delete(f"/api/ui/devices/{b}")
    assert forgotten[1:] == ["ics " + SECRET]
    draft = {"calendars": [{"name": "Lisa", "ink": "red", "url": SECRET + "?lisa"}]}
    assert client.post(f"/api/ui/devices/{a}/morning/preview", json=draft).status_code == 200
    assert forgotten[2:] == ["ics " + SECRET + "?lisa"]  # it was only tried
    assert (config.data_dir / "devices.json").stat().st_mode & 0o077 == 0


def test_an_address_that_is_none(env):
    client, app, *_ = env
    id_ = bloomin(client)
    bad = "https://cal[1].example.com/x.ics"
    where = f"/api/ui/devices/{id_}/morning"
    for url in (bad, "https://[::1/x.ics", "https://a.example:port/x.ics"):
        r = client.put(where, json={"calendars": [{"name": "Emma", "ink": "blue", "url": url}]})
        assert r.status_code == 422 and "Emma" in r.json()["detail"], url
    assert client.get(where).json()["calendars"] == []
    d = app.state.devices.get(id_)  # one that was saved by an earlier version
    d.morning = editions.Morning(calendars=(editions.CalendarLink("1", "Emma", bad),))
    assert client.get(where).json()["calendars"] == [{"id": "1", "name": "Emma", "ink": "blue", "from": ""}]
    assert client.get("/api/ui/devices").status_code == 200


def test_only_frames_that_fetch_it_can_have_it(env):
    client, app, *_ = env
    new = add(client)
    client.get("/api/frame/state?client=page&scr=1200x800&device=tab1")
    client.put("/api/ui/devices/tab1", json={"type": "eink"})
    for id_, why in ((new, "Connect the Bloomin8 frame first"), ("tab1", "web page")):
        assert why in devices(client)[id_]["cannot"]["morning_page"]
        r = client.put(f"/api/ui/devices/{id_}/morning", json={"on": True})
        assert r.status_code == 409 and why in r.json()["detail"]
        assert client.put(f"/api/ui/settings?device={id_}", json={"morning_page": True}).status_code == 409
    app.state.devices.get("tab1").player.set_settings(morning_page=True)  # from an earlier version
    ahead(app)
    assert days(app) == [] and client.get("/api/ui/status?device=tab1").json()["morning"] is None
    assert devices(client)["tab1"]["features"]["morning_page"] is False
    connect(client, new)
    assert "morning_page" not in devices(client)[new]["cannot"] and change(client, new, on=True)["on"]


def test_a_server_that_does_not_know_its_time_zone_says_so(env, monkeypatch):
    client, *_ = env
    id_ = bloomin(client)
    where = f"/api/ui/devices/{id_}/morning"
    assert client.get(where).json()["zone"] == {"name": "Europe/Oslo", "known": True}
    monkeypatch.setattr("chairframe.daily.zones.home", lambda: (UTC, False))
    assert client.get(where).json()["zone"] == {"name": "UTC", "known": False}


def test_settings_survive_a_restart(env, tmp_path):
    client, app, config, clock, _frame = env
    id_ = bloomin(client)
    change(client, id_, on=True, time="06:15", language="en", place="Oslo", latitude=59.91, longitude=10.75,
           calendars=[{"name": "Emma", "ink": "red", "url": SECRET}], photo=False)  # fmt: skip
    before, again = app.state.devices.get(id_).morning, serve(config, clock)
    with TestClient(again) as c2:
        assert again.state.devices.get(id_).morning == before
        assert c2.get(f"/api/ui/devices/{id_}/morning").json()["on"] is True
    assert client.put(f"/api/ui/devices/{id_}/morning", json={"latitude": None}).status_code == 422
    assert change(client, id_, latitude=None, longitude=None)["latitude"] is None
    assert client.put(f"/api/ui/devices/{id_}/morning", json={"time": "25:00"}).status_code == 422


# ---- which page ----


def test_one_page_and_one_wake_a_day(env):
    client, app, _config, clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True)
    body = wakes(client, frame)
    assert body["status"] == 200 and wake(body) == at("2026-12-02T05:30")
    for n in range(2, 6):
        clock.t = wake(body) - 600  # its clock is ten minutes fast
        ahead(app)
        body = wakes(client, frame)
        assert body["status"] == 200 and wake(body) == at(f"2026-12-0{n + 1}T05:30")
        im = np.asarray(picture(client, body))
        assert (im[40 + n - 1, 600] < (60, 60, 256)).all() and (im[40 + n + 2, 600] > 200).all()
        clock.advance(4 * HOUR)
        assert wakes(client, frame)["status"] == 204  # someone woke it: the same page, no refresh
    assert days(app) == [date(2026, 12, n) for n in range(1, 6)]


def test_the_page_is_made_before_the_frame_wakes_and_again_with_a_fresh_forecast(env):
    client, app, _config, clock, frame = env
    change(client, bloomin(client), on=True)
    wakes(client, frame)
    made = []
    for t in ("04:20", "04:26", "04:40", "05:19", "05:21", "05:25", "06:00"):
        clock.t = at(f"2026-12-02T{t}")
        ahead(app)
        made.append(len(days(app)) - 1)
    assert made == [0, 1, 1, 1, 2, 2, 2]
    assert wakes(client, frame)["status"] == 200
    ahead(app)
    assert len(days(app)) == 3


def test_once_a_frame_has_it_the_page_stays(env):
    client, app, _config, clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True)
    wakes(client, frame)
    n = len(days(app))
    change(client, id_, place="Oslo")
    ahead(app)
    assert wakes(client, frame)["status"] == 204 and len(days(app)) == n
    clock.t = at("2026-12-02T05:30")
    ahead(app)
    assert wakes(client, frame)["status"] == 200
    assert app.state.editions.render.made[-1].place == "Oslo"


def test_a_change_before_the_frame_wakes_is_on_the_page(env):
    client, app, _config, clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True)
    wakes(client, frame)
    clock.t = at("2026-12-02T04:40")
    ahead(app)
    change(client, id_, place="Oslo")
    clock.t = at("2026-12-02T04:50")  # and nobody made it again in between
    assert wakes(client, frame)["status"] == 200
    assert app.state.editions.render.made[-1].place == "Oslo"


def test_a_restart_keeps_the_page(env):
    client, _app, config, clock, frame = env
    change(client, bloomin(client), on=True)
    wakes(client, frame)
    again = serve(config, clock)
    again.state.editions.sources, again.state.editions.render = Sources(), Render()
    with TestClient(again, base_url=SERVER) as c2:
        ahead(again)
        assert wakes(c2, frame)["status"] == 204 and days(again) == []


def test_show_now_makes_it_again(env):
    client, app, _config, _clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True)
    wakes(client, frame)
    change(client, id_, place="Oslo")
    assert client.post(f"/api/ui/devices/{id_}/show").status_code == 202
    end = time.monotonic() + 10
    while devices(client)[id_]["bloomin8"]["show"]["state"] != "sent":
        assert time.monotonic() < end, devices(client)[id_]["bloomin8"]
        time.sleep(0.02)
    path, data = frame.uploads[-1]
    assert "show_now=1" in path and b"\xff\xd8" in data
    assert app.state.editions.render.made[-1].place == "Oslo"
    assert wakes(client, frame)["status"] == 204  # it shows it already


# ---- when something goes wrong ----


def test_a_page_that_cannot_be_made_gives_way_to_a_photo(env, caplog):
    client, app, config, clock, frame = env
    photo(config, "A/a.jpg")
    app.state.fill()
    id_ = bloomin(client)
    app.state.editions.render.broken = "all"
    change(client, id_, on=True)
    ahead(app)
    n = caplog.text.count("cannot make the page")
    ahead(app)  # not again at once
    assert n == caplog.text.count("cannot make the page") == 1
    body = wakes(client, frame)
    assert body["status"] == 200 and wake(body) == at("2026-12-02T05:30")
    assert picture(client, body).size == (1200, 1600)
    assert client.get(f"/api/ui/devices/{id_}/morning").json()["page"]["failed"]
    app.state.editions.render.broken = ""
    clock.t = at("2026-12-02T05:25")
    ahead(app)
    assert wakes(client, frame)["status"] == 200
    assert not client.get(f"/api/ui/devices/{id_}/morning").json()["page"]["failed"]


def test_yesterdays_page_stays_when_todays_cannot_be_made(env):
    client, app, config, clock, frame = env
    photo(config, "A/a.jpg")
    app.state.fill()
    change(client, bloomin(client), on=True)
    wakes(client, frame)
    app.state.editions.render.broken = "all"
    clock.t = at("2026-12-02T05:30")
    body = wakes(client, frame)
    assert body["status"] == 204 and wake(body) == at("2026-12-03T05:30")


def test_a_damaged_photo_costs_only_the_photo(env):
    client, app, config, _clock, frame = env
    photo(config, "A/a.jpg")
    app.state.fill()
    folder = config.cache_dir / "img"
    for f in folder.glob("*.jpg"):
        Image.new("RGB", (300, 400), (90, 120, 60)).save(f)
    app.state.editions.render.broken = "photo"
    change(client, bloomin(client), on=True)
    assert wakes(client, frame)["status"] == 200
    assert app.state.editions.sources.asked[-1][1]["photo"] and app.state.editions.render.made[-1].photo is None


def test_without_its_sources_there_is_still_a_page(env):
    client, app, _config, _clock, frame = env
    app.state.editions.sources.broken = True
    change(client, bloomin(client), on=True)
    assert wakes(client, frame)["status"] == 200
    assert app.state.editions.render.made[-1].trouble == ["Dagens innhold kunne ikke hentes."]


def test_a_slow_page_does_not_hold_up_the_frame(env, monkeypatch):
    client, app, _, clock, frame = env
    monkeypatch.setattr(editions, "WAIT_BLOOMIN8", 0.05)
    app.state.editions.render.slow = 0.5
    change(client, bloomin(client), on=True)
    t = time.monotonic()
    body = pull(client, frame)
    assert time.monotonic() - t < 0.4
    assert body["status"] == 204 and wake(body) == clock() + 600
    time.sleep(0.8)
    assert wakes(client, frame)["status"] == 200


@pytest.mark.parametrize("broken", ["", "all"])
def test_a_frame_is_asked_to_come_back_only_once(env, monkeypatch, broken):
    client, app, _, clock, frame = env
    monkeypatch.setattr(editions, "WAIT_BLOOMIN8", 0.02)
    change(client, bloomin(client), on=True)
    app.state.editions.render.slow, app.state.editions.render.broken = 0.6, broken  # forever, for a frame
    assert wake(pull(client, frame)) == clock() + 600
    clock.advance(600)
    body = pull(client, frame)
    assert body["status"] == 204 and wake(body) == at("2026-12-02T05:30")


def test_more_frames_more_time(env):
    client, app, _, clock, _ = env
    for n in range(12):
        board(client, device=f"b-{n}")
        change(client, f"b-{n}", on=True)
    ahead(app)
    clock.t = at("2026-12-02T04:12")
    assert app.state.editions.ahead() == []
    clock.t = at("2026-12-02T04:14")  # 5 minutes, and one for each frame, before the first can ask
    jobs = app.state.editions.ahead()
    assert len(jobs) == 12 and all(j.result(20) for j in jobs)


# ---- 4:4:4, which nobody knows whether a Bloomin8 reads ----


def draws(client, frame, reads_full, n=[0]):  # noqa: B006
    """As the maker says: it fetches the picture, and reports only when it could show it."""
    n[0] += 1
    body = pull(client, frame, f"d{n[0]}")
    if body["status"] != 200:
        return "nothing", wake(body)
    full = picture(client, body).layer[0][1] == 1
    if reads_full or not full:
        shown(client, frame, f"d{n[0]}")
    return "4:4:4" if full else "4:2:0", wake(body)


def colour(client, id_):
    return client.get(f"/api/ui/devices/{id_}/morning").json()["colour"]


NEXT = "2026-12-02T05:30"


def test_a_frame_that_reads_full_colour_comes_back_once(env):
    client, app, _, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    assert colour(client, id_) == "untried"
    assert draws(client, frame, True) == ("4:4:4", clock() + 600)
    assert colour(client, id_) == "yes"
    clock.advance(600)
    assert draws(client, frame, True) == ("nothing", at(NEXT))
    clock.t = at(NEXT)
    ahead(app)
    assert draws(client, frame, True) == ("4:4:4", at("2026-12-03T05:30"))  # from now on one wake


def test_a_frame_that_never_reports_gets_the_same_page_halved(env, caplog):
    client, app, config, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    for _ in range(2):  # the first time it can be the network
        assert draws(client, frame, False) == ("4:4:4", clock() + 600)
        clock.advance(600)
    assert draws(client, frame, False) == ("4:2:0", at(NEXT))
    assert len(days(app)) == 1 and colour(client, id_) == "no" and "as 4:2:0 from now on" in caplog.text
    assert draws(client, frame, False)[0] == "nothing"
    clock.t = at(NEXT)
    ahead(app)
    assert draws(client, frame, False) == ("4:2:0", at("2026-12-03T05:30"))
    again = serve(config, clock)
    with TestClient(again, base_url=SERVER) as c2:
        assert colour(c2, id_) == "no"
    connect(client, id_)
    assert colour(client, id_) == "untried"  # connected again: another try


def test_a_frame_that_reports_a_failure_gets_the_same_page_halved(env):
    client, app, _, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    body = pull(client, frame, "p1")
    assert picture(client, body).layer[0][1] == 1 and wake(body) == clock() + 600
    shown(client, frame, "p1", success=0)
    assert colour(client, id_) == "untried"
    clock.advance(600)
    assert wake(pull(client, frame, "p2")) == clock() + 600
    shown(client, frame, "p2", success=0)
    assert colour(client, id_) == "no"
    clock.advance(600)
    assert draws(client, frame, False) == ("4:2:0", at(NEXT)) and len(days(app)) == 1


def test_one_download_that_was_cut_does_not_decide(env):
    client, _app, _, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    assert draws(client, frame, False)[0] == "4:4:4"  # all of it was sent, and not all of it came
    clock.advance(600)
    assert draws(client, frame, True) == ("4:4:4", clock() + 600)
    assert colour(client, id_) == "yes"
    clock.advance(600)
    assert draws(client, frame, True) == ("nothing", at(NEXT))


def test_a_picture_it_never_fetched_says_nothing_about_full_colour(env):
    client, _, _, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    assert wake(pull(client, frame, "p1")) == clock() + 600
    clock.advance(600)
    body = pull(client, frame, "p2")
    assert body["status"] == 200 and wake(body) == at(NEXT)  # it comes back soon once, not every ten minutes
    assert colour(client, id_) == "untried"


def test_when_full_colour_has_worked_one_failure_is_the_network(env):
    client, app, _, clock, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    draws(client, frame, True)
    for day, reads, kind, soon in ((2, False, "4:4:4", False), (3, True, "4:4:4", True), (4, False, "4:4:4", False),
                                   (5, False, "4:4:4", True)):  # fmt: skip
        clock.t = at(f"2026-12-0{day}T05:30")
        ahead(app)
        got = draws(client, frame, reads)
        assert got == (kind, clock() + 600 if soon else at(f"2026-12-0{day + 1}T05:30")), day
    clock.advance(600)
    assert draws(client, frame, False) == ("4:2:0", at("2026-12-06T05:30"))  # two in a row
    assert colour(client, id_) == "no"


def test_show_now_sends_full_colour_only_when_it_is_known_to_work(env):
    client, app, _, _, frame = env
    id_ = bloomin(client, full="")
    change(client, id_, on=True)
    for full, sampling in (("", 2), ("no", 2), ("yes", 1)):
        app.state.devices.get(id_).bloomin8.full = full
        before = len(frame.uploads)
        client.post(f"/api/ui/devices/{id_}/show")
        end = time.monotonic() + 10
        while len(frame.uploads) == before or devices(client)[id_]["bloomin8"]["show"]["state"] != "sent":
            assert time.monotonic() < end
            time.sleep(0.02)
        data = frame.uploads[-1][1]
        im = Image.open(io.BytesIO(data[data.index(b"\xff\xd8") :]))
        assert im.layer[0][1] == sampling
        assert draws(client, frame, False)[0] == "nothing"  # it is there: not again in the other kind


def test_a_photo_that_fails_says_nothing_about_pages(env):
    client, app, config, _, frame = env
    photo(config, "A/a.jpg")
    app.state.fill()
    id_ = bloomin(client, full="")
    body = pull(client, frame, "p1")
    assert body["status"] == 200 and picture(client, body)
    shown(client, frame, "p1", success=0)
    pull(client, frame, "p2")
    assert app.state.devices.get(id_).bloomin8.full == ""


# ---- the first page, and a frame that is removed ----


@pytest.mark.parametrize(("now", "change_at", "sleeps_until"), [
    ("2026-12-02T00:10", "05:30", "2026-12-02T05:30"), ("2026-12-02T10:00", "18:00", "2026-12-02T18:00"),
    ("2026-12-02T10:00", "05:30", "2026-12-03T05:30"), ("2026-12-01T23:30", "00:10", "2026-12-03T00:10"),
])  # fmt: skip
def test_the_first_page_is_todays(env, now, change_at, sleeps_until):
    client, app, _config, clock, _frame = env
    clock.t = at(now)
    board(client)
    change(client, "kitchen-a1b2c3", on=True, time=change_at)
    ahead(app)
    r = board(client)
    assert r.headers["x-page-day"] == "2026-12-02"
    assert clock() + int(r.headers["x-sleep-seconds"]) == at(sleeps_until)
    ahead(app)
    tag = r.headers["etag"]
    assert board(client, tag).status_code == 304 and len(days(app)) == 1  # and it stays


def test_a_first_page_before_its_time_is_made_again_then(env):
    client, app, _config, clock, _frame = env
    clock.t = at("2026-12-02T10:00")
    board(client)
    change(client, "kitchen-a1b2c3", on=True, time="18:00")
    first = board(client).headers["etag"]
    clock.t = at("2026-12-02T16:56")
    ahead(app)
    assert len(days(app)) == 2 and board(client, first).headers["x-page-day"] == "2026-12-02"
    clock.t = at("2026-12-02T18:00")
    ahead(app)
    r = board(client, first)
    assert r.status_code == 200 and r.headers["x-page-day"] == "2026-12-02" and len(days(app)) == 2
    assert clock() + int(r.headers["x-sleep-seconds"]) == at("2026-12-03T18:00")
    clock.t = at("2026-12-03T17:30")
    ahead(app)
    assert board(client).headers["x-page-day"] == "2026-12-03"


def test_show_now_is_todays_page_and_no_older_one_comes_back(env):
    client, app, _config, clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True, time="18:00")
    for day in (1, 2):
        clock.t = at(f"2026-12-0{day}T18:00")
        ahead(app)
        assert board(client).headers["x-page-day"] == f"2026-12-0{day}"
    clock.t = at("2026-12-03T10:00")
    assert board(client).headers["x-page-day"] == "2026-12-02"  # it has one: the day changes at 18:00
    assert client.post("/api/ui/devices/kitchen-a1b2c3/show").status_code == 202
    for t in ("10:00", "16:50", "16:56", "17:30", "18:00"):
        clock.t = at(f"2026-12-03T{t}")
        ahead(app)
        r = board(client)
        assert r.headers["x-page-day"] == "2026-12-03", t
    assert clock() + int(r.headers["x-sleep-seconds"]) == at("2026-12-04T18:00")


def test_a_frame_that_is_removed_while_its_page_is_made_leaves_nothing(env):
    client, app, config, _clock, _frame = env
    ed = app.state.editions
    board(client)
    change(client, "kitchen-a1b2c3", on=True, calendars=[{"name": "Emma", "ink": "blue", "url": SECRET}])
    ed.render.slow = 0.5
    jobs = ed.ahead()
    time.sleep(0.1)
    assert client.delete("/api/ui/devices/kitchen-a1b2c3").status_code == 200
    ed.sources.forgotten.clear()  # what was fetched after this has to go, too
    assert isinstance(jobs[0].exception(), editions.Gone)
    assert ed._issues == {} and ed.sources.forgotten == ["ics " + SECRET]
    assert not list((config.data_dir / "editions").glob("*.png"))


def test_files_that_nobody_knows_are_deleted_at_the_start(env):
    client, _app, config, clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True)
    assert board(client).status_code == 200
    folder = config.data_dir / "editions"
    mine = {p.name for p in folder.glob("*.png")}
    (folder / "sources").mkdir(exist_ok=True)
    left = [folder / f"{'0' * 20}.png", folder / f"{'1' * 20}.tmp", folder / "sources" / "ab.cd.tmp"]
    for p in left:
        p.write_bytes(b"x")
    with TestClient(serve(config, clock)):
        assert mine and {p.name for p in folder.glob("*.png")} == mine and not any(p.exists() for p in left)


# ---- the picture for a Bloomin8 ----


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_the_jpeg_is_what_the_frame_reads(env, orientation):
    client, _app, _config, _clock, frame = env
    change(client, bloomin(client, orientation), on=True)
    im = picture(client, wakes(client, frame))
    assert im.format == "JPEG" and im.size == (1200, 1600) and "progressive" not in im.info
    assert im.layer[0][1:3] == (1, 1)  # full colour
    a = np.asarray(im).astype(int)
    if orientation == "landscape":
        a = np.rot90(a)  # as it hangs
    off = np.abs(a - np.asarray(ink.nearest(Image.fromarray(a.astype(np.uint8)), Inks.SIX)).astype(int))
    assert off.max() < 40 and (a[5] < 10).all()  # the black band is at the top


def test_the_test_sheet(env):
    client, app, config, _clock, frame = env
    photo(config, "A/a.jpg")
    app.state.fill()
    for f in (config.cache_dir / "img").glob("*.jpg"):
        Image.new("RGB", (300, 400), (90, 120, 60)).save(f)
    id_ = bloomin(client)
    for like in ("full", "halved"):
        r = client.get(f"/api/ui/devices/{id_}/test-sheet?like={like}")
        im = Image.open(io.BytesIO(r.content))
        assert im.format == "JPEG" and im.size == (1200, 1600)
        assert im.layer[0][1] == (1 if like == "full" else 2)
    assert client.post(f"/api/ui/devices/{id_}/test-sheet", json={"like": "halved"}).status_code == 202
    end = time.monotonic() + 10
    while not frame.uploads:
        assert time.monotonic() < end
        time.sleep(0.02)
    assert client.get("/api/ui/devices/eo1/test-sheet").status_code == 409


@pytest.mark.parametrize("inks", list(Inks))
@pytest.mark.parametrize("size", [(800, 480), (480, 800), (1200, 1600)])
def test_the_test_sheet_is_in_exact_inks(inks, size):
    im = sheet.test_sheet(Panel(*size, inks), "exact inks", datetime(2026, 12, 1), None, exact=True)
    assert im.size == size and ink.only_inks(im, inks)
    assert ink.only_inks(sheet.notice(Panel(*size, inks), "Welcome", ["A long line of words " * 5]), inks)


# ---- boards ----


def board(client, has="", **more):
    q = {"device": "kitchen-a1b2c3", "size": "800x480", "inks": "six"} | more
    return client.get("/api/page", params=q, headers={"If-None-Match": has} if has else {})


def chunks(data):
    pos, out = 8, []
    while pos < len(data):
        n = int.from_bytes(data[pos : pos + 4])
        out.append((data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + n]))
        pos += 12 + n
    return out


def test_a_new_board_appears_by_itself(env):
    client, _app, _config, clock, _frame = env
    r = board(client, name="Kitchen", battery="80")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert int(r.headers["content-length"]) == len(r.content) and "x-page-day" not in r.headers
    d = devices(client)["kitchen-a1b2c3"]
    assert (d["name"], d["type"], d["orientation"], d["new"]) == ("Kitchen", "eink", "landscape", True)
    assert d["pull"] == {
        "kind": "board",
        "model": None,
        "inks": "six",
        "battery": 80,
        "wakes_at": clock() + HOUR,
        "shown": r.headers["etag"].strip('"'),
    }
    assert d["play"] is None and d["bloomin8"] is None
    assert board(client, r.headers["etag"]).status_code == 304  # the notice is there already
    assert settings(client, "kitchen-a1b2c3")["settings"]["display_seconds"] == 6 * HOUR


def test_a_boards_day(env):
    client, _app, _config, clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True)
    r = board(client)
    assert r.headers["x-page-day"] == "2026-12-01" and r.headers["x-sleep-seconds"] == str(17 * HOUR + 1800)
    tag = r.headers["etag"]
    assert len(tag) <= 40 and board(client).status_code == 200
    r = board(client, tag, why="button")
    assert r.status_code == 304 and not r.content and r.headers["x-sleep-seconds"] and r.headers["etag"] == tag
    clock.t = at("2026-12-02T05:10")
    r = board(client, tag)
    assert r.status_code == 200 and r.headers["x-page-day"] == "2026-12-02"
    assert int(r.headers["x-sleep-seconds"]) == DAY + 20 * 60


def test_the_same_as_json(env):
    client, _app, _config, _clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True)
    q = {"device": "kitchen-a1b2c3", "size": "800x480"}
    v = client.get("/api/page.json", params=q).json()
    assert v["new"] and v["day"] == "2026-12-01" and v["image_url"].startswith(f"{SERVER}/media/page/{v['page']}")
    assert client.get(v["image_url"]).content == board(client).content
    again = client.get("/api/page.json", params=q | {"page": v["page"]}).json()
    assert not again["new"] and again["page"] == v["page"]


def test_what_boards_send_is_checked(env):
    client, *_ = env
    for bad in ({"device": "Kitchen"}, {"device": "-a"}, {"size": "800"}, {"size": "9x9"}, {"inks": "red"}):
        assert board(client, **bad).status_code == 422
    id_ = bloomin(client)
    for taken in ("eo1", id_):
        r = board(client, device=taken)
        assert r.status_code == 409 and r.json()["detail"] and r.headers["x-sleep-seconds"] == "3600"
    for name in ("x.png", "0" * 20 + "-six.png", "..%2F..%2Fstate.json", "0" * 20 + "-six.jpg"):
        assert client.get(f"/media/page/{name}").status_code == 404


def test_the_png_is_the_panels_own_numbers(env):
    _client, *_ = env
    im = Image.new("RGB", (16, 2), ink.WHITE)
    for x, name in enumerate(("black", "white", "yellow", "red", "blue", "green")):
        im.paste(ink.NAMES[name], (x, 0, x + 1, 2))
    data = trmnl.png(im, Inks.SIX)
    parts = dict(chunks(data))
    assert parts[b"IHDR"] == b"\0\0\0\x10\0\0\0\x02\x04\x03\0\0\0" and b"tRNS" not in parts
    import zlib

    row = zlib.decompress(parts[b"IDAT"])[:9]
    assert row[0] == 0 and row[1:4] == bytes([0x01, 0x23, 0x56])  # as Spectra 6 counts its inks
    assert (np.asarray(Image.open(io.BytesIO(data)).convert("RGB")) == np.asarray(im)).all()


@pytest.mark.parametrize("inks", list(Inks))
@pytest.mark.parametrize("width", [800, 1200, 803])
def test_png_gives_the_picture_back(inks, width):
    names = ink.OF[inks]
    rng = np.random.default_rng(1)
    a = np.array([ink.NAMES[n] for n in names], np.uint8)[rng.integers(0, len(names), (50, width))]
    for grey8 in (False, True) if inks is not Inks.SIX else (False,):
        back = Image.open(io.BytesIO(trmnl.png(Image.fromarray(a), inks, grey8)))
        assert (np.asarray(back.convert("RGB")) == a).all()


# What the firmware (1.8.24) says it is, its panel, and its MAX_IMAGE_SIZE
MODELS = {
    "og": (800, 480, Inks.BW, 90_000),
    "xteink_x3": (792, 528, Inks.BW, 90_000),
    "og_gen2": (800, 480, Inks.BW, 90_000),  # it takes 750,000, and does not need it
    "reterminal_e1002": (800, 480, Inks.SIX, 750_000),
    "reterminal_e1004": (1200, 1600, Inks.SIX, 750_000),
    "m5_papers3": (960, 540, Inks.GREY4, 750_000),
    "x": (1872, 1404, Inks.GREY4, 750_000),
    "trmnl_frame": (2560, 1440, Inks.SIX, 5_500_000),
}


def noise(w, h, inks):
    """Every pixel by chance: no photo in dots is harder to pack."""
    each = np.array([ink.NAMES[n] for n in ink.OF[inks]], np.uint8)
    return Image.fromarray(each[np.random.default_rng(1).integers(0, len(each), (h, w))])


@pytest.mark.parametrize("model", MODELS)
def test_any_picture_fits_the_screens_limit(model, caplog):
    w, h, inks, most = MODELS[model]
    pull = trmnl.Pull("trmnl", trmnl.inks_of(model, False), model=model)
    assert pull.inks is inks and trmnl.most_bytes(pull) == most
    im = noise(w, h, inks)
    data = trmnl.fitted(im, inks, False, most)
    assert len(data) < most and not [r for r in caplog.records if r.name == "chairframe.trmnl"]
    assert (np.asarray(Image.open(io.BytesIO(data)).convert("RGB")) == np.asarray(im)).all()  # and nothing is lost


def test_a_picture_that_does_not_fit_gets_coarser(caplog):
    im = noise(1601, 1203, Inks.BW)
    data = trmnl.fitted(im, Inks.BW, False, 90_000)
    back = Image.open(io.BytesIO(data))
    assert len(data) < 90_000 and back.size == im.size and "takes 90000: sent in dots of 2" in caplog.text
    a = np.asarray(back.convert("L"))
    assert (a[::2, :-1:2] == a[::2, 1::2]).all() and abs(float(a.mean()) - 127) < 3  # as light as it was
    assert len(trmnl.fitted(im, Inks.BW, False, None)) > 200_000  # an e-reader: no limit
    trmnl.fitted(im, Inks.BW, False, 5000)
    assert "takes 5000: it will refuse it" in caplog.text


def test_the_limit_goes_with_the_pictures_address(env, caplog):
    client, app, *_ = env
    app.state.editions.render = lambda e, p: Page(noise(p.width, p.height, p.inks), [])
    t = Trmnl(client, "new_panel", (1600, 1200))  # a model from after this was written
    t.setup()
    change(client, "trmnl-aabbcc001122", on=True)
    v = t.wakes()
    assert v["image_url"].endswith("-bw-under90000.png") and t.picture.size == (1600, 1200)
    assert "sent in dots of 2" in caplog.text
    name = v["image_url"].rsplit("/", 1)[1]
    assert client.get(f"/media/page/{name.replace('90000', '80000')}").status_code == 404


def test_an_upright_page_is_turned_for_a_lying_panel(env):
    client, _app, _config, _clock, _frame = env
    board(client)
    body = {"name": "Kitchen", "type": "eink", "orientation": "portrait"}
    assert client.put("/api/ui/devices/kitchen-a1b2c3", json=body).status_code == 200
    v = change(client, "kitchen-a1b2c3", on=True)
    assert v["panel"] == {"width": 480, "height": 800, "inks": "six"}
    im = np.asarray(Image.open(io.BytesIO(board(client).content)).convert("RGB"))
    assert im.shape == (480, 800, 3) and (im[:, 790] == 0).all()  # its top is at the panel's right edge
    client.put("/api/ui/devices/kitchen-a1b2c3", json=body | {"orientation": "landscape"})
    im = np.asarray(Image.open(io.BytesIO(board(client).content)).convert("RGB"))
    assert (im[5] == 0).all() and not (im[:, 790] == 0).all()


def test_photos_when_the_page_is_off(env):
    client, app, config, _clock, _frame = env
    photo(config, "A/a.jpg")
    photo(config, "A/a_land.jpg", (1600, 1200))
    app.state.fill()
    for f in (config.cache_dir / "img").glob("*.jpg"):
        Image.new("RGB", (400, 300), (200, 60, 60)).save(f)
    board(client)
    r = board(client)
    assert r.status_code == 200 and int(r.headers["x-sleep-seconds"]) == 6 * HOUR + bloomin8.AFTER_CHANGE
    assert ink.only_inks(Image.open(io.BytesIO(r.content)), Inks.SIX)
    assert board(client, r.headers["etag"]).status_code == 304


class Dots:
    """In place of art.photo()."""

    def __init__(self, monkeypatch, seconds=0.0):
        self.made, self.seconds = [], seconds
        monkeypatch.setattr("chairframe.daily.art.photo", self)

    def __call__(self, path, size, inks, ppi):
        self.made.append(path.name)
        time.sleep(self.seconds)
        return Image.new("RGB", size, ink.RED)


def album(app, config, *names):
    for name in names:
        photo(config, f"A/{name}_land.jpg", (1600, 1200))
    app.state.fill()


def test_a_photo_that_takes_long_is_made_once_and_comes_later(env, monkeypatch):
    client, app, config, clock, _frame = env
    album(app, config, "a")
    dots = Dots(monkeypatch, 0.6)
    app.state.ink_jobs.wait = 0.1
    start = time.monotonic()
    for _ in range(3):
        r = board(client)
        assert r.status_code == 503 and r.headers["x-sleep-seconds"] == "600"
    assert board(client, device="hall-1").status_code == 503  # another screen of the same size
    assert time.monotonic() - start < 0.55 and len(dots.made) == 1
    t = Trmnl(client, "reterminal_e1002")
    t.setup()
    assert t.wakes()["refresh_rate"] == 600 and t.drawn == 1  # the welcome, until then
    time.sleep(0.8)
    clock.advance(600)
    assert board(client).status_code == 200 and len(dots.made) == 1


def test_a_screen_with_a_picture_keeps_it_until_the_photo_is_made(env, monkeypatch):
    client, app, config, clock, _frame = env
    album(app, config, "a", "b")
    dots = Dots(monkeypatch)
    tag = board(client).headers["etag"]
    clock.advance(6 * HOUR)
    dots.seconds, app.state.ink_jobs.wait = 0.4, 0.05
    r = board(client, tag)
    assert r.status_code == 304 and r.headers["etag"] == tag and r.headers["x-sleep-seconds"] == "600"
    time.sleep(0.6)
    clock.advance(600)
    assert board(client, tag).status_code == 200


def test_photos_are_made_before_screens_wake_for_them(env, monkeypatch):
    client, app, config, clock, _frame = env
    album(app, config, "a", "b", "c")
    dots = Dots(monkeypatch)
    tag = board(client).headers["etag"]
    assert app.state.photos_ahead() == []  # there is time
    for n in range(2, 5):
        clock.advance(6 * HOUR + bloomin8.AFTER_CHANGE - 900)
        for job in app.state.photos_ahead():
            job.result()
        assert len(dots.made) == min(n, 3) and app.state.photos_ahead() == []
        clock.advance(900)
        app.state.ink_jobs.wait = 0
        r = board(client, tag, why="timer")
        assert r.status_code == 200 and r.headers["etag"] != tag and len(dots.made) == min(n, 3)
        tag = r.headers["etag"]


def test_a_test_sheet_that_takes_long_comes_later(env, monkeypatch):
    client, app, _config, _clock, _frame = env
    board(client)
    real, seen = sheet.test_sheet, []

    def slow(*a, **k):
        seen.append(1)
        time.sleep(0.4)
        return real(*a, **k)

    monkeypatch.setattr(sheet, "test_sheet", slow)
    app.state.ink_jobs.wait = 0.05
    assert client.post("/api/ui/devices/kitchen-a1b2c3/test-sheet").status_code == 202
    assert board(client).headers["x-sleep-seconds"] == "600"
    end = time.monotonic() + 10
    while (r := board(client)).status_code != 200:
        assert time.monotonic() < end
        time.sleep(0.1)
    assert len(seen) == 1 and Image.open(io.BytesIO(r.content)).size == (800, 480)


def test_numbers_that_cannot_be_are_refused_before_anything_is_kept(env):
    client, _app, _config, _clock, _frame = env
    before = list(devices(client))
    for size in ("9999x9999", "4000x1001", "99x800", "800x50"):
        r = board(client, size=size)
        assert r.status_code == 422 and size in r.json()["detail"]
        assert client.get(f"/api/page.json?device=kitchen-a1b2c3&size={size}").status_code == 422
        t = Trmnl(client, size=size.split("x"))
        assert t.setup().status_code == 422 and t.display().status_code == 422
    assert board(client, ppi=1).status_code == board(client, ppi=601).status_code == 422
    huge = Trmnl(client, size=("9" * 5000, "9" * 5000))
    assert huge.setup().status_code == 422
    assert list(devices(client)) == before
    t = Trmnl(client, firmware="9" * 5000 + ".1.1")
    t.setup()
    t.slept = "9" * 5000
    assert t.display().status_code == 200
    assert board(client, size="2560x1440").status_code == 200


def test_strangers_cannot_fill_the_list(env):
    client, *_ = env
    answers = [board(client, device=f"x-{n}").status_code for n in range(20)]
    assert answers.count(200) == MAX_NEW and answers[-1] == 409
    assert "save or remove" in board(client, device="x-19").json()["detail"]
    assert board(client, device="x-0").status_code == 200  # those that are there go on
    client.put("/api/ui/devices/x-0", json={"name": "Hall"})
    assert board(client, device="x-19").status_code == 200


def test_a_clock_that_is_wrong_is_learned(env):
    client, app, _config, clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True)
    tag, slept = "", None
    for n in range(2, 9):
        r = board(client, tag, **({"why": "timer", "slept": slept} if slept else {}))
        assert r.status_code == 200 and r.headers["x-page-day"] == f"2026-12-0{n - 1}"
        tag, slept = r.headers["etag"], int(r.headers["x-sleep-seconds"])
        clock.advance(slept * 0.97)  # 3 % fast: 43 minutes a day
        off = clock() - at(f"2026-12-0{n}T05:30")
        assert abs(off) < (HOUR if n == 2 else 60)
        ahead(app)


# ---- screens with TRMNL's firmware ----

MAC = "AA:BB:CC:00:11:22"


class Trmnl:
    """Asks as firmware 1.8 does (docs in trmnl.py)."""

    def __init__(self, client, model="og", size=(800, 480), firmware="1.8.0"):
        self.client, self.token, self.slept = client, "", 900
        self.about = {"ID": MAC, "FW-Version": firmware, "Model": model, "RSSI": "-60",
                      "Width": str(size[0]), "Height": str(size[1])}  # fmt: skip
        self.cached, self.drawn = "", 0

    def setup(self):
        r = self.client.get("/api/setup", headers=self.about)
        self.token = r.json().get("api_key", "")
        return r

    def display(self, why="timer", **more):
        h = self.about | {"Access-Token": self.token, "Battery-Voltage": "3.95", "Update-Source": why}
        return self.client.get("/api/display", headers=h | {"Refresh-Rate": str(self.slept)} | more)

    def wakes(self, why="timer"):
        v = self.display(why).json()
        assert v["status"] == 0 and len(v["filename"]) <= 31 and not v["reset_firmware"] and not v["update_firmware"]
        self.slept = v["refresh_rate"]
        if v["filename"] != self.cached:
            r = self.client.get(v["image_url"])
            assert r.status_code == 200 and len(r.content) <= 90_000
            self.picture = Image.open(io.BytesIO(r.content))
            self.cached, self.drawn = v["filename"], self.drawn + 1
        return v


def test_a_trmnl_appears_by_itself_and_shows_the_page(env):
    client, _app, _config, clock, _frame = env
    t = Trmnl(client)
    v = t.setup().json()
    assert v["status"] == 200 and v["is_paired"] and v["friendly_id"] == "001122" and len(v["message"]) < 128
    assert Image.open(io.BytesIO(client.get(v["image_url"]).content)).size == (800, 480)
    t.wakes("power")
    d = devices(client)["trmnl-aabbcc001122"]
    assert d["name"] == "TRMNL 1122" and d["new"] and d["pull"]["battery"] == 68 and d["pull"]["inks"] == "bw"
    assert t.token not in client.get("/api/ui/devices").text
    change(client, d["id"], on=True)
    v = t.wakes("button")
    assert v["refresh_rate"] == 17 * HOUR + 1800 and t.picture.mode == "1" and t.picture.size == (800, 480)
    drawn = t.drawn
    t.wakes("button")
    assert t.drawn == drawn  # the same name: it does not draw it again
    clock.t = at("2026-12-02T05:20")
    t.wakes()
    assert t.drawn == drawn + 1


def test_its_token_is_checked(env):
    client, _app, _config, _clock, _frame = env
    t = Trmnl(client)
    assert t.display().status_code == 401  # it never asked to be added
    t.setup()
    first = t.token
    assert t.display().status_code == 200
    t.token = "wrong"
    assert t.display().status_code == 401
    t.setup()  # it was reset: the same screen, with the settings it had
    assert t.token == first and len(devices(client)) == 3
    assert client.delete("/api/ui/devices/trmnl-aabbcc001122").status_code == 200
    assert t.display().status_code == 200 and "trmnl-aabbcc001122" in devices(client)
    assert client.get("/api/display").status_code == 401
    assert client.get("/api/setup", headers={"ID": "../../x"}).status_code == 401


@pytest.mark.parametrize(
    ("model", "size", "inks", "mode"),
    [
        ("og", (800, 480), "bw", "1"),
        ("reterminal_e1002", (800, 480), "six", "P"),
        ("reterminal_e1004", (1200, 1600), "six", "P"),
        ("x", (1872, 1404), "grey4", "L"),
        ("something_new", (640, 384), "bw", "1"),
    ],
)
def test_every_model_gets_its_panels_inks(env, model, size, inks, mode):
    client, *_ = env
    t = Trmnl(client, model, size)
    t.setup()
    t.wakes()
    assert t.picture.size == size and t.picture.mode == mode and t.picture.format == "PNG"
    assert ink.only_inks(t.picture, Inks(inks))


def test_old_firmware_gets_a_bmp(env):
    client, *_ = env
    t = Trmnl(client, firmware="1.4.8")
    t.setup()
    v = t.wakes()
    data = client.get(v["image_url"]).content
    assert len(data) == 48_062 and data[:2] == b"BM" and data[28] == 1
    assert data[54:62] == b"\0\0\0\0\xff\xff\xff\0"  # black first in its table


def test_an_e_reader_gets_eight_bit_grey(env):
    client, *_ = env
    h = {"ID": MAC, "access-token": "abc", "png-width": "758", "png-height": "1024", "percent-charged": "55"}
    v = client.get("/api/display", headers=h).json()
    im = Image.open(io.BytesIO(client.get(v["image_url"]).content))
    assert im.mode == "L" and im.size == (758, 1024) and v["refresh_rate"] <= 99_999
    assert devices(client)["trmnl-aabbcc001122"]["pull"]["battery"] == 55


def test_its_log_goes_to_the_servers(env, caplog):
    client, *_ = env
    t = Trmnl(client)
    t.setup()
    lines = {"logs": [{"level": "error", "message": "no picture\nx"}, {"level": "info", "message": "fine"}, 3]}
    h = t.about | {"Access-Token": t.token}
    assert client.post("/api/log", json=lines, headers=h).status_code == 204
    assert "TRMNL 1122 says: no picture x" in caplog.text and "fine" not in caplog.text
    for body in (b"", b"[]", b"{", b'{"logs": 3}'):
        assert client.post("/api/log", content=body, headers=h).status_code == 204
    assert client.post("/api/log", content=b"x" * 300_000, headers=h).status_code == 413
    assert client.post("/api/log", json=lines, headers=h | {"Access-Token": "no"}).status_code == 204
    assert caplog.text.count("says:") == 1


def test_battery():
    assert [trmnl.percent(None, v) for v in ("4.2", "3.0", "3.95", "0", "x", None)] == [95, 0, 68, None, None, None]
    assert trmnl.percent("55.4", "3.0") == 55 and trmnl.percent("200", None) is None


# ---- the preview, and Home Assistant ----


def test_a_picture_of_tomorrows_page(env):
    client, app, _config, _clock, _frame = env
    id_ = bloomin(client, "landscape")
    change(client, id_, on=True, calendars=[{"name": "Emma", "ink": "red", "url": SECRET}])
    (c,) = client.get(f"/api/ui/devices/{id_}/morning").json()["calendars"]
    draft = {"place": "Oslo", "calendars": [{"id": c["id"], "name": "Emma", "ink": "blue"}]}
    r = client.post(f"/api/ui/devices/{id_}/morning/preview", json=draft)
    im = Image.open(io.BytesIO(r.content))
    assert im.format == "PNG" and im.size == (1600, 1200) and im.convert("RGB").getpixel((5, 5)) == ink.REAL["black"]
    day, how = app.state.editions.sources.asked[-1]
    assert day == date(2026, 12, 2) and how["place"] == "Oslo" and how["calendars"][0].url == SECRET
    assert app.state.devices.get(id_).morning.place == ""  # nothing is saved
    assert app.state.editions.latest(app.state.devices.get(id_)) is None
    app.state.editions.render.broken = "all"
    assert client.post(f"/api/ui/devices/{id_}/morning/preview", json={}).status_code == 503


WEATHER = {"condition": "rainy", "temperature": 4.0, "now": "2026-12-01T12:00:00+01:00", "hours": [
    {"time": "2026-12-01T13:00:00+01:00", "condition": "rainy", "temperature": 4.5}]}  # fmt: skip


def send(client, **body):
    return client.put("/api/morning", json=body, headers=KEY)


def test_events_from_home_assistant(env):
    client, app, config, clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True, language="en")
    assert client.put("/api/morning", json={"events": []}).status_code == 401
    events = [
        {"title": "Dentist", "start": "2026-12-02T13:30:00+01:00", "end": "2026-12-02T14:00:00+01:00",
         "calendar": "Emma"},
        {"title": "Trip", "start": "2026-11-30", "end": "2026-12-02", "ink": "red"},
        {"title": "Night bus", "start": "2026-12-01T22:00:00+00:00", "end": "2026-12-02T02:00:00+00:00"},
        {"title": "Ball", "start": "2026-12-01T17:00:00+01:00"},
    ]  # fmt: skip
    assert send(client, events=events, weather=WEATHER).json() == {"ok": True, "events": 4}
    wakes(client, frame)
    how = app.state.editions.sources.asked[-1][1]
    assert how["pushed_weather"].condition == "rainy"
    dentist, trip, bus, ball = how["pushed_events"]
    assert (dentist.who, dentist.ink, trip.ink) == ("Emma", "blue", "red")
    assert trip.start == datetime.fromisoformat("2026-11-30T00:00+01:00")  # all day: midnight to midnight
    assert trip.end == datetime.fromisoformat("2026-12-02T00:00+01:00")
    assert bus.start.hour == 23 and ball.end == ball.start
    # after a restart it is still there; when nothing comes for two days, the page says so
    again = serve(config, clock)
    with TestClient(again):
        assert again.state.editions._pushed == app.state.editions._pushed
    clock.t = at("2026-12-04T05:30")
    wakes(client, frame)
    assert app.state.editions.sources.asked[-1][1]["pushed_events"] is None
    trouble = app.state.editions.render.made[-1].trouble
    assert trouble == ["Home Assistant has sent no plans since 01.12. 12:00."]
    bad = {"title": "x", "start": "2026-12-01", "end": "2026-12-01T10:00:00+01:00"}
    assert send(client, events=[bad]).status_code == 422
    assert send(client, events=[{"title": "x", "start": "2026-12-01T10:00:00"}]).status_code == 422  # no offset


def test_the_page_says_when_home_assistant_stopped(env):
    client, app, _config, clock, _frame = env
    board(client)
    change(client, "kitchen-a1b2c3", on=True, language="en")
    send(client, events=[{"title": "Dentist", "start": "2026-12-03T13:30:00+01:00"}])
    for hours, says in ((2, False), (4, True), (47, True)):
        clock.t = at("2026-12-01T12:00") + hours * HOUR
        app.state.editions.again(app.state.devices.get("kitchen-a1b2c3"))()
        assert len(app.state.editions.sources.asked[-1][1]["pushed_events"]) == 1  # they are still used
        trouble = app.state.editions.render.made[-1].trouble
        assert trouble == (["Home Assistant has sent no plans since 01.12. 12:00."] if says else []), hours


def test_events_for_one_frame(env):
    client, app, _config, _clock, frame = env
    id_ = bloomin(client)
    change(client, id_, on=True)
    send(client, events=[{"title": "For all", "start": "2026-12-01"}])
    r = client.put(
        f"/api/morning?device={id_}", json={"events": [{"title": "Mine", "start": "2026-12-01"}]}, headers=KEY
    )
    assert r.status_code == 200
    wakes(client, frame)
    assert [p.title for p in app.state.editions.sources.asked[-1][1]["pushed_events"]] == ["Mine"]
    assert client.put("/api/morning?device=eo1", json={"events": []}, headers=KEY).status_code == 409


def test_a_camera_file_name_is_no_title():
    for name in ("IMG_2041", "DSC01234", "PXL_20260704_101112", "20260704", "IMG-20260704-WA0012"):
        assert editions._title(name) == "", name
    assert editions._title("Hytta i Lofoten") == "Hytta i Lofoten"


def test_the_photo_is_not_one_from_lately(env):
    client, app, config, clock, frame = env
    for n in range(6):
        photo(config, f"A/p{n}.jpg", color=(40 * n, 90, 120))
    app.state.fill()
    for f in (config.cache_dir / "img").glob("*.jpg"):
        Image.new("RGB", (300, 400), (90, 120, 60)).save(f)
    change(client, bloomin(client), on=True)
    for n in range(1, 7):
        clock.t = at(f"2026-12-0{n}T05:30")
        wakes(client, frame)
    used = [e.photo.path for e in app.state.editions.render.made]
    assert len(used) == 6 and len(set(used)) == 6
