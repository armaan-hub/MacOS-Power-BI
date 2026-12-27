"""REF1a, first slice: a script query reads text, logical, date, naive datetime and exactly representable number
parameters by name. Parameters are read-only after creation here; a value that would not match the same literal in the
script is refused, and the project format version 98 is written only when a script reads a parameter.

Parameter names are ASCII only (the stored name pattern is [A-Za-z_][A-Za-z0-9_]*), so every binding is ASCII.
"""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import ManageQueryParametersDialog, TransformDataDialog
from analytics_studio.m_query_source import (
    evaluate_m_query,
    parameter_change_refusal,
    script_file_paths,
    script_parameter_names,
)
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.project import FORMAT_VERSION, MAX_FORMAT_VERSION, ProjectFileError, new_project, validate_project
from analytics_studio.query_parameters import QueryParameterError, parameter_values, validate_query_parameters
from analytics_studio.transformations import TransformationError


def record(name: str, kind: str, value: str) -> dict:
    return {"name": name, "type": kind, "current_value": value}


def one_column(expression: str, column_type: str = "number") -> str:
    """A script whose one-row table holds the expression in column A."""
    return f"let S = #table(type table [A = {column_type}], {{{{{expression}}}}}) in S"


def values_of(candidate) -> list:
    return [dict(row)["A"] for row in candidate.rows]


class ParameterEngineTests(unittest.TestCase):
    def bind(self, records: list[dict], script: str, name: str = "Q", query_names: tuple[str, ...] = ()):
        return evaluate_m_query(
            script, "source-1", name, parameters=validate_query_parameters(records), query_names=query_names,
        )

    def test_each_type_is_read_by_name(self) -> None:
        records = [
            record("T", "text", "hello"),
            record("L", "boolean", "TRUE"),
            record("D", "date", "2026-03-04"),
            record("DT", "datetime", "2026-03-04T05:06:07.5"),
            record("N", "whole_number", "42"),
            record("X", "decimal_number", "0.1"),
        ]
        script = (
            "let S = #table(type table [A = text, B = logical, C = date, D = datetime, E = number, F = number], "
            "{{T, L, D, DT, N, X}}) in S"
        )
        candidate = self.bind(records, script)
        row = dict(candidate.rows[0])
        self.assertEqual(row["A"], "hello")
        self.assertIs(row["B"], True)
        self.assertEqual(str(row["C"]), "2026-03-04")
        self.assertEqual(str(row["D"]), "2026-03-04 05:06:07.500000")
        self.assertEqual(float(row["E"]), 42.0)
        self.assertEqual(float(row["F"]), 0.1)

    def test_a_decimal_parameter_equals_the_same_literal_in_the_script(self) -> None:
        from_parameter = self.bind([record("X", "decimal_number", "0.1")], one_column("X"))
        from_literal = self.bind([], one_column("0.1"))
        self.assertEqual(values_of(from_parameter), values_of(from_literal))

    def test_a_whole_number_beyond_2_to_the_53_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "beyond 9,007,199,254,740,992"):
            self.bind([record("N", "whole_number", str(2 ** 53 + 1))], one_column("N"))

    def test_a_decimal_that_a_double_cannot_hold_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "not an exact number"):
            self.bind([record("X", "decimal_number", "0.1000000000000000055511151231257827")], one_column("X"))

    def test_an_overflowing_decimal_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "not an exact number|not a finite number"):
            self.bind([record("X", "decimal_number", "1e400")], one_column("X"))

    def test_a_zoned_datetime_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "time zone"):
            self.bind([record("D", "datetime", "2026-03-04T05:06:07Z")], one_column("D", "datetime"))

    def test_empty_text_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "empty text"):
            self.bind([record("T", "text", "")], one_column("T", "text"))

    def test_a_seventh_nonzero_fraction_digit_is_refused_and_a_zero_one_is_accepted(self) -> None:
        with self.assertRaisesRegex(QueryParameterError, "six fraction digits"):
            validate_query_parameters([record("D", "datetime", "2026-03-04T05:06:07.1234567")])
        accepted = validate_query_parameters([record("D", "datetime", "2026-03-04T05:06:07.1234560")])
        self.assertEqual(accepted[0]["current_value"], "2026-03-04T05:06:07.123456")

    def test_a_try_cannot_hide_a_parameter_refusal(self) -> None:
        script = one_column("try D otherwise 0", "number")
        with self.assertRaisesRegex(TransformationError, "time zone"):
            self.bind([record("D", "datetime", "2026-03-04T05:06:07Z")], script)

    def test_the_let_binding_wins_over_a_parameter(self) -> None:
        script = "let N = 5, S = #table(type table [A = number], {{N}}) in S"
        candidate = self.bind([record("N", "whole_number", "42")], script)
        self.assertEqual(float(values_of(candidate)[0]), 5.0)

    def test_quoted_names_read_the_parameter_and_case_differs(self) -> None:
        candidate = self.bind([record("N", "whole_number", "42")], one_column('#"N"'))
        self.assertEqual(float(values_of(candidate)[0]), 42.0)
        with self.assertRaisesRegex(TransformationError, "refers to n"):
            self.bind([record("N", "whole_number", "42")], one_column("n"))

    def test_an_unbound_name_that_is_not_a_parameter_is_still_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "refers to Missing"):
            self.bind([record("N", "whole_number", "42")], one_column("Missing"))

    def test_hash_shared_in_a_script_that_reads_a_parameter_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "#shared"):
            self.bind([record("N", "whole_number", "1")], one_column("N + 0 * List.Count(Table.ColumnNames(#shared))"))

    def test_value_metadata_on_a_parameter_is_refused(self) -> None:
        with self.assertRaisesRegex(TransformationError, "Value.Metadata"):
            self.bind([record("N", "whole_number", "1")], one_column("Value.Metadata(N)"))

    def test_a_parameter_named_like_a_query_is_refused_only_when_the_script_reads_it(self) -> None:
        # REF1a fix 2: the same-name check is an authoring check on names the script reads
        with self.assertRaisesRegex(TransformationError, "same name as a query"):
            self.bind([record("Q", "whole_number", "1")], one_column("Q"), name="Q")
        with self.assertRaisesRegex(TransformationError, "same name as a query"):
            self.bind([record("Other", "whole_number", "1")], one_column("Other"), query_names=("Other",))
        self.assertEqual(
            values_of(self.bind([record("Q", "whole_number", "1")], one_column("1"), name="Q")), [1],
        )

    def test_a_parameter_the_script_does_not_read_does_not_refuse_the_query(self) -> None:
        candidate = self.bind([record("Unused", "datetime", "2026-03-04T05:06:07Z")], one_column("1"))
        self.assertEqual(float(values_of(candidate)[0]), 1.0)

    def test_script_file_paths_only_parses(self) -> None:
        self.assertEqual(script_file_paths("let S = Missing in S"), ())

    def test_parameter_values_carry_their_records_to_a_session(self) -> None:
        records = validate_query_parameters([record("N", "whole_number", "3")])
        self.assertEqual(parameter_values(records, []).query_parameter_records, records)


class ParameterControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.local_table_dialogs.QMessageBox"):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        timer_patcher = patch("analytics_studio.controller.QTimer")
        timer_patcher.start()
        self.addCleanup(timer_patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str) -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def script_query(self, controller: StudioController, name: str, script: str) -> str:
        self.assertTrue(controller.create_query_from_script(name, script), controller.statusMessage)
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def test_a_script_query_reads_the_current_project_parameter(self) -> None:
        controller = self.controller("create.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        source_id = self.script_query(controller, "Reads", one_column("N"))
        self.assertEqual(float(values_of(controller._loaded_candidates[source_id])[0]), 7.0)

    def test_opening_a_project_binds_the_opened_projects_parameters_not_the_loaded_ones(self) -> None:
        writer = self.controller("writer.ini")
        writer._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "1")])
        self.script_query(writer, "Reads", one_column("N"))
        path = self.root / "with_parameter.studio"
        self.assertTrue(writer._save_to(path), writer.statusMessage)

        other = self.controller("other.ini")
        other._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "2")])
        self.assertTrue(other.open_project_path(path), other.statusMessage)
        source_id = next(
            str(item["id"]) for item in other._project["data_sources"] if item.get("name") == "Reads"
        )
        self.assertEqual(float(values_of(other._loaded_candidates[source_id])[0]), 1.0)

    def test_a_missing_parameter_on_load_is_that_querys_error_not_a_rejected_file(self) -> None:
        document = new_project("Missing parameter")
        document["data_sources"] = [{
            "id": "s1", "name": "Reads", "kind": "m_query", "m_script": one_column("Gone"),
            "transform_steps": [],
        }]
        validated = validate_project(deepcopy(document))
        self.assertEqual(validated["data_sources"][0]["kind"], "m_query")
        with self.assertRaisesRegex(TransformationError, "refers to Gone"):
            evaluate_m_query(validated["data_sources"][0]["m_script"], "s1", "Reads", parameters=[])


class ParameterFormatVersionTests(unittest.TestCase):
    def document_with_script(self, script: str, parameters: list[dict]) -> dict:
        document = new_project("Format version")
        document["query_parameters"] = validate_query_parameters(parameters)
        document["data_sources"] = [{
            "id": "s1", "name": "Reads", "kind": "m_query", "m_script": script, "transform_steps": [],
        }]
        return document

    def test_the_newest_version_is_98(self) -> None:
        self.assertEqual(MAX_FORMAT_VERSION, 101)  # UX22.A3
        self.assertEqual(FORMAT_VERSION, 95)

    def test_a_script_that_reads_a_parameter_is_written_at_98(self) -> None:
        document = self.document_with_script(one_column("N"), [record("N", "whole_number", "1")])
        self.assertEqual(validate_project(deepcopy(document))["format_version"], 98)

    def test_a_script_without_a_parameter_read_stays_below_98(self) -> None:
        document = self.document_with_script(one_column("1"), [record("N", "whole_number", "1")])
        self.assertLess(validate_project(deepcopy(document))["format_version"], 98)

    def test_a_version_97_file_opens_and_a_version_98_file_opens_while_99_is_refused(self) -> None:
        document = self.document_with_script(one_column("1"), [])
        document["format_version"] = 97
        self.assertLess(validate_project(deepcopy(document))["format_version"], 98)
        document["format_version"] = 98
        validate_project(deepcopy(document))
        document["format_version"] = 102  # UX22.A3: 101 is now the newest version this build reads
        with self.assertRaises(ProjectFileError):
            validate_project(deepcopy(document))


class ParameterChangeRefusalTests(unittest.TestCase):
    """Item 4: a parameter that a saved or staged script reads is read-only (value, type, name, deletion)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.local_table_dialogs.QMessageBox"):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        timer_patcher = patch("analytics_studio.controller.QTimer")
        timer_patcher.start()
        self.addCleanup(timer_patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str) -> StudioController:
        return StudioController(self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat))

    def script_query(self, controller: StudioController, name: str, script: str) -> str:
        self.assertTrue(controller.create_query_from_script(name, script), controller.statusMessage)
        return next(
            str(item["id"]) for item in controller._project["data_sources"]
            if str(item.get("query_name", item.get("name", ""))) == name
        )

    def test_a_changed_value_of_a_read_parameter_is_refused_naming_both(self) -> None:
        message = parameter_change_refusal(
            [record("N", "whole_number", "1")], [record("N", "whole_number", "2")],
            [("Reads", one_column("N"))],
        )
        self.assertIsNotNone(message)
        self.assertIn("The parameter N", message)
        self.assertIn("the query Reads", message)

    def test_a_changed_type_of_a_read_parameter_is_refused(self) -> None:
        message = parameter_change_refusal(
            [record("N", "whole_number", "1")], [record("N", "text", "1")], [("Reads", one_column("N"))],
        )
        self.assertIn("The parameter N", message)

    def test_a_renamed_or_deleted_read_parameter_is_refused(self) -> None:
        renamed = parameter_change_refusal(
            [record("N", "whole_number", "1")], [record("M", "whole_number", "1")], [("Reads", one_column("N"))],
        )
        deleted = parameter_change_refusal([record("N", "whole_number", "1")], [], [("Reads", one_column("N"))])
        self.assertIn("The parameter N", renamed)
        self.assertIn("The parameter N", deleted)

    def test_a_description_only_edit_is_allowed(self) -> None:
        old = [{**record("N", "whole_number", "1"), "description": "old"}]
        new = [{**record("N", "whole_number", "1"), "description": "new"}]
        self.assertIsNone(parameter_change_refusal(old, new, [("Reads", one_column("N"))]))

    def test_a_change_to_a_parameter_no_script_reads_is_allowed(self) -> None:
        old = [record("N", "whole_number", "1"), record("K", "text", "a")]
        new = [record("N", "whole_number", "1"), record("K", "text", "b")]
        self.assertIsNone(parameter_change_refusal(old, new, [("Reads", one_column("N"))]))

    def test_a_name_in_a_string_literal_is_not_a_read(self) -> None:
        self.assertEqual(script_parameter_names('let S = "N" in S', {"N"}), ())
        self.assertEqual(script_parameter_names(one_column("N"), {"N"}), ("N",))

    def test_the_refusal_is_raised_by_the_commit_path_and_leaves_the_project_unchanged(self) -> None:
        controller = self.controller("session.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        self.script_query(controller, "Reads", one_column("N"))
        edited = validate_query_parameters([record("N", "whole_number", "8")])
        self.assertFalse(controller._commit_transform_session({}, query_parameters=edited))
        self.assertIn("The parameter N", controller.statusMessage)
        self.assertIn("the query Reads", controller.statusMessage)
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "7")

    def test_a_staged_script_that_reads_the_parameter_refuses_a_change_to_an_unread_saved_one(self) -> None:
        controller = self.controller("session.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        self.script_query(controller, "Plain", "let S = #table(type table [A = number], {{1}}) in S")
        plain_id = next(
            str(item["id"]) for item in controller._project["data_sources"] if item.get("name") == "Plain"
        )
        staged = {plain_id: {"m_script": one_column("N"), "name": "Staged"}}
        edited = validate_query_parameters([record("N", "whole_number", "8")])
        self.assertFalse(controller._commit_transform_session(staged, query_parameters=edited))
        self.assertIn("the query Staged", controller.statusMessage)

    def test_a_script_query_being_deleted_in_the_session_does_not_refuse_the_change(self) -> None:
        controller = self.controller("session.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        self.script_query(controller, "Reads", one_column("N"))
        reader_id = next(
            str(item["id"]) for item in controller._project["data_sources"] if item.get("name") == "Reads"
        )
        texts = controller._script_texts_for_parameter_check({}, {reader_id})
        self.assertEqual(texts, [])

    def test_manage_parameters_refuses_a_read_change_and_keeps_the_session_values(self) -> None:
        from analytics_studio import local_table_dialogs as tables

        errors: list[str] = []
        edited = validate_query_parameters([record("N", "whole_number", "9")])

        class AcceptedDialog:
            parameters = edited

            def __init__(self, *args, **kwargs) -> None:
                pass

            def exec(self) -> int:
                return tables.QDialog.DialogCode.Accepted

        session = SimpleNamespace(
            _save_active_query_state=lambda: None,
            _query_parameters=validate_query_parameters([record("N", "whole_number", "7")]),
            _query_states={"s1": {
                "name": "Reads", "m_script": one_column("N"), "source_record": {"kind": "m_query"},
            }},
            _deleted_query_ids=set(),
            _show_error=errors.append,
        )
        with patch.object(tables, "ManageQueryParametersDialog", AcceptedDialog):
            tables.TransformDataDialog._manage_query_parameters(session)
        self.assertEqual(session._query_parameters[0]["current_value"], "7")
        self.assertIn("The parameter N", errors[0])


class ParameterPreviewDialogTests(unittest.TestCase):
    """Item 3: the Blank Query and Advanced Editor previews bind the parameters they are given."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def dialog(self, script: str, **kwargs):
        from analytics_studio.power_query_m import PowerQueryMEditorDialog

        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": "Q"}, notices=[],
            source_id="blank-query", column_types={},
        )
        dialog = PowerQueryMEditorDialog(
            empty, [], "Q", initial_script=script, whole_query=True, **kwargs,
        )
        dialog._preview_whole_query(script)
        return dialog

    def test_the_preview_binds_the_given_parameter_and_enables_done(self) -> None:
        dialog = self.dialog(one_column("N"), script_parameters=[record("N", "whole_number", "7")])
        self.assertIsNotNone(dialog._candidate)
        self.assertTrue(dialog.done_button.isEnabled())

    def test_the_preview_without_the_parameter_is_refused_as_an_unbound_name(self) -> None:
        dialog = self.dialog(one_column("N"))
        self.assertIsNone(dialog._candidate)
        self.assertFalse(dialog.done_button.isEnabled())

    def test_the_preview_refuses_a_parameter_named_like_another_query(self) -> None:
        dialog = self.dialog(
            one_column("N"), script_parameters=[record("N", "whole_number", "7")], script_query_names=("N",),
        )
        self.assertIsNone(dialog._candidate)
        self.assertFalse(dialog.done_button.isEnabled())
        self.assertIn("same name as a query", dialog.status_label.text())


class ParameterFix1Tests(unittest.TestCase):
    """REF1a fix 1: the lock, the open path, the same-name check, Value.Metadata and the comma fraction."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for target in ("analytics_studio.controller.QMessageBox", "analytics_studio.local_table_dialogs.QMessageBox"):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        timer_patcher = patch("analytics_studio.controller.QTimer")
        timer_patcher.start()
        self.addCleanup(timer_patcher.stop)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str) -> StudioController:
        return ParameterControllerTests.controller(self, name)

    def script_query(self, controller: StudioController, name: str, script: str) -> str:
        return ParameterControllerTests.script_query(self, controller, name, script)

    def id_of(self, controller: StudioController, name: str) -> str:
        return next(
            str(item["id"]) for item in controller._project["data_sources"] if item.get("name") == name
        )

    # ---- the real Transform Data session: its dialogs, its Advanced Editor, its Manage Parameters, its Close & Apply

    def run_session(self, controller: StudioController, action) -> bool:
        """Runs the steps in the real Transform Data dialog, then clicks Close & Apply (the dialog's own accept)."""
        def close_and_apply(dialog: TransformDataDialog) -> QDialog.DialogCode:
            action(dialog)
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=close_and_apply):
            return controller.transform_data_dialog()

    def stage_parameters(self, dialog: TransformDataDialog, parameters: list[dict]) -> None:
        def manager_apply(manager: ManageQueryParametersDialog):
            manager._parameters = deepcopy(parameters)
            manager._accept_parameters()
            return QDialog.DialogCode.Accepted

        with patch.object(ManageQueryParametersDialog, "exec", new=manager_apply):
            dialog._manage_query_parameters()

    def edit_script(self, dialog: TransformDataDialog, query_name: str, script: str) -> dict:
        """Select the script query, open its real Advanced Editor, set the text and click Done. Returns what Done did."""
        query_id = next(
            query_id for query_id, state in dialog._query_states.items() if state.get("name") == query_name
        )
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        done: dict = {}

        def editor_exec(editor: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            editor.editor.setPlainText(script)
            editor._preview_query()  # what the editor's debounce timer runs after a text change (no event loop here)
            editor.done_button.click()
            done.update(
                accepted=editor.result() == QDialog.DialogCode.Accepted,
                message=editor.status_label.text(),
                text=editor.editor.toPlainText(),
            )
            return QDialog.DialogCode.Accepted if done["accepted"] else QDialog.DialogCode.Rejected

        with patch.object(PowerQueryMEditorDialog, "exec", new=editor_exec):
            dialog._open_advanced_editor()
        self.assertTrue(done, f"the Advanced Editor did not open for {query_name}")
        return done

    def saved_script(self, controller: StudioController, query_id: str) -> str:
        return next(
            str(item["m_script"]) for item in controller._project["data_sources"] if str(item.get("id")) == query_id
        )

    def save_and_reopen(self, controller: StudioController, name: str) -> StudioController:
        path = self.root / name
        self.assertTrue(controller._save_to(path), controller.statusMessage)
        reopened = self.controller("reopened-" + name + ".ini")
        self.assertTrue(reopened.open_project_path(path), reopened.statusMessage)
        return reopened

    def test_a_step_query_that_reads_a_parameter_does_not_lock_it(self) -> None:
        # the Manage Parameters path collects the session's query states: only script queries are checked
        from analytics_studio import local_table_dialogs as tables

        errors: list[str] = []
        edited = validate_query_parameters([record("N", "whole_number", "8")])

        class AcceptedDialog:
            parameters = edited

            def __init__(self, *args, **kwargs) -> None:
                pass

            def exec(self) -> int:
                return tables.QDialog.DialogCode.Accepted

        session = SimpleNamespace(
            _save_active_query_state=lambda: None,
            _query_parameters=validate_query_parameters([record("N", "whole_number", "7")]),
            # a step query whose stored M text reads N; it is not a script query, so the lock ignores its text
            _query_states={"step": {
                "name": "Steps", "m_script": one_column("N"), "source_record": {"kind": "inline"},
                "is_unavailable": True,  # the refresh loop skips it: no rows are re-run in this fake session
            }},
            _deleted_query_ids=set(),
            _show_error=errors.append,
            _clear_error=lambda: None,
            _query_order=["step"],
            _active_query_id="step",
            _parameter_values=lambda: {},
            _refresh_staged_query_dependencies=lambda: None,
            _switch_query=lambda row, force_reload=False: None,
        )
        with patch.object(tables, "ManageQueryParametersDialog", AcceptedDialog):
            tables.TransformDataDialog._manage_query_parameters(session)
        self.assertEqual(errors, [])
        self.assertEqual(session._query_parameters[0]["current_value"], "8")

    def test_a_project_with_a_query_and_parameter_named_alike_opens_and_stays_format_98_free(self) -> None:
        writer = self.controller("plain.ini")
        writer._project["query_parameters"] = validate_query_parameters([
            record("Plain", "text", "x"), record("Types", "text", ""),
        ])
        self.script_query(writer, "Plain", "let S = #table(type table [A = number], {{1}}) in S")
        self.script_query(writer, "Types", "let Types = 2 in #table(type table [A = number], {{Types}})")
        path = self.root / "plain.studio"
        self.assertTrue(writer._save_to(path), writer.statusMessage)
        document = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotEqual(document["format_version"], MAX_FORMAT_VERSION)

        other = self.controller("plain_other.ini")
        self.assertTrue(other.open_project_path(path), other.statusMessage)
        self.assertIn("Types", [item["name"] for item in other._project["query_parameters"]])
        self.assertIn(self.id_of(other, "Types"), other._loaded_candidates)
        self.assertIn(self.id_of(other, "Plain"), other._loaded_candidates)
        self.assertTrue(other._commit_transform_session({}, query_parameters=validate_query_parameters([
            record("Plain", "text", "y"), record("Types", "text", ""),
        ])), other.statusMessage)

    def test_a_script_that_reads_a_parameter_still_loads_after_a_colliding_query_is_added(self) -> None:
        writer = self.controller("collide.ini")
        writer._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        reads_id = self.script_query(writer, "Reads", one_column("N"))
        self.script_query(writer, "N", "let S = #table(type table [A = number], {{1}}) in S")
        path = self.root / "collide.studio"
        self.assertTrue(writer._save_to(path), writer.statusMessage)

        other = self.controller("collide_other.ini")
        self.assertTrue(other.open_project_path(path), other.statusMessage)
        source_id = self.id_of(other, "Reads")
        self.assertEqual(float(values_of(other._loaded_candidates[source_id])[0]), 7.0)
        self.assertTrue(reads_id)

    def test_stopping_a_read_in_the_session_then_changing_the_parameter_applies_every_edit(self) -> None:
        controller = self.controller("stop.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        reads_id = self.script_query(controller, "Reads", one_column("N"))
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            seen["stop"] = self.edit_script(dialog, "Reads", one_column("1"))  # the staged text stops reading N
            self.stage_parameters(dialog, [record("N", "whole_number", "8")])  # so N may now change
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertTrue(seen["stop"]["accepted"], seen["stop"]["message"])
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "8")
        self.assertEqual(self.saved_script(controller, reads_id), one_column("1"))
        reopened = self.save_and_reopen(controller, "stop.studio")
        self.assertEqual(reopened._project["query_parameters"][0]["current_value"], "8")
        self.assertEqual(self.saved_script(reopened, reads_id), one_column("1"))
        self.assertEqual(float(values_of(reopened._loaded_candidates[reads_id])[0]), 1.0)

    def test_a_script_edit_that_reads_a_parameter_changed_in_the_session_is_refused_at_done(self) -> None:
        controller = self.controller("done.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        plain_id = self.script_query(controller, "Plain", one_column("1"))
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [record("N", "whole_number", "8")])  # no script reads N yet: allowed
            seen["edit"] = self.edit_script(dialog, "Plain", one_column("N"))  # Done refuses: saved N is 7
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertFalse(seen["edit"]["accepted"])
        self.assertIn("N", seen["edit"]["message"])
        self.assertIn("Apply the parameter change first", seen["edit"]["message"])
        self.assertEqual(seen["edit"]["text"], one_column("N"))  # the editor keeps the text
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "8")  # the session is applied
        self.assertEqual(self.saved_script(controller, plain_id), one_column("1"))

    def test_applying_the_parameter_change_first_then_editing_the_script_is_accepted(self) -> None:
        controller = self.controller("apply_first.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        plain_id = self.script_query(controller, "Plain", one_column("1"))
        def apply_parameter(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [record("N", "whole_number", "8")])
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, apply_parameter), controller.statusMessage)
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            seen["edit"] = self.edit_script(dialog, "Plain", one_column("N"))
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertTrue(seen["edit"]["accepted"], seen["edit"]["message"])
        reopened = self.save_and_reopen(controller, "apply_first.studio")
        self.assertEqual(self.saved_script(reopened, plain_id), one_column("N"))
        self.assertEqual(float(values_of(reopened._loaded_candidates[plain_id])[0]), 8.0)

    def test_a_parameter_added_in_the_session_is_readable_by_a_script_edit(self) -> None:
        controller = self.controller("added.ini")
        plain_id = self.script_query(controller, "Plain", one_column("1"))
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [record("N", "whole_number", "8")])
            seen["edit"] = self.edit_script(dialog, "Plain", one_column("N"))
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertTrue(seen["edit"]["accepted"], seen["edit"]["message"])
        reopened = self.save_and_reopen(controller, "added.studio")
        self.assertEqual(float(values_of(reopened._loaded_candidates[plain_id])[0]), 8.0)

    def test_a_description_only_change_lets_a_script_edit_read_the_parameter(self) -> None:
        controller = self.controller("described.ini")
        controller._project["query_parameters"] = validate_query_parameters(
            [{**record("N", "whole_number", "7"), "description": "first"}],
        )
        plain_id = self.script_query(controller, "Plain", one_column("1"))
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            self.stage_parameters(dialog, [{**record("N", "whole_number", "7"), "description": "second"}])
            seen["edit"] = self.edit_script(dialog, "Plain", one_column("N"))
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertTrue(seen["edit"]["accepted"], seen["edit"]["message"])
        self.assertEqual(self.saved_script(controller, plain_id), one_column("N"))

    def test_stop_reading_change_then_read_again_in_one_session_refuses_only_the_last_read(self) -> None:
        controller = self.controller("again.ini")
        controller._project["query_parameters"] = validate_query_parameters([record("N", "whole_number", "7")])
        reads_id = self.script_query(controller, "Reads", one_column("N"))
        seen: dict = {}

        def action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            seen["stop"] = self.edit_script(dialog, "Reads", one_column("1"))
            self.stage_parameters(dialog, [record("N", "whole_number", "8")])
            seen["again"] = self.edit_script(dialog, "Reads", one_column("N"))  # saved N is 7: refused
            return QDialog.DialogCode.Accepted

        self.assertTrue(self.run_session(controller, action), controller.statusMessage)
        self.assertTrue(seen["stop"]["accepted"], seen["stop"]["message"])
        self.assertFalse(seen["again"]["accepted"])
        self.assertIn("N", seen["again"]["message"])
        self.assertEqual(self.saved_script(controller, reads_id), one_column("1"))
        self.assertEqual(controller._project["query_parameters"][0]["current_value"], "8")

    def test_a_parameter_named_underscore_is_refused_when_a_script_reads_it_outside_each(self) -> None:
        records = validate_query_parameters([record("_", "whole_number", "5")])
        with self.assertRaisesRegex(TransformationError, "reads _ outside an each"):
            evaluate_m_query(one_column("try _ otherwise 0"), "s", "Q", parameters=records)

    def test_underscore_inside_each_still_binds_the_row_when_a_parameter_is_named_underscore(self) -> None:
        records = validate_query_parameters([record("_", "whole_number", "5")])
        candidate = evaluate_m_query(
            one_column("List.Sum(List.Transform({1, 2}, each _ + 1))"), "s", "Q", parameters=records,
        )
        self.assertEqual(float(values_of(candidate)[0]), 5.0)

    def test_value_metadata_is_refused_in_every_form_on_a_parameter(self) -> None:
        records = validate_query_parameters([record("N", "whole_number", "7")])
        forms = (
            "Record.FieldCount(Value.Metadata(N))",
            "let x = N in Record.FieldCount(Value.Metadata(x))",
            "let f = Value.Metadata in Record.FieldCount(f(N))",
            "Record.FieldCount(Value.Metadata({N}{0}))",
        )
        for expression in forms:
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(TransformationError, "Value.Metadata"):
                    evaluate_m_query(one_column(expression), "s", "Q", parameters=records)

    def test_a_datetime_parameter_with_a_comma_seventh_fraction_digit_is_refused(self) -> None:
        with self.assertRaisesRegex(QueryParameterError, "six fraction digits"):
            validate_query_parameters([record("D", "datetime", "2026-03-04T05:06:07,1234567")])
        self.assertEqual(
            validate_query_parameters([record("D", "datetime", "2026-03-04T05:06:07,1234560")])[0]["type"],
            "datetime",
        )


if __name__ == "__main__":
    unittest.main()
