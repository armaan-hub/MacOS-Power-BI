"""UX17.1: guard tests of tools/pq_ribbon_hunt.py: checklist reader, shard split, M-batch writer, Power BI answer parser (no app),
plus ONE real-app line (Uppercase on a 5-row CSV written into a tmp dir), offscreen."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import pq_ribbon_hunt as hunt  # noqa: E402

CHECKLIST = "# UX17.1 checklist. N = 4. id | place | command\nR001 | Home | Advanced Editor\nR002 | Transform | Date > Day\nC01 | column right-click | Copy\nS03 | step right-click | Delete\n"


class ToolPieces(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_checklist_reader(self) -> None:
        path = self.dir / "c.txt"
        path.write_text(CHECKLIST, encoding="utf-8")
        n, lines = hunt.read_checklist(path)
        self.assertEqual(n, 4)
        self.assertEqual([x["id"] for x in lines], ["R001", "R002", "C01", "S03"])
        self.assertEqual(lines[1], {"id": "R002", "place": "Transform", "command": "Date > Day"})

    def test_shard_split_covers_every_line_once(self) -> None:
        lines = [{"id": f"R{i}", "place": "Home", "command": "x"} for i in range(10)]
        parts = [hunt.shard_of(lines, f"{i}/3") for i in (1, 2, 3)]
        self.assertEqual(sorted(x["id"] for p in parts for x in p), sorted(x["id"] for x in lines))
        self.assertEqual([x["id"] for x in parts[0]], ["R0", "R3", "R6", "R9"])
        self.assertEqual(len(hunt.shard_of(lines, None)), 10)
        with self.assertRaises(ValueError):
            hunt.shard_of(lines, "4/3")

    def test_m_batch_writer(self) -> None:
        base = {"headers": ["A", "B"], "rows": [[{"t": "str", "v": 'x"y'}, {"t": "int", "v": "3"}], [{"t": "NoneType", "v": None}, {"t": "float", "v": "1.5"}]]}
        m, replacement = hunt.m_expression(base, None, 'Table.TransformColumns(#"Removed Top Rows", {{"A", Text.Upper}})', "Removed Top Rows")
        self.assertIn('#table({"A", "B"}, {{"x""y", 3}, {null, 1.5}})', m)
        self.assertIn('Table.TransformColumns(Source,', m)
        self.assertEqual(replacement, "Removed Top Rows -> Source")
        path = self.dir / "in.json"
        hunt.write_m_batch(path, [{"id": "R146", "m": m, "replacement": replacement}])
        self.assertEqual(json.loads(path.read_text()), [m])
        self.assertEqual(json.loads(path.with_suffix(".index.json").read_text())[0]["id"], "R146")

    def test_compare_parser(self) -> None:
        answer = 'V:table:cols=["A":"Text.Type","B":"Number.Type"];rows=[list:[text:"EAST",number:3],list:[null,number:1.5]]'
        parsed = hunt.parse_answer(answer)
        self.assertEqual([c[0] for c in parsed["cols"]], ["A", "B"])
        self.assertEqual(parsed["rows"][0][0], ("text", "EAST"))
        self.assertEqual(parsed["rows"][1][0], ("null", None))
        app = {"columns_after": ["A", "B"], "rows_after_cells": [[{"t": "str", "v": "EAST"}, {"t": "int", "v": "3"}], [{"t": "NoneType", "v": None}, {"t": "float", "v": "1.5"}]]}
        self.assertEqual(hunt.compare_to_pbi(app, answer)[0], "PASS")
        app["rows_after_cells"][1][0] = {"t": "str", "v": ""}  # empty text is not null
        self.assertEqual(hunt.compare_to_pbi(app, answer)[0], "FINDING")
        self.assertEqual(hunt.compare_to_pbi(app, "ERR:EXPRESSION: nope")[0], "PBI-ERR")

    def test_invariants_in_plain_python(self) -> None:
        cell = lambda v: {"t": "str", "v": v}  # noqa: E731
        base = {"headers": ["Region"], "rows": [[cell("east")], [cell("West")]], "row_total": 2, "truncated": False}
        good = {"headers": ["Region"], "rows": [[cell("EAST")], [cell("WEST")]], "row_total": 2, "truncated": False}
        self.assertEqual(hunt.check_invariants("cols", {"cols": ["Region"], "cell": "upper"}, base, good), [])
        bad = {**good, "rows": [[cell("EAST")], [cell("West")]]}
        self.assertTrue(hunt.check_invariants("cols", {"cols": ["Region"], "cell": "upper"}, base, bad))
        self.assertEqual(hunt.check_invariants("rows", {"rule": ("reverse", 0)}, base, {**base, "rows": base["rows"][::-1]}), [])


class RoundA3(unittest.TestCase):
    """UX17.1 round A3: `--file small`, the 3900 character guard of the M batch, the merged messy + small compare (inline data, no app)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_m_guard_drops_an_expression_of_3900_chars_or_more_with_the_reason(self) -> None:
        entries = [{"id": "R1", "m": "x" * 3899, "replacement": "a"}, {"id": "R2", "m": "x" * 3900, "replacement": "a"},
                   {"id": "R3", "m": "x" * 9000, "replacement": "a"}]
        kept, dropped = hunt.m_guard(entries, base_literal_len=3700)
        self.assertEqual([e["id"] for e in kept], ["R1"])
        self.assertEqual([d["id"] for d in dropped], ["R2", "R3"])
        self.assertIn("3900 chars, not under 3900", dropped[0]["reason"])
        self.assertIn("base table literal alone is 3700", dropped[0]["reason"])
        results = [{"status": "PASS", "m_len": 100}, {"status": "PASS", "m_len": 3900, "m_dropped": "too long"}, {"status": "NOT-DRIVEN"}]
        self.assertIn("M expressions 1 in the batch, dropped over 3900 chars 1", hunt.count_line(results, 3))
        self.assertNotIn("M expressions", hunt.count_line([{"status": "PASS"}], 1))  # no M batch asked: no M text in the line

    def test_small_file_is_a_choice_and_the_real_small_csv_has_ten_rows(self) -> None:
        data = os.environ.get("UX17_HUNT_DATA")  # the hunt data folder (made by make_small.py), when the machine has it
        if data and (Path(data) / "pq_small.csv").exists():
            import csv
            with (Path(data) / "pq_small.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual((len(rows) - 1, len(rows[0])), (10, 14))
        with self.assertRaises(SystemExit):  # argparse refuses an unknown file kind, accepts small
            hunt.main(["--file", "huge", "--out", str(self.dir / "o")])

    def _result(self, rid: str, kind: str, status: str, value: str | None, reason: str = "driven") -> dict:
        cell = {"t": "str", "v": value} if value is not None else {"t": "NoneType", "v": None}
        return {"id": rid, "place": "Transform", "command": "Uppercase", "status": status, "file_kind": kind, "reason": reason,
                "columns_after": ["A"], "rows_after_cells": [[cell]]}

    def test_compare_merges_messy_and_small_and_takes_the_worst_status(self) -> None:
        answer = lambda text: f'V:table:cols=["A":"Text.Type"];rows=[list:[text:"{text}"]]'  # noqa: E731
        messy, small = self.dir / "messy", self.dir / "small"
        messy.mkdir()
        small.mkdir()
        (messy / "results.jsonl").write_text("\n".join(json.dumps(r) for r in [
            self._result("R1", "messy", "PASS", "EAST"), self._result("R2", "messy", "PASS", "EAST"),
            self._result("R3", "messy", "FINDING", "EAST", "undo: preview differs"), self._result("R4", "messy", "PASS", "EAST"),
            self._result("R5", "messy", "NOT-DRIVEN", None, "disabled")]) + "\n", encoding="utf-8")
        (small / "results.jsonl").write_text("\n".join(json.dumps(r) for r in [
            self._result("R1", "small", "PASS", "EAST"), self._result("R2", "small", "PASS", "WEST"),
            self._result("R3", "small", "PASS", "EAST"), self._result("R4", "small", "PASS", "EAST"),
            self._result("R5", "small", "PASS", "EAST"), self._result("R6", "small", "PASS", "EAST")]) + "\n", encoding="utf-8")
        answers = self.dir / "answers.json"
        answers.write_text(json.dumps({"R1": answer("EAST"), "R2": answer("EAST"), "R3": answer("EAST"), "R4": "ERR:EXPRESSION: nope", "R5": answer("EAST")}), encoding="utf-8")
        out = self.dir / "out"
        self.assertEqual(hunt.main(["--compare", str(answers), "--results", str(messy), str(small), "--out", str(out)]), 0)
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("Power BI answers compared 5, equal 3, differ 1, PBI-ERR 1, no answer 1", report)
        status = {ln.split(" | ")[0]: ln.split(" | ")[1] for ln in report.splitlines() if re.match(r"R\d \| ", ln)}
        self.assertEqual(status, {"R1": "PASS", "R2": "FINDING", "R3": "FINDING", "R4": "PBI-ERR", "R5": "PASS", "R6": "PASS"})
        self.assertIn("app preview: cols A || WEST", report)  # a differing line shows BOTH the app preview and the Power BI answer text
        self.assertIn('Power BI answer: V:table:cols=["A":"Text.Type"];rows=[list:[text:"EAST"]]', report)
        self.assertIn("row 1 col A: app 'WEST' / Power BI 'EAST'", report)
        self.assertIn("[messy] FINDING: undo: preview differs; [small] PASS", report)  # the worst of the two runs, both reasons kept


class RoundA2(unittest.TestCase):
    def test_new_expectations_in_plain_python(self) -> None:
        self.assertEqual(hunt.expected_cell("replace:East:EAST", "East"), "EAST")
        self.assertEqual(hunt.expected_cell("replace:East:EAST", "east"), "east")
        self.assertEqual(hunt.expected_cell("mul:2", "21"), "42")
        cell = lambda v: {"t": "int", "v": v}  # noqa: E731
        base = {"headers": ["Qty"], "rows": [[cell("3")], [cell("-4")]], "row_total": 2, "truncated": False}
        after = {"headers": ["Qty", "Absolute Value"], "rows": [[cell("3"), cell("3")], [cell("-4"), cell("4")]], "row_total": 2, "truncated": False}
        self.assertEqual(hunt.check_invariants("cols", {"cols": ["Qty"], "cell": "abs", "add": True}, base, after), [])
        after["rows"][1][1] = cell("-4")
        self.assertTrue(hunt.check_invariants("cols", {"cols": ["Qty"], "cell": "abs", "add": True}, base, after))

    def test_field_text_and_recipes(self) -> None:
        self.assertEqual(hunt.Hunt.field_text({"value_edit": "7"}, "powerQueryStep_value_edit", "x"), "7")
        self.assertEqual(hunt.Hunt.field_text({"*": "P-"}, None, "Add Prefix"), "P-")
        self.assertEqual(hunt.Hunt.field_text({}, "splitColumnDelimiterEdit", "x"), ";")
        self.assertTrue(hunt.Hunt.field_given({"find": "a"}, "replaceValues_find"))
        line = {"id": "R015", "place": "Home", "command": "Data Type: Any > Text"}
        self.assertEqual(hunt.recipe_for(line)["cols"], ["Qty"])  # a column whose type differs from the target
        self.assertEqual(hunt.family_of({"id": "S03", "place": "step right-click", "command": "Delete"}), "query")


class RealApp(unittest.TestCase):
    def test_uppercase_on_a_five_row_csv_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data = tmp_path / "data"
            data.mkdir()
            (data / "pq_messy.csv").write_text("Id,Region,Qty\n1,east,5\n2,West ,6\n3,north,7\n4,south,8\n5,East,9\n", encoding="utf-8")
            checklist = tmp_path / "c.txt"
            checklist.write_text("# N = 1. id | place | command\nR146 | Transform | Uppercase\n", encoding="utf-8")
            out = tmp_path / "out"
            code = hunt.main(["--checklist", str(checklist), "--data", str(data), "--file", "csv", "--out", str(out), "--m-batch", str(tmp_path / "m.json")])
            self.assertEqual(code, 0)
            result = json.loads((out / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual(result["status"], "PASS", result.get("reason"))
            self.assertTrue(result["undo_ok"])
            self.assertEqual(result["step_name"], "Uppercased Text")
            self.assertFalse((tmp_path / "m.json").exists())  # the M batch is written only for --file small
            self.assertIn("driven 1 of 1", (out / "report.md").read_text())

    def test_small_file_writes_the_m_batch_and_the_count_line_says_so(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data = tmp_path / "data"
            data.mkdir()
            (data / "pq_small.csv").write_text("Id,Region,Qty\n1,east,5\n2,West ,6\n3,north,7\n", encoding="utf-8")
            checklist = tmp_path / "c.txt"
            checklist.write_text("# N = 1. id | place | command\nR146 | Transform | Uppercase\n", encoding="utf-8")
            out = tmp_path / "out"
            self.assertEqual(hunt.main(["--checklist", str(checklist), "--data", str(data), "--file", "small", "--out", str(out), "--m-batch", str(tmp_path / "m.json")]), 0)
            result = json.loads((out / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual((result["status"], result["file_kind"]), ("PASS", "small"), result.get("reason"))
            self.assertEqual(len(json.loads((tmp_path / "m.json").read_text())), 1)
            self.assertLess(len(json.loads((tmp_path / "m.json").read_text())[0]), 3900)
            self.assertIn("M expressions 1 in the batch, dropped over 3900 chars 0", (out / "report.md").read_text())

    def test_view_toggle_and_column_right_click_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data = tmp_path / "data"
            data.mkdir()
            (data / "pq_messy.csv").write_text("Id,Region,Qty\n1,east,5\n2,West ,6\n3,north,7\n", encoding="utf-8")
            checklist = tmp_path / "c.txt"
            checklist.write_text("# N = 2. id | place | command\nR233 | View | Formula Bar\nC22 | column right-click | Transform > Uppercase\n", encoding="utf-8")
            out = tmp_path / "out"
            self.assertEqual(hunt.main(["--checklist", str(checklist), "--data", str(data), "--file", "csv", "--out", str(out), "--no-m"]), 0)
            results = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
            self.assertEqual([r["status"] for r in results], ["PASS", "PASS"], [r.get("reason") for r in results])
            self.assertIn("formula_visible went True -> False -> True", results[0]["reason"])


class RoundA4(unittest.TestCase):
    """UX17.1 round A4: the review's MUSTs and SHOULDs as negative tests (inline data, no app)."""

    @staticmethod
    def cell(v, t="str"):
        return {"t": t, "v": v}

    def base(self, rows=None, headers=None):
        rows = rows if rows is not None else [[self.cell("east")], [self.cell("West")]]
        return {"headers": headers or ["Region"], "rows": rows, "row_total": len(rows), "truncated": False}

    def test_an_unchanged_preview_does_not_pass(self) -> None:
        base = self.base()
        fails = hunt.check_invariants("cols", {"cols": ["Region"], "cell": "upper"}, base, dict(base))  # the command changed nothing
        self.assertTrue(fails)
        res = {"formula": "Table.X(a)", "invariants": fails, "warnings": [], "seconds": 1}
        self.assertEqual(hunt.final_status(res, {"cols": ["Region"], "cell": "upper"}, "cols")[0], "FINDING")

    def test_an_empty_formula_is_not_driven_never_pass(self) -> None:
        res = {"formula": "", "formula_hint": "M formula unavailable for step 3: x", "invariants": [], "warnings": [], "seconds": 1}
        status, reason = hunt.final_status(res, {"cols": ["Region"], "cell": "upper"}, "cols")
        self.assertEqual(status, "NOT-DRIVEN")
        self.assertIn("formula bar not readable", reason)
        self.assertTrue(hunt.formula_unreadable("  "))
        self.assertFalse(hunt.formula_unreadable("Table.X(a)"))

    def test_extra_error_cells_are_a_finding_unless_the_command_works_on_errors(self) -> None:
        base = self.base([[self.cell("a")], [self.cell("b")]])
        err = [[self.cell("Error: x", "PowerQueryCellError")], [self.cell("Error: y", "PowerQueryCellError")], [self.cell("Error: z", "PowerQueryCellError")], [self.cell("b")]]
        after = {"headers": ["Region"], "rows": err, "row_total": 4, "truncated": False}
        found = hunt.extra_error_cells("Data Type: Any > Date/Time", {}, base, after)
        self.assertTrue(found and "first 3: row 1 Region, row 2 Region, row 3 Region" in found[0])
        self.assertEqual(hunt.extra_error_cells("Replace Values > Replace Errors", {}, base, after), [])
        self.assertEqual(hunt.extra_error_cells("Data Type: Any > Date/Time", {"errors_ok": True}, base, after), [])
        self.assertEqual(hunt.extra_error_cells("Uppercase", {}, after, after), [])  # the BASE's own error cells do not count
        res = {"formula": "Table.X(a)", "invariants": found, "warnings": [], "seconds": 1}
        self.assertEqual(hunt.final_status(res, {"cols": ["Region"], "cell": "upper"}, "cols")[0], "FINDING")

    def test_a_line_without_a_value_expectation_is_driven_unchecked(self) -> None:
        res = {"formula": "Table.X(a)", "invariants": [], "warnings": [], "seconds": 1}
        self.assertEqual(hunt.final_status(res, {"cols": ["Region"]}, "cols")[0], "DRIVEN-UNCHECKED")
        self.assertEqual(hunt.final_status(res, {"cols": ["Region"], "cell": "upper"}, "cols")[0], "PASS")
        self.assertEqual(hunt.final_status(res, {"cols": ["Id"], "rule": ("reverse", 0)}, "rows")[0], "PASS")
        line = hunt.count_line([{"status": "PASS"}, {"status": "DRIVEN-UNCHECKED"}, {"status": "NOT-DRIVEN"}], 3)
        self.assertIn("DRIVEN-UNCHECKED 1", line)
        self.assertIn("driven 2 of 3", line)

    def test_cheap_expectations_sort_remove_columns_replace_errors(self) -> None:
        num = lambda v: self.cell(v, "int")  # noqa: E731
        base = {"headers": ["Qty", "Id"], "rows": [[num("3"), num("1")], [num("1"), num("2")], [num("2"), num("3")]], "row_total": 3, "truncated": False}
        good = {**base, "rows": [base["rows"][1], base["rows"][2], base["rows"][0]]}
        self.assertEqual(hunt.check_invariants("cols", {"cols": ["Qty"], "sort": "asc"}, base, good), [])
        self.assertTrue(hunt.check_invariants("cols", {"cols": ["Qty"], "sort": "asc"}, base, dict(base)))  # not sorted: a finding
        gone = {"headers": ["Id"], "rows": [[r[1]] for r in base["rows"]], "row_total": 3, "truncated": False}
        self.assertEqual(hunt.check_invariants("cols", {"cols": ["Qty"], "gone": True}, base, gone), [])
        self.assertTrue(hunt.check_invariants("cols", {"cols": ["Qty"], "gone": True}, base, dict(base)))
        err = {**base, "rows": [[self.cell("Error: x", "PowerQueryCellError"), num("1")]]}
        self.assertTrue(hunt.check_invariants("cols", {"cols": ["Id"], "errors_gone": True}, base, err))

    def test_same_cell_compares_dates_exactly(self) -> None:
        app = {"t": "datetime", "v": "2026-03-16 00:00:00"}
        self.assertTrue(hunt.same_cell(app, ("datetime", "2026-03-16T00:00:00")))
        self.assertFalse(hunt.same_cell(app, ("datetime", "2026-03-16T00:00:00.5")))
        self.assertFalse(hunt.same_cell({"t": "date", "v": "2026-03-1"}, ("date", "2026-03-16")))  # a prefix is not equal

    def test_prep_headers_are_compared_with_the_row4_names(self) -> None:
        names = ["Id", "Amount", "Amount", ""]
        self.assertTrue(hunt.headers_match_row4(["Id", "Amount", "Amount_1", "Column4"], names))
        self.assertFalse(hunt.headers_match_row4(["Id", "Amount", "Amount_1", "Zed"], names))
        self.assertFalse(hunt.headers_match_row4(["Id", "Amount"], names))

    def test_truncated_dedupe_and_drop_blank_check_the_row_total(self) -> None:
        rows = [[self.cell(str(i % 3))] for i in range(6)]
        base = {"headers": ["Region"], "rows": rows, "row_total": 601, "truncated": True}
        grown = {"headers": ["Region"], "rows": rows[:3], "row_total": 700, "truncated": True}
        self.assertTrue(hunt.check_invariants("rows", {"cols": ["Region"], "rule": ("dedupe", "Region")}, base, grown))
        short = {"headers": ["Region"], "rows": rows[:3], "row_total": 2, "truncated": False}
        self.assertTrue(hunt.check_invariants("rows", {"cols": ["Region"], "rule": ("dedupe", "Region")}, base, short))
        fine = {"headers": ["Region"], "rows": rows[:3], "row_total": 4, "truncated": False}
        self.assertEqual(hunt.check_invariants("rows", {"cols": ["Region"], "rule": ("dedupe", "Region")}, base, fine), [])

    def test_compare_upgrades_unchecked_only_when_the_answer_is_equal_and_names_the_file(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        mk = lambda kind, rid, v: {"id": rid, "place": "Transform", "command": "Uppercase", "status": "DRIVEN-UNCHECKED", "file_kind": kind, "reason": "driven",  # noqa: E731
                                   "columns_after": ["A"], "rows_after_cells": [[{"t": "str", "v": v}]]}
        for kind in ("messy", "small"):
            (d / kind).mkdir()
            (d / kind / "results.jsonl").write_text("\n".join(json.dumps(mk(kind, rid, v)) for rid, v in (("R1", "EAST"), ("R2", "WEST"))) + "\n", encoding="utf-8")
        answers = d / "ans_1.json"
        answers.write_text(json.dumps({"R1": 'V:table:cols=["A":"Text.Type"];rows=[list:[text:"EAST"]]', "R2": 'V:table:cols=["A":"Text.Type"];rows=[list:[text:"EAST"]]'}), encoding="utf-8")
        out = d / "out"
        self.assertEqual(hunt.main(["--compare", str(answers), "--results", str(d / "messy"), str(d / "small"), "--out", str(out)]), 0)
        lines = {ln.split(" | ")[0]: ln for ln in (out / "report.md").read_text(encoding="utf-8").splitlines() if re.match(r"R\d \| ", ln)}
        self.assertIn("R1 | PASS", lines["R1"])
        self.assertIn("ans_1.json", lines["R1"])
        self.assertIn("R2 | FINDING", lines["R2"])
        self.assertIn("PASS 1", (out / "report.md").read_text(encoding="utf-8"))


class RealAppA4(unittest.TestCase):
    def _csv_session(self, tmp_path: Path):
        data = tmp_path / "data"
        data.mkdir()
        (data / "pq_messy.csv").write_text("Id,Region,Qty\n1,east,5\n2,West ,6\n3,north,7\n", encoding="utf-8")
        h = hunt.Hunt(data, "csv", tmp_path / "out", "light", True)
        h.start()
        return h

    def test_pq_state_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            h = self._csv_session(Path(tmp))
            try:
                before = h.d.snapshot(scope="name=powerQueryEditorDialog", findings=False, contrast=False)["text"]
                first = h.d.pq_state(50, full=True)
                second = h.d.pq_state(50, full=True)
                after = h.d.snapshot(scope="name=powerQueryEditorDialog", findings=False, contrast=False)["text"]
                self.assertEqual(before, after)
                self.assertEqual(first, second)
            finally:
                h.stop()

    def test_restore_base_deletes_a_leaked_step_and_reports_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            h = self._csv_session(Path(tmp))
            try:
                self.assertEqual(h.restore_base(), (True, ""))
                h.select_columns(["Region"])
                h.route("Transform", "Uppercase", None, ["Region"])  # a step that stays: the next line's BASE would be wrong
                self.assertGreater(len(h.d.pq_state(1)["steps"]), len(h.base["steps"]))
                ok, note = h.restore_base()
                self.assertTrue(ok)
                self.assertIn("cleanup", note)
                self.assertEqual(h.d.pq_state(1)["steps"], h.base["steps"])
            finally:
                h.stop()


if __name__ == "__main__":
    unittest.main()


def test_lines_with_no_effect_check_are_not_reported_as_pass():
    """OI-335: the review named these PASS lines as checking nothing."""
    for line_id in ("R227", "R239", "R039", "S10", "C01", "S01", "R049", "C30"):
        res = {"id": line_id, "status": "PASS", "reason": "clicked"}
        hunt.honest_status(res)
        assert res["status"] == "DRIVEN-UNCHECKED"
    res = {"id": "R085", "status": "PASS", "reason": "x"}
    hunt.honest_status(res)
    assert res["status"] == "PASS"
