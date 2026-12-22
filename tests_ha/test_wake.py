"""Show now on a Bloomin8 frame: the server waits, and Home Assistant wakes the frame over Bluetooth."""

import asyncio
import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from test_frames import poll, sent, start
from test_integration import AGENT, FRAME, SERVER, mock_server

from custom_components.chairframe import wake

BLOOMIN8 = {"battery": 90, "wakes_at": 1797530000.0, "shown": None, "serial": "SN1", "address": "192.168.1.35",
            "show": None}  # fmt: skip
EINK = {"id": "stue", "name": "Stue", "type": "eink", "orientation": "portrait", "screen": "1200x1600",
        "cannot": {"notifications": "…"}, "bloomin8": BLOOMIN8}  # fmt: skip


def at(state, id_="s1", **more):
    return EINK | {"bloomin8": BLOOMIN8 | more | {"show": {"id": id_, "state": state, "detail": None}}}


def vendor(hass, host, unique_id, mac="f4:90:00:00:00:01"):
    MockConfigEntry(
        domain="bloomin8_eink_canvas", unique_id=unique_id, data={"host": host, "mac_address": mac}
    ).add_to_hass(hass)


@pytest.fixture
def presses():
    """(address, how long) of each."""
    got = []

    async def press(hass, address, hold):
        got.append((address, hold))

    with patch("custom_components.chairframe.wake.press", press):
        yield got


MAC = "F4:90:00:00:00:01"


async def test_the_button_asks_the_server_and_wakes_the_frame(hass: HomeAssistant, aioclient_mock, presses):
    vendor(hass, "192.168.1.35", "SN1")
    await start(hass, aioclient_mock, EINK)
    assert hass.states.get("button.eo1_frame_show_now") is None
    aioclient_mock.post(f"{SERVER}/api/ui/devices/stue/show", json={"devices": []})
    await hass.services.async_call("button", "press", {"entity_id": "button.stue_show_now"}, blocking=True)
    assert sent(aioclient_mock, "POST") == [("/api/ui/devices/stue/show", None)] and not presses
    await poll(hass, aioclient_mock, at("waking"))
    assert presses == [(MAC, 0.2)]


async def test_it_holds_longer_after_a_while(hass: HomeAssistant, aioclient_mock, presses):
    vendor(hass, "192.168.1.35", "SN1")
    await start(hass, aioclient_mock, EINK)
    with patch("custom_components.chairframe.wake.time") as time:
        now = time.monotonic
        now.return_value = 100.0
        await poll(hass, aioclient_mock, at("waking"))
        now.return_value = 110.0
        await again(hass, 22)
        assert presses == [(MAC, 0.2)]
        for i in range(1, 5):
            now.return_value = 100.0 + 20 * i
            await again(hass, 22 + 11 * i)
        assert [h for _, h in presses] == [0.2, 0.5, 1.0, 1.0, 1.0]
    await poll(hass, aioclient_mock, at("sent"))
    assert len(presses) == 5


async def again(hass, seconds):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_the_right_one_of_several(hass: HomeAssistant, aioclient_mock, presses):
    vendor(hass, "192.168.1.77", "SN7", "F4:90:00:00:00:07")
    vendor(hass, "192.168.1.99", "SN1")  # its address changed
    await start(hass, aioclient_mock, EINK)
    await poll(hass, aioclient_mock, at("waking"))
    assert presses == [(MAC, 0.2)]


async def test_without_an_address_it_says_so_once(hass: HomeAssistant, aioclient_mock, caplog, presses):
    vendor(hass, "192.168.1.77", "SN7")
    vendor(hass, "192.168.1.78", "SN8")  # two, and neither is it
    await start(hass, aioclient_mock, EINK)
    await poll(hass, aioclient_mock, at("waking"))
    await again(hass, 22)
    assert not presses and caplog.text.count("is not known") == 1


async def test_no_second_press_while_the_first_goes_on(hass: HomeAssistant, aioclient_mock):
    vendor(hass, "192.168.1.35", "SN1")
    await start(hass, aioclient_mock, EINK)
    done, calls = asyncio.Event(), []

    async def slow(*args):
        calls.append(args)
        await done.wait()

    with patch("custom_components.chairframe.wake.press", slow):
        await poll_only(hass, aioclient_mock, at("waking"), 11)
        with patch("custom_components.chairframe.wake.time") as time:
            time.monotonic.return_value = 10.0**9
            await poll_only(hass, aioclient_mock, at("waking"), 22)
        assert len(calls) == 1
        done.set()
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_press_that_fails_is_tried_again_as_short(hass: HomeAssistant, aioclient_mock, caplog):
    vendor(hass, "192.168.1.35", "SN1")
    await start(hass, aioclient_mock, EINK)
    with (
        patch("custom_components.chairframe.wake.press", AsyncMock(side_effect=TimeoutError)) as press,
        patch("custom_components.chairframe.wake.time") as time,
    ):
        time.monotonic.return_value = 100.0
        await poll(hass, aioclient_mock, at("waking"))
        time.monotonic.return_value = 120.0
        await again(hass, 22)
    assert [c.args[2] for c in press.await_args_list] == [0.2, 0.2]
    assert "TimeoutError" in caplog.text


@pytest.fixture
def radio(hass: HomeAssistant):
    """Bluetooth, with a frame in reach."""
    client = SimpleNamespace(write_gatt_char=AsyncMock(), disconnect=AsyncMock())
    found = SimpleNamespace(async_ble_device_from_address=lambda hass, address, connectable: client.device)
    client.device = object()
    hass.config.components.add("bluetooth")
    connector = SimpleNamespace(BleakClientWithServiceCache=object, establish_connection=AsyncMock(return_value=client))
    with (
        patch.dict(sys.modules, {"bleak_retry_connector": connector, "homeassistant.components.bluetooth": found}),
        patch("homeassistant.components.bluetooth", found, create=True),
    ):
        yield client


async def test_a_press_holds_and_lets_go(hass: HomeAssistant, radio):
    await wake.press(hass, MAC, 0.01)
    assert [c.args for c in radio.write_gatt_char.await_args_list] == [
        (wake.WAKE_LINE, b"\x01"),
        (wake.WAKE_LINE, b"\x00"),
    ]
    radio.disconnect.assert_awaited_once()


async def test_it_lets_go_also_when_stopped(hass: HomeAssistant, radio):
    task = asyncio.create_task(wake.press(hass, MAC, 60))
    while not radio.write_gatt_char.await_count:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert radio.write_gatt_char.await_args.args == (wake.WAKE_LINE, b"\x00")
    radio.disconnect.assert_awaited_once()


async def test_a_frame_out_of_reach(hass: HomeAssistant, radio):
    radio.device = None
    with pytest.raises(RuntimeError, match="not in reach"):
        await wake.press(hass, MAC, 0.05)


async def poll_only(hass, aioclient_mock, view, seconds):
    """Without waiting for the press."""
    aioclient_mock.clear_requests()
    mock_server(aioclient_mock, view)
    aioclient_mock.get(AGENT, json=FRAME)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    for _ in range(50):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
