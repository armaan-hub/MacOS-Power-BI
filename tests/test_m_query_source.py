"""A query whose whole table comes from its own M script (Enter Data or #table), with no file and no stored rows (S1).

The core evaluates the script with the root environment only. The types of its table are the column types of the
source and are never guessed from the values. A refused script leaves the project byte-identical.
"""

from __future__ import annotations

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
import zlib
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.project import ProjectFileError, FORMAT_VERSION, new_project, validate_project
from analytics_studio.transformations import TransformationError, apply_transformations


def enter_data(rows: list[list[str | None]], columns: str = "A = _t, B = _t") -> str:
    """The Enter Data head Power BI writes: raw-deflated JSON rows, read back as a text table type."""
    compressor = zlib.compressobj(wbits=-15)
    payload = compressor.compress(json.dumps(rows).encode("utf-8")) + compressor.flush()
    encoded = base64.b64encode(payload).decode("ascii")
    return (
        f'Table.FromRows(Json.Document(Binary.Decompress(Binary.FromText("{encoded}", BinaryEncoding.Base64), '
        "Compression.Deflate)), let _t = ((type nullable text) meta [Serialized.Text = true]) in type table "
        f"[{columns}])"
    )


def enter_data_script(rows: list[list[str | None]], columns: str = "A = _t, B = _t, C = _t, D = _t") -> str:
    return f"let Source = {enter_data(rows, columns=columns)} in Source"


TEXT_TYPES = {"A": "text", "B": "text", "C": "text", "D": "text"}
TEXT_ROWS = [["12", "007", "2024-01-05", "true"], [None, "", "x", None]]
REFUSALS = {
    "unbound name": "let S = Foo in S",
    "try File.Contents otherwise": 'let S = try File.Contents("x") otherwise 1 in S',
    "try Web.Contents otherwise": 'let S = try Web.Contents("u") otherwise 1 in S',
    "File.Contents inside AddColumn": (
        'let S = #table(type table [A = text], {{"a"}}), '
        'T = Table.AddColumn(S, "B", each try File.Contents("x") otherwise 1) in T'
    ),
    "Web.Contents inside AddColumn": (
        'let S = #table(type table [A = text], {{"a"}}), '
        'T = Table.AddColumn(S, "B", each try Web.Contents("u") otherwise 1) in T'
    ),
    "engine gap inside a cell": 'let S = #table(type table [A = text], {{try File.Contents("x") otherwise "silent"}}) in S',
    "non-table result": "let S = 1 in S",
    "unstorable column type": "let S = #table(type table [A = list], {}) in S",
    "oversize list": (
        "let S = #table(type table [A = number], List.Transform(List.Numbers(1, 100001), each {_})) in S"
    ),
}


class EvaluateMQueryTests(unittest.TestCase):
    def test_enter_data_with_changed_type_gives_typed_values(self) -> None:
        script = (
            "let Source = " + enter_data(
                [["12", "x"], ["7", None]], columns="A = _t, B = _t"
            ) + ', #"Changed Type" = Table.TransformColumnTypes(Source, {{"A", Int64.Type}, {"B", type text}}) '
            'in #"Changed Type"'
        )
        candidate = evaluate_m_query(script, "src", "Numbers")
        self.assertEqual(candidate.headers, ["A", "B"])
        self.assertEqual(candidate.column_types, {"A": "whole_number", "B": "text"})
        self.assertEqual(candidate.rows[0], {"A": 12, "B": "x"})
        self.assertEqual(candidate.rows[1], {"A": 7, "B": None})
        self.assertEqual(candidate.kind, "m_query")
        self.assertEqual(candidate.options, {"name": "Numbers"})

    def test_enter_data_without_changed_type_stays_text(self) -> None:
        candidate = evaluate_m_query(enter_data_script(TEXT_ROWS), "src", "Text")
        self.assertEqual(candidate.column_types, {"A": "text", "B": "text", "C": "text", "D": "text"})
        self.assertEqual(candidate.rows[0], {"A": "12", "B": "007", "C": "2024-01-05", "D": "true"})
        self.assertEqual(candidate.rows[1], {"A": None, "B": "", "C": "x", "D": None})

    def test_script_step_without_initial_types_reads_text(self) -> None:
        """A step after the source with no types given reads the source's text types, not guessed numbers."""
        candidate = evaluate_m_query(enter_data_script(TEXT_ROWS), "src", "Text")
        step = {
            "op": "m_script",
            "script": 'let Source = Source, #"Added" = Table.AddColumn(Source, "T", each [A] & "x") in #"Added"',
            "source_binding": "Source",
        }
        result = apply_transformations(candidate, [step])
        self.assertEqual(result.rows[0]["T"], "12x")
        self.assertEqual(result.rows[1]["T"], None)

    def test_hash_table_with_table_type(self) -> None:
        script = '#table(type table [N = number, T = text], {{1, "a"}, {2, null}})'
        candidate = evaluate_m_query(f"let S = {script} in S", "src", "Table")
        self.assertEqual(candidate.column_types, {"N": "decimal_number", "T": "text"})
        self.assertEqual(candidate.rows[1], {"N": 2, "T": None})

    def test_hash_table_with_name_list_gives_any_types(self) -> None:
        candidate = evaluate_m_query('let S = #table({"A", "B"}, {{"1", "2"}}) in S', "src", "Names")
        self.assertEqual(candidate.headers, ["A", "B"])
        self.assertEqual(candidate.column_types, {"A": "any", "B": "any"})
        self.assertEqual(candidate.rows, [{"A": "1", "B": "2"}])

    def test_refusals_raise_transformation_error(self) -> None:
        for label, script in REFUSALS.items():
            with self.subTest(refusal=label):
                with self.assertRaises(TransformationError):
                    evaluate_m_query(script, "src", "Bad")

    def test_refusal_messages_name_the_problem(self) -> None:
        with self.assertRaisesRegex(TransformationError, "refers to Foo"):
            evaluate_m_query("let S = Foo in S", "src", "Bad")
        with self.assertRaisesRegex(TransformationError, "must be a let expression"):
            evaluate_m_query("1", "src", "Bad")

    def test_syntax_error_carries_line_and_column(self) -> None:
        with self.assertRaises(TransformationError) as caught:
            evaluate_m_query("let S = #table(type table [A = text], {{\"a\"}} in S", "src", "Bad")
        self.assertIsNotNone(getattr(caught.exception, "line", None))
        self.assertIsNotNone(getattr(caught.exception, "column", None))

    def test_script_over_length_limit_is_refused(self) -> None:
        script = "let S = 1 in S" + " " * 32_000
        with self.assertRaisesRegex(TransformationError, "at most"):
            evaluate_m_query(script, "src", "Long")

    def test_refusals_never_touch_files_network_or_processes(self) -> None:
        """The script's own evaluation reads no file, opens no socket and starts no process."""
        calls: list[str] = []
        real_open = open

        def recording_open(*args, **kwargs):
            calls.append(f"open {args[0] if args else ''}")
            return real_open(*args, **kwargs)

        class RecordingSocket:
            def __init__(self, *args, **kwargs):
                calls.append("socket")
                raise OSError("network is not allowed in this test")

        with patch("builtins.open", recording_open), patch.object(socket, "socket", RecordingSocket), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("process started")):
            for script in REFUSALS.values():
                with self.assertRaises(TransformationError):
                    evaluate_m_query(script, "src", "Bad")
        self.assertEqual(calls, [])


class ProjectValidationTests(unittest.TestCase):
    def script_project(self, **extra) -> dict:
        document = new_project()
        document["data_sources"] = [{
            "id": "q1", "name": "Numbers", "query_name": "Numbers", "kind": "m_query",
            "m_script": enter_data_script(TEXT_ROWS), "transform_steps": [], **extra,
        }]
        return document

    def test_format_version_is_94_and_m_query_round_trips(self) -> None:
        self.assertEqual(FORMAT_VERSION, 95)
        document = self.script_project()
        valid = validate_project(document)
        self.assertEqual(validate_project(json.loads(json.dumps(valid))), valid)

    def test_v93_project_with_m_query_is_refused(self) -> None:
        document = self.script_project()
        document["format_version"] = 93
        with self.assertRaisesRegex(ProjectFileError, "format version 94"):
            validate_project(document)

    def test_path_and_rows_are_refused_on_m_query(self) -> None:
        for key, value in [("path", "x.csv"), ("rows", []), ("headers", ["A"]), ("connection", {})]:
            with self.subTest(key=key):
                with self.assertRaises(ProjectFileError):
                    validate_project(self.script_project(**{key: value}))

    def test_empty_script_is_refused(self) -> None:
        document = self.script_project()
        document["data_sources"][0]["m_script"] = "   "
        with self.assertRaises(ProjectFileError):
            validate_project(document)

    def test_validation_never_runs_the_script(self) -> None:
        document = self.script_project()
        document["data_sources"][0]["m_script"] = "let S = File.Contents(\"missing.csv\") in S"
        with patch("analytics_studio.m_query_source.evaluate_m_query", side_effect=AssertionError("ran")):
            validate_project(document)


class ControllerQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    @staticmethod
    def model_column_types(controller: StudioController, source_id: str) -> dict:
        return next(
            table["column_types"] for table in controller._project["model"]["tables"]
            if table.get("source_id") == source_id
        )

    def source_for(self, controller: StudioController, source_id: str) -> dict:
        return next(item for item in controller._project["data_sources"] if item.get("id") == source_id)

    def test_create_keeps_text_and_survives_save_and_reopen(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        candidate = controller._loaded_candidates[source_id]
        self.assertEqual(self.model_column_types(controller, source_id), TEXT_TYPES)
        self.assertEqual(candidate.rows[0], {"A": "12", "B": "007", "C": "2024-01-05", "D": "true"})

        path = self.root / "script.aproj"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(reopened._project, controller._project)
        reopened_candidate = reopened._loaded_candidates[source_id]
        self.assertEqual(reopened_candidate.rows[0], {"A": "12", "B": "007", "C": "2024-01-05", "D": "true"})
        self.assertEqual(self.model_column_types(reopened, source_id), TEXT_TYPES)

    def test_transform_step_keeps_script_and_text(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        steps = [{"op": "sort_rows", "column": "A", "direction": "asc"}]
        candidate = controller._loaded_candidates[source_id]
        transformed = apply_transformations(candidate, steps, initial_types=candidate.column_types)
        self.assertTrue(controller._commit_transform_steps(source_id, steps, transformed))
        source = self.source_for(controller, source_id)
        self.assertEqual(source["m_script"], enter_data_script(TEXT_ROWS))
        self.assertEqual(self.model_column_types(controller, source_id), TEXT_TYPES)

    def test_reference_query_on_m_query_keeps_text(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        document = deepcopy(controller._project)
        document["data_sources"].append({
            "id": "ref1", "name": "Ref", "query_name": "Ref", "kind": "query",
            "query_definition": {"operation": "reference", "source_ids": [source_id]},
            "transform_steps": [],
        })
        document["model"]["tables"].append({
            "id": "ref1", "name": "Ref", "source_id": "ref1", "column_types": dict(TEXT_TYPES),
        })
        controller._project = validate_project(document)
        path = self.root / "reference.aproj"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("reference-settings.ini")
        self.assertTrue(reopened.open_project_path(path))
        self.assertEqual(reopened._loaded_candidates["ref1"].rows[0]["A"], "12")
        self.assertEqual(self.model_column_types(reopened, "ref1"), TEXT_TYPES)

    def test_refused_script_changes_nothing(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        before_dirty = controller.dirty
        for label, script in REFUSALS.items():
            with self.subTest(refusal=label):
                self.assertFalse(controller.create_query_from_script("Bad", script))
                self.assertEqual(controller._project, before)
                self.assertEqual(controller.dirty, before_dirty)

    def test_advanced_editor_refuses_m_query_and_changes_nothing(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        before = deepcopy(controller._project)
        from analytics_studio.local_table_dialogs import TransformDataDialog
        queued: list = []
        with patch.object(TransformDataDialog, "exec", new=lambda self: QDialog.DialogCode.Rejected), \
                patch("analytics_studio.controller.QTimer") as timer:
            timer.singleShot.side_effect = lambda _ms, callback: queued.append(callback)
            self.assertFalse(controller.power_query_m_editor_dialog())  # S2b-2: opens the stored script; Cancel changes nothing
        self.assertEqual(len(queued), 1)  # the queued editor call never leaks into a later test
        self.assertEqual(controller._project, before)
        self.assertNotEqual(controller._status_message, "Editing this query's script comes next")


class ControllerRefreshAndDialogTests(unittest.TestCase):
    """Refresh, the Power Query editor's types, a Sort through the Transform Data dialog, and the store guard."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    setUp = ControllerQueryTests.setUp
    tearDown = ControllerQueryTests.tearDown
    controller = ControllerQueryTests.controller
    model_column_types = staticmethod(ControllerQueryTests.model_column_types)
    source_for = ControllerQueryTests.source_for

    def add_reference(self, controller: StudioController, source_id: str, record_id: str = "ref1") -> None:
        document = deepcopy(controller._project)
        document["data_sources"].append({
            "id": record_id, "name": "Ref", "query_name": "Ref", "kind": "query",
            "query_definition": {"operation": "reference", "source_ids": [source_id]},
            "transform_steps": [],
        })
        document["model"]["tables"].append({
            "id": record_id, "name": "Ref", "source_id": record_id, "column_types": dict(TEXT_TYPES),
        })
        controller._project = validate_project(document)

    def test_refresh_source_and_refresh_all_keep_text(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        self.add_reference(controller, source_id)
        with patch("analytics_studio.controller.QMessageBox.critical") as critical, \
                patch("analytics_studio.controller.QMessageBox.warning"):
            controller.refresh_source()
            controller.refresh_all_sources()
            self.assertEqual(critical.call_count, 0, controller._status_message)
        self.assertEqual(controller._loaded_candidates[source_id].rows[0]["A"], "12")
        self.assertEqual(self.model_column_types(controller, source_id), TEXT_TYPES)
        self.assertEqual(controller._loaded_candidates["ref1"].rows[0]["A"], "12")
        self.assertEqual(self.model_column_types(controller, "ref1"), TEXT_TYPES)

    def test_refresh_of_reference_pulls_in_the_script_source(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        self.add_reference(controller, source_id)
        with patch("analytics_studio.controller.QMessageBox.critical") as critical, \
                patch("analytics_studio.controller.QMessageBox.warning"):
            controller._refresh_sources(["ref1"], refresh_all=False)
            self.assertEqual(critical.call_count, 0, controller._status_message)
        self.assertEqual(controller._loaded_candidates["ref1"].rows[1]["C"], "x")

    def test_refresh_of_append_with_a_csv_keeps_text(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        script_id = str(controller.activeTableId)
        csv_path = self.root / "Extra.csv"
        csv_path.write_text("A,B,C,D\n3,ccc,2025-02-01,false\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(csv_path, parse_file(csv_path)))
        csv_id = str(controller.activeTableId)
        document = deepcopy(controller._project)
        document["data_sources"].append({
            "id": "app1", "name": "Both", "query_name": "Both", "kind": "query",
            "query_definition": {"operation": "append", "source_ids": [csv_id, script_id]},
            "transform_steps": [],
        })
        document["model"]["tables"].append({
            "id": "app1", "name": "Both", "source_id": "app1", "column_types": dict(TEXT_TYPES),
        })
        controller._project = validate_project(document)
        with patch("analytics_studio.controller.QMessageBox.critical") as critical, \
                patch("analytics_studio.controller.QMessageBox.warning"):
            controller.refresh_all_sources()
            self.assertEqual(critical.call_count, 0, controller._status_message)
        appended = controller._loaded_candidates["app1"]
        self.assertEqual(len(appended.rows), 1 + len(TEXT_ROWS))
        self.assertEqual(appended.rows[0]["A"], "3")
        self.assertEqual(appended.rows[1]["A"], "12")
        self.assertEqual(self.model_column_types(controller, script_id), TEXT_TYPES)

    def test_editor_preview_and_sort_through_the_dialog_keep_text_and_script(self) -> None:
        controller = self.controller()
        self.assertTrue(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        source_id = str(controller.activeTableId)
        seen: dict[str, object] = {}

        def sort_then_accept(dialog: TransformDataDialog) -> QDialog.DialogCode:
            state = dialog._query_states[dialog._active_query_id]
            seen["preview_source_types"] = dict(state["source_column_types"])
            seen["preview_types"] = dict(state["column_types"])
            self.assertTrue(dialog._add_step({"op": "sort_rows", "column": "A", "direction": "asc"}),
                            dialog._status_message if hasattr(dialog, "_status_message") else "")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=sort_then_accept):
            self.assertTrue(controller.transform_data_dialog(), controller._status_message)
        self.assertEqual(seen["preview_source_types"], TEXT_TYPES)
        self.assertEqual(seen["preview_types"], TEXT_TYPES)
        source = self.source_for(controller, source_id)
        self.assertEqual(source["m_script"], enter_data_script(TEXT_ROWS))
        self.assertEqual(source["transform_steps"][0]["op"], "sort_rows")
        self.assertEqual(self.model_column_types(controller, source_id), TEXT_TYPES)

    def test_create_is_refused_while_store_tables_are_loaded(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        with patch.object(StudioController, "_store_tables_loaded", return_value=True):
            self.assertFalse(controller.create_query_from_script("Text", enter_data_script(TEXT_ROWS)))
        self.assertEqual(controller._project, before)

    def test_reader_failures_are_refusals_on_create_and_on_open(self) -> None:
        controller = self.controller()
        before = deepcopy(controller._project)
        deep = "let S = " + "(" * 3000 + "1" + ")" * 3000 + " in S"
        huge = "let S = " + "9" * 5000 + " in S"
        nested_list = "let S = " + "{" * 3000 + "1" + "}" * 3000 + " in S"
        for label, script in [("deep", deep), ("huge number", huge), ("nested list", nested_list)]:
            with self.subTest(script=label):
                self.assertFalse(controller.create_query_from_script("Bad", script))
                self.assertEqual(controller._project, before)
                with self.assertRaises(TransformationError):
                    evaluate_m_query(script, "src", "Bad")
        # a saved project holding such a script opens with the query refused, not with an exception
        document = deepcopy(before)
        document["data_sources"].append({
            "id": "bad1", "name": "Bad", "query_name": "Bad", "kind": "m_query",
            "m_script": deep, "transform_steps": [],
        })
        document["model"]["tables"].append({"id": "bad1", "name": "Bad", "source_id": "bad1", "column_types": {}})
        controller._project = validate_project(document)
        path = self.root / "nested.aproj"
        self.assertTrue(controller._save_to(path))
        reopened = self.controller("nested-settings.ini")
        with patch("analytics_studio.controller.QMessageBox.critical"), \
                patch("analytics_studio.controller.QMessageBox.warning"):
            self.assertTrue(reopened.open_project_path(path))
        self.assertIn("bad1", reopened._source_load_errors)


if __name__ == "__main__":
    unittest.main()
