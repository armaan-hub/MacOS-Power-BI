"""UX23.A4 OI-514: tools/daily/open_items.py does nothing on import and loses no row and no text when it rewrites the file."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "daily" / "open_items.py"


def _run(folder, *args):
    subprocess.run([sys.executable, str(TOOL), *args], cwd=folder, check=True, timeout=60)


def _lines(path):
    return [line for line in path.read_text().split("\n") if not line.startswith(("By status:", "By area:"))]


def test_import_does_not_run_it(tmp_path):
    shutil.copy(ROOT / "OPEN_ITEMS.md", tmp_path / "OPEN_ITEMS.md")
    before = (tmp_path / "OPEN_ITEMS.md").read_bytes()
    subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(TOOL.parent)!r}); import open_items"],
                   cwd=tmp_path, check=True, timeout=60)
    assert (tmp_path / "OPEN_ITEMS.md").read_bytes() == before


def test_a_recount_keeps_every_line(tmp_path):
    shutil.copy(ROOT / "OPEN_ITEMS.md", tmp_path / "OPEN_ITEMS.md")
    _run(tmp_path)
    assert _lines(tmp_path / "OPEN_ITEMS.md") == _lines(ROOT / "OPEN_ITEMS.md")


def test_seed_and_report_only_add_rows(tmp_path):
    shutil.copy(ROOT / "OPEN_ITEMS.md", tmp_path / "OPEN_ITEMS.md")
    (tmp_path / "report.json").write_text(
        '[{"id": "D999", "status": "FAIL", "title": "t", "reason": "app defect: x", "failing_step": 1}]')
    _run(tmp_path, "--seed", "--report", "report.json")
    after = iter(_lines(tmp_path / "OPEN_ITEMS.md"))
    assert all(line in after for line in _lines(ROOT / "OPEN_ITEMS.md"))  # every line, in order
    assert any(line.startswith("| J-D999 |") for line in _lines(tmp_path / "OPEN_ITEMS.md"))
