"""Excel.Workbook review fixes (brief XL2a_fix1, review of bf454dc). Each test is a finding of that review and fails on
bf454dc. Workbooks are built here with the standard library (no files on disk); expected texts are Power BI's
(measured by the reviewer on synthetic workbooks of the same shape) or the engine gap text. Finding 2 (parse in one
pass) is tested by counting cells at open time, before any Data is read.
"""
from __future__ import annotations

import io
import warnings
import zipfile

import pytest

from analytics_studio.m_engine import excel_workbook as X
from analytics_studio.m_engine import stdlib
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
REL_WS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
REL_TBL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/table"
REL_OFF = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_STY = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
REL_SST = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
REL_HL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
GAP = "is not supported by this engine yet"


def _rels(items: list) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{g}"{m}/>' for i, t, g, m in items)
    return f'<Relationships xmlns="{PKG}">{body}</Relationships>'


def make_xlsx(sheets: list, defined: str = "", styles: str = "", sst: str = "", tables: dict = None,
              sheet_rels: dict = None, dup_part: str = "") -> bytes:
    """sheets: [(name, body xml)]; tables: {sheet index: [table xml]} (table k is xl/tables/table<k>.xml, numbered in
    order); sheet_rels: {sheet index: [(id, type, target, mode attr)]} extra relationships of a sheet."""
    tables = tables or {}
    sheet_rels = sheet_rels or {}
    parts = {}
    wb_sheets = "".join(f'<sheet name="{name}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, (name, _) in enumerate(sheets))
    dn = f"<definedNames>{defined}</definedNames>" if defined else ""
    parts["xl/workbook.xml"] = f'<workbook {NS}><sheets>{wb_sheets}</sheets>{dn}</workbook>'
    wb_rels = [(f"rId{i + 1}", REL_WS, f"worksheets/sheet{i + 1}.xml", "") for i in range(len(sheets))]
    if styles:
        wb_rels.append(("rIdS", REL_STY, "styles.xml", ""))
        parts["xl/styles.xml"] = styles
    if sst:
        wb_rels.append(("rIdT", REL_SST, "sharedStrings.xml", ""))
        parts["xl/sharedStrings.xml"] = sst
    parts["xl/_rels/workbook.xml.rels"] = _rels(wb_rels)
    parts["_rels/.rels"] = _rels([("r1", REL_OFF, "xl/workbook.xml", "")])
    table_no = 0
    for i, (_, body) in enumerate(sheets):
        parts[f"xl/worksheets/sheet{i + 1}.xml"] = f"<worksheet {NS}>{body}</worksheet>"
        rels = list(sheet_rels.get(i, []))
        for k, tx in enumerate(tables.get(i, [])):
            table_no += 1
            rels.append((f"rT{k + 1}", REL_TBL, f"../tables/table{table_no}.xml", ""))
            parts[f"xl/tables/table{table_no}.xml"] = tx
        if rels:
            parts[f"xl/worksheets/_rels/sheet{i + 1}.xml.rels"] = _rels(rels)
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in parts.items():
                zf.writestr(name, data)
            if dup_part:
                zf.writestr("xl/worksheets/sheet1.xml", dup_part)  # a duplicate member name
    return buf.getvalue()


def _col_name(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def cell(ref: str, value=None, kind: str = "n", style: int = 0) -> str:
    s = f' s="{style}"' if style else ""
    if value is None:
        return f'<c r="{ref}"{s}/>'
    if kind == "str":
        return f'<c r="{ref}"{s} t="inlineStr"><is><t>{value}</t></is></c>'
    return f'<c r="{ref}"{s}><v>{value}</v></c>'


def sheet_data(rows: dict, dimension: str = "") -> str:
    """rows: {row number: [cell xml]}"""
    dim = f'<dimension ref="{dimension}"/>' if dimension else ""
    body = "".join(f'<row r="{r}">{"".join(cells)}</row>' for r, cells in sorted(rows.items()))
    return f"{dim}<sheetData>{body}</sheetData>"


def _file_contents(data: bytes):
    return stdlib._native((("path", False),), lambda p: V.Binary(data))


def run(monkeypatch, data: bytes, expr: str) -> str:
    monkeypatch.setitem(stdlib.GLOBALS, "File.Contents", _file_contents(data))
    return evaluate_to_text(expr)


WB = 'Excel.Workbook(File.Contents("x"), true)'
NOHDR = 'Excel.Workbook(File.Contents("x"))'


# ---- 1. memory: no grid is built when the cell budget is exceeded; row and column caps ----------------------------

def test_dimension_grid_is_refused_before_it_is_built(monkeypatch) -> None:
    # finding 1: dimension A1:XFD2000 with 2 cells would build 32 million cells; refused before any allocation
    monkeypatch.setattr(X, "MAX_CELLS", 1000)

    def no_grid(*args):
        raise AssertionError("grid built")

    monkeypatch.setattr(X, "_pos_of", no_grid)
    data = make_xlsx([("S", sheet_data({1: [cell("A1", "a", "str"), cell("B1", 1)]}, "A1:XFD2000"))])
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])')
    assert out == "ERR:Expression.Error: The Excel source exceeds the 1,000-cell limit.", out


def test_name_grid_is_refused_before_it_is_built(monkeypatch) -> None:
    # finding 1: a defined name over the whole sheet grid is refused before any allocation
    monkeypatch.setattr(X, "MAX_CELLS", 1000)

    def no_grid(*args):
        raise AssertionError("grid built")

    monkeypatch.setattr(X, "_pos_of", no_grid)
    # the used range itself is the whole grid (a cell at XFD1048576); the name is clipped to it, so it is that size
    data = make_xlsx([("S", sheet_data({1: [cell("A1", 1)], 1048576: [cell("XFD1048576", 1)]}))],
                     defined='<definedName name="Big">S!$A$1:$XFD$1048576</definedName>')
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="Big",Kind="DefinedName"]}[Data])')
    assert out == "ERR:Expression.Error: The Excel source exceeds the 1,000-cell limit.", out


def test_row_and_column_caps_are_gaps(monkeypatch) -> None:
    # finding 1: a cell past row 1,048,576 or column 16,384 is the engine gap, not a huge grid
    bodies = ['<sheetData><row r="1"><c r="A1"><v>1</v></c></row><row r="1048577"><c r="A1048577"><v>2</v></c></row>'
              '</sheetData>',
              '<sheetData><row r="1"><c r="XFE1"><v>2</v></c></row></sheetData>']
    for body in bodies:
        data = make_xlsx([("S", body)])
        out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])')
        assert GAP in out, out


# ---- 2. one pass at open: cells are counted while the sheet is read ------------------------------------------------

def test_cell_count_is_checked_when_the_workbook_is_opened(monkeypatch) -> None:
    # finding 2: 2000 empty cells over a 100-cell limit are refused by Excel.Workbook itself (no Data is read)
    monkeypatch.setattr(X, "MAX_CELLS", 100)
    row = "".join(f'<c r="{_col_name(c)}1"/>' for c in range(1, 2001))
    data = make_xlsx([("S", f"<sheetData><row r=\"1\">{row}</row></sheetData>")])
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")))')
    assert out == "ERR:Expression.Error: The Excel source exceeds the 100-cell limit.", out


# ---- 3 and 5. header and Name dedupe: one counter over the whole row (or column) ----------------------------------

def _headers(names: list) -> str:
    cells = [cell(f"{_col_name(i + 1)}1", n, "str") for i, n in enumerate(names)]
    data = [cell(f"{_col_name(i + 1)}2", 1) for i in range(len(names))]
    return sheet_data({1: cells, 2: data})


def test_header_dedupe_uses_one_counter(monkeypatch) -> None:
    # finding 3: x,x,y,y,x -> x,x1,y,y2,x3
    data = make_xlsx([("S", _headers(["x", "x", "y", "y", "x"]))])
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == 'V:list:[text:"x",text:"x1",text:"y",text:"y2",text:"x3"]', out


def test_header_dedupe_skips_taken_names(monkeypatch) -> None:
    # finding 3: x,x,x,y,y,x1,x -> x,x1,x2,y,y3,x14,x5
    data = make_xlsx([("S", _headers(["x", "x", "x", "y", "y", "x1", "x"]))])
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == 'V:list:[text:"x",text:"x1",text:"x2",text:"y",text:"y3",text:"x14",text:"x5"]', out


def test_result_name_column_uses_the_same_counter(monkeypatch) -> None:
    # finding 5: sheets Sales, Inv and tables Sales, Inv -> Name Sales, Inv, Sales1, Inv2 (one shared counter)
    tbl = ('<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="{n}" name="{t}" '
           'displayName="{t}" ref="A1:A2" headerRowCount="1"><tableColumns count="1"><tableColumn id="1" name="h"/>'
           '</tableColumns></table>')
    sheet = f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>h</t></is></c></row><row r="2"><c r="A2"><v>1</v></c></row></sheetData><tableParts count="1"><tablePart r:id="rT1"/></tableParts>'
    data = make_xlsx([("Sales", sheet), ("Inv", sheet)],
                     tables={0: [tbl.format(n=1, t="Sales")], 1: [tbl.format(n=2, t="Inv")]})
    out = run(monkeypatch, data, 'Table.Column(Excel.Workbook(File.Contents("x")), "Name")')
    assert out == 'V:list:[text:"Sales",text:"Inv",text:"Sales1",text:"Inv2"]', out
    out = run(monkeypatch, data, 'Excel.Workbook(File.Contents("x")){[Item="Sales",Kind="Table"]}[Name]')
    assert out == 'V:text:"Sales1"', out


# ---- 4. empty header named by position in the range (single formatted empty cell keeps its column) -----------------

def test_empty_header_is_named_by_position_in_range(monkeypatch) -> None:
    # finding 4: D1:G3 with headers a, (empty), c, (empty) -> a, Column2, c, Column4
    row1 = [cell("D1", "a", "str"), cell("F1", "c", "str")]
    row2 = [cell("D2", 1), cell("E2", 2), cell("F2", 3), cell("G2", 4)]
    data = make_xlsx([("S", sheet_data({1: row1, 2: row2}, "D1:G3"))])
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == 'V:list:[text:"a",text:"Column2",text:"c",text:"Column4"]', out


def test_single_formatted_empty_cell_keeps_its_sheet_column(monkeypatch) -> None:
    # finding 4 (kept): a single empty cell B2 with UseHeaders gives Column2, zero rows
    data = make_xlsx([("S", sheet_data({2: [cell("B2", None)]}, "B2:B2"))])
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == 'V:list:[text:"Column2"]', out


# ---- 6. defined names listed only when the formula starts with a reference to an existing sheet --------------------

def test_only_reference_led_formulas_are_listed(monkeypatch) -> None:
    # finding 6: these are not listed; Good and Mul are listed
    names = ('<definedName name="Good">Plain!$A$1</definedName>'
             '<definedName name="Mul">Plain!$A$1*2</definedName>'
             '<definedName name="Bad1">#REF!</definedName>'
             '<definedName name="Bad2">Plain!#REF!</definedName>'
             '<definedName name="Bad3">[1]Plain!$A$1</definedName>'
             '<definedName name="Bad4">Plain!$A$1,Plain!$A$2</definedName>'
             '<definedName name="Bad5">SUM(Plain!$A$1)</definedName>'
             '<definedName name="Bad6">Good</definedName>'
             '<definedName name="Bad7">Nope!$A$1</definedName>'
             '<definedName name="Bad8">plain!$A$1</definedName>'
             "<definedName name=\"Bad9\">'A:B'!$A$1</definedName>")
    data = make_xlsx([("Plain", sheet_data({1: [cell("A1", 1)]}))], defined=names)
    out = run(monkeypatch, data, 'Table.Column(Table.SelectRows(Excel.Workbook(File.Contents("x")), each [Kind]="DefinedName"), "Name")')
    assert out == 'V:list:[text:"Good",text:"Mul"]', out
    out = run(monkeypatch, data, 'Excel.Workbook(File.Contents("x")){[Item="Bad1",Kind="DefinedName"]}[Data]')
    assert "The key didn't match any rows in the table." in out, out


# ---- 7. a name range is clipped to the used range --------------------------------------------------------------------

def test_name_range_is_clipped_to_used_range(monkeypatch) -> None:
    # finding 7: Plain!$A$1:$C$50 over data in rows 1-5 gives 5 rows; Plain!$Z$100 gives 0 rows and Column1
    rows = {r: [cell(f"A{r}", r), cell(f"B{r}", r), cell(f"C{r}", r)] for r in range(1, 6)}
    data = make_xlsx([("Plain", sheet_data(rows))],
                     defined='<definedName name="Clip">Plain!$A$1:$C$50</definedName>'
                             '<definedName name="Far">Plain!$Z$100</definedName>')
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="Clip",Kind="DefinedName"]}[Data])')
    assert out == "V:number:5", out
    out = run(monkeypatch, data, 'Table.ColumnNames(Excel.Workbook(File.Contents("x")){[Item="Far",Kind="DefinedName"]}[Data])')
    assert out == 'V:list:[text:"Column1"]', out
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="Far",Kind="DefinedName"]}[Data])')
    assert out == "V:number:0", out


# ---- 8. date classifier -------------------------------------------------------------------------------------------------

def _styles(custom: dict, xf_ids: list) -> str:
    nf = "".join(f'<numFmt numFmtId="{i}" formatCode="{c}"/>' for i, c in custom.items())
    xfs = "".join(f'<xf numFmtId="{i}"/>' for i in xf_ids)
    return (f'<styleSheet {NS}><numFmts count="{len(custom)}">{nf}</numFmts>'
            f'<cellXfs count="{len(xf_ids) + 1}"><xf numFmtId="0"/>{xfs}</cellXfs></styleSheet>')


def test_date_classifier_rules(monkeypatch) -> None:
    # finding 8: 27 is a plain number; a bare dddd is a number; a later section can make a date; long date stays a date
    custom = {164: "dddd", 165: "0;d-m-yy", 166: "0.00;0.00;yyyy-mm-dd", 167: "[$-F800]dddd, mmmm dd, yyyy"}
    styles = _styles(custom, [27, 164, 165, 166, 167])  # xf 1..5
    cells = [cell(f"{c}1", 45356, style=s) for c, s in zip("ABCDE", range(1, 6))]
    data = make_xlsx([("S", sheet_data({1: cells}))], styles=styles)
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == "V:list:[list:[number:45356,number:45356,date:2024-03-05,date:2024-03-05,date:2024-03-05]]", out


# ---- 9. cell oddities ---------------------------------------------------------------------------------------------------

def test_cell_oddities(monkeypatch) -> None:
    # finding 9: phonetic runs ignored; <is/> null; TRUE/true booleans; t="e" with empty v is text; ASCII digits only
    cells_xml = [
        '<row r="1"><c r="A1" t="inlineStr"><is><t>a</t><rPh sb="0" eb="1"><t>X</t></rPh></is></c></row>',
        '<row r="2"><c r="A2" t="inlineStr"><is/></c></row>',
        '<row r="3"><c r="A3" t="b"><v>TRUE</v></c></row>',
        '<row r="4"><c r="A4"><v>TRUE</v></c></row>',
        '<row r="5"><c r="A5"><v>true</v></c></row>',
        '<row r="6"><c r="A6" t="e"><v></v></c></row>',
        '<row r="7"><c r="A7"><v>\u0663</v></c></row>',
    ]
    data = make_xlsx([("S", "<sheetData>" + "".join(cells_xml) + "</sheetData>")])
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == ('V:list:[list:[text:"a"],list:[null],list:[true],list:[true],list:[true],list:[text:""],'
                   'list:[text:"\u0663"]]'), out


# ---- 10. bad input is an engine gap, never a Python error or a guessed value --------------------------------------------

@pytest.mark.parametrize("label,data_fn,expr", [
    ("local sheet id beyond the sheets",
     lambda: make_xlsx([("S", sheet_data({1: [cell("A1", 1)]}))],
                       defined='<definedName name="N" localSheetId="5">S!$A$1</definedName>'),
     'Table.RowCount(Excel.Workbook(File.Contents("x")))'),
    ("non-numeric style index",
     lambda: make_xlsx([("S", '<sheetData><row r="1"><c r="A1" s="x"><v>1</v></c></row></sheetData>')]),
     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])'),
    ("non-ASCII digit in a shared string index",
     lambda: make_xlsx([("S", '<sheetData><row r="1"><c r="A1" t="s"><v>\u0660</v></c></row></sheetData>')],
                       sst='<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>z</t></si></sst>'),
     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])'),
    ("non-ASCII digit in a row number",
     lambda: make_xlsx([("S", '<sheetData><row r="\u0663"><c r="A1"><v>1</v></c></row></sheetData>')]),
     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])'),
    ("non-numeric numFmtId in styles",
     lambda: make_xlsx([("S", sheet_data({1: [cell("A1", 1, style=1)]}))],
                       styles='<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                              '<cellXfs><xf numFmtId="0"/><xf numFmtId="abc"/></cellXfs></styleSheet>'),
     'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])'),
    ("duplicate zip member names",
     lambda: make_xlsx([("S", sheet_data({1: [cell("A1", 1)]}))], dup_part="<worksheet/>"),
     'Table.RowCount(Excel.Workbook(File.Contents("x")))'),
])
def test_bad_input_is_an_engine_gap(monkeypatch, label, data_fn, expr) -> None:
    # finding 10: each case is the explicit gap (not a Python error, not a guessed value)
    out = run(monkeypatch, data_fn(), expr)
    assert GAP in out and "Internal evaluation error" not in out, (label, out)


# ---- 11. external hyperlinks are not zip parts ---------------------------------------------------------------------------

def test_external_hyperlink_with_backslash_is_not_a_part(monkeypatch) -> None:
    # finding 11: a TargetMode="External" hyperlink C:\x\y.xlsx does not make the workbook unsafe
    tbl = ('<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="1" name="T" displayName="T" '
           'ref="A1:A2" headerRowCount="1"><tableColumns count="1"><tableColumn id="1" name="h"/></tableColumns></table>')
    sheet = ('<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>h</t></is></c></row>'
             '<row r="2"><c r="A2"><v>7</v></c></row></sheetData><tableParts count="1"><tablePart r:id="rT1"/></tableParts>')
    data = make_xlsx([("S", sheet)], tables={0: [tbl]},
                     sheet_rels={0: [("rH1", REL_HL, "C:\\x\\y.xlsx", ' TargetMode="External"')]})
    out = run(monkeypatch, data, 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="T",Kind="Table"]}[Data])')
    assert out == "V:number:1", out


def test_negative_fractional_serial_uses_the_absolute_fraction(monkeypatch) -> None:
    # finding 9e: -123.4567 under a date format: day -123 (1899-08-29) and the absolute fraction 0.4567 days.
    # NOTE: the reviewer's text (10:57:46.571) does not follow from -123.4567 by this rule; the rule gives
    # 10:57:38.880. Reported; the test asserts the rule, not the reviewer's number.
    styles = ('<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1">'
              '<numFmt numFmtId="164" formatCode="yyyy-mm-dd hh:mm:ss.000"/></numFmts>'
              '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>')
    data = make_xlsx([("S", sheet_data({1: [cell("A1", "-123.4567", style=1)]}))], styles=styles)
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == "V:list:[list:[datetime:1899-08-29T10:57:38.8800000]]", out


def test_table_name_after_a_sheet_named_with_the_counter_suffix(monkeypatch) -> None:
    # finding 5: sheet Sales1 exists, then table Sales on sheet Sales -> Name Sales2 (the counter skips taken Sales1)
    tbl = ('<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="1" name="Sales" '
           'displayName="Sales" ref="A1:A2" headerRowCount="1"><tableColumns count="1">'
           '<tableColumn id="1" name="h"/></tableColumns></table>')
    head = ('<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>h</t></is></c></row>'
            '<row r="2"><c r="A2"><v>1</v></c></row></sheetData>')
    data = make_xlsx([("Sales1", sheet_data({1: [cell("A1", 1)]})),
                      ("Sales", head + '<tableParts count="1"><tablePart r:id="rT1"/></tableParts>')],
                     tables={1: [tbl]})
    out = run(monkeypatch, data, 'Table.Column(Excel.Workbook(File.Contents("x")), "Name")')
    assert out == 'V:list:[text:"Sales1",text:"Sales",text:"Sales2"]', out
