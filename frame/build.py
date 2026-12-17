#!/usr/bin/env python3
"""Builds patches/50-local.tar.gz for the EO1 and, with --install, puts it on the frame.

eo1bian unpacks every patches/*.tar.gz on its boot partition over the RAM overlay at each boot, in name order;
its own files come as 10-eo1.tar.gz and its updates replace only that. Ours comes after it and holds:

  usr/share/eo1/control.html            frame/src/control.html, in the style of the server's web UI
  usr/local/lib/eo1/player-layers.py    eo1bian's own file with docs/upstream/0001 applied (source=auto looks
                                        for the server again); left out when eo1bian already has the fix
  usr/local/lib/eo1/agent.py            eo1bian's own file with docs/upstream/0002 applied (a "wake" command, so
                                        an urgent notification can light a sleeping screen); same rule

Both are taken from the frame's 10-eo1.tar.gz on every build, so after an eo1bian update run this again: it
stops if a fix no longer applies, rather than putting an old file over a new eo1bian.

  frame/build.py                 build frame/dist/50-local.tar.gz
  frame/build.py --install       build, write it to the boot partition and apply it now (no reboot)
"""

from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# (file in eo1bian, our fix, a line that shows eo1bian has it already, the service to restart)
FIXES = [
    (
        "usr/local/lib/eo1/player-layers.py",
        ROOT / "docs/upstream/0001-player-layers-recheck-server.patch",
        "SERVER_RECHECK_S",
        "eo1-player",
    ),
    ("usr/local/lib/eo1/agent.py", ROOT / "docs/upstream/0002-agent-wake.patch", "def wake(seconds)", "eo1-agent"),
]
DIST = HERE / "dist/50-local.tar.gz"
ON_STICK = "/media/eo1usb/patches/50-local.tar.gz"
UPSTREAM_TAR = "/media/eo1usb/patches/10-eo1.tar.gz"


def ssh(frame: str, command: str, data: bytes | None = None) -> bytes:
    r = subprocess.run(
        ["ssh", "-4", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", frame, command],
        input=data,
        capture_output=True,
        timeout=180,
    )
    if r.returncode:
        sys.exit(f"on the frame: {command}\n{r.stderr.decode(errors='replace')}")
    return r.stdout


def control_page(server_ui: str) -> bytes:
    page = (HERE / "src/control.html").read_text()
    page = page.replace("@@server_ui@@", server_ui)
    if "@@" in page:
        sys.exit("control.html: a placeholder has no value: " + page[page.index("@@") :][:40])
    return page.encode()


def fixed(frame: str, path: str, patch: Path, mark: str) -> bytes | None:
    """eo1bian's file from the frame's 10-eo1.tar.gz with our fix applied; None if it has it already."""
    name = Path(path).name
    src = ssh(frame, f"sudo -n tar -xOzf {UPSTREAM_TAR} ./{path}")
    if mark.encode() in src:
        print(f"eo1bian already has {patch.name}: {name} is left out")
        return None
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / name
        f.write_bytes(src)
        r = subprocess.run(
            ["patch", "--quiet", "--no-backup-if-mismatch", str(f), str(patch)], capture_output=True, text=True
        )
        if r.returncode:
            sys.exit(f"{patch.name} no longer applies to this eo1bian's {name}; update it first.\n{r.stdout}{r.stderr}")
        out = f.read_bytes()
    compile(out, name, "exec")  # a syntax error must never reach the frame
    return out


def tarball(files: dict[str, tuple[bytes, int]]) -> bytes:
    buf = io.BytesIO()
    now = int(time.time())
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        dirs = sorted({"/".join(p.split("/")[: i + 1]) for p in files for i in range(p.count("/"))})
        for name in dirs:
            ti = tarfile.TarInfo("./" + name)
            ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, now
            tar.addfile(ti)
        for name, (data, mode) in sorted(files.items()):
            ti = tarfile.TarInfo("./" + name)
            ti.size, ti.mode, ti.mtime = len(data), mode, now
            tar.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frame", default="eo1@192.168.1.41", help="ssh login of the EO1")
    ap.add_argument("--server-ui", default="http://192.168.1.13:8090/", help="ChairFrame-Server's web UI")
    ap.add_argument("--install", action="store_true", help="write to the boot partition and apply now")
    a = ap.parse_args()

    files = {"usr/share/eo1/control.html": (control_page(a.server_ui), 0o644)}
    restart = []
    for path, patch, mark, service in FIXES:
        out = fixed(a.frame, path, patch, mark)
        if out is not None:
            files[path] = (out, 0o755)
            restart.append(service)
    data = tarball(files)
    DIST.parent.mkdir(exist_ok=True)
    DIST.write_bytes(data)
    print(f"{DIST.relative_to(ROOT)}: {len(data)} bytes, {', '.join(files)}")
    if not a.install:
        return

    tmp = "/tmp/50-local.tar.gz"
    ssh(a.frame, f"cat > {tmp}", data)
    # on the boot partition (survives reboots), then over the running system: the page is read per request,
    # the player needs a restart
    ssh(a.frame, f"sudo -n eo1-stick-write --put {tmp} {ON_STICK} && sudo -n tar -xzf {tmp} -C / && rm -f {tmp}")
    if restart:
        # A starting agent lights the screen unless it was switched off by hand. At night that would wake the
        # frame, so when the screen is dark it counts as switched off by hand for the moment of the restart.
        ssh(
            a.frame,
            "m=/run/eo1-manual-off; t=; "
            "if [ ! -e $m ] && ! grep -qx 0 /sys/class/backlight/*/bl_power; then sudo -n touch $m; t=1; fi; "
            "sudo -n systemctl restart " + " ".join(restart) + "; "
            'if [ -n "$t" ]; then sleep 5; sudo -n rm -f $m; fi',
        )
    print(f"installed on {a.frame}: {ON_STICK}")


if __name__ == "__main__":
    main()
