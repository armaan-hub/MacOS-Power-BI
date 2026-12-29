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


class _Ref:
    headers = ["Category", "Value1", "Value2"]

    def py_total(self, col):
        return {"Value1": 60.0, "Value2": 6.0}[col]


def _total_check(type_id, exported):
    """ChartHunt._check_drawn_total on a given export: (differences, what it noted)."""
    hunt = charts.ChartHunt.__new__(charts.ChartHunt)
    hunt._try_export = lambda *_a: exported
    references, diffs = {}, []
    hunt._check_drawn_total({"id": "S1", "type": type_id, "part": "S", "option_or_shape": "H3", "shape": "H3"},
                            _Ref(), [], references, diffs)
    return diffs, references["drawn_total"]


CLEAN = [["Category", "Value1"], ["a", "10"], ["b", "20.0"], ["c", "30"], ["d", ""]]


@pytest.mark.parametrize("type_id", ["column", "stackedBar", "line", "pie", "funnel", "treemap", "map", "multiRowCard"])
def test_oi434_the_drawn_points_add_up_to_the_rows(type_id):
    diffs, note = _total_check(type_id, CLEAN)
    assert diffs == [] and note == {"Value1": 60.0}
    wrong = [list(row) for row in CLEAN]
    wrong[2][1] = "21"  # one planted wrong point
    assert _total_check(type_id, wrong)[0] == ["total of the drawn Value1 points is 61, the rows add up to 60"]


def test_oi434_a_type_without_a_meaningful_sum_says_so_and_nothing_is_invented():
    for type_id in ("scatter", "bar100", "column100", "area100"):
        diffs, note = _total_check(type_id, CLEAN)
        assert diffs == [] and note.startswith("not totalled: ")
    assert _total_check("column", None) == ([], "not totalled: Export data gave no file")


def test_oi434_a_wrong_point_of_one_is_found_in_a_total_of_millions():
    class Big(_Ref):
        def py_total(self, col):
            return 1430248.48

    hunt = charts.ChartHunt.__new__(charts.ChartHunt)
    hunt._try_export = lambda *_a: [["Category", "Value1"], ["a", "1430000"], ["b", "249.48"]]
    references, diffs = {}, []
    hunt._check_drawn_total({"id": "S1", "type": "column"}, Big(), [], references, diffs)
    assert diffs == ["total of the drawn Value1 points is 1430249.48, the rows add up to 1430248.48"]


def test_oi434_the_ux18_1_slice_judges_every_date_and_duration_command():
    from tools import pq_ribbon_hunt as pq

    checklist = [{"id": i, "place": p, "command": c} for i, p, c in (
        ("R008", "Home", "Data Type: Any > Date"), ("S05", "step right-click", "Insert Step After"), ("R001", "Home", "Close & Apply"),
        ("R065", "Transform", "Date > Date Only"), ("R092", "Transform", "Duration > Total Seconds"),
        ("R150", "Add Column", "Date > Date Only"), ("R133", "Transform", "Time > Hour"))]
    assert [line["id"] for line in pq.select_lines(checklist, "UX18.1")] == ["R008", "S05", "R065", "R092", "R150"]
    assert [line["id"] for line in pq.select_lines(checklist, "R001,R133")] == ["R001", "R133"]
    assert pq.select_lines(checklist, None) == checklist
    for line in checklist[3:6]:  # nothing is compared for them: a clean run is DRIVEN-UNCHECKED, never PASS
        status, _why = pq.final_status({"formula": "= x"}, pq.recipe_for(line), pq.family_of(line))
        assert status == "DRIVEN-UNCHECKED"
