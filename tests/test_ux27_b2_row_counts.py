"""UX27.B2 OI-645: Keep / Remove Rows counts and Range / Alternate offsets go up to the row limit of a query result
(200,000), in the engine, the dialog and the script reader. Expected rows are plain Python slices."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio import file_import
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import parse_m_script
from analytics_studio.transformations import TransformationError, apply_transformations, validate_steps

TOP = file_import.MAX_QUERY_ROWS  # 200,000: the longest query result
IDS = list(range(TOP))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b2 counts"])


def _query() -> ImportCandidate:
    return ImportCandidate(kind="query", headers=["v"], rows=[{"v": i} for i in IDS], options={}, notices=[],
                           source_id="q", column_types={"v": "whole_number"})


def _values(steps):
    return [row["v"] for row in apply_transformations(_query(), steps).rows]


@pytest.mark.parametrize("step,want", [
    ({"op": "keep_top_rows", "count": 150_000}, IDS[:150_000]),
    ({"op": "keep_top_rows", "count": TOP}, IDS),
    ({"op": "remove_top_rows", "count": 150_000}, IDS[150_000:]),
    ({"op": "keep_bottom_rows", "count": 150_000}, IDS[-150_000:]),
    ({"op": "remove_bottom_rows", "count": 150_000}, IDS[:-150_000]),
    ({"op": "keep_range_rows", "first_row": 120_001, "count": 150_000}, IDS[120_000:270_000]),
    ({"op": "remove_alternate_rows", "first_row_to_remove": 150_001, "remove_count": 1, "keep_count": 0}, IDS[:150_000]),
])
def test_counts_above_100000(step, want) -> None:
    assert _values([step]) == want


def test_above_the_query_limit_is_still_refused() -> None:
    with pytest.raises(TransformationError, match="from 0 to 200,000"):
        validate_steps([{"op": "keep_top_rows", "count": TOP + 1}])


def test_script_offsets_above_100000() -> None:
    steps = parse_m_script('let\n    Source = #"q",\n    R = Table.Range(Source, 150000, 3)\nin\n    R', "q")
    assert _values(steps) == IDS[150_000:150_003]
    steps = parse_m_script('let\n    Source = #"q",\n    R = Table.AlternateRows(Source, 150000, 1, 0)\nin\n    R', "q")
    assert _values(steps) == IDS[:150_000]


def test_an_import_table_keeps_the_import_limit() -> None:
    import_table = ImportCandidate(kind="csv", headers=["v"], rows=[{"v": 1}], options={}, notices=[], source_id="c")
    with pytest.raises(TransformationError, match="from 0 to 100,000"):
        apply_transformations(import_table, [{"op": "keep_top_rows", "count": 100_001}])


def test_the_dialog_takes_the_count(app) -> None:
    dialog = TransformDataDialog(_query())
    dialog.operation_combo.setCurrentIndex(dialog.operation_combo.findData("keep_top_rows"))
    dialog.value_edit.setText("150000")
    assert dialog.value_edit.hasAcceptableInput()
    dialog.add_button.click()
    assert dialog._steps == [{"op": "keep_top_rows", "count": 150_000}], dialog.error_label.text()
