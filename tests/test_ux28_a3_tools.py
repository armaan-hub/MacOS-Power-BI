"""UX28.A3: the test and hunt tools see what they are meant to see. Synthetic snapshot text only; no app."""
from types import SimpleNamespace

from tools import pq_ribbon_hunt as pq

LIMIT = "The appended table exceeds the 500,000-cell limit."
DIALOG = "\n".join(['QDialog#appendDialog "Append"', 'QLabel#count "No append preview is available."', f'QLabel#error "{LIMIT}"',
                    'QPushButton "OK" disabled'])


def test_oi469_stay_disabled_reason_keeps_the_limit_sentence():
    assert LIMIT in pq.Hunt.disabled_reason(DIALOG)
    assert pq.Hunt.disabled_reason('QLabel "Append two queries."') == []


def test_oi469_open_dialog_text_keeps_the_limit_sentence():
    hunt = SimpleNamespace(d=None, common=SimpleNamespace(text_of=lambda _d: DIALOG))
    assert LIMIT in pq.Hunt.dialog_text(hunt)


def test_oi468_a_scatter_panel_missing_altogether_is_a_finding():
    from tools import chart_option_hunt as charts

    rows = [{"Sub": s, "Cat": c, "X": "1", "Y": "2"} for s, c in (("x", "a"), ("x", "b"), ("y", "a"), ("", "a"))]
    want = charts.scatter_panel_points(rows, "Sub", "Cat", "X", "Y")  # x: 2, y: 1, blank: 1
    assert charts.check_panel_points({"x": 2, "y": 1, "(Blank)": 1}, want) == []
    assert charts.check_panel_points({"x": 2, "y": 1}, want, 1) == []  # the third one is in "+1 more"
    assert charts.check_panel_points({"x": 2, "(Blank)": 1}, want) == ["a panel is missing: 2 drawn and +0 more, expected 3 panels"]


def test_oi434_full_dates_are_not_compared_with_years():
    from tools import chart_option_hunt as charts

    assert charts.shows_years(["2025", "2026", ""])
    assert not charts.shows_years(["2025-03-07", "2026-01-15"])
    assert not charts.shows_years([])


def test_oi434_a_map_click_filters_rows_not_the_helper_table_categories():
    from tools import chart_option_hunt as charts

    rows = [{"Country": "AU", "Category": "a", "Value1": "1.5"}, {"Country": "AU", "Category": "b", "Value1": "2"},
            {"Country": "JP", "Category": "a", "Value1": "4"}]
    assert charts.check_picked_rows([["a", "1.50"], ["b", "2.00"]], rows, "Country", ["AU"]) == []
    assert charts.check_picked_rows([["a", "5.50"], ["b", "2.00"]], rows, "Country", ["AU", "JP"]) == []
    assert charts.check_picked_rows([["a", "5.50"], ["b", "2.00"]], rows, "Country", ["AU"]) == ["'a' is 5.5, plain Python 1.5 for AU"]
    assert charts.check_picked_rows([["a", "1.50"]], rows, "Country", ["AU"]) == ["rows ['a'], expected ['a', 'b'] for AU"]


def test_oi434_a_blank_tile_of_a_date_without_a_value_is_no_finding():
    from tools import chart_option_hunt as charts

    rows = [{"Date": "2025-01-23", "Value1": ""}, {"Date": "2025-01-24", "Value1": "3"}]
    items = [{"title": "2025-01-23", "value": "\u2014"}, {"title": "2025-01-24", "value": "\u2014"}, {"title": "1999-01-01", "value": "\u2014"}]
    assert charts.blank_free_items(items, rows, "Date", {"2025-01-24": 3.0}) == items[1:]


def test_oi618_every_large_step_logs_wall_and_judged_time(monkeypatch, tmp_path, capsys):
    from tests.test_ux21_b3_driver_time import _steps

    _steps(monkeypatch, tmp_path, 3.0, [(2.0, 2.0, 0.0)])  # app 3 s, one read of 2 s: far under the limit
    assert "D83 judged table: wall 5.0 s, judged 3.0 s" in capsys.readouterr().out


def test_oi516_each_ux9_picture_folder_belongs_to_one_process(monkeypatch):
    import os

    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))  # the ux9 modules set it at import
    from tests import test_ux9_buttons, test_ux9_charts, test_ux9_report_canvas

    for module in (test_ux9_report_canvas, test_ux9_charts, test_ux9_buttons):
        assert module.PNG_DIR.name.endswith(f"_{os.getpid()}"), module.PNG_DIR


def test_oi506_child_pytests_of_one_worker_do_not_share_a_replay_file(monkeypatch, tmp_path):
    import os

    from tests import test_parity_ledger as ledger

    calls = []
    monkeypatch.setattr(ledger.parity_check, "replay_dax", lambda: calls.append(1) or [])
    monkeypatch.setattr(ledger.parity_check, "replay_tables", lambda: ([], {}, []))
    monkeypatch.setattr(ledger.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("PYTEST_XDIST_TESTRUNUID", "run-one")  # inherited from the worker, as is its mark
    monkeypatch.setenv("AS_XDIST_WORKER_PID", str(os.getpid() + 1))
    monkeypatch.setattr(ledger.os, "getppid", lambda: 7)  # both children have the same parent
    ledger.replay_once_per_run()
    ledger.replay_once_per_run()
    assert len(calls) == 2 and not list(tmp_path.iterdir())


def test_oi410_a_module_that_hangs_at_import_is_stopped_by_the_time_limit(tmp_path):
    from tests.test_ux19_a1_limits import HOOKS, child

    hooks = HOOKS.replace(")", ", pytest_make_collect_report)")
    run = child(tmp_path, "while True:\n    pass\n", hooks=hooks, ANALYTICS_STUDIO_TEST_LIMIT="3")
    kept = "".join(path.read_text("utf-8") for path in (tmp_path / "hangs").glob("hang_*.txt"))
    assert run.returncode != 0 and "test_planted.py | limit 3 s" in kept, kept + run.stdout


def test_oi505_the_driver_slow_line_counts_reads_only_and_an_earlier_read_is_taken_off(monkeypatch, tmp_path, capsys):
    from tests.test_ux21_b3_driver_time import CLICKS, _steps

    _steps(monkeypatch, tmp_path, 8.0, CLICKS)  # app 8 s; probe: 9 s of requests, of which the server read 1 s
    assert "driver slow: table wall 17.0 s, driver 1.0 s, app 8.0 s" in capsys.readouterr().out
    _steps(monkeypatch, tmp_path, 4.0, [(7.0, 7.0, 0.0)], wrong_first=1)  # seen 11 s, earlier read 7 s: judged 4 s
    assert "judged 4.0 s" in capsys.readouterr().out


def test_oi434_a_map_pick_that_never_clears_is_a_finding():
    from tools import chart_option_hunt as charts

    rows = [{"Country": "AU", "Category": "a", "Value1": "1"}, {"Country": "AU", "Category": "b", "Value1": "2"},
            {"Country": "JP", "Category": "a", "Value1": "4"}]
    every, au, both = [("a", "5"), ("b", "2")], [("a", "1"), ("b", "2")], [("a", "5"), ("b", "2")]

    def drive(after_clear):
        states = iter([None, au, after_clear, both])  # first look finds the two cards

        def snapshot(**_kw):
            table = next(states) or every
            cells = [{"objectName": f"tableCell_1_{r}_{c}", "children": [{"class": "QQuickText", "text": text}]}
                     for r, row in enumerate(table) for c, text in enumerate(row)]
            canvas = {"objectName": "chartCanvas_1", "geometry": [0, 0, 10, 10], "drawn": ["mark[AU]@1,1", "mark[JP]@2,2"]}
            return {"tree": [{"objectName": "chartCard_1", "children": [canvas]}, {"objectName": "tableCard_2", "children": cells}]}

        none = lambda *_a, **_kw: None
        hunt = SimpleNamespace(driver=SimpleNamespace(click=none, drag=none, wait=none, snapshot=snapshot))
        ref = SimpleNamespace(headers=["Country", "Category", "Value1"], rows=rows, compare_refs=lambda *_a: [],
                              py_grouped=lambda *_a: {"a": 5.0, "b": 2.0}, dax_grouped=lambda *_a: {})
        cell = {"id": "O199", "option_or_shape": "cross-filter click", "type": "map"}
        return charts.ChartHunt._drive_part_o_option(hunt, cell, "chartCard_1", ref, [], {}, {}, [], [])[:2]

    assert drive(every)[0] == "PASS"
    status, reason = drive(au)  # every category is still listed, only the sums are AU's
    assert status == "FINDING" and "after clear: 'a' is 1.0, plain Python 5.0" in reason
