"""Answers a frame that looks for its server at its first start (android/, Finder.java): it asks everyone on the network
"ChairFrame?" over UDP, and hears "ChairFrame 8090", the port of the web server.

In Docker's own network the question never gets here; the app then knocks on every address nearby instead. With
`network_mode: host` it does.
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import socket
import threading

log = logging.getLogger(__name__)

PORT = 8090  # UDP; always this one, since a frame that asks knows nothing yet
QUESTION = b"ChairFrame?"


def answer(question: bytes, sender: str, port: int) -> bytes | None:
    """None: not for us. Only the home network gets an answer, and it is about as long as the question."""
    if question.strip() != QUESTION or not ipaddress.ip_address(sender).is_private:
        return None
    return b"ChairFrame %d" % port


class Responder:
    def __init__(self, port: int, *, listen: tuple[str, int] = ("0.0.0.0", PORT)) -> None:
        self._port, self._listen = port, listen
        self._socket: socket.socket | None = None

    def start(self) -> None:
        """The server works without it, so a port that is taken is no error."""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(self._listen)
        except OSError as e:
            s.close()
            log.info("frames will not find this server by asking: %s", e)
            return
        self._socket = s
        threading.Thread(target=self._run, args=(s,), name="discovery", daemon=True).start()

    @property
    def address(self) -> tuple[str, int] | None:
        return self._socket.getsockname() if self._socket else None

    def stop(self) -> None:
        s, self._socket = self._socket, None
        if s is not None:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)  # wakes the thread
            s.close()

    def _run(self, s: socket.socket) -> None:
        while self._socket is s:
            try:
                question, sender = s.recvfrom(64)
                if self._socket is s and (found := answer(question, sender[0], self._port)):
                    s.sendto(found, sender)
            except OSError as e:
                if self._socket is not s:
                    return
                log.debug("discovery: %s", e)  # someone who left before the answer
