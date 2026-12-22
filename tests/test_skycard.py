"""The sky: that things are where they are."""

import io
import math
from datetime import UTC, datetime, timedelta, timezone

import astronomy as astro
import pytest
from PIL import Image

from chairframe import skycard

CET = timezone(timedelta(hours=1))
NIGHT = datetime(2026, 12, 11, 23, 0, tzinfo=CET)


def altaz(w, ra, dec):
    v = skycard._vectors(ra, dec) @ w.rot.T
    return math.degrees(math.asin(v[2])), math.degrees(math.atan2(-v[1], v[0])) % 360


def test_stars_are_where_astronomy_engine_says():
    w = skycard._Window(skycard.View(59.9, 10.7, NIGHT))
    v = astro.Vector(*skycard._vectors(101.287, -16.716), w.time)  # Sirius
    eq = astro.EquatorFromVector(astro.RotateVector(astro.Rotation_EQJ_EQD(w.time), v))
    h = astro.Horizon(w.time, w.observer, eq.ra, eq.dec, astro.Refraction.Airless)
    assert altaz(w, 101.287, -16.716) == pytest.approx((h.altitude, h.azimuth), abs=0.01)
    assert altaz(w, 37.95, 89.26)[0] == pytest.approx(59.9, abs=0.8)  # Polaris: as high as the latitude


def test_orion_stands_the_right_way_round():
    w = skycard._Window(skycard.View(59.9, 10.7, NIGHT))
    bx, by, _ = w.project(skycard._vectors(88.79, 7.41) @ w.rot.T)  # Betelgeuse: upper left
    rx, ry, _ = w.project(skycard._vectors(78.63, -8.20) @ w.rot.T)  # Rigel: lower right
    assert bx < rx and by < ry


def test_pixels_and_projection_agree():
    w = skycard._Window(skycard.View(59.9, 10.7, NIGHT, "west"))
    _, vec = w.altitudes()
    x, y, _ = w.project(vec[500, 300].astype(float))
    assert (x, y) == pytest.approx((300, 500), abs=0.1)


@pytest.mark.parametrize("direction", list(skycard.DIRECTIONS))
@pytest.mark.parametrize(("lat", "lon"), [(59.9, 10.7), (-33.9, 151.2), (90.0, 0.0), (-90.0, 0.0)])
def test_every_direction_day_and_night(direction, lat, lon):
    for when in (NIGHT, datetime(2026, 6, 21, 12, 0, tzinfo=UTC)):
        for size in ((1080, 1920), (1920, 1200)):
            data = skycard.card(skycard.View(lat, lon, when, direction, "Hjemme"), size)
            with Image.open(io.BytesIO(data)) as im:
                assert im.size == size


def test_the_wide_window_keeps_the_view():
    """Landscape: the projection and the pixels agree, south is in the middle, and the Moon high in the winter
    sky is on the picture, not cut by its top edge."""
    v = skycard.View(59.9, 10.7, datetime(2026, 12, 21, 23, 0, tzinfo=CET))
    w = skycard._Window(v, (1920, 1200))
    alt, vec = w.altitudes()
    assert w.project(vec[700, 300].astype(float))[:2] == pytest.approx((300, 700), abs=0.1)
    middle = vec[600, 960]
    assert math.degrees(math.atan2(-middle[1], middle[0])) % 360 == pytest.approx(180, abs=0.1)  # south
    assert 60 < alt[0, 960] < 64  # the top reaches about 62° up
    assert alt[930, 960] > 0 > alt[990, 960]  # the horizon about 0.8 of the way down, in the middle
    moon, moon_alt, _ = w.body(astro.Body.Moon)
    x, y, _ = w.project(moon)
    assert moon_alt > 45 and 100 < y < 600 and 0 < x < 1920


def test_moon_phases():
    names = [skycard.moon_phase(a) for a in (0, 45, 90, 135, 180, 225, 270, 315, 359)]
    assert names[0] == names[-1] == "Nymåne" and names[4] == "Fullmåne" and len(set(names)) == 8
