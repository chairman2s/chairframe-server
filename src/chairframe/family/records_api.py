"""History, backup and reminders over HTTP (docs/family-more.md)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .access import Access, Device
from .api import _body, _json, _object, _saving
from .backup import MAX_BYTES, Backup, BadFile, NotNow
from .history import CannotUndo, History, NotThere
from .reminders import Reminders

MAX_ENTRIES = 200


def router(access: Access, history: History, backup: Backup, reminders: Reminders) -> APIRouter:
    api = APIRouter(prefix="/api/family")
    ours = Depends(access.guard)

    @api.get("/history", dependencies=[ours])
    def entries(before: int | None = None, limit: int = 50) -> Response:
        if before is not None and not 0 <= before < 2**62:
            raise HTTPException(422, "before: a revision")
        return _json({"entries": history.entries(before, max(1, min(MAX_ENTRIES, limit)))})

    @api.post("/history/restore")
    async def restore(request: Request, device: Device | None = ours) -> Response:
        rev = (await _object(request, 4096)).get("rev")
        if not isinstance(rev, int) or isinstance(rev, bool) or not 0 < rev < 2**62:
            raise HTTPException(422, "rev: the revision of the change to take back")

        def save() -> Response:
            try:
                return _json({"ok": True, "rev": history.restore(rev, *_who(device))})
            except NotThere as e:
                raise HTTPException(404, str(e)) from None
            except CannotUndo as e:
                raise HTTPException(409, str(e)) from None

        return await _saving(save)

    @api.get("/backup", dependencies=[ours])
    def download() -> Response:
        data, name = backup.make()
        headers = {"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{name}"'}
        return Response(data, media_type="application/json", headers=headers)

    @api.post("/backup")
    async def put_back(request: Request, device: Device | None = ours) -> Response:
        raw = await _body(request, MAX_BYTES)

        def save() -> Response:
            try:
                return _json(backup.put_back(raw, *_who(device)))
            except BadFile as e:
                raise HTTPException(422, str(e)) from None
            except NotNow as e:
                raise HTTPException(503, str(e)) from None
            except OSError:
                raise HTTPException(503, "no copy of the present could be made, so nothing was changed") from None

        return await _saving(save)

    @api.get("/reminders", dependencies=[ours])
    def upcoming() -> Response:
        return _json({"reminders": reminders.upcoming()})

    return api


def _who(device: Device | None) -> tuple[str, str]:
    """The client an edit is by, and what the history calls them."""
    return (f"device:{device.id}", device.name) if device else ("device:", "")
