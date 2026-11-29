"""The gate must survive first-run output that cannot be written as UTF-8 and must leave no partial file."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import parity_check


def _files(folder: Path) -> list[Path]:
    return sorted(folder.glob("pytest_first_run_*.log"))


def test_a_lone_surrogate_in_the_output_is_not_saved_and_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    assert parity_check._save_first_run_output("FAILED tests/test_demo.py::test_x - bad \ud800 text\n") is None
    assert _files(tmp_path) == []


def test_plain_output_is_still_saved_in_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    text = "FAILED tests/test_demo.py::test_x - café\n"
    saved = parity_check._save_first_run_output(text)
    assert saved is not None and saved.read_text(encoding="utf-8") == text
    assert _files(tmp_path) == [saved]


def test_the_log_folder_being_a_file_still_returns_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("PARITY_LOG_DIR", str(blocker))
    assert parity_check._save_first_run_output("FAILED x\n") is None
