"""Synthetic workbooks for the Excel.Workbook Power BI answers (brief XL2a).

build_handwritten() and build_openpyxl() return {file name: bytes}. Both are copies of the measuring builder scripts
(make_workbooks2.py, which writes its files by hand, and make_workbooks.py, which needs openpyxl), wrapped as functions:
each script writes into a temporary folder that is removed before the function returns, so nothing is kept on disk and
no command-line argument is read. The script's module-level "global x" in one nested helper became "nonlocal x".
build_openpyxl is imported only by the test that calls it, after pytest.importorskip("openpyxl").
"""
from __future__ import annotations

import os
import tempfile


def _collect(folder: str) -> dict:
    files = {}
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), "rb") as handle:
            files[name] = handle.read()
    return files


def build_handwritten() -> dict:
    with tempfile.TemporaryDirectory() as folder:
        _write_handwritten(folder)
        return _collect(folder)


def build_openpyxl() -> dict:
    with tempfile.TemporaryDirectory() as folder:
        _write_openpyxl(folder)
        return _collect(folder)


def _write_handwritten(OUT: str) -> None:
    """Hand-written xlsx files shaped like real Excel output (no t attribute on numbers, shared strings t="s").
    Run: python3 make_workbooks2.py [outdir]   Writes w2_*.xlsx"""
    import os
    import struct
    import sys
    import zlib
    import zipfile
    from xml.sax.saxutils import escape

    NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    CT = {
        "sheet": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
        "chartsheet": "application/vnd.openxmlformats-officedocument.spreadsheetml.chartsheet+xml",
        "table": "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml",
        "comments": "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml",
        "drawing": "application/vnd.openxmlformats-officedocument.drawing+xml",
        "chart": "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
    }


    class SST:
        def __init__(self):
            self.items = []  # raw <si> xml
            self.ix = {}

        def add(self, text):
            if text in self.ix:
                return self.ix[text]
            sp = ' xml:space="preserve"' if text != text.strip() or "\n" in text else ""
            return self.raw("<si><t%s>%s</t></si>" % (sp, escape(text)), text)

        def raw(self, si, key=None):
            self.items.append(si)
            i = len(self.items) - 1
            if key is not None:
                self.ix[key] = i
            return i

        def xml(self):
            return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><sst xmlns="%s" count="%d" uniqueCount="%d">%s</sst>'
                    % (NS, len(self.items), len(self.items), "".join(self.items)))


    class Styles:
        BUILTIN = {"General": 0, "0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9, "0.00%": 10, "0.00E+00": 11, "d-mmm-yy": 15,
                   "d-mmm": 16, "mmm-yy": 17, "h:mm AM/PM": 18, "h:mm:ss AM/PM": 19, "h:mm": 20, "h:mm:ss": 21, "m/d/yy h:mm": 22, "@": 49}

        def __init__(self):
            self.custom = []  # (id, code)
            self.xfs = [(0, False)]  # (numFmtId, quotePrefix)

        def xf(self, code=None, quote=False):
            if code is None:
                fid = 0
            elif code in self.BUILTIN:
                fid = self.BUILTIN[code]
            else:
                for i, c in self.custom:
                    if c == code:
                        fid = i
                        break
                else:
                    fid = 164 + len(self.custom)
                    self.custom.append((fid, code))
            if (fid, quote) not in self.xfs:
                self.xfs.append((fid, quote))
            return self.xfs.index((fid, quote))

        def xml(self):
            nf = "".join('<numFmt numFmtId="%d" formatCode="%s"/>' % (i, escape(c, {'"': "&quot;"})) for i, c in self.custom)
            nfx = '<numFmts count="%d">%s</numFmts>' % (len(self.custom), nf) if self.custom else ""
            xfs = "".join('<xf numFmtId="%d" fontId="0" fillId="0" borderId="0" xfId="0"%s%s/>' % (
                f, ' applyNumberFormat="1"' if f else "", ' quotePrefix="1"' if q else "") for f, q in self.xfs)
            return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="%s">%s'
                    '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
                    '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
                    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                    '<cellXfs count="%d">%s</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                    '</styleSheet>' % (NS, nfx, len(self.xfs), xfs))


    def sheet_xml(rows_xml, dim=None, extra_before="", extra_after="", cols="", row_attrs=None):
        d = '<dimension ref="%s"/>' % dim if dim else ""
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="%s" xmlns:r="%s">%s'
                '<sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>%s%s<sheetData>%s</sheetData>%s</worksheet>'
                % (NS, RNS, d, cols, extra_before, rows_xml, extra_after))


    def rows(spec, row_attrs=None):
        """spec: {rownum: [cellxml,...]}; row_attrs: {rownum: ' hidden="1"'}"""
        row_attrs = row_attrs or {}
        out = []
        for r in sorted(set(spec) | set(row_attrs)):
            out.append('<row r="%d"%s>%s</row>' % (r, row_attrs.get(r, ""), "".join(spec.get(r, []))))
        return "".join(out)


    def cS(ref, sst, text, s=0):
        return '<c r="%s"%s t="s"><v>%d</v></c>' % (ref, ' s="%d"' % s if s else "", sst.add(text))


    def cN(ref, v, s=0):
        return '<c r="%s"%s><v>%s</v></c>' % (ref, ' s="%d"' % s if s else "", v)


    class Book:
        def __init__(self):
            self.sst = SST()
            self.styles = Styles()
            self.sheets = []   # dict(name, kind 'sheet'|'chartsheet', xml, rels [(rid,type,target)], state)
            self.parts = {}    # extra parts name->bytes
            self.overrides = []  # (partname, ct)
            self.names_xml = ""
            self.date1904 = False

        def add_sheet(self, name, xml, rels=None, state=None, kind="sheet"):
            self.sheets.append(dict(name=name, xml=xml, rels=rels or [], state=state, kind=kind))

        def save(self, fname):
            parts = {}
            ov = [("/xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
                  ("/xl/styles.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"),
                  ("/xl/sharedStrings.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml")]
            wbrels = []
            sheets_xml = ""
            ns, nc = 0, 0
            for i, sh in enumerate(self.sheets):
                if sh["kind"] == "sheet":
                    ns += 1
                    path = "worksheets/sheet%d.xml" % ns
                    ctype, rtype = CT["sheet"], "worksheet"
                else:
                    nc += 1
                    path = "chartsheets/sheet%d.xml" % nc
                    ctype, rtype = CT["chartsheet"], "chartsheet"
                parts["xl/" + path] = sh["xml"]
                ov.append(("/xl/" + path, ctype))
                rid = "rId%d" % (i + 1)
                wbrels.append('<Relationship Id="%s" Type="%s%s" Target="%s"/>' % (rid, REL, rtype, path))
                st = ' state="%s"' % sh["state"] if sh["state"] else ""
                sheets_xml += '<sheet name="%s" sheetId="%d"%s r:id="%s"/>' % (escape(sh["name"], {'"': "&quot;", "'": "&apos;"}), i + 1, st, rid)
                if sh["rels"]:
                    rels = "".join('<Relationship Id="%s" Type="%s%s" Target="%s"/>' % (a, REL, b, c) for a, b, c in sh["rels"])
                    parts["xl/%s/_rels/%s.rels" % (os.path.dirname(path), os.path.basename(path))] = (
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>' % rels)
            n = len(self.sheets)
            wbrels.append('<Relationship Id="rId%d" Type="%sstyles" Target="styles.xml"/>' % (n + 1, REL))
            wbrels.append('<Relationship Id="rId%d" Type="%ssharedStrings" Target="sharedStrings.xml"/>' % (n + 2, REL))
            pr = '<workbookPr date1904="1"/>' if self.date1904 else "<workbookPr/>"
            parts["xl/workbook.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="%s" xmlns:r="%s">%s<bookViews><workbookView/></bookViews>'
                                        '<sheets>%s</sheets>%s</workbook>' % (NS, RNS, pr, sheets_xml, self.names_xml))
            parts["xl/_rels/workbook.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>' % "".join(wbrels))
            parts["xl/styles.xml"] = self.styles.xml()
            parts["xl/sharedStrings.xml"] = self.sst.xml()
            parts["_rels/.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                    '<Relationship Id="rId1" Type="%sofficeDocument" Target="xl/workbook.xml"/></Relationships>' % REL)
            parts.update(self.parts)
            ov += self.overrides
            parts["[Content_Types].xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                                            '<Default Extension="png" ContentType="image/png"/>%s</Types>' % "".join('<Override PartName="%s" ContentType="%s"/>' % o for o in ov))
            with zipfile.ZipFile(os.path.join(OUT, fname), "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("[Content_Types].xml", parts.pop("[Content_Types].xml"))
                for k, v in parts.items():
                    z.writestr(k, v)


    def simple_rows(b, rows_data):
        """rows_data: list of lists (str -> shared string, number -> plain number, None -> skip)"""
        spec = {}
        for ri, r in enumerate(rows_data, 1):
            cells = []
            for ci, v in enumerate(r):
                ref = "%s%d" % ("ABCDEFGHIJKLMNOPQRSTUVWXYZ"[ci], ri)
                if v is None:
                    continue
                cells.append(cS(ref, b.sst, v) if isinstance(v, str) else cN(ref, v))
            spec[ri] = cells
        return rows(spec)


    # ---------------------------------------------------------------- 1. built-in names
    b = Book()
    data = [["k", "v"], ["a", 1], ["b", 2], ["c", 3]]
    b.add_sheet("Data", sheet_xml(simple_rows(b, data), "A1:B4", extra_after='<autoFilter ref="A1:B4"/>'))
    b.add_sheet("Other", sheet_xml(simple_rows(b, [["x", "y"], [1, 2], [3, 4]]), "A1:B3"))
    b.names_xml = ('<definedNames>'
                   '<definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">Data!$A$1:$B$4</definedName>'
                   '<definedName name="_xlnm.Print_Area" localSheetId="0">Data!$A$1:$B$4</definedName>'
                   '<definedName name="_xlnm.Print_Titles" localSheetId="1">Other!$1:$1</definedName>'
                   '<definedName name="PlainName">Data!$A$2:$B$3</definedName>'
                   '<definedName name="ColName">Other!$A:$A</definedName>'
                   '<definedName name="RowName">Other!$2:$2</definedName>'
                   '<definedName name="ThreeD">Data:Other!$A$1</definedName>'
                   '<definedName name="HiddenPlain" hidden="1">Other!$A$1:$B$2</definedName>'
                   '</definedNames>')
    b.save("w2_names.xlsx")

    # ---------------------------------------------------------------- 2. tables and filters
    b = Book()
    sh = b.sst
    r1 = {1: [cS("A1", sh, "Region"), cS("B1", sh, "Amt")], 2: [cS("A2", sh, "N"), cN("B2", 10)], 3: [cS("A3", sh, "S"), cN("B3", 20)],
          4: [cS("A4", sh, "Total"), '<c r="B4"><f>SUBTOTAL(109,TblTot[Amt])</f><v>30</v></c>']}
    b.add_sheet("Tot", sheet_xml(rows(r1), "A1:B4", extra_after='<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'), rels=[("rId1", "table", "../tables/table1.xml")])
    b.parts["xl/tables/table1.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><table xmlns="%s" id="1" name="TblTot" displayName="TblTot" ref="A1:B4" totalsRowCount="1">'
                                       '<autoFilter ref="A1:B3"/><tableColumns count="2"><tableColumn id="1" name="Region" totalsRowLabel="Total"/>'
                                       '<tableColumn id="2" name="Amt" totalsRowFunction="sum"/></tableColumns><tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/></table>' % NS)
    b.overrides.append(("/xl/tables/table1.xml", CT["table"]))
    r2 = {1: [cS("A1", sh, "p"), cS("B1", sh, "q")], 2: [cN("A2", 1), cN("B2", 2)], 3: [cN("A3", 3), cN("B3", 4)]}
    b.add_sheet("AF", sheet_xml(rows(r2), "A1:B3", extra_after='<autoFilter ref="A1:B3"/>'), rels=[("rId1", "table", "../tables/table2.xml")] if False else None)
    r3 = {1: [cN("A1", 1), cN("B1", 2), cS("C1", sh, "txt")], 2: [cN("A2", 10), cN("B2", 20), cS("C2", sh, "z")], 3: [cN("A3", 30), cN("B3", 40), cS("C3", sh, "w")]}
    b.add_sheet("NumHdr", sheet_xml(rows(r3), "A1:C3", extra_after='<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'), rels=[("rId1", "table", "../tables/table2.xml")])
    b.parts["xl/tables/table2.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><table xmlns="%s" id="2" name="TblNum" displayName="TblNum" ref="A1:C3">'
                                       '<autoFilter ref="A1:C3"/><tableColumns count="3"><tableColumn id="1" name="1"/><tableColumn id="2" name="2"/><tableColumn id="3" name="txt"/></tableColumns>'
                                       '<tableStyleInfo name="TableStyleLight9" showRowStripes="1"/></table>' % NS)
    b.overrides.append(("/xl/tables/table2.xml", CT["table"]))
    # a table with a header cell text different from the tableColumn name (stale), and a plain styled table
    r4 = {1: [cS("A1", sh, "Old1"), cS("B1", sh, "Old2")], 2: [cN("A2", 5), cN("B2", 6)]}
    b.add_sheet("Stale", sheet_xml(rows(r4), "A1:B2", extra_after='<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'), rels=[("rId1", "table", "../tables/table3.xml")])
    b.parts["xl/tables/table3.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><table xmlns="%s" id="3" name="TblStale" displayName="TblStale" ref="A1:B2">'
                                       '<tableColumns count="2"><tableColumn id="1" name="New1"/><tableColumn id="2" name="New2"/></tableColumns></table>' % NS)
    b.overrides.append(("/xl/tables/table3.xml", CT["table"]))
    b.save("w2_tables.xlsx")

    # ---------------------------------------------------------------- 3. hidden rows / columns / outline / widths
    b = Book()
    sh = b.sst
    spec = {1: [cS("A1", sh, "a"), cS("B1", sh, "b"), cS("C1", sh, "c")]}
    for r in range(2, 7):
        spec[r] = [cN("A%d" % r, r), cN("B%d" % r, r * 10), cN("C%d" % r, r * 100)]
    attrs = {3: ' hidden="1"', 4: ' outlineLevel="1"', 5: ' outlineLevel="1" hidden="1"', 6: ' collapsed="1"'}
    cols = '<cols><col min="2" max="2" width="9.14" hidden="1" customWidth="1"/><col min="3" max="3" width="30" customWidth="1"/></cols>'
    b.add_sheet("H", sheet_xml(rows(spec, attrs), "A1:C6", cols=cols))
    # widths only: a column with a width but no cells beyond; sheet where the last column has only width
    spec = {1: [cS("A1", sh, "x"), cS("B1", sh, "y")], 2: [cN("A2", 1), cN("B2", 2)]}
    b.add_sheet("W", sheet_xml(rows(spec), "A1:B2", cols='<cols><col min="1" max="5" width="25" customWidth="1"/><col min="10" max="12" width="5" style="0"/></cols>'))
    # hidden first row (header hidden) and a filtered-out row
    spec = {1: [cS("A1", sh, "h1"), cS("B1", sh, "h2")], 2: [cN("A2", 1), cN("B2", 2)], 3: [cN("A3", 3), cN("B3", 4)]}
    b.add_sheet("HH", sheet_xml(rows(spec, {1: ' hidden="1"', 3: ' hidden="1"'}), "A1:B3", extra_after='<autoFilter ref="A1:B3"/>'))
    b.save("w2_hidden.xlsx")

    # ---------------------------------------------------------------- 4. strings
    b = Book()
    sh = b.sst
    i_plain = sh.add("plain")
    i_rich = sh.raw('<si><r><rPr><b/><sz val="11"/></rPr><t>Bold</t></r><r><t xml:space="preserve"> and normal</t></r></si>', key=None)
    i_space = sh.add("  padded  ")
    i_ent = sh.add("a & b < c > d \" ' x")
    i_nl = sh.add("line1\nline2")
    i_ph = sh.raw('<si><t>漢字</t><rPh sb="0" eb="2"><t>かんじ</t></rPh><phoneticPr fontId="1"/></si>')
    i_rich_sp = sh.raw('<si><r><t xml:space="preserve">  lead </t></r><r><rPr><i/></rPr><t xml:space="preserve"> trail  </t></r></si>')
    i_empty = sh.raw("<si><t/></si>")
    i_crlf = sh.raw('<si><t xml:space="preserve">cr&#13;lf&#10;x_x000D_y</t></si>')
    i_esc = sh.raw("<si><t>_x0041_ _x000D_ A</t></si>")
    spec = {1: [cS("A1", sh, "kind"), cS("B1", sh, "value")]}
    labels = [("plain", i_plain), ("rich", i_rich), ("space", i_space), ("entity", i_ent), ("newline", i_nl), ("phonetic", i_ph),
              ("richspace", i_rich_sp), ("emptyt", i_empty), ("crlf", i_crlf), ("x_escape", i_esc)]
    for r, (lab, idx) in enumerate(labels, 2):
        spec[r] = [cS("A%d" % r, sh, lab), '<c r="B%d" t="s"><v>%d</v></c>' % (r, idx)]
    r = len(labels) + 2
    spec[r] = [cS("A%d" % r, sh, "inlineStr"), '<c r="B%d" t="inlineStr"><is><t>inline text</t></is></c>' % r]
    spec[r + 1] = [cS("A%d" % (r + 1), sh, "inlineRich"), '<c r="B%d" t="inlineStr"><is><r><t>in</t></r><r><rPr><b/></rPr><t>line</t></r></is></c>' % (r + 1)]
    spec[r + 2] = [cS("A%d" % (r + 2), sh, "formula_str"), '<c r="B%d" t="str"><f>"ab"&amp;"cd"</f><v>abcd</v></c>' % (r + 2)]
    spec[r + 3] = [cS("A%d" % (r + 3), sh, "bool_true"), '<c r="B%d" t="b"><v>1</v></c>' % (r + 3)]
    spec[r + 4] = [cS("A%d" % (r + 4), sh, "bool_false"), '<c r="B%d" t="b"><v>0</v></c>' % (r + 4)]
    spec[r + 5] = [cS("A%d" % (r + 5), sh, "err_div0"), '<c r="B%d" t="e"><v>#DIV/0!</v></c>' % (r + 5)]
    spec[r + 6] = [cS("A%d" % (r + 6), sh, "err_ref"), '<c r="B%d" t="e"><v>#REF!</v></c>' % (r + 6)]
    spec[r + 7] = [cS("A%d" % (r + 7), sh, "err_na"), '<c r="B%d" t="e"><v>#N/A</v></c>' % (r + 7)]
    spec[r + 8] = [cS("A%d" % (r + 8), sh, "t_str_nof"), '<c r="B%d" t="str"><v>plain str</v></c>' % (r + 8)]
    spec[r + 9] = [cS("A%d" % (r + 9), sh, "num_as_t_n"), '<c r="B%d" t="n"><v>7</v></c>' % (r + 9)]
    spec[r + 10] = [cS("A%d" % (r + 10), sh, "bool_t_b_text"), '<c r="B%d" t="b"><v>true</v></c>' % (r + 10)]
    spec[r + 11] = [cS("A%d" % (r + 11), sh, "err_value"), '<c r="B%d" t="e"><v>#VALUE!</v></c>' % (r + 11)]
    spec[r + 12] = [cS("A%d" % (r + 12), sh, "err_num"), '<c r="B%d" t="e"><v>#NUM!</v></c>' % (r + 12)]
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:B%d" % (r + 12)))
    b.save("w2_strings.xlsx")

    # ---------------------------------------------------------------- 5. formulas
    b = Book()
    sh = b.sst
    spec = {1: [cS("A1", sh, "n"), cS("B1", sh, "shared"), cS("C1", sh, "array"), cS("D1", sh, "cached_text"), cS("E1", sh, "cached_bool"), cS("F1", sh, "empty_v"), cS("G1", sh, "nov")]}
    for i, rr in enumerate(range(2, 6)):
        cells = [cN("A%d" % rr, i + 1)]
        if rr == 2:
            cells.append('<c r="B2"><f t="shared" ref="B2:B5" si="0">A2*2</f><v>2</v></c>')
        else:
            cells.append('<c r="B%d"><f t="shared" si="0"/><v>%d</v></c>' % (rr, (i + 1) * 2))
        spec[rr] = cells
    spec[2].append('<c r="C2"><f t="array" ref="C2:C3">A2:A3*10</f><v>10</v></c>')
    spec[3].append('<c r="C3"><v>20</v></c>')
    spec[2].append('<c r="D2" t="str"><f>"x"&amp;A2</f><v>x1</v></c>')
    spec[2].append('<c r="E2" t="b"><f>A2&gt;0</f><v>1</v></c>')
    spec[2].append('<c r="F2"><f>A2</f><v/></c>')
    spec[2].append('<c r="G2"><f>A2+1</f></c>')
    spec[3].append('<c r="D3" t="str"><f>A3&amp;""</f><v></v></c>')
    spec[3].append('<c r="F3" t="str"><f>""</f><v></v></c>')
    spec[4].append('<c r="F4" t="e"><f>1/0</f><v>#DIV/0!</v></c>')
    spec[5].append('<c r="F5"><f>A5</f><v>4</v></c>')
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:G5"))
    b.save("w2_formulas.xlsx")

    # ---------------------------------------------------------------- 6. hyperlinks, quotePrefix, comments, validation, cond. formatting
    b = Book()
    sh = b.sst
    qp = b.styles.xf(None, quote=True)
    spec = {1: [cS("A1", sh, "link"), cS("B1", sh, "quote"), cS("C1", sh, "cf"), cS("D1", sh, "dv"), cS("E1", sh, "cm")],
            2: [cS("A2", sh, "click"), cS("B2", sh, "123", qp), cN("C2", 5), cN("D2", 1), cN("E2", 9)],
            3: [cS("A3", sh, "also"), cS("B3", sh, "=notformula", qp), cN("C3", -5), cN("D3", 2), cN("E3", 8)]}
    extra = ('<conditionalFormatting sqref="C2:C3"><cfRule type="cellIs" dxfId="0" priority="1" operator="lessThan"><formula>0</formula></cfRule></conditionalFormatting>'
             '<dataValidations count="1"><dataValidation type="whole" allowBlank="1" showErrorMessage="1" sqref="D2:D3"><formula1>1</formula1><formula2>10</formula2></dataValidation></dataValidations>'
             '<hyperlinks><hyperlink ref="A2" r:id="rId2" display="click"/><hyperlink ref="A3" location="Data!E2" display="also"/></hyperlinks>')
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:E3", extra_after=extra),
                rels=[("rId1", "comments", "../comments1.xml"), ("rId2", "hyperlink", "https://example.invalid/x")])
    # hyperlink relationships are External; patch below
    b.parts["xl/comments1.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><comments xmlns="%s"><authors><author>me</author></authors><commentList>'
                                   '<comment ref="E2" authorId="0"><text><r><t>a note</t></r></text></comment></commentList></comments>' % NS)
    b.overrides.append(("/xl/comments1.xml", CT["comments"]))
    b.save("w2_misc.xlsx")
    import re as _re
    _p = os.path.join(OUT, "w2_misc.xlsx")
    with zipfile.ZipFile(_p) as zin:
        items = {n: zin.read(n) for n in zin.namelist()}
    _k = "xl/worksheets/_rels/sheet1.xml.rels"
    items[_k] = items[_k].replace(b'Target="https://example.invalid/x"', b'Target="https://example.invalid/x" TargetMode="External"')
    st = items["xl/styles.xml"].decode().replace("</styleSheet>", '<dxfs count="1"><dxf><font><color rgb="FFFF0000"/></font></dxf></dxfs></styleSheet>')
    items["xl/styles.xml"] = st.encode()
    with zipfile.ZipFile(_p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", items.pop("[Content_Types].xml"))
        for k, v in items.items():
            z.writestr(k, v)


    # ---------------------------------------------------------------- 7. chartsheet and drawing-only sheet
    def png():
        def chunk(t, d):
            c = struct.pack(">I", len(d)) + t + d
            return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        raw = b"\x00\xff\x00\x00"
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")


    b = Book()
    sh = b.sst
    b.add_sheet("Data", sheet_xml(simple_rows(b, [["v"], [1], [2], [3]]), "A1:A4"))
    b.add_sheet("Chart1", ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><chartsheet xmlns="%s" xmlns:r="%s"><sheetViews><sheetView workbookViewId="0"/></sheetViews><drawing r:id="rId1"/></chartsheet>' % (NS, RNS)),
                rels=[("rId1", "drawing", "../drawings/drawing1.xml")], kind="chartsheet")
    b.add_sheet("Pic", sheet_xml("", None, extra_after='<drawing r:id="rId1"/>'), rels=[("rId1", "drawing", "../drawings/drawing2.xml")])
    DR = 'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="%s"' % RNS
    b.parts["xl/drawings/drawing1.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr %s><xdr:absoluteAnchor><xdr:pos x="0" y="0"/><xdr:ext cx="9000000" cy="6000000"/>'
                                           '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="Chart 1"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>'
                                           '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rId1"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:absoluteAnchor></xdr:wsDr>' % DR)
    b.parts["xl/drawings/_rels/drawing1.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="%schart" Target="../charts/chart1.xml"/></Relationships>' % REL)
    b.parts["xl/charts/chart1.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:chart><c:plotArea><c:layout/>'
                                       '<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:ser><c:idx val="0"/><c:order val="0"/><c:val><c:numRef><c:f>Data!$A$2:$A$4</c:f></c:numRef></c:val></c:ser><c:axId val="111"/><c:axId val="222"/></c:barChart>'
                                       '<c:catAx><c:axId val="111"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/><c:crossAx val="222"/></c:catAx>'
                                       '<c:valAx><c:axId val="222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/><c:crossAx val="111"/></c:valAx></c:plotArea><c:plotVisOnly val="1"/></c:chart></c:chartSpace>')
    b.parts["xl/drawings/drawing2.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr %s><xdr:oneCellAnchor><xdr:from><xdr:col>1</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:ext cx="190500" cy="190500"/>'
                                           '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="Picture 1"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="190500" cy="190500"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:oneCellAnchor></xdr:wsDr>' % DR)
    b.parts["xl/drawings/_rels/drawing2.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="%simage" Target="../media/image1.png"/></Relationships>' % REL)
    b.parts["xl/media/image1.png"] = png()
    b.overrides += [("/xl/drawings/drawing1.xml", CT["drawing"]), ("/xl/drawings/drawing2.xml", CT["drawing"]), ("/xl/charts/chart1.xml", CT["chart"])]
    b.save("w2_chart.xlsx")

    # ---------------------------------------------------------------- 8. number formats
    FM = ["General", "0.00", "#,##0", "0.00E+00", "[$-409]d-mmm-yy;@", "dd/mm/yyyy", "mmm-yy", "yyyy-mm-dd hh:mm:ss", "d-mmm", '"Q"0', "0.0%",
          "$#,##0.00", '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)', "000000", "m/d/yyyy", "h:mm:ss", "0", "d/m/yyyy;@", "[$-F800]dddd\\,\\ mmmm\\ dd\\,\\ yyyy",
          "yyyy\\-mm\\-dd", "mm/dd/yy", "[$-409]mmmm d, yyyy;@", "hh:mm:ss.000", "yyyymmdd", "dd.mm.yy", "[$-809]dd mmmm yyyy"]
    b = Book()
    sh = b.sst
    cols_l = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    spec = {1: [], 2: [], 3: [], 4: []}
    for j, f in enumerate(FM):
        c = cols_l[j]
        xf = b.styles.xf(f)
        spec[1].append(cS("%s1" % c, sh, "f%02d" % j))
        spec[2].append(cN("%s2" % c, "45356", xf))
        spec[3].append(cN("%s3" % c, "45356.5", xf))
        spec[4].append(cN("%s4" % c, "1234.5", xf))
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:%s4" % cols_l[len(FM) - 1]))
    spec = {1: [cS("A1", sh, "special")]}
    vals = ["1E+20", "1.5E-7", "0.1", "100", "12345678901234567890", "1E+15", "1.23456789012345678E+2", "0.000000123"]
    for r, v in enumerate(vals, 2):
        spec[r] = [cN("A%d" % r, v)]
    b.add_sheet("Special", sheet_xml(rows(spec), "A1:A%d" % (len(vals) + 1)))
    b.save("w2_fmts.xlsx")
    with open(os.path.join(OUT, "w2_fmts_formats.txt"), "w") as fh:
        fh.write("\n".join("f%02d\t%s" % (j, f) for j, f in enumerate(FM)))

    # ---------------------------------------------------------------- 9. dimension absent / empty rows
    b = Book()
    sh = b.sst
    b.add_sheet("NoDim", sheet_xml(simple_rows(b, [["a", "b"], [1, 2], [3, 4]]), None))
    b.add_sheet("EmptyRows", sheet_xml('<row r="1"/><row r="2"/><row r="3"/>', "A1"))
    b.add_sheet("EmptyRowsNoDim", sheet_xml('<row r="1"/><row r="2"/>', None))
    b.add_sheet("EmptySheetData", sheet_xml("", None))
    b.add_sheet("RowsSpans", sheet_xml('<row r="1" spans="1:3"/><row r="2" spans="1:3"><c r="B2"><v>5</v></c></row><row r="3" spans="1:3"/>', "A1:C3"))
    b.add_sheet("EmptyCells", sheet_xml('<row r="1"><c r="A1"/><c r="B1"/></row><row r="2"><c r="A2" t="s"><v>%d</v></c><c r="B2"/></row>' % sh.add("only"), "A1:B2"))
    b.add_sheet("DimLarge", sheet_xml(simple_rows(b, [["a", "b"], [1, 2]]), "A1:C5"))
    b.add_sheet("SpansWide", sheet_xml('<row r="1" spans="1:6"><c r="A1" t="s"><v>%d</v></c></row>' % sh.add("w"), None))
    b.save("w2_nodim.xlsx")

    # ---------------------------------------------------------------- 10. sheet names
    b = Book()
    sh = b.sst
    long31 = "A" * 31
    names = [long31, "R&D <x> 'q'", " lead", "trail ", "Data", "data", "DATA ", "a'b", "x&y", "tab nbsp", "名前", "Sheet.1"]
    for i, nm in enumerate(names):
        b.add_sheet(nm, sheet_xml(simple_rows(b, [["id"], [i]]), "A1:A2"))
    b.save("w2_sheetnames.xlsx")
    with open(os.path.join(OUT, "w2_sheetnames.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(names))
    print("w2 ok")

    # ---------------------------------------------------------------- 11. number precision as written by Excel (17 digits)
    b = Book()
    sh = b.sst
    vals = ["0.30000000000000004", "0.1", "1.0000000000000002", "123.456789012345678", "12345678901234567890", "0.123456789012345678",
            "3.0000000000000004E-1", "1234567.12345678901", "0.1000000000000000055511151231257827", "9007199254740993", "4.35", "2.675",
            "1.005", "0.12345678901234567", "0.1234567890123456", "123456789012345.6", "1234567890123456.7", "12345678901234567",
            "99999999999999.99", "0.7", "1.1", "0.12345678901234", "0.123456789012345", "123456789012345", "12345678901234.5", "1234567890.12345", "-0", "1E+30", "1E-30", "0.0000001234567890123456789", "1e5", "+5", ".5", "5."]
    spec = {1: [cS("A1", sh, "v")]}
    for r, v in enumerate(vals, 2):
        spec[r] = [cN("A%d" % r, v)]
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:A%d" % (len(vals) + 1)))
    for i, odd in enumerate(["0x10", "1,5", "NaN", "INF", " 5", "5 ", "1E", "--1"]):
        b.add_sheet("Odd%d" % i, sheet_xml(rows({1: [cS("A1", sh, "v")], 2: ['<c r="A2"><v>%s</v></c>' % odd]}), "A1:A2"))
    b.save("w2_nums.xlsx")
    with open(os.path.join(OUT, "w2_nums_values.txt"), "w") as fh:
        fh.write("\n".join(vals))

    # ---------------------------------------------------------------- 12. extras: t="d", explicit t="n" on date style, empty <v/>
    b = Book()
    sh = b.sst
    ds = b.styles.xf("yyyy-mm-dd")
    dts = b.styles.xf("yyyy-mm-dd hh:mm:ss")
    spec = {1: [cS("A1", sh, "case"), cS("B1", sh, "value")]}
    cases = [
        ("t_d_date", '<c r="B%d" t="d" s="%d"><v>2024-03-05</v></c>' % (2, ds)),
        ("t_d_datetime", '<c r="B%d" t="d" s="%d"><v>2024-03-05T10:30:00</v></c>' % (3, dts)),
        ("t_n_datestyle", '<c r="B%d" t="n" s="%d"><v>45356</v></c>' % (4, ds)),
        ("no_t_datestyle", '<c r="B%d" s="%d"><v>45356</v></c>' % (5, ds)),
        ("str_datestyle", '<c r="B%d" t="s" s="%d"><v>%d</v></c>' % (6, ds, sh.add("text in date style"))),
        ("bool_datestyle", '<c r="B%d" t="b" s="%d"><v>1</v></c>' % (7, ds)),
        ("empty_v_nonumt", '<c r="B%d"><v></v></c>' % 8),
        ("empty_v_t_n", '<c r="B%d" t="n"><v/></c>' % 9),
        ("inline_empty", '<c r="B%d" t="inlineStr"><is><t></t></is></c>' % 10),
        ("t_s_no_v", '<c r="B%d" t="s"/>' % 11),
        ("t_str_nov", '<c r="B%d" t="str"/>' % 12),
        ("t_str_empty_v", '<c r="B%d" t="str"><v></v></c>' % 13),
        ("err_in_datestyle", '<c r="B%d" t="e" s="%d"><v>#N/A</v></c>' % (14, ds)),
        ("t_n_text_v", '<c r="B%d" t="n"><v>abc</v></c>' % 15),
        ("t_b_2", '<c r="B%d" t="b"><v>2</v></c>' % 16),
        ("t_b_empty", '<c r="B%d" t="b"><v></v></c>' % 17),
        ("t_d_bad", '<c r="B%d" t="d"><v>notadate</v></c>' % 18),
    ]
    for i, (lab, cx) in enumerate(cases, 2):
        spec[i] = [cS("A%d" % i, sh, lab), cx]
    b.add_sheet("Data", sheet_xml(rows(spec), "A1:B%d" % (len(cases) + 1)))
    b.save("w2_extra.xlsx")



def _write_openpyxl(OUT: str) -> None:
    """Builds the synthetic workbooks for the Excel.Workbook measurements. Run: python3 make_workbooks.py [outdir]"""
    import datetime as dt
    import os
    import shutil
    import sys
    import zipfile
    import re

    import openpyxl
    from openpyxl.styles import PatternFill
    from openpyxl.utils.datetime import CALENDAR_MAC_1904
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table, TableStyleInfo



    def save(wb, name):
        wb.save(os.path.join(OUT, name + ".xlsx"))


    # 1. structure: 2 visible sheets, 1 hidden, 1 Excel Table, 1 defined name
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["A", "B"])
    ws.append([1, "x"])
    ws.append([2, "y"])
    ws2 = wb.create_sheet("Other")
    ws2.append(["K", "V"])
    ws2.append(["a", 10])
    ws2.append(["b", 20])
    ws2.append(["c", 30])
    t = Table(displayName="Tbl1", ref="A1:B4")
    t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium9", showRowStripes=True)
    ws2.add_table(t)
    ws3 = wb.create_sheet("Secret")
    ws3.append(["H"])
    ws3.append([99])
    ws3.sheet_state = "hidden"
    wb.defined_names["MyRange"] = DefinedName("MyRange", attr_text="Data!$A$1:$B$3")
    save(wb, "wb_struct")

    # 2. types: one column per kind
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    cols = [
        ("text", ["abc", "Hello World", "x"]),
        ("int", [1, -1, 123456789012345]),
        ("negzero", [-0.0, 0, 0]),
        ("dec", [0.1, 1 / 3, 2.5]),
        ("big", [1e20, 1.5e-7, 12345678.9]),
        ("bool", [True, False, True]),
        ("empty", [None, "a", None]),
        ("space", ["   ", " a ", "\t"]),
        ("emptystr", ["@@EMPTY@@", "q", None]),
        ("longtext", ["L" * 300, "m", "n"]),
        ("numtext", ["12", "007", "1.5"]),
        ("datetext", ["2024-01-05", "01/02/2024", "Jan 5"]),
        ("err", ["#DIV/0!", "#N/A", "#VALUE!"]),
    ]
    ws.append([c[0] for c in cols])
    for i in range(3):
        ws.append([c[1][i] for c in cols])
    # formatted columns appended to the right
    fmt = [
        ("date_only", [dt.datetime(2024, 3, 5), dt.datetime(2024, 12, 31), dt.datetime(1900, 3, 1)], "yyyy-mm-dd"),
        ("datetime", [dt.datetime(2024, 3, 5, 13, 45, 30), dt.datetime(2024, 3, 5, 0, 0, 0), dt.datetime(2024, 3, 5, 23, 59, 59)], "yyyy-mm-dd hh:mm:ss"),
        ("time_only", [dt.time(8, 30), dt.time(23, 59, 59), dt.time(0, 0)], "h:mm"),
        ("elapsed", [1.5, 0.25, 2.75], "[h]:mm:ss"),
        ("percent", [0.25, 0.5, 1.0], "0%"),
        ("currency", [1234.5, -5, 0], '"$"#,##0.00'),
        ("textfmt", [123, 4.5, "abc"], "@"),
        ("dt_noformat", [dt.datetime(2024, 3, 5, 6, 0, 0), dt.datetime(2024, 3, 6), dt.datetime(2024, 3, 7)], "General"),
        ("int_in_datefmt", [45000, 45000.5, 0], "yyyy-mm-dd"),
        ("numfmt_0.00", [3, 3.14159, 2.5], "0.00"),
    ]
    start = len(cols) + 1
    for j, (name, vals, nf) in enumerate(fmt):
        ws.cell(row=1, column=start + j, value=name)
        for i, v in enumerate(vals):
            c = ws.cell(row=2 + i, column=start + j, value=v)
            c.number_format = nf
    save(wb, "wb_types")

    # 2b. formulas: never calculated (openpyxl) and a copy with cached values injected
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["n", "f_num", "f_text", "f_err", "f_bool"])
    ws.append([2, "=A2*3", '="a"&"b"', "=1/0", "=A2>1"])
    ws.append([5, "=A3*3", '="c"&"d"', "=NA()", "=A3>10"])
    save(wb, "wb_formula_nocache")

    src = os.path.join(OUT, "wb_formula_nocache.xlsx")
    dst = os.path.join(OUT, "wb_formula_cached.xlsx")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                x = data.decode("utf-8")
                def inject(ref, typ, val):
                    nonlocal x
                    pat = re.compile(r'(<c r="%s"[^>]*?)(?: t="[a-z]+")?(>)(<f>.*?</f>)(<v\s*/>|<v></v>)?' % ref)
                    m = pat.search(x)
                    assert m, ref
                    t = f' t="{typ}"' if typ else ""
                    x = x[: m.start()] + m.group(1) + t + m.group(2) + m.group(3) + f"<v>{val}</v>" + x[m.end():]
                inject("B2", None, 6)
                inject("B3", None, 15)
                inject("C2", "str", "ab")
                inject("C3", "str", "cd")
                inject("D2", "e", "#DIV/0!")
                inject("D3", "e", "#N/A")
                inject("E2", "b", 1)
                inject("E3", "b", 0)
                data = x.encode("utf-8")
            zout.writestr(item, data)

    # 4. layout
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Lead"  # leading blank rows (3) and columns (2)
    ws["C4"] = "h1"; ws["D4"] = "h2"
    ws["C5"] = 1; ws["D5"] = 2
    ws["C6"] = 3; ws["D6"] = 4
    ws = wb.create_sheet("Mid")  # blank row and blank column in the middle
    ws.append(["a", None, "c"])
    ws.append([1, None, 3])
    ws.append([None, None, None])
    ws.append([4, None, 6])
    ws = wb.create_sheet("Trail")  # trailing cells with formatting only
    ws.append(["a", "b"])
    ws.append([1, 2])
    fill = PatternFill("solid", fgColor="FFFF00")
    for r in range(3, 6):
        for c in range(1, 5):
            ws.cell(row=r, column=c).fill = fill
    for r in range(1, 3):
        for c in range(3, 5):
            ws.cell(row=r, column=c).fill = fill
    ws = wb.create_sheet("Merged")
    ws.append(["a", "b", "c"])
    ws.append(["m", None, 1])
    ws.append([None, None, 2])
    ws.merge_cells("A2:B3")
    ws = wb.create_sheet("Empty")  # 0 cells
    ws = wb.create_sheet("OnlyFmt")  # only a formatted cell, no value
    ws["B2"].fill = fill
    ws = wb.create_sheet("OneCell")
    ws["A1"] = "solo"
    save(wb, "wb_layout")

    # 5. headers
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "EmptyHdr"
    ws.append(["a", None, "c"]); ws.append([1, 2, 3])
    ws = wb.create_sheet("DupHdr")
    ws.append(["a", "a", "A", "a"]); ws.append([1, 2, 3, 4])
    ws = wb.create_sheet("NumHdr")
    ws.append([1, 2.5, -3]); ws.append(["x", "y", "z"])
    ws = wb.create_sheet("DateHdr")
    ws.append([dt.datetime(2024, 1, 5), dt.datetime(2024, 1, 6, 7, 8), "t"]); ws.append([1, 2, 3])
    ws["A1"].number_format = "yyyy-mm-dd"; ws["B1"].number_format = "yyyy-mm-dd hh:mm"
    ws = wb.create_sheet("BoolHdr")
    ws.append([True, False, "t"]); ws.append([1, 2, 3])
    ws = wb.create_sheet("AllEmptyHdr")
    ws.cell(row=1, column=1).value = None
    ws.cell(row=2, column=1, value=1); ws.cell(row=2, column=2, value=2)
    ws = wb.create_sheet("LongHdr")
    ws.append(["H" * 1100, "b"]); ws.append([1, 2])
    ws = wb.create_sheet("MixedCol")  # a column with numbers and text, used for promote headers
    ws.append(["a", "b"]); ws.append([1, "x"]); ws.append(["t", 2]); ws.append([3, None])
    save(wb, "wb_headers")

    # 6/7. Excel Table object, offset table, defined names
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Offset"
    ws["C3"] = "k"; ws["D3"] = "v"
    for i in range(4):
        ws.cell(row=4 + i, column=3, value=f"r{i}")
        ws.cell(row=4 + i, column=4, value=i * 1.5)
    ws["A1"] = "outside"
    t = Table(displayName="OffsetTbl", ref="C3:D7")
    t.tableStyleInfo = TableStyleInfo(name="TableStyleLight1")
    ws.add_table(t)
    ws2 = wb.create_sheet("Sales")
    ws2.append(["Region", "Amt"]); ws2.append(["N", 1]); ws2.append(["S", 2])
    t2 = Table(displayName="SalesTbl", ref="A1:B3")
    ws2.add_table(t2)
    ws3 = wb.create_sheet("Sheet With Space")
    ws3.append(["p", "q"]); ws3.append([1, 2])
    ws4 = wb.create_sheet("it's.a \"name\"")
    ws4.append(["p"]); ws4.append([1])
    ws5 = wb.create_sheet("Ünï–名前")
    ws5.append(["p"]); ws5.append([1])
    wb.defined_names["RangeName"] = DefinedName("RangeName", attr_text="Sales!$A$1:$B$3")
    wb.defined_names["SingleCell"] = DefinedName("SingleCell", attr_text="Sales!$B$2")
    wb.defined_names["Constant"] = DefinedName("Constant", attr_text="42")
    wb.defined_names["Formula"] = DefinedName("Formula", attr_text="Sales!$B$2*2")
    ws.defined_names["LocalName"] = DefinedName("LocalName", attr_text="Offset!$C$3:$D$7")
    save(wb, "wb_names")

    # 9. 1904 date system
    wb = openpyxl.Workbook()
    wb.epoch = CALENDAR_MAC_1904
    ws = wb.active
    ws.title = "Data"
    ws.append(["d", "n"])
    ws.append([dt.datetime(2024, 3, 5), 1])
    ws.append([dt.datetime(2000, 1, 1, 12, 0), 2])
    ws["A2"].number_format = "yyyy-mm-dd"; ws["A3"].number_format = "yyyy-mm-dd hh:mm"
    save(wb, "wb_1904")

    # 3b. which number formats make a numeric cell a date/time in Power BI
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    fmts = ["mm-dd-yy", "d-mmm-yy", "d-mmm", "mmm-yy", "h:mm AM/PM", "h:mm:ss AM/PM", "h:mm", "h:mm:ss", "m/d/yy h:mm",
            "dd/mm/yyyy", "yyyy-mm-dd", "m/d/yyyy", "dddd, mmmm d, yyyy", "[$-409]mmmm d, yyyy", "yyyy-mm-dd hh:mm:ss",
            "mm:ss", "[h]:mm", "0.00", "General", "@", "0%", "# ?/?", "yyyy", "mmmm"]
    for j, f in enumerate(fmts):
        ws.cell(row=1, column=j + 1, value="f%02d" % j)
        c = ws.cell(row=2, column=j + 1, value=45356.5)
        c.number_format = f
    ws.cell(row=3, column=1, value="fmts: " + " | ".join(fmts))
    save(wb, "wb_datefmt")

    # 3c. numeric precision as stored
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["v", "note"])
    for v, note in [(0.1 + 0.2, "0.1+0.2"), (1.0000000000000002, "1+eps"), (2 / 3, "2/3"), (1e15, "1e15"), (123456789012345678.0, "1.23e17"),
                    (9007199254740993.0, "2^53+1"), (-0.0, "negzero"), (1e-7, "1e-7"), (123456.789e3, "123456789"), (0.000001234, "small"),
                    (99999999999999.99, "14 digits"), (1234567890.123456789, "long dec"), (-1.5, "neg"), (3.0, "three")]:
        ws.append([v, note])
    save(wb, "wb_nums")

    # 4b. wrong / missing <dimension> elements (patched into the XML afterwards)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DimSmall"      # dimension says A1 only, data A1:C3
    ws["A1"] = "a"; ws["B1"] = "b"; ws["C1"] = "c"
    ws.append([1, 2, 3]); ws.append([4, 5, 6])
    ws = wb.create_sheet("DimNone")   # no dimension element
    ws["A1"] = "a"; ws["B1"] = "b"
    ws.append([1, 2]); ws.append([3, 4])
    ws = wb.create_sheet("DimBig")    # dimension says A1:F20, data A1:B2
    ws["A1"] = "a"; ws["B1"] = "b"
    ws.append([1, 2])
    ws = wb.create_sheet("DimLead")   # dimension says A1:D6, data C4:D6
    ws["C4"] = "h1"; ws["D4"] = "h2"; ws["C5"] = 1; ws["D5"] = 2; ws["C6"] = 3; ws["D6"] = 4
    ws = wb.create_sheet("DimOffset")  # dimension says C4:D6, data A1:D6
    ws["A1"] = "x"; ws["B1"] = "y"; ws["C1"] = "z"; ws["D1"] = "w"
    ws.append([1, 2, 3, 4]); ws["C4"] = 7; ws["D6"] = 9
    ws = wb.create_sheet("DimClip")   # dimension says A1:B2, data A1:C3
    ws["A1"] = "a"; ws["B1"] = "b"; ws["C1"] = "c"; ws.append([1, 2, 3]); ws.append([4, 5, 6])
    ws = wb.create_sheet("DimA1A1")   # dimension says A1:A1 (range form), data A1:B2
    ws["A1"] = "a"; ws["B1"] = "b"; ws.append([1, 2])
    save(wb, "wb_dims")
    src = os.path.join(OUT, "wb_dims.xlsx")
    tmp = src + ".tmp"
    newdim = {"sheet1.xml": '<dimension ref="A1"/>', "sheet2.xml": "", "sheet3.xml": '<dimension ref="A1:F20"/>',
              "sheet4.xml": '<dimension ref="A1:D6"/>', "sheet5.xml": '<dimension ref="C4:D6"/>', "sheet6.xml": '<dimension ref="A1:B2"/>', "sheet7.xml": '<dimension ref="A1:A1"/>'}
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            d = zin.read(item.filename)
            base = item.filename.split("/")[-1]
            if item.filename.startswith("xl/worksheets/") and base in newdim:
                d = re.sub(r"<dimension ref=\"[^\"]*\"\s*/>", newdim[base], d.decode("utf-8")).encode("utf-8")
            zout.writestr(item, d)
    os.replace(tmp, src)

    # 8b. sheet states and text oddities
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Vis"
    ws.append(["a"]); ws.append([1])
    ws = wb.create_sheet("Hid"); ws.sheet_state = "hidden"; ws.append(["b"]); ws.append([2])
    t = Table(displayName="HidTbl", ref="A1:A2"); ws.add_table(t)
    ws = wb.create_sheet("VeryHid"); ws.sheet_state = "veryHidden"; ws.append(["c"]); ws.append([3])
    wb.defined_names["VisName"] = DefinedName("VisName", attr_text="Vis!$A$1:$A$2")
    wb.defined_names["HidName"] = DefinedName("HidName", attr_text="Vis!$A$1", hidden=True)
    save(wb, "wb_hidden")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["txt", "num"])
    for i, v in enumerate(["line1\nline2", "tab\there", "a & b < c > d", "emoji \U0001F600 x", " lead", "trail ", "  both  ", "caf\u00e9", "quote \"q\" 'z'", "back\\slash", "=not a formula", "'apostrophe", "1,234", "#N/A text", "TRUE"]):
        ws.append([v, i])
    save(wb, "wb_text")

    # 3d. date serial edge cases under date-only, time-only and datetime formats
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    fm = ["yyyy-mm-dd", "h:mm", "yyyy-mm-dd hh:mm"]
    ws.append(["serial", "dfmt", "tfmt", "dtfmt"])
    for v in [0, 0.5, 1, 59, 60, 61, 45356, 45356.5, 2958465, 2958466, -1, 0.999999999, 45356.000001, 45356.9999999, 1.5, 366, 36526]:
        ws.append([v, v, v, v])
        r = ws.max_row
        for j, f in enumerate(fm):
            ws.cell(row=r, column=2 + j).number_format = f
    save(wb, "wb_dtvals")

    # 3e. custom number format battery (value 45356.5 in each)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    fmts2 = ["[h]:mm:ss", "[h]:mm", "[mm]:ss", "[s]", "h:mm:ss.000", "hh:mm:ss.00", "d", "dd", "ddd", "m", "mm", "mmm", "yy", "yyyy", "d/m", "m/yy",
             "mmmm yyyy", "hh", "h AM/PM", "[$-F800]dddd, mmmm dd, yyyy", "[$-F400]h:mm:ss AM/PM", '"Date: "yyyy-mm-dd', "yyyy-mm-dd;@",
             "[Red]yyyy-mm-dd", "General;General", "0.00E+00", "#,##0", "[$-409]d-mmm-yy", "yyyy-mm-dd\\Thh:mm:ss", "mm/dd/yyyy hh:mm", "d\\ mmmm", '"x"0', "yyyy-mm-dd hh:mm:ss.000", "ss", "AM/PM", "e", "ggg", "b2"]
    for j, f in enumerate(fmts2):
        ws.cell(row=1, column=j + 1, value="g%02d" % j)
        c = ws.cell(row=2, column=j + 1, value=45356.5)
        c.number_format = f
    save(wb, "wb_fmt2")
    wb = openpyxl.Workbook()  # same formats, integer serial (date-only vs datetime decision)
    ws = wb.active
    ws.title = "Data"
    for j, f in enumerate(fmts2):
        ws.cell(row=1, column=j + 1, value="g%02d" % j)
        c = ws.cell(row=2, column=j + 1, value=45356)
        c.number_format = f
    save(wb, "wb_fmt3")
    with open(os.path.join(OUT, "wb_fmt2_formats.txt"), "w") as fh:
        fh.write("\n".join("g%02d\t%s" % (j, f) for j, f in enumerate(fmts2)))

    # 4c. type inference depth: 3000 data rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["late_text", "early_num", "late_num", "early_text", "mixed_lead_null", "bool_then_num"])
    for i in range(1, 3001):
        ws.append([
            "oops" if i == 2600 else i,
            i if i > 20 else "t%d" % i,
            None if i <= 1200 else i,
            "word" if i == 5 else i,
            None if i <= 2000 else "s%d" % i,
            (i % 2 == 0) if i < 2500 else i,
        ])
    save(wb, "wb_big")

    # 12. follow-up steps: typed measures
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["A", "B", "C", "D", "E"])
    ws.append(["12", "x", dt.datetime(2024, 3, 5, 13, 0), 12.5, 1])
    ws.append(["7", "y", dt.datetime(2024, 3, 6), 13.5, None])
    ws.append([None, None, None, None, 3])
    ws.append([2.5, 3, dt.datetime(2024, 3, 7), 0.5, 4])
    ws["C2"].number_format = "yyyy-mm-dd hh:mm"; ws["C3"].number_format = "yyyy-mm-dd"; ws["C5"].number_format = "yyyy-mm-dd"
    save(wb, "wb_follow")

    # 12b. headers-in-first-row sheet with data typed (for promote headers)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["name", "qty", "when"])
    ws.append(["a", 1, dt.datetime(2024, 1, 1)])
    ws.append(["b", 2, dt.datetime(2024, 1, 2)])
    ws["C2"].number_format = "yyyy-mm-dd"; ws["C3"].number_format = "yyyy-mm-dd"
    save(wb, "wb_simple")

    # 11. error files
    with open(os.path.join(OUT, "bad_text.xlsx"), "w") as f:
        f.write("this is not a workbook\n")
    with open(os.path.join(OUT, "bad_corrupt.xlsx"), "wb") as f:
        src = open(os.path.join(OUT, "wb_simple.xlsx"), "rb").read()
        f.write(src[: len(src) // 2])
    open(os.path.join(OUT, "bad_empty.xlsx"), "wb").close()
    shutil.copy(os.path.join(OUT, "wb_simple.xlsx"), os.path.join(OUT, "wb_as_name.xls"))
    print("ok")


    # ---- post-process: make files look like real Excel output (applyNumberFormat flags, shared strings) ----
    from xml.sax.saxutils import escape


    def realistic(path, keep_inline_copy=None, strip_tn=True):
        if keep_inline_copy:
            shutil.copy(path, keep_inline_copy)
        tmp = path + ".tmp"
        with zipfile.ZipFile(path) as zin:
            names = zin.namelist()
            has_sst = "xl/sharedStrings.xml" in names
            sst = []
            out = {}
            for n in names:
                d = zin.read(n)
                if n == "xl/styles.xml":
                    x = d.decode("utf-8")
                    def fix(m):
                        tag = m.group(0)
                        mm = re.search(r'numFmtId="(\d+)"', tag)
                        if mm and mm.group(1) != "0" and "applyNumberFormat" not in tag:
                            tag = tag.replace("<xf ", '<xf applyNumberFormat="1" ', 1)
                        return tag
                    head, sep, tail = x.partition("<cellXfs")
                    if sep:
                        body, sep2, rest = tail.partition("</cellXfs>")
                        body = re.sub(r"<xf [^>]*?/?>", fix, body)
                        x = head + sep + body + sep2 + rest
                    d = x.encode("utf-8")
                elif re.match(r"xl/worksheets/sheet\d+\.xml$", n) and not has_sst:
                    x = d.decode("utf-8")
                    def to_shared(m):
                        attrs, text = m.group(1), m.group(2)
                        sst.append(text)
                        attrs = attrs.replace(' t="inlineStr"', "")
                        return "<c%s t=\"s\"><v>%d</v></c>" % (attrs, len(sst) - 1)
                    if strip_tn:
                        x = x.replace(' t="n"', '')
                    x = re.sub(r'<c([^>]*?t="inlineStr"[^>]*)><is><t(?: [^>]*)?>(.*?)</t></is></c>', to_shared, x, flags=re.S)
                    d = x.encode("utf-8")
                out[n] = d
        if not has_sst and sst:
            out["xl/sharedStrings.xml"] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" uniqueCount="%d">%s</sst>'
                % (len(sst), len(sst), "".join('<si><t xml:space="preserve">%s</t></si>' % ("" if t == "@@EMPTY@@" else t) for t in sst))
            ).encode("utf-8")
            ct = out["[Content_Types].xml"].decode("utf-8")
            ct = ct.replace("</Types>", '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>')
            out["[Content_Types].xml"] = ct.encode("utf-8")
            rel = out["xl/_rels/workbook.xml.rels"].decode("utf-8")
            rel = rel.replace("</Relationships>", '<Relationship Id="rIdSst" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
            out["xl/_rels/workbook.xml.rels"] = rel.encode("utf-8")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for n, d in out.items():
                zout.writestr(n, d)
        os.replace(tmp, path)


    TN_COPIES = ("wb_simple", "wb_types", "wb_datefmt")  # same file but numeric cells keep an explicit t="n" (what openpyxl writes)
    for base in TN_COPIES:
        shutil.copy(os.path.join(OUT, base + ".xlsx"), os.path.join(OUT, "tn_" + base[3:] + ".xlsx"))
        realistic(os.path.join(OUT, "tn_" + base[3:] + ".xlsx"), strip_tn=False)
    for fn in sorted(os.listdir(OUT)):
        if fn.startswith("wb_") and fn.endswith((".xlsx", ".xls")) and "inline" not in fn:
            realistic(os.path.join(OUT, fn), os.path.join(OUT, "wb_simple_inline.xlsx") if fn == "wb_simple.xlsx" else None)
    print("realistic ok")

