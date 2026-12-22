"""Asking the frame's own agent (eo1bian's agent.py, port 2324) to do something. Needs its access code
(FRAME_TOKEN); without one, nothing is sent and the frame finds out at its next poll."""

from __future__ import annotations

import logging
import threading
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

PORT = 2324
TIMEOUT = 4.0


def send(address: str, token: str, cmd: str, **params: str) -> bool:
    """Runs one agent command; True when it answered 200. Never raises."""
    host = f"[{address}]" if ":" in address else address
    query = urllib.parse.urlencode({"cmd": cmd, "token": token, **params})
    try:
        with urllib.request.urlopen(f"http://{host}:{PORT}/?{query}", timeout=TIMEOUT) as r:
            return r.status == 200
    except Exception as e:  # the frame is away or asleep on Wi-Fi: it polls by itself anyway
        log.info("frame agent %s: %s", cmd, e.__class__.__name__)
        return False


def send_later(address: str, token: str, cmd: str, **params: str) -> None:
    """send() in the background: a request handler must not wait for the frame."""
    threading.Thread(target=send, args=(address, token, cmd), kwargs=params, daemon=True).start()
