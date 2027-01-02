"""The family calendar (docs/family.md, docs/family-more.md): the client, the polling, what its entities share, and the
event `chairframe_reminder`. Used only by an entry that the calendar has let in."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any
from urllib.parse import quote

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import TIMEOUT, Eo1Error, NotFound
from .const import DOMAIN, EVENT_REMINDER, SERVER_INTERVAL_S

_LOGGER = logging.getLogger(__name__)

COOKIE, ASK_COOKIE = "chairframe_family", "chairframe_ask"
MAX_DAYS = 62  # in one answer
MAX_WINDOWS = 60  # answers for one question: ten years
READ_ANYWAY_S = 60  # what the revision does not tell: a feed, the weather, a new day
LATE_S = 600  # after this a reminder is not told any more
RETRY_S = 1


class NotLetIn(Eo1Error):
    """The calendar does not know us, or not any more."""


class NotSetUp(Eo1Error):
    """There is no family calendar on this server yet."""


class FamilyApi:
    """`token`: the cookie the calendar gave when it let us in."""

    def __init__(self, hass: HomeAssistant, base: str, token: str = "") -> None:
        # A session of its own that keeps no cookies: we send the one we were given, and only there.
        self._session = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
        self.base, self.token = base.rstrip("/"), token
        self._client = f"ha-{uuid.uuid4().hex[:12]}"

    async def _call(self, method: str, path: str, json: Any = None, cookie: str = "") -> tuple[Any, dict[str, str]]:
        """The answer, and the cookies it came with."""
        cookie = cookie or (f"{COOKIE}={self.token}" if self.token else "")
        headers = {"Cookie": cookie} if cookie else {}
        url = f"{self.base}/api/family{path}"
        try:
            async with self._session.request(method, url, json=json, headers=headers, timeout=TIMEOUT) as r:
                if r.status == 401:
                    raise NotLetIn("the family calendar has not let Home Assistant in")
                if r.status >= 400:
                    try:
                        why = (await r.json()).get("detail")
                    except (aiohttp.ClientError, ValueError, AttributeError):
                        why = None
                    error = {404: NotFound, 409: NotSetUp if path == "/ask" else Eo1Error}.get(r.status, Eo1Error)
                    raise error(f"the family calendar: {why or r.status}")
                return await r.json(), {k: v.value for k, v in r.cookies.items()}
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise Eo1Error(f"cannot reach the family calendar at {self.base}: {e or type(e).__name__}") from e

    async def set_up(self) -> bool:
        return bool((await self._call("GET", "/hello"))[0].get("set_up"))

    async def ask(self) -> tuple[str, str]:
        """A code for a person to type on a screen that is in, and the secret that makes it ours."""
        answer, cookies = await self._call("POST", "/ask", {"name": "Home Assistant"})
        return answer["ask"], cookies.get(ASK_COOKIE, "")

    async def answered(self, code: str, secret: str) -> str | None:
        """The token, once somebody has typed the code. Raises NotFound when it is too old."""
        answer, cookies = await self._call("GET", f"/ask/{quote(code, safe='')}", cookie=f"{ASK_COOKIE}={secret}")
        return cookies.get(COOKIE) if answer.get("known") else None

    async def leave(self) -> None:
        """Takes us off the calendar's list of screens."""
        for d in (await self._call("GET", "/devices"))[0]["devices"]:
            if d.get("me"):
                await self._call("DELETE", f"/devices/{quote(d['id'], safe='')}")

    async def rev(self) -> int:
        return (await self._call("GET", "/rev"))[0]["rev"]

    async def view(self, first: date, last: date) -> dict[str, Any]:
        """`last` is not in it."""
        return (await self._call("GET", f"/view?from={first}&to={last}"))[0]

    async def reminders(self) -> list[dict[str, Any]]:
        try:
            return (await self._call("GET", "/reminders"))[0]["reminders"]
        except NotFound:  # an older server
            return []

    async def edit(self, *ops: dict[str, Any]) -> None:
        """All of them, or the error of the first that could not be done."""
        # Each has an id, so sending it again when the answer was lost does nothing twice.
        body = {"client": self._client, "ops": [{"id": uuid.uuid4().hex, **op} for op in ops]}
        try:
            answer, _ = await self._call("POST", "/ops", body)
        except NotLetIn:
            raise
        except Eo1Error:
            await asyncio.sleep(RETRY_S)
            answer, _ = await self._call("POST", "/ops", body)
        for result in answer["results"]:
            if "error" in result:
                raise Eo1Error(f"the family calendar: {result['error']}")
            if result.get("kept"):
                raise Eo1Error("somebody has just changed it, so it was not deleted: look at it again")


@dataclass
class FamilyData:
    view: dict[str, Any]  # from yesterday, two months on
    reminders: list[dict[str, Any]]
    tz: tzinfo  # the household's: all times are in it


class FamilyCoordinator(DataUpdateCoordinator[FamilyData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: FamilyApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} family calendar",
            update_interval=timedelta(seconds=SERVER_INTERVAL_S),
        )
        self.api = api
        self._read_at = float("-inf")
        self._issue = f"not_let_in_{entry.entry_id}"

    async def _async_update_data(self) -> FamilyData:
        try:
            now = time.monotonic()
            if self.data and now - self._read_at < READ_ANYWAY_S and await self.api.rev() == self.data.view["rev"]:
                return self.data
            today = dt_util.now().date()
            view = await self.api.view(today - timedelta(days=1), today + timedelta(days=MAX_DAYS - 2))
            data = FamilyData(view, await self.api.reminders(), await zone(view))
            self._read_at = now
        except NotLetIn as e:
            # Not ConfigEntryAuthFailed: that asks for the frame's access code, and the frames go on as before.
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="not_let_in",
            )
            raise UpdateFailed(str(e)) from e
        except Eo1Error as e:
            raise UpdateFailed(str(e)) from e
        ir.async_delete_issue(self.hass, DOMAIN, self._issue)
        return data

    async def edit(self, *ops: dict[str, Any]) -> None:
        """Edits the calendar and shows the outcome."""
        try:
            await self.api.edit(*ops)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        finally:
            await self.async_refresh()

    @property
    def rev(self) -> int:
        """What we have seen: a delete says so, and gives way to an edit we did not know of."""
        return self.data.view["rev"] if self.data else 0


async def zone(view: dict[str, Any]) -> tzinfo:
    found = await dt_util.async_get_time_zone(view["settings"]["tz"])
    return found or dt_util.get_default_time_zone()


class FamilyEntity(CoordinatorEntity[FamilyCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: FamilyCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{_scope(entry)}{key}"
        self._last: dict[str, Any] = {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}/family")},  # not with ":", as a frame's (entity.py)
            configuration_url=f"{coordinator.api.base}/family",
            name="Family calendar",
            manufacturer="ChairFrame",
            model="Calendar",
        )

    def _record(self, kind: str, key: str) -> dict[str, Any]:
        """A person or a list; as it was last, when it is gone or the server is away."""
        if data := self.coordinator.data:
            self._last = next((r for r in data.view[kind] if r["key"] == key), self._last)
        return self._last


def _scope(entry: ConfigEntry) -> str:
    return f"{entry.entry_id}/"


def add_from_family(
    entry: ConfigEntry,
    add: Callable[[list[Entity]], None],
    platform: str,
    prefix: str,
    kind: str,
    make: Callable[[str], Entity],
) -> None:
    """An entity for each person or list, now and when that changes. One that is gone goes away here too."""
    coordinator: FamilyCoordinator = entry.runtime_data.family
    known: set[str] = set()
    seen: FamilyData | None = None

    @callback
    def check() -> None:
        nonlocal seen
        if coordinator.data is None or coordinator.data is seen:
            return
        seen = coordinator.data
        there = [r["key"] for r in seen.view[kind]]
        registry, start = er.async_get(coordinator.hass), f"{_scope(entry)}{prefix}_"
        for e in er.async_entries_for_config_entry(registry, entry.entry_id):
            if e.domain == platform and e.unique_id.startswith(start) and e.unique_id[len(start) :] not in there:
                registry.async_remove(e.entity_id)
        known.intersection_update(there)
        if new := [key for key in there if key not in known]:
            known.update(new)
            add([make(key) for key in new])

    check()
    entry.async_on_unload(coordinator.async_add_listener(check))


def remove_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The calendar is not used here any more."""
    registry = er.async_get(hass)
    for e in er.async_entries_for_config_entry(registry, entry.entry_id):
        if e.unique_id.startswith(_scope(entry)):
            registry.async_remove(e.entity_id)


# ---- reminders ----


class Reminders:
    """Fires `chairframe_reminder` for each reminder, once. What was told is kept, so a restart repeats none, and tells
    one that was due while Home Assistant was away, up to ten minutes late."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator: FamilyCoordinator) -> None:
        self._hass, self._entry, self._coordinator = hass, entry, coordinator
        self._store = _told(hass, entry)
        self._told: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._timer: Callable[[], None] | None = None

    async def start(self) -> None:
        self._told = await self._store.async_load() or {}
        self._entry.async_on_unload(self._coordinator.async_add_listener(self._plan))
        self._entry.async_on_unload(self._cancel)
        self._plan()

    @staticmethod
    async def forget(hass: HomeAssistant, entry: ConfigEntry) -> None:
        await _told(hass, entry).async_remove()

    @callback
    def _cancel(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _plan(self) -> None:
        """Wakes for the next one there is."""
        self._cancel()
        if (data := self._coordinator.data) is None:
            return
        now = dt_util.utcnow().timestamp()
        times = [r["at"] for r in data.reminders if r["key"] not in self._told and r["at"] > now - LATE_S]
        if times:
            self._timer = async_call_later(self._hass, max(0.0, min(times) - now), self._due)

    async def _due(self, _: datetime) -> None:
        self._timer = None
        async with self._lock:
            try:  # it may have been moved in the last seconds
                reminders = await self._coordinator.api.reminders()
                self._coordinator.data.reminders = reminders
            except Eo1Error:  # the server is away: what it said last counts
                reminders = self._coordinator.data.reminders
            now = dt_util.utcnow().timestamp()
            due = [r for r in reminders if now - LATE_S < r["at"] <= now + 0.5 and r["key"] not in self._told]
            if due:
                self._told = {k: at for k, at in self._told.items() if at > now - 86_400}
                self._told |= {r["key"]: r["at"] for r in due}
                await self._store.async_save(self._told)
            names = {p["key"]: p["name"] for p in self._coordinator.data.view["people"]}
            for r in due:
                self._hass.bus.async_fire(
                    EVENT_REMINDER,
                    {
                        "title": r["title"],
                        "start": r["start"],
                        "minutes": r.get("minutes"),
                        "location": r.get("location", ""),
                        "people": [names[p] for p in r["people"] if p in names],
                        "id": r["id"],
                        "config_entry_id": self._entry.entry_id,
                    },
                )
        self._plan()


def _told(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, float]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.reminders")
