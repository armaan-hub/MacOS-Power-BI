"""UX19.A1: no test may hang (a time limit per test), and the gate's own re-run has a limit too (OI-399)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import MAX_LIMIT_S, TEST_LIMIT_S, slow_tests

ROOT = Path(__file__).resolve().parent.parent

PLANTED = '''
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication.instance() or QApplication(["planted"])


def test_a_box():
    QMessageBox(QMessageBox.Icon.Warning, "planted", "nobody clicks").exec()


def test_b_loop():
    while True:
        pass


def test_c_fails_then_teardown_hangs(request):
    def forever():
        while True:
            pass

    request.addfinalizer(forever)
    assert False


def test_d_after():
    pass


def test_e_after():
    pass
'''
HOOKS = ("from tests.conftest import (pytest_exception_interact, pytest_runtest_makereport, "
         "pytest_runtest_protocol)\n")


def child(tmp_path: Path, body: str, *args: str, **env: str) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_text(HOOKS, "utf-8")
    (tmp_path / "test_planted.py").write_text(body, "utf-8")
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT),
                   "ANALYTICS_STUDIO_HANG_DIR": str(tmp_path / "hangs"), **env}
    environment.pop("PYTEST_XDIST_WORKER", None)
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-v",
                           *args, str(tmp_path / "test_planted.py")], cwd=tmp_path, env=environment,
                          capture_output=True, text=True, timeout=90)


def test_a_hung_test_fails_and_the_tests_after_it_still_run(tmp_path):
    run = child(tmp_path, PLANTED, "-n", "2", ANALYTICS_STUDIO_TEST_LIMIT="5")
    out = run.stdout
    for name in ("test_a_box", "test_b_loop", "test_c_fails_then_teardown_hangs"):
        assert f"crashed while running 'test_planted.py::{name}'" in out, out
    assert "PASSED test_planted.py::test_d_after" in out and "PASSED test_planted.py::test_e_after" in out, out
    kept = "".join(path.read_text("utf-8") for path in (tmp_path / "hangs").glob("hang_*.txt"))
    assert "test_planted.py::test_b_loop | limit 5 s" in kept and 'line' in kept, kept
    assert len(list((tmp_path / "hangs").glob("hang_*.txt"))) == 3  # a test that came back leaves no file


def test_every_slow_test_line_is_a_real_test_with_twice_its_time():
    for test, (measured, limit) in slow_tests().items():
        assert measured > TEST_LIMIT_S, f"{test} no longer needs a line ({measured} s)"
        assert limit == min(2 * measured, MAX_LIMIT_S), test
        path, name = test.split("::", 1)
        assert f"def {name.split('::')[-1].split('[')[0]}(" in (ROOT / path).read_text("utf-8"), test
