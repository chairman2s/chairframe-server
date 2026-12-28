"""What is fetched from outside the home now and then: the weather and calendars by link (docs/family-more.md).

Rounds(store, *parts)     a thread that calls each part's step() when it is due: at once after an edit in the store
                          that the part asks to hear about (`colls`), else after the seconds step() gave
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
        self._bell, self._stopping = threading.Event(), False
        self._thread: threading.Thread | None = None
        store.listen(self._bell.set)

    def start(self) -> None:
        if not self._thread:
            self._thread = threading.Thread(target=self._loop, name="family-outside", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopping = True
        self._bell.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        due = [0.0] * len(self._parts)
        seen: list[tuple[int, ...] | None] = [None] * len(self._parts)
        while not self._stopping:
            for i, part in enumerate(self._parts):
                stamp = self._store.changed(*part.colls)
                if self._stopping or (time.monotonic() < due[i] and stamp == seen[i]):
                    continue
                seen[i] = stamp
                try:
                    wait = part.step()
                except Exception:
                    if self._stopping:
                        return
                    log.exception("family: %s", type(part).__name__)
                    wait = AFTER_A_FAULT
                due[i] = time.monotonic() + max(1.0, wait)
            self._bell.wait(max(0.0, min(due, default=3600.0) - time.monotonic()))
            self._bell.clear()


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
