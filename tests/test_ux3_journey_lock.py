"""UX3.7: the journey data lock (two runner processes on a tiny fake journey: the second waits, both PASS) and the gate's
`JOURNEY FAIL <jNN> <palette> <step>: <reason>` lines read from a fixture summary.json. No app is started."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from tools.parity_check import journey_fail_lines  # noqa: E402

CHILD = textwrap.dedent('''
    import sys, time, types
    from pathlib import Path
    sys.path.insert(0, {root!r}); sys.path.insert(0, {tools!r})
    import studio_journeys as sj

    tmp = Path(sys.argv[1]); out = Path(sys.argv[2]); hold = float(sys.argv[3])
    sj.DATA_DIR = tmp / "data"; sj.DATA_LOCK = tmp / "data.lock"; sj.DATA_LOCK_WAIT_S = 60.0

    class FakeDriver:
        def __init__(self, **kw): pass
        def start(self): pass
        def stop(self): pass

    sj.StudioDriver = FakeDriver
    fake = types.ModuleType("journeys.jfake")
    def run(d, ctx):
        with ctx.step("hold_the_folder"):
            (sj.DATA_DIR / "mark.txt").write_text(sys.argv[2])
            time.sleep(hold)
            ctx.check((sj.DATA_DIR / "mark.txt").read_text() == sys.argv[2], "another run emptied the folder")
    fake.run = run
    sys.modules["journeys.jfake"] = fake
    runner = sj.Runner(out, None, False)
    runner.run_one("jfake", "dark")
    bad = [r for r in runner.rows if r["status"] != "PASS"]
    print("RESULT", "PASS" if not bad else bad)
''')


class JourneyLockTest(unittest.TestCase):
    def test_second_run_waits_and_both_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = tmp_path / "child.py"
            script.write_text(CHILD.format(root=str(ROOT), tools=str(ROOT / "tools")), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
            first = subprocess.Popen([sys.executable, str(script), tmp, str(tmp_path / "out1"), "3"], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            time.sleep(1.0)
            second = subprocess.Popen([sys.executable, str(script), tmp, str(tmp_path / "out2"), "0.2"], env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            out1, _ = first.communicate(timeout=60)
            out2, _ = second.communicate(timeout=60)
            self.assertIn("RESULT PASS", out1, out1)
            self.assertIn("RESULT PASS", out2, out2)
            self.assertIn("waiting for the journey data lock", out2)
            self.assertNotIn("waiting for the journey data lock", out1)

    def test_lock_gives_up_with_a_clear_fail(self) -> None:
        import fcntl
        import studio_journeys as sj

        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "x.lock"
            with open(lock, "a+") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                with self.assertRaises(sj.DataLockTimeout):
                    with sj.data_lock(lock, 0.6, lambda text: None, poll_s=0.1):
                        pass


class GateParserTest(unittest.TestCase):
    def test_journey_fail_lines_from_summary(self) -> None:
        summary = {"steps": [
            {"journey": "j07_save_reopen", "palette": "light", "step": "visual_built", "status": "FAIL",
             "detail": "AssertionError: the sales table\nis not in the field list"},
            {"journey": "j08_views_theme", "palette": "dark", "step": "view_report", "status": "PASS", "detail": ""},
            {"journey": "j01_excel_multi_sheet", "palette": "dark", "step": "s", "status": "XPASS", "detail": "remove the mark"},
            {"journey": "j03_transform_tab", "palette": "dark", "step": "t", "status": "XFAIL", "detail": "known"},
        ]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary.json"
            path.write_text(json.dumps(summary), encoding="utf-8")
            lines = journey_fail_lines(path)
        self.assertEqual(lines, [
            "JOURNEY FAIL j07 light visual_built: AssertionError: the sales table is not in the field list",
            "JOURNEY FAIL j01 dark s: remove the mark",
        ])

    def test_falls_back_to_runner_output_without_summary(self) -> None:
        output = "FAIL j08_views_theme light power_query_editor_tabs: DriveError: wait timed out\njourneys: 3 steps PASS, 0 XFAIL, 1 FAIL, 0 XPASS (9 s)\n"
        lines = journey_fail_lines(Path("/nonexistent/summary.json"), output)
        self.assertEqual(lines, ["JOURNEY FAIL j08 light power_query_editor_tabs: DriveError: wait timed out"])


if __name__ == "__main__":
    unittest.main()
