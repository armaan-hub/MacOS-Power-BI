"""Rewrite the seed rows and the OI rows of OPEN_ITEMS.md, rebuild the J-Dnn rows from a report.json, recount the top lines.

Usage: python3 tools/daily/open_items.py [--seed] [--report <report.json>]
--seed   apply the status fixes and the OI rows (UX7.1 round 2, read from the audits, queue logs, checklists)
--report replace every J- row by one row per FAIL in the report and write the percent line
--report only adds a J-Dnn row for a new FAIL; every existing row is kept
Always: recount rows by status and area from the table and rewrite the "By status:" and "By area:" lines, found by their text.
"""
import json
import sys
from collections import Counter

PATH = "OPEN_ITEMS.md"
AUD = "docs/audits/"

STATUS_FIX = {
    "CG-001": ("FIXED bcd21bd7", "`order` (text axis sorted by first value field); UX6.9 final: 104 `order` rows PASS, pie/donut S09/S13 PASS"),
    "CG-004": ("FIXED b37a736d", "`axis_labels` + `percent_axis`; UX6.9 final: ribbon 11 PASS (tick wording is NEW-UX6-2 = OI row)"),
    "CG-009": ("FIXED 7dd9fd6f", "`grouping`: table groups its rows; UX6.9 final: 10 rows PASS"),
    "CG-010": ("FIXED 860459a2", "`values`: scatter and map one point per Details value; UX6.9 final: 12 rows PASS (store path refuses, see OI row)"),
    "CG-012": ("OPEN", "`values`: slicer_S03 still GAP: the default style of a date slicer is a list of 72 dates (Between style exists since UX6.5, S16 between_date PASS); audit status CHANGED"),
    "CG-015": ("OPEN", "`data_labels`: pie_S01 draws 0 value labels (pie percent label only on slices of 6 % or more; (guess) a check limit); UX6.9 final OPEN"),
    "CH-008": ("OPEN", "Small multiples is missing only on the large-table (store) path since UX6.2; audit status CHANGED (UX6.8 `well_missing` 4, was 10)"),
    "CH-012": ("OPEN", "Value-axis labels of stacked column and waterfall not re-checked after UX6; ribbon labels now drawn (CG-004); audit status CHANGED (held)"),
    "CL-007": ("OPEN", "Transform > Date: Age, Date Only and the Duration group are still MISSING (Time group, Year, Month, Quarter, Day, Start/End of Month PASS); audit status CHANGED"),
    "CL-009": ("OPEN", "Transform > Statistics, Standard, Scientific, Trigonometry, Information (5 MISSING groups; Rounding PASS)"),
    "CL-015": ("OPEN", "Right-click Move > Left, Move > To Beginning; header filter Clear Sort, Clear Filter (4 DISABLED rows; not re-checked where the item applies; if enabled there, not a gap)"),
    "CL-016": ("FIXED b64a2a83", "Data view: a null cell shows the same in small-table and large-table grid; UX6.9 final: e2e4 and e2e8 `ui_data_view` PASS"),
    "CL-018": ("NEEDS-PBI-CHECK (Power BI step name of Split Column by Positions; the app now says `Split Column by Position` (4dfed6ee) which is a guess)", "Split Column by Positions, applied step name (sweep p04 PASS against the guess)"),
    "UI-021": ("OPEN", "Low-contrast label \"This editor evaluates the supported loca...\" (audit status CHANGED, not FIXED; UX6.8 sweep low_contrast 0; check by eye)"),
    "UI-023": ("OPEN", "Filters pane still stacks four combos (UX4 checklist known open); audit status CHANGED"),
    "UI-024": ("OPEN", "Menu bar text a little larger than the 11 px body text; UX6.9 review: one File only, no change in UX6; audit status CHANGED (unchanged)"),
    "UI-026": ("OPEN", "OneLake, Dataverse, Sensitivity, New visual calculation stay greyed; the reason is only a tooltip; audit status CHANGED"),
    "UI-028": ("OPEN", "The three Model buttons are outlined, unlike the ribbon; audit status CHANGED"),
}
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


def parse(lines):
    rows = []
    for l in lines:
        if l.startswith("| ") and not l.startswith("| id ") and not l.startswith("|---"):
            p = [c.strip() for c in l.strip().strip("|").split(" | ")]
            if len(p) >= 5:
                rows.append(p[:5])
    return rows


def main():
    args = sys.argv[1:]
    text = open(PATH).read().split("\n")
    head_end = next(i for i, l in enumerate(text) if l.startswith("| id "))
    rows = parse(text)
    if "--seed" in args:
        out = []
        for r in rows:
            if r[0] in STATUS_FIX:
                r[4], r[2] = STATUS_FIX[r[0]]
            if r[0].startswith("OI-") or r[0].startswith("J-"):
                continue
            out.append(r)
        have = {r[0] for r in out}
        for a in ADD_ROWS:
            if a[0] not in have:
                out.append(list(a))
        n = 1
        for area, what, src, st in OI:
            out.append(["OI-%03d" % n, area, what, src, st])
            n += 1
        rows = out
    if "--report" in args:
        rep = json.load(open(args[args.index("--report") + 1]))
        rep = rep["rows"] if isinstance(rep, dict) else rep  # report.json: {"summary": {core_43, core_n}, "rows": [...]}; older runs: a bare list
        have = {r[0] for r in rows}
        gap = next((r[0] for r in rows if "Reading chart values" in r[2]), "")
        for j in rep:
            if j["status"] != "FAIL" or "J-" + j["id"] in have:
                continue
            reason = " ".join((j["reason"] or "").split()).replace("|", "/")
            kind = next((k for k in ("driver gap", "missing feature", "app defect") if reason.startswith(k)), "check")
            later = ", ".join(j.get("not_reached") or []) or "none"
            what = "%s: step %s: %s (not reached: %s)" % (j["title"], j.get("failing_step"), reason[:400], later)
            see = ", see " + gap if gap and "canvas" in reason else ""
            rows.append(["J-" + j["id"], "journey", what, "tools/daily_journeys.py report.json", "OPEN (%s%s)" % (kind, see)])
    st = Counter(r[4].split(" ")[0] for r in rows)
    ar = Counter(r[1] for r in rows)
    counts = {"By status:": "By status: " + ", ".join("%s %d" % (k, st[k]) for k in sorted(st)) + " (total %d)." % len(rows),
              "By area:": "By area: " + ", ".join("%s %d" % (k, ar[k]) for k in sorted(ar)) + "."}
    for start, line in counts.items():
        text[next(i for i, l in enumerate(text[:head_end]) if l.startswith(start))] = line
    body = ["| id | area | what is missing (one line) | source | status |", "|---|---|---|---|---|"]
    body += ["| " + " | ".join(r) + " |" for r in rows]
    open(PATH, "w").write("\n".join(text[:head_end] + body) + "\n")


main()
