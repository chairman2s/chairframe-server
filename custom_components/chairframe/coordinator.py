"""Polling the server and the frame."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, Eo1Error, Frame, NotFound, Server
from .const import DOMAIN, EO1, FRAME_INTERVAL_S, LANDSCAPE, SERVER_INTERVAL_S

if TYPE_CHECKING:
    from .family import FamilyCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass
class Eo1Data:
    server: Server
    server_coordinator: ServerCoordinator
    frame: Frame | None = None
    frame_coordinator: FrameCoordinator | None = None
    family: FamilyCoordinator | None = None  # the family calendar, when it has let us in


type Eo1ConfigEntry = ConfigEntry[Eo1Data]


@dataclass
class Shown:
    """One frame, as the server sees it."""

    view: dict[str, Any]  # its place in the list of devices: name, type, what it cannot do
    status: dict[str, Any]  # now showing, albums, settings, notifications


class ServerCoordinator(DataUpdateCoordinator[dict[str, Shown]]):
    """ChairFrame-Server's frames, by their id there."""

    listed: set[str] | None = None  # every id the server has; None: it is too old to say

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, server: Server) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} server",
            update_interval=timedelta(seconds=SERVER_INTERVAL_S),
        )
        self.server = server

    async def _async_update_data(self) -> dict[str, Shown]:
        try:
            try:
                views = {v["id"]: v for v in await self.server.devices()}
                self.listed = set(views)
            except NotFound:  # a server from before it had devices
                views, self.listed = {}, None
            views.setdefault(EO1, {"id": EO1})
            ids = [i for i, v in views.items() if _in_use(v)]
            statuses = await asyncio.gather(*(self._status(i) for i in ids))
        except Eo1Error as e:
            raise UpdateFailed(str(e)) from e
        return {i: Shown(views[i], s) for i, s in zip(ids, statuses, strict=True) if s is not None}

    async def _status(self, device: str) -> dict[str, Any] | None:
        try:
            return await self.server.status(device)
        except NotFound:
            if device == EO1:
                raise
            return None  # removed since the list was read


def _in_use(view: dict[str, Any]) -> bool:
    """The first landscape frame is in the server's list also in a house that has none."""
    return view["id"] != LANDSCAPE or bool(view.get("screen") or view.get("seen_at"))


class FrameCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """The frame's agent: screen, brightness, light in the room, temperature."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, frame: Frame) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} frame",
            update_interval=timedelta(seconds=FRAME_INTERVAL_S),
        )
        self.frame = frame

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.frame.status()
        except AuthError as e:
            raise ConfigEntryAuthFailed(str(e)) from e
        except Eo1Error as e:
            raise UpdateFailed(str(e)) from e
