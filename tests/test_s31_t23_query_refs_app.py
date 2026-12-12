"""S3.1 T2+T3: app-path integration tests for query scripts reading other queries."""

from __future__ import annotations

import json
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

from analytics_studio import m_query_source
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_engine.parser import parse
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

        # validate_project allows m_query cycles so only cyclic queries fail at open,
        # while still refusing cycles among kind == "query" source_ids edges.
        proj = deepcopy(controller._project)
        by_name = {s["query_name"]: s for s in proj["data_sources"]}
        by_name["A"]["m_script"] = "let S = B in S"
        self.assertEqual(len(validate_project(proj)["data_sources"]), 2)

        proj_self = new_project("SelfScript")
        proj_self["data_sources"] = [
            {"id": "idSelf", "name": "Self", "query_name": "Self", "kind": "m_query", "m_script": "let S = Self in S", "transform_steps": []},
        ]
        self.assertEqual(len(validate_project(proj_self)["data_sources"]), 1)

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
        self.assertEqual(len(validate_project(proj3)["data_sources"]), 3)

        # Static edge inside uncalled function counts for create/edit cycle check too
        proj_fn = new_project("StaticCycle")
        proj_fn["data_sources"] = [
            {"id": "idA", "name": "A", "query_name": "A", "kind": "m_query", "m_script": "let F = () => B, S = #table(type table [X = number], {{1}}) in S", "transform_steps": []},
            {"id": "idB", "name": "B", "query_name": "B", "kind": "m_query", "m_script": "let S = A in S", "transform_steps": []},
        ]

        # Cycle among kind "query" source_ids still raises in validate_project as in fix37
        proj_query_cycle = new_project("QueryCycle")
        proj_query_cycle["data_sources"] = [
            {"id": "q1", "name": "Q1", "kind": "query", "query_definition": {"operation": "reference", "source_ids": ["q2"]}, "transform_steps": []},
            {"id": "q2", "name": "Q2", "kind": "query", "query_definition": {"operation": "reference", "source_ids": ["q1"]}, "transform_steps": []},
        ]
        with self.assertRaisesRegex(ProjectFileError, r"Query dependencies contain a cycle\."):
            validate_project(proj_query_cycle)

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

    def test_hand_edited_self_read_and_cycle_fail_per_query_at_open(self) -> None:
        controller = self.controller()
        good_id = self.create_script(
            controller, "Good", "let S = #table(type table [X = number], {{42}}) in S",
        )
        self_id = self.create_script(
            controller, "Self", "let S = #table(type table [X = number], {{1}}) in S",
        )
        proj_self = deepcopy(controller._project)
        next(s for s in proj_self["data_sources"] if s["id"] == self_id)["m_script"] = "let Out = Self in Out"
        proj_self["active_source_id"] = self_id
        self_path = self.root / "self_read.npa"
        self_path.write_text(json.dumps(proj_self), encoding="utf-8")

        reopened = self.controller("reopened_self.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(reopened.open_project_path(self_path))
        self.assertIn(self_id, reopened._source_load_errors)
        self.assertIn("The query Self cannot read itself.", reopened._source_load_errors[self_id])
        self.assertNotIn(self_id, reopened._loaded_candidates)
        self.assertNotIn(good_id, reopened._source_load_errors)
        self.assertEqual(reopened._loaded_candidates[good_id].rows, [{"X": Decimal("42")}])

        # Hand-edited 2-cycle: both queries in the cycle fail with their cycle message; Good opens
        ctrl2 = self.controller("cycle_base.ini")
        g2_id = self.create_script(ctrl2, "Good", "let S = #table(type table [X = number], {{9}}) in S")
        a_id = self.create_script(ctrl2, "A", "let S = #table(type table [X = number], {{1}}) in S")
        b_id = self.create_script(ctrl2, "B", "let S = A in S")
        proj_cycle = deepcopy(ctrl2._project)
        next(s for s in proj_cycle["data_sources"] if s["id"] == a_id)["m_script"] = "let S = B in S"
        cycle_path = self.root / "cycle.npa"
        cycle_path.write_text(json.dumps(proj_cycle), encoding="utf-8")

        reopened_cycle = self.controller("reopened_cycle.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(reopened_cycle.open_project_path(cycle_path))
        self.assertIn(a_id, reopened_cycle._source_load_errors)
        self.assertIn(b_id, reopened_cycle._source_load_errors)
        self.assertIn(
            "The query A reads B, which reads A. A query cannot depend on itself.",
            reopened_cycle._source_load_errors[a_id],
        )
        self.assertIn(
            "The query B reads A, which reads B. A query cannot depend on itself.",
            reopened_cycle._source_load_errors[b_id],
        )
        self.assertNotIn(a_id, reopened_cycle._loaded_candidates)
        self.assertNotIn(b_id, reopened_cycle._loaded_candidates)
        self.assertNotIn(g2_id, reopened_cycle._source_load_errors)
        self.assertEqual(reopened_cycle._loaded_candidates[g2_id].rows, [{"X": Decimal("9")}])

    def test_csv_source_as_b_and_diamond_refresh_evaluates_b_once(self) -> None:
        csv_path = self.root / "B.csv"
        csv_path.write_text("Id,Val\n1,10\n", encoding="utf-8")
        controller = self.controller()
        self.assertTrue(
            controller._commit_import(csv_path, parse_file(csv_path)),
            controller.statusMessage,
        )
        b_id = self.source_named(controller, "B.csv")["id"]
        a_id = self.create_script(
            controller, "A", 'let Out = Table.AddColumn(#"B.csv", "PlusOne", each [Val] + 1, type number) in Out',
        )
        c_id = self.create_script(
            controller, "C", 'let Out = Table.AddColumn(#"B.csv", "TimesTwo", each [Val] * 2, type number) in Out',
        )
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["PlusOne"], Decimal("11"))
        self.assertEqual(controller._loaded_candidates[c_id].rows[0]["TimesTwo"], Decimal("20"))

        csv_path.write_text("Id,Val\n1,50\n", encoding="utf-8")
        parse_calls = 0
        orig_parse_file = parse_file

        def counting_parse_file(*args, **kwargs):
            nonlocal parse_calls
            parse_calls += 1
            return orig_parse_file(*args, **kwargs)

        with patch("analytics_studio.controller.parse_file", side_effect=counting_parse_file):
            controller.refresh_all_sources()

        self.assertEqual(parse_calls, 1)
        self.assertEqual(controller._loaded_candidates[b_id].rows[0]["Val"], "50")
        self.assertEqual(controller._loaded_candidates[a_id].rows[0]["PlusOne"], Decimal("51"))
        self.assertEqual(controller._loaded_candidates[c_id].rows[0]["TimesTwo"], Decimal("100"))

        # Diamond over an m_query B with D reading both A and C: B evaluated once per refresh_all_sources
        m_csv_path = self.root / "MData.csv"
        m_csv_path.write_text("K\n3\n", encoding="utf-8")
        ctrl_d = self.controller("diamond_m.ini")
        mb_script = (
            f'let S = Csv.Document(File.Contents("{m_csv_path}"), [Delimiter=",", Columns=1]), '
            'P = Table.PromoteHeaders(S, [PromoteAllScalars=true]), '
            'T = Table.TransformColumnTypes(P, {{"K", type number}}) in T'
        )
        mb_id = self.create_script(ctrl_d, "B", mb_script, files={str(m_csv_path): str(m_csv_path)})
        ma_id = self.create_script(
            ctrl_d, "A", 'let Out = Table.AddColumn(B, "Tag", each "A", type text) in Out',
        )
        mc_id = self.create_script(
            ctrl_d, "C", 'let Out = Table.AddColumn(B, "Tag", each "C", type text) in Out',
        )
        md_id = self.create_script(
            ctrl_d, "D", "let Out = Table.Combine({A, C}) in Out",
        )
        m_csv_path.write_text("K\n8\n", encoding="utf-8")
        eval_names: list[str] = []
        orig_eval = m_query_source.evaluate_m_query

        def counting_eval(script, source_id, name, *args, **kwargs):
            eval_names.append(name)
            return orig_eval(script, source_id, name, *args, **kwargs)

        with patch("analytics_studio.controller.evaluate_m_query", side_effect=counting_eval):
            ctrl_d.refresh_all_sources()

        self.assertEqual(eval_names.count("B"), 1)
        self.assertEqual(ctrl_d._loaded_candidates[mb_id].rows, [{"K": Decimal("8")}])
        self.assertEqual(
            [dict(row) for row in ctrl_d._loaded_candidates[md_id].rows],
            [{"K": Decimal("8"), "Tag": "A"}, {"K": Decimal("8"), "Tag": "C"}],
        )

    def test_script_reads_never_fall_back_to_loaded_candidates(self) -> None:
        csv_path = self.root / "DiskB.csv"
        csv_path.write_text("Val\n5\n", encoding="utf-8")
        controller = self.controller()
        self.assertTrue(
            controller._commit_import(csv_path, parse_file(csv_path)),
            controller.statusMessage,
        )
        b_id = self.source_named(controller, "DiskB.csv")["id"]
        c_id = self.create_script(controller, "C", "let S = #table(type table [X = number], {{1}}) in S")
        a_id = self.create_script(
            controller,
            "A",
            'let Out = Table.AddColumn(#"DiskB.csv", "Added", each [Val] + Table.RowCount(C), type number) in Out',
        )

        # Put stale/model data in _loaded_candidates[b_id] and drop _query_candidates[b_id].
        # Rebuilding A via _rebuild_query_dependents must re-read DiskB from disk (5), never _loaded_candidates (999).
        controller._loaded_candidates[b_id] = ImportCandidate(
            "csv", ["Val"], [{"Val": 999}], {"name": "DiskB.csv"}, [], source_id=b_id,
            column_types={"Val": "whole_number"},
        )
        controller._query_candidates.pop(b_id, None)
        new_c = ImportCandidate(
            "m_query", ["X"], [{"X": Decimal("1")}, {"X": Decimal("2")}], {"name": "C"}, [], source_id=c_id,
            column_types={"X": "decimal_number"},
        )
        dep_models, _dep_types, dep_queries = controller._rebuild_query_dependents(
            controller._project, {c_id: new_c}, base_query_candidates={c_id: new_c},
        )
        self.assertEqual(dep_models[a_id].rows[0]["Added"], Decimal("7"))
        self.assertEqual(dep_queries[a_id].rows[0]["Added"], Decimal("7"))

        # If DiskB is missing from disk and has no _query_candidates entry, provider raises (uncatchable refusal)
        csv_path.unlink()
        next(s for s in controller._project["data_sources"] if s["id"] == a_id)["m_script"] = (
            'let R = try #"DiskB.csv" otherwise #table(type table [Val = number], {{0}}), '
            'Out = Table.AddColumn(R, "Added", each [Val] + Table.RowCount(C), type number) in Out'
        )
        with self.assertRaisesRegex(ValueError, "DiskB\\.csv could not be read"):
            controller._rebuild_query_dependents(
                controller._project, {c_id: new_c}, base_query_candidates={c_id: new_c},
            )

        # Non-script kind == "query" callers of _query_input_candidates still keep _loaded_candidates fallback
        ref_id = "ref-keep"
        controller._project["data_sources"].append({
            "id": ref_id,
            "name": "RefDiskB",
            "kind": "query",
            "load_enabled": True,
            "include_in_report_refresh": True,
            "query_definition": {"operation": "reference", "source_ids": [b_id]},
            "transform_steps": [],
        })
        self.assertEqual(controller._query_input_candidates()[b_id].rows, [{"Val": 999}])

    def test_source_dependency_order_unknown_id_query_raises_script_skipped(self) -> None:
        sources_query_bad = [
            {
                "id": "q1",
                "name": "Q1",
                "kind": "query",
                "query_definition": {"operation": "reference", "source_ids": ["missing-id"]},
            }
        ]
        with self.assertRaises(KeyError):
            StudioController._source_dependency_order(sources_query_bad)

        sources_script_unknown = [
            {
                "id": "m1",
                "name": "M1",
                "query_name": "M1",
                "kind": "m_query",
                "m_script": "let Out = UnknownName in Out",
            }
        ]
        ordered = StudioController._source_dependency_order(sources_script_unknown)
        self.assertEqual([s["id"] for s in ordered], ["m1"])

    def test_query_reads_cache_reduces_parse_count(self) -> None:
        m_query_source._cached_query_reads.cache_clear()
        m_query_source._script_unbound_names.cache_clear()
        script = "let Out = Table.Combine({AlphaCacheTest, BetaCacheTest}) in Out"
        parse_calls = 0

        def counting_parse(text: str):
            nonlocal parse_calls
            parse_calls += 1
            return parse(text)

        with patch("analytics_studio.m_query_source.parse", side_effect=counting_parse):
            first = m_query_source.query_reads(script, ["BetaCacheTest", "AlphaCacheTest"])
            second = m_query_source.query_reads(script, {"AlphaCacheTest", "BetaCacheTest"})
            third = m_query_source.query_reads(script, ("AlphaCacheTest",))

        self.assertEqual(first, ("AlphaCacheTest", "BetaCacheTest"))
        self.assertEqual(second, ("AlphaCacheTest", "BetaCacheTest"))
        self.assertEqual(third, ("AlphaCacheTest",))
        self.assertEqual(parse_calls, 1)

    def test_legacy_same_name_parameter_and_query_opens_without_cycle(self) -> None:
        # Legacy project where parameter P and query P share a name:
        # parameter layer wins in evaluation, so _source_reads must not emit a query edge for P.
        controller = self.controller("legacy_collide.ini")
        proj = new_project("Legacy")
        proj["query_parameters"] = [
            {"name": "P", "type": "whole_number", "current_value": "7"},
        ]
        proj["data_sources"] = [
            {
                "id": "idP",
                "name": "P",
                "query_name": "P",
                "kind": "m_query",
                "m_script": "let Out = Q1 in Out",
                "transform_steps": [],
            },
            {
                "id": "idQ1",
                "name": "Q1",
                "query_name": "Q1",
                "kind": "m_query",
                "m_script": "let S = #table(type table [V = number], {{P}}) in S",
                "transform_steps": [],
            },
        ]
        proj["model"]["tables"] = [
            {"id": "idP", "source_id": "idP", "name": "P", "column_types": {}},
            {"id": "idQ1", "source_id": "idQ1", "name": "Q1", "column_types": {}},
        ]
        proj["active_source_id"] = "idQ1"
        q1 = proj["data_sources"][1]
        cand = controller._raw_candidate_for_source(q1, project=proj)
        self.assertEqual(cand.rows, [{"V": Decimal("7")}])
        self.assertEqual(
            controller._source_reads(
                q1, proj["data_sources"], parameters=proj["query_parameters"],
            ),
            [],
        )
        self.assertIsNone(
            controller._dependency_cycle_message(
                proj["data_sources"],
                preferred_ids=("idQ1",),
                parameters=proj["query_parameters"],
            )
        )

        # Save and reopen via the app open path: both queries load without a false cycle error.
        legacy_path = self.root / "legacy_collide.npa"
        legacy_path.write_text(json.dumps(proj), encoding="utf-8")
        reopened = self.controller("legacy_reopened.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(reopened.open_project_path(legacy_path), reopened.statusMessage)
        self.assertEqual(reopened._source_load_errors, {})
        self.assertEqual(reopened._loaded_candidates["idQ1"].rows, [{"V": Decimal("7")}])
        self.assertEqual(reopened._loaded_candidates["idP"].rows, [{"V": Decimal("7")}])

        # Also when query P itself reads parameter P: no false self-read cycle error.
        self_param_proj = deepcopy(proj)
        self_param_proj["data_sources"][0]["m_script"] = (
            "let S = #table(type table [V = number], {{P}}) in S"
        )
        self_param_path = self.root / "legacy_self_param.npa"
        self_param_path.write_text(json.dumps(self_param_proj), encoding="utf-8")
        reopened_self = self.controller("legacy_self_reopened.ini")
        with patch("analytics_studio.controller.QMessageBox"):
            self.assertTrue(
                reopened_self.open_project_path(self_param_path),
                reopened_self.statusMessage,
            )
        self.assertEqual(reopened_self._source_load_errors, {})
        self.assertEqual(reopened_self._loaded_candidates["idP"].rows, [{"V": Decimal("7")}])
        self.assertEqual(reopened_self._loaded_candidates["idQ1"].rows, [{"V": Decimal("7")}])


if __name__ == "__main__":
    unittest.main()
