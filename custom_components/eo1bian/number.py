"""Display time: how long each item stays on screen."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Eo1Error
from .coordinator import Eo1ConfigEntry
from .entity import ServerEntity, add_for_frames


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data.server_coordinator
    add_for_frames(entry, add, lambda *_: {"display_time": lambda d: DisplayTime(c, entry, "display_time", d)})


class DisplayTime(ServerEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 1
    _attr_native_max_value = 1440
    _attr_native_step = 1

    @property
    def native_value(self) -> float | None:
        s = self._status.get("settings") or {}
        return round(s["display_seconds"] / 60, 2) if s.get("display_seconds") else None

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.server.set_settings({"display_seconds": round(value * 60)}, self._device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()
