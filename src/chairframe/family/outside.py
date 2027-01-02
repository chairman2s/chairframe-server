"""What is fetched from outside the home now and then: the weather and calendars by link (docs/family-more.md).

Rounds(store, *parts)     a thread for each part, that calls its step() when it is due: at once after an edit in the
                          store that the part asks to hear about (`colls`), else after the seconds step() gave
keep(path, data), kept(path)      a small file of one's own, whole or not there
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Protocol

from .store import Store

log = logging.getLogger(__name__)

AFTER_A_FAULT = 600.0


class Part(Protocol):
    colls: tuple[str, ...]

    def step(self) -> float:
        """Does what is due, and says in how many seconds something will be."""
        ...


class Rounds:
    def __init__(self, store: Store, *parts: Part) -> None:
        self._store, self._parts = store, parts
        self._bells, self._stopping = [threading.Event() for _ in parts], False
        self._threads: list[threading.Thread] = []
        store.listen(self._ring)

    def start(self) -> None:
        if not self._threads:
            for part, bell in zip(self._parts, self._bells, strict=True):
                args, name = (part, bell), f"family-{type(part).__name__.lower()}"
                self._threads.append(threading.Thread(target=self._loop, args=args, name=name, daemon=True))
                self._threads[-1].start()

    def stop(self) -> None:
        self._stopping = True
        self._ring()
        until = time.monotonic() + 5
        for thread in self._threads:
            thread.join(max(0.0, until - time.monotonic()))

    def _ring(self) -> None:
        for bell in self._bells:
            bell.set()

    def _loop(self, part: Part, bell: threading.Event) -> None:
        due, seen = 0.0, None
        while not self._stopping:
            stamp = self._store.changed(*part.colls)
            if time.monotonic() >= due or stamp != seen:
                seen = stamp
                try:
                    wait = part.step()
                except Exception:
                    if self._stopping:
                        return
                    log.exception("family: %s", type(part).__name__)
                    wait = AFTER_A_FAULT
                due = time.monotonic() + max(1.0, wait)
            bell.wait(max(0.0, due - time.monotonic()))
            bell.clear()


def keep(path: Path, data: Any) -> None:
    """Only for the server's own eyes: a calendar by link is as private as the others."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".tmp")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    part.replace(path)


def kept(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
