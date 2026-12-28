"""The morning page: nothing cut, nothing over anything else, only the panel's inks, for any day."""

from __future__ import annotations

import random
import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from PIL import Image, ImageDraw

from chairframe.daily import art, ink, page, words
from chairframe.daily.met import CREDIT, Forecast
from chairframe.daily.model import PANELS, Birthday, Edition, Inks, Panel, Photo, Plan, Special
from chairframe.weathercard import CONDITIONS, Day, Hour, Weather

TZ = timezone(timedelta(hours=1))
DAY = date(2027, 1, 12)
DAY_MADE = datetime(2027, 1, 12, 5, 30, tzinfo=TZ)
LONG = "Fylkeskommunalt samferdselsutvalgsmøte om kollektivtrafikktilskuddsordningen for barnehagene"
NAMES = ["Solveig", "Trygve", "", "🎈", "Bartholomeus Alexander Wilhelmsen Østensjøvalderhaug"]  # never in a plan
WARNINGS = [f"{whose} kalender: {LONG} svarte ikke" for whose in ("Skolens", "Hyttas", "Korpsets")]
TITLES = [
    "Tannlege", "Fotballtrening på Ekebergsletta", LONG, "Menneskerettighetsorganisasjonskonferanse",
    "https://example.com/meet/abcdefghijklmnopqrstuvwxyz0123456789/abcdefghijklmnopqrstuvwxyz", "🎂 Bursdag 🎉",
    "🎉🎉", "会议", "Зустріч у школі", "Đặng Thị Hoa", "", "   ", "Møte\nmed\tlinjeskift", "W" * 90, "i" * 90,
    "Foreldresamtale (📚) , Bjølsen skole", "A", "Ærlig Østerås-Åsgårdstrand/Ånge", "«Peer Gynt» – generalprøve",
]  # fmt: skip


def at(day: date, hour: float) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=TZ) + timedelta(hours=hour)


def some_plan(rng: random.Random, day: date) -> Plan:
    start = None if rng.random() < 0.2 else at(day, rng.randrange(-20, 24 * 4) / 4 if rng.random() < 0.15 else
                                               rng.randrange(24, 95) / 4)  # fmt: skip
    end = start + timedelta(minutes=rng.choice([0, 15, 60, 600, 3000])) if start and rng.random() < 0.7 else None
    return Plan(rng.choice(TITLES), start, end, rng.choice(["", "Oslo", LONG, "Møterom 3 📍"]),
                rng.choice(["", "Emma", "Jonas", "Hele storfamilien Nordmann-Østgård"]),
                rng.choice(["red", "blue", "green", "black", "yellow", "pink"]))  # fmt: skip


def some_weather(rng: random.Random, day: date) -> Weather | None:
    if rng.random() < 0.2:
        return None
    kinds = [*CONDITIONS, "raining frogs"]
    base = rng.randrange(-32, 34)
    n = rng.choice([0, 2, 12, 24])
    hours = [Hour(at(day, h), rng.choice(kinds), base + rng.random() * 5, rng.choice([None, 0.0, 0.4, 12.3]))
             for h in range(n)]  # fmt: skip
    days = [Day(at(day, 24 * i + 12), rng.choice(kinds), base + 3, rng.choice([None, base - 4.0]))
            for i in range(rng.choice([0, 1, 6]))]  # fmt: skip
    return Forecast(rng.choice(kinds), base, at(day, 5.5), high=rng.choice([None, base + 4]), hours=hours, days=days,
                    wind_speed=rng.choice([None, 0.2, 23.4]), low=rng.choice([None, base - 3]),
                    daytime=rng.random() < 0.8, credit=rng.choice(["", *CREDIT.values()]))  # fmt: skip


def some_edition(rng: random.Random) -> Edition:
    day = DAY + timedelta(days=rng.randrange(700))
    plans = [some_plan(rng, day) for _ in range(rng.choice([0, 1, 2, 3, 5, 8, 14, 25]))]
    plans.sort(key=lambda p: (p.start is not None, p.start or at(day, 0)))
    born = [Birthday(name, day + timedelta(days=rng.randrange(0, 20)), rng.choice([None, 1, 40, 101]))
            for name in rng.sample(NAMES, rng.choice([0, 0, 1, 4]))]  # fmt: skip
    scenes = [None, "flags", "birthday", "advent", "christmas", "fireworks", "unknown"]
    days = ["17. mai", "Ingeborg", "Ordførerkonferansen " + LONG, "🎄", "2. søndag i advent"]
    special = [Special(name, rng.choice(scenes), rng.choice([None, 8]), rng.choice([None, 2]))
               for name in rng.sample(days, rng.choice([0, 0, 0, 1, 3]))]  # fmt: skip
    return Edition(
        day, at(day, rng.choice([5.5, -3])), rng.choice(["nb", "en"]), rng.choice(["Oslo", "", LONG]), plans,
        [some_plan(rng, day + timedelta(days=1)) for _ in range(rng.choice([0, 1, 5]))], some_weather(rng, day),
        sorted(born, key=lambda b: b.day), special, None,
        rng.choice([[], [], ["Kalenderen til Emma svarte ikke."], WARNINGS]),
    )  # fmt: skip


def check(made: page.Page, edition: Edition, panel: Panel) -> None:
    assert made.image.size == (panel.width, panel.height)
    assert ink.only_inks(made.image, panel.inks)
    edge = 2.5 * panel.ppi / 25.4
    for p in made.placed:
        x0, y0, x1, y1 = p.box
        assert edge <= x0 < x1 <= panel.width - edge and edge <= y0 < y1 <= panel.height - edge, p
        assert p.text == p.text.strip() and "\n" not in p.text
        assert ("…" in p.text) == bool(p.whole), p
        assert len(p.whole) != 1
        if made.picture:
            a = made.picture
            assert x1 <= a[0] or x0 >= a[2] or y1 <= a[1] or y0 >= a[3], (p, a)
    boxes = sorted(made.placed, key=lambda p: p.box[1])
    for i, p in enumerate(boxes):
        for q in boxes[i + 1 :]:
            if q.box[1] >= p.box[3]:
                break
            assert p.box[2] <= q.box[0] or q.box[2] <= p.box[0], (p, q)
    text = " | ".join(p.text for p in made.placed)
    assert words.made(edition.made, edition.day, edition.language) in text
    assert words.weekday(edition.day, edition.language) in text
    month = words.MONTHS[edition.language][edition.day.month - 1]
    assert words.day_month(edition.day, edition.language) in text or (
        str(edition.day.day) in [p.text for p in made.placed] and f"{month} {edition.day.year}" in text)  # fmt: skip
    assert (words.say("more", edition.language, n=made.left_out) in text) == bool(made.left_out) or edition.tomorrow
    if credit := getattr(edition.weather, "credit", ""):
        assert credit.split(" fra ")[-1].split(" from ")[-1] in text  # the weather service asks for its name
    if made.picture:
        x0, y0, x1, y1 = made.picture
        assert 0 <= x0 < x1 <= panel.width and 0 <= y0 < y1 <= panel.height
        assert (x1 - x0) * (y1 - y0) > panel.width * panel.height * 0.04


def height(face: str, px: int, letter: str) -> int:
    """How many whole pixels high a letter is drawn."""
    box = page._font(face, px).getmask(letter, "1").getbbox()
    return box[3] - box[1]


def measured(edition: Edition, panel: Panel) -> page.Page:
    """The page, checked, with its type measured in millimetres as it is drawn: one line to read across the room,
    titles and all that people need to read at 60 cm, and small print for nothing but sources and the time."""
    drawn: list[tuple[page.Line, str]] = []
    write = page.Sheet.write

    def noted(self, line, *args, **kwargs):
        n = len(self.placed)
        width = write(self, line, *args, **kwargs)
        if len(self.placed) > n:
            drawn.append((self, line, self.placed[-1]))
        return width

    page.Sheet.write = noted
    try:
        made = page.render(edition, panel)
    finally:
        page.Sheet.write = write
    drawn = [(line, p) for s, line, p in drawn if s.placed is made.placed]
    assert len(drawn) == len(made.placed)
    check(made, edition, panel)
    mm = 25.4 / panel.ppi
    wanted = 14 if page._inches(panel) >= 13 else 10.5
    tall = max(height(x.face, x.px, c) * mm for x, _ in drawn for c in x.text if c.isupper() or c.isdigit())
    assert tall >= wanted, tall
    small_print = {words.made(edition.made, edition.day, edition.language)}
    if credit := getattr(edition.weather, "credit", ""):
        small_print |= {credit, credit.split(" fra ")[-1].split(" from ")[-1]}
    titles = [page._clean(p.title, page.SERIF)[0] or words.say("untitled", edition.language) for p in edition.plans]
    for line, p in drawn:
        small = line.text in small_print or (edition.photo and p.text.rstrip("…") in edition.photo.credit)
        title = p.kind != "small" and any(line.text.rstrip("…-") in t for t in titles) and p.kind != "banner"
        least = 1.4 if small else 2.1 if title and len(edition.plans) <= 5 else 1.75
        assert height(line.face, line.px, "x") * mm >= least, (least, p)
    nothing_is_missing(made, edition)
    return made


def nothing_is_missing(made: page.Page, edition: Edition) -> None:
    """Every birthday, special day and warning is on the page, or counted in "and 2 more"."""
    lang, texts = edition.language, [p.text for p in made.placed]
    counts, tomorrow = [], False
    for x in texts:  # the count after tomorrow's plans is theirs
        tomorrow = (tomorrow or x == words.say("tomorrow", lang)) and not re.search("fyller|ursdag|turns|irthday", x)
        for n in re.findall(r"(?:og|and) (\d+) (?:til|more)", x) if not x.startswith("…") else ():
            if tomorrow:
                tomorrow = False
            else:
                counts.append(int(n))
    if made.left_out:
        counts.remove(made.left_out)
    all_text = " ".join(texts)

    def there(name: str) -> bool:
        start = page._clean(name, page.SANS)[0][:7].split(" ")[0]
        return start in all_text or any(start[:n] + "…" in all_text for n in range(3, 7))  # a long name is shortened

    wanted = [page._clean(b.name, page.SANS)[0] or words.say("someone", lang) for b in edition.birthdays]
    wanted += [page._clean(words.special_name(sp, edition.day, lang), page.HEAD)[0] for sp in edition.special]
    lost = [n for n in wanted + edition.trouble if not there(n)]
    assert len(lost) <= sum(counts), (lost, counts)
    assert not edition.trouble or there(edition.trouble[0])


@pytest.fixture
def quick_pictures(monkeypatch):
    """Stand-ins: the pictures have their own tests, and this one is about the type."""

    def plain(*args):
        size = next(a for a in args if isinstance(a, tuple))
        return Image.new("RGB", size, ink.BLACK)

    monkeypatch.setattr(art, "scenery", plain)
    monkeypatch.setattr(art, "special", plain)
    monkeypatch.setattr(art, "weather_icon", lambda c, size, inks, day=True: Image.new("RGB", (size, size), ink.BLACK))


def paper(edition: Edition, panel: Panel, monkeypatch) -> tuple[page.Page, Image.Image]:
    """The page, and the same page before anything is written on it: pictures, rules, icons and boxes alone."""
    made = page.render(edition, panel)
    write = page.Sheet.write

    def unwritten(self, *args, **kwargs):
        before = self.im.copy()
        try:
            return write(self, *args, **kwargs)
        finally:
            self.im.paste(before)

    with monkeypatch.context() as m:
        m.setattr(page.Sheet, "write", unwritten)
        return made, page.render(edition, panel).image


@pytest.mark.parametrize("name", PANELS)
def test_any_day_fits_on_any_panel(name, quick_pictures):
    rng = random.Random(name)
    for i in range(8):
        edition = some_edition(rng)
        try:
            measured(edition, PANELS[name])
        except Exception as e:
            e.add_note(f"edition {i}: {edition}")
            raise


@pytest.mark.parametrize("name", PANELS)
def test_no_rule_icon_or_mark_touches_type(name, quick_pictures, monkeypatch):
    rng = random.Random(name + "paper")
    for _ in range(5):
        edition = some_edition(rng)
        made, bare = paper(edition, PANELS[name], monkeypatch)
        for p in made.placed:
            assert len(bare.crop(p.box).getcolors()) == 1, (p, edition)


@pytest.mark.parametrize("size", [(1872, 1404), (400, 640), (960, 540), (1404, 1872), (600, 448)])
def test_other_sizes_work_too(size, quick_pictures):
    rng = random.Random(1)
    for inks in Inks:
        panel = Panel(*size, inks, 150 if min(size) > 1000 else 130)
        for _ in range(4):
            edition = some_edition(rng)
            check(page.render(edition, panel), edition, panel)


@pytest.mark.parametrize("name", PANELS)
def test_a_page_with_its_real_pictures_has_only_inks(name):
    plans = [Plan("Tannlege", at(DAY, 8.5), at(DAY, 9.25), who="Emma", ink="red")]
    weather = Weather("snowy", -4, at(DAY, 5.5), high=-1, low=-6,
                      hours=[Hour(at(DAY, h), "snowy", -3, 0.5) for h in range(24)])  # fmt: skip
    for special in ([], [Special("17. mai", "flags")]):
        edition = Edition(DAY, at(DAY, 5.5), "nb", "Oslo", plans, weather=weather, special=special)
        made = page.render(edition, PANELS[name])
        check(made, edition, PANELS[name])
        assert any(p.text.startswith("08.30") for p in made.placed)
        assert "Tannlege" in [p.text for p in made.placed]
        assert any(p.text == "−1°" for p in made.placed)


def test_a_broken_photo_gives_a_landscape(tmp_path, quick_pictures):
    bad = tmp_path / "x.jpg"
    bad.write_bytes(b"not a picture")
    for path in (bad, tmp_path / "gone.jpg"):
        made = page.render(Edition(DAY, at(DAY, 5.5), photo=Photo(path, "Hytta")), PANELS["trmnl"])
        assert made.picture
        assert not any("Hytta" in p.text for p in made.placed)


def test_the_picture_and_its_words(tmp_path, quick_pictures, monkeypatch):
    monkeypatch.setattr(art, "photo", lambda path, size, inks, ppi: Image.new("RGB", size, ink.BLACK))
    good = tmp_path / "x.png"
    Image.new("RGB", (300, 500)).save(good)
    for panel in PANELS.values():
        edition = Edition(DAY, at(DAY, 5.5), photo=Photo(good, "Hytta", "Emma"))
        made = page.render(edition, panel)
        check(made, edition, panel)
        assert {"Hytta", "Emma"} <= {p.text for p in made.placed}


def test_every_letter_drawn_is_in_the_typeface():
    for face in (page.HEAD, page.SERIF, page.SANS, page.STRONG):
        for c in "abcæøåABCÆØÅäöüéđšž0123456789−–°…«».,:":
            assert page._has(face, c), (face, c)
        assert not page._has(face, "会")
        assert not page._has(face, "🎂")
    assert page._clean("🎂 Bursdag 🎉", page.SANS)[0] == "Bursdag"
    assert page._clean("Møte (📚) , kl. 3", page.HEAD)[0] == "Møte, kl. 3"
    assert page._clean("Зустріч", page.HEAD) == ("Зустріч", page.SERIF)
    assert page._clean("Boazodoalloguovddáš, Sámi álbmotbeaivi, ŋ", page.SANS)[0].endswith("ŋ")
    assert page._clean("🎉 会", page.HEAD)[0] == ""


def test_a_count_and_a_date_stay_on_one_line():
    for text, kept in (("Also today: Emma and 12 more", "and 12 more"), ("Farmor fyller 70 år 12. mai", "12. mai")):
        for width in range(120, 400, 7):
            got = [x.text for x in page._wrap(text, page.SANS, 20, width, 6)]
            assert any(kept in x for x in got), got


def test_shortening_keeps_whole_words_and_long_words_are_divided_well():
    line = page._wrap("Foreldremøte og sommeravslutning på Bjølsen skole", page.SANS, 20, 150)[0]
    assert line.text == "Foreldremøte…"  # not "Foreldremøte og…"
    assert line.whole.endswith("Bjølsen skole")
    two = page._wrap("Foreldresamtale", page.SANS, 20, 100, 2)
    assert [x.text for x in two] == ["Foreldre-", "samtale"]


def test_type_on_two_inks_has_no_grey_edges_and_true_boxes():
    s = page.Sheet(Edition(DAY, at(DAY, 5.5)), PANELS["trmnl"])
    s.write(page.Line("Ågot går", page.SANS, 17), 40, 40)
    seen = Image.eval(s.im.convert("L"), lambda v: 255 - v).getbbox()
    assert s.placed[0].box == seen
    assert ink.only_inks(s.im, Inks.BW)


def test_when_a_plan_is():
    made = at(DAY, 5.5)
    assert words.when(Plan("x", at(DAY, 8.5), at(DAY, 9)), DAY, made, "nb") == ("08.30", "til 09.00")
    assert words.when(Plan("x", at(DAY, 8.5), at(DAY, 9)), DAY, made, "en") == ("08:30", "until 09:00")
    assert words.when(Plan("x", at(DAY, 22), at(DAY, 26)), DAY, made, "nb") == ("22.00", "til 02.00")
    assert words.when(Plan("x", at(DAY, -2), at(DAY, 7)), DAY, made, "nb") == ("", "til 07.00")
    assert words.when(Plan("x", at(DAY, -30), at(DAY, 70)), DAY, made, "nb") == ("", "")
    assert words.when(Plan("x"), DAY, made, "nb") == ("", "")


@pytest.mark.parametrize(
    ("wet", "nb", "en"),
    [
        (range(0), "Skyet, men tørt", "Cloudy, but dry"),
        (range(24), "Regn hele dagen", "Rain all day"),
        (range(13, 24), "Regn fra kl. 13", "Rain from 13:00"),
        (range(0, 11), "Regn fram til kl. 11", "Rain until 11:00"),
        (range(12, 15), "Regn mellom kl. 12 og 15", "Rain between 12:00 and 15:00"),
        ((7, 12, 19), "Regn av og til", "Rain now and then"),
    ],
)
def test_the_weather_in_a_sentence(wet, nb, en):
    hours = [Hour(at(DAY, h), "rainy" if h in wet else "cloudy", 4, 1.0 if h in wet else 0.0) for h in range(24)]
    w = Weather("cloudy", 4, at(DAY, 5.5), hours=hours)
    assert words.weather_line(w, DAY, "nb") == nb
    assert words.weather_line(w, DAY, "en") == en
    assert words.weather_line(replace(w, hours=[]), DAY, "en") == "Cloudy"


def test_what_the_banner_says():
    def banner(*special: Special, birthdays=(), lang="nb"):
        return page._banner_words(page.Sheet(Edition(DAY, at(DAY, 5.5), lang, special=list(special),
                                                     birthdays=list(birthdays)), PANELS["trmnl"]))  # fmt: skip

    assert banner() == ("", "")
    assert banner(Special("Emma", "birthday", 8)) == ("Emma fyller 8 år i dag", "Gratulerer med dagen!")
    assert banner(Special("Emmas bursdag", "birthday", 8))[0] == "Emmas bursdag: 8 år"
    assert banner(Special("Julaften", "christmas"), lang="en") == ("Christmas Eve", "Merry Christmas!")
    assert banner(Special("17. mai", "flags"), birthdays=[Birthday("Emma", DAY, 8)]) == (
        "17. mai", "Også i dag: Emma fyller 8 år i dag")  # fmt: skip
    assert banner(birthdays=[Birthday("Emma", DAY, 8), Birthday("Ola", DAY + timedelta(3))])[0].startswith("Emma")


BUSY = [
    "Planleggingsdag på skolen", "Tannlege", "Budsjettgjennomgang første kvartal med økonomiavdelingen", "Lunsj",
    "Foreldresamtale", "Hente pakke", "Pianotime", "Håndballtrening", "Middag hos besteforeldrene", "Ringe banken",
    "Generalforsamling i borettslaget", "Prosjektmøte", "Nattog til Bergen", "Legge ut søppel",
]  # fmt: skip


@pytest.mark.parametrize("lang", ["nb", "en"])
@pytest.mark.parametrize("name", PANELS)
def test_type_is_large_enough_and_nothing_is_missing(name, lang, quick_pictures):
    """Quiet, ordinary and crowded days, on every day of the week, with and without a long banner and a warning."""
    banners = [[], [Special("Ingeborg Margrethe", "birthday", 40)], [Special("Ordførerkonferansen " + LONG, "flags")]]
    for i, many in enumerate((0, 1, 3, 5, 6, 8, 14)):
        day = date(2027, 9, 20) + timedelta(days=i)  # a Monday; Wednesday the 22nd and Saturday the 25th are wide
        plans = [Plan(t, at(day, 7 + k), None, "", "Emma") for k, t in enumerate(BUSY[:many])]
        hours = [Hour(at(day, h), "rainy", -12, 0.4) for h in range(5, 24)]
        weather = Forecast("rainy", -12, at(day, 5.5), high=-9, low=-14, hours=hours, credit=CREDIT[lang])
        weather = None if i % 4 == 3 else weather
        for banner in (banners[i % 3], banners[(i + 1) % 3]):
            born = [Birthday(n, day + timedelta(days=2 + k), 70) for k, n in enumerate(("Solveig", "Trygve"))]
            edition = Edition(day, at(day, 5.5), lang, "Oslo", plans, plans[:2], weather, born, banner, None,
                              ["Skolens kalender svarte ikke."] if i % 2 else [])  # fmt: skip
            made = measured(edition, PANELS[name])
            assert many <= 8 or made.left_out < many - 6


def test_draws_the_moon():
    im = Image.new("RGB", (10, 10))
    assert ImageDraw.Draw(im)
    angle, phase, full = words.moon(date(2026, 12, 24), "nb")
    assert abs(angle - 180) < 10
    assert (phase, full) == ("Fullmåne", "")
    assert words.moon(date(2027, 1, 12), "en")[1] == "Waxing moon"


@pytest.mark.parametrize("name", PANELS)
@pytest.mark.parametrize("special", [True, False])
def test_plans_come_before_the_picture_and_the_hours(name, special, quick_pictures):
    panel = PANELS[name]
    large = panel.width * panel.height > 1_000_000 and panel.inks == Inks.SIX
    titles = ["Budsjettgjennomgang med økonomiavdelingen", "Tannlege", "Foreldremøte på skolen", "Hente kake"]
    hours = [Hour(at(DAY, h), "rainy", 4, 0.4) for h in range(5, 24)]
    many = 14 if large else 8
    plans = [Plan(titles[i % 4], at(DAY, 8 + i), at(DAY, 8.5 + i), "Oslo", "Emma", "red") for i in range(many)]
    edition = Edition(DAY, at(DAY, 5.5), "nb", "Oslo", plans, [], Weather("rainy", 4, DAY_MADE, hours=hours),
                      special=[Special("Emma", "birthday", 8)] if special else [])  # fmt: skip
    made = page.render(edition, panel)
    check(made, edition, panel)
    assert made.left_out == 0
    if large:
        assert made.picture and not any(p.whole.startswith("Budsjett") for p in made.placed)


@pytest.mark.parametrize("name", PANELS)
def test_an_upright_photo_on_a_day_without_plans(name, tmp_path, quick_pictures, monkeypatch):
    monkeypatch.setattr(art, "photo", lambda path, size, *_: Image.new("RGB", size, ink.BLACK))
    Image.new("RGB", (300, 420), "red").save(tmp_path / "a.png")
    photo = Photo(tmp_path / "a.png", "Emma på Hovedøya", LONG)
    edition = some_edition(random.Random(3))
    edition = replace(edition, plans=[], special=[], photo=photo, tomorrow=[Plan(LONG, None, None, LONG)] * 3)
    made = page.render(edition, PANELS[name])
    check(made, edition, PANELS[name])
    assert made.picture
