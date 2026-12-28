"""The types of device, and what each can do. A feature a type cannot do has a reason, which the web UI shows."""

from __future__ import annotations

from enum import StrEnum

from .models import Orientation


class DeviceType(StrEnum):
    EO1 = "eo1"
    LCD = "lcd"
    EINK = "eink"


TITLES = {DeviceType.EO1: "EO1", DeviceType.LCD: "LCD frame", DeviceType.EINK: "E-ink frame"}

# The screen of a type that never says its size; the others are as they last reported.
USUAL_SIZE: dict[DeviceType, tuple[int, int]] = {DeviceType.EO1: (1080, 1920)}

# What GET /api/ui/info says this server can do (docs/web-api.md). Add a name when a feature ships; never rename one.
SERVER_FEATURES = ("sizes", "shape", "title", "morning_page")

# In the order the web UI shows them. "dashboard" is an address; the others are on or off.
FEATURES = (
    "videos",
    "living",
    "special_days",
    "notifications",
    "clock",
    "weather",
    "night",
    "dashboard",
    "morning_page",
)

_STILLS = "E-ink shows still pictures only."
_CHANGES_RARELY = "E-ink changes too slowly for this."
_FOR_INK = "It is printed for e-ink frames, which change once a day."
NOT_CONNECTED = "Connect the Bloomin8 frame first. Then it can have this."
_WEB_PAGE = "This one shows ChairFrame's web page, which has none. A Bloomin8 frame has to be connected first."
_CANNOT: dict[DeviceType, dict[str, str]] = {
    DeviceType.EO1: {
        "clock": "The EO1's player cannot draw over the art.",
        "weather": "The EO1's player cannot draw over the art.",
        "night": "The EO1 has its own night hours, on its frame page.",
        "dashboard": "Needs the ChairFrame app, which is for Android.",
        "morning_page": _FOR_INK,
    },
    DeviceType.LCD: {"morning_page": _FOR_INK},
    DeviceType.EINK: {
        "videos": _STILLS,
        "living": _STILLS,
        "notifications": _CHANGES_RARELY,
        "clock": _CHANGES_RARELY,
        "weather": _CHANGES_RARELY,
        "night": "It uses no light.",
        "dashboard": _CHANGES_RARELY,
    },
}


def unsupported(kind: DeviceType, feature: str) -> str | None:
    """Why no device of this type can do it; None when some can."""
    return _CANNOT[kind].get(feature)


def why_no_page(screen: str) -> str:
    """Why an e-ink device that is no connected Bloomin8, and fetches no pictures, gets no morning page. `screen`: what
    it said about itself, if it ever asked for something."""
    return _WEB_PAGE if screen else NOT_CONNECTED


def why_not(kind: DeviceType, orientation: Orientation, feature: str) -> str | None:
    """Why this type of device cannot do it; None when it can."""
    if feature == "living" and orientation is Orientation.LANDSCAPE and unsupported(kind, feature) is None:
        return "Living photos are made from portrait pictures only."
    return unsupported(kind, feature)
