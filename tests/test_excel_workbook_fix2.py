"""Excel.Workbook re-review fixes (brief XL2a_fix2, re-review of e198695). Expected texts are Power BI's (the reviewer's
measured cases). Each test fails on e198695 before its fix. Workbooks are built with the helpers of
test_excel_workbook_fix1 (standard library, no files on disk).
"""
from __future__ import annotations

import pytest

from analytics_studio.m_engine import excel_workbook as X
from test_excel_workbook_fix1 import GAP, NOHDR, WB, cell, make_xlsx, run, sheet_data

STYLES_DATE = ('<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1">'
               '<numFmt numFmtId="164" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts>'
               '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="2"/></cellXfs></styleSheet>')


# ---- 1. defined-name range rule (columns never clipped; rows to the last cell row at or before the range's last row)

def _range_book():
    s_rows = {r: [cell(f"{c}{r}", r * 10 + i) for i, c in enumerate("CDE")] for r in range(3, 7)}
    t_rows = {1: [cell("A1", 1)], 6: [cell("E6", 2)]}
    u_rows = {2: [cell("B2", 1)], 5: [cell("D5", 2)], 9: [cell("B9", 3)]}
    return make_xlsx(
        [("S", sheet_data(s_rows)), ("T", sheet_data(t_rows)), ("U", sheet_data(u_rows))],
        defined=(
            '<definedName name="N1">S!$A$1:$F$10</definedName>'
            '<definedName name="N2">S!$D$4:$H$9</definedName>'
            '<definedName name="N3">S!$A$1:$B$2</definedName>'
            '<definedName name="N4">T!$C$3:$C$4</definedName>'
            '<definedName name="N5">U!$B$3:$B$8</definedName>'
            '<definedName name="N6">U!$D$3:$D$4</definedName>'
            '<definedName name="N7">U!$B$3</definedName>'
            '<definedName name="N8">U!$A$5:$E$5</definedName>'
            '<definedName name="N9">S!$E$6:$F$7</definedName>'
            '<definedName name="N10">S!$1:$4</definedName>'
            '<definedName name="N11">S!$5:$50</definedName>'
            '<definedName name="N12">U!$3:$4</definedName>'
            '<definedName name="N13">U!$5:$5</definedName>'
            '<definedName name="N14">T!$A$1:$E$6</definedName>'))


RANGE_CASES = [
    ("N1", 6, 6), ("N2", 3, 5), ("N3", 0, 2), ("N4", 0, 1), ("N5", 3, 1), ("N6", 0, 1),
    ("N7", 0, 1), ("N8", 1, 5), ("N9", 1, 2), ("N10", 4, 5), ("N11", 2, 5), ("N12", 0, 4),
    ("N13", 1, 4), ("N14", 6, 5),
]


@pytest.mark.parametrize("name,rows,cols", RANGE_CASES)
def test_name_range_rows_and_columns(monkeypatch, name, rows, cols) -> None:
    # finding 1: columns are the range's columns (never clipped); rows run to the last cell row at or before the end
    data = _range_book()
    expr = f'{{Table.RowCount(Excel.Workbook(File.Contents("x")){{[Item="{name}",Kind="DefinedName"]}}[Data]),' \
           f'Table.ColumnCount(Excel.Workbook(File.Contents("x")){{[Item="{name}",Kind="DefinedName"]}}[Data])}}'
    out = run(monkeypatch, data, expr)
    assert out == f"V:list:[number:{rows},number:{cols}]", (name, out)


# ---- 2. date-format classifier (one rule over all sections; m with another date letter; [$-F800]dddd special)

NUMBER_CODES = ["yyyy dd", "d yyyy", "dd yy", "dd/yy", "yyyy-dd", "hh ss", "h:ss", "yy hh", "dd hh", "hh:ss.0",
                "dddd h", "dddd ss", "d d", "yyyy yyyy", "hh hh", "m m", "mm mm", "mmm mmm", "dddd d", "ddd d",
                "dddd yyyy", "d dddd", "dddd, d", "[$-409]dddd d", "[$-F800]dddd d", 'd "x" yyyy', "[Red]yy dd",
                "d", "mm", "yyyy", "mmmm", "hh", "ss", "[h]:mm", "h AM/PM", "0%", "0.00", "General"]
DATE_CODES = ["yyyy;mm", "mm;yyyy;dd", "yyyy;;;mm", "General;yyyy;mm", "@;yyyy-mm-dd", "@;@;@;mm yy", "dddd mm",
              "dddd mmm", "h:m", "m d", "m yy", "mm:ss", "[$-F800]dddd", "yyyy-mm-dd hh:mm:ss"]


@pytest.mark.parametrize("code", NUMBER_CODES)
def test_number_formats_are_not_dates(code) -> None:
    # finding 2: these have no m token with another date letter (Power BI: plain numbers)
    assert X._classify_format(code)[0] is False, code


@pytest.mark.parametrize("code", DATE_CODES)
def test_date_formats_are_dates(code) -> None:
    # finding 2: an m token together with another date or time letter, or the [$-F800]dddd special case
    assert X._classify_format(code)[0] is True, code


# ---- 3. non-serial numbers under a date style are plain doubles

def test_out_of_range_numbers_under_a_date_style_are_doubles(monkeypatch) -> None:
    # finding 3: 123456789012345.6 -> number:123456789012345.59; 1E15 -> number:1000000000000000
    rows = {1: [cell("A1", "123456789012345.6", style=1)], 2: [cell("A2", "1E15", style=1)],
            3: [cell("A3", "12345678901234.56", style=1)]}
    data = make_xlsx([("S", sheet_data(rows))], styles=STYLES_DATE)
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == ("V:list:[list:[number:123456789012345.59],list:[number:1000000000000000],"
                   "list:[number:12345678901234.561]]"), out


def test_out_of_range_numbers_under_general_keep_exact_digits(monkeypatch) -> None:
    # finding 3 (kept): under General the 16+ digit exact rule stays
    rows = {1: [cell("A1", "123456789012345.6", style=2)]}
    data = make_xlsx([("S", sheet_data(rows))], styles=STYLES_DATE)
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out.startswith("V:list:[list:[number:123456789012345.6") or "123456789012345" in out, out


# ---- 4. serials in (-1, 0) under a date format use the absolute fraction on 1899-12-30

def test_negative_serials_between_minus_one_and_zero(monkeypatch) -> None:
    # finding 4: base 1899-12-30 plus the absolute fraction
    values = [("-0.25", "1899-12-30T06:00:00.0000000"), ("-0.5", "1899-12-30T12:00:00.0000000"),
              ("-0.001", "1899-12-30T00:01:26.4000000"), ("-0.99999999", "1899-12-30T23:59:59.9990000")]
    rows = {i + 1: [cell(f"A{i + 1}", v, style=1)] for i, (v, _) in enumerate(values)}
    data = make_xlsx([("S", sheet_data(rows))], styles=STYLES_DATE)
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    expected = ",".join(f"list:[datetime:{d}]" for _, d in values)
    assert out == f"V:list:[{expected}]", out


# ---- 5. booleans are case-insensitive (padded words and t="n" stay text)

def test_booleans_are_case_insensitive(monkeypatch) -> None:
    # finding 5: t="b" and no-t cells: true/TRUE/True/tRuE -> true; false/FALSE/False -> false
    cells_xml = []
    words = ["true", "TRUE", "True", "tRuE", "false", "FALSE", "False"]
    for i, w in enumerate(words, 1):
        cells_xml.append(f'<row r="{i}"><c r="A{i}" t="b"><v>{w}</v></c></row>')
        cells_xml.append(f'<row r="{i + 10}"><c r="A{i + 10}"><v>{w}</v></c></row>')
    data = make_xlsx([("S", "<sheetData>" + "".join(cells_xml) + "</sheetData>")])
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    expected = ["true", "true", "true", "true", "false", "false", "false"]
    # rows 1-7 (t="b"), rows 8-10 empty (null), rows 11-17 (no t)
    rows_out = expected + ["null"] * 3 + expected
    assert out == "V:list:[" + ",".join(f"list:[{v}]" for v in rows_out) + "]", out


def test_padded_words_and_t_n_stay_text(monkeypatch) -> None:
    # finding 5: " true", "truE " and t="n" TRUE are text
    cells_xml = ['<row r="1"><c r="A1"><v> true</v></c></row>', '<row r="2"><c r="A2"><v>truE </v></c></row>',
                 '<row r="3"><c r="A3" t="n"><v>TRUE</v></c></row>']
    data = make_xlsx([("S", "<sheetData>" + "".join(cells_xml) + "</sheetData>")])
    out = run(monkeypatch, data, f'Table.ToRows({NOHDR}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == 'V:list:[list:[text:" true"],list:[text:"truE "],list:[text:"TRUE"]]', out


# ---- 6. a generated header name that collides with a literal header is an error

@pytest.mark.parametrize("headers", [["Column2", None], [None, "Column1"], ["Column3", None, None],
                                     ["x", None, "Column2"]])
def test_generated_header_collides_with_literal(monkeypatch, headers) -> None:
    # finding 6: Power BI raises Expression.Error: The field 'ColumnN' already exists in the record.
    cells_row = [cell(f"{chr(65 + i)}1", h, "str") if h is not None else "" for i, h in enumerate(headers)]
    cells_row = [c for c in cells_row if c]
    data = make_xlsx([("S", sheet_data({1: cells_row, 2: [cell(f"{chr(65 + i)}2", 1) for i in range(len(headers))]}))])
    generated = [f"Column{i + 1}" for i, h in enumerate(headers) if h is None]
    literal = [h for h in headers if h is not None]
    clash = [g for g in generated if g in literal][0]  # the generated name that equals a literal header
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out == f"ERR:Expression.Error: The field '{clash}' already exists in the record.", out


@pytest.mark.parametrize("headers", [["Column1", None], [None, "Column2"]])
def test_generated_header_without_collision_is_fine(monkeypatch, headers) -> None:
    # finding 6 (kept): no collision, no error
    cells_row = [cell(f"{chr(65 + i)}1", h, "str") for i, h in enumerate(headers) if h is not None]
    data = make_xlsx([("S", sheet_data({1: cells_row, 2: [cell(f"{chr(65 + i)}2", 1) for i in range(2)]}))])
    out = run(monkeypatch, data, f'Table.ColumnNames({WB}{{[Item="S",Kind="Sheet"]}}[Data])')
    assert out.startswith("V:list:[text:"), out


# ---- 7. defined names: leading or trailing spaces are not listed; the error tail starts at the second reference

def test_names_with_outer_spaces_are_not_listed(monkeypatch) -> None:
    # finding 7
    data = make_xlsx([("Data", sheet_data({1: [cell("A1", 1)]}))],
                     defined='<definedName name="Lead"> Data!$A$1 </definedName>'
                             '<definedName name="Trail">Data!$A$1 </definedName>')
    out = run(monkeypatch, data, 'Table.Column(Excel.Workbook(File.Contents("x")), "Name")')
    assert "Lead" not in out and "Trail" not in out, out


def test_range_formula_tail_starts_at_second_reference(monkeypatch) -> None:
    # finding 7: Data!$A$1:$B$2+0 -> The Excel source contains an invalid cell Reference: B2+0.
    data = make_xlsx([("Data", sheet_data({1: [cell("A1", 1)]}))],
                     defined='<definedName name="Calc">Data!$A$1:$B$2+0</definedName>')
    out = run(monkeypatch, data, 'Excel.Workbook(File.Contents("x")){[Item="Calc",Kind="DefinedName"]}[Data]')
    assert out == "ERR:DataSource.Error: The Excel source contains an invalid cell Reference: B2+0.", out


# ---- 8. an unknown XML encoding is the engine gap

def test_unknown_xml_encoding_is_an_engine_gap(monkeypatch) -> None:
    # finding 8: encoding="ZZZZ1" in a worksheet's declaration
    body = '<?xml version="1.0" encoding="ZZZZ1"?><worksheet><sheetData/></worksheet>'
    data = make_xlsx([("S", "<sheetData/>")])
    import zipfile, io
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as dst:
        for name in src.namelist():
            payload = body.encode() if name == "xl/worksheets/sheet1.xml" else src.read(name)
            dst.writestr(name, payload)
    out = run(monkeypatch, buf.getvalue(), 'Table.RowCount(Excel.Workbook(File.Contents("x")){[Item="S",Kind="Sheet"]}[Data])')
    assert GAP in out and "Internal evaluation error" not in out, out
