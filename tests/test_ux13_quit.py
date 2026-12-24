"""UX13.1: every way out of the real app ends cleanly (no crash, the expected exit code, gone within 5 s of the ending step).

Each path starts the REAL app (analytics_studio.main.main(), `python -X faulthandler`, offscreen, driver on) in a subprocess; see
tools/ux13_quit_run.py (the paths) and tools/ux13_quit_table.py (the runner; `python3 tools/ux13_quit_table.py --runs 10` writes the
table quit.md). One run per path here; UX13_QUIT_RUNS=10 gives ten. A path that crashes gets an `xfail(strict=True)` with its OPEN row id.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ux13_quit_table as quit_table  # noqa: E402

RUNS = int(os.environ.get("UX13_QUIT_RUNS", "1"))
# a path that crashed would be listed here as {path: "OI-nnn"} and marked xfail(strict=True); none crashed in UX13.1
KNOWN_CRASHES: dict[str, str] = {}


def _params():
    for path in quit_table.PATHS:
        marks = [pytest.mark.xfail(strict=True, reason=KNOWN_CRASHES[path])] if path in KNOWN_CRASHES else []
        yield pytest.param(path, marks=marks, id=path)


@pytest.mark.parametrize("path", list(_params()))
def test_the_app_quits_cleanly(path: str, tmp_path: Path) -> None:
    for number in range(RUNS):
        run = quit_table.run_path(path, tmp_path / f"run{number}")
        assert not run["crash"], f"{path}: {run['crash']}\n{run['stack']}"
        assert run["exit"] == run["expected"], f"{path}: exit {run['exit']}, expected {run['expected']}\n{run['tail']}"
        assert run["quit_to_exit"] is None or run["quit_to_exit"] <= quit_table.LIMIT_S, f"{path}: {run['quit_to_exit']} s to exit"


def test_the_quit_key_and_the_quit_button_both_run_the_quit_command() -> None:
    """The quit KEY cannot be pressed offscreen (StandardKey.Quit has no binding there); path c_exit_command runs the command both call."""
    qml = (ROOT / "analytics_studio/qml/Main.qml").read_text(encoding="utf-8")
    assert re.search(r'Shortcut \{ objectName: "quitShortcut"; readonly property var keys: \[StandardKey\.Quit\]; sequences: keys; onActivated: studioController\.executeCommand\("quit"\) \}', qml)
    assert 'case "app.quit": mainWindow.studioController.executeCommand("quit"); break' in qml

