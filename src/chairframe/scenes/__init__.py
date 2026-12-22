"""Scenes: moving pictures the server draws for an occasion (the Advent candles, a birthday cake, ...).

Each scene is one module in this package. Adding a module adds a scene; nothing else needs to change. A module has:

    ID: str                     what occasions name it by ("advent")
    TITLE: str                  for people ("Adventslys")
    VERSION: int                bump when its look changes, so made scenes are made again
    def painter(ctx: Context) -> Callable[[int], np.ndarray]
        A function from a frame number (0 .. N-1) to an upright W×H RGB uint8 picture. Frame N must equal frame 0:
        the frame plays the video in a loop, and the loop must have no seam (common.wave and friends help).
    def inputs(ctx: Context) -> dict
        What of the context changes the picture (the name, the age, ...): scenes are made again when it does.

    make(scene_id, ctx, cache_dir, key, nice, stop) -> Rendition    the video rendition, by render.py's recipe
"""

from __future__ import annotations

import hashlib
import importlib
import json
import pkgutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

from .. import render as r
from ..models import Rendition
from .common import FPS, N


class Stopped(Exception):
    """The server is shutting down."""


@dataclass(frozen=True, slots=True)
class Context:
    """What a scene is drawn for."""

    day: date  # the day it is shown
    name: str  # the occasion's name: "17. mai", "Emma"
    age: int | None = None  # birthdays with a year of birth
    number: int | None = None  # which Advent Sunday (1-4)


@cache
def all_scenes() -> dict[str, ModuleType]:
    found = {}
    for m in pkgutil.iter_modules(__path__):
        if m.name.startswith("_") or m.name == "common":
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        found[mod.ID] = mod
    return dict(sorted(found.items(), key=lambda kv: kv[1].TITLE))


def key(scene_id: str, ctx: Context) -> str:
    """Names the video made of this scene for this context."""
    mod = all_scenes()[scene_id]
    data = json.dumps([scene_id, mod.VERSION, mod.inputs(ctx)], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode()).hexdigest()[:20]


def frames(scene_id: str, ctx: Context, stop: Callable[[], bool] | None = None) -> Iterator[bytes]:
    paint = all_scenes()[scene_id].painter(ctx)
    for i in range(N):
        if stop is not None and stop():
            raise Stopped
        yield paint(i).tobytes()


def make(
    scene_id: str, ctx: Context, cache_dir: Path, key: str, nice: int = 10, stop: Callable[[], bool] | None = None
) -> Rendition:
    return r.render_frames(lambda: frames(scene_id, ctx, stop), FPS, Path(cache_dir), key, nice)


def describe() -> list[dict[str, Any]]:
    return [{"id": i, "title": m.TITLE} for i, m in all_scenes().items()]
