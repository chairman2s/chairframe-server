"""probe / check / is_candidate on synthetic files made in tmp_path."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from chairframe.config import Limits
from chairframe.media import UnreadableError, check, is_candidate, probe, video_info, video_rotation
from chairframe.models import Kind, MediaInfo, Orientation, RejectReason

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="no ffmpeg")


def jpeg(path: Path, size: tuple[int, int], orientation: int | None = None) -> Path:
    im = Image.new("RGB", size, (0, 0, 255))
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    im.save(path, "JPEG", exif=exif.tobytes())
    return path


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *args], check=True)


def clip(path: Path, size: str = "320x180", seconds: float = 1, extra: tuple[str, ...] = ()) -> Path:
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:d={seconds}:r=25", *extra, "-pix_fmt", "yuv420p", str(path))
    return path


# --- is_candidate ---


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("a.jpg", True),
        ("A.JPEG", True),
        ("clip.MOV", True),
        ("x.heic", True),
        ("anim.gif", True),
        ("a.webp", True),
        ("v.avi", True),
        ("notes.txt", False),
        ("noext", False),
        (".hidden.jpg", False),
        ("._a.jpg", False),
        ("~$a.jpg", False),
        ("~WRL0001.tmp", False),
        ("album/sub/a.png", True),
        ("album/._a.png", False),
    ],
)
def test_is_candidate(name: str, ok: bool) -> None:
    assert is_candidate(name) is ok


# --- pictures ---


def test_landscape_picture_is_accepted(tmp_path: Path) -> None:
    info = probe(jpeg(tmp_path / "l.jpg", (400, 300)))
    assert (info.kind, info.width, info.height, info.rotation) == (Kind.PICTURE, 400, 300, 0)
    assert info.orientation is Orientation.LANDSCAPE
    assert check(info, Limits()) is None


def test_square_picture_is_rejected(tmp_path: Path) -> None:
    r = check(probe(jpeg(tmp_path / "s.jpg", (300, 300))), Limits())
    assert r is not None
    assert (r.reason, r.detail) == (RejectReason.SQUARE, "300×300")


def test_narrow_portrait_is_accepted(tmp_path: Path) -> None:
    p = tmp_path / "p.png"
    Image.new("RGB", (530, 1000)).save(p)
    info = probe(p)
    assert (info.kind, info.width, info.height) == (Kind.PICTURE, 530, 1000)
    assert check(info, Limits()) is None


@pytest.mark.parametrize(("orientation", "rotation"), [(6, 90), (8, 270), (5, 270), (7, 90)])
def test_exif_rotated_landscape_pixels_are_portrait(tmp_path: Path, orientation: int, rotation: int) -> None:
    info = probe(jpeg(tmp_path / "r.jpg", (400, 300), orientation))
    assert (info.width, info.height, info.rotation) == (300, 400, rotation)
    assert check(info, Limits()) is None


def test_exif_rotated_portrait_pixels_are_landscape(tmp_path: Path) -> None:
    info = probe(jpeg(tmp_path / "r.jpg", (300, 400), 6))
    assert (info.width, info.height) == (400, 300)
    assert info.orientation is Orientation.LANDSCAPE


def test_upside_down_keeps_size(tmp_path: Path) -> None:
    info = probe(jpeg(tmp_path / "r.jpg", (300, 400), 3))
    assert (info.width, info.height, info.rotation) == (300, 400, 180)


def test_heic(tmp_path: Path) -> None:
    p = tmp_path / "p.heic"
    try:
        Image.new("RGB", (64, 128), (10, 200, 10)).save(p, "HEIF")
    except Exception as e:  # pillow-heif without an encoder
        pytest.skip(f"cannot write HEIC: {e}")
    info = probe(p)
    assert (info.kind, info.width, info.height) == (Kind.PICTURE, 64, 128)


def test_static_webp_is_picture(tmp_path: Path) -> None:
    p = tmp_path / "s.webp"
    Image.new("RGB", (100, 200)).save(p)
    assert probe(p).kind is Kind.PICTURE


def frames(colors: list[tuple[int, int, int]], size: tuple[int, int] = (90, 160)) -> list[Image.Image]:
    return [Image.new("RGB", size, c) for c in colors]


def test_animated_gif_is_video(tmp_path: Path) -> None:
    p = tmp_path / "a.gif"
    f = frames([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    f[0].save(p, save_all=True, append_images=f[1:], duration=100, loop=0)
    info = probe(p)
    assert (info.kind, info.width, info.height) == (Kind.VIDEO, 90, 160)
    assert info.duration == pytest.approx(0.3)
    assert info.fps == pytest.approx(10)


def test_zero_delay_gif_counts_as_100ms(tmp_path: Path) -> None:
    p = tmp_path / "a.gif"
    f = frames([(255, 0, 0), (0, 255, 0)])
    f[0].save(p, save_all=True, append_images=f[1:], duration=0, loop=0)
    assert probe(p).duration == pytest.approx(0.2)


def test_one_frame_gif_is_picture(tmp_path: Path) -> None:
    p = tmp_path / "one.gif"
    Image.new("P", (90, 160)).save(p)
    info = probe(p)
    assert (info.kind, info.duration) == (Kind.PICTURE, None)


def test_animated_webp_is_video(tmp_path: Path) -> None:
    p = tmp_path / "a.webp"
    f = frames([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    f[0].save(p, save_all=True, append_images=f[1:], duration=[100, 200, 300], loop=0)
    info = probe(p)
    assert (info.kind, info.width, info.height) == (Kind.VIDEO, 90, 160)
    assert info.duration == pytest.approx(0.6)
    assert info.fps == pytest.approx(5)


def test_animated_png_is_video(tmp_path: Path) -> None:
    p = tmp_path / "a.png"
    f = frames([(255, 0, 0), (0, 255, 0)])
    f[0].save(p, save_all=True, append_images=f[1:], duration=500, loop=0)
    info = probe(p)
    assert (info.kind, info.duration) == (Kind.VIDEO, pytest.approx(1.0))


def test_zero_length_is_unreadable(tmp_path: Path) -> None:
    p = tmp_path / "empty.jpg"
    p.touch()
    with pytest.raises(UnreadableError, match="empty"):
        probe(p)


def test_garbage_jpg_is_unreadable(tmp_path: Path) -> None:
    p = tmp_path / "bad.jpg"
    p.write_bytes(b"this is not a picture at all" * 20)
    with pytest.raises(UnreadableError):
        probe(p)


def test_unknown_type_is_unreadable(tmp_path: Path) -> None:
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    with pytest.raises(UnreadableError, match="unknown file type"):
        probe(p)


def test_missing_file_is_os_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        probe(tmp_path / "gone.jpg")


# --- check: too long ---


@pytest.mark.parametrize(
    ("duration", "detail"),
    [
        (134, "2 min 14 s, the limit is 60 s"),
        (60.4, "60.4 s, the limit is 60 s"),
        (61, "1 min 1 s, the limit is 60 s"),
        (180, "3 min, the limit is 60 s"),
    ],
)
def test_too_long(duration: float, detail: str) -> None:
    r = check(MediaInfo(Kind.VIDEO, 1080, 1920, duration=duration, fps=30), Limits())
    assert r is not None
    assert (r.reason, r.detail) == (RejectReason.TOO_LONG, detail)


def test_not_too_long_at_the_limit() -> None:
    assert check(MediaInfo(Kind.VIDEO, 1080, 1920, duration=60.0, fps=30), Limits()) is None


def test_long_picture_rule_ignores_pictures() -> None:
    assert check(MediaInfo(Kind.PICTURE, 1080, 1920), Limits(max_video_seconds=1)) is None


def test_square_rule_comes_first() -> None:
    r = check(MediaInfo(Kind.VIDEO, 1080, 1080, duration=500), Limits())
    assert r is not None
    assert r.reason is RejectReason.SQUARE


# --- ffprobe JSON (pure) ---


@pytest.mark.parametrize(
    ("stream", "cw"),
    [
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]}, 90),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": 90}]}, 270),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": 180}]}, 180),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -180}]}, 180),
        ({"tags": {"rotate": "90"}}, 90),
        ({"tags": {"rotate": "270"}}, 270),
        ({"tags": {}}, 0),
        ({}, 0),
    ],
)
def test_video_rotation(stream: dict, cw: int) -> None:
    assert video_rotation(stream) == cw


def test_video_info_legacy_rotate_tag() -> None:
    data = {
        "streams": [
            {"codec_type": "audio"},
            {
                "codec_type": "video",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30000/1001",
                "nb_frames": "300",
                "duration": "10.01",
                "tags": {"rotate": "90"},
            },
        ],
        "format": {"duration": "10.05"},
    }
    info = video_info(data)
    assert (info.kind, info.width, info.height, info.rotation) == (Kind.VIDEO, 1080, 1920, 90)
    assert info.fps == pytest.approx(29.97, abs=0.01)
    assert info.duration == pytest.approx(10.01)


def test_video_info_skips_cover_art_and_uses_format_duration() -> None:
    data = {
        "streams": [
            {"codec_type": "video", "width": 600, "height": 600, "disposition": {"attached_pic": 1}},
            {"codec_type": "video", "width": 720, "height": 1280, "r_frame_rate": "25/1", "avg_frame_rate": "0/0"},
        ],
        "format": {"duration": "3.5"},
    }
    info = video_info(data)
    assert (info.width, info.height, info.duration, info.fps) == (720, 1280, 3.5, 25)


def test_video_info_without_video_stream() -> None:
    with pytest.raises(UnreadableError, match="no video stream"):
        video_info({"streams": [{"codec_type": "audio"}]})


# --- videos (ffprobe) ---


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_landscape_video(tmp_path: Path) -> None:
    info = probe(clip(tmp_path / "l.mp4"))
    assert (info.kind, info.width, info.height, info.rotation) == (Kind.VIDEO, 320, 180, 0)
    assert info.duration == pytest.approx(1.0, abs=0.05)
    assert info.fps == pytest.approx(25)
    assert info.orientation is Orientation.LANDSCAPE


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_rotation_flagged_video_is_portrait(tmp_path: Path) -> None:
    src = clip(tmp_path / "l.mp4")
    rotated = tmp_path / "r.mp4"
    try:  # landscape pixels with a display matrix saying "turn 90° clockwise", as phones record portrait
        ffmpeg("-display_rotation", "-90", "-i", str(src), "-c", "copy", str(rotated))
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no -display_rotation")
    info = probe(rotated)
    assert (info.kind, info.width, info.height, info.rotation) == (Kind.VIDEO, 180, 320, 90)
    assert check(info, Limits()) is None


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_one_frame_mp4_is_picture(tmp_path: Path) -> None:
    info = probe(clip(tmp_path / "one.mp4", "180x320", extra=("-frames:v", "1")))
    assert (info.kind, info.width, info.height, info.duration) == (Kind.PICTURE, 180, 320, None)


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_one_frame_webm_is_picture(tmp_path: Path) -> None:
    # webm has no frame count in its header: probe counts the frames
    info = probe(clip(tmp_path / "one.webm", "180x320", extra=("-frames:v", "1", "-c:v", "libvpx-vp9")))
    assert info.kind is Kind.PICTURE


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_too_long_video(tmp_path: Path) -> None:
    info = probe(clip(tmp_path / "l.mp4", "18x32", seconds=3))
    r = check(info, Limits(max_video_seconds=2))
    assert r is not None
    assert (r.reason, r.detail) == (RejectReason.TOO_LONG, "3 s, the limit is 2 s")


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_garbage_mp4_is_unreadable(tmp_path: Path) -> None:
    p = tmp_path / "bad.mp4"
    p.write_bytes(b"\x00garbage" * 100)
    with pytest.raises(UnreadableError):
        probe(p)
