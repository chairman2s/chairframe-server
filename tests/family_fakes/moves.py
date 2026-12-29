"""Series moved to another time of day, with dates of their own: the same table for each service."""

from __future__ import annotations

from chairframe.family.model import Series

NEW_YORK, OSLO, TOKYO = "America/New_York", "Europe/Oslo", "Asia/Tokyo"
MOVES = {  # what becomes of the day in UTC, of a series every day
    "New York, back": (NEW_YORK, "T21:30", NEW_YORK, "T06:15"),
    "New York, on": (NEW_YORK, "T06:15", NEW_YORK, "T21:30"),
    "New York, not": (NEW_YORK, "T21:30", NEW_YORK, "T22:00"),
    "Oslo, on": (OSLO, "T00:30", OSLO, "T18:00"),
    "Oslo, back": (OSLO, "T18:00", OSLO, "T00:30"),
    "Oslo, not": (OSLO, "T17:00", OSLO, "T18:00"),
    "Tokyo, on": (TOKYO, "T07:00", TOKYO, "T19:00"),
    "Tokyo, back": (TOKYO, "T19:00", TOKYO, "T07:00"),
    "New York to Tokyo": (NEW_YORK, "T21:30", TOKYO, "T07:00"),
    "Tokyo to New York": (TOKYO, "T07:00", NEW_YORK, "T21:30"),
    "New York to all day": (NEW_YORK, "T21:30", "", ""),
    "all day to New York": ("", "", NEW_YORK, "T21:30"),
    "Oslo to all day": (OSLO, "T00:30", "", ""),
    "all day to Oslo": ("", "", OSLO, "T00:30"),
    "Oslo at noon to all day": (OSLO, "T12:00", "", ""),
}
OFF = {"cancelled": True}
DATES = {
    "cancelled": {"2027-06-02": OFF},
    "two side by side": {"2027-06-02": OFF, "2027-06-03": OFF},
    "three": {"2027-06-01": OFF, "2027-06-02": OFF, "2027-06-03": OFF},
    "the first": {"2027-05-30": OFF},
    "the last": {"2027-06-18": OFF},
    "changed": {"2027-06-02": {"title": "Cup"}},
    "changed, side by side": {"2027-06-02": {"title": "Cup"}, "2027-06-03": {"title": "Final"}},
    "both": {"2027-06-02": OFF, "2027-06-03": {"title": "Cup"}, "2027-06-10": OFF},
    "both, side by side": {"2027-06-02": OFF, "2027-06-03": {"title": "Cup"}, "2027-06-04": OFF},
    "both in turns": {
        "2027-06-01": {"title": "Cup"},
        "2027-06-02": OFF,
        "2027-06-03": {"title": "Final"},
        "2027-06-04": OFF,
    },
    "both, the other way": {"2027-06-02": {"title": "Cup", "notes": "Shoes"}, "2027-06-03": OFF},
}


def daily(tz, at, overrides):
    if not at:
        return Series(
            "Football",
            all_day=True,
            start="2027-05-30",
            end="2027-05-31",
            rrule="FREQ=DAILY;COUNT=20",
            overrides=overrides,
        )
    end = f"{at[:4]}{int(at[4:6]) + 10}"
    return Series(
        "Football",
        start="2027-05-30" + at,
        end="2027-05-30" + end,
        tz=tz,
        rrule="FREQ=DAILY;COUNT=20",
        overrides=overrides,
    )
