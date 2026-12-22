"""render() on synthetic sources: sizes, rotation (checked on pixel content), formats, cleanup on failure."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageCms, JpegImagePlugin

from chairframe.media import probe
from chairframe.models import Kind, MediaInfo
from chairframe.render import RenderError, render

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="no ffmpeg")

RED, BLUE = (255, 0, 0), (0, 0, 255)


def is_red(px: tuple[int, ...]) -> bool:
    return px[0] > 200 and px[1] < 60 and px[2] < 60


def is_blue(px: tuple[int, ...]) -> bool:
    return px[2] > 200 and px[0] < 60 and px[1] < 60


def marked(size: tuple[int, int], mark: int) -> Image.Image:
    """Blue with a red square in the top-left corner."""
    im = Image.new("RGB", size, BLUE)
    im.paste(RED, (0, 0, mark, mark))
    return im


def files_in(cache: Path) -> list[str]:
    return sorted(str(p.relative_to(cache)) for p in cache.rglob("*") if p.is_file())


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *args], check=True)


def ffprobe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True,
        capture_output=True,
    ).stdout
    return json.loads(out)


def frame_at(path: Path, seconds: float = 0) -> Image.Image:
    out = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            str(seconds),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-c:v",
            "png",
            "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    return Image.open(io.BytesIO(out)).convert("RGB")


def assert_frame_ready_mp4(path: Path, min_seconds: float = 12) -> dict:
    d = ffprobe(path)
    (v,) = d["streams"]  # no audio
    assert (v["codec_name"], v["profile"], v["level"], v["pix_fmt"]) == ("h264", "Main", 41, "yuv420p")
    assert (v["width"], v["height"]) == (1920, 1080)
    num, den = map(int, v["avg_frame_rate"].split("/"))
    assert 10 <= num / den <= 30
    assert float(d["format"]["duration"]) >= min_seconds - 0.1
    return v


# --- pictures ---


def test_exif_rotated_jpeg(tmp_path: Path) -> None:
    src = tmp_path / "p.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # stored landscape, turn 90° clockwise to display: the stored top-left goes top-right
    marked((4000, 3000), 600).save(src, "JPEG", quality=95, exif=exif.tobytes())
    cache = tmp_path / "cache"
    r = render(src, probe(src), cache, "k1")
    assert (r.kind, r.file, r.poster) == (Kind.PICTURE, "img/k1.jpg", None)
    assert files_in(cache) == ["img/k1.jpg"]
    with Image.open(cache / r.file) as out:
        assert out.format == "JPEG"
        assert out.size == (1080, 1440)
        assert JpegImagePlugin.get_sampling(out) == 0  # 4:4:4
        assert 0x0112 not in out.getexif()
        assert is_red(out.getpixel((1080 - 30, 30)))
        assert is_blue(out.getpixel((30, 30)))
        assert is_blue(out.getpixel((1080 - 30, 1440 - 30)))
    assert r.size == (cache / r.file).stat().st_size


def test_small_transparent_png_is_upscaled_on_black(tmp_path: Path) -> None:
    src = tmp_path / "p.png"
    im = Image.new("RGBA", (265, 500), (0, 255, 0, 255))
    im.paste((0, 255, 0, 0), (0, 0, 100, 100))  # transparent top-left corner
    im.save(src)
    r = render(src, probe(src), tmp_path / "cache", "k")
    with Image.open(tmp_path / "cache" / r.file) as out:
        assert out.mode == "RGB"
        assert out.size == (1018, 1920)  # fits exactly, not padded
        assert max(out.getpixel((20, 20))) < 30
        assert out.getpixel((900, 1800))[1] > 200


def test_icc_profile_and_square_fit(tmp_path: Path) -> None:
    src = tmp_path / "p.jpg"
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (3000, 3000), (200, 100, 50)).save(src, "JPEG", icc_profile=srgb)
    r = render(src, MediaInfo(Kind.PICTURE, 3000, 3000), tmp_path / "c", "k")
    with Image.open(tmp_path / "c" / r.file) as out:
        assert out.size == (1080, 1080)
        assert out.info.get("icc_profile") is None
        assert out.getpixel((500, 500)) == pytest.approx((200, 100, 50), abs=4)


def test_undecodable_picture_leaves_nothing(tmp_path: Path) -> None:
    src = tmp_path / "bad.jpg"
    src.write_bytes(b"not a jpeg" * 100)
    cache = tmp_path / "cache"
    with pytest.raises(RenderError):
        render(src, MediaInfo(Kind.PICTURE, 1080, 1920), cache, "k")
    assert files_in(cache) == []


# --- videos ---


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_rotation_flagged_video_turns_clockwise(tmp_path: Path) -> None:
    marked((320, 180), 60).save(tmp_path / "m.png")
    stored = tmp_path / "stored.mp4"  # 1 s of landscape pixels, red top-left
    ffmpeg(
        "-loop", "1", "-framerate", "25", "-i", str(tmp_path / "m.png"), "-t", "1", "-pix_fmt", "yuv420p", str(stored)
    )
    src = tmp_path / "phone.mp4"
    try:  # display matrix: turn 90° clockwise to display (a phone's portrait video); upright, red is top-right
        ffmpeg("-display_rotation", "-90", "-i", str(stored), "-c", "copy", str(src))
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no -display_rotation")
    info = probe(src)
    assert (info.width, info.height) == (180, 320)

    cache = tmp_path / "cache"
    r = render(src, info, cache, "v1")
    assert (r.kind, r.file, r.poster) == (Kind.VIDEO, "vid/v1.mp4", "img/v1.poster.jpg")
    assert files_in(cache) == ["img/v1.poster.jpg", "vid/v1.mp4"]
    v = assert_frame_ready_mp4(cache / r.file)
    assert v["avg_frame_rate"] == "25/1"
    assert r.size == (cache / r.file).stat().st_size

    # The rendition holds the upright picture turned 90° clockwise: turned back (transpose=2), red is top-right
    upright = frame_at(cache / r.file, 6).transpose(Image.Transpose.ROTATE_90)
    assert upright.size == (1080, 1920)  # 180×320 fills the frame exactly
    assert is_red(upright.getpixel((1080 - 60, 60)))
    assert is_blue(upright.getpixel((60, 60)))
    assert is_blue(upright.getpixel((1080 - 60, 1920 - 60)))

    with Image.open(cache / r.poster) as poster:  # type: ignore[operator]
        assert poster.format == "JPEG"
        assert poster.size == (1080, 1920)
        p = poster.convert("RGB")
        assert is_red(p.getpixel((1080 - 60, 60)))
        assert is_blue(p.getpixel((60, 60)))


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_animated_webp_keeps_frame_timing(tmp_path: Path) -> None:
    src = tmp_path / "a.webp"
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
    frames = [Image.new("RGB", (90, 160), c) for c in colors]
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=[200, 400, 400], loop=0, lossless=True)
    info = probe(src)
    assert info.kind is Kind.VIDEO
    cache = tmp_path / "cache"
    r = render(src, info, cache, "a")
    v = assert_frame_ready_mp4(cache / r.file)
    assert v["avg_frame_rate"] == "30/1"  # frame durations vary: sampled at 30 fps
    # 1 s loop repeated 12 times; red for 0.0–0.2 s, green 0.2–0.6 s, blue 0.6–1.0 s of each loop
    for t, want in [(0.1, 0), (0.4, 1), (0.8, 2), (5.1, 0), (5.4, 1), (11.8, 2)]:
        px = frame_at(cache / r.file, t).transpose(Image.Transpose.ROTATE_90).getpixel((540, 960))
        assert max(range(3), key=lambda i: px[i]) == want, (t, px)
    with Image.open(cache / r.poster) as poster:  # type: ignore[operator]
        assert is_red(poster.convert("RGB").getpixel((540, 960)))


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_gif_with_transparency(tmp_path: Path) -> None:
    src = tmp_path / "a.gif"
    frames = [Image.new("RGBA", (90, 160), (255, 255, 255, 0)), Image.new("RGBA", (90, 160), (255, 255, 255, 255))]
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=100, loop=0, disposal=2)
    cache = tmp_path / "cache"
    r = render(src, probe(src), cache, "g")
    v = assert_frame_ready_mp4(cache / r.file)
    assert v["avg_frame_rate"] == "10/1"
    first = frame_at(cache / r.file).getpixel((960, 540))
    assert max(first) < 30  # transparent shows black


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_one_frame_mp4_becomes_picture(tmp_path: Path) -> None:
    marked((180, 320), 30).save(tmp_path / "m.png")
    src = tmp_path / "one.mp4"
    ffmpeg("-i", str(tmp_path / "m.png"), "-frames:v", "1", "-pix_fmt", "yuv420p", str(src))
    info = probe(src)
    assert info.kind is Kind.PICTURE
    r = render(src, info, tmp_path / "cache", "o")
    assert r.file == "img/o.jpg"
    with Image.open(tmp_path / "cache" / r.file) as out:
        assert out.size == (1080, 1920)
        assert is_red(out.getpixel((40, 40)))
        assert is_blue(out.getpixel((1000, 1800)))


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_failed_video_leaves_nothing(tmp_path: Path) -> None:
    src = tmp_path / "bad.mp4"
    src.write_bytes(b"\x00garbage" * 100)
    cache = tmp_path / "cache"
    with pytest.raises(RenderError, match="ffmpeg failed"):
        render(src, MediaInfo(Kind.VIDEO, 1080, 1920, duration=5, fps=30), cache, "b")
    assert files_in(cache) == []


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_hdr_video_is_tone_mapped_to_bt709(tmp_path: Path) -> None:
    src = tmp_path / "iphone.mp4"  # HLG in BT.2020, as an iPhone records
    try:
        ffmpeg(
            "-f", "lavfi", "-i", "color=c=red:s=180x320:d=1:r=25",
            "-vf", "zscale=tin=bt709:pin=bt709:min=bt709:t=arib-std-b67:p=bt2020:m=bt2020nc,format=yuv420p10le",
            "-c:v", "libx264", "-color_trc", "arib-std-b67", "-color_primaries", "bt2020", "-colorspace", "bt2020nc",
            str(src),
        )  # fmt: skip
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no zscale")
    info = probe(src)
    assert info.hdr

    r = render(src, info, tmp_path / "cache", "h1")
    v = assert_frame_ready_mp4(tmp_path / "cache" / r.file)
    assert (v["color_transfer"], v["color_primaries"], v["color_space"]) == ("bt709", "bt709", "bt709")
    px = frame_at(tmp_path / "cache" / r.file, 6).getpixel((960, 540))
    assert px[0] > 190 and px[1] < 60 and px[2] < 60  # still a strong red, not grey or dark
