"""Shared base for the integration's entities. Each frame is a device: the EO1, and the others the server plays to."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN, EO1
from .coordinator import Eo1ConfigEntry, ServerCoordinator, Shown

MAKER = "ChairFrame"  # of every frame but the EO1; services.yaml offers these for a page
MODELS = {"lcd": "LCD frame", "eink": "E-ink frame"}


def _scope(entry: Eo1ConfigEntry, device: str) -> str:
    """What ids start with. The EO1's are from before there were other frames, and stay."""
    return entry.entry_id if device == EO1 else f"{entry.entry_id}:{device}"


def identifier(entry: Eo1ConfigEntry, device: str) -> tuple[str, str]:
    return (DOMAIN, _scope(entry, device))


def server_id(entry: Eo1ConfigEntry, identifiers: Iterable[tuple[str, ...]]) -> str | None:
    """The other way: a frame's id on the server, from its device in Home Assistant."""
    for i in identifiers:
        if i[0] == DOMAIN and i[1] == entry.entry_id:
            return EO1
        if i[0] == DOMAIN and i[1].startswith(entry.entry_id + ":"):
            return i[1][len(entry.entry_id) + 1 :]
    return None


def device_info(entry: Eo1ConfigEntry, device: str = EO1) -> DeviceInfo:
    data = entry.runtime_data
    ids, url = {identifier(entry, device)}, data.server.base + "/"
    if device == EO1:
        return DeviceInfo(
            identifiers=ids,
            configuration_url=url,
            name="EO1 frame",
            manufacturer="Electric Objects",
            model="EO1 (eo1bian)",
        )
    view = data.server_coordinator.data[device].view
    kind = view.get("type")
    return DeviceInfo(
        identifiers=ids,
        configuration_url=url,
        name=view.get("name") or device,
        manufacturer=MAKER,
        model=MODELS.get(kind, kind),
    )


class Eo1Entity[C: DataUpdateCoordinator](CoordinatorEntity[C]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: C, entry: Eo1ConfigEntry, key: str, device: str = EO1) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._device = device
        self._attr_unique_id = f"{_scope(entry, device)}_{key}"
        self._attr_device_info = device_info(entry, device)
        self._attr_translation_key = key


class ServerEntity(Eo1Entity[ServerCoordinator]):
    """What the server knows about one frame."""

    @property
    def _shown(self) -> Shown | None:
        return (self.coordinator.data or {}).get(self._device)

    @property
    def _status(self) -> dict[str, Any]:
        return self._shown.status if self._shown else {}

    @property
    def available(self) -> bool:
        return super().available and self._shown is not None


type Make = Callable[[str], Entity]


def add_for_frames(
    entry: Eo1ConfigEntry,
    add: AddConfigEntryEntitiesCallback,
    wanted: Callable[[str, Shown], dict[str, Make]],
) -> None:
    """Adds what each frame should have (`wanted`: by key, how to make it), now and when that grows: a new frame,
    a new album."""
    coordinator = entry.runtime_data.server_coordinator
    known: set[tuple[str, str]] = set()

    @callback
    def check() -> None:
        listed = coordinator.listed
        if listed is not None:  # a frame that was removed and comes back gets its entities again
            known.difference_update({k for k in known if k[0] != EO1 and k[0] not in listed})
        new = []
        for device, shown in coordinator.data.items():
            for key, make in wanted(device, shown).items():
                if (device, key) not in known:
                    known.add((device, key))
                    new.append(make(device))
        if new:
            add(new)

    check()
    entry.async_on_unload(coordinator.async_add_listener(check))
