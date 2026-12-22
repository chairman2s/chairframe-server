"""Setting it up: the server first (it knows where the frame is), then the frame's access code."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AuthError, Eo1Error, Frame, Server
from .const import CONF_FRAME, CONF_FRAME_TOKEN, CONF_NOTIFY_KEY, CONF_SERVER, DEFAULT_SERVER, DOMAIN


class Eo1ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._frame_seen: str = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            base = user_input[CONF_SERVER].strip().rstrip("/")
            if not base.startswith(("http://", "https://")):
                base = "http://" + base
            await self.async_set_unique_id(base)
            self._abort_if_unique_id_configured()
            server = Server(async_get_clientsession(self.hass), base)
            try:
                status = await server.status()
            except Eo1Error:
                errors["base"] = "cannot_connect"
            else:
                self._data = {CONF_SERVER: base, CONF_NOTIFY_KEY: user_input.get(CONF_NOTIFY_KEY, "").strip()}
                self._frame_seen = _ip((status.get("frame") or {}).get("address"))
                return await self.async_step_frame()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SERVER, default=DEFAULT_SERVER): str,
                    vol.Optional(CONF_NOTIFY_KEY, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_frame(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input.get(CONF_FRAME, "").strip()
            token = user_input.get(CONF_FRAME_TOKEN, "").strip()
            if host and token:
                errors = await _check_frame(self.hass, host, token)
            if not errors:
                self._data.update({CONF_FRAME: host, CONF_FRAME_TOKEN: token})
                return self.async_create_entry(title="ChairFrame", data=self._data)
        return self.async_show_form(
            step_id="frame",
            description_placeholders={"seen": self._frame_seen or "nowhere yet"},
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_FRAME, default=self._frame_seen): str,
                    vol.Optional(CONF_FRAME_TOKEN, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_FRAME_TOKEN].strip()
            errors = await _check_frame(self.hass, entry.data[CONF_FRAME], token)
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_FRAME_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_FRAME_TOKEN): str}),
            errors=errors,
        )


def _ip(value: object) -> str:
    """The server's word for where the frame is: used only if it is a plain IP address (it ends up in the form)."""
    try:
        return str(ipaddress.ip_address(str(value)))
    except ValueError:
        return ""


async def _check_frame(hass, host: str, token: str) -> dict[str, str]:
    try:
        await Frame(async_get_clientsession(hass), host, token).status()
    except AuthError:
        return {"base": "invalid_auth"}
    except Eo1Error:
        return {"base": "cannot_connect_frame"}
    return {}
