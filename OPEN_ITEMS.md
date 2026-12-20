# OPEN_ITEMS

Core daily journeys (UX7.1 first run, light): 12/43 (27.9 %) PASS. Run `tools/daily_journeys.py`; list in `DAILY_USE_JOURNEYS.md`.

By status: DECIDED-KEEP 2, FIXED 3, NEEDS-PBI-CHECK 5, OPEN 71.
By area: chart 8, chart-gaps 12, cleaning 15, data-transfer 3, dax 1, journey 31, process 3, ui 8.

Status: OPEN / NEEDS-PBI-CHECK (with the question) / DECIDED-KEEP (with the decision) / FIXED <commit>. Rows UI-, CH-, DT-, CL-, CG- come from
docs/audits (every id whose last status cell is not FIXED, read in UX7.1); OI- rows are new (UX6 SHOULD lists, UX6.9 review, strategy review);
J- rows are the failing daily journeys. Items marked "not read in UX7.1" still need their per-item list written out.

| id | area | what is missing (one line) | source | status |
|---|---|---|---|---|
| CG-001 | chart-gaps | `order`: column x S01 S02 S04 S05 S07 S08 S09 S10 (8), stackedBar, stackedColumn, bar100, column100 x S01 S02  | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-004 | chart-gaps | `axis_labels` + `percent_axis`: stackedArea x S01 S02 S03 S05 S06 S07 S09 S10 S13 (28 rows incl. S13), area100 | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-005 | chart-gaps | `blank_label`: 18 cases, S05 x every category type (area, area100, bar, bar100, column, column100, donut, funn | docs/audits/ux5-chart-gaps.md | DECIDED-KEEP (a blank CSV cell is the empty text in the model; locked BLANK1 tests) |
| CG-009 | chart-gaps | `grouping`: table x S01 S04 S05 S08 S10 S13 (6) | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-010 | chart-gaps | `values`: scatter x S02 S04 S05 S13 (5), map latlong x S01 S05 | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-012 | chart-gaps | `values`: slicer x S03 | docs/audits/ux5-chart-gaps.md | OPEN |
| CG-015 | chart-gaps | `data_labels`: pie_S01 (1) | docs/audits/ux5-chart-gaps.md | OPEN |
| CH-008 | chart | Small multiples (F) is refused by every type, the Size well by scatter, the Legend well by line and clustered  | docs/audits/ux1-chart-audit.md | OPEN |
| CH-012 | chart | Axis labels are missing on the value axis of the stacked column, the waterfall and the ribbon in the shots (gr | docs/audits/ux1-chart-audit.md | OPEN |
| CH-013 | chart | It renders as overlapping translucent areas (C1, C2, C3), not ranked ribbons. | docs/audits/ux1-chart-audit.md | OPEN |
| CH-018 | chart | Markers have a double-ring halo that looks heavy at 239 points. | docs/audits/ux1-chart-audit.md | OPEN |
| CH-019 | chart | The charts are identical in both palettes. They never take the dark palette. | docs/audits/ux1-chart-audit.md | DECIDED-KEEP (one light theme for charts, user decision) |
| CL-003 | cleaning | Merge Columns when the columns are selected in another order than they are displayed (sweep e2e4: select `Regi | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (Merge Columns order when columns are selected in another order than displayed) |
| CL-004 | cleaning | Trim, Clean, Lowercase, Uppercase, Capitalize Each Word, Reverse, Text Before / Between Delimiters on a **type | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (sweep rows q01-q12 unchecked: is the text command greyed out on a typed column in Power BI?) |
| CL-006 | cleaning | Group By with Sum of a typed column, formula bar (sweep g01: Changed Type to whole number, then Group By Regio | docs/audits/ux5-cleaning-gaps.md | FIXED c025d250 |
| CL-007 | cleaning | Transform > Date (Age, Date Only, Year, Month, Quarter, Week, Day, Day of Week, Start / End of ...), Time (Hou | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-009 | cleaning | Transform > Statistics, Standard, Scientific, Trigonometry, Rounding, Information (6 MISSING rows) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-010 | cleaning | Change Type to Fixed decimal number, Percentage, Date/Time/Timezone, Duration, Binary (15 DISABLED rows: ribbo | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-012 | cleaning | Header filter menu Date Filters: In the Next, In the Previous, Year, Quarter, Month, Week, Day (7 DISABLED row | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-013 | cleaning | Right-click Add Column From Examples, Transform > Length / JSON / XML, Drill Down, Add as New Query (6 DISABLE | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-014 | cleaning | Invoke Custom Function, Reverse Rows (2 MISSING rows) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-015 | cleaning | Right-click Move > Left, Move > To Beginning; header filter Clear Sort, Clear Filter (4 DISABLED rows) | docs/audits/ux5-cleaning-gaps.md | OPEN |
| CL-016 | cleaning | Data view: a null cell | docs/audits/ux5-cleaning-gaps.md | OPEN (decision open in plan 13.371 item 3) |
| CL-018 | cleaning | Split Column by Positions, applied step name (sweep p04) | docs/audits/ux5-cleaning-gaps.md | NEEDS-PBI-CHECK (the applied step name of Split Column by Positions is a guess) |
| CL-019 | cleaning | Combine Files (Home ribbon, disabled for every source type; sweep inventory DISABLED row) | docs/audits/ux5-cleaning-gaps.md | FIXED 7233fcb2 |
| CL-020 | cleaning | Formula bar of a step after Changed Type (sweep u13: Count Rows after Changed Type; Group By g01 is CL-006) | docs/audits/ux5-cleaning-gaps.md | FIXED (UX6.1; commit not read here) |
| CL-022 | cleaning | Data view with 16 columns (e2e6 PNG): 4 columns (Index, Label, Name - Copy, Zone) sit off-screen at the window | docs/audits/ux5-cleaning-gaps.md | OPEN |
| DT-009 | data-transfer | c07 Excel text cells holding ISO dates (`"2024-01-03"` typed as text in the sheet) | docs/audits/ux3-data-transfer-gaps.md | NEEDS-PBI-CHECK (do Excel text cells holding ISO dates become Date in Power BI?) |
| DT-010 | data-transfer | c02 `12,50` with a decimal comma | docs/audits/ux3-data-transfer-gaps.md | NEEDS-PBI-CHECK (does `12,50` stay text in From Text/CSV with a decimal comma?) |
| UI-021 | ui | The 1.06:1 label "This editor evaluates the supported loca…" is the worst low-contrast item in both palettes,  | docs/audits/ux1-ui-audit.md | OPEN |
| UI-023 | ui | The page-filter panel has duplicate combos ("Entered dat…" is truncated), up/down chevron icons on combos, and | docs/audits/ux1-ui-audit.md | OPEN |
| UI-024 | ui | Two "File"s: the menu bar File and the ribbon File tab. The Visualizations header is larger than the Filters a | docs/audits/ux1-ui-audit.md | OPEN |
| UI-026 | ui | Permanent placeholder buttons (`ribbonCommand_disabled.oneLake`, `.dataverse`, `.visualCalculation`, `.sensiti | docs/audits/ux1-ui-audit.md | OPEN |
| UI-028 | ui | Oversized buttons in a different style from the rest ("Open Data view", "Table list", "New DAX measure", disab | docs/audits/ux1-ui-audit.md | OPEN |
| OI-001 | chart-gaps | CG-002 store path: a large-table (store) column chart draws the first value field only and does not say so (E11) | docs/audits/ux5-chart-gaps.md CG-002; strategy review E11 | OPEN |
| OI-002 | chart-gaps | Pie, donut and treemap have no drill down | UX6.6 SHOULD list (analytics_studio/drill.py) | OPEN |
| OI-003 | chart-gaps | Trend line is not offered on bar or column charts | UX6.7 SHOULD list (analytics_studio/analytics_lines.py) | OPEN |
| OI-004 | chart-gaps | Combo chart has no separate secondary axis | UX6 SHOULD list | OPEN |
| OI-005 | chart-gaps | Waterfall has no Breakdown well and treemap has no Legend well (grep "Breakdown" in analytics_studio: 0 hits, checked UX7.1) | UX6 SHOULD list | OPEN |
| OI-006 | chart | NEW-UX6-1: a saved Small multiples visual opens as one unsplit chart (important) | briefs/UX6_9_review.md | OPEN |
| OI-007 | chart | NEW-UX6-2: value-axis ticks at 250, 750 and 1250 read 0.3K, 0.8K, 1.3K (medium) | briefs/UX6_9_review.md | OPEN |
| OI-008 | chart | NEW-UX6-3: a Between slicer with no range set draws only its left handle (low) | briefs/UX6_9_review.md | OPEN |
| OI-009 | data-transfer | NEW-UX6-4: the SQLite Navigator note says "one table or view"; after loading two tables the status says "Loaded rv.sqlite · 2 rows" (low) | briefs/UX6_9_review.md | OPEN |
| OI-010 | ui | UX4.5 / UX4.6 / UX4.7 partials (formatting and conditional-format items): the per-item list was not read in UX7.1; re-list from the UX4 queue run | briefs/queue_run_ux4*.log (not read) | OPEN |
| OI-011 | ui | UX6.2 - UX6.7 SHOULD lists (small multiples store path, slicer styles, drill, analytics lines): not re-read in UX7.1; re-list from briefs/queue_run_ux6.log RESULT lines | briefs/queue_run_ux6.log (not read) | OPEN |
| OI-012 | ui | Known open lines of the UX4/UX5/UX6 user checklists (icons shared by several buttons, File tab has no icon, "Get data" wraps): not re-read in UX7.1 | UX4/5/6_USER_CHECKLIST.md | OPEN |
| OI-013 | dax | E7: DAX tail, 70 known wrong values and 35,528 refused values | strategy review E7 (docs/plans/2026-12-12-audit-issues-and-plan.md) | OPEN |
| OI-014 | process | E8: the old /Users/armaan/Power BI tool working tree (user's folder, not touched) | strategy review E8 | OPEN |
| OI-015 | process | E12: Linux run of the app and the gate | strategy review E12 | OPEN |
| OI-016 | process | Power BI answer check parked (VM not cleared): every NEEDS-PBI-CHECK row waits for it | UX7 plan | OPEN |
| J-D06 | journey | Nested JSON: expand the Record column: driver gap: expand column button of the Record column has no objectName in the preview header | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D09 | journey | Column renamed on disk: Refresh shows the error, last good data stays: the Data view cannot be opened after the failed refresh (two clicks on the Data button) | tools/daily_journeys.py run | OPEN (app answer or check) |
| J-D10 | journey | Remove Top Rows 2 + Use First Row as Headers (title block CSV): not driven in UX7.1: the Remove Top Rows dialog (Home > Remove Rows submenu) was not probed for objectNames | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D11 | journey | Remove Columns + Rename a column: step names, headers: not driven in UX7.1: the Rename dialog's objectNames were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D14 | journey | Replace Values N/A -> null, then Remove Blank Rows: not driven in UX7.1: Replace Values with null and Remove Blank Rows: the null entry and the Remove Rows submenu were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D15 | journey | Split Column by Delimiter (comma): two columns: driver gap: typing a delimiter into the Split Column dialog's editable combo does not reach the field (UX1.5 follow-up, see tools/journeys/j03) | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D16 | journey | Merge Columns with '-': not driven in UX7.1: the Merge Columns dialog and a two-column selection (the preview exposes only the first column) were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D17 | journey | Text filter begins with + number filter greater than: not driven in UX7.1: the filter dialogs for 'begins with' and 'greater than' were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D19 | journey | Group By Region, Sum of Amount: sums and the M text in the formula bar: not driven in UX7.1: the Group By dialog's aggregation operation and column combos (Sum of Amount) were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D20 | journey | Custom Column [Qty] * [Price], then a column chart sums it: driver gap: the column chart is a canvas: its bar values and data labels are not exposed to the driver | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D21 | journey | Conditional Column Amount > 100 -> High else Low: not driven in UX7.1: the clause operator combo (greater than) was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D22 | journey | Add Column > Date > Year and Name of Month: not driven in UX7.1: the Add Column > Date menu actions were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D23 | journey | Unpivot Other Columns on a month-per-column table: driver gap: the preview exposes only its first column, so 'Item' cannot be kept while Jan/Feb/Mar are selected to unpivot (Unpivot Other Columns) | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D24 | journey | Merge Queries (left outer) Orders + Customers, expand one column: not driven in UX7.1: the Merge Queries dialog (second query, key columns, join kind) was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D25 | journey | Append Queries of two tables with the same columns: not driven in UX7.1: the Append Queries dialog was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D26 | journey | Fill Down on a column with gaps: Grp column ['A', '', '', 'B', '', 'C', '', ''], expected ['A', 'A', 'A', 'B', 'B', 'C', 'C', 'C'] | tools/daily_journeys.py run | OPEN (app answer or check) |
| J-D27 | journey | Relationship Orders -> Customers, column chart Segment x Sum Amount: driver gap: the column chart is a canvas: bar values and data labels are not exposed, so the Segment totals cannot be read (the relationship itself was not probed either: Manage relationships dialog objectNames) | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D29 | journey | Measure with DIVIDE formatted as a percentage: card text xx.x%: card text ['0.25'] is not xx.x% | tools/daily_journeys.py run | OPEN (app answer or check) |
| J-D30 | journey | Calculated column [Amount] * 2 in the Data view: not driven in UX7.1: the New column entry (Table tools > New column dialog and its formula box) was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D31 | journey | Column chart Region x Sum Amount: values = sums: driver gap: the chart is a canvas (QQuickCanvasItem): its bar values, slice sizes and data labels are not exposed to the driver | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D32 | journey | Line chart on a Date axis: points by month: driver gap: the chart is a canvas (QQuickCanvasItem): its bar values, slice sizes and data labels are not exposed to the driver | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D33 | journey | Pie with Legend and Values: slice values = sums: driver gap: the chart is a canvas (QQuickCanvasItem): its bar values, slice sizes and data labels are not exposed to the driver | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D34 | journey | Table visual Region, Product, Sum Amount: grouped rows and total: total 29411 not shown in the table text ['Region C', 'P3', '917', 'Region A', 'P6', '577'] | tools/daily_journeys.py run | OPEN (app answer or check) |
| J-D35 | journey | Matrix Rows Region, Columns Year, Values Sum: cells and totals: not driven in UX7.1: the matrix visual's cell text and the Year column well (date hierarchy) were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D36 | journey | Slicer Dropdown on Region filters a column chart and a card: not driven in UX7.1: the slicer Dropdown style and the choice of a Region item (slicerDropdown_/slicerItem_) were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D37 | journey | Click a bar: the table visual is filtered to that Region: driver gap: a bar inside the chart canvas has no item to click: the canvas exposes no per-bar objects | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D38 | journey | Filters pane visual-level filter Amount > 100: chart total: driver gap: the chart total is drawn on a canvas and not readable; the visual-level filter flow was not probed either | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D39 | journey | Format pane: title text, data labels on; saved: not driven in UX7.1: the Format pane's title text box and data-labels toggle objectNames for a chart were not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D40 | journey | Conditional formatting background colour on a table column: not driven in UX7.1: the conditional formatting dialog (UX4.7) was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
| J-D41 | journey | Drill down on a Date axis Year -> Quarter: four bars with plain sums: driver gap: the chart is a canvas (QQuickCanvasItem): its bar values, slice sizes and data labels are not exposed to the driver | tools/daily_journeys.py run | OPEN (driver gap) |
| J-D42 | journey | Analytics Average line on a column chart: line value = plain mean: not driven in UX7.1: the Analytics pane's Average line value text (analyticsLineResult_) for a column chart was not probed | tools/daily_journeys.py run | OPEN (not driven yet) |
