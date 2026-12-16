"""Probing source files and deciding whether they may play (the square rule, the too-long rule).

Owned by the media work. Contract (other modules rely on exactly this):

    probe(path: Path) -> MediaInfo
        Reads a source file with Pillow (pictures, GIF, animated webp, HEIC) or ffprobe (videos).
        - width/height are as DISPLAYED: EXIF orientation applied to pictures; for videos the display matrix
          rotation (stream side data) or the legacy `rotate` tag applied (90/270 swaps width and height).
        - kind: VIDEO for videos and for animations with more than one frame (GIF, animated webp/png);
          PICTURE for stills, and for any "video" or animation that has only one frame.
        - duration/fps filled for VIDEO.
        Raises UnreadableError(detail) for unknown types, zero-length files, and anything that cannot be decoded.

    check(info: MediaInfo, limits: Limits) -> Rejection | None
        Pure. SQUARE for pictures that fit neither a portrait nor a landscape frame ("1080×1080");
        TOO_LONG for a VIDEO whose duration exceeds limits.max_video_seconds ("2 min 14 s, the limit is 60 s").
        None when the file may play. (The rendition-size limit is checked after rendering, see render.py.)

    is_candidate(name: str) -> bool
        Whether a filename looks like something worth probing (by extension, case-insensitive). Hidden files
        (leading "."), AppleDouble "._*" files and SMB temp files are never candidates.

Besides UnreadableError, probe lets through what says nothing about the file itself, so the caller can retry
later: OSError when the file cannot be stat'ed or opened (gone, no permission), FileNotFoundError when ffprobe
is not installed, and subprocess.TimeoutExpired when ffprobe takes longer than PROBE_TIMEOUT.
Pictures are probed lazily (headers and EXIF only): a picture whose pixel data is broken is found by render().
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from PIL import Image

from .config import Limits
from .models import Kind, MediaInfo, Rejection, RejectReason

try:  # iPhones save HEIC by default; Pillow needs pillow-heif to open it
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover - pillow-heif is a dependency, but pictures still work without it
    pass

PICTURE_EXT = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"})
ANIMATION_EXT = frozenset({".gif", ".webp", ".png"})  # read with Pillow; VIDEO when they have several frames
VIDEO_EXT = frozenset({".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"})  # read with ffprobe/ffmpeg
PILLOW_EXT = PICTURE_EXT | ANIMATION_EXT

PROBE_TIMEOUT = 60.0
PROBE_NICE = 10  # probe() has no niceness argument; ffprobe runs at this one (the default Config.nice)

_EXIF_ORIENTATION = 0x0112
# EXIF orientation -> degrees the stored pixels are turned clockwise to display (mirroring is not counted)
_ORIENTATION_DEGREES = {1: 0, 2: 0, 3: 180, 4: 180, 5: 270, 6: 90, 7: 90, 8: 270}
_COUNT_FRAMES_BELOW_S = 1.0  # count frames (decodes the file) only when a video has no duration or a tiny one
_NICE_BIN = shutil.which("nice")
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # PQ (HDR10, Dolby Vision) and HLG (iPhone videos)


log = logging.getLogger(__name__)


class UnreadableError(Exception):
    """The file cannot be used: unknown type, empty, or undecodable. str(e) is a short reason for people."""


def is_candidate(name: str) -> bool:
    name = name.rsplit("/", 1)[-1]
    if not name or name.startswith((".", "~")):  # hidden, AppleDouble "._x", Office/SMB temp "~$x", "~WRL001"
        return False
    return os.path.splitext(name)[1].lower() in PILLOW_EXT | VIDEO_EXT


def probe(path: Path) -> MediaInfo:
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in PILLOW_EXT | VIDEO_EXT:
        raise UnreadableError(f"unknown file type {ext or '(no extension)'}")
    if path.stat().st_size == 0:
        raise UnreadableError("empty file")
    if ext in VIDEO_EXT:
        return _probe_video(path)
    return _probe_pillow(path)


def check(info: MediaInfo, limits: Limits) -> Rejection | None:
    if info.square:
        return Rejection(RejectReason.SQUARE, f"{info.width}×{info.height}")
    limit = limits.max_video_seconds
    if info.kind is Kind.VIDEO and info.duration is not None and info.duration > limit:
        shown = format_seconds(info.duration)
        if shown == format_seconds(limit):  # 60.4 s would read "60 s, the limit is 60 s"
            shown = f"{info.duration:.1f} s"
        return Rejection(RejectReason.TOO_LONG, f"{shown}, the limit is {format_seconds(limit)}")
    return None


def format_seconds(seconds: float) -> str:
    """For people: "45 s", "60 s", "2 min 14 s", "3 min"."""
    n = round(seconds)
    if n <= 60:
        return f"{n} s"
    m, s = divmod(n, 60)
    return f"{m} min {s} s" if s else f"{m} min"


# --- pictures and animations (Pillow) ---


def exif_orientation(im: Image.Image) -> int:
    try:
        o = int(im.getexif().get(_EXIF_ORIENTATION, 1))
    except Exception:  # broken EXIF: treat as upright
        return 1
    return o if o in _ORIENTATION_DEGREES else 1


def frame_durations_ms(im: Image.Image) -> list[int]:
    """Per-frame durations of an animation in ms. Delays of 10 ms or less count as 100 ms, as browsers do.
    Leaves the image at frame 0."""
    durations = []
    for i in range(im.n_frames):
        im.seek(i)
        if "duration" not in im.info or im.format == "WEBP":  # webp sets a frame's duration only once loaded
            im.load()
        d = int(im.info.get("duration") or 0)
        durations.append(d if d > 10 else 100)
    im.seek(0)
    return durations


def _probe_pillow(path: Path) -> MediaInfo:
    with open(path, "rb") as f:  # OSError here is about the file system, not the file's content: let it through
        try:
            with Image.open(f) as im:
                w, h = im.size
                if w <= 0 or h <= 0:
                    raise UnreadableError("picture has no pixels")
                n = getattr(im, "n_frames", 1) if path.suffix.lower() in ANIMATION_EXT else 1
                if n > 1:
                    durations = frame_durations_ms(im)
                    total = sum(durations) / 1000
                    return MediaInfo(Kind.VIDEO, w, h, duration=total, fps=n / total)
                rotation = _ORIENTATION_DEGREES[exif_orientation(im)]
        except UnreadableError:
            raise
        except Image.DecompressionBombError as e:
            raise UnreadableError("picture too large to decode") from e
        except Exception as e:  # Pillow raises many kinds (UnidentifiedImageError, SyntaxError, ValueError, ...)
            log.info("%s: Pillow cannot read it: %s", path.name, _short(e))
            raise UnreadableError("not a picture that can be read (damaged, or not really a picture)") from e
    if rotation in (90, 270):
        w, h = h, w
    return MediaInfo(Kind.PICTURE, w, h, rotation=rotation)


# --- videos (ffprobe) ---


def _probe_video(path: Path) -> MediaInfo:
    code, out, err = run_tool(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        nice=PROBE_NICE,
        timeout=PROBE_TIMEOUT,
    )
    if code != 0:
        log.info("%s: ffprobe cannot read it: %s", path.name, stderr_summary(err) or f"exit {code}")
        raise UnreadableError("not a video that can be read (damaged, or not really a video)")
    try:
        data = json.loads(out or b"{}")
    except ValueError as e:
        raise UnreadableError("ffprobe gave no usable answer") from e
    info = video_info(data)
    if info.kind is Kind.VIDEO and info.duration is not None and info.duration >= _COUNT_FRAMES_BELOW_S:
        return info
    if _stream_frames(_video_stream(data)) is not None:
        return info
    # No frame count and no (or a tiny) duration: count the frames, which decodes the (short) file
    code, out, err = run_tool(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        nice=PROBE_NICE,
        timeout=PROBE_TIMEOUT,
    )
    if code != 0:
        log.info("%s: frames cannot be decoded: %s", path.name, stderr_summary(err) or f"exit {code}")
        raise UnreadableError("video cannot be decoded (damaged)")
    try:
        return video_info(json.loads(out or b"{}"))
    except ValueError:
        raise UnreadableError("video cannot be read") from None


def video_info(data: dict) -> MediaInfo:
    """MediaInfo from ffprobe's JSON (-show_streams -show_format, optionally -count_frames). Pure."""
    st = _video_stream(data)
    if st is None:
        raise UnreadableError("no video stream")
    try:
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    except ValueError:
        w = h = 0
    if w <= 0 or h <= 0:
        raise UnreadableError("video has no picture size")
    rotation = video_rotation(st)
    if rotation in (90, 270):
        w, h = h, w
    frames = _stream_frames(st)
    if frames == 0:
        raise UnreadableError("video has no frames")
    fps = _rate(st.get("avg_frame_rate")) or _rate(st.get("r_frame_rate"))
    duration = _positive(st.get("duration")) or _positive((data.get("format") or {}).get("duration"))
    if frames == 1:
        return MediaInfo(Kind.PICTURE, w, h, rotation=rotation)
    if duration is None and frames and fps:
        duration = frames / fps
    if fps is None and frames and duration:
        fps = frames / duration
    hdr = st.get("color_transfer") in _HDR_TRANSFERS
    return MediaInfo(Kind.VIDEO, w, h, duration=duration, fps=fps, rotation=rotation, hdr=hdr)


def video_rotation(stream: dict) -> int:
    """Degrees (0/90/180/270) the stored picture is turned clockwise to display upright.

    The display matrix's "rotation" (side data) is counterclockwise in ffprobe's convention: a phone's portrait
    video shows rotation -90 and must be turned 90° clockwise. The legacy `rotate` tag is clockwise.
    """
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                return round(-float(sd["rotation"]) / 90) % 4 * 90
            except (TypeError, ValueError):
                break
    try:
        return round(float((stream.get("tags") or {}).get("rotate") or 0) / 90) % 4 * 90
    except ValueError:
        return 0


def _video_stream(data: dict) -> dict | None:
    for st in data.get("streams") or []:
        if st.get("codec_type") == "video" and not (st.get("disposition") or {}).get("attached_pic"):
            return st
    return None


def _stream_frames(st: dict | None) -> int | None:
    for k in ("nb_read_frames", "nb_frames"):
        v = (st or {}).get(k)
        if v not in (None, "", "N/A"):
            try:
                return int(v)
            except ValueError:
                pass
    return None


def _rate(v: str | None) -> float | None:
    num, _, den = (v or "").partition("/")
    try:
        r = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return r if 0 < r < 1000 else None


def _positive(v: object) -> float | None:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if f > 0 and math.isfinite(f) else None


# --- running ffmpeg/ffprobe (shared with render.py) ---


def run_tool(
    cmd: list[str], *, nice: int, timeout: float, stdin_chunks: Iterable[bytes] | None = None
) -> tuple[int, bytes, str]:
    """Run ffmpeg/ffprobe at the given niceness (the server itself is not reniced). Returns (exit code, stdout,
    stderr). With stdin_chunks, they are written to its stdin and stdout is discarded. On timeout the child is
    killed and subprocess.TimeoutExpired raised; any exception kills the child."""
    # `nice -n` adds to the caller's niceness, and the worker threads are niced already
    with contextlib.suppress(OSError, AttributeError):
        nice -= os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
    full = [_NICE_BIN, "-n", str(nice), *cmd] if nice > 0 and _NICE_BIN else cmd
    with tempfile.TemporaryFile() as err:  # a file, not a pipe: no deadlock while we feed stdin
        p = subprocess.Popen(
            full,
            stdin=subprocess.PIPE if stdin_chunks is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if stdin_chunks is not None else subprocess.PIPE,
            stderr=err,
        )
        if nice > 0 and not _NICE_BIN:
            with contextlib.suppress(OSError):
                os.setpriority(os.PRIO_PROCESS, p.pid, nice)
        try:
            out = b""
            if stdin_chunks is None:
                out, _ = p.communicate(timeout=timeout)
            else:
                deadline = time.monotonic() + timeout
                assert p.stdin is not None
                try:
                    for chunk in stdin_chunks:
                        if time.monotonic() > deadline:
                            raise subprocess.TimeoutExpired(cmd, timeout)
                        p.stdin.write(chunk)
                except BrokenPipeError:
                    pass  # the child stopped reading: its exit code and stderr tell why
                finally:
                    with contextlib.suppress(BrokenPipeError):
                        p.stdin.close()
                p.wait(timeout=max(1.0, deadline - time.monotonic()))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        err.seek(0)
        return p.returncode, out, err.read().decode(errors="replace")


def stderr_summary(stderr: str, limit: int = 300) -> str:
    """The last few lines of a tool's stderr, on one line, for people."""
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    s = "; ".join(lines[-3:])
    return s if len(s) <= limit else "…" + s[-limit:]


def _short(e: Exception) -> str:
    s = str(e).strip() or type(e).__name__
    return s if len(s) <= 120 else s[:117] + "…"
