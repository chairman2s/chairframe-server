"""The frames ChairFrame-Server plays to, each as a device (what plays, albums, notifications, pages), and the EO1's own
agent (screen)."""

from __future__ import annotations

import base64
from datetime import timedelta
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from . import wake
from .api import Eo1Error, Frame, Server
from .const import CONF_FRAME, CONF_FRAME_TOKEN, CONF_NOTIFY_KEY, CONF_SERVER, DOMAIN, EO1, LANDSCAPE
from .coordinator import Eo1ConfigEntry, Eo1Data, FrameCoordinator, ServerCoordinator
from .entity import server_id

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
SERVICE_MORNING = "update_morning_page"
SERVICE_SKY = "show_sky"
SERVICE_QR = "show_qr_code"
SERVICE_PAGE = "show_page"
SERVICE_CLEAR_PAGE = "clear_page"
MAX_PICTURE_BYTES = 10 * 1024 * 1024
PENS = ("blue", "red", "green", "black")  # the calendars' colours on paper, in the order they are given
ATTR_ENTRY = "config_entry_id"
ATTR_DEVICE = "device"

NOTIFY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_DEVICE): cv.string,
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
        vol.Optional(ATTR_DEVICE): cv.string,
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
        vol.Optional(ATTR_DEVICE): cv.string,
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
MORNING_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTRY): cv.string,
            vol.Optional(ATTR_DEVICE): cv.string,
            vol.Optional("calendars"): cv.entities_domain("calendar"),
            vol.Optional("weather"): cv.entity_domain("weather"),
        }
    ),
    cv.has_at_least_one_key("calendars", "weather"),
)
SKY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Optional("direction"): vol.In(["north", "east", "south", "west"]),
        vol.Optional("location"): vol.All(cv.string, vol.Length(max=60)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
        vol.Optional("urgent"): cv.boolean,
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
CLEAR_SCHEMA = vol.Schema(
    {vol.Optional(ATTR_ENTRY): cv.string, vol.Optional(ATTR_DEVICE): cv.string, vol.Optional("tag"): cv.string}
)
QR_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Optional("album"): vol.All(cv.string, vol.Length(min=1, max=60)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=3600)),
    }
)
PAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_DEVICE, default=LANDSCAPE): cv.string,
        vol.Required("url"): vol.All(cv.url, vol.Match(r"^https?://"), vol.Length(max=500)),
        vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(min=5, max=604800)),
        vol.Optional("tag"): vol.All(cv.string, vol.Length(max=100)),
    }
)
CLEAR_PAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY): cv.string,
        vol.Optional(ATTR_DEVICE, default=LANDSCAPE): cv.string,
        vol.Optional("tag"): cv.string,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    def _entry(call: ServiceCall) -> Eo1ConfigEntry:
        entries = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)]
        if ATTR_ENTRY in call.data:
            entries = [e for e in entries if e.entry_id == call.data[ATTR_ENTRY]]
        if len(entries) != 1:
            raise ServiceValidationError("choose the frame: config_entry_id")
        return entries[0]

    def _frame(call: ServiceCall) -> tuple[Eo1ConfigEntry, str]:
        """The frame an action is for: a device in Home Assistant, or its id on the server. The EO1 if not said."""
        wanted = call.data.get(ATTR_DEVICE, EO1)
        chosen = dr.async_get(hass).async_get(wanted)
        if chosen is None:
            return _entry(call), wanted
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            if (device := server_id(entry, chosen.identifiers)) is not None:
                return entry, device
        raise ServiceValidationError(f"{chosen.name_by_user or chosen.name} is not a frame that is set up here")

    def _notified(call: ServiceCall) -> tuple[Server, str]:
        """The frame to show a notification on. Asks what the server said it can: an older one would take the
        notification, and show it on the EO1."""
        entry, device = _frame(call)
        shown = entry.runtime_data.server_coordinator.data.get(device)
        if device != EO1 and shown and (why := (shown.view.get("cannot") or {}).get("notifications")):
            raise ServiceValidationError(f"{shown.view.get('name') or device} cannot show notifications: {why}")
        return entry.runtime_data.server, device

    async def show(call: ServiceCall) -> None:
        server, device = _notified(call)
        fields = {k: v for k, v in call.data.items() if k not in (ATTR_ENTRY, ATTR_DEVICE, "message")}
        try:
            await server.notify(call.data["message"], device, **fields)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def show_qr(call: ServiceCall) -> None:
        server, device = _notified(call)
        try:
            await server.show_qr(device, **{k: v for k, v in call.data.items() if k in ("album", "seconds")})
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_QR, show_qr, schema=QR_SCHEMA)

    async def clear(call: ServiceCall) -> None:
        if ATTR_DEVICE in call.data:
            entry, device = _frame(call)
        else:
            entry, device = _entry(call), None  # on every frame
        try:
            await entry.runtime_data.server.clear(call.data.get("tag"), device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def picture(call: ServiceCall) -> None:
        server, device = _notified(call)
        data = await _picture(hass, call)
        other = (ATTR_ENTRY, ATTR_DEVICE, "entity_id", "url", "message")
        fields = {k: v for k, v in call.data.items() if k not in other}
        try:
            await server.notify(call.data.get("message", ""), device, picture=base64.b64encode(data).decode(), **fields)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_NOTIFY, show, schema=NOTIFY_SCHEMA)

    async def weather(call: ServiceCall) -> None:
        server, device = _notified(call)
        payload = await _weather(hass, call, call.data["entity_id"])
        try:
            await server.weather(payload, device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def update_weather(call: ServiceCall) -> None:
        payload = await _weather(hass, call, call.data["entity_id"])
        try:
            await _entry(call).runtime_data.server.update_weather(payload)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def update_morning_page(call: ServiceCall) -> None:
        if ATTR_DEVICE in call.data:
            entry, device = _frame(call)
        else:
            entry, device = _entry(call), None  # for every frame
        payload: dict[str, Any] = {}
        if entity_id := call.data.get("weather"):
            payload["weather"] = await _weather(hass, call, entity_id, hours=48, days=8)
        if "calendars" in call.data:
            payload["events"] = await _events(hass, call.data["calendars"])
        try:
            await entry.runtime_data.server.update_morning_page(payload, device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_MORNING, update_morning_page, schema=MORNING_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_UPDATE_WEATHER, update_weather, schema=UPDATE_WEATHER_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PICTURE, picture, schema=PICTURE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_WEATHER, weather, schema=WEATHER_SCHEMA)

    async def sky(call: ServiceCall) -> None:
        server, device = _notified(call)
        payload = {
            "location": hass.config.location_name or "",
            **{k: v for k, v in call.data.items() if k not in (ATTR_ENTRY, ATTR_DEVICE)},
            # where the home is goes to the server on the LAN, and no further: the sky is computed there
            "latitude": hass.config.latitude,
            "longitude": hass.config.longitude,
            "now": dt_util.now().isoformat(),
        }
        try:
            await server.sky(payload, device)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    hass.services.async_register(DOMAIN, SERVICE_SKY, sky, schema=SKY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR, clear, schema=CLEAR_SCHEMA)

    def _page_frame(call: ServiceCall) -> tuple[Server, str]:
        entry, device = _frame(call)
        if device == EO1:
            raise ServiceValidationError("the EO1 cannot show a page: choose another frame")
        return entry.runtime_data.server, device

    async def show_page(call: ServiceCall) -> None:
        try:
            server, device = _page_frame(call)
            fields = {k: v for k, v in call.data.items() if k not in (ATTR_ENTRY, ATTR_DEVICE)}
            await server.show_page(device, **fields)
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e

    async def clear_page(call: ServiceCall) -> None:
        try:
            server, device = _page_frame(call)
            await server.clear_page(device, call.data.get("tag"))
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


async def _events(hass: HomeAssistant, calendars: list[str]) -> list[dict]:
    """What is in the calendars from today and three days on: tomorrow's page is made early, and says what comes the
    day after. One that does not answer stops it all: a page without someone's plans looks like a free day."""
    start = dt_util.start_of_local_day()
    try:
        r = await hass.services.async_call(
            "calendar",
            "get_events",
            {
                "entity_id": calendars,
                "start_date_time": start.isoformat(),
                "end_date_time": (start + timedelta(days=4)).isoformat(),
            },
            blocking=True,
            return_response=True,
        )
    except HomeAssistantError as e:
        raise HomeAssistantError(f"cannot read the calendars: {e}") from e
    events = []
    for n, entity_id in enumerate(calendars):
        if entity_id not in (r or {}):
            raise HomeAssistantError(f"{entity_id} did not answer")
        state = hass.states.get(entity_id)
        name = state.name if state else entity_id.partition(".")[2]
        for e in r[entity_id].get("events") or []:
            day = len(e["start"]) == 10  # all day: dates, the last one not included
            events.append(
                {
                    "title": (e.get("summary") or name)[:200],
                    "start": e["start"] if day else _local(e["start"]),
                    "end": e["end"] if day else _local(e["end"]),
                    "calendar": name[:40],
                    "place": (e.get("location") or "")[:200],
                    "ink": PENS[n % len(PENS)],
                }
            )
    return events[:500]


async def _weather(hass: HomeAssistant, call: ServiceCall, entity_id: str, hours: int = 8, days: int = 5) -> dict:
    """The numbers for the server's weather picture, from a weather entity and its forecasts."""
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

    by_hour = []
    for f in await _forecast(hass, entity_id, "hourly"):
        t, temp = _local(f.get("datetime")), _num(f.get("temperature"))
        if t and temp is not None and t > now.isoformat()[:13]:
            by_hour.append({"time": t, "condition": f.get("condition") or state.state, "temperature": temp,
                            "precipitation": _num(f.get("precipitation")), "daytime": f.get("is_daytime")})  # fmt: skip
    by_day = []
    for f in await _forecast(hass, entity_id, "daily"):
        t, high = _local(f.get("datetime")), _num(f.get("temperature"))
        if t and high is not None:
            by_day.append({"time": t, "condition": f.get("condition") or "cloudy", "high": high,
                           "low": _num(f.get("templow")), "precipitation": _num(f.get("precipitation"))})  # fmt: skip
    today = next((d for d in by_day if d["time"][:10] == now.date().isoformat()), None)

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
        "hours": by_hour[:hours],
        "days": by_day[:days],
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
    wake.follow(hass, entry)

    @callback
    def follow() -> None:
        _follow_the_server(hass, entry)

    follow()
    entry.async_on_unload(server_coordinator.async_add_listener(follow))
    return True


@callback
def _follow_the_server(hass: HomeAssistant, entry: Eo1ConfigEntry) -> None:
    """A frame renamed on the server's Devices page gets that name here too; one removed there goes away."""
    coordinator = entry.runtime_data.server_coordinator
    if not coordinator.last_update_success or coordinator.listed is None:
        return
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        id_ = server_id(entry, device.identifiers)
        if id_ is None or id_ == EO1:
            continue
        if id_ not in coordinator.listed:
            registry.async_remove_device(device.id)
        elif (shown := coordinator.data.get(id_)) and shown.view.get("name") not in (None, "", device.name):
            registry.async_update_device(device.id, name=shown.view["name"])


async def async_unload_entry(hass: HomeAssistant, entry: Eo1ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
