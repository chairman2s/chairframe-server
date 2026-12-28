"""Reading a photo of a note. The photos are drawn here: a page of text, then made as poor as a phone makes it."""

import io
import shutil

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from chairframe.family import api, ocr

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")

NOTE = """Kjære foreldre i 3. trinn

Foreldremøte tirsdag 12. januar kl. 17.30.
Skidag torsdag 11. februar.
Husk matpakke og varme klær."""


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in (
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def page(text: str = NOTE, size: int = 40, width: int = 1100) -> Image.Image:
    font, lines = _font(size), text.split("\n")
    step = int(size * 1.6)
    im = Image.new("L", (width, step * len(lines) + 200), 245)
    draw = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        for column, cell in enumerate(line.split("|")):
            draw.text((100 + column * 330, 100 + i * step), cell, font=font, fill=30)
    return im


def jpeg(im: Image.Image, **more) -> bytes:
    out = io.BytesIO()
    im.save(out, "JPEG", quality=70, **more)
    return out.getvalue()


def taken_by_phone(im: Image.Image, tilt: float = 3.0) -> Image.Image:
    im = im.rotate(tilt, Image.Resampling.BICUBIC, expand=True, fillcolor=90).filter(ImageFilter.GaussianBlur(0.8))
    pixels = np.asarray(im, dtype=np.float32)
    across = np.linspace(0, 1, pixels.shape[1])
    pixels = pixels * (1 - 0.5 / (1 + np.exp(-(across - 0.55) * 25)))  # a shadow over the right half
    pixels = pixels + np.random.default_rng(1).normal(0, 7, pixels.shape)
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))


@needs_tesseract
def test_a_crooked_photo_half_in_shadow():
    im = taken_by_phone(page())
    got = ocr.read(jpeg(im), "nb")
    assert "tirsdag 12. januar kl. 17.30" in got["text"]
    assert "torsdag 11. februar" in got["text"]
    assert "varme klær" in got["text"]

    # each line knows its place in the text and in the photo
    rows = got["text"].split("\n")
    assert all(rows[line["n"]] == line["text"] for line in got["lines"])
    line = next(line for line in got["lines"] if "Foreldremøte" in line["text"])
    assert line["conf"] > 60
    assert line["digits"] > 60
    x, y, w, h = (line[k] for k in "xywh")
    box = im.crop([round(v) for v in (x * im.width, y * im.height, (x + w) * im.width, (y + h) * im.height)])
    middle = np.asarray(box)[:, box.width // 4 : box.width // 2]
    assert middle.min() < 90 < np.median(middle)  # letters on paper
    assert 0 < h < 0.35


@needs_tesseract
def test_the_rows_of_a_table_stay_rows():
    got = ocr.read(
        jpeg(page("14.01|Planleggingsdag|08.00\n03.02|Skidag|09.00\n17.03|Konsert|17.30\n28.04|Dugnad|18.00")), "nb"
    )
    rows = [row.split() for row in got["text"].split("\n") if row]
    assert rows == [
        ["14.01", "Planleggingsdag", "08.00"],
        ["03.02", "Skidag", "09.00"],
        ["17.03", "Konsert", "17.30"],
        ["28.04", "Dugnad", "18.00"],
    ]


@needs_tesseract
@pytest.mark.parametrize("quarter", [90, 180])
def test_a_photo_the_wrong_way_up(quarter):
    im = page().rotate(quarter, expand=True)
    got = ocr.read(jpeg(im), "nb")
    assert "Skidag torsdag 11. februar" in got["text"]
    line = next(line for line in got["lines"] if "Skidag" in line["text"])
    # the fourth of five lines, seen from the photo as it was sent
    assert (line["x"] > 0.5) if quarter == 270 else (line["x"] > 0.5 or line["y"] < 0.5)


@needs_tesseract
def test_nothing_to_read():
    for lang, word in (("nb", "flatt"), ("", "flat")):
        with pytest.raises(ocr.Unreadable, match=word):
            ocr.read(jpeg(Image.new("L", (600, 400), 240)), lang)


@needs_tesseract
def test_the_server_says_what_to_do_about_it(tmp_path):
    family = api.Family(tmp_path, durable=False)
    app = FastAPI()
    app.include_router(family.router)
    with TestClient(app, base_url="http://192.168.1.13:8090") as c:
        people = [{"name": "Ida", "color": "#d6336c", "child": False}]
        setup = {
            "name": "Hansen",
            "tz": "Europe/Oslo",
            "lang": "nb",
            "week_start": 0,
            "people": people,
            "device": "wall",
        }
        assert c.post("/api/family/setup", json=setup).status_code == 200
        blurred = jpeg(page().filter(ImageFilter.GaussianBlur(40)))
        r = c.post("/api/family/notes?lang=nb", content=blurred, headers={"content-type": "image/jpeg"})
    assert r.status_code == 422 and "flatt" in r.json()["detail"]


def creased(im: Image.Image) -> Image.Image:
    """Three folds across the page: each bends the lines a little and lies half in shadow."""
    y, x = np.mgrid[0 : im.height, 0 : im.width].astype(np.float32)
    height = np.zeros_like(x)
    for turn, at, wide in ((0.5, 300, 130), (1.9, 100, 170), (1.2, 620, 150)):
        height += wide * np.maximum(0, 1 - np.abs(x * np.cos(turn) + y * np.sin(turn) - at) / wide)
    down = np.clip(np.rint(y + 0.07 * height), 0, im.height - 1).astype(int)
    light = np.clip(1 + 0.3 * (np.gradient(height, axis=0) + np.gradient(height, axis=1)), 0.35, 1.2)
    return Image.fromarray(np.clip(np.asarray(im)[down, x.astype(int)] * light, 0, 255).astype(np.uint8))


@needs_tesseract
def test_creased_paper():
    text = ocr.read(jpeg(creased(page())), "nb")["text"].lower()
    assert "12. januar kl. 17.30" in text
    assert "torsdag 11. februar" in text


def test_the_camera_says_which_way_is_up():
    im = page().rotate(90, expand=True)
    exif = Image.Exif()
    exif[0x0112] = 6
    assert ocr.decode(jpeg(im, exif=exif)).size == (im.height, im.width)


def test_heic():
    pillow_heif = pytest.importorskip("pillow_heif")
    out = io.BytesIO()
    pillow_heif.from_pillow(page().convert("RGB")).save(out)
    assert ocr.decode(out.getvalue()).size == page().size


def test_a_large_photo_is_made_smaller():
    assert max(ocr.decode(jpeg(Image.new("L", (6000, 4000), 200))).size) == ocr.LONG_SIDE


@pytest.mark.parametrize("data", [b"", b"not a picture", b"\xff\xd8\xff\xe0broken", b"%PDF-1.4"])
def test_not_a_picture(data):
    with pytest.raises(ocr.BadPicture):
        ocr.decode(data)


def test_a_cut_off_photo():
    with pytest.raises(ocr.BadPicture):
        ocr.decode(jpeg(page())[:3000])


@pytest.mark.parametrize("side", [8000, 14000])
def test_a_decompression_bomb(side):
    out = io.BytesIO()
    Image.new("1", (side, side)).save(out, "PNG")
    assert len(out.getvalue()) < 300_000
    with pytest.raises(ocr.BadPicture, match="too large"):
        ocr.decode(out.getvalue())


def test_too_small():
    with pytest.raises(ocr.BadPicture, match="too small"):
        ocr.decode(jpeg(Image.new("L", (20, 20))))


@pytest.mark.parametrize("angle", [-9.0, -2.5, 0.0, 1.3, 6.0])
def test_skew(angle):
    im = ocr.even_light(page().rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=245))
    assert ocr.skew(im) == pytest.approx(-angle, abs=0.35)


def test_uneven_light_becomes_even():
    flat = np.asarray(ocr.even_light(taken_by_phone(page(), tilt=0)))
    third = flat.shape[1] // 3
    assert abs(float(np.median(flat[:, 20:third])) - float(np.median(flat[:, 2 * third : -20]))) < 12


def test_without_tesseract(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert not ocr.available()
    with pytest.raises(ocr.NotInstalled, match="tesseract"):
        ocr.read(jpeg(page()))


def test_only_one_at_a_time(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "WAIT", 0.01)
    with ocr._one_at_a_time, pytest.raises(ocr.Busy):
        ocr.read(jpeg(page()))


def test_a_month_drawn_as_a_table_is_known_by_its_numbers():
    def words(*texts):
        return [{"text": t, "conf": 90.0} for t in texts]

    assert ocr._month(words("Februar", *map(str, range(1, 20)), "Skidag", "Karneval"))
    assert not ocr._month(words("Vi", "skal", "på", "tur", "3", "4"))
    assert not ocr._month(words("04.01", "19.01", "03.02", *map(str, range(1, 12))))
