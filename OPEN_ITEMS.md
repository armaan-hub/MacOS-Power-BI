# OPEN_ITEMS

Core daily journeys (UX7.2, light): 35/43 (81.4 %) PASS (UX7.1: 33/43; D09 and D29 flow corrections, D34 stays NEEDS-PBI-CHECK). Run `tools/daily_journeys.py`; list in `DAILY_USE_JOURNEYS.md`.

By status: DECIDED-KEEP 3, FIXED 11, NEEDS-PBI-CHECK 12, OPEN 65 (total 91).
By area: chart 19, chart-gaps 17, cleaning 18, data-transfer 12, dax 2, journey 10, process 5, ui 8.

Status: OPEN / NEEDS-PBI-CHECK (with the question) / DECIDED-KEEP (with the decision) / FIXED <commit>. Rows UI-, CH-, DT-, CL-, CG- come from
docs/audits (every id whose last status line is not FIXED, re-checked against the UX6.9 last status lines in UX7.1 round 2); OI- rows are new (UX4/UX5/UX6 queue-log
RESULT lists, user checklists, UX6.9 review, strategy review E7/E8/E12); J- rows are the failing daily journeys (rebuilt from report.json by tools/daily/open_items.py).
Counts are recomputed from the table by that script. Where a SHOULD list is only named in a RESULT line, the row says so.

| id | area | what is missing (one line) | source | status |
|---|---|---|---|---|
| CG-001 | chart-gaps | `order` (text axis sorted by first value field); UX6.9 final: 104 `order` rows PASS, pie/donut S09/S13 PASS | docs/audits/ux5-chart-gaps.md | FIXED bcd21bd7 |
| CG-004 | chart-gaps | `axis_labels` + `percent_axis`; UX6.9 final: ribbon 11 PASS (tick wording is NEW-UX6-2 = OI row) | docs/audits/ux5-chart-gaps.md | FIXED b37a736d |
| CG-005 | chart-gaps | `blank_label`: 18 cases, S05 x every category type (area, area100, bar, bar100, column, column100, donut, funn | docs/audits/ux5-chart-gaps.md | DECIDED-KEEP (a blank CSV cell is the empty text in the model; locked BLANK1 tests) |
| CG-009 | chart-gaps | `grouping`: table groups its rows; UX6.9 final: 10 rows PASS | docs/audits/ux5-chart-gaps.md | FIXED 7dd9fd6f |
| CG-010 | chart-gaps | `values`: scatter and map one point per Details value; UX6.9 final: 12 rows PASS (store path refuses, see OI row) | docs/audits/ux5-chart-gaps.md | FIXED 860459a2 |
| CG-012 | chart-gaps | `values`: slicer_S03 still GAP: the default style of a date slicer is a list of 72 dates (Between style exists since UX6.5, S16 between_date PASS); audit status CHANGED | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-015 | chart-gaps | `data_labels`: pie_S01 draws 0 value labels (pie percent label only on slices of 6 % or more; (guess) a check limit); UX6.9 final OPEN | docs/audits/ux5-chart-gaps.md | OPEN |
| CH-008 | chart | Small multiples is missing only on the large-table (store) path since UX6.2; audit status CHANGED (UX6.8 `well_missing` 4, was 10) | docs/audits/ux1-chart-audit.md | OPEN |
| CH-012 | chart | Value-axis labels of stacked column and waterfall not re-checked after UX6; ribbon labels now drawn (CG-004); audit status CHANGED (held) | docs/audits/ux1-chart-audit.md | OPEN |
| CH-013 | chart | It renders as overlapping translucent areas (C1, C2, C3), not ranked ribbons. | docs/audits/ux1-chart-audit.md | OPEN |
| CH-018 | chart | Markers have a double-ring halo that looks heavy at 239 points. | docs/audits/ux1-chart-audit.md | OPEN |
| CH-019 | chart | The charts are identical in both palettes. They never take the dark palette. | docs/audits/ux1-chart-audit.md | DECIDED-KEEP (one light theme for charts, user decision) |
| CL-003 | cleaning | Merge Columns when the columns are selected in another order than they are displayed (sweep e2e4: select `Regi | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (Merge Columns order when columns are selected in another order than displayed) |
| CL-004 | cleaning | Trim, Clean, Lowercase, Uppercase, Capitalize Each Word, Reverse, Text Before / Between Delimiters on a **type | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (sweep rows q01-q12 unchecked: is the text command greyed out on a typed column in Power BI?) |
| CL-006 | cleaning | Group By with Sum of a typed column, formula bar (sweep g01: Changed Type to whole number, then Group By Regio | docs/audits/ux5-cleaning-gaps.md | FIXED c025d250 |
| CL-007 | cleaning | Transform > Date: Age, Date Only and the Duration group are still MISSING (Time group, Year, Month, Quarter, Day, Start/End of Month PASS); audit status CHANGED | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-009 | cleaning | Transform > Statistics, Standard, Scientific, Trigonometry, Information (5 MISSING groups; Rounding PASS) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-010 | cleaning | Change Type to Fixed decimal number, Percentage, Date/Time/Timezone, Duration, Binary (15 DISABLED rows: ribbo | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-012 | cleaning | Header filter menu Date Filters: In the Next, In the Previous, Year, Quarter, Month, Week, Day (7 DISABLED row | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-013 | cleaning | Right-click Add Column From Examples, Transform > Length / JSON / XML, Drill Down, Add as New Query (6 DISABLE | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-014 | cleaning | Invoke Custom Function, Reverse Rows (2 MISSING rows) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-015 | cleaning | Right-click Move > Left, Move > To Beginning; header filter Clear Sort, Clear Filter (4 DISABLED rows; not re-checked where the item applies; if enabled there, not a gap) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-016 | cleaning | Data view: a null cell shows the same in small-table and large-table grid; UX6.9 final: e2e4 and e2e8 `ui_data_view` PASS | docs/audits/ux5-cleaning-gaps.md | FIXED b64a2a83 |
| CL-018 | cleaning | Split Column by Positions, applied step name (sweep p04 PASS against the guess) | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (Power BI step name of Split Column by Positions; the app now says `Split Column by Position` (4dfed6ee) which is a guess) |
| CL-019 | cleaning | Combine Files (Home ribbon, disabled for every source type; sweep inventory DISABLED row) | docs/audits/ux5-cleaning-gaps.md | FIXED 7233fcb2 |
| CL-020 | cleaning | Formula bar of a step after Changed Type (sweep u13: Count Rows after Changed Type; Group By g01 is CL-006) | docs/audits/ux5-cleaning-gaps.md | FIXED c025d250 |
| CL-022 | cleaning | Data view with 16 columns (e2e6 PNG): 4 columns (Index, Label, Name - Copy, Zone) sit off-screen at the window | docs/audits/ux5-cleaning-gaps.md | OPEN |
| DT-009 | data-transfer | c07 Excel text cells holding ISO dates (`"2024-01-03"` typed as text in the sheet) | docs/audits/ux3-data-transfer-gaps.md | NEEDS-PBI-CHECK (do Excel text cells holding ISO dates become Date in Power BI?) |
| DT-010 | data-transfer | c02 `12,50` with a decimal comma | docs/audits/ux3-data-transfer-gaps.md | NEEDS-PBI-CHECK (does `12,50` stay text in From Text/CSV with a decimal comma?) |
| UI-021 | ui | Low-contrast label "This editor evaluates the supported loca..." (audit status CHANGED, not FIXED; UX6.8 sweep low_contrast 0; check by eye) | docs/audits/ux1-ui-audit.md | OPEN |
| UI-023 | ui | Filters pane still stacks four combos (UX4 checklist known open); audit status CHANGED | docs/audits/ux1-ui-audit.md | OPEN |
| UI-024 | ui | Menu bar text a little larger than the 11 px body text; UX6.9 review: one File only, no change in UX6; audit status CHANGED (unchanged) | docs/audits/ux1-ui-audit.md | OPEN |
| UI-026 | ui | OneLake, Dataverse, Sensitivity, New visual calculation stay greyed; the reason is only a tooltip; audit status CHANGED | docs/audits/ux1-ui-audit.md | OPEN |
| UI-028 | ui | The three Model buttons are outlined, unlike the ribbon; audit status CHANGED | docs/audits/ux1-ui-audit.md | OPEN |
| CG-016 | chart-gaps | `resize`: table_S13 and matrix_S13 still report clipped cells after a resize in the in-process check (UI check passes) | docs/audits/ux5-chart-gaps.md; UX5 checklist | OPEN |
| DT-006 | data-transfer | A repeated header is `Name`, `Name_1`, `Name_2` in Load and in Promoted Headers | docs/audits/ux3-data-transfer-gaps.md | FIXED 5ff125bf (measured: tests/pq_promote_headers_answers.json) |
| DT-008 | data-transfer | A column with no value is typed `any` on a new import (rules 2); rules-1 tables keep `text` | docs/audits/ux3-data-transfer-gaps.md | NEEDS-PBI-CHECK (UX4.1 fix is from docs, not measured: what type does Power BI give an all-empty column?) |
| DT-019 | data-transfer | Web source accepts HTTPS only (http for loopback only) | docs/audits/ux3-data-transfer-gaps.md; UX4 checklist | DECIDED-KEEP (on purpose) |
| OI-001 | ui | UX4.5: Arrange ribbon group and the hide bar on macOS are not built | briefs/queue_run_ux4.log l.19 | OPEN |
| OI-002 | ui | UX4.5: the Sum button size, the Data view chevrons and the Rows group at 800 px width are not polished | briefs/queue_run_ux4.log l.19 | OPEN |
| OI-003 | chart | UX4.6: the visual header shows only on a selected chart, not on hover | briefs/queue_run_ux4.log l.21; UX4_USER_CHECKLIST.md | OPEN |
| OI-004 | chart | UX4.6: Sort by another field is not offered; a table visual has no sort; the More menu does not mark the active sort and is not themed | briefs/queue_run_ux4.log l.21 | OPEN |
| OI-005 | chart | UX4.6: Show as table is untested for map, scatter, gauge, KPI and multi-series line; Focus or table mode can return when you come back to the page; a sort click may be two undo steps (guess) | briefs/queue_run_ux4.log l.21; UX4_USER_CHECKLIST.md | OPEN |
| OI-006 | chart | UX4.7: conditional-format matrix scales colours per displayed column and a table cut at 50 rows takes min/max from those rows; Power BI probably scales over the whole field (unchecked) | briefs/queue_run_ux4.log l.23 | NEEDS-PBI-CHECK (does Power BI scale a matrix colour over the whole field?) |
| OI-007 | chart | UX4.7: default font colour on the background gradient is low contrast (2.9-3.2:1); default positive bar colour equals the background maximum | briefs/queue_run_ux4.log l.23; UX4_USER_CHECKLIST.md | OPEN |
| OI-008 | chart | UX4.7: conditional formatting rules, field value, icons and Web URL are not built (D40 drives background colour only) | briefs/queue_run_ux4.log l.23 | OPEN |
| OI-009 | cleaning | UX5.3: a formula whose type cannot be inferred (if/then with mixed branches) gives text; a saved decimal_number Custom Column on a whole column shows M unavailable | briefs/queue_run_ux5.log l.9; UX6_USER_CHECKLIST.md | OPEN |
| OI-010 | chart-gaps | UX5.6: gauge Target text may touch the card edge (NEW-UX5-2); area charts draw a marker on every point at 600 categories | UX5_USER_CHECKLIST.md | OPEN |
| OI-011 | chart-gaps | UX5: ribbon_S09 (a DAX measure on the ribbon) drew almost nothing; not re-checked after UX6 | UX5_USER_CHECKLIST.md | OPEN (unverified after UX6) |
| OI-012 | chart-gaps | CG-002 store path: a large-table chart with two value fields draws the first field only; since UX7.2 (9753adc3) the card says "Only the first value field is shown for a large table."; drawing every field from the store is still open (the store route answers one measure per call) | docs/audits/ux5-chart-gaps.md CG-002; strategy review E11 | OPEN |
| OI-013 | chart-gaps | Large-table (store) path refuses scatter, map, drill and Small multiples with a message | UX6_USER_CHECKLIST.md; UX6.2 / UX6.6 RESULT lines | OPEN |
| OI-014 | chart-gaps | Pie, donut and treemap have no drill down | briefs/queue_run_ux6.log l.13 (UX6.6) | OPEN |
| OI-015 | chart-gaps | Trend line is not offered on bar or column charts | briefs/queue_run_ux6.log l.15 (UX6.7) | OPEN |
| OI-016 | chart-gaps | Combo chart has no separate secondary axis | briefs/queue_run_ux6.log l.5 (UX6.2) | OPEN |
| OI-017 | chart-gaps | Waterfall has no Breakdown well and treemap has no Legend well (grep "Breakdown" in analytics_studio: 0 hits) | UX6 SHOULD list | OPEN |
| OI-018 | chart-gaps | UX6.2: scatter small-multiples panel ticks overlap; NEW-UX6-6: the small-multiples legend shows only in the first panel (that plot sits 17 px lower) | briefs/queue_run_ux6.log l.5; briefs/UX6_9_review.md | OPEN |
| OI-019 | chart | NEW-UX6-1: a saved Small multiples visual opens as one unsplit chart (important) | briefs/UX6_9_review.md | OPEN |
| OI-020 | chart | NEW-UX6-2: value-axis ticks at 250, 750 and 1250 read 0.3K, 0.8K, 1.3K (medium) | briefs/UX6_9_review.md | OPEN |
| OI-021 | chart | NEW-UX6-3: a Between slicer with no range set draws only its left handle (low) | briefs/UX6_9_review.md | OPEN |
| OI-022 | data-transfer | NEW-UX6-4: the SQLite Navigator note says "one table or view"; after loading two tables the status says "Loaded rv.sqlite · 2 rows" (low) | briefs/UX6_9_review.md | OPEN |
| OI-023 | data-transfer | NEW-UX6-5: in the Expand dialog "(Select All Columns)" stays ticked while you untick a field (the ticked boxes show a tick since UX7.2 9e8cf6a7) | UX6_USER_CHECKLIST.md; HANDOFF UX6.9 | OPEN |
| OI-024 | data-transfer | UX6.3: cell preview pane has no test or PNG; sort/filter on a Record column and XML root attributes are not handled | briefs/queue_run_ux6.log l.7 | OPEN |
| OI-025 | data-transfer | UX6.4: the refresh-keeps-data rule is only for a new import; an old saved project keeps its old refresh behaviour; the visual is not re-pointed to a renamed field (Power BI is said to do the same, from docs) | UX6_USER_CHECKLIST.md; UX4_USER_CHECKLIST.md | NEEDS-PBI-CHECK (does Power BI re-point a visual when a source header is renamed?) |
| OI-026 | data-transfer | UX6.4: five Thinker SHOULDs left open (the per-item list is in the UX6.4 review; not in the RESULT line) | briefs/queue_run_ux6.log l.9 | OPEN |
| OI-027 | chart | UX6.5 slicer SHOULD items left open (the per-item list is in the UX6.5 review; not in the RESULT line); UX7.2 3cdd0a8e fixed the clipped combo text and the Select all / Search toggles; the rest of the list is still open | briefs/queue_run_ux6.log l.11 | OPEN |
| OI-028 | chart | UX6.6 drill: oversized unstyled tooltip (nit); 5 SHOULDs left open; UX7.2 cd705d9c fixed drill up to the top and the click on a drilled label; Expand all glyph contrast fixed 7acd731f | UX6_USER_CHECKLIST.md; briefs/queue_run_ux6.log l.13 | OPEN |
| OI-029 | chart | UX6.7 analytics lines: the dashed Average line over blue bars has weak contrast (nit); no light-theme PNG | UX6_USER_CHECKLIST.md; briefs/queue_run_ux6.log l.15 | OPEN |
| OI-030 | ui | Known open of the UX1 checklist: some Power Query ribbon buttons share one glyph; the File tab has no icon; "Get data" wraps to two lines | UX1_USER_CHECKLIST.md (items 4, 5) | OPEN (not re-checked after UX4) |
| OI-031 | dax | E7: DAX tail, 70 known wrong values and 35,528 refused values (ledger 8 days old, no work since UX began) | STRATEGY_REVIEW_2026-12-19.md E7 | OPEN |
| OI-032 | process | E8: the user's own app folder (not this repo) is on branch merge-loc1a, hundreds of commits behind GitHub; running the app from there runs old code (user's folder, not touched) | STRATEGY_REVIEW_2026-12-19.md E8 | OPEN |
| OI-033 | process | E12: Linux was never run although it is in the product name | STRATEGY_REVIEW_2026-12-19.md E12 | OPEN |
| OI-034 | process | Power BI answer check parked (VM not cleared): every NEEDS-PBI-CHECK row waits for it | UX7 plan | OPEN |
| OI-035 | process | Status page built but not published headless (UX5.2, UX6.3, UX6.4, UX6.6) | briefs/queue_run_ux5.log, queue_run_ux6.log | OPEN |
| OI-036 | cleaning | Fill Down on a CSV column with blank cells leaves the blanks (a CSV blank is the empty text in the model, an Excel blank is null and is filled); Power BI loads a CSV blank as null | tools/daily/j_clean.py D26 | NEEDS-PBI-CHECK (does Fill Down fill a CSV blank cell in Power BI?) |
| OI-037 | cleaning | Replace Values with an empty 'Replace with' box: null or empty text? D14 passes either way because Remove Blank Rows drops both | tools/daily/j_clean.py D14 | NEEDS-PBI-CHECK (what does an empty Replace With give in Power BI: null or empty text?) |
| OI-038 | chart | Reading chart values: only through the header menu Show as table (visualHeader_tableRows); the canvas itself exposes no bar values, labels or per-bar clicks (D37) | tools/daily/ui.py chart_table | OPEN (driver gap: no per-bar objects or point click) |
| OI-039 | data-transfer | UX7.2 Thinker SHOULD: the Navigator Kind column is clipped ("Kind" shows "Kinc", "Defi", "Shee") because the Name column now sizes to its longest name; cap the Name width or elide long names | briefs/UX7_2_review2.log | OPEN |
| OI-040 | chart | UX7.2 Thinker SHOULD: in the slicer Format pane the Gridlines switch knob overhangs its track | briefs/UX7_2_review.log | OPEN |
| OI-041 | process | Hard-coded /Users/armaan paths remain in tests/test_ux6_charts.py, tests/test_ux6_drill_ui.py and tests/test_ux6_leftovers.py (UX7.2 fixed three other test files) | briefs/UX7_2_fix_r1.log | OPEN |
| OI-042 | data-transfer | A measure's number format can only be set after Edit DAX opens the saved measure in the formula bar; no way to set it straight from the Data fields list | briefs/UX7_2_fix_r1.log | OPEN |
| OI-043 | dax | Percentage number format: the app shows 25.00% (2 decimals); the Power BI default is not measured; the journey D29 accepts any decimals | briefs/UX7_2_review.log | NEEDS-PBI-CHECK (what does Power BI show for a measure set to Percentage with no decimals chosen?) |
| J-D06 | journey | Nested JSON: expand the Record column: driver gap: the Expand dialog opens only from the right-click menu of the column header; a right click on the header (class=_PowerQueryProfileHeader) shows no menu to the driver, and the header filter menu has no Expand entry | tools/daily_journeys.py report.json | OPEN (driver gap) |
| J-D09 | journey | Column renamed on disk: Refresh shows the error, last good data stays: not an app defect: the refresh error is a modal message box (OK closes it); the journey now clicks OK, then Data view opens at one click (journey flow corrected, UX7.2 Thinker signed off) | tools/daily_journeys.py report.json | FIXED 84eca9cb |
| J-D15 | journey | Split Column by Delimiter (comma): two columns: driver gap: typing a delimiter into the Split Column dialog's editable combo does not reach the field (UX1.5 follow-up, see tools/journeys/j03) | tools/daily_journeys.py report.json | OPEN (driver gap) |
| J-D23 | journey | Unpivot Other Columns on a month-per-column table: driver gap: the Unpivot Columns split button's dropdown (Unpivot Other Columns) cannot be opened: the driver click has no offset to hit the arrow half and the Down key opens no menu | tools/daily_journeys.py report.json | OPEN (driver gap) |
| J-D27 | journey | Relationship Orders -> Customers, column chart Segment x Sum Amount: app defect: a chart cannot combine a field of customers with a field of orders over the saved relationship; the status line says: 'This visual is bound to another table. Select a related-tabl' | tools/daily_journeys.py report.json | OPEN (app defect) |
| J-D29 | journey | Measure with DIVIDE formatted as a percentage: card text xx.x%: the format belongs to a saved measure (Edit DAX, then the Format box); the greyed reason now says so; journey flow corrected; card shows 25.00% (the 2-decimal default is OI-043) | tools/daily_journeys.py report.json | FIXED 84eca9cb |
| J-D34 | journey | Table visual Region, Product, Sum Amount: grouped rows and total: the table has no Total row; a Total row was coded in UX7.2 and taken out again (88b11054) because its rule (sums of plain number columns, on by default) is from docs, not measured; it also drew a conditional-format colour on the Total cell (D40) | tools/daily_journeys.py report.json | NEEDS-PBI-CHECK (does the Power BI Table visual show a Total row summing plain number columns by default, and is there a Totals toggle in its Format pane?) |
| J-D35 | journey | Matrix Rows Region, Columns Year, Values Sum: cells and totals: app defect: the matrix shows no Total row or Total column (row labels ['Region A', 'Region B', 'Region C', 'Region D'], 7 columns for 6 products) and the Format pane has no Totals toggle (format names ['formatCard_Cell', 'formatProp_cf_field']); Year in the Columns well was not tested | tools/daily_journeys.py report.json | OPEN (app defect) |
| J-D37 | journey | Click a bar: the table visual is filtered to that Region: driver gap: the driver clicks the centre of a locator and the chart is one canvas item with no per-bar objects, so a single bar cannot be clicked (no point/offset click) | tools/daily_journeys.py report.json | OPEN (driver gap, see OI-038) |
| J-D38 | journey | Filters pane visual-level filter Amount > 100: chart total: app defect: the value 100 typed into the Filters pane value box for the number field Amount is applied as text ('Filtered Column chart · orders · Amount > 100 (Text)') and removes every row (the chart shows 'No data is available yet'); picking the value from the list was not tried | tools/daily_journeys.py report.json | OPEN (app defect) |
