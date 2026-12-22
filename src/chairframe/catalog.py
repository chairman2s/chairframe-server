"""The catalog: every source file in the library, whether it is waiting, ready or rejected, and the work that makes
renditions in the background.

Thread model: one scanner thread (rescans on a timer or on request, saves the catalog, cleans the cache) and
`max_jobs` worker threads (probe, check, render). Everything shared is guarded by one lock; the slow work (probe,
render) runs outside it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from . import library, living, media
from . import render as render_mod
from .config import Config
from .models import NO_LABEL, Kind, Label, MediaInfo, Orientation, Rejection, RejectReason, Rendition, SourceFile

log = logging.getLogger(__name__)

CATALOG_FORMAT = 1
CACHE_GRACE_SECONDS = 3600.0  # renditions of removed files stay this long: the frame may still be fetching one
SAVE_EVERY_SECONDS = 5.0
MAX_ATTEMPTS = 3  # "try again later" failures (file busy, tool timed out) before a file is rejected

# Pictures are quick to make and video renditions slow: make all pictures first, so a new album shows up fast.
_VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".gif"}


class Status(StrEnum):
    WAITING = "waiting"
    READY = "ready"
    REJECTED = "rejected"


@dataclass(slots=True)
class Entry:
    source: SourceFile
    status: Status = Status.WAITING
    rendition: Rendition | None = None
    rejection: Rejection | None = None
    living: Rendition | None = None  # its living photo, when that is switched on and made
    living_error: str | None = None  # why it could not be made

    @property
    def shown(self) -> Rendition | None:
        """What the frame plays; `rendition` stays the still (the offline copy needs it)."""
        return self.living or self.rendition

    @property
    def key(self) -> str:
        return self.source.key


def _priority(rel: str) -> int:
    return 1 if os.path.splitext(rel)[1].lower() in _VIDEO_EXT else 0


_LIVING = "living:"  # in the queue: make this key's living photo. After everything else.
_LIVING_PRIORITY = 2


class NotAPhoto(ValueError):
    """Only ready portrait pictures can be living photos (living.py draws them for a portrait screen)."""


def can_live(e: Entry) -> bool:
    r = e.rendition
    return (
        e.status is Status.READY and r is not None and r.kind is Kind.PICTURE and r.orientation is Orientation.PORTRAIT
    )


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.0f} MB"


class Catalog:
    def __init__(
        self,
        config: Config,
        *,
        probe: Callable[[Path], MediaInfo] = media.probe,
        check: Callable[..., Rejection | None] = media.check,
        render: Callable[..., Rendition] = render_mod.render,
        make_living: Callable[..., Rendition] = living.render_living,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self._make_living = make_living
        self._living_on: set[str] = set()  # library paths, so the choice outlives a changed file
        self.probe, self.check, self._render, self._clock = probe, check, render, clock
        self._lock = threading.RLock()
        self._entries: dict[str, Entry] = {}
        self._labels: dict[str, Label] = {}  # rel -> what the program that sent it said (uploads.py)
        self._albums: set[str] = set()
        self._queue: queue.PriorityQueue[tuple[int, int, str]] = queue.PriorityQueue()
        self._seq = 0
        self._queued: set[str] = set()  # keys in the queue or being processed
        self._failures: dict[str, int] = {}  # key -> "try again later" failures so far
        self._removed_at: dict[str, float] = {}
        self._work: tuple[str, float] | None = None
        self._dirty = False
        self.version = 0  # bumps whenever what can play (or what the UI shows about it) changes
        self.last_scan_at: float | None = None
        self._scan_lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._scan_requested = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # ---- reading (all return snapshots; safe to use without the lock) ----

    def get(self, key: str) -> Entry | None:
        with self._lock:
            return self._entries.get(key)

    def entries(self) -> list[Entry]:
        with self._lock:
            return list(self._entries.values())

    def label(self, rel: str) -> Label:
        return self._labels.get(rel, NO_LABEL)

    def title(self, sf: SourceFile) -> str:
        """What people see a file called: the title it was sent with, else its name."""
        return self.label(sf.rel).title or sf.title

    def set_labels(self, labels: dict[str, Label]) -> None:
        """Every uploaded file's label at once, keyed by rel."""
        labels = {k: v for k, v in labels.items() if v != NO_LABEL}
        with self._lock:
            if labels != self._labels:
                self._labels = labels
                self.version += 1

    def albums(self) -> list[str]:
        with self._lock:
            return sorted(self._albums)

    def work(self) -> tuple[tuple[str, float] | None, int]:
        """(what is being made now as (path, started_at) or None, how many are waiting)."""
        with self._lock:
            waiting = sum(1 for e in self._entries.values() if e.status is Status.WAITING)
            waiting += sum(1 for k in self._queued if k.startswith(_LIVING))
            if self._work:
                waiting -= 1
            return self._work, max(0, waiting)

    @property
    def scanning(self) -> bool:
        return self._scan_lock.locked()

    # ---- persistence ----

    @property
    def _path(self) -> Path:
        return self.config.data_dir / "catalog.json"

    def load(self) -> None:
        """Ready and rejected files from the last run, so they play at once and nothing is made twice. The first
        scan then drops whatever is gone from the library."""
        _remove_temp_files(self.config.cache_dir)
        self._load_living()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("ignoring unreadable %s: %s", self._path, e)
            return
        if data.get("format") != CATALOG_FORMAT:
            return
        cache = self.config.cache_dir
        with self._lock:
            for d in data.get("entries", []):
                try:
                    e = _entry_from_dict(d)
                except (KeyError, TypeError, ValueError):
                    continue
                if e.status is Status.READY:
                    r = e.rendition
                    if not r or not (cache / r.file).is_file() or (r.poster and not (cache / r.poster).is_file()):
                        continue  # its rendition is gone: make it again
                    if Path(r.file).name.split(".", 1)[0] != e.key:
                        continue  # made by an older recipe (RECIPE_VERSION): make it again
                self._entries[e.key] = e
                self._albums.add(e.source.album)
                self._follow_living(e)
            self.version += 1
        log.info("catalog: %d files from the last run", len(self._entries))

    def save(self) -> None:
        with self._save_lock:
            with self._lock:
                data = {
                    "format": CATALOG_FORMAT,
                    "entries": [_entry_to_dict(e) for e in self._entries.values() if e.status is not Status.WAITING],
                }
                self._dirty = False
            try:
                self.config.data_dir.mkdir(parents=True, exist_ok=True)
                tmp = self._path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, self._path)
            except BaseException:
                self._dirty = True  # try again at the next save
                raise

    # ---- scanning ----

    def request_rescan(self) -> bool:
        """Asks the scanner thread for a scan now. False when one is already running."""
        if self.scanning:
            return False
        self._scan_requested.set()
        return True

    def rescan(self) -> bool:
        """Scans the library and brings the catalog in line with it. False when a scan was already running."""
        if not self._scan_lock.acquire(blocking=False):
            return False
        try:
            started = self._clock()
            found, sent = library.scan(self.config.photos_dir), library.scan_uploads(self.config.uploads_dir)
            missing = not found and not self.config.photos_dir.is_dir()
            with self._lock:
                had = any(not e.source.uploaded for e in self._entries.values())
            keep = missing or not found.complete or (not found and had)
            if missing:
                log.error("the library %s is missing: keeping what it had", self.config.photos_dir)
            elif keep:
                log.warning(
                    "the library %s %s: adding new files, removing none",
                    self.config.photos_dir,
                    "is empty (an unmounted share?)" if not found else "could not be read completely",
                )
            self._apply_scan([*found, *sent], keep_library=keep, keep_uploads=not sent.complete)
            if missing:
                return True
            self.last_scan_at = self._clock()
            self._clean_cache()
            log.info(
                "scan: %d files in %d albums (%.1f s)",
                len(found) + len(sent),
                len(self._albums),
                self.last_scan_at - started,
            )
            return True
        finally:
            self._scan_lock.release()

    def _source_path(self, sf: SourceFile) -> Path:
        return self.config.uploads_dir / sf.path if sf.uploaded else self.config.photos_dir / sf.rel

    def original(self, e: Entry) -> Path | None:
        """The file itself, at its full size. None: a special day's scene, which has none."""
        return self._source_path(e.source) if self.get(e.key) is e else None

    def look_again(self) -> None:
        """The scanner looks at once, or right after the scan it is doing."""
        self._scan_requested.set()

    def _apply_scan(self, found: list[SourceFile], *, keep_library: bool = False, keep_uploads: bool = False) -> None:
        with self._lock:
            seen = {sf.key: sf for sf in found}
            gone = [
                k
                for k, e in self._entries.items()
                if k not in seen and not (keep_uploads if e.source.uploaded else keep_library)
            ]
            for k in gone:
                del self._entries[k]
            added = 0
            for key, sf in seen.items():
                e = self._entries.get(key)
                if e is None:
                    self._entries[key] = Entry(sf)
                    if key not in self._queued:  # removed and back while its old turn is still queued
                        self._enqueue(sf)
                    added += 1
                elif e.status is Status.WAITING and key not in self._queued:
                    self._enqueue(sf)  # failed with a "try again later" error: try again now
                else:
                    self._follow_living(e)
            for k in [k for k in self._failures if k not in seen]:
                del self._failures[k]
            self._albums = {e.source.album for e in self._entries.values()}
            if gone or added:
                self.version += 1
                self._dirty = True

    def _enqueue(self, sf: SourceFile) -> None:
        self._seq += 1
        self._queued.add(sf.key)
        self._queue.put((_priority(sf.rel), self._seq, sf.key))

    def _clean_cache(self) -> None:
        """Deletes renditions no file in the catalog uses any more, once they have been unused for a while."""
        now = self._clock()
        with self._lock:
            live = set(self._entries)
            live |= {e.source.living_key for e in self._entries.values() if e.source.rel in self._living_on}
        on_disk: set[str] = set()
        for sub in ("img", "vid"):
            folder = self.config.cache_dir / sub
            try:
                names = os.listdir(folder)
            except FileNotFoundError:
                continue
            for name in names:
                if name.startswith("."):  # a render in progress (render._temp)
                    continue
                key = name.split(".", 1)[0]
                on_disk.add(key)
                if key in live:
                    self._removed_at.pop(key, None)
                    continue
                since = self._removed_at.setdefault(key, now)
                if now - since >= CACHE_GRACE_SECONDS:
                    try:
                        os.unlink(folder / name)
                    except OSError as e:
                        log.warning("cannot delete %s: %s", folder / name, e)
        for key in [k for k in self._removed_at if k not in on_disk]:
            del self._removed_at[key]

    # ---- living photos (living.py) ----

    @property
    def living_available(self) -> bool:
        return living.available(self.config.depth_model)

    def is_living(self, e: Entry) -> bool:
        with self._lock:
            return e.source.rel in self._living_on

    def set_living(self, key: str, on: bool) -> None:
        """Switches a photo's living version on (it is made in the background) or off. KeyError, NotAPhoto."""
        with self._lock:
            e = self._entries[key]
            if on and not can_live(e):
                raise NotAPhoto(e.source.rel)
            before = set(self._living_on)
            (self._living_on.add if on else self._living_on.discard)(e.source.rel)
            try:
                self._save_living()
            except OSError:
                self._living_on = before
                raise
            e.living_error = None
            self._follow_living(e)
            self.version += 1

    @property
    def _living_path(self) -> Path:
        return self.config.data_dir / "living.json"

    def _load_living(self) -> None:
        try:
            self._living_on = {str(x) for x in json.loads(self._living_path.read_text(encoding="utf-8"))["on"]}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("ignoring unreadable %s: %s", self._living_path, e)

    def _save_living(self) -> None:
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._living_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"on": sorted(self._living_on)}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._living_path)

    def _follow_living(self, e: Entry) -> None:
        """Brings an entry in line with its switch: uses the living photo, queues it, or drops it. Call with the
        lock held."""
        if not (e.source.rel in self._living_on and can_live(e) and self.living_available):
            e.living = None
            return
        if e.living or e.living_error:
            return
        k = e.source.living_key
        video, poster = f"vid/{k}.mp4", f"img/{k}.poster.jpg"
        cache = self.config.cache_dir
        if (cache / video).is_file() and (cache / poster).is_file():
            e.living = Rendition(Kind.VIDEO, video, (cache / video).stat().st_size, poster)
            self.version += 1
        elif _LIVING + e.key not in self._queued:
            self._seq += 1
            self._queued.add(_LIVING + e.key)
            self._queue.put((_LIVING_PRIORITY, self._seq, _LIVING + e.key))

    def _process_living(self, queued: str) -> None:
        key = queued.removeprefix(_LIVING)

        def unwanted() -> bool:
            with self._lock:
                e = self._entries.get(key)
                return self._stop.is_set() or e is None or e.source.rel not in self._living_on

        with self._lock:
            e = self._entries.get(key)
            if e is None or unwanted():
                self._queued.discard(queued)
                return
            sf = e.source
            self._work = (sf.rel, self._clock())
        error: str | None = None
        try:
            made = self._make_living(
                self._source_path(sf),
                self.config.depth_model,
                self.config.cache_dir,
                sf.living_key,
                self.config.nice,
                unwanted,
            )
            if made.size > self.config.limits.max_video_bytes:
                self._delete_rendition(made)
                error = f"{_mb(made.size)} as a video, the limit is {_mb(self.config.limits.max_video_bytes)}"
        except living.Stopped:
            pass
        except (OSError, render_mod.RenderError, subprocess.TimeoutExpired) as err:
            error = str(err)
        except Exception as err:
            log.exception("unexpected error with the living photo of %s", sf.rel)
            error = f"unexpected error: {err}"
        with self._lock:
            self._work = None
            self._queued.discard(queued)
            current = self._entries.get(key)
            if current is None:
                return
            if error is not None:
                current.living_error = self._for_people(error)
                log.warning("no living photo of %s: %s", sf.rel, current.living_error)
            elif not self._stop.is_set():
                self._follow_living(current)  # uses it, or queues it again if it was switched off and on meanwhile
            self.version += 1

    # ---- making renditions ----

    def process(self, key: str) -> None:
        """Probes, checks and renders one waiting file (or its living photo). Runs in a worker thread (or
        directly, in tests)."""
        if key.startswith(_LIVING):
            self._process_living(key)
            return
        with self._lock:
            e = self._entries.get(key)
            if e is None or e.status is not Status.WAITING:
                self._queued.discard(key)
                return
            sf = e.source
            self._work = (sf.rel, self._clock())
        rendition: Rendition | None = None
        rejection: Rejection | None = None
        src = self._source_path(sf)
        limits = self.config.limits
        try:
            info = self.probe(src)
            rejection = self.check(info, limits)
            if rejection is None:
                rendition = self._render(src, info, self.config.cache_dir, key, self.config.nice)
                if rendition.kind is Kind.VIDEO and rendition.size > limits.max_video_bytes:
                    self._delete_rendition(rendition)
                    rejection = Rejection(
                        RejectReason.TOO_LONG,
                        f"{_mb(rendition.size)} once converted, the limit is {_mb(limits.max_video_bytes)}",
                    )
                    rendition = None
        except media.UnreadableError as err:
            rejection = Rejection(RejectReason.UNREADABLE, str(err) or "cannot be read")
        except render_mod.RenderError as err:
            rejection = Rejection(RejectReason.UNREADABLE, f"could not be converted: {err}")
        except (OSError, subprocess.TimeoutExpired) as err:
            # The file is being written, the volume hiccupped, a tool timed out or is missing: try again at the
            # next scan, and give up after a few attempts.
            with self._lock:
                self._work = None
                self._queued.discard(key)
                n = self._failures[key] = self._failures.get(key, 0) + 1
            if n < MAX_ATTEMPTS:
                log.warning("%s: %s (attempt %d of %d, trying again later)", sf.rel, err, n, MAX_ATTEMPTS)
                return
            rejection = Rejection(RejectReason.UNREADABLE, f"could not be read: {err}")
        except Exception as err:  # one bad file must never stop the others
            log.exception("unexpected error with %s", sf.rel)
            rejection = Rejection(RejectReason.UNREADABLE, f"unexpected error: {err}")
        with self._lock:
            self._work = None
            self._queued.discard(key)
            self._failures.pop(key, None)
            current = self._entries.get(key)
            if current is None:  # removed from the library meanwhile; the cache cleaner deletes the rendition
                return
            if rejection is not None:
                rejection = Rejection(rejection.reason, self._for_people(rejection.detail))
                current.status, current.rejection = Status.REJECTED, rejection
                log.info("rejected %s: %s, %s", sf.rel, rejection.reason, rejection.detail)
            else:
                current.rendition = rendition
                current.status = Status.READY
                self._follow_living(current)
            self.version += 1
            self._dirty = True

    def _for_people(self, detail: str) -> str:
        """Tool messages can carry the server's own paths: show paths relative to the library instead."""
        for root in (self.config.cache_dir, self.config.uploads_dir, self.config.photos_dir):
            detail = detail.replace(str(root) + os.sep, "").replace(str(root), "")
        return detail

    def _delete_rendition(self, r: Rendition) -> None:
        for rel in (r.file, r.poster):
            if rel:
                with contextlib.suppress(OSError):
                    os.unlink(self.config.cache_dir / rel)

    def run_pending(self) -> None:
        """Processes everything waiting, in this thread. For tests and one-off runs."""
        while True:
            try:
                _, _, key = self._queue.get_nowait()
            except queue.Empty:
                return
            self.process(key)

    # ---- threads ----

    def start(self) -> None:
        self._stop.clear()
        self._scan_requested.set()  # the first scan at once
        self._threads = [threading.Thread(target=self._scanner, name="scanner", daemon=True)]
        self._threads += [
            threading.Thread(target=self._worker, name=f"worker-{i}", daemon=True) for i in range(self.config.max_jobs)
        ]
        for t in self._threads:
            t.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._scan_requested.set()
        for t in self._threads:
            t.join(timeout)
        self._threads = []
        if self._dirty:
            self.save()

    def _scanner(self) -> None:
        next_scan = 0.0
        while not self._stop.is_set():
            if self._scan_requested.is_set() or time.monotonic() >= next_scan:
                self._scan_requested.clear()
                try:
                    self.rescan()
                except Exception:
                    log.exception("scan failed")
                next_scan = time.monotonic() + self.config.rescan_seconds
            if self._dirty:
                try:
                    self.save()
                except Exception as e:
                    log.error("cannot save the catalog: %s", e)
            self._scan_requested.wait(SAVE_EVERY_SECONDS)

    def _worker(self) -> None:
        # Lower this thread's priority; ffmpeg children inherit it. Linux sets niceness per thread.
        with contextlib.suppress(OSError, AttributeError):
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), self.config.nice)
        while not self._stop.is_set():
            try:
                _, _, key = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self.process(key)
            except Exception:
                log.exception("unexpected error with %s", key)
                with self._lock:
                    self._queued.discard(key)
                    self._work = None


def _remove_temp_files(cache: Path) -> None:
    """Half-made renditions from a run that stopped mid-render. Only at startup, when nothing renders."""
    for sub in ("img", "vid"):
        with contextlib.suppress(FileNotFoundError):
            for name in os.listdir(cache / sub):
                if name.startswith(".") and ".tmp." in name:
                    with contextlib.suppress(OSError):
                        os.unlink(cache / sub / name)


# ---- catalog.json ----


def _entry_to_dict(e: Entry) -> dict:
    d: dict = {
        "rel": e.source.rel,
        "album": e.source.album,
        "size": e.source.size,
        "mtime_ns": e.source.mtime_ns,
        "status": e.status.value,
    }
    if e.rendition:
        r = e.rendition
        d["rendition"] = {
            "kind": r.kind.value,
            "file": r.file,
            "size": r.size,
            "poster": r.poster,
            "orientation": r.orientation.value,
        }
    if e.rejection:
        d["rejection"] = {"reason": e.rejection.reason.value, "detail": e.rejection.detail}
    return d


def _entry_from_dict(d: dict) -> Entry:
    sf = SourceFile(rel=d["rel"], album=d["album"], size=int(d["size"]), mtime_ns=int(d["mtime_ns"]))
    e = Entry(sf, Status(d["status"]))
    if r := d.get("rendition"):
        shape = Orientation(r.get("orientation", "portrait"))  # older catalogs only had portrait ones
        e.rendition = Rendition(Kind(r["kind"]), r["file"], int(r["size"]), r.get("poster"), shape)
    if j := d.get("rejection"):
        # An older catalog's "not portrait" is a ValueError here: load() skips it, and the scan tries the file again.
        e.rejection = Rejection(RejectReason(j["reason"]), j["detail"])
    if e.status is Status.READY and e.rendition is None:
        raise ValueError("ready without a rendition")
    return e
