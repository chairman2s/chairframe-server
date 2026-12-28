"""The integration against a mocked server and frame, inside a real Home Assistant core.

Run: a venv with pytest-homeassistant-custom-component, then `pytest tests_ha` from the repo root."""

from datetime import timedelta
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.chairframe.const import DOMAIN

SERVER = "http://192.168.1.13:8090"
AGENT = "http://192.168.1.41:2324/"

STATUS = {
    "now": {"id": "abc", "title": "Tree", "album": "Christmas", "kind": "picture",
            "preview": "/media/img/0123456789abcdef0123.jpg", "remaining_s": 120.0},
    "next": {"id": "def", "title": "Snow", "album": "Christmas", "kind": "picture", "preview": "/media/img/def.jpg"},
    "albums": [{"name": "Christmas", "enabled": True, "ready": 52, "waiting": 0, "rejected": 0},
               {"name": "Own", "enabled": False, "ready": 2, "waiting": 0, "rejected": 1}],
    "settings": {"display_seconds": 900, "transition_seconds": 3},
    "notification": {"showing": None, "waiting": 0},
    "frame": {"address": "192.168.1.41", "control_url": "http://192.168.1.41:2324/"},
}  # fmt: skip
FRAME = {"screenOn": True, "brightness": 180, "wanted": 180, "auto": False, "lux": 41.5, "temp": 79.6}


EXIBEL = {"id": "landscape", "name": "Exibel", "type": "lcd", "orientation": "landscape", "screen": "1280x800",
          "seen_at": 1797530000.0, "cannot": {"living": "…", "notifications": "Only on the EO1 for now."}}  # fmt: skip
EO1_VIEW = {"id": "eo1", "name": "EO1", "type": "eo1", "cannot": {"clock": "…", "weather": "…", "dashboard": "…"}}
EXIBEL_STATUS = STATUS | {
    "now": {"id": "fjord", "title": "Fjord", "album": "Own", "kind": "picture",
            "preview": "/media/img/ffffffffffffffffffff.jpg", "remaining_s": 30.0},
    "albums": [{"name": "Christmas", "enabled": False, "ready": 0, "waiting": 0, "rejected": 0},
               {"name": "Own", "enabled": True, "ready": 2, "waiting": 0, "rejected": 1}],
    "settings": {"display_seconds": 300, "transition_seconds": 3, "clock": True, "weather": False},
    "frame": None,
}  # fmt: skip


def mock_server(aioclient_mock, *others, status=EXIBEL_STATUS):
    for d in others:
        aioclient_mock.get(f"{SERVER}/api/ui/status?device={d['id']}", json=status)
    # last: an address without a query also answers for one with a query
    aioclient_mock.get(f"{SERVER}/api/ui/status", json=STATUS)
    aioclient_mock.get(f"{SERVER}/api/ui/devices", json={"devices": [EO1_VIEW, *others]})


def mock_all(aioclient_mock, frame=FRAME):
    mock_server(aioclient_mock)
    aioclient_mock.get(AGENT, json=frame)


@pytest.fixture
async def entry(hass: HomeAssistant, aioclient_mock):
    mock_all(aioclient_mock)
    e = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERVER,
        data={"server": SERVER, "notify_key": "k", "frame": "192.168.1.41", "frame_token": "t"},
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


async def test_entities(hass: HomeAssistant, entry):
    s = hass.states
    assert s.get("light.eo1_frame_screen").state == "on"
    assert s.get("light.eo1_frame_screen").attributes["brightness"] == 180
    now = s.get("sensor.eo1_frame_now_showing")
    assert now.state == "Tree" and now.attributes["album"] == "Christmas"
    assert now.attributes["picture_url"] == SERVER + "/media/img/0123456789abcdef0123.jpg"
    assert now.attributes["next_title"] == "Snow"
    assert s.get("switch.eo1_frame_album_christmas").state == "on"
    assert s.get("switch.eo1_frame_album_own").state == "off"
    assert s.get("number.eo1_frame_display_time").state == "15.0"
    assert s.get("sensor.eo1_frame_processor_temperature").state == "79.6"
    assert s.get("image.eo1_frame_now_showing") is not None
    assert s.get("camera.eo1_frame_screen") is not None
    assert s.get("notify.eo1_frame_notification") is not None


async def test_screen_off_and_brightness(hass: HomeAssistant, entry, aioclient_mock):
    aioclient_mock.mock_calls.clear()
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.eo1_frame_screen"}, blocking=True)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.eo1_frame_screen", "brightness": 90}, blocking=True
    )
    cmds = [str(c[1].query.get("cmd")) for c in aioclient_mock.mock_calls if str(c[1]).startswith(AGENT)]
    assert "screenOff" in cmds and "setBrightness" in cmds
    sent = next(c[1] for c in aioclient_mock.mock_calls if c[1].query.get("cmd") == "setBrightness")
    assert sent.query["value"] == "90" and sent.query["token"] == "t"


async def test_notify_and_clear(hass: HomeAssistant, entry, aioclient_mock):
    aioclient_mock.post(f"{SERVER}/api/notify", json={"tag": "door", "place": 1})
    aioclient_mock.delete(f"{SERVER}/api/notify/door", json={"cleared": 1})
    await hass.services.async_call(
        DOMAIN, "show_notification", {"message": "Ding", "title": "Door", "seconds": 30, "tag": "door"}, blocking=True
    )
    await hass.services.async_call(
        "notify",
        "send_message",
        {"entity_id": "notify.eo1_frame_notification", "message": "Hi", "title": "Test"},
        blocking=True,
    )
    await hass.services.async_call(DOMAIN, "clear_notification", {"tag": "door"}, blocking=True)
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/api/notify")]
    assert posts[0][2] == {"message": "Ding", "title": "Door", "seconds": 30.0, "tag": "door"}
    assert posts[0][3]["Authorization"] == "Bearer k"
    assert posts[1][2] == {"message": "Hi", "title": "Test"}
    assert any(c[0] == "DELETE" for c in aioclient_mock.mock_calls)


async def test_next_button_and_album_switch(hass: HomeAssistant, entry, aioclient_mock):
    aioclient_mock.post(f"{SERVER}/api/now/next", json=STATUS)
    aioclient_mock.post(f"{SERVER}/api/ui/albums/Own", json=STATUS)
    await hass.services.async_call("button", "press", {"entity_id": "button.eo1_frame_next"}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.eo1_frame_album_own"}, blocking=True)
    albums = [c for c in aioclient_mock.mock_calls if "/api/ui/albums/" in str(c[1])]
    assert albums[0][2] == {"enabled": True}


async def test_without_the_frame_code_only_server_entities(hass: HomeAssistant, aioclient_mock):
    mock_all(aioclient_mock)
    e = MockConfigEntry(domain=DOMAIN, unique_id=SERVER, data={"server": SERVER, "notify_key": ""})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("light.eo1_frame_screen") is None
    assert hass.states.get("sensor.eo1_frame_now_showing").state == "Tree"


async def test_config_flow(hass: HomeAssistant, aioclient_mock):
    mock_all(aioclient_mock)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
    with patch("custom_components.chairframe.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"server": "192.168.1.13:8090/"})
        assert r["step_id"] == "frame"
        schema = {str(k): k.default() for k in r["data_schema"].schema}
        assert schema["frame"] == "192.168.1.41"  # where the server saw the frame
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"frame": "192.168.1.41", "frame_token": "t"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"]["server"] == SERVER and r["data"]["frame_token"] == "t"


async def test_config_flow_wrong_code(hass: HomeAssistant, aioclient_mock):
    mock_server(aioclient_mock)
    aioclient_mock.get(AGENT, status=403)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"server": SERVER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"frame": "192.168.1.41", "frame_token": "x"})
    assert r["errors"] == {"base": "invalid_auth"}


async def test_a_frame_that_is_away_does_not_hold_up_the_rest(hass: HomeAssistant, aioclient_mock):
    mock_server(aioclient_mock)
    aioclient_mock.get(AGENT, exc=TimeoutError())
    e = MockConfigEntry(
        domain=DOMAIN, unique_id=SERVER, data={"server": SERVER, "frame": "192.168.1.41", "frame_token": "t"}
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("light.eo1_frame_screen").state == "unavailable"
    assert hass.states.get("sensor.eo1_frame_now_showing").state == "Tree"


def test_only_the_servers_own_picture_paths_are_fetched():
    from custom_components.chairframe.api import media_url

    assert media_url(SERVER, "/media/img/0123456789abcdef0123.jpg") == SERVER + "/media/img/0123456789abcdef0123.jpg"
    for bad in ("@evil.example/x.jpg", "//evil.example/x.jpg", "/media/../etc/passwd", "http://x/y.jpg", None, 3):
        assert media_url(SERVER, bad) is None


def test_a_trailing_newline_is_not_a_picture_path():
    from custom_components.chairframe.api import media_url

    assert media_url(SERVER, "/media/img/0123456789abcdef0123.jpg\n") is None


async def test_show_picture_from_a_camera_and_a_url(hass: HomeAssistant, entry, aioclient_mock):
    import base64

    from homeassistant.components.camera import Image as CamImage

    aioclient_mock.post(f"{SERVER}/api/notify", json={"tag": "door", "place": 1})
    aioclient_mock.get("https://pics.example/door.jpg", content=b"JPEGDATA")
    with patch("homeassistant.components.camera.async_get_image", return_value=CamImage("image/jpeg", b"SNAP")):
        await hass.services.async_call(
            DOMAIN, "show_picture", {"entity_id": "camera.front_door", "seconds": 20, "tag": "door"}, blocking=True
        )
    await hass.services.async_call(
        DOMAIN, "show_picture", {"url": "https://pics.example/door.jpg", "title": "Door"}, blocking=True
    )
    posts = [c[2] for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/api/notify")]
    assert posts[0] == {"message": "", "picture": base64.b64encode(b"SNAP").decode(), "seconds": 20.0, "tag": "door"}
    assert posts[1]["picture"] == base64.b64encode(b"JPEGDATA").decode() and posts[1]["title"] == "Door"


async def test_show_weather_collects_the_numbers(hass: HomeAssistant, entry, aioclient_mock):
    from homeassistant.core import ServiceResponse, SupportsResponse
    from homeassistant.util import dt as dt_util

    aioclient_mock.post(f"{SERVER}/api/weather", json={"tag": "weather", "place": 1})
    hass.states.async_set("weather.home", "rainy", {"temperature": -1.4, "wind_speed": 18.0, "wind_speed_unit": "km/h"})
    hass.states.async_set("sun.sun", "below_horizon")
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)

    async def forecasts(call) -> ServiceResponse:
        if call.data["type"] == "hourly":
            fc = [{"datetime": (now + timedelta(hours=i)).isoformat(), "condition": "snowy", "temperature": -i,
                   "precipitation": 0.3, "is_daytime": False} for i in range(1, 12)]  # fmt: skip
        else:
            fc = [{"datetime": (now + timedelta(days=i)).isoformat(), "condition": "cloudy", "temperature": 2 + i,
                   "templow": -3} for i in range(7)]  # fmt: skip
        return {"weather.home": {"forecast": fc}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    await hass.services.async_call(DOMAIN, "show_weather", {"entity_id": "weather.home", "seconds": 60}, blocking=True)
    body = next(c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/api/weather"))
    assert body["condition"] == "rainy" and body["temperature"] == -1.4 and body["daytime"] is False
    assert body["wind_speed"] == 5.0 and body["wind_unit"] == "m/s"
    assert len(body["hours"]) == 8 and body["hours"][0]["condition"] == "snowy" and body["hours"][0]["daytime"] is False
    assert len(body["days"]) == 5 and body["high"] == 2 and body["low"] == -3
    assert body["seconds"] == 60


async def test_update_weather_shows_nothing_on_the_eo1(hass: HomeAssistant, entry, aioclient_mock):
    aioclient_mock.put(f"{SERVER}/api/weather", json={"ok": True})
    hass.states.async_set("weather.home", "snowy", {"temperature": -2.6})
    await hass.services.async_call(DOMAIN, "update_weather", {"entity_id": "weather.home"}, blocking=True)
    method, _, body, _ = next(c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/api/weather"))
    assert method.upper() == "PUT" and (body["condition"], body["temperature"]) == ("snowy", -2.6)


async def test_update_morning_page_sends_plans_and_weather(hass: HomeAssistant, entry, aioclient_mock):
    from homeassistant.core import ServiceResponse, SupportsResponse
    from homeassistant.util import dt as dt_util

    aioclient_mock.put(f"{SERVER}/api/morning", json={"ok": True, "events": 3})
    hass.states.async_set("weather.home", "rainy", {"temperature": 3.0})
    hass.states.async_set("calendar.emma", "off", {"friendly_name": "Emma"})
    hass.states.async_set("calendar.jonas", "off", {"friendly_name": "Jonas"})
    asked = []
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)

    async def forecasts(call) -> ServiceResponse:
        fc = [{"datetime": (now + timedelta(hours=i)).isoformat(), "condition": "snowy", "temperature": 1}
              for i in range(1, 60)]  # fmt: skip
        return {"weather.home": {"forecast": fc}}

    async def events(call) -> ServiceResponse:
        asked.append(call.data)
        found = {
            "calendar.emma": {"events": [
                {"start": "2026-12-29T12:30:00+00:00", "end": "2026-12-29T13:00:00+00:00", "summary": "Dentist",
                 "location": "Storgata 1"},
                {"start": "2026-12-29", "end": "2026-12-30", "summary": "Gym clothes"}]},
            "calendar.jonas": {"events": [
                {"start": "2026-12-29T17:00:00+00:00", "end": "2026-12-29T18:00:00+00:00", "summary": ""}]},
        }  # fmt: skip
        return {k: v for k, v in found.items() if k in call.data["entity_id"]}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("calendar", "get_events", events, supports_response=SupportsResponse.ONLY)
    both = {"calendars": ["calendar.emma", "calendar.jonas"], "weather": "weather.home"}
    await hass.services.async_call(DOMAIN, "update_morning_page", both, blocking=True)
    method, _, body, _ = next(c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/api/morning"))
    assert method.upper() == "PUT" and body["weather"]["condition"] == "rainy" and len(body["weather"]["hours"]) == 48
    dentist, gym, third = body["events"]
    assert (dentist["title"], dentist["calendar"], dentist["ink"]) == ("Dentist", "Emma", "blue")
    assert dentist["place"] == "Storgata 1" and dt_util.parse_datetime(dentist["start"]).utcoffset() is not None
    assert (gym["start"], gym["end"]) == ("2026-12-29", "2026-12-30")
    assert (third["title"], third["ink"]) == ("Jonas", "red")
    start, end = (dt_util.parse_datetime(asked[0][k]) for k in ("start_date_time", "end_date_time"))
    assert end - start == timedelta(days=4)

    sent = len(aioclient_mock.mock_calls)
    with pytest.raises(HomeAssistantError, match=r"calendar\.gone did not answer"):
        await hass.services.async_call(DOMAIN, "update_morning_page", {"calendars": ["calendar.gone"]}, blocking=True)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "update_morning_page", {}, blocking=True)
    assert len(aioclient_mock.mock_calls) == sent


async def test_show_sky_sends_where_and_when(hass: HomeAssistant, entry, aioclient_mock):
    aioclient_mock.post(f"{SERVER}/api/sky", json={"tag": "sky", "place": 1})
    hass.config.latitude, hass.config.longitude = 59.9, 10.7
    await hass.services.async_call(DOMAIN, "show_sky", {"direction": "north", "seconds": 60}, blocking=True)
    body = next(c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/api/sky"))
    assert (body["latitude"], body["longitude"], body["direction"]) == (59.9, 10.7, "north")
    assert body["seconds"] == 60 and body["now"][-6] in "+-"  # local time with its offset
