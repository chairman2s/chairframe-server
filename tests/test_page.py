"""A page on a frame instead of its pictures, shown by Home Assistant (devices.py)."""

import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from test_devices import KEY, devices, serve

URL = "http://192.168.1.40:8123/photo-frame/printer"
PAGE = "/api/devices/landscape/page"


@pytest.fixture
def env(tmp_path):
    config, clock = make_config(tmp_path, notify_key="k"), Clock()
    with TestClient(serve(config, clock)) as client:
        yield client, clock, config


def on_frame(client):
    return client.get("/api/frame/screen?scr=1280x800").json()["page"]


def show(client, **body):
    return client.put(PAGE, json={"url": URL, "tag": "printer", **body}, headers=KEY)


def test_shown_until_cleared(env):
    client, clock, _ = env
    assert on_frame(client) is None
    first = show(client).json()
    assert on_frame(client) == {"id": first["id"], "url": URL} and first["until"] is None
    assert devices(client)["landscape"]["page"] == {"url": URL, "tag": "printer", "until": None}
    clock.advance(40 * 3600)
    assert on_frame(client)
    assert client.delete(PAGE + "?tag=door", headers=KEY).json() == {"cleared": False} and on_frame(client)
    assert client.delete(PAGE + "?tag=printer", headers=KEY).json() == {"cleared": True}
    assert on_frame(client) is None and client.delete(PAGE, headers=KEY).json() == {"cleared": False}


def test_a_print_from_start_to_the_next_one(env):
    client, clock, _ = env
    first = show(client).json()["id"]
    assert show(client).json()["id"] == first  # asked again: the same one, so a closed page stays closed
    done = show(client, seconds=600).json()
    assert done["id"] == first and done["until"] == clock() + 600
    assert show(client, seconds=600).json()["id"] == first
    second = show(client).json()  # the next print starts before that is over: a new one
    assert second["id"] != first and second["until"] is None
    show(client, seconds=600)
    clock.advance(601)
    assert on_frame(client) is None and devices(client)["landscape"]["page"] is None
    assert show(client).json()["id"] not in (first, second["id"])


def test_another_page_takes_over(env):
    client, *_ = env
    first = show(client).json()["id"]
    assert show(client, tag="door").json()["id"] != first


def test_survives_a_restart(env):
    client, clock, config = env
    first = show(client).json()["id"]
    with TestClient(serve(config, clock)) as again:
        assert on_frame(again)["id"] == first


def test_stopped_in_the_web_ui(env):
    client, *_ = env
    show(client)
    r = client.delete("/api/ui/devices/landscape/page")
    assert r.status_code == 200 and r.json()["devices"][1]["page"] is None and on_frame(client) is None
    assert client.delete("/api/ui/devices/nobody/page").status_code == 404


def test_what_is_refused(env):
    client, *_ = env
    assert client.put(PAGE, json={"url": URL}).status_code == 401
    assert client.delete(PAGE).status_code == 401
    for bad in ("", "javascript:alert(1)", "file:///etc/passwd", "192.168.1.40"):
        assert show(client, url=bad).status_code == 422, bad
    assert show(client, seconds=1).status_code == 422
    assert client.put("/api/devices/nobody/page", json={"url": URL}, headers=KEY).status_code == 404
    r = client.put("/api/devices/eo1/page", json={"url": URL}, headers=KEY)
    assert r.status_code == 409 and "app" in r.json()["detail"]
    assert on_frame(client) is None
