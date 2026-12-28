"""Clients for ChairFrame-Server (docs/web-api.md, docs/notifications.md) and the frame's own agent (port 2324)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import AGENT_PORT, EO1

TIMEOUT = aiohttp.ClientTimeout(total=10)


# what the server's pictures look like (src/chairframe/app.py); anything else is not fetched: "base + url" with a
# url like "@other.host/x" would go to another host
MEDIA_PATH = re.compile(r"/media/(?:img|note|occ/img)/[0-9a-f]{20}(?:\.poster)?\.jpg")


def media_url(base: str, path: object) -> str | None:
    return base + path if isinstance(path, str) and MEDIA_PATH.fullmatch(path) else None


def _of(device: str) -> str:
    """Which frame a request is about. The EO1 is what the server takes without it, also an older server."""
    return "" if device == EO1 else f"?device={quote(device, safe='')}"


class Eo1Error(Exception):
    """The server or the frame could not be reached, or said no."""


class NotFound(Eo1Error):
    """The server does not know this device, or is older than devices."""


class AuthError(Eo1Error):
    """A key or access code was refused."""


class Server:
    def __init__(self, session: aiohttp.ClientSession, base: str, notify_key: str = "") -> None:
        self._session = session
        self.base = base.rstrip("/")
        self._key = notify_key

    async def _call(self, method: str, path: str, json: Any = None, auth: bool = False) -> Any:
        headers = {"Authorization": f"Bearer {self._key}"} if auth else {}
        try:
            async with self._session.request(
                method, self.base + path, json=json, headers=headers, timeout=TIMEOUT
            ) as r:
                if r.status in (401, 403):
                    raise AuthError(f"{path}: the notification key was refused")
                if r.status == 503 and auth:
                    raise AuthError("notifications are off on the server: set NOTIFY_KEY there")
                if r.status >= 400:
                    error = NotFound if r.status == 404 else Eo1Error
                    raise error(f"{path}: {r.status} {await r.text()}")
                return await r.json()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise Eo1Error(f"cannot reach ChairFrame-Server at {self.base}: {e}") from e

    async def devices(self) -> list[dict[str, Any]]:
        """The frames the server plays to, the EO1 among them."""
        return (await self._call("GET", "/api/ui/devices"))["devices"]

    async def status(self, device: str = EO1) -> dict[str, Any]:
        return await self._call("GET", "/api/ui/status" + _of(device))

    async def next(self, device: str = EO1) -> None:
        await self._call("POST", "/api/now/next" + _of(device))

    async def prev(self, device: str = EO1) -> None:
        await self._call("POST", "/api/now/prev" + _of(device))

    async def set_album(self, name: str, enabled: bool, device: str = EO1) -> None:
        await self._call("POST", f"/api/ui/albums/{quote(name, safe='')}{_of(device)}", {"enabled": enabled})

    async def set_settings(self, settings: dict[str, Any], device: str = EO1) -> None:
        await self._call("PUT", "/api/ui/settings" + _of(device), settings)

    async def notify(self, message: str, device: str = EO1, **fields: Any) -> dict[str, Any]:
        body = {"message": message, **{k: v for k, v in fields.items() if v is not None}}
        return await self._call("POST", "/api/notify" + _of(device), body, auth=True)

    async def weather(self, payload: dict[str, Any], device: str = EO1) -> dict[str, Any]:
        return await self._call("POST", "/api/weather" + _of(device), payload, auth=True)

    async def update_weather(self, payload: dict[str, Any]) -> None:
        """For the clock and weather on the player page; nothing shows on the EO1."""
        await self._call("PUT", "/api/weather", payload, auth=True)

    async def update_morning_page(self, payload: dict[str, Any], device: str | None = None) -> None:
        """Weather and events for the morning page on e-ink frames: every one's, or one frame's."""
        await self._call("PUT", "/api/morning" + (_of(device) if device else ""), payload, auth=True)

    async def sky(self, payload: dict[str, Any], device: str = EO1) -> dict[str, Any]:
        return await self._call("POST", "/api/sky" + _of(device), payload, auth=True)

    async def clear(self, tag: str | None = None, device: str | None = None) -> None:
        """Without a device: on every frame."""
        path = "/api/notify" + (f"/{quote(tag, safe='')}" if tag else "")
        query = f"?device={quote(device, safe='')}" if device else ""
        await self._call("DELETE", path + query, auth=True)

    async def show_page(self, device: str, url: str, **fields: Any) -> None:
        """A web page on an Android frame instead of its pictures."""
        await self._call("PUT", f"/api/devices/{quote(device, safe='')}/page", {"url": url, **fields}, auth=True)

    async def clear_page(self, device: str, tag: str | None = None) -> None:
        query = f"?tag={quote(tag, safe='')}" if tag else ""
        await self._call("DELETE", f"/api/devices/{quote(device, safe='')}/page{query}", auth=True)

    async def show_qr(self, device: str, **fields: Any) -> None:
        """The code that lets a phone add photos, on the frame's screen."""
        await self._call("POST", f"/api/ui/devices/{quote(device, safe='')}/qr", fields or None)

    async def show_now(self, device: str) -> None:
        """A frame that sleeps between pictures gets its picture as soon as it is awake (wake.py)."""
        await self._call("POST", f"/api/ui/devices/{quote(device, safe='')}/show")

    async def image(self, path: str) -> bytes:
        url = media_url(self.base, path)
        if url is None:
            raise Eo1Error(f"not a picture of the server's: {path!r}")
        try:
            async with self._session.get(url, timeout=TIMEOUT) as r:
                r.raise_for_status()
                return await r.read()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise Eo1Error(f"cannot fetch {url}: {e}") from e


class Frame:
    """eo1bian's agent: GET /?cmd=...&token=... (its access code can only go in the query)."""

    def __init__(self, session: aiohttp.ClientSession, host: str, token: str) -> None:
        self._session = session
        self.host = host
        self._token = token

    @property
    def _url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{AGENT_PORT}/"

    async def _get(self, cmd: str, **params: Any) -> aiohttp.ClientResponse:
        q = {"cmd": cmd, "token": self._token, **{k: str(v) for k, v in params.items()}}
        try:
            r = await self._session.get(self._url, params=q, timeout=TIMEOUT)
        except (aiohttp.ClientError, TimeoutError) as e:
            raise Eo1Error(f"cannot reach the frame at {self.host}: {e.__class__.__name__}") from e
        if r.status == 403:
            r.release()
            raise AuthError("the frame refused the access code")
        if r.status >= 400:
            text = await r.text()
            raise Eo1Error(f"the frame: {cmd}: {r.status} {text[:200]}")
        return r

    async def cmd(self, cmd: str, **params: Any) -> dict[str, Any]:
        async with await self._get(cmd, **params) as r:
            return await r.json(content_type=None)

    async def status(self) -> dict[str, Any]:
        return await self.cmd("status")

    async def screenshot(self, width: int = 540) -> bytes:
        async with await self._get("screenshot", w=width, q=80) as r:
            return await r.read()
