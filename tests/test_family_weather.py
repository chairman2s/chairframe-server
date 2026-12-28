"""The weather (family/weather.py) with a pretend Open-Meteo; nothing here goes to the network."""

import httpx
import pytest

from chairframe.family import weather
from chairframe.family.store import Store
from chairframe.family.weather import Weather

NOW = 1_798_466_400.0
BERGEN = {"name": "Bergen", "lat": 60.39, "lon": 5.32}
ANSWER = {
    "daily": {
        "time": ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"],
        "weather_code": [3, 71, None, 66],
        "temperature_2m_max": [4.6, -0.4, 1, 2.0],
        "temperature_2m_min": [-1.2, -6.5, 0, 0.0],
        "precipitation_sum": [0.0, 3.25, 0, None],
    }
}


class Sky:
    def __init__(self):
        self.answer, self.asked = ANSWER, []

    def __call__(self, url, params):
        self.asked.append((url, params))
        if self.answer is None:
            raise weather.NoAnswer("away")
        return self.answer


class House:
    def __init__(self, path):
        self.path, self.now, self.sky = path, NOW, Sky()
        self.store = Store(path / "family.sqlite3", clock=lambda: self.now, durable=False)
        self.start()

    def start(self):
        self.weather = Weather(self.store, self.path / "weather.json", lambda: self.now, self.sky)

    def settings(self, **values):
        (out,) = self.store.apply("wall", [{"coll": "settings", "key": "family", "set": values}])
        assert "error" not in out, out


@pytest.fixture
def house(tmp_path):
    h = House(tmp_path)
    yield h
    h.store.close()


def test_off_without_a_place(house):
    house.weather.step()
    assert house.sky.asked == [] and house.weather.days() == {}


def test_asked_once_an_hour(house):
    house.settings(place=BERGEN | {"lat": 60.39299}, tz="Europe/Oslo")
    rev = house.store.rev
    assert house.weather.step() == 3600
    ((url, params),) = house.sky.asked
    assert url == weather.FORECAST
    assert (params["latitude"], params["longitude"], params["timezone"]) == (60.39, 5.32, "Europe/Oslo")
    assert house.weather.days() == {
        "2026-12-28": {"icon": "cloud", "max": 5, "min": -1, "rain": 0.0},
        "2026-12-29": {"icon": "snow", "max": 0, "min": -6, "rain": 3.2},
        "2026-12-31": {"icon": "sleet", "max": 2, "min": 0, "rain": 0.0},
    }
    assert house.store.rev == rev + 1  # so that the pages read again
    house.now += 1800
    assert house.weather.step() == 1800
    house.start()  # a restart asks no more often
    assert house.weather.step() == 1800 and house.weather.days()
    assert len(house.sky.asked) == 1
    house.now += 1800
    house.weather.step()
    assert len(house.sky.asked) == 2


def test_away_then_too_old(house):
    house.settings(place=BERGEN)
    house.weather.step()
    house.sky.answer = None
    waits = []
    for _ in range(6):
        house.now += 3600 if not waits else waits[-1]
        waits.append(house.weather.step())
    assert waits == [300, 600, 1200, 2400, 3600, 3600]
    assert house.weather.days()
    house.now = NOW + 12 * 3600
    rev = house.store.rev
    house.weather.step()
    assert house.weather.days() == {} and house.store.rev == rev + 1


def test_another_place_and_none(house):
    house.settings(place=BERGEN)
    house.weather.step()
    house.settings(place={"name": "Oslo", "lat": 59.91, "lon": 10.75})
    assert house.weather.days() == {}  # never one place's weather for another
    house.weather.step()
    assert len(house.sky.asked) == 2 and house.weather.days()
    house.settings(place=None)
    house.weather.step()
    assert house.weather.days() == {} and not (house.path / "weather.json").exists()


@pytest.mark.parametrize("answer", [{}, {"daily": 5}, {"daily": {"time": ["2026-12-28"]}}, {"error": True}])
def test_an_answer_that_is_none(house, answer):
    house.settings(place=BERGEN)
    house.sky.answer = answer
    assert house.weather.step() == 300


def test_every_code_has_a_picture():
    codes = [
        0,
        1,
        2,
        3,
        45,
        48,
        51,
        53,
        55,
        56,
        57,
        61,
        63,
        65,
        66,
        67,
        71,
        73,
        75,
        77,
        80,
        81,
        82,
        85,
        86,
        95,
        96,
        97,
        99,
    ]
    assert {weather.icon(c) for c in codes} == {"sun", "partly", "cloud", "fog", "rain", "sleet", "snow", "thunder"}
    assert weather.icon(4) == ""


def test_places():
    asked = []

    def fetch(url, params):
        asked.append((url, params))
        found = {"name": "Oslo", "latitude": 59.91273, "longitude": 10.74609, "admin1": "Oslo", "country": "Norge"}
        return {"results": [found, {"name": "Nowhere"}, 5]}

    assert weather.places("oslo", "nb", fetch) == [{"name": "Oslo", "region": "Norge", "lat": 59.91, "lon": 10.75}]
    assert asked[0][0] == weather.SEARCH and asked[0][1]["language"] == "no"
    assert weather.places("xx", "en", lambda url, params: {}) == []


def test_the_real_fetch_never_says_where(monkeypatch):
    def stream(method, url, **more):
        raise httpx.ConnectError("no way to https://api.open-meteo.com/?latitude=60.39")

    monkeypatch.setattr(weather.httpx, "stream", stream)
    with pytest.raises(weather.NoAnswer) as e:
        weather.fetch(weather.FORECAST, {"latitude": 60.39})
    assert "60.39" not in str(e.value)
