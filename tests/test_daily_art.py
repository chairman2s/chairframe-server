"""Pictures in ink for the morning page: only pure inks, the right size, and the right thing in them."""

from datetime import UTC, date, datetime

import numpy as np
import pytest
from PIL import Image, ImageDraw

from chairframe.daily import art, dots, festive, ink, landscape
from chairframe.daily.model import Inks, Special
from chairframe.weathercard import CONDITIONS, Weather

DAY = date(2026, 5, 17)


def weather(condition="sunny", daytime=True, temperature=12.0):
    return Weather(condition, temperature, datetime(2026, 5, 17, 6, tzinfo=UTC), daytime=daytime)


def ok(im, size, inks):
    assert im.mode == "RGB" and im.size == size
    assert ink.only_inks(im, inks)
    return im


def share(im, name):
    return float((np.asarray(im) == np.array(ink.NAMES[name])).all(-1).mean())


@pytest.fixture
def picture(tmp_path):
    """Makes a picture file from a function that draws on it."""

    def make(draw, size=(300, 240), ground=(128, 128, 128), name="p.png"):
        im = Image.new("RGB", size, ground)
        draw(ImageDraw.Draw(im))
        im.save(tmp_path / name)
        return tmp_path / name

    return make


# ---- weather ----


@pytest.mark.parametrize("inks", Inks)
def test_icons_are_pure_ink_and_all_different(inks):
    seen = {}
    for condition in CONDITIONS:
        for daytime in (True, False):
            im = ok(art.weather_icon(condition, 48, inks, daytime), (48, 48), inks)
            seen.setdefault(im.tobytes(), set()).add(condition)
            assert 0.05 < 1 - share(im, "white") < 0.7
    assert all(len(c) == 1 or c == {"sunny", "clear-night"} for c in seen.values())


@pytest.mark.parametrize("size", [40, 97, 300])
def test_icons_leave_their_edge_white(size):
    for condition in CONDITIONS:
        a = np.asarray(art.weather_icon(condition, size, Inks.BW))
        edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        assert (edge == 255).all(), condition


def test_night_has_a_moon_and_unknown_weather_a_cloud():
    day, night = (art.weather_icon("partlycloudy", 80, Inks.SIX, d) for d in (True, False))
    assert day.tobytes() != night.tobytes()
    assert (
        art.weather_icon("sunny", 60, Inks.SIX, False).tobytes()
        == art.weather_icon("clear-night", 60, Inks.SIX).tobytes()
    )
    assert art.weather_icon("frogs", 60, Inks.SIX).tobytes() == art.weather_icon("cloudy", 60, Inks.SIX).tobytes()


# ---- special days ----

SCENES = ["flags", "birthday", "advent", "christmas", "fireworks", None]


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize(("size", "inks"), [((360, 120), Inks.SIX), ((130, 260), Inks.BW), ((200, 160), Inks.GREY4)])
def test_special_days_fit_any_shape(scene, size, inks):
    ok(art.special(Special("Emma", scene, age=40), DAY, size, inks), size, inks)


def test_the_flag_has_its_parts():
    b = festive.Block(220 + 40, 160 + 40, Inks.SIX)
    festive.flag(b, 20, 20, 220)
    a = np.asarray(b.print())[20:180, 20:240]

    def runs(line):
        ends = np.flatnonzero((line[1:] != line[:-1]).any(-1)) + 1
        starts = [0, *ends]
        return [(tuple(int(v) for v in line[s]), int(e - s)) for s, e in zip(starts, [*ends, len(line)], strict=True)]

    red, white, blue = ink.RED, ink.WHITE, ink.BLUE
    assert runs(a[20]) == [(red, 60), (white, 10), (blue, 20), (white, 10), (red, 120)]
    assert runs(a[:, 200]) == [(red, 60), (white, 10), (blue, 20), (white, 10), (red, 60)]


def test_the_flag_reads_without_colour():
    b = festive.Block(220, 160, Inks.BW)
    festive.flag(b, 0, 0, 220)
    a = np.asarray(b.print().convert("L")) / 255
    field, white, blue = a[5:55, 110:215].mean(), a[5:55, 61:69].mean(), a[5:55, 71:89].mean()
    assert blue < 0.05 < 0.3 < field < 0.7 < 0.95 < white


def test_one_flame_for_every_year_and_every_sunday(monkeypatch):
    lit = []
    monkeypatch.setattr(festive, "_flame", lambda *a: lit.append(a))
    for sp, day, flames in (
        (Special("Emma", "birthday", age=1), DAY, 1),
        (Special("Emma", "birthday", age=7), DAY, 7),
        (Special("Jonas", "birthday", age=46), DAY, 2),
        (Special("Jonas", "birthday", age=102), DAY, 3),
        (Special("Advent", "advent", number=1), DAY, 1),
        (Special("Advent", "advent", number=3), DAY, 3),
        (Special("Advent", "advent"), date(2026, 11, 29), 1),
        (Special("Advent", "advent"), date(2026, 12, 6), 2),
        (Special("Advent", "advent"), date(2026, 12, 20), 4),
    ):
        lit.clear()
        art.special(sp, day, (160, 120), Inks.SIX)
        assert len(lit) == flames, sp


def test_other_days_have_their_own_sign():
    names = {
        "Morsdag": "heart",
        "1. påskedag": "egg",
        "Halloween": "pumpkin",
        "Sankthansaften": "fire",
        "Nyttårsdag": "star",
    }
    assert {n: festive._motif(n, DAY) for n in names} == names
    by_season = {festive._motif("Hyttetur", date(2026, m, 20)) for m in (1, 4, 7, 10)}
    assert by_season == {"crystal", "anemone", "daisy", "rowan"}


# ---- landscapes ----


def test_a_landscape_is_the_same_all_day_and_new_tomorrow():
    a, b = (art.scenery(weather(), DAY, (240, 160), Inks.SIX) for _ in range(2))
    assert a.tobytes() == b.tobytes()
    assert art.scenery(weather(), date(2026, 5, 18), (240, 160), Inks.SIX).tobytes() != a.tobytes()


@pytest.mark.parametrize(
    ("turn", "size", "inks"), [(0, (240, 80), Inks.SIX), (1, (80, 160), Inks.BW), (2, (140, 100), Inks.GREY4)]
)
def test_landscapes_in_all_weathers(turn, size, inks):
    for i, condition in list(enumerate([*CONDITIONS, None]))[turn::3]:
        w = weather(condition, i % 2 == 0) if condition else None
        ok(art.scenery(w, date(2026, 1 + i % 12, 11), size, inks), size, inks)


def test_season_and_weather_show():
    def mood(condition, day, temperature=12.0, daytime=True):
        return landscape.mood(weather(condition, daytime, temperature), day)

    assert mood("sunny", date(2026, 1, 9), -5).snow and not mood("sunny", date(2026, 7, 9)).snow
    assert mood("snowy", date(2026, 4, 9), 0).falling == "snow"
    assert mood("lightning-rainy", date(2026, 7, 9)).bolt
    assert mood("clear-night", date(2026, 7, 9)).night and mood("rainy", date(2026, 7, 9), daytime=False).night
    summer = art.scenery(weather(), date(2026, 7, 9), (240, 160), Inks.SIX)
    night = art.scenery(weather(daytime=False), date(2026, 7, 9), (240, 160), Inks.SIX)
    assert share(night, "black") > share(summer, "black") + 0.2


# ---- photographs ----


@pytest.mark.parametrize("inks", Inks)
def test_a_photo_is_pure_ink_of_the_right_size(picture, inks):
    p = picture(lambda d: d.ellipse((60, 40, 220, 200), fill=(200, 60, 50)))
    for size in ((161, 97), (64, 150)):
        ok(art.photo(p, size, inks), size, inks)


def test_colours_melt_into_what_the_panel_can_show(picture):
    """Even areas, seen from a distance, are the colours that were aimed for."""
    want = np.zeros((90, 180, 3), np.float32)
    want[:, :90] = dots._axes(np.array([[[150, 95, 80]]], np.uint8))
    want[:, 90:] = dots._axes(np.array([[[90, 120, 160]]], np.uint8))
    want = dots.in_reach(want)
    pal = dots.palette(Inks.SIX)
    k = dots.settle(dots.spread(want, pal, (dots.noise_field(90, 180) - 0.5) * 0.3), want, pal)
    for half in (np.s_[12:-12, 12:78], np.s_[12:-12, 102:168]):
        assert np.abs(pal[k][half].mean((0, 1)) - want[half].mean((0, 1))).max() < 0.012


def test_grey_dots_are_even(picture):
    """No worms: a flat grey has hardly any lumps left once the eye has blurred it."""
    want = np.zeros((120, 120, 3), np.float32)
    want[..., 0] = 0.7
    pal = dots.palette(Inks.BW)
    k = dots.settle(dots.spread(want, pal, (dots.noise_field(120, 120) - 0.5) * 0.3), want, pal)
    seen = dots.blur(pal[k][..., 0], 2.0)[12:-12, 12:-12]
    assert seen.std() < 0.012
    assert seen.mean() == pytest.approx(0.7, abs=0.01)


def test_strokes_only_when_asked_for_and_only_on_black_ink(picture, monkeypatch):
    drawn = []
    grain = dots._grain
    monkeypatch.setattr(dots, "_grain", lambda *a: drawn.append(1) or grain(*a))
    p = picture(lambda d: d.ellipse((60, 40, 220, 200), fill=(60, 160, 90)), ground=(70, 110, 190))
    for inks in Inks:
        art.photo(p, (120, 100), inks)
    assert not drawn
    ok(art.photo(p, (120, 100), Inks.BW, engrave=True), (120, 100), Inks.BW)
    assert drawn
    art.photo(p, (120, 100), Inks.SIX, engrave=True)
    assert len(drawn) == 1


def test_paper_turns_white_and_grey_pictures_stay_grey(picture):
    def drawing(d):
        for x in range(20, 280, 40):
            d.line((x, 30, x + 20, 200), fill=(70, 60, 50), width=6)

    im = art.photo(picture(drawing, ground=(226, 208, 176)), (200, 160), Inks.SIX)
    assert share(im, "white") > 0.6
    assert share(im, "white") + share(im, "black") == 1


def test_the_edge_of_a_scan_is_cut_off(picture):
    def scan(d):
        d.rectangle((20, 14, 279, 225), fill=(60, 90, 140))
        d.ellipse((90, 60, 200, 180), fill=(220, 180, 90))

    with Image.open(picture(scan, ground=(255, 255, 255))) as im:
        w, h = dots.trimmed(im).size
    assert 250 <= w <= 260 and 202 <= h <= 212


def test_a_dark_background_is_not_the_edge_of_a_scan(picture):
    """Light shoulders that widen slowly from the top: nothing may be cut off the head."""
    p = picture(
        lambda d: d.polygon([(150, 6), (0, 60), (0, 239), (299, 239), (299, 60)], fill=(96, 92, 90)),
        ground=(20, 22, 30),
    )
    with Image.open(p) as im:
        assert dots.trimmed(im).size[1] == 240


def test_the_crop_keeps_what_there_is_to_see(picture):
    def right(d):
        for i in range(12):
            d.rectangle((210 + i * 4, 90 + i * 5, 260, 95 + i * 5), fill=(230 - i * 15, 150, 120))

    with Image.open(picture(right, size=(300, 200), ground=(90, 100, 110))) as im:
        part = np.asarray(dots.cropped(im, (120, 120)))
    assert (part.max(-1) > 160).any()


def test_which_pictures_suit(picture):
    def shapes(light, dark):
        def draw(d):
            d.ellipse((50, 40, 150, 200), fill=dark)
            d.polygon([(160, 200), (220, 50), (285, 200)], fill=light)

        return draw

    clear = picture(shapes((190, 40, 30), (30, 40, 60)), ground=(240, 232, 214), name="a.png")
    gloomy = picture(shapes((44, 40, 38), (22, 20, 24)), ground=(32, 30, 34), name="b.png")
    for inks in Inks:
        assert art.suits(clear, inks) > 0.6 > 0.4 > art.suits(gloomy, inks)
