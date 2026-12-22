"""What the screen shows right now: a screenshot from the frame (notifications and titles included)."""

from __future__ import annotations

from homeassistant.components.camera import Camera
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Eo1Error
from .coordinator import Eo1ConfigEntry, FrameCoordinator
from .entity import Eo1Entity


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    if entry.runtime_data.frame_coordinator:
        add([Screenshot(entry.runtime_data.frame_coordinator, entry, "screenshot")])


class Screenshot(Eo1Entity[FrameCoordinator], Camera):
    def __init__(self, coordinator: FrameCoordinator, entry: Eo1ConfigEntry, key: str) -> None:
        Eo1Entity.__init__(self, coordinator, entry, key)
        Camera.__init__(self)
        self.content_type = "image/jpeg"

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        try:
            return await self.coordinator.frame.screenshot(min(1080, width or 540))
        except Eo1Error:
            return None
