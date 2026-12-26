"""UX18.4: tests/leak_check.py names what a test leaves behind, and no fixture relies on an absolute path (OI-357).

The planted leaks run in a child pytest with `-p tests.leak_check`, so nothing leaks into this worker.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"

# Saved projects that name the temp file they were written from.  Each one is opened only through a copy whose path
# points into the test's tmp_path, by the test file named here.  A new fixture must not be added to this list:
# write it with a test that does the same, or without a path.
OVERWRITTEN_BY_THEIR_TEST = {
    "ux133_two_measures_project.npa": "tests/test_ux13_visuals.py",
    "ux143_panes_project.npa": "tests/test_ux14_panes.py",
    "ux73_old_project.npa": "tests/test_ux7_clean.py",
    "ux75_old_project.npa": "tests/test_ux7_report_format.py",
}
# a whole JSON string that is an absolute path, or a file path written inside Power Query M
ABSOLUTE = re.compile(r'^(?:/(?:private|Users|tmp|var|home|Volumes)/|[A-Za-z]:\\)|File\.Contents\("(?:/|[A-Za-z]:)')


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _fixtures_with_absolute_paths(folder: Path) -> set[str]:
    found = set()
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if path.suffix != ".json" and any(ABSOLUTE.search(text) for text in _strings(document)):
            found.add(path.relative_to(folder).as_posix())
    return found


def test_no_fixture_holds_an_absolute_path_the_app_would_open():
    assert _fixtures_with_absolute_paths(FIXTURES) == set(OVERWRITTEN_BY_THEIR_TEST)
    for fixture, test_file in OVERWRITTEN_BY_THEIR_TEST.items():
        assert fixture in (ROOT / test_file).read_text(encoding="utf-8"), f"{test_file} no longer uses {fixture}"


def test_the_path_check_sees_a_planted_fixture(tmp_path):
    (tmp_path / "new.npa").write_text(json.dumps({"data_sources": [{"path": "/private/tmp/gone/a.csv"}]}), "utf-8")
    (tmp_path / "query.npa").write_text(json.dumps({"m": 'File.Contents("/Volumes/x/a.csv")'}), "utf-8")
    (tmp_path / "clean.npa").write_text(json.dumps({"data_sources": [{"path": "a.csv"}]}), "utf-8")
    assert _fixtures_with_absolute_paths(tmp_path) == {"new.npa", "query.npa"}


# ---- the leak check, run on planted leaks in a child pytest ----

PLANTED = '''
import os, threading
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication(["planted"])
KEPT = []

def test_before():
    pass

def test_leaves_a_window():
    window = QWidget(); window.setWindowTitle("planted window"); window.show(); KEPT.append(window)

def test_leaves_a_timer():
    timer = QTimer(); timer.setObjectName("planted timer"); timer.start(60000); KEPT.append(timer)

def test_leaves_a_thread():
    threading.Thread(target=threading.Event().wait, name="planted thread", daemon=True).start()

def test_leaves_a_cursor():
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

def test_leaves_the_environment_and_folder(tmp_path):
    os.environ["PLANTED_VARIABLE"] = "1"
    os.chdir(tmp_path)

def test_leaves_an_application_setting():
    app.setStyleSheet("QWidget { color: red; }")

def test_last():
    pass
'''

NEXT_FILE = '''
import os
from PySide6.QtWidgets import QApplication

def test_the_next_file_starts_clean():
    assert QApplication.overrideCursor() is None
    assert "PLANTED_VARIABLE" not in os.environ
    assert not [w for w in QApplication.topLevelWidgets() if w.isVisible()]
    assert QApplication.instance().styleSheet() == ""
'''

SHARED = '''
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication(["shared"])

class TestSharesOneWindow:
    @pytest.fixture(scope="class")
    def window(self):
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("SHARED_VARIABLE", "1")
            window = QWidget(); window.show()
            timer = QTimer(window); timer.start(60000)
            yield window
            window.hide()
            timer.stop()

    def test_one(self, window):
        assert window.isVisible()

    def test_two(self, window):
        assert window.isVisible()
'''


def _child(tmp_path, mode: str, files: dict[str, str]):
    (tmp_path / "pytest.ini").write_text("[pytest]\n", "utf-8")
    for name, text in files.items():
        (tmp_path / name).write_text(text, "utf-8")
    report = tmp_path / "leaks.jsonl"
    env = dict(os.environ, PYTHONPATH=str(ROOT), QT_QPA_PLATFORM="offscreen", LEAK_CHECK=mode, LEAK_REPORT=str(report))
    env.pop("PYTEST_XDIST_WORKER", None)
    env.pop("PYTEST_ADDOPTS", None)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.leak_check", "-p", "no:cacheprovider", "-v", *sorted(files)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
    )
    lines = [json.loads(line) for line in report.read_text("utf-8").splitlines()] if report.exists() else []
    return run, lines


WANT = {
    ("window", "planted window", "test_leaves_a_window"),
    # timers are only looked for when the file ends, so the line names its last test
    ("timer", "planted timer", "test_last"),
    ("thread", "planted thread", "test_leaves_a_thread"),
    ("cursor", "WaitCursor", "test_leaves_a_cursor"),
    ("environ", "PLANTED_VARIABLE", "test_leaves_the_environment_and_folder"),
    ("cwd", "working folder", "test_leaves_the_environment_and_folder"),
    # application settings are compared when the file ends, so the line names its last test
    ("settings", "styleSheet", "test_last"),
}


def _named(lines):
    return {(line["kind"], line["name"].split(" | ")[-1], line["test"].split("::")[-1]) for line in lines}


def test_record_names_each_planted_leak_fails_nothing_and_cleans_up(tmp_path):
    run, lines = _child(tmp_path, "record", {"test_a_planted.py": PLANTED, "test_b_next.py": NEXT_FILE})
    assert run.returncode == 0, run.stdout[-3000:]
    # the user's stored settings are shared with every other process (parallel workers write them): not planted here
    lines = [line for line in lines if not line["name"].startswith("stored ")]
    assert _named(lines) == WANT, lines
    assert len(lines) == len(WANT)
    assert {(line["file"], line["worker"]) for line in lines} == {("test_a_planted.py", "main")}


def test_strict_gives_the_leaving_test_an_error_with_the_name(tmp_path):
    run, _ = _child(tmp_path, "strict", {"test_a_planted.py": PLANTED, "test_b_next.py": NEXT_FILE})
    assert run.returncode == 1, run.stdout[-3000:]
    assert "ERROR test_a_planted.py::test_leaves_a_cursor" in run.stdout, run.stdout[-3000:]
    assert "ERROR test_a_planted.py::test_leaves_the_environment_and_folder" in run.stdout
    # window, timer and thread are reported when the file ends, so its last test carries the error
    assert "ERROR test_a_planted.py::test_last" in run.stdout
    for name in ("planted window", "planted timer", "planted thread", "test_a_planted.py::test_leaves_a_thread"):
        assert name in run.stdout
    assert "test_b_next.py::test_the_next_file_starts_clean PASSED" in run.stdout


def test_a_file_whose_class_shares_one_window_is_quiet(tmp_path):
    run, lines = _child(tmp_path, "strict", {"test_shared.py": SHARED})
    assert run.returncode == 0, run.stdout[-3000:]
    assert lines == []


def test_strict_is_the_default(tmp_path):
    run, _ = _child(tmp_path, "", {"test_a_planted.py": PLANTED})
    assert run.returncode == 1, run.stdout[-3000:]
    assert "planted window" in run.stdout


def test_off_looks_at_nothing(tmp_path):
    run, lines = _child(tmp_path, "off", {"test_a_planted.py": PLANTED})
    assert run.returncode == 0, run.stdout[-3000:]
    assert lines == []


def test_the_look_after_each_test_does_not_scan_every_object(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from tests import leak_check

    app = QApplication.instance() or QApplication(["note"])  # without one there is no scan to skip
    scans = []
    monkeypatch.setattr(leak_check.gc, "get_objects", lambda: scans.append(1) or [])
    leak_check._Watch().note(SimpleNamespace(nodeid="test_x.py::test_y"))
    assert app is not None and scans == []


# ---- the known list, and the store the tests write ----

def test_every_known_leak_has_a_reason_and_still_leaks(tmp_path):
    from tests.leak_check import known_leaks

    for number, (file, kind) in enumerate(known_leaks()):
        report = tmp_path / f"{number}.jsonl"
        env = dict(os.environ, LEAK_CHECK="record", LEAK_REPORT=str(report))
        env.pop("PYTEST_XDIST_WORKER", None)
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", file],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
        lines = report.read_text("utf-8").splitlines() if report.exists() else []
        assert kind in {json.loads(line)["kind"] for line in lines}, f"{file} no longer leaks a {kind}: remove it"


def test_a_known_line_without_a_reason_is_refused(tmp_path):
    from tests.leak_check import known_leaks

    (tmp_path / "known.txt").write_text("# comment\ntests/test_a.py | window |\n", "utf-8")
    with pytest.raises(ValueError):
        known_leaks(tmp_path / "known.txt")


def test_a_test_writes_a_settings_store_of_its_own():
    from analytics_studio.recent_sources import RecentSourcesStore

    path = RecentSourcesStore()._settings.fileName()
    assert path == os.environ["ANALYTICS_STUDIO_SETTINGS_FILE"] and path.endswith("settings.ini")
