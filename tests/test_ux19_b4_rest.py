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
