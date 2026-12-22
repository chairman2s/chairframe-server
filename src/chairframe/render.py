"""Making renditions: what the frame is actually sent. Recipes follow eo1bian's gallery-template build.py,
which is known to play on the frame (see docs/frame-contract.md, "File formats the frame plays").

Owned by the media work. Contract:

    render(src: Path, info: MediaInfo, cache_dir: Path, key: str, nice: int = 10) -> Rendition
        PICTURE -> cache_dir/img/<key>.jpg: upright, sRGB, exactly fits 1080×1920 (scaled to fit, never cropped;
                   NOT padded: the frame fills the edges itself), quality 92, 4:4:4, first frame of anything.
        VIDEO   -> cache_dir/vid/<key>.mp4: H.264 Main 4.1 yuv420p, exactly 1920×1080, portrait picture turned 90°
                   clockwise (transpose=1) after the source's own rotation is applied, padded black, ≤30 fps,
                   no audio, keyframe every 2 s, crf 24, maxrate 10M, +faststart; clips shorter than 12 s are
                   repeated to at least 12 s.
                   plus cache_dir/img/<key>.poster.jpg: first frame of the rendition, upright (transpose=2),
                   no bigger than 1080×1920.
        LANDSCAPE sources are for other frames, whose player scales to its own screen: pictures fit inside
                   1920×1200; videos are upright, not turned or padded, no bigger than 1920×1080.
        Files appear atomically (written to a temp name, then os.replace). Directories are created as needed.
        ffmpeg runs at the given niceness. Raises RenderError(detail) on failure, leaving no partial files.
        Rendition.file/poster are relative to cache_dir ("vid/<key>.mp4", "img/<key>.poster.jpg").

Notes: pictures are made in-process with Pillow, at the server's own niceness (only ffmpeg is niced).
Animations (GIF, animated webp/png) are decoded with Pillow and piped to ffmpeg as raw frames, so they work
whatever ffmpeg's webp decoder supports. Besides RenderError, OSError gets through when the source cannot be
opened (gone, no permission) or ffmpeg is not installed: things to retry, not reasons to reject the file.
"""

from __future__ import annotations

import bisect
import contextlib
import io
import math
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from PIL import Image, ImageCms, ImageFilter

from .media import ANIMATION_EXT, VIDEO_EXT, exif_orientation, frame_durations_ms, run_tool, stderr_summary
from .models import Kind, MediaInfo, Orientation, Rendition

W, H = 1080, 1920  # portrait panel as the viewer sees it
VW, VH = 1920, 1080  # video as the decoder outputs it (portrait sources turned)
LANDSCAPE_PICTURE = (1920, 1200)  # covers 16:9 and 16:10 screens up to this size
MIN_LOOP_S = 12.0
RENDER_TIMEOUT = 3600.0
FRAME_TIMEOUT = 300.0

_SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
# EXIF orientation -> the transpose that makes the stored pixels upright (as ImageOps.exif_transpose)
_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


class RenderError(Exception):
    """A rendition could not be made. str(e) is a short reason for people."""


def render(src: Path, info: MediaInfo, cache_dir: Path, key: str, nice: int = 10) -> Rendition:
    src, cache_dir = Path(src), Path(cache_dir)
    img_dir = cache_dir / "img"
    img_dir.mkdir(parents=True, exist_ok=True)
    landscape = info.orientation is Orientation.LANDSCAPE
    if info.kind is Kind.PICTURE:
        dst = img_dir / f"{key}.jpg"
        with _temp(img_dir, key, ".jpg") as tmp:
            _render_picture(src, tmp, nice, LANDSCAPE_PICTURE if landscape else (W, H))
            os.replace(tmp, dst)
        return Rendition(Kind.PICTURE, f"img/{key}.jpg", dst.stat().st_size, orientation=info.orientation)

    return _video_rendition(lambda dst: _render_video(src, info, dst, nice), cache_dir, key, nice, info.orientation)


def render_frames(frames: Callable[[], Iterator[bytes]], fps: int, cache_dir: Path, key: str, nice: int) -> Rendition:
    """A video rendition from upright W×H RGB frames made here (living.py)."""

    def make(dst: Path) -> None:
        source = [
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{W}x{H}",
            "-framerate",
            str(fps),
            "-i",
            "-",
        ]
        _run_ffmpeg([*source, *_video_args(fps, "film", dst)], nice, stdin_chunks=frames())

    return _video_rendition(make, Path(cache_dir), key, nice)


def filled_picture(src: Path, size: tuple[int, int]) -> Image.Image:
    """The picture upright, scaled to fill `size` and cropped to it around its middle."""
    with open(src, "rb") as f:
        try:
            with Image.open(f) as im:
                out = _fit_picture(im, exif_orientation(im), size, cover=True)
        except Exception as e:
            raise RenderError(f"cannot decode the picture ({_short(e)})") from e
    x, y = max(0, (out.width - size[0]) // 2), max(0, (out.height - size[1]) // 2)
    return out.crop((x, y, x + size[0], y + size[1]))


def _video_rendition(
    make: Callable[[Path], None],
    cache_dir: Path,
    key: str,
    nice: int,
    orientation: Orientation = Orientation.PORTRAIT,
) -> Rendition:
    """Runs make(temp file) and puts the video and its poster in place together."""
    img_dir, vid_dir = cache_dir / "img", cache_dir / "vid"
    img_dir.mkdir(parents=True, exist_ok=True)
    vid_dir.mkdir(parents=True, exist_ok=True)
    dst, poster = vid_dir / f"{key}.mp4", img_dir / f"{key}.poster.jpg"
    with _temp(vid_dir, key, ".mp4") as tmp_mp4, _temp(img_dir, key, ".jpg") as tmp_jpg:
        make(tmp_mp4)
        _render_poster(tmp_mp4, tmp_jpg, nice, turned=orientation is Orientation.PORTRAIT)
        os.replace(tmp_jpg, poster)
        try:
            os.replace(tmp_mp4, dst)
        except BaseException:
            poster.unlink(missing_ok=True)
            raise
    return Rendition(Kind.VIDEO, f"vid/{key}.mp4", dst.stat().st_size, f"img/{key}.poster.jpg", orientation)


@contextlib.contextmanager
def _temp(directory: Path, key: str, suffix: str) -> Iterator[Path]:
    """A temp file name next to the destination (same file system, so os.replace is atomic); always removed."""
    fd, name = tempfile.mkstemp(prefix=f".{key}.", suffix=".tmp" + suffix, dir=directory)
    os.close(fd)
    path = Path(name)
    path.chmod(0o644)  # mkstemp makes it 0600; renditions are served to the frame
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


# --- pictures ---


def _render_picture(src: Path, dst: Path, nice: int, size: tuple[int, int]) -> None:
    if src.suffix.lower() in VIDEO_EXT:  # a one-frame "video": ffmpeg gives the frame, already turned upright
        frame = _ffmpeg_first_frame(src, nice)
        try:
            im = Image.open(io.BytesIO(frame))
            out = _fit_picture(im, 1, size)
        except Exception as e:
            raise RenderError(f"cannot read the video's frame ({_short(e)})") from e
    else:
        with open(src, "rb") as f:  # OSError opening the file gets through: it is not about the content
            try:
                with Image.open(f) as im:
                    out = _fit_picture(im, exif_orientation(im), size)
            except Exception as e:
                raise RenderError(f"cannot decode the picture ({_short(e)})") from e
    try:
        out.save(dst, "JPEG", quality=92, subsampling=0, optimize=True)
    except OSError as e:
        raise RenderError(f"cannot write the picture ({_short(e)})") from e


def _fit_picture(
    im: Image.Image, orientation: int, size: tuple[int, int] = (W, H), *, cover: bool = False
) -> Image.Image:
    """The first frame, upright, sRGB RGB, scaled to fit exactly inside `size` (build.py's recipe), or with cover
    to fill it and reach past it one way."""
    pick = max if cover else min
    swap = orientation in (5, 6, 7, 8)  # stored sideways: the display size is the stored size turned
    sw, sh = im.size
    dw, dh = (sh, sw) if swap else (sw, sh)
    s = pick(size[0] / dw, size[1] / dh)
    if s < 1:  # JPEG: decode at a reduced scale no smaller than needed (draft size is in stored orientation)
        im.draft(im.mode, (math.ceil(sw * s), math.ceil(sh * s)))
    icc = im.info.get("icc_profile")
    im.load()

    if "transparency" in im.info or im.mode in ("RGBA", "LA", "PA", "RGBa", "La", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (0, 0, 0))
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    elif im.mode not in ("RGB", "L", "CMYK"):
        im = im.convert("RGB")

    # Resize in stored orientation (fewer pixels to turn), then turn
    sw, sh = im.size
    dw, dh = (sh, sw) if swap else (sw, sh)
    s = pick(size[0] / dw, size[1] / dh)
    tw, th = max(1, round(dw * s)), max(1, round(dh * s))
    target = (th, tw) if swap else (tw, th)
    shrink = tw < dw
    if target != im.size:
        im = im.resize(target, Image.Resampling.LANCZOS, reducing_gap=3.0 if shrink else None)

    if icc:
        with contextlib.suppress(Exception):  # a broken or mismatched profile: keep the pixels
            im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), _SRGB, outputMode="RGB")
    im = im.convert("RGB")
    if (tw, th) != (dw, dh):
        im = im.filter(ImageFilter.UnsharpMask(radius=0.8, percent=35 if shrink else 20, threshold=2))
    if orientation in _TRANSPOSE:
        im = im.transpose(_TRANSPOSE[orientation])
    return im


def _ffmpeg_first_frame(src: Path, nice: int) -> bytes:
    code, out, err = _ffmpeg(
        ["-i", str(src), "-an", "-sn", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
        nice=nice,
        timeout=FRAME_TIMEOUT,
    )
    if code != 0 or not out:
        raise RenderError(f"ffmpeg could not read the first frame ({stderr_summary(err) or f'exit {code}'})")
    return out


# --- videos ---


# HDR (PQ/HLG, BT.2020) to plain BT.709: without it an iPhone video comes out grey and washed out
_TONEMAP = [
    "zscale=t=linear:npl=100",
    "format=gbrpf32le",
    "zscale=p=bt709",
    "tonemap=mobius:desat=0",  # mobius keeps colours closest to the source (hable darkens)
    "zscale=t=bt709:m=bt709:r=tv",
]


def _video_args(fps_out: int, tune: str, dst: Path, *, hdr: bool = False, landscape: bool = False) -> list[str]:
    """build.py's recipe, after the input: turned clockwise into the panel's raw landscape frame, padded black.
    A landscape one stays upright and unpadded: the player fits it to its own screen."""
    if landscape:
        fit = [
            f"scale=w='min({VW},iw)':h='min({VH},ih)':force_original_aspect_ratio=decrease:flags=lanczos",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
        ]
    else:
        fit = [
            "transpose=1",
            f"scale=w={VW}:h={VH}:force_original_aspect_ratio=decrease:flags=lanczos",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            f"pad={VW}:{VH}:(ow-iw)/2:(oh-ih)/2:black,setsar=1",
        ]
    vf = [
        *(_TONEMAP if hdr else []),
        *fit,
        f"fps={fps_out}",
        "format=yuv420p",
    ]
    return [
        "-an", "-sn", "-dn", "-vf", ",".join(vf),
        "-c:v", "libx264", "-preset", "slow", "-tune", tune,
        "-profile:v", "main", "-level:v", "4.1", "-pix_fmt", "yuv420p",
        "-crf", "24", "-maxrate", "10M", "-bufsize", "20M", "-g", str(fps_out * 2),
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-movflags", "+faststart", "-f", "mp4", str(dst),
    ]  # fmt: skip


def _render_video(src: Path, info: MediaInfo, dst: Path, nice: int) -> None:
    landscape = info.orientation is Orientation.LANDSCAPE
    if src.suffix.lower() in ANIMATION_EXT:
        _render_animation(src, dst, nice, landscape)
        return
    fps = info.fps
    fps_out = 30 if not fps or fps > 30 else max(10, round(fps))
    dur = info.duration or 0
    loops = math.ceil(MIN_LOOP_S / dur) - 1 if 0 < dur < MIN_LOOP_S else 0
    # ffmpeg applies the source's own rotation (display matrix / rotate tag) on input; transpose=1 comes after
    loop = ["-stream_loop", str(loops)] if loops else []
    cmd = [*loop, "-i", str(src), *_video_args(fps_out, "film", dst, hdr=info.hdr, landscape=landscape)]
    _run_ffmpeg(cmd, nice)


def _render_animation(src: Path, dst: Path, nice: int, landscape: bool) -> None:
    """GIF / animated webp / APNG: frames decoded by Pillow, timed by their own durations, sampled at a constant
    frame rate and piped to ffmpeg as raw RGB."""
    with open(src, "rb") as f:
        try:
            im = Image.open(f)
            durations = frame_durations_ms(im)
        except Exception as e:
            raise RenderError(f"cannot decode the animation ({_short(e)})") from e
        with im:
            uniform = len(set(durations)) == 1
            fps_out = max(10, min(30, round(1000 / durations[0]))) if uniform else 30
            total_ms = sum(durations)
            reps = max(1, math.ceil(MIN_LOOP_S * 1000 / total_ms))
            n_out = max(1, round(reps * total_ms * fps_out / 1000))
            starts = [0]
            for d in durations[:-1]:
                starts.append(starts[-1] + d)
            w, h = im.size
            failure: list[Exception] = []

            def frames() -> Iterator[bytes]:
                current, data = -1, b""
                for k in range(n_out):
                    t = (k * 1000 / fps_out) % total_ms
                    idx = bisect.bisect_right(starts, t) - 1
                    if idx != current:
                        try:
                            im.seek(idx)
                            data = _rgb_on_black(im).tobytes()
                        except Exception as e:
                            failure.append(e)
                            return
                        current = idx
                    yield data

            input_args = ["-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{w}x{h}"]
            input_args += ["-framerate", str(fps_out), "-i", "-"]
            args = _video_args(fps_out, "animation", dst, landscape=landscape)
            _run_ffmpeg([*input_args, *args], nice, stdin_chunks=frames())
            if failure:
                raise RenderError(f"cannot decode the animation ({_short(failure[0])})")


def _rgb_on_black(im: Image.Image) -> Image.Image:
    rgba = im.convert("RGBA")
    bg = Image.new("RGB", rgba.size, (0, 0, 0))
    bg.paste(rgba, mask=rgba.getchannel("A"))
    return bg


def _render_poster(video: Path, dst: Path, nice: int, *, turned: bool) -> None:
    vf = "null"
    if turned:
        vf = f"transpose=2,scale=w='min({W},iw)':h='min({H},ih)':force_original_aspect_ratio=decrease"
    cmd = ["-i", str(video), "-frames:v", "1", "-vf", vf, "-q:v", "3", "-update", "1", "-f", "image2", str(dst)]
    code, _, err = _ffmpeg(cmd, nice=nice, timeout=FRAME_TIMEOUT)
    if code != 0 or dst.stat().st_size == 0:
        raise RenderError(f"poster failed: {stderr_summary(err) or f'exit {code}'}")


def _run_ffmpeg(args: list[str], nice: int, stdin_chunks: Iterator[bytes] | None = None) -> None:
    code, _, err = _ffmpeg(args, nice=nice, timeout=RENDER_TIMEOUT, stdin_chunks=stdin_chunks)
    if code != 0:
        raise RenderError(f"ffmpeg failed: {stderr_summary(err) or f'exit {code}'}")


def _ffmpeg(
    args: list[str], *, nice: int, timeout: float, stdin_chunks: Iterator[bytes] | None = None
) -> tuple[int, bytes, str]:
    cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-y"]
    if stdin_chunks is None:
        cmd.append("-nostdin")
    try:
        return run_tool(cmd + args, nice=nice, timeout=timeout, stdin_chunks=stdin_chunks)
    except subprocess.TimeoutExpired as e:
        raise RenderError(f"ffmpeg took longer than {timeout / 60:.0f} min") from e


def _short(e: Exception) -> str:
    s = str(e).strip() or type(e).__name__
    return s if len(s) <= 120 else s[:117] + "…"
