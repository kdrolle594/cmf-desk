import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("script", sorted(p.name for p in JS.glob("*.mjs")))
def test_js(script):
    r = subprocess.run(["node", str(JS / script)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr + r.stdout
