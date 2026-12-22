"""OI-147: tools/daily/open_items.py rewrites only the two count lines and only adds J- rows (run on a copy of a file)."""
import json
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "daily" / "open_items.py"
BEFORE = [
    "# OPEN_ITEMS", "", "History paragraph one.", "", "History paragraph two.", "History paragraph three.", "",
    "By status: OPEN 1 (total 1).", "By area: journey 1.", "",
    "| id | area | what is missing (one line) | source | status |", "|---|---|---|---|---|",
    "| J-D01 | journey | kept | report.json | OPEN (check) |",
]


def test_report_adds_only_new_fail_rows_and_changes_only_the_count_lines(tmp_path):
    (tmp_path / "OPEN_ITEMS.md").write_text("\n".join(BEFORE) + "\n", encoding="utf-8")
    report = [{"id": "D01", "title": "old", "status": "FAIL", "reason": "app defect: x", "failing_step": "a"},
              {"id": "D02", "title": "new", "status": "FAIL", "reason": "missing feature: a | b", "failing_step": "b",
               "not_reached": ["c", "d"]},
              {"id": "D03", "title": "ok", "status": "PASS", "reason": ""}]
    (tmp_path / "report.json").write_text(json.dumps({"rows": report}), encoding="utf-8")
    subprocess.run([sys.executable, str(TOOL), "--report", "report.json"], cwd=tmp_path, check=True)
    after = (tmp_path / "OPEN_ITEMS.md").read_text(encoding="utf-8").splitlines()
    expected = list(BEFORE)
    expected[7], expected[8] = "By status: OPEN 2 (total 2).", "By area: journey 2."
    expected.append("| J-D02 | journey | new: step b: missing feature: a / b (not reached: c, d) "
                    "| tools/daily_journeys.py report.json | OPEN (missing feature) |")
    assert after == expected
