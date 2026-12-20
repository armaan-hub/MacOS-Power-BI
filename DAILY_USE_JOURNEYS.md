# Daily-use journeys (UX7.1): the 43 core user goals

Run: `QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/daily_journeys.py --jobs 3 --out <dir>` (`--only D01,D07`, `--palettes light,dark`,
`--app <.app>` for the frozen app). One fresh app process per journey, offscreen, 180 s watchdog, one PNG per checked screen in `<out>/<Dnn>_<step>.png`,
`<out>/report.json`. Last line: `DAILY JOURNEYS: core P/43 (X %) PASS, F FAIL, out <dir>`. The percent is the result, not a gate (exit 0).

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
| D06 | import | nested JSON, 6 records with an `info` record | Get Data > JSON > Transform Data > expand the Record column | new columns info.city / info.score hold the values |
| D07 | import | SQLite file, t_orders (12 rows), t_people (5 rows) | SQLite database, tick both, Load | both tables with 12 and 5 rows |
| D08 | import | the D01 CSV, then 5 rows appended on disk | Load, card Sum Amount, edit file, Refresh | 205 rows; card = new plain sum |
| D09 | import | the D01 CSV, then column Amount renamed on disk | Load, edit file, Refresh | banner "Could not refresh ... column 'Amount' ... wasn't found"; Data view still shows 200 rows and Amount |
| D10 | clean | CSV with two title lines above the header | Demote Headers (the app promotes line 1 on import), Remove Top Rows 2, Use First Row as Headers | headers Item, Qty; 6 rows |
| D11 | clean | orders CSV | Remove Columns, Rename a column | steps Removed Columns, Renamed Columns; headers |
| D12 | clean | CSV Num (text digits), When | Change Type to Whole Number | 0 error cells; values unchanged |
| D13 | clean | names with spaces and mixed case | Trim, Capitalize Each Word | first column equals `str.strip().title()` of the input |
| D14 | clean | CSV with N/A cells | Replace Values N/A -> null, Remove Blank Rows | row count = rows without N/A |
| D15 | clean | one column `a,b` | Split Column by Delimiter (comma) | two columns, values |
| D16 | clean | two text columns | Merge Columns with `-` | one column `x-y` |
| D17 | clean | orders CSV | text filter begins with, number filter greater than | row count equals the plain filter |
| D18 | clean | CSV with repeated keys | Remove Duplicates on the key | row count = distinct rows |
| D19 | clean | orders CSV | Group By Region, Sum of Amount | 4 sums; formula bar shows M text |
| D20 | clean | orders CSV | Custom Column `[Qty] * [Price]`, then a column chart of it | Line column = Qty*Price per row; chart total = plain sum |
| D21 | clean | orders CSV | Conditional Column Amount > 100 -> High else Low | counts of High and Low |
| D22 | clean | CSV with dates | Add Column > Date > Year, Name of Month | year and month names |
| D23 | clean | Item, Jan, Feb, Mar | Unpivot Other Columns | rows = items x 3, values |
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
