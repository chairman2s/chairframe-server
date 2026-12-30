"""A list shows an event that we asked to be deleted, in the version it had: `Service.still` is told at once, page by
page, since the next request may fail."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from family_fakes.caldav_fake import FakeDav
from family_fakes.google_fake import FakeGoogle
from family_fakes.outlook_fake import OutlookFake
from test_family_google import link as google_link
from test_family_outlook import link as outlook_link

from chairframe.family.model import Changes, Remote, Series

OSLO = "Europe/Oslo"
N = 12


def one(n: int) -> Series:
    return Series(f"E{n}", "2027-01-05T17:00", "2027-01-05T18:00", tz=OSLO)


def heard(service: Any, doubted: dict[str, Remote], token: str | None, asked: Callable[[], int]) -> dict[str, int]:
    """id → how many requests there had been when we were told."""
    told: dict[str, int] = {}
    service.doubted, service.still = doubted, lambda i: told.setdefault(i, asked())
    start = asked()
    changes = service.changes(token)
    assert isinstance(changes, Changes)
    return {i: n - start for i, n in told.items()}


def make(service: Any) -> tuple[str | None, dict[str, Remote]]:
    token = service.changes(None).token
    made = [service.create(f"e{n}", one(n)) for n in range(N)]
    return token, {r.remote_id: r for r in made}


def outlook() -> tuple[Any, Callable[[], int], Callable[[str], Any]]:
    fake = OutlookFake()
    fake.page = 5
    n = [0]
    service = outlook_link(fake)
    count(service, n)
    return service, lambda: n[0], lambda i: fake.person_edits(i, subject="New")


def google() -> tuple[Any, Callable[[], int], Callable[[str], Any]]:
    fake = FakeGoogle(page=5)
    n = [0]
    service = google_link(fake)
    count(service, n)
    return service, lambda: n[0], lambda i: fake.person.edit(i, summary="New")


def count(service: Any, n: list[int]) -> None:
    send = service._client.send

    def counted(request: httpx.Request, **more: Any) -> httpx.Response:
        n[0] += 1
        return send(request, **more)

    service._client.send = counted


def apple(**kind: Any) -> tuple[Any, Callable[[], int], Callable[[str], Any]]:
    dav = FakeDav(page=5, **kind)

    def edit(i: str) -> None:
        dav.put(dav.events()[i][1].replace("SUMMARY:E", "SUMMARY:New"), i)

    return dav.service(), lambda: len(dav.requests), edit


KINDS = {
    "outlook": outlook,
    "google": google,
    "apple": apple,
    "no sync token": lambda: apple(icloud=False, sync=False),
    "no ctag": lambda: apple(icloud=False, sync=False, ctag=False),
}


@pytest.mark.parametrize("kind", KINDS)
def test_told_of_what_is_there_as_it_was(kind: str) -> None:
    service, asked, edit = KINDS[kind]()
    token, made = make(service)
    first, *_, last = made
    edit(last)
    told = heard(service, made, token, asked)
    assert set(told) == set(made) - {last}  # that one has another version
    if kind in ("google", "apple"):  # their lists come in pages: not all is told after the last
        assert len(set(told.values())) > 1
    assert first in told
    if kind == "outlook":  # its change list comes before the list of all
        assert min(told.values()) == 1


@pytest.mark.parametrize("kind", ["outlook", "no sync token"])
def test_told_when_nothing_has_changed(kind: str) -> None:
    service, asked, _ = KINDS[kind]()
    _, made = make(service)
    token = service.changes(None).token
    told = heard(service, made, token, asked)
    assert set(told) == set(made)
    assert kind != "outlook" or len(set(told.values())) > 1


@pytest.mark.parametrize("kind", KINDS)
def test_told_of_each_event_that_was_read(kind: str) -> None:
    service, _, _ = KINDS[kind]()
    token, made = make(service)
    told: list[tuple[str, str]] = []
    service.seen = lambda remote: told.append((remote.remote_id, remote.etag))
    changes = service.changes(token)
    assert told == [(r.remote_id, r.etag) for r in changes.items]
    assert {i for i, _ in told} == set(made)
