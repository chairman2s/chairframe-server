"""Polling the server and the frame."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, Eo1Error, Frame, Server
from .const import DOMAIN, FRAME_INTERVAL_S, SERVER_INTERVAL_S

_LOGGER = logging.getLogger(__name__)


@dataclass
class Eo1Data:
    server: Server
    server_coordinator: ServerCoordinator
    frame: Frame | None = None
    frame_coordinator: FrameCoordinator | None = None


type Eo1ConfigEntry = ConfigEntry[Eo1Data]


class ServerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """ChairFrame-Server's status: now showing, albums, display time, notifications."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, server: Server) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} server",
            update_interval=timedelta(seconds=SERVER_INTERVAL_S),
        )
        self.server = server

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.server.status()
        except Eo1Error as e:
            raise UpdateFailed(str(e)) from e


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
