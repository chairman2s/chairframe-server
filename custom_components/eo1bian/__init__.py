"""The EO1 frame: ChairFrame-Server (what plays, albums, notifications) and the frame's own agent (screen)."""

from __future__ import annotations

import base64

import aiohttp
import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import Eo1Error, Frame, Server
from .const import CONF_FRAME, CONF_FRAME_TOKEN, CONF_NOTIFY_KEY, CONF_SERVER, DOMAIN
from .coordinator import Eo1ConfigEntry, Eo1Data, FrameCoordinator, ServerCoordinator

PLATFORMS = [
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.IMAGE,
    Platform.LIGHT,
    Platform.NOTIFY,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_NOTIFY = "show_notification"
SERVICE_CLEAR = "clear_notification"
SERVICE_PICTURE = "show_picture"
SERVICE_WEATHER = "show_weather"
SERVICE_UPDATE_WEATHER = "update_weather"
SERVICE_SKY = "show_sky"
SERVICE_PAGE = "show_page"
SERVICE_CLEAR_PAGE = "clear_page"
FIRST_LANDSCAPE = "landscape"  # the device that is always there (docs/play.md)
MAX_PICTURE_BYTES = 10 * 1024 * 1024
ATTR_ENTRY = "config_entry_id"

NOTIFY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Required("message"): vol.All(cv.string, vol.Length(min=1, max=1000)),
        vol.Optional("title"): vol.All(cv.string, vol.Length(max=200)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
        vol.Optional("urgent"): cv.boolean,
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
PICTURE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Exclusive("entity_id", "source"): cv.entity_domain(["camera", "image"]),
        vol.Exclusive("url", "source"): vol.All(cv.url, vol.Match(r"^https?://")),
        vol.Optional("title"): vol.All(cv.string, vol.Length(max=200)),
        vol.Optional("message"): vol.All(cv.string, vol.Length(max=1000)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
        vol.Optional("urgent"): cv.boolean,
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
WEATHER_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Required("entity_id"): cv.entity_domain("weather"),
        vol.Optional("location"): vol.All(cv.string, vol.Length(max=60)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
        vol.Optional("urgent"): cv.boolean,
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
UPDATE_WEATHER_SCHEMA = vol.Schema(
    {vol.Optional(ATTR_ENTRY): cv.string, vol.Required("entity_id"): cv.entity_domain("weather")}
)
SKY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional("direction"): vol.In(["north", "east", "south", "west"]),
        vol.Optional("location"): vol.All(cv.string, vol.Length(max=60)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
        vol.Optional("urgent"): cv.boolean,
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
CLEAR_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY): cv.string, vol.Optional("tag"): cv.string})
PAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional("device", default=FIRST_LANDSCAPE): cv.string,
        vol.Required("url"): vol.All(cv.url, vol.Match(r"^https?://"), vol.Length(max=500)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=604800)),
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
CLEAR_PAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional("device", default=FIRST_LANDSCAPE): cv.string,
        vol.Optional("tag"): cv.string,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def _server(call: ServiceCall) -> Server:
        entries = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)]
        if ATTR_ENTRY in call.data:
            entries = [e for e in entries if e.entry_id == call.data[ATTR_ENTRY]]
        if len(entries) != 1:
            raise ServiceValidationError("choose the frame: config_entry_id")
        return entries[0].runtime_data.server

    async def show(call: ServiceCall) -> None:
        fields = {k: v for k, v in call.data.items() if k not in (ATTR_ENTRY, "message")}
        try:
            await (await _server(call)).notify(call.data["message"], **fields)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def clear(call: ServiceCall) -> None:
        try:
            await (await _server(call)).clear(call.data.get("tag"))
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def picture(call: ServiceCall) -> None:
        data = await _picture(hass, call)
        fields = {k: v for k, v in call.data.items() if k not in (ATTR_ENTRY, "entity_id", "url", "message")}
        try:
            await (await _server(call)).notify(
                call.data.get("message", ""), picture=base64.b64encode(data).decode(), **fields
            )
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_NOTIFY, show, schema=NOTIFY_SCHEMA)

    async def weather(call: ServiceCall) -> None:
        payload = await _weather(hass, call)
        try:
            await (await _server(call)).weather(payload)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def update_weather(call: ServiceCall) -> None:
        payload = await _weather(hass, call)
        try:
            await (await _server(call)).update_weather(payload)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_UPDATE_WEATHER, update_weather, schema=UPDATE_WEATHER_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PICTURE, picture, schema=PICTURE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_WEATHER, weather, schema=WEATHER_SCHEMA)

    async def sky(call: ServiceCall) -> None:
        payload = {
            "location": hass.config.location_name or "",
            **{k: v for k, v in call.data.items() if k != ATTR_ENTRY},
            # where the home is goes to the server on the LAN, and no further: the sky is computed there
            "latitude": hass.config.latitude,
            "longitude": hass.config.longitude,
            "now": dt_util.now().isoformat(),
        }
        try:
            await (await _server(call)).sky(payload)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_SKY, sky, schema=SKY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR, clear, schema=CLEAR_SCHEMA)

    async def show_page(call: ServiceCall) -> None:
        try:
            await (await _server(call)).show_page(**{k: v for k, v in call.data.items() if k != ATTR_ENTRY})
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def clear_page(call: ServiceCall) -> None:
        try:
            await (await _server(call)).clear_page(call.data["device"], call.data.get("tag"))
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_PAGE, show_page, schema=PAGE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_PAGE, clear_page, schema=CLEAR_PAGE_SCHEMA)
    return True


async def _picture(hass: HomeAssistant, call: ServiceCall) -> bytes:
    """The picture to show: a camera's snapshot, an image entity's picture, or one fetched from a URL."""
    if entity_id := call.data.get("entity_id"):
        try:
            if entity_id.startswith("camera."):
                from homeassistant.components.camera import async_get_image as get
            else:
                from homeassistant.components.image import async_get_image as get
            content = (await get(hass, entity_id)).content
        except HomeAssistantError as e:
            raise HomeAssistantError(f"no picture from {entity_id}: {e}") from e
    elif url := call.data.get("url"):
        try:
            async with async_get_clientsession(hass).get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                r.raise_for_status()
                content = await r.content.read(MAX_PICTURE_BYTES + 1)
        except (aiohttp.ClientError, TimeoutError) as e:
            raise HomeAssistantError(f"cannot fetch {url}: {e}") from e
    else:
        raise ServiceValidationError("give a camera or image entity, or a url")
    if len(content) > MAX_PICTURE_BYTES:
        raise ServiceValidationError("the picture is larger than 10 MB")
    return content


async def _forecast(hass: HomeAssistant, entity_id: str, kind: str) -> list[dict]:
    """The weather entity's forecast of this kind; empty when it has none."""
    try:
        r = await hass.services.async_call(
            "weather", "get_forecasts", {"entity_id": entity_id, "type": kind}, blocking=True, return_response=True
        )
    except HomeAssistantError:
        return []
    return list(((r or {}).get(entity_id) or {}).get("forecast") or [])


def _local(value: str | None) -> str | None:
    t = dt_util.parse_datetime(value) if value else None
    return dt_util.as_local(t).isoformat() if t else None


def _num(value) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


async def _weather(hass: HomeAssistant, call: ServiceCall) -> dict:
    """The numbers for the server's weather picture, from a weather entity and its forecasts."""
    entity_id = call.data["entity_id"]
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        raise ServiceValidationError(f"{entity_id} has no weather right now")
    a = state.attributes
    now = dt_util.now()
    sun = hass.states.get("sun.sun")
    daytime = sun.state == "above_horizon" if sun else 7 <= now.hour < 19

    wind, wind_unit = _num(a.get("wind_speed")), a.get("wind_speed_unit") or "m/s"
    if wind is not None and wind_unit == "km/h":  # m/s, as Norwegian forecasts give it
        wind, wind_unit = wind / 3.6, "m/s"

    hours = []
    for f in await _forecast(hass, entity_id, "hourly"):
        t, temp = _local(f.get("datetime")), _num(f.get("temperature"))
        if t and temp is not None and t > now.isoformat()[:13]:
            hours.append({"time": t, "condition": f.get("condition") or state.state, "temperature": temp,
                          "precipitation": _num(f.get("precipitation")), "daytime": f.get("is_daytime")})  # fmt: skip
    days = []
    for f in await _forecast(hass, entity_id, "daily"):
        t, high = _local(f.get("datetime")), _num(f.get("temperature"))
        if t and high is not None:
            days.append({"time": t, "condition": f.get("condition") or "cloudy", "high": high,
                         "low": _num(f.get("templow")), "precipitation": _num(f.get("precipitation"))})  # fmt: skip
    today = next((d for d in days if d["time"][:10] == now.date().isoformat()), None)

    payload = {
        "condition": state.state,
        "temperature": _num(a.get("temperature")) or 0.0,
        "now": now.isoformat(),
        "location": call.data.get("location", hass.config.location_name or ""),
        "daytime": daytime,
        "high": today["high"] if today else None,
        "low": today["low"] if today else None,
        "wind_speed": wind,
        "wind_unit": wind_unit,
        "hours": hours[:8],
        "days": days[:5],
    }
    for k in ("seconds", "urgent", "tag"):
        if k in call.data:
            payload[k] = call.data[k]
    return payload


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    server = Server(session, entry.data[CONF_SERVER], entry.data.get(CONF_NOTIFY_KEY, ""))
    server_coordinator = ServerCoordinator(hass, entry, server)
    await server_coordinator.async_config_entry_first_refresh()
    data = Eo1Data(server, server_coordinator)

    host = entry.data.get(CONF_FRAME)
    token = entry.data.get(CONF_FRAME_TOKEN)
    if host and token:
        data.frame = Frame(session, host, token)
        data.frame_coordinator = FrameCoordinator(hass, entry, data.frame)
        # not first_refresh: a frame that is away must not hold up the server's entities; its own show
        # unavailable until it answers
        await data.frame_coordinator.async_refresh()

    entry.runtime_data = data
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Eo1ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
