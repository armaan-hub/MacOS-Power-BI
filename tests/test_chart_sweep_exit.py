"""The chart sweep tool must exit 0: a window left alive at interpreter exit is destroyed with the application and segfaults."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_sweep_process_exits_cleanly(tmp_path):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools/chart_sweep.py"), "--data", str(tmp_path / "data"), "--out", str(tmp_path / "out"),
         "--no-ui", "--only", "column_S01"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=300,
    )
    assert (tmp_path / "out" / "report.json").exists(), done.stderr[-2000:]
    assert done.returncode == 0, f"exit {done.returncode}: {done.stderr[-2000:]}"
