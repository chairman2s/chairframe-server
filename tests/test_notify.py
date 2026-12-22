"""Notifications: the queue, the cycle holding still while one shows, and the HTTP side."""

import io
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image

from chairframe import notecard
from chairframe.app import create_app
from chairframe.catalog import Catalog
from chairframe.cycle import Cycle
from chairframe.notify import MAX_WAITING, Notes, QueueFull
from chairframe.player import Player

KEY = {"Authorization": "Bearer s3cret"}

# ---- the queue ----


def test_a_notification_waits_until_the_frame_asks():
    clock = Clock()
    notes = Notes(clock)
    note, place = notes.post("Washing machine done", seconds=60)
    assert place == 1 and notes.showing() is None  # the frame has not asked: its screen may be asleep
    clock.advance(3600)
    assert notes.showing(start=True) is note and note.shown_at == clock()  # the full minute, from now
    clock.advance(59)
    assert notes.showing() is note
    clock.advance(1)
    assert notes.showing(start=True) is None


def test_queue_order_urgent_first_and_a_limit():
    notes = Notes(Clock())
    notes.post("a")
    notes.post("b")
    _, place = notes.post("door", urgent=True)
    assert place == 1
    assert [n.message for n in notes.waiting()] == ["door", "a", "b"]
    for i in range(MAX_WAITING - 3):
        notes.post(f"x{i}")
    with pytest.raises(QueueFull):
        notes.post("one too many")


def test_a_tag_replaces_and_clears():
    clock = Clock()
    notes = Notes(clock)
    notes.post("Washer: 10 min left", tag="washer", seconds=600)
    first = notes.showing(start=True)
    clock.advance(30)
    _, place = notes.post("Washer: 9 min left", tag="washer", seconds=600)
    now = notes.showing()
    assert place == 0 and now.message == "Washer: 9 min left" and now.shown_at == first.shown_at
    assert now.look != first.look  # a new picture for the new text
    notes.post("other")
    assert notes.clear("washer") == 1 and notes.showing() is None
    assert notes.clear() == 1 and notes.waiting() == []


# ---- the cycle holds still ----


def test_cycle_hold_keeps_the_time_left():
    clock = Clock()
    c = Cycle(100, now=clock, rng=random.Random(1))
    c.sync(["a", "b", "c"])
    first = c.current().id
    clock.advance(40)
    c.hold()
    clock.advance(500)  # far past its display time
    assert c.current().id == first and c.current().remaining == 60
    c.release()
    assert c.current().id == first and c.current().remaining == 60
    clock.advance(60)
    assert c.current().id != first


def test_cycle_release_at_the_real_end():
    clock = Clock()
    c = Cycle(100, now=clock, rng=random.Random(1))
    c.sync(["a", "b"])
    clock.advance(10)
    c.hold()
    clock.advance(60)
    end = clock()
    clock.advance(50)  # noticed later (the frame slept)
    c.release(at=end)
    assert c.current().remaining == pytest.approx(40)  # 90 left at the hold, 50 of them since it ended


# ---- the card ----


def test_card_is_a_portrait_jpeg_with_a_dark_band(tmp_path):
    art = tmp_path / "art.jpg"
    Image.new("RGB", (900, 1600), (250, 250, 250)).save(art)
    data = notecard.card(art, "Someone is at the door", "word " * 400)  # far too long: cut with …
    (tmp_path / "c.jpg").write_bytes(data)
    with Image.open(tmp_path / "c.jpg") as im:
        assert im.format == "JPEG" and im.size == (1080, 1920)
        assert im.getpixel((540, 200))[0] > 200  # the art above
        assert im.getpixel((20, 1900))[0] < 80  # the band below: dark, a little of the art through
    assert notecard.card(None, "", "x")  # no art: on black


# ---- HTTP ----


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path, notify_key="s3cret")
    clock = Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    for rel in ("A/one.jpg", "A/two.jpg", "A/three.jpg"):
        add(config, rel)
    catalog.rescan()
    catalog.run_pending()
    with TestClient(create_app(config, catalog=catalog, player=player, background=False)) as client:
        yield client, clock


def test_posting_needs_the_key(env):
    client, _ = env
    assert client.post("/api/notify", json={"message": "hi"}).status_code == 401
    assert (
        client.post("/api/notify", json={"message": "hi"}, headers={"Authorization": "Bearer nope"}).status_code == 401
    )
    assert client.post("/api/notify", json={"message": ""}, headers=KEY).status_code == 422


def test_notifications_are_off_without_a_key(tmp_path):
    config = make_config(tmp_path)
    with TestClient(create_app(config, background=False)) as client:
        assert client.post("/api/notify", json={"message": "hi"}, headers=KEY).status_code == 503


def test_a_notification_shows_over_the_art_then_the_art_comes_back(env):
    client, clock = env
    art = client.get("/api/frame/state").json()
    clock.advance(100)  # 800 s of the art's 900 left
    r = client.post("/api/notify", json={"title": "Door", "message": "Someone rang", "seconds": 30}, headers=KEY)
    assert r.status_code == 200 and r.json()["place"] == 1
    st = client.get("/api/frame/state").json()
    assert st["item"]["id"].startswith("note-") and st["remaining_ms"] == 30_000
    assert st["next"]["id"] == art["item"]["id"]  # fetched ahead for the way back
    assert client.get(st["item"]["url"]).status_code == 200
    ui = client.get("/api/ui/status").json()["notification"]
    assert ui["showing"]["title"] == "Door" and ui["waiting"] == 0
    clock.advance(30)
    back = client.get("/api/frame/state").json()
    assert back["item"]["id"] == art["item"]["id"] and back["remaining_ms"] == 800_000


def test_next_dismisses_a_notification_and_the_art_stays(env):
    client, clock = env
    art = client.get("/api/frame/state").json()["item"]["id"]
    client.post("/api/notify", json={"message": "x"}, headers=KEY)
    assert client.get("/api/frame/state").json()["item"]["id"].startswith("note-")
    clock.advance(5)
    client.post("/api/now/next")
    assert client.get("/api/frame/state").json()["item"]["id"] == art


def test_clearing_by_tag(env):
    client, _ = env
    client.post("/api/notify", json={"message": "x", "tag": "door"}, headers=KEY)
    client.get("/api/frame/state")
    assert client.delete("/api/notify/door", headers=KEY).json() == {"cleared": 1}
    assert not client.get("/api/frame/state").json()["item"]["id"].startswith("note-")
    assert client.delete("/api/notify/door", headers=KEY).json() == {"cleared": 0}


def test_seconds_until_done_counts_what_is_ahead():
    clock = Clock()
    notes = Notes(clock)
    notes.post("a", seconds=60)
    notes.showing(start=True)
    clock.advance(20)
    notes.post("b", seconds=30)
    notes.post("door", seconds=45, urgent=True, tag="door")
    assert notes.seconds_until_done("door") == 40 + 45  # ahead of b, behind the one showing


def test_an_urgent_notification_wakes_the_frame(tmp_path, monkeypatch):
    from chairframe import frame_agent

    sent = []
    monkeypatch.setattr(frame_agent, "send_later", lambda *a, **kw: sent.append((a, kw)))
    config = make_config(tmp_path, notify_key="s3cret", frame_token="tok", frame_address="192.168.1.41")
    with TestClient(create_app(config, background=False)) as client:
        client.post("/api/notify", json={"message": "door", "seconds": 30, "urgent": True}, headers=KEY)
        client.post("/api/notify", json={"message": "not urgent"}, headers=KEY)
    # the urgent one: lit for its 30 s and the 10 s it takes; the other: no poke, the frame has not polled
    assert sent == [(("192.168.1.41", "tok", "wake"), {"seconds": "40"})]


def _png(color, size=(1600, 900)):
    import base64
    import io

    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def test_a_picture_shows_instead_of_the_art(env, tmp_path):
    client, clock = env
    art = client.get("/api/frame/state").json()["item"]["id"]
    r = client.post("/api/notify", json={"picture": _png((0, 200, 0)), "seconds": 20}, headers=KEY)
    assert r.status_code == 200
    st = client.get("/api/frame/state").json()
    assert st["item"]["id"].startswith("note-") and st["remaining_ms"] == 20_000
    (tmp_path / "card.jpg").write_bytes(client.get(st["item"]["url"]).content)
    with Image.open(tmp_path / "card.jpg") as im:
        assert im.size == (1080, 1920)
        mid, low = im.getpixel((540, 960)), im.getpixel((540, 1850))
        assert mid[1] > 150 and mid[0] < 80  # the picture, in the middle
        assert low[1] < 150  # landscape: the blurred, darker fill below it, and no band without text
    assert client.get("/api/ui/status").json()["notification"]["showing"]["picture"] is True
    clock.advance(20)
    assert client.get("/api/frame/state").json()["item"]["id"] == art


def test_a_picture_with_a_caption_and_bad_pictures(env):
    client, _ = env
    ok = client.post("/api/notify", json={"picture": _png((200, 0, 0)), "title": "Door"}, headers=KEY)
    assert ok.status_code == 200
    assert client.post("/api/notify", json={"picture": "bm90IGEgcGljdHVyZQ=="}, headers=KEY).status_code == 422
    assert client.post("/api/notify", json={"picture": "%%%"}, headers=KEY).status_code == 422
    assert client.post("/api/notify", json={"title": "only a title"}, headers=KEY).status_code == 422


WEATHER = {
    "condition": "partlycloudy",
    "temperature": -2.6,
    "now": "2026-12-09T13:20:00+01:00",
    "location": "Hjemme",
    "high": 3,
    "low": -4,
    "wind_speed": 4.2,
    "hours": [{"time": f"2026-12-09T{14 + i}:00:00+01:00", "condition": "rainy", "temperature": 1 - i,
               "precipitation": 0.4} for i in range(8)],
    "days": [{"time": f"2026-12-{9 + i:02d}T12:00:00+01:00", "condition": c, "high": 3 - i, "low": -4 - i}
             for i, c in enumerate(["partlycloudy", "rainy", "snowy", "sunny", "fog"])],
    "seconds": 30,
}  # fmt: skip


def test_the_weather_picture(env, tmp_path):
    client, clock = env
    art = client.get("/api/frame/state").json()["item"]["id"]
    r = client.post("/api/weather", json=WEATHER, headers=KEY)
    assert r.status_code == 200 and r.json()["tag"] == "weather"
    st = client.get("/api/frame/state").json()
    assert st["item"]["id"].startswith("note-") and st["remaining_ms"] == 30_000
    (tmp_path / "w.jpg").write_bytes(client.get(st["item"]["url"]).content)
    with Image.open(tmp_path / "w.jpg") as im:
        assert im.size == (1080, 1920)
    again = client.post("/api/weather", json={**WEATHER, "temperature": 5}, headers=KEY).json()
    assert again["place"] == 0  # the same tag: the one showing is brought up to date
    clock.advance(30)
    assert client.get("/api/frame/state").json()["item"]["id"] == art
    assert client.post("/api/weather", json=WEATHER).status_code == 401


def test_the_cards_are_drawn_in_the_frame_s_shape(env, monkeypatch):
    from chairframe import skycard, weathercard

    client, _ = env
    sizes = []
    real_weather, real_sky = weathercard.card, skycard.card
    monkeypatch.setattr(weathercard, "card", lambda w, size: sizes.append(size) or real_weather(w, size))
    monkeypatch.setattr(skycard, "card", lambda v, size: sizes.append(size) or real_sky(v, size))
    sky = {"latitude": 59.9, "longitude": 10.7, "now": "2026-12-11T23:00:00+01:00"}
    for device in ("eo1", "landscape"):
        assert client.post(f"/api/weather?device={device}", json=WEATHER, headers=KEY).status_code == 200
        assert client.post(f"/api/sky?device={device}", json=sky, headers=KEY).status_code == 200
    assert sizes == [(1080, 1920), (1080, 1920), (1920, 1200), (1920, 1200)]


def test_weather_with_little_data_and_odd_conditions():
    from datetime import datetime

    from chairframe import weathercard

    now = datetime(2026, 12, 9, 22, 0)
    for c in [*weathercard.CONDITIONS, "something-new"]:
        for size in ((1080, 1920), (1920, 1200)):
            with Image.open(io.BytesIO(weathercard.card(weathercard.Weather(c, 0.4, now, daytime=False), size))) as im:
                assert im.size == size


def test_the_sky_picture(env):
    client, _ = env
    sky = {"latitude": 59.9, "longitude": 10.7, "now": "2026-12-11T23:00:00+01:00", "seconds": 30}
    assert client.post("/api/sky", json=sky, headers=KEY).json()["tag"] == "sky"
    assert client.get("/api/frame/state").json()["item"]["id"].startswith("note-")
    assert client.get("/api/ui/status").json()["notification"] == {
        "showing": {"title": "", "message": "", "picture": True, "ends_at": pytest.approx(0, abs=1e12)},
        "waiting": 0,
    }
    assert client.post("/api/sky", json={**sky, "now": "2026-12-11T23:00:00"}, headers=KEY).status_code == 422
    assert client.post("/api/sky", json={**sky, "latitude": 91}, headers=KEY).status_code == 422
    assert client.post("/api/sky", json=sky).status_code == 401
