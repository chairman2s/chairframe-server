"""Settings from the environment. Anything a person changes while the server runs (display time, transition,
album switches) is not here: that lives in the saved state and the web UI."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    v = os.environ.get(name, "").strip()
    return int(v) if v else default


def _float(name: str, default: float) -> float:
    v = os.environ.get(name, "").strip()
    return float(v) if v else default


@dataclass(frozen=True, slots=True)
class Limits:
    max_video_seconds: float = 60.0  # longer source videos are rejected as too long
    max_upload_bytes: int = 500 * 1024 * 1024  # one file sent to the server
    max_video_bytes: int = 35 * 1024 * 1024  # bigger video renditions are rejected: the frame's RAM disk is 128 MB


@dataclass(frozen=True, slots=True)
class Config:
    photos_dir: Path = Path("/photos")
    data_dir: Path = Path("/data")
    host: str = "0.0.0.0"
    port: int = 8090
    rescan_seconds: float = 300.0
    max_jobs: int = 1
    nice: int = 10  # niceness of renditions work, so the NAS's other services stay responsive
    offline_budget_bytes: int = 150 * 1024 * 1024
    poll_ms: int = 10_000
    default_display_seconds: int = 900
    default_transition_seconds: float = 3.0
    notify_key: str = ""  # Home Assistant's key for posting notifications; none: notifications are off
    frame_token: str = ""  # the frame's access code: lets the server tell it to look for a notification at once
    frame_address: str = ""  # where that code may go; never to whoever polled last (anyone on the LAN can poll)
    depth_model: Path | None = None  # the depth model (ONNX) living photos need; none: they are off
    family_open: bool = False  # the family calendar lets in everyone on the network (docs/family.md)
    family_hosts: tuple[str, ...] = ()  # more names it is reached by, such as a proxy's
    limits: Limits = Limits()

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @classmethod
    def from_env(cls) -> Config:
        return cls(
            photos_dir=Path(os.environ.get("PHOTOS_DIR", "/photos")),
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            host=os.environ.get("HOST", "0.0.0.0"),
            port=_int("PORT", 8090),
            rescan_seconds=_float("RESCAN_SECONDS", 300.0),
            max_jobs=max(1, _int("MAX_JOBS", 1)),
            nice=_int("NICE", 10),
            offline_budget_bytes=_int("OFFLINE_BUDGET_MB", 150) * 1024 * 1024,
            poll_ms=max(2000, _int("POLL_MS", 10_000)),
            default_display_seconds=_int("DISPLAY_SECONDS", 900),
            default_transition_seconds=_float("TRANSITION_SECONDS", 3.0),
            notify_key=os.environ.get("NOTIFY_KEY", "").strip(),
            frame_token=os.environ.get("FRAME_TOKEN", "").strip(),
            frame_address=os.environ.get("FRAME_ADDRESS", "").strip(),
            depth_model=Path(v) if (v := os.environ.get("DEPTH_MODEL", "").strip()) else None,
            family_open=os.environ.get("FAMILY_OPEN", "").strip().lower() in ("1", "true", "yes"),
            family_hosts=tuple(os.environ.get("FAMILY_HOSTS", "").replace(",", " ").split()),
            limits=Limits(
                max_video_seconds=_float("MAX_VIDEO_SECONDS", 60.0),
                max_upload_bytes=_int("MAX_UPLOAD_MB", 500) * 1024 * 1024,
                max_video_bytes=_int("MAX_VIDEO_MB", 35) * 1024 * 1024,
            ),
        )
