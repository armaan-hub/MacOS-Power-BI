"""S3.1 T2+T3: app-path integration tests for query scripts reading other queries."""

from __future__ import annotations

import os
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog
from analytics_studio.project import ProjectFileError, new_project, validate_project


class QueryRefsAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def controller(self, name: str = "settings.ini") -> StudioController:
        return StudioController(
            self.app, QSettings(str(self.root / name), QSettings.Format.IniFormat),
        )

    def source_named(self, controller: StudioController, name: str) -> dict:
        return next(
            item for item in controller._project["data_sources"]
            if item.get("query_name", item.get("name")) == name
        )

    def model_table_named(self, controller: StudioController, name: str) -> dict:
        return next(
            item for item in controller._project["model"]["tables"]
            if item.get("name") == name
        )

    def create_script(
        self, controller: StudioController, name: str, script: str, files: dict[str, str] | None = None,
    ) -> str:
        self.assertTrue(
            controller.create_query_from_script(name, script, files=files),
            controller.statusMessage,
        )
        return self.source_named(controller, name)["id"]

    def edit_script_via_editor(
        self, controller: StudioController, source_id: str, new_script: str,
    ) -> tuple[bool, dict]:
        seen: dict = {}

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

    def test_merge_combine_and_each_lookup_with_numeric_merge_key_and_quoted_name(self) -> None:
        controller = self.controller()
        self.create_script(
            controller,
            "Orders",
            "let S = #table(type table [OrderId = number, CustId = number], {{10, 1}, {11, 2}}) in S",
        )
        self.create_script(
            controller,
            "My Query",
            'let S = #table(type table [CustId = number, Name = text], {{1, "Ada"}, {2, "Grace"}}) in S',
        )

        # Merge of Orders and #"My Query", keeping numeric key type
        merge_script = (
            "let\n"
            '    J = Table.NestedJoin(Orders, {"CustId"}, #"My Query", {"CustId"}, "C", JoinKind.Inner),\n'
            '    E = Table.ExpandTableColumn(J, "C", {"Name"}),\n'
            '    F = Table.SelectRows(E, each [OrderId] >= 11)\n'
            "in\n"
            "    F"
        )
        merged_id = self.create_script(controller, "Merged", merge_script)
        self.assertEqual(
            [dict(row) for row in controller._loaded_candidates[merged_id].rows],
            [{"OrderId": Decimal("11"), "CustId": Decimal("2"), "Name": "Grace"}],
        )
        merged_table = self.model_table_named(controller, "Merged")
        self.assertEqual(merged_table["column_types"]["CustId"], "decimal_number")
        self.assertEqual(merged_table["column_types"]["OrderId"], "decimal_number")

        # Table.Combine({B, C})
        self.create_script(controller, "B", "let S = #table(type table [K = number], {{1}}) in S")
        self.create_script(controller, "C", "let S = #table(type table [K = number], {{2}}) in S")
        combined_id = self.create_script(
            controller, "Combined", "let Out = Table.Combine({B, C}) in Out",
        )
        self.assertEqual(
            [row["K"] for row in controller._loaded_candidates[combined_id].rows],
            [Decimal("1"), Decimal("2")],
        )

        # Reading #"My Query" inside each
        each_script = (
            'let Out = Table.AddColumn(Orders, "CustName", '
            'each Table.SelectRows(#"My Query", (r) => r[CustId] = [CustId]){0}[Name], type text) in Out'
        )
        each_id = self.create_script(controller, "WithEach", each_script)
        self.assertEqual(
            [row["CustName"] for row in controller._loaded_candidates[each_id].rows],
            ["Ada", "Grace"],
        )

    def test_edit_b_updates_a_and_drops_stale_session_cache(self) -> None:
        controller = self.controller()
        b_id = self.create_script(
            controller, "B", "let S = #table(type table [Id = number, V = number], {{1, 10}}) in S",
        )
        a_id = self.create_script(
            controller,
            "A",
            'let Out = Table.AddColumn(B, "Double", each [V] * 2, type number) in Out',
        )
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["Double"], Decimal("20"))

        # Edit B in Transform Data -> Advanced Editor
        ok, _seen = self.edit_script_via_editor(
            controller,
            b_id,
            "let S = #table(type table [Id = number, V = number], {{1, 25}, {2, 30}}) in S",
        )
        self.assertTrue(ok, controller.statusMessage)
        self.assertEqual(
            [row["Double"] for row in controller._loaded_candidates[a_id].rows],
            [Decimal("50"), Decimal("60")],
        )
        self.assertEqual(
            [row["Double"] for row in controller._query_candidates[a_id].rows],
            [Decimal("50"), Decimal("60")],
        )
        # Reopening Transform Data must show the updated rows of A, never B's old state.
        seen_rows: list = []

        def inspect_dialog(dialog: TransformDataDialog) -> QDialog.DialogCode:
            seen_rows.extend(dialog._query_states[a_id]["preview_candidate"].rows)
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=inspect_dialog):
            controller.transform_data_dialog()
        self.assertEqual([row["Double"] for row in seen_rows], [Decimal("50"), Decimal("60")])

    def test_refresh_order_chain_a_after_b_after_c(self) -> None:
        csv_path = self.root / "C.csv"
        csv_path.write_text("Val\n1\n", encoding="utf-8")
        controller = self.controller()
        c_script = (
            f'let S = Csv.Document(File.Contents("{csv_path}"), [Delimiter=",", Columns=1]), '
            'P = Table.PromoteHeaders(S, [PromoteAllScalars=true]), '
            'T = Table.TransformColumnTypes(P, {{"Val", type number}}) in T'
        )
        c_id = self.create_script(controller, "C", c_script, files={str(csv_path): str(csv_path)})
        b_id = self.create_script(
            controller, "B", 'let Out = Table.AddColumn(C, "BVal", each [Val] + 10, type number) in Out',
        )
        a_id = self.create_script(
            controller, "A", 'let Out = Table.AddColumn(B, "AVal", each [BVal] * 2, type number) in Out',
        )
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["AVal"], Decimal("22"))
        self.assertEqual(
            [item["id"] for item in controller._source_dependency_order(controller._project["data_sources"])],
            [c_id, b_id, a_id],
        )

        csv_path.write_text("Val\n5\n", encoding="utf-8")
        controller.refresh_all_sources()
        self.assertEqual(controller._loaded_candidates[c_id].rows[0]["Val"], Decimal("5"))
        self.assertEqual(controller._loaded_candidates[b_id].rows[0]["BVal"], Decimal("15"))
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["AVal"], Decimal("30"))

        # Single-table refresh on A also works and refreshes C -> B -> A
        csv_path.write_text("Val\n7\n", encoding="utf-8")
        self.assertTrue(controller.selectTable(a_id))
        self.assertTrue(controller.canRefreshSource)
        controller.refresh_source()
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["AVal"], Decimal("34"))

    def test_cycle_refused_at_create_edit_and_validate_project(self) -> None:
        controller = self.controller()
        # Self-read refused at create
        before = deepcopy(controller._project)
        self.assertFalse(controller.create_query_from_script("Self", "let Out = Self in Out"))
        self.assertIn("The query Self cannot read itself.", controller.statusMessage)
        self.assertEqual(controller._project, before)

        # Cycle at edit (A -> B, then edit B -> A)
        a_id = self.create_script(controller, "A", "let S = #table(type table [X = number], {{1}}) in S")
        b_id = self.create_script(controller, "B", "let S = A in S")
        ok, seen = self.edit_script_via_editor(controller, a_id, "let S = B in S")
        self.assertFalse(ok)
        self.assertIn("The query A reads B, which reads A. A query cannot depend on itself.", seen["done_status"])

        # validate_project catches 2-cycle, 3-cycle, and mixed query+m_query cycle
        proj = deepcopy(controller._project)
        by_name = {s["query_name"]: s for s in proj["data_sources"]}
        by_name["A"]["m_script"] = "let S = B in S"
        with self.assertRaisesRegex(
            ProjectFileError,
            r"The query A reads B, which reads A\. A query cannot depend on itself\.",
        ):
            validate_project(proj)

        # Longer loop (A -> B -> C -> A) names first two in the loop
        proj3 = new_project("Cycle3")
        proj3["data_sources"] = [
            {"id": "idA", "name": "A", "query_name": "A", "kind": "m_query", "m_script": "let S = B in S", "transform_steps": []},
            {"id": "idB", "name": "B", "query_name": "B", "kind": "m_query", "m_script": "let S = C in S", "transform_steps": []},
            {"id": "idC", "name": "C", "query_name": "C", "kind": "m_query", "m_script": "let S = A in S", "transform_steps": []},
        ]
        proj3["model"]["tables"] = [
            {"id": sid, "source_id": sid, "name": sid[-1], "column_types": {}}
            for sid in ("idA", "idB", "idC")
        ]
        with self.assertRaisesRegex(
            ProjectFileError,
            r"The query A reads B, which reads A\. A query cannot depend on itself\.",
        ):
            validate_project(proj3)

        # Static edge inside uncalled function counts for cycle check too
        proj_fn = new_project("StaticCycle")
        proj_fn["data_sources"] = [
            {"id": "idA", "name": "A", "query_name": "A", "kind": "m_query", "m_script": "let F = () => B, S = #table(type table [X = number], {{1}}) in S", "transform_steps": []},
            {"id": "idB", "name": "B", "query_name": "B", "kind": "m_query", "m_script": "let S = A in S", "transform_steps": []},
        ]
        with self.assertRaisesRegex(
            ProjectFileError,
            r"The query A reads B, which reads A\. A query cannot depend on itself\.",
        ):
            validate_project(proj_fn)

        # Bad unparseable script never crashes validate_project
        proj_bad = new_project("BadScript")
        proj_bad["data_sources"] = [
            {"id": "idBad", "name": "Bad", "query_name": "Bad", "kind": "m_query", "m_script": "let x = ", "transform_steps": []},
        ]
        validated = validate_project(proj_bad)
        self.assertEqual(len(validated["data_sources"]), 1)

        # Cycle refused at create when an existing unparseable/broken or static reader already names the new query
        ctrl_cycle = self.controller("create_cycle.ini")
        ctrl_cycle._project = deepcopy(proj_fn)
        # Remove A so only B (which reads A) exists, then try to create A reading B
        ctrl_cycle._project["data_sources"] = [proj_fn["data_sources"][1]]
        self.assertFalse(ctrl_cycle.create_query_from_script("A", "let S = B in S"))
        self.assertIn(
            "The query A reads B, which reads A. A query cannot depend on itself.",
            ctrl_cycle.statusMessage,
        )

    def test_rename_and_delete_refused_while_m_query_reads_b(self) -> None:
        controller = self.controller()
        b_id = self.create_script(controller, "B", "let S = #table(type table [X = number], {{1}}) in S")
        a_script = "let Out = B in Out"
        self.create_script(controller, "A", a_script)

        # Rename refused in Transform Data, script never rewritten
        before = deepcopy(controller._project)

        def rename_action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(b_id))
            dialog.query_name_edit.setText("B_Renamed")
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(TransformDataDialog, "exec", new=rename_action):
            self.assertFalse(controller.transform_data_dialog())
        self.assertEqual(controller.statusMessage, "The query A reads B. Change A first.")
        self.assertEqual(controller._project, before)
        self.assertEqual(self.source_named(controller, "A")["m_script"], a_script)

        # Delete refused in removeTable
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertFalse(controller.removeTable(b_id))
        self.assertEqual(controller.statusMessage, "The query A reads B. Change A first.")
        self.assertEqual(controller._project, before)

        # Delete refused inside Transform Data dialog
        seen_err: list[str] = []

        def delete_action(dialog: TransformDataDialog) -> QDialog.DialogCode:
            dialog.query_list.setCurrentRow(dialog._query_order.index(b_id))
            dialog._delete_selected_query()
            seen_err.append(dialog.error_label.text())
            return QDialog.DialogCode.Rejected

        with patch.object(TransformDataDialog, "exec", new=delete_action):
            controller.transform_data_dialog()
        self.assertEqual(seen_err, ["The query A reads B. Change A first."])
        self.assertEqual(controller._project, before)

    def test_save_reopen_and_dangling_read_at_open(self) -> None:
        controller = self.controller()
        self.create_script(
            controller, "B", "let S = #table(type table [Id = number, Day = date], {{1, #date(2024, 5, 1)}}) in S",
        )
        self.create_script(
            controller, "C", "let S = #table(type table [Id = number, Tag = text], {{1, \"ok\"}}) in S",
        )
        a_id = self.create_script(
            controller,
            "A",
            'let J = Table.NestedJoin(B, {"Id"}, C, {"Id"}, "R", JoinKind.Inner), '
            'E = Table.ExpandTableColumn(J, "R", {"Tag"}) in E',
        )
        project_path = self.root / "refs.npa"
        self.assertTrue(controller._save_to(project_path))

        reopened = self.controller("reopened.ini")
        self.assertTrue(reopened.open_project_path(project_path))
        self.assertEqual(
            [dict(row) for row in reopened._loaded_candidates[a_id].rows],
            [{"Id": Decimal("1"), "Day": date(2024, 5, 1), "Tag": "ok"}],
        )

        # Hand-edited dangling read at open: fails with T1 unknown-name refusal, never reads another source
        dangling_proj = deepcopy(controller._project)
        a_src = next(s for s in dangling_proj["data_sources"] if s["id"] == a_id)
        a_src["m_script"] = "let Out = MissingSource in Out"
        dangling_path = self.root / "dangling.npa"
        import json
        dangling_path.write_text(json.dumps(dangling_proj), encoding="utf-8")

        reopened_dangling = self.controller("dangling.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(reopened_dangling.open_project_path(dangling_path))
        self.assertIn(a_id, reopened_dangling._source_load_errors)
        self.assertIn("MissingSource", reopened_dangling._source_load_errors[a_id])
        self.assertIn("cannot read other queries or parameters yet", reopened_dangling._source_load_errors[a_id])

    def test_duration_column_in_b_refused_and_store_or_excluded_uncatchable(self) -> None:
        controller = self.controller()
        self.create_script(
            controller,
            "DurB",
            "let S = #table(type table [D = duration], {{#duration(1, 0, 0, 0)}}) in S",
        )
        before = deepcopy(controller._project)
        self.assertFalse(controller.create_query_from_script("A", "let Out = DurB in Out"))
        self.assertIn("duration column of the query DurB", controller.statusMessage)
        self.assertEqual(controller._project, before)

        # Store source cannot be read even inside try ... otherwise
        store_proj = new_project("StoreProj")
        store_proj["data_sources"] = [{
            "id": "s_store",
            "name": "BigTable",
            "query_name": "BigTable",
            "kind": "csv",
            "path": str(self.root / "big.csv"),
            "parser_options": {},
            "transform_steps": [],
            "store": {
                "table": "t1",
                "row_count": 1000,
                "headers": ["A"],
                "physical_types": ["whole"],
                "source_id": "s_store",
                "data_file": "big.npa.data",
                "fingerprint": {"size": 10, "mtime_ns": 1, "head_tail_sha256": "0" * 64},
                "generation": 1,
                "duckdb_version": "1.0.0",
            },
        }]
        controller._project = store_proj
        self.assertFalse(
            controller.create_query_from_script(
                "A",
                "let R = try BigTable otherwise #table(type table [A = number], {{0}}) in R",
            )
        )
        self.assertIn("BigTable could not be read", controller.statusMessage)

        # Excluded query with no raw cache must refuse, never fall back silently to _loaded_candidates
        ctrl_excl = self.controller("excl.ini")
        b_id = self.create_script(ctrl_excl, "B", "let S = #table(type table [X = number], {{1}}) in S")
        ref_id = "ref-excl"
        ctrl_excl._project["data_sources"].append({
            "id": ref_id,
            "name": "ExclRef",
            "query_name": "ExclRef",
            "kind": "query",
            "load_enabled": True,
            "include_in_report_refresh": False,
            "query_definition": {"operation": "reference", "source_ids": [b_id]},
            "transform_steps": [],
        })
        ctrl_excl._project["model"]["tables"].append({
            "id": ref_id, "source_id": ref_id, "name": "ExclRef", "column_types": {"X": "whole_number"},
        })
        ctrl_excl._loaded_candidates[ref_id] = ImportCandidate(
            "query", ["X"], [{"X": 999}], {"name": "ExclRef"}, [], source_id=ref_id,
        )
        ctrl_excl._query_candidates.pop(ref_id, None)
        self.assertFalse(
            ctrl_excl.create_query_from_script(
                "ReadExcl",
                "let R = try ExclRef otherwise #table(type table [X = number], {{0}}) in R",
            )
        )
        self.assertIn("ExclRef could not be read", ctrl_excl.statusMessage)

    def test_blank_query_preview_and_query_tables_for_uses_passed_project(self) -> None:
        controller = self.controller()
        self.create_script(controller, "B", "let S = #table(type table [X = number], {{7}}) in S")

        seen: dict = {}

        def blank_action(dialog: PowerQueryMEditorDialog) -> QDialog.DialogCode:
            dialog.editor.setPlainText('let Out = Table.AddColumn(B, "Y", each [X] + 1, type number) in Out')
            dialog._preview_query()
            seen["enabled"] = dialog.done_button.isEnabled()
            seen["status"] = dialog.status_label.text()
            dialog._accept_query()
            return QDialog.DialogCode.Accepted

        with patch.object(PowerQueryMEditorDialog, "exec", new=blank_action):
            self.assertTrue(controller.blank_query_dialog(), controller.statusMessage)
        self.assertTrue(seen["enabled"], seen["status"])
        self.assertEqual(controller._rows, [{"X": Decimal("7"), "Y": Decimal("8")}])

        # _query_tables_for evaluates against the passed project, never self._project
        other_project = new_project("Other")
        other_project["data_sources"] = [
            {
                "id": "b-other",
                "name": "B",
                "query_name": "B",
                "kind": "m_query",
                "m_script": "let S = #table(type table [X = number], {{42}}) in S",
                "transform_steps": [],
            }
        ]
        other_project["model"]["tables"] = [
            {"id": "b-other", "source_id": "b-other", "name": "B", "column_types": {"X": "decimal_number"}}
        ]
        providers = controller._query_tables_for(other_project, "a-other")
        cand, types = providers["B"]()
        self.assertEqual(cand.rows, [{"X": Decimal("42")}])
        self.assertEqual(types, {"X": "decimal_number"})


if __name__ == "__main__":
    unittest.main()
