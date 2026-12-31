"""iCalendar text ↔ Series (family/ical.py)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from family_fakes.caldav_fake import forbidden, ics
from family_fakes.nights import moments, nights

from chairframe.family import ical
from chairframe.family.model import Series
from chairframe.family.series import canon, outward

HOME = "Europe/Oslo"
NOW = 1_798_466_400.0

APPLE = ics("""
BEGIN:VTIMEZONE
TZID:Europe/Oslo
BEGIN:DAYLIGHT
TZOFFSETFROM:+0100
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
DTSTART:19810329T020000
TZNAME:CEST
TZOFFSETTO:+0200
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:+0200
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
DTSTART:19961027T030000
TZNAME:CET
TZOFFSETTO:+0100
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:9C1F-ABC
DTSTAMP:20261201T080000Z
LAST-MODIFIED:20261202T090000Z
SUMMARY:Football\\, U9
DTSTART;TZID=Europe/Oslo:20270105T170000
DTEND;TZID=Europe/Oslo:20270105T183000
RRULE:FREQ=WEEKLY;UNTIL=20270330T150000Z;WKST=SU;BYDAY=TU
LOCATION:Pitch 2\\nBehind the school
X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE="Pitch 2; east":geo:59.9,10.7
DESCRIPTION:Bring water\\; and a ball
ATTENDEE;CN="Ida, coach";PARTSTAT=ACCEPTED:mailto:ida@example.com
EXDATE;TZID=Europe/Oslo:20270112T170000
SEQUENCE:3
X-APPLE-TRAVEL-ADVISORY-BEHAVIOR:AUTOMATIC
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT15M
X-WR-ALARMUID:A1
END:VALARM
END:VEVENT
BEGIN:VEVENT
UID:9C1F-ABC
DTSTAMP:20261201T080000Z
RECURRENCE-ID;TZID=Europe/Oslo:20270119T170000
SUMMARY:Football\\, U9
DTSTART;TZID=Europe/Oslo:20270120T180000
DTEND;TZID=Europe/Oslo:20270120T193000
LOCATION:Pitch 2\\nBehind the school
DESCRIPTION:Bring water\\; and a ball
BEGIN:VALARM
ACTION:AUDIO
TRIGGER:-PT1H
END:VALARM
END:VEVENT
""")


def read(text: str, home: str = HOME) -> Series:
    s = ical.read(text, home).series
    assert s
    return s


def back(s: Series, raw: str | None = None, uid: str = "u1") -> tuple[Series, str]:
    text = ical.write(outward(s), uid, raw, HOME, NOW)
    got, want = canon(read(text), HOME), canon(s, HOME)
    assert got == want
    return read(text), text


def flat(text: str) -> str:
    return text.replace("\r\n ", "")


def test_reads_what_apple_writes() -> None:
    res = ical.read(APPLE, HOME)
    s = res.series
    assert (res.uid, res.key, res.updated) == ("9C1F-ABC", None, datetime(2026, 12, 2, 9, tzinfo=UTC).timestamp())
    assert s == Series(
        title="Football, U9",
        start="2027-01-05T17:00",
        end="2027-01-05T18:30",
        tz="Europe/Oslo",
        location="Pitch 2\nBehind the school",
        notes="Bring water; and a ball",
        rrule="FREQ=WEEKLY;UNTIL=20270330",
        overrides={
            "2027-01-12": {"cancelled": True},
            "2027-01-19": {"start": "2027-01-20T18:00", "end": "2027-01-20T19:30"},
        },
    )


def test_what_we_do_not_know_stays_as_it_was() -> None:
    s = read(APPLE)
    s.title = "Football"
    _, text = back(s, APPLE)
    old, new = flat(APPLE).splitlines(), flat(text).splitlines()
    gone = set(old) - set(new)
    assert gone == {"SUMMARY:Football\\, U9", "DTSTAMP:20261201T080000Z", "LAST-MODIFIED:20261202T090000Z"}
    assert text.count("BEGIN:VALARM") == 2 and "BEGIN:VTIMEZONE" in text and text.count("SUMMARY:Football\r\n") == 2


def test_nothing_changed_changes_no_times_nor_the_sequence() -> None:
    _, text = back(read(APPLE), APPLE)
    keep = [x for x in flat(APPLE).splitlines() if not x.startswith(("DTSTAMP", "LAST-MOD"))]
    assert [x for x in flat(text).splitlines() if not x.startswith(("DTSTAMP", "LAST-MOD"))] == keep


def test_a_place_with_loose_accents_keeps_apples_map_point() -> None:
    there = APPLE.replace("LOCATION:Pitch 2\\nBehind the school", "LOCATION:Kafe\u0301")
    s = read(there)
    assert s.location == "Kaf\u00e9"
    _, text = back(replace(s, title="Football"), there)
    assert "STRUCTURED-LOCATION" in text and "LOCATION:Kafe\u0301" in text


def test_a_new_place_drops_apples_map_point_and_a_new_time_moves_the_single_dates_marks() -> None:
    s = read(APPLE)
    s = replace(s, location="Hall", start="2027-01-05T18:00", end="2027-01-05T19:00")
    got, text = back(s, APPLE)
    assert "STRUCTURED-LOCATION" not in text and "SEQUENCE:4" in text
    assert "EXDATE;TZID=Europe/Oslo:20270112T180000" in text
    assert "RECURRENCE-ID;TZID=Europe/Oslo:20270119T180000" in text
    assert got.overrides["2027-01-19"]["start"] == "2027-01-20T18:00"


def test_single_dates_come_and_go() -> None:
    s = read(APPLE)
    s.overrides = {"2027-01-19": {"cancelled": True}, "2027-01-26": {"title": "Cup"}, "2027-02-02": {"notes": ""}}
    got, text = back(s, APPLE)
    assert got.overrides == s.overrides
    assert text.count("EXDATE") == 1 and text.count("RECURRENCE-ID") == 2
    s.overrides = {}
    _, text = back(s, text)
    assert "EXDATE" not in text and "RECURRENCE-ID" not in text and text.count("BEGIN:VEVENT") == 1


def test_dates_the_rule_no_longer_has_are_not_written() -> None:
    s = read(APPLE)
    s.rrule = "FREQ=WEEKLY;UNTIL=20270115"
    got, text = back(s, APPLE)
    assert got.overrides == {"2027-01-12": {"cancelled": True}} and "RECURRENCE-ID" not in text


def test_a_single_date_that_differs_only_in_its_alarm_is_kept() -> None:
    quiet = APPLE.replace("20270120T180000", "20270119T170000").replace("20270120T193000", "20270119T183000")
    s = read(quiet)
    assert set(s.overrides) == {"2027-01-12"}
    s.title = "Match"
    _, text = back(s, quiet)
    assert "TRIGGER:-PT1H" in text and text.count("SUMMARY:Match") == 2


@pytest.mark.parametrize(
    ("tzid", "zone"),
    [
        ("Europe/Oslo", "Europe/Oslo"),
        ("W. Europe Standard Time", "Europe/Oslo"),  # the household's, which is one of them
        ("Eastern Standard Time", "America/New_York"),
        ("/freeassociation.sourceforge.net/Europe/Oslo", "Europe/Oslo"),
        ("/citadel.org/20210210_1/America/Argentina/Buenos_Aires", "America/Argentina/Buenos_Aires"),
        ('"Asia/Tokyo"', "Asia/Tokyo"),
    ],
)
def test_names_of_zones(tzid: str, zone: str) -> None:
    text = ics(f"UID:1\nSUMMARY:x\nDTSTART;TZID={tzid}:20270105T170000\nDTEND;TZID={tzid}:20270105T180000")
    s = read(text)
    assert (s.start, s.tz) == ("2027-01-05T17:00", zone)
    s.end = "2027-01-05T19:00"
    _, out = back(s, text)
    assert f"DTEND;TZID={tzid}:20270105T190000" in flat(out)
    assert f"TZID:{tzid.strip(chr(34))}\r\n" in out  # defined, under the name in use


def test_a_zone_nobody_knows_is_told_by_its_offsets() -> None:
    zone = """BEGIN:VTIMEZONE
        TZID:Customized Time Zone
        BEGIN:STANDARD
        DTSTART:16010101T020000
        TZOFFSETFROM:-0400
        TZOFFSETTO:-0500
        RRULE:FREQ=YEARLY;BYDAY=1SU;BYMONTH=11
        END:STANDARD
        BEGIN:DAYLIGHT
        DTSTART:16010101T020000
        TZOFFSETFROM:-0500
        TZOFFSETTO:-0400
        RRULE:FREQ=YEARLY;BYDAY=2SU;BYMONTH=3
        END:DAYLIGHT
        END:VTIMEZONE
        BEGIN:VEVENT
        UID:1
        DTSTART;TZID=Customized Time Zone:20270105T170000
        DURATION:PT45M
        END:VEVENT"""
    s = read(ics(zone))
    assert (s.start, s.end, s.tz) == ("2027-01-05T17:00", "2027-01-05T17:45", "America/New_York")


@pytest.mark.parametrize(
    ("lines", "start", "end", "tz"),
    [
        ("DTSTART:20270105T160000Z\nDTEND:20270105T170000Z", "2027-01-05T16:00", "2027-01-05T17:00", "UTC"),
        ("DTSTART:20270105T160000\nDTEND:20270105T170059", "2027-01-05T16:00", "2027-01-05T17:00", HOME),
        ("DTSTART;VALUE=DATE:20270105", "2027-01-05", "2027-01-06", ""),
        ("DTSTART;VALUE=DATE:20270105\nDURATION:P3D", "2027-01-05", "2027-01-08", ""),
        ("DTSTART:20270105T160000", "2027-01-05T16:00", "2027-01-05T16:00", HOME),
        # The night the clocks go forward: a day is a day on the clock, 24 hours are not
        ("DTSTART;TZID=Europe/Oslo:20270327T120000\nDURATION:P1D", "2027-03-27T12:00", "2027-03-28T12:00", HOME),
        ("DTSTART;TZID=Europe/Oslo:20270327T120000\nDURATION:PT24H", "2027-03-27T12:00", "2027-03-28T13:00", HOME),
        # A flight: it ends in another zone
        (
            "DTSTART;TZID=Europe/Oslo:20270105T100000\nDTEND;TZID=Europe/London:20270105T111000",
            "2027-01-05T10:00",
            "2027-01-05T12:10",
            HOME,
        ),
    ],
)
def test_times(lines: str, start: str, end: str, tz: str) -> None:
    text = ics(f"UID:1\nSUMMARY:x\n{lines}")
    s = read(text)
    assert (s.start, s.end, s.tz, s.all_day) == (start, end, tz, len(start) == 10)
    s.title = "y"
    _, out = back(s, text)
    assert all(line in flat(out) for line in lines.split("\n"))  # a new title leaves the times as written


def test_an_all_day_event_that_ends_the_day_it_starts() -> None:
    """RFC 5545 forbids it (3.8.2.2), and it is written all the same: it is that one day."""
    s = read(ics("UID:1\nSUMMARY:x\nDTSTART;VALUE=DATE:20270105\nDTEND;VALUE=DATE:20270105"))
    assert (s.start, s.end, s.tz, s.all_day) == ("2027-01-05", "2027-01-06", "", True)


def test_all_day_and_back() -> None:
    s = Series("Trip", "2027-03-27T10:00", "2027-03-27T12:00", False, HOME, rrule="FREQ=DAILY;COUNT=4")
    s.overrides = {"2027-03-28": {"cancelled": True}, "2027-03-29": {"title": "Home"}}
    _, text = back(s)
    s = replace(s, start="2027-03-27", end="2027-03-28", all_day=True, tz="")
    _, text = back(s, text)
    assert "DTSTART;VALUE=DATE:20270327" in text and "TZID" not in text
    assert "EXDATE;VALUE=DATE:20270328" in text and "RECURRENCE-ID;VALUE=DATE:20270329" in text
    s = replace(s, start="2027-03-27T09:00", end="2027-03-27T10:00", all_day=False, tz="America/New_York")
    _, text = back(s, text)
    assert "TZID:America/New_York" in text


def test_until_is_utc_for_an_event_with_a_time_and_a_date_for_all_day() -> None:
    s = Series(
        "x", "2027-07-01T23:30", "2027-07-02T00:30", False, "America/New_York", rrule="FREQ=DAILY;UNTIL=20270705"
    )
    _, text = back(s)
    assert "UNTIL=20270706T035959Z" in text
    s = Series("x", "2027-07-01", "2027-07-02", True, rrule="FREQ=DAILY;UNTIL=20270705")
    _, text = back(s)
    assert "UNTIL=20270705\r\n" in text


@pytest.mark.parametrize(
    "tz", ["Europe/Oslo", "America/New_York", "Australia/Sydney", "Asia/Tokyo", "Africa/Casablanca"]
)
def test_our_time_zones_mean_what_the_zone_means(tz: str) -> None:
    """Checked by reckoning the offsets from the VTIMEZONE by hand, for each week of eight years."""
    from chairframe.family import recur

    c = ical.vtimezone(tz, 2026)
    changes: list[tuple[datetime, str]] = []
    for o in c.children:
        at = datetime.strptime(o.get("DTSTART").value, "%Y%m%dT%H%M%S")
        rule = o.get("RRULE")
        days = [at.date()]
        if rule:
            day = at.date().isoformat()
            days = recur.rule(rule.value, day, "").between(at.date(), datetime(2036, 1, 1).date())
        changes += [(datetime.combine(d, at.time()), o.get("TZOFFSETTO").value) for d in days]
    changes.sort()
    z = ZoneInfo(tz)
    for week in range(52 * 8):
        t = datetime(2026, 1, 10, 12) + (datetime(2026, 1, 8) - datetime(2026, 1, 1)) * week
        off = [o for at, o in changes if at <= t][-1]
        assert off == t.replace(tzinfo=z).strftime("%z"), (tz, t)


def test_long_and_odd_texts_fold_and_come_back() -> None:
    text = "Æ" * 200 + "; a, b \\ c\nnew line 🎉🎉🎉" * 20 + ' "quoted" : colon'
    s = Series(text, "2027-01-05T17:00", "2027-01-05T18:00", False, HOME, text, text)
    _, out = back(s)
    assert all(len(line.encode()) <= 75 for line in out.split("\r\n"))
    assert re.search(r"^DESCRIPTION:", out, re.M)


def test_an_invitation_to_one_date_only() -> None:
    text = ics("""
        UID:series-1
        RECURRENCE-ID;TZID=Europe/Oslo:20270119T170000
        DTSTART;TZID=Europe/Oslo:20270119T170000
        DTEND;TZID=Europe/Oslo:20270119T180000
        SUMMARY:Parents' evening""")
    res = ical.read(text, HOME)
    assert res.series and res.series.rrule == "" and res.uid != "series-1"  # not the series someone else may have
    res.series.title = "Meeting"
    _, out = back(res.series, text)
    assert "RECURRENCE-ID" in out and "UID:series-1" in out


def test_more_than_once_a_day_is_its_first_date_and_the_rule_stays() -> None:
    text = ics("UID:1\nSUMMARY:Pills\nDTSTART:20270105T080000Z\nRRULE:FREQ=HOURLY;INTERVAL=8")
    s = read(text)
    assert s.rrule == ""
    s.title = "Tablets"
    _, out = back(s, text)
    assert "RRULE:FREQ=HOURLY;INTERVAL=8" in out


def test_extra_dates_stay_when_something_else_changes() -> None:
    text = ics("UID:1\nSUMMARY:a\nDTSTART:20270105T080000Z\nRRULE:FREQ=WEEKLY\nRDATE:20270107T080000Z")
    s = read(text)
    s.title = "b"
    assert "RDATE:20270107T080000Z" in back(s, text)[1]


@pytest.mark.parametrize("text", ["", "hello", "BEGIN:VCARD\nEND:VCARD", "BEGIN:VEVENT\nEND:VEVENT"])
def test_not_a_calendar(text: str) -> None:
    with pytest.raises(ical.BadCalendar):
        ical.read(text, HOME)


def test_broken_calendars_are_read_as_far_as_they_go() -> None:
    assert ical.read("BEGIN:VCALENDAR\nBEGIN:VTODO\nUID:1\nEND:VTODO\nEND:VCALENDAR", HOME).series is None
    s = read(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nSUMMARY;LANGUAGE=nb:Hei\nDTSTART:20270105T080000Z\nnonsense\n:x\nRRULE:FOO"
    )
    assert (s.title, s.rrule) == ("Hei", "")
    assert (
        ical.read("BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20279999T080000Z\nEND:VEVENT\nEND:VCALENDAR").series is None
    )


@pytest.mark.parametrize(
    ("start", "end", "want"),
    [
        ("02:30", "03:00", ("03:30", "04:00")),
        ("02:30", "03:30", ("03:30", "04:30")),
        ("02:00", "02:30", ("03:00", "03:30")),
        ("01:30", "02:30", ("01:30", "03:30")),
        ("01:30", "03:00", ("01:30", "03:00")),
    ],
)
def test_an_hour_the_clocks_skip(start: str, end: str, want: tuple[str, str]) -> None:
    from chairframe.family.model import Series
    from chairframe.family.series import canon

    day, oslo = "2027-03-28T", "Europe/Oslo"
    one = canon(Series("x", day + start, day + end, tz=oslo))
    assert one and (one.start, one.end) == (day + want[0], day + want[1]) and canon(one) == one
    moved = {"2027-03-08": {"start": day + start, "end": day + end}}
    many = Series("x", "2027-03-01T10:00", "2027-03-01T11:00", tz=oslo, rrule="FREQ=WEEKLY", overrides=moved)
    got = canon(many)
    assert got and got.overrides == {"2027-03-08": {"start": day + want[0], "end": day + want[1]}} and canon(got) == got
    nightly = canon(Series("x", day + "02:30", day + "03:00", tz=oslo, rrule="FREQ=DAILY"))
    assert nightly and nightly.start == day + "02:30"


@pytest.mark.parametrize("rrule", ["", "FREQ=WEEKLY"])
def test_the_nights_the_clocks_change(rrule: str) -> None:
    text = None
    for s in nights(rrule):
        want = canon(s, "Europe/Oslo")
        assert want and moments(want) == moments(s)
        for old in (None, text):
            new = ical.write(outward(want), "u1", old, "Europe/Oslo", 0)
            got = canon(ical.read(new, "Europe/Oslo").series, "Europe/Oslo")
            assert got == want
            assert ical.write(outward(want), "u1", new, "Europe/Oslo", 0) == new
        text = new


@pytest.mark.parametrize(
    ("rrule", "start"),
    [("FREQ=WEEKLY;BYDAY=TU", "2027-01-06"), ("FREQ=MONTHLY;BYMONTHDAY=5", "2027-01-06"),
     ("FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=5", "2027-02-05")],
)  # fmt: skip
def test_a_series_moved_to_another_day_repeats_on_that_day(rrule: str, start: str) -> None:
    text = ics(
        f"UID:x\nDTSTART;TZID=Europe/Oslo:20270105T170000\nDTEND;TZID=Europe/Oslo:20270105T180000\nRRULE:{rrule}"
    )
    was = canon(read(text), HOME)
    assert was
    now = canon(replace(was, start=f"{start}T17:00", end=f"{start}T18:00"), HOME)
    assert now and now.rrule == was.rrule  # the day is left out: it is the one it starts on
    assert canon(back(outward(now), text)[0], HOME) == now


def _march(lines: str) -> str:
    at = "\nDTEND;TZID=Europe/Oslo:20270328T"
    return ics("UID:x\nSUMMARY:Night\n" + lines.replace(" - ", at).replace("AT ", "DTSTART;TZID=Europe/Oslo:20270328T"))


@pytest.mark.parametrize(
    ("said", "start", "end"),
    [("020000 - 033000", "03:00", "03:30"), ("013000 - 023000", "01:30", "03:30"),
     ("021500 - 024500", "03:15", "03:45"),
     ("023000 - 030000", "03:30", "03:30"), ("020000\nDURATION:PT90M", "03:00", "04:30")],
)  # fmt: skip
def test_a_start_that_is_skipped_has_the_offset_from_before(said: str, start: str, end: str) -> None:
    """RFC 5545, 3.3.5, and so what a phone shows of the same file."""
    s = canon(read(_march(f"AT {said}")), HOME)
    assert s and (s.start[11:], s.end[11:]) == (start, end)
    again = write_again(s, _march(f"AT {said}"))
    assert "T" + said[:6] in again and canon(read(again), HOME) == s


def write_again(s: Series, text: str) -> str:
    return ical.write(replace(outward(s), location="Hall"), "x", text, HOME, NOW).replace("LOCATION:Hall", "LOCATION:")


def test_a_date_of_a_series_at_a_skipped_time() -> None:
    s = Series(title="Night", start="2027-03-21T02:30", end="2027-03-21T03:15", tz=HOME, rrule="FREQ=WEEKLY")
    s.overrides = {"2027-03-28": {"title": "Late"}}
    now, text = back(s)
    assert canon(now, HOME) == canon(s, HOME)
    assert "DTSTART;TZID=Europe/Oslo:20270328T033000" in text and "DTEND;TZID=Europe/Oslo:20270328T041500" in text
    assert ical.write(outward(now), "u1", text, HOME, NOW) == text


SCHOOL = Series(title="School", start="2027-10-25", end="2027-10-26", all_day=True, rrule="FREQ=DAILY;COUNT=20")


@pytest.mark.parametrize("second", [[], ["end"], ["start", "end"]])
def test_a_time_on_one_date_of_an_all_day_series(second: list[str]) -> None:
    """By the clocks of the home, and in the repeated hour it says which of the two."""
    own = {"start": "2027-10-31T02:15", "end": "2027-10-31T02:45"}
    if second == ["end"]:
        own["start"] = "2027-10-31T01:15"
    s = replace(SCHOOL, overrides={"2027-10-31": {**own, **({"second": second} if second else {})}})
    c = canon(s, HOME)
    assert c and c.overrides == s.overrides
    _, text = back(s)
    assert (forbidden(text) == "" and "TZID=:" not in text and "TZID=Europe/Oslo" in text) or second == ["start", "end"]
    assert ical.write(outward(read(text)), "u1", text, HOME, NOW) == text


def test_a_time_in_another_zone_on_one_date_of_an_all_day_series() -> None:
    _, text = back(replace(SCHOOL, overrides={"2027-11-02": {"start": "2027-11-02T09:00", "end": "2027-11-02T10:00"}}))
    text = text.replace("TZID=Europe/Oslo:20271102T", "TZID=Europe/London:20271102T").replace(
        "TZID:Europe/Oslo", "TZID:Europe/London"
    )
    assert read(text).overrides["2027-11-02"]["start"] == "2027-11-02T10:00"


def test_an_event_without_a_length_has_no_end() -> None:
    """DTEND must be later than DTSTART (RFC 5545, 3.8.2.2); without one it ends when it starts (3.6.1)."""
    s = Series("Tea", "2027-01-05T17:00", "2027-01-05T17:00", False, HOME)
    _, text = back(s)
    assert "DTEND" not in text and "DURATION" not in text and forbidden(text) == ""
    _, text = back(replace(s, end="2027-01-05T18:00"), text)
    assert "DTEND;TZID=Europe/Oslo:20270105T180000" in text
    _, text = back(s, text)
    assert "DTEND" not in text and forbidden(text) == ""
    week = replace(s, rrule="FREQ=WEEKLY", overrides={"2027-01-12": {"title": "Cake"}})
    assert forbidden(back(week)[1]) == ""
    day = Series("Holiday", "2027-01-05", "2027-01-06", True)
    assert "DTEND;VALUE=DATE:20270106" in back(day)[1]


@pytest.mark.parametrize(("start", "end"), [("02:15", "03:15"), ("02:30", "03:00"), ("02:15", "02:45")])
def test_a_series_whose_first_time_is_skipped(start: str, end: str) -> None:
    s = Series("Night", f"2027-03-28T{start}", f"2027-03-28T{end}", False, HOME, rrule="FREQ=WEEKLY")
    now, text = back(s)
    assert (now.start[11:], now.end[11:]) == (start, end) and forbidden(text) == ""
    assert ("DURATION:PT" in text) == (end != "02:45") and ("DTEND" in text) == (end == "02:45")
    moved = replace(s, start="2027-03-29T17:00", end="2027-03-29T18:00")
    _, text = back(moved, text)
    assert "DURATION" not in text and "DTEND;TZID=Europe/Oslo:20270329T180000" in text


@pytest.mark.parametrize("line", ["DURATION:PT1H30M", "DTEND;TZID=Europe/Oslo:20270105T183000"])
def test_a_persons_own_way_to_say_the_end_stays(line: str) -> None:
    text = ics(f"UID:1\nSUMMARY:x\nDTSTART;TZID=Europe/Oslo:20270105T170000\n{line}\nRRULE:FREQ=WEEKLY")
    s = read(text)
    assert s.end == "2027-01-05T18:30"
    assert line in flat(ical.write(replace(outward(s), title="y"), "1", text, HOME, NOW))


def test_a_file_that_says_the_end_twice_says_it_once_when_it_is_moved() -> None:
    text = ics("UID:1\nSUMMARY:x\nDTSTART:20270105T170000Z\nDTEND:20270105T180000Z\nDURATION:PT1H")
    s = replace(read(text), end="2027-01-05T19:00")
    out = ical.write(outward(s), "1", text, HOME, NOW)
    assert out.count("DTEND") == 1 and "DURATION" not in out


GOOD = "UID:1\nDTSTAMP:20270101T000000Z\nSUMMARY:x\nDTSTART:20270105T170000Z"


@pytest.mark.parametrize(
    "lines",
    [
        GOOD.replace("DTSTART:20270105T170000Z", "DTSTART;TZID=:20270105T170000"),
        GOOD.replace("DTSTART:20270105T170000Z", "DTSTART;TZID=Mars/Base:20270105T170000"),
        GOOD.replace("DTSTART:20270105T170000Z", "DTSTART;TZID=Europe/Oslo;VALUE=DATE:20270105"),
        GOOD.replace("DTSTAMP:20270101T000000Z\n", ""),
        f"{GOOD}\nDTEND:20270105T170000Z",
        f"{GOOD}\nDTEND;VALUE=DATE:20270106",
        f"{GOOD}\nDTEND:20270105T180000Z\nDURATION:PT1H",
        f"{GOOD}\nSUMMARY:y",
        f"{GOOD}\nRRULE:FREQ=WEEKLY;COUNT=3;UNTIL=20270201T170000Z",
        f"{GOOD}\nRRULE:FREQ=WEEKLY;UNTIL=20270201",
        f"{GOOD}\nRRULE:FREQ=WEEKLY\nEXDATE;VALUE=DATE:20270112",
        f"{GOOD}\nCREATED:20270105T170000",
        f"{GOOD}\nSEQUENCE:x",
        f"{GOOD}\nLOCATION:a\x07b",
    ],
)
def test_the_pretend_apple_knows_an_invalid_file(lines: str) -> None:
    assert forbidden(ics(GOOD)) == ""
    assert forbidden(ics(lines))


def test_an_invalid_end_that_a_person_wrote_goes_with_our_next_edit() -> None:
    """A single date is made of the event itself, end and all."""
    lines = "UID:1\nSUMMARY:x\nDTSTART;TZID=Europe/Oslo:20270105T170000\nDTEND;TZID=Europe/Oslo:20270105T170000"
    text = ics(f"{lines}\nRRULE:FREQ=WEEKLY")
    s = replace(outward(read(text)), overrides={"2027-01-12": {"title": "y"}})
    out = ical.write(s, "1", text, HOME, NOW)
    assert forbidden(out) == "" and canon(read(out), HOME) == canon(s, HOME)
    text = ics("UID:1\nSUMMARY:x\nDTSTART;VALUE=DATE:20270105\nDTEND;VALUE=DATE:20270105")
    out = ical.write(replace(outward(read(text)), title="y"), "1", text, HOME, NOW)
    assert forbidden(out) == "" and read(out).end == "2027-01-06"


@pytest.mark.parametrize(
    ("start", "end", "shown"),
    [
        ("0100", "0200", ("02:00", "02:00")),
        ("0130", "0200", ("02:30", "02:30")),
        ("0130", "0230", ("02:30", "02:30")),
        ("0030", "0130", ("00:30", "02:30")),
        ("0200", "0300", ("02:00", "03:00")),
    ],
)
def test_one_in_a_skipped_hour_that_becomes_a_series(start, end, shown):
    """A person wrote a time that the clocks skip. For one event it means a later one. The series that it becomes here
    has that one on all its dates, and not the one in the file."""
    raw = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:u\r\nDTSTAMP:20270101T000000Z\r\n"
        f"DTSTART;TZID=Europe/London:20270328T{start}00\r\nDTEND;TZID=Europe/London:20270328T{end}00\r\n"
        "SUMMARY:One\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    one = ical.read(raw, "Europe/London").series
    assert canon(one, "Europe/London").start == f"2027-03-28T{shown[0]}"
    want = replace(one, start=f"2027-03-28T{shown[0]}", end=f"2027-03-28T{shown[1]}", rrule="FREQ=WEEKLY;COUNT=3")
    there = ical.read(ical.write(want, "u", raw, "Europe/London"), "Europe/London").series
    assert canon(there, "Europe/London") == canon(want, "Europe/London")
    # and back to one
    single = replace(want, rrule="")
    there = ical.read(
        ical.write(single, "u", ical.write(want, "u", raw, "Europe/London"), "Europe/London"), "Europe/London"
    )
    assert canon(there.series, "Europe/London") == canon(single, "Europe/London")
