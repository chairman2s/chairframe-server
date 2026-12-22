"""More frames than the EO1: each is a device of its own."""

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from test_integration import AGENT, EO1_VIEW, EXIBEL, FRAME, SERVER, STATUS, mock_server

from custom_components.chairframe.const import DOMAIN

KITCHEN = {"id": "app-1", "name": "Kitchen", "type": "eink", "orientation": "portrait", "screen": "800x1200",
           "cannot": {"clock": "…", "weather": "…", "dashboard": "…", "notifications": "too slow"}}  # fmt: skip


async def start(hass, aioclient_mock, *others) -> MockConfigEntry:
    mock_server(aioclient_mock, *others)
    aioclient_mock.get(AGENT, json=FRAME)
    e = MockConfigEntry(
        domain=DOMAIN,
        entry_id="ENTRY",
        unique_id=SERVER,
        data={"server": SERVER, "notify_key": "k", "frame": "192.168.1.41", "frame_token": "t"},
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


async def poll(hass, aioclient_mock, *others):
    aioclient_mock.clear_requests()
    mock_server(aioclient_mock, *others)
    aioclient_mock.get(AGENT, json=FRAME)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done(wait_background_tasks=True)


def devices(hass) -> dict[str, dr.DeviceEntry]:
    return {d.name: d for d in dr.async_entries_for_config_entry(dr.async_get(hass), "ENTRY")}


def sent(aioclient_mock, method: str) -> list[tuple[str, object]]:
    return [(str(u)[len(SERVER) :], body) for m, u, body, _ in aioclient_mock.mock_calls if m.upper() == method]


async def test_each_frame_is_a_device(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL)
    found = devices(hass)
    assert set(found) == {"EO1 frame", "Exibel"}
    assert (found["Exibel"].manufacturer, found["Exibel"].model) == ("ChairFrame", "LCD frame")
    s = hass.states
    assert s.get("sensor.eo1_frame_now_showing").state == "Tree"
    assert s.get("sensor.exibel_now_showing").state == "Fjord"
    assert s.get("number.eo1_frame_display_time").state == "15.0" and s.get("number.exibel_display_time").state == "5.0"
    assert s.get("switch.eo1_frame_album_own").state == "off" and s.get("switch.exibel_album_own").state == "on"
    assert s.get("switch.exibel_clock_and_date").state == "on" and s.get("switch.exibel_weather").state == "off"
    assert s.get("image.exibel_now_showing") is not None
    # what only the EO1 has, and what it cannot do
    assert s.get("notify.exibel_notification") is None and s.get("light.exibel_screen") is None
    assert s.get("switch.eo1_frame_clock_and_date") is None


async def test_the_eo1_keeps_its_ids(hass: HomeAssistant, aioclient_mock):
    """Installed before there were other frames: the same device and entities, so automations go on working."""
    await start(hass, aioclient_mock, EXIBEL)
    assert devices(hass)["EO1 frame"].identifiers == {(DOMAIN, "ENTRY")}
    ids = er.async_get(hass)
    for entity, key in {
        "sensor.eo1_frame_now_showing": "now_showing",
        "image.eo1_frame_now_showing": "now_showing_image",
        "button.eo1_frame_next": "next",
        "button.eo1_frame_previous": "previous",
        "number.eo1_frame_display_time": "display_time",
        "switch.eo1_frame_album_christmas": "album_christmas",
        "light.eo1_frame_screen": "screen",
        "notify.eo1_frame_notification": "notify",
    }.items():
        assert ids.async_get(entity).unique_id == f"ENTRY_{key}"


async def test_changes_go_to_the_right_frame(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL)
    for path in ("/api/now/next", "/api/ui/albums/Own"):
        aioclient_mock.post(SERVER + path, json=STATUS)
        aioclient_mock.post(f"{SERVER}{path}?device=landscape", json=STATUS)
    aioclient_mock.put(f"{SERVER}/api/ui/settings?device=landscape", json=STATUS)

    async def call(domain, service, entity, **data):
        await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)

    await call("button", "press", "button.exibel_next")
    await call("button", "press", "button.eo1_frame_next")
    await call("switch", "turn_off", "switch.exibel_album_own")
    await call("switch", "turn_on", "switch.exibel_weather")
    await call("number", "set_value", "number.exibel_display_time", value=10)
    assert [p for p, _ in sent(aioclient_mock, "POST")] == [
        "/api/now/next?device=landscape",
        "/api/now/next",
        "/api/ui/albums/Own?device=landscape",
    ]
    assert sent(aioclient_mock, "PUT") == [
        ("/api/ui/settings?device=landscape", {"weather": True}),
        ("/api/ui/settings?device=landscape", {"display_seconds": 600}),
    ]


async def test_a_page_goes_to_the_chosen_frame_and_never_the_eo1(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL, KITCHEN)
    for id_ in ("landscape", "app-1"):
        aioclient_mock.put(f"{SERVER}/api/devices/{id_}/page", json={"id": "x", "until": None})
    aioclient_mock.delete(f"{SERVER}/api/devices/landscape/page?tag=printer", json={"cleared": True})
    page, found = {"url": "http://ha.local:8123/printer", "tag": "printer"}, devices(hass)

    async def show(**data):
        await hass.services.async_call(DOMAIN, "show_page", page | data, blocking=True)

    await show(device=found["Exibel"].id)
    await show()  # the first landscape frame
    await show(device="app-1")  # an id on the server works as well
    with pytest.raises(ServiceValidationError, match="EO1"):
        await show(device=found["EO1 frame"].id)
    await hass.services.async_call(
        DOMAIN, "clear_page", {"device": found["Exibel"].id, "tag": "printer"}, blocking=True
    )
    assert sent(aioclient_mock, "PUT") == [
        ("/api/devices/landscape/page", page),
        ("/api/devices/landscape/page", page),
        ("/api/devices/app-1/page", page),
    ]
    assert sent(aioclient_mock, "DELETE") == [("/api/devices/landscape/page?tag=printer", None)]


async def test_a_notification_goes_to_the_chosen_frame(hass: HomeAssistant, aioclient_mock):
    can = EXIBEL | {"cannot": {"living": "…"}}
    await start(hass, aioclient_mock, can, KITCHEN)
    for path in ("/api/notify", "/api/sky"):
        aioclient_mock.post(f"{SERVER}{path}?device=landscape", json={"tag": "t", "place": 1})
        aioclient_mock.post(SERVER + path, json={"tag": "t", "place": 1})
    aioclient_mock.delete(f"{SERVER}/api/notify/door?device=landscape", json={"cleared": 1})
    aioclient_mock.delete(f"{SERVER}/api/notify/door", json={"cleared": 1})
    found = devices(hass)

    async def call(service, **data):
        await hass.services.async_call(DOMAIN, service, data, blocking=True)

    await call("show_notification", message="Ding", device=found["Exibel"].id)
    await call("show_notification", message="Ding", device=found["EO1 frame"].id)
    await call("show_notification", message="Ding")
    await call("show_sky", device=found["Exibel"].id)
    await hass.services.async_call(
        "notify", "send_message", {"entity_id": "notify.exibel_notification", "message": "Hi"}, blocking=True
    )
    posts = sent(aioclient_mock, "POST")
    assert [p for p, _ in posts] == [
        "/api/notify?device=landscape",
        "/api/notify",
        "/api/notify",
        "/api/sky?device=landscape",
        "/api/notify?device=landscape",
    ]
    assert posts[0][1] == {"message": "Ding"} and "device" not in posts[3][1]
    await call("clear_notification", tag="door", device=found["Exibel"].id)
    await call("clear_notification", tag="door")
    assert [p for p, _ in sent(aioclient_mock, "DELETE")] == [
        "/api/notify/door?device=landscape",
        "/api/notify/door",
    ]
    assert hass.states.get("notify.kitchen_notification") is None
    with pytest.raises(ServiceValidationError, match="Kitchen cannot show notifications: too slow"):
        await call("show_notification", message="Ding", device=found["Kitchen"].id)


async def test_an_older_server_does_not_get_one_meant_for_another_frame(hass: HomeAssistant, aioclient_mock):
    """It would not look at the device, and show it on the EO1."""
    await start(hass, aioclient_mock, EXIBEL)
    with pytest.raises(ServiceValidationError, match="Only on the EO1"):
        await hass.services.async_call(
            DOMAIN, "show_notification", {"message": "Ding", "device": devices(hass)["Exibel"].id}, blocking=True
        )
    assert sent(aioclient_mock, "POST") == []


async def test_the_qr_code_button(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL | {"add_photos": True, "cannot": {}}, KITCHEN)
    aioclient_mock.post(f"{SERVER}/api/ui/devices/landscape/qr", json={"seconds": 300})
    await hass.services.async_call("button", "press", {"entity_id": "button.exibel_show_qr_code"}, blocking=True)
    party = {"device": devices(hass)["Exibel"].id, "album": "Party"}
    await hass.services.async_call(DOMAIN, "show_qr_code", party, blocking=True)
    assert sent(aioclient_mock, "POST") == [
        ("/api/ui/devices/landscape/qr", None),
        ("/api/ui/devices/landscape/qr", {"album": "Party"}),
    ]
    assert hass.states.get("button.kitchen_show_qr_code") is None  # it cannot, or the server is older


async def test_a_device_that_is_not_a_frame_is_refused(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL)
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    lamp = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("other", "lamp")}, name="Lamp"
    )
    with pytest.raises(HomeAssistantError, match="Lamp"):
        await hass.services.async_call(
            DOMAIN, "show_page", {"url": "http://ha.local/", "device": lamp.id}, blocking=True
        )


async def test_frames_come_get_new_names_and_go(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL)
    await poll(hass, aioclient_mock, EXIBEL, KITCHEN)
    assert hass.states.get("sensor.kitchen_now_showing").state == "Fjord"
    assert hass.states.get("switch.kitchen_clock_and_date") is None  # e-ink: too slow for it

    await poll(hass, aioclient_mock, EXIBEL | {"name": "Living room"}, KITCHEN)
    assert set(devices(hass)) == {"EO1 frame", "Living room", "Kitchen"}
    assert hass.states.get("sensor.exibel_now_showing") is not None  # a new name does not change entity ids

    await poll(hass, aioclient_mock, EXIBEL)
    assert "Kitchen" not in devices(hass) and hass.states.get("sensor.kitchen_now_showing") is None

    await poll(hass, aioclient_mock, EXIBEL, KITCHEN)  # it asked again
    assert hass.states.get("sensor.kitchen_now_showing").state == "Fjord"


async def test_a_server_that_is_away_removes_nothing(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL)
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SERVER}/api/ui/devices", exc=TimeoutError())
    aioclient_mock.get(AGENT, json=FRAME)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "Exibel" in devices(hass) and hass.states.get("sensor.exibel_now_showing").state == "unavailable"


async def test_no_landscape_frame_in_the_house(hass: HomeAssistant, aioclient_mock):
    await start(hass, aioclient_mock, EXIBEL | {"screen": None, "seen_at": None})
    assert set(devices(hass)) == {"EO1 frame"}


async def test_an_older_server_has_only_the_eo1(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get(f"{SERVER}/api/ui/devices", status=404)
    await start(hass, aioclient_mock)
    assert set(devices(hass)) == {"EO1 frame"} and EO1_VIEW["id"] == "eo1"
    assert hass.states.get("sensor.eo1_frame_now_showing").state == "Tree"


def test_a_scene_for_a_special_day_is_one_of_the_servers_pictures():
    from custom_components.chairframe.api import media_url

    assert media_url(SERVER, "/media/occ/img/8eaff1e4fc93348a155d.poster.jpg")
