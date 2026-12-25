"""Tests for tools/chart_option_hunt.py: checklist reader, shard split, number comparison, report merge, and one real-app cell."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import chart_option_hunt as hunt  # noqa: E402


class ChecklistAndShardTests(unittest.TestCase):
    def test_read_checklist_parses_header_and_both_parts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "checklist.txt"
            p.write_text(
                "# header N = 4.\n"
                "O001 | bar (Clustered bar chart) | axis\n"
                "O013 | column (Clustered column chart) | data labels\n"
                "S001 | bar (Clustered bar chart) | H1 negative values (Value2)\n"
                "S135 | table (Table) | H5 dates over 2 years (date axis / date field)\n",
                encoding="utf-8",
            )
            n, cells = hunt.read_checklist(p)
        self.assertEqual(n, 4)
        self.assertEqual(len(cells), 4)
        self.assertEqual(cells[0], {
            "id": "O001", "part": "O", "type": "bar", "type_name": "Clustered bar chart",
            "option_or_shape": "axis", "shape": None,
        })
        self.assertEqual(cells[2]["part"], "S")
        self.assertEqual(cells[2]["shape"], "H1")
        self.assertEqual(cells[3]["type"], "table")
        self.assertEqual(cells[3]["shape"], "H5")

    def test_shard_split_partitions_without_overlap(self) -> None:
        items = [{"id": f"C{i}"} for i in range(10)]
        s1 = hunt.shard_of(items, "1/3")
        s2 = hunt.shard_of(items, "2/3")
        s3 = hunt.shard_of(items, "3/3")
        self.assertEqual([x["id"] for x in s1 + s2 + s3], ["C0", "C3", "C6", "C9", "C1", "C4", "C7", "C2", "C5", "C8"])
        self.assertEqual(len(s1) + len(s2) + len(s3), 10)
        with self.assertRaises(ValueError):
            hunt.shard_of(items, "4/3")


class NumberComparisonTests(unittest.TestCase):
    def test_exact_and_rounded_compact_labels(self) -> None:
        ok, err, note = hunt.compare_number("229,070.59", 229070.59, exact_expected=True)
        self.assertTrue(ok, err)
        self.assertEqual(note, "")

        # Compact rounding: 229.1K is within +-50 of 229070.59 and states the rounding
        ok, err, note = hunt.compare_number("229.1K", 229070.59)
        self.assertTrue(ok, err)
        self.assertIn("0.1K", note)

        # Out of rounding tolerance must fail
        ok, err, _ = hunt.compare_number("230.0K", 229070.59)
        self.assertFalse(ok)
        self.assertIn("!=", err)

        # Percent label rounding
        ok, err, note = hunt.compare_number("16.0%", 16.017)
        self.assertTrue(ok, err)
        self.assertIn("0.1%", note)


class ComparedGateTests(unittest.TestCase):
    def test_pass_with_zero_compared_values_is_not_driven(self) -> None:
        self.assertEqual(hunt.zero_compare_gate("PASS", "ok", 0), ("NOT-DRIVEN", "nothing compared"))
        self.assertEqual(hunt.zero_compare_gate("PASS", "ok", 3), ("PASS", "ok"))
        self.assertEqual(hunt.zero_compare_gate("FINDING", "bad", 0), ("FINDING", "bad"))

    def test_stacked_tooltip_key_and_multi_row_card_pairing(self) -> None:
        self.assertEqual(hunt.tooltip_value({"Value1 (Value1)": "5"}, "Value1"), "5")
        card = {"children": [
            {"objectName": "multiRowTitle_v_0", "text": "Bikes"},
            {"objectName": "multiRowValue_v_0_0", "text": "300.75"},
            {"objectName": "multiRowLabel_v_0_0", "text": "Value1"},
        ]}
        self.assertEqual(hunt.card_visual_texts(card), [{"title": "Bikes", "value": "300.75", "label": "Value1"}])

    def test_unmatched_percent_labels_are_not_counted_and_min_max_are_skipped(self) -> None:
        py = {"a": 25.0, "b": 75.0}
        got = hunt.check_data_labels("pie", ["25%", "60%", "100"], py, None, 100.0, 100.0)
        self.assertEqual((got["compared"], got["not_compared"], got["unmatched"]), (1, ["60%"], []))
        got = hunt.check_data_labels("gauge", ["100", "0", "200"], py, None, 100.0, 100.0)
        self.assertEqual((got["compared"], got["unmatched"]), (1, []))


class ReportMergeTests(unittest.TestCase):
    def test_merge_results_combines_light_and_dark_keeping_worst_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            light_dir, dark_dir, out_dir = t / "light", t / "dark", t / "merged"
            light_dir.mkdir()
            dark_dir.mkdir()
            (light_dir / "results.jsonl").write_text(
                json.dumps({"id": "O013", "part": "O", "type": "column", "option_or_shape": "data labels",
                            "status": "PASS", "reason": "ok", "palette": "light", "png_light": "/tmp/l.png"}) + "\n"
                + json.dumps({"id": "O012", "part": "O", "type": "column", "option_or_shape": "legend",
                              "status": "FINDING", "reason": "no Right", "palette": "light", "png_light": "/tmp/l2.png"}) + "\n",
                encoding="utf-8",
            )
            (dark_dir / "results.jsonl").write_text(
                json.dumps({"id": "O013", "part": "O", "type": "column", "option_or_shape": "data labels",
                            "status": "FINDING", "reason": "low contrast", "palette": "dark", "png_dark": "/tmp/d.png"}) + "\n"
                + json.dumps({"id": "O012", "part": "O", "type": "column", "option_or_shape": "legend",
                              "status": "PASS", "reason": "shots ok", "palette": "dark", "png_dark": "/tmp/d2.png"}) + "\n",
                encoding="utf-8",
            )
            merged = hunt.merge_results([light_dir, dark_dir], out_dir, n=2)
            by_id = {r["id"]: r for r in merged}
            self.assertEqual(by_id["O013"]["status"], "FINDING")
            self.assertEqual(by_id["O013"]["png_light"], "/tmp/l.png")
            self.assertEqual(by_id["O013"]["png_dark"], "/tmp/d.png")
            self.assertEqual(by_id["O012"]["status"], "FINDING")
            md = (out_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("driven 2 of 2", md)
            report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["driven"], 2)


class UX183ReadingTests(unittest.TestCase):
    def test_h1_uses_neg_csv_when_data_has_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(hunt.csv_for_cell({"shape": "H1"}, Path(tmp)), "charts.csv")
            (Path(tmp) / "neg.csv").write_text("Category,Value1\n", encoding="utf-8")
            self.assertEqual(hunt.csv_for_cell({"shape": "H1"}, Path(tmp)), "neg.csv")

    def test_dax_date_key_is_the_csv_date_key(self) -> None:
        self.assertEqual(hunt.normalize_cat("1/10/2025"), "2025-01-10")
        self.assertEqual(hunt.iso_date_key("1/1/2025"), "2025-01-01")
        self.assertEqual(hunt.normalize_cat("Qtr 1"), "Qtr 1")

    def test_report_prints_per_type_counts_and_skips_cells_that_compared_nothing(self) -> None:
        rows = [{"type": "card", "compared": 2, "equal_python": 2, "equal_dax": 1, "status": "PASS"},
                {"type": "card", "compared": 0, "equal_python": 0, "equal_dax": 0, "status": "NO VALUE SHOWN"}]
        self.assertIn("card | 2 | 2 | 1", hunt.type_lines(rows))


class RealAppEndToEndTests(unittest.TestCase):
    def test_clustered_column_data_labels_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(prefix="chart_hunt_e2e_") as tmp:
            t = Path(tmp)
            data_dir = t / "data"
            out_dir = t / "out"
            data_dir.mkdir()
            csv_path = data_dir / "charts.csv"
            rows = [
                ["Category", "SubCategory", "Date", "Value1", "Value2", "Share", "Country", "Lat", "Lon", "Label", "Flag"],
                ["Bikes", "Bike-1", "2025-01-10", "100.50", "10.00", "0.2", "France", "46.2", "2.2", "alpha", "true"],
                ["Bikes", "Bike-2", "2025-02-15", "200.25", "-5.00", "0.3", "France", "46.2", "2.2", "beta", "false"],
                ["Clothing", "Clot-1", "2025-03-20", "150.00", "25.00", "0.4", "Germany", "51.1", "10.4", "gamma", "true"],
                ["Clothing", "Clot-2", "2025-04-12", "50.75", "15.00", "0.1", "Germany", "51.1", "10.4", "delta", "false"],
                ["Parts", "Part-1", "2026-05-01", "300.00", "40.00", "0.5", "Japan", "36.2", "138.3", "omega", "true"],
                ["Parts", "Part-2", "2026-06-02", "120.00", "-10.00", "0.2", "Japan", "36.2", "138.3", "unit", "false"],
            ]
            with csv_path.open("w", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerows(rows)

            checklist = t / "checklist.txt"
            checklist.write_text(
                "# N = 1.\n"
                "O013 | column (Clustered column chart) | data labels\n",
                encoding="utf-8",
            )
            rc = hunt.main([
                "--checklist", str(checklist),
                "--part", "O",
                "--data", str(data_dir),
                "--out", str(out_dir),
                "--palette", "light",
            ])
            self.assertEqual(rc, 0)
            results = [json.loads(line) for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(results), 1)
            row = results[0]
            self.assertEqual(row["status"], "PASS", row)
            self.assertFalse(row["dax_ref_mismatch"], row)
            self.assertTrue(row["numbers_shown"].get("value_labels"), row)
            self.assertTrue(Path(row["png_light"]).exists())
            self.assertTrue(row["pixel_checks"]["not_empty"])
            self.assertFalse(row["pixel_checks"]["clipped_title"])


if __name__ == "__main__":
    unittest.main()


def test_slicer_items_are_read_and_compared() -> None:
    def text(t, y):
        return {"class": "QQuickText", "text": t, "geometry": [118, y, 40, 12]}

    def tree(*texts):
        box = {"objectName": "slicerList_x", "class": "QQuickListView", "geometry": [100, 211, 225, 238],
               "children": [text(t, 215 + 20 * i) for i, t in enumerate(texts)]}
        return [{"objectName": "slicerBody_x", "children": [box]}]

    values = ["A", "B", "", "A"]
    assert hunt.check_slicer_items(tree("", "A", "B"), values) == (["", "A", "B"], [])
    assert hunt.check_slicer_items(tree("(Blank)", "A", "B"), values)[1] == []
    assert hunt.check_slicer_items(tree(), values)[1] == ["slicer lists no items, the column has 3"]
    assert hunt.check_slicer_items(tree("A", "B"), values)[1] == ["slicer misses ['']"]
    assert hunt.check_slicer_items(tree("", "A", "Z"), values)[1][0] == "slicer item 'Z' is no value of the column"
