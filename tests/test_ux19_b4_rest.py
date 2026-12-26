"""UX19.B4: rows where the app answered differently from the saved Power BI answer check (UX19.B2 keys)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio import file_import as F

_app = QApplication.instance() or QApplication([])


def _cells(candidate):
    return [[row[h] for h in candidate.headers] for row in candidate.rows]


def _new_import_options(path):
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    dialog = FileImportPreviewDialog(path, replacing=False)
    try:
        return dict(dialog._current_options())
    finally:
        dialog.close()


# OI-407, keys UX19_B2 batch 4 answers 2 and 3: Csv.Document keeps a ',' line and an empty line as ["",""].
@pytest.mark.parametrize("text, expected", [
    ("n,t\n1,x\n,\n3,z\n,w\n", [["1", "x"], ["", ""], ["3", "z"], ["", "w"]]),
    ("n,t\n1,x\n\n3,z\n", [["1", "x"], ["", ""], ["3", "z"]]),
])
def test_oi407_new_import_keeps_blank_lines(tmp_path, text, expected):
    path = tmp_path / "blank.csv"
    path.write_text(text)
    options = _new_import_options(path)
    loaded = F.parse_file(path, options=options, import_rules=F.IMPORT_RULES_CURRENT)
    assert _cells(loaded) == expected
    assert _cells(F.parse_head(path, options, import_rules=F.IMPORT_RULES_CURRENT)) == expected


def test_oi407_saved_source_without_the_option_loads_as_before(tmp_path):
    path = tmp_path / "blank.csv"
    path.write_text("n,t\n1,x\n,\n\n3,z\n")
    saved = {"delimiter": ",", "encoding": "utf-8-sig", "has_header": True}
    for rules in (1, 2):
        assert _cells(F.parse_file(path, options=saved, import_rules=rules)) == [["1", "x"], ["3", "z"]]


def test_oi407_lines_no_answer_covers_stay_as_before(tmp_path):
    # NEEDS-PBI-CHECK: empty lines before the header or after the last data line.
    path = tmp_path / "ends.csv"
    path.write_text("\nn,t\n1,x\n\n\n")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    assert (loaded.headers, _cells(loaded)) == (["n", "t"], [["1", "x"]])


@pytest.mark.parametrize("text, expected", [
    ("n,t\n1,x\n,,,\n3,z\n", [["1", "x"], ["3", "z"]]),
    ("n,t\n1,x\n,,,\n", [["1", "x"]]),
])
def test_oi407_a_blank_line_wider_than_the_table_adds_no_column(tmp_path, text, expected):
    path = tmp_path / "wide.csv"
    path.write_text(text)
    options = _new_import_options(path)
    for loaded in (F.parse_file(path, options=options, import_rules=F.IMPORT_RULES_CURRENT),
                   F.parse_head(path, options, import_rules=F.IMPORT_RULES_CURRENT)):
        assert (loaded.headers, _cells(loaded)) == (["n", "t"], expected)


# OI-036, key UX19_B2 batch 4 answer 4: Int64 column n, text column t, Fill Down on both -> n 1,1,3,3; t keeps "".
def test_oi036_fill_down_fills_a_blank_number_cell(tmp_path):
    from analytics_studio.transformations import apply_transformations

    path = tmp_path / "blank.csv"
    path.write_text("n,t\n1,x\n,\n3,z\n,w\n")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    step = [{"op": "fill_down", "columns": ["n", "t"]}]
    assert _cells(apply_transformations(loaded, step)) == [["1", "x"], ["1", ""], ["3", "z"], ["3", "w"]]
    up = apply_transformations(loaded, [{"op": "fill_up", "columns": ["n"]}])
    assert [row["n"] for row in up.rows] == ["1", "3", "3", ""]


# OI-392, key UX19_B2 oi392_change: {"", null, " "} to type time -> null, null, null.
def test_oi392_time_of_a_blank_text_cell_is_null():
    from analytics_studio.transformations import apply_transformations

    cand = F.ImportCandidate("csv", ["a"], [{"a": ""}, {"a": None}, {"a": " "}, {"a": "01:30:00"}], {}, [])
    out = apply_transformations(cand, [{"op": "convert_type", "column": "a", "type": "time"}])
    assert [None if row["a"] is None else str(row["a"]) for row in out.rows] == [None, None, None, "01:30:00"]


# OI-392, store side: the SQL mirror of the diff tool takes the same blank forms (the store itself refuses Time).
def test_oi392_store_sql_time_blank_is_null():
    import duckdb

    from tools.pq_store_diff import _convert_null_sql

    sql = f"SELECT {_convert_null_sql('time', 'a')} FROM (VALUES (''), (' '), ('null'), ('01:30:00')) t(a)"
    assert [row[0] for row in duckdb.sql(sql).fetchall()] == [True, True, False, False]


# OI-405, key UX19_B2 oi405_date: "1.4999", "3.2024" -> 4999-01-01, 2024-03-01 in en-US, en-GB and de-DE.
@pytest.mark.parametrize("culture", [None, "en-US", "en-GB", "de-DE"])
def test_oi405_month_dot_year_is_a_date(culture):
    from analytics_studio.transformations import apply_transformations

    cand = F.ImportCandidate("csv", ["a"], [{"a": "1.4999"}, {"a": "3.2024"}], {}, [])
    step = {"op": "convert_type", "column": "a", "type": "date"}
    if culture:
        step = {"op": "convert_type_using_locale", "column": "a", "type": "date", "culture": culture}
    out = apply_transformations(cand, [step])
    assert [str(row["a"]) for row in out.rows] == ["4999-01-01", "2024-03-01"]


# OI-317, keys UX19_B2 oi317_Trim / Clean / Lower / Upper / Proper / Reverse / demoted: a number (also in a column
# that Demote Headers left without a type) gives an Error cell, text is transformed, null stays null.
@pytest.mark.parametrize("op, expected", [
    ("trim_text", "ab cd"), ("clean_text", "  ab cd "), ("lowercase_text", "  ab cd "),
    ("uppercase_text", "  AB CD "), ("proper_case_text", "  Ab Cd "), ("reverse_text", " dc ba  "),
])
def test_oi317_a_text_command_refuses_a_number_cell(tmp_path, op, expected):
    from analytics_studio.power_query_values import is_cell_error
    from analytics_studio.transformations import apply_transformations

    path = tmp_path / "n.csv"
    path.write_text("n,t\n12,  ab cd \n7,x\n")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    demoted = [{"op": "demote_headers"}]
    out = apply_transformations(loaded, demoted + [{"op": op, "column": "Column1"}]).rows
    assert not is_cell_error(out[0]["Column1"])  # the header name is text
    assert [is_cell_error(row["Column1"]) for row in out[1:]] == [True, True]
    assert out[1]["Column1"].message == "We cannot convert the value 12 to type Text."
    text = apply_transformations(loaded, demoted + [{"op": op, "column": "Column2"}]).rows
    assert text[1]["Column2"] == expected


def test_oi317_trim_on_a_number_column_and_text_type_after_demote(tmp_path):
    from analytics_studio.power_query_values import is_cell_error
    from analytics_studio.transformations import apply_transformations

    path = tmp_path / "n.csv"
    path.write_text("n,t\n12,a\n,b\n")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    out = apply_transformations(loaded, [{"op": "trim_text", "column": "n"}]).rows
    assert is_cell_error(out[0]["n"]) and out[1]["n"] is None
    steps = [{"op": "demote_headers"}, {"op": "convert_type", "column": "Column1", "type": "text"},
             {"op": "reverse_text", "column": "Column1"}]
    assert apply_transformations(loaded, steps).rows[1]["Column1"] == "21"
    old = F.parse_file(path, import_rules=2)  # a saved source has no option: as before
    assert apply_transformations(old, [{"op": "trim_text", "column": "n"}]).rows[0]["n"] == "12"


# OI-406, tests/pq_ribbon_hunt_answers.json R059: #time(8,30,0) promoted to a header names the column "8:30 AM".
def test_oi406_a_time_value_names_its_header(tmp_path):
    from analytics_studio.transformations import apply_transformations

    path = tmp_path / "t.csv"
    path.write_text("Id,Start\n1,08:30:00\n2,09:15:00\n")
    steps = [{"op": "promote_headers"}]
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    assert apply_transformations(loaded, steps).headers == ["1", "8:30 AM"]
    assert apply_transformations(F.parse_file(path, import_rules=2), steps).headers == ["1", "08:30:00"]  # saved source


@pytest.mark.parametrize("value", ["00:30:00", "12:00:00", "13:15:00"])
def test_oi406_unmeasured_times_keep_their_name(tmp_path, value):
    from analytics_studio.transformations import apply_transformations

    path = tmp_path / "t.csv"
    path.write_text(f"Id,Start\n1,{value}\n2,09:15:00\n")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    assert apply_transformations(loaded, [{"op": "promote_headers"}]).headers == ["1", value]


# OI-408, keys UX19_B2 oi336_logical, oi099_col and c0607 (ctl3).
def _m_column(script):
    from analytics_studio.transformations import apply_transformations

    source = F.ImportCandidate("csv", ["a"], [{"a": "x"}], {}, [])
    step = {"op": "m_script", "script": script, "source_binding": "q"}
    return [row["a"] for row in apply_transformations(source, [step]).rows]


def test_oi408_text_to_logical_without_a_culture():
    from analytics_studio.power_query_values import is_cell_error

    out = _m_column('let\n    q = #table({"a"}, {{"x"}}),\n    N = #table({"a"}, {{"no"}, {"yes"}, {"0"}, {"No"}, {"false"}}),\n'
                    '    T = Table.TransformColumnTypes(N, {{"a", type logical}})\nin\n    T')
    assert [is_cell_error(value) for value in out[:4]] == [True] * 4
    assert out[4] is False or str(out[4]).casefold() == "false"


def test_oi408_json_document_as_a_column_transform():
    from analytics_studio.power_query_values import is_cell_error

    out = _m_column('let\n    q = #table({"a"}, {{"x"}}),\n    N = #table(type table [a = text], {{"1"}, {"not json"}, {null}}),\n'
                    '    T = Table.TransformColumns(N, {{"a", Json.Document}})\nin\n    T')
    assert str(out[0]) == "1" and is_cell_error(out[1]) and out[2] is None


def test_oi408_number_to_logical_with_a_culture():
    out = _m_column('let\n    q = #table({"a"}, {{"x"}}),\n    N = #table({"a"}, {{2}}),\n'
                    '    T = Table.TransformColumnTypes(N, {{"a", type logical}}, "en-US")\nin\n    T')
    assert [str(value).casefold() for value in out] == ["true"]


# OI-404: the formula bar writes a split step after a reshaping step, and the script reads back.
@pytest.mark.parametrize("first", ["demote_headers", "promote_headers"])
def test_oi404_split_after_a_reshaping_step_has_m(first):
    from analytics_studio.power_query_m import parse_m_script, steps_to_m_script

    steps = [{"op": first}, {"op": "split_column", "column": "Column1", "delimiter": " "}]
    script = steps_to_m_script(steps, "q")
    assert "Table.SplitColumn(" in script
    assert parse_m_script(script, "q")[-1]["op"] == "split_column"
