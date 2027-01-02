"""The family pages in a real browser (tests/js/pages.browser.js), where there is Node, Playwright and its Chromium."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
NODE = shutil.which("node")
THERE = "process.exit(require('fs').existsSync(require('playwright').chromium.executablePath()) ? 0 : 1)"


def has_browser():
    return NODE is not None and subprocess.run([NODE, "-e", THERE], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not has_browser(), reason="needs Node, Playwright and its Chromium")
def test_the_pages(tmp_path):
    demo = tmp_path / "demo"
    subprocess.run([sys.executable, str(HERE.parent / "demo/build.py"), str(demo)], check=True, timeout=30)
    done = subprocess.run(
        [NODE, str(HERE / "js/pages.browser.js"), sys.executable, str(tmp_path / "home"), str(demo)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        cwd=HERE.parent,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
