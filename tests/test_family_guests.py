"""What someone on the home network who was not let in gets of the family calendar: nothing (docs/family.md)."""

import json
import time

import pytest
from fastapi.testclient import TestClient
from test_bloomin8 import SERVER, add, connect, env, pull, quick, show_now, wait_for  # noqa: F401
from test_devices import ask, devices
from test_family_api import SETUP, ops

SECRET = "House empty"


@pytest.fixture
def home(env):  # noqa: F811
    """`family` was let in, `guest` was not."""
    client, app, config, clock, frame = env
    clock.t = 1_798_466_400.0  # Monday 2026-12-28 15:00 in Oslo
    assert client.post("/api/family/setup", json=SETUP).status_code == 200
    ops(client, {"coll": "events", "key": "e", "set": {"title": SECRET, "start": "2026-12-28T15:10", "remind": [10]}})
    yield client, TestClient(app, base_url=SERVER), app, config, clock, frame


def choose(client, id_, **what):
    return client.put(f"/api/ui/settings?device={id_}", json=what)


def eink_rows(family):
    return [d for d in family.get("/api/family/devices").json()["devices"] if d["eink"]]


def drawn(monkeypatch):
    from chairframe.family import eink

    seen, real = [], eink.Sheet.text
    monkeypatch.setattr(eink.Sheet, "text", lambda s, x, y, t, *a, **k: (seen.append(t), real(s, x, y, t, *a, **k))[1])
    return seen


def test_a_pretend_frame(home, monkeypatch):
    family, guest, *_, frame = home
    id_ = add(guest)
    assert connect(guest, id_).status_code == 200  # photos are for everyone
    r = choose(guest, id_, shows="calendar")
    assert r.status_code == 401 and "open /family" in r.json()["detail"]
    assert guest.post(f"/api/frame/shows?device={id_}", json={"shows": "calendar"}).status_code == 401
    assert devices(guest)[id_]["shows"] == "photos" and pull(guest, frame)["status"] == 204
    # Nor is it let in by accident: who has the calendar has to have connected it
    assert choose(family, id_, shows="calendar").status_code == 409 and not eink_rows(family)


def test_a_frame_that_has_it(home, monkeypatch):
    family, guest, *_, frame = home
    texts = drawn(monkeypatch)
    id_ = add(family)
    connect(family, id_)
    assert choose(family, id_, shows="calendar").status_code == 200
    assert pull(guest, frame)["status"] == 200 and any(SECRET in t for t in texts)
    # A guest can go on with the other settings, and can neither take its place nor see it elsewhere
    assert choose(guest, id_, shows="calendar", display_seconds=7200).status_code == 200
    assert connect(guest, id_).status_code == 401
    other = add(guest)
    assert connect(guest, other).status_code == 401
    # Removed where every other screen is
    [row] = eink_rows(family)
    texts.clear()
    assert family.delete(f"/api/family/devices/{row['id']}").status_code == 200
    assert not devices(family)[id_]["let_in"]
    assert pull(guest, frame, "p2")["status"] == 200
    assert "Slipp inn denne" in texts and not any(SECRET in t for t in texts)
    choose(family, id_, shows="calendar")
    assert len(eink_rows(family)) == 1
    choose(guest, id_, shows="photos")
    assert not eink_rows(family)


def test_removing_the_device_or_connecting_it_again_leaves_nothing(home):
    family, _guest, *_, _frame = home
    id_ = add(family)
    connect(family, id_)
    choose(family, id_, shows="calendar")
    [before] = eink_rows(family)
    connect(family, id_)
    [after] = eink_rows(family)
    assert before["id"] != after["id"]
    family.delete(f"/api/ui/devices/{id_}")
    assert not eink_rows(family)


def test_its_token_opens_nothing_else(home):
    family, guest, _app, *_, frame = home
    id_ = add(family)
    connect(family, id_)
    choose(family, id_, shows="calendar")
    guest.cookies.set("chairframe_family", frame.settings["token"])
    assert guest.get("/api/family/devices").status_code == 401
    # An e-ink frame alone cannot let anybody in again, so the last browser stays
    rows = family.get("/api/family/devices").json()["devices"]
    assert family.delete(f"/api/family/devices/{next(d['id'] for d in rows if d['me'])}").status_code == 409


def test_the_picture_is_not_found_by_others(home):
    family, guest, _app, config, _clock, frame = home
    id_ = add(family)
    connect(family, id_)
    choose(family, id_, shows="calendar")
    url = pull(guest, frame)["data"]["image_url"].removeprefix(SERVER)
    assert guest.get(url).status_code == 200
    guest.get("/eink_signal?pull_id=p1&success=1", headers={"X-Access-Token": frame.settings["token"]})
    secret = url.rsplit("/", 1)[1].split("-")[0]
    assert devices(guest)[id_]["bloomin8"]["shown"] is None
    for address in ("/api/ui/devices", f"/api/ui/status?device={id_}", f"/api/frame/state?device={id_}"):
        assert secret not in guest.get(address).text
    assert guest.get(url).status_code == 404 and not list((config.cache_dir / "eink").glob("*-0-*"))
    # One that was never fetched
    url = pull(guest, frame, "p2")["data"]["image_url"].removeprefix(SERVER)
    path = config.cache_dir / "eink" / url.rsplit("/", 1)[1]
    import os

    os.utime(path, (time.time() - 1000,) * 2)
    assert guest.get(url).status_code == 404


def test_show_now_goes_only_to_the_frame_that_was_let_in(home, quick):  # noqa: F811
    family, guest, *_, frame = home
    id_ = add(family)
    connect(family, id_)
    choose(family, id_, shows="calendar")
    show_now(guest, id_)
    wait_for(family, id_, "sent")
    assert len(frame.uploads) == 1
    frame.settings = {"token": "another"}  # says the same serial number
    show_now(guest, id_)
    assert "connect it again" in wait_for(family, id_, "failed")["detail"] and len(frame.uploads) == 1


def test_reminders_over_the_photos(home):
    family, guest, app, *_ = home
    ask(guest, "wall")
    app.state.family.reminders.step()
    assert SECRET not in json.dumps(ask(guest, "wall", notes=1))  # off until someone turns it on
    assert choose(guest, "wall", reminders=True).status_code == 401
    assert choose(family, "wall", reminders=True).status_code == 200
    assert choose(guest, "wall", reminders=True, display_seconds=60).status_code == 200  # as it was
    app.state.family.reminders.step()
    assert SECRET in json.dumps(ask(guest, "wall", notes=1))
    assert SECRET not in guest.get("/api/ui/status?device=wall").text
    assert choose(guest, "wall", reminders=False).status_code == 200
    assert SECRET not in json.dumps(ask(guest, "wall", notes=1))


def test_photos_as_before_without_a_calendar(env):  # noqa: F811
    client, _app, *_, _frame = env
    id_ = add(client)
    assert connect(client, id_).status_code == 200
    assert choose(client, id_, shows="calendar").status_code == 200  # not set up: how to is all it can show
    assert choose(client, id_, reminders=True).status_code in (409, 422)
    assert choose(client, id_, shows="photos").status_code == 200
