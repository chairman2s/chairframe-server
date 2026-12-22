"""The offline copy: which picture renditions the frame keeps for when the server is unreachable.
See docs/adr/0001-server-offline-copy-replaces-github-gallery.md.

Owned by the cycle work. Contract:

    choose(candidates: Iterable[tuple[str, int]], budget_bytes: int) -> list[str]
        candidates: (id, size in bytes) of picture renditions from switched-on albums.
        Returns the ids to offer, whose sizes sum to at most budget_bytes. Pure and STABLE: the choice depends on
        each id alone (rank by a hash of the id), so adding or removing one candidate changes the choice by at
        most that one item plus whatever falls off/fits at the budget edge; the same input always gives the same
        output, in the same order. Greedy in rank order, skipping items that don't fit but continuing with later
        smaller ones.

    Duplicate ids are offered once; if they come with different sizes, the largest is counted (so the result is
    still independent of input order and never exceeds the budget). Candidates with a negative size are ignored.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable


def choose(candidates: Iterable[tuple[str, int]], budget_bytes: int) -> list[str]:
    """Pick the ids to keep offline: greedy in hash-rank order, within ``budget_bytes``."""
    if budget_bytes <= 0:
        return []
    sizes: dict[str, int] = {}
    for item_id, size in candidates:
        if size >= 0:
            sizes[item_id] = max(size, sizes.get(item_id, 0))
    chosen: list[str] = []
    left = budget_bytes
    for item_id in sorted(sizes, key=_rank):
        if sizes[item_id] <= left:
            chosen.append(item_id)
            left -= sizes[item_id]
    return chosen


def _rank(item_id: str) -> tuple[bytes, str]:
    """A stable pseudo-random rank that depends on the id alone (the id itself breaks the unlikely ties)."""
    return hashlib.sha256(item_id.encode()).digest(), item_id
