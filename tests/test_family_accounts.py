"""Linking calendars over HTTP (family/accounts_api.py)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from family_fakes.caldav_fake import PASSWORD, USER, FakeDav
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from chairframe.family import accounts_api, google, outlook
from chairframe.family.store import Store
from chairframe.family.sync import Syncer

A = "/api/family/accounts"


class Setup:
    def __init__(self, path: Path) -> None:
        self.path, self.dav = path, FakeDav()
        self.store = Store(path / "family.sqlite3", durable=False)
        self.syncer = Syncer(self.store, path)
        self.logins = accounts_api.Logins(
            path,
            google.GoogleLogin("id", "secret", client=httpx.Client(transport=httpx.MockTransport(self.google))),
            "ms-id",
            transport=self.dav.transport,
        )

        def guard(request: Request) -> None:
            if request.headers.get("X-Out"):
                raise HTTPException(401)

        app = FastAPI()
        app.include_router(accounts_api.router(self.syncer, guard, self.logins))
        self.http = TestClient(app, follow_redirects=False)

    def google(self, r: httpx.Request) -> httpx.Response:
        scope = f"{google.EVENTS_SCOPE} {google.LIST_SCOPE}"
        tokens = {"access_token": "at", "refresh_token": "g-secret", "expires_in": 3600, "scope": scope}
        return httpx.Response(200, json=tokens)

    def post(self, path: str, status: int = 200, **body: object) -> dict:
        r = self.http.post(A + path, json=body)
        assert r.status_code == status, r.text
        return r.json()


@pytest.fixture
def s(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


def test_apple_from_password_to_synced(s: Setup, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    s.store.apply("wall", [{"coll": "events", "key": "e1", "set": {"title": "Football", "start": "2027-01-05T17:00"}}])
    got = s.post("/apple", user=USER, password=PASSWORD)
    assert [c["name"] for c in got["calendars"]] == ["Family"]
    account = s.post("/link", login=got["login"], calendar=got["calendars"][0]["id"], person="p1", mirror=True)
    assert (account["service"], account["name"], account["person"], account["state"]) == (
        "apple",
        "Family",
        "p1",
        "new",
    )
    assert s.syncer.step(account["key"]).state == "ok"
    assert [x.title for x in s.dav.series().values()] == ["Football"]
    r = s.http.get(A)
    assert r.json()["accounts"][0]["state"] == "ok" and r.json()["services"]["google"] == {"ready": True, "paste": True}

    file = s.path / accounts_api.FILE
    assert file.stat().st_mode & 0o777 == 0o600 and PASSWORD in file.read_text()
    assert PASSWORD not in r.text + json.dumps(got) + json.dumps(account) + caplog.text
    assert PASSWORD.encode() not in (s.path / "family.sqlite3").read_bytes()
    again = accounts_api.Logins(s.path, transport=s.dav.transport)  # after a restart
    assert again.calendars(got["login"])

    s.post(f"/{account['key']}/sync-now")
    s.post(f"/{account['key']}/check", 409, answer="accept")
    assert s.http.delete(f"{A}/{account['key']}").status_code == 200
    assert PASSWORD not in file.read_text() and len(s.dav.events()) == 1
    assert s.http.delete(f"{A}/{account['key']}").status_code == 404


def test_a_calendar_of_our_own(s: Setup) -> None:
    s.dav.names["/1234/calendars/family/"] = "Home"
    login = s.post("/apple", user=USER, password=PASSWORD)["login"]
    assert s.post("/link", login=login)["name"] == "Family"
    assert sorted(s.dav.names.values()) == ["Family", "Home"]
    s.post("/link", login=login)  # again: the same one
    assert len(s.dav.names) == 2 and len(s.syncer.accounts()) == 1


def test_what_does_not_work_says_so_and_keeps_nothing(s: Setup) -> None:
    out = s.post("/apple", 422, user=USER, password="wrong-password")
    assert "password" in out["detail"] and "wrong-password" not in out["detail"]
    assert not (s.path / accounts_api.FILE).exists()
    s.post("/apple", 422, user=USER)
    r = s.http.post(A + "/apple", content=b'{"password": "hunter2"')
    assert r.status_code == 422 and "hunter2" not in r.text
    s.post("/caldav", 422, url="http://calendar.example.com/", user="a", password="b")
    s.dav.fault = lambda m, p: "before"
    s.post("/apple", 503, user=USER, password=PASSWORD)
    s.dav.fault = lambda m, p: None
    login = s.post("/apple", user=USER, password=PASSWORD)["login"]
    s.post("/link", 422, login=login, calendar="https://evil.example.com/")
    s.post("/link", 422, login="apple:nobody", calendar="")
    s.dav.read_only.add("/1234/calendars/family/")
    calendar = s.post("/calendars", login=login)["calendars"][0]
    s.post("/link", 422, login=login, calendar=calendar["id"])
    s.post("/link", login=login, calendar=calendar["id"], mirror=False)


def test_a_new_password_wakes_its_calendars(s: Setup) -> None:
    login = s.post("/apple", user=USER, password=PASSWORD)["login"]
    key = s.post("/link", login=login)["key"]
    s.dav.password = "new-password"
    assert s.syncer.step(key).state == "login"
    assert s.post("/apple", user=USER, password="new-password")["login"] == login
    assert s.syncer.step(key).state == "ok"


def test_nobody_without_a_key_to_the_door(s: Setup) -> None:
    out = {"X-Out": "1"}
    for method, path in (("GET", ""), ("POST", "/apple"), ("POST", "/link"), ("DELETE", "/a1"), ("POST", "/a1/check")):
        assert s.http.request(method, A + path, headers=out).status_code == 401
    assert s.http.get(google.RETURN_PATH, headers=out).status_code == 401


@pytest.mark.parametrize("way", ["pasted", "relay"])
def test_google(s: Setup, monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    found = [{"id": USER, "name": "Ida", "primary": True, "writable": True, "color": "", "tz": ""}]
    monkeypatch.setattr(google, "calendars", lambda tokens: tokens.access() and found)
    started = s.post("/google/start", address="http://192.168.1.10:8090")
    state = parse_qs(urlsplit(started["url"]).query)["state"][0]
    if way == "pasted":
        login = s.post("/google/finish", url=f"http://127.0.0.1:8976/?state={state}&code=c")["login"]
    else:
        r = s.http.get(google.RETURN_PATH, params={"state": state, "code": "c"})
        assert r.status_code == 303
        login = r.headers["Location"].removeprefix("/family#login=").replace("%3A", ":")
    account = s.post("/link", login=login, calendar=USER)
    assert account["service"] == "google" and "g-secret" not in json.dumps(account)
    assert list(json.loads((s.path / accounts_api.FILE).read_text())) == [login]
    r = s.http.get(google.RETURN_PATH, params={"state": state, "code": "c"})  # it works once
    assert r.headers["Location"].startswith("/family#login-failed=")


def test_outlook(s: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    started = {"url": "https://microsoft.com/link", "code": "ABC", "device_code": "d-secret"}
    monkeypatch.setattr(outlook, "login_start", lambda c: {**started, "interval": 5.0, "expires_at": 9e9})
    answers = [None, {"access_token": "at", "refresh_token": "m-secret", "previous": "", "expires_at": 9e9}]
    monkeypatch.setattr(outlook, "login_poll", lambda c, st: answers.pop(0))
    found = [{"id": "c2", "name": "Work", "main": False, "writable": True}, {"id": "c1", "name": "Mine", "main": True}]
    found[1]["writable"] = True
    monkeypatch.setattr(outlook, "calendars", lambda tokens: found)
    begun = s.post("/outlook/start")
    assert begun["code"] == "ABC" and "d-secret" not in json.dumps(begun)
    assert s.post("/outlook/poll", id=begun["id"]) == {"wait": 5.0}
    done = s.post("/outlook/poll", id=begun["id"])
    assert [c["name"] for c in done["calendars"]] == ["Mine", "Work"]
    assert s.post("/link", login=done["login"], calendar="c1")["service"] == "outlook"
    s.post("/outlook/poll", 422, id=begun["id"])
