"""The family calendar on e-ink (family/eink.py), and how a sleeping frame gets it."""

import io
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from PIL import Image
from test_bloomin8 import SERVER, env  # noqa: F401
from test_devices import devices, settings

from chairframe.family import eink
from chairframe.models import Orientation

OSLO = ZoneInfo("Europe/Oslo")
DAY = date(2026, 12, 28)  # a Monday
SEVEN = datetime(2026, 12, 28, 7, 0)
INKS = {eink.BLACK, eink.WHITE, eink.RED, eink.YELLOW, eink.GREEN, eink.BLUE}


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=OSLO).timestamp()


def event(start, end, title="Football", people=(), **more):
    e = {"id": title, "title": title, "start": start, "end": end, "all_day": len(start) == 10, "people": list(people)}
    return {**e, **more}


def person(key, name, color="#1c7ed6"):
    return {"key": key, "name": name, "color": color}


def view(**more):
    people = [person("p1", "Ida", "#d6336c"), person("p2", "Ingrid", "#2f9e44")]
    return {"people": people, "events": [], "chores": [], "meals": {}, "accounts": [], **more}


@pytest.fixture
def drawn(monkeypatch):
    """What was written on the page."""
    seen, real = [], eink.Sheet.text
    monkeypatch.setattr(eink.Sheet, "text", lambda s, x, y, t, *a, **k: (seen.append(t), real(s, x, y, t, *a, **k))[1])
    return seen


@pytest.mark.parametrize(
    ("now", "then"),
    [
        ("2026-12-28T00:05", "2026-12-28T06:00"),
        ("2026-12-28T06:00", "2026-12-28T12:00"),
        ("2026-12-28T05:50", "2026-12-28T12:00"),  # its clock is a little fast: this is the update of 6
        ("2026-12-28T19:01", "2026-12-29T00:05"),
        ("2026-12-28T23:50", "2026-12-29T06:00"),
        ("2027-03-28T00:05", "2027-03-28T06:00"),  # the night the clocks change
    ],
)
def test_when_it_wakes(now, then):
    assert eink.next_update(at(now), OSLO) == at(then)


def test_a_frame_that_wakes_early_gets_the_new_day():
    assert eink.page_day(at("2026-12-28T23:50"), OSLO) == date(2026, 12, 29)
    assert eink.page_day(at("2026-12-28T23:30"), OSLO) == DAY


def test_no_two_people_have_the_same_mark():
    folk = [
        person(f"p{n}", name) for n, name in enumerate(["Ida", "Ida", "ida", "Bo", "B", "", "Åse", "Æ", "Per", "Pia"])
    ]
    found = eink.marks(folk)
    assert len({m.letters.upper() for m in found.values()}) == len(folk)
    assert len({(m.ink, m.ring) for m in found.values()}) == len(folk)
    assert eink.marks([person("a", "A", "#d6336c"), person("b", "B", "#1c7ed6")])["b"].ink == eink.BLUE


def test_what_is_on_a_day():
    v = view(
        events=[
            event("2026-12-27T22:00", "2026-12-28T00:00", "over at midnight"),
            event("2026-12-27T22:00", "2026-12-28T01:00", "party"),
            event("2026-12-28T17:00", "2026-12-28T18:30"),
            event("2026-12-28T12:00", "2026-12-28T12:00", "a moment"),
            event("2026-12-26", "2026-12-29", "holiday"),
            event("2026-12-26", "2026-12-28", "until yesterday"),
            event("2026-12-28T23:00", "2026-12-29T02:00", "late"),
        ]
    )
    found = [(i.title, i.at, i.until) for i in eink.on_day(v, DAY, SEVEN)]
    assert found == [
        ("party", "", "01:00"),
        ("holiday", "", ""),
        ("a moment", "12:00", ""),
        ("Football", "17:00", "18:30"),
        ("late", "23:00", ""),
    ]


def test_the_chores_of_the_day():
    c = {"title": "", "person": "", "days": [], "stars": 0, "done": {}}
    chores = [
        c | {"title": "done", "done": {"2026-12-28": "p1"}},
        c | {"title": "Tuesdays", "days": [1]},
        c | {"title": "Mondays", "days": [0], "person": "p2"},
        c | {"title": "later", "from": "2026-12-29"},
        c | {"title": "past", "until": "2026-12-27"},
        c | {"title": "Ida's", "person": "p1"},
    ]
    assert [x.title for x in eink.chores_on(view(chores=chores), DAY)] == ["Ida's", "Mondays", "done"]


@pytest.mark.parametrize("size", [(1200, 1600), (480, 800)])
@pytest.mark.parametrize("way", list(Orientation))
def test_it_says_when_it_was_made_and_counts_what_does_not_fit(size, way, drawn):
    many = [
        event(f"2026-12-28T{h:02}:{m:02}", "2026-12-28T23:30", f"Meeting {h}:{m}")
        for h in range(8, 22)
        for m in (0, 30)
    ]
    week = [event(f"2026-12-30T{h:02}:00", "2026-12-30T23:30", f"Wednesday {h}") for h in range(8, 22)]
    im = eink.page(view(events=many + week), size, way, SEVEN, "en", datetime(2026, 12, 28, 12, 0))
    short, long = size
    assert im.size == ((long, short) if way is Orientation.LANDSCAPE else (short, long))
    assert {c for _, c in im.getcolors()} <= INKS  # nothing the frame would make dots of
    assert "Made at 07:00, Monday 28 December" in drawn and "Next update 12:00" in drawn
    today = sum(t.startswith("Meeting") for t in drawn)
    assert today >= 3 and f"+{len(many) - today} more" in drawn
    later = sum(t.startswith("Wed") and t != "Wed" for t in drawn)
    assert later == len(week) or (later >= 1 and f"+{len(week) - later} more" in drawn)


def test_what_is_over_goes_first(drawn):
    many = [event(f"2026-12-28T{h:02}:00", f"2026-12-28T{h:02}:30", f"Meeting {h}") for h in range(1, 23)]
    eink.page(view(events=many), (480, 800), Orientation.PORTRAIT, datetime(2026, 12, 28, 19, 0), "en")
    assert "Meeting 19" in drawn and "Meeting 1" not in drawn and any(t.endswith("earlier") for t in drawn)


def test_in_norwegian_and_with_a_calendar_that_is_behind(drawn):
    v = view(accounts=[{"name": "Google", "state": "denied"}, {"name": "Apple", "state": "ok"}])
    eink.page(v, (1200, 1600), Orientation.PORTRAIT, SEVEN, "nb", datetime(2026, 12, 28, 12, 0))
    assert {"Mandag", "28. desember", "Ingenting planlagt i dag", "Google: ikke oppdatert"} <= set(drawn)
    assert "Laget kl. 07:00, mandag 28. desember" in drawn


# ---- the frame that sleeps ----


def connected(client, add=True):
    if add:
        client.post("/api/ui/devices", json={"name": "Hall", "type": "eink", "orientation": "portrait"})
    assert client.post("/api/ui/devices/hall/bloomin8", json={"address": "192.168.1.50"}).status_code == 200


def pull(client, frame, n="1"):
    r = client.get(f"/eink_pull?pull_id={n}&battery=80", headers={"X-Access-Token": frame.settings["token"]})
    return r.json()


def test_a_frame_picks_up_the_calendar(env):  # noqa: F811
    client, app, _config, clock, frame = env
    connected(client)
    settings(client, "hall", shows="calendar")
    assert pull(client, frame)["type"] == "SHOW"  # not set up yet: how to
    body = {"tz": "Europe/Oslo", "lang": "en", "people": [{"name": "Ida"}]}
    assert client.post("/api/family/setup", json=body).status_code == 200
    assert devices(client)["hall"]["let_in"] is False
    connected(client, add=False)  # now by someone who has the calendar
    assert devices(client)["hall"]["let_in"] is True
    clock.t = at("2026-12-28T05:58")
    a = pull(client, frame)
    assert a["status"] == 200 and a["data"]["next_cron_time"] == "2026-12-28T11:00:15Z"  # noon in Oslo
    client.cookies.clear()  # the frame has none
    r = client.get(a["data"]["image_url"].removeprefix(SERVER))
    with Image.open(io.BytesIO(r.content)) as im:
        assert (im.size, im.format, im.info.get("progressive")) == ((1200, 1600), "JPEG", None)
    # Also when nothing changed: the page says when the next one comes
    client.get("/eink_signal?pull_id=1&success=1", headers={"X-Access-Token": frame.settings["token"]})
    b = pull(client, frame, "2")
    assert b["status"] == 200 and b["data"]["image_url"] != a["data"]["image_url"]
    assert devices(client)["hall"]["shows"] == "calendar"
    # Whatever goes wrong, it hears when to wake
    app.state.family.view.read = None
    c = pull(client, frame, "3")
    assert c["status"] == 204 and c["data"]["next_cron_time"]
    settings(client, "hall", shows="photos")
    assert pull(client, frame, "4")["status"] == 204  # there are none here
