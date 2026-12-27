"""Add the missing seed rows and new J-Dnn rows to OPEN_ITEMS.md and recount the top lines. No row is removed or reworded.

Usage: python3 tools/daily/open_items.py [--seed] [--report <report.json>]
--seed   add the seed and OI rows that are missing (UX7.1 round 2, read from the audits, queue logs, checklists)
--report only adds a J-Dnn row for a new FAIL; every existing row is kept
Always: recount rows by status and area from the table and rewrite the "By status:" and "By area:" lines, found by their text.
"""
import json
import re
import sys
from collections import Counter

PATH = "OPEN_ITEMS.md"
AUD = "docs/audits/"

ADD_ROWS = [
    ("CG-016", "chart-gaps", "`resize`: table_S13 and matrix_S13 still report clipped cells after a resize in the in-process check (UI check passes)", AUD + "ux5-chart-gaps.md; UX5 checklist", "OPEN"),
    ("DT-006", "data-transfer", "A repeated header is `Name`, `Name_1`, `Name_2` in Load and in Promoted Headers", AUD + "ux3-data-transfer-gaps.md", "FIXED 5ff125bf (measured: tests/pq_promote_headers_answers.json)"),
    ("DT-008", "data-transfer", "A column with no value is typed `any` on a new import (rules 2); rules-1 tables keep `text`", AUD + "ux3-data-transfer-gaps.md", "NEEDS-PBI-CHECK (UX4.1 fix is from docs, not measured: what type does Power BI give an all-empty column?)"),
    ("DT-019", "data-transfer", "Web source accepts HTTPS only (http for loopback only)", AUD + "ux3-data-transfer-gaps.md; UX4 checklist", "DECIDED-KEEP (on purpose)"),
]
# (area, what, source, status)
OI = [
    ("ui", "UX4.5: Arrange ribbon group and the hide bar on macOS are not built", "briefs/queue_run_ux4.log l.19", "OPEN"),
    ("ui", "UX4.5: the Sum button size, the Data view chevrons and the Rows group at 800 px width are not polished", "briefs/queue_run_ux4.log l.19", "OPEN"),
    ("chart", "UX4.6: the visual header shows only on a selected chart, not on hover", "briefs/queue_run_ux4.log l.21; UX4_USER_CHECKLIST.md", "OPEN"),
    ("chart", "UX4.6: Sort by another field is not offered; a table visual has no sort; the More menu does not mark the active sort and is not themed", "briefs/queue_run_ux4.log l.21", "OPEN"),
    ("chart", "UX4.6: Show as table is untested for map, scatter, gauge, KPI and multi-series line; Focus or table mode can return when you come back to the page; a sort click may be two undo steps (guess)", "briefs/queue_run_ux4.log l.21; UX4_USER_CHECKLIST.md", "OPEN"),
    ("chart", "UX4.7: conditional-format matrix scales colours per displayed column and a table cut at 50 rows takes min/max from those rows; Power BI probably scales over the whole field (unchecked)", "briefs/queue_run_ux4.log l.23", "NEEDS-PBI-CHECK (does Power BI scale a matrix colour over the whole field?)"),
    ("chart", "UX4.7: default font colour on the background gradient is low contrast (2.9-3.2:1); default positive bar colour equals the background maximum", "briefs/queue_run_ux4.log l.23; UX4_USER_CHECKLIST.md", "OPEN"),
    ("chart", "UX4.7: conditional formatting rules, field value, icons and Web URL are not built (D40 drives background colour only)", "briefs/queue_run_ux4.log l.23", "OPEN"),
    ("cleaning", "UX5.3: a formula whose type cannot be inferred (if/then with mixed branches) gives text; a saved decimal_number Custom Column on a whole column shows M unavailable", "briefs/queue_run_ux5.log l.9; UX6_USER_CHECKLIST.md", "OPEN"),
    ("chart-gaps", "UX5.6: gauge Target text may touch the card edge (NEW-UX5-2); area charts draw a marker on every point at 600 categories", "UX5_USER_CHECKLIST.md", "OPEN"),
    ("chart-gaps", "UX5: ribbon_S09 (a DAX measure on the ribbon) drew almost nothing; not re-checked after UX6", "UX5_USER_CHECKLIST.md", "OPEN (unverified after UX6)"),
    ("chart-gaps", "CG-002 store path: a large-table column chart draws the first value field only and does not say so (E11)", AUD + "ux5-chart-gaps.md CG-002; strategy review E11", "OPEN"),
    ("chart-gaps", "Large-table (store) path refuses scatter, map, drill and Small multiples with a message", "UX6_USER_CHECKLIST.md; UX6.2 / UX6.6 RESULT lines", "OPEN"),
    ("chart-gaps", "Pie, donut and treemap have no drill down", "briefs/queue_run_ux6.log l.13 (UX6.6)", "OPEN"),
    ("chart-gaps", "Trend line is not offered on bar or column charts", "briefs/queue_run_ux6.log l.15 (UX6.7)", "OPEN"),
    ("chart-gaps", "Combo chart has no separate secondary axis", "briefs/queue_run_ux6.log l.5 (UX6.2)", "OPEN"),
    ("chart-gaps", "Waterfall has no Breakdown well and treemap has no Legend well (grep \"Breakdown\" in analytics_studio: 0 hits)", "UX6 SHOULD list", "OPEN"),
    ("chart-gaps", "UX6.2: scatter small-multiples panel ticks overlap; NEW-UX6-6: the small-multiples legend shows only in the first panel (that plot sits 17 px lower)", "briefs/queue_run_ux6.log l.5; briefs/UX6_9_review.md", "OPEN"),
    ("chart", "NEW-UX6-1: a saved Small multiples visual opens as one unsplit chart (important)", "briefs/UX6_9_review.md", "OPEN"),
    ("chart", "NEW-UX6-2: value-axis ticks at 250, 750 and 1250 read 0.3K, 0.8K, 1.3K (medium)", "briefs/UX6_9_review.md", "OPEN"),
    ("chart", "NEW-UX6-3: a Between slicer with no range set draws only its left handle (low)", "briefs/UX6_9_review.md", "OPEN"),
    ("data-transfer", "NEW-UX6-4: the SQLite Navigator note says \"one table or view\"; after loading two tables the status says \"Loaded rv.sqlite · 2 rows\" (low)", "briefs/UX6_9_review.md", "OPEN"),
    ("data-transfer", "NEW-UX6-5: in the Expand dialog \"(Select All Columns)\" stays ticked while you untick a field and the ticked boxes are solid squares", "UX6_USER_CHECKLIST.md; HANDOFF UX6.9", "OPEN"),
    ("data-transfer", "UX6.3: cell preview pane has no test or PNG; sort/filter on a Record column and XML root attributes are not handled", "briefs/queue_run_ux6.log l.7", "OPEN"),
    ("data-transfer", "UX6.4: the refresh-keeps-data rule is only for a new import; an old saved project keeps its old refresh behaviour; the visual is not re-pointed to a renamed field (Power BI is said to do the same, from docs)", "UX6_USER_CHECKLIST.md; UX4_USER_CHECKLIST.md", "NEEDS-PBI-CHECK (does Power BI re-point a visual when a source header is renamed?)"),
    ("data-transfer", "UX6.4: five Thinker SHOULDs left open (the per-item list is in the UX6.4 review; not in the RESULT line)", "briefs/queue_run_ux6.log l.9", "OPEN"),
    ("chart", "UX6.5 slicer SHOULD items left open (the per-item list is in the UX6.5 review; not in the RESULT line)", "briefs/queue_run_ux6.log l.11", "OPEN"),
    ("chart", "UX6.6 drill: oversized unstyled tooltip (nit); 5 SHOULDs left open", "UX6_USER_CHECKLIST.md; briefs/queue_run_ux6.log l.13", "OPEN"),
    ("chart", "UX6.7 analytics lines: the dashed Average line over blue bars has weak contrast (nit); no light-theme PNG", "UX6_USER_CHECKLIST.md; briefs/queue_run_ux6.log l.15", "OPEN"),
    ("ui", "Known open of the UX1 checklist: some Power Query ribbon buttons share one glyph; the File tab has no icon; \"Get data\" wraps to two lines", "UX1_USER_CHECKLIST.md (items 4, 5)", "OPEN (not re-checked after UX4)"),
    ("dax", "E7: DAX tail, 70 known wrong values and 35,528 refused values (ledger 8 days old, no work since UX began)", "STRATEGY_REVIEW_2026-12-19.md E7", "OPEN"),
    ("process", "E8: the user's own app folder (not this repo) is on branch merge-loc1a, hundreds of commits behind GitHub; running the app from there runs old code (user's folder, not touched)", "STRATEGY_REVIEW_2026-12-19.md E8", "OPEN"),
    ("process", "E12: Linux was never run although it is in the product name", "STRATEGY_REVIEW_2026-12-19.md E12", "OPEN"),
    ("process", "Power BI answer check parked (VM not cleared): every NEEDS-PBI-CHECK row waits for it", "UX7 plan", "OPEN"),
    ("process", "Status page built but not published headless (UX5.2, UX6.3, UX6.4, UX6.6)", "briefs/queue_run_ux5.log, queue_run_ux6.log", "OPEN"),
    ("cleaning", "Fill Down on a CSV column with blank cells leaves the blanks (a CSV blank is the empty text in the model, an Excel blank is null and is filled); Power BI loads a CSV blank as null", "tools/daily/j_clean.py D26", "NEEDS-PBI-CHECK (does Fill Down fill a CSV blank cell in Power BI?)"),
    ("cleaning", "Replace Values with an empty 'Replace with' box: null or empty text? D14 passes either way because Remove Blank Rows drops both", "tools/daily/j_clean.py D14", "NEEDS-PBI-CHECK (what does an empty Replace With give in Power BI: null or empty text?)"),
    ("chart", "Reading chart values: only through the header menu Show as table (visualHeader_tableRows); the canvas itself exposes no bar values, labels or per-bar clicks (D37)", "tools/daily/ui.py chart_table", "OPEN (reading values; a bar click by offset and a hover now exist, D37, UX8.2)"),
]


def cells(line):
    """[id, area, ..., status] of a table row, or [] for any other line. An escaped pipe (\\|) does not split a cell."""
    if not line.startswith("| ") or line.startswith("| id "):
        return []
    found = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
    return found if len(found) >= 5 else []


def main():
    """Every line of the file stays as it is (only the two count lines are written again); new rows go after the last row."""
    args = sys.argv[1:]
    text = open(PATH).read().split("\n")
    head_end = next(i for i, l in enumerate(text) if l.startswith("| id "))
    rows = [r for r in map(cells, text[head_end:]) if r]
    added = []
    have = {r[0] for r in rows}
    if "--seed" in args:
        for a in ADD_ROWS:
            if a[0] not in have:
                added.append(list(a))
        for n, (area, what, src, st) in enumerate(OI, 1):
            if "OI-%03d" % n not in have:
                added.append(["OI-%03d" % n, area, what, src, st])
        have.update(r[0] for r in added)
    if "--report" in args:
        rep = json.load(open(args[args.index("--report") + 1]))
        rep = rep["rows"] if isinstance(rep, dict) else rep  # report.json: {"summary": {core_43, core_n}, "rows": [...]}; older runs: a bare list
        gap = next((r[0] for r in rows + added if "Reading chart values" in r[2]), "")
        for j in rep:
            if j["status"] != "FAIL" or "J-" + j["id"] in have:
                continue
            reason = " ".join((j["reason"] or "").split()).replace("|", "/")
            kind = next((k for k in ("driver gap", "missing feature", "app defect") if reason.startswith(k)), "check")
            later = ", ".join(j.get("not_reached") or []) or "none"
            what = "%s: step %s: %s (not reached: %s)" % (j["title"], j.get("failing_step"), reason[:400], later)
            see = ", see " + gap if gap and "canvas" in reason else ""
            added.append(["J-" + j["id"], "journey", what, "tools/daily_journeys.py report.json", "OPEN (%s%s)" % (kind, see)])
    st = Counter(r[-1].split(" ")[0] for r in rows + added)
    ar = Counter(r[1] for r in rows + added)
    counts = {"By status:": "By status: " + ", ".join("%s %d" % (k, st[k]) for k in sorted(st)) + " (total %d)." % len(rows + added),
              "By area:": "By area: " + ", ".join("%s %d" % (k, ar[k]) for k in sorted(ar)) + "."}
    for start, line in counts.items():
        text[next(i for i, l in enumerate(text[:head_end]) if l.startswith(start))] = line
    last = max((i for i, l in enumerate(text) if i > head_end and cells(l)), default=head_end + 1)
    text[last + 1:last + 1] = ["| " + " | ".join(r) + " |" for r in added]
    open(PATH, "w").write("\n".join(text))


if __name__ == "__main__":
    main()
