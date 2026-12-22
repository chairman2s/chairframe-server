"""Stand-ins for probing and rendering, so the catalog, player and HTTP tests run without ffmpeg and in
milliseconds. A source file's name says what it is: "land" → landscape, "square" → square, "vid" → video,
"long" → a 2-minute video, "bad" → unreadable, "huge" → a video whose rendition is too big;
anything else is a portrait picture."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from chairframe.config import Config, Limits
from chairframe.media import UnreadableError
from chairframe.models import Kind, MediaInfo, Rejection, RejectReason, Rendition


def fake_probe(path: Path) -> MediaInfo:
    name = path.name
    if "bad" in name:
        raise UnreadableError("not a picture or video")
    video = "vid" in name or "long" in name or "huge" in name
    w, h = (4032, 3024) if "land" in name else (1000, 1000) if "square" in name else (1080, 1920)
    if video:
        return MediaInfo(Kind.VIDEO, w, h, duration=120.0 if "long" in name else 8.0, fps=30.0)
    return MediaInfo(Kind.PICTURE, w, h)


def fake_check(info: MediaInfo, limits: Limits) -> Rejection | None:
    if info.square:
        return Rejection(RejectReason.SQUARE, f"{info.width}×{info.height}")
    if info.kind is Kind.VIDEO and (info.duration or 0) > limits.max_video_seconds:
        return Rejection(RejectReason.TOO_LONG, f"{info.duration:.0f} s, the limit is 60 s")
    return None


@dataclass
class FakeRender:
    calls: list[str] = field(default_factory=list)

    def __call__(self, src: Path, info: MediaInfo, cache_dir: Path, key: str, nice: int = 10) -> Rendition:
        self.calls.append(src.name)
        if info.kind is Kind.VIDEO:
            (cache_dir / "vid").mkdir(parents=True, exist_ok=True)
            (cache_dir / "img").mkdir(parents=True, exist_ok=True)
            size = 50 * 1024 * 1024 if "huge" in src.name else 4096
            (cache_dir / "vid" / f"{key}.mp4").write_bytes(b"\0" * min(size, 4096))
            (cache_dir / "img" / f"{key}.poster.jpg").write_bytes(b"poster")
            return Rendition(Kind.VIDEO, f"vid/{key}.mp4", size, f"img/{key}.poster.jpg", info.orientation)
        (cache_dir / "img").mkdir(parents=True, exist_ok=True)
        (cache_dir / "img" / f"{key}.jpg").write_bytes(b"jpeg:" + src.name.encode())
        return Rendition(Kind.PICTURE, f"img/{key}.jpg", 300_000, orientation=info.orientation)


def make_config(tmp_path: Path, **kw) -> Config:
    photos, data = tmp_path / "photos", tmp_path / "data"
    photos.mkdir(exist_ok=True)
    return Config(photos_dir=photos, data_dir=data, **kw)


def add(config: Config, rel: str, content: bytes = b"x") -> Path:
    p = config.photos_dir / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


class Clock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s
