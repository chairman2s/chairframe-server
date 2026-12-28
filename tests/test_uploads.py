"""Photos sent to the server: by a program with the key, and by a phone with the code from a QR code."""

import hashlib
import io
import json
import random

import pytest
from fakes import Clock, FakeRender, add, fake_check, fake_probe, make_config
from fastapi.testclient import TestClient
from PIL import Image

from chairframe import qrcard, uploads
from chairframe.app import _for_phones, create_app
from chairframe.catalog import Catalog
from chairframe.config import Limits
from chairframe.player import Player

KEY = {"Authorization": "Bearer k"}


@pytest.fixture
def env(tmp_path):
    config, clock = make_config(tmp_path, notify_key="k", limits=Limits(max_upload_bytes=1000)), Clock()
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    add(config, "Trips/own.jpg")
    player = Player(config, catalog, clock=clock, rng=random.Random(1))
    with TestClient(create_app(config, catalog=catalog, player=player, clock=clock, background=False)) as client:
        client.scan = lambda: (catalog.rescan(), catalog.run_pending())
        client.scan()
        yield client, clock, config


def put(client, name="sea.jpg", body=b"photo", album="Trips", headers=KEY):
    return client.put(f"/api/albums/{album}/photos/{name}", content=body, headers=headers)


def code(client):
    return {"X-Add-Code": client.post("/api/ui/add-code").json()["url"].split("#")[1]}


def ready(client, device="eo1"):
    return {a["name"]: a["ready"] for a in client.get(f"/api/ui/status?device={device}").json()["albums"]}


def test_a_program_sends_a_photo_and_it_plays(env):
    client, _, config = env
    r = put(client)
    assert r.status_code == 201
    d = r.json()
    assert (d["album"], d["name"], d["title"], d["orientation"], d["status"]) == (
        "Trips", "sea.jpg", "sea", "portrait", "waiting",
    )  # fmt: skip
    assert d["sha256"] == hashlib.sha256(b"photo").hexdigest() and [f["id"] for f in d["frames"]] == ["eo1"]
    client.scan()
    assert ready(client) == {"Trips": 2}  # with the library's own, in one album
    assert client.get("/api/albums/Trips/photos", headers=KEY).json()["photos"][0]["status"] == "ready"
    assert [p.name for p in (config.photos_dir / "Trips").iterdir()] == ["own.jpg"]  # the library is not touched


def test_the_same_again_a_new_version_and_away(env):
    client, _, _ = env
    first = put(client).json()
    again = put(client)
    assert again.status_code == 200 and again.json()["unchanged"] and again.json()["id"] == first["id"]
    assert put(client, body=b"another").status_code == 201
    client.scan()
    photos = client.get("/api/albums/trips/photos", headers=KEY).json()["photos"]  # whatever the case
    assert [p["sha256"] for p in photos] == [hashlib.sha256(b"another").hexdigest()]
    assert client.delete("/api/albums/Trips/photos/sea.jpg", headers=KEY).json() == {"deleted": True}
    assert client.delete("/api/albums/Trips/photos/own.jpg", headers=KEY).json() == {"deleted": False}
    client.scan()
    assert ready(client) == {"Trips": 1}


def test_an_album_must_be_there_or_be_made(env):
    client, _, _ = env
    r = put(client, album="Trisp")
    assert r.status_code == 404 and "create it first" in r.json()["detail"]
    assert client.post("/api/albums", json={"name": " Summer  2026 "}, headers=KEY).json() == {
        "name": "Summer 2026", "new": True,
    }  # fmt: skip
    assert client.post("/api/albums", json={"name": "summer 2026"}, headers=KEY).json()["new"] is False
    assert [a["name"] for a in client.get("/api/albums", headers=KEY).json()["albums"]] == ["Summer 2026", "Trips"]
    assert put(client, album="Summer 2026").status_code == 201


@pytest.mark.parametrize("name", ["", " ", "..", ".hidden", "~uploads", "a/b", "a\\b", "a\0b", "x" * 61, "@eaDir"])
def test_bad_album_names(env, name):
    client, _, _ = env
    assert client.post("/api/albums", json={"name": name}, headers=KEY).status_code == 422


def test_what_is_refused(env):
    client, _, config = env
    for name, status, why in (
        ("square.jpg", 422, "square"), ("bad.jpg", 422, "cannot be read"), ("long.mp4", 422, "too long"),
        ("notes.txt", 422, "kind"), (".sea.jpg", 422, "name"), ("..%2Fsea.jpg", 404, ""),
    ):  # fmt: skip
        r = put(client, name)
        assert r.status_code == status and why in str(r.json()["detail"]), name
    assert put(client, body=b"x" * 1001).status_code == 413
    assert put(client, body=iter([b"x" * 600, b"x" * 600])).status_code == 413  # it did not say how long
    assert put(client, body=b"").status_code == 422
    assert put(client, headers={}).status_code == 401
    left = [p for p in config.uploads_dir.rglob("*") if p.is_file()]
    assert left == []


def test_a_full_disk(env, monkeypatch):
    client, _, _ = env
    monkeypatch.setattr(uploads, "KEEP_FREE", 1 << 62)
    assert put(client).status_code == 507


def test_a_phone_can_only_add(env):
    client, clock, _ = env
    phone = code(client)
    assert client.get("/api/albums", headers=phone).status_code == 200
    send = {"params": {"name": "image.jpg"}, "headers": phone}
    names = [client.post("/api/albums/Trips/photos", content=c, **send).json()["name"] for c in (b"1", b"2", b"1")]
    assert names == ["image.jpg", "image (2).jpg", "image.jpg"]  # iPhones call them all image.jpg
    assert put(client, "image.jpg", b"3", headers=phone).status_code == 401
    assert client.get("/api/albums/Trips/photos", headers=phone).status_code == 401
    assert client.delete("/api/albums/Trips/photos/image.jpg", headers=phone).status_code == 401
    assert client.post("/api/notify", json={"message": "x"}, headers=phone).status_code == 401
    clock.advance(uploads.CODE_SECONDS)
    r = client.get("/api/albums", headers=phone)
    assert r.status_code == 401 and "too old" in r.json()["detail"]
    assert client.get("/api/albums", headers={"X-Add-Code": "guess"}).status_code == 401


def test_the_web_ui_deletes_only_what_was_added(env):
    client, _, _ = env
    put(client)
    client.scan()
    photos = client.get("/api/ui/uploads").json()["photos"]
    assert [p["name"] for p in photos] == ["sea.jpg"]
    assert client.delete(f"/api/ui/uploads/{photos[0]['id']}").json() == {"photos": []}
    assert client.delete("/api/ui/uploads/0123").status_code == 404


def test_the_library_out_of_reach_does_not_hold_up_what_is_added(env):
    client, _, config = env
    put(client)
    (config.photos_dir / "Trips/own.jpg").unlink()
    (config.photos_dir / "Trips").rmdir()
    client.scan()
    assert ready(client) == {"Trips": 2}
    config.photos_dir.rmdir()
    put(client, "two.jpg")
    client.delete("/api/albums/Trips/photos/sea.jpg", headers=KEY)
    client.scan()
    assert ready(client) == {"Trips": 2}  # own (kept) and two


def test_they_are_there_after_a_restart(env):
    client, _, config = env
    put(client)
    client.scan()
    again = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender())
    again.rescan()
    assert "~uploads/Trips/sea.jpg" in {e.source.rel for e in again.entries()}


def test_the_qr_code_on_a_frame(env, monkeypatch):
    client, _, _ = env
    shown = []
    monkeypatch.setattr(qrcard, "card", lambda url, size, album=None: shown.append((url, size)) or _jpeg(size))
    wide = "/api/frame/state?client=page&device=landscape&scr=1280x800&notes=1"
    client.get(wide, headers={"Host": "192.168.1.13:8090"})
    r = client.post("/api/ui/devices/landscape/qr", headers={"Host": "nas.local:8090"})
    assert r.json() == {"seconds": 300, "album": None}
    ((url, size),) = shown
    assert url.startswith("http://192.168.1.13:8090/add#") and size == (1920, 1200)
    assert client.get(wide).json()["notification"]["left_ms"] > 299_000
    assert client.get("/api/albums", headers={"X-Add-Code": url.split("#")[1]}).status_code == 200
    client.post("/api/ui/devices", json={"name": "Ink", "type": "eink"})
    assert client.post("/api/ui/devices/ink/qr").status_code == 409
    assert client.post("/api/ui/devices/nobody/qr").status_code == 404
    client.put("/api/ui/settings", json={"notifications": False})
    assert client.post("/api/ui/devices/eo1/qr").status_code == 409


def test_a_code_for_one_album(env, monkeypatch):
    """A party: the guests only choose photos."""
    client, clock, _ = env
    shown = []
    monkeypatch.setattr(qrcard, "card", lambda url, size, album=None: shown.append((url, album)) or _jpeg(size))
    qr = "/api/ui/devices/eo1/qr"
    r = client.post(qr, json={"album": "Party", "seconds": 3600})
    assert r.json() == {"seconds": 3600, "album": "Party"} and shown[0][1] == "Party"
    guest = {"X-Add-Code": shown[0][0].split("#")[1]}
    d = client.get("/api/albums", headers=guest).json()
    assert d == {"albums": [{"name": "Party", "occasion": None}], "only": "Party"}  # no word about the others
    send = {"params": {"name": "a.jpg"}, "headers": guest, "content": b"1"}
    assert client.post("/api/albums/Party/photos", **send).status_code == 201
    assert client.post("/api/albums/Trips/photos", **send).status_code == 403
    assert client.post("/api/albums", json={"name": "Mine"}, headers=guest).status_code == 403
    clock.advance(11 * 3600)  # late in the evening
    assert client.post("/api/albums/Party/photos", **send).status_code == 200
    clock.advance(3600)
    assert client.post("/api/albums/Party/photos", **send).status_code == 401
    assert client.post(qr, json={"album": "trips"}).json()["album"] == "Trips"  # the one that is there
    assert client.post(qr, json={"album": "../x"}).status_code == 422
    assert [a["name"] for a in client.get("/api/ui/albums").json()["albums"]] == ["Party", "Trips"]


def _jpeg(size):
    out = io.BytesIO()
    Image.new("RGB", size).save(out, "JPEG")
    return out.getvalue()


def test_the_address_in_the_qr_code():
    assert _for_phones("nas.local:8090", "192.168.1.13:8090") == "192.168.1.13:8090"
    assert _for_phones("", "nas.local:8090") == "nas.local:8090"
    assert _for_phones("localhost:8090", "127.0.0.1:8090") is None
    assert _for_phones("evil/#@x", "[fd00::1]:8090") == "[fd00::1]:8090"


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1200)])
def test_the_qr_picture_has_the_frames_shape(size):
    for album in (None, "Party", "W" * 60):
        with Image.open(io.BytesIO(qrcard.card("http://192.168.1.13:8090/add#abcdefghijklmnop", size, album))) as im:
            assert im.size == size


def test_the_page_for_phones(env):
    client, _, _ = env
    assert "Legg til bilder" in client.get("/add").text


# ---- what ChairPhoto sends with a file (docs/chairphoto.md) ----


def frames_of(r):
    return [f["id"] for f in r.json()["frames"]]


def a_three_by_four_frame(client):
    client.get("/api/frame/state?client=page&scr=1200x1600&device=hall")


def test_a_file_for_one_shape_of_frame(env):
    client, _, _ = env
    a_three_by_four_frame(client)
    tall = client.put("/api/albums/Trips/photos/sea (9x16).jpg?shape=9x16", content=b"tall", headers=KEY)
    four = client.put("/api/albums/Trips/photos/sea (3x4).jpg?shape=3x4", content=b"four", headers=KEY)
    anywhere = put(client)
    assert (frames_of(tall), frames_of(four), frames_of(anywhere)) == (["eo1"], ["hall"], ["eo1", "hall"])
    client.scan()
    assert ready(client) == ready(client, "hall") == {"Trips": 3}  # own.jpg, sea.jpg and the one of its shape
    photos = {p["name"]: p for p in client.get("/api/albums/Trips/photos", headers=KEY).json()["photos"]}
    assert {n: p["shape"] for n, p in photos.items()} == {
        "sea (9x16).jpg": "9x16",
        "sea (3x4).jpg": "3x4",
        "sea.jpg": None,
    }


def test_a_put_says_everything_about_the_file(env):
    client, _, _ = env
    a_three_by_four_frame(client)
    url = "/api/albums/Trips/photos/sea (3x4).jpg"
    client.put(f"{url}?shape=3x4&title=Sunset", content=b"four", headers=KEY)
    again = client.put(url, content=b"four", headers=KEY)  # the same file, now for any frame and without a title
    assert again.json()["unchanged"] and again.json()["shape"] is None and frames_of(again) == ["eo1", "hall"]
    assert (again.json()["title"], again.json()["own_title"]) == ("sea (3x4)", None)


def test_a_shape_no_frame_has_is_kept(env):
    client, _, _ = env
    r = client.put("/api/albums/Trips/photos/sea.jpg?shape=2x3", content=b"photo", headers=KEY)
    assert r.status_code == 201 and r.json()["shape"] == "2x3" and frames_of(r) == []
    client.scan()
    assert ready(client) == {"Trips": 1}
    a_three_by_four_frame(client)  # 2:3 is not 3:4 either
    assert ready(client, "hall") == {"Trips": 1}


def test_a_post_of_the_same_file_keeps_what_it_had(env):
    client, _, _ = env
    first = client.post("/api/albums/Trips/photos?name=sea.jpg&shape=9x16&title=Sea", content=b"photo", headers=KEY)
    again = client.post("/api/albums/Trips/photos?name=sea.jpg", content=b"photo", headers=KEY)
    assert first.status_code == 201 and again.json()["unchanged"]
    assert (again.json()["shape"], again.json()["title"]) == ("9x16", "Sea")


@pytest.mark.parametrize("shape", ["1x1", "0x16", "9x101", "nine", "9x", "9:16", "-9x16"])
def test_shapes_that_make_no_sense(env, shape):
    client, _, _ = env
    r = client.put(f"/api/albums/Trips/photos/sea.jpg?shape={shape}", content=b"photo", headers=KEY)
    assert r.status_code == 422 and "shape" in r.json()["detail"]


def test_a_title_of_its_own_is_what_the_frames_show(env):
    client, _, _ = env
    r = client.put("/api/albums/Trips/photos/sea (9x16).jpg?title=  Sunset  at   sea ", content=b"photo", headers=KEY)
    assert (r.json()["title"], r.json()["own_title"]) == ("Sunset at sea", "Sunset at sea")
    client.scan()
    titles = set()
    for _ in range(4):
        titles.add(client.get("/api/frame/state").json()["item"]["title"])
        client.post("/api/now/next")
    assert titles == {"own", "Sunset at sea"}
    too_long = client.put(f"/api/albums/Trips/photos/sea.jpg?title={'x' * 201}", content=b"photo", headers=KEY)
    assert too_long.status_code == 422


def test_shape_and_title_after_a_restart(env):
    client, clock, config = env
    client.put("/api/albums/Trips/photos/sea.jpg?shape=3x4&title=Sea", content=b"photo", headers=KEY)
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    with TestClient(create_app(config, catalog=catalog, clock=clock, background=False)) as again:
        assert catalog.label("~uploads/Trips/sea.jpg").title == "Sea"
        p = again.get("/api/albums/Trips/photos", headers=KEY).json()["photos"][0]
        assert (p["shape"], p["title"], p["sha256"]) == ("3x4", "Sea", hashlib.sha256(b"photo").hexdigest())


def test_an_older_servers_index_is_read(env):
    client, clock, config = env
    put(client)
    index = config.uploads_dir / ".index.json"
    st = (config.uploads_dir / "Trips" / "sea.jpg").stat()
    index.write_text(json.dumps({"Trips/sea.jpg": [st.st_size, st.st_mtime_ns, "from the old index"]}))
    catalog = Catalog(config, probe=fake_probe, check=fake_check, render=FakeRender(), clock=clock)
    with TestClient(create_app(config, catalog=catalog, clock=clock, background=False)) as again:
        p = again.get("/api/albums/Trips/photos", headers=KEY).json()["photos"][0]
        assert (p["sha256"], p["shape"], p["own_title"]) == ("from the old index", None, None)
        put(again, "sun.jpg")  # the next change writes the new format, with what the old one had
    files = json.loads(index.read_text())["files"]
    assert files["Trips/sea.jpg"]["sha256"] == "from the old index" and "Trips/sun.jpg" in files


def test_what_this_server_can_do(env):
    client, _, _ = env
    info = client.get("/api/ui/info").json()
    assert info["name"] == "ChairFrame-Server" and info["features"] == ["sizes", "shape", "title", "morning_page"]


def test_every_device_has_a_size_and_a_kind_of_display(env):
    client, _, _ = env
    a_three_by_four_frame(client)
    sizes = {d["id"]: (d["width"], d["height"], d["display"]) for d in client.get("/api/ui/devices").json()["devices"]}
    assert sizes == {
        "eo1": (1080, 1920, "colour"),  # never says, but is always this
        "landscape": (None, None, "colour"),  # nothing has asked as it yet
        "hall": (1200, 1600, "colour"),
    }
    client.put("/api/ui/devices/hall", json={"type": "eink"})
    hall = next(d for d in client.get("/api/ui/devices").json()["devices"] if d["id"] == "hall")
    assert hall["display"] == "eink"
