"""How each type of device shows a notification (notify.py has the queue, which is the same for all).

Every type in DeviceType either has a notifier in NOTIFIERS, or a reason in features.py why it shows none, which is what
POST /api/notify answers with. The server does not start with a type that has neither, or both.

A new type that can show them: write a Notifier and add it to NOTIFIERS.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from . import notecard
from .features import DeviceType, unsupported
from .models import Orientation
from .notify import Note
from .render import LANDSCAPE_PICTURE, H, W

QUICK = 1.0  # seconds: a message comes in quickly, however slowly the art changes


class Notifier(ABC):
    by_page: bool
    """Whether the player page (docs/play.md) shows them. If not, a page only looks on: it must not start one."""

    @abstractmethod
    def state(self, state: dict[str, Any], note: Note, left_ms: int, url: str) -> dict[str, Any]:
        """What the frame is told while the notification shows, from what it would be told without it. `url` is
        where picture() can be fetched."""

    @abstractmethod
    def picture(self, note: Note, art: Path | None, orientation: Orientation) -> bytes:
        """The JPEG behind `url`. `art`: the picture on screen now."""

    @staticmethod
    def _instead(state: dict[str, Any], note: Note, url: str) -> dict[str, Any]:
        """The notification's picture in the art's place; the art is fetched ahead for the way back."""
        new = {k: v for k, v in state.items() if k != "next"}
        if state["item"]:
            new["next"] = state["item"]
        new["item"] = {"id": f"note-{note.look}", "type": "image", "url": url}
        new["transition"] = min(state["transition"], QUICK)
        return new


class Card(Notifier):
    """The EO1: its player can only show pictures, so the server draws the text into one, over a still of the art."""

    by_page = False

    def state(self, state: dict[str, Any], note: Note, left_ms: int, url: str) -> dict[str, Any]:
        return self._instead(state, note, url) | {"remaining_ms": left_ms}

    def picture(self, note: Note, art: Path | None, orientation: Orientation) -> bytes:
        return notecard.card(art, note.title, note.message, note.picture)


class Page(Notifier):
    """The player page: it draws the text over the art, which plays on. A picture takes the art's place."""

    by_page = True

    def state(self, state: dict[str, Any], note: Note, left_ms: int, url: str) -> dict[str, Any]:
        new = self._instead(state, note, url) if note.picture is not None else dict(state)
        new["remaining_ms"] = left_ms
        new["notification"] = {"id": note.look, "title": note.title, "message": note.message, "left_ms": left_ms}
        return new

    def picture(self, note: Note, art: Path | None, orientation: Orientation) -> bytes:
        size = LANDSCAPE_PICTURE if orientation is Orientation.LANDSCAPE else (W, H)
        return notecard.fitted(note.picture or b"", size)


NOTIFIERS: dict[DeviceType, Notifier] = {DeviceType.EO1: Card(), DeviceType.LCD: Page()}

for _type in DeviceType:
    if (_type in NOTIFIERS) == (unsupported(_type, "notifications") is not None):
        raise TypeError(f"{_type}: a notifier in NOTIFIERS, or a reason in features.py why it has none")
