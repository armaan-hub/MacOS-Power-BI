"""Excel.Workbook(workbook, optional useHeaders, optional delayTypes): the sheets, tables and defined names of an .xlsx
file as a table (brief XL2a, pass 1). The rules are the measured findings in xl2/FINDINGS.md (pass 1 rules 1-33, pass 2
rules P1-P15; the P-rules win where they correct pass 1). The Power BI answers are the authority
(tests/pq_excel_workbook_answers.json).

Result table: Name, Data, Item, Kind, Hidden. Rows: every sheet (Kind "Sheet"), then every table (Kind "Table"), then every
defined name that is a reference (Kind "DefinedName"), in file order. Data is read lazily, one thunk per row.

Reading is done with the standard library only (zipfile and xml.etree). A file that is not a zip package, a zip with an
unsafe member path, an XML part with a DOCTYPE or entity declaration, and a .xls (BIFF) file are engine gaps (explicit
"not supported by this engine yet" errors), never guessed values. Cell errors (t="e") are lazy cell errors (a Thunk that
raises DataFormat.Error), as Table.TransformColumnTypes does.

Review fixes (XL2a fix1, Power BI is the authority):
- Limits: a rectangle is checked against MAX_CELLS before any grid is built; a cell or range past row 1,048,576 or
  column 16,384 is the engine gap. The sheet is read in one pass (iterparse) and its cells are counted while reading,
  so Excel.Workbook refuses an oversized sheet before any Data is read.
- Header dedupe (_dedupe, also the result Name column): walk left to right; a name already taken gets the name plus the
  next value of ONE counter shared by the whole list; a candidate already taken is skipped and the counter keeps going.
  Measured: x,x,y,y,x -> x,x1,y,y2,x3; x,x,x,y,y,x1,x -> x,x1,x2,y,y3,x14,x5. For the result Name column the same walk
  over sheets, tables and names in order gives Sales, Sales1 (sheet Sales and table Sales) and Inv, Inv2 only after the
  Sales collision (one shared counter; a lone Inv collision would be Inv1 by this rule, not measured).
- Empty header: named by its position inside the range (Column2 for the second column of D1:G3). A range that is one
  empty cell keeps its sheet column (measured: B2:B2 gives Column2).
- Defined names: listed only when the formula STARTS with a reference to an existing sheet (case-sensitive; no ':' in
  the sheet name, so no 3-D); a tail after the reference is allowed only after an operator (Plain!$A$1*2 is listed with
  the DataSource error); #REF!, unions, functions, names and unknown sheets are not listed.
- A cell or area name is clipped to the used range of its sheet; an empty result is 0 rows and Column1 (guess: the
  columns are clipped too).
- Date format: a format is a date when ANY section has two or more date/time tokens (guess); a bare dddd is a number,
  only [$-F800] long-date forms are dates; built-in ids 27-36 and 50-58 are plain numbers.
- Cells: inline strings ignore phonetic runs; an empty is element is null; TRUE/true with no t is a logical; t="e" with
  an empty v is text; number parsing is ASCII only; a negative serial takes the absolute fraction.
- Bad ids (style, row, numFmtId, localSheetId), duplicate part names: the engine gap. External relationships are not
  parts.

Re-review fixes (XL2a fix2): a cell or area name keeps all its columns; its rows run to the last row at or before the
range's last row that has a cell in the sheet (0 rows keeps the columns); a whole-row name takes columns A to the last
used column. A date format is one rule over all sections: an m token with another date or time letter (AM/PM is not a
token; a [$-F800] bare dddd is the special case). A date-styled number that is not a valid serial is a plain double.
A negative serial in (-1, 0) is 1899-12-30 plus the absolute fraction. Booleans are case-insensitive, unpadded. A
generated header name equal to a literal header is the Power BI error "The field 'ColumnN' already exists in the
record.". Names with outer spaces are not listed; the error tail of a range starts at its second reference. An unknown
XML encoding is the engine gap.

Guesses, all marked where they are used: the bounding box of cells as the range when InferSheetDimensions is true or no
dimension is given; a cell with no r attribute is the next column; a whole-column name runs from row 1 to the last row.
"""
from __future__ import annotations

import datetime as _dt
import io
import math
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Optional

from . import budget as B
from . import values as V

# Safety limits (module globals, read at call time so tests can patch them with tiny values).
# Lowered (XL2c fix 1, measured): a 490k-cell shared-string part took the app to ~1 GB. At these limits the worst file the
# engine accepts (500k numeric cells, or 350k cells of text) peaks near 390 MiB in the engine, the app base is ~210 MiB.
MAX_WORKBOOK_EXPANDED_BYTES = 32 * 1024 * 1024  # uncompressed bytes of all parts read from one file
MAX_WORKBOOK_PART_BYTES = 32 * 1024 * 1024  # one part
MAX_CELLS = 350_000  # cells of one sheet or table read (Excel reads only; the CSV limit in file_import stays 500,000)
_READ_CHUNK = 64 * 1024  # a part is read in chunks and refused as soon as its limit is passed (zip bomb, fix 2)
ROW_CAP = 1_048_576  # Excel's last row; a cell or range past it is the engine gap (review finding 1)
COL_CAP = 16_384  # Excel's last column (XFD); past it is the engine gap (review finding 1)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_RELS_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

GAP_NOT_XLSX = "Excel.Workbook over a file that is not a .xlsx workbook"
GAP_DOCTYPE = "Excel.Workbook over an XML part with a DOCTYPE or entity declaration"
GAP_UNSAFE_PATH = "Excel.Workbook over a file with an unsafe part path"
GAP_SHARED_INDEX = "Excel.Workbook over a shared string index that is out of range"
GAP_BAD_NUMBER = "Excel.Workbook over a non-numeric style, row or format id"
GAP_DUPLICATE_PART = "Excel.Workbook over a file with duplicate part names"
GAP_SHEET_INDEX = "Excel.Workbook over a defined name whose sheet index is past the sheets"

LOGICAL = V.TypeValue("logical")
BINARY = V.TypeValue("binary")
OPTIONS = ("UseHeaders", "DelayTypes", "InferSheetDimensions")
RESULT_COLS = (("Name", "text"), ("Data", "table"), ("Item", "text"), ("Kind", "text"), ("Hidden", "logical"))
_KINDS = ("text", "number", "logical", "date", "datetime")
_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")  # ASCII only (finding 9)
_ASCII_INT = re.compile(r"[0-9]+")
_XML_SPACE_CHARS = " \t\r\n"  # the only whitespace the <v> rules strip (measured: NBSP is content, not space)


def _ascii_strip(v: str) -> str:
    return v.strip(_XML_SPACE_CHARS)
_CELL_REF = re.compile(r"\$?([A-Za-z]{1,3})\$?([0-9]+)")  # ASCII digits only (finding 10)
_DOCTYPE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)")
_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")

# built-in number format ids (ECMA-376 section 18.8.30); 27-36 and 50-58 are plain numbers in Power BI (finding 8a)
_BUILTIN_FORMATS = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 11: "0.00E+00",
    12: "# ?/?", 13: "# ??/??", 14: "mm-dd-yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM", 20: "h:mm", 21: "h:mm:ss", 22: "m/d/yy h:mm", 45: "mm:ss", 46: "[h]:mm:ss",
    47: "mm:ss.0", 48: "##0.0E+0", 49: "@",
}
_LOCALE_DATE_IDS = set(range(27, 37)) | set(range(50, 59))


def _gap(message: str) -> V.MError:
    return V.generic_error(f"{message} is not supported by this engine yet.")


def _too_big() -> V.MError:
    return V.MError("Expression.Error", f"The Excel source exceeds the {MAX_WORKBOOK_EXPANDED_BYTES:,}-byte limit.")


def _bounds_gap() -> V.MError:
    return _gap(f"Excel.Workbook over a cell beyond row {ROW_CAP:,} or column {COL_CAP:,}")


def _too_many_cells() -> V.MError:
    return V.MError("Expression.Error", f"The Excel source exceeds the {MAX_CELLS:,}-cell limit.")


def _ascii_int(value: Optional[str], default: int, what: str = GAP_BAD_NUMBER) -> int:
    """An attribute read as an ASCII integer; anything else is the engine gap (finding 10)."""
    if value is None:
        return default
    if not _ASCII_INT.fullmatch(value):
        raise _gap(what)
    return int(value)


def _unsafe_name(name: str) -> bool:
    if name.startswith(("/", "\\")) or ":" in name.split("/")[0] or "\\" in name:
        return True
    return ".." in name.split("/")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _cell_pos(ref: str) -> Optional[tuple]:
    """(row, col) of a cell reference such as B7 or $B$7, or None."""
    m = _CELL_REF.fullmatch(ref.strip())
    if not m:
        return None
    return int(m.group(2)), _col_index(m.group(1))


def _area(ref: str) -> Optional[tuple]:
    """(r0, c0, r1, c1) of a cell or area reference (A1 or A1:B2), or None."""
    parts = ref.strip().split(":")
    if len(parts) == 1:
        pos = _cell_pos(parts[0])
        return None if pos is None else (pos[0], pos[1], pos[0], pos[1])
    if len(parts) != 2:
        return None
    a, b = _cell_pos(parts[0]), _cell_pos(parts[1])
    if a is None or b is None:
        return None
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def _first_section(code: str) -> str:
    """The first section of a format code (the part before an unquoted ';')."""
    quoted = False
    for i, ch in enumerate(code):
        if ch == '"':
            quoted = not quoted
        elif ch == ";" and not quoted:
            return code[:i]
    return code


def _classify_format(code: str) -> tuple:
    """(is_date, has_time) of a number format code (finding 2, one rule over ALL sections, measured on the saved rows):
    the code outside quotes, brackets and escapes is scanned as one string; it is a date/time format when it has an m
    token (m, mm, mmm, mmmm, or m after h or before s) AND another date or time letter (d, y, h, s); AM/PM is not a
    token. The one special case: a [$-F800] long-date code whose only date letters are one dddd run (guess, measured)."""
    runs: list = []  # [letter, length, end index]
    i, n = 0, len(code)
    while i < n:
        ch = code[i]
        if ch == '"':
            j = code.find('"', i + 1)
            i = n if j < 0 else j + 1
            continue
        if ch in "\\_*":
            i += 2
            continue
        if ch == "[":
            j = code.find("]", i + 1)
            i = n if j < 0 else j + 1
            continue
        if code[i:i + 5].upper() == "AM/PM":
            i += 5
            continue
        if code[i:i + 3].upper() == "A/P":
            i += 3
            continue
        low = ch.lower()
        if low in "dmyhs":
            if runs and runs[-1][0] == low and runs[-1][2] == i - 1:
                runs[-1][1] += 1
                runs[-1][2] = i
            else:
                runs.append([low, 1, i])
        i += 1
    letters = {r[0] for r in runs}
    long_date = "[$-F800]" in code and len(runs) == 1 and runs[0][0] == "d" and runs[0][1] >= 4
    is_date = ("m" in letters and bool(letters & {"d", "y", "h", "s"})) or long_date
    has_time = is_date and bool(letters & {"h", "s"})
    return is_date, has_time


def _format_code_of(fid: int, custom: dict) -> str:
    if fid in custom:
        return custom[fid]
    if fid in _LOCALE_DATE_IDS:  # plain numbers in Power BI (finding 8a; was a yyyy-mm-dd guess)
        return "General"
    return _BUILTIN_FORMATS.get(fid, "General")


_LAST_1904_SERIAL = (_dt.date(9999, 12, 31) - _dt.date(1904, 1, 1)).days  # 2957003 (the 1900 system ends at 2958465)
_SERIAL_1904_SHIFT = 1462  # the 1900 and 1904 systems differ by 1462 days (Power BI: past the 1904 limit, number + 1462)


def _excel_day(n: int, date1904: bool) -> _dt.date:
    """The calendar day of whole serial n. 1900 system: 0 is 1899-12-31, 60 is 1900-03-01 (the phantom day)."""
    if date1904:
        return _dt.date(1904, 1, 1) + _dt.timedelta(days=n)
    if n == 0:
        return _dt.date(1899, 12, 31)
    if 1 <= n <= 59:
        return _dt.date(1899, 12, 31) + _dt.timedelta(days=n)
    if n == 60:
        return _dt.date(1900, 3, 1)
    return _dt.date(1899, 12, 30) + _dt.timedelta(days=n)


def _serial_value(x: float, date1904: bool, has_time: bool) -> Optional[V.MValue]:
    """Date, DateTime for serial x, or None when the day is outside the calendar (the cell then stays a number).
    Fractions round to whole milliseconds (rule 17). Datetime when there is a time token or a fraction (rule 16)."""
    if not math.isfinite(x):
        return None
    # the magnitude is split into whole days and a fraction, and the sign goes on the whole days (finding 9e: a
    # negative serial uses the absolute fraction, -123.4567 -> day -123 and the fraction 0.4567)
    if date1904 and x < 0:
        # 1904 system (measured): a negative serial is floor arithmetic from 1904-01-01, -0.5 -> 1903-12-31 12:00
        whole = math.floor(x)
        sign = 1
        frac = x - whole
    else:
        sign = -1 if x < 0 else 1
        magnitude = abs(x)
        whole = math.floor(magnitude)
        frac = magnitude - whole
    ms = math.floor(frac * 86400000 + 0.5)
    if ms >= 86400000:
        whole, ms = whole + 1, ms - 86400000
    n = sign * whole
    try:
        # a negative serial with no whole day is 1899-12-30 plus the fraction (finding 4); the zero day is 1899-12-31
        day = _dt.date(1899, 12, 30) if (n == 0 and sign < 0 and not date1904) else _excel_day(n, date1904)
    except (OverflowError, ValueError):
        return None
    if ms == 0 and not has_time:  # a fraction that rounds to no milliseconds is a whole day (measured, v01)
        return V.Date(day)
    try:
        return V.make_datetime(V.date_ticks(day) + ms * 10_000)
    except V.MError:
        return None


class _Scan:
    """What one pass over a worksheet keeps: the dimension, the table part ids, the row numbers and one record per
    cell (position, t, s, v text, inline text). Cells are converted to values only when a table reads them."""
    __slots__ = ("dim", "table_ids", "row_nums", "records")

    def __init__(self) -> None:
        self.dim = None
        self.table_ids: list = []
        self.row_nums: set = set()
        self.records: list = []  # (row, col, t, s, v or None, inline text or None, xml:space preserve on v)


class _Sheet:
    __slots__ = ("name", "state", "is_chart", "scan", "part", "tables", "_grid", "index")

    def __init__(self, name: str, state: str, is_chart: bool, scan, part: str, index: int) -> None:
        self.name = name
        self.state = state
        self.is_chart = is_chart
        self.scan = scan
        self.part = part
        self.tables: list = []  # (name, ref, header-name list (tableColumn names), root part)
        self._grid = None
        self.index = index

    @property
    def hidden(self) -> bool:
        return self.state in ("hidden", "veryHidden")


class _Book:
    def __init__(self, zf: zipfile.ZipFile) -> None:
        self.zf = zf
        self.names = set(zf.namelist())
        self.total = 0
        self.date1904 = False
        self.shared: list = []
        self.xf_info: list = []
        self.sheets: list = []
        self.table_objs: list = []  # (sheet, name, ref, column names, part root)
        self.defined: list = []  # (name, local sheet index or None, hidden, formula)

    # ---- package access -------------------------------------------------------------------------------------------

    def read(self, part: str) -> Optional[bytes]:
        if part not in self.names:
            return None
        limit = min(MAX_WORKBOOK_PART_BYTES, MAX_WORKBOOK_EXPANDED_BYTES - self.total)
        buffer = bytearray()
        try:
            with self.zf.open(part) as fh:
                while True:  # the decompressed size is counted as it is produced; ZipInfo.file_size is not trusted
                    chunk = fh.read(_READ_CHUNK)
                    if not chunk:
                        break
                    buffer += chunk
                    if len(buffer) > limit:
                        raise _too_big()
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError, ValueError) as exc:
            raise V.generic_error(f"{GAP_NOT_XLSX} is not supported by this engine yet.") from exc
        data = bytes(buffer)
        self.total += len(data)
        if _DOCTYPE.search(data):
            raise _gap(GAP_DOCTYPE)
        return data

    def xml(self, part: str) -> Optional[ET.Element]:
        data = self.read(part)
        if data is None:
            return None
        try:
            return ET.fromstring(data)
        except (ET.ParseError, LookupError, ValueError) as exc:  # unknown encoding: the gap (finding 8)
            raise _gap(GAP_NOT_XLSX) from exc

    def rels(self, owner: str) -> dict:
        """Relationship Id -> (Type, resolved part) for the relationships of part ``owner``."""
        folder, base = posixpath.split(owner)
        root = self.xml(posixpath.join(folder, "_rels", base + ".rels"))
        out = {}
        if root is None:
            return out
        for rel in root.iter(PKG_RELS_NS + "Relationship"):
            if rel.get("TargetMode") == "External":  # a link to another file is not a part (finding 11)
                continue
            out[rel.get("Id")] = (rel.get("Type", ""), _resolve(folder, rel.get("Target", "")))
        return out


def _resolve(folder: str, target: str) -> str:
    if target.startswith("/"):
        path = target[1:]
    else:
        path = posixpath.normpath(posixpath.join(folder, target)) if folder else posixpath.normpath(target)
    if path.startswith("../") or path == ".." or path.startswith("/") or _unsafe_name(path):
        raise _gap(GAP_UNSAFE_PATH)
    return path


def _open(data: bytes) -> _Book:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError, RuntimeError) as exc:
        raise _gap(GAP_NOT_XLSX) from exc
    for info in infos:
        if _unsafe_name(info.filename):
            raise _gap(GAP_UNSAFE_PATH)
    if len({info.filename for info in infos}) != len(infos):
        raise _gap(GAP_DUPLICATE_PART)
    book = _Book(zf)
    root_rels = book.xml("_rels/.rels")
    wb_part = None
    if root_rels is not None:
        for rel in root_rels.iter(PKG_RELS_NS + "Relationship"):
            if rel.get("Type", "").endswith("/officeDocument"):
                wb_part = _resolve("", rel.get("Target", ""))
                break
    wb_part = wb_part or "xl/workbook.xml"
    wb = book.xml(wb_part)
    if wb is None:
        raise _gap(GAP_NOT_XLSX)
    wb_rels = book.rels(wb_part)
    pr = wb.find(NS + "workbookPr")
    book.date1904 = pr is not None and pr.get("date1904") in ("1", "true")
    _load_styles_and_strings(book, wb_rels)
    sheet_nodes = wb.find(NS + "sheets")
    if sheet_nodes is None:
        raise _gap(GAP_NOT_XLSX)
    for index, node in enumerate(sheet_nodes.findall(NS + "sheet")):
        rid = node.get(RNS + "id")
        if rid not in wb_rels:
            raise _gap(GAP_NOT_XLSX)
        rel_type, part = wb_rels[rid]
        is_chart = rel_type.endswith("/chartsheet") or rel_type.endswith("/dialogsheet")
        scan = None if is_chart else _scan_sheet(book, part)
        if not is_chart and scan is None:
            raise _gap(GAP_NOT_XLSX)
        book.sheets.append(_Sheet(node.get("name", ""), node.get("state", "visible"), is_chart, scan, part, index))
    for sheet in book.sheets:
        if sheet.is_chart:
            continue
        table_ids = sheet.scan.table_ids
        if not table_ids:
            continue
        srels = book.rels(sheet.part)
        for rid in table_ids:
            if rid not in srels:
                raise _gap(GAP_NOT_XLSX)
            _, tpart = srels[rid]
            troot = book.xml(tpart)
            if troot is None:
                raise _gap(GAP_NOT_XLSX)
            tname = troot.get("displayName") or troot.get("name") or ""
            columns = [c.get("name", "") for c in troot.iter(NS + "tableColumn")]
            book.table_objs.append((sheet, tname, troot.get("ref", ""), columns))
    names_node = wb.find(NS + "definedNames")
    if names_node is not None:
        for node in names_node.findall(NS + "definedName"):
            local = node.get("localSheetId")
            local_index = _ascii_int(local, -1, GAP_SHEET_INDEX) if local is not None else None
            if local_index is not None and not 0 <= local_index < len(book.sheets):
                raise _gap(GAP_SHEET_INDEX)
            hidden = node.get("hidden") in ("1", "true")
            book.defined.append((node.get("name", ""), local_index, hidden, node.text or ""))
    return book


def _load_styles_and_strings(book: _Book, wb_rels: dict) -> None:
    for rel_type, part in wb_rels.values():
        if rel_type.endswith("/sharedStrings"):
            root = book.xml(part)
            if root is not None:
                book.shared = [_si_text(si) for si in root.findall(NS + "si")]
        elif rel_type.endswith("/styles"):
            root = book.xml(part)
            if root is not None:
                custom = {}
                nf = root.find(NS + "numFmts")
                if nf is not None:
                    for node in nf.findall(NS + "numFmt"):
                        custom[_ascii_int(node.get("numFmtId"), 0)] = node.get("formatCode", "General")
                xfs = root.find(NS + "cellXfs")
                if xfs is not None:
                    for xf in xfs.findall(NS + "xf"):
                        code = _format_code_of(_ascii_int(xf.get("numFmtId"), 0), custom)
                        is_text = _first_section(code).strip() == "@"
                        is_date, has_time = _classify_format(code)
                        book.xf_info.append((is_text, is_date, has_time))


def _unescape(text: str) -> str:
    return _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)


def _si_text(si: ET.Element) -> str:
    """Text of one shared string: rich runs concatenated, phonetic runs (rPh) ignored."""
    parts = []
    for child in si:
        if child.tag == NS + "t":
            parts.append(child.text or "")
        elif child.tag == NS + "r":
            for t in child.findall(NS + "t"):
                parts.append(t.text or "")
    return _unescape("".join(parts))


def _inline_text(is_node: ET.Element) -> Optional[str]:
    """Text of an inline string: t runs and rich runs, phonetic runs (rPh) ignored (finding 9); None when there is no
    t run at all (an empty is element is null)."""
    parts = []
    found = False
    for child in is_node:
        if child.tag == NS + "t":
            found = True
            parts.append(child.text or "")
        elif child.tag == NS + "r":
            for t in child.findall(NS + "t"):
                found = True
                parts.append(t.text or "")
    return _unescape("".join(parts)) if found else None


def _scan_sheet(book: _Book, part: str) -> Optional[_Scan]:
    """One pass over a worksheet part (iterparse; each row and cell element is cleared after it is read). The cell
    count is checked while reading, so a sheet past the limit is refused before any Data is read (finding 2)."""
    data = book.read(part)
    if data is None:
        return None
    scan = _Scan()
    previous_row = 0
    row_r = 0
    previous_col = 0
    count = 0
    cells_at_row_start = 0
    empty_rows = 0  # rows with no cells count against the same budget (measured residual: 1,048,576 empty rows)
    try:
        for event, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            tag = el.tag
            if event == "start":
                if tag == NS + "row":
                    text = el.get("r")
                    row_r = _ascii_int(text, previous_row + 1) if text is not None else previous_row + 1
                    if row_r > ROW_CAP:
                        raise _bounds_gap()
                    previous_row = row_r
                    previous_col = 0
                    cells_at_row_start = count
                    scan.row_nums.add(row_r)
                continue
            if tag == NS + "dimension":
                if el.get("ref"):
                    scan.dim = _area(el.get("ref"))
                    if scan.dim is not None and (scan.dim[2] > ROW_CAP or scan.dim[3] > COL_CAP):
                        raise _bounds_gap()
            elif tag == NS + "tablePart":
                scan.table_ids.append(el.get(RNS + "id"))
            elif tag == NS + "c":
                ref = el.get("r")
                pos = _cell_pos(ref) if ref else None
                if pos is None:
                    pos = (row_r, previous_col + 1)  # a cell without r: the next column (guess, not measured)
                if pos[0] > ROW_CAP or pos[1] > COL_CAP:
                    raise _bounds_gap()
                previous_col = pos[1]
                count += 1
                if count > MAX_CELLS:
                    raise _too_many_cells()
                v_node = el.find(NS + "v")
                scan.records.append((pos[0], pos[1], el.get("t", ""), el.get("s"),
                                     v_node is not None and v_node.get(XML_SPACE) == "preserve",
                                     None if v_node is None else (v_node.text or ""),
                                     _inline_text(el.find(NS + "is")) if el.find(NS + "is") is not None else None))
                el.clear()
            elif tag == NS + "row":
                if count == cells_at_row_start:
                    empty_rows += 1
                    if count + empty_rows > MAX_CELLS:
                        raise _too_many_cells()
                el.clear()
    except (ET.ParseError, LookupError, ValueError) as exc:  # an unknown encoding is the gap too (finding 8)
        raise _gap(GAP_NOT_XLSX) from exc
    return scan


def _grid_of(book: _Book, sheet: _Sheet) -> tuple:
    """(cells {(row, col): value or Thunk}, row numbers, dimension (r0, c0, r1, c1) or None) of a worksheet."""
    if sheet._grid is not None:
        return sheet._grid
    scan = sheet.scan
    if scan is None:
        sheet._grid = ({}, set(), None)
        return sheet._grid
    cells: dict = {}
    for row, col, t, s, preserve, v, inline in scan.records:
        cells[(row, col)] = _cell_value(book, t, s, v, inline, preserve)
    B.items(len(cells))
    sheet._grid = (cells, set(scan.row_nums), scan.dim)
    return sheet._grid


def _bool_word(v: str) -> Optional[bool]:
    """true or false in any ASCII case, with no padding (finding 5); None for any other text."""
    if v.isascii() and v.lower() in ("true", "false"):
        return v.lower() == "true"
    return None


def _cell_value(book: _Book, t: str, s: Optional[str], v: Optional[str], inline: Optional[str],
                preserve: bool = False) -> object:
    """The value of one cell: an M value, or a Thunk that raises the cell error (t="e")."""
    if t == "inlineStr":
        return V.Null() if inline is None else V.Text(inline)
    if v is None:
        return V.Null()
    if t == "s":
        if not _ASCII_INT.fullmatch(_ascii_strip(v)) or int(v) >= len(book.shared):
            raise _gap(GAP_SHARED_INDEX)
        return V.Text(book.shared[int(v)])
    if t in ("str", "d"):
        return V.Text(_unescape(v))
    if t == "b":
        if v == "1":
            return V.Logical(True)
        if v == "0":
            return V.Logical(False)
        word = _bool_word(v)
        if word is not None:
            return V.Logical(word)
        return V.Text("" if _ascii_strip(v) == "" and not preserve else v)  # measured: whitespace-only is "" unless preserved
    if t == "e":
        if v == "":
            return V.Text("")
        message = f"Invalid cell value '{v}'."
        return V.Thunk(lambda: _raise(V.MError("DataFormat.Error", message)))
    if v == "" or _ascii_strip(v) == "":  # measured: a whitespace-only no-t value is text "" (not " ")
        return V.Text(v if preserve else "")  # xml:space="preserve" keeps the whitespace as written (measured)
    if t == "":  # a no-t true or false in any case is a logical (finding 5); padded words stay text
        word = _bool_word(v)
        if word is not None:
            return V.Logical(word)
    s_text = _ascii_strip(v)
    if s_text == "NaN":
        return V.Number(float("nan"))
    if not _NUMBER_TEXT.fullmatch(s_text):
        return V.Text(v)
    is_text, is_date, has_time = (False, False, False)
    style = _ascii_int(s, 0)
    if 0 <= style < len(book.xf_info):
        is_text, is_date, has_time = book.xf_info[style]
    if is_text and t != "n":  # a text format with no t gives text; an explicit t="n" keeps a number (measured)
        return V.Text(s_text)
    if t == "" and is_date:  # explicit t="n" keeps the plain number (rule 14, P11)
        number = float(s_text)
        dated = _serial_value(number, book.date1904, has_time)
        if dated is not None:
            return dated
        if book.date1904 and number > _LAST_1904_SERIAL:  # measured: past 9999-12-31 the value is the number + 1462
            return V.Number(number + _SERIAL_1904_SHIFT)
        return V.Number(number)  # not a valid serial: a plain double, not the exact digits (finding 3)
    return V.number_from_literal(s_text)


def _raise(err: V.MError):
    raise err


def _pos_of(cells: dict, r: int, c: int) -> object:
    return cells.get((r, c), V.Null())


def _header_name(value: object, position: int) -> str:
    """The column name of a header cell. An empty header is named by its sheet column (position): measured
    (OnlyFmt with UseHeaders gives Column2 for cell B2). Data without headers is named by position in the range."""
    if isinstance(value, V.Text):
        return value.value
    if isinstance(value, V.Date):  # a date header is written with midnight time (G23, measured)
        value = V.make_datetime(V.date_ticks(value.value))
    if isinstance(value, (V.Number, V.Logical, V.DateTime)):
        from .stdlib import _text_from  # local import: stdlib imports this module
        return _text_from(value).value
    return f"Column{position}"


def _dedupe(names: list) -> list:
    """Duplicate names get the next value of ONE counter shared by the whole list (review finding 3, measured:
    x,x,y,y,x -> x,x1,y,y2,x3; x,x,x,y,y,x1,x -> x,x1,x2,y,y3,x14,x5). Walk left to right; a name already taken gets
    the name plus the next counter value, and a candidate that is already taken is skipped (the counter keeps going).
    The same function names the Name column of the result table (finding 5), over sheets, tables and names in order."""
    used: set = set()
    counter = 0
    out = []
    for name in names:
        if name not in used:
            used.add(name)
            out.append(name)
            continue
        counter += 1
        candidate = f"{name}{counter}"
        while candidate in used:
            counter += 1
            candidate = f"{name}{counter}"
        used.add(candidate)
        out.append(candidate)
    return out


def _kind_of_column(body: list, i: int) -> str:
    kinds = set()
    for row in body:
        value = row[i]
        if isinstance(value, (V.Thunk, V.Null)):  # cell errors do not decide a kind (measured: pass 2 probes f03, t01)
            continue
        kinds.add(V.kind_of(value))
    if len(kinds) == 1:
        only = kinds.pop()
        if only in _KINDS:
            return only
    return "any"


def _table_from_rows(rows: list, cols: list, use_headers: bool, delay: bool) -> V.Table:
    """Table of rows (tuples of cell values) whose columns are the sheet columns ``cols``."""
    if len(rows) * len(cols) > MAX_CELLS:
        raise _too_many_cells()
    B.items(len(rows))
    if use_headers and rows:
        head, body = rows[0], rows[1:]
        # an empty header is named by its position in the range (finding 4); a range that is one empty cell keeps its
        # sheet column (the measured OnlyFmt case: B2:B2 gives Column2)
        single_empty = len(rows) == 1 and len(cols) == 1 and isinstance(head[0], V.Null)
        names = [_header_name(head[i], cols[i] if single_empty else i + 1) for i in range(len(cols))]
        # a generated name (an empty header) that equals a literal header is an error, not a rename (finding 6)
        # the record's fields are added left to right: a name that equals an earlier name is an error when either of
        # the two is generated (measured: [empty,"Column3",empty,"Column1"] names Column3); two literals are renamed
        taken: dict = {}  # name -> True when an earlier field of that name was generated
        for i in range(len(cols)):
            generated = isinstance(head[i], (V.Null, V.Thunk))
            name = names[i]
            if name in taken and (generated or taken[name]):
                raise V.MError("Expression.Error", f"The field '{name}' already exists in the record.")
            taken[name] = taken.get(name, False) or generated
    else:
        body = rows
        names = [f"Column{i + 1}" for i in range(len(cols))]
    names = _dedupe(names)
    kinds = ["any"] * len(cols) if delay else [_kind_of_column(body, i) for i in range(len(cols))]
    return V.Table(tuple(zip(names, kinds)), tuple(tuple(r) for r in body))


def _range_table(cells: dict, r0: int, r1: int, cols: list, use_headers: bool, delay: bool) -> V.Table:
    """The table of a rectangle. The size is checked before any cell is read, so no grid is built past the limit."""
    if r1 > ROW_CAP or (cols and max(cols) > COL_CAP):
        raise _bounds_gap()
    if max(r1 - r0 + 1, 0) * len(cols) > MAX_CELLS:
        raise _too_many_cells()
    rows = [tuple(_pos_of(cells, r, c) for c in cols) for r in range(r0, r1 + 1)]
    return _table_from_rows(rows, cols, use_headers, delay)


def _sheet_table(book: _Book, sheet: _Sheet, use_headers: bool, infer: bool, delay: bool) -> V.Table:
    if sheet.is_chart:
        return V.Table((), ())
    cells, row_nums, dim = _grid_of(book, sheet)
    if not row_nums and not cells:
        return V.Table((("Column1", "any"),), ())
    cell_rows = {r for r, _ in cells}
    last = max(row_nums | cell_rows)
    if dim is not None and not infer and dim != (1, 1, 1, 1):
        r0, c0, r1d, c1d = dim
        r1 = min(r1d, last)
        cols = list(range(c0, c1d + 1)) if cells else []
    else:
        r0 = min(row_nums | cell_rows)
        r1 = last
        cols = list(range(min(c for _, c in cells), max(c for _, c in cells) + 1)) if cells else []
    return _range_table(cells, r0, r1, cols, use_headers, delay)


def _last_cell_row(cells: dict, limit: int) -> Optional[int]:
    """The last row at or before ``limit`` that has any cell in the sheet (any column), or None (finding 1, measured)."""
    rows = [r for r, _ in cells if r <= limit]
    return max(rows) if rows else None


def _ref_table(book: _Book, sheet: _Sheet, ref: tuple, use_headers: bool, delay: bool) -> V.Table:
    """A cell or area name (finding 1, measured on 14 cases): the columns are the range's columns, never clipped; the
    rows run from the range's first row to the last row at or before its last row that has a cell in the sheet. No
    such row before the range's first row gives 0 rows, and the columns are kept (a single cell range is Column1)."""
    cells, _, _ = _grid_of(book, sheet)
    r0, c0, r1, c1 = ref
    last = _last_cell_row(cells, r1)
    bottom = r0 - 1 if last is None or last < r0 else last
    return _range_table(cells, r0, bottom, list(range(c0, c1 + 1)), use_headers, delay)


def _listing_table(book: _Book, sheet: _Sheet, ref: str, names: list, delay: bool) -> V.Table:
    """A table (ListObject): its own header row, whatever UseHeaders says (P4)."""
    area = _area(ref)
    if area is None:
        raise _gap(GAP_NOT_XLSX)
    cells, _, _ = _grid_of(book, sheet)
    r0, c0, r1, c1 = area
    cols = list(range(c0, c1 + 1))
    if len(cols) * (r1 - r0 + 1) > MAX_CELLS:
        raise _too_many_cells()
    column_names = []
    for i, c in enumerate(cols):
        value = _pos_of(cells, r0, c)
        if isinstance(value, (V.Null, V.Thunk)):  # no header cell: the table's own column name (guess), else position
            column_names.append(names[i] if i < len(names) else f"Column{i + 1}")
        else:
            column_names.append(_header_name(value, i + 1))
    column_names = _dedupe(column_names)
    # FIX20 (CORP11, measured in Power BI 2026-12-09): body rows after the last row that has a <row> element with at
    # least one <c> (any column; formatted-empty cells count) are dropped; rows before it stay, blank where no cell
    # exists. The cells dict holds only rows with a <c>, so a <row> element with no <c> counts as absent (safest choice).
    last = _last_cell_row(cells, r1)
    bottom = r0 if last is None or last < r0 else last
    body = [tuple(_pos_of(cells, r, c) for c in cols) for r in range(r0 + 1, bottom + 1)]
    kinds = ["any"] * len(cols) if delay else [_kind_of_column(body, i) for i in range(len(cols))]
    return V.Table(tuple(zip(column_names, kinds)), tuple(body))


# A defined-name formula that STARTS with a reference to a sheet: sheet (quoted or plain), the reference, and a tail
# (finding 6). A plain sheet name has no ':' or delimiters; a quoted one may hold anything but the closing quote.
_NAME_REFERENCE = re.compile(
    r"('(?:[^']|'')+'|[^'!\s:,()\[\]#]+)!"
    r"(\$?[A-Za-z]{1,3}\$?[0-9]+(?::\$?[A-Za-z]{1,3}\$?[0-9]+)?|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?[0-9]+:\$?[0-9]+)"
    r"(.*)", re.DOTALL)


def _name_formula(text: str) -> Optional[tuple]:
    """(sheet name, reference, tail) for a formula that starts with a reference to an existing-looking sheet name, or
    None (not listed). A tail is allowed only after an arithmetic or text operator (Plain!$A$1*2 is listed)."""
    m = _NAME_REFERENCE.fullmatch(text)
    if m is None:
        return None
    sheet, ref, tail = m.group(1), m.group(2), m.group(3)
    if sheet.startswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    if ":" in sheet:  # a 3-D reference, quoted or not: not listed (finding 6)
        return None
    if tail and (tail[0] not in "+-*/^&<>=" or any(c in tail for c in ",(:!")):
        return None
    return sheet, ref, tail


_CONSTANT = re.compile(r'[+-]?\d[\d.]*(?:[eE][+-]?\d+)?|"(?:[^"]|"")*"|TRUE|FALSE|\{.*\}', re.IGNORECASE | re.DOTALL)


def _named_reference_table(book: _Book, sheet: _Sheet, ref: str, use_headers: bool, delay: bool) -> V.Table:
    """A reference name's Data: a cell or area, or a whole row or column of the sheet (rows and columns of the sheet
    are its real range, guess)."""
    cells, row_nums, _ = _grid_of(book, sheet)
    cell_rows = {r for r, _ in cells}
    all_rows = row_nums | cell_rows
    if ref.count(":") == 1 and re.fullmatch(r"\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}", ref):
        a, b = ref.replace("$", "").split(":")
        c0, c1 = sorted((_col_index(a), _col_index(b)))
        r1 = max(all_rows) if all_rows else 0  # a whole column: row 1 to the last row of the sheet (guess)
        return _range_table(cells, 1, r1, list(range(c0, c1 + 1)), use_headers, delay)
    if ref.count(":") == 1 and re.fullmatch(r"\$?\d+:\$?\d+", ref):
        # a whole-row name: columns A to the last used column of the sheet; rows as an area (finding 1, measured)
        a, b = ref.replace("$", "").split(":")
        r0, r1 = sorted((int(a), int(b)))
        last_col = max((c for _, c in cells), default=0)
        last = _last_cell_row(cells, r1)
        bottom = r0 - 1 if last is None or last < r0 else last
        return _range_table(cells, r0, bottom, list(range(1, last_col + 1)), use_headers, delay)
    area = _area(ref.replace("$", ""))
    if area is None:
        raise V.MError("DataSource.Error", f"The Excel source contains an invalid cell Reference: {ref}.")
    return _ref_table(book, sheet, area, use_headers, delay)


def _sheet_by_name(book: _Book, name: str) -> Optional[_Sheet]:
    for sheet in book.sheets:
        if sheet.name == name:
            return sheet
    return None


def _defined_rows(book: _Book, use_headers: bool, delay: bool) -> list:
    """Defined names: constants and 3-D references are not listed; a reference is listed with its range as Data; any
    other formula is listed and its Data raises DataSource.Error (rule A3, P1)."""
    rows = []
    for name, local, hidden, formula in book.defined:
        text = formula  # not stripped: a name with leading or trailing spaces is not listed (finding 7)
        if _CONSTANT.fullmatch(text):
            continue
        parsed = _name_formula(text)
        if parsed is None:  # not listed: #REF!, unions, functions, names, unknown or wrong-case sheets, 3-D (finding 6)
            continue
        sheet_name, ref, tail = parsed
        sheet = _sheet_by_name(book, sheet_name)
        if sheet is None:
            continue
        if name == "_xlnm._FilterDatabase":
            hidden = True
        scope = name if local is None else f"{book.sheets[local].name}!{name}"
        if tail or sheet.is_chart:
            # a formula that is more than a reference: its Data is the DataSource error (measured n10d/n21), the
            # message shows the reference and the tail without the sheet name and $
            shown = (ref.split(":")[-1] + tail).replace("$", "")  # the tail starts at the second reference (finding 7)
            data = V.Thunk(lambda f=shown: _raise(V.MError(
                "DataSource.Error", f"The Excel source contains an invalid cell Reference: {f}.")))
        else:
            data = V.Thunk(lambda s=sheet, r=ref: _named_reference_table(book, s, r, use_headers, delay))
        rows.append((V.Text(name), data, V.Text(scope), V.Text("DefinedName"), V.Logical(hidden)))
    return rows


_REF_SHAPE = re.compile(r"\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?"
                        r"|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+")


def _is_reference(ref: str) -> bool:
    return _REF_SHAPE.fullmatch(ref.strip()) is not None


def _open_rows(book: _Book, use_headers: bool, infer: bool, delay: bool) -> list:
    rows = []
    for sheet in book.sheets:
        rows.append((V.Text(sheet.name),
                     V.Thunk(lambda s=sheet: _sheet_table(book, s, use_headers, infer, delay)),
                     V.Text(sheet.name), V.Text("Sheet"), V.Logical(sheet.hidden)))
    for sheet, tname, ref, names in book.table_objs:
        rows.append((V.Text(tname),
                     V.Thunk(lambda s=sheet, r=ref, n=names: _listing_table(book, s, r, n, delay)),
                     V.Text(tname), V.Text("Table"), V.Logical(sheet.hidden)))
    rows.extend(_defined_rows(book, use_headers, delay))
    # the Name column is deduplicated over all rows in order (finding 5); Item is not changed
    names = _dedupe([row[0].value for row in rows])
    return [(V.Text(name), row[1], row[2], row[3], row[4]) for name, row in zip(names, rows)]


def _option_value(options: V.Record, name: str) -> Optional[bool]:
    value = options.get(name)
    if value is None or isinstance(value, V.Null):
        return None
    return V.check_type(value, LOGICAL).value


def excel_workbook(workbook: V.MValue, use_headers: V.MValue = V.Null(), delay_types: V.MValue = V.Null()) -> V.MValue:
    """Excel.Workbook: the result table of the sheets, tables and defined names (brief XL2a)."""
    binary = V.check_type(workbook, BINARY)
    headers = infer = delay = False
    if isinstance(use_headers, V.Record):
        for name in use_headers.names():
            if name not in OPTIONS:
                raise V.MError("Expression.Error", f"The Excel.Workbook parameter '{name}' is invalid.",
                               detail=use_headers.get(name))
        if not isinstance(delay_types, V.Null):
            raise V.convert_error(use_headers, LOGICAL)
        headers = _option_value(use_headers, "UseHeaders") or False
        infer = _option_value(use_headers, "InferSheetDimensions") or False
        delay = _option_value(use_headers, "DelayTypes") or False
    elif not isinstance(use_headers, V.Null):
        headers = V.check_type(use_headers, LOGICAL).value
    if not isinstance(delay_types, V.Null):
        delay = V.check_type(delay_types, V.TypeValue("logical", nullable=True)).value
    book = _open(binary.value)
    return V.Table(RESULT_COLS, tuple(_open_rows(book, headers, infer, delay)))


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> V.MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


EXCEL_WORKBOOK_GLOBALS: dict = {
    "Excel.Workbook": _native((("workbook", False), ("useHeaders", True), ("delayTypes", True)), excel_workbook),
}
