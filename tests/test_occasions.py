"""Occasions: the date rules, the calendar people edit, what plays on the day, scenes made ahead, and the HTTP side."""

import random
from datetime import date

import numpy as np
import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient

from chairframe import scenes
from chairframe.app import create_app
from chairframe.catalog import Catalog
from chairframe.models import Kind, Rendition
from chairframe.occasions import BadOccasion, Occasions, easter, next_on, on, valid_rule
from chairframe.player import Player

# ---- date rules ----


def test_easter_and_the_days_that_follow_it():
    assert [easter(y) for y in (2025, 2026, 2027, 2038)] == [
        date(2025, 4, 20),
        date(2026, 4, 5),
        date(2027, 3, 28),
        date(2038, 4, 25),
    ]
    assert on("easter-2", 2026) == date(2026, 4, 3)  # Langfredag
    assert on("easter+39", 2026) == date(2026, 5, 14)  # Kristi himmelfart
    assert on("easter+49", 2026) == date(2026, 5, 24)  # 1. pinsedag


def test_advent_and_nth_sundays():
    assert [on(f"advent:{n}", 2026) for n in (1, 2, 3, 4)] == [
        date(2026, 11, 29),
        date(2026, 12, 6),
        date(2026, 12, 13),
        date(2026, 12, 20),
    ]
    assert on("advent:4", 2022) == date(2022, 12, 18)  # Christmas Day on a Sunday: the Sunday before
    assert on("sunday:2:2", 2026) == date(2026, 2, 8)  # Morsdag
    assert on("sunday:11:2", 2026) == date(2026, 11, 8)  # Farsdag
    assert on("sunday:2:5", 2026) is None  # no fifth Sunday


def test_fixed_dates_and_leap_days():
    assert on("05-17", 2027) == date(2027, 5, 17)
    assert on("02-29", 2027) is None
    assert next_on("02-29", date(2027, 3, 1)) == date(2028, 2, 29)
    assert next_on("12-13", date(2026, 12, 13)) == date(2026, 12, 13)  # today counts
    assert valid_rule("02-29") and not valid_rule("02-30") and not valid_rule("13-01")
    assert not valid_rule("advent:5") and not valid_rule("sunday:13:1") and not valid_rule("tomorrow")


# ---- the calendar ----


@pytest.fixture
def cal(tmp_path):
    day = [date(2026, 12, 13)]
    config = make_config(tmp_path)
    return Occasions(config, clock=Clock(), today=lambda: day[0]), day, config


def test_built_in_days_are_there_and_today_is_the_third_advent_sunday(cal):
    occ, _, _ = cal
    assert [o.id for o, _ in occ.today()] == ["advent3"]
    view = occ.describe([])
    assert view["occasions"][0]["id"] == "advent3" and view["occasions"][0]["showing"]
    assert {s["id"] for s in view["scenes"]} == {"advent", "birthday", "christmas", "fireworks", "flags"}


def test_own_occasions_and_changes_survive_a_restart(cal):
    occ, day, config = cal
    emma = occ.add("Emma", "03-02", scene="birthday", album="Emma", born=2017)
    occ.update("17mai", album="17. mai", enabled=False)
    again = Occasions(config, clock=Clock(), today=lambda: day[0])
    again.load()
    view = {o["id"]: o for o in again.describe([])["occasions"]}
    assert view[emma.id]["name"] == "Emma" and view[emma.id]["age"] == 10 and view[emma.id]["next"] == "2027-03-02"
    assert view["17mai"]["album"] == "17. mai" and not view["17mai"]["enabled"]
    assert view["17mai"]["scene"] == "flags"  # untouched choices keep the default


def test_what_cannot_be_done(cal):
    occ, _, _ = cal
    with pytest.raises(BadOccasion):
        occ.add("Nobody", "31-02")
    with pytest.raises(BadOccasion):
        occ.add("Emma", "03-02", scene="no such scene")
    with pytest.raises(BadOccasion):
        occ.add("Emma", "03-02", born=2099)
    with pytest.raises(BadOccasion):
        occ.delete("17mai")  # built in: switch it off instead
    with pytest.raises(BadOccasion):
        occ.update("17mai", rule="05-18")
    with pytest.raises(KeyError):
        occ.update("nope", enabled=False)


# ---- what plays ----


def fake_maker(calls):
    def make(scene_id, ctx, cache_dir, key, nice=10, stop=None):
        calls.append((scene_id, ctx))
        (cache_dir / "vid").mkdir(parents=True, exist_ok=True)
        (cache_dir / "img").mkdir(parents=True, exist_ok=True)
        (cache_dir / "vid" / f"{key}.mp4").write_bytes(b"mp4")
        (cache_dir / "img" / f"{key}.poster.jpg").write_bytes(b"jpg")
        return Rendition(Kind.VIDEO, f"vid/{key}.mp4", 3, f"img/{key}.poster.jpg")

    return make


@pytest.fixture
def env(tmp_path):
    day = [date(2026, 12, 13)]
    config = make_config(tmp_path, offline_budget_bytes=10_000_000)
    clock = Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    occ = Occasions(config, clock=clock, today=lambda: day[0])
    player = Player(config, catalog, clock=clock, rng=random.Random(1), occasions=occ)
    for rel in ("Art/a.jpg", "Art/b.jpg", "Emma/cake.jpg", "Emma/party.jpg"):
        add(config, rel)
    catalog.rescan()
    catalog.run_pending()
    return player, occ, day, clock, config


def titles_playing(player, n=8):
    seen = set()
    for _ in range(n):
        seen.add(player.frame_state()["item"]["title"])
        player.next()
    return seen


def test_an_occasion_album_plays_only_on_its_day(env):
    player, occ, day, _, _ = env
    assert titles_playing(player) == {"a", "b", "cake", "party"}  # nobody's album yet
    occ.add("Emma", "03-02", album="Emma", born=2017)
    assert titles_playing(player) == {"a", "b"}
    assert {i["title"] for i in player.playlist()["items"]} == {"a", "b"}  # not in the offline copy either
    day[0] = date(2027, 3, 2)
    assert titles_playing(player) == {"cake", "party"}
    st = player.status()
    assert st["occasions"] == {"showing": ["Emma"], "special_day": True}
    assert {a["name"]: a["occasion"] for a in st["albums"]} == {"Art": None, "Emma": "Emma"}
    day[0] = date(2027, 3, 3)
    assert titles_playing(player) == {"a", "b"}


def test_a_scene_plays_once_made_and_nothing_changes_before(env):
    player, occ, *_ = env
    assert titles_playing(player) == {"a", "b", "cake", "party"}  # advent3 today, but its scene is not made
    calls = []
    assert occ.make_pending(fake_maker(calls))
    assert calls[0][0] == "advent" and calls[0][1].number == 3 and calls[0][1].day == date(2026, 12, 13)
    state = player.frame_state()
    assert state["item"]["title"] == "3. søndag i advent" and state["item"]["type"] == "video"
    assert state["item"]["native"]["url"].startswith("/media/occ/vid/")
    assert "next" not in state  # the only item today
    assert titles_playing(player) == {"3. søndag i advent"}
    while occ.make_pending(fake_maker(calls)):  # advent4 (in 7 days) is too far ahead
        pass
    assert [c[0] for c in calls] == ["advent"] and len(calls) == 1


def test_a_preview_shows_an_occasion_now_for_a_while(env):
    player, occ, _, clock, _ = env
    emma = occ.add("Emma", "03-02", scene="birthday", album="Emma", born=2017)
    occ.preview(emma.id)
    calls = []
    occ.make_pending(fake_maker(calls))
    assert calls[0][0] == "birthday" and calls[0][1].age == 10  # the preview is made first
    assert titles_playing(player) == {"Emma", "cake", "party"}
    clock.advance(15 * 60)
    assert "Emma" not in titles_playing(player)


def test_old_scenes_are_deleted_and_a_failed_one_is_reported(env):
    _, occ, day, _, config = env
    occ.make_pending(fake_maker([]))
    assert len(list((config.cache_dir / "occ" / "vid").glob("*.mp4"))) == 1
    day[0] = date(2026, 12, 16)

    def broken(*a, **k):
        raise RuntimeError("the scene broke")

    assert occ.make_pending(broken)  # advent4, now within reach
    a4 = next(o for o in occ.describe([])["occasions"] if o["id"] == "advent4")
    assert a4["scene_state"] == "failed" and a4["scene_error"] == "the scene broke"
    assert not occ.make_pending(broken)  # not tried again and again
    assert list((config.cache_dir / "occ" / "vid").glob("*.mp4")) == []  # advent3 is three days past


# ---- HTTP ----


def test_the_web_api(env):
    player, occ, _, _, config = env
    app = create_app(config, catalog=player.catalog, player=player, background=False)
    with TestClient(app) as client:
        r = client.post("/api/ui/occasions", json={"name": "Emma", "rule": "03-02", "scene": "birthday", "born": 2017})
        assert r.status_code == 201
        emma = next(o for o in r.json()["occasions"] if o["name"] == "Emma")
        assert "Emma" in r.json()["albums"]
        assert client.post("/api/ui/occasions", json={"name": "X", "rule": "99-99"}).status_code == 422
        r = client.put(f"/api/ui/occasions/{emma['id']}", json={"album": "Emma"})
        assert next(o for o in r.json()["occasions"] if o["id"] == emma["id"])["album"] == "Emma"
        assert client.put("/api/ui/occasions/17mai", json={"name": "Grunnlovsdag"}).status_code == 422
        assert client.delete("/api/ui/occasions/17mai").status_code == 409
        r = client.post(f"/api/ui/occasions/{emma['id']}/preview")
        assert r.json()["preview"]["id"] == emma["id"]
        assert client.delete("/api/ui/occasions-preview").json()["preview"] is None
        assert client.delete(f"/api/ui/occasions/{emma['id']}").status_code == 200
        occ.make_pending(fake_maker([]))
        url = client.get("/api/frame/state").json()["item"]["native"]["url"]
        assert client.get(url).content == b"mp4"
        assert client.get("/media/occ/../state.json").status_code == 404


# ---- the scenes themselves ----


@pytest.mark.parametrize("scene_id", sorted(scenes.all_scenes()))
def test_every_scene_draws_a_seamless_loop(scene_id):
    ctx = scenes.Context(day=date(2026, 12, 13), name="Emma", age=9, number=3)
    paint = scenes.all_scenes()[scene_id].painter(ctx)
    first, again = paint(0), paint(scenes.common.N)
    assert first.shape == (1920, 1080, 3) and first.dtype == np.uint8
    diff = np.abs(first.astype(int) - again.astype(int))
    assert diff.max() <= 4 and (diff > 0).mean() < 0.001  # the same picture, but for float rounding
    assert first.std() > 10  # not blank


def test_a_scene_key_follows_what_changes_the_picture():
    a = scenes.Context(day=date(2027, 3, 2), name="Emma", age=10)
    assert scenes.key("birthday", a) == scenes.key("birthday", scenes.Context(date(2027, 3, 2), "Emma", 10))
    assert scenes.key("birthday", a) != scenes.key("birthday", scenes.Context(date(2028, 3, 2), "Emma", 11))
    assert scenes.key("christmas", a) == scenes.key("christmas", scenes.Context(date(2030, 12, 24), "Julaften"))
