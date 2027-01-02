import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient

from chairframe.app import create_app
from chairframe.catalog import Catalog
from chairframe.player import Player


@pytest.fixture
def env(tmp_path):
    """A server over a small library, with a fake clock and no background threads."""
    config = make_config(tmp_path, offline_budget_bytes=700_000)
    clock = Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    app = create_app(config, catalog=catalog, player=player, background=False)

    def fill(*rels):
        for rel in rels:
            add(config, rel)
        catalog.rescan()
        catalog.run_pending()

    with TestClient(app) as client:
        yield client, fill, clock, config


def test_healthz(env):
    client, *_ = env
    assert client.get("/healthz").status_code == 200


def test_nothing_ready(env):
    client, *_ = env
    st = client.get("/api/frame/state?scr=1080x1920").json()
    assert st["item"] is None and st["blank"] is False and st["poll_ms"] >= 2000


def test_frame_state_follows_the_contract(env):
    client, fill, clock, _ = env
    fill("A/one.jpg", "A/two_vid.mp4")
    st = client.get("/api/frame/state?scr=1080x1920").json()
    item = st["item"]
    assert item["type"] in ("image", "video")
    assert st["transition"] == 3.0 and st["remaining_ms"] == 900_000
    if item["type"] == "video":
        assert item["native"]["url"].startswith("/media/vid/") and item["poster"].startswith("/media/img/")
    else:
        assert item["url"].startswith("/media/img/") and item["url"].endswith(".jpg")
    assert st["next"]["id"] != item["id"]
    # the frame can fetch what it is told to show
    url = item["native"]["url"] if item["type"] == "video" else item["url"]
    r = client.get(url)
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    # the server owns the timing
    clock.advance(900)
    assert client.get("/api/frame/state").json()["item"]["id"] == st["next"]["id"]


def test_titles_from_filenames(env):
    client, fill, *_ = env
    fill("A/Snow_at_night.jpg")
    assert client.get("/api/frame/state").json()["item"]["title"] == "Snow at night"


def test_rejected_files_never_play(env):
    client, fill, *_ = env
    fill("A/square.jpg", "A/long.mp4", "A/bad.jpg", "A/ok.jpg")
    for _ in range(4):
        assert client.get("/api/frame/state").json()["item"]["title"] == "ok"
        client.post("/api/now/next")
    st = client.get("/api/ui/status").json()
    assert [(r["path"], r["reason"]) for r in st["rejected"]] == [
        ("A/bad.jpg", "unreadable"),
        ("A/long.mp4", "too long"),
        ("A/square.jpg", "square"),
    ]
    assert st["albums"] == [{"name": "A", "enabled": True, "occasion": None, "ready": 1, "waiting": 0, "rejected": 3}]


def test_next_and_prev(env):
    client, fill, clock, _ = env
    fill("A/1.jpg", "A/2.jpg", "A/3.jpg")
    first = client.get("/api/frame/state").json()["item"]["id"]
    clock.advance(100)
    st = client.post("/api/now/next").json()
    second = st["now"]["id"]
    assert second != first and st["now"]["remaining_s"] == 900
    assert client.post("/api/now/prev").json()["now"]["id"] == first


def test_album_switches(env):
    client, fill, *_ = env
    fill("A/a.jpg", "B/b.jpg")
    r = client.post("/api/ui/albums/A", json={"enabled": False})
    assert r.status_code == 200
    assert {a["name"]: a["enabled"] for a in r.json()["albums"]} == {"A": False, "B": True}
    for _ in range(3):
        assert client.get("/api/frame/state").json()["item"]["title"] == "b"
        client.post("/api/now/next")
    assert client.post("/api/ui/albums/Nope", json={"enabled": False}).status_code == 404


def test_album_names_with_spaces(env):
    client, fill, *_ = env
    fill("Summer 2025/a.jpg")
    assert client.post("/api/ui/albums/Summer%202025", json={"enabled": False}).status_code == 200


def test_settings(env):
    client, fill, *_ = env
    fill("A/a.jpg", "A/b.jpg")
    r = client.put("/api/ui/settings", json={"display_seconds": 60, "transition_seconds": 1.5})
    assert r.json()["settings"] == {
        "display_seconds": 60,
        "transition_seconds": 1.5,
        "clock": False,
        "weather": False,
        "night": False,
        "night_from": "23:00",
        "night_to": "07:00",
        "dashboard": "",
        "shows": "photos",
        "photos_after": 10,
        "videos": True,
        "living": True,
        "special_days": True,
        "notifications": True,
        "reminders": False,
    }
    st = client.get("/api/frame/state").json()
    assert st["transition"] == 1.5 and st["remaining_ms"] <= 60_000
    assert client.put("/api/ui/settings", json={"display_seconds": 1}).status_code == 422
    assert client.put("/api/ui/settings", json={"transition_seconds": 99}).status_code == 422


def test_offline_copy_is_pictures_within_budget(env):
    client, fill, *_ = env
    fill("A/1.jpg", "A/2.jpg", "A/3.jpg", "A/v_vid.mp4", "B/4.jpg")  # pictures are 300 kB, budget 700 kB
    client.post("/api/ui/albums/B", json={"enabled": False})
    pl = client.get("/api/frame/playlist?scr=1080x1920").json()
    assert len(pl["items"]) == 2
    for it in pl["items"]:
        assert it["type"] == "image" and it["size"] == 300_000 and it["duration"] == 900
        assert it["url"].startswith("/media/img/")
    assert pl == client.get("/api/frame/playlist").json()  # stable from one minute to the next
    assert client.get("/api/ui/status").json()["offline"]["items"] == 2


def test_media_names_are_checked(env):
    client, *_ = env
    assert client.get("/media/img/../../etc/passwd").status_code == 404
    assert client.get("/media/img/x.jpg").status_code == 404
    assert client.get("/media/other/0123456789abcdef0123.jpg").status_code == 404
    assert client.get("/media/img/0123456789abcdef0123.jpg").status_code == 404  # well-formed but absent


def test_state_survives_a_restart(tmp_path):
    config = make_config(tmp_path)
    clock = Clock()
    for rel in ("A/1.jpg", "A/2.jpg", "A/3.jpg", "B/x.jpg"):
        add(config, rel)

    def server():
        cat = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
        return create_app(config, catalog=cat, player=Player(config, cat, clock=clock), background=False), cat

    app, cat = server()
    with TestClient(app) as client:
        cat.rescan()
        cat.run_pending()
        client.post("/api/ui/albums/B", json={"enabled": False})
        client.put("/api/ui/settings", json={"display_seconds": 120})
        shown = client.post("/api/now/next").json()["now"]["id"]
    clock.advance(30)
    app, cat = server()
    with TestClient(app) as client:  # no scan yet: the catalog comes from catalog.json
        st = client.get("/api/ui/status").json()
        assert st["now"]["id"] == shown and st["now"]["remaining_s"] == 90
        assert st["settings"]["display_seconds"] == 120
        assert {a["name"]: a["enabled"] for a in st["albums"]}["B"] is False


def test_ui_page_and_icon(env):
    client, *_ = env
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert client.get("/icon.svg").status_code == 200


def test_rescan_endpoint(env):
    client, *_ = env
    assert client.post("/api/ui/rescan").json() == {"started": True}


def test_status_links_to_the_frame_once_it_polled(env):
    client, _fill, _clock, _config = env
    assert client.get("/api/ui/status").json()["frame"] is None
    client.get("/api/frame/state?scr=1080x1920")
    frame = client.get("/api/ui/status").json()["frame"]
    assert frame["address"] == "testclient"
    assert frame["control_url"] == "http://testclient:2324/"
