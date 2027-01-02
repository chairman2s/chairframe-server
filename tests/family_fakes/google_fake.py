"""A Google Calendar to test against, written from Google's documentation (docs/family-google.md has the links) and,
where that is silent, from what people have reported of the real one. It is strict: what the documentation does not
allow is an error here, also where the real service may be more lenient.

    google = FakeGoogle(tz="Europe/Oslo")
    client = httpx.Client(transport=google.transport())

`google.person` is somebody with Google Calendar open. `google.fail("timeout_after")` breaks the next request;
`google.fault = lambda method, path: ...` decides for each one.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import secrets
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit
from zoneinfo import ZoneInfo, available_timezones

import httpx
from dateutil.rrule import rrulestr

ME = "me@example.com"
_ZONES = available_timezones()
_ID = re.compile(r"[0-9a-v]{5,1024}")
_WRITABLE = {
    "id", "summary", "description", "location", "start", "end", "recurrence", "status", "extendedProperties",
    "attendees", "attendeesOmitted", "reminders", "colorId", "conferenceData", "attachments", "transparency",
    "visibility", "guestsCanModify", "guestsCanInviteOthers", "guestsCanSeeOtherGuests", "sequence", "source",
    "eventType", "birthdayProperties", "recurringEventId", "originalStartTime", "iCalUID",
}  # fmt: skip
_READ_ONLY = {"kind", "etag", "htmlLink", "created", "updated", "creator", "organizer", "hangoutLink", "locked"}
_IMMUTABLE = {"id", "eventType", "recurringEventId", "originalStartTime", "iCalUID"}
_MAIN = {"summary", "description", "location", "start", "end", "recurrence", "status", "visibility", "guestsCanModify"}
_COMMON = {"key", "prettyPrint", "alt", "fields", "quotaUser"}
_WRITE_PARAMS = {"sendUpdates", "sendNotifications", "conferenceDataVersion", "supportsAttachments", "maxAttendees"}
_LIST_PARAMS = {
    "alwaysIncludeEmail", "privateExtendedProperty", "showDeleted", "updatedMin", "iCalUID", "maxAttendees",
    "sharedExtendedProperty", "showHiddenInvitations", "syncToken", "timeZone", "timeMax", "timeMin", "orderBy",
    "pageToken", "eventTypes", "maxResults", "singleEvents", "q",
}  # fmt: skip
_NOT_WITH_TOKEN = {
    "iCalUID", "orderBy", "privateExtendedProperty", "q", "sharedExtendedProperty", "timeMin", "timeMax", "updatedMin",
}  # fmt: skip
_TYPES = ("birthday", "default", "focusTime", "fromGmail", "outOfOffice", "workingLocation")
_RULE_ORDER = ("FREQ", "WKST", "UNTIL", "COUNT", "INTERVAL", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS")

Event = dict[str, Any]


class Error(Exception):
    def __init__(self, status: int, reason: str, message: str = "", domain: str = "global") -> None:
        super().__init__(f"{status} {reason} {message}")
        self.status = status
        self.body = {
            "error": {
                "code": status,
                "message": message or reason,
                "errors": [{"domain": domain, "reason": reason, "message": message or reason}],
            }
        }


def bad(message: str, reason: str = "invalid") -> Error:
    return Error(400, reason, message)


# -- times and rules ---------------------------------------------------------------------------------------------------


def _rfc(at: datetime) -> str:
    return at.isoformat(timespec="seconds").replace("+00:00", "Z")


def _check_when(when: Any, name: str) -> dict[str, str]:
    if not isinstance(when, dict) or set(when) - {"date", "dateTime", "timeZone"}:
        raise bad(f"Invalid {name}")
    when = {k: v for k, v in when.items() if v is not None}
    if ("date" in when) == ("dateTime" in when):
        raise bad(f"{name}: one of date and dateTime")
    if "timeZone" in when and when["timeZone"] not in _ZONES:
        raise bad(f"Invalid time zone definition for {name} time.")
    try:
        if "date" in when:
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", when["date"]):
                raise ValueError
            date.fromisoformat(when["date"])
        else:
            at = datetime.fromisoformat(when["dateTime"])
            if "T" not in when["dateTime"] or len(when["dateTime"]) < 19:
                raise ValueError
            if at.tzinfo is None:
                if "timeZone" not in when:
                    raise bad(f"Missing time zone definition for {name} time.")
                # "A time zone offset is required unless a time zone is explicitly specified in timeZone", and an answer
                # is "formatted according to RFC3339", which has one always: what it keeps is a moment, and a time that
                # the clocks skip is not one. https://developers.google.com/workspace/calendar/api/v3/reference/events
                zone = ZoneInfo(when["timeZone"])
                at = at.replace(tzinfo=zone).astimezone(UTC).astimezone(zone).replace(tzinfo=None)
                when["dateTime"] = at.isoformat()
    except ValueError:
        raise bad(f"Invalid {name} time.") from None
    return when


def _at(when: dict[str, str]) -> datetime:
    """An instant; a date as if it were in UTC."""
    if "date" in when:
        return datetime.fromisoformat(when["date"]).replace(tzinfo=UTC)
    at = datetime.fromisoformat(when["dateTime"])
    return (at if at.tzinfo else at.replace(tzinfo=ZoneInfo(when["timeZone"]))).astimezone(UTC)


def _check_rule(line: str, all_day: bool) -> str:
    """The line as Google gives it back: its own order, and nothing that says nothing."""
    parts = {}
    for p in line.removeprefix("RRULE:").strip(";").split(";"):
        k, eq, v = p.partition("=")
        if not eq or not v or k in parts:
            raise bad("Invalid recurrence rule.")
        parts[k] = v
    if parts.get("FREQ") not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or {"UNTIL", "COUNT"} <= set(parts):
        raise bad("Invalid recurrence rule.")
    if "UNTIL" in parts and not re.fullmatch(r"\d{8}" if all_day else r"\d{8}T\d{6}Z", parts["UNTIL"]):
        raise bad("Invalid recurrence rule: UNTIL")
    if parts.get("INTERVAL") == "1":
        del parts["INTERVAL"]
    line = ";".join(
        f"{k}={parts[k]}" for k in sorted(parts, key=lambda k: _RULE_ORDER.index(k) if k in _RULE_ORDER else 99)
    )
    try:
        rrulestr(re.sub(r"UNTIL=(\d{8})[TZ0-9]*", r"UNTIL=\1", line), dtstart=datetime(2020, 1, 1))
    except (ValueError, KeyError):
        raise bad("Invalid recurrence rule.") from None
    return "RRULE:" + line


def _check_recurrence(lines: Any, all_day: bool) -> list[str]:
    if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
        raise bad("Invalid recurrence")
    out = []
    for line in lines:
        name = re.match(r"[A-Z]+", line)
        if not name or name[0] not in ("RRULE", "EXRULE", "RDATE", "EXDATE") or ":" not in line:
            raise bad("Invalid recurrence: " + line)
        out.append(_check_rule(line, all_day) if name[0] == "RRULE" else line)
    return out


class Calendar:
    def __init__(self, tz: str, role: str = "owner") -> None:
        self.tz, self.role = tz, role
        self.events: dict[str, Event] = {}  # masters, single events and exceptions; the deleted ones too
        self.changed: dict[str, int] = {}  # id → number of its last change
        self.before: dict[str, Event | None] = {}  # as it was before that, for lists that lag behind


class FakeGoogle:
    """`rewrites` is what happens to the exceptions when somebody changes a series; Google does not document it.

    "reported": as people have seen it. A changed field is written over the exceptions' own; new times undo all
      exceptions: a changed date is left behind as cancelled under its old time, a deleted one is back.
    "kept": exceptions keep all they had, also their old original time, so they show beside the series when it moves.
    "moved": they keep all they had, and get the new original time, on their date in UTC.
    "local": the same, on their date in the zone of the series.

    `stamps` is which `updated` it gives the exceptions that it writes then, compared with that of the series:
    "earlier", "equal" or "later". Not documented either.
    """

    def __init__(
        self,
        tz: str = "Europe/Oslo",
        skew: float = 37.0,
        clock: Callable[[], float] = time.time,
        rewrites: str = "reported",
        page: int = 250,
        stamps: str = "earlier",
    ) -> None:
        assert rewrites in ("reported", "kept", "moved", "local")
        assert stamps in ("earlier", "equal", "later")
        self.stamps = stamps
        self._shift: float | None = None  # while a series is written: of its exceptions
        self.skew, self.clock, self.rewrites, self.page = skew, clock, rewrites, page
        self.calendars = {"primary": Calendar(tz)}
        self.person = Person(self)
        self.count = 0  # of changes
        self.oldest_token = 0
        # "This and following": whether the first part keeps its EXDATE lines. Google does not say: both must be right
        self.cut_keeps_exdates = True
        self.lists_lag = 0  # so many lists still show each event as it was before its last change
        self.requests: list[tuple[str, str]] = []
        self.fault: Callable[[str, str], str | None] | None = None
        self._faults: deque[str] = deque()
        self._pages: dict[str, tuple[list[Event], int, str]] = {}
        self._patterns: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self._last = 0.0
        # OAuth
        self.client = ("fake.apps.googleusercontent.com", "GOCSPX-fake")
        self.redirects = {"https://relay.example/connect/"}
        self.codes: dict[str, dict[str, str]] = {}
        self.refresh_tokens: dict[str, str] = {"refresh-0": ""}  # → scope
        self.access_tokens: dict[str, float] = {"access-0": float("inf")}

    # -- for tests --

    def fail(self, kind: str, times: int = 1) -> None:
        """timeout_before (nothing happened), timeout_after (it did), 429, 403, 503, 401, 502html, or "" for none."""
        self._faults.extend([kind] * times)

    def expire_tokens(self) -> None:
        self.oldest_token = self.count + 1

    def transport(self) -> httpx.MockTransport:
        def answer(request: httpx.Request) -> httpx.Response:
            try:
                status, headers, body = self.handle(
                    request.method, str(request.url), dict(request.headers), request.read()
                )
            except TimeoutError:
                raise httpx.ReadTimeout("the fake did not answer", request=request) from None
            return httpx.Response(status, headers=headers, content=body)

        return httpx.MockTransport(answer)

    def serve(self, port: int = 0) -> ThreadingHTTPServer:
        """A real server on 127.0.0.1; `.server_port`, `.shutdown()`. Run `.serve_forever` in a thread."""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = {k.lower(): v for k, v in self.headers.items()}
                try:
                    status, more, body = fake.handle(self.command, self.path, headers, sent)
                except TimeoutError:
                    self.close_connection = True
                    return
                self.send_response(status)
                for k, v in {**more, "Content-Length": str(len(body))}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = answer

            def log_message(self, *_: Any) -> None:
                pass

        return ThreadingHTTPServer(("127.0.0.1", port), Handler)

    def shown(self, first: str, last: str, calendar: str = "primary") -> list[tuple[str, str, str, str, str]]:
        """What a person sees from one date to before another: (start, end, title, location, description)."""
        cal, out = self.calendars[calendar], []
        for e in cal.events.values():
            if e["status"] == "cancelled" or e.get("recurringEventId") in cal.events:
                continue
            for i in self._instances(cal, e) if e.get("recurrence") else [e]:
                if i["status"] != "cancelled":
                    when = [self._wall(cal, i[x]) for x in ("start", "end")]
                    if first <= when[0] < last:
                        out.append((*when, i.get("summary", ""), i.get("location", ""), i.get("description", "")))
        return sorted(out)

    # -- HTTP --

    def handle(self, method: str, url: str, headers: dict[str, str], body: bytes) -> tuple[int, dict[str, str], bytes]:
        """Raises TimeoutError when there is to be no answer."""
        parts = urlsplit(url)
        self.requests.append((method, parts.path))
        kind = self._faults.popleft() if self._faults else self.fault(method, parts.path) if self.fault else None
        if kind == "timeout_before":
            raise TimeoutError
        if kind == "502html":
            return 502, {"Content-Type": "text/html"}, b"<html>Bad gateway</html>"
        try:
            if kind == "429":
                raise Error(429, "rateLimitExceeded", "Rate Limit Exceeded", "usageLimits")
            if kind == "403":
                raise Error(403, "rateLimitExceeded", "Rate Limit Exceeded", "usageLimits")
            if kind == "503":
                raise Error(503, "backendError", "Backend Error")
            if kind == "401":
                raise Error(401, "authError", "Invalid Credentials")
            if parts.path in ("/token", "/revoke"):
                status, out = self._oauth(parts.path, dict(parse_qsl(body.decode())))
            else:
                status, out = self._api(method, parts.path, parse_qsl(parts.query), headers, body)
        except Error as e:
            status, out = e.status, e.body
        if kind == "timeout_after":
            raise TimeoutError
        data = b"" if out is None else json.dumps(out).encode()
        now = format_datetime(datetime.fromtimestamp(self.now(), UTC), usegmt=True)
        return status, {"Content-Type": "application/json; charset=UTF-8", "Date": now}, data

    def _api(
        self, method: str, path: str, query: list[tuple[str, str]], headers: dict[str, str], body: bytes
    ) -> tuple[int, Any]:
        token = headers.get("authorization", "").removeprefix("Bearer ")
        if self.access_tokens.get(token, 0) < self.now():
            raise Error(401, "authError", "Invalid Credentials")
        if not path.startswith("/calendar/v3/"):
            raise Error(404, "notFound", "Not Found")
        way = [unquote(p) for p in path.removeprefix("/calendar/v3/").split("/")]
        if way == ["users", "me", "calendarList"] and method == "GET":
            return 200, self._calendar_list()
        if len(way) < 3 or way[0] != "calendars" or way[2] != "events" or way[1] not in self.calendars:
            raise Error(404, "notFound", "Not Found")
        cal, way = self.calendars[way[1]], way[3:]
        many = {k: [v for q, v in query if q == k] for k, _ in query}
        params = {k: v[0] for k, v in many.items()}
        if_match = headers.get("if-match")
        sent = None
        if method in ("POST", "PATCH", "PUT"):
            try:
                sent = json.loads(body)
            except ValueError:
                raise bad("Parse Error", "parseError") from None
            if not isinstance(sent, dict):
                raise bad("Parse Error", "parseError")
        if not way and method == "GET":
            self._known(params, _LIST_PARAMS)
            return 200, self._list(cal, params, many.get("eventTypes", []))
        if len(way) == 2 and way[1] == "instances" and method == "GET":
            self._known(
                params, {"timeMin", "timeMax", "originalStart", "showDeleted", "maxResults", "pageToken", "timeZone"}
            )
            return 200, self._list_instances(cal, way[0], params)
        if len(way) == 1 and method == "GET":
            self._known(params, {"timeZone", "maxAttendees", "alwaysIncludeEmail"})
            return 200, self._out(cal, self._find(cal, way[0]))
        self._known(params, _WRITE_PARAMS if method != "DELETE" else {"sendUpdates", "sendNotifications"})
        if params.get("sendUpdates", "none") not in ("all", "externalOnly", "none"):
            raise bad("sendUpdates")
        if cal.role not in ("owner", "writer"):
            raise Error(403, "requiredAccessLevel", "You need to have writer access to this calendar.")
        if not way and method == "POST":
            assert sent is not None
            return 200, self._out(cal, self.insert(cal, sent))
        if len(way) == 1 and method in ("PATCH", "PUT", "DELETE"):
            if way[0] in cal.events and cal.events[way[0]]["status"] == "cancelled" and method == "DELETE":
                raise Error(410, "deleted", "Resource has been deleted")
            old = self._find(cal, way[0])
            if if_match not in (None, "*", old["etag"]):
                raise Error(412, "conditionNotMet", "Precondition Failed")
            if method == "DELETE":
                if not old.get("recurringEventId"):
                    self.remove(cal, old)
                else:
                    self.patch(cal, old, {"status": "cancelled"})
                return 204, None
            assert sent is not None
            self._may_change(old, sent)
            return 200, self._out(cal, self.patch(cal, old, sent, whole=method == "PUT"))
        raise Error(404, "notFound", "Not Found")

    @staticmethod
    def _known(params: dict[str, str], known: set[str]) -> None:
        if unknown := set(params) - known - _COMMON:
            raise bad(f"Unknown parameters {unknown}")

    # -- reading --

    def now(self) -> float:
        return self.clock() + self.skew

    def _out(self, cal: Calendar, e: Event) -> Event:
        """What the documentation promises, and of cancelled events no more than that."""
        if e["status"] == "cancelled":
            kept = ("kind", "etag", "id", "status", "recurringEventId", "originalStartTime")
            return copy.deepcopy({k: e[k] for k in kept if k in e})
        out = copy.deepcopy({k: v for k, v in e.items() if not k.startswith("_")})
        for name in ("start", "end", "originalStartTime"):  # in the calendar's zone, whatever the event's own is
            if "dateTime" in out.get(name, {}):
                out[name]["dateTime"] = _rfc(_at(out[name]).astimezone(ZoneInfo(cal.tz)))
        return out

    def _wall(self, cal: Calendar, when: dict[str, str]) -> str:
        if "date" in when:
            return when["date"]
        return _at(when).astimezone(ZoneInfo(when.get("timeZone") or cal.tz)).strftime("%Y-%m-%dT%H:%M")

    def _find(self, cal: Calendar, event: str) -> Event:
        if event in cal.events:
            return cal.events[event]
        master = cal.events.get(event.rpartition("_")[0])
        if master and master.get("recurrence") and master["status"] != "cancelled":
            for i in self._instances(cal, master, event.rpartition("_")[2]):
                if i["id"] == event:
                    return i
        raise Error(404, "notFound", "Not Found")

    def _pattern(self, cal: Calendar, m: Event, only: str = "") -> list[tuple[str, dict[str, str]]]:
        """(end of the instance's id, original start) of each occurrence of the rule, four years on at most."""
        seen = json.dumps([m["start"], m["recurrence"], only[:8], cal.tz])
        if seen in self._patterns:
            return self._patterns[seen]
        day = m["start"].get("date")
        zone = ZoneInfo(m["start"].get("timeZone") or cal.tz)
        first = datetime.fromisoformat(day) if day else _at(m["start"]).astimezone(zone).replace(tzinfo=None)
        found: set[datetime] = set()
        for line in m["recurrence"]:
            head, _, value = line.partition(":")
            if head == "RRULE":
                until = re.search(r";?UNTIL=(\w+)", value)
                last = None
                if until:
                    value = value.replace(until[0], "").strip(";")
                    last = datetime.strptime(until[1][:15], "%Y%m%dT%H%M%S" if "T" in until[1] else "%Y%m%d")
                    if "T" in until[1]:
                        last = last.replace(tzinfo=UTC).astimezone(zone).replace(tzinfo=None)
                stop = first + timedelta(days=4 * 366)
                if len(only) >= 8:
                    stop = min(stop, datetime.strptime(only[:8], "%Y%m%d") + timedelta(days=2))
                stop = min(stop, last) if last else stop
                # "For a recurring event, [start] is the start time of the first instance", on the rule or not:
                # https://developers.google.com/workspace/calendar/api/v3/reference/events
                # "The DTSTART property value always counts as the first occurrence" of COUNT: RFC 5545, 3.3.10
                count = re.search(r"COUNT=(\d+)", value)
                if next(iter(rrulestr(value, dtstart=first)), None) != first:
                    found.add(first)
                    value = value.replace(count[0], f"COUNT={int(count[1]) - 1}") if count else value
                if not count or "COUNT=0" not in value.split(";"):
                    found |= set(rrulestr(value, dtstart=first).between(first, stop, inc=True))
        for line in m["recurrence"]:
            head, _, value = line.partition(":")
            if head.startswith("EXDATE"):
                tz = re.search(r"TZID=([^;:]+)", head)
                for v in value.split(","):
                    at = datetime.strptime(v[:15], "%Y%m%dT%H%M%S" if "T" in v else "%Y%m%d")
                    if "T" in v:
                        own = UTC if v.endswith("Z") else ZoneInfo(tz[1]) if tz else zone
                        at = at.replace(tzinfo=own).astimezone(zone).replace(tzinfo=None)
                    found.discard(at)
        out = []
        for at in sorted(found):
            if day:
                out.append((f"{at:%Y%m%d}", {"date": at.date().isoformat()}))
            else:
                there = at.replace(tzinfo=zone).astimezone(UTC)
                out.append((f"{there:%Y%m%dT%H%M%SZ}", {"dateTime": _rfc(there), "timeZone": str(zone)}))
        self._patterns[seen] = out
        return out

    def _instances(self, cal: Calendar, m: Event, only: str = "") -> list[Event]:
        """All occurrences, exceptions in their place; exceptions left at another time come too."""
        zone = ZoneInfo(m["start"].get("timeZone") or cal.tz)
        exceptions = {e["id"]: e for e in cal.events.values() if e.get("recurringEventId") == m["id"]}
        out = []
        start, end = (self._wall(cal, {**m[x], **({} if "date" in m[x] else {"timeZone": str(zone)})}) for x in _ENDS)
        long = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        for suffix, original in self._pattern(cal, m, only):
            i = f"{m['id']}_{suffix}"
            if i in exceptions:
                out.append(exceptions.pop(i))
                continue
            if only and suffix != only:
                continue
            e = {k: copy.deepcopy(v) for k, v in m.items() if k not in ("recurrence", "id", "etag", "_edited")}
            if "date" in original:
                e["start"] = {"date": original["date"]}
                e["end"] = {"date": (date.fromisoformat(original["date"]) + long).isoformat()}
            else:
                begin = _at(original).astimezone(zone).replace(tzinfo=None)
                e["start"], e["end"] = (
                    {"dateTime": _rfc(t.replace(tzinfo=zone).astimezone(UTC)), "timeZone": str(zone)}
                    for t in (begin, begin + long)
                )
            e |= {"id": i, "recurringEventId": m["id"], "originalStartTime": original}
            e["etag"] = '"' + hashlib.md5(f"{m['etag']}{suffix}".encode()).hexdigest()[:16] + '"'
            out.append(e)
        return out + list(exceptions.values())

    def _calendar_list(self) -> Event:
        return {
            "kind": "calendar#calendarList",
            "items": [
                {
                    "id": ME if name == "primary" else name,
                    "summary": name,
                    "timeZone": c.tz,
                    "accessRole": c.role,
                    "backgroundColor": "#9fe1e7",
                    **({"primary": True} if name == "primary" else {}),
                }
                for name, c in self.calendars.items()
            ],
        }

    def _envelope(self, cal: Calendar) -> Event:
        # events.list: "updated: Last modification time of the calendar (as a RFC3339 timestamp)"
        at = datetime.fromtimestamp(self._last, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        own = {"timeZone": cal.tz, "accessRole": cal.role, "updated": at}
        return {"kind": "calendar#events", "etag": f'"p{self.count}"'} | own

    def _list(self, cal: Calendar, params: dict[str, str], types: list[str]) -> Event:
        if set(types) - set(_TYPES):
            raise bad("eventTypes")
        size = self._size(params)
        same = json.dumps([sorted(types), params.get("singleEvents"), params.get("maxResults")])  # of each request
        token = params.get("syncToken")
        since = None
        if token:
            if set(params) & _NOT_WITH_TOKEN:
                raise bad("Sync token cannot be used with these parameters.")
            if params.get("showDeleted") == "false":
                raise bad("showDeleted must be set to true when using syncToken.")
            try:
                since, was = json.loads(base64.b64decode(token))
            except (ValueError, TypeError):
                raise bad("Invalid sync token value.") from None
            if since < self.oldest_token:
                raise Error(410, "fullSyncRequired", "Sync token is no longer valid, a full sync is required.")
            assert was == same, "a list with a sync token has the parameters of the first one"
        if params.get("singleEvents") == "true":
            raise NotImplementedError
        if "pageToken" in params:
            items, count, key = self._page(params["pageToken"])
            assert key == same + (token or ""), "each page is asked for with the parameters of the first"
        else:
            count, items = self.count, []
            lag, self.lists_lag = self.lists_lag > 0, max(0, self.lists_lag - 1)
            for e in cal.events.values():
                if lag:
                    e = cal.before.get(e["id"], e)
                    if e is None:
                        continue
                if types and e.get("eventType", "default") not in types:
                    continue
                if "iCalUID" in params and e["iCalUID"] != params["iCalUID"]:
                    continue
                if since is not None:
                    if cal.changed[e["id"]] <= since:
                        continue
                elif "updatedMin" in params:  # "entries deleted since this time will always be included"
                    if datetime.fromisoformat(e["updated"]) < datetime.fromisoformat(params["updatedMin"]):
                        continue
                elif e["status"] == "cancelled" and params.get("showDeleted") != "true":
                    # "Cancelled instances of recurring events (but not the underlying recurring event) will still be
                    # included if showDeleted and singleEvents are both False"
                    master = cal.events.get(e.get("recurringEventId", ""))
                    if master is None or master["status"] == "cancelled":
                        continue
                items.append(self._out(cal, e))
            # "The default is an unspecified, stable order"
            items.sort(key=lambda e: hashlib.md5(e["id"].encode()).digest())
        out = self._envelope(cal) | {"items": items[:size]}
        if len(items) > size:
            out["nextPageToken"] = self._keep(items[size:], count, same + (token or ""))
        else:
            out["nextSyncToken"] = base64.b64encode(json.dumps([count, same]).encode()).decode()
        return out

    def _size(self, params: dict[str, str]) -> int:
        size = int(params.get("maxResults", 250))
        if size < 1:
            raise bad("maxResults")
        return min(size, 2500, self.page)

    def _keep(self, items: list[Event], count: int, key: str) -> str:
        token = secrets.token_hex(8)
        self._pages[token] = (items, count, key)
        return token

    def _page(self, token: str) -> tuple[list[Event], int, str]:
        if token not in self._pages:
            raise bad("Invalid page token value.")
        return self._pages[token]

    def _list_instances(self, cal: Calendar, event: str, params: dict[str, str]) -> Event:
        m = self._find(cal, event)
        if not m.get("recurrence"):
            raise bad("Not a recurring event")
        size = self._size(params)
        if "pageToken" in params:
            items, _, _ = self._page(params["pageToken"])
        else:
            items = [i for i in self._instances(cal, m) if i["status"] != "cancelled" or "showDeleted" in params]
            if wanted := params.get("originalStart"):
                try:
                    at = datetime.fromisoformat(wanted)
                except ValueError:
                    raise bad("originalStart") from None
                if len(wanted) > 10 and at.tzinfo is None:
                    raise bad("originalStart")
                items = [
                    i for i in items if _at(i["originalStartTime"]) == (at if at.tzinfo else at.replace(tzinfo=UTC))
                ]
            for name in ("timeMin", "timeMax"):
                if name in params:
                    at = datetime.fromisoformat(params[name])
                    if at.tzinfo is None:
                        raise bad(name)
                    items = [i for i in items if (_at(i["end"]) >= at if name == "timeMin" else _at(i["start"]) < at)]
            items = [self._out(cal, i) for i in items]
        out = self._envelope(cal) | {"items": items[:size]}
        if len(items) > size:
            out["nextPageToken"] = self._keep(items[size:], 0, "")
        return out

    # -- writing --

    def _may_change(self, old: Event, sent: Event) -> None:
        organizer = old.get("organizer") or {}
        if set(sent) & _MAIN and not organizer.get("self") and not old.get("guestsCanModify"):
            raise Error(403, "forbiddenForNonOrganizer", "Shared properties can only be changed by the organizer.")
        kind = old.get("eventType", "default")
        if kind == "birthday" and set(sent) - {"colorId", "summary", "reminders", "start", "end"}:
            raise bad("Not for a birthday", "eventTypeRestriction")
        if kind == "fromGmail" and set(sent) & (_MAIN - {"status", "visibility"}):
            raise bad("Not for an event from Gmail", "eventTypeRestriction")

    def _clean(self, sent: Event, all_day: bool | None) -> Event:
        if unknown := set(sent) - _WRITABLE - _READ_ONLY:
            raise bad(f"Unknown name {unknown}")
        e = {k: copy.deepcopy(v) for k, v in sent.items() if k in _WRITABLE}
        for name in ("summary", "location", "description"):
            if e.get(name) is not None:
                if not isinstance(e[name], str):
                    raise bad(name)
                e[name] = e[name].replace("\r\n", "\n").strip()
                if len(e[name]) > (8192 if name == "description" else 1024):
                    raise bad(f"{name} is too long")
        if e.get("status") not in (None, "confirmed", "tentative", "cancelled"):
            raise bad("status")
        return e

    @staticmethod
    def _merge_private(old: Event, new: Event | None) -> Event:
        out = copy.deepcopy(old or {})
        for side, props in (new or {}).items():
            if side not in ("private", "shared"):
                raise bad("extendedProperties")
            mine = out.setdefault(side, {})
            for k, v in (props or {}).items():
                if v is None:
                    mine.pop(k, None)
                elif not isinstance(v, str):
                    raise bad("extendedProperties are strings")
                elif len(k) <= 44:  # "properties with longer keys will be silently dropped"
                    mine[k] = v[:1024]  # "properties with longer values will be silently truncated"
        everything = [(k, v) for props in out.values() for k, v in props.items()]
        if len(everything) > 300 or sum(len((k + v).encode()) for k, v in everything) > 32 * 1024:
            raise bad("Too many extended properties")
        return {side: props for side, props in out.items() if props}

    def _whole(self, e: Event) -> None:
        """Whether an event as it would become is one."""
        e["start"], e["end"] = (_check_when(e.get(n), n) for n in ("start", "end"))
        if ("date" in e["start"]) != ("date" in e["end"]):
            raise bad("The start and end times must either both be date or both be dateTime.")
        if _at(e["end"]) < _at(e["start"]) or ("date" in e["start"] and _at(e["end"]) == _at(e["start"])):
            raise bad("The specified time range is empty.", "timeRangeEmpty")
        for n in ("start", "end"):
            if "date" in e[n]:
                e[n].pop("timeZone", None)
        if e.get("recurrence"):
            if e.get("recurringEventId"):
                raise bad("An instance cannot repeat")
            if "dateTime" in e["start"] and not ("timeZone" in e["start"] and "timeZone" in e["end"]):
                raise bad("Missing time zone definition for start time.")
            e["recurrence"] = _check_recurrence(e["recurrence"], "date" in e["start"])
        else:
            e.pop("recurrence", None)

    def insert(self, cal: Calendar, sent: Event) -> Event:
        new = self._clean(sent, None)
        event = new.get("id") or base64.b32hexencode(secrets.token_bytes(16)).decode().rstrip("=").lower()
        if not _ID.fullmatch(event):
            raise bad("Invalid resource id value.")
        if event in cal.events:  # "deleted" does not make an id free
            raise Error(409, "duplicate", "The requested identifier already exists.")
        if new.get("recurringEventId") or new.get("originalStartTime") or new.get("eventType", "default") != "default":
            raise bad("Not in an insert")
        props = self._merge_private({}, new.pop("extendedProperties", None))
        e = {k: v for k, v in new.items() if v not in (None, "")}
        if props:
            e["extendedProperties"] = props
        self._whole(e)
        me = {"email": ME, "self": True}
        e = {
            "kind": "calendar#event",
            "status": "confirmed",
            "iCalUID": f"{event}@google.com",
            "created": _rfc(datetime.fromtimestamp(self.now(), UTC)),
            "sequence": 0,
            "reminders": {"useDefault": True},
            "eventType": "default",
            "creator": dict(me),
            "organizer": dict(me),
            **e,
            "id": event,
        }
        return self._store(cal, e)

    def patch(self, cal: Calendar, old: Event, sent: Event, whole: bool = False) -> Event:
        for k in _IMMUTABLE & set(sent):
            if sent[k] != old.get(k) and not (k == "originalStartTime" and _at(sent[k]) == _at(old[k])):
                raise bad(f"{k} cannot be changed")
        new = self._clean(sent, None)
        e = copy.deepcopy(old)
        if whole:
            e = {k: v for k, v in e.items() if k not in _WRITABLE or k in _IMMUTABLE or k in ("status", "sequence")}
        for k, v in new.items():
            if k == "extendedProperties":
                e[k] = self._merge_private({} if whole else e.get(k) or {}, v)
                if not e[k]:
                    del e[k]
            elif isinstance(v, dict) and k in ("start", "end") and not whole:
                e[k] = {**e.get(k, {}), **v}  # patch: what is not named stays
            elif v is None or v == "" or v == []:
                e.pop(k, None)
            else:
                e[k] = v
        self._whole(e)
        if e.get("recurringEventId") in cal.events and cal.events[e["recurringEventId"]]["status"] == "cancelled":
            raise Error(410, "deleted", "Resource has been deleted")
        timing = [(x["start"], x["end"]) for x in (old, e)]
        moved = [self._timing(cal, x) for x in timing]
        if moved[0] != moved[1]:
            e["sequence"] = e.get("sequence", 0) + 1
        if not old.get("recurringEventId") and old.get("recurrence"):
            if not e.get("recurrence"):
                for x in self._exceptions(cal, old):
                    self._cancel(cal, x)
            else:
                if self.stamps == "earlier":
                    self._rewrite(cal, old, e, new, moved[0] != moved[1])
                    return self._store(cal, e)
                e = self._store(cal, e)
                self._shift = 0.0 if self.stamps == "equal" else 0.005
                self._rewrite(cal, old, e, new, moved[0] != moved[1])
                self._shift = None
                return e
        return self._store(cal, e)

    def _timing(self, cal: Calendar, ends: tuple[Event, Event]) -> Any:
        return [(self._wall(cal, x), x.get("timeZone")) for x in ends]

    def _exceptions(self, cal: Calendar, master: Event) -> list[Event]:
        return [e for e in list(cal.events.values()) if e.get("recurringEventId") == master["id"]]

    def _cancel(self, cal: Calendar, e: Event) -> None:
        if e["status"] != "cancelled":
            self._store(cal, {**e, "status": "cancelled"})

    def _rewrite(self, cal: Calendar, old: Event, new: Event, sent: Event, moved: bool) -> None:
        if self.rewrites == "kept":
            return
        fields = set(sent) - {"start", "end", "recurrence", "status", "extendedProperties", "sequence", "id"}

        def day_of(original: dict[str, str], m: Event) -> str:
            zone = ZoneInfo(m["start"].get("timeZone") or cal.tz) if self.rewrites == "local" else UTC
            return original.get("date") or _at(original).astimezone(zone).date().isoformat()

        there = {day_of(original, new): (s, original)
                 for s, original in self._pattern(cal, new)}  # fmt: skip
        for x in self._exceptions(cal, old):
            if moved and self.rewrites == "reported":
                if x["status"] == "cancelled":  # the date is back
                    self._drop(cal, x["id"])
                else:  # "the old ID becomes cancelled"
                    self._cancel(cal, x)
            elif moved:
                day = day_of(x["originalStartTime"], old)
                self._drop(cal, x["id"])
                if day in there:
                    suffix, original = there[day]
                    self._store(cal, {**x, "id": f"{old['id']}_{suffix}", "originalStartTime": original})
            elif fields and self.rewrites == "reported" and x["status"] != "cancelled":
                changed = copy.deepcopy(x)
                for f in fields:
                    if f in new:
                        changed[f] = copy.deepcopy(new[f])
                    else:
                        changed.pop(f, None)
                self._store(cal, changed)

    def _drop(self, cal: Calendar, event: str) -> None:
        cal.events.pop(event, None)
        cal.changed.pop(event, None)
        cal.before.pop(event, None)

    def remove(self, cal: Calendar, e: Event) -> None:
        for x in self._exceptions(cal, e):
            self._cancel(cal, x)
        self._cancel(cal, e)

    def _store(self, cal: Calendar, e: Event) -> Event:
        self.count += 1
        if self._shift is None:
            self._last = round(max(self.now(), self._last + 0.001), 3)  # never the same millisecond twice
        else:
            self._last, self._shift = round(self._last + self._shift, 3), 0.0
        e["updated"] = datetime.fromtimestamp(self._last, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        e["etag"] = f'"{round(self._last * 1000) * 2}{self.count % 10}"'
        cal.before[e["id"]] = cal.events.get(e["id"])
        cal.events[e["id"]] = e
        cal.changed[e["id"]] = self.count
        return e

    # -- OAuth --

    def consent(self, url: str, say_yes: bool = True, scopes: set[str] | None = None) -> dict[str, str]:
        """A person on Google's page: the query their browser goes to the redirect address with."""
        q = dict(parse_qsl(urlsplit(url).query))
        assert urlsplit(url).netloc == "accounts.google.com"
        assert q["client_id"] == self.client[0]
        assert q["response_type"] == "code"
        loopback = re.fullmatch(r"http://(127\.0\.0\.1|localhost)(:\d+)?/", q["redirect_uri"])
        assert q["redirect_uri"] in self.redirects or loopback, "redirect_uri_mismatch"
        assert q["code_challenge_method"] == "S256"
        back = {"state": q["state"], "iss": "https://accounts.google.com"}
        if not say_yes:
            return back | {"error": "access_denied"}
        code = "4/" + secrets.token_urlsafe(16)
        scope = " ".join(s for s in q["scope"].split() if scopes is None or s in scopes)
        self.codes[code] = {
            "redirect_uri": q["redirect_uri"],
            "challenge": q["code_challenge"],
            "scope": scope,
            "offline": str(q.get("access_type") == "offline" and "consent" in q.get("prompt", "")),
        }
        return back | {"code": code, "scope": scope}

    def _oauth(self, path: str, form: dict[str, str]) -> tuple[int, Any]:
        if path == "/revoke":
            if self.refresh_tokens.pop(form.get("token", ""), None) is None:
                return 400, {"error": "invalid_token"}
            self.access_tokens.clear()
            return 200, {}
        if (form.get("client_id"), form.get("client_secret")) != self.client:
            return 401, {"error": "invalid_client"}
        out: dict[str, Any] = {"token_type": "Bearer", "expires_in": 3599}
        if form.get("grant_type") == "authorization_code":
            code = self.codes.pop(form.get("code", ""), None)
            digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            if not code or code["challenge"] != challenge or code["redirect_uri"] != form.get("redirect_uri"):
                return 400, {"error": "invalid_grant", "error_description": "Bad Request"}
            out["scope"] = code["scope"]
            if code["offline"] == "True":
                out["refresh_token"] = "1//" + secrets.token_urlsafe(16)
                self.refresh_tokens[out["refresh_token"]] = code["scope"]
        elif form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") not in self.refresh_tokens:
                return 400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
            out["scope"] = self.refresh_tokens[form["refresh_token"]]
        else:
            return 400, {"error": "unsupported_grant_type"}
        out["access_token"] = "ya29." + secrets.token_urlsafe(16)
        self.access_tokens[out["access_token"]] = self.now() + 3599
        return 200, out


_ENDS = ("start", "end")


class Person:
    """Somebody with calendar.google.com open. Dates are those of the pattern; fields are the API's names, and
    `start`/`end` are local times as `2026-12-29T18:00` or `2026-12-29`."""

    def __init__(self, google: FakeGoogle, calendar: str = "primary") -> None:
        self.g, self.calendar = google, calendar

    @property
    def cal(self) -> Calendar:
        return self.g.calendars[self.calendar]

    def _fields(self, fields: Event, tz: str | None = None) -> Event:
        for n in _ENDS:
            if isinstance(fields.get(n), str):
                at = fields[n]
                fields[n] = (
                    {"date": at, "dateTime": None, "timeZone": None}
                    if len(at) == 10
                    else {"dateTime": at + ":00", "timeZone": tz or self.cal.tz, "date": None}
                )
        return fields

    def add(self, summary: str, start: str, end: str, tz: str | None = None, **fields: Any) -> str:
        """A new event; `eventType`, `organizer`, … are put in as they are."""
        own = {k: fields.pop(k) for k in ("eventType", "organizer", "locked", "birthdayProperties") if k in fields}
        e = self.g.insert(self.cal, self._fields({"summary": summary, "start": start, "end": end, **fields}, tz))
        self.g._store(self.cal, e | own)
        return e["id"]

    def _one(self, event: str, day: str) -> Event:
        m = self.cal.events[event]
        for i in self.g._instances(self.cal, m):
            o = i["originalStartTime"]
            zone = ZoneInfo(m["start"].get("timeZone") or self.cal.tz)
            if day == (o.get("date") or _at(o).astimezone(zone).date().isoformat()) and i["status"] != "cancelled":
                return i
        raise KeyError(f"{event} has nothing on {day}")

    def edit(self, event: str, **fields: Any) -> None:
        """A single event, or all of a series."""
        e = self.cal.events[event]
        self.g.patch(self.cal, e, self._fields(fields, e["start"].get("timeZone")))

    def edit_date(self, event: str, day: str, **fields: Any) -> None:
        """ "This event"."""
        e = self._one(event, day)
        self.g.patch(self.cal, e, self._fields(fields, e["start"].get("timeZone")))

    def delete(self, event: str) -> None:
        self.g.remove(self.cal, self.cal.events[event])

    def delete_date(self, event: str, day: str) -> None:
        self.g.patch(self.cal, self._one(event, day), {"status": "cancelled"})

    def drag(self, event: str, minutes: int, day: str | None = None) -> None:
        """To another time: one date, or (without `day`) the event or the whole series."""
        e = self._one(event, day) if day else self.cal.events[event]
        zone = e["start"].get("timeZone") or self.cal.tz
        new = {}
        for n in _ENDS:
            at = datetime.fromisoformat(self.g._wall(self.cal, e[n])) + timedelta(minutes=minutes)
            new[n] = at.date().isoformat() if "date" in e[n] else at.isoformat(timespec="minutes")
        self.g.patch(self.cal, e, self._fields(new, zone))

    def edit_following(self, event: str, day: str, **fields: Any) -> str:
        """ "This and following events": the series ends before that date, and a copy with all it had, our private
        properties too, goes on from it as <id>_R<start>. Exceptions from there on go with it."""
        m, first = self.cal.events[event], self._one(event, day)
        start = first["originalStartTime"]
        stamp = start["date"].replace("-", "") if "date" in start else f"{_at(start):%Y%m%dT%H%M%S}"
        rest = {k: copy.deepcopy(v) for k, v in m.items() if k not in ("etag", "updated")}
        new = f"{event}_R{stamp}"
        while new in self.cal.events:  # split at that date before, and made longer since: that one is not written over
            new += f"_R{stamp}"
        rest |= {"id": new, "iCalUID": f"{new}@google.com"}
        rest["start"], rest["end"] = copy.deepcopy(first["start"]), copy.deepcopy(first["end"])
        last = _at(start) - timedelta(days=1 if "date" in start else 0, seconds=0 if "date" in start else 1)
        until = f"{last:%Y%m%d}" if "date" in start else f"{last:%Y%m%dT%H%M%SZ}"
        rules = [re.sub(r";(UNTIL|COUNT)=\w+", "", r) + f";UNTIL={until}" for r in m["recurrence"] if "RRULE" in r]
        if self.g.cut_keeps_exdates:
            rules += [r for r in m["recurrence"] if "RRULE" not in r]
        later = [x for x in self.g._exceptions(self.cal, m) if _at(x["originalStartTime"]) >= _at(start)]
        self.g._store(self.cal, {**m, "recurrence": rules})
        self.g._store(self.cal, rest)
        for x in later:
            self.g._drop(self.cal, x["id"])
            new = f"{rest['id']}_{x['id'].rpartition('_')[2]}"
            self.g._store(self.cal, {**x, "id": new, "recurringEventId": rest["id"], "iCalUID": rest["iCalUID"]})
        if fields:
            self.edit(rest["id"], **fields)
        return rest["id"]

    def delete_following(self, event: str, day: str) -> None:
        self.delete(self.edit_following(event, day))
