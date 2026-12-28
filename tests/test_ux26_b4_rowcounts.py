"""UX26.B4 OI-645: Keep / Remove Rows counts go up to the row limit of a query result (an append of 160,000 rows)."""

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import TransformationError, apply_transformations, validate_steps

ROWS = 160_000


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b4"])


@pytest.fixture(scope="module")
def appended():
    """The result of an Append of 100,000 and 60,000 rows: a query."""
    return ImportCandidate(kind="query", headers=["n"], rows=[{"n": n} for n in range(ROWS)], options={}, notices=[],
                           source_id="q")


@pytest.mark.parametrize("step,expected", [
    ({"op": "keep_top_rows", "count": 150_000}, range(150_000)),
    ({"op": "keep_bottom_rows", "count": 150_000}, range(10_000, ROWS)),
    ({"op": "remove_top_rows", "count": 150_000}, range(150_000, ROWS)),
    ({"op": "remove_bottom_rows", "count": 150_000}, range(10_000)),
    ({"op": "keep_range_rows", "first_row": 99_999, "count": 4}, range(99_998, 100_002)),
    ({"op": "keep_range_rows", "first_row": 150_001, "count": 150_000}, range(150_000, ROWS)),
    ({"op": "keep_top_rows", "count": 200_000}, range(ROWS)),
    ({"op": "remove_alternate_rows", "first_row_to_remove": 100_002, "remove_count": 150_000, "keep_count": 0},
     range(100_001)),
])
def test_counts_above_the_import_limit(appended, step, expected) -> None:
    result = apply_transformations(appended, [step])
    assert [row["n"] for row in result.rows] == list(expected)


@pytest.mark.parametrize("step", [
    {"op": "keep_top_rows", "count": 200_001}, {"op": "keep_range_rows", "first_row": 200_001, "count": 1}])
def test_above_the_query_limit_is_refused_with_that_number(step) -> None:
    with pytest.raises(TransformationError, match="200,000"):
        validate_steps([step])


@pytest.mark.parametrize("op", ["keep_top_rows", "keep_bottom_rows", "remove_top_rows", "remove_bottom_rows"])
def test_the_dialog_takes_the_count(app, appended, op) -> None:
    dialog = TransformDataDialog(appended)
    dialog.operation_combo.setCurrentIndex(dialog.operation_combo.findData(op))
    dialog.value_edit.setText("150000")
    assert dialog.value_edit.hasAcceptableInput()
    dialog.value_edit.setText("")
    with pytest.raises(TransformationError, match="0 to 200,000"):
        dialog._create_form_step()
    dialog.deleteLater()


def test_an_occurrence_keeps_its_limit() -> None:
    with pytest.raises(TransformationError):
        validate_steps([{"op": "extract_text_by_delimiter", "column": "n", "delimiter": ",", "mode": "before",
                         "occurrence": 150_000}])
