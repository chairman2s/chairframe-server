"""Somebody else's invitations: the pages are told of them (`invited` in docs/family.md), and of nothing else."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from test_family_converge import Google, Outlook
from test_family_sync import House

from chairframe.family.api import Family
from chairframe.family.view import View

WEEK = date(2027, 1, 4), date(2027, 1, 11)
AT = {
    "start": {"dateTime": "2027-01-07T09:00:00", "timeZone": "UTC"},
    "end": {"dateTime": "2027-01-07T10:00:00", "timeZone": "UTC"},
}


class Home(House):
    def add(self, kind: str) -> Any:
        there = {"outlook": Outlook, "google": Google}[kind](self.clock)
        self.sync.services[kind] = lambda _: there.service()
        return there, self.sync.add_account(kind, "", kind)

    def round(self, n: int = 1) -> None:
        for _ in range(n):
            self.now += 90
            for a in self.sync.linked():
                assert self.step(a.key).state == "ok"

    def events(self) -> dict[str, dict[str, Any]]:
        seen = View(self.store, self.clock, invited=self.sync.invited).read(*WEEK)["events"]
        return {e["title"]: e for e in seen}

    def told(self) -> dict[str, str | None]:
        return {title: e.get("invited") for title, e in self.events().items()}


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path)


def test_outlook(home: Home) -> None:
    there, _ = home.add("outlook")
    guests = [{"emailAddress": {"address": "bo@example.com"}, "type": "required"}]
    there.o.person_makes(subject="Theirs", attendees=guests, isOrganizer=False, **AT)
    there.o.person_makes(subject="Ours, with guests", attendees=guests, **AT)
    home.edit("events", "e1", title="From the wall", start="2027-01-05T17:00")
    home.round(2)
    assert home.told() == {"Theirs": "outlook", "Ours, with guests": None, "From the wall": None}
    assert not [e for e in home.events().values() if "invited" in e and not e["invited"]]  # only when it is true
    home.edit("events", home.events()["Theirs"]["event"], title="Changed here")
    home.round(2)
    assert home.told()["Changed here"] == "outlook"


def test_google(home: Home) -> None:
    there, _ = home.add("google")
    p, hours = there.g.person, ("2027-01-05T10:00", "2027-01-05T12:00")
    p.add("School play", *hours, organizer={"email": "school@example.com"})
    p.add("Trip", *hours, organizer={"email": "x@example.com"}, guestsCanModify=True)
    p.add("Flight", *hours, eventType="fromGmail")
    p.add("Birthday", "2027-01-05", "2027-01-06", eventType="birthday", recurrence=["RRULE:FREQ=YEARLY"])
    p.add("Ours", *hours)
    home.round()
    told = home.told()
    assert told.pop("School play") == "google"
    assert len(told) == 4 and not any(told.values())


def test_a_calendar_to_look_at_has_no_invitations(home: Home) -> None:
    there, _ = home.add("google")
    there.g.person.add("Match", "2027-01-05T10:00", "2027-01-05T12:00", organizer={"email": "club@example.com"})
    there.g.person.cal.role = "reader"
    home.round()
    assert home.told() == {"Match": None}


def test_deleted_here_and_put_back(home: Home) -> None:
    """Pages read it at once, and the calendar some seconds later: nothing would make them read it again."""
    there, _ = home.add("outlook")
    there.o.person_makes(subject="Theirs", isOrganizer=False, **AT)
    home.round()
    key = home.events()["Theirs"]["event"]
    home.delete("events", key)
    assert home.told() == {}
    home.round()
    home.edit("events", key)
    assert home.told() == {"Theirs": "outlook"}
    home.round(2)
    assert home.told() == {"Theirs": "outlook"}


def test_what_is_split_off_is_the_homes_own(home: Home) -> None:
    there, _ = home.add("google")
    p = there.g.person
    org = {"email": "x@example.com"}
    p.add("Course", "2027-01-04T10:00", "2027-01-04T12:00", recurrence=["RRULE:FREQ=DAILY;COUNT=5"], organizer=org)
    home.round()
    key = home.events()["Course"]["event"]
    op = {"coll": "events", "key": key, "split": "2027-01-06", "to": "mine", "set": {"title": "Ours now"}}
    (out,) = home.store.apply("wall", [op])
    assert "error" not in out
    home.round(2)
    assert {t: home.told()[t] for t in ("Course", "Ours now")} == {"Course": "google", "Ours now": None}


def test_a_calendar_that_is_no_longer_linked(home: Home) -> None:
    there, account = home.add("outlook")
    there.o.person_makes(subject="Theirs", isOrganizer=False, **AT)
    home.round()
    home.sync.remove_account(account)
    assert home.told() == {"Theirs": None}


def test_the_server_asks_the_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from chairframe.family.sync import Syncer

    monkeypatch.setattr(Syncer, "invited", lambda self: {"e1": "google"})
    family = Family(tmp_path)
    try:
        sets = [{"coll": "events", "key": k, "set": {"title": k, "start": "2027-01-05T17:00"}} for k in ("e1", "e2")]
        family.store.apply("wall", sets)
        assert [e.get("invited") for e in family.view.read(*WEEK)["events"]] == ["google", None]
    finally:
        family.store.close()
