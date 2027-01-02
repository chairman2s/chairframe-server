"""Bloomin8 frames (bloomin8.py), with a stand-in that does what the maker's description says."""

import http.client
import io
import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fakes import Clock, make_config
from fastapi.testclient import TestClient
from PIL import Image
from test_devices import devices, serve

from chairframe import bloomin8
from chairframe.models import Kind, Orientation, Rendition

SERVER = "http://192.168.1.13:8090"
HOUR = 3600


class Frame:
    """Awake at 192.168.1.50."""

    def __init__(self, monkeypatch):
        self.info = {"sn": "ABC123", "width": 1200, "height": 1600, "battery": 81}
        self.settings, self.refuses, self.tells = {}, False, True
        self.awake, self.uploads = True, []
        frame = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript")  # as the real one
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply(frame.info if self.path == "/deviceInfo" else frame.settings if frame.tells else {})

            def do_POST(self):
                assert self.headers["Content-Type"].startswith("multipart/form-data; boundary=")
                frame.uploads.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                self.reply({"status": 100, "path": "/gallerys/default/"})

            def do_PUT(self):
                assert self.path == "/upstream/pull_settings"
                frame.settings = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply({"upstream_on": not frame.refuses})

            def log_message(self, *_):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()
        real, port = http.client.HTTPConnection, self.http.server_port

        def to_frame(ip, _port, timeout):
            return real("127.0.0.1", port if ip == "192.168.1.50" and frame.awake else 1, timeout=timeout)

        monkeypatch.setattr(bloomin8.http.client, "HTTPConnection", to_frame)


@pytest.fixture
def env(tmp_path, monkeypatch):
    frame, clock = Frame(monkeypatch), Clock(1_800_000_000.0)
    config = make_config(tmp_path)
    app = serve(config, clock)
    with TestClient(app, base_url=SERVER) as client:
        yield client, app, config, clock, frame
    frame.http.shutdown()
    frame.http.server_close()


def photo(config, rel, size=(1200, 1600), color=(90, 120, 60)):
    p = config.photos_dir / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(p, "JPEG", progressive=True)
    return p


def add(client, orientation="portrait"):
    r = client.post("/api/ui/devices", json={"name": "Stue", "type": "eink", "orientation": orientation})
    return r.json()["added"]


def connect(client, id_, address="192.168.1.50"):
    return client.post(f"/api/ui/devices/{id_}/bloomin8", json={"address": address})


def pull(client, frame, pull_id="p1", battery="80"):
    r = client.get(
        f"/eink_pull?device_id=x&pull_id={pull_id}&cron_time=2026-12-19T10:00:00Z&battery={battery}",
        headers={"X-Access-Token": frame.settings["token"]},
    )
    assert r.status_code == 200 and r.headers["content-type"] == "application/json" and r.headers["content-length"]
    return r.json()


def shown(client, frame, pull_id="p1", success=1):
    r = client.get(
        f"/eink_signal?pull_id={pull_id}&success={success}", headers={"X-Access-Token": frame.settings["token"]}
    )
    assert r.status_code == 200


def wake(body):
    s = body["data"]["next_cron_time"]
    assert s.endswith("Z")
    return datetime.fromisoformat(s).timestamp()


def test_connecting(env):
    client, _, _, clock, frame = env
    id_ = add(client)
    assert devices(client)[id_]["bloomin8"] is None
    d = {x["id"]: x for x in connect(client, id_).json()["devices"]}[id_]
    assert d["bloomin8"] == {
        "battery": 81,
        "wakes_at": clock() + 90,
        "shown": None,
        "serial": "ABC123",
        "address": "192.168.1.50",
        "show": None,
    }
    assert d["screen"] == "1200x1600" and not d["play"]
    s = frame.settings
    assert s["upstream_on"] is True and s["upstream_url"] == SERVER and len(s["token"]) > 20
    assert datetime.fromisoformat(s["cron_time"]).timestamp() == clock() + 90
    assert s["token"] not in client.get("/api/ui/devices").text
    st = client.get(f"/api/ui/status?device={id_}").json()
    assert st["settings"]["display_seconds"] == 6 * HOUR


def test_the_loop(env):
    client, app, config, clock, frame = env
    photo(config, "A/one.jpg")
    photo(config, "A/two.jpg")
    app.state.fill()
    id_ = add(client)
    connect(client, id_)
    clock.advance(90)
    first = pull(client, frame)
    assert first["status"] == 200 and first["type"] == "SHOW"
    url = first["data"]["image_url"]
    assert url.startswith(SERVER + "/media/eink/") and url.endswith("_P.jpg")
    assert pull(client, frame, "p2")["data"]["image_url"] == url  # it never said that it shows it
    shown(client, frame, "p1")  # an old one: not what counts
    assert pull(client, frame, "p3")["status"] == 200
    shown(client, frame, "p3")
    again = pull(client, frame, "p4")
    assert again["status"] == 204 and "image_url" not in again["data"] and clock() < wake(again)
    clock.t = wake(again)
    second = pull(client, frame, "p5")
    assert second["data"]["image_url"] != url and wake(second) == pytest.approx(clock() + 6 * HOUR, abs=20)
    shown(client, frame, "p5")
    clock.t = wake(second) - 600  # it woke a little early: the next picture now, and no second wake for it
    early = pull(client, frame, "p6")
    assert early["status"] == 200 and early["data"]["image_url"] == url
    assert wake(early) == pytest.approx(clock() + 6 * HOUR, abs=20)
    assert devices(client)[id_]["bloomin8"]["battery"] == 80


def test_a_failed_one_is_offered_again(env):
    client, app, config, _, frame = env
    photo(config, "A/one.jpg")
    app.state.fill()
    connect(client, add(client))
    url = pull(client, frame)["data"]["image_url"]
    shown(client, frame, success=0)
    assert pull(client, frame, "p2")["data"]["image_url"] == url


def test_the_jpeg_is_what_the_frame_can_read(env):
    client, app, config, _, frame = env
    photo(config, "A/one.jpg", (3000, 4500))
    app.state.fill()
    connect(client, add(client))
    r = client.get(pull(client, frame)["data"]["image_url"], headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert int(r.headers["content-length"]) == len(r.content)
    assert "transfer-encoding" not in r.headers and "content-encoding" not in r.headers
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (1200, 1600) and im.mode == "RGB" and "progressive" not in im.info
    assert b"\xff\xc0" in r.content and b"\xff\xc2" not in r.content


def test_a_landscape_one_is_stored_turned(env):
    client, app, config, _, frame = env
    p = photo(config, "A/land.jpg", (1600, 1200), (0, 0, 0))
    im = Image.open(p).convert("RGB")
    im.paste((255, 0, 0), (0, 0, 800, 1200))  # the left half is red
    im.save(p)
    app.state.fill()
    connect(client, add(client, "landscape"))
    url = pull(client, frame)["data"]["image_url"]
    im = Image.open(io.BytesIO(client.get(url).content))
    assert url.endswith("_L.jpg") and im.size == (1200, 1600)
    assert im.getpixel((600, 100))[0] > 200 and im.getpixel((600, 1500))[0] < 30  # turned clockwise: left is up
    back = im.transpose(Image.Transpose.ROTATE_90)  # what the frame does
    assert back.getpixel((100, 600))[0] > 200


def test_crops_a_little_and_never_much():
    def of(size):
        im = Image.new("RGB", size, (0, 0, 255))
        im.paste((255, 255, 255), (0, 0, size[0], size[1] // 20))  # along the top
        return bloomin8.for_panel(im, 1, (1200, 1600))

    assert of((2000, 3000)).getpixel((600, 5))[2] == 255  # 2:3 fills the panel
    assert of((2000, 3000)).getpixel((5, 800)) == of((2000, 3000)).getpixel((600, 800))
    tall = of((1080, 1920))
    assert min(tall.getpixel((600, 20))) > 240  # whole: its top is there
    assert tall.getpixel((5, 800)) != tall.getpixel((600, 800))  # beside it its own edges, darker
    assert of((480, 800)).size == (1200, 1600)


def test_black_and_white_stay_and_the_rest_gets_brighter():
    ramp = Image.new("RGB", (256, 1))
    ramp.putdata([(v, v, v) for v in range(256)])
    bright = bloomin8._brighter(ramp)
    out = [bright.getpixel((v, 0))[0] for v in range(256)]
    assert out[0] == 0 and out[255] == 255 and out == sorted(out)
    assert all(out[v] > v for v in range(1, 240)) and all(out[v] >= v for v in range(256))


def test_nothing_to_show_still_wakes_again(env):
    client, _, _, clock, frame = env
    connect(client, add(client))
    body = pull(client, frame, battery="?")
    assert body["status"] == 204 and wake(body) == clock() + HOUR


def test_a_damaged_file_falls_back_to_another(env):
    client, app, config, _, frame = env
    (config.photos_dir / "A").mkdir()
    (config.photos_dir / "A" / "broken.jpg").write_bytes(b"x")
    photo(config, "A/good.jpg")
    app.state.fill()
    connect(client, add(client))
    for n in range(3):
        body = pull(client, frame, f"p{n}")
        assert body["status"] == 200 and client.get(body["data"]["image_url"]).status_code == 200
        client.post("/api/now/next?device=stue")


def test_never_wakes_too_often(env):
    client, app, config, clock, frame = env
    photo(config, "A/one.jpg")
    app.state.fill()
    id_ = add(client)
    connect(client, id_)
    client.put(f"/api/ui/settings?device={id_}", json={"display_seconds": 30})
    assert wake(pull(client, frame)) == clock() + 600


def test_a_special_day_stands_still(env):
    client, app, config, _, frame = env
    occ = config.cache_dir / "occ" / "img"
    occ.mkdir(parents=True)
    Image.new("RGB", (1080, 1920), (200, 30, 30)).save(occ / "scene.poster.jpg")
    show = app.state.player.occasions
    id_ = add(client)
    connect(client, id_)
    video = Rendition(Kind.VIDEO, "occ/vid/scene.mp4", 5, "occ/img/scene.poster.jpg", Orientation.PORTRAIT)
    day = show.describe([])["occasions"][0]
    show.preview(day["id"])
    show.scene_for = lambda o, d: video
    body = pull(client, frame)
    assert body["status"] == 200 and client.get(body["data"]["image_url"]).status_code == 200


def test_who_is_refused(env):
    client, _, _, clock, frame = env
    id_ = add(client)
    assert connect(client, "landscape").status_code == 409
    for address in ("192.168.1.51", "8.8.8.8", "127.0.0.1", "169.254.1.1", "frame.local", "192.168.1.50/x"):
        r = connect(client, id_, address)
        assert r.status_code == 409 and r.json()["detail"], address
    r = client.post(
        f"/api/ui/devices/{id_}/bloomin8", json={"address": "192.168.1.50"}, headers={"host": "zima.local:8090"}
    )
    assert r.status_code == 409 and "IP address" in r.json()["detail"]
    frame.refuses = True
    assert connect(client, id_).status_code == 409
    frame.info = {"hello": 1}
    assert connect(client, id_).status_code == 409
    assert devices(client)[id_]["bloomin8"] is None
    for token in ("", "nonsense", "æ"):
        r = client.get("/eink_pull", headers={"X-Access-Token": token.encode()})
        assert r.status_code == 200 and r.json()["status"] == 401 and wake(r.json()) == clock() + 24 * HOUR
    assert client.get("/media/eink/..%2fstate.json").status_code == 404


def test_survives_a_restart(env):
    client, app, config, clock, frame = env
    photo(config, "A/one.jpg")
    app.state.fill()
    id_ = add(client)
    connect(client, id_)
    pull(client, frame)
    shown(client, frame)
    app.state.catalog.save()
    with TestClient(serve(config, clock), base_url=SERVER) as after:
        assert pull(after, frame, "p9")["status"] == 204  # still on its panel: not drawn again
        assert devices(after)[id_]["bloomin8"]["battery"] == 80


def test_connecting_it_to_another_device_moves_it(env):
    client, *_, frame = env
    a = add(client)
    connect(client, a)
    old = frame.settings["token"]
    b = add(client, "landscape")
    connect(client, b)
    d = devices(client)
    assert d[a]["bloomin8"] is None and d[b]["bloomin8"]
    assert client.get("/eink_pull", headers={"X-Access-Token": old}).json()["status"] == 401


def show_now(client, id_):
    return client.post(f"/api/ui/devices/{id_}/show")


def state_of(client, id_):
    return devices(client)[id_]["bloomin8"]["show"]


def wait_for(client, id_, *states):
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if (s := state_of(client, id_)) and s["state"] in states:
            return s
        time.sleep(0.01)
    raise AssertionError(state_of(client, id_))


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(bloomin8, "SHOW_EVERY", 0.02)


def test_show_now_waits_until_it_wakes(env, quick):
    client, app, config, _, frame = env
    photo(config, "A/one.jpg")
    photo(config, "A/two.jpg")
    app.state.fill()
    id_ = add(client)
    connect(client, id_)
    frame.awake = False
    r = show_now(client, id_)
    assert r.status_code == 202
    first = state_of(client, id_)
    assert first["state"] == "waking"
    show_now(client, id_)
    assert state_of(client, id_)["id"] == first["id"]  # one at a time
    client.post(f"/api/now/next?device={id_}")  # still asleep: it gets what is on when it wakes
    on = client.get(f"/api/ui/status?device={id_}").json()["now"]["id"]
    frame.awake = True
    assert wait_for(client, id_, "sent", "failed") == {"id": first["id"], "state": "sent", "detail": None}
    [(path, body)] = frame.uploads
    assert path == "/upload?filename=chairframe_P.jpg&gallery=default&show_now=1"
    jpeg = body[body.index(b"\r\n\r\n") + 4 : body.rindex(b"\r\n--")]
    assert Image.open(io.BytesIO(jpeg)).size == (1200, 1600)
    b = devices(client)[id_]["bloomin8"]
    assert b["shown"] == on and b["serial"] == "ABC123" and b["address"] == "192.168.1.50"
    assert pull(client, frame)["status"] == 204  # it has it already
    show_now(client, id_)  # again, also when it is there: its app may have shown something else
    assert wait_for(client, id_, "sent")["id"] != first["id"] and len(frame.uploads) == 2


def test_show_now_gives_up(env, quick, monkeypatch):
    client, app, config, _, frame = env
    photo(config, "A/one.jpg")
    app.state.fill()
    id_ = add(client)
    assert show_now(client, id_).status_code == 409 and show_now(client, "eo1").status_code == 409
    connect(client, id_)
    monkeypatch.setattr(bloomin8, "SHOW_FOR", 0.1)
    frame.awake = False
    show_now(client, id_)
    assert "did not wake" in wait_for(client, id_, "failed")["detail"]
    frame.awake, frame.info = True, frame.info | {"sn": "OTHER"}
    show_now(client, id_)
    assert "did not wake" in wait_for(client, id_, "failed")["detail"]  # it may have a new address
    app.state.devices.get(id_).bloomin8.asked_from = "192.168.1.50"
    show_now(client, id_)
    assert "another device" in wait_for(client, id_, "failed")["detail"] and not frame.uploads


def test_show_now_finds_its_new_address(env, quick):
    client, app, config, *_ = env
    photo(config, "A/one.jpg")
    app.state.fill()
    id_ = add(client)
    connect(client, id_)
    link = app.state.devices.get(id_).bloomin8
    link.address, link.asked_from = "192.168.1.60", "192.168.1.50"  # the router gave it another one
    show_now(client, id_)
    assert wait_for(client, id_, "sent") and link.address == "192.168.1.50"


def test_the_token_is_never_shown(env):
    client, *_, frame = env
    id_ = add(client)
    connect(client, id_)
    assert frame.settings["token"] not in client.get(f"/api/ui/status?device={id_}").text
