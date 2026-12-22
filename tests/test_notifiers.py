"""Notifications on every type of device: one API, and each type shows them its own way or says why it cannot."""

import io
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image
from test_notify import _png

from chairframe.app import create_app
from chairframe.catalog import Catalog
from chairframe.features import DeviceType, unsupported
from chairframe.notifiers import NOTIFIERS
from chairframe.player import Player

KEY = {"Authorization": "Bearer k"}


@pytest.fixture
def env(tmp_path):
    config, clock = make_config(tmp_path, notify_key="k"), Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    for rel in ("A/one.jpg", "A/two.jpg"):
        add(config, rel)
    catalog.rescan()
    catalog.run_pending()
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    with TestClient(create_app(config, catalog=catalog, player=player, clock=clock, background=False)) as client:
        # a portrait one, so that it plays the same files as the EO1
        client.post("/api/ui/devices", json={"name": "Hall", "orientation": "portrait"})
        client.post("/api/ui/devices", json={"name": "Ink", "type": "eink"})
        yield client, clock


def ask(client, device="hall", more="&notes=1"):
    return client.get(f"/api/frame/state?client=page&device={device}&scr=800x1280{more}").json()


def post(client, device="hall", **body):
    return client.post(f"/api/notify?device={device}", json={"message": "Someone rang", **body}, headers=KEY)


def test_every_type_shows_them_or_says_why_not(env):
    client, _ = env
    for t in DeviceType:
        assert (t in NOTIFIERS) != bool(unsupported(t, "notifications")), t
    r = post(client, "ink")
    assert r.status_code == 409 and "E-ink" in r.json()["detail"]
    assert post(client, "nobody").status_code == 404
    assert client.post("/api/notify?device=hall", json={"message": "x"}).status_code == 401


def test_the_page_gets_the_text_and_the_art_plays_on(env):
    client, clock = env
    art = ask(client)
    clock.advance(100)
    assert post(client, title="Door", seconds=30).json()["place"] == 1
    st = ask(client)
    note = st["notification"]
    assert (note["title"], note["message"], note["left_ms"]) == ("Door", "Someone rang", 30_000)
    assert st["item"] == art["item"] and st["remaining_ms"] == 30_000 and "overlay" not in st
    assert "notification" not in client.get("/api/frame/state").json()  # the EO1 has nothing to do with it
    clock.advance(30)
    st = ask(client)
    assert "notification" not in st and st["item"] == art["item"] and st["remaining_ms"] == 800_000


def test_it_waits_while_nobody_can_see_the_page(env):
    client, clock = env
    post(client, seconds=30)
    assert "notification" not in ask(client, more="")  # behind the dashboard, or the screen is off
    clock.advance(3600)
    assert ask(client)["notification"]["left_ms"] == 30_000


def test_closed_on_the_frame(env):
    client, _ = env
    post(client, tag="a")
    post(client, message="second", tag="b")
    first = ask(client)["notification"]["id"]
    second = ask(client, more=f"&notes=1&done={first}")["notification"]
    assert second["message"] == "second"
    assert ask(client, more=f"&notes=1&done={first}")["notification"]["id"] == second["id"]  # said twice: once


@pytest.mark.parametrize(("orientation", "size"), [("portrait", (1080, 1920)), ("landscape", (1920, 1200))])
def test_a_picture_takes_the_arts_place_in_the_frames_shape(env, orientation, size):
    client, _ = env
    client.put("/api/ui/devices/hall", json={"orientation": orientation})
    post(client, message="", title="Front door", picture=_png((0, 200, 0)))
    st = ask(client)
    assert st["item"]["id"].startswith("note-") and st["notification"]["title"] == "Front door"
    with Image.open(io.BytesIO(client.get(st["item"]["url"]).content)) as im:
        assert im.size == size
        assert im.getpixel((size[0] // 2, size[1] // 2))[1] > 150  # no band: the page draws the text


def test_a_page_that_follows_the_eo1_only_looks_on(env):
    client, _ = env
    client.post("/api/notify", json={"message": "for the EO1"}, headers=KEY)
    note = ask(client, "eo1")
    assert "notification" not in note and not note["item"]["id"].startswith("note-")
    assert client.get("/api/frame/state").json()["item"]["id"].startswith("note-")


def test_clearing_on_one_or_on_all(env):
    client, _ = env
    for device in ("hall", "eo1"):
        post(client, device, tag="washer")
    assert client.delete("/api/notify/washer?device=hall", headers=KEY).json() == {"cleared": 1}
    post(client, tag="washer")
    assert client.delete("/api/notify/washer", headers=KEY).json() == {"cleared": 2}
    post(client)
    assert client.delete("/api/notify", headers=KEY).json() == {"cleared": 1}


def test_switched_off_or_turned_into_a_type_that_cannot(env):
    client, _ = env
    client.put("/api/ui/settings?device=hall", json={"notifications": False})
    assert post(client).json()["place"] is None
    client.put("/api/ui/settings?device=hall", json={"notifications": True})
    post(client)
    client.put("/api/ui/devices/hall", json={"type": "eink"})
    assert client.get("/api/ui/status?device=hall").json()["notification"]["waiting"] == 0


def test_an_urgent_one_for_another_frame_does_not_wake_the_eo1(tmp_path, monkeypatch):
    from chairframe import frame_agent

    sent = []
    monkeypatch.setattr(frame_agent, "send_later", lambda *a, **kw: sent.append(a))
    config = make_config(tmp_path, notify_key="k", frame_token="tok", frame_address="192.168.1.41")
    with TestClient(create_app(config, background=False)) as client:
        assert post(client, "landscape", urgent=True).status_code == 200
    assert sent == []


def test_weather_and_sky_go_to_the_chosen_frame(env):
    client, _ = env
    sky = {"latitude": 59.9, "longitude": 10.7, "now": "2026-12-11T23:00:00+01:00"}
    assert client.post("/api/sky?device=hall", json=sky, headers=KEY).json()["tag"] == "sky"
    weather = {"condition": "sunny", "temperature": 1, "now": "2026-12-11T12:00:00+01:00"}
    assert client.post("/api/weather?device=hall", json=weather, headers=KEY).json()["place"] == 2
    assert ask(client)["item"]["id"].startswith("note-")
