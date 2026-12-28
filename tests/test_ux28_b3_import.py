"""UX28.B3 OI-729, OI-625, OI-686: what a new import stores and types. Values are plain Python on the synthetic rows."""

from PySide6.QtCore import QSettings, Qt  # noqa: F401
import pytest

from analytics_studio.file_import import normalize_options
from analytics_studio.local_table_dialogs import TransformDataDialog
from tests.test_ux22_a2_mixed import _import, _types, studio  # noqa: F401  (studio is a fixture)
from tests.test_ux25_b2_writers import add, edit

ROWS = [("b", "TRUE"), ("a", "false"), ("c", "true")]


def _file(tmp_path, kind, names, rows):
    path = tmp_path / f"t.{kind}"
    if kind == "csv":
        path.write_text("".join(",".join(row) + "\n" for row in [names, *rows]), encoding="utf-8")
    else:
        path.write_text("<rows>" + "".join(
            "<row>" + "".join(f"<{n}>{v}</{n}>" for n, v in zip(names, row)) + "</row>" for row in rows) + "</rows>")
    return path


def _shown(c, column):
    model = c._table_model
    at = model._headers.index(column)
    return [model.data(model.index(r, at)) for r in range(model.rowCount())]


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_true_false_has_one_spelling(tmp_path, studio, kind):
    c = studio()
    _import(c, _file(tmp_path, kind, ("Id", "Flag"), ROWS))
    assert _shown(c, "Flag") == [f.upper() for _, f in ROWS]
    edit(c, lambda d: add(d, {"op": "sort_rows", "column": "Id", "direction": "asc"}))
    assert _shown(c, "Flag") == [f.upper() for _, f in sorted(ROWS)]
    path = tmp_path / "p.npa"
    assert c._save_to(path), c.statusMessage
    again = studio("again")
    assert again.open_project_path(path), again.statusMessage
    assert _shown(again, "Flag") == [f.upper() for _, f in sorted(ROWS)]


@pytest.mark.parametrize("steps", [False, True])
def test_the_unsorted_preview_has_the_same_spelling(tmp_path, studio, steps):
    c = studio()
    _import(c, _file(tmp_path, "csv", ("Id", "Flag"), ROWS))
    if steps:
        edit(c, lambda d: add(d, {"op": "rename_column", "column": "Id", "new_name": "Key"}))

    seen = []

    def look(d):
        model = d.preview.model()
        at = next(i for i in range(model.columnCount()) if str(model.headerData(i, Qt.Horizontal)).startswith("Flag"))
        seen.extend(model.data(model.index(r, at)) for r in range(model.rowCount()))
        return 0

    original, TransformDataDialog.exec = TransformDataDialog.exec, look
    try:
        c.transform_data_dialog()
    finally:
        TransformDataDialog.exec = original
    assert seen == [f.upper() for _, f in ROWS]


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_replaced_false_keeps_the_column_spelling(tmp_path, studio, kind):
    c = studio()
    _import(c, _file(tmp_path, kind, ("Id", "Flag"), [("a", "TRUE"), ("b", "TRUE")]))
    edit(c, lambda d: add(d, {"op": "replace_value", "column": "Flag", "value": "TRUE", "replacement": "false"}))
    assert _shown(c, "Flag") == ["FALSE", "FALSE"]


def test_bid_and_amountpaid_load_as_numbers(tmp_path, studio):
    c = studio()
    source = _import(c, _file(tmp_path, "csv", ("Bid", "amountpaid", "OrderId"), [("1", "5", "001"), ("2", "6", "002")]))
    assert [_types(c, source)[name] for name in ("Bid", "amountpaid", "OrderId")] == ["whole_number", "whole_number", "text"]


def test_a_saved_option_set_without_ux28_is_accepted():
    assert "power_bi_ux28" not in normalize_options("csv", {"power_bi_word_ids": True})
