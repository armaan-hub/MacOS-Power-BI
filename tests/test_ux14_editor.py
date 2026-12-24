"""UX14.4: the gate's re-run claims, the quit tool, Duration cells, the Power Query editor and the Model view."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tools import parity_check

# ----------------------------------------------------------------------------------------------------------- OI-237

SPACED = 'tests/test_demo.py::test_name[["__rn" + 0]]'
OTHER = "tests/test_demo.py::test_other[a - b]"


class _Suite:
    def __init__(self, text: str) -> None:
        import io

        self.log, self.returncode = io.StringIO(text), 1

    def wait(self) -> int:
        return self.returncode


def test_a_failed_id_is_kept_whole_up_to_the_dash() -> None:
    output = f"FAILED {SPACED} - AssertionError: x - y\nFAILED {OTHER} - boom\nERROR tests/test_demo.py::test_plain\n"
    assert parity_check._failed_test_ids(output) == [SPACED, OTHER, "tests/test_demo.py::test_plain"]


@pytest.mark.parametrize("returncode, rerun", [(4, "no tests ran in 0.01s\n"), (0, "1 skipped in 0.01s\n")],
                         ids=["not_collected", "skipped"])
def test_a_rerun_that_did_not_run_the_test_claims_nothing(monkeypatch, tmp_path, capsys, returncode, rerun) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(parity_check.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=rerun))
    failures = parity_check._finish_pytest(_Suite(f"FAILED {SPACED} - boom\n1 failed\n"), {})
    assert "passed when re-run alone" not in capsys.readouterr().out
    assert failures, "a test nobody re-ran is still a failure"


def test_only_the_ids_whose_rerun_passed_are_called_flaky(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("PARITY_LOG_DIR", str(tmp_path))
    rerun = f"PASSED {SPACED}\nFAILED {OTHER} - boom\n1 failed, 1 passed\n"
    monkeypatch.setattr(parity_check.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=rerun))
    failures = parity_check._finish_pytest(_Suite(f"FAILED {SPACED} - a\nFAILED {OTHER} - b\n"), {})
    assert failures == [f"pytest failed: {OTHER}"]
    assert f"passed when re-run alone: {SPACED}\n" in capsys.readouterr().out
