"""The screen: on/off and brightness, through the frame's agent (the same as the frame's own button)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Eo1Error
from .coordinator import Eo1ConfigEntry, FrameCoordinator
from .entity import Eo1Entity


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    if entry.runtime_data.frame_coordinator:
        add([Screen(entry.runtime_data.frame_coordinator, entry, "screen")])


class Screen(Eo1Entity[FrameCoordinator], LightEntity):
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}  # noqa: RUF012 - the Home Assistant way

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data or {}).get("screenOn"))

    @property
    def brightness(self) -> int | None:
        d = self.coordinator.data or {}
        return int(d.get("wanted") or d.get("brightness") or 0) or None

    async def async_turn_on(self, **kwargs: Any) -> None:
        frame = self.coordinator.frame
        try:
            if not self.is_on:
                await frame.cmd("screenOn")
            if ATTR_BRIGHTNESS in kwargs:
                await frame.cmd("setBrightness", value=max(1, int(kwargs[ATTR_BRIGHTNESS])))
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self.coordinator.frame.cmd("screenOff")
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()
