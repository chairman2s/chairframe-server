"""Runs the tests of the pages' own scripts (tests/js/) with Node, where there is one."""

import ast
import json
import os
import random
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


def _compared(tmp_path, cases):
    out = []
    for i, (name, ops) in enumerate(cases.items()):
        store = Store(tmp_path / f"{i}.sqlite3", durable=False, clock=lambda: NOW)
        try:
            assert not [a for a in store.apply("start", START, tz="Europe/Oslo") if "error" in a]
            before = _view(store)
            answers = store.apply("start", ops, tz="Europe/Oslo")
            assert not [a for a in answers if "error" in a], (name, answers)
            out.append({"name": name, "before": before, "ops": ops, "after": _view(store)})
        finally:
            store.close()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(out))
    said = run("guess", GUESS_CASES=str(path))
    assert said.count("ok ") > len(cases)


@needs_node
def test_a_guess_is_what_the_server_makes_of_it(tmp_path):
    _compared(tmp_path, CASES)


@needs_node
def test_guesses_after_many_edits(tmp_path):
    """Edits as the pages make them, one after the other while the server is away."""
    cases = {}
    for seed in range(40):
        rnd, ops, made = random.Random(seed), [], []
        for n in range(6):
            day = f"2026-12-{rnd.randint(28, 31)}"
            kind = rnd.choice(["event", "event", "chore", "tick", "item", "title", "delete", "back", "meal"])
            if kind == "event":
                made.append(f"n{n}")
                rule = rnd.choice(["", "FREQ=DAILY", "FREQ=DAILY;INTERVAL=3", WEEKLY + "MO,WE,SA"])
                hour = rnd.randint(8, 20)
                if "BYDAY" in rule:
                    day = "2026-12-30"
                ops.append(
                    _set(
                        "events",
                        f"n{n}",
                        title=f"E{n}",
                        start=f"{day}T{hour:02}:00",
                        end=f"{day}T{hour + 1:02}:00",
                        rrule=rule,
                        tz="Europe/Oslo",
                    )
                )
            elif kind == "chore":
                ops.append(
                    _set(
                        "chores",
                        f"c{n}",
                        title="C",
                        person=rnd.choice(["", "ida"]),
                        days=rnd.sample(range(7), 2),
                        stars=1,
                        every=rnd.randint(1, 3),
                        order=n,
                        from_=day,
                    )
                )
            elif kind == "tick":
                ops.append(_set("done", f"bins@{day}", person=rnd.choice(["ida", "per"]), stars=1))
            elif kind == "item":
                ops.append(_set("items", f"i{n}", list=rnd.choice(["shop", "todo"]), text=f"I{n}", order=n + 2))
            elif kind == "meal":
                ops.append(_set("meals", day, title=f"M{n}", notes="", shopping=[]))
            elif made and kind == "title":
                ops.append(_set("events", rnd.choice(made), title=f"T{n}", people=["ida"]))
            elif made and kind == "delete":
                ops.append(_gone("events", made[-1]))
            elif made:
                ops.append(_set("events", made[-1], title=f"T{n}"))
        cases[f"seed {seed}"] = ops
    _compared(tmp_path, cases)
