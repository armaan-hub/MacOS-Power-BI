"""UX19.A1: no test may hang (a time limit per test), and the gate's own re-run has a limit too (OI-399)."""
from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import parity_check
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


def child(tmp_path: Path, body: str, *args: str, hooks: str = HOOKS, **env: str) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_text(hooks, "utf-8")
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


# a test (or a module fixture) patches what a hook could use: the hooks bound theirs at import
PATCHED = '''
import builtins, io, os, time
from pathlib import Path

import pytest

NAMES = [(Path, "open"), (Path, "read_text"), (Path, "exists"), (Path, "unlink"), (Path, "mkdir"), (builtins, "open"),
         (io, "open"), (time, "monotonic"), (os, "getcwd"), (os, "chdir"), (os, "getpid"), (os, "open"),
         (os, "write"), (os, "close"), (os, "unlink"), (os, "mkdir"), (os, "stat")]


def boom(*args, **kwargs):
    raise RuntimeError("patched by the test")


PYTEST_NEEDS_ON_FAILURE = {"exists", "stat", "getcwd"}
KEPT_ACROSS_TESTS = {"read_text", "unlink", "mkdir", "monotonic", "getpid", "chdir", "write"}


def patch_all(monkeypatch):
    for owner, name in NAMES:
        monkeypatch.setattr(owner, name, boom)


def test_a_patched(monkeypatch):
    patch_all(monkeypatch)


def test_b_patched_and_fails(monkeypatch):
    for owner, name in NAMES:
        if name not in PYTEST_NEEDS_ON_FAILURE:  # without these pytest itself cannot write the failure
            monkeypatch.setattr(owner, name, boom)
    assert False


@pytest.fixture(scope="module")
def module_patch():
    with pytest.MonkeyPatch.context() as patch:
        for owner, name in NAMES:
            if name in KEPT_ACROSS_TESTS:  # pytest itself needs the others between tests
                patch.setattr(owner, name, boom)
        yield


def test_c_module(module_patch):
    pass


def test_d_after(module_patch):
    pass
'''


def test_a_test_that_patches_what_the_hooks_use_breaks_no_hook(tmp_path):
    (tmp_path / "leaks").mkdir()
    hooks = HOOKS + "from tests.conftest import pytest_configure\n"
    run = child(tmp_path, PATCHED, "-n", "1", hooks=hooks, LEAK_CHECK="record",
                LEAK_REPORT=str(tmp_path / "leaks" / "report.jsonl"), LEAK_MEMORY=str(tmp_path / "leaks" / "mem.jsonl"))
    out = run.stdout + run.stderr
    assert "INTERNALERROR" not in out and "crashed while running" not in out, out
    assert "3 passed" in out and "1 failed" in out, out


class _Suite:
    def __init__(self, text: str) -> None:
        self.log, self.returncode = io.StringIO(text), 1

    def wait(self) -> int:
        return self.returncode


def test_the_gate_reruns_each_failed_test_alone_and_names_a_hung_one(monkeypatch, tmp_path):
    calls = []

    def run(command, **kwargs):
        calls.append((command[-1], kwargs.get("timeout")))
        if command[-1].endswith("test_hangs"):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return SimpleNamespace(returncode=0, stdout="1 passed\n")

    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(parity_check.subprocess, "run", run)
    failures = parity_check._finish_pytest(_Suite("FAILED tests/test_demo.py::test_hangs - a\n"
                                                  "FAILED tests/test_demo.py::test_flaky - b\n"), {})
    assert calls == [("tests/test_demo.py::test_hangs", 150), ("tests/test_demo.py::test_flaky", 150)]
    assert failures == ["pytest failed: tests/test_demo.py::test_hangs (hung: no end when re-run alone)"]


def test_the_gate_names_a_crashed_rerun_crashed_and_not_hung(monkeypatch, tmp_path):
    def run(command, **kwargs):  # what tests/conftest.py leaves: its header, and a stack only when its limit ran out
        stack = "Timeout (0:02:00)!\nThread 0x1 (most recent call first):\n" if command[-1].endswith("test_hangs") else ""
        Path(kwargs["env"]["ANALYTICS_STUDIO_HANG_DIR"], "hang_main_1.txt").write_text(
            "HUNG TEST (if a stack follows): x | limit 120 s\n" + stack, "utf-8")
        return SimpleNamespace(returncode=-11, stdout="")

    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(parity_check.subprocess, "run", run)
    failures = parity_check._finish_pytest(_Suite("FAILED tests/test_demo.py::test_hangs - a\n"
                                                  "FAILED tests/test_demo.py::test_segfaults - b\n"), {})
    assert failures == ["pytest failed: tests/test_demo.py::test_hangs (hung: no end when re-run alone)",
                        "pytest failed: tests/test_demo.py::test_segfaults (crashed: the process died when re-run alone)"]


def test_the_gate_prints_peak_memory_and_the_slowest_files(tmp_path):
    body = "def test_one():\n    pass\n"
    hooks = "from tests.conftest import pytest_runtest_logreport\n"
    stats = tmp_path / "stats.jsonl"
    (tmp_path / "conftest.py").write_text(hooks + "from tests.conftest import _write_stats\nimport os\n"
                                          "def pytest_sessionfinish(session):\n"
                                          "    _write_stats(os.environ['ANALYTICS_STUDIO_STATS'])\n", "utf-8")
    (tmp_path / "test_planted.py").write_text(body, "utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT), "ANALYTICS_STUDIO_STATS": str(stats)}
    environment.pop("PYTEST_XDIST_WORKER", None)  # or the child's main process takes itself for a worker
    subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-n", "2",
                    "-q", str(tmp_path / "test_planted.py")], cwd=tmp_path, check=True, capture_output=True, timeout=90,
                   env=environment)
    memory, slowest = parity_check.pytest_stat_lines(stats)
    assert "gw0 " in memory and "gw1 " in memory and "test_planted.py 0" in slowest


def test_every_slow_test_line_is_a_real_test_with_twice_its_time():
    for test, (measured, limit) in slow_tests().items():
        assert measured > TEST_LIMIT_S / 2, f"{test} no longer needs a line ({measured} s)"
        assert limit == min(2 * measured, MAX_LIMIT_S), test
        path, _, name = test.partition("::")  # no name: the whole file
        text = (ROOT / path).read_text("utf-8")
        assert not name or f"def {name.split('::')[-1].split('[')[0]}(" in text, test


# app.setStyle re-polishes every living widget: the theme calls it only when the style is not Fusion already
THEME = '''
from PySide6.QtWidgets import QApplication
from shiboken6 import getCppPointer
from analytics_studio.app_theme import apply_app_theme

app = QApplication(["theme"])
app.setStyle("Windows")
calls, real = [], app.setStyle
app.setStyle = lambda name: (calls.append(name), real(name))[1]
apply_app_theme(app)
first = getCppPointer(app.style())[0]
apply_app_theme(app)
apply_app_theme(app)
assert calls == ["Fusion"] and getCppPointer(app.style())[0] == first, calls
real("Windows")  # something else replaces the style: the theme puts Fusion back, once
apply_app_theme(app)
apply_app_theme(app)
assert calls == ["Fusion", "Fusion"], calls
app.setStyleSheet("")
assert app.style().name() == "fusion", app.style().name()
print("THEME OK")
'''


def test_the_theme_sets_the_style_only_when_it_is_not_fusion(tmp_path):
    run = subprocess.run([sys.executable, "-c", THEME], capture_output=True, text=True, timeout=60, cwd=tmp_path,
                         env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)})
    assert "THEME OK" in run.stdout, run.stderr


# ---- UX29.A2 OI-410: a hang at session finish, and a whole-file slow_tests line that is no longer needed ----
FINISH_HOOKS = HOOKS + "from tests.conftest import pytest_runtest_logreport, pytest_sessionfinish\n"
HANG_AT_FINISH = '''
import time


class Hang:
    def pytest_sessionfinish(self):
        time.sleep(600)


def pytest_configure(config):
    config.pluginmanager.register(Hang())
'''


def test_a_hang_at_session_finish_is_stopped(tmp_path):
    run = child(tmp_path, "def test_one():\n    pass\n", hooks=FINISH_HOOKS + HANG_AT_FINISH, ANALYTICS_STUDIO_TEST_LIMIT="5")
    assert run.returncode != 0 and "test_planted.py::test_one PASSED" in run.stdout, run.stdout + run.stderr
    kept = "".join(path.read_text("utf-8") for path in (tmp_path / "hangs").glob("hang_*.txt"))
    assert "session finish | limit 5 s" in kept and "test_planted.py\"" not in kept and "conftest.py" in kept, kept


LISTED_FILE = FINISH_HOOKS + 'import tests.conftest as limits\nlimits._LISTED = {"test_planted.py": (100.0, 200.0)}\n'
QUICK = "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n"
SLOW = "import time\n\n\ndef test_a():\n    pass\n\n\ndef test_b():\n    time.sleep(3)\n"
STALE = "FAILED test_planted.py - no test of the file took"


@pytest.mark.parametrize("workers", [(), ("-n", "2")])
def test_a_whole_file_line_that_is_no_longer_needed_fails_the_run(tmp_path, workers):
    run = child(tmp_path, QUICK, *workers, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert run.returncode == 1 and STALE in run.stdout and "2 passed" in run.stdout, run.stdout + run.stderr
    run = child(tmp_path, SLOW, *workers, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert run.returncode == 0 and STALE not in run.stdout, run.stdout + run.stderr  # one test still needs the line


# a slow test that was skipped measured nothing: the line may still be needed
SKIPPED = {"marker": "import pytest\n\n\ndef test_a():\n    pass\n\n\n@pytest.mark.skip\ndef test_b():\n    pass\n",
           "in the test": "import pytest\n\n\ndef test_a():\n    pytest.skip()\n",
           "whole module": "import pytest\n\npytest.skip(allow_module_level=True)\n"}


@pytest.mark.parametrize("workers", [(), ("-n", "2")])
@pytest.mark.parametrize("body", SKIPPED.values(), ids=SKIPPED)
def test_a_file_with_a_skipped_test_is_never_flagged(tmp_path, body, workers):
    run = child(tmp_path, body, *workers, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert "skipped" in run.stdout and STALE not in run.stdout, run.stdout + run.stderr
    assert run.returncode in (0, 5), run.stdout + run.stderr  # 5: a skipped module collects no test


# OI-757: an expected failure ran and was timed; only one that never ran (or stopped itself) measured nothing
XFAIL = "import pytest\n\n\ndef test_a():\n    pass\n\n\n@pytest.mark.xfail(strict=True)\ndef test_b():\n    assert False\n"
NOT_RUN = {"run=False": "import pytest\n\n\ndef test_a():\n    pass\n\n\n@pytest.mark.xfail(run=False)\ndef test_b():\n    pass\n",
           "in the test": "import pytest\n\n\ndef test_a():\n    pytest.xfail('later')\n"}


@pytest.mark.parametrize("workers", [(), ("-n", "2")])
def test_a_quick_file_with_an_xfail_test_is_flagged(tmp_path, workers):
    run = child(tmp_path, XFAIL, *workers, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert run.returncode == 1 and STALE in run.stdout and "1 xfailed" in run.stdout, run.stdout + run.stderr


@pytest.mark.parametrize("body", NOT_RUN.values(), ids=NOT_RUN)
def test_a_file_whose_xfail_test_did_not_run_is_never_flagged(tmp_path, body):
    run = child(tmp_path, body, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert run.returncode == 0 and "xfailed" in run.stdout and STALE not in run.stdout, run.stdout + run.stderr


@pytest.mark.parametrize("partial", [("-k", "test_a"), ("--deselect", "test_planted.py::test_b"), ("-m", "not nothing"), ("--setup-only",)])
def test_a_partial_run_never_flags_a_whole_file_line(tmp_path, partial):
    run = child(tmp_path, QUICK, *partial, hooks=LISTED_FILE, ANALYTICS_STUDIO_TEST_LIMIT="4")
    assert run.returncode == 0 and STALE not in run.stdout, run.stdout + run.stderr


def test_one_test_id_never_flags_a_whole_file_line(tmp_path):
    (tmp_path / "conftest.py").write_text(LISTED_FILE, "utf-8")
    (tmp_path / "test_planted.py").write_text(QUICK, "utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT), "ANALYTICS_STUDIO_TEST_LIMIT": "4",
                   "ANALYTICS_STUDIO_HANG_DIR": str(tmp_path / "hangs")}
    environment.pop("PYTEST_XDIST_WORKER", None)
    run = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-v",
                          str(tmp_path / "test_planted.py") + "::test_a"], cwd=tmp_path, env=environment,
                         capture_output=True, text=True, timeout=90)
    assert run.returncode == 0 and STALE not in run.stdout, run.stdout + run.stderr
