"""Runs the tests of the pages' own scripts (tests/js/) with Node, where there is one."""

import ast
import contextlib
import itertools
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from chairframe.family import fields
from chairframe.family.store import Store
from chairframe.family.view import View

NODE = shutil.which("node")
JS = Path(__file__).parent / "js"
needs_node = pytest.mark.skipif(NODE is None, reason="needs Node")


def run(name, **env):
    done = subprocess.run(
        [NODE, "--test", "--test-reporter=tap", str(JS / f"{name}.test.js")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=os.environ | env,
    )
    failed = "\n".join(x for x in done.stdout.splitlines() if x.startswith("not ok") or x.lstrip().startswith("+ "))
    assert done.returncode == 0, failed or done.stdout[-2000:] + done.stderr[-2000:]
    return done.stdout


@needs_node
@pytest.mark.parametrize("name", ["notes", "shelves", "clock", "outbox", "limits", "guess", "says"])
def test_js(name):
    run(name)


@needs_node
def test_the_pages_know_the_limits_of_the_server():
    """What an input lets in, the server takes; and one more letter it does not."""
    code = "console.log(JSON.stringify(require(process.argv[1]).all))"
    path = Path(fields.__file__).parent.parent / "static/family/limits.js"
    limits = json.loads(
        subprocess.run([NODE, "-e", code, str(path)], capture_output=True, text=True, check=True).stdout
    )
    for coll, known in limits.items():
        for name, limit in known.items():
            check = fields.FIELDS[coll][name]
            start = "https://a.no/" if name in ("url", "link") else ""

            def of(n, start=start):
                return start + "x" * (n - len(start))

            if isinstance(limit, list):
                most, length = limit
                check([of(length)[len(str(i)) :] + str(i) for i in range(most)])
                bad = [[of(length + 1)], [str(i) for i in range(most + 1)]]
            else:
                check(of(limit))
                bad = [of(limit + 1)]
            for v in bad:
                with pytest.raises(fields.Bad):
                    check(v)


def _said():
    """Every text in the calendar's part of the server, with {} for what is put into it."""
    for path in Path(fields.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node.value
            elif isinstance(node, ast.JoinedStr):
                yield "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)


@needs_node
def test_the_pages_know_the_words_of_the_server():
    """A text that is changed in the server would else be shown in English to a Norwegian home."""
    code = "const s = require(process.argv[1]); console.log(JSON.stringify([s.texts, s.codes].map(Object.keys)))"
    path = Path(fields.__file__).parent.parent / "static/family/says.js"
    done = subprocess.run([NODE, "-e", code, str(path)], capture_output=True, text=True, check=True)
    texts, codes = json.loads(done.stdout)
    said = {x.rstrip(".") for x in _said()}
    assert [x for x in texts if re.sub(r"\{\w\}", "{}", x).rstrip(".") not in said] == []
    assert [x for x in codes if x not in said and not x.startswith("deleted_")] == []


def test_the_pages_know_every_code_an_edit_can_be_refused_with():
    """From the table in docs/family.md, and from the server itself."""
    docs = (Path(__file__).parents[1] / "docs/family.md").read_text()
    table = docs.split("### What an op can be refused for")[1].split("## What the pages read")[0]
    codes = {c for row in re.findall(r"^\| (`.+?) \|", table, re.M) for c in re.findall(r"`(\w+)`", row)} - {"code"}
    page = (Path(fields.__file__).parent.parent / "static/family/trouble.js").read_text()
    known = set(re.findall(r"\be_(\w+): \[", page)) | set(
        re.findall(r'"(\w+)"', re.search(r"ODD = \[(.+?)\]", page)[1])
    )
    assert len(codes) > 30
    assert codes - known == {"damaged"}


# ---- what an edit will look like, against what the server makes of it ----

NOW = datetime(2026, 12, 30, 11, 0, tzinfo=UTC).timestamp()
FROM, TO = date(2026, 12, 28), date(2027, 1, 4)
WEEKLY = "FREQ=WEEKLY;BYDAY="


def _set(coll, key, **s):
    return {"coll": coll, "key": key, "set": {k.rstrip("_"): v for k, v in s.items()}}


def _gone(coll, key, **more):
    return {"coll": coll, "key": key, "delete": True} | more


START = [
    _set("settings", "family", tz="Europe/Oslo"),
    _set("people", "ida", name="Ida", color="#cf3a28", order=0),
    _set("people", "per", name="Per", color="#1d7848", child=True, order=1, birthday="2018-12-31"),
    _set(
        "events",
        "one",
        title="Dentist",
        start="2026-12-29T08:15",
        end="2026-12-29T09:00",
        people=["per"],
        tz="Europe/Oslo",
    ),
    _set(
        "events",
        "foot",
        title="Football",
        start="2026-12-01T17:00",
        end="2026-12-01T18:30",
        rrule=WEEKLY + "TU",
        tz="Europe/Oslo",
    ),
    _set("events", "day", title="Water", start="2026-12-20", end="2026-12-21", all_day=True, rrule="FREQ=DAILY"),
    _set("chores", "cat", title="Cat", person="per", stars=5, order=1, from_="2026-12-01"),
    _set("chores", "bins", title="Bins", turns=["ida", "per"], stars=1, order=2, from_="2026-12-01"),
    _set("done", "cat@2026-12-28", person="per", stars=5),
    _set("rewards", "film", title="Film", cost=5),
    _set("lists", "shop", title="Shop", order=1),
    _set("lists", "todo", title="To do", order=2),
    _set("items", "milk", list="shop", text="Milk", order=1),
    _set("meals", "2026-12-30", title="Soup", notes="", shopping=["Leek"]),
    _set("recipes", "soup", title="Soup", ingredients=["Leek"]),
    _set("messages", "hi", text="Hi", until="2027-01-02"),
]
CASES = {
    "a new event": [
        _set(
            "events", "n", title="A", start="2026-12-31T10:00", end="2026-12-31T11:00", people=["ida"], tz="Europe/Oslo"
        )
    ],
    "every week": [
        _set(
            "events",
            "n",
            title="A",
            start="2026-12-28T10:00",
            end="2026-12-28T11:00",
            rrule=WEEKLY + "MO",
            tz="Europe/Oslo",
        )
    ],
    "every day, all day": [
        _set("events", "n", title="A", start="2026-12-30", end="2026-12-31", all_day=True, rrule="FREQ=DAILY", tz="")
    ],
    "weekdays until": [
        _set(
            "events",
            "n",
            title="A",
            start="2026-12-28T10:00",
            end="2026-12-28T11:00",
            rrule=WEEKLY + "MO,TU,WE,TH,FR;UNTIL=20261231T235959",
            tz="Europe/Oslo",
        )
    ],
    "every second week": [
        _set(
            "events",
            "n",
            title="A",
            start="2026-12-15T10:00",
            end="2026-12-15T11:00",
            rrule="FREQ=WEEKLY;INTERVAL=2;BYDAY=TU",
            tz="Europe/Oslo",
        )
    ],
    "every month and year": [
        _set(
            "events",
            "n",
            title="A",
            start="2026-10-31T10:00",
            end="2026-10-31T11:00",
            rrule="FREQ=MONTHLY;BYMONTHDAY=31",
            tz="Europe/Oslo",
        ),
        _set(
            "events",
            "o",
            title="B",
            start="1980-01-02",
            end="1980-01-03",
            all_day=True,
            rrule="FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=2",
            tz="",
        ),
    ],
    "past midnight into the week": [
        _set("events", "n", title="A", start="2026-12-27T22:00", end="2026-12-28T02:00", tz="Europe/Oslo")
    ],
    "one becomes a series": [_set("events", "one", rrule=WEEKLY + "TU,TH")],
    "a series moved by one of its dates": [
        {**_set("events", "foot", start="2026-12-31T18:00", end="2026-12-31T19:00"), "occurrence": "2026-12-29"}
    ],
    "a name for all dates": [{**_set("events", "day", title="Flowers", people=["ida"]), "occurrence": "2026-12-30"}],
    "one date": [
        _set("overrides", "day@2026-12-30", title="Trees"),
        _set("overrides", "day@2026-12-31", cancelled=True),
    ],
    "one date, back again": [
        _set("overrides", "day@2026-12-31", cancelled=True),
        _set("overrides", "day@2026-12-31", cancelled=False),
    ],
    "this and later": [
        {
            "coll": "events",
            "key": "day",
            "split": "2026-12-31",
            "to": "later",
            "set": {"title": "Trees", "start": "2026-12-31", "end": "2027-01-01"},
        }
    ],
    "this and later, moved": [
        {
            "coll": "events",
            "key": "foot",
            "split": "2026-12-29",
            "to": "later",
            "set": {"start": "2026-12-30T17:00", "end": "2026-12-30T18:30", "rrule": WEEKLY + "WE"},
        }
    ],
    "this and later, gone": [_gone("events", "day", split="2026-12-31")],
    "deleted and put back": [
        _gone("events", "foot"),
        _set("events", "foot", title="Football"),
        _gone("events", "one"),
        _set("events", "one", title="Dentist"),
    ],
    "made, changed, one date off, moved": [
        _set(
            "events",
            "n",
            title="A",
            start="2026-12-28T10:00",
            end="2026-12-28T11:00",
            rrule="FREQ=DAILY",
            tz="Europe/Oslo",
        ),
        _set("overrides", "n@2026-12-30", cancelled=True),
        _set("events", "n", title="B"),
        {**_set("events", "n", start="2026-12-29T12:00", end="2026-12-29T13:30"), "occurrence": "2026-12-29"},
    ],
    "days left": [
        _set("events", "one", countdown=True),
        _set("events", "n", title="A", start="2027-01-02", end="2027-01-03", all_day=True, countdown=True, tz=""),
    ],
    "a chore": [_set("chores", "n", title="Plants", person="ida", days=[0, 2], stars=1, order=9, from_="2026-12-30")],
    "a chore in turn": [
        _set(
            "chores",
            "n",
            title="Plants",
            person="",
            turns=["per", "ida"],
            every=2,
            days=[],
            stars=1,
            order=0,
            from_="2026-12-10",
        )
    ],
    "a chore changed and gone": [_set("chores", "bins", turns=[], person="ida", every=2), _gone("chores", "cat")],
    "ticked and unticked": [
        _set("done", "bins@2026-12-30", person="ida", stars=1),
        _gone("done", "cat@2026-12-28"),
        _set("done", "cat@2026-12-30", person="per", stars=5),
    ],
    "a reward made and taken": [
        _set("rewards", "n", title="Pool", cost=3),
        _set("spent", "s", reward="film", title="Film", cost=5, person="per"),
    ],
    "taken and put back": [_set("spent", "s", reward="film", title="Film", cost=5, person="per"), _gone("spent", "s")],
    "a person": [
        _set("people", "gran", name="Gran", color="#2461c4", child=False, order=2, birthday="1950-01-03"),
        _set("chores", "bins", turns=["gran", "ida"]),
    ],
    "a person gone": [_gone("people", "per")],
    "a birthday taken away": [_set("people", "per", birthday="")],
    "lists": [
        _set("lists", "n", title="Tools", order=0),
        _set("items", "i", list="n", text="Nail", order=1),
        _set("items", "milk", list="todo", done=True),
        _gone("lists", "shop"),
    ],
    "a thing deleted and put back": [_gone("items", "milk"), _set("items", "milk", list="shop", text="Milk")],
    "dinners": [
        _set("meals", "2026-12-31", title="Pizza", notes="", shopping=[]),
        _gone("meals", "2026-12-30"),
        _set("meals", "2027-02-01", title="Far away"),
    ],
    "a message": [_set("messages", "n", text="Yes", person="ida", until="2027-01-04"), _gone("messages", "hi")],
    "a recipe": [_set("recipes", "n", title="Cake", ingredients=["Flour"], servings=4)],
}


def _view(store):
    return View(store, lambda: NOW).read(FROM, TO) | {"from": FROM.isoformat(), "to": TO.isoformat()}


LINKED = [  # as they come from other calendars: rules and time zones the pages do not make
    _set(
        "events",
        "far",
        title="Call",
        start="2026-12-07T14:00",
        end="2026-12-07T15:00",
        rrule=WEEKLY + "MO,TH",
        tz="America/New_York",
    ),
    _set(
        "events", "ten", title="Pills", start="2026-12-27", end="2026-12-28", all_day=True, rrule="FREQ=DAILY;COUNT=5"
    ),
    _set(
        "events",
        "fifth",
        title="Club",
        start="2026-09-30T19:00",
        end="2026-09-30T20:00",
        rrule="FREQ=MONTHLY;BYDAY=5WE",
        tz="Europe/Oslo",
    ),
]


def _edits(cases):
    """What somebody could do on a page that shows these views, without the server (tests/js/guess.random.js)."""
    done = subprocess.run(
        [NODE, str(JS / "guess.random.js")],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(done.stdout)


def _home(path, more=()):
    path.mkdir()  # its copies are beside it
    ticks = itertools.count()
    store = Store(path / "family.sqlite3", durable=False, clock=lambda: NOW + next(ticks) / 1000)
    assert not [a for a in store.apply("start", [*START, *more]) if "error" in a]
    return store


def _after(store, case):
    """With what the server makes of the edits, and of the first half of them."""
    ops, half = case["ops"], len(case["ops"]) // 2
    answers = store.apply("start", ops[:half], tz="Europe/Oslo")
    middle = _view(store)
    answers += store.apply("start", ops[half:], tz="Europe/Oslo")
    # A date that was only guessed at may not be there: then nothing is done, and the page is told.
    assert not [a for a in answers if "error" in a and a["code"] != "no_date"], (case, answers)
    return case | {"half": half, "middle": middle, "after": _view(store)}


def _same(tmp_path, cases):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases))
    said = run("guess", GUESS_CASES=str(path))
    assert said.count("ok ") > len(cases)


@needs_node
def test_a_guess_is_what_the_server_makes_of_it(tmp_path):
    cases = []
    for i, (name, ops) in enumerate(CASES.items()):
        with contextlib.closing(_home(tmp_path / f"{i}")) as store:
            cases.append(_after(store, {"name": name, "before": _view(store), "ops": ops}))
    _same(tmp_path, cases)


@needs_node
@pytest.mark.parametrize(("kind", "homes"), [("events", 100), ("home", 60)])
def test_guesses_after_many_edits(tmp_path, kind, homes):
    """Edits as the pages offer them, one after the other while the server is away; then again on what came of them.
    What the page is not sure of it must say so (`unsure`), and that is not to be much."""
    homes = int(os.environ.get("GUESS_HOMES", homes))
    stores = [_home(tmp_path / f"{i}", LINKED if i % 3 == 0 else ()) for i in range(homes)]
    try:
        cases = []
        for turn in range(2):
            new = [
                {"name": f"{kind} {i}", "kind": kind, "seed": i, "before": _view(stores[i % homes])}
                for i in range(turn * homes, (turn + 1) * homes)
            ]
            for store, case, ops in zip(stores, new, _edits(new), strict=True):
                cases.append(_after(store, case | {"ops": ops}))
    finally:
        for store in stores:
            store.close()
    _same(tmp_path, cases)
