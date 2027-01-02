"""Random edits here and in every linked calendar at the same time, with everything going wrong on the way: afterwards
all have the same, nothing twice, nothing lost, and nobody writes any more.

FAMILY_EDITS and FAMILY_SEED make it longer or another one:
    FAMILY_EDITS=20000 FAMILY_SEED=7 uv run pytest tests/test_family_converge.py
"""

from __future__ import annotations

import contextlib
import json
import os
import random
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import httpx
import pytest
from family_fakes.caldav_fake import FakeDav
from family_fakes.google_fake import FakeGoogle
from family_fakes.outlook_fake import Fault, OutlookFake

from chairframe.family import ical, recur
from chairframe.family.google import GoogleCalendar
from chairframe.family.model import Series, Service
from chairframe.family.outlook import OutlookCalendar, Tokens
from chairframe.family.series import canon, on_date, outward
from chairframe.family.store import Store
from chairframe.family.sync import Syncer

EDITS = int(os.environ.get("FAMILY_EDITS", "480"))
SEED = int(os.environ.get("FAMILY_SEED", "1"))
HOME = "Europe/Oslo"


DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class Crash(BaseException):
    """The power went."""


class Calendar(Protocol):
    """What a pretend service must have to take part: the adapter, and a person who uses it with another app."""

    fault: Callable[[bool], str | None]  # called before each request (True: it writes): "before", "after", "429"

    def service(self) -> Service: ...
    def series(self) -> dict[str, Series]: ...
    def create(self, n: int, s: Series) -> None: ...
    def edit(self, i: str, s: Series) -> None: ...
    def remove(self, i: str) -> None: ...
    def expire(self) -> None: ...
    def writes(self) -> int: ...


class Dav:
    def __init__(self, clock: Callable[[], float], **kw: Any) -> None:
        self.dav = FakeDav(clock, **kw)
        self.dav.fault = lambda method, path: self.fault(method in ("PUT", "DELETE"))
        self.fault: Callable[[bool], str | None] = lambda writes: None

    def service(self) -> Service:
        return self.dav.service()

    def series(self) -> dict[str, Series]:
        return self.dav.series()

    def create(self, n: int, s: Series) -> None:
        uid = f"person-{n}@example.com"
        self.dav.put(ical.write(outward(s), uid, None, HOME, self.dav.clock()), f"{uid}.ics")

    def edit(self, i: str, s: Series) -> None:
        text = self.dav.events()[i][1]
        self.dav.put(ical.write(outward(s), ical.read(text).uid, text, HOME, self.dav.clock()), i)

    def remove(self, i: str) -> None:
        self.dav.remove(i)

    def expire(self) -> None:
        self.dav.expire()

    def writes(self) -> int:
        return self.dav.writes


class Token:
    def access(self, stale: str = "") -> str:
        return "access-0"


class Google:
    """People edit it as in Google's own app: each change is one request, for the series or for one date."""

    def __init__(self, clock: Callable[[], float], rewrites: str = "reported") -> None:
        self.g = FakeGoogle(HOME, 0.0, clock, rewrites, page=9)
        self.g.fault = self._fault
        self.fault: Callable[[bool], str | None] = lambda writes: None

    def _fault(self, method: str, path: str) -> str | None:
        kinds = {"before": "timeout_before", "after": "timeout_after", "429": "429", "500": "503"}
        return kinds.get(self.fault(method != "GET") or "")

    def service(self) -> Service:
        client = httpx.Client(transport=self.g.transport())
        return GoogleCalendar(Token(), "primary", client=client, sleep=lambda _: None)

    def series(self) -> dict[str, Series]:
        fault, self.g.fault = self.g.fault, None
        found = {r.remote_id: r.series for r in self.service().changes(None).items if r.series}
        self.g.fault = fault
        return found

    def create(self, n: int, s: Series) -> None:
        rule = {"recurrence": [f"RRULE:{outward(s).rrule}"]} if s.rrule else {}
        self.g.person.add(s.title, s.start, s.end, s.tz or None, location=s.location, description=s.notes, **rule)

    def edit(self, i: str, s: Series) -> None:
        with contextlib.suppress(KeyError):  # a date that is not on the screen after all
            self._edit(i, s)

    def _edit(self, i: str, s: Series) -> None:
        was = canon(self.series()[i], HOME)
        assert was
        own = {"title": "summary", "location": "location", "notes": "description"}
        put: dict[str, Any] = {name: getattr(s, f) for f, name in own.items() if getattr(s, f) != getattr(was, f)}
        if (was.start, was.end, was.tz, was.rrule) != (s.start, s.end, s.tz, s.rrule):
            for name, at in (("start", s.start), ("end", s.end)):
                day = {"date": at, "dateTime": None, "timeZone": None}
                put[name] = day if s.all_day else {"dateTime": at + ":00", "timeZone": s.tz, "date": None}
            put["recurrence"] = [f"RRULE:{outward(s).rrule}"] if s.rrule else []
        if put:
            self.g.person.edit(i, **put)
            return
        for d in sorted({*s.overrides} | {*was.overrides}):
            a, b = was.overrides.get(d) or {}, s.overrides.get(d) or {}
            if a == b or a.get("cancelled"):
                continue
            if b.get("cancelled"):
                self.g.person.delete_date(i, d)
                continue
            start, end = on_date(s.start, s.end, d)
            whole = {"summary": s.title, "location": s.location, "description": s.notes, "start": start, "end": end}
            whole |= {own.get(k, k): v for k, v in b.items()}
            if len(whole["start"]) == len(s.start):  # an all-day date in a series with times is not for this fake
                self.g.person.edit_date(i, d, **whole)

    def remove(self, i: str) -> None:
        self.g.person.delete(i)

    def expire(self) -> None:
        self.g.expire_tokens()

    def writes(self) -> int:
        return sum(method != "GET" for method, _ in self.g.requests)


class Outlook:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.o, self.clock = OutlookFake(clock(), 0.0), clock
        self.o.refresh.add("rt0")
        self.o._fault = self._fault  # type: ignore[method-assign]
        self.fault: Callable[[bool], str | None] = lambda writes: None
        self.calm = False

    def _fault(self, method: str, path: str) -> Fault | None:
        self.o.time = max(self.o.time, self.clock())
        what = None if self.calm or "/me/" not in path else self.fault(method != "GET")
        kinds = {
            "before": Fault("timeout"),
            "after": Fault("timeout", after=True),
            "429": Fault("429"),
            "500": Fault("503"),
        }
        return kinds.get(what or "")

    def service(self) -> Service:
        client = self.o.client()
        first = {"access_token": "", "expires_at": 0, "refresh_token": "rt0"}
        tokens = Tokens("client-1", first, lambda data: None, client)
        return OutlookCalendar(tokens, tz=HOME, client=client, now=self.clock, sleep=lambda s: None)

    def series(self) -> dict[str, Series]:
        self.calm = True
        found = {r.remote_id: r.series for r in self.service().changes(None).items if r.series}
        self.calm = False
        return found

    def _body(self, s: Series) -> dict[str, Any]:
        o = OutlookCalendar(None, tz=HOME)  # type: ignore[arg-type]
        rule = o._rule(outward(s))
        texts = {
            "subject": s.title,
            "location": {"displayName": s.location},
            "body": {"contentType": "text", "content": s.notes},
        }
        return texts | o._when(s, rule)

    def fits(self, s: Series) -> bool:
        return OutlookCalendar(None, tz=HOME).fits(outward(s)) is None  # type: ignore[arg-type]

    def create(self, n: int, s: Series) -> None:
        self.o.person_makes(**self._body(s if self.fits(s) else replace(s, rrule="")))

    def edit(self, i: str, s: Series) -> None:
        if not self.fits(s):
            return
        was = canon(self.series()[i], HOME)
        assert was
        old, new = self._body(was), self._body(s)
        put = {k: v for k, v in new.items() if old[k] != v}
        if put.keys() & {"start", "end", "isAllDay", "recurrence"}:
            put |= {k: new[k] for k in ("start", "end", "isAllDay", "recurrence")}
        if put:
            self.o.person_edits(i, **put)
            return
        for d in sorted({*s.overrides} | {*was.overrides}):
            a, b = was.overrides.get(d) or {}, s.overrides.get(d) or {}
            if a == b or a.get("cancelled"):
                continue
            if b.get("cancelled"):
                self.o.person_deletes(i, d)
                continue
            start, end = on_date(s.start, s.end, d)
            one = replace(s, start=start, end=end, rrule="", overrides={})
            one = replace(one, **b)
            if len(one.start) == len(s.start):
                body = self._body(one)
                del body["recurrence"]
                self.o.person_edits(i, d, **body)

    def remove(self, i: str) -> None:
        self.o.person_deletes(i)

    def expire(self) -> None:
        self.o.oldest = self.o.version + 1

    def writes(self) -> int:
        return sum(method != "GET" and "/me/" in path for method, path in self.o.requests)


Make = Callable[[Callable[[], float]], Calendar]
# Which calendars a house has linked. Others join here.
HOUSES: dict[str, list[Make]] = {
    "dav": [
        lambda clock: Dav(clock, page=7),
        lambda clock: Dav(clock, icloud=False),
        lambda clock: Dav(clock, icloud=False, sync=False),
    ],
    "apple+google": [Dav, Google],
    "apple+outlook": [Dav, Outlook],
    "all": [Dav, Google, Outlook],
}


class Chaos:
    def __init__(self, path: Path, seed: int, factories: list[Make]) -> None:
        self.r = random.Random(seed)
        self.path, self.now, self.n = path, 1_798_466_400.0, 0
        self.deleted: set[str] = set()
        self.made: set[str] = set()
        self.calendars = {str(i): make(self.clock) for i, make in enumerate(factories)}
        self.trouble = 0.0
        for c in self.calendars.values():
            c.fault = self.fault
        self.counts: dict[str, int] = {}
        self.open()
        self.store.apply("wall", [{"coll": "settings", "key": "family", "set": {"tz": HOME}}])
        for i in self.calendars:
            self.sync.add_account("fake", i, f"calendar {i}")
        self.accounts = [a["key"] for a in self.sync.accounts()]

    def open(self) -> None:
        self.store = Store(self.path / "family.sqlite3", clock=self.clock, durable=False)
        services = {"fake": lambda a: self.calendars[a.calendar].service()}
        self.sync = Syncer(self.store, self.path, services, self.clock)

    def clock(self) -> float:
        return self.now

    def count(self, what: str) -> None:
        self.counts[what] = self.counts.get(what, 0) + 1

    def fault(self, writes: bool) -> str | None:
        self.now += self.r.random()
        if self.r.random() >= self.trouble:
            if self.trouble and self.r.random() < 0.05:
                self.edit()  # while the request is on its way
            return None
        what = self.r.choice(("before", "after", "429", "500", "crash"))
        self.count(what)
        if what == "crash":
            raise Crash
        return what

    # what people do

    def moment(self) -> datetime:
        near_change = self.r.random() < 0.3
        day = self.r.choice((date(2027, 3, 26), date(2027, 10, 29))) if near_change else date(2027, 1, 4)
        day += timedelta(days=self.r.randrange(5 if near_change else 60))
        return datetime(day.year, day.month, day.day, self.r.choice((0, 1, 2, 3, 9, 17, 23)), self.r.choice((0, 30)))

    def when(self) -> dict[str, Any]:
        at = self.moment()
        if self.r.random() < 0.2:
            end = at.date() + timedelta(days=self.r.randint(1, 3))
            return {"start": at.date().isoformat(), "end": end.isoformat(), "all_day": True, "tz": ""}
        end = at + timedelta(minutes=self.r.choice((0, 30, 60, 600)))
        tz = self.r.choice((HOME, HOME, HOME, "America/New_York", "Asia/Tokyo", "UTC"))
        form = "%Y-%m-%dT%H:%M"
        second = self.r.choice(([], ["start"], ["end"], ["start", "end"])) if 0 < at.hour < 4 else []
        return {"start": at.strftime(form), "end": end.strftime(form), "all_day": False, "tz": tz, "second": second}

    def rule(self, start: str) -> str:
        """Mostly one the first date is on, as the pages make them."""
        first = date.fromisoformat(start[:10])
        day, nth = first.weekday(), (first.day - 1) // 7 + 1
        both = ",".join(DAYS[d] for d in sorted({day, (day + 2) % 7}))
        rules = ["", "FREQ=DAILY;COUNT=20", "FREQ=WEEKLY", f"FREQ=WEEKLY;INTERVAL=2;BYDAY={both}"]
        rules += [
            "FREQ=WEEKLY;UNTIL=20271201",
            f"FREQ=MONTHLY;BYDAY={nth if nth < 5 else -1}{DAYS[day]}",
            "FREQ=YEARLY",
        ]
        return self.r.choice(rules) if self.r.random() < 0.95 else "FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=12"

    def text(self) -> str:
        return self.r.choice(
            ("Football", "Dinner; at 6, bring cake", "Tannlege æøå", "Line\nbreak", "x" * 120, "🎉")
        ) + str(self.r.randrange(1000))

    def mark(self) -> str:
        self.n += 1
        self.made.add(f"#{self.n}")
        return f"#{self.n}"

    def single(self, s: Series) -> tuple[str, dict[str, Any] | None] | None:
        """A date of a series and what becomes of it."""
        first = date.fromisoformat(s.start[:10])
        days = recur.dates(s, first, first + timedelta(days=400))[:12]
        if not s.rrule or not days:
            return None
        day = self.r.choice(days).isoformat()
        what = self.r.random()
        if what < 0.25:
            return day, {"cancelled": True}
        if what < 0.4:
            return day, None
        own: dict[str, Any] = {}
        if self.r.random() < 0.6:
            w = self.when()
            if w["all_day"] == s.all_day or self.r.random() < 0.2:
                own |= {f: w[f] for f in ("start", "end", "second") if f in w}
        for f in ("title", "location", "notes"):
            if self.r.random() < 0.3:
                own[f] = self.text() if f != "location" or self.r.random() < 0.7 else ""
        return (day, own) if own else None

    def edit(self) -> None:
        self.now += self.r.expovariate(1 / 20)
        side = self.r.choice((None, None, *self.calendars.values()))
        self.edit_here() if side is None else self.edit_there(side)

    def apply(self, op: dict[str, Any]) -> None:
        (out,) = self.store.apply("wall", [op])
        assert "error" not in out, (op, out)

    def edit_here(self) -> None:
        events, r = self.store.all("events"), self.r.random()
        if not events or (r < 0.2 and len(events) < 60) or len(events) < 10:
            fields = {**self.when(), "title": self.text(), "notes": self.mark()}
            fields["rrule"] = self.rule(fields["start"])
            self.count("create here")
            return self.apply({"coll": "events", "key": f"h{self.n}", "set": fields})
        key = self.r.choice(sorted(events))
        s = self.hub_series(key)
        if r < 0.27:
            self.deleted.add(s.notes)
            self.count("delete here")
            return self.apply({"coll": "events", "key": key, "delete": True, "base": self.store.rev})
        if r < 0.3 and s.rrule:
            first = date.fromisoformat(s.start[:10])
            if days := recur.dates(s, first, first + timedelta(days=100))[1:]:
                on, notes = self.r.choice(days).isoformat(), self.mark()
                self.count("split here")
                put = {"notes": notes, "title": self.text()}
                op = {"coll": "events", "key": key, "split": on, "to": f"h{self.n}", "set": put}
                return self.apply(op)
        if r < 0.6 and (one := self.single(s)):
            day, own = one
            self.count("single date here")
            op = {"coll": "overrides", "key": f"{key}@{day}"}
            if own is None:
                return self.apply({**op, "delete": True})
            return self.apply({**op, "set": own | ({"cancelled": False} if "cancelled" not in own else {})})
        self.count("edit here")
        self.apply({"coll": "events", "key": key, "set": self.some_fields(s.start)})

    def some_fields(self, start: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while not out:
            if self.r.random() < 0.4:
                out["title"] = self.text()
            if self.r.random() < 0.2:
                out["location"] = self.text() if self.r.random() < 0.7 else ""
            if self.r.random() < 0.3:
                out |= self.when()
            if self.r.random() < 0.2:
                out["rrule"] = self.rule(out.get("start", start))
        return out

    def edit_there(self, c: Calendar) -> None:
        series, r = c.series(), self.r.random()
        if not series or (r < 0.2 and len(series) < 60):
            when = self.when()
            s = canon(Series(self.text(), notes=self.mark(), rrule=self.rule(when["start"]), **when), HOME)
            assert s
            self.count("create there")
            return c.create(self.n, s)
        i = self.r.choice(sorted(series))
        s = canon(series[i], HOME)
        assert s
        if r < 0.27:
            self.deleted.add(s.notes)
            self.count("delete there")
            return c.remove(i)
        if r < 0.6 and (one := self.single(s)):
            day, own = one
            s.overrides.pop(day, None)
            if own:
                s.overrides[day] = own
            self.count("single date there")
        else:
            s = replace(s, **self.some_fields(s.start))
            self.count("edit there")
        s = canon(s, HOME)
        assert s
        c.edit(i, s)

    # and what the server does

    def step(self, account: str) -> bool:
        try:
            report = self.sync.step(account)
        except Crash:
            self.store.close()
            self.open()
            return False
        if report.state == "check":
            self.sync.answer(account, "accept")
        # An event the account says it cannot keep up to date is tried again now and then: that is peace too
        waits = next(x["wall_only"] for x in self.sync.accounts() if x["key"] == account)
        return report.quiet or (report.state == "ok" and not report.hub and 0 < report.failed <= waits)

    def hub_series(self, key: str) -> Series:
        e = self.store.get("events", key)
        assert e
        s = Series(**{f: e.get(f) or "" for f in ("title", "start", "end", "tz", "location", "notes", "rrule")})
        s.overrides, s.second = self.store.overrides(key), e.get("second") or []
        c = canon(s, HOME)
        assert c
        return c

    def settle(self) -> None:
        self.trouble = 0.0
        for _ in range(12):
            self.now += 7 * 3600
            if all([self.step(a) for a in self.accounts]):
                break
        else:
            raise AssertionError(f"no peace: {self.sync.accounts()}")
        writes = [c.writes() for c in self.calendars.values()]
        assert all([self.step(a) for a in self.accounts])
        assert [c.writes() for c in self.calendars.values()] == writes, "still writing"

    def check(self) -> None:
        self.settle()
        here = [self.hub_series(k) for k in self.store.all("events")]
        marks = [s.notes for s in here]
        assert len(marks) == len(set(marks)), "an event is there twice"
        assert set(marks) >= self.made - self.deleted, "an event is lost"
        for a, (i, c) in zip(self.sync.accounts(), self.calendars.items(), strict=True):
            with self.store.transaction() as db:  # what this service cannot hold, and has been said so
                rows = db.execute("SELECT key FROM sync_links WHERE account=? AND why!=''", (a["key"],)).fetchall()
            unfit = {self.hub_series(k).notes for (k,) in rows}
            assert a["state"] == "ok" and bool(a["problem"]) == bool(unfit) and (isinstance(c, Outlook) or not unfit)
            want = sorted(show(s) for s in here if s.notes not in unfit)
            there = sorted(show(canon(s, HOME)) for s in c.series().values() if s.notes not in unfit)
            only = sorted(set(there) - set(want)), sorted(set(want) - set(there))
            assert there == want, f"calendar {i} is not the same: only there {only[0]}, only here {only[1]}"


def show(s: Series | None) -> str:
    assert s
    parts = (s.notes, s.title, s.start, s.end, s.tz, s.location, s.rrule)
    return f"{parts} {json.dumps(s.overrides, sort_keys=True)}"


@pytest.mark.parametrize("seed", range(SEED, SEED + 2))
@pytest.mark.parametrize("house", HOUSES)
def test_everything_at_once(tmp_path: Path, house: str, seed: int) -> None:
    c = Chaos(tmp_path, seed, HOUSES[house])
    left = EDITS // (2 * len(HOUSES))
    while left > 0:
        c.trouble = c.r.choice((0.0, 0.02, 0.1, 0.3))
        for _ in range(c.r.randint(1, 40)):
            for _ in range(c.r.choice((0, 1, 2, 10))):
                c.edit()
                left -= 1
            c.step(c.r.choice(c.accounts))
            if c.r.random() < 0.05:
                c.r.choice(list(c.calendars.values())).expire()
                c.count("lost token")
        c.check()
    print(sum(v for k, v in c.counts.items() if k.endswith("here") or k.endswith("there")), "edits", c.counts)
