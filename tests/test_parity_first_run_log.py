"""The gate keeps the full text of its first parallel pytest run, so a failure that passes on re-run is not lost."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import parity_check

FIRST_RUN = (
    "....F...\n"
    "=================================== FAILURES ===================================\n"
    "______ test_menu ______\n"
    "E   AssertionError: headerColumnMenu.opened never became True\n"
    "=========================== short test summary info ============================\n"
    "FAILED tests/test_demo.py::test_menu - AssertionError: headerColumnMenu.opened never became True\n"
    "1 failed, 7 passed in 1.23s\n"
)


class FakeSuite:
    def __init__(self, text: str, returncode: int) -> None:
        self.log = io.StringIO(text)
        self.returncode = returncode

    def wait(self) -> int:
        return self.returncode


def _rerun(monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str) -> None:
    monkeypatch.setattr(parity_check.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=stdout))


def _logs(folder: Path) -> list[Path]:
    return sorted(folder.glob("pytest_first_run_*.log"))


def test_a_test_that_passes_on_rerun_is_flaky_not_failed_and_the_first_run_is_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    _rerun(monkeypatch, 0, "1 passed\n")
    assert parity_check._finish_pytest(FakeSuite(FIRST_RUN, 1), {}) == []
    saved = _logs(tmp_path)
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == FIRST_RUN
    out = capsys.readouterr().out
    assert f"pytest: first-run output saved to {saved[0]}" in out
    assert "passed when re-run alone: tests/test_demo.py::test_menu" in out


def test_a_test_that_fails_again_still_fails_and_the_first_run_is_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    _rerun(monkeypatch, 1, "FAILED tests/test_demo.py::test_menu - boom\n1 failed\n")
    assert parity_check._finish_pytest(FakeSuite(FIRST_RUN, 1), {}) == ["pytest failed: tests/test_demo.py::test_menu"]
    assert [p.read_text(encoding="utf-8") for p in _logs(tmp_path)] == [FIRST_RUN]


def test_a_suite_failure_without_test_ids_is_still_a_failure_and_is_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    text = "collection crashed\n"
    assert parity_check._finish_pytest(FakeSuite(text, 2), {}) == ["pytest suite failed (no test ids found in its output)"]
    assert [p.read_text(encoding="utf-8") for p in _logs(tmp_path)] == [text]


def test_a_green_run_writes_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    assert parity_check._finish_pytest(FakeSuite("8 passed in 1s\n", 0), {}) == []
    assert _logs(tmp_path) == []


def test_without_the_env_var_the_system_temp_folder_is_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PARITY_LOG_DIR", raising=False)
    monkeypatch.setattr(parity_check.tempfile, "gettempdir", lambda: str(tmp_path))
    _rerun(monkeypatch, 0, "1 passed\n")
    assert parity_check._finish_pytest(FakeSuite(FIRST_RUN, 1), {}) == []
    assert [p.read_text(encoding="utf-8") for p in _logs(tmp_path)] == [FIRST_RUN]


def test_a_folder_that_cannot_be_written_does_not_change_the_gate_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("PARITY_LOG_DIR", str(blocker))
    _rerun(monkeypatch, 1, "FAILED tests/test_demo.py::test_menu - boom\n")
    assert parity_check._finish_pytest(FakeSuite(FIRST_RUN, 1), {}) == ["pytest failed: tests/test_demo.py::test_menu"]
    assert "first-run output could not be saved" in capsys.readouterr().out
