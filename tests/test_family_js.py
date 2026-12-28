"""Runs the tests of the pages' own scripts (tests/js/) with Node, where there is one."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs Node")
@pytest.mark.parametrize("name", ["notes", "shelves"])
def test_js(name):
    tests = Path(__file__).parent / "js" / f"{name}.test.js"
    done = subprocess.run(
        [NODE, "--test", "--test-reporter=tap", str(tests)], capture_output=True, text=True, timeout=60, check=False
    )
    failed = "\n".join(x for x in done.stdout.splitlines() if x.startswith("not ok") or x.lstrip().startswith("+ "))
    assert done.returncode == 0, failed or done.stdout[-2000:] + done.stderr[-2000:]
