"""What the frame plays: the cycle over ready files in switched-on albums, the settings people change in the web UI,
and the JSON the frame and the web UI read (docs/frame-contract.md, docs/web-api.md).

State that must survive a restart (album switches, settings, the cycle) is saved to state.json.
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__, offline
from .catalog import Catalog, Entry, Status, can_live
from .config import Config
from .cycle import Cycle, Now
from .features import FEATURES, USUAL_SIZE, DeviceType, why_not
from .models import Kind, Orientation, Rendition, Shape, SourceFile
from .notifiers import NOTIFIERS, Notifier
from .notify import Note, Notes
from .occasions import Occasions

log = logging.getLogger(__name__)

STATE_FORMAT = 1
MIN_DISPLAY, MAX_DISPLAY = 10, 86_400
MIN_TRANSITION, MAX_TRANSITION = 0.0, 10.0
FRAME_AGENT_PORT = 2324  # eo1bian's own control page on the frame


def media_url(rel: str) -> str:
    return "/media/" + rel


@dataclass(frozen=True, slots=True)
class PagePhoto:
    """A picture that can be on a morning page (daily/editions.py)."""

    key: str
    paths: tuple[Path, ...]  # the file itself, then what was made of it for frames, which has fewer pixels
    title: str


class UnknownAlbum(KeyError):
    pass


class Player:
    """One show: what a device plays, with its own cycle, album switches, timing and features (devices.py)."""

    def __init__(
        self,
        config: Config,
        catalog: Catalog,
        *,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        occasions: Occasions | None = None,
        orientation: Orientation = Orientation.PORTRAIT,
        kind: DeviceType | None = None,
        state_file: str | None = None,
    ) -> None:
        self.orientation = orientation
        portrait = orientation is Orientation.PORTRAIT
        self.kind = kind or (DeviceType.EO1 if portrait else DeviceType.LCD)
        self._state_file = state_file or ("state.json" if portrait else f"state-{orientation}.json")
        self.config, self.catalog, self._clock = config, catalog, clock
        self.occasions = occasions or Occasions(config, clock=clock)
        self._special: dict[str, Entry] = {}  # today's scenes, as entries the cycle can hold
        self._rng = rng or random.Random()
        self._lock = threading.RLock()
        self._albums: dict[str, bool] = {}  # only albums someone switched; new albums are on
        self.transition = config.default_transition_seconds
        self.night_on, self.night_from, self.night_to = (
            False,
            "23:00",
            "07:00",
        )  # screen off (android/); the EO1 has its own
        self.dashboard = ""  # an address the Android app shows beside the photos
        self.clock_on = self.weather_on = False  # over the art on the player page (overlay.py); the EO1 has neither
        self.videos_on = self.living_on = self.special_days_on = self.notifications_on = True
        self.morning_page_on = False  # on e-ink (daily/editions.py)
        self.cycle = Cycle(config.default_display_seconds, now=clock, rng=self._rng)
        self._synced: tuple | None = None  # (catalog version, album switches version, occasions state) last synced
        self._albums_version = 0
        self._saved_now: str | None = None
        self._offline: tuple[tuple, list[Entry]] | None = None
        self._frame: tuple[str, float] | None = None  # (address, when) of the last frame poll; not saved
        self.notes = Notes(clock)  # not saved either: a restart forgets them
        self._note_shown: Note | None = None  # the notification the cycle is held for
        self._screen: tuple[int, int] | None = None  # as the frame last reported it (devices.py)

    # ---- state.json ----

    @property
    def _path(self) -> Path:
        return self.config.data_dir / self._state_file

    def load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("ignoring unreadable %s: %s", self._path, e)
            return
        if data.get("format") != STATE_FORMAT:
            return
        with self._lock:
            self._albums = {str(k): bool(v) for k, v in (data.get("albums") or {}).items()}
            s = data.get("settings") or {}
            self.transition = _clamp(
                float(s.get("transition_seconds", self.transition)), MIN_TRANSITION, MAX_TRANSITION
            )
            self.clock_on, self.weather_on = bool(s.get("clock", False)), bool(s.get("weather", False))
            self.night_on = bool(s.get("night", False))
            self.night_from = str(s.get("night_from", self.night_from))
            self.night_to = str(s.get("night_to", self.night_to))
            self.dashboard = str(s.get("dashboard", ""))
            self.videos_on, self.living_on = bool(s.get("videos", True)), bool(s.get("living", True))
            self.special_days_on = bool(s.get("special_days", True))
            self.notifications_on = bool(s.get("notifications", True))
            self.morning_page_on = bool(s.get("morning_page", False))
            try:
                self.cycle = Cycle.from_dict(data["cycle"], now=self._clock, rng=self._rng)
            except Exception as e:  # an old or damaged cycle: start a fresh one
                log.warning("starting a new cycle: %s", e)
            if "display_seconds" in s:
                self.cycle.display_seconds = _clamp(float(s["display_seconds"]), MIN_DISPLAY, MAX_DISPLAY)
            self._synced = None

    def save(self) -> None:
        with self._lock:
            data = {
                "format": STATE_FORMAT,
                "albums": self._albums,
                "settings": self._settings(),
                "cycle": self.cycle.to_dict(),
            }
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

    def _settings(self) -> dict[str, Any]:
        return {
            "display_seconds": self.cycle.display_seconds,
            "transition_seconds": self.transition,
            "clock": self.clock_on,
            "weather": self.weather_on,
            "night": self.night_on,
            "night_from": self.night_from,
            "night_to": self.night_to,
            "dashboard": self.dashboard,
            "videos": self.videos_on,
            "living": self.living_on,
            "special_days": self.special_days_on,
            "notifications": self.notifications_on,
            "morning_page": self.morning_page_on,
        }

    def _save_quietly(self) -> None:
        try:
            self.save()
        except OSError as e:
            log.error("cannot save the state: %s", e)

    def forget(self) -> None:
        """The device is gone: so is its state."""
        with self._lock:
            self._path.unlink(missing_ok=True)

    # ---- the device ----

    def become(self, kind: DeviceType, orientation: Orientation) -> None:
        """Another type or shape of device. What people switched on stays stored for when it can do it again."""
        with self._lock:
            if (kind, orientation) != (self.kind, self.orientation):
                self.kind, self.orientation = kind, orientation
                self._albums_version += 1  # something else can play now
                self._synced = None
                if not self.has("notifications"):
                    self.notes.clear()
                    self._note_step(start=False)

    @property
    def size(self) -> tuple[int, int] | None:
        """The screen's width and height: as reported, else the type's usual size. None: not known."""
        return self._screen or USUAL_SIZE.get(self.kind)

    def set_screen(self, size: tuple[int, int] | None) -> None:
        with self._lock:
            if size != self._screen:
                self._screen = size
                self._albums_version += 1  # files of another shape may play now
                self._synced = None

    def has(self, feature: str) -> bool:
        """Switched on, and this device can do it."""
        on = {
            "videos": self.videos_on,
            "living": self.living_on and self.videos_on,  # a living photo is a video
            "special_days": self.special_days_on,
            "notifications": self.notifications_on,
            "clock": self.clock_on,
            "weather": self.weather_on,
            "night": self.night_on,
            "dashboard": bool(self.dashboard),
            "morning_page": self.morning_page_on,
        }[feature]
        return on and why_not(self.kind, self.orientation, feature) is None

    def features(self) -> dict[str, bool]:
        return {f: self.has(f) for f in FEATURES}

    # ---- the cycle ----

    def _plays(self, e: Entry) -> bool:
        """Ready, the shape of this show's screen, and something the device can show."""
        r = e.rendition
        return e.status is Status.READY and r is not None and self._shows(r) and self._fits(e.source)

    def _fits(self, sf: SourceFile) -> bool:
        """A file sent for one shape of frame plays only on screens of that shape."""
        shape = self.catalog.label(sf.rel).shape if sf.uploaded else None
        return shape is None or shape.fits(self.size)

    def _shows(self, r: Rendition) -> bool:
        return r.orientation is self.orientation and (r.kind is not Kind.VIDEO or self.has("videos"))

    def would_play(self, kind: Kind, orientation: Orientation, album: str, shape: Shape | None = None) -> bool:
        """Whether a file like this can come up here (on its special day, if the album has one)."""
        return (
            orientation is self.orientation
            and (shape is None or shape.fits(self.size))
            and (kind is not Kind.VIDEO or self.has("videos"))
            and (self._enabled(album) or album in self.occasions.claimed_albums())
        )

    def _still(self, e: Entry) -> bool:
        """A living photo plays as the still it was made from."""
        return e.living is not None and not self.has("living")

    def _enabled(self, album: str) -> bool:
        return self._albums.get(album, True)

    def _sync(self) -> None:
        """Brings the cycle in line with what can play. Cheap when nothing changed."""
        stamp = (self.catalog.version, self._albums_version, self.occasions.state())
        if stamp == self._synced:
            return
        special = self._occasion_entries()
        self._special = {e.key: e for e in special}
        if special:  # an occasion's day: only its own
            self.cycle.sync(e.key for e in special)
        else:
            self.cycle.sync(e.key for e in self._everyday())
        self._synced = stamp

    def _everyday(self) -> list[Entry]:
        """What plays on ordinary days: ready files in switched-on albums, without the occasions' albums."""
        claimed = self.occasions.claimed_albums()
        return [
            e
            for e in self.catalog.entries()
            if self._plays(e) and self._enabled(e.source.album) and e.source.album not in claimed
        ]

    def _occasion_entries(self) -> list[Entry]:
        """What today's occasions show (their scenes and albums), ready ones only. Empty: an ordinary day."""
        out: list[Entry] = []
        today = self._today()
        albums = {o.album for o, _ in today if o.album}
        for o, day in today:
            r = self.occasions.scene_for(o, day)
            if r is not None and r.poster and self.kind is DeviceType.EINK:  # the scene standing still
                r = Rendition(Kind.PICTURE, r.poster, 0, orientation=r.orientation)
            if r is not None and self._shows(r):
                # A scene is no source file, but the cycle and the frame only need an id, a title and a rendition.
                name = r.file.rsplit("/", 1)[-1].split(".", 1)[0]
                title = o.name.replace("/", "-").replace("_", " ")
                rel = f"~occasions/{name}/{title}.scene"  # the title is the file name without its ending
                out.append(Entry(SourceFile(rel, o.name, r.size, 0), Status.READY, r))
        if albums:
            out += [e for e in self.catalog.entries() if self._plays(e) and e.source.album in albums]
        return out

    def _today(self) -> list:
        return self.occasions.today() if self.has("special_days") else []

    def _entry(self, key: str) -> Entry | None:
        return self._special.get(key) or self.catalog.get(key)

    def _now(self) -> tuple[Now, Entry] | None:
        """The current item and its entry. Call with the lock held."""
        self._sync()
        for _ in range(3):  # the entry can vanish between sync and lookup; sync again then
            now = self.cycle.current()
            if now is None:
                return None
            entry = self._entry(now.id)
            if entry is not None and entry.status is Status.READY:
                if now.id != self._saved_now:  # save when the item changes, so a restart resumes it
                    self._saved_now = now.id
                    self._save_quietly()
                return now, entry
            self._synced = None
            self._sync()
        return None

    def next(self) -> None:
        with self._lock:
            if self._dismiss_note():
                return
            self._sync()
            self.cycle.next()
            self._save_quietly()

    def prev(self) -> None:
        with self._lock:
            if self._dismiss_note():
                return
            self._sync()
            self.cycle.prev()
            self._save_quietly()

    # ---- notifications ----

    def _note_step(self, *, start: bool) -> Note | None:
        """The notification showing now (with start, the next waiting one starts if none shows); holds the cycle
        while one shows, so the art comes back with the time it had left. Call with the lock held."""
        note = self.notes.showing(start=start)
        shown = self._note_shown
        if shown is not None and (note is None or note.shown_at != shown.shown_at):
            end = shown.ends_at if note is None or shown.ends_at is None else min(shown.ends_at, self._clock())
            self.cycle.release(at=end)  # at its real end, also when that is noticed later
        if note is not None and not self.cycle.held:
            self.cycle.hold(at=note.shown_at)
        self._note_shown = note
        return note

    def _dismiss_note(self) -> bool:
        if self.notes.dismiss() is None:
            return False
        self._note_step(start=False)
        return True

    def note_changed(self) -> None:
        """After a post or a clear: the cycle follows at once (a cleared notification gives the art back)."""
        with self._lock:
            self._note_step(start=False)

    def _with_note(self, state: dict[str, Any], note: Note) -> dict[str, Any]:
        """The state while a notification shows, as this type of device shows it. Call with the lock held."""
        notifier = NOTIFIERS[self.kind]
        left = max(0, int(((note.ends_at or 0) - self._clock()) * 1000))
        rel = f"note/{note.look}.jpg"
        new = notifier.state(state, note, left, media_url(rel))
        if (new["item"] or {}).get("url") == media_url(rel):
            self._make_note_picture(notifier, note, self.config.cache_dir / rel)
        return new

    def _make_note_picture(self, notifier: Notifier, note: Note, path: Path) -> None:
        """Once per text and picture."""
        if path.is_file():
            return
        cur = self._now()
        art = None
        if cur and (r := cur[1].shown):
            art = self.config.cache_dir / (r.poster if r.kind is Kind.VIDEO and r.poster else r.file)
        data = notifier.picture(note, art, self.orientation)
        path.parent.mkdir(parents=True, exist_ok=True)
        for old in path.parent.glob("*.jpg"):  # earlier ones: the frame has long fetched them
            if self._clock() - old.stat().st_mtime > 600:
                old.unlink(missing_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    # ---- settings ----

    def set_album(self, name: str, enabled: bool) -> None:
        with self._lock:
            if name not in self.catalog.albums():
                raise UnknownAlbum(name)
            if self._enabled(name) == enabled:
                return
            self._albums[name] = enabled
            self._albums_version += 1
            self._save_quietly()

    def set_settings(
        self,
        display_seconds: float | None = None,
        transition_seconds: float | None = None,
        clock: bool | None = None,
        weather: bool | None = None,
        night: bool | None = None,
        night_from: str | None = None,
        night_to: str | None = None,
        dashboard: str | None = None,
        videos: bool | None = None,
        living: bool | None = None,
        special_days: bool | None = None,
        notifications: bool | None = None,
        morning_page: bool | None = None,
    ) -> None:
        with self._lock:
            if display_seconds is not None:
                self.cycle.display_seconds = _clamp(display_seconds, MIN_DISPLAY, MAX_DISPLAY)
            if transition_seconds is not None:
                self.transition = _clamp(transition_seconds, MIN_TRANSITION, MAX_TRANSITION)
            if clock is not None:
                self.clock_on = clock
            if weather is not None:
                self.weather_on = weather
            if night is not None:
                self.night_on = night
            if night_from is not None:
                self.night_from = night_from
            if night_to is not None:
                self.night_to = night_to
            if dashboard is not None:
                self.dashboard = dashboard
            if videos is not None:
                self.videos_on = videos
            if living is not None:
                self.living_on = living
            if special_days is not None:
                self.special_days_on = special_days
            if notifications is not None:
                self.notifications_on = notifications
                if not notifications:
                    self.notes.clear()
                    self._note_step(start=False)
            if morning_page is not None:
                self.morning_page_on = morning_page
            if videos is not None or special_days is not None:
                self._albums_version += 1  # something else can play now
            self._save_quietly()

    # ---- a frame that sleeps between pictures (bloomin8.py) ----

    def for_sleeper(self, early: float) -> tuple[Entry, float] | None:
        """What such a frame shows now, and for how many seconds. It wakes for the next picture, so when the current one
        has less than `early` seconds left, the next one starts now."""
        with self._lock:
            cur = self._now()
            if cur and cur[0].remaining < early:
                self.cycle.next()
                cur = self._now()
            return (cur[1], cur[0].remaining) if cur else None

    def for_sleeper_at(self, at: float, early: float) -> Entry | None:
        """What for_sleeper() will most likely answer then, so that it can be made before. Changes nothing."""
        with self._lock:
            cur = self._now()
            if cur is None or cur[0].remaining - (at - self._clock()) >= early:
                return cur[1] if cur else None
            entry = self._entry(self.cycle.peek_next() or "")
            return entry if entry is not None and entry.status is Status.READY else None

    def page_photos(self) -> list[PagePhoto]:
        """What a morning page can have as its picture: the pictures in switched-on albums, of either shape, since the
        page has room of its own for one. On a special day with an album: that album's."""
        with self._lock:
            claimed = self.occasions.claimed_albums()
            todays = {o.album for o, _ in self._today() if o.album}
            found: list[Entry] = []
            for e in self.catalog.entries():
                r, album = e.rendition, e.source.album
                if e.status is not Status.READY or r is None or r.kind is not Kind.PICTURE:
                    continue
                if album in todays or (self._enabled(album) and album not in claimed):
                    found.append(e)
            special = [e for e in found if e.source.album in todays]
        return [
            PagePhoto(
                e.key,
                tuple(p for p in (self.catalog.original(e), self.config.cache_dir / e.rendition.file) if p),
                self.catalog.title(e.source),
            )
            for e in special or found
            if e.rendition
        ]

    # ---- what the frame reads ----

    def saw_frame(self, address: str) -> None:
        self._frame = (address, self._clock())

    def frame_seen(self) -> str | None:
        """The frame's address, if it polled lately (a sleeping frame does not poll)."""
        f = self._frame
        return f[0] if f and self._clock() - f[1] < 3 * self.config.poll_ms / 1000 + 30 else None

    def frame_last_seen(self) -> tuple[str, float] | None:
        return self._frame

    def frame_state(self, *, watching: bool = False, done: str | None = None) -> dict[str, Any]:
        """GET /api/frame/state. watching: whoever asks cannot show a notification now (a page that only follows the
        EO1, or is behind the dashboard), so none starts. done: the notification people closed on the frame."""
        with self._lock:
            note = self._note_step(start=False)
            if done and note is not None and note.look == done:
                self._dismiss_note()
            note = self._note_step(start=not watching)  # the frame asks: its screen is on
            cur = self._now()
            nxt = self._entry(self.cycle.peek_next() or "") if cur else None
            state: dict[str, Any] = {
                "item": self._item(cur[1]) if cur else None,
                "transition": self.transition,
                "poll_ms": self.config.poll_ms,
                "blank": False,
            }
            if cur:
                state["remaining_ms"] = int(cur[0].remaining * 1000)
            if nxt is not None and nxt.status is Status.READY and cur and nxt.key != cur[1].key:
                state["next"] = self._item(nxt)
            return state if note is None else self._with_note(state, note)

    def _item(self, e: Entry) -> dict[str, Any]:
        return _frame_item(e, self.catalog.title(e.source), still=self._still(e))

    def _ui(self, e: Entry, now: Now | None = None) -> dict[str, Any]:
        return _ui_item(e, self.catalog.title(e.source), now, still=self._still(e))

    def playlist(self) -> dict[str, Any]:
        """GET /api/frame/playlist: the offline copy (pictures only, within the budget; see ADR 0001)."""
        with self._lock:
            chosen = self._offline_entries()
            duration = int(self.cycle.display_seconds)
            transition = self.transition
        items = []
        for e in chosen:
            item = _frame_item(e, self.catalog.title(e.source), still=True)
            item.update(duration=duration, size=e.rendition.size if e.rendition else 0)
            items.append(item)
        return {"items": items, "source": {"name": "chairframe-server", "shuffle": True}, "transition": transition}

    def _offline_entries(self) -> list[Entry]:
        claimed = self.occasions.claimed_albums()
        stamp = (self.catalog.version, self._albums_version, frozenset(claimed))
        if self._offline and self._offline[0] == stamp:
            return self._offline[1]
        pictures = {e.key: e for e in self._everyday() if e.rendition and e.rendition.kind is Kind.PICTURE}
        ids = offline.choose(((k, e.rendition.size) for k, e in pictures.items()), self.config.offline_budget_bytes)  # type: ignore[union-attr]
        chosen = [pictures[i] for i in ids]
        self._offline = (stamp, chosen)
        return chosen

    # ---- what the web UI reads ----

    def photos(self) -> dict[str, Any]:
        """GET /api/ui/photos: the portrait pictures, and which are living photos."""
        items = []
        for e in self.catalog.entries():
            if not can_live(e) or not e.rendition:
                continue
            on = self.catalog.is_living(e)
            state = "off" if not on else "ready" if e.living else "failed" if e.living_error else "waiting"
            items.append(
                {
                    "id": e.key,
                    "title": self.catalog.title(e.source),
                    "album": e.source.album,
                    "preview": media_url(e.rendition.file),
                    "on": on,
                    "state": state,
                    "detail": e.living_error if state == "failed" else None,
                }
            )
        items.sort(key=lambda i: (i["album"].lower(), i["title"].lower()))
        return {"available": self.catalog.living_available, "version": self.catalog.version, "photos": items}

    def status(self) -> dict[str, Any]:
        """GET /api/ui/status (docs/web-api.md)."""
        with self._lock:
            note = self._note_step(start=False)
            notes_waiting = len(self.notes.waiting())
            cur = self._now()
            nxt = self._entry(self.cycle.peek_next() or "") if cur else None
            offline_entries = self._offline_entries()
            albums_on = dict(self._albums)
            showing = [o.name for o, _ in self._today()]
            owners = self.occasions.album_owners()
            settings = self._settings()
        entries = self.catalog.entries()
        counts: dict[str, dict[str, int]] = {name: {s.value: 0 for s in Status} for name in self.catalog.albums()}
        rejected = []
        for e in entries:
            count = counts.setdefault(e.source.album, {s.value: 0 for s in Status})
            if e.status is not Status.READY or self._plays(e):  # ready: the ones this show can play
                count[e.status.value] += 1
            if e.status is Status.REJECTED and e.rejection:
                rejected.append(
                    {
                        "path": e.source.path,
                        "album": e.source.album,
                        "reason": e.rejection.reason.value,
                        "detail": e.rejection.detail,
                    }
                )
        rejected.sort(key=lambda r: r["path"])
        work, waiting = self.catalog.work()
        return {
            "orientation": self.orientation.value,
            "now": self._ui(cur[1], cur[0]) if cur else None,
            "next": self._ui(nxt) if nxt is not None and nxt.status is Status.READY else None,
            "albums": [
                {"name": name, "enabled": albums_on.get(name, True), "occasion": owners.get(name), **c}
                for name, c in sorted(counts.items())
            ],
            "occasions": {"showing": showing, "special_day": bool(self._special)},
            "rejected": rejected,
            "work": {
                "current": {"path": work[0], "started_at": work[1]} if work else None,
                "waiting": waiting,
            },
            "settings": settings,
            "offline": {
                "items": len(offline_entries),
                "bytes": sum(e.rendition.size for e in offline_entries if e.rendition),
                "budget_bytes": self.config.offline_budget_bytes,
            },
            "scan": {"last_at": self.catalog.last_scan_at, "running": self.catalog.scanning},
            "frame": _frame_info(self._frame),
            "notification": {
                "showing": {
                    "title": note.title,
                    "message": note.message,
                    "picture": note.picture is not None,
                    "ends_at": note.ends_at,
                }
                if note
                else None,
                "waiting": notes_waiting,
            },
            "living": {"available": self.catalog.living_available},
            "library_version": self.catalog.version,  # when it changes, GET /api/ui/photos has something new
            "server_time": self._clock(),
            "version": __version__,
        }


def _frame_item(e: Entry, title: str, *, still: bool = False) -> dict[str, Any]:
    r = e.rendition if still else e.shown
    assert r is not None
    # a living photo has its own id, so a frame showing the still notices
    key = e.source.living_key if r is e.living else e.key
    item: dict[str, Any] = {"id": key, "title": title}
    if r.kind is Kind.VIDEO:
        item["type"] = "video"
        item["native"] = {"url": media_url(r.file)}
        if r.poster:
            item["poster"] = item["url"] = media_url(r.poster)
    else:
        item["type"] = "image"
        item["url"] = media_url(r.file)
    return item


def _ui_item(e: Entry, title: str, now: Now | None = None, *, still: bool = False) -> dict[str, Any]:
    r = e.rendition if still else e.shown
    assert r is not None
    d: dict[str, Any] = {
        "id": e.key,
        "title": title,
        "album": e.source.album,
        "kind": r.kind.value,
        "living": e.living is not None and not still,
        "preview": media_url(r.poster or r.file) if r.kind is Kind.VIDEO else media_url(r.file),
    }
    if now is not None:
        d.update(started_at=now.started_at, remaining_s=round(now.remaining, 1))
    return d


def _frame_info(seen: tuple[str, float] | None) -> dict[str, Any] | None:
    if seen is None:
        return None
    address, at = seen
    host = f"[{address}]" if ":" in address else address
    return {"address": address, "seen_at": at, "control_url": f"http://{host}:{FRAME_AGENT_PORT}/"}


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))
