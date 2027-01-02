"""Two linked calendars of one service, and people who move events from the one to the other. Random runs, like
family_stress.py, whose pretend people and services these are. With a judge of its own, that is simple because between
two rounds of the sync only one side touches an event: then there is one right answer, and nothing to argue about.

    two_calendars.py --seed 1 --edits 2000 [--runs 10] [--service google] [--mirror 10] [--trouble 0] [--trace "#12"]

What has to be so at rest: each event that nobody deleted is here exactly once, as it was last edited; once in every
calendar that holds all (`mirror`); in one that holds only its own, once if it is there, and there if somebody moved it
there or made it there last. Nobody deletes an event by moving it: a calendar that holds all gets it back, one that
holds only its own does not. An event that somebody deleted, anywhere, is nowhere."""

from __future__ import annotations

import argparse
import contextlib
import copy
import random
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import family_stress as fs
import httpx

from chairframe.family.caldav import CalDav
from chairframe.family.google import GoogleCalendar
from chairframe.family.outlook import OutlookCalendar, Tokens

DAYS = ("2027-05-04", "2027-05-12", "2027-06-03", "2026-11-10", "2026-03-20")  # two are past
LINKS = ("c", "cal-2")


class Way(httpx.BaseTransport):
    """The way to the service, where answers get lost."""

    def __init__(self, t: TwoCalendars, inner: httpx.BaseTransport) -> None:
        self.t, self.inner = t, inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        t, r = self.t, self.t.r
        request.read()
        bad = r.random() < t.trouble and not ("token" in str(request.url) and "microsoft" in str(request.url))
        what = r.choice(("before", "after", "503", "crash", "crash after")) if bad else ""
        t.tell(f"  {request.method} {request.url.path[-60:]} {what}")
        t.faults[what] += bool(what)
        if what == "before":
            raise httpx.ConnectTimeout("nothing there", request=request)
        if what == "503":
            return httpx.Response(503, json={}, request=request)
        if what == "crash":
            raise fs.Crash
        answer = self.inner.handle_request(request)
        if what == "after":
            raise httpx.ReadTimeout("no answer", request=request)
        if what == "crash after":
            raise fs.Crash
        answer.read()
        return answer


class TwoCalendars:
    def __init__(self, path: Path, seed: int, service: str, mirror: tuple[bool, bool], trouble: float, trace: str = ""):
        self.r = r = random.Random(seed * 1009 + 7)
        self.service, self.mirror, self.trace = service, mirror, trace
        self.trouble, self.per = 0.0, trouble
        self.faults: Counter[str] = Counter()
        self.kinds: Counter[str] = Counter()
        fixed = {"amid": "0", "daily": "0"}
        if service == "outlook":
            fixed |= {"if_match": "1", "filters_uid": "1"}
        self.h = h = fs.House(path, seed, fs.Options(fixed, services=(service,)))
        h.google.skew, h.outlook.skew, h.skew["apple"] = 0.0, 0.0, 0.0
        self.same_id = r.random() < 0.5  # Outlook: a moved event keeps its id, or gets another one
        self.keeps_marks = r.random() < 0.7  # Google: what we wrote into the event goes along
        self.second_dav = fs.FakeDav(h.clock, icloud=h.apple.icloud, page=h.apple.page)
        h.google.calendars["cal-2"] = type(h.google.calendars["primary"])(fs.HOME)
        transport = {"google": h.google.transport(), "outlook": h.outlook.client()._transport, "apple": None}[service]
        self.way = Way(self, transport) if transport else None
        self.davs = [Way(self, d.transport) for d in (h.apple, self.second_dav)]
        h.adapter = self.adapter  # type: ignore[method-assign]
        h.trouble, h.quiet = 0.0, True
        add = h.sync.add_account
        self.accounts = {c: add(service, c, c, login=service, mirror=m) for c, m in zip(LINKS, mirror, strict=True)}
        self.want: dict[str, dict[str, Any]] = {}  # of each event: what it has to be
        self.gone: set[str] = set()
        self.n = self.marks = 0

    def tell(self, what: str) -> None:
        if self.trace:
            print(f"{self.n:5} {what}")

    def adapter(self, a: Any) -> Any:
        h, second = self.h, a.calendar == "cal-2"
        if self.service == "apple":
            url = f"https://{fs.PARTITION}/1234/calendars/family/"
            way = self.davs[second]
            return CalDav(url, fs.USER, fs.PASSWORD, lambda: fs.HOME, transport=way, clock=h.clock)
        client = httpx.Client(transport=self.way)
        if self.service == "google":
            return GoogleCalendar(h, "cal-2" if second else "primary", client=client, sleep=h.sleep, tz=fs.HOME)
        tokens = Tokens("client-1", h.tokens, h.save_tokens, client)
        calendar = "cal-2" if second else ""
        return OutlookCalendar(tokens, calendar, tz=fs.HOME, client=client, now=h.clock, sleep=h.sleep)

    @contextlib.contextmanager
    def at(self, second: int) -> Iterator[Any]:
        """A person who has that calendar open. Those of family_stress know only one, so the other takes its place."""
        h, there = self.h, self.h.people[self.service]

        def swap() -> None:
            c = h.google.calendars
            c["primary"], c["cal-2"] = c["cal-2"], c["primary"]
            h.apple, self.second_dav = self.second_dav, h.apple
            for x in h.outlook.events.values():
                x.calendar = {"cal-main": "cal-2", "cal-2": "cal-main"}.get(x.calendar, x.calendar)

        if second:
            swap()
        try:
            yield there
        finally:
            if second:
                swap()

    # what people do

    def find(self, second: int, mark: str) -> list[fs.Ev]:
        with self.at(second) as p:
            return [e for e in p.all().values() if e.mark == mark]

    def words(self) -> str:
        return self.r.choice(("Dinner", "Swim", "Party", "Lunch", "Æøå")) + f" {self.r.randrange(1000)}"

    def edit(self, touched: dict[str, Any]) -> None:
        r = self.r
        self.n += 1
        self.h.now += r.choice((3, 20, 300))
        free = [m for m in self.want if m not in touched]
        if len(self.want) < 12 or not free or r.random() < 0.12:
            return self.create(touched)
        mark = r.choice(free)
        side = r.choice((0, 1, 0, 1, "wall"))
        here = self.find(side, mark) if side != "wall" else []
        if side != "wall" and len(here) != 1:
            side = "wall"
        touched[mark] = side
        x = r.random()
        if side == "wall":
            return self.change(mark, side) if x < 0.85 else self.delete(mark, side)
        if x < 0.45:
            for _ in range(r.choice((1, 1, 1, 2, 3))):  # and back again before we have read it
                self.move(mark, side)
                side = 1 - side
                if r.random() < 0.35:
                    self.h.now += r.choice((3, 300))
                    self.change(mark, side)
        elif x < 0.88:
            self.change(mark, side)
        else:
            self.delete(mark, side)

    def create(self, touched: dict[str, Any]) -> None:
        r = self.r
        self.marks += 1
        mark, side = f"#{self.marks}", r.choice((0, 1, "wall"))
        day, hour = r.choice(DAYS), r.randrange(7, 20)
        rule = r.choice(("", "", "FREQ=WEEKLY;COUNT=9", "FREQ=DAILY;COUNT=4"))
        w = {"title": f"{mark} {self.words()}", "location": r.choice(("", "Hall")), "notes": r.choice(("", "Cake")),
             "start": f"{day}T{hour:02}:00", "end": f"{day}T{hour + 1:02}:00", "rule": rule, "date": {}}  # fmt: skip
        self.want[mark], touched[mark] = w | {"home": side}, side
        self.kinds["create"] += 1
        self.say(mark, f"made by {side}: {w}")
        if side == "wall":
            put = {"title": w["title"], "location": w["location"], "notes": w["notes"], "tz": fs.HOME, "all_day": False}
            self.wall(f"wall.{self.marks}", put | {"start": w["start"], "end": w["end"], "rrule": rule})
        else:
            with self.at(side) as p:
                e = fs.Ev("", w["title"], w["location"], w["notes"], w["start"], w["end"], fs.HOME)
                e.rule = rule if self.service != "outlook" else ""
                self.h.marks = self.marks
                i = p.create(e)
                if self.service == "outlook" and rule:
                    weekly, day = "WEEKLY" in rule, fs.LONG_DAYS[fs.date.fromisoformat(w["start"][:10]).weekday()]
                    kind = {"type": "weekly", "daysOfWeek": [day]} if weekly else {"type": "daily"}
                    last = {"type": "numbered", "startDate": w["start"][:10], "numberOfOccurrences": 9 if weekly else 4}
                    p.o.person_edits(i, recurrence={"pattern": kind | {"interval": 1}, "range": last})

    def key(self, mark: str) -> str:
        found = [k for k in self.h.store.all("events") if (e := fs.read_hub(self.h.store, k)) and e.mark == mark]
        return found[0] if found else ""

    def wall(self, key: str, put: dict[str, Any] | None, coll: str = "events") -> None:
        op = {"coll": coll, "key": key, **({"set": put} if put is not None else {"delete": True})}
        self.h.store.apply("wall", [op])

    def change(self, mark: str, side: Any) -> None:
        r, w = self.r, self.want[mark]
        what = r.choice(("title", "location", "notes", "time", "date" if w["rule"] else "title"))
        self.kinds["change" + (", of the past" if w["start"] < "2026-12" else "")] += 1
        put: dict[str, Any] = {}
        if what in ("title", "location", "notes"):
            put[what] = f"{mark} {self.words()}" if what == "title" else self.words()
            w[what] = put[what]
        elif what == "time":
            hour, day = r.randrange(7, 20), w["start"][:10]
            put = {"start": f"{day}T{hour:02}:30", "end": f"{day}T{hour + 2:02}:00"}
            w |= put
        else:
            d = fs.pattern(w["rule"], w["start"], fs.HOME)[1]
            w["date"] = {d: f"{mark} {self.words()}"}
        self.say(mark, f"{side} changes {what}: {put or w['date']}")
        if side == "wall":
            key = self.key(mark)
            if not key:
                raise fs.Broken("lost", f"{mark} is not here, and nobody deleted it")
            if what == "date":
                ((d, title),) = w["date"].items()
                return self.wall(f"{key}@{d}", {"title": title}, "overrides")
            return self.wall(key, put | ({"tz": fs.HOME, "all_day": False} if what == "time" else {}))
        with self.at(side) as p:
            e = next(e for e in p.all().values() if e.mark == mark)
            if what == "date":
                ((d, title),) = w["date"].items()
                return p.change_date(e, d, (e.dates.get(d) or fs.on_that(e, d)) | {"title": title})
            if what == "time":
                put |= {"tz": e.tz, "rule": e.rule}
            p.change(e, put)
            left = p.one(e.id).dates  # the services undo changed dates when a series is moved
            w["date"] = {d: x for d, x in w["date"].items() if (left.get(d) or {}).get("title") == x}

    def delete(self, mark: str, side: Any) -> None:
        self.kinds["delete"] += 1
        self.say(mark, f"{side} deletes it")
        del self.want[mark]
        self.gone.add(mark)
        if side == "wall":
            if key := self.key(mark):
                self.wall(key, None)
            return
        with self.at(side) as p:
            p.remove(next(e for e in p.all().values() if e.mark == mark))

    def move(self, mark: str, side: int) -> None:
        """To the other calendar, as that service does it."""
        h, e = self.h, self.find(side, mark)[0]
        self.kinds["move"] += 1
        self.say(mark, f"moved from calendar {side} to {1 - side}")
        self.want[mark]["home"] = 1 - side
        if self.service == "google":  # events.move: the same id, and it is gone from the first one
            names = ("primary", "cal-2")
            old, new = (h.google.calendars[names[x]] for x in (side, 1 - side))
            rows = [x for x in old.events.values() if e.id in (x["id"], x.get("recurringEventId"))]
            for x in copy.deepcopy(rows):
                if not self.keeps_marks:
                    x.pop("extendedProperties", None)
                h.google._store(new, x)
            # Google's guide to syncing: a list since a token always contains what is gone. So the calendar that it left
            # says so, as of a deletion
            h.google.remove(old, old.events[e.id])
        elif self.service == "outlook":
            h.outlook.time = max(h.outlook.time, h.now)
            o, to = h.outlook, ("cal-main", "cal-2")[1 - side]
            if self.same_id:
                o.person_moves(e.id, to)
            else:
                x = o.events[e.id]
                y = copy.deepcopy(x)
                y.id, y.calendar, x.calendar = f"AAk{uuid.UUID(int=self.r.getrandbits(128)).hex}", to, "gone"
                o.events[y.id] = y
                o._touch(y)
                o._touch(x)
        else:
            old, new = (h.apple, self.second_dav)[side], (h.apple, self.second_dav)[1 - side]
            text = old.events()[e.id][1]
            uid = next(x for x in text.splitlines() if x.startswith("UID:"))
            same = [i for i, (_, t) in new.events().items() if uid in t.splitlines()]
            self.kinds["move onto a copy with the same UID"] += bool(same)
            new.put(text, same[0] if same else e.id)
            old.remove(e.id)

    def say(self, mark: str, what: str) -> None:
        if self.trace in ("all", mark):
            print(f"{self.n:5} {mark} {what}")

    # the sync

    def step(self, calendar: str) -> None:
        self.tell(f"step {calendar}")
        self.h.now += 30
        try:
            self.h.sync.step(self.accounts[calendar])
        except fs.Crash:
            self.h.reopen()
        self.h.now += 30

    def rest(self) -> None:
        self.trouble = 0.0
        for i in range(9):
            for c in LINKS if self.r.random() < 0.5 else LINKS[::-1]:
                self.h.now += 90_000 if i == 5 else 400
                self.step(c)
        self.trouble = self.per

    def check(self) -> None:
        h, wrong = self.h, []
        here = Counter(e.mark for k in h.store.all("events") if (e := fs.read_hub(h.store, k)))
        for m in self.want:
            if here[m] != 1:
                wrong.append(("lost" if not here[m] else "double", m, f"{here[m]} times here"))
        wrong += [("came back" if m in self.gone else "nobody's", m, "here") for m in here if m not in self.want]
        sides: dict[str, list[fs.Ev]] = {"here": [e for k in h.store.all("events") if (e := fs.read_hub(h.store, k))]}
        for i in (0, 1):
            with self.at(i) as p:
                sides[f"calendar {i}"] = list(p.all().values())
            there = Counter(e.mark for e in sides[f"calendar {i}"])
            for m, w in self.want.items():
                must = self.mirror[i] or w["home"] == i
                if there[m] != 1 and (must or there[m]):
                    wrong.append(("lost" if not there[m] else "double", m, f"{there[m]} times in calendar {i}"))
                elif there[m] and not must and w["home"] != "wall":
                    wrong.append(("put back", m, f"in calendar {i}, which holds only its own, and it was moved out"))
            wrong += [("came back", m, f"in calendar {i}") for m in there if m not in self.want]
        for name, events in sides.items():
            for e in events:
                if not (w := self.want.get(e.mark)):
                    continue
                got = {"title": e.title, "location": e.location, "notes": " ".join(e.notes.split())}
                got |= {k: fs.convert(getattr(e, k), e.tz, fs.HOME) for k in ("start", "end")}
                want = {k: w[k] for k in got}
                if got != want:
                    wrong.append(("edit lost", e.mark, f"{name}: {got}, not {want}"))
                if bool(e.rule) != bool(w["rule"]):
                    wrong.append(("edit lost", e.mark, f"{name}: rule {e.rule!r}, not {w['rule']!r}"))
                for d, title in w["date"].items():
                    if (e.dates.get(d) or {}).get("title") != title:
                        wrong.append(("edit lost", e.mark, f"{name}: {d} is {e.dates.get(d)}, not {title}"))
        bad = [(a["name"], a["state"], a["problem"]) for a in h.sync.accounts() if a["state"] != "ok"]
        wrong += [("not ok", "", str(bad))] if bad else []
        if wrong:
            raise fs.Broken(wrong[0][0], "; ".join(f"[{k}] {m} {t}" for k, m, t in wrong[:6]))


def run(seed: int, edits: int, service: str = "", mirror: str = "", trouble: float = 0.03, trace: str = "") -> dict:
    r = random.Random(seed)
    service = service or ("google", "outlook", "apple")[seed % 3]
    both = tuple(x == "1" for x in mirror or ("11", "10", "01", "00")[seed // 3 % 4])
    with tempfile.TemporaryDirectory() as path:
        t = TwoCalendars(Path(path), seed, service, both, trouble, trace)  # type: ignore[arg-type]
        kind = ""
        try:
            while t.n < edits:
                touched: dict[str, Any] = {}
                for _ in range(r.randrange(1, 9)):
                    t.edit(touched)
                t.trouble = t.per
                for c in LINKS if r.random() < 0.5 else LINKS[::-1]:
                    if r.random() < 0.8:
                        t.step(c)
                t.rest()
                t.check()
        except fs.Broken as x:
            kind = str(x)
        how = "ids kept" if t.same_id else "new ids"
        how = {"outlook": how, "google": "marks kept" if t.keeps_marks else "marks gone"}.get(service, "")
        return {"seed": seed, "service": service, "mirror": both, "how": how, "edits": t.n, "wrong": kind,
                "kinds": dict(t.kinds), "faults": dict(t.faults)}  # fmt: skip


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--edits", type=int, default=500)
    p.add_argument("--service", default="")
    p.add_argument("--mirror", default="", help="11, 10, 01 or 00: which of the two hold all")
    p.add_argument("--trouble", type=float, default=0.03)
    p.add_argument("--trace", default="")
    a = p.parse_args()
    bad = 0
    for seed in range(a.seed, a.seed + a.runs):
        x = run(seed, a.edits, a.service, a.mirror, a.trouble, a.trace)
        bad += bool(x["wrong"])
        print("BROKEN" if x["wrong"] else "fine  ", *(x[k] for k in ("seed", "service", "mirror", "how", "edits")),
              x["wrong"][:400], x["kinds"], x["faults"])  # fmt: skip
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
