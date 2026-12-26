"""UX21.B3 OI-435: what made the full gate slow, pinned."""

from __future__ import annotations

import os

from tests import test_parity_ledger as ledger


def test_an_engine_probe_makes_no_numbered_pytest_folder(request) -> None:
    """A numbered folder per test is read again by every later one (25,000 probes in one M file)."""
    assert "tmp_path_factory" not in request.fixturenames and "tmp_path" not in request.fixturenames


def test_the_settings_store_is_still_one_per_test() -> None:
    path = os.environ["ANALYTICS_STUDIO_SETTINGS_FILE"]
    assert os.path.isdir(os.path.dirname(path)) and not os.path.exists(path)


def test_the_saved_answers_are_replayed_once_per_run(monkeypatch, tmp_path) -> None:
    calls = []
    monkeypatch.setattr(ledger.parity_check, "replay_dax", lambda: calls.append("dax") or [{"id": "a"}])
    monkeypatch.setattr(ledger.parity_check, "replay_tables", lambda: ([{"id": "b"}], {"t": "1"}, []))
    monkeypatch.setattr(ledger.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("PYTEST_XDIST_TESTRUNUID", "run-one")
    first, second = ledger.replay_once_per_run(), ledger.replay_once_per_run()
    assert first == second == ([{"id": "a"}, {"id": "b"}], {"t": "1"}) and calls == ["dax"]
    monkeypatch.setenv("PYTEST_XDIST_TESTRUNUID", "run-two")
    ledger.replay_once_per_run()
    assert calls == ["dax", "dax"]  # nothing is kept for another run
    monkeypatch.setattr(ledger.os, "getppid", lambda: 1)  # a child pytest: same inherited run id, another parent
    ledger.replay_once_per_run()
    assert calls == ["dax", "dax", "dax"]
