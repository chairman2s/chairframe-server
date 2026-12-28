"""Devices: who is asking, each one's own show and features, and that the EO1 and the first landscape frame go on as
before (devices.py, features.py)."""

import json
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient

from chairframe.app import create_app
from chairframe.catalog import Catalog
from chairframe.devices import MAX_DEVICES, MAX_NEW
from chairframe.models import Kind, Orientation, Rendition
from chairframe.player import Player

KEY = {"Authorization": "Bearer k"}
EO1, WIDE = "/api/frame/state?scr=1080x1920", "/api/frame/state?scr=1280x800"


def serve(config, clock):
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    wide = Player(config, catalog, clock=clock, occasions=player.occasions, orientation=Orientation.LANDSCAPE)
    app = create_app(config, catalog=catalog, player=player, landscape=wide, clock=clock, background=False)
    app.state.fill = lambda *rels: ([add(config, r) for r in rels], catalog.rescan(), catalog.run_pending())
    return app


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path, notify_key="k")
    app = serve(config, Clock())
    with TestClient(app) as client:
        yield client, app.state.fill, config


def ask(client, device, scr="1280x800", **more):
    extra = "".join(f"&{k}={v}" for k, v in more.items())
    return client.get(f"/api/frame/state?client=page&scr={scr}&device={device}{extra}").json()


def devices(client):
    return {d["id"]: d for d in client.get("/api/ui/devices").json()["devices"]}


def settings(client, device, **change):
    r = client.put(f"/api/ui/settings?device={device}", json=change)
    assert r.status_code == 200
    return r.json()


def test_the_two_that_are_always_there(env):
    client, *_ = env
    d = devices(client)
    assert list(d) == ["eo1", "landscape"]
    assert d["eo1"]["type"] == "eo1" and d["eo1"]["play"] is None and "clock" in d["eo1"]["cannot"]
    assert d["landscape"]["type"] == "lcd" and d["landscape"]["play"] == "/play?device=landscape"
    assert all(x["builtin"] and not x["new"] and x["seen_at"] is None for x in d.values())


def test_a_name_typed_by_hand_takes_nothing_over(env):
    client, *_ = env
    ask(client, "kitchen")
    d = devices(client)
    assert d["kitchen"]["new"] and d["landscape"]["seen_at"] is None


def test_the_first_landscape_frame_that_says_who_it_is_keeps_its_settings(env):
    client, fill, _ = env
    fill("A/land.jpg")
    client.put("/api/ui/settings?orientation=landscape", json={"display_seconds": 60, "clock": True})
    assert ask(client, "app-1234", name="Exibel")["overlay"]["clock"] is True
    d = devices(client)
    assert len(d) == 2 and d["landscape"]["screen"] == "1280x800" and d["landscape"]["seen_at"]
    ask(client, "app-5678", name="Kitchen%20%20tablet")  # the next one is its own device
    d = devices(client)
    assert d["app-5678"]["name"] == "Kitchen tablet" and d["app-5678"]["new"] and d["app-5678"]["type"] == "lcd"
    assert ask(client, "app-5678")["overlay"] is None


def test_a_portrait_screen_never_takes_over_the_eo1(env):
    client, *_ = env
    ask(client, "hall", scr="800x1280")
    d = devices(client)
    assert d["hall"]["orientation"] == "portrait" and d["eo1"]["seen_at"] is None


def test_a_new_one_shows_pictures_at_once_and_has_its_own_show(env):
    client, fill, _ = env
    fill("A/land1.jpg", "A/land2.jpg", "B/land3.jpg")
    ask(client, "app-first")
    assert ask(client, "second")["item"]
    client.post("/api/ui/albums/A?device=second", json={"enabled": False})
    settings(client, "second", display_seconds=60)
    assert ask(client, "second")["item"]["title"] == "land3"
    other = client.get("/api/ui/status?orientation=landscape").json()
    assert other["settings"]["display_seconds"] == 900 and other["albums"][0]["enabled"]
    before = client.get(WIDE).json()["item"]
    client.post("/api/now/next?device=second")
    assert client.get(WIDE).json()["item"] == before


def test_requests_without_a_name_go_by_shape(env):
    client, fill, _ = env
    fill("A/tall.jpg", "A/land.jpg")
    ask(client, "app-first")
    for bad in ("", "&device=", "&device=No%20Such", "&device=../x", "&device=" + "a" * 41):
        assert client.get(EO1 + bad).json()["item"]["title"] == "tall"
        assert client.get(WIDE + bad).json()["item"]["title"] == "land"
    assert len(devices(client)) == 2


def test_all_of_it_survives_a_restart(env):
    client, fill, config = env
    fill("A/land.jpg")
    ask(client, "app-1")
    ask(client, "app-2", name="Hall")
    settings(client, "app-2", display_seconds=120, special_days=False)
    client.put("/api/ui/devices/landscape", json={"name": "Living room"})
    with TestClient(serve(config, Clock())) as again:
        d = devices(again)
        assert list(d) == ["eo1", "landscape", "app-2"] and d["landscape"]["name"] == "Living room"
        assert d["app-2"]["name"] == "Hall" and d["app-2"]["new"] and not d["app-2"]["features"]["special_days"]
        assert again.get("/api/ui/status?device=app-2").json()["settings"]["display_seconds"] == 120
        ask(again, "app-1")  # still the living room, not a new one
        assert len(devices(again)) == 3


def test_an_older_servers_state_is_kept(tmp_path):
    config = make_config(tmp_path)
    config.data_dir.mkdir(parents=True, exist_ok=True)
    old = {"display_seconds": 60, "transition_seconds": 1.0, "clock": True, "night": True, "night_from": "22:00"}
    for name in ("state.json", "state-landscape.json"):
        p = Player(config, Catalog(config))
        data = {"format": 1, "albums": {"A": False}, "settings": old, "cycle": p.cycle.to_dict()}
        (config.data_dir / name).write_text(json.dumps(data))
    with TestClient(serve(config, Clock())) as client:
        st = client.get("/api/ui/status?device=landscape").json()
        assert st["settings"]["display_seconds"] == 60 and st["device"]["features"]["videos"]
        assert client.get("/api/frame/screen?scr=1280x800").json()["night"] == {"from": "22:00", "to": "07:00"}
        # stored for the EO1 too, but it cannot
        assert client.get("/api/frame/screen?scr=1080x1920").json()["night"] is None


@pytest.mark.parametrize("text", ["", "{", "[]", '{"format": 1}', '{"format": 1, "devices": [{"id": "../x"}, 3]}'])
def test_a_damaged_file_costs_no_frame_its_pictures(tmp_path, text):
    config = make_config(tmp_path)
    config.data_dir.mkdir(parents=True, exist_ok=True)
    (config.data_dir / "devices.json").write_text(text)
    with TestClient(serve(config, Clock())) as client:
        assert list(devices(client)) == ["eo1", "landscape"]


def test_add_change_remove(env):
    client, _, config = env
    r = client.post("/api/ui/devices", json={"name": " Kjøkken  2 "})
    assert r.status_code == 201 and r.json()["added"] == "kjokken-2"
    assert client.post("/api/ui/devices", json={"name": "Kjøkken 2"}).json()["added"] == "kjokken-2-2"
    assert devices(client)["kjokken-2"]["name"] == "Kjøkken 2"
    settings(client, "kjokken-2", display_seconds=60)
    state = config.data_dir / "state-device-kjokken-2.json"
    assert state.exists()
    ask(client, "app-first")
    ask(client, "came-by-itself")
    r = client.put("/api/ui/devices/came-by-itself", json={"name": "Hall", "orientation": "portrait"})
    d = devices(client)["came-by-itself"]
    assert r.status_code == 200 and d["name"] == "Hall" and not d["new"] and d["orientation"] == "portrait"
    assert client.delete("/api/ui/devices/kjokken-2").status_code == 200
    assert "kjokken-2" not in devices(client) and not state.exists()
    assert client.get("/api/ui/status?device=kjokken-2").status_code == 404


def test_what_cannot_be_changed(env):
    client, *_ = env
    for id_ in ("eo1", "landscape"):
        assert client.delete(f"/api/ui/devices/{id_}").status_code == 409
    for id_, change in (
        ("eo1", {"type": "lcd"}),
        ("eo1", {"orientation": "landscape"}),
        ("landscape", {"orientation": "portrait"}),
        ("landscape", {"name": "  "}),
        ("landscape", {"name": "x" * 61}),
        ("landscape", {"type": "toaster"}),
    ):
        assert client.put(f"/api/ui/devices/{id_}", json=change).status_code == 422, change
    assert client.put("/api/ui/devices/nobody", json={}).status_code == 404
    assert client.delete("/api/ui/devices/nobody").status_code == 404


def test_the_number_of_devices_has_a_limit(env):
    client, fill, _ = env
    fill("A/land.jpg")
    for i in range(MAX_NEW + 5):  # anything on the network can ask
        assert ask(client, f"d{i}")["item"]
    assert len(devices(client)) == 2 + MAX_NEW
    assert client.put("/api/ui/devices/d0", json={"name": "Kitchen"}).status_code == 200  # people know this one
    assert ask(client, "e0")["item"] and ask(client, "e1")["item"]
    assert len(devices(client)) == 3 + MAX_NEW
    for i in range(MAX_DEVICES - len(devices(client))):
        assert client.post("/api/ui/devices", json={"name": f"f{i}"}).status_code == 201
    client.put("/api/ui/devices/d1", json={"name": "Hall"})
    assert ask(client, "e2")["item"] and len(devices(client)) == MAX_DEVICES
    assert client.post("/api/ui/devices", json={"name": "One more"}).status_code == 422


def test_without_videos(env):
    client, fill, _ = env
    fill("A/land.jpg", "A/land_vid.mp4", "A/land2_vid.mp4")
    assert settings(client, "landscape", videos=False)["albums"][0]["ready"] == 1
    for _ in range(3):
        assert client.get(WIDE).json()["item"]["type"] == "image"
        client.post("/api/now/next?device=landscape")
    assert settings(client, "landscape", videos=True)["albums"][0]["ready"] == 3


def test_an_e_ink_frame_gets_stills_only(env):
    client, fill, _ = env
    fill("A/land.jpg", "A/land_vid.mp4")
    id_ = client.post("/api/ui/devices", json={"name": "Paper", "type": "eink"}).json()["added"]
    settings(client, id_, clock=True, dashboard="http://ha/x", night=True)
    state = ask(client, id_)
    assert state["item"]["title"] == "land" and "next" not in state and state["overlay"] is None
    screen = client.get(f"/api/frame/screen?device={id_}&scr=1280x800").json()
    assert screen == {"night": None, "dashboard": None, "page": None}
    client.put(f"/api/ui/devices/{id_}", json={"type": "lcd"})  # what was chosen is still there
    assert ask(client, id_)["overlay"]["clock"] is True


def test_notifications_switched_off(env):
    client, fill, _ = env
    fill("A/1.jpg")
    client.post("/api/notify", json={"message": "waiting"}, headers=KEY)
    client.get(EO1)
    settings(client, "eo1", notifications=False)
    assert client.get(EO1).json()["item"]["title"] == "1"
    r = client.post("/api/notify", json={"message": "hi", "tag": "t"}, headers=KEY)
    assert r.status_code == 200 and r.json() == {"tag": "t", "place": None}
    assert client.get(EO1).json()["item"]["title"] == "1"


def test_how_videos_are_turned_follows_the_device_not_the_window(env):
    client, *_ = env
    ask(client, "app-first")
    client.post("/api/ui/devices", json={"name": "Tall", "orientation": "portrait"})
    assert ask(client, "tall", scr="1280x800")["turned"] is True
    assert ask(client, "app-first", scr="800x1280")["turned"] is False


def test_living_photos_and_special_days_switched_off(env, monkeypatch):
    client, fill, _ = env
    fill("A/1.jpg")
    player, catalog = client.app.state.player, client.app.state.catalog
    entry = catalog.entries()[0]
    entry.living = Rendition(Kind.VIDEO, "vid/live.mp4", 1, poster="img/live.poster.jpg")
    assert client.get(EO1).json()["item"]["type"] == "video"
    for off in ("living", "videos"):  # a living photo is a video
        st = settings(client, "eo1", **{off: False})
        assert client.get(EO1).json()["item"]["type"] == "image" and st["now"]["living"] is False
        settings(client, "eo1", **{off: True})
    day = type("O", (), {"name": "Jul", "album": "B", "scene": None})()
    monkeypatch.setattr(player.occasions, "today", lambda: [(day, None)])
    assert client.get("/api/ui/status").json()["occasions"]["showing"] == ["Jul"]
    assert settings(client, "eo1", special_days=False)["occasions"]["showing"] == []
