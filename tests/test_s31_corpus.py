"""S3.1 T4: 150+ query-reference corpus through the app path vs inlined engine reference."""

from __future__ import annotations

import datetime as _dt
import json
import os
import tempfile
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.power_query_values import PowerQueryCellError

CORPUS_PATH = Path(__file__).resolve().parent / "s31_corpus.json"
CORPUS = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = CORPUS["cases"]


def _m_quoted(name: str) -> str:
    escaped = name.replace('"', '""')
    return f'#"{escaped}"'


def _inlined_script(queries: list[dict[str, str]]) -> str:
    """Inline all prerequisite queries as outer let bindings around the reader script."""
    if len(queries) == 1:
        return queries[0]["script"]
    used = {q["name"] for q in queries}
    result_name = "Result"
    while result_name in used:
        result_name = f"_{result_name}"
    bindings = [f"{_m_quoted(q['name'])} = ({q['script']})" for q in queries[:-1]]
    bindings.append(f"{result_name} = ({queries[-1]['script']})")
    return "let\n    " + ",\n    ".join(bindings) + f"\nin\n    {result_name}"


def _norm_cell(value: Any) -> tuple[Any, ...]:
    if isinstance(value, PowerQueryCellError):
        return ("error", value.message)
    if value is None:
        return ("null", None)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", value)
    if isinstance(value, Decimal):
        return ("decimal", value)
    if isinstance(value, _dt.datetime):
        return ("datetime", value)
    if isinstance(value, _dt.date):
        return ("date", value)
    if isinstance(value, _dt.time):
        return ("time", value)
    if isinstance(value, str):
        return ("text", value)
    return (type(value).__name__, value)


def _norm_rows(rows: list[dict[str, Any]]) -> list[dict[str, tuple[Any, ...]]]:
    return [{col: _norm_cell(val) for col, val in row.items()} for row in rows]


def _source_named(controller: StudioController, name: str) -> dict[str, Any]:
    return next(
        item
        for item in controller._project["data_sources"]
        if item.get("query_name", item.get("name")) == name
    )


def _model_table_named(controller: StudioController, name: str) -> dict[str, Any]:
    return next(
        item
        for item in controller._project["model"]["tables"]
        if item.get("name") == name
    )


def _edit_script_via_editor(
    controller: StudioController, source_id: str, new_script: str,
) -> tuple[bool, dict[str, Any]]:
    seen: dict[str, Any] = {}

    def edit_action(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
        seen["editor"] = editor
        editor.editor.setPlainText(new_script)
        editor._preview_query()
        seen["preview_status"] = editor.status_label.text()
        editor._accept_query()
        seen["done_status"] = editor.status_label.text()
        return (
            QDialog.DialogCode.Accepted
            if editor.result() == QDialog.DialogCode.Accepted
            else QDialog.DialogCode.Rejected
        )

    def session_action(dialog: TransformDataDialog) -> QDialog.DialogCode:
        seen["transform"] = dialog
        dialog.query_list.setCurrentRow(dialog._query_order.index(source_id))
        with patch.object(PowerQueryMEditorDialog, "exec", new=edit_action):
            dialog._open_advanced_editor()
        if seen.get("editor") is not None and seen["editor"].result() == QDialog.DialogCode.Accepted:
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted
        return QDialog.DialogCode.Rejected

    with patch.object(TransformDataDialog, "exec", new=session_action):
        ok = controller.transform_data_dialog()
    return ok, seen


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication(["Analytics Studio corpus tests"])


def _case_param(case: dict[str, Any]):
    marks = []
    reason = case.get("xfail")
    if reason is not None:
        assert isinstance(reason, str) and reason.strip(), f"{case['id']} has xfail without reason"
        marks.append(pytest.mark.xfail(reason=reason, strict=True))
    return pytest.param(case, id=case["id"], marks=marks)


def test_corpus_shape_counts_and_xfail_reasons() -> None:
    assert len(CASES) >= 150
    positives = [c for c in CASES if c["kind"] == "positive"]
    refusals = [c for c in CASES if c["kind"] == "refusal"]
    assert len(refusals) == 10
    pos_counts: dict[str, int] = {}
    for c in positives:
        pos_counts[c["shape"]] = pos_counts.get(c["shape"], 0) + 1
    assert len(pos_counts) == 9
    assert len(set(pos_counts.values())) == 1
    for c in CASES:
        if "xfail" in c:
            assert isinstance(c["xfail"], str) and c["xfail"].strip()


@pytest.mark.parametrize("case", [_case_param(c) for c in CASES])
def test_s31_corpus_case(qt_app: QApplication, case: dict[str, Any]) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        settings = QSettings(str(Path(tmpdir) / "settings.ini"), QSettings.Format.IniFormat)
        controller = StudioController(qt_app, settings)
        queries = case["queries"]

        if case["kind"] == "refusal":
            expected = case["expected_refusal"]
            if "edit" in case:
                for q in queries:
                    assert controller.create_query_from_script(q["name"], q["script"]), controller.statusMessage
                target_id = _source_named(controller, case["edit"]["name"])["id"]
                before = deepcopy(controller._project)
                ok, seen = _edit_script_via_editor(controller, target_id, case["edit"]["script"])
                assert not ok
                assert expected in seen.get("done_status", "")
                assert controller._project == before
            else:
                for q in queries[:-1]:
                    assert controller.create_query_from_script(q["name"], q["script"]), controller.statusMessage
                before = deepcopy(controller._project)
                last = queries[-1]
                ok = controller.create_query_from_script(last["name"], last["script"])
                assert not ok
                assert expected in controller.statusMessage
                assert controller._project == before
            return

        # Positive case: (a) APP path
        for q in queries:
            assert controller.create_query_from_script(q["name"], q["script"]), (
                f"{case['id']} failed at {q['name']}: {controller.statusMessage}"
            )
        reader = queries[-1]
        reader_id = _source_named(controller, reader["name"])["id"]
        app_cand = controller._query_candidates[reader_id]
        app_table = _model_table_named(controller, reader["name"])
        app_types = dict(app_table["column_types"])
        assert app_cand.column_types == app_types

        # (b) ENGINE reference: one inlined script without query_tables
        inlined = _inlined_script(queries)
        eng_cand = evaluate_m_query(inlined, "engine-ref", reader["name"])

        assert app_cand.headers == eng_cand.headers, f"{case['id']}: headers differ"
        assert app_types == eng_cand.column_types, f"{case['id']}: types differ"
        assert _norm_rows(app_cand.rows) == _norm_rows(eng_cand.rows), f"{case['id']}: rows differ"
