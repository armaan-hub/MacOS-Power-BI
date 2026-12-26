"""UX20.B1 OI-317: Power BI answers briefs UX19_B2 oi317_split (merge after Demote) and oi317_Trim (the date message)."""

import pytest

from analytics_studio import file_import as F
from analytics_studio.power_query_m import m_compatibility_issues, steps_to_m_script
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.transformations import apply_transformations
from tests.test_ux19_b4_rest import _new_import_options


def _load(tmp_path, text):
    path = tmp_path / "n.csv"
    path.write_text(text)
    return F.parse_file(path, options=_new_import_options(path), import_rules=2)


# oi317_split: CombineColumns of a demoted {n: 12, t: "ab cd"} gives "n-t", then an Error for the number
def test_oi317_merge_after_demote_refuses_the_number(tmp_path):
    loaded = _load(tmp_path, "n,t\n12,ab cd\n")
    merge = {"op": "merge_columns", "columns": ["Column1", "Column2"], "separator": "-", "new_name": "M"}
    out = apply_transformations(loaded, [{"op": "demote_headers"}, merge]).rows
    assert out[0]["M"] == "n-t"
    assert is_cell_error(out[1]["M"]) and out[1]["M"].message == "We cannot convert the value 12 to type Text."


# oi317_Trim: "We cannot convert the value #date(2024, 1, 5) to type Text."
def test_oi317_the_date_message_writes_the_date_as_power_bi_does(tmp_path):
    loaded = _load(tmp_path, "d,t\n2024-01-05,a\n2024-11-30,b\n")
    want = "We cannot convert the value #date(2024, 1, 5) to type Text."
    typed = apply_transformations(loaded, [{"op": "trim_text", "column": "d"}]).rows
    assert typed[0]["d"].message == want
    demoted = apply_transformations(loaded, [{"op": "demote_headers"}, {"op": "trim_text", "column": "Column1"}]).rows
    assert demoted[1]["Column1"].message == want


# oi317_Clean / Lower / Upper / Proper / Reverse / demoted: Power BI takes these on a column of no type, cell by cell
@pytest.mark.parametrize("op, call", [("clean_text", "Text.Clean"), ("lowercase_text", "Text.Lower"),
                                     ("uppercase_text", "Text.Upper"), ("proper_case_text", "Text.Proper"),
                                     ("reverse_text", "Text.Reverse")])
def test_oi317_the_formula_is_shown_after_demote(op, call):
    steps = [{"op": "demote_headers"}, {"op": op, "column": "Column1"}]
    types = {"n": "whole_number", "t": "text"}
    assert m_compatibility_issues(steps, initial_column_types=types) == []
    assert call in steps_to_m_script(steps, "q", initial_column_types=types)


# oi317_*: the same answers for the cells of a new Excel import (native number and logical values)
def test_oi317_a_new_excel_import_refuses_a_number_and_an_old_one_does_not(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "n.xlsx"
    book = openpyxl.Workbook()
    for row in (["n", "t"], [12, "ab cd"]):
        book.active.append(row)
    book.save(path)
    options = _new_import_options(path)
    options["sheet_name"] = "Sheet"
    loaded = F.parse_file(path, options=options, import_rules=2)
    want = "We cannot convert the value 12 to type Text."
    assert apply_transformations(loaded, [{"op": "trim_text", "column": "n"}]).rows[0]["n"].message == want
    merge = {"op": "merge_columns", "columns": ["Column1", "Column2"], "separator": "-", "new_name": "M"}
    out = apply_transformations(loaded, [{"op": "demote_headers"}, merge]).rows
    assert out[0]["M"] == "n-t" and out[1]["M"].message == want
    typed = apply_transformations(loaded, [{**merge, "columns": ["n", "t"]}]).rows
    assert typed[0]["M"] == "12-ab cd"  # no saved answer for a typed column: as before
    old = F.parse_file(path, options={"sheet_name": "Sheet"}, import_rules=2)
    assert apply_transformations(old, [{"op": "trim_text", "column": "n"}]).rows[0]["n"] == "12"


# A project saved by fix37 has power_bi_cells but not power_bi_merge: it reopens with the values it had.
# Demote, Promote, Merge has no saved Power BI answer: the old result stays for a new import too.
def test_oi317_a_saved_project_merges_as_before(tmp_path):
    path = tmp_path / "n.csv"
    path.write_text("n,t\n12,ab cd\n")
    new = _new_import_options(path)
    old = {k: v for k, v in new.items() if k != "power_bi_merge"}
    merge = {"op": "merge_columns", "columns": ["Column1", "Column2"], "separator": "-", "new_name": "M"}
    steps = [{"op": "demote_headers"}, merge]
    saved = apply_transformations(F.parse_file(path, options=old, import_rules=2), steps).rows
    assert saved[1]["M"] == "12-ab cd"
    assert new.get("power_bi_merge") is True
    loaded = F.parse_file(path, options=new, import_rules=2)
    assert is_cell_error(apply_transformations(loaded, steps).rows[1]["M"])
    promoted = [{"op": "demote_headers"}, {"op": "promote_headers"}, {**merge, "columns": ["n", "t"]}]
    assert apply_transformations(loaded, promoted).rows[0]["M"] == "12-ab cd"
