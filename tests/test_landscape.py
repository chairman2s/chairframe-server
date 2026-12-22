"""Landscape frames: which show a frame gets, and that the portrait one (the EO1) never notices."""

import json
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image
from test_render import ffmpeg, ffprobe, frame_at, is_blue, is_red, marked, needs_ffmpeg

from chairframe.app import create_app
from chairframe.catalog import Catalog, Status
from chairframe.devices import orientation_of
from chairframe.media import probe
from chairframe.models import Orientation
from chairframe.player import Player
from chairframe.render import render

EO1, WIDE = "/api/frame/state?scr=1080x1920", "/api/frame/state?scr=1280x800"


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path, notify_key="k")
    clock = Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    wide = Player(
        config,
        catalog,
        clock=clock,
        rng=random.Random(2),
        occasions=player.occasions,
        orientation=Orientation.LANDSCAPE,
    )
    app = create_app(config, catalog=catalog, player=player, landscape=wide, background=False)

    def fill(*rels):
        for rel in rels:
            add(config, rel)
        catalog.rescan()
        catalog.run_pending()

    with TestClient(app) as client:
        yield client, fill, clock, config


def title(client, url):
    item = client.get(url).json()["item"]
    return item and item["title"]


@pytest.mark.parametrize(
    ("scr", "want"),
    [
        ("1080x1920", "portrait"),
        ("1280x800", "landscape"),
        ("1920x1200", "landscape"),
        ("800x800", "portrait"),
        (None, None),
        ("wide", None),
    ],
)
def test_screen_orientation(scr, want):
    assert orientation_of(scr) == want


def test_each_frame_gets_its_own_shape(env):
    client, fill, *_ = env
    fill("A/tall.jpg", "A/land.jpg", "A/land_vid.mp4")
    for _ in range(4):
        assert title(client, EO1) == "tall"
        assert title(client, "/api/frame/state") == "tall"
        assert title(client, WIDE) in ("land", "land vid")
        client.post("/api/now/next")
        client.post("/api/now/next?orientation=landscape")
    assert [i["title"] for i in client.get("/api/frame/playlist?scr=1080x1920").json()["items"]] == ["tall"]
    assert [i["title"] for i in client.get("/api/frame/playlist?scr=1280x800").json()["items"]] == ["land"]


def test_nothing_of_the_right_shape(env):
    client, fill, *_ = env
    fill("A/tall.jpg")
    assert title(client, WIDE) is None


def test_the_shows_are_independent(env):
    client, fill, *_ = env
    fill("A/1.jpg", "A/2.jpg", "A/land1.jpg", "A/land2.jpg")
    tall, wide = title(client, EO1), title(client, WIDE)
    client.post("/api/now/next?orientation=landscape")
    assert title(client, EO1) == tall and title(client, WIDE) != wide

    client.post("/api/ui/albums/A?orientation=landscape", json={"enabled": False})
    client.put("/api/ui/settings?orientation=landscape", json={"display_seconds": 60})
    assert title(client, EO1) == tall and title(client, WIDE) is None
    eo1, other = (client.get(f"/api/ui/status?orientation={o}").json() for o in ("portrait", "landscape"))
    assert eo1["settings"]["display_seconds"] == 900 and other["settings"]["display_seconds"] == 60
    assert eo1["albums"][0]["enabled"] and not other["albums"][0]["enabled"]
    assert eo1["albums"][0]["ready"] == other["albums"][0]["ready"] == 2


def test_each_show_resumes_after_a_restart(env):
    client, fill, _, config = env
    fill("A/1.jpg", "A/land.jpg")
    client.put("/api/ui/settings?orientation=landscape", json={"display_seconds": 60})
    assert json.loads((config.data_dir / "state-landscape.json").read_text())["settings"]["display_seconds"] == 60
    again = Player(config, Catalog(config), orientation=Orientation.LANDSCAPE)
    again.load()
    assert again.cycle.display_seconds == 60


def test_player_page_does_not_pass_for_the_eo1(env):
    client, fill, *_ = env
    fill("A/1.jpg")
    client.post("/api/notify", json={"message": "hi"}, headers={"Authorization": "Bearer k"})
    for url in (EO1 + "&client=page", WIDE + "&client=page", WIDE):
        client.get(url)
        st = client.get("/api/ui/status").json()
        assert st["frame"] is None and st["notification"] == {"showing": None, "waiting": 1}
    client.get(EO1)  # the EO1 itself: now it shows
    st = client.get("/api/ui/status").json()
    assert st["frame"] is not None and st["notification"]["showing"]["message"] == "hi"


def test_landscape_pictures_cannot_be_living(env):
    client, fill, *_ = env
    fill("A/land.jpg", "A/tall.jpg")
    assert [p["title"] for p in client.get("/api/ui/photos").json()["photos"]] == ["tall"]


def test_play_page(env):
    client, *_ = env
    r = client.get("/play")
    assert r.status_code == 200 and "/api/frame/state?client=page&scr=" in r.text


def test_files_an_older_server_rejected_are_tried_again(tmp_path):
    config = make_config(tmp_path)
    add(config, "A/land.jpg")

    def catalog():
        return Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender())

    first = catalog()
    first.rescan()
    first.run_pending()
    first.save()
    path = config.data_dir / "catalog.json"
    data = json.loads(path.read_text())
    del data["entries"][0]["rendition"]
    data["entries"][0] |= {"status": "rejected", "rejection": {"reason": "not portrait", "detail": "landscape 4×3"}}
    path.write_text(json.dumps(data))

    second = catalog()
    second.load()
    second.rescan()
    second.run_pending()
    assert [e.status for e in second.entries()] == [Status.READY]
    second.save()
    third = catalog()
    third.load()
    assert [e.rendition.orientation for e in third.entries()] == [Orientation.LANDSCAPE]


def test_landscape_picture_rendition(tmp_path):
    src = tmp_path / "p.png"
    marked((400, 300), 60).save(src)
    r = render(src, probe(src), tmp_path / "cache", "k")
    assert r.orientation is Orientation.LANDSCAPE
    with Image.open(tmp_path / "cache" / r.file) as im:
        assert im.size == (1600, 1200)
        assert is_red(im.getpixel((40, 40))) and is_blue(im.getpixel((1500, 1100)))


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_landscape_video_rendition_stays_upright(tmp_path):
    marked((320, 180), 60).save(tmp_path / "m.png")
    src = tmp_path / "v.mp4"
    ffmpeg("-loop", "1", "-framerate", "25", "-i", str(tmp_path / "m.png"), "-t", "1", "-pix_fmt", "yuv420p", str(src))
    cache = tmp_path / "cache"
    r = render(src, probe(src), cache, "k")
    assert r.orientation is Orientation.LANDSCAPE
    v = next(s for s in ffprobe(cache / r.file)["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"], v["profile"]) == (320, 180, "Main")
    im = frame_at(cache / r.file)
    assert is_red(im.getpixel((20, 20))) and is_blue(im.getpixel((300, 160)))
    with Image.open(cache / r.poster) as poster:
        assert poster.size == (320, 180)
