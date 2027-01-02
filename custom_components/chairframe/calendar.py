"""The family calendar as a calendar in Home Assistant: read, make, change and delete events, repeating ones too."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEntityFeature, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Eo1Error
from .coordinator import Eo1ConfigEntry
from .family import MAX_DAYS, MAX_WINDOWS, FamilyEntity, zone

LATER_TOO = "THISANDFUTURE"
_DATE = re.compile(r"\d{4}-\d\d-\d\d")
_TEXTS = {"title": "summary", "location": "location", "notes": "description"}  # the server's name, Home Assistant's


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    add([FamilyCalendar(entry.runtime_data.family, entry, "calendar")])


class FamilyCalendar(FamilyEntity, CalendarEntity):
    """`uid` is the event's key on the server; `recurrence_id` the date the occurrence has in the pattern."""

    _attr_name = None
    _attr_supported_features = (
        CalendarEntityFeature.CREATE_EVENT | CalendarEntityFeature.DELETE_EVENT | CalendarEntityFeature.UPDATE_EVENT
    )

    @property
    def event(self) -> CalendarEvent | None:
        """What is on now, or comes next."""
        if (data := self.coordinator.data) is None:
            return None
        now = dt_util.now()
        found = (_event(e, data.tz) for e in data.view["events"])
        return next((e for e in found if e.end_datetime_local > now), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        # A day wider: the household may be in another zone than Home Assistant. What does not belong goes below.
        first, last = start_date.date() - timedelta(days=1), end_date.date() + timedelta(days=2)
        found: dict[str, CalendarEvent] = {}
        for _ in range(MAX_WINDOWS):
            if first >= last:
                break
            to = min(last, first + timedelta(days=MAX_DAYS))
            try:
                view = await self.coordinator.api.view(first, to)
            except Eo1Error as e:
                raise HomeAssistantError(str(e)) from e
            tz = await zone(view)
            found |= {e["id"]: _event(e, tz) for e in view["events"]}
            first = to
        return [
            e
            for e in found.values()
            if e.start_datetime_local < end_date
            and (e.end_datetime_local > start_date or e.start_datetime_local >= start_date)
        ]

    async def async_create_event(self, **kwargs: Any) -> None:
        new = await self._said(kwargs)
        await self.coordinator.edit({"coll": "events", "key": _key(), "set": new})

    async def async_update_event(
        self, uid: str, event: dict[str, Any], recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        """Sends only what is different, so that what somebody else changes at the same time stays theirs."""
        _ours(uid)
        new, day = await self._said(event), _day(recurrence_id)
        shown = await self._shown(uid, day)
        if shown and new.get("rrule") == shown.get("rrule"):
            new.pop("rrule", None)
        if shown and (day or not shown["repeats"]):  # of a whole series we have only seen single dates
            new = {k: v for k, v in new.items() if k in ("start", "end", "all_day") or v != shown.get(k, "")}
            if all(new[k] == shown[k] for k in ("start", "end", "all_day")):
                for k in ("start", "end", "all_day"):
                    del new[k]
        if day and recurrence_range != LATER_TOO:
            new.pop("rrule", None)  # is for the whole series
            op = {"coll": "overrides", "key": f"{uid}@{day}", "set": new}
        elif day:
            op = {"coll": "events", "key": uid, "split": day, "to": _key(), "set": new}
        else:
            op = {"coll": "events", "key": uid, "set": new}
        if new:
            await self.coordinator.edit(op)

    async def async_delete_event(
        self, uid: str, recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        _ours(uid)
        day, base = _day(recurrence_id), self.coordinator.rev
        if day and recurrence_range != LATER_TOO:
            op = {"coll": "overrides", "key": f"{uid}@{day}", "set": {"cancelled": True}, "base": base}
        else:
            op = {"coll": "events", "key": uid, "delete": True, "base": base} | ({"split": day} if day else {})
        await self.coordinator.edit(op)

    async def _said(self, event: dict[str, Any]) -> dict[str, Any]:
        """An event of Home Assistant's as the server's fields. Only what it has."""
        out = {ours: event.get(theirs) or "" for ours, theirs in _TEXTS.items() if theirs in event}
        if event.get("rrule"):
            out["rrule"] = event["rrule"]
        if self.coordinator.data is None:
            raise HomeAssistantError("the family calendar has not answered yet")
        start, end, tz = event["dtstart"], event["dtend"], self.coordinator.data.tz
        return out | {
            "start": _spoken(start, tz),
            "end": _spoken(end, tz),
            "all_day": not isinstance(start, datetime),
        }

    async def _shown(self, uid: str, day: str | None) -> dict[str, Any] | None:
        """The occurrence as people see it. None: it is not near."""

        def find(view: dict[str, Any]) -> dict[str, Any] | None:
            return next((e for e in view["events"] if e["event"] == uid and (day is None or e["date"] == day)), None)

        if found := find(self.coordinator.data.view):
            return found
        if day is None:
            return None
        on = date.fromisoformat(day)
        try:
            return find(await self.coordinator.api.view(on - timedelta(days=20), on + timedelta(days=20)))
        except Eo1Error as e:
            raise HomeAssistantError(str(e)) from e


def _event(e: dict[str, Any], tz: tzinfo) -> CalendarEvent:
    ours = not e.get("feed")
    return CalendarEvent(
        start=_time(e["start"], tz),
        end=_time(e["end"], tz),
        summary=e["title"],
        description=e.get("notes") or None,
        location=e.get("location") or None,
        uid=e["event"] if ours else e["id"],
        recurrence_id=e["date"] if ours else None,
        rrule=e.get("rrule") or None if ours else None,
    )


def _time(text: str, tz: tzinfo) -> date | datetime:
    return date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text).replace(tzinfo=tz)


def _spoken(at: date | datetime, tz: tzinfo) -> str:
    if not isinstance(at, datetime):
        return at.isoformat()
    at = at if at.tzinfo else at.replace(tzinfo=dt_util.get_default_time_zone())
    return at.astimezone(tz).replace(tzinfo=None).isoformat(timespec="minutes")


def _key() -> str:
    return f"h{uuid.uuid4().hex}"


def _ours(uid: str) -> None:
    if uid.startswith("f:"):
        raise HomeAssistantError("this event comes from a calendar by link: it can only be changed there")


def _day(recurrence_id: str | None) -> str | None:
    if recurrence_id and not _DATE.fullmatch(recurrence_id):
        raise HomeAssistantError(f"no such date of this event: {recurrence_id[:40]}")
    return recurrence_id or None
