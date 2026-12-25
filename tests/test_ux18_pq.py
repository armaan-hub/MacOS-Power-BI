"""UX18.1 (OI-322): Change type without a culture reads the text dates Power BI read.

Expected values come from the saved answers in tests/pq_convert_answers.json (never from the code under test). A text
without a year stays an error cell.
NEEDS-PBI-CHECK: does a date text without a year take the current year, or a fixed one?
"""

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.transformations import TransformationError, apply_transformations, is_cell_error

ANSWERS = {
    (e["target"], e["text"]): e
    for e in json.loads(Path(__file__).with_name("pq_convert_answers.json").read_text(encoding="utf-8"))
}
NUMERIC = ["2026/01/05", "2026.01.05", "2026 01 05", "2026-1-5", "2026-01", "05-01-2026", "05.01.2026", "05/01/26",
           "1/5/26"]
NAMED = ["5 Jan 2026", "5 January 2026", "5-Jan-2026", "Jan-05-2026", "January 5, 2026", "Monday, January 5, 2026"]
YEARLESS = ["Jan 5", "1/2", "3/9", "Mar 9", "12-Mar"]


def _convert(value, type_name):
    source = ImportCandidate("inline", ["Value"], [{"Value": value}], {}, [])
    return apply_transformations(source, [{"op": "convert_type", "column": "Value", "type": type_name}]).rows[0]["Value"]


def _saved(type_name, text):
    entry = ANSWERS[(type_name, text)]
    assert entry["power_bi"] == "value"
    parsed = (date if type_name == "date" else datetime).fromisoformat(entry["value"][:10 if type_name == "date" else 19])
    return parsed


@pytest.mark.parametrize("type_name", ["date", "datetime"])
@pytest.mark.parametrize("text", NUMERIC + NAMED)
def test_oi322_text_date_equals_the_saved_answer(type_name, text):
    assert _convert(text, type_name) == _saved(type_name, text)


@pytest.mark.parametrize("text", ["Jan 5 2026", "JAN 5 2026", "Sep 5 2026"])
def test_oi322_month_name_first_reads_as_date_time_too(text):
    assert _convert(text, "datetime") == _saved("datetime", text)


def test_oi322_year_alone_is_a_date_but_not_a_date_time():
    assert _convert("2026", "date") == _saved("date", "2026")
    assert isinstance(_convert("2026", "datetime"), PowerQueryCellError)


@pytest.mark.parametrize("type_name", ["date", "datetime"])
@pytest.mark.parametrize("text", YEARLESS)
def test_oi322_date_without_a_year_stays_an_error(type_name, text):
    assert isinstance(_convert(text, type_name), PowerQueryCellError)


@pytest.mark.parametrize("type_name", ["date", "datetime"])
@pytest.mark.parametrize("value", [2026, "sept 5 2026", "31-12-2024", "13/01/26", "05/01/27", "1/1/50", "5-Jan-24", "2026-005", "45296"])
def test_oi322_what_stays_an_error(type_name, value):
    # a number is no text date; a two-digit year that was never measured (27) is not guessed
    assert isinstance(_convert(value, type_name), PowerQueryCellError)


def test_oi327_refresh_status_does_not_deny_headers_the_steps_promote(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    app = QApplication.instance() or QApplication(["Analytics Studio tests"])
    book = openpyxl.Workbook()
    book.active.title = "Sales"
    for row in (["Item", "Value"], ["a", 1], ["b", 2]):
        book.active.append(row)
    path = tmp_path / "source.xlsx"
    book.save(path)

    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    raw = parse_file(path, options={"sheet_name": "Sales", "header_row": None, "raw_rows": True})
    assert controller._commit_import(path, raw)
    source = controller._project["data_sources"][0]
    source["transform_steps"] = [{"op": "promote_headers"}]

    controller.refresh_source()
    assert controller.statusMessage == "Refreshed source.xlsx"
    controller.refresh_all_sources()
    assert "not promoted" not in controller.statusMessage

    # a table that keeps its raw rows still says so
    controller._project["data_sources"][0]["transform_steps"] = []
    controller.refresh_source()
    assert "headers are not promoted" in controller.statusMessage


_UX18 = {e["id"]: e["pbi"] for e in json.loads(Path(__file__).with_name("pq_ux18_answers.json").read_text(encoding="utf-8"))}


def _saved_text(key):
    return _UX18[key].removeprefix('V:text:"')[:-1]


@pytest.mark.parametrize("key, start, end", [("ux18_1", "a", "a"), ("ux18_2", "a", "z"), ("ux18_3", "q", "a")])
def test_ux18_text_between_delimiters_equals_the_saved_answer(key, start, end):
    source = ImportCandidate("inline", ["Value"], [{"Value": "say hi"}], {}, [])
    step = {"op": "extract_text_between_delimiters", "column": "Value", "start_delimiter": start,
            "end_delimiter": end, "start_occurrence": 0, "end_occurrence": 0}
    assert apply_transformations(source, [step]).rows[0]["Value"] == _saved_text(key)


def _large_table_matches_the_small_one(tmp_path, cells, type_name):
    from tests.test_pq_plan_convert_types import convert, engine_cells, make_store, run

    store, headers = make_store(tmp_path, cells)
    try:
        got = run(store, headers, convert("v", type_name))
    finally:
        store.close()
    assert got == engine_cells(headers, cells, convert("v", type_name))
    return got


@pytest.mark.parametrize("type_name", ["date", "datetime"])
@pytest.mark.parametrize("cells", [
    ["2026-01-05", "2026/01/06", "2024"],
    ["2026-01-05", "2026-1-5", "5 Jan 2026", "3/9", "x"],
])
def test_oi322_change_type_still_applies_on_a_large_table(tmp_path, type_name, cells):
    got = _large_table_matches_the_small_one(tmp_path, cells, type_name)
    assert got[1] is not None  # the text date is converted, not blanked


def test_oi322_many_text_dates_on_a_large_table(tmp_path):
    # more than CONVERT_JOIN_ABOVE distinct cells: the plan joins the answers
    cells = [f"{year}/{month:02d}/{day:02d}" for year in range(2022, 2026) for month in range(1, 13) for day in range(1, 29)]
    assert None not in _large_table_matches_the_small_one(tmp_path, cells, "date")


def _saved_ids():
    import re

    return re.findall(r'text:"(\d+)"', _UX18["ux18_4"].split("rows=")[1])


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("op", ["sort_rows", "sort_rows_by_columns"])
def test_ux18_text_column_of_digits_sorts_as_text(op, direction):
    source = ImportCandidate("inline", ["Id"], [{"Id": v} for v in ["1", "10", "3", "0042"]], {}, [])
    step = ({"op": op, "column": "Id", "direction": direction} if op == "sort_rows"
            else {"op": op, "sorts": [{"column": "Id", "direction": direction}]})
    rows = apply_transformations(source, [step], initial_types={"Id": "text"}).rows
    expected = _saved_ids()  # ascending, as answered; descending is its mirror
    assert [r["Id"] for r in rows] == (expected if direction == "asc" else expected[::-1])


def test_ux18_number_typed_column_still_sorts_as_numbers():
    source = ImportCandidate("inline", ["Id"], [{"Id": v} for v in ["1", "10", "3"]], {}, [])
    rows = apply_transformations(source, [{"op": "sort_rows", "column": "Id", "direction": "asc"}],
                                 initial_types={"Id": "whole_number"}).rows
    assert [r["Id"] for r in rows] == ["1", "3", "10"]


def test_ux18_store_plan_sorts_a_text_column_as_text():
    from analytics_studio.store.pq_plan import PlanSql, plan_step

    duckdb = pytest.importorskip("duckdb")
    plan = plan_step("t", ["Id"], {"op": "sort_rows", "column": "Id", "direction": "asc"}, text_sort=True)
    assert isinstance(plan, PlanSql)
    con = duckdb.connect()
    con.execute('CREATE TABLE t AS SELECT * FROM (VALUES (\'1\', 0), (\'10\', 1), (\'3\', 2), (\'0042\', 3)) v("Id", "__rn")')
    assert [r[0] for r in con.execute(plan.select_sql).fetchall()] == _saved_ids()


def test_ux18_pivot_puts_the_empty_text_key_first_and_sum_over_text_is_an_error():
    """Saved answer ux18_data/pbi_answers/UX18_1_typed_3: empty-text Date first; Sum over the text Id is an error."""
    rows = [{"Date": d, "Product": p, "Id": i} for d, p, i in [
        ("2026-03-07", "P-01", "1"), ("07/03/2026", "P-02", "0042"), ("", "RedWidget42", "4")]]
    source = ImportCandidate("inline", ["Date", "Product", "Id"], rows, {}, [])
    step = {"op": "pivot_column", "attribute_column": "Product", "value_column": "Id", "aggregation": "sum"}
    out = apply_transformations(source, [step], initial_types={"Date": "text", "Product": "text", "Id": "text"}).rows
    assert [r["Date"] for r in out] == ["", "07/03/2026", "2026-03-07"]
    assert is_cell_error(out[0]["RedWidget42"]) and is_cell_error(out[2]["P-01"])
    assert out[0]["P-01"] is None


def _trig_saved(name):
    """(input, Power BI's value) for every finite saved input of a function in pq_math1_answers.json."""
    import math
    import re

    pairs = []
    for entry in json.loads(Path(__file__).with_name("pq_math1_answers.json").read_text(encoding="utf-8")):
        if not entry["id"].startswith(name + "_"):
            continue
        for x, y in re.findall(r'list:\[text:"(-?[\d.E+-]+)",text:"(-?[\d.E+-]+)"\]', entry["answer"]):
            x, y = float(x), float(y)
            if math.isfinite(x) and (name == "atan" or abs(x) <= 2 ** 30):
                pairs.append((x, y))
    return pairs


@pytest.mark.parametrize("name", ["sin", "cos", "tan", "atan"])
@pytest.mark.parametrize("add", [False, True])
def test_ux18_trig_command_is_within_16_ulp_of_every_saved_answer(name, add):
    import math
    from decimal import Decimal

    pairs = _trig_saved(name)
    assert len(pairs) > 20
    source = ImportCandidate("inline", ["N"], [{"N": Decimal(repr(x))} for x, _ in pairs] + [{"N": None}], {}, [])
    key = "number_" + name
    step = ({"op": "add_custom_column", "name": "R", "expression": f"Number.{name.title()}([N])", "command": key,
             "output_type": "decimal_number"} if add
            else {"op": "transform_column_function", "column": "N", "function": key, "args": []})
    typed = {"op": "transform_column_types", "columns": [["N", "decimal_number"]]}
    rows = apply_transformations(source, [typed, step]).rows
    out = [r["R" if add else "N"] for r in rows]
    assert out[-1] is None
    for (x, want), got in zip(pairs, out):
        assert abs(float(got) - want) <= 16 * math.ulp(want), (x, got, want)


@pytest.mark.parametrize("key", ["number_sin", "number_cos", "number_tan"])
def test_ux18_trig_command_still_refuses_above_two_to_the_thirty(key):
    source = ImportCandidate("inline", ["N"], [{"N": 1}, {"N": 3.3e14}], {}, [])
    step = {"op": "transform_column_function", "column": "N", "function": key, "args": []}
    with pytest.raises(TransformationError, match="cannot be reproduced exactly"):
        apply_transformations(source, [{"op": "transform_column_types", "columns": [["N", "decimal_number"]]}, step])


_NONFINITE = [("exp", "Number.Exp", 710, "Infinity"), ("ln", "Number.Ln", 0, "-Infinity"), ("ln", "Number.Ln", -1, "NaN"),
              ("log10", "Number.Log10", 0, "-Infinity"), ("sqrt", "Number.Sqrt", -1, "NaN"),
              ("factorial", "Number.Factorial", 171, "Infinity"), ("acos", "Number.Acos", 2, "NaN"),
              ("asin", "Number.Asin", -2, "NaN")]


@pytest.mark.parametrize("name,m,cell,want", _NONFINITE)
@pytest.mark.parametrize("add", [False, True])
def test_ux18_scientific_command_keeps_all_rows_and_shows_nan_or_infinity(name, m, cell, want, add):
    """tests/pq_math1_answers.json: Power BI shows the value, the other rows are computed."""
    good = 0 if name == "asin" else 1  # asin and acos still refuse most ordinary inputs (not this row)
    source = ImportCandidate("inline", ["N"], [{"N": good}, {"N": cell}, {"N": None}], {}, [])
    key = "number_" + name
    typed = {"op": "transform_column_types", "columns": [["N", "decimal_number"]]}
    step = ({"op": "add_custom_column", "name": "R", "expression": f"{m}([N])", "command": key,
             "output_type": "decimal_number"} if add
            else {"op": "transform_column_function", "column": "N", "function": key, "args": []})
    rows = apply_transformations(source, [typed, step]).rows
    got = [r["R" if add else "N"] for r in rows]
    assert str(got[1]) == want and got[2] is None and got[0].is_finite()


@pytest.mark.parametrize("vtype,wells", [
    ("ribbon", [("X-axis", "Cat"), ("Legend", "Sub")]),
    ("funnel", [("X-axis", "Cat"), ("X-axis", "Sub")]),
    ("waterfall", [("X-axis", "Cat"), ("Breakdown", "Sub")]),
    ("treemap", [("X-axis", "Cat"), ("Legend", "Sub")]),
])
def test_ux18_chart_export_with_a_split_keeps_every_value_column(vtype, wells, tmp_path):
    """OI-293: the rows a table of the same fields shows (plain Python on the file)."""
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication, QMessageBox

    from analytics_studio import file_import
    from analytics_studio.controller import StudioController

    app = QApplication.instance() or QApplication(["ux18"])
    (tmp_path / "t.csv").write_text("Cat,Sub,Sales,Cost\na,x,1234567.5,2\na,y,3,4\nb,x,5,\n")
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "data")
    with patch.object(QMessageBox, "critical", lambda *args: None):
        assert controller._commit_import(tmp_path / "t.csv", file_import.parse_file(tmp_path / "t.csv"))
    controller.setActivePage(0)
    controller.add_visual(vtype, "v", 20, 20, 300, 200)
    controller.selectVisual("v")
    for well, field in [*wells, ("Y-axis", "Sales"), ("Y-axis", "Cost")]:
        controller.add_field_to_well(well, field)
    before = json.dumps(controller._active_page()["visuals"])
    assert controller.export_visual_data_path("v", tmp_path / "o.csv"), controller.statusMessage
    assert (tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines() == [
        "Cat,Sub,Sales,Cost", "a,x,1234567.5,2", "a,y,3,4", "b,x,5,"]
    assert json.dumps(controller._active_page()["visuals"]) == before
