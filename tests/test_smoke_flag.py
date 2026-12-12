"""Tests for the --smoke-test CLI flag."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_smoke_flag_runs_and_prints_markers() -> None:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.setdefault("ANALYTICS_STUDIO_NO_REAP", "1")

    proc = subprocess.run(
        [sys.executable, "-m", "analytics_studio.main", "--smoke-test"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "SMOKE OK" in proc.stdout, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "SMOKE ENGINE" in proc.stdout, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
