"""Living photos: the switch, the queue, what the frame is sent, and the camera move itself."""

import dataclasses

import numpy as np
import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image

from chairframe import living
from chairframe import render as r
from chairframe.app import create_app
from chairframe.catalog import Catalog, NotAPhoto
from chairframe.models import Kind, Rendition
from chairframe.player import Player


class FakeLiving:
    def __init__(self):
        self.made, self.error = [], None

    def __call__(self, src, model, cache, key, nice, stop):
        self.made.append(src.name)
        if self.error:
            raise self.error
        for rel in (f"vid/{key}.mp4", f"img/{key}.poster.jpg"):
            (cache / rel).parent.mkdir(parents=True, exist_ok=True)
            (cache / rel).write_bytes(b"x")
        return Rendition(Kind.VIDEO, f"vid/{key}.mp4", 1, f"img/{key}.poster.jpg")


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path)
    model = tmp_path / "depth.onnx"
    model.write_bytes(b"")
    config = dataclasses.replace(config, depth_model=model)
    add(config, "A/one.jpg")
    add(config, "A/clip_vid.mp4")
    fake, clock = FakeLiving(), Clock()

    def catalog():
        return Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), make_living=fake, clock=clock)

    cat = catalog()
    cat.rescan()
    cat.run_pending()
    cat.save()
    return config, cat, fake, catalog, clock


def entry(cat, rel):
    return next(e for e in cat.entries() if e.source.rel == rel)


def test_switched_on_it_is_made_and_played(env):
    config, cat, fake, _, clock = env
    player = Player(config, cat, clock=clock)
    with TestClient(create_app(config, catalog=cat, player=player, background=False)) as client:
        photos = client.get("/api/ui/photos").json()
        assert photos["available"] and [(p["title"], p["state"]) for p in photos["photos"]] == [("one", "off")]
        key = photos["photos"][0]["id"]
        url = f"/api/ui/photos/{key}/living"
        assert client.put(url, json={"on": True}).json()["photos"][0]["state"] == "waiting"
        assert client.get("/api/ui/status").json()["work"]["waiting"] == 1
        cat.run_pending()
        assert client.get("/api/ui/photos").json()["photos"][0]["state"] == "ready"
        e = entry(cat, "A/one.jpg")
        player.cycle.sync([e.key])
        while client.get("/api/ui/status").json()["now"]["title"] != "one":
            client.post("/api/now/next")
        item = client.get("/api/frame/state").json()["item"]
        assert item["type"] == "video" and item["id"] == e.source.living_key != e.key
        offline = client.get("/api/frame/playlist").json()["items"]
        assert [(i["id"], i["type"]) for i in offline] == [(e.key, "image")]  # the offline copy stays a still
        client.put(url, json={"on": False})
        assert client.get("/api/frame/state").json()["item"]["type"] == "image"
        client.put(url, json={"on": True})  # on again: it is still there
        assert fake.made == ["one.jpg"] and client.get("/api/frame/state").json()["item"]["type"] == "video"
        assert client.put("/api/ui/photos/nope/living", json={"on": True}).status_code == 404
        video = entry(cat, "A/clip_vid.mp4").key
        assert client.put(f"/api/ui/photos/{video}/living", json={"on": True}).status_code == 409


def test_the_choice_survives_a_restart_and_a_changed_file(env):
    config, cat, fake, catalog, _ = env
    cat.set_living(entry(cat, "A/one.jpg").key, True)
    cat.run_pending()
    again = catalog()
    again.load()
    assert entry(again, "A/one.jpg").living and fake.made == ["one.jpg"]  # not made twice
    (config.photos_dir / "A/one.jpg").write_bytes(b"a new version of the file")
    again.rescan()
    again.run_pending()
    assert entry(again, "A/one.jpg").living and len(fake.made) == 2


def test_the_cache_cleaner_keeps_it_while_on_and_removes_it_later(env):
    config, cat, _, _, clock = env
    e = entry(cat, "A/one.jpg")
    cat.set_living(e.key, True)
    cat.run_pending()
    video = config.cache_dir / e.living.file
    for _ in range(2):
        clock.advance(4000)
        cat.rescan()
    assert video.is_file()
    cat.set_living(e.key, False)
    cat.rescan()
    clock.advance(4000)
    cat.rescan()
    assert not video.exists()


def test_a_failure_keeps_the_still_and_says_why(env):
    _, cat, fake, _, _ = env
    e = entry(cat, "A/one.jpg")
    fake.error = r.RenderError("the depth model failed")
    cat.set_living(e.key, True)
    cat.run_pending()
    assert e.living is None and e.shown is e.rendition and "depth model" in e.living_error
    cat.rescan()
    cat.run_pending()
    assert len(fake.made) == 1  # not again and again
    fake.error = None
    cat.set_living(e.key, False)
    cat.set_living(e.key, True)  # off and on tries again
    cat.run_pending()
    assert e.living


def test_without_a_model(env):
    config, _, _, _, clock = env
    config = dataclasses.replace(config, depth_model=None)
    cat = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    cat.load()
    player = Player(config, cat, clock=clock)
    with TestClient(create_app(config, catalog=cat, player=player, background=False)) as client:
        p = client.get("/api/ui/photos").json()
        assert not p["available"]
        url = f"/api/ui/photos/{p['photos'][0]['id']}/living"
        assert client.put(url, json={"on": True}).status_code == 503
    with pytest.raises(NotAPhoto):
        cat.set_living(entry(cat, "A/clip_vid.mp4").key, True)


def test_near_things_move_and_the_pivot_stands_still():
    size = (round(r.W * living.OVER), round(r.H * living.OVER))
    rng = np.random.default_rng(1)
    im = Image.fromarray(rng.integers(0, 255, (size[1] // 8, size[0] // 8, 3), np.uint8)).resize(size)
    still = Image.new("F", size, living.PIVOT)
    a, b = living.frames(im, still, 2)
    assert a == b
    near = Image.new("F", size, 1.0)
    c = [np.frombuffer(f, np.uint8).reshape(r.H, r.W, 3) for f in living.frames(im, near, 4)]
    move = round(living.SHIFT_X * (1 - living.PIVOT))
    left, right = c[1].astype(int), c[3].astype(int)
    row = slice(900, 1000)
    moved = np.abs(left[row, 100:800] - right[row, 100 + 2 * move : 800 + 2 * move]).mean()
    assert moved < np.abs(left[row, 100:800] - right[row, 100:800]).mean() / 3


def test_stopping_mid_way():
    size = (round(r.W * living.OVER), round(r.H * living.OVER))
    im, depth = Image.new("RGB", size), Image.new("F", size)
    with pytest.raises(living.Stopped):
        list(living.frames(im, depth, 3, lambda: True))


def test_filled_picture_fills_and_crops(tmp_path):
    Image.new("RGB", (3000, 4000), (9, 9, 9)).save(tmp_path / "p.jpg")
    assert r.filled_picture(tmp_path / "p.jpg", (1188, 2112)).size == (1188, 2112)
