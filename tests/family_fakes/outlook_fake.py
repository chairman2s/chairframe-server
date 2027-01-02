"""A pretend Microsoft Graph with one mailbox, written from Microsoft's documentation (docs/family-outlook.md), not from
what the adapter needs. `handle` knows nothing of HTTP libraries; `client()` puts it behind an httpx.Client.

Where the documentation is silent, a switch chooses, and the tests run both ways."""

from __future__ import annotations

import copy
import html
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from itertools import pairwise
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit
from zoneinfo import ZoneInfo

import httpx

from chairframe.family.winzones import TO_IANA, TO_WINDOWS

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEK = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": -1}
KINDS = {
    "daily": (),
    "weekly": ("daysOfWeek",),
    "absoluteMonthly": ("dayOfMonth",),
    "relativeMonthly": ("daysOfWeek",),
    "absoluteYearly": ("dayOfMonth", "month"),
    "relativeYearly": ("daysOfWeek", "month"),
}
PROPERTIES = set(
    re.findall(
        r"\w+",
        """id subject body bodyPreview start end isAllDay location locations recurrence originalStartTimeZone
        originalEndTimeZone originalStart occurrenceId type seriesMasterId iCalUId createdDateTime lastModifiedDateTime
        changeKey isOrganizer organizer isCancelled isOnlineMeeting attendees cancelledOccurrences exceptionOccurrences
        categories importance sensitivity showAs isReminderOn reminderMinutesBeforeStart responseRequested transactionId
        webLink hasAttachments onlineMeeting responseStatus isDraft hideAttendees allowNewTimeProposals""",
    )
)
ONLY_ASKED = ("cancelledOccurrences", "exceptionOccurrences", "occurrenceId")
WRITABLE = set(
    re.findall(
        r"\w+",
        """attendees body categories end hideAttendees importance isAllDay isOnlineMeeting isReminderOn location
        locations onlineMeetingProvider recurrence reminderMinutesBeforeStart responseRequested sensitivity
        showAs start subject
        singleValueExtendedProperties allowNewTimeProposals""",
    )
)
PROP_ID = re.compile(r"^String \{[0-9a-f-]{36}\} Name \w+$")


class Oops(Exception):
    def __init__(self, status: int, code: str, message: str = "", headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.headers = status, code, message or code, headers or {}


@dataclass
class Single:
    """An exception: only what it has of its own, as Exchange keeps it. Its times are always its own."""

    start: datetime
    end: datetime
    zone: str
    own: dict[str, Any] = field(default_factory=dict)


@dataclass
class Event:
    id: str
    uid: str
    calendar: str
    data: dict[str, Any]  # texts and flags, as Graph writes them
    start: datetime  # clock time in `zone`
    end: datetime
    zone: str  # Windows
    created: datetime
    modified: datetime
    version: int
    recurrence: dict[str, Any] | None = None
    singles: dict[date, Single] = field(default_factory=dict)
    cancelled: set[date] = field(default_factory=set)
    props: dict[str, str] = field(default_factory=dict)
    transaction: str | None = None

    def occurrences(self, last: date) -> list[date]:
        """Every date of the pattern to `last`, by asking of each day whether it fits."""
        assert self.recurrence
        p, r = self.recurrence["pattern"], self.recurrence["range"]
        first, out = date.fromisoformat(r["startDate"]), []
        if r["type"] == "endDate":
            last = min(last, date.fromisoformat(r["endDate"]))
        d = first
        while d <= last:
            if _fits(p, first, d):
                out.append(d)
                if r["type"] == "numbered" and len(out) == r["numberOfOccurrences"]:
                    break
            d += timedelta(days=1)
        return out

    def when(self, d: date) -> tuple[datetime, datetime]:
        if d in self.singles:
            return self.singles[d].start, self.singles[d].end
        start = datetime.combine(d, self.start.time())
        return start, start + (self.end - self.start)


def _fits(p: dict[str, Any], first: date, d: date) -> bool:
    kind, n = p["type"], p["interval"]
    days = {DAYS.index(x) for x in p.get("daysOfWeek", ())}
    if kind == "daily":
        return (d - first).days % n == 0
    if kind == "weekly":
        begin = DAYS.index(p.get("firstDayOfWeek", "sunday"))
        week = [x - timedelta(days=(x.weekday() - begin) % 7) for x in (first, d)]
        return d.weekday() in days and (week[1] - week[0]).days // 7 % n == 0
    if kind.endswith("Yearly"):
        if d.month != p["month"] or (d.year - first.year) % n:
            return False
    elif ((d.year - first.year) * 12 + d.month - first.month) % n:
        return False
    month = [x for x in (d.replace(day=1) + timedelta(days=i) for i in range(31)) if x.month == d.month]
    if kind.startswith("absolute"):
        return d.day == min(p["dayOfMonth"], len(month))
    return d == [x for x in month if x.weekday() in days][WEEK[p.get("index", "first")]]


@dataclass
class Fault:
    """Hits the first request it matches, after `skip` others."""

    kind: str  # timeout, 401, 429, 503
    after: bool = False  # the request has its effect, only the answer is lost
    skip: int = 0
    method: str = ""
    path: str = ""
    retry_after: int = 7


class OutlookFake:
    base = "https://graph.microsoft.com/v1.0"
    login = "https://login.microsoftonline.com/common/oauth2/v2.0"

    def __init__(self, now: float = 1798466400.0, skew: float = -97.0) -> None:
        self.time, self.skew = now, skew
        self.events: dict[str, Event] = {}
        self.calendars = {"cal-main": "Calendar", "cal-2": "Family"}
        self.log: list[tuple[int, str, str | None]] = []  # version, id, series
        self.version = 0
        self.oldest = 0  # change lists from before this are forgotten
        self.faults: list[Fault] = []
        self.requests: list[tuple[str, str]] = []
        self.mails: list[str] = []
        self.before: Callable[[str, str], None] | None = None  # a person gets in between
        self.page = 10
        self.owner = "ida@example.com"
        # what the documentation does not settle
        self.if_match = True  # honoured for events
        self.keeps_deleted_readable = True  # an immutable id also finds it in Deleted Items
        self.drops_dates = True  # changed times or rule: all single-date changes go
        self.master_follows = True  # a change to an exception gives the master a new version
        self.expands_both = True  # exceptionOccurrences and extended properties in one request
        self.all_day_floats = True  # an all-day event is midnight in whatever zone is asked for
        self.tells_series_deleted = False  # the change list says so (reported not to)
        self.delta_everywhere = True  # also for calendars other than the main one
        self.filters_uid = True
        self.scoped = False  # a transactionId counts within one calendar, not in the whole mailbox: not documented
        # login
        self.client_id = "client-1"
        self.access: dict[str, float] = {}
        self.refresh: set[str] = set()
        self.device: dict[str, str] = {}  # code → waiting, yes, no, old
        self.count = 0
        self.tokens = 0

    # -- transport

    def client(self) -> httpx.Client:
        def respond(request: httpx.Request) -> httpx.Response:
            answer = self.handle(request.method, str(request.url), dict(request.headers), request.content)
            if answer is None:
                raise httpx.ReadTimeout("no answer", request=request)
            return httpx.Response(answer[0], headers=answer[1], content=answer[2])

        return httpx.Client(transport=httpx.MockTransport(respond))

    def handle(
        self, method: str, url: str, headers: dict[str, str], content: bytes
    ) -> tuple[int, dict[str, str], bytes] | None:
        """None: the answer never comes."""
        headers = {k.lower(): v for k, v in headers.items()}
        path = unquote(urlsplit(url).path)
        self.time += 0.25
        self.requests.append((method, path))
        if self.before:
            hook, self.before = self.before, None
            hook(method, path)
            self.before = self.before or (hook if getattr(hook, "again", False) else None)
        fault = self._fault(method, path)
        if fault and not fault.after:
            if fault.kind == "timeout":
                return None
            return self._failed(fault)
        try:
            if url.startswith(self.login):
                status, body = self._login(path.rsplit("/", 1)[1], dict(parse_qsl(content.decode())))
            else:
                assert url.startswith(self.base), url
                self._allowed(headers)
                query = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
                status, body = self._graph(method, path.removeprefix("/v1.0"), query, headers, content)
            out: dict[str, str] = {}
        except Oops as e:
            status, out = e.status, e.headers
            body = {"error": {"code": e.code, "message": e.message, "innerError": {"date": self._stamp(self._clock())}}}
        if fault:
            return None if fault.kind == "timeout" else self._failed(fault)
        out = {"Date": format_datetime(self._clock(), usegmt=True), **out}
        return status, {"Content-Type": "application/json", **out}, b"" if body is None else json.dumps(body).encode()

    def _fault(self, method: str, path: str) -> Fault | None:
        for f in self.faults:
            if (not f.method or f.method == method) and f.path in path:
                if f.skip:
                    f.skip -= 1
                    continue
                self.faults.remove(f)
                return f
        return None

    def _failed(self, f: Fault) -> tuple[int, dict[str, str], bytes]:
        code = {"429": "TooManyRequests", "503": "serviceNotAvailable", "401": "InvalidAuthenticationToken"}[f.kind]
        headers = {"Retry-After": str(f.retry_after)} if f.kind == "429" else {}
        return int(f.kind), headers, json.dumps({"error": {"code": code, "message": "x"}}).encode()

    def _clock(self) -> datetime:
        return datetime.fromtimestamp(self.time + self.skew, UTC)

    @staticmethod
    def _stamp(at: datetime) -> str:
        return at.strftime("%Y-%m-%dT%H:%M:%S.%f0Z")

    # -- login (v2-oauth2-device-code, refresh-tokens)

    def _login(self, what: str, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if form.get("client_id") != self.client_id:
            return 400, {"error": "unauthorized_client", "error_description": "AADSTS700016: no such application"}
        if what == "devicecode":
            assert "offline_access" in form["scope"]
            self.count += 1
            self.device[f"dev{self.count}"] = "waiting"
            return 200, {
                "device_code": f"dev{self.count}",
                "user_code": f"CODE{self.count}",
                "verification_uri": "https://microsoft.com/devicelogin",
                "expires_in": 900,
                "interval": 5,
                "message": "Go there",
            }
        if form["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code":
            state = self.device.get(form["device_code"], "")
            errors = {"waiting": "authorization_pending", "no": "authorization_declined", "old": "expired_token"}
            if state != "yes":
                return 400, {"error": errors.get(state, "bad_verification_code"), "error_description": "x"}
            return 200, self.grant()
        assert form["grant_type"] == "refresh_token"
        if form["refresh_token"] not in self.refresh:
            return 400, {"error": "invalid_grant", "error_description": "AADSTS70008: The refresh token has expired"}
        return 200, self.grant()  # the old one is not revoked

    def grant(self) -> dict[str, Any]:
        self.tokens += 1
        self.access[f"at{self.tokens}"] = self.time + 3600
        self.refresh.add(f"rt{self.tokens}")
        return {
            "token_type": "Bearer",
            "expires_in": 3599,
            "access_token": f"at{self.tokens}",
            "refresh_token": f"rt{self.tokens}",
        }

    def _allowed(self, headers: dict[str, str]) -> None:
        token = headers.get("authorization", "").removeprefix("Bearer ")
        if self.access.get(token, 0) < self.time:
            raise Oops(401, "InvalidAuthenticationToken", "Access token has expired or is not yet valid.")

    # -- Graph

    def _graph(
        self, method: str, path: str, query: dict[str, str], headers: dict[str, str], content: bytes
    ) -> tuple[int, dict[str, Any] | None]:
        prefer = headers.get("prefer", "")
        assert 'IdType="ImmutableId"' in prefer  # ours to always send: ids of the two kinds may not mix
        m = re.search(r'outlook\.timezone="([^"]+)"', prefer)
        zone = m[1] if m else "UTC"
        if path == "/me/calendars" and method == "GET":
            rows = [
                {"id": i, "name": n, "isDefaultCalendar": i == "cal-main", "canEdit": True}
                for i, n in self.calendars.items()
            ]
            return 200, {"value": rows}
        m = re.fullmatch(r"/me/(?:calendar|calendars/([^/]+))/(events|calendarView/delta)", path)
        if m:
            where = m[1] or "cal-main"
            if where not in self.calendars:
                raise Oops(404, "ErrorItemNotFound", "The specified object was not found in the store.")
            if m[2] != "events":
                return 200, self._delta(where, path, query, prefer, zone)
            if method == "POST":
                return 201, self._show(self._create(where, json.loads(content)), zone)
            return 200, self._list(where, path, query, zone)
        m = re.fullmatch(r"/me/events/([^/]+)(/instances)?", path)
        if not m:
            raise Oops(400, "BadRequest", "Resource not found for the segment")
        event, day = self._find(m[1])
        if m[2]:
            return 200, self._instances(event, query, zone)
        if method == "GET":
            return 200, self._select(event, day, query, zone, one=True)
        etag = headers.get("if-match")
        if etag and self.if_match and etag != self._etag(event, day):
            raise Oops(412, "ErrorIrresolvableConflict", "The change key passed in the request does not match")
        if method == "PATCH":
            self._patch(event, day, json.loads(content))
            return 200, self._show(self.events[event.id], zone, day)
        if method == "DELETE":
            if event.data["attendees"]:
                self.mails.append(f"cancelled {event.data['subject']}")
            self.remove(event, day)
            return 204, None
        raise Oops(405, "ErrorInvalidRequest")

    def _find(self, i: str) -> tuple[Event, date | None]:
        series, _, day = i.partition(".")
        event = self.events.get(series)
        if event is None or (event.calendar == "deleted" and not self.keeps_deleted_readable):
            raise Oops(404, "ErrorItemNotFound", "The specified object was not found in the store.")
        if not day:
            return event, None
        d = date.fromisoformat(day)
        if not event.recurrence or d in event.cancelled or d not in event.occurrences(d):
            raise Oops(404, "ErrorItemNotFound", "The specified object was not found in the store.")
        return event, d

    # showing

    def _etag(self, e: Event, d: date | None = None) -> str:
        return f'W/"{self._key(e, d)}"'

    def _key(self, e: Event, d: date | None) -> str:
        if d in e.singles and not self.master_follows:
            return f"CK{e.singles[d].own['version']}"
        return f"CK{e.version}"

    def _time(self, at: datetime, zone: str, want: str, all_day: bool) -> dict[str, str]:
        if not (all_day and self.all_day_floats):
            at = at.replace(tzinfo=ZoneInfo(TO_IANA[zone])).astimezone(ZoneInfo(TO_IANA[want])).replace(tzinfo=None)
        return {"dateTime": at.strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": want}

    def _show(self, e: Event, zone: str, day: date | None = None) -> dict[str, Any]:
        """Everything a plain GET gives."""
        single = e.singles.get(day) if day else None
        data = {**e.data, **({k: v for k, v in single.own.items() if k != "version"} if single else {})}
        start, end = e.when(day) if day else (e.start, e.end)
        kind = "singleInstance" if not e.recurrence else "seriesMaster"
        if day:
            kind = "exception" if single else "occurrence"
        original = None
        if day:
            at = datetime.combine(day, e.start.time()).replace(tzinfo=ZoneInfo(TO_IANA[e.zone]))
            original = at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            if e.data["isAllDay"] and self.all_day_floats:
                original = f"{day}T00:00:00Z"
        return {
            "@odata.etag": self._etag(e, day),
            "id": f"{e.id}.{day}" if day else e.id,
            "changeKey": self._key(e, day),
            "createdDateTime": self._stamp(e.created),
            "lastModifiedDateTime": self._stamp(e.modified),
            "iCalUId": f"{e.uid}{day or ''}",
            "transactionId": e.transaction,
            "type": kind,
            "seriesMasterId": e.id if day else None,
            "originalStart": original,
            "originalStartTimeZone": single.zone if single else e.zone,
            "originalEndTimeZone": single.zone if single else e.zone,
            "start": self._time(start, single.zone if single else e.zone, zone, data["isAllDay"]),
            "end": self._time(end, single.zone if single else e.zone, zone, data["isAllDay"]),
            "recurrence": None if day else copy.deepcopy(e.recurrence),
            **copy.deepcopy(data),
        }

    def _select(self, e: Event, day: date | None, query: dict[str, str], zone: str, one: bool) -> dict[str, Any]:
        names = [n for n in query.get("$select", "").split(",") if n]
        if bad := set(names) - PROPERTIES:
            raise Oops(400, "RequestBroker--ParseUri", f"Could not find a property named '{min(bad)}'")
        expand = query.get("$expand", "")
        m = re.search(r"singleValueExtendedProperties\(\$filter=((?:id eq '[^']+'(?: or )?)+)\)", expand)
        props = re.findall(r"id eq '([^']+)'", m[1]) if m else []
        rest = expand.replace(m[0], "") if m else expand
        if rest.strip(",") not in ("", "exceptionOccurrences"):
            raise Oops(400, "RequestBroker--ParseUri", f"Bad $expand: {expand}")
        dates = "exceptionOccurrences" in rest
        if dates and props and not self.expands_both:
            raise Oops(400, "ErrorInvalidRequest", "The query is not supported")

        full = self._show(e, zone, day)

        def pick(full: dict[str, Any], series: bool) -> dict[str, Any]:
            out = {k: v for k, v in full.items() if not names or k in names or k in ("id", "@odata.etag")}
            if "occurrenceId" in names:
                out["occurrenceId"] = None if series else f"OID.{full['id'].replace('.', '.', 1)}"
            return out

        out = pick(full, day is None)
        if one and day is None and e.recurrence:
            if "cancelledOccurrences" in names:
                out["cancelledOccurrences"] = [f"OID.{e.id}.{d}" for d in sorted(e.cancelled)]
            if "exceptionOccurrences" in names and dates:
                out["exceptionOccurrences"] = [pick(self._show(e, zone, d), False) for d in sorted(e.singles)]
        if props and (own := [{"id": p, "value": e.props[p]} for p in props if p in e.props and day is None]):
            out["singleValueExtendedProperties"] = own
        return out

    def _list(self, where: str, path: str, query: dict[str, str], zone: str) -> dict[str, Any]:
        rows = [e for e in self.events.values() if e.calendar == where]
        if f := query.get("$filter"):
            m = re.fullmatch(
                r"singleValueExtendedProperties/Any\(ep: ep/id eq '([^']+)' and ep/value eq '([^']+)'\)", f
            )
            uid = re.fullmatch(r"iCalUId eq '([^']+)'", f)
            if m and PROP_ID.match(m[1]):
                rows = [e for e in rows if e.props.get(m[1]) == m[2]]
            elif uid and self.filters_uid:
                rows = [e for e in rows if e.uid == uid[1]]
            else:
                raise Oops(400, "ErrorInvalidUrlQueryFilter", "The query filter is not supported")
        skip, top = int(query.get("$skip", 0)), min(int(query.get("$top", 10)), 1000, self.page)
        shown = rows[skip : skip + top]
        out: dict[str, Any] = {"value": [self._select(e, None, query, zone, one=False) for e in shown]}
        if len(rows) > skip + top:
            again = "&".join(f"{k}={quote(v)}" for k, v in {**query, "$skip": str(skip + top)}.items())
            out["@odata.nextLink"] = f"{self.base}{path}?{again}"
        return out

    def _instances(self, e: Event, query: dict[str, str], zone: str) -> dict[str, Any]:
        a, b = (datetime.fromisoformat(query[k][:19]) for k in ("startDateTime", "endDateTime"))
        rows = []
        for d in e.occurrences(b.date() + timedelta(days=60)):
            if d in e.cancelled:
                continue
            row = self._show(e, zone, d)
            utc = self._show(e, "UTC", d)
            start, end = (datetime.fromisoformat(utc[k]["dateTime"][:19]) for k in ("start", "end"))
            if start < b and end > a:
                rows.append(row)
        return {"value": rows}

    def _delta(self, where: str, path: str, query: dict[str, str], prefer: str, zone: str) -> dict[str, Any]:
        if where != "cal-main" and not self.delta_everywhere:
            raise Oops(400, "ErrorInvalidRequest", "The change tracking request is not supported")
        size = int(m[1]) if (m := re.search(r"odata\.maxpagesize=(\d+)", prefer)) else 10
        state = query.get("$deltatoken") or query.get("$skiptoken")
        if not state:
            if "startDateTime" not in query or "endDateTime" not in query:
                raise Oops(400, "ErrorInvalidParameter", "StartDateTime and EndDateTime are required")
            a, b = query["startDateTime"][:10], query["endDateTime"][:10]
            if (date.fromisoformat(b) - date.fromisoformat(a)).days > 731:
                raise Oops(400, "ErrorCalendarViewRangeTooBig")
            since, skip, to = -1, 0, self.version
        else:
            a, b, *n = state.split("_")
            since, skip, to = map(int, n)
            if "$deltatoken" in query:
                to = self.version
            if since < self.oldest:
                raise Oops(410, "SyncStateNotFound", "The sync state generation is not found")
        rows = self._window(where, a, b, since, to, zone)
        shown = rows[skip : skip + size]
        more = len(rows) > skip + size
        mark = f"$skiptoken={a}_{b}_{since}_{skip + size}_{to}" if more else f"$deltatoken={a}_{b}_{to}_0_0"
        return {"@odata.nextLink" if more else "@odata.deltaLink": f"{self.base}{path}?{mark}", "value": shown}

    def _window(self, where: str, a: str, b: str, since: int, to: int, zone: str) -> list[dict[str, Any]]:
        """Single events, occurrences and exceptions; what is deleted, or outside the days, as @removed."""
        first, last = date.fromisoformat(a), date.fromisoformat(b)
        rows: list[dict[str, Any]] = []
        ids = (
            {i: None for i in self.events}
            if since < 0
            else {i: s for v, i, s in self.log if since < v <= to and (i in self.events or i.partition(".")[0])}
        )
        for i, _ in ids.items():
            series, _, day = i.partition(".")
            e = self.events.get(series)
            if e is None or e.calendar != where:
                told = e is None or (e.calendar == "deleted" and (not e.recurrence or self.tells_series_deleted))
                if since >= 0 and told:
                    rows.append({"@removed": {"reason": "deleted"}, "id": i})
                continue
            if not e.recurrence:
                if first <= e.start.date() < last:
                    rows.append(self._show(e, zone))
                elif since >= 0:
                    rows.append({"@removed": {"reason": "deleted"}, "id": i})
                continue
            days = [date.fromisoformat(day)] if day else e.occurrences(last)
            for d in days:
                if not first <= d < last:
                    continue
                if d in e.cancelled:
                    if day:
                        rows.append({"@removed": {"reason": "deleted"}, "id": i})
                    continue
                rows.append(self._show(e, zone, d))
        return rows

    # changing

    def _touch(self, e: Event, day: date | None = None) -> None:
        self.version += 1
        if day is None or self.master_follows:
            e.version = self.version
            e.modified = self._clock()
        if day in e.singles:
            e.singles[day].own["version"] = self.version
        self.log.append((self.version, f"{e.id}.{day}" if day else e.id, e.id if day else None))

    def _create(self, where: str, body: dict[str, Any]) -> Event:
        if t := body.get("transactionId"):
            for e in self.events.values():
                if e.transaction == t and (not self.scoped or e.calendar in (where, "deleted")):
                    return e
        self.version += 1
        i = f"AAk{uuid.uuid4().hex}"
        now = self._clock()
        data: dict[str, Any] = {
            "subject": "",
            "body": self._body({"contentType": "html", "content": ""}),
            "location": {"displayName": ""},
            "isAllDay": False,
            "attendees": [],
            "isOrganizer": True,
            "organizer": {"emailAddress": {"address": self.owner}},
            "isOnlineMeeting": False,
            "categories": [],
            "isReminderOn": True,
            "reminderMinutesBeforeStart": 15,
        }
        blank = datetime(2000, 1, 1)
        e = Event(i, f"040000008200E00074{uuid.uuid4().hex.upper()}", where, data, blank, blank, "UTC", now, now, 0)
        if "start" not in body or "end" not in body:
            raise Oops(400, "ErrorInvalidRequest", "Start and end are required")
        body = dict(body)
        e.transaction = body.pop("transactionId", None)
        self._apply(e, body)
        self.events[i] = e
        self._touch(e)
        return e

    def _patch(self, e: Event, day: date | None, body: dict[str, Any]) -> None:
        if not e.data["isOrganizer"] and set(body) - {"isReminderOn", "categories", "showAs"}:
            raise Oops(403, "ErrorAccessDenied", "Only the organizer can change a meeting")
        work = copy.deepcopy(e)
        if day:
            self._apply_single(work, day, body)
        else:
            self._apply(work, body)
        self.events[e.id] = work
        self._touch(work, day)
        if e.data["attendees"]:
            self.mails.append(f"updated {work.data['subject']}")
            self.mails += ["updated one date" for _ in work.singles if not day]

    def _apply(self, e: Event, body: dict[str, Any]) -> None:
        if bad := set(body) - WRITABLE:
            raise Oops(400, "ErrorInvalidRequest", f"{min(bad)} cannot be written")
        old = (e.start, e.end, e.zone, e.recurrence, e.data["isAllDay"])
        self._texts(e.data, body)
        for p in body.get("singleValueExtendedProperties", ()):
            if not PROP_ID.match(p["id"]) or not isinstance(p["value"], str):
                raise Oops(400, "ErrorInvalidExtendedProperty", p["id"])
            e.props[p["id"]] = p["value"]
        e.data["isAllDay"] = body.get("isAllDay", e.data["isAllDay"])
        zones = [e.zone, e.zone]
        for k, name in enumerate(("start", "end")):
            if name in body:
                at, zones[k] = self._given(body[name])
                setattr(e, name, at)
        if e.data["isAllDay"] and (
            (e.start.time(), e.end.time()) != (datetime.min.time(),) * 2 or zones[0] != zones[1]
        ):
            raise Oops(400, "ErrorInvalidRequest", "An all-day event has to start and end at midnight in one zone")
        if zones[0] != zones[1]:
            a, b = (ZoneInfo(TO_IANA[z]) for z in zones)
            e.end = e.end.replace(tzinfo=b).astimezone(a).replace(tzinfo=None)
        e.zone = zones[0]
        if e.end < e.start or (e.data["isAllDay"] and e.end == e.start):
            raise Oops(400, "ErrorCalendarEndDateIsEarlierThanStartDate")
        if (e.end - e.start).days > 5 * 366:
            raise Oops(400, "ErrorCalendarDurationIsTooLong")
        if "recurrence" in body:
            e.recurrence = self._recurrence(body["recurrence"]) if body["recurrence"] else None
        if not e.recurrence:
            e.singles, e.cancelled = {}, set()
            return
        if e.recurrence["range"]["startDate"] != e.start.date().isoformat():
            if "recurrence" in body:
                raise Oops(400, "ErrorPropertyValidationFailure", "startDate must be the date of start")
            e.recurrence["range"]["startDate"] = e.start.date().isoformat()
        dates = e.occurrences(e.start.date() + timedelta(days=366 * 2 * e.recurrence["pattern"]["interval"]))[:80]
        if not dates:
            raise Oops(400, "ErrorRecurrenceHasNoOccurrence")
        if any(e.end - e.start > b - a for a, b in pairwise(dates)):
            raise Oops(400, "ErrorOccurrenceTimeSpanTooBig")
        if old[:1] != (datetime(2000, 1, 1),) and old != (e.start, e.end, e.zone, e.recurrence, e.data["isAllDay"]):
            if self.drops_dates:
                e.singles, e.cancelled = {}, set()
            else:
                last = max([*e.singles, *e.cancelled, date.min])
                there = set(e.occurrences(last))
                e.singles = {d: s for d, s in e.singles.items() if d in there}
                e.cancelled &= there
                for single in e.singles.values() if old[4] != e.data["isAllDay"] else ():
                    single.own.setdefault("isAllDay", old[4])

    def _apply_single(self, e: Event, day: date, body: dict[str, Any]) -> None:
        if bad := set(body) - WRITABLE | (set(body) & {"recurrence"}):
            raise Oops(400, "ErrorInvalidRequest", f"{min(bad)} cannot be written on one date")
        start, end = e.when(day)
        s = e.singles.get(day) or Single(start, end, e.zone)
        texts = {**e.data, **s.own}
        changed: dict[str, Any] = {}
        self._texts(changed, body, texts)
        s.own.update(changed)
        if "isAllDay" in body and body["isAllDay"] != texts["isAllDay"]:
            s.own["isAllDay"] = body["isAllDay"]
        all_day = s.own.get("isAllDay", e.data["isAllDay"])
        if "start" in body:
            s.start, s.zone = self._given(body["start"])
        if "end" in body:
            s.end, _ = self._given(body["end"])
        if all_day and (s.start.time(), s.end.time()) != (datetime.min.time(),) * 2:
            raise Oops(400, "ErrorInvalidRequest", "An all-day event has to start and end at midnight")
        if s.end < s.start:
            raise Oops(400, "ErrorCalendarEndDateIsEarlierThanStartDate")
        dates = [d for d in e.occurrences(max(day, s.start.date()) + timedelta(days=800)) if d not in e.cancelled]
        i = dates.index(day)
        zone, own = ZoneInfo(TO_IANA[s.zone]), ZoneInfo(TO_IANA[e.zone])
        a, b = (t if all_day else t.replace(tzinfo=zone).astimezone(own).replace(tzinfo=None) for t in (s.start, s.end))
        message = "Modified occurrence is crossing or overlapping adjacent occurrence."
        if i and (a.date() <= e.when(dates[i - 1])[0].date() or a < e.when(dates[i - 1])[1]):
            raise Oops(400, "ErrorOccurrenceCrossingBoundary", message)
        if i + 1 < len(dates):
            after = e.when(dates[i + 1])[0]
            if a.date() >= after.date() or b > after:
                raise Oops(400, "ErrorOccurrenceCrossingBoundary", message)
        e.singles[day] = s

    def _texts(self, data: dict[str, Any], body: dict[str, Any], old: dict[str, Any] | None = None) -> None:
        if "subject" in body:
            if len(body["subject"]) > 255:
                raise Oops(400, "ErrorPropertyValidationFailure", "The subject is too long")
            data["subject"] = re.sub(r"[\r\n]+", " ", body["subject"]).rstrip()
        if "location" in body:
            data["location"] = {"displayName": body["location"]["displayName"].strip(), "locationType": "default"}
        if "body" in body:
            data["body"] = self._body(body["body"])
            if (old or data).get("isOnlineMeeting") and "teams.example/join" not in data["body"]["content"]:
                data["isOnlineMeeting"] = False
        for k in ("attendees", "categories", "isReminderOn", "reminderMinutesBeforeStart", "showAs", "importance"):
            if k in body:
                data[k] = copy.deepcopy(body[k])

    @staticmethod
    def _body(body: dict[str, str]) -> dict[str, str]:
        """Bodies are kept, and always given back, as HTML."""
        content = body["content"].replace("\r\n", "\n")
        if body["contentType"].lower() == "text":
            content = html.escape(content, quote=False).replace("  ", "&nbsp; ").replace("\n", "<br>\r\n")
            content = f'<div class="PlainText">{content}</div>' if content else ""
        m = re.search(r"<body[^>]*>(.*)</body>", content, re.S)
        content = re.sub(r"<script.*?</script>", "", m[1].strip() if m else content, flags=re.S)
        if not content:
            return {"contentType": "html", "content": ""}
        head = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8"><style>p {margin:0}</style>'
        whole = f"<html>\r\n<head>\r\n{head}\r\n</head>\r\n<body>\r\n{content}\r\n</body>\r\n</html>\r\n"
        return {"contentType": "html", "content": whole}

    @staticmethod
    def _given(value: dict[str, str]) -> tuple[datetime, str]:
        zone = value["timeZone"]
        if zone not in TO_IANA:
            if zone not in TO_WINDOWS:
                raise Oops(400, "TimeZoneNotSupportedException", f"A valid TimeZone value must be specified: {zone}")
            zone = TO_WINDOWS[zone]
        return datetime.fromisoformat(value["dateTime"][:19]), zone

    @staticmethod
    def _recurrence(r: dict[str, Any]) -> dict[str, Any]:
        def no(message: str) -> Oops:
            return Oops(400, "ErrorCalendarInvalidRecurrence", message)

        p, span = r["pattern"], r["range"]
        kind = p.get("type")
        if kind not in KINDS or any(k not in p for k in KINDS[kind]):
            raise no("A required property is missing")
        if not 1 <= p.get("interval", 0) <= 99:
            raise Oops(400, "ErrorCalendarOutOfRange", "interval")
        if p.get("dayOfMonth", 0 if "dayOfMonth" not in KINDS[kind] else -1) and not 1 <= p["dayOfMonth"] <= 31:
            raise Oops(400, "ErrorCalendarOutOfRange", "dayOfMonth")
        days = [d.lower() for d in p.get("daysOfWeek", [])]
        if (
            set(days) - set(DAYS)
            or p.get("index", "first") not in WEEK
            or (KINDS[kind][:1] == ("daysOfWeek",) and not days)
        ):
            raise no("A value is not one of the allowed")
        out = {
            "type": kind,
            "interval": p["interval"],
            "month": p.get("month", 0),
            "dayOfMonth": p.get("dayOfMonth", 0),
            "firstDayOfWeek": p.get("firstDayOfWeek", "sunday").lower(),
            "index": p.get("index", "first"),
        }
        if days:
            out["daysOfWeek"] = sorted(days, key=DAYS.index)
        start = date.fromisoformat(span["startDate"])
        if span["type"] == "numbered" and not 1 <= span.get("numberOfOccurrences", 0) <= 999:
            raise Oops(400, "ErrorCalendarOutOfRange", "numberOfOccurrences")
        if span["type"] == "endDate" and date.fromisoformat(span["endDate"]) < start:
            raise no("The end is before the start")
        kept = {
            "type": span["type"],
            "startDate": start.isoformat(),
            "endDate": span["endDate"] if span["type"] == "endDate" else "0001-01-01",
            "recurrenceTimeZone": "",
            "numberOfOccurrences": span.get("numberOfOccurrences", 0) if span["type"] == "numbered" else 0,
        }
        return {"pattern": out, "range": kept}

    def remove(self, e: Event, day: date | None = None) -> None:
        if day:
            e.singles.pop(day, None)
            e.cancelled.add(day)
            self._touch(e, day)
            return
        e.calendar = "deleted"
        self._touch(e)

    # -- a person in Outlook

    def person_makes(self, calendar: str = "cal-main", **body: Any) -> Event:
        """`body` as Graph takes it, plus isOrganizer, isOnlineMeeting and the raw html of the body."""
        given = {k: body.pop(k) for k in ("isOrganizer", "isOnlineMeeting") if k in body}
        e = self._create(calendar, body)
        e.data.update(given)
        return e

    def person_edits(self, i: str, day: str | None = None, **body: Any) -> None:
        """All of it, or one date."""
        e = self.events[i]
        if day and date.fromisoformat(day) in e.cancelled:
            raise Oops(404, "ErrorItemNotFound")
        self._patch(e, date.fromisoformat(day) if day else None, body)

    def person_deletes(self, i: str, day: str | None = None) -> None:
        self.remove(self.events[i], date.fromisoformat(day) if day else None)

    def person_splits(self, i: str, day: str, **body: Any) -> Event:
        """This and all later dates: the series ends, and a new one, copied from it, goes on."""
        old, d = self.events[i], date.fromisoformat(day)
        assert old.recurrence
        new = copy.deepcopy(old)
        new.id, new.uid = f"AAk{uuid.uuid4().hex}", f"040000008200E00074{uuid.uuid4().hex.upper()}"
        new.created = new.modified = self._clock()
        new.singles, new.cancelled, new.transaction = {}, set(), None
        length = new.end - new.start
        new.start = datetime.combine(d, new.start.time())
        new.end = new.start + length
        span = new.recurrence["range"]
        span["startDate"] = day
        if span["type"] == "numbered":
            span["numberOfOccurrences"] -= len(old.occurrences(d - timedelta(days=1)))
        self.events[new.id] = new
        self._apply(new, body)
        self._touch(new)
        singles = {k: s for k, s in old.singles.items() if k < d}
        cancelled = {k for k in old.cancelled if k < d}
        end = {"type": "endDate", "startDate": old.start.date().isoformat(), "endDate": str(d - timedelta(days=1))}
        self._apply(old, {"recurrence": {"pattern": old.recurrence["pattern"], "range": end}})
        old.singles, old.cancelled = singles, cancelled
        self._touch(old)
        return new

    def person_copies(self, i: str) -> Event:
        e = copy.deepcopy(self.events[i])
        e.id, e.uid = f"AAk{uuid.uuid4().hex}", f"040000008200E00074{uuid.uuid4().hex.upper()}"
        e.transaction = None
        e.created = self._clock() + timedelta(seconds=1)
        self.events[e.id] = e
        self._touch(e)
        return e

    def person_moves(self, i: str, calendar: str) -> None:
        self.events[i].calendar = calendar
        self._touch(self.events[i])

    def live(self, calendar: str = "cal-main") -> list[Event]:
        return [e for e in self.events.values() if e.calendar == calendar]
