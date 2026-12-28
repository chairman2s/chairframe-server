"""The frames in the house. Each device has a show of its own (player.py): its albums, timing, shuffle and features.

Two devices are always there, so frames that do not say who they are keep working: the EO1, which gets every portrait
screen, and the first landscape frame, which gets every landscape one. A frame that sends `device=<id>` gets its own.
One the server has not seen is added as a new device and shows pictures at once.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .bloomin8 import DISPLAY_SECONDS, Link
from .catalog import Catalog
from .config import Config
from .daily.editions import Morning
from .features import FEATURES, TITLES, DeviceType, why_no_page, why_not
from .models import Orientation
from .occasions import Occasions
from .player import Player
from .trmnl import Pull

log = logging.getLogger(__name__)

FORMAT = 1
EO1, LANDSCAPE = "eo1", "landscape"  # the two that are always there
DEVICE_ID = r"^[a-z0-9][a-z0-9-]{0,39}$"
APP = "app-"  # how the Android app's own ids start (android/)
MAX_DEVICES = 40  # anything on the network can ask, and each one new is remembered
MAX_NEW = 12  # that came by themselves, until people have looked at them: any web page open at home can ask, too
MAX_SCREEN = 16_384  # pixels on a side; more makes no sense
MAX_NAME = 60


class UnknownDevice(KeyError):
    pass


class BadDevice(ValueError):
    """For people: why it cannot be done."""


@dataclass(frozen=True, slots=True)
class Page:
    """A web page a frame shows instead of its pictures, because Home Assistant said so: the printer while it prints."""

    id: str  # a new one each time it starts, so a frame knows which one people closed on it
    url: str
    tag: str = ""
    until: float | None = None  # None: until it is cleared


@dataclass(slots=True)
class Device:
    id: str
    name: str
    player: Player  # has the type and the orientation
    key: str = ""  # what the frame calls itself, when that is not the id: a frame that took over LANDSCAPE
    new: bool = False  # it came by itself and nobody has looked at it yet
    screen: str = ""  # "1280x800", as it last reported
    page: Page | None = None
    seen: tuple[str, float] | None = None  # (address, when); not saved
    bloomin8: Link | None = None  # a Bloomin8 frame that was connected (bloomin8.py)
    pull: Pull | None = None  # a screen that fetches its pictures (trmnl.py)
    morning: Morning = field(default_factory=Morning)  # what is on its morning page (daily/editions.py)

    @property
    def builtin(self) -> bool:
        return self.id in (EO1, LANDSCAPE)

    def cannot(self, feature: str) -> str | None:
        """Why this device cannot do it; None when it can."""
        why = why_not(self.player.kind, self.player.orientation, feature)
        if why is None and feature == "morning_page" and not (self.bloomin8 or self.pull):
            return why_no_page(self.screen)
        return why

    def has(self, feature: str) -> bool:
        """Switched on, and this device can do it."""
        return self.player.has(feature) and self.cannot(feature) is None


def size_of(scr: str | None) -> tuple[int, int] | None:
    """From a frame's "WIDTHxHEIGHT". None when it is missing or makes no sense."""
    m = re.fullmatch(r"(\d{1,5})x(\d{1,5})", scr or "")
    if not m or not all(1 <= int(n) <= MAX_SCREEN for n in m.groups()):
        return None
    return int(m[1]), int(m[2])


def orientation_of(scr: str | None) -> Orientation | None:
    size = size_of(scr)
    if size is None:
        return None
    return Orientation.LANDSCAPE if size[0] > size[1] else Orientation.PORTRAIT


class Devices:
    def __init__(
        self,
        config: Config,
        catalog: Catalog,
        occasions: Occasions,
        eo1: Player,
        landscape: Player,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config, self._catalog, self._occasions, self._clock = config, catalog, occasions, clock or time.time
        self._lock = threading.RLock()
        self._all: dict[str, Device] = {
            EO1: Device(EO1, "EO1", eo1),
            LANDSCAPE: Device(LANDSCAPE, "Landscape frame", landscape),
        }

    # ---- devices.json; each show has its own state file ----

    def load(self) -> None:
        path = self._config.data_dir / "devices.json"
        records: list[dict[str, Any]] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("format") == FORMAT:
                records = data["devices"]
        except FileNotFoundError:
            pass  # the first start with devices: the two that are always there, with the state they had
        except (OSError, ValueError, KeyError, AttributeError) as e:
            log.warning("ignoring unreadable %s: %s", path, e)
        with self._lock:
            for r in records:
                try:
                    self._restore(r)
                except (KeyError, ValueError, TypeError) as e:
                    log.warning("ignoring a device in %s: %r", path, e)
            for d in self._all.values():
                d.player.load()

    def _restore(self, r: dict[str, Any]) -> None:
        id_, kind, orientation = str(r["id"]), DeviceType(r["type"]), Orientation(r["orientation"])
        if not re.fullmatch(DEVICE_ID, id_):
            raise ValueError(id_)
        d = self._all.get(id_)
        if d is None:
            d = self._all[id_] = Device(id_, "", self._new_player(id_, kind, orientation))
        else:
            d.player.become(kind, orientation)
        d.name, d.key = str(r["name"])[:MAX_NAME], str(r.get("key", ""))
        d.new, d.screen = bool(r.get("new", False)), str(r.get("screen", ""))
        if pull := r.get("pull"):
            d.pull = Pull.from_dict(pull)
        self._fit(d)
        if m := r.get("morning"):
            try:
                d.morning = Morning.from_dict(m)
            except (KeyError, ValueError, TypeError) as e:
                log.warning("%s: its morning page starts from scratch: %r", d.name, e)
        if p := r.get("page"):
            d.page = Page(str(p["id"]), str(p["url"]), str(p["tag"]), None if p["until"] is None else float(p["until"]))
        if link := r.get("bloomin8"):
            d.bloomin8 = Link.from_dict(link)

    def _save(self) -> None:
        """Call with the lock held."""
        data = {
            "format": FORMAT,
            "devices": [
                {
                    "id": d.id,
                    "name": d.name,
                    "type": d.player.kind.value,
                    "orientation": d.player.orientation.value,
                    "key": d.key,
                    "new": d.new,
                    "screen": d.screen,
                    "page": asdict(d.page) if d.page else None,
                    "bloomin8": d.bloomin8.to_dict() if d.bloomin8 else None,
                    "pull": d.pull.to_dict() if d.pull else None,
                    "morning": d.morning.to_dict() if d.morning != Morning() else None,
                }
                for d in self._all.values()
            ],
        }
        path = self._config.data_dir / "devices.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            if any(d.morning.calendars for d in self._all.values()):
                tmp.chmod(0o600)  # their addresses are secrets
            os.replace(tmp, path)
        except OSError as e:
            log.error("cannot save the devices: %s", e)

    def save(self) -> None:
        with self._lock:
            self._save()
            players = [d.player for d in self._all.values()]
        for p in players:
            p.save()

    def _new_player(self, id_: str, kind: DeviceType, orientation: Orientation) -> Player:
        return Player(
            self._config,
            self._catalog,
            clock=self._clock,
            rng=random.Random(),
            occasions=self._occasions,
            orientation=orientation,
            kind=kind,
            state_file=f"state-device-{id_}.json",
        )

    # ---- which device ----

    def get(self, id_: str) -> Device:
        with self._lock:
            try:
                return self._all[id_]
            except KeyError:
                raise UnknownDevice(id_) from None

    def all(self) -> list[Device]:
        with self._lock:
            return list(self._all.values())

    def by_shape(self, orientation: Orientation) -> Device:
        return self.get(LANDSCAPE if orientation is Orientation.LANDSCAPE else EO1)

    def asking(self, key: str | None, scr: str | None, name: str = "", address: str | None = None) -> Device:
        """The device behind a frame's request. A frame the server does not know yet is added."""
        shape = orientation_of(scr)
        with self._lock:
            if key is None or not re.fullmatch(DEVICE_ID, key):
                d = self.by_shape(shape or Orientation.PORTRAIT)
            else:
                d = self._known(key) or self._arrived(key, shape or Orientation.LANDSCAPE, name)
                assert d is not None  # an LCD frame always gets one
                if shape is not None and d.screen != scr:
                    d.screen = str(scr)
                    d.player.set_screen(size_of(d.screen))
                    self._save()
                if address:
                    d.seen = (address, self._clock())
            return d

    def _known(self, key: str) -> Device | None:
        return next((d for d in self._all.values() if key in (d.id, d.key)), None)

    def _arrived(
        self, key: str, orientation: Orientation, name: str, kind: DeviceType = DeviceType.LCD
    ) -> Device | None:
        """A new device for this frame. An e-ink one that finds no room gets None: no other device suits it."""
        first = self._all[LANDSCAPE]
        if key.startswith(APP) and orientation is Orientation.LANDSCAPE and not first.key and kind is DeviceType.LCD:
            # The app used to be only "a landscape screen". Now it says who it is, and keeps its settings.
            first.key = key
            self._save()
            return first
        if len(self._all) >= MAX_DEVICES or self._strangers() >= MAX_NEW:
            log.warning("%d devices already, %d of them new: %s is not added", len(self._all), self._strangers(), key)
            return self.by_shape(orientation) if kind is DeviceType.LCD else None
        name = " ".join(name.split())[:MAX_NAME] or key
        log.info("a new device: %s (%s)", name, key)
        d = Device(key, name, self._new_player(key, kind, orientation), new=True)
        d.player.load()  # nothing, unless an older state file is there
        self._all[key] = d
        self._save()
        return d

    def _strangers(self) -> int:
        return sum(d.new for d in self._all.values())

    # ---- screens that fetch their pictures (trmnl.py) ----

    def known(self, key: str) -> Device | None:
        with self._lock:
            return self._known(key)

    def pulling(self, key: str, size: tuple[int, int], pull: Pull, name: str, address: str | None) -> Device:
        """The device behind this screen, which is added when it is new. `pull`: what it says about itself; what the
        server knows about it already is kept."""
        with self._lock:
            d = self._known(key)
            if d is None:
                shape = Orientation.LANDSCAPE if size[0] > size[1] else Orientation.PORTRAIT
                d = self._arrived(key, shape, name, DeviceType.EINK)
                if d is None:
                    if self._strangers() >= MAX_NEW:
                        raise BadDevice(f"{MAX_NEW} new devices wait on the Devices page: save or remove them first")
                    raise BadDevice(f"there are {MAX_DEVICES} devices already")
                if d.player.cycle.display_seconds == self._config.default_display_seconds:
                    d.player.set_settings(display_seconds=DISPLAY_SECONDS)
            elif d.player.kind is not DeviceType.EINK or d.bloomin8:
                raise BadDevice(f"{d.name} is another type of frame: give this one an id of its own")
            if d.pull is None:
                d.pull = pull
            else:
                p = d.pull
                p.kind, p.inks, p.grey8 = pull.kind, pull.inks, pull.grey8
                p.ppi, p.model, p.token = pull.ppi or p.ppi, pull.model or p.model, p.token or pull.token
                p.battery = p.battery if pull.battery is None else pull.battery
            d.screen = f"{size[0]}x{size[1]}"
            self._fit(d)
            if address:
                d.seen = (address, self._clock())
            self._save()
            return d

    @staticmethod
    def _fit(d: Device) -> None:
        """Tells the show how large the screen is. A pulling one says how its panel is made, not how it hangs."""
        size = size_of(d.screen)
        if size and d.pull and (size[0] > size[1]) != (d.player.orientation is Orientation.LANDSCAPE):
            size = size[::-1]
        d.player.set_screen(size)

    # ---- Bloomin8 frames (bloomin8.py) ----

    def with_token(self, token: str) -> Device | None:
        with self._lock:
            for d in self._all.values():
                if d.bloomin8 and secrets.compare_digest(d.bloomin8.token.encode(), token.encode()):
                    return d
        return None

    def connected(self, id_: str, link: Link, size: tuple[int, int]) -> None:
        """This device is that frame from now on, and no other device is."""
        with self._lock:
            d = self.get(id_)
            for other in self._all.values():
                if other is not d and other.bloomin8 and other.bloomin8.serial == link.serial:
                    other.bloomin8 = None
            d.bloomin8, d.new, d.pull = link, False, None
            d.screen = f"{size[0]}x{size[1]}"
            d.player.set_screen(size)
            self._save()

    def remember(self) -> None:
        """After a change in a Link."""
        with self._lock:
            self._save()

    # ---- what people change ----

    def add(self, name: str, kind: DeviceType, orientation: Orientation) -> Device:
        name = self._checked_name(name)
        with self._lock:
            if len(self._all) >= MAX_DEVICES:
                raise BadDevice(f"there are {MAX_DEVICES} devices already")
            plain = name.lower().translate(str.maketrans({"æ": "ae", "ø": "o", "å": "a"}))
            base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-") or "frame"
            id_, n = base, 2
            while self._known(id_):
                id_, n = f"{base}-{n}", n + 1
            d = self._all[id_] = Device(id_, name, self._new_player(id_, kind, orientation))
            self._save()
            return d

    def change(
        self,
        id_: str,
        name: str | None = None,
        kind: DeviceType | None = None,
        orientation: Orientation | None = None,
    ) -> None:
        with self._lock:
            d = self.get(id_)
            if id_ == EO1 and (kind not in (None, DeviceType.EO1) or orientation not in (None, Orientation.PORTRAIT)):
                raise BadDevice("the EO1 stays a portrait EO1")
            if id_ == LANDSCAPE and orientation not in (None, Orientation.LANDSCAPE):
                raise BadDevice("this one is for landscape screens that do not say who they are: add a device")
            if name is not None:
                d.name = self._checked_name(name)
            d.player.become(kind or d.player.kind, orientation or d.player.orientation)
            if d.pull:
                self._fit(d)
            d.new = False
            self._save()

    def remove(self, id_: str) -> None:
        with self._lock:
            d = self.get(id_)
            if d.builtin:
                raise BadDevice("this one is always there, for frames that do not say who they are")
            del self._all[id_]
            self._save()
            d.player.forget()

    def set_morning(self, id_: str, **new: Any) -> None:
        """Raises BadMorning."""
        with self._lock:
            d = self.get(id_)
            d.morning = d.morning.changed(**new)
            d.new = False
            self._save()

    # ---- a page instead of the pictures ----

    def show_page(self, id_: str, url: str, tag: str = "", seconds: float | None = None) -> Page:
        """Until it is cleared, or for `seconds`. Asking again with the same tag goes on with the one showing, so a
        frame where people closed it keeps it closed; once it was about to end, it is a new one."""
        with self._lock:
            d = self.get(id_)
            if why := why_not(d.player.kind, d.player.orientation, "dashboard"):
                raise BadDevice(why)
            old = self.page(d)
            goes_on = old is not None and old.tag == tag and (old.until is None or seconds is not None)
            until = None if seconds is None else self._clock() + seconds
            d.page = Page(old.id if old and goes_on else uuid.uuid4().hex[:12], url, tag, until)
            self._save()
            return d.page

    def clear_page(self, id_: str, tag: str | None = None) -> bool:
        """With a tag, only a page with that tag."""
        with self._lock:
            d = self.get(id_)
            if self.page(d) is None or (tag is not None and d.page and d.page.tag != tag):
                return False
            d.page = None
            self._save()
            return True

    def page(self, d: Device) -> Page | None:
        p = d.page
        if p is not None and p.until is not None and p.until <= self._clock():
            return None
        return p if why_not(d.player.kind, d.player.orientation, "dashboard") is None else None

    @staticmethod
    def _checked_name(name: str) -> str:
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME:
            raise BadDevice(f"a name of 1 to {MAX_NAME} characters")
        return name

    # ---- what the web UI reads ----

    def describe(self) -> dict[str, Any]:
        """GET /api/ui/devices (docs/web-api.md)."""
        with self._lock:
            devices = list(self._all.values())
        return {
            "devices": [self.view(d) for d in devices],
            "types": [{"id": t.value, "title": TITLES[t]} for t in DeviceType],
            "server_time": self._clock(),
        }

    def view(self, d: Device) -> dict[str, Any]:
        p = d.player
        seen = [s for s in (d.seen, p.frame_last_seen()) if s]
        last = max(seen, key=lambda s: s[1]) if seen else None
        page = self.page(d)
        return {
            "id": d.id,
            "name": d.name,
            "type": p.kind.value,
            "orientation": p.orientation.value,
            "new": d.new,
            "builtin": d.builtin,
            "screen": d.screen or None,
            "width": size[0] if (size := p.size) else None,
            "height": size[1] if size else None,
            "display": "eink" if p.kind is DeviceType.EINK else "colour",
            "address": last[0] if last else None,
            "seen_at": last[1] if last else None,
            "play": None if p.kind is DeviceType.EO1 or d.bloomin8 or d.pull else f"/play?device={d.id}",
            "bloomin8": d.bloomin8.view() if d.bloomin8 else None,
            "pull": d.pull.view() if d.pull else None,
            "page": {"url": page.url, "tag": page.tag, "until": page.until} if page else None,
            "add_photos": why_not(p.kind, p.orientation, "notifications") is None,  # can show the QR code
            "features": {f: d.has(f) for f in FEATURES},
            "cannot": {f: why for f in FEATURES if (why := d.cannot(f))},
        }
