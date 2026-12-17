"""The types of device, and what each can do. A feature a type cannot do has a reason, which the web UI shows."""

from __future__ import annotations

from enum import StrEnum

from .models import Orientation


class DeviceType(StrEnum):
    EO1 = "eo1"
    LCD = "lcd"
    EINK = "eink"


TITLES = {DeviceType.EO1: "EO1", DeviceType.LCD: "LCD frame", DeviceType.EINK: "E-ink frame"}

# In the order the web UI shows them. "dashboard" is an address; the others are on or off.
FEATURES = ("videos", "living", "special_days", "notifications", "clock", "weather", "night", "dashboard")

_STILLS = "E-ink shows still pictures only."
_CHANGES_RARELY = "E-ink changes too slowly for this."
_CANNOT: dict[DeviceType, dict[str, str]] = {
    DeviceType.EO1: {
        "clock": "The EO1's player cannot draw over the art.",
        "weather": "The EO1's player cannot draw over the art.",
        "night": "The EO1 has its own night hours, on its frame page.",
        "dashboard": "Needs the ChairFrame app, which is for Android.",
    },
    DeviceType.LCD: {"notifications": "Only on the EO1 for now."},
    DeviceType.EINK: {
        "videos": _STILLS,
        "living": _STILLS,
        "notifications": "Only on the EO1 for now.",
        "clock": _CHANGES_RARELY,
        "weather": _CHANGES_RARELY,
        "night": "It uses no light.",
        "dashboard": _CHANGES_RARELY,
    },
}


def why_not(kind: DeviceType, orientation: Orientation, feature: str) -> str | None:
    """Why this type of device cannot do it; None when it can."""
    if feature == "living" and orientation is Orientation.LANDSCAPE and "living" not in _CANNOT[kind]:
        return "Living photos are made from portrait pictures only."
    return _CANNOT[kind].get(feature)
