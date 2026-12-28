"""What goes on a morning page (daily/sources.py and what it uses): calendars as real programs write them, the weather
for the page's own day, birthdays and special days, and what is there when a source fails. All people are invented."""

import gzip
import json
import logging
import socket
import stat
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

import pytest
from fakes import make_config

from chairframe.daily import birthdays, fetch, ics, met, rules, sources, zones
from chairframe.daily.model import Plan
from chairframe.daily.sources import Calendar, Sources
from chairframe.occasions import Occasions
from chairframe.weathercard import CONDITIONS, Day, Hour, Weather

OSLO = ZoneInfo("Europe/Oslo")
DAY = date(2026, 6, 10)  # a Wednesday, in summer time
URL = "https://calendar.example/private-abc123/emma.ics"


def vevent(*lines, uid="1", title="Trening"):
    return "\n".join(["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{title}", *lines, "END:VEVENT"])


def cal(*events, head=""):
    return "\n".join(
        ["BEGIN:VCALENDAR", "VERSION:2.0", *([head] if head else []), *events, "END:VCALENDAR", ""]
    ).encode()


def look(data, first=DAY, last=None, home=OSLO, **how):
    return ics.read(data).between(first, last or first, home, **how)


def times(data, first=DAY, last=None, home=OSLO, **how):
    """What happens, as "06-10 17:00-18:00 Trening"."""
    events, doubts = look(data, first, last, home, **how)
    assert not doubts
    out = []
    for e in sorted(events, key=lambda e: str(e.start)):
        if e.all_day:
            out.append(f"{e.start:%m-%d}/{e.end:%m-%d} {e.title}")
        else:
            out.append(f"{e.start:%m-%d %H:%M}" + (f"-{e.end:%H:%M}" if e.end else "") + f" {e.title}")
    return out


# ---- repetition ----


def on(rule, start, first, last, until=None):
    lo, hi = datetime.combine(first, datetime.min.time()), datetime.combine(last, datetime.max.time())
    return [f"{t:%m-%d}" for t in rules.expand(rules.parse(rule), start, lo, hi, until, rules.Work())]


@pytest.mark.parametrize(
    ("rule", "want"),
    [
        ("FREQ=DAILY;INTERVAL=10", ["06-09", "06-19", "06-29"]),
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;WKST=MO", ["06-02", "06-04", "06-16", "06-18", "06-30"]),
        ("FREQ=MONTHLY;BYDAY=2TU", ["06-09"]),
        ("FREQ=MONTHLY;BYDAY=-1FR", ["06-26"]),
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", ["06-30"]),
        ("FREQ=MONTHLY;BYMONTHDAY=-1", ["06-30"]),
        ("FREQ=MONTHLY;BYMONTHDAY=31", []),
        ("FREQ=YEARLY;BYMONTH=6;BYDAY=2SU", ["06-14"]),
        ("FREQ=YEARLY;BYWEEKNO=24", ["06-08"]),
        ("FREQ=YEARLY;BYYEARDAY=-200", ["06-15"]),
    ],
)
def test_rules_from_years_ago(rule, want):
    assert on(rule, datetime(2024, 1, 1, 9), date(2026, 6, 1), date(2026, 6, 30)) == want


def test_count_and_a_long_daily_series():
    start = datetime(2026, 6, 1, 9)
    assert on("FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4", start, date(2026, 6, 8), date(2026, 7, 30)) == ["06-08", "06-10"]
    assert on("FREQ=DAILY;COUNT=3", start, date(2026, 6, 3), date(2026, 7, 30)) == ["06-03"]
    assert on("FREQ=DAILY", datetime(1970, 1, 1), DAY, DAY) == ["06-10"]


@pytest.mark.parametrize(
    "rule", ["", "FREQ=SOMETIMES", "FREQ=DAILY;INTERVAL=0", "FREQ=WEEKLY;BYDAY=XX", "FREQ=DAILY;NEW=1"]
)
def test_a_rule_not_understood_is_refused(rule):
    with pytest.raises(rules.BadRule):
        rules.parse(rule)


# ---- calendar files ----


def test_changed_moved_and_cancelled_times_of_a_series():
    zone = ";TZID=Europe/Oslo:"
    data = cal(
        vevent(f"DTSTART{zone}20260601T170000", f"DTEND{zone}20260601T180000",
               "RRULE:FREQ=DAILY;UNTIL=20260613T150000Z",
               f"EXDATE{zone}20260609T170000", "EXDATE:20260610T150000Z"),
        vevent(f"RECURRENCE-ID{zone}20260611T170000", f"DTSTART{zone}20260614T120000", title="Flyttet"),
        vevent(f"RECURRENCE-ID{zone}20260612T170000", f"DTSTART{zone}20260612T170000", "STATUS:CANCELLED"),
    )  # fmt: skip
    assert times(data, date(2026, 6, 8), date(2026, 6, 20)) == [
        "06-08 17:00-18:00 Trening", "06-13 17:00-18:00 Trening", "06-14 12:00 Flyttet",
    ]  # fmt: skip


def test_from_one_time_on_everything_is_moved():
    data = cal(
        vevent("DTSTART:20260601T080000Z", "DURATION:PT1H", "RRULE:FREQ=DAILY"),
        vevent(
            "RECURRENCE-ID;RANGE=THISANDFUTURE:20260610T080000Z",
            "DTSTART:20260610T100000Z",
            "DURATION:PT2H",
            title="Ny",
        ),
    )
    assert times(data, date(2026, 6, 9), date(2026, 6, 11)) == [
        "06-09 10:00-11:00 Trening", "06-10 12:00-14:00 Ny", "06-11 12:00-14:00 Ny",
    ]  # fmt: skip


def test_the_clock_stays_the_same_through_summer_time():
    data = cal(
        vevent(
            "DTSTART;TZID=Europe/Oslo:20260105T080000", "DTEND;TZID=Europe/Oslo:20260105T090000", "RRULE:FREQ=WEEKLY"
        )
    )
    assert times(data, date(2026, 3, 23)) == ["03-23 08:00-09:00 Trening"]
    assert times(data, date(2026, 3, 30)) == ["03-30 08:00-09:00 Trening"]
    new_york = cal(vevent("DTSTART;TZID=America/New_York:20260301T080000", "RRULE:FREQ=DAILY"))
    # America changes three weeks before Europe
    assert times(new_york, date(2026, 3, 7), date(2026, 3, 8)) == ["03-07 14:00 Trening", "03-08 13:00 Trening"]
    # 02:30 does not exist on 29 March: an hour later, as phones show it
    assert times(cal(vevent("DTSTART;TZID=Europe/Oslo:20260329T023000")), date(2026, 3, 29)) == ["03-29 03:30 Trening"]


@pytest.mark.parametrize(
    "tzid",
    ["W. Europe Standard Time", '"(UTC+01:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna"',
     "(UTC+01:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna", "/citadel.org/20250101_1/Europe/Oslo",
     "Europe-Oslo", "europe/oslo", "CET", "UTC+2"],
)  # fmt: skip
def test_names_of_time_zones(tzid):
    assert times(cal(vevent(f"DTSTART;TZID={tzid}:20260610T170000"))) == ["06-10 17:00 Trening"]


def test_a_zone_the_calendar_describes_itself():
    zone = """BEGIN:VTIMEZONE
TZID:Customized Time Zone
BEGIN:STANDARD
DTSTART:16010101T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE"""
    data = cal(vevent("DTSTART;TZID=Customized Time Zone:20260101T170000", "RRULE:FREQ=DAILY"), head=zone)
    got = [e.start for e in look(data, date(2026, 1, 1), date(2027, 1, 1))[0]]
    assert len(got) == 366 and {t.hour for t in got} == {17}


@pytest.mark.parametrize(
    "line",
    ["DTSTART;TZID=Nowhere Special:20260610T170000",  # never heard of
     "DTSTART;TZID=IST:20260610T170000",  # India, Ireland or Israel
     "DTSTART;TZID=EST:20260610T170000"],  # New York in summer, or without summer time
)  # fmt: skip
def test_an_uncertain_time_is_a_doubt_only_near_its_day(line):
    events, doubts = look(cal(vevent(line, title="Tannlege")))
    assert events == [] and doubts == [ics.Doubt("time", "Tannlege")]
    assert look(cal(vevent(line)), date(2026, 8, 1)) == ([], [])


def test_floating_times_are_the_clock_here_unless_the_calendar_is_about_another_place():
    floating = vevent("DTSTART:20260610T170000")
    assert times(cal(floating)) == ["06-10 17:00 Trening"]
    assert times(cal(floating, head="X-WR-TIMEZONE:Europe/Berlin")) == ["06-10 17:00 Trening"]
    assert look(cal(floating, head="X-WR-TIMEZONE:Asia/Tokyo"))[1] == [ics.Doubt("time", "Trening")]


def test_days_and_nights():
    data = cal(
        vevent("DTSTART;VALUE=DATE:20260608", "DTEND;VALUE=DATE:20260611", title="Leirskole", uid="a"),
        vevent("DTSTART;VALUE=DATE:20260609", "DTEND;VALUE=DATE:20260610", title="I går", uid="b"),
        vevent("DTSTART;TZID=Europe/Oslo:20260609T220000", "DURATION:PT9H", title="Nattevakt", uid="c"),
        vevent(
            "DTSTART;TZID=Europe/Oslo:20260609T200000", "DTEND;TZID=Europe/Oslo:20260610T000000", title="Før", uid="d"
        ),
    )
    assert times(data) == ["06-08/06-11 Leirskole", "06-09 22:00-07:00 Nattevakt"]


def test_a_repeating_all_day_event_keeps_its_last_day():
    for until in ("20260611", "20260610T220000Z", "20260611T000000Z"):  # midnight in Oslo, written in UTC, is the 11th
        data = cal(vevent("DTSTART;VALUE=DATE:20260601", f"RRULE:FREQ=DAILY;UNTIL={until}"))
        assert times(data, date(2026, 6, 11), date(2026, 6, 12)) == ["06-11/06-12 Trening"]


def test_declined_and_private_events():
    def invited(who, answer):
        return f'ATTENDEE;CN="A; B";PARTSTAT={answer}:mailto:{who}@example.com'

    no = vevent(
        "DTSTART:20260610T080000Z", invited("emma", "DECLINED"), invited("jonas", "ACCEPTED"), uid="1", title="Nei"
    )
    yes = vevent(
        "DTSTART:20260610T090000Z", invited("emma", "ACCEPTED"), invited("jonas", "DECLINED"), uid="2", title="Ja"
    )
    assert len(times(cal(no, yes))) == 2  # whose calendar it is, is not known
    assert times(cal(no, yes), owner="Emma@example.com") == ["06-10 11:00 Ja"]
    assert times(cal(no, yes, head="X-WR-CALNAME:emma@example.com")) == ["06-10 11:00 Ja"]
    third = vevent("DTSTART:20260610T100000Z", invited("emma", "ACCEPTED"), uid="3", title="Og")
    assert times(cal(no, yes, third)) == ["06-10 11:00 Ja", "06-10 12:00 Og"]  # Emma is in all of them
    assert look(cal(vevent("DTSTART:20260610T080000Z", "CLASS:PRIVATE")))[0][0].private


def test_the_newest_version_and_programs_with_one_uid_for_all():
    old = vevent("DTSTART:20260610T080000Z", "SEQUENCE:1")
    new = vevent("DTSTART:20260611T080000Z", "SEQUENCE:2")
    assert times(cal(new, old), DAY, date(2026, 6, 12)) == ["06-11 10:00 Trening"]
    a, b = vevent("DTSTART:20260610T080000Z", title="Norsk"), vevent("DTSTART:20260610T090000Z", title="Matte")
    assert times(cal(a, b)) == ["06-10 10:00 Norsk", "06-10 11:00 Matte"]


def test_a_cancelled_or_unreadable_change_takes_the_time_away():
    series = vevent("DTSTART:20260601T080000Z", "RRULE:FREQ=DAILY")
    assert times(cal(series, vevent("RECURRENCE-ID:20260610T080000Z", "STATUS:CANCELLED"))) == []
    events, doubts = look(cal(series, vevent("RECURRENCE-ID:20260610T080000Z", "DTSTART:soon", title="Flyttet")))
    assert events == [] and doubts == [ics.Doubt("broken", "Flyttet")]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_encodings(encoding):
    data = cal(vevent("DTSTART:20260610T150000Z", title="Blåbærtur på Sørøya")).decode().encode(encoding)
    assert times(data) == ["06-10 17:00 Blåbærtur på Sørøya"]


def test_broken_lines():
    body = cal(vevent("DTSTART:20260610T150000Z", "BEGIN:VALARM", "TRIGGER:-PT15M", "END:VALARM",
                      "LOCATION:Hallen\\, Oslo\\n",
                      title="Bl\n åb\u00e6r\\, og &amp; mer"),
               "just some text", vevent("DTSTART:20260610T1600Z", uid="2", title="LÃ¸rdag"))  # fmt: skip
    events, _ = look(body.replace(b"\n", b"\r\r\n"))
    assert sorted((e.title, e.place) for e in events) == [("Blåbær, og & mer", "Hallen, Oslo"), ("Lørdag", "")]
    # a fold in the middle of a letter, and a file that stops in the middle
    data = cal(vevent("DTSTART:20260610T150000Z", title="Sørøya")).replace(
        "ø".encode(), "ø".encode()[:1] + b"\r\n " + "ø".encode()[1:]
    )
    assert times(data) == ["06-10 17:00 Sørøya"]
    assert not ics.read(data[: data.index(b"END:VEVENT")]).whole
    for junk in (b"", b"<!DOCTYPE html><html>", b"\x00\x01\x02", b"hello"):
        with pytest.raises(ics.NotACalendar):
            ics.read(junk)


def test_a_hostile_calendar_is_given_up():
    many = [vevent("DTSTART:20000101T000000Z", "RRULE:FREQ=MINUTELY;COUNT=99999999", uid=str(i)) for i in range(50)]
    with pytest.raises(rules.TooMuch):
        ics.read(cal(*many)).between(DAY, DAY, OSLO, rules.Work(seconds=0.3))
    good = vevent("DTSTART:20260610T080000Z", uid="good", title="Norsk")
    events, doubts = look(cal(many[0], good))  # one such event does not take the others with it
    assert [e.title for e in events] == ["Norsk"] and doubts == [ics.Doubt("repeat", "Trening")]


def test_what_would_be_kept_has_limits():
    series = "RRULE:FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;BYHOUR={};BYMINUTE={}{}"
    hours, minutes = (",".join(map(str, range(n))) for n in (24, 60))
    each_second = series.format(hours, minutes, f";BYSECOND={minutes}")
    each_minute = series.format(hours, minutes, "")
    good = vevent("DTSTART:20260610T080000Z", uid="good", title="Norsk")
    dates = ",".join(["20260610T080000Z"] * 100_000)
    for lines in ([each_second], [each_minute], [f"RDATE:{dates}"], [f"RRULE:FREQ=DAILY\nEXDATE:{dates}"]):
        events, doubts = look(cal(vevent("DTSTART:20260101T000000Z", *lines), good))
        assert [e.title for e in events] == ["Norsk"] and [d.title for d in doubts] == ["Trening"]
    # one minute in every hour of a day is still a calendar
    assert len(look(cal(vevent("DTSTART:20260601T000000", f"RRULE:FREQ=DAILY;BYHOUR={hours};BYMINUTE=0,30")))[0]) == 48


def test_a_stray_letter_after_the_beginning_of_an_event():
    for stray in ("\x1d", "\xa0", " "):
        text = cal(vevent("DTSTART:20260610T080000Z")).replace(b"BEGIN:VEVENT", f"BEGIN:VEVENT{stray}".encode())
        assert [e.title for e in look(text)[0]] == ["Trening"]


def test_a_zone_described_with_far_too_much():
    part = "BEGIN:STANDARD\nDTSTART:19700101T000000\nTZOFFSETFROM:+0100\nTZOFFSETTO:+0200\n{}\nEND:STANDARD"
    for lines in ("RRULE:FREQ=DAILY", "RRULE:FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=1,2,3,4,5,6,7,8",
                  "RDATE:" + ",".join(["19800101T000000"] * 5000)):  # fmt: skip
        zone = f"BEGIN:VTIMEZONE\nTZID:Ours\n{part.format(lines)}\nEND:VTIMEZONE"
        events, doubts = look(cal(vevent("DTSTART;TZID=Ours:20260610T100000"), head=zone))
        assert events == [] and [d.title for d in doubts] == ["Trening"]


# Files of up to 10 MB that take a few kB on the way, each read by a server of its own.
HOSTILE = {
    "short lines": "b'BEGIN:VCALENDAR\\n' + b'ab:\\n' * 2_600_000",
    "line ends": "b'BEGIN:VCALENDAR\\n' + b'\\r' * 10_000_000",
    "empty events": "b'BEGIN:VCALENDAR\\n' + b'BEGIN:VEVENT\\n' * 800_000",
    "calendars": "b'BEGIN:VCALENDAR\\n' * 600_000",
    "one folded line": "b'BEGIN:VCALENDAR\\nBEGIN:VEVENT\\nSUMMARY:x' + b'\\n a' * 3_400_000",
    "too big": "b'BEGIN:VCALENDAR\\n' + b'ab:\\n' * 8_000_000",
    "events": "b'BEGIN:VCALENDAR\\n' + b''.join(b'BEGIN:VEVENT\\nUID:%d\\nSUMMARY:%d \\xf0\\x9f\\x98\\x80\\n"
    "DTSTART:20261228T100000Z\\nRRULE:FREQ=YEARLY\\nATTENDEE:%d@a.example\\nEND:VEVENT\\n' % (i, i, i)"
    " for i in range(49_000))",
    "dates": "b'BEGIN:VCALENDAR\\nBEGIN:VEVENT\\nDTSTART:20260101T000000Z\\nRRULE:FREQ=HOURLY\\n'"
    " + b'EXDATE:20261229T100000Z\\n' * 290_000 + b'END:VEVENT\\nEND:VCALENDAR\\n'",
}
CHILD = """
import sys, tempfile, time
from datetime import date
from chairframe.daily import fetch, sources
body = eval(sys.argv[1])
began = time.monotonic()
s = sources.Sources(tempfile.mkdtemp(), get=lambda *a, **k: fetch.Answer(200, body, {}))
s.edition(date(2026, 12, 28), calendars=[sources.Calendar("Emma", "https://calendar.example/a.ics")])
print(time.monotonic() - began, next(x.split()[1] for x in open("/proc/self/status") if x.startswith("VmHWM")))
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_file_takes_little_memory_and_time(name):
    done = subprocess.run([sys.executable, "-c", CHILD, HOSTILE[name]], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]
    seconds, kilobytes = done.stdout.split()
    assert int(kilobytes) < 150 * 1024 and float(seconds) < 15


def test_the_time_limit_is_for_reading_too():
    with pytest.raises(rules.TooMuch):
        ics.read(
            cal(*[vevent("DTSTART:20260610T080000Z", uid=str(i)) for i in range(5000)]), work=rules.Work(seconds=0)
        )


def test_a_calendar_that_grew_too_big_leaves_the_last_good_one(tmp_path):
    net = Net(emma=cal(vevent("DTSTART:20260610T150000Z")))
    edition(net, tmp_path)
    for body in (
        b"BEGIN:VCALENDAR\n" * 60_000,
        cal(*[vevent("DTSTART:20260610T150000Z", uid=str(i)) for i in range(26_000)]),
    ):
        net.now += timedelta(minutes=10)
        net.pages["emma"] = body
        e = edition(net, tmp_path)
        assert len(e.plans) == 1 and e.trouble == [
            "Kalenderen «Emma» er for stor til å leses. Planene er fra i dag kl. 05.00."
        ]


def test_a_day_with_thousands_of_plans_is_quick(tmp_path):
    lines = [vevent("DTSTART:20260610T150000Z", f"DURATION:PT{i + 1}S", uid=str(i)) for i in range(6000)]
    names = ["Emma " + "abcdefghij"[i % 10] * (i // 10 + 1) for i in range(900)]
    lines += [vevent("DTSTART;VALUE=DATE:20260610", uid=n, title=f"{n}s bursdag") for n in names]
    began = time.monotonic()
    e = edition(Net(emma=cal(*lines)), tmp_path)
    assert len(e.plans) >= 6000 and len(e.birthdays) <= 500 and time.monotonic() - began < 8


def test_a_big_calendar_is_quick():
    zone = "DTSTART;TZID=Europe/Oslo"
    events = [
        vevent(f"{zone}:20{i % 27:02d}0610T170000", f"RRULE:FREQ=WEEKLY;COUNT={i % 90 + 1}", uid=str(i))
        for i in range(4000)
    ]
    began = datetime.now()
    assert look(cal(*events))[0]
    assert (datetime.now() - began).total_seconds() < 5


# ---- whose birthday ----


@pytest.mark.parametrize(
    ("title", "want"),
    [("Emmas bursdag", "Emma"), ("Jonas bursdag", "Jonas"), ("Jonas’ bursdag 🎂", "Jonas"),
     ("Bursdag: Kari Moen", "Kari Moen"),
     ("Emma Hansen's birthday", "Emma Hansen"), ("🎉 Happy birthday Emma!", "Emma"), ("Emma har bursdag", "Emma"),
     ("Mormor fyller 80 år", "Mormor"), ("Emma's 8th birthday", "Emma"), ("Kari Moss bursdag (1986)", "Kari Moss"),
     ("Bursdag hos Emma", None), ("Bursdagsselskap Emma", None), ("Kjøpe gave til Emmas bursdag", None),
     ("Kongens fødselsdag", None), ("Min bursdag", None), ("Tannlege Emma", None), ("Firma 10 år", None)],
)  # fmt: skip
def test_which_events_are_birthdays(title, want):
    found = birthdays.find(title)
    assert (found.name if found else None) == want


def test_the_same_person():
    assert birthdays.same("Emma", "Emma Hansen") and birthdays.same("Jonas", "jonas") and birthdays.same("Mia", "Mias")
    assert not birthdays.same("Emma", "Emil") and not birthdays.same("Hansen", "Emma Hansen")
    assert (
        birthdays.find("Emma Hansen") is None and birthdays.find("Emma Hansen", own_calendar=True).name == "Emma Hansen"
    )


# ---- the weather ----


def series(start, hours=60, temp=lambda t: 10.0, symbol="partlycloudy_day"):
    """MET's numbers: hour by hour at first, then six hours at a time."""
    out = []
    for i in [*range(hours), *range(hours, hours + 120, 6)]:
        t = start + timedelta(hours=i)
        n = 1 if i < hours else 6
        data = {"instant": {"details": {"air_temperature": temp(t), "wind_speed": 3.0}}}
        data[f"next_{n}_hours"] = {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": 0.5}}
        data["next_12_hours"] = {"summary": {"symbol_code": symbol}, "details": {}}
        if n == 6:
            data["next_6_hours"]["details"] |= {"air_temperature_max": 21.0, "air_temperature_min": 7.0}
        out.append({"time": f"{t:%Y-%m-%dT%H:%M:%SZ}", "data": data})
    return out


def test_every_symbol_of_met_is_a_condition():
    names = "clearsky fair partlycloudy cloudy fog".split()  # noqa: SIM905
    for kind in ("rain", "sleet", "snow"):
        for strength in ("", "light", "heavy"):
            names += [f"{strength}{kind}{x}" for x in ("", "showers", "andthunder", "showersandthunder")]
    names += ["lightssleetshowersandthunder", "lightssnowshowersandthunder"]  # spelled so by MET
    for name in names:
        for when in ("", "_day", "_night", "_polartwilight"):
            assert met.condition(name + when)[0] in CONDITIONS
    assert met.condition("clearsky_night") == ("clear-night", False)
    assert [met.condition(x)[0] for x in ("heavyrainshowers_day", "lightsleet", "snowandthunder", "fog")] == [
        "pouring", "snowy-rainy", "lightning-rainy", "fog",
    ]  # fmt: skip


def test_the_forecast_is_for_the_day_of_the_page():
    def temp(t):  # warmest at 15 here, 13 in UTC; a degree warmer each day
        return 20.0 - abs(t.hour - 13) + (t.date() - DAY).days

    at_five = met.forecast(series(datetime(2026, 6, 10, 3, tzinfo=UTC), temp=temp), DAY, OSLO)
    assert (at_five.high, at_five.condition, at_five.now.date()) == (20.0, "partlycloudy", DAY)
    assert [h.time.hour for h in at_five.hours] == list(range(5, 24))
    evening_before = met.forecast(series(datetime(2026, 6, 9, 17, tzinfo=UTC), temp=temp), DAY, OSLO)
    assert (evening_before.high, evening_before.low) == (20.0, 7.0)  # 00:00 here is 22:00 the day before in UTC: 10 - 1
    assert [d.time.date() for d in evening_before.days] == [DAY + timedelta(days=i) for i in range(6)]
    assert evening_before.days[3].high == 21.0 and evening_before.credit
    assert met.forecast(series(datetime(2026, 6, 10, 3, tzinfo=UTC)), date(2026, 7, 1), OSLO) is None


def ha(now, first, hours=8, temperature=12.0):
    """Numbers as Home Assistant sends them: eight hours and five days."""
    midnight = datetime.combine(first, datetime.min.time(), OSLO)
    return Weather("rainy", temperature, now,
                   hours=[Hour(now + timedelta(hours=i), "rainy", temperature, 1.0) for i in range(hours)],
                   days=[Day(midnight + timedelta(days=i), "snowy", 15.0 + i, 5.0)
                         for i in range(5)])  # fmt: skip


def test_the_pushed_weather_for_tomorrows_page():
    w = met.pushed(ha(datetime(2026, 6, 9, 20, tzinfo=OSLO), date(2026, 6, 9)), DAY, OSLO)
    assert (w.condition, w.high, w.low, w.hours[0:0]) == ("snowy", 16.0, 5.0, [])
    assert w.days[0].time.date() == DAY and len(w.days) == 4
    assert met.pushed(ha(datetime(2026, 6, 9, 20, tzinfo=OSLO), date(2026, 6, 1)), DAY, OSLO) is None


# ---- a whole edition ----


class Net:
    """The network: address -> bytes, a status, or what goes wrong."""

    def __init__(self, **pages):
        self.pages, self.asked = pages, []
        self.now = datetime(2026, 6, 10, 5, 0, tzinfo=OSLO)

    def clock(self):
        return self.now.timestamp()

    def __call__(self, url, *, seconds, most, headers):
        self.asked.append((url, headers))
        page = self.pages.get("met" if "api.met.no" in url else url.rsplit("/", 1)[1].split(".")[0])
        if page is None or isinstance(page, str):
            raise fetch.Failed(page or "silent")
        if callable(page):
            return page(headers)
        return fetch.Answer(200, page, {"etag": '"1"'})


def edition(net, tmp_path, day=DAY, zone=OSLO, names=("emma",), **how):
    inks = ("blue", "red", "green")
    cals = [Calendar(n.capitalize(), URL.replace("emma", n), inks[i % 3]) for i, n in enumerate(names)]
    return Sources(tmp_path / "kept", net.clock, zone=zone, get=net).edition(day, calendars=cals, **how)


def test_todays_and_tomorrows_plans(tmp_path):
    z = ";TZID=Europe/Oslo:"
    data = cal(
        vevent(
            f"DTSTART{z}20260610T170000", f"DTEND{z}20260610T180000", "LOCATION:Hallen https://example.com/x", uid="a"
        ),
        vevent("DTSTART;VALUE=DATE:20260609", "DTEND;VALUE=DATE:20260612", uid="b", title="Leirskole"),
        vevent(f"DTSTART{z}20260609T220000", f"DTEND{z}20260610T010000", uid="c", title="I går kveld"),
        vevent(f"DTSTART{z}20260610T220000", f"DTEND{z}20260611T010000", uid="d", title="Fest"),
        vevent(f"DTSTART{z}20260609T160000", f"DTEND{z}20260611T140000", uid="e", title="Hytta"),
        vevent(f"DTSTART{z}20260611T000000", f"DTEND{z}20260612T000000", uid="f", title="Fri"),
        vevent(f"DTSTART{z}20260610T080000", "CLASS:PRIVATE", "LOCATION:Et sted", uid="g", title="Hemmelig"),
        vevent("DTSTART;TZID=Nowhere:20260610T100000", uid="h", title="Tannlege"),
    )
    e = edition(Net(emma=data), tmp_path)
    assert [(p.title, p.start and f"{p.start:%H:%M%z}") for p in e.plans] == [
        ("Leirskole", None), ("Hytta", None), ("Privat", "08:00+0200"), ("Trening", "17:00+0200"),
        ("Fest", "22:00+0200"),
    ]  # fmt: skip
    assert (e.plans[3].place, e.plans[3].who, e.plans[3].ink, e.plans[2].place) == ("Hallen", "Emma", "blue", "")
    assert [p.title for p in e.tomorrow] == ["Leirskole", "Fri"]
    assert e.trouble == ["«Emma»: klokkeslettet for «Tannlege» er uklart. Se i kalenderen."]


def test_the_same_event_in_two_calendars_is_there_once(tmp_path):
    a = cal(vevent("DTSTART:20260610T150000Z", "DTEND:20260610T160000Z", uid="x", title="Foreldremøte"))
    b = cal(vevent("DTSTART;TZID=Europe/Oslo:20260610T170000", "DURATION:PT1H", uid="y", title="foreldremøte"),
            vevent("DTSTART:20260610T150000Z", uid="z", title="Fotball"))  # fmt: skip
    e = edition(Net(emma=a, jonas=b), tmp_path, names=("emma", "jonas"))
    assert [(p.title, p.who) for p in e.plans] == [("Foreldremøte", "Emma, Jonas"), ("Fotball", "Jonas")]


def test_a_calendar_that_fails_gives_its_last_good_answer(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    net = Net(emma=cal(vevent("DTSTART:20260601T150000Z", "RRULE:FREQ=DAILY")))
    assert edition(net, tmp_path).trouble == []
    files = list((tmp_path / "kept").iterdir())
    assert [stat.S_IMODE(f.stat().st_mode) for f in files] == [0o600]
    assert stat.S_IMODE((tmp_path / "kept").stat().st_mode) == 0o700
    assert b"private-abc123" not in files[0].read_bytes() and "abc123" not in files[0].name

    net.now += timedelta(days=1)
    for wrong, said in (("silent", "svarte ikke"), ("gone", "virker ikke lenger"), (b"<html>Log in", "en nettside")):
        net.pages["emma"] = wrong
        e = edition(net, tmp_path, DAY + timedelta(days=1))
        assert [p.title for p in e.plans] == ["Trening"]
        assert len(e.trouble) == 1 and said in e.trouble[0] and e.trouble[0].endswith("Planene er fra i går kl. 05.00.")
    assert edition(net, tmp_path, language="en").trouble[0].startswith("The address of “Emma” gives a web page")
    net.now += timedelta(days=8)  # too old to be true
    e = edition(net, tmp_path, DAY + timedelta(days=9))
    assert e.plans == [] and e.trouble[0].endswith("Planene mangler.")
    assert "abc123" not in caplog.text and "abc123" not in repr(Calendar("Emma", URL, "blue"))


def test_a_calendar_that_has_not_changed_is_not_sent_again(tmp_path):
    net = Net(emma=cal(vevent("DTSTART:20260610T150000Z")))
    edition(net, tmp_path)
    edition(net, tmp_path)  # another frame, the same minute
    assert len(net.asked) == 1
    net.now += timedelta(hours=1)
    net.pages["emma"] = lambda headers: fetch.Answer(304 if headers.get("If-None-Match") == '"1"' else 500)
    e = edition(net, tmp_path)
    assert len(e.plans) == 1 and e.trouble == []


def test_a_file_cut_short_does_not_replace_a_whole_one(tmp_path):
    whole = cal(vevent("DTSTART:20260610T150000Z"), vevent("DTSTART:20260610T160000Z", uid="2"))
    net = Net(emma=whole[: whole.index(b"UID:2")])
    assert edition(net, tmp_path).trouble == ["Kalenderen «Emma» kom ikke helt fram. Noen planer kan mangle."]
    net.pages["emma"] = whole
    assert len(edition(net, tmp_path).plans) == 2
    net.now += timedelta(hours=1)
    net.pages["emma"] = whole[: whole.index(b"UID:2")]
    assert len(edition(net, tmp_path).plans) == 2


def test_birthdays_and_special_days(tmp_path):
    occasions = Occasions(make_config(tmp_path), today=lambda: DAY)
    occasions.add("Emmas bursdag", "06-10", scene="birthday", born=2018)
    occasions.add("Jonas", "06-20", born=1986)
    occasions.add("Kari", "06-25", born=1950)  # 15 days away
    occasions.add("Sommerfest", "06-10")
    off = occasions.add("Glemt", "06-10")
    occasions.update(off.id, enabled=False)
    data = cal(
        vevent("DTSTART;VALUE=DATE:20200610", "RRULE:FREQ=YEARLY", uid="1", title="Emma Hansen's birthday"),
        vevent("DTSTART;VALUE=DATE:20200612", "RRULE:FREQ=YEARLY", uid="2", title="Bursdag Ola (1990)"),
        vevent("DTSTART;VALUE=DATE:20200620", "RRULE:FREQ=YEARLY", uid="3", title="Jonas fyller 40"),
        vevent("DTSTART;VALUE=DATE:20260610", uid="4", title="Bursdag hos Mia"),
        vevent("DTSTART;VALUE=DATE:20260610", uid="5", title="Sommerfest"),
    )
    e = edition(Net(emma=data), tmp_path, occasions=occasions)
    assert [(b.name, b.day.day, b.age) for b in e.birthdays] == [("Emma", 10, 8), ("Ola", 12, 36), ("Jonas", 20, 40)]
    assert [(s.name, s.scene, s.age) for s in e.special] == [
        ("Emmas bursdag", "birthday", 8),
        ("Sommerfest", None, None),
    ]
    assert [p.title for p in e.plans] == ["Bursdag hos Mia"]


def test_advent_and_a_built_in_day_switched_off(tmp_path):
    occasions = Occasions(make_config(tmp_path), today=lambda: DAY)
    e = edition(Net(), tmp_path, date(2026, 12, 6), names=(), occasions=occasions)
    assert [(s.name, s.scene, s.number) for s in e.special] == [("2. søndag i advent", "advent", 2)]
    occasions.update("advent2", enabled=False)
    assert edition(Net(), tmp_path, date(2026, 12, 6), names=(), occasions=occasions).special == []


def test_born_on_29_february(tmp_path):
    occasions = Occasions(make_config(tmp_path), today=lambda: DAY)
    occasions.add("Emma", "02-29", scene="birthday", born=2016)
    data = cal(vevent("DTSTART;VALUE=DATE:20200229", "RRULE:FREQ=YEARLY", title="Jonas bursdag"),
               vevent("DTSTART;VALUE=DATE:20200229", "RRULE:FREQ=YEARLY", uid="2", title="Skuddårsdag"))  # fmt: skip
    for day, plans in ((date(2027, 2, 28), []), (date(2028, 2, 29), ["Skuddårsdag"])):
        e = edition(Net(emma=data), tmp_path, day, occasions=occasions)
        assert [(b.name, b.day, b.age) for b in e.birthdays] == [("Emma", day, day.year - 2016), ("Jonas", day, None)]
        assert [s.age for s in e.special] == [day.year - 2016] and [p.title for p in e.plans] == plans
    assert edition(Net(emma=data), tmp_path, date(2027, 3, 1), occasions=occasions).birthdays == []


def test_the_page_in_another_time_zone(tmp_path):
    data = cal(vevent("DTSTART:20260610T200000Z"), vevent("DTSTART;VALUE=DATE:20260610", uid="2", title="Fri"))
    sydney = ZoneInfo("Australia/Sydney")
    assert [p.title for p in edition(Net(emma=data), tmp_path, zone=sydney).plans] == ["Fri"]
    e = edition(Net(emma=data), tmp_path, DAY + timedelta(days=1), zone=sydney)
    assert [f"{p.start:%H:%M%z}" for p in e.plans] == ["06:00+1000"]


def test_a_server_without_a_time_zone_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(zones, "home", lambda: (UTC, False))
    net = Net(emma=cal(vevent("DTSTART:20260610T150000Z"), head="X-WR-TIMEZONE:Europe/Oslo"))
    assert "tidssone" in edition(net, tmp_path, zone=None).trouble[0]


def test_weather_from_met_and_its_terms(tmp_path):
    def forecast(temp):
        body = json.dumps({"properties": {"timeseries": series(net.now.astimezone(UTC), temp=lambda t: temp)}}).encode()
        until = format_datetime(net.now.astimezone(UTC) + timedelta(minutes=30), usegmt=True)
        return lambda headers: fetch.Answer(200, body, {"expires": until, "last-modified": "then"})

    net = Net()
    net.pages["met"] = forecast(20.0)
    where = {"names": (), "latitude": 59.913868, "longitude": 10.752245}
    assert edition(net, tmp_path, **where).weather.high == 20.0
    assert "lat=59.914&lon=10.752" in net.asked[0][0]
    net.now += timedelta(minutes=29)
    edition(net, tmp_path, **where)
    assert len(net.asked) == 1  # not before Expires
    net.now += timedelta(hours=10)
    net.pages["met"] = forecast(5.0)
    e = edition(net, tmp_path, **where)
    assert net.asked[1][1] == {"If-Modified-Since": "then"}
    assert (e.weather.high, e.weather.low) == (20.0, 5.0)  # the morning is no longer in it, but was part of the day
    net.pages["met"] = "silent"
    net.now += timedelta(hours=14)
    e = edition(net, tmp_path, DAY + timedelta(days=1), **where)
    assert e.weather.high == 5.0 and e.trouble == ["Nytt værvarsel kunne ikke hentes. Dette er fra i går kl. 15.29."]
    net.now += timedelta(days=3)
    e = edition(net, tmp_path, DAY + timedelta(days=4), **where)
    assert e.weather is None and e.trouble == ["Værvarselet kunne ikke hentes."]


def test_weather_from_home_assistant_first(tmp_path):
    net = Net(met=lambda h: fetch.Answer(200, json.dumps(
        {"properties": {"timeseries": series(datetime(2026, 6, 10, 3, tzinfo=UTC))}}).encode()))  # fmt: skip
    where = {"names": (), "latitude": 59.91, "longitude": 10.75}
    e = edition(net, tmp_path, pushed_weather=ha(net.now, DAY), **where)
    assert (e.weather.condition, e.weather.high, len(e.weather.hours)) == ("snowy", 15.0, 19)  # the hours are MET's
    net.asked.clear()
    e = edition(net, tmp_path, pushed_weather=ha(net.now, DAY, hours=18), **where)
    assert e.weather.hours[0].temperature == 12.0 and net.asked == [] and not e.weather.credit
    old = ha(net.now - timedelta(hours=13), DAY)
    assert edition(net, tmp_path / "b", pushed_weather=old, **where).weather.condition == "partlycloudy"
    e = edition(net, tmp_path / "c", pushed_weather=old, names=())
    assert e.weather.high == 15.0 and e.trouble  # nothing better, and it says so


def test_plans_from_home_assistant(tmp_path):
    midnight = datetime(2026, 6, 11, tzinfo=OSLO)
    plans = [
        Plan("Lunsj", datetime(2026, 6, 10, 12)),
        Plan("Fri", midnight, midnight + timedelta(days=1)),
        Plan("I dag"),
    ]
    e = edition(Net(), tmp_path, names=(), pushed_events=plans)
    assert [p.title for p in e.plans] == ["I dag", "Lunsj"] and e.plans[1].start.tzinfo
    assert [(p.title, p.start) for p in e.tomorrow] == [("Fri", None)]


def test_it_never_raises(tmp_path, caplog):
    class Bad:
        def describe(self, albums):
            raise RuntimeError("Tannlege kl. 10")

    e = edition(
        Net(emma=cal(vevent("DTSTART:20260610T150000Z"))), tmp_path, occasions=Bad(), latitude=float("nan"), longitude=1
    )
    assert len(e.plans) == 1 and e.trouble and "Tannlege" not in caplog.text
    (tmp_path / "file").write_text("in the way")
    assert edition(Net(emma=cal(vevent("DTSTART:20260610T150000Z"))), tmp_path / "file").plans


# ---- fetching ----


@pytest.fixture
def web(monkeypatch):
    """A small web server on this machine."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))
            where, body, headers = self.path, b"hello", {}
            if where == "/packed":
                body, headers = gzip.compress(b"x" * 5000), {"Content-Encoding": "gzip"}
            elif where.startswith("/to?"):
                headers = {"Location": where[4:]}
            self.send_response(302 if "Location" in headers else 404 if where == "/no" else 200)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body) + (10 if where == "/cut" else 0)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}", seen
    server.shutdown()
    server.server_close()


def test_fetching_with_limits(web):
    host, seen = web

    def get(path, scheme="http", most=10_000):
        return fetch.get(f"{scheme}://{host}{path}", seconds=5, most=most).body

    assert get("/a") == b"hello" and seen[0]["User-Agent"].startswith("ChairFrame-Server/")
    assert get("/a", "webcal") == b"hello"  # no https here, and it is in the house
    assert get("/packed") == b"x" * 5000
    assert get("/to?/a") == b"hello"
    assert (
        fetch.get(f"http://emma:s%40p@{host}/a", seconds=5, most=99).body
        and seen[-1]["Authorization"] == "Basic ZW1tYTpzQHA="
    )
    for path, why in (("/no", "gone"), ("/cut", "silent"), ("/to?/to?/to?/to?/to?/to?/to?/a", "silent"),
                      ("/to?file:///etc/passwd", "address"), ("/to?ftp://example.com/a", "address")):  # fmt: skip
        with pytest.raises(fetch.Failed) as e:
            get(path)
        assert e.value.why == why and host not in str(e.value)
    with pytest.raises(fetch.Failed, match="big"):
        get("/packed", most=1000)


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://example.com/a.ics", "javascript:alert(1)", "", "hello", "http://"]
)
def test_other_addresses_are_refused(url):
    with pytest.raises(fetch.Failed, match="address"):
        fetch.clean(url)


def test_addresses_as_people_paste_them():
    assert fetch.clean(" webcal://example.com/a b.ics\n") == "webcal://example.com/ab.ics"
    assert fetch.clean("example.com/blå.ics#x") == "https://example.com/bl%C3%A5.ics"
    assert fetch.clean("https://Emma@example.com:pw@Blåbær.example:8443/a?b=c") == (
        "https://Emma%40example.com:pw@xn--blbr-roah.example:8443/a?b=c"
    )
    assert fetch.clean("http://[fd00::1]:5232/a.ics") == "http://[fd00::1]:5232/a.ics"
    for url in ("webcal://example.com/a%20b.ics", "https://a_b.example.com/?x=%C3%A5"):
        assert fetch.clean(fetch.clean(url)) == url


@pytest.mark.parametrize(
    "url",
    ["https://cal[1].example.com/secret.ics", "https://[secret", "https://ex℀mple.com/secret", "https://secret..com/x",
     "https://" + "secret" * 20 + ".com/x", "https://example.com:secret/", "https://example.com:99999/secret",
     "https://exa\x01mple.com/secret", "https://example.com/secret\ud800", "https://%73ecret.com/", "https://-/secret"],
)  # fmt: skip
def test_odd_addresses_get_a_plain_refusal(url, tmp_path, caplog):
    with pytest.raises(fetch.Failed) as e:
        fetch.clean(url)
    assert str(e.value) == "address" and e.value.__context__ is None and e.value.__cause__ is None
    e = Sources(tmp_path, zone=OSLO).edition(DAY, calendars=[Calendar("Emma", url)])
    assert e.trouble == ["Adressen til kalenderen «Emma» er ikke gyldig. Planene mangler."]
    assert "secret" not in caplog.text


def test_a_secret_never_goes_over_the_internet_in_clear_text(web, monkeypatch):
    host, seen = web
    monkeypatch.setattr(fetch, "_at_home", lambda ip: False)  # as if this server were out there, without https
    with pytest.raises(fetch.Failed, match="silent"):
        fetch.get(f"webcal://{host}/private-abc123", seconds=5, most=99)
    assert seen == []
    assert fetch.get(f"http://{host}/a", seconds=5, most=99).status == 200  # people wrote http themselves


def test_what_is_in_the_house():
    assert all(
        map(fetch._at_home, ("192.168.1.5", "10.0.0.2", "172.20.0.1", "127.0.0.1", "fd00::1", "::ffff:10.0.0.1"))
    )
    assert not any(map(fetch._at_home, ("8.8.8.8", "172.32.0.1", "100.64.0.1", "::ffff:8.8.8.8", "2001:4860::1", "x")))


def dripping(first, stop):
    """A server that never finishes: `first`, and then a letter now and then."""
    server = socket.create_server(("127.0.0.1", 0))
    ended = []

    def serve(c):
        try:
            c.sendall(first)
            while not stop.wait(0.05):
                c.sendall(b"a")
        except OSError:
            ended.append(time.monotonic())
        finally:
            c.close()

    def accept():
        while not stop.is_set():
            try:
                threading.Thread(target=serve, args=(server.accept()[0],), daemon=True).start()
            except OSError:
                return

    threading.Thread(target=accept, daemon=True).start()
    return server, ended


@pytest.mark.parametrize(
    ("scheme", "first"),
    [("http", b"HTTP/1.1 200 OK\r\nX-A: "), ("http", b"HTTP/1.1 200 OK\r\n\r\nBEGIN:VCALENDAR"), ("http", b""),
     ("https", b""), ("https", b"\x16\x03\x03\x40\x00")],
)  # fmt: skip
def test_a_connection_is_cut_when_its_time_is_up(scheme, first):
    stop = threading.Event()
    server, ended = dripping(first, stop)
    began = time.monotonic()
    try:
        with pytest.raises(fetch.Failed, match="silent"):
            fetch.get(f"{scheme}://127.0.0.1:{server.getsockname()[1]}/a", seconds=0.5, most=10_000)
        assert time.monotonic() - began < 1.5
        for _ in range(40):
            if ended:
                break
            time.sleep(0.05)
        assert ended or first[:1] == b"\x16" or scheme == "https"  # the other side sees that it is over
    finally:
        stop.set()
        server.close()


def test_an_address_that_hangs_gets_one_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "GATHER", 0.2)
    go, started = threading.Event(), []

    def hang(url, **how):
        started.append(url)
        go.wait(20)
        raise fetch.Failed("silent")

    s = Sources(tmp_path, zone=OSLO, get=hang)
    try:
        for _ in range(4):
            assert "svarte ikke" in s.edition(DAY, calendars=[Calendar("Emma", URL)]).trouble[0]
        assert len(started) == 1
    finally:
        go.set()
    for _ in range(100):
        if not s._running:
            break
        time.sleep(0.02)
    s.edition(DAY, calendars=[Calendar("Emma", URL)])
    assert len(started) == 2  # it is asked again when the old one is over


def test_two_pages_at_once_share_one_fetch(tmp_path):
    net = Net(emma=cal(vevent("DTSTART:20260610T150000Z")))

    def slow(url, **how):
        time.sleep(0.3)
        return net(url, **how)

    s = Sources(tmp_path, net.clock, zone=OSLO, get=slow)
    pages = []
    both = [
        threading.Thread(target=lambda: pages.append(s.edition(DAY, calendars=[Calendar("Emma", URL)]))) for _ in "ab"
    ]
    for t in both:
        t.start()
    for t in both:
        t.join()
    assert [len(p.plans) for p in pages] == [1, 1] and len(net.asked) == 1


def test_no_way_from_the_internet_into_the_house(monkeypatch):
    monkeypatch.setattr(fetch, "_inside", lambda host: host.startswith("192.168."))
    with pytest.raises(fetch.Failed):
        fetch._follow("http://example.com/a", "http://192.168.1.1/admin")
    with pytest.raises(fetch.Failed):
        fetch._follow("https://example.com/a", "http://example.com/a")
    assert fetch._follow("http://192.168.1.5/a", "/b") == "http://192.168.1.5/b"


def test_answers_nobody_asks_for_are_deleted(tmp_path):
    now = [1_800_000_000.0]
    kept = fetch.Kept(tmp_path / "kept", lambda: now[0])
    kept.write("a", {"at": now[0]}, b"1")
    kept.write("b", {"at": now[0]}, b"2")
    kept.tidy({"a", "b"})
    now[0] += 15 * 86400
    kept.tidy({"a"})
    assert kept.read("a") and kept.read("b") is None
