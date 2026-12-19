"""Waking a Bloomin8 frame when the server has a picture for it (Show now, here or in the server's web UI).
The server does not use Bluetooth. Home Assistant has it, and the Bloomin8 integration knows the frame's Bluetooth
address. docs/bloomin8.md says what it would take for the server to do it.

Not that integration's Wake (Bluetooth) button: it holds the wake line for 1 ms, and a 13.3" frame (firmware 1.8.46)
slept on."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any

from homeassistant.core import HomeAssistant, callback

from .coordinator import Eo1ConfigEntry

_LOGGER = logging.getLogger(__name__)

BLOOMIN8 = "bloomin8_eink_canvas"
WAKE_LINE = "0000f001-0000-1000-8000-00805f9b34fb"  # 1 holds it, 0 lets go. Write to no other one.
HOLD_S = (0.2, 0.5, 1.0)  # longer each time the frame sleeps on. The one above slept through 0.05 and woke at 0.2.
AGAIN_S = 15  # after the last try ended: a frame that wakes needs some seconds to be on the network
CONNECT_S = 20


@callback
def follow(hass: HomeAssistant, entry: Eo1ConfigEntry) -> None:
    """Wakes a frame whenever the server waits for it."""
    c = entry.runtime_data.server_coordinator
    ended: dict[str, float] = {}  # Show.id -> when the last try ended; infinity: it goes on
    tries: dict[str, int] = {}  # Show.id -> how many so far

    async def wake(id_: str, address: str) -> None:
        hold = HOLD_S[min(tries.get(id_, 0), len(HOLD_S) - 1)]
        try:
            await press(hass, address, hold)
            tries[id_] = tries.get(id_, 0) + 1
            _LOGGER.info("Sent the Bloomin8 frame %s the wake signal, held for %d ms", address, hold * 1000)
        except Exception as e:  # Bluetooth fails in many ways, and the next try may get through
            _LOGGER.warning(
                "Could not send the Bloomin8 frame %s the wake signal: %s", address, str(e) or type(e).__name__
            )
        finally:
            ended[id_] = time.monotonic()

    @callback
    def check() -> None:
        frames = [b for s in c.data.values() if (b := s.view.get("bloomin8"))]
        waiting = {b["show"]["id"]: b for b in frames if b.get("show") and b["show"]["state"] == "waking"}
        for old in ended.keys() - waiting.keys():
            if ended[old] != math.inf:
                del ended[old]
                tries.pop(old, None)
        for id_, b in waiting.items():
            if id_ in ended and time.monotonic() - ended[id_] < AGAIN_S:
                continue
            address = bluetooth_address(hass, b, only=len(frames) == 1)
            if address:
                ended[id_] = math.inf
                entry.async_create_background_task(hass, wake(id_, address), "wake a Bloomin8 frame")
                continue
            if id_ not in ended:
                _LOGGER.warning(
                    "The Bluetooth address of the Bloomin8 frame at %s is not known: add it to the BLOOMIN8 "
                    "integration, or wake the frame by hand",
                    b.get("address"),
                )
            ended[id_] = time.monotonic()

    check()
    entry.async_on_unload(c.async_add_listener(check))


async def press(hass: HomeAssistant, address: str, hold: float) -> None:
    """Holds the frame's wake line for this long."""
    # here, because Home Assistant has these only when Bluetooth is set up
    from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
    from homeassistant.components import bluetooth

    if "bluetooth" not in hass.config.components:
        raise RuntimeError("Home Assistant has no Bluetooth")
    device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if device is None:
        raise RuntimeError("not in reach of Home Assistant's Bluetooth, or this is not its Bluetooth address")
    async with asyncio.timeout(CONNECT_S):
        client = await establish_connection(BleakClientWithServiceCache, device, address, max_attempts=3)
    try:
        try:
            await client.write_gatt_char(WAKE_LINE, b"\x01", response=False)
            await asyncio.sleep(hold)
        finally:
            await client.write_gatt_char(WAKE_LINE, b"\x00", response=False)  # held, it does not sleep again
    finally:
        await client.disconnect()


def bluetooth_address(hass: HomeAssistant, frame: dict[str, Any], *, only: bool) -> str | None:
    """As the Bloomin8 integration has it, by the frame's serial number or address. `only`: the server has no other
    Bloomin8 frame, so if Home Assistant has one, that is it."""
    entries = hass.config_entries.async_entries(BLOOMIN8, include_disabled=False)
    mine = [e for e in entries if e.unique_id == frame.get("serial") or e.data.get("host") == frame.get("address")]
    if not mine and only and len(entries) == 1:
        mine = entries
    return next((a.strip().upper() for e in mine if (a := e.data.get("mac_address"))), None)
