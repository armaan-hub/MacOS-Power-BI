"""Tools and the parity gate leave no temporary data behind.

Each fixed tool entry point runs in its own Python process with TMPDIR set to an empty folder, on success and on a
forced failure. Afterwards that folder must be empty, except the app's own empty analytics-studio-spill folder.
The gate's run-folder cleanup is checked on its own and through a gate run whose pytest child fails.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPILL_FOLDER = "analytics-studio-spill"

SUCCESS_COMPARISON = """
from tools import store_engine_diff as m
m.run_comparison(rows=30, seed=1)
print("DONE")
"""

FORCED_COMPARISON = """
from tools import store_engine_diff as m
def boom(*args, **kwargs):
    raise RuntimeError("forced")
m.StudioController._measure_table_context = boom
try:
    m.run_comparison(rows=30, seed=1)
except RuntimeError as exc:
    print("FORCED", exc)
"""

SUCCESS_SWEEP = """
import itertools
from tools import store_engine_diff as m
seen = itertools.count()
m.run_sweep(rows=20, seed=1, row_filter=lambda row: next(seen) < 3)
print("DONE")
"""

FORCED_SWEEP = """
import itertools
from tools import store_engine_diff as m
def boom(*args, **kwargs):
    raise RuntimeError("forced")
m.StudioController._measure_table_context = boom
seen = itertools.count()
try:
    m.run_sweep(rows=20, seed=1, row_filter=lambda row: next(seen) < 3)
except RuntimeError as exc:
    print("FORCED", exc)
"""


def _run_isolated(code: str, tmp_path: Path) -> tuple[subprocess.CompletedProcess, Path]:
    """Run the snippet in a fresh process whose TMPDIR is a new empty folder; return the process and that folder."""
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    env = {
        **os.environ,
        "TMPDIR": str(tmpdir),
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "QT_QPA_PLATFORM": "offscreen",
    }
    done = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=540)
    return done, tmpdir


def _assert_only_empty_spill(tmpdir: Path) -> None:
    left = sorted(p.name for p in tmpdir.iterdir())
    assert left in ([], [SPILL_FOLDER]), f"temporary data left behind: {left}"
    if left:
        assert list((tmpdir / SPILL_FOLDER).iterdir()) == [], "the spill folder is not empty"


@pytest.mark.parametrize(
    ("code", "marker"),
    [
        (SUCCESS_COMPARISON, "DONE"),
        (FORCED_COMPARISON, "FORCED forced"),
        (SUCCESS_SWEEP, "DONE"),
        (FORCED_SWEEP, "FORCED forced"),
    ],
    ids=["comparison-success", "comparison-forced-failure", "sweep-success", "sweep-forced-failure"],
)
def test_store_engine_diff_leaves_no_temporary_data(tmp_path: Path, code: str, marker: str) -> None:
    done, tmpdir = _run_isolated(code, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    assert marker in done.stdout, done.stdout[-2000:]
    _assert_only_empty_spill(tmpdir)


def test_gate_run_folder_is_removed_with_its_children_and_nothing_else(tmp_path: Path, monkeypatch) -> None:
    from tools import parity_check as pc

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folder = pc._new_run_folder()
    assert folder.parent == tmp_path and folder.name.startswith("pbi_gate_")
    (folder / "leftover.tmp").write_text("x", encoding="utf-8")
    sibling = tmp_path / "not_ours"
    sibling.mkdir()
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    failed = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(3)"])
    failed.wait()
    pc._remove_run_folder(folder, [running, failed, None])
    assert not folder.exists()
    assert sibling.exists()
    assert running.poll() is not None
    assert failed.returncode == 3


def test_gate_removes_its_run_folder_when_a_child_fails(tmp_path: Path, monkeypatch) -> None:
    from tools import parity_check as pc

    system_tmp = tmp_path / "system_tmp"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_tmp))
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path / "logs"))
    created: list[Path] = []
    real_new = pc._new_run_folder

    def recording_new() -> Path:
        folder = real_new()
        created.append(folder)
        return folder

    def failing_pytest(env: dict) -> subprocess.Popen:
        # the child sees the run folder as TMPDIR, then fails with no test ids in its output
        assert env["TMPDIR"] == str(created[-1])
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(3)"], stdout=subprocess.DEVNULL)
        child.log = tempfile.TemporaryFile(mode="w+")
        child.log.write("no test ids here\n")
        return child

    monkeypatch.setattr(pc, "_new_run_folder", recording_new)
    monkeypatch.setattr(pc, "_start_pytest", failing_pytest)
    monkeypatch.setattr(pc, "replay_dax", lambda *args, **kwargs: [])
    monkeypatch.setattr(pc, "replay_tables", lambda: ([], {}, []))
    monkeypatch.setitem(pc.TABLES["VAT"], "path", tmp_path / "no_such_workbook.xlsx")
    monkeypatch.setattr(sys, "argv", ["parity_check.py", "--tests", "--sample", "1"])

    assert pc.main() == 1
    assert len(created) == 1 and not created[0].exists()
    assert sorted(p.name for p in system_tmp.iterdir()) == []
