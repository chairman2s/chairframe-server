"""Album, clock and weather switches (on the server) and automatic brightness (on the frame)."""

from __future__ import annotations

from functools import partial
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .api import Eo1Error
from .const import EO1
from .coordinator import Eo1ConfigEntry, FrameCoordinator, ServerCoordinator, Shown
from .entity import Eo1Entity, Make, ServerEntity, add_for_frames

OVERLAYS = ("clock", "weather")  # what the player page draws over the art (docs/play.md)


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    data = entry.runtime_data
    if data.frame_coordinator:
        add([AutoBrightness(data.frame_coordinator, entry, "auto_brightness")])
    c = data.server_coordinator

    def wanted(device: str, shown: Shown) -> dict[str, Make]:
        names = sorted(a["name"] for a in shown.status.get("albums", []))
        make: dict[str, Make] = {f"album {n}": partial(Album, c, entry, n) for n in names}
        if device != EO1:
            cannot = shown.view.get("cannot") or {}
            make |= {key: partial(Overlay, c, entry, key) for key in OVERLAYS if key not in cannot}
        return make

    add_for_frames(entry, add, wanted)


class ServerSwitch(ServerEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    async def _send(self, on: bool) -> None:
        raise NotImplementedError

    async def _set(self, on: bool) -> None:
        try:
            await self._send(on)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class Album(ServerSwitch):
    def __init__(self, coordinator: ServerCoordinator, entry: Eo1ConfigEntry, name: str, device: str) -> None:
        super().__init__(coordinator, entry, f"album_{slugify(name)}", device)
        self._album = name
        self._attr_translation_key = "album"
        self._attr_translation_placeholders = {"album": name}

    def _info(self) -> dict[str, Any] | None:
        return next((a for a in self._status.get("albums", []) if a["name"] == self._album), None)

    @property
    def available(self) -> bool:
        return super().available and self._info() is not None

    @property
    def is_on(self) -> bool:
        return bool((self._info() or {}).get("enabled"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        a = self._info() or {}
        return {k: a.get(k) for k in ("ready", "waiting", "rejected")}

    async def _send(self, on: bool) -> None:
        await self.coordinator.server.set_album(self._album, on, self._device)


class Overlay(ServerSwitch):
    """The clock, or the weather, over the art."""

    @property
    def available(self) -> bool:  # its type can be changed on the server to one that cannot
        return super().available and self._attr_translation_key not in (self._shown.view.get("cannot") or {})

    @property
    def is_on(self) -> bool:
        return bool((self._status.get("settings") or {}).get(self._attr_translation_key))

    async def _send(self, on: bool) -> None:
        await self.coordinator.server.set_settings({self._attr_translation_key: on}, self._device)


class AutoBrightness(Eo1Entity[FrameCoordinator], SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data or {}).get("auto"))

    async def _set(self, on: bool) -> None:
        try:
            await self.coordinator.frame.cmd("autoBrightness", value="on" if on else "off")
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
