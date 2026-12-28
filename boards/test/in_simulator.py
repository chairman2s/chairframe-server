"""A board's finished firmware through its whole life in TRMNL's simulator, against the stand-in server.

It covers the Seeed boards, which are the ones the simulator knows. First build the simulator and the firmware:

    git clone --branch v0.9.1 https://github.com/usetrmnl/trmnl-sim && cd trmnl-sim
    git apply .../boards/test/trmnl-sim-0.9.1.patch && cargo build --release
    esphome compile boards/reterminal-e1002.yaml
    uv run boards/test/in_simulator.py --sim .../trmnl-sim --rom .../esp32s3_rev0_rom.elf --build <build folder>

The patch lets the simulator run ESPHome's firmware: transfers to the panel by DMA, and the firmware's own functions
before those in the chip. The ROM file comes with ESPHome's ESP-IDF, under tools/esp-rom-elfs.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import stand_in_server as stand
from PIL import Image

# The simulator's name for the board, its panel, and whether the simulator has the button on the same pin
BOARDS = {
    "reterminal-e1002": ("seeed_reTerminal_E1002", (800, 480), True),
    "reterminal-e1004": ("seeed_reTerminal_E1004", (1200, 1600), False),
}
CONTROL, SERVER, PORTAL = 17878, 18090, 18080
TOLD = 86123
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # everything is on this computer


def fetch(port: int, path: str, body: dict | None = None, post: bool = False) -> bytes:
    data = json.dumps(body).encode() if body is not None else b"" if post else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
    with opener.open(request, timeout=400) as answer:
        return answer.read()


class Run:
    def __init__(self, size: tuple[int, int], button: bool, asked: Path) -> None:
        self.size, self.has_button, self.asked = size, button, asked
        self.wrong = 0

    def check(self, what: str, ok: object, seen: object = "") -> None:
        self.wrong += not ok
        print("ok   " if ok else "WRONG", what, "" if ok else seen, flush=True)

    def sim(self, path: str, body: dict | None = None) -> dict:
        return json.loads(fetch(CONTROL, path, body) or b"{}")

    def act(self, **what: object) -> None:
        fetch(SERVER, "/act?" + urllib.parse.urlencode(what), post=True)

    def asks(self) -> list[dict]:
        return [json.loads(line) for line in self.asked.read_text().splitlines() if line.startswith("{")]

    def shows(self, page: int) -> bool:
        """Whether every pixel of the panel is that of the page."""
        want = np.asarray(Image.open(io.BytesIO(stand.picture(self.size, page))).convert("RGB"))
        got = np.asarray(Image.open(io.BytesIO(fetch(CONTROL, "/screenshot"))).convert("RGB"))
        return got.shape == want.shape and bool((got == want).all())

    def asleep(self) -> float:
        """Waits until the board sleeps. Returns for how long it will."""
        self.sim("/wait", {"state": "deep_sleep", "timeout_s": 390})
        status = self.sim("/status")
        return (status["wake_at_s"] or 0) - status["sim_time_s"]

    def wake(self, button: bool = False) -> tuple[float, list[dict]]:
        """One wake: how long the board sleeps after it, and what it asked."""
        before, boots = len(self.asks()), self.sim("/status")["boot_count"]
        self.sim("/press", {"ms": 300}) if button else self.sim("/wake", {})
        self.sim("/wait", {"min_boots": boots + 1, "timeout_s": 60})
        return self.asleep(), self.asks()[before:]

    def life(self) -> None:
        w, h = self.size
        self.sim("/wait", {"portal": True, "timeout_s": 120})
        self.sim("/wait", {"min_refreshes": 1, "display_idle": True, "timeout_s": 200})
        self.check("the hotspot has its page", len(fetch(PORTAL, "/")) > 500)
        fetch(PORTAL, f"/text/Server%20address/set?value=10.0.2.2:{SERVER}", post=True)
        time.sleep(1)
        fetch(PORTAL, "/wifisave?ssid=TRMNL-Sim&psk=any-password")
        self.sim("/wait", {"min_refreshes": 2, "display_idle": True, "timeout_s": 390, "settle_ms": 1500})
        first = self.asks()[0]
        self.check("first question", first["ask"]["why"] == "power" and first["etag"] is None, first)
        self.check("its size", first["ask"]["size"] == f"{w}x{h}", first)
        self.check("page 1 is on the panel, every pixel", self.shows(1))
        left = self.asleep()
        self.check("sleeps after 10 minutes, which are taken off", TOLD - 640 < left < TOLD - 300, left)

        left, asks = self.wake()
        ask = asks[0]
        self.check("timer: one question", len(asks) == 1 and ask["ask"]["why"] == "timer", asks)
        self.check(
            "it says what it slept, and what it shows", ask["ask"].get("slept") == str(TOLD) and ask["etag"], ask
        )
        self.check("304: nothing drawn, sleeps on", ask["answer"] == "304" and TOLD - 60 < left <= TOLD, left)
        if self.has_button:
            left, asks = self.wake(button=True)
            self.check("button: asks at once", [a["ask"]["why"] for a in asks] == ["button"], asks)

        self.act(page=2)
        self.sim("/turbo", {"on": False})  # or hours of sleep pass between two lines here
        _, asks = self.wake()
        self.check("page 2 with one question", len(asks) == 1 and self.shows(2), asks)
        self.act(page=3)
        if self.has_button:  # the simulator's wake by the clock is always a day later
            left, _ = self.wake(button=True)
            self.check("page 3 is put off while the panel rests", self.shows(2) and 0 < left < 180, left)
        self.sim("/turbo", {"on": True})
        self.wake()
        self.check("then it is drawn", self.shows(3))

        for answer in ("503", "409"):
            self.act(answer=answer, sleep=7200)
            left, _ = self.wake()
            self.check(f"{answer}: the page stays, sleeps as told", self.shows(3) and 7140 < left <= 7200, left)
        for answer, pause in (("nosleep", 600), ("cut", 1800), ("silent", 3600)):
            self.act(answer=answer, page=4)
            left, _ = self.wake()
            self.check(f"{answer}: the page stays, {pause} s", self.shows(3) and pause - 60 < left <= pause, left)
        self.act(answer="page")
        self.sim("/wifi", {"available": False})
        left, asks = self.wake()
        self.check("no Wi-Fi: the page stays, 3600 s", not asks and self.shows(3) and 3540 < left <= 3600, left)
        self.sim("/wifi", {"available": True})
        left, asks = self.wake()
        self.check("Wi-Fi is back: page 4", len(asks) == 1 and self.shows(4), asks)
        self.act(answer="nosleep")
        left, _ = self.wake()
        self.check("the pauses begin again", 540 < left <= 600, left)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--board", choices=BOARDS, default="reterminal-e1002")
    for name in ("sim", "rom", "build"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    options = parser.parse_args()
    env, size, button = BOARDS[options.board]
    with tempfile.TemporaryDirectory() as folder:
        asked, said = Path(folder, "asked"), Path(folder, "said")
        server = subprocess.Popen(
            [sys.executable, stand.__file__, "--host", "127.0.0.1", "--port", str(SERVER)], stdout=asked.open("w")
        )
        sim = subprocess.Popen(
            [
                *(options.sim, options.build / "firmware.factory.bin", "--elf", options.build / "firmware.elf"),
                *("--env", env, "--rom", options.rom, "--flash", Path(folder, "flash"), "--erase"),
                *("--headless", "--offline", "--turbo"),
                *("--control", f"127.0.0.1:{CONTROL}", "--portal-port", str(PORTAL)),
            ],
            stdout=said.open("w"),
            stderr=subprocess.STDOUT,
        )
        run = Run(size, button, asked)
        try:
            for _ in range(60):
                with contextlib.suppress(urllib.error.URLError):
                    run.sim("/status")
                    break
                time.sleep(1)
            run.life()
            log = said.read_text(errors="replace")
            run.check("no crash", not any(word in log for word in ("abort()", "Guru", "stopped by itself")))
        finally:
            sim.terminate()
            server.terminate()
    print("all well" if not run.wrong else f"{run.wrong} wrong")
    return run.wrong != 0


if __name__ == "__main__":
    sys.exit(main())
