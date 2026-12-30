"""UX23.B4 OI-375: a new CSV or Excel import changes hour 24 and eight digits to Date/Time into errors, on a small and a
large table, on the Power Query and formula routes; a project saved before (fixtures written by fix37) keeps its cells.

Expected values are the saved Power BI answers (tests/pq_convert_answers.json, keyed (target, text))."""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import file_import as F
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.local_table_dialogs import AppendQueriesDialog, TransformDataDialog
from analytics_studio.power_query_values import is_cell_error
from tests.test_ux19_b4_rest import _new_import_options
from tests.test_ux22_a2_mixed import _import, studio  # noqa: F401

HERE = Path(__file__).parent
ANSWERS = {(a["target"], a["text"]): a for a in json.loads((HERE / "pq_convert_answers.json").read_text("utf-8"))}
TEXTS = ["2026-01-05 24:00", "2026-01-05 24:30", "20260105", "2026-01-05 23:59", "", "2026-01-05",
         "2026-01-05T24:00:00", "2026-01-05 24:00:00.000", "2026-01-05 10:00", "2026-01-05T10:00:00",
         "2026-01-05 00:00", "2026-01-05 23:59:60"]
CSV = "d,n\n" + "".join(f"{text},{i}\n" for i, text in enumerate(TEXTS))
DAY, NEXT = datetime(2026, 1, 5), datetime(2026, 1, 6)
# what fix37 gave for the 12 texts of the fixtures (its texts 11 and 12 are "1/5/2026" and "2026-01-05 00:00")
OLD = [NEXT, None, DAY, DAY.replace(hour=23, minute=59), None, DAY, NEXT, NEXT,
       DAY.replace(hour=10), DAY.replace(hour=10), DAY, DAY]
STEP = {"op": "convert_type", "column": "d", "type": "datetime"}


def _cell(value):
    if isinstance(value, str):  # a stored cell is its text
        return datetime.fromisoformat(value) if value else None
    return None if is_cell_error(value) else value


def _cells(controller, source_id=None):
    candidate = controller._loaded_candidates[source_id or controller.activeTableId]
    return [_cell(row["d"]) for row in candidate.rows]


def _csv(tmp_path, name="d.csv"):
    path = tmp_path / name
    path.write_text(CSV, encoding="utf-8")
    return path


def _edit(controller, work):
    def session(dialog):
        work(dialog)
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=session):
        assert controller.transform_data_dialog(), controller.statusMessage


def _add(dialog, step=STEP):
    assert dialog._add_step(dict(step)), dialog.error_label.text()


def _formula(dialog):
    """Change type written in the formula bar: a Text step's formula is edited to ``type datetime``."""
    _add(dialog, {**STEP, "type": "text"})
    dialog._refresh_formula_bar()
    text = dialog.formula_bar.text()
    assert "type text" in text, text
    dialog.formula_bar.setText(text.replace("type text", "type datetime"))
    dialog._apply_formula_bar()
    assert dialog._steps[-1]["type"] == "datetime", (dialog.error_label.text(), dialog._steps)


def _wait(qapp, controller):
    deadline = time.monotonic() + 60
    while controller._large_import_job is not None:
        assert time.monotonic() < deadline, controller.statusMessage
        qapp.processEvents()
        time.sleep(0.01)


def _large(controller, path):
    """A large (stored) import: the Load button of the large-file preview, with the real dialog's options."""
    options = _new_import_options(path)

    class LargeDialog:
        def __init__(self, source, **_kwargs):
            self.candidate = None
            self.selected_action = "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": options, "limit_kind": "rows"}

        def exec(self):
            return 1

    with patch.object(F, "MAX_DATA_ROWS", 5), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(type(controller), "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(path) is True, controller.statusMessage
        _wait(QApplication.instance(), controller)


def _convert_large(controller):
    assert controller.convertStoreColumnType(controller._active_store_candidate.source_id, "d", "datetime")
    _wait(QApplication.instance(), controller)


def _large_cells(controller):
    table = controller._active_store_candidate.store_table
    rows = controller._project_store.call(
        lambda store: store.execute(f'SELECT d FROM "{table}" ORDER BY CAST(n AS INTEGER)'))
    return [_cell(str(row[0]) if row[0] is not None else None) for row in rows]


def _new_expected():
    """The saved answer of each text; a text with no saved answer keeps what fix37 gave."""
    out = []
    for index, text in enumerate(TEXTS):
        answer = ANSWERS.get(("datetime", text))
        if answer is None:
            out.append(OLD[index])
        elif answer["power_bi"] == "value":
            out.append(datetime.fromisoformat(answer["value"]))
        else:
            out.append("error" if answer["power_bi"] == "error" else None)
    return out


def _stored(values):
    return [None if value == "error" else value for value in values]  # a large table holds an error as an empty cell


def test_new_small_and_large_give_the_same_cells_and_keep_them_after_reopen(studio, tmp_path):  # noqa: F811
    small = studio("small")
    _import(small, _csv(tmp_path))
    _edit(small, _add)
    expected = _new_expected()
    assert _cells(small) == _stored(expected)

    large = studio("large")
    large._effective_app_data_dir = lambda: str(tmp_path / "appdata")
    (tmp_path / "appdata").mkdir()
    _large(large, _csv(tmp_path, "big.csv"))
    _convert_large(large)
    assert _large_cells(large) == _stored(expected), large.statusMessage

    for controller, name, read in ((small, "small", _cells), (large, "large", _large_cells)):
        path = tmp_path / f"{name}.npa"
        assert controller._save_to(path), controller.statusMessage
        saved = json.loads(path.read_text("utf-8"))["data_sources"][0]["parser_options"]
        assert saved.get("power_bi_dates") is True, saved
        controller._close_project_store()
        again = studio(f"{name} again")
        assert again.open_project_path(path), again.statusMessage
        assert read(again) == _stored(expected)
        again._close_project_store()


def test_new_import_formula_bar_route(studio, tmp_path):  # noqa: F811
    controller = studio()
    _import(controller, _csv(tmp_path))
    _edit(controller, _formula)
    assert _cells(controller) == _stored(_new_expected())


def _old(tmp_path, *names):
    for name in names:
        shutil.copy(HERE / "fixtures" / name, tmp_path / name)


def test_fix37_small_project_keeps_its_cells_after_refresh_and_a_new_step(studio, tmp_path):  # noqa: F811
    _old(tmp_path, "ux23_b4_old_small.npa", "ux23_b4_old.csv")
    controller = studio()
    assert controller.open_project_path(tmp_path / "ux23_b4_old_small.npa"), controller.statusMessage
    assert _cells(controller) == OLD
    controller.refresh_source()
    assert _cells(controller) == OLD, controller.statusMessage
    _edit(controller, lambda d: [_add(d, {**STEP, "type": "text"}), _add(d)])
    assert _cells(controller) == OLD


def test_fix37_large_project_converts_the_new_step_as_the_small_table(studio, tmp_path):  # noqa: F811
    # fix37 refused this step on a large table; UX31.A2 lifted the refusal: the same texts, the small table's cells.
    _old(tmp_path, "ux23_b4_old_small.npa", "ux23_b4_old.csv",
         "ux23_b4_old_large.npa", "ux23_b4_old_large.npa.data", "ux23_b4_old_large.csv")
    small = studio("small")
    assert small.open_project_path(tmp_path / "ux23_b4_old_small.npa"), small.statusMessage
    _edit(small, _add)

    large = studio("large")
    large._effective_app_data_dir = lambda: str(tmp_path / "appdata")
    assert large.open_project_path(tmp_path / "ux23_b4_old_large.npa"), large.statusMessage
    table = large._active_store_candidate.store_table
    raw = large._project_store.call(lambda store: store.execute(f'SELECT d, n FROM "{table}" ORDER BY rowid'))
    texts = [line.split(",") for line in (tmp_path / "ux23_b4_old_large.csv").read_text("utf-8").splitlines()[1:]]
    assert [[row[0] or "", str(row[1])] for row in raw] == texts  # opening the project changes nothing
    _convert_large(large)
    assert _large_cells(large) == _cells(small) == OLD, large.statusMessage
    assert "1 of 11 values could not be converted and are now empty" in large.statusMessage
    assert "12 rows left" in large.statusMessage
    large._close_project_store()


def test_append_keeps_each_source_rule(studio, tmp_path):  # noqa: F811
    _old(tmp_path, "ux23_b4_old_small.npa", "ux23_b4_old.csv")
    controller = studio()
    assert controller.open_project_path(tmp_path / "ux23_b4_old_small.npa"), controller.statusMessage
    old_id = controller.activeTableId
    new_id = _import(controller, _csv(tmp_path, "new.csv"))
    _edit(controller, _add)

    def accept(dialog):
        for index, wanted in enumerate((old_id, new_id)):
            combo = (dialog.first_combo, dialog.second_combo)[index]
            combo.setCurrentIndex(combo.findData(wanted))
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    with patch.object(AppendQueriesDialog, "exec", new=accept):
        assert controller.append_queries_dialog(), controller.statusMessage
    assert _cells(controller) == OLD + _stored(_new_expected())


@pytest.mark.parametrize("text", TEXTS)
def test_change_type_to_date_is_already_as_saved(tmp_path, text):
    """(f) re-check: the option does not touch Date; old and new imports already give the saved answers."""
    from analytics_studio.transformations import apply_transformations

    answer = ANSWERS.get(("date", text))
    if answer is None:
        pytest.skip("no saved answer")
    path = tmp_path / "one.csv"
    path.write_text(f'd,n\n"{text}",1\n', encoding="utf-8")
    loaded = F.parse_file(path, options=_new_import_options(path), import_rules=2)
    # UX25.B1: the saved answers are for a TEXT column; a typed date/time column is read as its value (OI-609)
    value = apply_transformations(loaded, [{**STEP, "type": "date"}], initial_types={"d": "text", "n": "text"}).rows[0]["d"]
    if answer["power_bi"] == "value":
        assert str(value)[:10] == answer["value"]
    else:
        assert is_cell_error(value) if answer["power_bi"] == "error" else value in (None, "")
