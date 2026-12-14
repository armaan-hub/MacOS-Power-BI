"""UX1.2: the chart render mode renders each requested type and well combination to PNG with a legend report."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
REPORT_KEYS = {"type", "type_id", "combo", "wells", "adds", "rendered", "findings", "finding_detail", "png"}


class ChartRenderToolTests(unittest.TestCase):
    def test_clustered_column_and_pie_render_with_report(self) -> None:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        with tempfile.TemporaryDirectory(prefix="ux1_2_test_") as tmp:
            out = Path(tmp)
            result = subprocess.run(
                [sys.executable, str(ROOT / "tools" / "ui_screenshots.py"), "--charts",
                 "--only-types", "clustered_column,pie", "--out", str(out)],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=110,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            charts = out / "charts"
            report = json.loads((charts / "report.json").read_text(encoding="utf-8"))
            renders = report["renders"]
            combos = {(record["type"], record["combo"]) for record in renders}
            for expected in (("clustered_column", "A"), ("clustered_column", "B"), ("pie", "A"), ("pie", "L")):
                self.assertIn(expected, combos)
            for record in renders:
                self.assertTrue(REPORT_KEYS <= set(record), record.keys())
                if record["rendered"]:
                    png = out / record["png"]
                    self.assertTrue(png.exists() and png.stat().st_size > 0, record["png"])
            self.assertTrue(any(path.name.startswith("contact_") for path in charts.iterdir()))


if __name__ == "__main__":
    unittest.main()
