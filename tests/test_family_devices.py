"""What a device has on its screen: photos, the family calendar, or both (docs/family-screens.md)."""

import json

import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from test_devices import ask, devices, serve, settings

SCREEN = "/api/frame/screen?scr=1280x800&device=kitchen"


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path, notify_key="k")
    app = serve(config, Clock())
    with TestClient(app) as client:
        app.state.fill("Trip/land1.jpg", "Trip/land2.jpg")
        ask(client, "kitchen")
        yield client, config


def test_as_before_until_someone_chooses(env):
    client, _ = env
    assert "calendar" not in ask(client, "kitchen")
    assert client.get(SCREEN).json() == {"night": None, "dashboard": None, "page": None}
    assert devices(client)["kitchen"]["shows"] == "photos"


def test_the_calendar_and_both(env):
    client, _ = env
    settings(client, "kitchen", shows="calendar")
    s = ask(client, "kitchen")
    assert s["calendar"] == {"url": "/family?device=kitchen", "photos_after_ms": None}
    assert s["item"]  # the photos go on behind it, for a page that is older
    assert client.get(SCREEN).json()["shows"] == "calendar"
    settings(client, "kitchen", shows="both", photos_after=5)
    assert ask(client, "kitchen")["calendar"]["photos_after_ms"] == 300_000
    assert "calendar" not in ask(client, "other")
    settings(client, "kitchen", shows="photos")
    assert "calendar" not in ask(client, "kitchen") and "shows" not in client.get(SCREEN).json()


def test_night_dashboard_and_notifications_go_on(env):
    client, _ = env
    settings(client, "kitchen", shows="calendar", night=True, dashboard="http://192.168.1.40:8123/x")
    key = {"Authorization": "Bearer k"}
    client.put("/api/devices/kitchen/page", json={"url": "http://192.168.1.40:8123/printer"}, headers=key)
    s = client.get(SCREEN).json()
    assert s["night"] == {"from": "23:00", "to": "07:00"} and s["dashboard"] and s["page"]["url"].endswith("printer")
    client.post("/api/notify?device=kitchen", json={"message": "Door"}, headers=key)
    s = ask(client, "kitchen", notes=1)
    assert s["notification"]["message"] == "Door" and s["calendar"]


def test_chosen_on_the_frame_itself(env):
    client, _ = env
    # The app's first landscape frame has the first landscape device, whose id it does not know
    where = "/api/frame/shows?scr=1280x800&device=app-12345678&name=TV"
    assert client.post(where, json={"shows": "both"}).json() == {"shows": "both"}
    assert devices(client)["landscape"]["shows"] == "both"
    assert ask(client, "app-12345678")["calendar"]["url"] == "/family?device=landscape"
    assert client.post(where, json={"shows": "news"}).status_code == 422
    assert client.post("/api/frame/shows", json={"shows": "calendar"}).status_code == 409  # the EO1


def test_what_cannot(env):
    client, _ = env
    settings(client, "eo1", shows="calendar")
    d = devices(client)["eo1"]
    assert d["shows"] == "photos" and "calendar" in d["cannot"]
    assert "calendar" not in client.get("/api/frame/state?client=page&scr=1080x1920").json()
    # E-ink cannot go between the two
    client.put("/api/ui/devices/kitchen", json={"type": "eink"})
    settings(client, "kitchen", shows="both")
    assert devices(client)["kitchen"]["shows"] == "calendar"
    for bad in ({"shows": "x"}, {"photos_after": 0}, {"photos_after": 241}):
        assert client.put("/api/ui/settings?device=kitchen", json=bad).status_code == 422


def test_it_survives_a_restart_and_a_damaged_setting(env):
    client, config = env
    settings(client, "kitchen", shows="both", photos_after=25)
    with TestClient(serve(config, Clock())) as again:
        assert ask(again, "kitchen")["calendar"]["photos_after_ms"] == 25 * 60_000
    path = config.data_dir / "state-device-kitchen.json"
    data = json.loads(path.read_text())
    data["settings"]["shows"] = "from a newer server"
    path.write_text(json.dumps(data))
    with TestClient(serve(config, Clock())) as again:
        assert "calendar" not in ask(again, "kitchen")
