"""What was read before somebody did something here says nothing about what a person did after it.

A round first reads the list of a calendar, and then works through it, with more requests. Meanwhile people go on. Each
test makes an event here that arrives there while we never hear of it, and does something here before, during and after
each request of the round that finds it."""

import sys
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress
from test_family_stress import say, sync

SERVICES = ["google", "outlook", "apple"]
START = {"start": "2027-05-30T18:00", "end": "2027-05-30T18:30", "tz": "Europe/Oslo", "all_day": False}


class Round:
    def __init__(self, path: Path, service: str) -> None:
        self.h = h = stress.House(path, 1, stress.Options({"filters_uid": "1", "rewrites": "reported"}))
        h.trouble, h.quiet = 0.0, True
        self.service, self.n = service, 0
        for n in range(2, 5):  # neighbours, so that there is more to go through than this one
            self.say(f"wall.{n}", set={"title": f"#{n} Old", **START})
        h.settle()

    def say(self, key: str, **op: Any) -> None:
        self.n += 1
        whole = {"id": str(self.n), "coll": "events", "key": key, "base": self.h.store.rev, **op}
        (answer,) = self.h.store.apply("wall", [whole], tz="Europe/Oslo")
        assert "error" not in answer, answer

    def step(self, at: int = -1, act: Callable[[], None] = lambda: None, then: str = "") -> bool:
        """One round, with this done just before its request `at`, or when its list has been read (0). `then`: what
        happens to the writes that follow. Whether it came to that."""
        n, done = 0, False

        def now() -> None:
            nonlocal done
            done = True
            act()

        def plan(request: httpx.Request) -> str:
            nonlocal n
            n += 1
            if n == at:
                now()
            return then if done and request.method not in ("GET", "REPORT", "PROPFIND") else ""

        if at == 0:
            self.when_the_list_is_read(now)
        self.h.ways[self.service].plan = plan
        self.h.safely(self.h.step, self.service)
        self.h.ways[self.service].plan = None
        self.h.now += 70
        return done

    @property
    def account(self) -> str:
        return self.h.accounts[self.service]

    def when_the_list_is_read(self, act: Callable[[], None]) -> None:
        """Once, before anything is done with it."""
        syncer = self.h.sync
        service = syncer._service(syncer.account(self.account))
        changes = service.changes

        def once(token: str | None) -> Any:
            out = changes(token)
            service.changes = changes  # type: ignore[method-assign]
            act()
            return out

        service.changes = once  # type: ignore[method-assign]

    def unheard(self) -> None:
        """Made here and there, and we were cut off before the answer."""
        self.say("wall.1", set={"title": "#1 Dinner", **START})
        self.h.now += 60
        self.h.ways[self.service].plan = lambda request: "crash after" if request.method in ("POST", "PUT") else ""
        self.h.safely(self.h.step, self.service)
        self.h.now += 70
        assert self.there() == ["#1 Dinner"]

    def there(self) -> list[str]:
        return [e.title for e in self.h.people[self.service].all().values() if e.title.startswith("#1 ")]

    def everywhere(self) -> list[list[str]]:
        self.h.settle()
        with self.h.sync._tx() as db:  # nothing is left to wait for
            assert db.execute("SELECT * FROM sync_sights").fetchall() == []
        here = [stress.read_hub(self.h.store, k).title for k in self.h.store.all("events")]
        there = [[e.title for e in p.all().values()] for p in self.h.people.values()]
        return [[t for t in x if t.startswith("#1 ")] for x in (here, *there)]


@pytest.fixture
def rounds(tmp_path: Path) -> Iterator[Callable[[str], Round]]:
    made: list[Round] = []

    def make(service: str) -> Round:
        path = tmp_path / str(len(made))
        path.mkdir()
        made.append(Round(path, service))
        return made[-1]

    yield make
    for r in made:
        r.h.store.close()


def before_each_request(rounds: Any, service: str, act: Callable[[Round], None], then: str = "") -> Iterator[Round]:
    """The round once with this done when the list has been read, and once for each of its requests, with this done just
    before it. `then`: what happens to the writes that follow."""
    for at in range(30):
        r = rounds(service)
        r.unheard()
        if not r.step(at, partial(act, r), then):
            assert at > 1
            return
        yield r
    raise AssertionError("no end")


@pytest.mark.parametrize("service", SERVICES)
def test_deleted_here(rounds: Any, service: str) -> None:
    for r in before_each_request(rounds, service, lambda r: r.say("wall.1", delete=True)):
        assert r.everywhere() == [[], [], [], []]
        with r.h.sync._tx() as db:  # and the create is known to have arrived, so that no other is taken for it
            marks = db.execute(
                "SELECT known FROM sync_creates WHERE key='wall.1' AND account=?", (r.account,)
            ).fetchall()
        assert marks == ([] if service == "google" else [(1,)])


@pytest.mark.parametrize("service", SERVICES)
def test_deleted_here_and_the_rest_of_the_round_fails(rounds: Any, service: str) -> None:
    """The next round reads the same version again. That is no news: it was there before the delete."""
    for r in before_each_request(rounds, service, lambda r: r.say("wall.1", delete=True), "crash"):
        assert r.everywhere() == [[], [], [], []]


@pytest.mark.parametrize("service", SERVICES)
def test_edited_here(rounds: Any, service: str) -> None:
    for r in before_each_request(rounds, service, lambda r: r.say("wall.1", set={"title": "#1 Supper"})):
        assert r.everywhere() == [["#1 Supper"]] * 4


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("then", ["", "crash"])
def test_put_back_there_after_that(rounds: Any, service: str, then: str) -> None:
    """By a person, after our delete has arrived or before it could. The next reading has it."""
    for r in before_each_request(rounds, service, lambda r: r.say("wall.1", delete=True), then):
        if not then:
            assert r.everywhere() == [[], [], [], []]
        person = r.h.people[service]
        for e in list(person.all().values()):
            if e.title.startswith("#1 "):
                person.remove(e)
                person.restore(*person.trash.pop())
        if not then:
            continue
        assert r.there() == ["#1 Dinner"]
        assert r.everywhere() == [["#1 Dinner"]] * 4


@pytest.mark.parametrize("service", SERVICES)
def test_put_back_here_after_that(rounds: Any, service: str) -> None:
    for r in before_each_request(rounds, service, lambda r: r.say("wall.1", delete=True)):
        r.say("wall.1", set={"title": "#1 Dinner", **START})
        assert r.everywhere() == [["#1 Dinner"]] * 4


@pytest.mark.parametrize("service", SERVICES)
def test_deleted_there_and_put_back_here(rounds: Any, service: str) -> None:
    """The list says that it is gone. Who puts it back here after that was read, wants it."""

    def undo(r: Round) -> None:
        r.say("wall.1", delete=True)
        r.say("wall.1", set={"title": "#1 Dinner", **START})

    for at in (0, *range(2, 30)):
        r = rounds(service)
        r.say("wall.1", set={"title": "#1 Dinner", **START})
        r.h.settle()
        person = r.h.people[service]
        (e,) = [e for e in person.all().values() if e.title == "#1 Dinner"]
        person.remove(e)
        if not r.step(at, partial(undo, r)):
            return
        assert r.everywhere() == [["#1 Dinner"]] * 4
    raise AssertionError("no end")


def saved_again(h: stress.House, service: str) -> None:
    """By a person, with nothing changed in it. The event has another version after that."""
    person = h.people[service]
    ((i, e),) = [(i, e) for i, e in person.all().items() if e.mark == "#1"]
    version = h.ways[service].version(i)
    if service == "google":
        h.google.person.edit(i, summary=e.title)
    elif service == "outlook":
        h.outlook.person_edits(i, subject=e.title)
    else:
        person.put(i, person.uid(i), e)
    assert h.ways[service].version(i) != version


@pytest.mark.parametrize("told", [False, True])
@pytest.mark.parametrize("service", SERVICES)
def test_saved_again_there_after_a_delete_that_did_not_arrive(tmp_path: Path, service: str, told: bool) -> None:
    """The rounds in between fail at each of their requests, so that what the list says is all that was learned.
    `told`: we have changed the event since the last list, and the next one has it."""
    stayed = []
    for at in range(1, 30):
        path = tmp_path / str(at)
        path.mkdir()
        h = stress.House(path, 1, stress.Options({"filters_uid": "1", "rewrites": "reported"}))
        h.trouble, h.quiet = 0.0, True
        for n in range(1, 40):  # Outlook's list has several pages
            say(h, f"a{n}", f"wall.{n}", set={"title": f"#{n} Dinner", **START})
        h.settle()
        h.check()
        if told:
            say(h, "b", "wall.1", set={"title": "#1 Supper"})
            h.safely(h.step, service)
        say(h, "c", "wall.1", delete=True)
        sync(h, service, "write crash")
        h.now += 1000  # it could arrive late until then
        n = 0

        def plan(request: httpx.Request, at: int = at) -> str:
            nonlocal n
            n += 1
            return "before" if n >= at else ""

        h.ways[service].plan = plan
        h.safely(h.step, service)
        h.ways[service].plan = None
        done = n < at
        if not done and any(e.mark == "#1" for e in h.people[service].all().values()):  # the next delete may be done
            saved_again(h, service)
        h.now += 70
        h.settle()
        stayed.append("#1" in h.here())
        h.check()  # stays only if we could not know
        h.store.close()
        if done:
            break
    else:
        raise AssertionError("no end")
    assert stayed[0] and not stayed[-1]
    if service == "outlook" or (told and service == "apple"):  # the list had it, and more was read after that
        assert not all(stayed[1:-1])
