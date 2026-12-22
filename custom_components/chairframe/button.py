"""Next and previous: on to the next item in the cycle, or back (a notification on screen is dismissed). The QR code
for adding photos from a phone. And Show now, for a frame that sleeps between pictures."""

from __future__ import annotations

from functools import partial

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Eo1Error
from .coordinator import Eo1ConfigEntry, Shown
from .entity import Make, ServerEntity, add_for_frames


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data.server_coordinator

    def wanted(_: str, shown: Shown) -> dict[str, Make]:
        make: dict[str, Make] = {k: partial(Step, c, entry, k) for k in ("next", "previous")}
        if shown.view.get("add_photos"):  # not an older server, nor a frame that cannot show it
            make["show_qr"] = partial(ShowQr, c, entry, "show_qr")
        if shown.view.get("bloomin8"):
            make["show_now"] = partial(ShowNow, c, entry, "show_now")
        return make

    add_for_frames(entry, add, wanted)


class Step(ServerEntity, ButtonEntity):
    async def async_press(self) -> None:
        server = self.coordinator.server
        try:
            await (server.next(self._device) if self._attr_translation_key == "next" else server.prev(self._device))
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()


class ShowQr(ServerEntity, ButtonEntity):
    @property
    def available(self) -> bool:  # its type can be changed on the server to one that cannot
        return super().available and bool(self._shown.view.get("add_photos"))

    async def async_press(self) -> None:
        try:
            await self.coordinator.server.show_qr(self._device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e


class ShowNow(ServerEntity, ButtonEntity):
    @property
    def available(self) -> bool:
        return super().available and bool(self._shown.view.get("bloomin8"))

    async def async_press(self) -> None:
        try:
            await self.coordinator.server.show_now(self._device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()  # it sees that the frame must wake (wake.py)
