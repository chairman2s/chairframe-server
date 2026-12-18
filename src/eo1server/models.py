"""The shared vocabulary of the server (see GLOSSARY.md). Plain data, no behaviour beyond small derived values."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum

# Bump when a rendition recipe changes (picture or video): every source file then gets a new key, so its
# rendition is rebuilt and the frame downloads it again under a new name.
RECIPE_VERSION = 1

LIVING_VERSION = 1  # the same for living photos (living.py)

UNSORTED = "Unsorted"
UPLOADED = "~uploads/"  # how the rel of a file that was sent to the server starts (uploads.py)


class Kind(StrEnum):
    """What a source file becomes: a picture rendition (a still) or a video rendition (a moving clip)."""

    PICTURE = "picture"
    VIDEO = "video"


class Orientation(StrEnum):
    """The shape of a source file as displayed, and of a frame's screen: a file plays on frames of its own shape."""

    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class RejectReason(StrEnum):
    SQUARE = "square"
    TOO_LONG = "too long"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class Rejection:
    reason: RejectReason
    detail: str  # for people: "1080×1080", "2 min 14 s, the limit is 60 s", "41 MB, the limit is 35 MB"


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """A probed source file. Width and height are as displayed: after EXIF orientation or video rotation."""

    kind: Kind  # the rendition it gets: animations and videos -> VIDEO, one-frame anything -> PICTURE
    width: int
    height: int
    duration: float | None = None  # seconds, videos and animations only
    fps: float | None = None  # videos and animations only
    rotation: int = 0  # degrees the stored pixels must be turned clockwise to display upright (0/90/180/270)
    hdr: bool = False  # videos only: HDR (PQ or HLG), which must be tone-mapped for the frame's plain screen

    @property
    def square(self) -> bool:
        return self.height == self.width

    @property
    def orientation(self) -> Orientation:
        return Orientation.LANDSCAPE if self.width > self.height else Orientation.PORTRAIT


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A file in the library. `rel` is its path relative to the library root, with forward slashes. One that was sent
    to the server has UPLOADED before its path in the uploads folder."""

    rel: str
    album: str
    size: int
    mtime_ns: int

    @property
    def key(self) -> str:
        """Identifies this version of the source file and its rendition: a changed file gets a new key."""
        h = hashlib.sha256(f"{RECIPE_VERSION}\0{self.rel}\0{self.size}\0{self.mtime_ns}".encode())
        return h.hexdigest()[:20]

    @property
    def living_key(self) -> str:
        """Names the living photo made from this version of the file."""
        return hashlib.sha256(f"living {LIVING_VERSION}\0{self.key}".encode()).hexdigest()[:20]

    @property
    def uploaded(self) -> bool:
        return self.rel.startswith(UPLOADED)

    @property
    def path(self) -> str:
        """For people."""
        return self.rel.removeprefix(UPLOADED)

    @property
    def title(self) -> str:
        name = self.rel.rsplit("/", 1)[-1]
        stem = name.rsplit(".", 1)[0] if "." in name else name
        return stem.replace("_", " ").strip()


@dataclass(frozen=True, slots=True)
class Rendition:
    """What the frame is sent for a source file. Paths are relative to the cache directory, e.g. "img/<key>.jpg"."""

    kind: Kind
    file: str
    size: int  # bytes of `file`
    poster: str | None = None  # video renditions only: "img/<key>.poster.jpg"
    orientation: Orientation = Orientation.PORTRAIT
