"""Build the Power BI answer check pack: data, steps and answer file names for every NEEDS-PBI-CHECK row.

    PYTHONPATH=. python3 tools/pbi_answer_pack.py --list
    PYTHONPATH=. python3 tools/pbi_answer_pack.py --check
    PYTHONPATH=. python3 tools/pbi_answer_pack.py --build --out <folder outside the repo>

The script only reads OPEN_ITEMS.md and writes files. It does not talk to Power BI or to a VM, and imports nothing that does.
Rows are read at run time: status starting NEEDS-PBI-CHECK ("parked"), plus OPEN rows that carry the tag ("open-tagged").
Numbered sub-questions (1), (2) ... of a row are separate items named <id>_<n>. All data is synthetic.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OPEN_ITEMS = ROOT / "OPEN_ITEMS.md"
TAG = "NEEDS-PBI-CHECK"
# OPEN rows that only mention the tag and ask nothing of their own.
NOT_A_QUESTION = {"OI-034": "the parked-process row itself", "OI-104": "the same question as CG-015"}
DAX, M, UI = "DAX-probe", "M-result", "UI-observed"
PACK = "__PACK_DIR__"  # replaced by the head with the folder of the pack as Power BI sees it


# ---- synthetic data -------------------------------------------------------------------------------------------------

def _csv(*lines: str) -> bytes:
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _xlsx(rows: list[list]) -> bytes:
    """A minimal one-sheet workbook ("Data") with inline strings; fixed zip dates, so two builds are byte-equal."""
    def cell(ref: str, value) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            text = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    body = "".join(
        f'<row r="{r}">' + "".join(cell(f"{chr(65 + c)}{r}", v) for c, v in enumerate(row)) + "</row>"
        for r, row in enumerate(rows, 1))
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    parts = {
        "[Content_Types].xml": f'{head}<Types xmlns="{pkg}/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>",
        "_rels/.rels": f'{head}<Relationships xmlns="{pkg}/relationships">'
        f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{head}<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'{head}<Relationships xmlns="{pkg}/relationships">'
        f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'{head}<worksheet xmlns="{main}"><sheetData>{body}</sheetData></worksheet>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in parts.items():
            archive.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), text.encode("utf-8"))
    return out.getvalue()


def _sales() -> bytes:
    """84 rows: enough to pass a 50-row cut; several text fields, two years, one negative and one blank Region."""
    regions, products, channels = ["East", "West", "North", "South"], ["Alpha", "Beta", "Gamma"], ["Online", "Store"]
    lines = ["OrderID,Date,Region,Product,Channel,Amount,Qty,Share"]
    for i in range(84):
        region = "" if i == 83 else regions[(i * 3 + i // 7) % 4]
        amount = -250 if i == 41 else 100 + (i * 137) % 900
        share = [0.25, 0.5, 0.125, 0.3333333][i % 4]
        lines.append(f"{i + 1},{2024 + i // 48}-{i % 12 + 1:02d}-{i % 28 + 1:02d},{region},{products[(i + i // 5) % 3]},"
                     f"{channels[(i // 3) % 2]},{amount},{i % 9 + 1},{share}")
    return _csv(*lines)


def _ranks() -> bytes:
    """Three series whose rank changes every month (ribbon bands), with a one-slice-is-tiny category (pie labels)."""
    lines = ["Month,Series,Value"]
    values = {"A": [50, 20, 30, 10], "B": [30, 50, 10, 30], "C": [20, 30, 60, 50], "Tiny": [3, 2, 1, 4]}
    for series, row in values.items():
        lines += [f"2024-{m:02d}-01,{series},{v}" for m, v in enumerate(row, 1)]
    return _csv(*lines)


def _scales() -> bytes:
    """One row per Item x Channel for a matrix colour scale: each column has its own min / max, values repeat across columns and
    far-apart rows, and the overall lowest and highest sit past row 50."""
    lines = ["Item,Channel,Amount"]
    for i in range(1, 61):
        online = 5 if i == 58 else 10 * ((i - 1) % 10 + 1)  # 10..100
        store = 2000 if i == 59 else 100 * ((i - 1) % 10 + 1)  # 100..1000
        lines += [f"I{i:02d},Online,{online}", f"I{i:02d},Store,{store}"]
    return _csv(*lines)


def _decimal_ties() -> bytes:
    """Four columns of 12,000 two-decimal values whose exact average ends in a tie at the seventh decimal."""
    columns = []
    for step, total in ((37, 180723), (41, 108003), (43, 264009), (47, 144603)):  # totals in cents: 12,000 * average * 100
        cents = [(i * step) % 31 for i in range(12000)]
        gap, i = total - sum(cents), 0
        while gap:  # move one cent at a time, row by row, to the wanted total
            move = 1 if gap > 0 else (-1 if cents[i % 12000] else 0)
            cents[i % 12000] += move
            gap, i = gap - move, i + 1
        columns.append(cents)
    return _csv("A,B,C,D", *(",".join(f"{v / 100:.2f}" for v in row) for row in zip(*columns)))


DATA = {
    "decimal_ties.csv": _decimal_ties,
    "scales.csv": _scales,
    "places.csv": lambda: _csv("State,Amount", "California,300", "Florida,500", "New York,100", "Ohio,400", "Texas,200"),
    "sales.csv": _sales,
    "ranks.csv": _ranks,
    "text_types.csv": lambda: _csv("Id,Region,Code,When,Amount,Flag", "1,  east ,AB-12,2024-01-05,10,true",
                                   "2,West,CD-34,2024-02-10,20,false", "3,,EF-56,2024-03-15,,true",
                                   "4,north,GH-78,2023-12-31,-5,false"),
    "blanks.csv": lambda: _csv("Id,Label,Number", "1,first,10", "2,,", "3,,30", "4,fourth,", "5,,50"),
    "blanks.xlsx": lambda: _xlsx([["Id", "Label", "Number"], [1, "first", 10], [2, None, None], [3, None, 30],
                                  [4, "fourth", None], [5, None, 50]]),
    "iso_text.xlsx": lambda: _xlsx([["Id", "IsoText"]] + [[i, f"2024-01-{i:02d}"] for i in range(1, 9)]),
    "decimal_comma.csv": lambda: _csv("Id;Price", "1;12,50", "2;7,25", "3;1000,00", "4;0,10"),
    "empty_column.csv": lambda: _csv("Id,Nothing,Name", "1,,a", "2,,b", "3,,c"),
    "ties.csv": lambda: _csv("Case,Value", "1,0.00005", "2,-0.00005", "3,0.00015", "4,0.00025", "5,1.00005"),
    "negative_root.csv": lambda: _csv("Id,X", "1,4", "2,-9", "3,16", "4,", "5,0"),
    "numbers.csv": lambda: _csv("Id,Value,Share", "1,25,0.25", "2,50,0.5", "3,125,0.125", "4,200,0.3333333"),
    "keys_left.csv": lambda: _csv("Key,Name", "1.5,a", "2.25,b", "3.12345,c"),
    "keys_right.csv": lambda: _csv("Key,Amount", "1.5,10", "2.25,20", "3.12345,30", "3.12346,40"),
    "fn_names.csv": lambda: _csv("First,Second", "Ann,North", "Bo,South", "Cy,East"),
    "rename_before.csv": lambda: _csv("Region,Amount", "East,10", "West,20"),
    "rename_after.csv": lambda: _csv("Area,Amount", "East,10", "West,20"),
    "json_text.csv": lambda: _csv("Id,Payload", '1,"{""a"": 1}"', '2,"not json"', "3,"),
    "durations.csv": lambda: _csv("Id,Start,End", "1,2024-01-01 08:00:00,2024-01-02 10:03:04",
                                  "2,2024-03-09 23:59:59,2024-03-10 00:00:00", "3,2022-05-05 00:00:00,2024-05-05 12:30:00"),
    "types_probe.csv": lambda: _csv("Id,Qty,Price", "1,2,1.5", "2,3,2.25", "3,5,4"),
    "case_text.csv": lambda: _csv("Id,Name,Amount", "1,east,10", "2,East,20", "3,EAST,30", "4,west,40"),
    "negative_slices.csv": lambda: _csv("Category,Amount", "Alpha,500", "Beta,300", "Gamma,-200", "Delta,-800"),
    "spaces.csv": lambda: _csv("Id,Label,Amount", "1,a,10", "2,\u00a0,20", "3,\u3000,30", "4, ,40", "5,,50"),
    "note.csv": lambda: _csv("Note,n", "Paid,1", " ,2", ",3"),
    "text_records.xml": lambda: b"<r><a>x</a><a>y</a></r>",
    # one year (2024), five days in every month, a blank date on every tenth row
    "year_blank_dates.csv": lambda: _csv("Id,When,Amount", *(
        f"{i + 1},{'' if i % 10 == 9 else f'2024-{i % 12 + 1:02d}-{(i // 12) * 6 + 1:02d}'},{(i % 7) * 10 + 5}" for i in range(60))),
}


# ---- the items ------------------------------------------------------------------------------------------------------

def _item(kind: str, data: str, steps: list[str], capture: str, changes: str, **extra) -> dict:
    return {"kind": kind, "data": data.split(), "steps": steps, "capture": capture, "changes": changes, **extra}


def _ui(data: str, steps: list[str], capture: str, changes: str) -> dict:
    return _item(UI, data, steps, capture, changes)


def _load(name: str) -> str:
    return f"Get data: load {name} from the pack folder."


PQ = "Get data: load {} and press Transform Data."
CLEAN = "tools/clean_sweep.py"
CHART = "tools/chart_sweep.py"

ITEMS: dict[str, dict] = {
    "OI-031": _ui("decimal_ties.csv", [_load("decimal_ties.csv") + " Columns A to D are Decimal Number, 12,000 rows.",
                                       "For each column X add the measures SUM(decimal_ties[X]) and FORMAT(AVERAGE(decimal_ties[X]), \"0.000000\"), and show all eight on cards.",
                                       "Also show SUM of each column with 17 significant digits: FORMAT(SUM(decimal_ties[X]), \"0.0000000000000000E+0\")."],
                  "The text of every card.", "the order Power BI adds decimals in; OPEN_ITEMS OI-031."),
    "CG-015": _ui("ranks.csv", [_load("ranks.csv"), "Add a pie chart: Legend Series, Values Value. Turn Detail labels on, leave all label options at default.",
                                "Repeat with the pie resized small and large."],
                  "Screenshot; which slices carry a label (value, percent of each) at each size.", f"{CHART} data_labels row of pie_S01 (now UNCHECKED, OI-104)."),
    "CL-003": _ui("text_types.csv", [PQ.format("text_types.csv"), "Ctrl+click the Code header, then the Region header (reverse of display order).",
                                     "Transform > Merge Columns, separator '-', OK."],
                  "First cell of the merged column and the step formula in the formula bar.",
                  f"{CLEAN} merge_order unchecked note; tests/test_ux6_leftovers.py test_merge_columns_follows_the_order_the_columns_were_ticked."),
    "CL-004": _ui("text_types.csv", [PQ.format("text_types.csv"), "Make Id Whole Number, When Date, Flag True/False.",
                                     "Select each typed column and open Transform > Format, Extract: note which commands are greyed out (Trim, Clean, Lowercase, "
                                     "Uppercase, Capitalize Each Word, Reverse, Text Before Delimiter, Text Between Delimiters).",
                                     "Where a command is enabled, run it and read the cell."],
                  "Table: column type x command -> greyed out / result.", f"{CLEAN} rows q01-q12."),
    "CL-018": _ui("text_types.csv", [PQ.format("text_types.csv"), "Select Code, Transform > Split Column > By Positions, positions 0, 4, OK."],
                  "The exact name in Applied Steps.", f"{CLEAN} p04; analytics_studio/power_query_step_names.py; tests/test_ux6_leftovers.py."),
    "DT-009": _ui("iso_text.xlsx", [_load("iso_text.xlsx") + " Sheet Data.", "Do not edit; open Transform Data."],
                  "Type of IsoText and the Changed Type step formula.", "tools/transfer_sweep.py case c07."),
    "DT-010": _ui("decimal_comma.csv", [_load("decimal_comma.csv") + " (Text/CSV, delimiter semicolon, locale left at default).", "Open Transform Data."],
                  "Type and cells of Price, the Changed Type formula, and the Windows / file locale.",
                  "tools/transfer_sweep.py case c02; tests/test_ux4_import_rules.py."),
    "DT-008": _ui("empty_column.csv", [PQ.format("empty_column.csv")],
                  "Type icon of column Nothing and the Changed Type formula.", "tests/test_ux4_import_rules.py (all-empty column type)."),
    "OI-006": _ui("scales.csv", [_load("scales.csv"), "Matrix: Rows Item, Columns Channel, Values Sum of Amount (one source row per cell). Conditional formatting > "
                                 "Background colour, default gradient.",
                                 "Online runs 5 to 100 and Store 100 to 2000. Screenshot the top rows before scrolling, then rows I51 to I60.",
                                 "Compare the colour of 100 in Online (I10) and in Store (I01, I51), and whether the top rows change colour after scrolling."],
                  "Screenshots; is min / max taken over the whole matrix, per column, or over the loaded rows.", "tests/test_ux4_conditional_format.py."),
    "OI-025": _ui("rename_before.csv rename_after.csv", ["Copy rename_before.csv to current.csv and load it.", "Add a column chart Region x Sum of Amount.",
                                                          "Overwrite current.csv with rename_after.csv, press Refresh."],
                  "Error text, or which field the chart now shows.", "the refresh-keeps-data rule; tests/test_refresh_all.py."),
    "OI-037": _ui("blanks.csv blanks.xlsx", [PQ.format("blanks.csv"), "Select Label, Replace Values: value 'first', leave 'Replace With' empty, OK.",
                                 "Repeat on Number (value 10).", "Repeat both on blanks.xlsx (empty cells), sheet Data."],
                  "Both step formulas and whether the cell shows null or empty.", "tools/daily/j_clean.py D14; Replace Values dialog."),
    "OI-043": _ui("numbers.csv", [_load("numbers.csv"), "New measure M = DIVIDE(1, 4). In Measure tools pick Percentage format and choose no decimals.",
                                  "Show M on a card."], "Card text and the value of the decimals box.", "tools/daily/j_model.py D29; Percentage format default."),
    "OI-044": _ui("numbers.csv", [PQ.format("numbers.csv"), "Select Value: Add Column > Standard > Percentage, type 10. Then Percent Of, type 10.",
                                  "Repeat both on the Transform tab."], "Result cells, step names, step formulas, new column names.",
                  "Standard > Percentage / Percent Of (not wired today)."),
    "OI-045": _ui("text_types.csv durations.csv",
                  [PQ.format("text_types.csv") + " Also load durations.csv. Delete each step after reading its name.",
                   "No column: Transform > Reverse Rows.",
                   "Column Amount (Whole Number), on the Transform tab and on Add Column where offered: Statistics (Sum, Minimum, Maximum, Median, Average, "
                   "Standard Deviation, Count Values, Count Distinct Values); Information (Is Even, Is Odd, Sign); Scientific (Absolute Value, Power, Square Root, "
                   "Exponent, Logarithm Base-10, Natural Logarithm, Factorial); Standard (Add, Multiply, Subtract, Divide, Integer-Divide, Modulo; use 2); "
                   "Trigonometry (Sine, Cosine, Tangent, Arcsine, Arccosine, Arctangent).",
                   "durations.csv, column Start (Date/Time): Date > Date Only.",
                   "text_types.csv, column When (Date): every relative-clock entry of the Date Filters menu, meaning one whose result depends on the computer's "
                   "current date (Today, Tomorrow, Yesterday, This / Next / Previous Week, Month, Quarter, Year, Year to Date, In the Next..., In the "
                   "Previous...). An empty result is fine. Note today's date.",
                   "Screenshot the Date Filters menu."], "Applied step name per command; the menu grouping.",
                  "analytics_studio/power_query_step_names.py."),
    "OI-201": _ui("negative_root.csv", [_load("negative_root.csv"), "Power Query: set X to Decimal number, Transform > Scientific > Square Root, Close & Apply.",
                                        "Card: Sum of X. Table: X. Column chart of X. Page filter X > 1."],
                  "Card text, the NaN cell text, the chart, the filtered rows.", "the NaN refusal of visuals (controller._nan_visual_refusal)."),
    "OI-052": _ui("keys_left.csv keys_right.csv", [_load("keys_left.csv and keys_right.csv"), "Set both Key columns to Fixed decimal number; relate them.",
                                                    "Table: Name, Sum of Amount. Repeat with both keys as Percentage."],
                  "Relationship accepted or its error; the table rows (does 3.12346 match 3.12345?).", "analytics_studio/relationships.py refusal."),
    "OI-053": _ui("numbers.csv", [_load("numbers.csv"), "Set Value to Fixed decimal number and Share to Percentage.", "Open the Data view."],
                  "Exact cell texts of both columns.", "Data view number shape; tests/test_ux7_clean.py."),
    "OI-057": _ui("sales.csv", [_load("sales.csv"), "Line and clustered column chart: X Region, Column y-axis Sum of Amount, Line y-axis Sum of Qty. Change nothing else."],
                  "Screenshot: is a right axis drawn; the Secondary y-axis switch state.", "combo secondary axis default (OFF today)."),
    "OI-058": _ui("sales.csv", [_load("sales.csv"), "Waterfall: Category Product, Breakdown Region, Values Sum of Amount.",
                                "Read Max breakdowns in Format; set it to 2 and look again."],
                  "Piece order per step, where negative pieces go, the Other bar, the default max.", "waterfall Breakdown drawing."),
    "OI-059": _ui("sales.csv", [_load("sales.csv"), "Treemap: Category Region, Legend Channel, Values Sum of Amount. Screenshot.", "Remove Category, keep Legend. Screenshot."],
                  "Grouping, colours, what the rectangles are without Category.", "treemap Legend layout."),
    "OI-060": _ui("sales.csv", [_load("sales.csv"), "Pie: Legend Region then Product (two fields), Values Sum of Amount.", "Try drill down on a slice."],
                  "Is the second field accepted; what drill shows.", "pie / donut drill over two Legend fields."),
    "OI-064": _ui("ranks.csv", [_load("ranks.csv"), "Ribbon chart: X Month, Legend Series, Values Value."], "Screenshot where two series swap rank.",
                  "ribbon band drawing (CH-013 Part E)."),
    "OI-065": _ui("numbers.csv", [_load("numbers.csv"), "Table of Id and Value, both set to 'Don't summarize' in the field well; check it shows 4 rows (25, 50, 125, 200).",
                                  "Conditional formatting on Value > Background colour, style Rules (if asked for a summarization, pick Sum). Before changing "
                                  "anything, record the default operators and units of the two boxes.",
                                  "Keep the default operators; set both units to Number, not Percent; values 50 and 125, colour red. OK.",
                                  "Then swap the values (125 first, 50 second), same operators, and press OK."],
                  "Default operators and units; which of 25, 50, 125, 200 are red; the message or result for the swapped order.",
                  "conditional format 'between' rule; tests/test_ux4_conditional_format.py."),
    "OI-067": _ui("numbers.csv", [_load("numbers.csv"), "Table of Id and Value, both set to 'Don't summarize'; check it shows 4 rows.",
                                  "Conditional formatting on Value > Icons (if asked for a summarization, pick Sum). Open the default rules.",
                                  "Then a rule with 'Percent' units for lowest / highest and apply."],
                  "Screenshot of the default rules; the icon of each row.", "percent-of-range rules and icon defaults (not built)."),
    "OI-074": _ui("sales.csv", [_load("sales.csv"), "Multi-row card: fields Product, Region, Channel, Sum of Amount. Screenshot.", "Move Region to the first field and screenshot again."],
                  "Row order, where (Blank) sits, which field is the title.", "tools/daily/j_features.py F01; tests/test_ux7_cards.py."),
    "OI-081": _ui("sales.csv", [_load("sales.csv"), "New page; drag Region into the Drill through well."], "State of the Keep all filters switch.",
                  "analytics_studio/drill_through.py DEFAULT_KEEP_ALL_FILTERS; tests/test_ux7_drill_through.py."),
    "OI-082": _ui("sales.csv", [_load("sales.csv"), "New page; drag Region into the Drill through well."], "Does a Back button visual appear; screenshot of the page.",
                  "drill-through Back banner / button; tools/daily/j_features.py F02."),
    "OI-085": _ui("sales.csv", [_load("sales.csv"), "Table (Region, Sum of Amount), matrix (Region x Product) and a column chart by Product on one page.",
                                "Click a table row, then a matrix cell, a matrix row header."], "What the column chart does: highlight, filter or nothing.",
                  f"{CHART} click_selects rows of table and matrix."),
    "OI-088": _ui("ranks.csv places.csv",
                  [_load("ranks.csv and places.csv") + " Build every visual with default settings; open '...' > Sort axis (or Sort by) and note the ticked entry.",
                   "Category visuals (ranks.csv: category Series, value Sum of Value; value order and name order differ): waterfall, both combo charts, table, "
                   "line, area, stacked area, slicer (Series only). Ribbon: X-axis Series, Legend Month. Scatter: Values Series, X and Y Sum of Value. "
                   "Read the order of the category items.",
                   "Map visuals (places.csv: Location State, size or colour Sum of Amount): map, filled map, shape map (US states). Check first that map "
                   "visuals are enabled in Options (Security; Shape map may be under Preview features). Record the sort entry, if any, and the row order of "
                   "'Show as a table'.",
                   "Card, KPI, gauge (value Sum of Amount, KPI trend axis State): there may be no category order to read. Check whether '...' offers a sort; "
                   "record it, or 'no sort offered'."],
                  "Per type: sort field and direction, or 'no sort offered'.", f"{CHART} order rows marked UNCHECKED (ORDER_QUESTION)."),
    "OI-090": _ui("numbers.csv", [PQ.format("numbers.csv"), "Set Share to Percentage. Read the preview, then Close & Apply and read the Data view."],
                  "Cell texts in both places.", "Data view / preview of Percentage columns; tools/daily/j_clean.py."),
    "OI-095": _ui("sales.csv", [_load("sales.csv"), "New matrix (Region, Product, Sum of Amount) and new table (Region, Sum of Amount); change nothing."],
                  "Are row subtotals, column subtotals and table Totals on; the switch states.", "defaults of the Totals switches; tools/daily/j_report.py D34, D35."),
    "OI-099": _ui("durations.csv json_text.csv",
                  [PQ.format("durations.csv and json_text.csv"), "durations.csv: add a custom column Span = [End] - [Start], type Duration.",
                   "Column Span, on the Transform tab and on Add Column: Duration > Days, Hours, Minutes, Seconds, Total Days, Total Hours, Total Seconds.",
                   "Column Start (Date/Time): Week of Month, Start of Week, End of Week (on a copy of Start changed to Date if greyed out), End of Day.",
                   "json_text.csv, column Payload: Transform > Parse > JSON.",
                   "No column: add a custom column = Json.Document(null). Close & Apply; read Span in Data view."],
                  "Menu labels, new column names, step names and formulas, JSON error text, Data view duration text.",
                  f"{CLEAN} duration / JSON rows; tests/test_ux8_clean.py."),
    "OI-105_1": _ui("sales.csv", [_load("sales.csv"), "Column chart Region x Sum of Amount; set the Y axis maximum to 1000."],
                    "The Y axis tick texts (is 250 written 0.25K?).", "tick label style; tests/test_ux8_charts.py."),
    "OI-105_2": _ui("sales.csv", [_load("sales.csv"), "New card from the Amount field; switch aggregation to Average, then Max."], "Label text under the value each time.",
                    "card tile label text; tests/test_ux8_charts.py."),
    "OI-105_3": _ui("sales.csv", [_load("sales.csv"), "Table with all 8 fields; drag it narrower until it stops shrinking or cuts columns."],
                    "Screenshot; do columns squeeze, scroll, or stop at a width.", "table / matrix squeeze floor."),
    "OI-105_4": _ui("sales.csv", [_load("sales.csv"), "Treemap Region x Sum of Amount with data labels; shrink it in steps."], "First tile label at each size.",
                    "treemap label cut; tests/test_ux8_charts.py."),
    "OI-107_1": _ui("sales.csv", [_load("sales.csv"), "Page 2: page type Tooltip, put Region in Tooltip fields, add a card. Page 1: column chart by Region, leave Tooltip type on default/Auto.",
                                  "Hover a bar."], "Does page 2 pop up by itself.", "tooltip page auto matching; tests/test_ux8_tooltip_pages.py."),
    "OI-107_2": _ui("sales.csv", [_load("sales.csv"), "New page, set page type Tooltip; open Canvas settings."], "Canvas type, width and height.",
                    "tooltip canvas size (320 x 240 today); tests/test_ux8_tooltip_pages.py."),
    "OI-107_3": _ui("sales.csv", [_load("sales.csv"), "New tooltip page; look at the Keep all filters switch."], "Switch state.",
                    "tooltip page Keep all filters default; tests/test_ux8_tooltip_pages.py."),
    "OI-107_4": _ui("sales.csv", [_load("sales.csv"), "Tooltip page with a card of Sum of Amount; page 1 chart by Region using it, plus a Channel slicer and a page filter on Product.",
                                  "Pick Online, filter Product to Alpha, hover East. Then turn Keep all filters off and hover again."],
                    "Card value in both cases.", "filters carried into a tooltip; tools/daily/j_features.py F03."),
    "OI-107_5": _ui("sales.csv", [_load("sales.csv"), "Make a tooltip page; publish is not needed: enter Reading view in Desktop or read the hidden flag of the page tab."],
                    "Is the tab hidden by default.", "tooltip page tab in view mode."),
    "OI-111_1": _ui("sales.csv", [_load("sales.csv"), "View > Bookmarks > Add; open the bookmark's '...' menu."], "Which of Data, Display, Current page exist and are ticked.",
                    "bookmark options; tests/test_ux8_bookmarks.py."),
    "OI-111_2": _ui("sales.csv", [_load("sales.csv"), "Chart by Date: drill one level, sort ascending; add a bookmark. Drill up, sort descending; click the bookmark."],
                    "Are the drill level and the sort restored.", "bookmark capture; tests/test_ux8_bookmarks.py."),
    "OI-111_3": _ui("sales.csv", [_load("sales.csv"), "Add two bookmarks, rename both to Same."], "Accepted, renamed, or refused.",
                    "bookmark name uniqueness; tests/test_ux8_bookmarks.py."),
    "OI-111_4": _ui("sales.csv", [_load("sales.csv"), "Add three bookmarks; delete the second; add one more."], "The default names.",
                    "bookmark default names; tools/daily/j_features.py F04."),
    "OI-118": _ui("sales.csv", [_load("sales.csv"), "Table with OrderID and Amount, both set to 'Don't summarize' in the field well; scroll to the bottom."],
                  "Last OrderID reachable (84 rows) and any row-limit note.", "table 50-row cut; tools/daily/j_user.py D68."),
    "OI-241": _ui("sales.csv", [_load("sales.csv"), "New measure Total Amount = SUM(sales[Amount]).",
                                "Multi-row card: Fields Region, Total Amount, Qty (Sum). Then try the order Total Amount first, and Total Amount alone."],
                  "Whether the card takes a measure beside a column; the rows and values shown; any refusal text.",
                  "Multi-row card Fields well refusals; tests/test_ux7_cards.py::test_a_a_dax_measure_gives_one_value_per_row (xfail)."),
    "OI-124": _ui("types_probe.csv", [PQ.format("types_probe.csv"), "Manage: create function (x as number) => x * 2 named Twice.", "Add Column > Invoke Custom Function: note the ribbon group and the dialog.",
                                      "Pick Twice, parameter column Price, OK."], "Default column name, step name, step formula, group, dialog screenshot.",
                  "analytics_studio/local_table_dialogs.py wording; tests/test_ux9_power_query.py; " + CLEAN + "."),
    "OI-134": _ui("sales.csv", [_load("sales.csv"), "Two pages and one bookmark. Insert > Buttons: Back, Bookmark, Blank; Navigator: Page, Bookmark.",
                                "Click and Ctrl+click each; try Back with no history; hide a page and add a tooltip and a drill-through page and look at the Page navigator.",
                                "Delete the bookmark and the page a button points to and click again.", "Screenshot the Action card."],
                  "What each click does, navigator entries, default button texts and glyphs, Action card labels.",
                  "tests/test_ux9_buttons.py; tools/daily/j_features.py F05."),
    "OI-226": _ui("sales.csv", [_load("sales.csv"), "Also load a customers table (CustomerID, Segment, Country) related many-to-one, and a products table with no relationship.",
                                "Make a chart of customers only and pick one Region in a sales slicer.", "Make a matrix with Segment from customers and a product column as values or columns."],
                  "Whether the large-table filter changes the customers-only chart; what the mixed matrix shows.", "analytics_studio/controller.py _star_visual_refusal; tests/test_ux12_store_tables.py."),
    "OI-228": _ui("sales.csv", [_load("sales.csv"), "A scatter chart (Region as Values, Sum of Amount on X and Y), a map, and a column chart with Channel as Small multiples.",
                                "For each: visual header, More options, Show as a table."],
                  "The column headers and their order, and how the rows are ordered, for each of the three.", "analytics_studio/controller.py _visual_table_columns; tests/test_ux12_store_refusals.py."),
    "OI-260": _ui("sales.csv", [_load("sales.csv"), "Scatter chart: X Sum of Qty, Y Sum of Amount, Values Region. Drag Product (text) into Size.",
                              "Map: Location Region. Drag Product into Bubble size."],
                  "What Size becomes (Count, Count (Distinct), or refused, with the wording).", "analytics_studio/controller.py _store_points_spec, visualScatterData."),
    "OI-272": _ui("sales.csv", [_load("sales.csv"), "Table: OrderID, Date (year only), Region, Qty and a measure Total = SUM(Amount). Add a calculated column Amount x 100.",
                              "Multi-row card: Region and the measure, then add Product.", "Make two bookmarks both named View and open a button's Action list."],
                  "Separators in the source and calculated number columns; the card rows; the two bookmark labels.", "analytics_studio/controller.py visualTableData; tests/test_ux14_panes.py."),
    # ---- OPEN rows that carry the tag
    "OI-292": _ui("sales.csv", [_load("sales.csv"), "Column chart: X-axis Date (date hierarchy), Y-axis Sum of Amount. Go to the Month level and screenshot the axis labels."],
                  "Whether a month reads Jan or January on the axis.", "date axis month labels; analytics_studio/drill.py."),
    "OI-286": _ui("sales.csv", [_load("sales.csv"), "Power Query: select Date, then a text column; screenshot the Add Column ribbon (groups and icons, From Text, From Date & Time, From Number).",
                  "Report: scatter chart X Sum of Qty, Y Sum of Amount, Values Region; zoom on one marker.", "Table: Region and Sum of Amount (not a measure).",
                  "Click a column of a column chart: look at the visual header and at the Drill through section of the visual pane."],
                  "Ribbon screenshot; marker ring or plain dot; whether the table sums have thousands separators; whether Drill through is hidden while the visual is selected and which icons its header has.", "analytics_studio/qml/ChartCard.qml; tools/daily journey pictures j04-j07."),
    "OI-046": _ui("text_types.csv", [PQ.format("text_types.csv"), "Select When (type Date): Add Column > Date > Age."], "Cells, type, column name, step name and formula (note today's date).",
                  "Transform > Date: Age (not built)."),
    "OI-100": _ui("durations.csv", [PQ.format("durations.csv"), "Add End - Start. Run Total Years, Total Minutes, Subtract, Multiply, Divide, the Statistics entries; "
                                    "on Start run Start of Day."], "Cells, column names, step names and formulas.", "rest of the Duration group (not built)."),
    "OI-121": _ui("sales.csv", [_load("sales.csv"), "Matrix: drag Date into Columns with Amount in Values.", "Repeat after a filter that leaves one month."],
                  "Which hierarchy level the columns show; any switch offered.", "matrix Columns date grouping; tests/test_ux9_report_canvas.py."),
    "OI-122": _item(DAX, "sales.csv", ["Run dax_OI-122.json with tools/pbi_probe.py (it makes and drops its scratch table Facts).",
                                        _load("sales.csv") + " Matrix: Rows Region, Values Region. Open the aggregation menu of the text field and list its entries.",
                                        "Add Amount to Values; pick Minimum, Maximum, Count (Distinct) in turn and read the column header each time.",
                                        "With Region on Rows: Filters pane, Region, filter type Top N, Top 2, By value Amount. Read the label of the By value field."],
                    "The four DAX answers, and the label texts of the aggregations and the Top N order-by.",
                    "matrix Values labels; DISTINCTCOUNT with a blank; tests/test_ux9_report_canvas.py.",
                    dax=["DISTINCTCOUNT(Facts[Note])", "DISTINCTCOUNTNOBLANK(Facts[Note])", "COUNTROWS(DISTINCT(Facts[Note]))",
                         "COUNTROWS(FILTER(DISTINCT(Facts[Note]), ISBLANK(Facts[Note])))"]),
    "OI-127": _ui("types_probe.csv", [PQ.format("types_probe.csv"), "Set Qty to Whole Number. Function (x as number) => x * 2.",
                                      "Invoke Custom Function, parameter column Qty. Then try a text column."],
                  "Accepted or the message, for both.", "Invoke Custom Function type refusal; tests/test_ux9_power_query.py."),
    "OI-129": _ui("sales.csv", [_load("sales.csv"), "Clustered column chart: X-axis Region, Y-axis Sum of Amount, Legend Channel, Tooltips well empty. Hover a bar.",
                                "Second chart: X-axis Region, Y-axis Sum of Amount and Sum of Qty, Legend empty, Tooltips well empty. Hover a bar.",
                                "Scatter chart: X Sum of Amount, Y Sum of Qty, Size Sum of Share, Legend Channel, Details Region. Hover a point."],
                  "Screenshot of the default hover popup: order, texts, number format.",
                  "hover popup layout; tests/test_ux8_chart_hover.py."),
    "OI-137": _ui("sales.csv", [_load("sales.csv"), "Region slicer on page 1; copy it and paste on page 2.", "Open View > Sync slicers; tick Visible on a third page."],
                  "The prompt shown on paste (text, default button), pane wording, whether Visible also ticks Sync.",
                  "paste gives unsynced slicer; tests/test_ux9_sync_slicers.py."),
    "OI-150": _ui("sales.csv", [_load("sales.csv"), "Clustered column chart: X-axis Region, Y-axis Sum of Amount. Visual header, More options, Export data: save the CSV.",
                                "Add a second chart and click one bar of the first; do the same with a line chart, a pie and a donut."],
                  "The CSV text (header names, number form, any extra lines) and the export options offered; a screenshot of the clicked chart "
                  "(what is marked, what is dimmed).",
                  "Export data file layout and the outline of the picked bar; tests/test_ux10_report_canvas.py."),
    "OI-156": _ui("keys_left.csv keys_right.csv", [_load("keys_left.csv"), _load("keys_right.csv"),
                  "Relate keys_left[Key] (one) to keys_right[Key] (many).", "Add a Table: keys_left[Name], then keys_right[Amount]."],
                  "The header text of the summed column, and whether a Total row shows before any setting is changed (screenshot).",
                  "header name and default Total of a related column; tests/test_ux10_model.py."),
    "OI-158": _ui("fn_names.csv", [PQ.format("fn_names.csv"),
                  "Define a custom function with two parameters: (a, b) => a & \"-\" & b (text).",
                  "Invoke it on First and Second columns: note which column the dialog preselects for the second parameter, then add a third parameter in the definition dialog."],
                  "The column the dialog preselects for the second parameter; the type a new parameter starts with in the definition dialog (screenshot).",
                  "second-parameter preselection and new-parameter type; tests/test_power_query_m_editor.py."),
    "CG-012": _ui("sales.csv", [_load("sales.csv"), "Add a slicer on Date and leave it at its default style.", "Add a second slicer on Date and switch it to Between."],
                  "Screenshot of the default style of a new Date slicer (list of dates, slider, or other) and how many dates a list would show.",
                  f"default style of a date slicer (list of 72 dates today); {CHART} slicer_S03; tests/test_ux6_slicer.py."),
    "OI-190": _ui("note.csv", [_load("note.csv"), "Load it unchanged. Card: Count of Note. Second card: Count (Distinct) of Note."],
                  "What each of the two cards shows. Rows: Paid, one plain space, empty.",
                  "whether a visual Count counts a plain-space cell and an empty cell; OPEN_ITEMS OI-190."),
    "OI-152": _ui("sales.csv", [_load("sales.csv"), "Table of Region and Sum of Amount. In Power Query add a row or rename a Region to =1+1, "
                                "one to @a and one to -x; in the table open More options, Export data.",
                                "Open the exported file in a text editor."],
                  "The exact text written for the three Region values (as typed, or with a leading apostrophe or tab).",
                  "whether Export data changes text that starts with = + - @ (the app writes it as it is); tests/test_ux13_visuals.py."),
    "OI-197": _ui("sales.csv", [_load("sales.csv"), "Add two slicers, Region and Product, and a table of Region, Product, Sum of Amount.",
                                "Pick Region = East in the first slicer and read the member list of the Product slicer."],
                  "Whether the Product slicer lists only the Products that exist for East, whether the blank Region row adds a blank member, "
                  "and what a member with no rows looks like (screenshot).",
                  "member list of a slicer beside another slicer on the same table (the app lists all members beside a large table); tests/test_ux11_store_relationship.py."),
    "OI-203": _ui("case_text.csv", [_load("case_text.csv"), "Table of Name and Sum of Amount. In the Filters pane add Name, Basic filtering, tick 'east' only.",
                                    "Repeat with Advanced filtering: Name is 'east'; then 'is any of' east."],
                  "Which rows stay (only row 1, or rows 1 to 3) for each of the three filters (screenshot).",
                  "case rule of the text filters is / is any of; tests/test_ux11_store_filters.py."),
    "OI-162": _ui("fn_names.csv", [PQ.format("fn_names.csv"),
                  "Add a Slicer and a column chart on two pages; add a bookmark after filtering.",
                  "In turn: pick a slicer value, drill down, click the bookmark, change the page; after each press Ctrl+Z once."],
                  "For each of the four actions: what Ctrl+Z takes back (screenshot before and after).",
                  "which view actions are undo steps; tests/test_ux10_undo.py."),
    "OI-300": _ui("sales.csv", [_load("sales.csv"), "Add a Gauge: Value Minimum of Qty (no Minimum, Maximum or Target typed in Format), then add Maximum of Amount to the Target value well.",
                  "Screenshot the gauge. Then remove the Target field and screenshot it again."],
                  "Both gauges: the number at the end of the arc (the default maximum) with the Target field, and without it; where the Target marker sits and its label.",
                  "gauge default maximum when Target is above it (controller.py gauge default_max, twice the value); OPEN_ITEMS OI-300; ux15_shots/ux15_5_charts2/ui/light/gauge_S04.png."),
    "OI-310": _ui("negative_slices.csv sales.csv", [_load("negative_slices.csv"), "Donut chart: Legend Category, Values Sum of Amount (total -200). Screenshot slices, legend and centre label. Repeat with a Pie chart.",
                  _load("sales.csv"), "Insert 7 visuals one after the other from the Visualizations pane (leave each where Power BI puts it); screenshot the page and note whether the 7th covers the first.",
                  "Add a Table visual (Region, Sum of Amount): open its More options and note whether Export data is offered or greyed.",
                  "Rename two visuals to 'Quarterly revenue by region and channel A' and '... channel B'; open Format > Edit interactions and read both names. "
                  "Add a column chart with data labels on and a long legend (Region by Product by Channel) that wraps; screenshot the legend against the plot."],
                  "Donut / pie: which slices are drawn for the negative Categories, legend entries, centre label text; the position of the 7th visual; whether Export data is greyed on a table; "
                  "how the two long names read in Edit interactions; whether the wrapped legend and data labels overlap the plot (screenshots).",
                  "donut / pie with negative values, the 7th New visual position, table Export data, Visual interactions names, wrapped legend; OPEN_ITEMS OI-310; briefs/UX16_1_findings.md F-charts-1,2,3,4,6,7."),
    "OI-311": _ui("sales.csv", [PQ.format("sales.csv"), "Apply three steps in turn (Remove Columns on Share, Rename Region to Area, Change Type on Qty). After each step read the status line text and the number of Applied steps.",
                  "Select the Qty column: read the Data Type box of the Transform tab. Select Region: read it again.",
                  "Close & Apply; on the Report view select the table in the Data pane and press Transform data (Home): screenshot the window title of the editor."],
                  "Status line wording against the Applied steps count (step N of M); the type shown in Data Type for each selected column; the editor window title (the query name or the report table name).",
                  "Power Query status line 'after step N', Data Type of the selected column, editor window title from the Navigator; OPEN_ITEMS OI-311; briefs/UX16_1_findings.md F-pq-3, F-pq-4."),
    "OI-312": _ui("sales.csv", [PQ.format("sales.csv"), "Select the Qty column and run a column step on it (Change Type to Decimal Number, then Rename to Quantity). After each step check whether the column is still selected "
                  "(highlighted header) and press a column command that needs a selection: note the message if any.",
                  "Home > Refresh Preview: read the status bar text; the query's first row is the header (Promote Headers applied by the load)."],
                  "Whether the column stays selected after each column step; the status bar text after Refresh Preview (does it mention headers).",
                  "column selection kept after a column step, status text after Refresh; OPEN_ITEMS OI-312; briefs/UX16_1_findings.md F-roundtrip-2, F-roundtrip-4."),
    "OI-313": _ui("sales.csv", [_load("sales.csv"), "Insert > Text box, type 'Hello'. Select it and read the Visualizations pane: are visual types offered; if one is, click Table and screenshot the result.",
                  "New measure: 'Total, East (2024) = SUM(sales[Amount])' and then 'Total (2024) = SUM(sales[Amount])': accepted or refused (screenshot of the message). "
                  "In the Name part, press Enter with the name selected.",
                  "Select a column chart; Format > General > Title: type 'Abc' in the Title text, press Escape, then click away."],
                  "Whether a text box offers visual types and what becomes of the typed text; whether a measure name with comma or parentheses is accepted and what Enter does in the name; "
                  "whether Escape reverts the Title text or keeps 'Abc'.",
                  "text box visual types, measure names with comma or parentheses, Escape in the Title field; OPEN_ITEMS OI-313; briefs/UX16_1_findings.md F-typing-2, F-typing-3, F-typing-4."),
    "OI-336": _ui("sales.csv", ["Home > Enter Data: a table with columns T (text 0.01:30:00, 1.03:00:00), N (1, 2, 3 left as type Any) and B (yes, no); load it and press Transform Data.",
                  "Change Type T to Time; delete the step. Set N to type Any, then change it to Text and note the Applied steps. Change B to True/False. Then load blanks.xlsx-style data with real date cells under a header row, Use First Row as Headers, Data Type > Date. Run Detect Data Type on a text column."],
                  "Cells or error text of each result, and the Applied steps with their M.",
                  "text to time, Changed Type on an Any column, the text no to logical, dates after promote, Detect Data Type; OPEN_ITEMS OI-336; briefs/UX17_1_findings.md."),
    "OI-337": _ui("numbers.csv", [PQ.format("numbers.csv"), "Add a row value 25 and 171 with Home > Enter Data if needed, then run Transform > Scientific > Factorial on them."],
                  "The two cells exactly as shown and their M.",
                  "display of large factorials; OPEN_ITEMS OI-337; briefs/UX17_1_findings.md."),
    "OI-338": _ui("sales.csv", [PQ.format("sales.csv"), "View > Schema View. Click Schema View again, then click another Applied step, then click Data Preview."],
                  "After each click: a screenshot of the editor.",
                  "leaving Schema View; OPEN_ITEMS OI-338; briefs/UX17_1_findings.md."),
    "OI-353": _ui("sales.csv", [_load("sales.csv"), 'Add a slicer on a text column with default settings. Click one value, then click a second value without Ctrl.'],
                  'Which values are selected after each click (screenshot).',
                  'slicer plain click; OPEN_ITEMS OI-353; briefs/UX17_2_findings.md.'),
    "OI-354": _ui("sales.csv", [_load("sales.csv"), 'Home > Enter Data: a second unrelated table. Select it in the Data pane, add an empty Clustered bar chart, then tick or drag a text column of sales.'],
                  'Whether the field is added, and any message.',
                  'adding a field of another table; OPEN_ITEMS OI-354; briefs/UX17_2_findings.md.'),
    "OI-355": _ui("sales.csv", [_load("sales.csv"), 'Build a stacked area, 100% stacked area, ribbon, line and clustered column, waterfall and funnel chart from one text and one number column, and hover a mark on each.'],
                  'Screenshot of each hover.',
                  'hover tooltips; OPEN_ITEMS OI-355; briefs/UX17_2_findings.md.'),
    "OI-356": _ui("sales.csv", [_load("sales.csv"), 'Add a scatter chart whose points sit close together, turn Category labels on.'],
                  'Screenshot: which labels are drawn.',
                  'colliding scatter labels; OPEN_ITEMS OI-356; briefs/UX17_2_findings.md.'),
    "OI-378": _ui("sales.csv", [_load("sales.csv"), 'In Power Query select a text column, Add Column > Extract > Text Before Delimiter; repeat for After and Between.'],
                  'Screenshot: the name of each new column.',
                  'new column names; OPEN_ITEMS OI-378.'),
    "OI-379": _ui("sales.csv", [_load("sales.csv"), 'Add a funnel with a category and two Values, then add a second category field; More options > Export data.'],
                  'The exported file: which columns it has.',
                  'export of a value the chart does not draw; OPEN_ITEMS OI-379.'),
    "OI-414": _ui("sales.csv", [_load("sales.csv"), 'Add a stacked column chart and a ribbon chart with many categories and large values, size them small and turn Data labels on; repeat with a value ending in a half of the display unit (1,125,000 in millions).'],
                  'Screenshot: which labels are drawn, where, and the shortened text of the half value.',
                  'stacked data labels that do not fit, and half rounding; OPEN_ITEMS OI-414; briefs/UX19_B3_review.log.'),
    "OI-420": _ui("sales.csv", ['Get data > Text/CSV: a file with an empty line before the header and after the last row; a text column with 3/2024, 6.0001 and the text null changed to Date, Date/Time and Time; Use First Row as Headers over 14:05, 12:00, 00:15, 08:30:15 and a date.', 'Custom Column with number and text branches, then Close & Apply; Demote headers, then Split Column on the number column.'],
                  'Screenshot of each preview, the header names, the column types and the values after Close & Apply.',
                  'the questions left from UX19.B4; OPEN_ITEMS OI-420.'),
    "OI-500": _ui("sales.csv", [_load("sales.csv"), 'In Power Query add a Custom Column `if [<a number column>] > 1 then "x" else 2`, then look at the column header icon and at how numbers are aligned in this and in a whole number column.'],
                  'Screenshot: both column headers and the cells.',
                  'header icon of an Any column, alignment of numbers in the preview; OPEN_ITEMS OI-500.'),
    "OI-432": _item(M, "types_probe.csv", ["Run query_OI-432.m with tools/m_oracle_diff.py; row 2 holds a real error value in Amount_1. It returns each row's four statistics or the error message."],
                    "For every row and statistic the value, or its error message, exactly.",
                    "Add Column > Statistics over an error cell; OPEN_ITEMS OI-432.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let t = #table({"Amount_1", "Qty"}, {{5, 10}, {error "Cannot convert value five", 7}}),\n'
                          '    stats = {List.NonNullCount, each List.Count(List.Distinct(_)), List.Median, List.Min},\n'
                          '    one = (r, f) => let x = try f({r[Amount_1], r[Qty]}) in if x[HasError] then x[Error][Message] else x[Value]\n'
                          'in List.Transform(Table.ToRecords(t), (r) => List.Transform(stats, (f) => one(r, f)))'),
    "OI-453": _ui("sales.csv", [_load("sales.csv"), "Make a date/time column, add a pie chart with it as Legend, then a column chart with it as Legend."],
                  "Screenshot of both legends: the full date/time, or a date hierarchy level.",
                  "date/time Legend on a pie and a column chart; OPEN_ITEMS OI-453."),
    "OI-442": _ui("sales.csv", [_load("sales.csv"), "Add a clustered column chart with a Legend field; open Format visual, Legend, Position.",
                                "In Power Query, right-click a text column, Change Type, Text, and read the Applied steps.",
                                "Add a text column holding 0.01:30:00 and change its type to Time."],
                  "The list of legend positions (screenshot); whether a step was added for Text on a text column; what the Time cell shows.",
                  "legend positions, a same-type Change Type, Time of a duration text; OPEN_ITEMS OI-442; briefs/UX20_A1_sorted.md."),
    "OI-417": _item(DAX, "sales.csv", ["Run dax_OI-417.json with tools/pbi_probe.py (it makes and drops its scratch table Facts)."],
                    "Each expression and its answer exactly as returned (or the error text).",
                    "ISINT64 / ISDOUBLE of COALESCE and IFERROR over an integer sum; OPEN_ITEMS OI-417.",
                    dax=['IF(ISINT64(COALESCE(IFERROR(SUMX(Facts, Facts[Quantity]), "x"), 0.5)), 71, 72)']
                        + [f"{test}(COALESCE({inner}, {last}))" for test in ("ISINT64", "ISDOUBLE")
                           for inner in ('IFERROR(SUMX(Facts, Facts[Quantity]), "x")', "IFERROR(SUMX(Facts, Facts[Quantity]), 0.5)",
                                         "SUMX(Facts, Facts[Quantity])")
                           for last in ("0.5", "2.5")]),
    "OI-636": _ui("sales.csv", [_load("sales.csv"), "With Enter Data make a column of type Percentage holding 0.05, 0.1 and 0.2. Add a Table with it and a Between slicer on it.",
                                "Read the two boxes of the slicer, then type 5 and 20 into them."],
                  "What the two boxes show before typing and which rows the table keeps after it.",
                  "a Between slicer on a percentage column; OPEN_ITEMS OI-636."),
    "OI-713": _ui("sales.csv", ["Get data > Text/CSV sales.csv. Add the measure AllR = CALCULATE(SUM(sales[Amount]), ALL(sales[Region])), a column chart with Product and AllR, and a slicer on Region with one region picked.",
                                "Add a Table with Product and the measure Q2 = CALCULATE(SUM(sales[Amount]), sales[Qty] = 2)."],
                  "The products and values shown in the chart and in the table.",
                  "which groups a visual shows; OPEN_ITEMS OI-713."),
    "OI-429": _ui("sales.csv", ['Get data > Text/CSV, leave one cell of a number column empty, Change type on that column, Close & Apply.', 'In the Filters pane pick Advanced filtering, "is", and type (Null) in the box; then try the same value from the Basic filtering list.'],
                  'Screenshot of the filter card and the visual after each of the two.',
                  'a typed (Null) in a number filter; OPEN_ITEMS OI-429.'),
    "OI-322": _item(M, "types_probe.csv", ["After 2027-01-01 run query_OI-322.m with tools/m_oracle_diff.py."],
                    "The answer exactly as returned (date or error text), and the day of asking.",
                    "whether a year-less date text gets the current year or a fixed one; OPEN_ITEMS OI-322.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'List.Transform({"Jan 5"}, each try Table.TransformColumnTypes(#table({"a"}, {{_}}), '
                          '{{"a", type date}}){0}[a])'),
    "OI-374": _item(M, "types_probe.csv", ["After 2027-01-01 run query_OI-374.m with tools/m_oracle_diff.py."],
                    "The six answers exactly as returned (date or error text), and the day of asking.",
                    "the year a year-less date text gets (also OI-322); OPEN_ITEMS OI-374.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'List.Transform({"Jan 5", "1.5", "1,5", "5 5", "1/2", "2.5"}, each try Table.TransformColumnTypes(#table({"a"}, {{_}}), '
                          '{{"a", type date}}){0}[a])'),
    "OI-512": _item(DAX, "sales.csv", [
        "tools/dax_ask.py takes {\"facts_tables\": {name: rows}, \"items\": [{\"id\", \"expr\", \"facts\"}]}: put the expressions of dax_OI-512.json into that form with the rows below, one table per name, and run it.",
        "Expressions 1 to 5 use the Facts rows (Sales, Quantity, Region, Note): "
        "(10.5,2,East,Paid) (20,3,West,Free) (-1.5,1,East,Paid) (3,4,North,Late) (0,0,West,Paid) (2.5,5,East,Free).",
        "Expression 6 uses the rows (5,1,East,Paid) (5,2,East,Paid) (5,2,East,Paid) (7,3,West,Paid) (7,3,West,Paid) (8,4,North,blank) (2,5,East,Late) (2,5,West,Late).",
        "Expressions 7 and 8 use the default Facts table of tools/dax_oracle_diff.py."],
                    "Each expression and its answer exactly as returned (or the error text).",
                    "other loops beside a cleared group key, CONCATENATEX walk order; OPEN_ITEMS OI-512.",
                    dax=['CONCATENATEX(SUMMARIZE(Facts,Facts[Note],Facts[Sales],"s",' + f + '(VALUES(Facts[Quantity]),CALCULATE(COUNTROWS(Facts),ALL(Facts[Sales])))),'
                         'IF(ISBLANK([s]),"b",[s]),"|",Facts[Note],ASC,Facts[Sales],ASC)'
                         for f in ("COUNTAX", "PRODUCTX", "MEDIANX", "GEOMEANX", "CONCATENATEX")]
                        + ['CONCATENATEX(SUMMARIZECOLUMNS(Facts[Quantity],"s",CONCATENATEX(VALUES(Facts[Region]),1,"")),Facts[Quantity]&":"&[s],",")',
                           'CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",CONCATENATEX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts)),"-")),Facts[Note]&":"&[s],",")',
                           'CONCATENATEX(VALUES(Facts[Region]),CONCATENATEX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Quantity]),CALCULATE(SUM(Facts[Quantity]),'
                           'ALL(Facts[Note])))),[s],"-",Facts[Note],ASC),"|",Facts[Region],ASC)']),
    "OI-513": _item(M, "types_probe.csv", ["Run query_OI-513.m with tools/m_oracle_diff.py; it returns the three results, each cell or its error message."],
                    "Per item: every cell's value or error message, exactly.",
                    "Split, Demote + Promote + Merge and the error text after Demote headers; OPEN_ITEMS OI-513.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let t = Table.DemoteHeaders(#table(type table [n = Int64.Type, s = text], {{12, "ab cd"}})),\n'
                          '    split = Table.SplitColumn(t, "Column1", Splitter.SplitTextByDelimiter("1"), {"A", "B"}),\n'
                          '    merge = Table.CombineColumns(Table.DemoteHeaders(Table.PromoteHeaders(t)), {"Column1", "Column2"}, Combiner.CombineTextByDelimiter("-"), "M"),\n'
                          '    text = Table.TransformColumns(Table.DemoteHeaders(#table(type table [v = any], {{true}, {#datetime(2024,1,5,13,30,0)}})), {{"Column1", Text.Upper, type text}}),\n'
                          '    cells = (t as table) => List.Transform(Table.ToRows(t), (row) => List.Transform({0..List.Count(row) - 1}, (i) =>\n'
                          '        let r = try row{i} in if r[HasError] then r[Error][Message] else r[Value]))\n'
                          'in {try cells(split), try cells(merge), try cells(text)}'),
    "OI-519_1": _item(M, "types_probe.csv", ["Run query_OI-519_1.m with tools/m_oracle_diff.py; it returns every cell of c or its error message."],
                    "Every cell of c with its type, or its error message, exactly.",
                    "Replace Values on an appended mixed column; OPEN_ITEMS OI-519.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let m = Table.AddColumn(#table(type table [a = Int64.Type], {{1}, {5}}), "c", each if [a] > 1 then "x" else 2),\n'
                          '    o = #table(type table [a = Int64.Type, c = text], {{20, "2"}}),\n'
                          '    r = Table.ReplaceValue(Table.Combine({m, o}), "2", "z", Replacer.ReplaceValue, {"c"})\n'
                          'in List.Transform(r[c], each let v = try _ in if v[HasError] then v[Error][Message] else {v[Value], Value.Is(v[Value], type number)})'),
    "OI-519_2": _item(M, "types_probe.csv", ["Run query_OI-519_2.m with tools/m_oracle_diff.py; it returns every cell of c or its error message."],
                    "Every cell of c with its type, or its error message, exactly.",
                    "Uppercase on an appended mixed column; OPEN_ITEMS OI-519.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let m = Table.AddColumn(#table(type table [a = Int64.Type], {{1}, {5}}), "c", each if [a] > 1 then "x" else 2),\n'
                          '    o = #table(type table [a = Int64.Type, c = text], {{20, "y"}}),\n'
                          '    r = Table.TransformColumns(Table.Combine({m, o}), {{"c", Text.Upper, type text}})\n'
                          'in List.Transform(r[c], each let v = try _ in if v[HasError] then v[Error][Message] else {v[Value], Value.Is(v[Value], type number)})'),
    "OI-519_3": _item(M, "types_probe.csv", ["Run query_OI-519_3.m with tools/m_oracle_diff.py; it returns every cell of c or its error message."],
                    "Every cell of c with its type, or its error message, exactly.",
                    "Replace Values after an M script step on a mixed column; OPEN_ITEMS OI-519.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let m = Table.AddColumn(#table(type table [a = Int64.Type, k = text], {{1, "p"}, {5, "q"}}), "c", each if [a] > 1 then "x" else 2),\n'
                          '    r = Table.ReplaceValue(Table.SelectRows(m, each true), "2", "z", Replacer.ReplaceValue, {"c"})\n'
                          'in List.Transform(List.Combine(Table.ToRows(Table.RemoveColumns(r, {"a"}, MissingField.Ignore))), each let v = try _ in if v[HasError] then v[Error][Message] else {v[Value], Value.Is(v[Value], type number)})'),
    "OI-519_4": _item(M, "types_probe.csv", ["Run query_OI-519_4.m with tools/m_oracle_diff.py; it returns every cell of c or its error message."],
                    "Every cell of c with its type, or its error message, exactly.",
                    "Replace Values after Pivot with Max over a mixed column; OPEN_ITEMS OI-519.",
                    query='// ' + PACK + ' is not read: the query builds its own rows\n'
                          'let m = Table.AddColumn(#table(type table [a = Int64.Type, k = text], {{1, "p"}, {5, "q"}}), "c", each if [a] > 1 then "x" else 2),\n'
                          '    r = Table.ReplaceValue(Table.Pivot(Table.SelectColumns(m, {"k", "c"}), {"p", "q"}, "k", "c", List.Max), "2", "z", Replacer.ReplaceValue, {"p", "q"})\n'
                          'in List.Transform(List.Combine(Table.ToRows(Table.RemoveColumns(r, {"a"}, MissingField.Ignore))), each let v = try _ in if v[HasError] then v[Error][Message] else {v[Value], Value.Is(v[Value], type number)})'),
    "OI-483": _ui("sales.csv", [_load("sales.csv"), "Change the type of Region to Whole Number (the cells become errors). Fill > Down on Region, then Remove Rows > Remove Duplicates on Region."],
                  "The rows left, or the error message.", "whether the large table may answer Remove duplicates on failed cells; OPEN_ITEMS OI-483."),
    "OI-525": _ui("sales.csv", [_load("sales.csv"), "Page 2: put Product in the Drill through well. Page 1: clustered column chart with Region and Channel on the axis, Amount on values, Expand all.",
                   "Add a slicer on Product to page 1. Right-click one bar, Drill through, Page 2; read the Filters pane. Repeat with Keep all filters off.",
                   "Add an Amount-free text value (Blank) to one Region cell, pick (Blank) in a Region slicer and drill through."],
                  "The Filters pane of page 2 (which fields, which words) and the card total, with Keep all filters on and off.",
                  "Which fields drill through carries and lists; OPEN_ITEMS OI-525."),
    "OI-565": _ui("sales.csv", [_load("sales.csv"), "Stacked column chart: X-axis Region, Legend Channel, Values Amount; a card with Amount beside it. Click one segment and read the card.",
                                "Second chart: clustered column, X-axis Region, Small multiples Channel. Click one bar in one panel and read the card."],
                  "The card total after each click.", "whether a click also filters by the legend or panel value; OPEN_ITEMS OI-565."),
    "OI-566": _ui("sales.csv", [_load("sales.csv"), "Page 2: put Product in the Drill through well. Page 1: clustered column chart with Region on the axis (no Product), Amount on values.",
                                "Right-click one bar and open the menu."],
                  "Screenshot of the menu and any message about drill through.", "the wording when no page takes the point; OPEN_ITEMS OI-566."),
    "OI-567": _ui("sales.csv", [_load("sales.csv"), "New measure A = ISINTEGER(IF(TRUE(),1,ERROR(\"c\"))), show it in a card.",
                                "New measure B = IF(TRUE(),1,2+IF(\"abc\",4,3)), show it in a card.",
                                "New measure C = ISINTEGER(IF(TRUE(),1,IF(TRUE(),CONTAINSSTRING(\"a\",\"a\"),\"t\"))), show it in a card."],
                  "The value or the error message of each card.", "whether a part that is not taken can still fail the measure; OPEN_ITEMS OI-567."),
    "OI-603": _ui("sales.csv", [_load("sales.csv"), "Clustered column chart with Region and Product on the axis, Amount on values, and a card of SUM(Amount). Expand all, click one bar, then Drill up.",
                                "Page 2: put only Region in the Drill through well. Page 1, expanded chart: right-click one bar and open the menu."],
                  "The card after Drill up and whether a bar is still highlighted; a screenshot of the right-click menu.", "whether a drill step clears the pick and whether a Region-only page is offered; OPEN_ITEMS OI-603."),
    "OI-586": _ui("sales.csv", [_load("sales.csv"), "Slicer on Amount, style Between, and a card of SUM(Amount). Set a range, then add a visual level filter on the slicer on Region (one region).",
                                "Then set another range."],
                  "The card before the filter, after adding it, and after the second range.", "whether a Between slicer's own visual filter limits the other visuals; OPEN_ITEMS OI-586."),
    "OI-610": _ui("text_types.csv", [_load("text_types.csv"), "In Power Query set Amount to Whole Number, When to Date and Flag to True/False.",
                                   "On each of those three columns apply Trim, Split by delimiter, Merge with Code, UPPERCASE, Extract first 2 characters; then Unpivot Amount and Flag, and Remove Duplicates and a filter on a column holding errors.",
                                   "Unpivot a whole-number and a text column, then Replace Values 5 with 50 on Value."],
                  "Each step's result cells, the column type after it, and any error message.", "what a text command does on a typed column; OPEN_ITEMS OI-610."),
    "OI-595": _ui("sales.csv", [_load("sales.csv"), "Column chart of SUM(Amount) by Region then Product (a hierarchy) with a visual level Top 2 on Product by SUM(Amount); drill into one region.",
                                "Matrix with Rows Product, the same Top 2, and a measure CALCULATE(SUM(sales[Amount]), ALL(sales[Product])), row subtotals on."],
                  "The products shown after the drill, and every cell and total of the matrix.", "whether Top N ranks the drilled rows and whether ALL() ignores a visual Top N; OPEN_ITEMS OI-595."),
    "OI-626": _ui("sales.csv", [_load("sales.csv"), "In Power Query, add a column holding 1234567890123456789, 0.0000001234 and 0.12345678901234567 typed as Decimal Number and a date/time 2026-01-05 08:30:00.250, then change both columns to Text."],
                  "The text of every cell.", "Power BI's text form of extreme numbers and fractional seconds; OPEN_ITEMS OI-626."),
    "OI-637": _ui("sales.csv", [_load("sales.csv"), "Column chart of SUM(Amount) by Product with Region as Small multiples; add a visual level Top 2 on Product by SUM(Amount)."],
                  "The products and values shown in each small multiple.", "whether Top N ranks inside each small multiple or over the whole visual; OPEN_ITEMS OI-637."),
    "OI-655": _ui("sales.csv", [_load("sales.csv"), "Load sales.csv a second time. In Power Query set Amount to Whole Number in one table and to Text in the other, then Merge Queries on Amount (left outer).",
                                "Repeat with a Date key on one side and a Date/Time key on the other."],
                  "Whether Merge refuses (the message) or which rows come back matched.", "whether a Merge of keys of different types is refused; OPEN_ITEMS OI-655."),
    "OI-702": _ui("sales.csv", [_load("sales.csv"), "With Enter Data make a table of Region (A, B, C), Channel (x, y) and Amount, two rows per Region and Channel, with every Amount of Region C blank.",
                                "Column chart: Channel on the axis, sum of Amount on values, Region as Small multiples.",
                                "Then add a visual level filter Top 1 on Channel by Amount."],
                  "The small multiples shown before and after the Top N filter, and whether a panel for C is there.",
                  "whether a small multiple whose values are all blank is listed; OPEN_ITEMS OI-702."),
    "OI-704": _ui("sales.csv", [_load("sales.csv"), "With Enter Data make a table with one column holding the cell 0.1000000000000000000001.",
                                "Set the column to Decimal Number, then to Text."],
                  "The text shown after the second change.", "the text of a long decimal; OPEN_ITEMS OI-704."),
    "OI-709": _ui("sales.csv", [_load("sales.csv"), "With Enter Data make a table with a Date/time column and a Time column, each with one blank cell, and a number column.",
                  "Draw one column chart per column with the number as Y-axis and open Show as table on each."],
                  "The label of the blank category in both tables.", "the label of a blank Date/time and Time category; OPEN_ITEMS OI-709."),
    "OI-710": _ui("sales.csv", [_load("sales.csv"), "With Enter Data make a text column holding 2026-01-05 08:30:00+04:00, change it to Date/Time/Timezone, then change it to Date."],
                  "The cell and any error text.", "Change Type to Date on a date/time with a time zone; OPEN_ITEMS OI-710."),
    "OI-678": _ui("sales.csv", [_load("sales.csv"), "In Power Query use Group By: Sum of a whole-number column.",
                                "Apply and open the column's data type."],
                  "The data type shown for the total column.", "the type of a Group By Sum total; OPEN_ITEMS OI-678."),
    "OI-720": _ui("text_records.xml", [_load("text_records.xml") + " (XML)."],
                  "The columns, rows and any error text.", "what an XML file with two text-only records loads; OPEN_ITEMS OI-720."),
    "OI-734": _ui("sales.csv", [_load("sales.csv"),
                  "Add Custom Column named c, type Any: a number on some rows and a text on the others.",
                  "Make a Reference query. In the query and in the Reference run Trim on c, then Uppercase on c (separately), and Apply."],
                  "Every cell of c, the data type of c and any error text, in both queries.",
                  "what the text commands do with a mixed column and in a Reference; OPEN_ITEMS OI-734."),
    "OI-560": _ui("sales.csv", [_load("sales.csv"),
                  "In Power Query, set one column to type Date, select it and a text column, and run Merge Columns with a comma."],
                  "The M of the step in the formula bar and the text of every merged cell.",
                  "how a Date column is written by Merge Columns; OPEN_ITEMS OI-560."),
    "OI-619": _ui("year_blank_dates.csv", [
                  _load("year_blank_dates.csv") + " When is Date; some cells are blank.",
                  "Clustered column chart: X-axis When (the field itself, not its Date Hierarchy), Y-axis Sum of Amount. Change no axis setting.",
                  "Then remove the rows with a blank When in Power Query, Apply, and look at the same chart again."],
                  "Both times: a screenshot, the X-axis type, and whether the points or labels are days, months or another grain; where the blank dates are drawn.",
                  "the grain of a date axis over one year of dates that has blank dates; OPEN_ITEMS OI-619."),
    "OI-745": _ui("sales.csv", [_load("sales.csv"),
                  "Add a column of names with upper case, lower case and accented letters.",
                  "In the filter pane filter it with 'is' for a lower-case spelling, then with 'is not'."],
                  "The rows kept by each filter.", "whether text filters ignore case; OPEN_ITEMS OI-745."),
    "OI-746": _ui("sales.csv", [_load("sales.csv"),
                  "Add a true/false column whose cells are all TRUE.",
                  "In Power Query run Replace Values, TRUE with false."],
                  "The text of every cell after the step.", "how a replaced true/false cell is spelled; OPEN_ITEMS OI-746."),
    "OI-715": _ui("sales.csv", ["Get data > Blank query > Advanced Editor: = #table({\"Category\", \"Amount\"}, {{1, 3}, {\"1\", 4}, {\"x\", 5}}); set Amount to whole number, leave Category as Any; Close & Apply.",
                              "Clustered column chart: X-axis Category, Y-axis Sum of Amount. Then a slicer on Category."],
                  "The data type of Category in the model, and whether 1 shows once (7) or twice (3 and 4) in the chart and the slicer.",
                  "a number and a text that read the same in one column; OPEN_ITEMS OI-715."),
    "OI-750": _ui("sales.csv", [_load("sales.csv"), "Home > Transform data: add a custom column Empty = null, type Text; Close & Apply.",
                              "Clustered column chart: X-axis Region, Legend Empty, Y-axis empty. Change it to a stacked column chart.",
                              "Then the same two charts with Legend Channel, and again after blanking some Channel cells."],
                  "For each chart: what is drawn (bars and their heights, or nothing), and the legend shown.",
                  "chart with a Legend and no value field; OPEN_ITEMS OI-750."),
    "OI-767": _ui("sales.csv", [_load("sales.csv"),
                  "Add a text column with 0.1234567890123456, -0, 0, and date/times with a .5 and a .025 second fraction.",
                  "Set it to Decimal number (date/times: Date/Time), then to Text; put the number column in a slicer."],
                  "The text of every cell after each step and the slicer's items.", "the text of long decimals, second fractions and -0; OPEN_ITEMS OI-767."),
    "OI-789": _ui("sales.csv", [_load("sales.csv"),
                  "Get data > Blank query > Advanced Editor: = #table({\"d\"}, {{#date(9, 6, 1)}}); set d to Text; Close & Apply."],
                  "The text of the cell.", "what text Power BI writes for #date(9,6,1) changed to text; OPEN_ITEMS OI-789."),
    "OI-808": _ui("sales.csv", [_load("sales.csv"),
                  "With Enter Data make Customers (ID, Segment): C1 Retail, C2 Trade, C3 with an empty Segment; and Orders (CustomerID, Amount): C1 10, C2 20, C3 5, C9 40, one blank CustomerID with 80.",
                  "Relate Customers[ID] to Orders[CustomerID] (one to many). Add a clustered column chart (X-axis Segment, Y-axis Sum of Amount) and a matrix (Rows Segment, Values Sum of Amount)."],
                  "For the chart and the matrix: every blank item, its label and value.",
                  "whether an empty cell and the unmatched keys are one blank item or two; OPEN_ITEMS OI-808."),
}


# ---- reading OPEN_ITEMS.md ------------------------------------------------------------------------------------------

def rows(text: str) -> list[dict]:
    """The rows that need a Power BI answer, in file order."""
    found = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) < 5 or not re.fullmatch(r"[A-Z]+-\d+", cells[0]):
            continue
        ident, status, what = cells[0], cells[-1], " | ".join(cells[2:-2])
        if status.startswith(TAG):
            group = "parked"
        elif status.startswith("OPEN") and TAG in status + what and ident not in NOT_A_QUESTION:
            group = "open-tagged"
        else:
            continue
        found.append({"id": ident, "group": group, "what": what, "status": status})
    return found


def keys_of(row: dict) -> list[str]:
    """<id>, or <id>_1, <id>_2 ... when the row numbers its questions."""
    text = f"{row['what']} {row['status']}"
    numbers = []
    while f"({len(numbers) + 1})" in text:
        numbers.append(len(numbers) + 1)
    return [f"{row['id']}_{n}" for n in numbers] if len(numbers) > 1 else [row["id"]]


def answer_file(key: str) -> str:
    return f"tests/pbi_answers_ux9_{key}.json"


def missing(found: list[dict]) -> list[str]:
    return [key for row in found for key in keys_of(row) if key not in ITEMS]


def _question(row: dict, key: str) -> str:
    text = row["what"]
    if row["status"] not in (TAG, "OPEN") and row["status"].startswith(TAG):
        text += f" -- {row['status']}"
    if key == row["id"]:
        return text
    number = int(key.rsplit("_", 1)[1])
    match = re.search(rf"\({number}\)\s*(.*?)(?=;?\s*\({number + 1}\)|\. None of|$)", text)
    return match.group(1).strip() if match else text


def items(found: list[dict]) -> list[dict]:
    out = []
    for row in found:
        for key in keys_of(row):
            if key not in ITEMS:
                continue
            spec = ITEMS[key]
            out.append({"id": key, "row": row["id"], "group": row["group"], "kind": spec["kind"], "question": _question(row, key),
                        "data": spec["data"], "steps": spec["steps"], "capture": spec["capture"], "answer_file": answer_file(key),
                        "changes": spec["changes"],
                        **({"query_file": f"query_{key}.m"} if "query" in spec else {}),
                        **({"dax_file": f"dax_{key}.json"} if "dax" in spec else {})})
    return out


def _steps_md(listed: list[dict]) -> str:
    lines = ["# Power BI answer check: steps", "",
             f"Nothing here has been run. Replace {PACK} in the .m files with this folder as Power BI sees it.",
             "Never save the Power BI project. Save each answer as the named file: "
             '{"id": ..., "powerbi_version": ..., "captured": "YYYY-MM-DD", "answer": ...}.']
    for item in listed:
        lines += ["", f"## {item['id']} ({item['kind']}, {item['group']})", item["question"], "",
                  f"Data: {', '.join(item['data'])}"]
        extra = item.get("query_file") or item.get("dax_file")
        if extra:
            lines.append(f"Query: {extra}")
        lines += [f"{n}. {step}" for n, step in enumerate(item["steps"], 1)]
        lines += [f"Capture: {item['capture']}", f"Answer file: {item['answer_file']}", f"Then changes: {item['changes']}"]
    return "\n".join(lines) + "\n"


def build(out: Path, text: str) -> list[dict]:
    out = out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise ValueError(f"--out must be outside the repository: {out}")
    listed = items(rows(text))
    files: dict[str, bytes] = {name: DATA[name]() for name in sorted({n for item in listed for n in item["data"]})}
    for item in listed:
        spec = ITEMS[item["id"]]
        if "query" in spec:
            files[item["query_file"]] = (spec["query"] + "\n").encode("utf-8")
        if "dax" in spec:
            files[item["dax_file"]] = (json.dumps(spec["dax"], indent=1) + "\n").encode("utf-8")
    files["steps.md"] = _steps_md(listed).encode("utf-8")
    files["manifest.json"] = (json.dumps({"items": listed}, indent=1) + "\n").encode("utf-8")
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_bytes(content)
    return listed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--build", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    text = OPEN_ITEMS.read_text(encoding="utf-8")
    found = rows(text)
    absent = missing(found)
    if args.check:
        parked = sum(r["group"] == "parked" for r in found)
        print(f"rows: {parked} parked ({TAG} status), {len(found) - parked} open-tagged; items: {len(items(found))}")
        if absent:
            print("NO ENTRY in tools/pbi_answer_pack.py for: " + ", ".join(absent))
        return 1 if absent else 0
    if args.list:
        for item in items(found):
            print(f"{item['id']}\t{item['kind']}\t{item['answer_file']}")
        return 0
    if args.out is None:
        parser.error("--build needs --out <folder>")
    if absent:
        print("not built, no entry for: " + ", ".join(absent))
        return 1
    print(f"built {len(build(args.out, text))} items into {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
