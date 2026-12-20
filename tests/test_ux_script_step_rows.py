"""Applied Steps rows for a script step (B1b-2): one row per binding, view only.

A script whose ``in`` is a plain name equal to its last binding shows one row per binding. The last row is the script
step; the other rows are bindings. A middle binding row previews its own value and changes nothing; the actions that
would add or edit steps at a middle row are refused, and the user actions on a script row (Delete, Rename, Move,
Properties, Edit Settings, Update) are off, except Delete Until End on the second binding row.
"""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox

from analytics_studio import local_table_dialogs as ltd
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import BINDING_LOCK_TEXT, TransformDataDialog
from analytics_studio.m_script_view import binding_expression, shows_steps, step_names

SCRIPT_TWO = (
    'let Source = #"Sales", T = Table.AddColumn(Source, "Label", each [Region] & "!", type text), '
    'U = Table.SelectRows(T, each [Amount] <> "2") in U'
)
SCRIPT_ONE = (
    'let Source = #"Sales", T = Table.AddColumn(Source, "Label", each [Region] & "!", type text) in T'
)
SCRIPT_BAD_MIDDLE = (
    'let Source = #"Sales", T = 1 + "a", U = Table.SelectRows(Source, each [Amount] <> "2") in U'
)
REMOVE_2 = {"op": "remove_column", "column": "Column2"}
REMOVE_3 = {"op": "remove_column", "column": "Column3"}


def script_step(script: str) -> dict:
    return {"op": "m_script", "script": script, "source_binding": "Source"}


def make_source() -> ImportCandidate:
    headers = ["Column1", "Column2", "Column3", "Amount", "Region"]
    rows = [
        {"Column1": f"a{i}", "Column2": f"b{i}", "Column3": f"c{i}", "Amount": str(i),
         "Region": "East" if i % 2 else "West"}
        for i in range(1, 5)
    ]
    return ImportCandidate("inline", headers, rows, {}, [])


def digits_source() -> ImportCandidate:
    rows = [{"Code": "007", "Amount": "1"}, {"Code": "010", "Amount": "2"}]
    return ImportCandidate("inline", ["Code", "Amount"], rows, {}, [])


def row_texts(dialog: TransformDataDialog) -> list[str]:
    return [dialog.step_list.item(row).text() for row in range(dialog.step_list.count())]


def grid_values(dialog: TransformDataDialog) -> list[list[str]]:
    model = dialog.preview.model()
    return [
        [str(model.data(model.index(r, c))) for c in range(model.columnCount())]
        for r in range(model.rowCount())
    ]


class ScriptRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def open_dialog(self, steps: list[dict], source: ImportCandidate | None = None, **kwargs) -> TransformDataDialog:
        dialog = TransformDataDialog(source or make_source(), steps=steps, query_name="Sheet_1", **kwargs)
        dialog.resize(1300, 800)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        return dialog

    def select_row(self, dialog: TransformDataDialog, row: int) -> None:
        dialog.step_list.setCurrentRow(row)
        self.app.processEvents()

    def pick(self, dialog: TransformDataDialog, column: str) -> None:
        model = dialog.preview.model()
        headers = [str(model.headerData(c, Qt.Orientation.Horizontal)) for c in range(model.columnCount())]
        index = headers.index(column)
        dialog.preview.selectColumn(index)
        dialog.preview.setCurrentIndex(dialog.preview.model().index(0, index))

    def state_snapshot(self, dialog: TransformDataDialog) -> tuple:
        candidate = dialog._preview_candidate
        return (
            copy.deepcopy(dialog._steps),
            copy.deepcopy(dialog._step_metadata),
            list(candidate.headers),
            copy.deepcopy(candidate.rows),
            dialog._insert_at,
            copy.deepcopy(dialog._query_states),
            copy.deepcopy(dialog._group_aggregations),
        )

    # 1. Rows and names

    def test_last_binding_gives_one_row_per_binding(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.assertEqual(row_texts(dialog)[1:4], ["Source", "T", "U"])
        self.assertEqual(dialog._row_binding, {1: (1, "Source"), 2: (1, "T"), 3: (1, "U")})
        self.assertEqual(dialog._step_rows, [0, None, None, 1])
        self.assertEqual(step_names(SCRIPT_TWO, "Source"), ["Source", "T", "U"])

    def test_earlier_body_gives_one_row_for_the_whole_script(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO.replace("in U", "in T"))])
        self.assertEqual(dialog._row_binding, {})
        self.assertEqual(dialog.step_list.count(), 2)
        self.assertEqual(dialog._step_rows, [0, 1])

    def test_shows_steps_rules(self) -> None:
        self.assertTrue(shows_steps(SCRIPT_TWO, "Source"))
        self.assertTrue(shows_steps(SCRIPT_TWO + " // trailing comment", "Source"))
        self.assertTrue(shows_steps(SCRIPT_TWO.replace("in U", "in U /* note */"), "Source"))
        self.assertTrue(shows_steps(SCRIPT_TWO.replace("in U", 'in #"U"'), "Source"))
        self.assertFalse(shows_steps(SCRIPT_TWO.replace("in U", "in T"), "Source"))
        self.assertFalse(shows_steps(SCRIPT_TWO.replace("in U", "in @U"), "Source"))
        self.assertFalse(shows_steps(SCRIPT_TWO.replace("in U", "in (U)"), "Source"))
        self.assertFalse(shows_steps(SCRIPT_TWO.replace("in U", "in T & U"), "Source"))
        self.assertFalse(shows_steps(SCRIPT_TWO.replace("in U", "in"), "Source"))
        self.assertFalse(shows_steps("let Source = #\"Sales\", T = Table.AddColumn(Source \"x\" in T", "Source"))

    def test_parenthesised_and_inclusive_bodies_show_one_row(self) -> None:
        for body in ("in (U)", "in @U"):
            with self.subTest(body=body):
                dialog = self.open_dialog([script_step(SCRIPT_TWO.replace("in U", body))])
                self.assertEqual(dialog._row_binding, {})
                self.assertEqual(dialog.step_list.count(), 1)

    # 2. Script step among ordinary steps

    def test_selected_step_index_for_every_row_with_ordinary_steps_around(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.assertEqual(dialog.step_list.count(), 5)
        expected = {0: 0, 1: -1, 2: -1, 3: 1, 4: 2}
        for row, index in expected.items():
            self.select_row(dialog, row)
            self.assertEqual(dialog._selected_step_index(), index, f"row {row}")

    def test_selected_step_index_when_script_comes_first(self) -> None:
        dialog = self.open_dialog([script_step(SCRIPT_TWO), REMOVE_3])
        expected = {0: -1, 1: -1, 2: 0, 3: 1}
        for row, index in expected.items():
            self.select_row(dialog, row)
            self.assertEqual(dialog._selected_step_index(), index, f"row {row}")

    def test_middle_binding_input_is_the_output_of_earlier_steps(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.select_row(dialog, 2)
        model = dialog.preview.model()
        headers = [str(model.headerData(c, Qt.Orientation.Horizontal)) for c in range(model.columnCount())]
        self.assertEqual(headers, ["Column1", "Column3", "Amount", "Region", "Label"])
        self.assertEqual(model.rowCount(), 4)

    def test_text_column_of_digits_stays_text_in_binding_input(self) -> None:
        dialog = self.open_dialog([script_step(SCRIPT_ONE.replace("[Region] & \"!\"", "[Code] & \"!\""))],
                                  source=digits_source())
        self.select_row(dialog, 2)
        self.assertEqual(grid_values(dialog)[0][-1], "007!")

    # B1c: column types on script binding rows, and binding names reserved for generated step names

    SCRIPT_TYPED = (
        'let Source = #"Sales", T = Table.TransformColumnTypes(Source, {{"Amount", Int64.Type}, {"Day", type date}}), '
        'U = Table.SelectRows(T, each [Amount] <> "2") in U'
    )
    SCRIPT_CUSTOM1 = 'let Source = #"Sales", Custom1 = Table.SelectRows(Source, each [Amount] <> "2") in Custom1'

    def day_source(self) -> ImportCandidate:
        # Leading zeros and empty cells keep the source columns text (a date-looking or plain number would be detected).
        rows = [{"Day": "", "Amount": f"00{i}"} for i in range(1, 4)]
        return ImportCandidate("inline", ["Day", "Amount"], rows, {}, [])

    def header_types(self, dialog: TransformDataDialog) -> dict[str, str]:
        return {profile["name"]: profile["type"] for profile in dialog.preview_header._profiles}

    def test_changed_type_binding_row_shows_column_types_and_the_row_before_stays_text(self) -> None:
        dialog = self.open_dialog([script_step(self.SCRIPT_TYPED)], source=self.day_source())
        self.assertEqual(row_texts(dialog), ["Source", "T", "U"])
        self.select_row(dialog, 0)
        self.assertEqual(self.header_types(dialog), {"Day": "text", "Amount": "text"})
        self.select_row(dialog, 1)
        self.assertEqual(self.header_types(dialog), {"Day": "date", "Amount": "whole_number"})
        self.select_row(dialog, 2)
        self.assertEqual(self.header_types(dialog), {"Day": "date", "Amount": "whole_number"})

    def test_insert_after_skips_binding_names_and_later_inserts_keep_counting(self) -> None:
        dialog = self.open_dialog([script_step(self.SCRIPT_CUSTOM1)])
        self.assertEqual(row_texts(dialog), ["Source", "Custom1"])
        self.assertTrue(dialog._insert_step_after(0))
        self.assertTrue(dialog._insert_step_after(0))
        self.assertEqual([meta.get("name") for meta in dialog._step_metadata[1:]], ["Custom3", "Custom2"])

    def test_rename_to_a_binding_name_is_refused_and_other_names_still_work(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(self.SCRIPT_CUSTOM1)])
        dialog._edit_selected_step_metadata(0, name="custom1")
        self.assertIsNone(dialog._step_metadata[0].get("name"))
        dialog._edit_selected_step_metadata(0, name="Mine")
        self.assertEqual(dialog._step_metadata[0].get("name"), "Mine")

    # 3. Middle binding rows: every locked action changes nothing

    def test_middle_binding_actions_change_nothing(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.select_row(dialog, 2)
        self.assertEqual(dialog._selected_binding(), (1, "T"))
        before = self.state_snapshot(dialog)
        model = dialog.preview.model()
        self.assertEqual(model.rowCount(), 4)
        dialog.formula_bar.setText("1 + 1")
        actions = [
            ("confirm", lambda: dialog._confirm_insert_step(), False),
            ("add", lambda: dialog._add_step({"op": "remove_column", "column": "Column1"}), False),
            ("insert after", lambda: dialog._insert_step_after_selection(
                {"op": "remove_column", "column": "Column1"}), False),
            ("operation combo", lambda: dialog._on_operation_combo_activated(0), None),
            ("group add", lambda: dialog._add_group_aggregation(), None),
            ("group remove", lambda: dialog._remove_group_aggregation(), None),
            ("formula", lambda: dialog._apply_formula_bar(), None),
            ("header menu", lambda: dialog._show_header_context_menu(0, QPoint(0, 0)), None),
            ("type menu", lambda: dialog._show_change_type_menu(0), None),
            ("column menu", lambda: dialog._show_preview_column_menu(0), None),
            ("keep errors", lambda: dialog._apply_keep_errors(), None),
            ("sort", lambda: dialog._select_ribbon_sort("asc"), None),
            ("data type", lambda: dialog._select_ribbon_data_type("text"), None),
            ("operation", lambda: dialog._select_ribbon_operation("replace_value"), None),
            ("direct index", lambda: dialog._add_direct_index_step(0, 1), None),
            ("unpivot", lambda: dialog._run_unpivot("columns"), None),
            ("preview sort", lambda: dialog._sort_preview_column("Amount", "asc"), None),
            ("detect types", lambda: dialog._detect_data_types(), None),
        ]
        with patch.object(QDialog, "exec", side_effect=AssertionError("dialog opened")):
            for name, action, expected in actions:
                # Fail at the first action that changes anything: a popup or dialog it opens is closed by a timer
                # so the test cannot block.
                self._close_popups_soon()
                value = action()
                self.app.processEvents()
                if expected is not None:
                    self.assertIs(value, expected, name)
                self.assertEqual(self.state_snapshot(dialog), before, name)
                self.assertEqual(dialog._selected_binding(), (1, "T"), name)
        self.assertEqual(dialog.error_label.text(), BINDING_LOCK_TEXT)

    def _close_popups_soon(self) -> None:
        def close() -> None:
            for widget in (QApplication.activePopupWidget(), QApplication.activeModalWidget()):
                if widget is not None:
                    widget.close()
        QTimer.singleShot(20, close)

    def test_middle_binding_does_not_change_the_final_preview(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        final = copy.deepcopy(dialog._preview_candidate.rows)
        self.select_row(dialog, 2)
        self.assertEqual(dialog._preview_candidate.rows, final)
        self.assertIn("at step T", dialog.count_label.text())

    # 4. Last binding row

    def test_last_row_ribbon_sort_appends_after_the_script(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.select_row(dialog, 3)
        self.assertEqual(dialog._selected_step_index(), 1)
        self.assertIsNone(dialog._selected_binding())
        self.assertTrue(dialog._selected_script_row())
        self.pick(dialog, "Amount")
        dialog._select_ribbon_sort("asc")
        self.assertEqual([step["op"] for step in dialog._steps], ["remove_column", "m_script", "sort_rows"])

    def test_last_row_controls_are_off_and_actions_change_nothing(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.select_row(dialog, 3)
        for button in (dialog.remove_button, dialog.up_button, dialog.down_button,
                       dialog.step_settings_button, dialog.update_button):
            self.assertFalse(button.isEnabled(), button.objectName())
        self.assertTrue(dialog.add_button.isEnabled())
        self.assertFalse(dialog.apply_formula_button.isEnabled())
        self.assertFalse(dialog.formula_edit_button.isEnabled())
        self.assertTrue(dialog.formula_bar.isReadOnly())
        self.assertFalse(dialog.apply_formula_button.isEnabled())
        self.assertEqual(dialog.formula_bar.text(), 'Table.SelectRows(T, each [Amount] <> "2")')

        before = self.state_snapshot(dialog)
        with patch.object(QMenu, "exec", side_effect=AssertionError("menu opened")), \
                patch.object(QDialog, "exec", side_effect=AssertionError("dialog opened")), \
                patch.object(QMessageBox, "question", side_effect=AssertionError("question asked")):
            dialog._remove_step_from_user()
            dialog._move_step(-1)
            dialog._move_step(1)
            dialog._edit_selected_step_settings()
            self.assertFalse(dialog._update_selected_step())
            dialog._rename_selected_step()
            dialog._describe_selected_step()
        self.assertEqual(self.state_snapshot(dialog), before)

    def test_last_row_menu_disables_the_script_actions(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.select_row(dialog, 3)
        menu, actions = dialog._build_step_context_menu(dialog._selected_step_index())
        for label in ("Edit Settings…", "Rename…", "Delete", "Move before", "Move after", "Properties..."):
            self.assertFalse(actions[label].isEnabled(), label)
        self.assertTrue(actions["Insert Step After"].isEnabled())
        self.assertFalse(actions["Delete Until End"].isEnabled())
        menu.deleteLater()

    def test_delete_until_end_from_an_ordinary_step_before_the_script_removes_everything(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        with patch.object(ltd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._delete_steps_until_end(0)
        self.assertEqual(dialog._steps, [])

    # 5. Delete Until End on the second binding row

    def test_delete_until_end_only_on_the_second_binding_row(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.assertTrue(dialog._is_second_binding_row(2))
        for row in (1, 3):
            self.assertFalse(dialog._is_second_binding_row(row), row)
        for row in (1, 2, 3):
            _menu, actions = dialog._build_binding_context_menu(row)
            self.assertEqual(actions["Delete Until End"].isEnabled(), row == 2, row)
            for label in ("Edit Settings…", "Rename…", "Delete", "Insert Step After", "Move before",
                          "Move after", "Properties..."):
                self.assertFalse(actions[label].isEnabled(), (row, label))

    def test_delete_until_end_on_the_second_row_removes_the_script_and_later_steps(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.select_row(dialog, 2)
        with patch.object(ltd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._delete_steps_until_end(dialog._row_binding[2][0])
        self.assertEqual([step["op"] for step in dialog._steps], ["remove_column"])

    def test_two_binding_script_second_row_is_the_last_row_and_enabled(self) -> None:
        two = 'let Source = #"Sales", T = Table.SelectRows(Source, each [Amount] <> "2") in T'
        dialog = self.open_dialog([script_step(two)])
        self.assertEqual(dialog._row_binding, {0: (0, "Source"), 1: (0, "T")})
        self.assertTrue(dialog._is_second_binding_row(1))
        self.select_row(dialog, 1)
        menu, actions = dialog._build_step_context_menu(0)
        self.assertTrue(actions["Delete Until End"].isEnabled())
        menu.deleteLater()

    # 6. Failing binding

    def test_failing_middle_binding_shows_its_error_and_the_one_before_previews(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_BAD_MIDDLE)])
        self.select_row(dialog, 2)
        self.assertEqual(dialog.count_label.text(), "Step T cannot be shown")
        self.assertIn("operator", dialog.error_label.text())
        self.assertEqual(dialog.preview.model().rowCount(), 0)
        self.select_row(dialog, 1)
        self.assertEqual(dialog.preview.model().rowCount(), 4)
        self.assertIn("at step Source", dialog.count_label.text())

    # 7. Close and Apply

    def test_close_and_apply_with_a_binding_row_selected_stores_the_same_table(self) -> None:
        def accepted(select_row: int | None):
            dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
            if select_row is not None:
                self.select_row(dialog, select_row)
            self._close_popups_soon()
            dialog._accept_candidate()
            return dialog.accepted_queries, dialog.steps

        self.assertEqual(accepted(2), accepted(None))

    # 8. Unlock on ordinary step, query switch and refresh

    def test_ordinary_step_selection_unlocks_the_controls(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.select_row(dialog, 2)
        self.assertFalse(dialog.remove_button.isEnabled())
        self.assertFalse(dialog.add_button.isEnabled())
        self.assertTrue(dialog.formula_bar.isReadOnly())
        self.assertFalse(dialog.apply_formula_button.isEnabled())
        self.select_row(dialog, 0)
        self.assertTrue(dialog.remove_button.isEnabled())
        self.assertFalse(dialog.formula_bar.isReadOnly())
        self.assertTrue(dialog.operation_combo.isEnabled())
        self.assertTrue(dialog.add_button.isEnabled())

    def test_refresh_unlocks_after_a_binding_row(self) -> None:
        source = make_source()
        dialog = self.open_dialog(
            [REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3],
            refresh_candidate=lambda *_args: (source, {}, {}),
        )
        self.select_row(dialog, 2)
        self.assertTrue(dialog._refresh_source_preview())
        self.app.processEvents()
        self.assertEqual(dialog._selected_binding(), None)
        self.assertFalse(dialog.formula_bar.isReadOnly())
        self.assertTrue(dialog.operation_combo.isEnabled())

    # 9. Save and reopen: no new project keys

    def test_saving_with_a_binding_row_selected_adds_no_keys(self) -> None:
        def saved(select_row: int | None) -> dict:
            dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
            if select_row is not None:
                self.select_row(dialog, select_row)
            dialog._save_active_query_state()
            return copy.deepcopy(dialog._query_states[dialog._active_query_id])

        plain = saved(None)
        with_binding = saved(2)
        self.assertEqual(set(with_binding), set(plain))
        self.assertEqual(with_binding, plain)


    # Small fix: a script step has no Settings page

    def test_script_step_has_no_settings_page(self) -> None:
        self.assertIn("m_script", TransformDataDialog._STEP_OPERATIONS_WITHOUT_SETTINGS)

    # 8. Switching query unlocks; coming back shows the binding rows again

    def test_query_switch_away_and_back_with_a_binding_row_selected(self) -> None:
        source = make_source()
        queries = [
            {"id": "a", "name": "Sheet_1", "candidate": source,
             "steps": [REMOVE_2, script_step(SCRIPT_TWO)]},
            {"id": "b", "name": "Other", "candidate": source, "steps": []},
        ]
        dialog = self.open_dialog(queries[0]["steps"], queries=queries, active_query_id="a")
        self.select_row(dialog, 2)
        self.assertEqual(dialog._selected_binding(), (1, "T"))
        self.assertTrue(dialog.formula_bar.isReadOnly())
        dialog._switch_query(1)
        self.app.processEvents()
        self.assertEqual(dialog._active_query_id, "b")
        self.assertIsNone(dialog._selected_binding())
        self.assertFalse(dialog.formula_bar.isReadOnly())
        dialog._switch_query(0)
        self.app.processEvents()
        self.assertEqual(dialog._active_query_id, "a")
        self.assertEqual(dialog._row_binding, {1: (1, "Source"), 2: (1, "T"), 3: (1, "U")})

    # 6b. The preview limit is said in the count label

    def test_binding_preview_says_when_rows_are_limited(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        with patch.object(ltd, "PREVIEW_LIMIT", 2), patch(
            "analytics_studio.m_script_view.PREVIEW_LIMIT", 2
        ):
            self.select_row(dialog, 2)
        self.assertEqual(dialog.preview.model().rowCount(), 2)
        self.assertIn("first 2 rows shown", dialog.count_label.text())

    # Review fix 1: the preview and the editor stay live; only the step-changing actions are guarded

    def assert_preview_and_editor_live(self, dialog: TransformDataDialog, label: str) -> None:
        self.assertTrue(dialog.preview.isEnabled(), label)
        self.assertTrue(dialog.preview.horizontalHeader().isEnabled(), label)
        self.assertTrue(dialog.preview.verticalScrollBar().isEnabled(), label)
        self.assertTrue(dialog.preview.horizontalScrollBar().isEnabled(), label)
        self.assertTrue(dialog.operation_combo.view().isEnabled(), label)
        self.assertTrue(dialog.editor_panel.isEnabled(), label)

    def test_preview_and_editor_stay_enabled_after_binding_rows_and_nothing_selected(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        for row in (2, 3, 1, 4, 0, -1):
            self.select_row(dialog, row)
            self.assert_preview_and_editor_live(dialog, f"row {row}")
        self.select_row(dialog, 2)
        self.assertEqual(dialog._selected_binding(), (1, "T"))
        self.assertTrue(dialog.preview.isEnabled())

    def test_preview_and_editor_stay_enabled_in_a_query_without_a_script(self) -> None:
        source = make_source()
        queries = [
            {"id": "a", "name": "Sheet_1", "candidate": source,
             "steps": [REMOVE_2, script_step(SCRIPT_TWO)]},
            {"id": "b", "name": "Other", "candidate": source, "steps": [REMOVE_3]},
        ]
        dialog = self.open_dialog(queries[0]["steps"], queries=queries, active_query_id="a")
        self.select_row(dialog, 2)
        dialog._switch_query(1)
        self.app.processEvents()
        self.assertEqual(dialog._active_query_id, "b")
        self.assert_preview_and_editor_live(dialog, "other query, binding row gone")
        self.select_row(dialog, 0)
        self.assert_preview_and_editor_live(dialog, "other query, ordinary step")

    # Review fix 2: a middle binding row has its column names in the header and profiles

    def test_middle_binding_row_header_names_come_from_its_own_table(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO), REMOVE_3])
        self.select_row(dialog, 2)
        names = [profile["name"] for profile in dialog.preview_header._profiles]
        self.assertEqual(names, ["Column1", "Column3", "Amount", "Region", "Label"])
        self.assertEqual(dialog.quality_table.rowCount(), 5)
        self.assertEqual(dialog.profile_table.rowCount(), 5)
        self.assertTrue(dialog.quality_table.item(4, 1).text().startswith("100.0%"))

    # UX7.3: Table.ReverseRows alone is now the Reverse Rows step, so these scripts wrap it in Table.Buffer to stay one m_script step
    # (expectation change).
    # Review fix 3: a ribbon step after a script never takes a binding name

    def test_ribbon_step_after_a_script_ending_in_a_binding_name_gets_a_suffix(self) -> None:
        script = (
            'let Source = #"Sales", #"Sorted Rows" = Table.Buffer(Table.ReverseRows(Source)) in #"Sorted Rows"'
        )
        dialog = self.open_dialog([script_step(script)])
        self.assertEqual(row_texts(dialog), ["Source", "Sorted Rows"])
        self.pick(dialog, "Amount")
        dialog._select_ribbon_sort("asc")
        self.app.processEvents()
        self.assertEqual([step["op"] for step in dialog._steps], ["m_script", "sort_rows"])
        self.assertEqual(dialog._applied_step_names()[1], "Sorted Rows1")
        self.assertEqual(row_texts(dialog)[-1], "Sorted Rows1")
        self.assertEqual(row_texts(dialog)[-2], "Sorted Rows")

    # Review fix 4: the last binding row's count label names the step

    def test_last_binding_row_count_label_says_at_step(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.select_row(dialog, 3)
        self.assertIn("at step U", dialog.count_label.text())
        self.assertNotIn("after step", dialog.count_label.text())

    # Review fix 5: a multi-line expression is shown on the one-line formula bar

    def test_multi_line_binding_shows_its_expression_read_only(self) -> None:
        script = (
            'let Source = #"Sales",\n    T = Table.SelectRows(Source,\n'
            '        each [Amount] <> "2"),\n    U = Table.Buffer(Table.ReverseRows(T))\nin U'
        )
        dialog = self.open_dialog([script_step(script)])
        self.select_row(dialog, 1)
        self.assertTrue(dialog.formula_bar.isReadOnly())
        self.assertTrue(dialog.formula_bar.isEnabled())
        self.assertNotIn("\n", dialog.formula_bar.text())
        self.assertEqual(dialog.formula_bar.text(), ltd._flatten_outside_text(
            binding_expression(script, "Source", "T")))
        self.assertIn('each [Amount] <> "2")', dialog.formula_bar.text())

    def test_flatten_keeps_text_literals_and_refuses_a_line_break_inside_one(self) -> None:
        self.assertEqual(ltd._flatten_outside_text('a\n  b "q  z" c'), 'a   b "q  z" c')
        self.assertIsNone(ltd._flatten_outside_text('a "x\ny" b'))
        self.assertEqual(ltd._flatten_outside_text('"a""b"\nc'), '"a""b" c')

    # Review fix 6: Delete Until End from the second binding row matches a query with no steps

    def test_delete_until_end_from_second_row_matches_a_query_with_no_steps(self) -> None:
        empty = self.open_dialog([])
        self.assertEqual(empty.step_list.count(), 0)
        self.assertTrue(empty.steps_empty_label.isVisible())

        dialog = self.open_dialog([script_step(SCRIPT_TWO)])
        self.select_row(dialog, 1)
        self.assertTrue(dialog._is_second_binding_row(1))
        with patch.object(ltd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._delete_steps_until_end(dialog._row_binding[1][0])
        self.app.processEvents()
        self.assertEqual(dialog._steps, [])
        self.assertEqual(dialog.step_list.count(), empty.step_list.count())
        self.assertEqual(dialog.steps_empty_label.isVisible(), empty.steps_empty_label.isVisible())

    def test_delete_until_end_from_second_row_keeps_the_earlier_steps_only(self) -> None:
        dialog = self.open_dialog([REMOVE_2, script_step(SCRIPT_TWO)])
        self.select_row(dialog, 2)
        with patch.object(ltd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._delete_steps_until_end(dialog._row_binding[2][0])
        self.app.processEvents()
        self.assertEqual(row_texts(dialog), ["Removed Columns"])


class ScriptSaveReopenTests(unittest.TestCase):
    """Item 9 for real: save a project with a script step, reopen it, and compare the keys and the script."""

    SCRIPT = (
        'let\n    Source = #"regions",\n    Rev = Table.Buffer(Table.ReverseRows(Source)),\n'
        '    Kept = Table.SelectRows(Rev, each [Revenue] <> "20")\nin\n    Kept'
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def rows_of_transform_dialog(self, controller: StudioController) -> list[list[str]]:
        rows: list[list[str]] = []

        def capture(dialog: TransformDataDialog) -> QDialog.DialogCode:
            rows.append([dialog.step_list.item(i).text() for i in range(dialog.step_list.count())])
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=capture):
            self.assertFalse(controller.transform_data_dialog())
        return rows

    def test_script_step_survives_save_and_reopen_with_no_new_keys(self) -> None:
        controller = StudioController(self.app, self.settings)
        source = self.root / "regions.csv"
        source.write_text("Region,Revenue\n East ,12\nWest,20\n", encoding="utf-8")
        self.assertTrue(controller._commit_import(source, parse_file(source)))

        def accept(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            dialog.editor.setPlainText(self.SCRIPT)
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        with patch.object(PowerQueryMEditorDialog, "exec", new=accept):
            self.assertTrue(controller.power_query_m_editor_dialog())
        query_id = controller._active_source_id
        record = next(item for item in controller._project["data_sources"] if item["id"] == query_id)
        self.assertEqual([step["op"] for step in record["transform_steps"]], ["m_script"])
        self.assertEqual(record["m_script"], self.SCRIPT)
        self.assertEqual(self.rows_of_transform_dialog(controller),
                         [["Source", "Rev", "Kept"]])
        keys_before = set(record)

        project = self.root / "script-step.npa"
        self.assertTrue(controller._save_to(project))
        reopened = StudioController(self.app, self.settings)
        self.assertTrue(reopened.open_project_path(project))
        reopened_record = next(
            item for item in reopened._project["data_sources"] if item["id"] == query_id
        )
        self.assertEqual(set(reopened_record), keys_before)
        self.assertEqual(reopened_record["m_script"], self.SCRIPT)
        self.assertEqual(reopened_record["transform_steps"], record["transform_steps"])
        self.assertFalse(any("binding" in key or "row" in key for key in reopened._project))
        self.assertEqual(self.rows_of_transform_dialog(reopened),
                         [["Source", "Rev", "Kept"]])


if __name__ == "__main__":
    unittest.main()
