"""Applied Steps list: actions with a middle step selected act on that step and nothing else.

Part 1 (this file's first group) runs on the unchanged dialog. Every test selects step 1 or step 2 of a
four-step query and checks the whole step list, the metadata alignment, and which step is selected
after the action. The helpers ``select`` and ``selected`` use the row-to-step helpers when they exist
and fall back to the plain list calls, so the same tests run before and after the refactor.
"""

from __future__ import annotations

import ast
import copy
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QListWidgetItem, QMessageBox, QPushButton

from analytics_studio import local_table_dialogs as ltd
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import TransformationError


def make_source() -> ImportCandidate:
    headers = ["Column1", "Column2", "Column3", "Amount", "Region"]
    rows = [
        {"Column1": f"a{i}", "Column2": f"b{i}", "Column3": f"c{i}", "Amount": str(i),
         "Region": "East" if i % 2 else "West"}
        for i in range(1, 5)
    ]
    return ImportCandidate("inline", headers, rows, {}, [])


def select(dialog: TransformDataDialog, index: int) -> None:
    getattr(dialog, "_select_step_row", dialog.step_list.setCurrentRow)(index)


def selected(dialog: TransformDataDialog) -> int:
    return getattr(dialog, "_selected_step_index", dialog.step_list.currentRow)()


class UxStepRowsTests(unittest.TestCase):
    EXPECTED_BASE = [
        "remove_column:Column2", "remove_column:Column3",
        "remove_column:Amount", "remove_column:Column1",
    ]

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def open_four_steps(self) -> TransformDataDialog:
        dialog = TransformDataDialog(make_source(), query_name="Sheet_1")
        dialog.resize(1300, 800)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        for column in ("Column2", "Column3", "Amount", "Column1"):
            self.pick(dialog, column)
            # Answer any unexpected Insert prompt with Cancel so a wrong selection fails, not hangs.
            prompts = self.with_prompt(dialog.ribbon_command_buttons["remove_column"].click, "Cancel")
            self.assertEqual(prompts, 0, "removing from the end of the list shows no prompt")
            self.app.processEvents()
        self.assertEqual(self.describe(dialog), self.EXPECTED_BASE)
        return dialog

    def pick(self, dialog: TransformDataDialog, column: str) -> None:
        model = dialog.preview.model()
        headers = [str(model.headerData(c, Qt.Orientation.Horizontal))
                   for c in range(model.columnCount())]
        index = headers.index(column)
        dialog.preview.selectColumn(index)
        dialog.preview.setCurrentIndex(dialog.preview.model().index(0, index))

    def with_prompt(self, action, answer: str = "Insert") -> int:
        """Run ``action``, answer the Insert-step prompt with ``answer``; return how often it showed."""
        seen = {"count": 0}

        def respond() -> None:
            box = self.app.activeModalWidget()
            if not (isinstance(box, QDialog) and box.objectName() == "powerQueryInsertStepPrompt"):
                return
            timer.stop()
            seen["count"] += 1
            next(b for b in box.findChildren(QPushButton)
                 if b.text().replace("&", "") == answer).click()

        timer = QTimer()
        timer.timeout.connect(respond)
        timer.start(10)
        action()
        self.app.processEvents()
        timer.stop()
        return seen["count"]

    @staticmethod
    def describe(dialog: TransformDataDialog) -> list[str]:
        return [f"{step['op']}:{step.get('column', '')}" for step in dialog._steps]

    def assert_metadata_aligned(self, dialog: TransformDataDialog) -> None:
        self.assertEqual(len(dialog._step_metadata), len(dialog._steps))
        self.assertIsNone(dialog._insert_at)

    def open_with_step_one_selected(self) -> TransformDataDialog:
        dialog = self.open_four_steps()
        select(dialog, 1)
        self.app.processEvents()
        self.pick(dialog, "Amount")
        self.assertEqual(selected(dialog), 1)
        return dialog

    # Ribbon and column-menu commands that insert after the selected step (prompt: Insert).

    def test_ribbon_sort_inserts_after_a_middle_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(lambda: dialog._select_ribbon_sort("asc"))
        self.assertEqual(prompts, 1)
        self.assertEqual(self.describe(dialog), before[:2] + ["sort_rows:Amount"] + before[2:])
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_ribbon_data_type_inserts_after_a_middle_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(lambda: dialog._select_ribbon_data_type("whole_number"))
        self.assertEqual(prompts, 1)
        self.assertEqual(
            self.describe(dialog),
            before[:2] + ["convert_type:Amount"] + before[2:],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_keep_errors_inserts_after_a_middle_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(dialog._apply_keep_errors)
        self.assertEqual(prompts, 1)
        self.assertEqual(
            self.describe(dialog),
            before[:2] + ["keep_rows_with_errors:"] + before[2:],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_direct_index_inserts_after_a_middle_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(lambda: dialog._add_direct_index_step(0))
        self.assertEqual(prompts, 1)
        self.assertEqual(
            self.describe(dialog),
            before[:2] + ["add_index_column:"] + before[2:],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_column_menu_sort_inserts_after_a_middle_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(lambda: dialog._sort_preview_column("Amount", "asc"))
        self.assertEqual(prompts, 1)
        self.assertEqual(self.describe(dialog), before[:2] + ["sort_rows:Amount"] + before[2:])
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_insert_step_after_a_middle_row_adds_one_step_and_selects_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        self.assertTrue(dialog._insert_step_after(1))
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            before[:2] + ["table_pass_through:"] + before[2:],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    # Removing, clearing and moving with a middle step selected.

    def test_clearing_a_column_sort_removes_that_step_and_selects_the_clamped_step(self) -> None:
        dialog = self.open_with_step_one_selected()
        self.with_prompt(lambda: dialog._sort_preview_column("Amount", "asc"))
        self.assertEqual(selected(dialog), 2)
        select(dialog, 1)
        self.app.processEvents()
        dialog._clear_column_steps("Amount", [2])
        self.app.processEvents()
        self.assertEqual(self.describe(dialog), self.EXPECTED_BASE)
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_removing_a_middle_step_keeps_the_row_for_the_step_that_slides_in(self) -> None:
        dialog = self.open_with_step_one_selected()
        dialog.remove_button.click()
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column2", "remove_column:Amount", "remove_column:Column1"],
        )
        self.assertEqual(selected(dialog), 1)
        self.assert_metadata_aligned(dialog)

    def test_removing_the_last_step_clamps_the_selection_to_the_new_last_step(self) -> None:
        dialog = self.open_four_steps()
        select(dialog, 3)
        self.app.processEvents()
        dialog.remove_button.click()
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column2", "remove_column:Column3", "remove_column:Amount"],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_move_up_swaps_the_middle_step_with_its_neighbour_and_follows_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        dialog.up_button.click()
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column3", "remove_column:Column2",
             "remove_column:Amount", "remove_column:Column1"],
        )
        self.assertEqual(selected(dialog), 0)
        self.assert_metadata_aligned(dialog)

    def test_move_down_from_the_second_last_step_selects_the_moved_step(self) -> None:
        dialog = self.open_four_steps()
        select(dialog, 2)
        self.app.processEvents()
        dialog.down_button.click()
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column2", "remove_column:Column3",
             "remove_column:Column1", "remove_column:Amount"],
        )
        self.assertEqual(selected(dialog), 3)
        self.assert_metadata_aligned(dialog)

    # Metadata and selection helpers.

    def test_rename_changes_only_the_selected_middle_step(self) -> None:
        dialog = self.open_with_step_one_selected()
        before_meta = [dict(item) for item in dialog._step_metadata]
        with patch.object(QInputDialog, "getText", return_value=("Renamed Middle", True)):
            dialog._rename_selected_step()
        self.app.processEvents()
        self.assertEqual(dialog._step_metadata[1].get("name"), "Renamed Middle")
        self.assertEqual(dialog._step_metadata[0], before_meta[0])
        self.assertEqual(dialog._step_metadata[2], before_meta[2])
        self.assertEqual(dialog._step_metadata[3], before_meta[3])
        self.assertEqual(selected(dialog), 1)

    def test_editor_follows_the_selected_middle_step(self) -> None:
        dialog = self.open_four_steps()
        select(dialog, 1)
        self.app.processEvents()
        self.assertEqual(dialog.column_combo.currentText(), "Column3")
        select(dialog, 2)
        self.app.processEvents()
        self.assertEqual(dialog.column_combo.currentText(), "Amount")
        self.assertEqual(selected(dialog), 2)

    def test_reselect_after_a_cancelled_dialog_puts_the_step_back(self) -> None:
        dialog = self.open_four_steps()
        select(dialog, -1)
        self.app.processEvents()
        dialog._reselect_step(2)
        self.app.processEvents()
        self.assertEqual(selected(dialog), 2)
        self.assertEqual(self.describe(dialog), self.EXPECTED_BASE)


class SpacedRowsTests(UxStepRowsTests):
    """Part 2: every step has a spacer row before it, so row = 2 * index + 1.

    Inherits every part 1 test, so each one runs again with rows that are not step indexes.
    """

    def setUp(self) -> None:
        super().setUp()
        if not hasattr(TransformDataDialog, "_append_step_row"):
            self.skipTest("no step-row helper: spacer rows apply to the refactor only")
        real = TransformDataDialog._append_step_row

        def spaced(dialog, item, step_index):
            real(dialog, QListWidgetItem("spacer"), None)
            real(dialog, item, step_index)

        patcher = patch.object(TransformDataDialog, "_append_step_row", spaced)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rows_are_really_spaced(self) -> None:
        dialog = self.open_four_steps()
        self.assertEqual(dialog.step_list.count(), 8)
        self.assertEqual(dialog._step_rows, [None, 0, None, 1, None, 2, None, 3])

    def menu_returning(self, label: str):
        """Stub the popup so the item menu returns the action named ``label``."""
        real_build = TransformDataDialog._build_step_context_menu
        captured: dict = {}

        def build(dialog, index):
            menu, actions = real_build(dialog, index)
            captured["actions"] = actions
            return menu, actions

        class StubMenu:
            def exec(self, _position):
                return captured["actions"][label]

        def stub_build(dialog, index):
            menu, actions = build(dialog, index)
            return StubMenu(), actions

        return patch.object(TransformDataDialog, "_build_step_context_menu", stub_build)

    def test_context_menu_on_a_step_item_deletes_that_step(self) -> None:
        dialog = self.open_four_steps()
        item = dialog.step_list.item(5)  # the row of step index 2
        position = dialog.step_list.visualItemRect(item).center()
        with self.menu_returning("Delete"):
            dialog._show_step_context_menu(position)
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column2", "remove_column:Column3", "remove_column:Column1"],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_context_menu_move_after_on_a_step_item_moves_that_step(self) -> None:
        dialog = self.open_four_steps()
        item = dialog.step_list.item(3)  # the row of step index 1
        position = dialog.step_list.visualItemRect(item).center()
        with self.menu_returning("Move after"):
            dialog._show_step_context_menu(position)
        self.app.processEvents()
        self.assertEqual(
            self.describe(dialog),
            ["remove_column:Column2", "remove_column:Amount",
             "remove_column:Column3", "remove_column:Column1"],
        )
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_a_spacer_row_selected_is_not_a_step(self) -> None:
        dialog = self.open_four_steps()
        dialog.step_list.setCurrentRow(0)  # spacer before step 0
        self.app.processEvents()
        self.assertEqual(dialog.step_list.currentRow(), 0)
        self.assertEqual(selected(dialog), -1)
        dialog._clear_step_selection()
        self.app.processEvents()
        self.assertEqual(dialog.step_list.currentRow(), -1)

    def test_ribbon_sort_with_a_spacer_row_selected_appends_without_a_prompt(self) -> None:
        dialog = self.open_four_steps()
        dialog.step_list.setCurrentRow(0)  # spacer: no step selected, so no Insert prompt
        self.app.processEvents()
        self.pick(dialog, "Region")
        prompts = self.with_prompt(lambda: dialog._select_ribbon_sort("asc"))
        self.assertEqual(prompts, 0)
        self.assertEqual(self.describe(dialog), self.EXPECTED_BASE + ["sort_rows:Region"])
        self.assertEqual(selected(dialog), 4)
        self.assert_metadata_aligned(dialog)


class StaticRowGuardTests(unittest.TestCase):
    """Part 3: raw list-row calls on the dialog only inside the row-to-step helpers."""

    RAW = {"currentRow", "setCurrentRow", "count", "item"}
    ITEM_ONLY = {"setCurrentItem", "itemAt"}
    HELPERS = {
        "_step_of_row", "_row_of_step", "_selected_step_index", "_has_step_list_selection",
        "_select_step_row", "_clear_step_selection", "_step_item", "_append_step_row",
        "_on_step_row_changed",
        "_current_row", "_current_binding", "_selected_binding", "_selected_script_row", "_is_second_binding_row",
    }

    def test_raw_row_calls_only_inside_helpers(self) -> None:
        path = Path(__file__).resolve().parents[1] / "analytics_studio" / "local_table_dialogs.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TransformDataDialog")
        violations: list[str] = []
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            for node in ast.walk(method):
                if not (isinstance(node, ast.Attribute) and node.attr in self.RAW | self.ITEM_ONLY):
                    continue
                base = node.value
                if not (isinstance(base, ast.Attribute) and base.attr == "step_list"):
                    continue
                if node.attr in self.ITEM_ONLY:
                    allowed = method.name == "_show_step_context_menu"
                else:
                    allowed = method.name in self.HELPERS
                if not allowed:
                    violations.append(f"{method.name}:{node.lineno} step_list.{node.attr}")
        self.assertEqual(violations, [])


# ---------------------------------------------------------------------------
# Part A2: the other gap-table actions, with a middle step selected.
# Sub-dialogs are replaced by stubs that return a fixed step (or column list), so
# the tests check what the dialog does with the result: insert, replace, select.
# ---------------------------------------------------------------------------

REMOVE_COLUMN2 = {"op": "remove_column", "column": "Column2"}
REMOVE_COLUMN3 = {"op": "remove_column", "column": "Column3"}
PASS_THROUGH = {"op": "table_pass_through"}
GROUP_BY = {"op": "group_by", "columns": ["Region"],
            "aggregations": [{"operation": "sum", "column": "Amount", "new_name": "Total"}]}
GROUP_BY_RENAMED = {"op": "group_by", "columns": ["Region"],
                    "aggregations": [{"operation": "sum", "column": "Amount", "new_name": "Sum"}]}
CONDITIONAL = {"op": "conditional_column", "name": "Label", "clauses": [{
    "column": "Region", "operator": "equals", "test_value": "East",
    "test_value_kind": "value", "output": "five", "output_kind": "value"}],
    "else_value": "Column1", "else_kind": "column"}
CONDITIONAL_RENAMED = dict(CONDITIONAL, name="Label2")
ADD_CUSTOM = {"op": "add_custom_column", "name": "Double", "expression": "[Amount] * 2"}
SPLIT = {"op": "split_column", "column": "Region", "delimiter": ":", "missing_part": ""}
SPLIT_CHANGED = dict(SPLIT, delimiter=";")
PIVOT = {"op": "pivot_column", "attribute_column": "Region", "value_column": "Amount", "aggregation": "none"}
REPLACE_VALUE = {"op": "replace_value", "column": "Region", "value": "East", "replacement": "Here"}
REPLACE_VALUE_CHANGED = {"op": "replace_value", "column": "Region", "value": "West", "replacement": "There"}
REPLACE_ERRORS = {"op": "replace_error_values", "replacements": [["Region", "none"]]}
REPLACE_ERRORS_CHANGED = {"op": "replace_error_values", "replacements": [["Region", "other"]]}
ADD_INDEX = {"op": "add_index_column", "new_name": "Index", "start": 0, "increment": 1}
ADD_INDEX_CHANGED = {"op": "add_index_column", "new_name": "Index2", "start": 1, "increment": 1}
FILTER_EAST = {"op": "filter_rows", "column": "Region", "operator": "equals", "value": "East"}


def stub_dialog(name: str, payload, method: str):
    """A stand-in QDialog. ``method`` (step or columns) returns a copy of ``payload``."""
    def __init__(self, *args, **kwargs):
        QDialog.__init__(self)
        self.received_args = args
        self.received_kwargs = kwargs
        type(self).created.append(self)

    def result(self):
        return copy.deepcopy(type(self).payload)

    return type(name, (QDialog,), {
        "created": [], "payload": payload, "__init__": __init__, method: result,
    })


def custom_column_stub(name: str, column: tuple[str, str]):
    """A stand-in for the modal custom column dialog (it is exec-based, not a QDialog show)."""
    class StubCustom:
        created: list = []

        def __init__(self, *args, **kwargs):
            self.column = column
            self.received_kwargs = kwargs
            type(self).created.append(self)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def accept(self):
            """Nothing to accept: the custom column stub applies its column in exec()."""

    StubCustom.__name__ = name
    return StubCustom


class GapActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def open_steps(self, steps) -> TransformDataDialog:
        dialog = TransformDataDialog(make_source(), query_name="Sheet_1", steps=steps)
        dialog.resize(1300, 800)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        return dialog

    def use_stub(self, attr: str, stub) -> None:
        patcher = patch.object(ltd, attr, stub)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pick(self, dialog: TransformDataDialog, column: str) -> None:
        model = dialog.preview.model()
        headers = [str(model.headerData(c, Qt.Orientation.Horizontal)) for c in range(model.columnCount())]
        index = headers.index(column)
        dialog.preview.selectColumn(index)
        dialog.preview.setCurrentIndex(dialog.preview.model().index(0, index))

    def with_prompt(self, action, answer: str = "Insert") -> int:
        seen = {"count": 0}

        def respond() -> None:
            box = self.app.activeModalWidget()
            if not (isinstance(box, QDialog) and box.objectName() == "powerQueryInsertStepPrompt"):
                return
            timer.stop()
            seen["count"] += 1
            next(b for b in box.findChildren(QPushButton)
                 if b.text().replace("&", "") == answer).click()

        timer = QTimer()
        timer.timeout.connect(respond)
        timer.start(10)
        action()
        self.app.processEvents()
        timer.stop()
        return seen["count"]

    @staticmethod
    def ops(dialog: TransformDataDialog) -> list[str]:
        return [step["op"] for step in dialog._steps]

    def accept_last(self, stub) -> None:
        stub.created[-1].accept()
        self.app.processEvents()

    def assert_clean(self, dialog: TransformDataDialog, expected_ops: list[str], row: int) -> None:
        self.assertEqual(self.ops(dialog), expected_ops)
        self.assertEqual(len(dialog._step_metadata), len(dialog._steps))
        self.assertEqual(selected(dialog), row)
        self.assertIsNone(dialog._insert_at)

    def base_steps(self):
        return [REMOVE_COLUMN2, REMOVE_COLUMN3, PASS_THROUGH]

    # New steps, inserted after the selected middle step (prompt: Insert).

    def insert_case(self, stub_attr: str, stub, command, expected_op: str):
        self.use_stub(stub_attr, stub)
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        prompts = self.with_prompt(lambda: command(dialog))
        self.assertEqual(prompts, 1)
        self.accept_last(stub)
        self.assert_clean(dialog, ["remove_column", "remove_column", expected_op, "table_pass_through"], 2)
        return dialog

    def test_choose_columns_new_step_inserts_after_selected_step(self) -> None:
        stub = stub_dialog("StubChoose", ["Amount", "Region"], "columns")
        dialog = self.insert_case("ChooseColumnsDialog", stub,
                                  lambda d: d._select_ribbon_operation("keep_columns"), "keep_columns")
        self.assertEqual(dialog._steps[2]["columns"], ["Amount", "Region"])

    def test_group_by_new_step_inserts_after_selected_step(self) -> None:
        stub = stub_dialog("StubGroupBy", GROUP_BY, "step")
        dialog = self.insert_case("GroupByDialog", stub,
                                  lambda d: d._select_ribbon_operation("group_by"), "group_by")
        self.assertEqual(dialog._steps[2]["aggregations"][0]["new_name"], "Total")

    def test_conditional_column_new_step_inserts_after_selected_step(self) -> None:
        stub = stub_dialog("StubConditional", CONDITIONAL, "step")
        self.insert_case("ConditionalColumnDialog", stub,
                         lambda d: d._select_ribbon_operation("conditional_column"), "conditional_column")

    def test_split_by_delimiter_new_step_inserts_after_selected_step(self) -> None:
        stub = stub_dialog("StubSplit", SPLIT, "step")
        self.insert_case("SplitColumnByDelimiterDialog", stub,
                         lambda d: d._select_ribbon_operation("split_column"), "split_column")

    def test_add_custom_column_from_ribbon_inserts_after_selected_step(self) -> None:
        stub = custom_column_stub("StubCustom", ("Double", "[Amount] * 2"))
        self.use_stub("CustomColumnDialog", stub)
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        prompts = self.with_prompt(lambda: dialog._select_ribbon_operation("add_custom_column"))
        self.assertEqual(prompts, 1)
        self.assert_clean(dialog, ["remove_column", "remove_column", "add_custom_column",
                                   "table_pass_through"], 2)
        self.assertEqual(dialog._steps[2]["name"], "Double")

    def test_add_custom_column_from_operation_combo_is_a_plain_append(self) -> None:
        stub = custom_column_stub("StubCustom", ("Double", "[Amount] * 2"))
        self.use_stub("CustomColumnDialog", stub)
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        index = dialog.operation_combo.findData("add_custom_column")
        dialog.operation_combo.setCurrentIndex(index)
        dialog._on_operation_combo_activated(index)
        self.app.processEvents()
        self.assertEqual(self.ops(dialog)[-1], "add_custom_column")
        self.assertEqual(len(dialog._steps), 4)
        self.assertEqual(dialog._steps[-1]["name"], "Double")
        self.assertEqual(selected(dialog), 3)

    def test_add_index_from_0_and_from_1_insert_after_selected_step(self) -> None:
        for start in (0, 1):
            with self.subTest(start=start):
                dialog = self.open_steps(self.base_steps())
                select(dialog, 1)
                self.app.processEvents()
                prompts = self.with_prompt(lambda: dialog._add_direct_index_step(start, 1))
                self.assertEqual(prompts, 1)
                self.assert_clean(dialog, ["remove_column", "remove_column", "add_index_column",
                                           "table_pass_through"], 2)
                self.assertEqual(dialog._steps[2]["start"], start)

    def test_unpivot_inserts_after_selected_step(self) -> None:
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        self.pick(dialog, "Region")
        prompts = self.with_prompt(dialog.ribbon_command_buttons["unpivot_columns"].click)
        self.assertEqual(prompts, 1)
        self.assertEqual(len(dialog._steps), 4)
        self.assertEqual(self.ops(dialog)[2], "unpivot_columns")
        self.assertEqual(self.ops(dialog)[3], "table_pass_through")
        self.assertEqual(selected(dialog), 2)

    # Edit settings of a middle step: the stub returns the changed step, which replaces it.

    def edit_case(self, steps, index: int, stub_attr: str, stub, check) -> TransformDataDialog:
        self.use_stub(stub_attr, stub)
        dialog = self.open_steps(steps)
        before = self.ops(dialog)
        select(dialog, index)
        self.app.processEvents()
        dialog._edit_selected_step_settings()
        self.app.processEvents()
        self.assertTrue(stub.created, "the settings dialog opens")
        self.accept_last(stub)
        self.assertEqual(self.ops(dialog), before)
        self.assertEqual(len(dialog._step_metadata), len(dialog._steps))
        self.assertEqual(selected(dialog), index)
        check(dialog)
        return dialog

    def test_group_by_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubGroupByEdit", GROUP_BY_RENAMED, "step")
        self.edit_case([REMOVE_COLUMN2, GROUP_BY, PASS_THROUGH], 1, "GroupByDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["aggregations"][0]["new_name"], "Sum"))

    def test_conditional_column_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubConditionalEdit", CONDITIONAL_RENAMED, "step")
        self.edit_case([REMOVE_COLUMN2, CONDITIONAL, PASS_THROUGH], 1,
                       "ConditionalColumnDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["name"], "Label2"))

    def test_custom_column_edit_settings_replaces_the_selected_step(self) -> None:
        stub = custom_column_stub("StubCustomEdit", ("Triple", "[Amount] * 3"))
        self.edit_case([REMOVE_COLUMN2, ADD_CUSTOM, PASS_THROUGH], 1, "CustomColumnDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["name"], "Triple"))

    def test_split_by_delimiter_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubSplitEdit", SPLIT_CHANGED, "step")
        self.edit_case([REMOVE_COLUMN2, SPLIT, PASS_THROUGH], 1, "SplitColumnByDelimiterDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["delimiter"], ";"))

    def test_pivot_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubPivotEdit", PIVOT, "step")
        self.edit_case([REMOVE_COLUMN2, PIVOT, PASS_THROUGH], 1, "PivotColumnDialog", stub,
                       lambda d: self.assertEqual(d._steps[1], PIVOT))

    def test_replace_value_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubReplaceValueEdit", REPLACE_VALUE_CHANGED, "step")
        self.edit_case([REMOVE_COLUMN2, REPLACE_VALUE, PASS_THROUGH], 1, "ReplaceValuesDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["replacement"], "There"))

    def test_replace_errors_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubReplaceErrorsEdit", REPLACE_ERRORS_CHANGED, "step")
        self.edit_case([REMOVE_COLUMN2, REPLACE_ERRORS, PASS_THROUGH], 1, "ReplaceErrorsDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["replacements"], [["Region", "other"]]))

    def test_add_index_edit_settings_replaces_the_selected_step(self) -> None:
        stub = stub_dialog("StubIndexEdit", ADD_INDEX_CHANGED, "step")
        self.edit_case([REMOVE_COLUMN2, ADD_INDEX, PASS_THROUGH], 1, "AddIndexColumnDialog", stub,
                       lambda d: self.assertEqual(d._steps[1]["new_name"], "Index2"))

    # Group aggregations, clear filter, update, describe, formula bar, refresh.

    def test_group_aggregation_add_and_remove_keep_the_selected_group_step(self) -> None:
        dialog = self.open_steps([REMOVE_COLUMN2, GROUP_BY, PASS_THROUGH])
        select(dialog, 1)
        self.app.processEvents()
        self.assertEqual(len(dialog._steps[1]["aggregations"]), 1)
        dialog.group_aggregate_operation_combo.setCurrentIndex(
            dialog.group_aggregate_operation_combo.findData("count_rows"))
        dialog.group_aggregate_name_edit.setText("Count")
        dialog._add_group_aggregation()
        self.app.processEvents()
        self.assertEqual(len(dialog._steps[1]["aggregations"]), 2)
        self.assertEqual(dialog._steps[1]["aggregations"][1]["new_name"], "Count")
        self.assert_clean(dialog, ["remove_column", "group_by", "table_pass_through"], 1)
        dialog.group_aggregations_list.setCurrentRow(0)
        dialog._remove_group_aggregation()
        self.app.processEvents()
        self.assertEqual([a["new_name"] for a in dialog._steps[1]["aggregations"]], ["Count"])
        self.assert_clean(dialog, ["remove_column", "group_by", "table_pass_through"], 1)

    def test_clear_filter_removes_the_filter_and_selects_the_clamped_step(self) -> None:
        dialog = self.open_steps([REMOVE_COLUMN2, FILTER_EAST, PASS_THROUGH])
        select(dialog, 2)
        self.app.processEvents()
        indexes = dialog._column_filter_step_indexes("Region")
        self.assertEqual(indexes, [1])
        dialog._clear_column_steps("Region", indexes)
        self.app.processEvents()
        self.assert_clean(dialog, ["remove_column", "table_pass_through"], 1)

    def test_update_step_keeps_the_selected_step_index(self) -> None:
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        dialog.column_combo.setCurrentIndex(dialog.column_combo.findText("Column1"))
        dialog.update_button.click()
        self.app.processEvents()
        self.assertEqual(dialog._steps[1]["column"], "Column1")
        self.assert_clean(dialog, ["remove_column", "remove_column", "table_pass_through"], 1)

    def test_refresh_source_preview_keeps_the_selected_step(self) -> None:
        dialog = self.open_steps(self.base_steps())
        dialog._refresh_candidate_callback = lambda query_id, states, params: (make_source(), {}, {})
        select(dialog, 1)
        self.app.processEvents()
        self.assertTrue(dialog._refresh_source_preview(), "the refresh runs")
        self.app.processEvents()
        self.assert_clean(dialog, ["remove_column", "remove_column", "table_pass_through"], 1)

    def test_describe_changes_only_the_selected_step(self) -> None:
        dialog = self.open_steps(self.base_steps())
        before = [dict(item) for item in dialog._step_metadata]
        select(dialog, 1)
        self.app.processEvents()
        with patch.object(QInputDialog, "getMultiLineText", return_value=("Kept middle", True)):
            dialog._describe_selected_step()
        self.app.processEvents()
        self.assertEqual(dialog._step_metadata[1].get("description"), "Kept middle")
        self.assertEqual(dialog._step_metadata[0], before[0])
        self.assertEqual(dialog._step_metadata[2], before[2])
        self.assert_clean(dialog, self.ops(dialog), 1)

    def test_formula_bar_apply_keeps_the_selected_step(self) -> None:
        dialog = self.open_steps(self.base_steps())
        select(dialog, 1)
        self.app.processEvents()
        before = self.ops(dialog)
        text = dialog.formula_bar.text()
        self.assertTrue(text, "the formula bar shows the selected step")
        dialog._apply_formula_bar()
        self.app.processEvents()
        self.assertEqual(self.ops(dialog)[0], before[0])
        self.assertEqual(selected(dialog), 1)
        self.assertEqual(len(dialog._step_metadata), len(dialog._steps))


class SpacedGapActionTests(GapActionTests):
    """Part C for the gap actions: every step has a spacer row before it."""

    def setUp(self) -> None:
        super().setUp()
        if not hasattr(TransformDataDialog, "_append_step_row"):
            self.skipTest("no step-row helper: spacer rows apply to the refactor only")
        real = TransformDataDialog._append_step_row

        def spaced(dialog, item, step_index):
            real(dialog, QListWidgetItem("spacer"), None)
            real(dialog, item, step_index)

        patcher = patch.object(TransformDataDialog, "_append_step_row", spaced)
        patcher.start()
        self.addCleanup(patcher.stop)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# B1b-2 gaps (spaced out from B1b-1): formula bar edits, rejected ribbon inserts, Delete Until End, Detect Data
# Types, a column-menu filter insert and the Clear Sort scope, each with a middle step selected.


class StepRowGapTests(unittest.TestCase):
    """Reuses the setup and helpers of UxStepRowsTests by assignment (the tests of that class are not repeated)."""

    EXPECTED_BASE = UxStepRowsTests.EXPECTED_BASE

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    open_four_steps = UxStepRowsTests.open_four_steps
    pick = UxStepRowsTests.pick
    with_prompt = UxStepRowsTests.with_prompt
    describe = staticmethod(UxStepRowsTests.describe)
    assert_metadata_aligned = UxStepRowsTests.assert_metadata_aligned
    open_with_step_one_selected = UxStepRowsTests.open_with_step_one_selected

    def test_formula_bar_edit_changes_only_the_selected_step(self) -> None:
        original = 'Table.RemoveColumns(#"Removed Columns", {"Column3"})'
        for label, edited in (
            ("spaced", 'Table.RemoveColumns( #"Removed Columns" , { "Column3" } )'),
            ("unspaced", 'Table.RemoveColumns(#"Removed Columns",{"Column3"})'),
        ):
            with self.subTest(spacing=label):
                dialog = self.open_four_steps()
                select(dialog, 1)
                self.app.processEvents()
                self.assertEqual(dialog.formula_bar.text(), original)
                before = self.describe(dialog)
                dialog.formula_bar.setText(edited)
                dialog._apply_formula_bar()
                self.app.processEvents()
                self.assertEqual(self.describe(dialog), before)
                self.assertEqual(selected(dialog), 1)
                self.assert_metadata_aligned(dialog)

    def test_rejected_ribbon_insert_restores_the_selected_step(self) -> None:
        actions = {
            "keep errors": lambda d: d._apply_keep_errors(),
            "sort": lambda d: d._select_ribbon_sort("asc"),
            "data type": lambda d: d._select_ribbon_data_type("text"),
            "direct operation": lambda d: d._select_ribbon_operation("remove_blank_rows"),
        }
        for label, action in actions.items():
            with self.subTest(command=label):
                dialog = self.open_with_step_one_selected()
                before = self.describe(dialog)
                self.pick(dialog, "Amount")
                with patch.object(ltd, "validate_steps", side_effect=TransformationError("rejected")):
                    self.with_prompt(lambda: action(dialog))
                self.app.processEvents()
                self.assertEqual(self.describe(dialog), before)
                self.assertEqual(selected(dialog), 1)
                self.assert_metadata_aligned(dialog)

    def test_delete_until_end_from_a_middle_step_removes_it_and_the_rest(self) -> None:
        dialog = self.open_four_steps()
        select(dialog, 1)
        with patch.object(ltd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._delete_steps_until_end(1)
        self.app.processEvents()
        self.assertEqual(self.describe(dialog), self.EXPECTED_BASE[:1])
        self.assert_metadata_aligned(dialog)

    def test_detect_data_types_with_a_middle_step_selected_appends_after_it(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        prompts = self.with_prompt(dialog._detect_data_types)
        self.app.processEvents()
        self.assertEqual(prompts, 1)
        after = self.describe(dialog)
        self.assertGreater(len(after), len(before))
        self.assertEqual(after[:2], before[:2])
        self.assert_metadata_aligned(dialog)

    def test_column_menu_filter_insert_selects_the_new_step(self) -> None:
        dialog = self.open_with_step_one_selected()
        before = self.describe(dialog)
        # The column-menu filter inserts after the selected step without the Insert prompt (base behaviour).
        result = dialog._add_filter_by_selected_values("Region", ["East"])
        self.app.processEvents()
        self.assertTrue(result)
        self.assertEqual(dialog._steps[2]["op"], "filter_rows_advanced")
        after = self.describe(dialog)
        self.assertEqual(after[:2], before[:2])
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(selected(dialog), 2)
        self.assert_metadata_aligned(dialog)

    def test_clear_sort_scope_follows_a_middle_step_selection(self) -> None:
        dialog = self.open_with_step_one_selected()
        self.pick(dialog, "Amount")
        self.with_prompt(lambda: dialog._select_ribbon_sort("asc"))
        self.app.processEvents()
        sort_index = next(i for i, step in enumerate(dialog._steps) if step["op"] == "sort_rows")
        select(dialog, 1)
        self.app.processEvents()
        self.assertEqual(dialog._column_sort_step_indexes("Amount"), [])
        select(dialog, sort_index)
        self.app.processEvents()
        self.assertEqual(dialog._column_sort_step_indexes("Amount"), [sort_index])

