"""UX28.B2 OI-728: Close & Apply does a thing once: one comparison per pair of tables, one look per distinct text."""

from __future__ import annotations

import pytest

from analytics_studio import controller as controller_module
from analytics_studio import file_import, local_table_dialogs, transformations
from PySide6.QtWidgets import QApplication, QDialog

ROWS = 400


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("values,expected", [
    (["7", "7", "8"] * 100, "whole_number"),
    (["1.5", "2", "2"] * 100, "decimal_number"),
    (["1", "1"] * 100 + ["x"], "text"),
    (["007", "8", "8"] * 100, "text"),
    (["2025-01-01", "2025-01-02"] * 110 + ["2025-01-01T10:00:00"], "datetime"),
    (["1"] * 250 + ["1.5"], "decimal_number"),
    (["true", "false"] * 120 + ["yes"], "text"),
])
def test_guessed_types_with_repeated_text(values, expected):
    assert transformations.infer_column_types(["c"], [{"c": v} for v in values]) == {"c": expected}


def test_a_repeated_text_is_read_once(monkeypatch):
    calls = []
    real = transformations._parse_number_for_inference
    monkeypatch.setattr(transformations, "_parse_number_for_inference",
                        lambda *a, **k: (calls.append(a[0]), real(*a, **k))[1])
    rows = [{"c": str(i % 3)} for i in range(2000)]
    assert transformations.infer_column_types(["c"], rows) == {"c": "whole_number"}
    assert len(calls) <= 200 + 3  # the sample and each distinct text, not every row


def test_close_and_apply_compares_a_pair_of_tables_once(tmp_path, monkeypatch, app):
    options = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
    controller = controller_module.StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "app")
    for name, first in (("left", 0), ("right", ROWS)):
        path = tmp_path / f"{name}.csv"
        path.write_text("t,n\n" + "".join(f"G{i % 5},{i}\n" for i in range(first, first + ROWS)))
        assert controller._commit_import(path, file_import.parse_file(path, dict(options)))

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    query = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
    assert controller.selectTable(str(query["id"]))
    pairs = []  # the tables themselves are kept, so an id is never reused
    real = controller_module._candidate_snapshot_matches

    def counted(left, right):
        pairs.append((left, right))
        return real(left, right)

    def run(dialog):
        dialog.show()
        names = [dialog._query_states[i]["name"] for i in dialog._query_order]
        dialog.query_list.setCurrentRow(next(i for i, n in enumerate(names) if n.startswith("Append")))
        assert dialog._add_step({"op": "add_custom_column", "name": "C", "expression": "[n] * 2"})
        monkeypatch.setattr(controller_module, "_candidate_snapshot_matches", counted)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    assert controller.transform_data_dialog(), controller.statusMessage
    ids = [(id(a), id(b)) for a, b in pairs]
    assert pairs and len(ids) == len(set(ids))
    rows = controller._loaded_candidates[str(query["id"])].rows
    assert [(r["t"], int(r["n"]), int(r["C"])) for r in rows] == [(f"G{i % 5}", i, 2 * i) for i in range(2 * ROWS)]
