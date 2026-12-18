"""Photos and videos that programs and phones send to the server (docs/uploads.md).

They are kept in the server's own data folder, data/uploads/<album>/<name>, never in the library: that stays read-only.
The catalog plays both (a rel that starts with models.UPLOADED is one of these), and an album can have files of both
kinds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import library, media
from .catalog import Catalog
from .config import Config
from .models import UPLOADED, MediaInfo, SourceFile

log = logging.getLogger(__name__)

MAX_ALBUM, MAX_NAME = 60, 180  # characters; a name also has to fit in 255 bytes on disk
CODE_SECONDS = 3600.0  # how long a phone can add photos after the code was shown
ALBUM_CODE_SECONDS = 12 * 3600.0  # the same for a code to one album: a party lasts all evening
KEEP_FREE = 1024**3  # the server's disk is never filled further than this
_TMP, _INDEX = ".tmp", ".index.json"


class BadUpload(ValueError):
    """For people: why it cannot be added."""


class NoSuchAlbum(KeyError):
    pass


class NoRoom(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Stored:
    source: SourceFile
    sha256: str
    info: MediaInfo | None = None  # for one that was just sent
    unchanged: bool = False  # the same file was there already


def _checked(name: str, most: int, what: str) -> str:
    name = " ".join(unicodedata.normalize("NFC", name).split())
    if not name or len(name) > most or len(name.encode("utf-8", "replace")) > 230:
        raise BadUpload(f"{what}: 1 to {most} characters")
    if name[0] in ".~" or any(c in '/\\:*?"<>|' or not c.isprintable() for c in name):
        raise BadUpload(f'{what}: not starting with . or ~, and without / \\ : * ? " < > |')
    return name


def album_name(name: str) -> str:
    name = _checked(name, MAX_ALBUM, "the album's name")
    if library.skipped_folder(name):
        raise BadUpload("the album's name: this one is used by the system")
    return name


def photo_name(name: str) -> str:
    name = _checked(name, MAX_NAME, "the file's name")
    if not media.is_candidate(name):
        raise BadUpload("not a kind of picture or video this server knows, by the ending of its name")
    return name


@dataclass(frozen=True, slots=True)
class Pass:
    """What a code lets a phone do: add photos, to any album or only to this one."""

    until: float
    album: str | None = None


class Codes:
    """What the QR code carries: lets a phone add photos for a while, and nothing else. In memory only."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock, self._lock = clock, threading.Lock()
        self._passes: dict[str, Pass] = {}

    def new(self, album: str | None = None) -> str:
        with self._lock:
            now = self._clock()
            self._passes = {c: p for c, p in self._passes.items() if p.until > now}
            code = secrets.token_urlsafe(12)
            self._passes[code] = Pass(now + (ALBUM_CODE_SECONDS if album else CODE_SECONDS), album)
            return code

    def get(self, code: str) -> Pass | None:
        """None: never given out, or too old."""
        with self._lock:
            p = self._passes.get(code)
            return p if p and p.until > self._clock() else None


class Uploads:
    def __init__(self, config: Config, catalog: Catalog) -> None:
        self._config, self._catalog = config, catalog
        self._lock = threading.RLock()
        self._sums: dict[str, tuple[int, int, str]] | None = None  # "album/name" -> (size, mtime_ns, sha256)

    @property
    def root(self) -> Path:
        return self._config.uploads_dir

    def clean(self) -> None:
        """At the start: what was being sent when the server stopped."""
        shutil.rmtree(self.root / _TMP, ignore_errors=True)

    # ---- albums ----

    def albums(self) -> list[str]:
        """Every album, also the library's, and new ones without photos."""
        own = set()
        with contextlib.suppress(FileNotFoundError):
            own = {e.name for e in os.scandir(self.root) if e.is_dir() and not e.name.startswith(".")}
        return sorted(own | set(self._catalog.albums()), key=str.lower)

    def album(self, name: str) -> str:
        """The album of this name, whatever its upper and lower case."""
        albums = self.albums()
        if name in albums:  # also one of the library's whose name could not be given here
            return name
        name = album_name(name)
        for a in albums:
            if a.casefold() == name.casefold():
                return a
        raise NoSuchAlbum(name)

    def create(self, name: str) -> tuple[str, bool]:
        """(its name, whether it is new)."""
        with self._lock:
            try:
                return self.album(name), False
            except NoSuchAlbum:
                name = album_name(name)
                (self.root / name).mkdir(parents=True)
                log.info("a new album: %s", name)
                return name, True

    # ---- photos ----

    def room_for(self, size: int) -> None:
        if size > self._config.limits.max_upload_bytes:
            raise BadUpload(f"too big: the limit is {self._config.limits.max_upload_bytes // 1024**2} MB")
        self._config.data_dir.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self._config.data_dir).free < size + KEEP_FREE:
            raise NoRoom

    @contextlib.contextmanager
    def receiving(self, name: str) -> Iterator[Path]:
        """A place to write the file to until store() takes it; gone afterwards."""
        folder = self.root / _TMP / secrets.token_hex(8)
        folder.mkdir(parents=True)
        try:
            yield folder / name
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def store(self, album: str, sent: Path, sha256: str, *, replace: bool) -> Stored:
        """Checks the file and takes it over. With replace, it takes the place of one of the same name; without, it
        gets a name of its own."""
        try:
            info = self._catalog.probe(sent)
        except media.UnreadableError as e:
            raise BadUpload(f"cannot be read: {e}") from None
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("cannot look at an upload: %s", e)
            raise BadUpload("cannot be read") from None
        if why := self._catalog.check(info, self._config.limits):
            raise BadUpload(f"{why.reason}: {why.detail}")
        with self._lock:
            folder = self.root / album
            folder.mkdir(parents=True, exist_ok=True)
            dst, n = folder / sent.name, 2
            while dst.exists():
                if self._sum(album, dst.name) == sha256:
                    return Stored(self._source(album, dst.name), sha256, info, unchanged=True)
                if replace:
                    break
                dst, n = folder / f"{sent.stem} ({n}){sent.suffix}", n + 1
            os.replace(sent, dst)
            sf = self._source(album, dst.name)
            self._index()[f"{album}/{dst.name}"] = (sf.size, sf.mtime_ns, sha256)
            self._save_index()
        self._catalog.look_again()
        log.info("added %s/%s", album, dst.name)
        return Stored(sf, sha256, info)

    def photos(self, album: str | None = None) -> list[Stored]:
        out = []
        with self._lock:
            before = dict(self._index())
            for sf in library.scan_uploads(self.root):
                if album is None or sf.album == album:
                    out.append(Stored(sf, self._sum(sf.album, sf.rel.rsplit("/", 1)[-1])))
            if self._sums != before:
                self._save_index()
        return out

    def delete(self, album: str, name: str) -> bool:
        """Only what was sent here; never a file of the library."""
        with self._lock:
            path = self.root / album / name
            if not path.is_file():
                return False
            path.unlink()
            self._index().pop(f"{album}/{name}", None)
            self._save_index()
        self._catalog.look_again()
        log.info("deleted %s/%s", album, name)
        return True

    def _source(self, album: str, name: str) -> SourceFile:
        st = (self.root / album / name).stat()
        return SourceFile(f"{UPLOADED}{album}/{name}", album, st.st_size, st.st_mtime_ns)

    # ---- checksums, so that a program can see what is here already ----

    def _index(self) -> dict[str, tuple[int, int, str]]:
        if self._sums is None:
            self._sums = {}
            try:
                data = json.loads((self.root / _INDEX).read_text(encoding="utf-8"))
                self._sums = {k: (int(a), int(b), str(c)) for k, (a, b, c) in data.items()}
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError, AttributeError) as e:
                log.warning("making the checksums again: %s", e)
        return self._sums

    def _save_index(self) -> None:
        tmp = self.root / (_INDEX + ".tmp")
        try:
            tmp.write_text(json.dumps(self._index(), ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.root / _INDEX)
        except OSError as e:  # only slower next time
            log.warning("cannot save the checksums: %s", e)

    def _sum(self, album: str, name: str) -> str:
        path, key = self.root / album / name, f"{album}/{name}"
        st = path.stat()
        known = self._index().get(key)
        if known is None or known[:2] != (st.st_size, st.st_mtime_ns):
            with path.open("rb") as f:
                known = (st.st_size, st.st_mtime_ns, hashlib.file_digest(f, "sha256").hexdigest())
            self._index()[key] = known
        return known[2]
