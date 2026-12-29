"""UX30.A2 OI-762 / OI-485: a second Change Type of a column on a large table reads the file's cell again, as the small
table does. Expected cells are the file's own texts and `int()` of them."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

from analytics_studio.store.derived_state import filled_columns  # noqa: E402

CSV = "V,Q\n007,1\n008,2\n010,3\n011,4\n"
FILE = ["007", "008", "010", "011"]
NUMBERS = [str(int(cell)) for cell in FILE]


def _type(app, c, kind, column_name="V"):
    assert c.setColumnType(column_name, kind), c.statusMessage
    settle(app, c)
    return c.statusMessage


def _steps(c):
    return c._project["data_sources"][0]["store"].get("derived", {}).get("steps", [])


def test_second_type_reads_the_file_and_undo_goes_back_to_before_both():
    app, small, large = pair(CSV)
    for c in (small, large):
        _type(app, c, "decimal_number")
        _type(app, c, "text")
        assert column(app, c, "V") == FILE
    assert [s["type"] for s in _steps(large)] == ["text"]
    assert large.undoActiveStoreStep(), large.statusMessage
    settle(app, large)
    assert column(app, large, "V") == FILE and _steps(large) == []


def test_after_a_save_and_a_reopen_the_raw_table_is_read_and_undo_goes_back_one(tmp_path):
    app, _small, large = pair(CSV)
    _type(app, large, "whole_number")
    path = tmp_path / "p.npa"
    assert large._save_to(path), large.statusMessage
    assert large.open_project_path(path), large.statusMessage
    settle(app, large)
    assert column(app, large, "V") == NUMBERS
    _type(app, large, "text")
    assert column(app, large, "V") == FILE
    assert large.undoActiveStoreStep(), large.statusMessage
    settle(app, large)
    assert column(app, large, "V") == NUMBERS
    _type(app, large, "text")
    assert large._save_to(path) and large.open_project_path(path), large.statusMessage
    settle(app, large)
    assert column(app, large, "V") == FILE


def test_other_steps_before_and_no_undo_table_refuses(tmp_path):
    app, _small, large = pair(CSV)
    assert large.keepTopStoreRows(large._active_source_id, 3), large.statusMessage
    settle(app, large)
    _type(app, large, "whole_number")
    path = tmp_path / "p.npa"
    assert large._save_to(path), large.statusMessage
    large.setColumnType("V", "text")
    settle(app, large)
    assert "cannot convert it again" in large.statusMessage, large.statusMessage
    assert column(app, large, "V") == NUMBERS[:3]


def test_a_step_between_converts_the_converted_cell_on_both():
    app, small, large = pair(CSV)
    for c in (small, large):
        _type(app, c, "whole_number")
    from test_ux30_a2_step_forms import _small_step
    assert _small_step(small, {"op": "rename_column", "column": "Q", "new_name": "id"}), small.statusMessage
    assert large.renameStoreColumn(large._active_source_id, "Q", "id"), large.statusMessage
    settle(app, large)
    for c in (small, large):
        _type(app, c, "text")
        assert column(app, c, "V") == NUMBERS


def test_filled_copies_count_only_from_the_first_conversion():
    convert = {"op": "convert_type", "column": "V", "type": "whole_number"}
    fill = {"op": "fill_down", "columns": ["V"]}
    assert filled_columns([fill, convert]) == set()
    assert filled_columns([convert, fill, {**convert, "type": "decimal_number"}]) == {"V"}


def test_a_column_typed_by_the_import_keeps_that_type_after_a_reopen(tmp_path):
    cells = ["2024-01-05", "2024-12-31", "2026-03-02", "2026-03-03"]
    app, small, large = pair("v,q\n" + "".join(f"{cell},{i}\n" for i, cell in enumerate(cells)))
    assert large._active_column_type_map()["v"] == "date"
    for c in (small, large):
        _type(app, c, "datetime", "v")
    path = tmp_path / "p.npa"
    assert large._save_to(path) and large.open_project_path(path), large.statusMessage
    settle(app, large)
    for c in (small, large):
        _type(app, c, "text", "v")
        assert column(app, c, "v") == [f"{int(d[5:7])}/{int(d[8:])}/{d[:4]}" for d in cells]
