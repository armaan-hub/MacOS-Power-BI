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

Guesses, all marked where they are used: the two-token date rule with the dddd exception (rule 15, P12); the serial
mapping of built-in date ids 27-36 and 50-58 (treated as yyyy-mm-dd); the bounding box of cells as the range when
InferSheetDimensions is true or no dimension is given; the Column name of a sheet column as its absolute position.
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
MAX_WORKBOOK_EXPANDED_BYTES = 80 * 1024 * 1024  # uncompressed bytes of all parts read from one file
MAX_WORKBOOK_PART_BYTES = 80 * 1024 * 1024  # one part
MAX_CELLS = 500_000  # cells of one sheet or table read (same value as file_import.MAX_CELLS)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_RELS_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

GAP_NOT_XLSX = "Excel.Workbook over a file that is not a .xlsx workbook"
GAP_DOCTYPE = "Excel.Workbook over an XML part with a DOCTYPE or entity declaration"
GAP_UNSAFE_PATH = "Excel.Workbook over a file with an unsafe part path"
GAP_SHARED_INDEX = "Excel.Workbook over a shared string index that is out of range"

LOGICAL = V.TypeValue("logical")
BINARY = V.TypeValue("binary")
OPTIONS = ("UseHeaders", "DelayTypes", "InferSheetDimensions")
RESULT_COLS = (("Name", "text"), ("Data", "table"), ("Item", "text"), ("Kind", "text"), ("Hidden", "logical"))
_KINDS = ("text", "number", "logical", "date", "datetime")
_NUMBER_TEXT = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_CELL_REF = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")
_DOCTYPE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)")
_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")

# built-in number format ids (ECMA-376 section 18.8.30); 27-36 and 50-58 are locale date formats (guess: yyyy-mm-dd)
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


def _too_many_cells() -> V.MError:
    return V.MError("Expression.Error", f"The Excel source exceeds the {MAX_CELLS:,}-cell limit.")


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
    """(is_date, has_time) of a number format code. Two or more date/time tokens outside quotes, escapes and brackets
    make a date format (rule 15, guess). A format with a dddd token is a date too (measured: "[$-F800]dddd"; guess)."""
    section = _first_section(code)
    runs: list = []  # [letter, length, end index]
    i, n = 0, len(section)
    while i < n:
        ch = section[i]
        if ch == '"':
            j = section.find('"', i + 1)
            i = n if j < 0 else j + 1
            continue
        if ch in "\\_*":
            i += 2
            continue
        if ch == "[":
            j = section.find("]", i + 1)
            i = n if j < 0 else j + 1
            continue
        if section[i:i + 5].upper() == "AM/PM":
            i += 5
            continue
        if section[i:i + 3].upper() == "A/P":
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
    is_date = len(runs) >= 2 or any(r[0] == "d" and r[1] >= 4 for r in runs)
    has_time = any(r[0] in "hs" for r in runs)
    return is_date, is_date and has_time


def _format_code_of(fid: int, custom: dict) -> str:
    if fid in custom:
        return custom[fid]
    if fid in _LOCALE_DATE_IDS:
        return "yyyy-mm-dd"
    return _BUILTIN_FORMATS.get(fid, "General")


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
    n = math.floor(x)
    frac = x - n
    ms = math.floor(frac * 86400000 + 0.5)
    if ms >= 86400000:
        n, ms = n + 1, ms - 86400000
    try:
        day = _excel_day(n, date1904)
    except (OverflowError, ValueError):
        return None
    if ms == 0 and not has_time:  # a fraction that rounds to no milliseconds is a whole day (measured, v01)
        return V.Date(day)
    try:
        return V.make_datetime(V.date_ticks(day) + ms * 10_000)
    except V.MError:
        return None


class _Sheet:
    __slots__ = ("name", "state", "is_chart", "root", "part", "tables", "_grid", "index")

    def __init__(self, name: str, state: str, is_chart: bool, root, part: str, index: int) -> None:
        self.name = name
        self.state = state
        self.is_chart = is_chart
        self.root = root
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
        try:
            with self.zf.open(part) as fh:
                data = fh.read(limit + 1)
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError, ValueError) as exc:
            raise V.generic_error(f"{GAP_NOT_XLSX} is not supported by this engine yet.") from exc
        if len(data) > limit:
            raise _too_big()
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
        except ET.ParseError as exc:
            raise _gap(GAP_NOT_XLSX) from exc

    def rels(self, owner: str) -> dict:
        """Relationship Id -> (Type, resolved part) for the relationships of part ``owner``."""
        folder, base = posixpath.split(owner)
        root = self.xml(posixpath.join(folder, "_rels", base + ".rels"))
        out = {}
        if root is None:
            return out
        for rel in root.iter(PKG_RELS_NS + "Relationship"):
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
        sheet_root = None if is_chart else book.xml(part)
        if not is_chart and sheet_root is None:
            raise _gap(GAP_NOT_XLSX)
        book.sheets.append(_Sheet(node.get("name", ""), node.get("state", "visible"), is_chart, sheet_root, part,
                                  index))
    for sheet in book.sheets:
        if sheet.is_chart:
            continue
        table_ids = [tp.get(RNS + "id") for tp in sheet.root.iter(NS + "tablePart")]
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
            local_index = int(local) if local is not None and local.isdigit() else None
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
                        custom[int(node.get("numFmtId", "0"))] = node.get("formatCode", "General")
                xfs = root.find(NS + "cellXfs")
                if xfs is not None:
                    for xf in xfs.findall(NS + "xf"):
                        code = _format_code_of(int(xf.get("numFmtId", "0")), custom)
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


def _inline_text(is_node: ET.Element) -> str:
    return _unescape("".join(t.text or "" for t in is_node.iter(NS + "t")))


def _grid_of(book: _Book, sheet: _Sheet) -> tuple:
    """(cells {(row, col): value or Thunk}, row numbers, dimension (r0, c0, r1, c1) or None) of a worksheet."""
    if sheet._grid is not None:
        return sheet._grid
    cells: dict = {}
    row_nums: set = set()
    dim = None
    if sheet.root is None:
        sheet._grid = (cells, row_nums, dim)
        return sheet._grid
    dnode = sheet.root.find(NS + "dimension")
    if dnode is not None and dnode.get("ref"):
        dim = _area(dnode.get("ref"))
    data = sheet.root.find(NS + "sheetData")
    count = 0
    if data is not None:
        previous_row = 0
        for row in data.findall(NS + "row"):
            r = int(row.get("r")) if (row.get("r") or "").isdigit() else previous_row + 1
            previous_row = r
            row_nums.add(r)
            previous_col = 0
            for c in row.findall(NS + "c"):
                pos = _cell_pos(c.get("r")) if c.get("r") else None
                if pos is None:
                    pos = (r, previous_col + 1)  # a cell without r: the next column (guess, not measured)
                previous_col = pos[1]
                count += 1
                if count > MAX_CELLS:
                    raise _too_many_cells()
                cells[pos] = _cell_value(book, c)
    B.items(len(cells))
    sheet._grid = (cells, row_nums, dim)
    return sheet._grid


def _cell_value(book: _Book, c: ET.Element) -> object:
    """The value of one cell: an M value, or a Thunk that raises the cell error (t="e")."""
    t = c.get("t", "")
    v_node = c.find(NS + "v")
    v = None if v_node is None else (v_node.text or "")
    if t == "inlineStr":
        is_node = c.find(NS + "is")
        return V.Null() if is_node is None else V.Text(_inline_text(is_node))
    if v is None:
        return V.Null()
    if t == "s":
        if not v.strip().isdigit() or int(v) >= len(book.shared):
            raise _gap(GAP_SHARED_INDEX)
        return V.Text(book.shared[int(v)])
    if t in ("str", "d"):
        return V.Text(_unescape(v))
    if t == "b":
        if v in ("1", "true"):
            return V.Logical(True)
        if v in ("0", "false"):
            return V.Logical(False)
        return V.Text(v)
    if t == "e":
        message = f"Invalid cell value '{v}'."
        return V.Thunk(lambda: _raise(V.MError("DataFormat.Error", message)))
    if v == "":
        return V.Text("")
    s = v.strip()
    if s == "NaN":
        return V.Number(float("nan"))
    if not _NUMBER_TEXT.fullmatch(s):
        return V.Text(v)
    is_text, is_date, has_time = (False, False, False)
    style = int(c.get("s", "0") or 0)
    if 0 <= style < len(book.xf_info):
        is_text, is_date, has_time = book.xf_info[style]
    if is_text and t != "n":  # a text format with no t gives text; an explicit t="n" keeps a number (measured)
        return V.Text(s)
    if t == "" and is_date:  # explicit t="n" keeps the plain number (rule 14, P11)
        dated = _serial_value(float(s), book.date1904, has_time)
        if dated is not None:
            return dated
    return V.number_from_literal(s)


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
    """Duplicate headers get the occurrence number: a, a, A, a -> a, a1, A, a2 (P rule G24, measured)."""
    used: set = set()
    counts: dict = {}
    out = []
    for name in names:
        if name not in used:
            used.add(name)
            out.append(name)
            continue
        k = counts.get(name, 0) + 1
        candidate = f"{name}{k}"
        while candidate in used:
            k += 1
            candidate = f"{name}{k}"
        counts[name] = k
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
        names = [_header_name(head[i], cols[i]) for i in range(len(cols))]  # an empty header: its sheet column (measured)
    else:
        body = rows
        names = [f"Column{i + 1}" for i in range(len(cols))]
    names = _dedupe(names)
    kinds = ["any"] * len(cols) if delay else [_kind_of_column(body, i) for i in range(len(cols))]
    return V.Table(tuple(zip(names, kinds)), tuple(tuple(r) for r in body))


def _range_table(cells: dict, r0: int, r1: int, cols: list, use_headers: bool, delay: bool) -> V.Table:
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


def _ref_table(book: _Book, sheet: _Sheet, ref: tuple, use_headers: bool, delay: bool) -> V.Table:
    cells, row_nums, _ = _grid_of(book, sheet)
    r0, c0, r1, c1 = ref
    return _range_table(cells, r0, r1, list(range(c0, c1 + 1)), use_headers, delay)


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
        if isinstance(value, (V.Null, V.Thunk)):  # no header cell: the table's own column name (guess)
            column_names.append(names[i] if i < len(names) else f"Column{c}")
        else:
            column_names.append(_header_name(value, c))
    column_names = _dedupe(column_names)
    body = [tuple(_pos_of(cells, r, c) for c in cols) for r in range(r0 + 1, r1 + 1)]
    kinds = ["any"] * len(cols) if delay else [_kind_of_column(body, i) for i in range(len(cols))]
    return V.Table(tuple(zip(column_names, kinds)), tuple(body))


def _split_sheet_name(text: str) -> Optional[tuple]:
    """(sheet name or None, reference text) for a defined-name formula, or None for a 3-D or non-reference formula."""
    if "!" not in text:
        return None, text
    head, _, ref = text.rpartition("!")
    if head.startswith("'") and head.endswith("'") and len(head) >= 2:
        sheet = head[1:-1].replace("''", "'")
    else:
        if ":" in head:
            return "3D"  # a 3-D reference: not listed (P1)
        sheet = head
    return sheet, ref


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
        a, b = ref.replace("$", "").split(":")
        r0, r1 = sorted((int(a), int(b)))
        cols = list(range(min(c for _, c in cells), max(c for _, c in cells) + 1)) if cells else []
        return _range_table(cells, r0, r1, cols, use_headers, delay)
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
        text = formula.strip()
        if _CONSTANT.fullmatch(text):
            continue
        split = _split_sheet_name(text)
        if split == "3D":
            continue
        sheet_name, ref = split
        if sheet_name is None and local is not None:
            sheet = book.sheets[local]
        elif sheet_name is not None:
            sheet = _sheet_by_name(book, sheet_name)
        else:
            sheet = None
        if name == "_xlnm._FilterDatabase":
            hidden = True
        scope = name if local is None else f"{book.sheets[local].name}!{name}"
        if sheet is None or sheet.is_chart or not _is_reference(ref):
            shown = ref.replace("$", "")  # the message shows the reference without the sheet name and $ (measured)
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
    return rows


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
