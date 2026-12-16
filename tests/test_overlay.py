"""The clock and weather over the art on the player page."""

import io
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image

from eo1server import weathercard
from eo1server.app import create_app
from eo1server.catalog import Catalog
from eo1server.models import Orientation
from eo1server.overlay import WEATHER_LASTS, LatestWeather
from eo1server.player import Player

KEY = {"Authorization": "Bearer k"}
PAGE = "/api/frame/state?client=page&scr=1280x800"
EO1 = "/api/frame/state?scr=1080x1920"
SETTINGS = "/api/ui/settings?orientation=landscape"
WEATHER = {"condition": "snowy", "temperature": -2.6, "now": "2026-12-16T18:20:00+01:00", "daytime": False}


@pytest.fixture
def env(tmp_path):
    config, clock = make_config(tmp_path, notify_key="k"), Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    app = create_app(config, catalog=catalog, player=player, latest_weather=LatestWeather(clock), background=False)
    with TestClient(app) as client:
        add(config, "A/tall.jpg")
        add(config, "A/land.jpg")
        catalog.rescan()
        catalog.run_pending()
        yield client, clock, config


def test_off_until_switched_on_and_only_for_that_show(env):
    client, *_ = env
    assert client.get(PAGE).json()["overlay"] is None
    st = client.put(SETTINGS, json={"clock": True}).json()
    assert st["settings"]["clock"] is True and st["settings"]["weather"] is False
    assert client.get(PAGE).json()["overlay"] == {"clock": True, "weather": None}
    assert client.get("/api/ui/status").json()["settings"]["clock"] is False
    assert client.get("/api/frame/state?client=page&scr=800x1280").json()["overlay"] is None


def test_the_eo1_gets_the_answer_it_always_got(env):
    client, *_ = env
    client.put("/api/ui/settings", json={"clock": True, "weather": True})
    assert "overlay" not in client.get(EO1).json()


def test_other_settings_leave_it_alone_and_it_survives_a_restart(env):
    client, _, config = env
    client.put(SETTINGS, json={"clock": True, "weather": True})
    client.put(SETTINGS, json={"display_seconds": 60})
    again = Player(config, Catalog(config), orientation=Orientation.LANDSCAPE)
    again.load()
    assert (again.clock_on, again.weather_on, again.cycle.display_seconds) == (True, True, 60)


def test_the_weather_update_shows_nothing_on_the_eo1(env):
    client, *_ = env
    client.put(SETTINGS, json={"weather": True})
    assert client.put("/api/weather", json=WEATHER).status_code == 401
    assert client.put("/api/weather", json=WEATHER, headers=KEY).status_code == 200
    assert client.get("/api/ui/status").json()["notification"] == {"showing": None, "waiting": 0}
    assert client.get(PAGE).json()["overlay"] == {
        "clock": False,
        "weather": {
            "temperature": "−3°",
            "text": "Snø",
            "icon": "/media/weather/snowy-night.png",
            "valid_ms": WEATHER_LASTS * 1000,
        },
    }


def test_the_weather_picture_also_updates_it(env):
    client, *_ = env
    client.put(SETTINGS, json={"weather": True})
    client.post("/api/weather", json=WEATHER, headers=KEY)
    assert client.get(PAGE).json()["overlay"]["weather"]["text"] == "Snø"


def test_old_weather_is_not_shown(env):
    client, clock, _ = env
    client.put(SETTINGS, json={"weather": True})
    client.put("/api/weather", json=WEATHER, headers=KEY)
    clock.advance(WEATHER_LASTS - 60)
    assert client.get(PAGE).json()["overlay"]["weather"]["valid_ms"] == 60_000
    clock.advance(60)
    assert client.get(PAGE).json()["overlay"]["weather"] is None


def test_not_over_a_notification(env):
    client, *_ = env
    client.put("/api/ui/settings", json={"clock": True})
    page = "/api/frame/state?client=page&scr=800x1280"
    client.post("/api/notify", json={"message": "hi", "seconds": 30}, headers=KEY)
    client.get(EO1)  # the EO1 starts it
    assert "overlay" not in client.get(page).json()
    client.delete("/api/notify", headers=KEY)
    assert client.get(page).json()["overlay"]["clock"] is True


def test_icons(env):
    client, *_ = env
    for condition in weathercard.CONDITIONS:
        for when in ("day", "night"):
            r = client.get(f"/media/weather/{condition}-{when}.png")
            assert r.status_code == 200, condition
            with Image.open(io.BytesIO(r.content)) as im:
                assert im.mode == "RGBA" and im.size == (192, 192)
    assert client.get("/media/weather/nonsense-day.png").status_code == 404
    assert client.get("/media/weather/sunny-noon.png").status_code in (404, 422)


def test_an_unknown_condition_still_has_an_icon(env):
    client, *_ = env
    client.put(SETTINGS, json={"weather": True})
    client.put("/api/weather", json={**WEATHER, "condition": "something-new"}, headers=KEY)
    weather = client.get(PAGE).json()["overlay"]["weather"]
    assert weather["text"] == "" and client.get(weather["icon"]).status_code == 200
