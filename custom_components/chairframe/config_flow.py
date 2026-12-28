"""Setting it up: the server first (it knows where the frame is), then the frame's access code, then the family calendar
where there is one. The calendar can also be let in later, or taken away, under Configure."""

from __future__ import annotations

import contextlib
import ipaddress
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AuthError, Eo1Error, Frame, NotFound, Server
from .const import (
    CONF_FAMILY_TOKEN,
    CONF_FRAME,
    CONF_FRAME_TOKEN,
    CONF_NOTIFY_KEY,
    CONF_SERVER,
    DEFAULT_SERVER,
    DOMAIN,
)
from .family import FamilyApi, NotSetUp, remove_entities


class _CalendarStep:
    """The step that shows a code, for a person to type on a screen the calendar has let in already."""

    _asked: tuple[str, str] | None = None

    def _calendar(self) -> FamilyApi:
        raise NotImplementedError

    async def _let_in(self, token: str) -> ConfigFlowResult:
        raise NotImplementedError

    async def async_step_calendar(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        api = self._calendar()
        try:
            if self._asked and user_input is not None:
                try:
                    if token := await api.answered(*self._asked):
                        return await self._let_in(token)
                    errors["base"] = "not_let_in_yet"
                except NotFound:
                    self._asked, errors["base"] = None, "code_too_old"
            if self._asked is None:
                self._asked = await api.ask()
        except NotSetUp:
            return self.async_abort(reason="no_calendar")
        except Eo1Error:
            if self._asked is None:
                return self.async_abort(reason="cannot_connect")
            errors["base"] = "cannot_connect"
        return self.async_show_form(
            step_id="calendar",
            description_placeholders={"code": self._asked[0], "url": f"{api.base}/family"},
            data_schema=vol.Schema({}),
            errors=errors,
        )


class Eo1ConfigFlow(_CalendarStep, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return Eo1OptionsFlow()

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
                if await self._has_calendar():
                    return await self.async_step_family()
                return await self.async_step_without()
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

    async def async_step_family(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="family", menu_options=["calendar", "without"])

    async def _has_calendar(self) -> bool:
        try:
            return await self._calendar().set_up()
        except Eo1Error:  # an older server, or it does not answer to this name
            return False

    def _calendar(self) -> FamilyApi:
        return FamilyApi(self.hass, self._data[CONF_SERVER])

    async def _let_in(self, token: str) -> ConfigFlowResult:
        self._data[CONF_FAMILY_TOKEN] = token
        return await self.async_step_without()

    async def async_step_without(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_create_entry(title="ChairFrame", data=self._data)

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


class Eo1OptionsFlow(_CalendarStep, OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if CONF_FAMILY_TOKEN in self.config_entry.data:
            return self.async_show_menu(step_id="init", menu_options=["calendar", "forget"])
        return await self.async_step_calendar()

    def _calendar(self) -> FamilyApi:
        return FamilyApi(self.hass, self.config_entry.data[CONF_SERVER])

    async def _let_in(self, token: str) -> ConfigFlowResult:
        await self._leave()  # let in once more: the old cookie is of no use
        return self._save(self.config_entry.data | {CONF_FAMILY_TOKEN: token})

    async def async_step_forget(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self._leave()
        remove_entities(self.hass, self.config_entry)
        return self._save({k: v for k, v in self.config_entry.data.items() if k != CONF_FAMILY_TOKEN})

    async def _leave(self) -> None:
        if token := self.config_entry.data.get(CONF_FAMILY_TOKEN):
            with contextlib.suppress(Eo1Error):  # taken out already, or the only one that is in
                await FamilyApi(self.hass, self.config_entry.data[CONF_SERVER], token).leave()

    def _save(self, data: Mapping[str, Any]) -> ConfigFlowResult:
        self.hass.config_entries.async_update_entry(self.config_entry, data=dict(data))
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        return self.async_create_entry(data=dict(self.config_entry.options))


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
