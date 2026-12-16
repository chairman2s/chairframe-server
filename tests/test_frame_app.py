"""What the Android app (android/) and the open player page ask the server for."""

import re

import pytest
from fakes import make_config
from fastapi.testclient import TestClient

from eo1server.app import create_app
from eo1server.catalog import Catalog
from eo1server.models import Orientation
from eo1server.player import Player

WIDE, TALL = "/api/frame/screen?scr=1280x800", "/api/frame/screen?scr=1080x1920"
SETTINGS = "/api/ui/settings?orientation=landscape"


@pytest.fixture
def env(tmp_path):
    config = make_config(tmp_path)
    with TestClient(create_app(config, background=False)) as client:
        yield client, config


def test_the_night_is_per_show_and_survives_a_restart(env):
    client, config = env
    assert client.get(WIDE).json() == {"night": None}
    client.put(SETTINGS, json={"night": True, "night_from": "22:30"})
    assert client.get(WIDE).json() == {"night": {"from": "22:30", "to": "07:00"}}
    assert client.get(TALL).json() == {"night": None}
    again = Player(config, Catalog(config), orientation=Orientation.LANDSCAPE)
    again.load()
    assert (again.night_on, again.night_from, again.night_to) == (True, "22:30", "07:00")


@pytest.mark.parametrize("bad", ["24:00", "7:00", "12:60", "", "07:00\n", "noon"])
def test_only_real_times(env, bad):
    client, _ = env
    assert client.put(SETTINGS, json={"night_to": bad}).status_code == 422


def test_the_page_can_tell_that_the_server_has_a_newer_one(env):
    client, _ = env
    inside = re.search(r'VERSION = "([0-9a-f]{12})"', client.get("/play").text)
    assert inside and client.get("/api/frame/state?client=page").json()["page"] == inside[1]
    assert "page" not in client.get("/api/frame/state?scr=1080x1920").json()
