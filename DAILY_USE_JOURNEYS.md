# Daily-use journeys (UX7.1, UX8.1, UX9.1): the 93 core user goals (D01-D43 are the first 43, D01-D58 the UX8 set, D59-D70 and D71-D82 the user journeys, D83-D93 the large-table journeys)

Run: `QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/daily_journeys.py --jobs 3 --out <dir>` (`--only D01,D07`, `--palettes light,dark`,
`--app <.app>` for the frozen app). One fresh app process per journey, offscreen, 180 s watchdog, one PNG per checked screen in `<out>/<Dnn>_<step>.png`,
`<out>/report.json`. Last line: `DAILY JOURNEYS: core-43 a/43 (x %); core-58 b/58 (y %); user-12 c/12; new-12 e/12; large-11 g/11; core-N d/93 (z %) PASS, f FAIL, out <dir>` (core-43 = D01-D43, the number every earlier stage was measured by; core-58 = D01-D58, the UX8 set; user-12 = D59-D70, the user journeys of UX9.1; new-12 = D71-D82, the user journeys of UX10.1; large-11 = D83-D93, the large-table journeys of UX11.1; core-N = every `D` id, 93 from UX11.1; on an `--only` run the denominators are the ids that ran; the feature aliases F01, F02 are counted apart). `report.json` holds `{"summary": {core_43, core_58, user_12, new_12, large_11, core_n}, "rows": [...]}`. The percent is the result, not a gate (exit 0).

Rules: every expected value is computed in plain Python from the synthetic rows the journey wrote (`tools/daily/data.py`), never read from the app.
No pixel baselines, no `--accept`. A journey the driver cannot drive fails with `driver gap: <what>` (an OPEN_ITEMS row `J-Dnn`); a journey whose flow
was not yet probed fails with `not driven in UX7.1: <what>`; a journey that fails on a wrong app answer stays failing (no check is bent).
What the driver can read: Data view cells and counters (QML text), card values, table-visual text, field lists, applied step names, banners.
What it cannot: chart canvases (bars, slices, data labels), Power Query preview columns after the first.

| id | area | file shape | steps | expected screen and check |
|---|---|---|---|---|
| D01 | import | comma CSV, 200 rows | Get Data > Text/CSV > Load | Data view: 200 rows, Amount typed number, OrderDate typed Date, headers and first row equal the file |
| D02 | import | CSV with `;` and a UTF-8 BOM, 8 rows | Text/CSV > Transform Data | steps Source, Promoted Headers, Changed Type; after apply headers are exactly Item, Amount, Day |
| D03 | import | Excel, sheets Alpha (7 rows), Beta (4 rows), a Table sheet | Select multiple items, tick two sheets, Load | field list has both tables; Data view row counts 7 and 4 |
| D04 | import | same workbook | pick the Excel Table `Facts` in the Navigator, Load | headers TName, TQty (from the Table, not the sheet), 5 rows |
| D05 | import | folder with 3 CSVs (5+7+4 rows) | Get Data > Folder > Preview combined data > Load | one table, 16 rows, a Source.Name column |
| D06 | import | nested JSON, 6 records with an `info` record | Get Data > JSON > Transform Data; editor 1522 px wide, View: Column Quality and Column Profile off (header one row high), left click on the header strip (its centre is the third column's expand icon); Expand dialog > OK | new columns info.city / info.score hold the values (UX8.1: driven by geometry, a right click is still not delivered: J-D06b) |
| D07 | import | SQLite file, t_orders (12 rows), t_people (5 rows) | SQLite database, tick both, Load | both tables with 12 and 5 rows |
| D08 | import | the D01 CSV, then 5 rows appended on disk | Load, card Sum Amount, edit file, Refresh | 205 rows; card = new plain sum |
| D09 | import | the D01 CSV, then column Amount renamed on disk | Load, edit file, Refresh | banner "Could not refresh ... column 'Amount' ... wasn't found"; Data view still shows 200 rows and Amount |
| D10 | clean | CSV with two title lines above the header | Demote Headers (the app promotes line 1 on import), Remove Top Rows 2, Use First Row as Headers | headers Item, Qty; 6 rows |
| D11 | clean | orders CSV | Remove Columns, Rename a column | steps Removed Columns, Renamed Columns; headers |
| D12 | clean | CSV Num (text digits), When | Change Type to Whole Number | 0 error cells; values unchanged |
| D13 | clean | names with spaces and mixed case | Trim, Capitalize Each Word | first column equals `str.strip().title()` of the input |
| D14 | clean | CSV with N/A cells | Replace Values N/A -> null, Remove Blank Rows | row count = rows without N/A |
| D15 | clean | one column `a,b` | Split Column by Delimiter: the dialog's delimiter combo is a plain (not editable) combo, so Semicolon then Comma are picked by type-ahead; OK | two columns, values (UX8.1: driven, no gap) |
| D16 | clean | two text columns | Merge Columns with `-` | one column `x-y` |
| D17 | clean | orders CSV | text filter begins with, number filter greater than | row count equals the plain filter |
| D18 | clean | CSV with repeated keys | Remove Duplicates on the key | row count = distinct rows |
| D19 | clean | orders CSV | Group By Region, Sum of Amount | 4 sums; formula bar shows M text |
| D20 | clean | orders CSV | Custom Column `[Qty] * [Price]`, then a column chart of it | Line column = Qty*Price per row; chart total = plain sum |
| D21 | clean | orders CSV | Conditional Column Amount > 100 -> High else Low | counts of High and Low |
| D22 | clean | CSV with dates | Add Column > Date > Year, Name of Month | year and month names |
| D23 | clean | Jan, Feb, Mar, Item (months first so the keyboard can select them) | select the three month columns (click, Shift+Right x2), press the main half of Unpivot Columns (Space) | rows = items x 3, values; the arrow half (Unpivot Other Columns) is still not reachable by the driver (OPEN_ITEMS J-D23b) |
| D24 | clean | Orders + Customers | Merge Queries (left outer), expand one column | Segment value per order |
| D25 | clean | two tables, same columns | Append Queries | row count = sum |
| D26 | clean | Excel sheet, column with gaps (empty cells = null; a CSV blank is the empty text in the app, see OPEN_ITEMS NEEDS-PBI-CHECK) | Fill Down | gaps take the value above |
| D27 | model | Orders + Customers | relationship CustomerId, column chart Segment x Sum Amount | totals per Segment |
| D28 | model | orders CSV | New measure `Total = SUM(orders[Amount])`, card | card = plain sum |
| D29 | model | orders CSV | measure with DIVIDE, percentage format, card | card text `25.0%` |
| D30 | model | orders CSV | calculated column `[Amount] * 2` in Data view | column values doubled |
| D31 | report | orders CSV | column chart Region x Sum Amount | bar values = sums |
| D32 | report | orders CSV | line chart on a Date axis | points by month |
| D33 | report | orders CSV | pie, Legend + Values | slice values = sums |
| D34 | report | orders CSV | table Region, Product, Sum Amount | every (Region, Product) sum, and a total |
| D35 | report | orders CSV | matrix Rows Region, Columns Product (Year in Columns not tested: the matrix has no date hierarchy check yet), Values Sum | cells equal plain sums; Total row and column |
| D36 | report | orders CSV | slicer Dropdown on Region | column chart and card follow the choice |
| D37 | report | orders CSV | click a bar | table visual filtered to that Region |
| D38 | report | orders CSV | visual-level filter Amount > 100 | chart total |
| D39 | report | orders CSV | Format pane: title text, data labels on; save | title and labels persist |
| D40 | report | orders CSV | conditional formatting background on a table column | colours by rule |
| D41 | report | orders CSV | drill down Year -> Quarter | four bars with plain sums |
| D42 | report | orders CSV | Analytics Average line on a column chart | line value = plain mean |
| D43 | files | orders CSV | card, Save as .npa, close, reopen | tables, visuals and the card value the same |
| D44 | clean | Amount, Region (40 orders) | Transform: Data Type > Whole Number, Number Column > Statistics > Average | the query is one value, equal to the plain mean of Amount; M text has List.Average |
| D45 | clean | orders CSV, 30 rows | Transform > Reverse Rows | first row is the last input row, all rows reversed; M text has Table.ReverseRows |
| D46 | clean | OrderDate, Region, Amount: 8 months of last year, 12 of this year, 5 of next year (built from today's date) | Data Type > Date, header menu > Date Filters > Year > This Year | the rows of this year only (12); M text has Date.IsInCurrentYear |
| D47 | clean | Price (5-6 decimals, no exact ties), Rate, Key | Percentage on Rate (Right key moves the cell before the first step is added), Fixed decimal number on Price | Price has 4 places (plain Decimal quantize), Rate unchanged; M text has Currency.Type and Percentage.Type |
| D48 | report | orders CSV | column chart Region x Amount, Analytics > Trend > Add line | Show as table = plain sums; slope and intercept = `statistics.linear_regression` over the category index, read through the controller accessor of the UX7 tests in a separate process (`tools/daily/ctl_probe.py`) because the canvas draws no number |
| D49 | report | Region, Sales, Units (max Units = 400, a nice tick) | combo chart, Format > Visual > Show secondary on | Show as table = plain Sales sums; the line's largest point is on the top gridline (chart picture, `tools/daily/pixels.py`); on one shared scale the tallest column / line maximum = Sales max / Units max, with the secondary axis on the columns have their own scale |
| D50 | report | orders CSV | waterfall X Region, Y Amount, Breakdown Product | per Region one piece per Product = plain sums, pieces add to the Region sum |
| D51 | report | orders CSV | treemap X Region, Y Amount, Legend Product | per Region one group per Product = plain sums |
| D52 | report | orders CSV | pie Legend OrderDate: drill up to Year, then drill down to Quarter | Year: one slice = the total; Quarter: four slices = plain quarter sums |
| D53 | report | orders CSV | table Region, Amount: Format > Cell elements > Background colour, style Rules, one rule (>= a value between the 2nd and 3rd Region sum); Icons on, one rule | the cells with a colour, and the cells with an icon, are exactly the Regions meeting the rule |
| D54 | report | orders CSV | table Region, Amount: click the Amount header, click again | rows ascending, then descending by Amount (plain Python sort) |
| D55 | report | orders CSV | Card (new) with Amount, Qty, Price | three tiles with the three plain sums |
| D56 | report | orders CSV | Multi-row card by Region (the code of F01) | one row per Region with its Amount sum |
| D57 | report | orders CSV | drill through to a detail page and Back (the code of F02) | detail page filtered to the clicked Region, Back returns |
| D58 | report | orders CSV | slicer on Region, Format pane > Selection > Single select; click Region A, then Region B | the card shows the Region B sum only |

## User journeys D59-D70 (UX9.1)

Written from the user's side (a whole job, not one feature), expected values written first: `tools/daily/user_data.py` (seeded files) and
`tools/daily/user_expect.py` (plain Python, committed in `a0c0a1ce` before any of these ran; a later edit of that file is an expectation change, listed apart).
Every step is real input; a step the driver cannot do is `driver gap`, a step the app has no way to do or that gives a wrong number is `app defect`, never an adjusted value.
Data rules: dot decimals, no all-empty column, `yyyy-mm-dd` dates, no ties in a Top N, every foreign key matches, two decimals at most.

| id | area | file shape | steps | expected screen and check |
|---|---|---|---|---|
| D59 | clean | `sales_messy.csv`, 240 rows: Region with spaces and mixed case, 12 exact duplicate rows, 8 empty Amount | Get data > Text/CSV > Transform Data; Region > Transform > Trim, Capitalize Each Word; select all columns, Home > Remove Rows > Remove Duplicates; Amount filter arrow > Remove Empty; Close & Apply | Data view 220 rows; card Sum of Amount; table of Region = East, North, South, West (plain Python in the same order) |
| D60 | model | `customers.csv` (20), `orders.csv` (300, 2 years) | Model view: relate CustomerID; matrix Rows Segment, Columns Year of OrderDate, Values Sum of Amount; Format > Subtotals Row and Column | every cell, the Total row and Total column (FAIL since UX9.1: the matrix is bound to one table) |
| D61 | report | `orders.csv` | card Sum of Amount; column Region x Sum of Amount; line Month x Sum of Amount; table Product, Sum of Qty, Sum of Amount | card, 4 bars, 24 points, 6 table rows equal plain sums (Show as table for the charts) |
| D62 | report | D61's page | click the East bar, click it again | card and table = East, then back to the totals |
| D63 | report | D61's page + Product slicer | pick Gadget; Filters pane, Page: Amount is greater than 100 | card and the 4 Region bars = rows with Gadget and Amount > 100 |
| D64 | files | D63's page | File > Save as, File > New, File > Open | 5 visuals, the slicer choice, the page filter, the card value (FAIL since UX9.1: the slicer choice is not restored) |
| D65 | clean | `ledger.csv`, Jan-Mar 2024, 6 accounts, rows on 01-31, 02-01, 02-29, 03-01 | Custom Column Net = [Debit] - [Credit]; Date Filters > Between 2024-02-01 and 2024-02-29; Close & Apply; matrix Account x Net with Row subtotals; measure Net Total on a card; Manage > Reference Query, Group By Account Sum of Net | 40 rows, per-account Net, Total, card, the 6 Group By rows |
| D66 | model | `sales_daily.csv`, 90 days | Modeling > New table Calendar = CALENDAR(...); MonthNo; relate Date; measures Rev, Prev (DATEADD -1 MONTH); table MonthNo, Rev, Prev | Rev per month; Prev = previous month, blank for month 1 (FAIL since UX9.1: New table has no formula bar; the table is named `sales_daily`, so the formulas say `sales_daily[Revenue]`) |
| D67 | report | `orders.csv` | slicers Region (Tile) and Year (Year added in Power Query: Add Column > Date > Year); column Product x Sum of Amount; card; pick East 2024, View > Bookmarks > Add, rename East 2024; pick West 2023; click the bookmark | card and bars for East 2024; card changes for West 2023; back to East 2024 after the bookmark |
| D68 | report | `orders.csv` | Details page: table OrderID, CustomerID, Amount, Region, a card, Region in the Drill through well; right-click the West bar > Drill through | table counter "of 84 rows", card = West sum, Back returns to the overview page |
| D69 | clean | `sales_q1.csv` (40), `sales_q2.csv` (50), `products.csv` (8) | Append Queries as new; Merge Queries (Append query + products on ProductID, Left outer); Close & Apply; column chart Category x Sum of Amount | merged table 90 rows; 3 category sums |
| D70 | report | `orders.csv` | table CustomerID x Sum of Amount; Filters pane on this visual: CustomerID, Top N 5 by Sum of Amount; click the Amount header | 5 rows, the 5 largest customers, descending (FAIL since UX9.1: no Top N condition for this field) |

Run: `QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/daily_journeys.py --only D59,D60,D61,D62,D63,D64,D65,D66,D67,D68,D69,D70 --jobs 3 --out <dir>`
(UX9.1 result on that subset: `DAILY JOURNEYS: core-43 0/0 (0 %); core-58 0/0 (0 %); user-12 8/12; core-N 8/12 (66.7 %) PASS, 4 FAIL`).
How the driver selects a Power Query column after the first: click a cell of the first column, then the Right arrow key (a click on a column header opens its sort / filter popup, which takes the next click).

## User journeys D71-D82 (UX10.1)

Data: `tools/daily/user_data2.py`; expected values: `tools/daily/user_expect2.py` (committed before the first run, 46f761cb). A FAIL row has `not_reached` in report.json.

| id | area | job | result 2026-12-22 |
|---|---|---|---|
| D71 | clean | Split column, conditional column, Group By with two aggregations | PASS |
| D72 | clean | Unpivot Other Columns; Remove Columns + Pivot Column (Sum); matrix | PASS |
| D73 | clean | Replace Errors with 0, Remove Errors, card sum | PASS |
| D74 | model | Star model, two measures, chart, slicer, matrix across two related tables | FAIL: missing feature |
| D75 | model | Bridge table with a Both relationship: balance per person | FAIL: missing feature |
| D76 | model | Role-playing date with USERELATIONSHIP | PASS |
| D77 | model | Date table, year to date and last year | PASS |
| D78 | report | Sort by column, title, colour rule, theme, save and reopen | PASS |
| D79 | report | Drill down and up, export the chart's data | FAIL: missing feature (Export data) |
| D80 | report | Delete a chart, undo and redo | FAIL: missing feature (Undo) |
| D81 | model | Rename fields that visuals use | FAIL: missing feature (Rename in the Data pane) |
| D82 | report | 100,000 rows: card, chart, slicer, page filter, timed | FAIL: missing feature (card on a large table) |

Run: `QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/daily_journeys.py --only D71,D72,D73,D74,D75,D76,D77,D78,D79,D80,D81,D82 --jobs 3 --out <dir>`
(UX10.1 result on that subset: `new-12 6/12; core-N 6/12 (50 %) PASS, 6 FAIL`).

## Large-table journeys D83-D93 (UX11.1)

Data: `tools/daily/user_data3.py` (sales.csv 100,000 rows, customers.csv 500 rows, sales_1m.csv 1,000,000 rows); expected values: `tools/daily/user_expect3.py` (committed before the first run, 2de6ba56). Journeys: `tools/daily/j_large.py`. D92 and D93 are `heavy` (run one at a time after all others).
Time limits (the team's own): load 60 s at 100,000 rows, 120 s at 1,000,000; each report change 10 s / 15 s, measured until the visual shows its value; watchdog 360 s (D92, D93: 600 s). The seconds of each step go to `<out>/Dnn_seconds.txt`.

| id | job | result 2026-12-22 |
|---|---|---|
| D83 | Daily report: two cards, column chart, table with totals, slicer on Region, page filter Amount > 500 | FAIL: missing feature at `card_sum_amount` (OI-155) |
| D84 | Clustered (Amount and Qty), stacked and 100% stacked with Legend Channel | FAIL: missing feature at `clustered_column_amount_and_qty` (OI-155) |
| D85 | Line by Date with Small multiples Channel | FAIL: missing feature at `line_chart_by_date` (OI-155) |
| D86 | Waterfall with Breakdown, treemap with Legend | FAIL: missing feature at `waterfall_region_breakdown_channel` (OI-056) |
| D87 | Card (new), multi-row card, hover popup, report page tooltip | FAIL: missing feature at `card_new_three_values` (OI-155) |
| D88 | Scatter and map | FAIL: missing feature at `scatter_product_qty_amount` (OI-013) |
| D89 | Date axis: years, drill into 2024, up, date page filter | FAIL: missing feature at `column_chart_two_years` (OI-155) |
| D90 | Relationship to customers: chart, matrix with subtotals, slicer | FAIL: missing feature at `relationship_customer_id` (OI-171) |
| D91 | Wait as Duration, card sum | FAIL: missing feature at `wait_as_duration` (OI-172) |
| D92 | 1,000,000 rows: card, chart, slicer, page filter | FAIL: missing feature at `card_sum_amount` (OI-155) |
| D93 | 1,000,000 rows: matrix, bar click, save, reopen | FAIL: missing feature at `matrix_region_channel_subtotals` (OI-170) |

Run: `QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/daily_journeys.py --only D82,D83,D84,D85,D86,D87,D88,D89,D90,D91,D92,D93 --jobs 3 --out <dir>`
(UX11.1 result on that subset: `new-12 0/1; large-11 0/11; core-N 0/12`).
Store sweep (same visual on 5,000 rows through both table paths): `python3 tools/store_sweep.py --out <dir>`; UX11.1: `SAME 2, REFUSED 73, DIFFERS 0, CRASH 0 of 75`.
