"""UX29.A2: checks on the test tools themselves (OI-742, OI-434)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from tools import chart_option_hunt as charts

WANT = {"x": 2, "y": 1, "": 1}


def test_oi742_a_plus_n_more_count_that_is_too_high_is_a_finding():
    drawn = {"x": 2, "y": 1}
    assert charts.check_panel_points(drawn, WANT, 1) == []  # the third panel is in "+1 more"
    assert charts.check_panel_points(drawn, WANT, 5) == ["a panel count is wrong: 2 drawn and +5 more, expected 3 panels"]
    assert charts.check_panel_points(drawn, WANT, 0) == ["a panel is missing: 2 drawn and +0 more, expected 3 panels"]


@pytest.mark.parametrize("fault,code", [("planted fault", 1), ("", 0)])
def test_oi742_the_path_import_script_exits_1_on_a_fail(monkeypatch, capsys, fault, code):
    from tests import test_ux26_b1_path_import as script

    monkeypatch.setattr(script, "check_e", lambda *_a: fault)
    monkeypatch.setattr(script, "check_m", lambda *_a: "")
    run = lambda *_a: {"want": {"cannot_ask": {}}, "E": None, "M": None}  # noqa: E731
    assert script.main(["csv-none-Qty"], run=run, pool=ThreadPoolExecutor) == code
    assert f"E {{'PASS': {1 - code}, 'FAIL': {code}" in capsys.readouterr().out
