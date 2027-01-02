"""Against the dates in the calendars of those years."""

from datetime import date

import pytest

from chairframe.family import holidays


def year(country, y, lang="en"):
    found = holidays.on(country, date(y, 1, 1), date(y + 1, 1, 1), lang)
    return {d.strftime("%m-%d"): n for d, n in found.items()}


@pytest.mark.parametrize(
    ("y", "movable"),
    [  # Maundy Thursday, Good Friday, Easter, Easter Monday, Ascension, Whit Sunday, Whit Monday
        (2000, "04-20 04-21 04-23 04-24 06-01 06-11 06-12"),
        (2016, "03-24 03-25 03-27 03-28 05-05 05-15 05-16"),
        (2019, "04-18 04-19 04-21 04-22 05-30 06-09 06-10"),
        (2024, "03-28 03-29 03-31 04-01 05-09 05-19 05-20"),
        (2025, "04-17 04-18 04-20 04-21 05-29 06-08 06-09"),
        (2026, "04-02 04-03 04-05 04-06 05-14 05-24 05-25"),
        (2027, "03-25 03-26 03-28 03-29 05-06 05-16 05-17"),
        (2038, "04-22 04-23 04-25 04-26 06-03 06-13 06-14"),
    ],
)
def test_norway(y, movable):
    assert set(year("NO", y)) == set(movable.split()) | {"01-01", "05-01", "05-17", "12-25", "12-26"}


def test_two_on_one_day():
    assert year("NO", 2027, "nb")["05-17"] == ["Grunnlovsdagen", "2. pinsedag"]
    assert year("NO", 2008)["05-01"] == ["Labour Day", "Ascension Day"]


def test_sweden():
    fixed = {"01-01", "01-06", "05-01", "12-25", "12-26"}
    assert set(year("SE", 2024)) == fixed | set(
        ["03-29", "03-31", "04-01", "05-09", "05-19", "06-06", "06-22", "11-02"]
    )
    assert set(year("SE", 2025)) == fixed | set(
        ["04-18", "04-20", "04-21", "05-29", "06-08", "06-06", "06-21", "11-01"]
    )
    assert set(year("SE", 2026)) == fixed | set(
        ["04-03", "04-05", "04-06", "05-14", "05-24", "06-06", "06-20", "10-31"]
    )
    assert "05-31" in year("SE", 2004) and "06-06" not in year("SE", 2004)  # Whit Monday, until the national day


def test_denmark():
    fixed = {"01-01", "12-25", "12-26"}
    assert set(year("DK", 2023)) == fixed | set(
        ["04-06", "04-07", "04-09", "04-10", "05-05", "05-18", "05-28", "05-29"]
    )
    assert set(year("DK", 2024)) == fixed | {"03-28", "03-29", "03-31", "04-01", "05-09", "05-19", "05-20"}
    assert year("DK", 2023, "nb")["05-05"] == ["Store bededag"]


@pytest.mark.parametrize(
    ("y", "days"),
    [
        (2012, "01-01 01-02 04-06 04-09 05-07 06-04 06-05 08-27 12-25 12-26"),
        (2020, "01-01 04-10 04-13 05-08 05-25 08-31 12-25 12-26 12-28"),
        (2021, "01-01 04-02 04-05 05-03 05-31 08-30 12-25 12-26 12-27 12-28"),
        (2022, "01-01 01-03 04-15 04-18 05-02 06-02 06-03 08-29 09-19 12-25 12-26 12-27"),
        (2023, "01-01 01-02 04-07 04-10 05-01 05-08 05-29 08-28 12-25 12-26"),
        (2025, "01-01 04-18 04-21 05-05 05-26 08-25 12-25 12-26"),
        (2026, "01-01 04-03 04-06 05-04 05-25 08-31 12-25 12-26 12-28"),
        (2027, "01-01 03-26 03-29 05-03 05-31 08-30 12-25 12-26 12-27 12-28"),
    ],
)
def test_england(y, days):
    assert set(year("GB", y)) == set(days.split())


def test_which_substitute_is_which():
    assert year("GB", 2021)["12-27"] == ["Christmas Day (substitute day)"]
    assert year("GB", 2021)["12-28"] == ["Boxing Day (substitute day)"]
    assert year("GB", 2022)["12-26"] == ["Boxing Day"]
    assert year("GB", 2022, "nb")["12-27"] == ["1. juledag (erstatningsdag)"]


@pytest.mark.parametrize(
    ("y", "days"),
    [
        (2020, "01-01 01-20 02-17 05-25 07-03 07-04 09-07 10-12 11-11 11-26 12-25"),
        (2021, "01-01 01-18 02-15 05-31 06-18 06-19 07-04 07-05 09-06 10-11 11-11 11-25 12-24 12-25 12-31"),
        (2022, "01-01 01-17 02-21 05-30 06-19 06-20 07-04 09-05 10-10 11-11 11-24 12-25 12-26"),
        (2023, "01-01 01-02 01-16 02-20 05-29 06-19 07-04 09-04 10-09 11-10 11-11 11-23 12-25"),
        (2025, "01-01 01-20 02-17 05-26 06-19 07-04 09-01 10-13 11-11 11-27 12-25"),
        (2026, "01-01 01-19 02-16 05-25 06-19 07-03 07-04 09-07 10-12 11-11 11-26 12-25"),
    ],
)
def test_the_united_states(y, days):
    assert set(year("US", y)) == set(days.split())


def test_new_years_day_observed_the_year_before():
    assert holidays.on("US", date(2021, 12, 31), date(2022, 1, 1)) == {
        date(2021, 12, 31): ["New Year's Day (observed)"]
    }


@pytest.mark.parametrize("country", holidays.COUNTRIES)
def test_every_name_in_both_languages(country):
    for y in range(1970, 2101):
        en, nb = year(country, y), year(country, y, "nb")
        assert en.keys() == nb.keys()


def test_nothing_without_a_country():
    assert holidays.on("", date(2026, 1, 1), date(2027, 1, 1)) == {}
