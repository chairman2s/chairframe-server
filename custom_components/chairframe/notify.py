"""notify.send_message to a frame: shown over the art for a minute. Each frame that can show notifications has one.
For the time, urgency or a tag, use the chairframe.show_notification action."""

from __future__ import annotations

from functools import partial

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Eo1Error
from .const import EO1
from .coordinator import Eo1ConfigEntry, Shown
from .entity import Make, ServerEntity, add_for_frames


def _can(device: str, shown: Shown) -> bool:
    return device == EO1 or "notifications" not in (shown.view.get("cannot") or {})


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data.server_coordinator

    def wanted(device: str, shown: Shown) -> dict[str, Make]:
        return {"notify": partial(Notify, c, entry, "notify")} if _can(device, shown) else {}

    add_for_frames(entry, add, wanted)


class Notify(ServerEntity, NotifyEntity):
    _attr_supported_features = NotifyEntityFeature.TITLE

    @property
    def available(self) -> bool:  # its type can be changed on the server to one that cannot
        return super().available and _can(self._device, self._shown)

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        try:
            await self.coordinator.server.notify(message, self._device, title=title)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()
