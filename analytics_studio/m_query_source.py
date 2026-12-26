"""A query whose whole table comes from its own M script (S1): Enter Data and ``#table`` heads, no file and no stored rows.

The script is a whole ``let ... in`` expression. It runs on the M engine with the root environment and the project parameters it reads (REF1a): no folder,
web or database function is provided, and a name the script reads that nothing binds is refused before the run. The one
file function is ``File.Contents`` in the exact shape ``Csv.Document(File.Contents("path"), [Delimiter=",", ...])``: the
app reads the file the user chose (``read_query_file``), the engine only receives those bytes (CSV1).
The table type the engine gives the result is the column types of the source (``ImportCandidate.column_types``); they
are never guessed from the values, so text stays text until a Changed Type step.

Exact or refused: a refusal raises ``TransformationError`` (with line and column when the parser gives them) and
nothing is stored. Engine gaps are counted before the run and after every cell is forced, as in ``m_script_step``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import math
import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from analytics_studio import file_import
from analytics_studio.file_import import MAX_CELLS, MAX_DATA_ROWS, MAX_SOURCE_BYTES, ImportCandidate
from analytics_studio.m_engine.live_source_names import is_gap_message
from analytics_studio.m_custom_column import unbound_identifiers, unbound_names
from analytics_studio.m_engine import ast as A
from analytics_studio.m_engine import budget as B
from analytics_studio.m_engine import clock as C  # CLK1: one clock sample per evaluation
from analytics_studio.m_engine import excel_workbook as XL
from analytics_studio.m_engine import files as F
from analytics_studio.m_engine import parquet_document as PQ
from analytics_studio.m_engine.folder_fns import folder_path_text
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import Env, evaluate, root_env
from analytics_studio.m_engine.lexer import MSyntaxError
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_script_step import (
    DurationDays,
    _gap_text,
    _with_position,
    duration_columns_of,
    input_rows,
    stored_table,
)
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.project import MAX_M_SCRIPT_LENGTH
from analytics_studio.transformations import TransformationError


READ_TOO_DEEP = "This query has too many brackets inside each other to be read. Simplify it."
READ_NUMBER_TOO_LONG = "This query contains a number that is too long to be read."
READ_FAILED = "This query could not be read. Check it for unusual syntax."
# Missing functions that a script query cannot call yet, with their own refusal text (Csv.Document is in the engine)
MISSING_FUNCTION_REFUSALS = {
    "File.Contents": "Reading files from a query is not supported yet (File.Contents). Use Get Data to import the file.",
    "Excel.Workbook": "Reading files from a query is not supported yet (Excel.Workbook). Use Get Data to import the file.",
    "Web.Contents": "Reading from the web inside a query is not supported yet. Use Get Data > Web.",
}


class FileChoiceNeeded(TransformationError):
    """A query reads a file or folder the user has not chosen yet. ``script_paths``: those script paths, in script order.
    ``folder`` is True when the first unchosen path is a folder (the user chooses a folder, not a file)."""

    def __init__(self, script_paths: list[str], folder: bool = False):
        self.script_paths = tuple(script_paths)
        self.folder = folder
        what = "folder" if folder else "file"
        super().__init__(f"This query reads {self.script_paths[0]}. Choose that {what} on this Mac.")


FILE_SHAPE_REFUSAL = (
    'Reading a file is only supported with Csv.Document(File.Contents("path"), [...]), Excel.Workbook(File.Contents("path"), ...), '
    'Parquet.Document(File.Contents("path")), Json.Document(File.Contents("path")), Folder.Files("path") or Folder.Contents("path").'
)
ROW_REFUSAL = f"The table exceeds the {MAX_DATA_ROWS:,}-row import limit."
CELL_REFUSAL = f"The table exceeds the {MAX_CELLS:,}-cell import limit."
QUERY_FILE_SUFFIXES = (".csv", ".txt", ".tsv")
QUERY_EXCEL_SUFFIXES = (".xlsx", ".xlsm")
EXCEL_BINARY_REFUSAL = ".xls and .xlsb cannot be read; save the workbook as .xlsx."
EXCEL_SHAPE_REFUSAL = 'Reading an Excel workbook is only supported as Excel.Workbook(File.Contents("path"), ...).'
EXCEL_CONTAINER_REFUSAL = "This file is not an .xlsx workbook."
CSV_IS_EXCEL_REFUSAL = "This file is an Excel workbook, not a CSV file. Read it with Excel.Workbook instead."
EXCEL_PATH_TEXT_NOTE = "The path must be written as text in the query, not as a parameter or a name."
KIND_CSV = "csv"
KIND_EXCEL = "excel"
KIND_FOLDER = "folder"  # FILE1 pass 2: Folder.Files / Folder.Contents of one chosen folder
FOLDER_FUNCTIONS = ("Folder.Files", "Folder.Contents")
FOLDER_SHAPE_REFUSAL = 'Reading a folder is only supported as Folder.Files("path") or Folder.Contents("path").'
FOLDER_ITEM_LIMIT_NOTE = "The folder is read as a table of its files."
KIND_PARQUET = "parquet"  # APP2: Parquet.Document(File.Contents("path") [, options]) of one chosen file
KIND_JSON = "json"  # APP2: Json.Document(File.Contents("path") [, 65001]) of one chosen file
PARQUET_SHAPE_REFUSAL = (
    'Reading a Parquet file is only supported as Parquet.Document(File.Contents("path")) or Parquet.Document(File.Contents("path"), [options]), '
    "where the options are MaxDepth, LegacyColumnNameEncoding or Compression."
)
JSON_SHAPE_REFUSAL = 'Reading a JSON file is only supported as Json.Document(File.Contents("path")) or Json.Document(File.Contents("path"), 65001).'
PARQUET_INVALID_REFUSAL = "This file is not a valid Parquet file."
PARQUET_OPTION_NAMES = ("MaxDepth", "LegacyColumnNameEncoding", "Compression")  # APP2: the measured option names
JSON_UTF8 = 65001
QUERY_PARQUET_SUFFIXES = (".parquet",)
QUERY_JSON_SUFFIXES = (".json",)
_ZIP_MAGIC = b"PK\x03\x04"
_FILE_NAMES = ("File.Contents", "Csv.Document", "Excel.Workbook", "Folder.Files", "Folder.Contents")
_DELIMITERS = (",", ";", "\t", "|", "~", "=")  # FIX17: "~" and "=" measured (c9_199, c9_209)
_ENCODINGS = (65001, 1252, 1200, 28591)  # FIX17: 28591 (Latin-1) measured (c9_131)
_WRAPPERS = ("Lines.FromBinary", "Text.FromBinary", "Binary.Buffer")  # FIX17: text/binary readers of one File.Contents
_RECORD_FIELDS = ("Delimiter", "Columns", "Encoding", "QuoteStyle", "CsvStyle")  # FILE1: the measured option shapes
_MAX_COLUMNS_READ = 512
_KIND_NAMES = {KIND_CSV: "CSV", KIND_EXCEL: "an Excel workbook", KIND_PARQUET: "Parquet", KIND_JSON: "JSON"}


@dataclass(frozen=True)
class FileRead:
    """One accepted ``Csv.Document``, ``Excel.Workbook``, ``Parquet.Document`` or ``Json.Document`` read of a File.Contents path.
    ``kind`` is "csv", "excel", "parquet" or "json". ``delimiter`` and ``columns`` are the CSV options the pre-checks use
    (None for the other kinds)."""

    script_path: str
    delimiter: str | None
    columns: int | None
    kind: str = KIND_CSV


def _refuse(message: str) -> Exception:
    return TransformationError(message)


def _is_name(node: object, name: str) -> bool:
    return isinstance(node, A.Identifier) and node.name == name and not node.quoted


def _walk(item: object):
    """Every AST node under ``item``, parents first and in source order (dataclass fields and tuples)."""
    if isinstance(item, (tuple, list)):
        for child in item:
            yield from _walk(child)
    elif dataclasses.is_dataclass(item) and not isinstance(item, type):
        yield item
        for field_ in dataclasses.fields(item):
            yield from _walk(getattr(item, field_.name))


def _literal_path(node: object, literals: dict[str, str] | None = None) -> str | None:
    """The literal path of a text literal, or of a name the script binds to one (FIX17); None for any other expression."""
    if isinstance(node, A.TextLiteral):
        return node.value or None
    if literals and isinstance(node, A.Identifier) and not node.inclusive and node.name in literals:
        return literals[node.name]
    return None


def _is_wrapper(node: object) -> bool:
    return isinstance(node, A.Invocation) and any(_is_name(node.target, name) for name in _WRAPPERS)


def _source_contents(node: object, names: tuple[str, ...] = _WRAPPERS) -> object:
    """The node a file read takes its File.Contents from: the node itself, or the File.Contents under a wrapper among
    ``names`` such as Binary.Buffer (FIX17)."""
    if isinstance(node, A.Invocation) and node.args and any(_is_name(node.target, name) for name in names):
        return node.args[0]
    return node


def _read_ids(call: A.Invocation) -> list[int]:
    """The identifiers a read consumes: its own function, the File.Contents under it and a wrapper between them (FIX17)."""
    ids = [id(call.target)]
    if call.args and isinstance(call.args[0], A.Invocation):
        ids.append(id(call.args[0].target))
        if _is_wrapper(call.args[0]) and call.args[0].args and isinstance(call.args[0].args[0], A.Invocation):
            ids.append(id(call.args[0].args[0].target))
    return ids


def _file_read(call: A.Invocation, literals: dict[str, str] | None = None) -> FileRead:
    """The read of a ``Csv.Document`` call, if it has exactly the accepted shape; otherwise a refusal. The options record is
    optional (FIX17: without it the engine reads with its defaults, a comma delimiter, measured in c9_004)."""
    if not 1 <= len(call.args) <= 2:
        raise _refuse(FILE_SHAPE_REFUSAL)
    contents = call.args[0]
    path = _contents_path(_source_contents(contents), literals)
    if path is None:
        raise _refuse(FILE_SHAPE_REFUSAL)
    fields: dict[str, A.Node] = {}
    if len(call.args) == 2:
        options = call.args[1]
        if not isinstance(options, A.RecordExpr):
            raise _refuse(FILE_SHAPE_REFUSAL)
        for field_ in options.fields:
            if field_.name in fields or field_.name not in _RECORD_FIELDS:
                raise _refuse(FILE_SHAPE_REFUSAL)
            fields[field_.name] = field_.value
    delimiter = fields.get("Delimiter")
    if len(call.args) == 2 and not (isinstance(delimiter, A.TextLiteral) and delimiter.value in _DELIMITERS):
        raise _refuse(FILE_SHAPE_REFUSAL)
    delimiter_value = delimiter.value if len(call.args) == 2 else ","
    columns = None
    if "Columns" in fields:
        count = fields["Columns"]
        if isinstance(count, A.ListExpr) and count.items and all(
                isinstance(item, A.TextLiteral) and item.value for item in count.items):
            columns = len(count.items)  # the names are read by the engine; the count bounds the pre-checks
        elif isinstance(count, A.NumberLiteral) and isinstance(count.value, int) and 1 <= count.value <= _MAX_COLUMNS_READ:
            columns = count.value
        else:
            raise _refuse(FILE_SHAPE_REFUSAL)
    if "Encoding" in fields:
        encoding = fields["Encoding"]
        if not (isinstance(encoding, A.NumberLiteral) and encoding.value in _ENCODINGS):
            raise _refuse(FILE_SHAPE_REFUSAL)
    if "QuoteStyle" in fields:
        quote = fields["QuoteStyle"]
        if not (isinstance(quote, A.Identifier) and not quote.quoted and quote.name in ("QuoteStyle.None", "QuoteStyle.Csv")):
            raise _refuse(FILE_SHAPE_REFUSAL)
    if "CsvStyle" in fields:
        style = fields["CsvStyle"]
        if not (isinstance(style, A.Identifier) and not style.quoted
                and style.name in ("CsvStyle.QuoteAlways", "CsvStyle.QuoteAfterDelimiter")):
            raise _refuse(FILE_SHAPE_REFUSAL)
    return FileRead(path, delimiter_value, columns, KIND_CSV)


def _excel_read(call: A.Invocation, literals: dict[str, str] | None = None) -> FileRead:
    """The read of an ``Excel.Workbook`` call: its first argument is exactly ``File.Contents("path")`` with a literal
    path; the 0-2 other arguments are any expressions (the engine checks them and refuses with its own text)."""
    if not 1 <= len(call.args) <= 3:
        raise _refuse(EXCEL_SHAPE_REFUSAL)
    contents = call.args[0]
    path = _contents_path(contents, literals)
    if path is None:
        if isinstance(contents, A.Invocation) and _is_name(contents.target, "File.Contents"):
            raise _refuse(f"{EXCEL_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}")  # a parameter, a name or a concatenation
        raise _refuse(EXCEL_SHAPE_REFUSAL)
    return FileRead(path, None, None, KIND_EXCEL)


def _is_contents_call(node: object) -> bool:
    return isinstance(node, A.Invocation) and _is_name(node.target, "File.Contents")


def _contents_path(node: object, literals: dict[str, str] | None = None) -> str | None:
    """The literal path of ``File.Contents("path")`` (or of a name bound to a literal, FIX17), or None for any other expression."""
    if isinstance(node, A.Invocation) and _is_name(node.target, "File.Contents") and len(node.args) == 1:
        return _literal_path(node.args[0], literals)
    return None


def _parquet_read(call: A.Invocation, literals: dict[str, str] | None = None) -> FileRead:
    """``Parquet.Document(File.Contents("path"))`` or with a record of the measured option names. The option values are
    the engine's to accept or refuse; the names are checked here."""
    if not 1 <= len(call.args) <= 2:
        raise _refuse(PARQUET_SHAPE_REFUSAL)
    path = _contents_path(call.args[0], literals)
    if path is None:  # a parameter, a name or a concatenation as the path
        raise _refuse(f"{PARQUET_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}")
    if len(call.args) == 2:
        options = call.args[1]
        if not isinstance(options, A.RecordExpr):
            raise _refuse(PARQUET_SHAPE_REFUSAL)
        names = [field_.name for field_ in options.fields]
        if len(set(names)) != len(names) or any(name not in PARQUET_OPTION_NAMES for name in names):
            raise _refuse(PARQUET_SHAPE_REFUSAL)
    return FileRead(path, None, None, KIND_PARQUET)


def _json_read(call: A.Invocation, literals: dict[str, str] | None = None) -> FileRead:
    """``Json.Document(File.Contents("path"))``, or with the measured UTF-8 code page 65001 as the second argument."""
    if not 1 <= len(call.args) <= 2:
        raise _refuse(JSON_SHAPE_REFUSAL)
    path = _contents_path(_source_contents(call.args[0], ("Text.FromBinary",)), literals)
    if path is None:  # a parameter, a name or a concatenation as the path
        raise _refuse(f"{JSON_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}")
    if len(call.args) == 2 and not (isinstance(call.args[1], A.NumberLiteral) and call.args[1].value == JSON_UTF8):
        raise _refuse(JSON_SHAPE_REFUSAL)
    return FileRead(path, None, None, KIND_JSON)


def _folder_read(call: A.Invocation, literals: dict[str, str] | None = None) -> FileRead:
    """The read of ``Folder.Files("path")`` or ``Folder.Contents("path")``: one literal path; an options record is the
    engine's to refuse or accept (it accepts an empty record)."""
    path = _literal_path(call.args[0], literals) if 1 <= len(call.args) <= 2 else None
    if path is None:
        raise _refuse(FOLDER_SHAPE_REFUSAL)
    return FileRead(path, None, None, KIND_FOLDER)


def _is_folder_call(item: object) -> bool:
    return isinstance(item, A.Invocation) and any(_is_name(item.target, name) for name in FOLDER_FUNCTIONS)


def scan_file_reads(node: A.Node) -> list[FileRead]:
    """The file reads of a script, in source order. A script that uses File.Contents may read only the accepted shapes:
    Csv.Document, Excel.Workbook, Parquet.Document and Json.Document of File.Contents("path"), and Folder.Files or
    Folder.Contents of a path. Any other use of
    File.Contents, Csv.Document or Excel.Workbook, and any name bound to one of them, is refused. A script that uses
    Web.Contents keeps its own refusal (no file is read)."""
    try:
        nodes = list(_walk(node))
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    names = {item.name for item in nodes if isinstance(item, A.Identifier)}
    if "Web.Contents" in names or not names & {"File.Contents", "Excel.Workbook", *FOLDER_FUNCTIONS}:
        return []
    has_folder = any(_is_folder_call(item) for item in nodes)
    # FIX17: a wrapper that is the first argument of another reader is not a text read, except Text.FromBinary in Json.Document
    not_text_reads: set[int] = set()
    for item in nodes:
        if isinstance(item, A.Invocation) and item.args and _is_wrapper(item.args[0]):
            if any(_is_name(item.target, name) for name in ("Parquet.Document", "Excel.Workbook", *FOLDER_FUNCTIONS)) or (
                    _is_name(item.target, "Json.Document") and not _is_name(item.args[0].target, "Text.FromBinary")):
                not_text_reads.add(id(item.args[0]))
    # FIX17: a name bound once, in the top-level let, to a text literal is a literal path (a parameter or a second binding is not)
    literals: dict[str, str] = {}
    if isinstance(node, A.LetExpr):
        # Every binder of the script counts: let bindings, function parameters, record field names ([P = ...]) and
        # type field names. A name is a literal path only when it is bound by exactly one let binding and by no other
        # binder. Field reads (x[P], [P]) are not binders and do not count.
        bound_count: dict[str, int] = {}
        other_binders: set[str] = set()
        for item in nodes:
            if isinstance(item, A.LetBinding):
                bound_count[item.name] = bound_count.get(item.name, 0) + 1
            elif isinstance(item, (A.Param, A.RecordField, A.TypeField)):
                other_binders.add(item.name)
        for binding in node.bindings:
            path = _literal_path(binding.value)
            if path and bound_count.get(binding.name) == 1 and binding.name not in other_binders:
                literals[binding.name] = path
    reads: list[FileRead] = []
    accepted: set[int] = set()
    for item in nodes:
        if _is_folder_call(item):
            reads.append(_folder_read(item, literals))
            accepted.add(id(item.target))
        elif isinstance(item, A.Invocation) and _is_name(item.target, "Csv.Document"):
            first = item.args[0] if item.args else None
            if has_folder and not (isinstance(first, A.Invocation) and _is_name(first.target, "File.Contents")):
                continue  # FILE1 combine-files: Csv.Document over the Content column of the folder rows
            reads.append(_file_read(item, literals))
            accepted.update(_read_ids(item))
        elif isinstance(item, A.Invocation) and _is_name(item.target, "Excel.Workbook"):
            reads.append(_excel_read(item, literals))
            accepted.update(_read_ids(item))
        elif isinstance(item, A.Invocation) and _is_name(item.target, "Parquet.Document") and _is_contents_call(
                item.args[0] if item.args else None):
            reads.append(_parquet_read(item, literals))
            accepted.update(_read_ids(item))
        elif isinstance(item, A.Invocation) and _is_name(item.target, "Json.Document") and _is_contents_call(
                _source_contents(item.args[0], ("Text.FromBinary",)) if item.args else None):
            reads.append(_json_read(item, literals))
            accepted.update(_read_ids(item))
        elif _is_wrapper(item) and id(item) not in not_text_reads and id(item.target) not in accepted and _contents_path(
                _source_contents(item), literals) is not None:
            # FIX17: Lines.FromBinary, Text.FromBinary or Binary.Buffer of File.Contents("path") is read as a text file
            reads.append(FileRead(_contents_path(item.args[0], literals), None, None, KIND_CSV))
            accepted.update(_read_ids(item))
    for item in nodes:
        if isinstance(item, A.Identifier) and item.name in _FILE_NAMES and id(item) not in accepted:
            if has_folder and item.name == "Csv.Document":
                continue  # the combine-files shape (see above)
            raise _refuse(FILE_SHAPE_REFUSAL if item.name != "Excel.Workbook" else EXCEL_SHAPE_REFUSAL)
        if isinstance(item, (A.LetBinding, A.Param, A.RecordField)) and item.name in _FILE_NAMES:
            raise _refuse(FILE_SHAPE_REFUSAL)
    folder_keys = {read.script_path.replace("/", "\\").rstrip("\\").lower() for read in reads if read.kind == KIND_FOLDER}
    file_keys = {read.script_path.replace("/", "\\").rstrip("\\").lower() for read in reads if read.kind != KIND_FOLDER}
    if folder_keys & file_keys:
        raise _refuse("This path is used as a folder and as a file.")
    kinds: dict[str, tuple[str, str]] = {}  # the same key as the folder/file check: slashes and case do not matter
    for read in reads:
        if read.kind == KIND_FOLDER:
            continue
        key = read.script_path.replace("/", "\\").rstrip("\\").lower()
        first = kinds.setdefault(key, (read.kind, read.script_path))[0]
        if first != read.kind:
            if {first, read.kind} == {KIND_CSV, KIND_EXCEL}:
                raise _refuse("The same file is read as CSV and as an Excel workbook. Read it one way.")
            raise _refuse(f"The same file is read as {_KIND_NAMES[first]} and as {_KIND_NAMES[read.kind]}. Read it one way.")
    return reads


def script_file_paths(script: str) -> tuple[str, ...]:
    """The script paths a query script reads, in order and each once (empty for a script that reads no file).
    It parses only: which names the script reads is decided by ``evaluate_m_query``, which binds the parameters."""
    return tuple(script_file_reads(script))


def script_file_reads(script: str) -> dict[str, str]:
    """The script paths a query script reads, each with its read kind (csv, excel, parquet, json or folder), in script
    order. It parses once; callers pass the kind to ``read_query_file`` so they never guess it."""
    try:
        node = _parse_let(script)
    except TransformationError:
        raise
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    except ValueError as exc:  # Python's limit on the digits of an integer
        raise _refuse(READ_NUMBER_TOO_LONG) from exc
    except Exception as exc:  # noqa: BLE001 - a reader failure is a refusal, never an escape
        raise _refuse(READ_FAILED) from exc
    result: dict[str, str] = {}
    for read in scan_file_reads(node):
        result.setdefault(read.script_path, read.kind)
    return result


def _check_file_bytes(read: FileRead, data: bytes) -> None:
    """The container check and, for a CSV read, the row and cell limits, checked on the bytes before any row is read.
    A CSV engine never gets a zip (xlsx) file and the Excel engine never gets a non-zip file. A folder read carries the
    chosen folder, and its files are checked as the engine reads them (_ChosenFoldersProvider)."""
    if read.kind == KIND_FOLDER:
        return
    if read.kind == KIND_PARQUET:
        _parquet_limits(data)  # APP2: the row and cell limits are checked on the footer, before any row is converted
        return
    if read.kind == KIND_JSON:  # FIX25: a JSON file is read whatever its byte-order mark (Json.Document decides)
        return
    is_zip = data.startswith(_ZIP_MAGIC)
    if read.kind == KIND_EXCEL:
        if not is_zip:
            raise _refuse(EXCEL_CONTAINER_REFUSAL)
        return  # the row and cell limits come from the engine (MAX_CELLS), checked while it reads the workbook
    if is_zip:
        raise _refuse(CSV_IS_EXCEL_REFUSAL)
    breaks = data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")
    if breaks > MAX_DATA_ROWS + 1:
        raise _refuse(ROW_REFUSAL)
    if read.delimiter is not None and data.count(read.delimiter.encode("ascii")) > MAX_CELLS + 1_000:  # FIX17: text reads have none
        raise _refuse(CELL_REFUSAL)
    if read.columns is not None and breaks * read.columns > MAX_CELLS + read.columns:
        raise _refuse(CELL_REFUSAL)


def _parquet_limits(data: bytes) -> None:
    """The row and cell pre-checks of a Parquet file, from its footer (no rows are read). Bytes that are not a readable
    file are left to the engine, which gives the file's own error; without pyarrow the engine gives its gap."""
    try:
        import io

        import pyarrow.parquet as pq

        footer = pq.ParquetFile(io.BytesIO(data))
        rows, columns = footer.metadata.num_rows, len(footer.schema_arrow)
    except Exception:  # noqa: BLE001 - any failure here is the engine's to report
        return
    if rows > MAX_DATA_ROWS:
        raise _refuse(ROW_REFUSAL)
    if rows * columns > MAX_CELLS:
        raise _refuse(CELL_REFUSAL)


def read_query_file(path: str, kind: str = KIND_CSV) -> bytes:
    """The bytes of a file the user chose for a query. Only a regular file (after symbolic links are resolved) with the
    suffix of its kind (.csv, .txt or .tsv for "csv"; .xlsx or .xlsm for "excel"; .parquet for "parquet"; .json for
    "json") of at most its size limit (MAX_SOURCE_BYTES, or the Parquet engine limit) is read;
    nothing else is opened. For kind "folder" nothing is read: the resolved folder path (text) is returned."""
    if kind == KIND_FOLDER:
        # no suffix limit for a folder (same trust model as the saved file paths)
        try:
            resolved = Path(path).resolve(strict=True)
        except (OSError, ValueError, RuntimeError) as exc:
            raise _refuse(f"The folder for this query is missing: {path}.") from exc
        if not resolved.is_dir():
            raise _refuse("A query can only read a folder for Folder.Files or Folder.Contents.")
        return str(resolved).encode("utf-8")
    if kind not in (KIND_CSV, KIND_EXCEL, KIND_PARQUET, KIND_JSON):
        raise _refuse("A query can only read a CSV, Excel, Parquet or JSON file.")
    try:
        resolved = Path(path).resolve(strict=True)
    except FileNotFoundError as exc:
        raise _refuse(f"The file for this query is missing: {path}.") from exc
    except (OSError, ValueError, RuntimeError) as exc:  # a NUL byte or ~user path, or an unreadable folder
        raise _refuse(f"The file for this query cannot be opened: {path}.") from exc
    suffix = resolved.suffix.lower()
    if kind == KIND_EXCEL:
        if suffix in (".xls", ".xlsb"):
            raise _refuse(EXCEL_BINARY_REFUSAL)
        if suffix not in QUERY_EXCEL_SUFFIXES:
            raise _refuse("A query can only read an .xlsx or .xlsm workbook.")
    elif kind == KIND_PARQUET:
        if suffix not in QUERY_PARQUET_SUFFIXES:
            raise _refuse("A query can only read a .parquet file.")
    elif kind == KIND_JSON:
        if suffix not in QUERY_JSON_SUFFIXES:
            raise _refuse("A query can only read a .json file.")
    elif suffix not in QUERY_FILE_SUFFIXES:
        raise _refuse("A query can only read a .csv, .txt or .tsv file.")
    # APP2: the Parquet engine's byte limit (parquet_document.MAX_BYTES) for a Parquet file, the CSV/Excel/JSON limit otherwise;
    # the size is checked on the file before any byte is read into memory
    limit = PQ.MAX_BYTES if kind == KIND_PARQUET else MAX_SOURCE_BYTES
    try:
        if not stat.S_ISREG(resolved.stat().st_mode):
            raise _refuse("A query can only read a regular file.")
        size = resolved.stat().st_size
        if size > limit:
            raise _refuse(f"The file is larger than the {limit // (1024 * 1024)} MiB import limit.")
        with open(resolved, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError as exc:  # PermissionError and the like name the file, never escape
        raise _refuse(f"The file for this query could not be read: {path} ({exc.strerror or exc}).") from exc
    if len(data) > limit:
        raise _refuse(f"The file is larger than the {limit // (1024 * 1024)} MiB import limit.")
    return data


class _ChosenFoldersProvider(F.FileProvider):
    """The file provider of a query's folder reads (FILE1 pass 2, hardened in pass 3): each script folder path maps to
    the folder the user chose for it. The longest matching script folder wins when two overlap. A path outside the
    chosen folders, or a link that leads out of them, is refused and nothing outside is opened. A symbolic link, a fifo
    or a device inside a chosen folder is listed as an ordinary entry; reading its content is refused. The bytes of a
    file's content are counted against MAX_SOURCE_BYTES once, on the first delivery of that file (sniffing reads only
    the first 256 bytes and is not counted)."""

    def __init__(self, pairs: list[tuple[str, str]]):
        keyed = [(folder_path_text(script).rstrip("\\").lower(), Path(real)) for script, real in pairs]
        self._pairs = sorted(keyed, key=lambda pair: len(pair[0]), reverse=True)  # longest key first
        self._total = 0
        self._delivered: set[str] = set()

    def _local(self, path: str) -> Path | None:
        text = path.replace("/", "\\").rstrip("\\")
        for key, real in self._pairs:
            if text.lower() == key:
                return real
            if text.lower().startswith(key + "\\"):
                rest = text[len(key) + 1:]
                target = real.joinpath(*[part for part in rest.split("\\") if part])
                try:
                    target.resolve().relative_to(real.resolve())
                except (ValueError, OSError):
                    return None
                return target
        return None

    def kind(self, path: str):
        target = self._local(path)
        if target is None:
            return None
        if target.is_dir():
            return "dir"
        return "file" if target.is_file() else None

    def read_head(self, path: str, count: int) -> bytes:
        target = self._local(path)
        if target is None or not target.is_file():
            raise V.MError("DataSource.NotFound", f"File or Folder: Could not find file '{path}'.")
        with open(target, "rb") as handle:
            return handle.read(count)

    def read_file(self, path: str) -> bytes:
        target = self._local(path)
        if target is None or not target.is_file():
            raise V.MError("DataSource.NotFound", f"File or Folder: Could not find file '{path}'.")
        key = str(target)
        if key not in self._delivered:  # counted once per file, on its first delivery to the script
            size = target.stat().st_size
            if self._total + size > MAX_SOURCE_BYTES:
                raise V.MError("DataSource.Error", f"The file is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.")
            self._total += size
            self._delivered.add(key)
        with open(target, "rb") as handle:
            return handle.read()

    def list_dir(self, path: str) -> list:
        target = self._local(path)
        if target is None or not target.is_dir():
            raise V.MError("DataSource.NotFound", f"File or Folder: We couldn't find the folder '{path}\\*'.")
        out = []
        for entry in os.scandir(target):
            st = entry.stat(follow_symlinks=False)  # a link is listed as itself; it is not followed here
            # guess (unmeasured on the Mac share): a dot-named file is Hidden, so it is not Normal
            hidden = entry.name.startswith(".") or bool(getattr(st, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0x8000))
            birth = getattr(st, "st_birthtime", None)
            if birth is None:  # no birth time on this system: the earliest of the modification and change times
                birth = min(st.st_mtime, st.st_ctime)
            out.append(dict(name=entry.name, is_dir=entry.is_dir(follow_symlinks=False), size=st.st_size, hidden=hidden,
                            readonly=not (st.st_mode & 0o200), mtime=_local_ticks(st.st_mtime),
                            btime=_local_ticks(birth), atime=_local_ticks(st.st_atime)))
        return out


def _local_ticks(timestamp: float) -> int:
    """A file time as a naive LOCAL datetime (ticks since 0001): the machine's zone at that instant (FILE1 measured:
    the dates are local naive times; the zone comes from the engine clock)."""
    utc = int(timestamp * 10_000_000) + 621_355_968_000_000_000
    return utc + C.local_offset_minutes(utc) * 600_000_000


def _folder_text(value: object) -> str:
    """The chosen folder of a folder read: the path text, as read_query_file returns it (bytes of the UTF-8 path)."""
    return value.decode("utf-8") if isinstance(value, (bytes, bytearray)) else str(value)


def _file_function(files: dict[str, bytes]) -> V.Function:
    """``File.Contents`` for the engine: it returns bytes the app already read, and opens nothing itself."""

    def contents(bound: list) -> V.MValue:
        path = V.force(bound[0]).value
        if path not in files:
            raise V.generic_error("The file for this query was not chosen.")
        return V.Binary(files[path], solid=True)  # the bytes of a whole file: Csv.Document reads any byte-order mark

    return V.Function((V.ParamSpec("path"),), contents)


def _gap_refusal() -> str:
    """The refusal for the last engine gap; a missing file or web function gets its own wording."""
    return _friendly(_gap_text())


def _friendly(message: str) -> str:
    """The app wording for an engine gap or error text; any other text is returned unchanged."""
    for name, text in MISSING_FUNCTION_REFUSALS.items():
        if message == f"The function {name} is not supported by this engine yet.":
            return text
    if XL.GAP_NOT_XLSX in message:  # a truncated zip, a non-OOXML zip or PK followed by garbage (XL2c fix 4)
        return EXCEL_CONTAINER_REFUSAL
    return message


def _missing_sheet_text(node: A.LetExpr, files: dict[str, bytes]) -> str | None:
    """The refusal for a sheet navigation that found no sheet (XL2c fix 6), or None when it does not apply. It applies
    only when the script reads exactly one workbook and names sheets with [Item=..., Kind="Sheet"] records."""
    excel = [read for read in scan_file_reads(node) if read.kind == KIND_EXCEL]
    if len(excel) != 1 or excel[0].script_path not in files:
        return None
    wanted: list[str] = []
    for item in _walk(node):
        if isinstance(item, A.RecordExpr):
            fields = {field_.name: field_.value for field_ in item.fields}
            if isinstance(fields.get("Item"), A.TextLiteral) and isinstance(fields.get("Kind"), A.TextLiteral) \
                    and fields["Kind"].value == "Sheet":
                wanted.append(fields["Item"].value)
    try:
        book = XL._open(files[excel[0].script_path])
    except Exception:  # noqa: BLE001 - an unreadable workbook keeps the evaluation's own refusal
        return None
    names = [sheet.name for sheet in book.sheets if not sheet.is_chart]
    for name in wanted:
        if name not in names:
            return f"The workbook has no sheet named {name}. It has: {', '.join(names)}."
    return None


def _parse_let(script: str) -> A.LetExpr:
    """The parsed let expression. A syntax error carries its line and column; a non-let script is refused."""
    try:
        node = parse(script)
    except MSyntaxError as exc:
        error = _refuse(f"The M script has a syntax error: {exc.message}")
        error.line, error.column = exc.line, exc.column  # the editor shows the position
        raise error from exc
    if not isinstance(node, A.LetExpr) or not node.bindings:
        raise _refuse("The M script must be a let expression.")
    return node


def _evaluate_table(
    node: A.LetExpr, script: str, files: dict[str, bytes] | None = None,
    parameters: dict[str, V.MValue] | None = None, queries: dict[str, V.Thunk] | None = None,
) -> V.Table:
    """The engine's table for the script. Any engine gap, error or non-table result refuses the query. ``files``
    (script path to bytes) binds File.Contents; without it the script runs with the root environment only.
    ``queries`` (name to lazy V.Thunk) and ``parameters`` (name to engine value) sit between the root environment
    and the script's own let bindings."""
    gaps_before = V.engine_gap_count()
    scope = root_env()
    if queries:
        scope = Env(dict(queries), scope)
    if parameters:
        scope = Env(dict(parameters), scope)
    if files is not None:
        scope = Env({"File.Contents": _file_function(files)}, scope)
    try:
        value = evaluate(node, scope)
    except TransformationError:
        raise
    except V.MError as err:
        message = err.message or ""
        if "Parquet.Document: class parquet::ParquetInvalidOrCorruptedFileException" in message or "Parquet file size is" in message:
            raise _refuse(PARQUET_INVALID_REFUSAL) from err  # APP2: the engine's own text is kept on the engine path only
        if V.engine_gap_count() != gaps_before or is_gap_message(message):
            raise _refuse(_gap_refusal() if V.engine_gap_count() != gaps_before else _friendly(message) or _gap_refusal())
        if "-cell limit." in message:  # the engine's Excel.Workbook cell limit: the import-limit wording
            raise _refuse(f"The table exceeds the {XL.MAX_CELLS:,}-cell import limit.") from err
        if "-byte limit." in message:  # the engine's Excel.Workbook byte limit: the file-size wording
            raise _refuse(f"The file is larger than the {XL.MAX_WORKBOOK_EXPANDED_BYTES // (1024 * 1024)} MiB import limit.") from err
        if "didn't match any rows" in message and files is not None and node is not None:
            missing = _missing_sheet_text(node, files)
            if missing is not None:
                raise _refuse(missing) from err
        raise _refuse(f"The M script failed: {err.message or err.reason}") from err
    except RecursionError as exc:
        raise _refuse("The M script is nested too deeply for this engine.") from exc
    except Exception as exc:  # noqa: BLE001 - an engine bug is a refusal, never a stored value
        raise _refuse("Internal evaluation error.") from exc
    if V.engine_gap_count() != gaps_before:
        raise _refuse(_gap_refusal())
    if not isinstance(value, V.Table):
        raise _refuse("The M script must return a table.")
    return value


def _reads_underscore(node: Any) -> bool:
    """True when the script reads ``_`` where nothing binds it. An each, a lambda parameter, a let name or a record field
    named ``_`` binds it. The unbound-name helpers always skip ``_``, so a parameter named ``_`` needs this check (REF1a)."""
    stack: list[tuple[Any, bool]] = [(node, False)]
    while stack:
        item, bound = stack.pop()
        if isinstance(item, A.Identifier):
            if item.name == "_" and not bound:
                return True
        elif isinstance(item, A.EachExpr):
            stack.append((item.body, True))
        elif isinstance(item, A.LetExpr):
            inner = bound or any(binding.name == "_" for binding in item.bindings)
            stack.extend((child, inner) for child in (*(binding.value for binding in item.bindings), item.body))
        elif isinstance(item, A.FunctionLiteral):
            inner = bound or any(param.name == "_" for param in item.params)
            stack.extend((child, inner) for child in (item.params, item.return_type, item.body))
        elif isinstance(item, A.RecordExpr):
            inner = bound or any(field.name == "_" for field in item.fields)
            stack.extend((field.value, inner) for field in item.fields)
        elif isinstance(item, (list, tuple)):
            stack.extend((child, bound) for child in item)
        elif dataclasses.is_dataclass(item) and not isinstance(item, type):
            stack.extend((getattr(item, field.name), bound) for field in dataclasses.fields(item))
    return False


def _checked_let(script: str, parameter_names: tuple[str, ...] = ()) -> A.LetExpr:
    """The parsed let expression, with every name bound by the script or by a parameter. Any failure of the reader is a
    refusal, never an escape."""
    try:
        node = _parse_let(script)
        if "_" in parameter_names and _reads_underscore(node):
            # REF1a fix 2: ``_`` is never a name the reader reports, so without this check it would read as the parameter
            # nowhere: try _ otherwise 0 would give 0 silently. Without a parameter named _ nothing changes.
            raise _refuse(
                "The M script reads _ outside an each, and a parameter is named _. "
                "Rename the parameter or the use of _."
            )
        unbound = unbound_names(node, parameter_names)
        if unbound:
            # the offset is that of the first unbound occurrence, so the editor can show where the name is read
            offsets = [
                identifier.at for identifier in unbound_identifiers(node, parameter_names)
                if identifier.name == unbound[0] and identifier.at >= 0
            ]
            error = _refuse(
                f"The M script refers to {unbound[0]}. A query written as a script cannot read other queries or "
                "parameters yet."
            )
            raise _with_position(error, script, min(offsets, default=-1))
    except TransformationError:
        raise
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    except ValueError as exc:  # Python's limit on the digits of an integer
        raise _refuse(READ_NUMBER_TOO_LONG) from exc
    except Exception as exc:  # noqa: BLE001 - a reader failure is a refusal, never an escape
        raise _refuse(READ_FAILED) from exc
    return node


PARAMETER_EXACT_LIMIT = 2 ** 53  # the largest whole number a double holds exactly


def parameter_engine_value(record: dict) -> V.MValue:
    """The engine value of one validated parameter record (REF1a). A number is the value the same literal gives in a
    script; a value that would differ (not finite, not exact in a double, or a whole number beyond 2**53) is refused.
    A DateTime with a time zone is refused: the engine's zoned value is not bound yet."""
    name, kind, text = record["name"], record["type"], record["current_value"]
    if kind == "text":
        if not text:
            raise _refuse(f"The parameter {name} is empty text. A query cannot read it yet.")
        return V.Text(text)
    if kind == "boolean":
        return V.Logical(text == "true")
    if kind == "date":
        return V.Date(date.fromisoformat(text))
    if kind == "datetime":
        value = datetime.fromisoformat(text)
        if value.tzinfo is not None:
            raise _refuse(f"The parameter {name} is a DateTime with a time zone. A query cannot read it yet.")
        ticks = (value - datetime(1, 1, 1)) // timedelta(microseconds=1) * 10
        return V.make_datetime(ticks)
    number = Decimal(text)  # normalized by normalize_query_parameter: finite text in the form str(Decimal)
    if not number.is_finite():
        raise _refuse(f"The parameter {name} is not a finite number. A query cannot read it.")
    if kind == "whole_number" and abs(number) > PARAMETER_EXACT_LIMIT:
        raise _refuse(f"The parameter {name} is a whole number beyond 9,007,199,254,740,992. A query cannot read it.")
    as_float = float(number)
    if not math.isfinite(as_float) or Decimal(repr(as_float)) != number:
        raise _refuse(f"The parameter {name} is not an exact number that a query can read.")
    return V.number_from_literal(text)


def _check_unmeasured_reads(node: A.LetExpr, reader_label: str) -> None:
    """Refuse #shared and Value.Metadata when a script reads a parameter or another query (both unmeasured)."""
    try:
        items = list(_walk(node))
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    if any(isinstance(item, A.Identifier) and item.name == "#shared" for item in items):
        raise _refuse(f"A query that reads {reader_label} cannot use #shared yet.")
    if any(isinstance(item, A.Identifier) and item.name == "Value.Metadata" for item in items):
        raise _refuse(f"A query that reads {reader_label} cannot use Value.Metadata yet.")


@functools.lru_cache(maxsize=512)
def _script_unbound_names(script: str) -> tuple[str, ...]:
    """Cached unbound identifiers of a string script; returns () when unreadable."""
    try:
        return unbound_names(parse(script), ())
    except Exception:  # noqa: BLE001 - an unreadable script is not a query reader here; its own refusal stands
        return ()


@functools.lru_cache(maxsize=512)
def _cached_query_reads(script: str, names: frozenset[str]) -> tuple[str, ...]:
    """Cached query reads for (script, frozenset(names))."""
    return tuple(sorted(name for name in _script_unbound_names(script) if name in names))


def query_reads(script_or_node: str | A.Node, names: Iterable[str]) -> tuple[str, ...]:
    """The free identifiers of ``script_or_node`` that are in ``names``, sorted, each once.

    Static: any free occurrence in the script counts, including inside a function or branch that is never called.
    A ``let`` binding, lambda parameter or record field with the same name shadows the query and is not a read.
    Quoted identifiers (such as ``#"Name With Spaces"``) match their unquoted name. Returns ``()`` when ``names`` is
    empty or when a string script cannot be parsed.
    """
    name_set = frozenset(names)
    if not name_set:
        return ()
    if isinstance(script_or_node, str):
        return _cached_query_reads(script_or_node, name_set)
    try:
        return tuple(sorted(name for name in unbound_names(script_or_node, ()) if name in name_set))
    except RecursionError:
        return ()


def _query_thunk(name: str, provider: Callable[[], tuple[Any, dict[str, str]]]) -> V.Thunk:
    """Lazy, memoized table value for query ``name``; any provider or conversion failure is an uncatchable refusal."""
    def load() -> V.MValue:
        duration_column: str | None = None
        try:
            candidate, column_types = provider()
            durations = sorted(duration_columns_of(candidate))
            if durations:
                duration_column = durations[0]
            else:
                headers, kinds, rows = input_rows(candidate, column_types)
                return V.Table(tuple(zip(headers, kinds)), tuple(rows))
        except Exception as exc:  # noqa: BLE001 - a failed or unreadable query is a refusal, never an M error
            reason = str(exc) or type(exc).__name__
            raise _refuse(f"The query {name} could not be read: {reason}") from exc
        raise _refuse(
            f"A query that reads a duration column of the query {name} is not supported yet. "
            f"Column: {duration_column}."
        )

    return V.Thunk(load)


def _unbound_parameter_names(node: A.LetExpr, parameter_names: set[str]) -> tuple[str, ...]:
    """The parameter names the script reads: a name that nothing in the script binds (REF1a). A let binding, lambda
    argument or record field with the same name is not a read. Sorted, each once."""
    return tuple(sorted(name for name in unbound_names(node, ()) if name in parameter_names))


def _parameter_reads(node: A.LetExpr, parameter_names: set[str]) -> tuple[str, ...]:
    """The parameter names the script reads (see _unbound_parameter_names). A script that reads a parameter may not use
    #shared, and may not use Value.Metadata at all (both unmeasured); each refusal is raised here."""
    try:
        reads = _unbound_parameter_names(node, parameter_names)
    except RecursionError as exc:
        raise _refuse(READ_TOO_DEEP) from exc
    if not reads:
        return ()
    _check_unmeasured_reads(node, "a parameter")
    return reads


def saved_parameter_refusal(
    script: str, session_parameters: list[dict], saved_parameters: list[dict],
) -> str | None:
    """REF1a fix 1: an edit of a script (Done) may read a parameter whose type or value the session changed only after
    that change is applied. A parameter new in the session (not in the saved project) is readable. A description-only
    difference is allowed. Returns the message naming the parameter, or None."""
    saved = {str(record["name"]): record for record in saved_parameters}
    current = {str(record["name"]): record for record in session_parameters}
    for read in script_parameter_names(script, set(current)):
        before = saved.get(read)
        if before is None:
            continue
        after = current[read]
        if (before.get("type"), before.get("current_value")) != (after.get("type"), after.get("current_value")):
            return (
                f"The parameter {read} has changed in this session, so this script cannot read it yet. "
                "Apply the parameter change first (Close & Apply), then edit the script."
            )
    return None


def script_reads_parameter(script: str, parameter_names: set[str]) -> bool:
    """True when the script reads one of the named parameters (used to decide the project format version). A refusal
    of the script's own use (#shared, Value.Metadata) does not change this: the script still reads the parameter."""
    if not parameter_names or not isinstance(script, str):
        return False
    try:
        return bool(_unbound_parameter_names(_parse_let(script), parameter_names))
    except Exception:  # noqa: BLE001 - a script that does not read is not a parameter reader; its own refusal stands
        return False


def script_parameter_names(script: str, parameter_names: set[str]) -> tuple[str, ...]:
    """The named parameters a script reads (REF1a). Nothing is stored. A script that does not parse reads nothing
    here; its own refusal stands when it runs."""
    if not parameter_names or not isinstance(script, str):
        return ()
    try:
        return _unbound_parameter_names(_parse_let(script), parameter_names)
    except Exception:  # noqa: BLE001 - an unreadable script is not a parameter reader here
        return ()


def parameter_change_refusal(
    old_records: list[dict], new_records: list[dict], scripts: list[tuple[str, str]],
) -> str | None:
    """The refusal for a change to a project parameter that a saved or staged script reads (REF1a, Scope: read-only
    after creation). A parameter is changed when it is renamed or deleted, or when its type or value changes; a
    description-only edit is not. ``scripts`` are (query name, script text) pairs. Returns the message naming the
    parameter and the query, or None when nothing a script reads changes."""
    old = {str(record["name"]): record for record in old_records}
    new = {str(record["name"]): record for record in new_records}
    changed: set[str] = set()
    for name, record in old.items():
        after = new.get(name)
        if after is None or (after.get("type"), after.get("current_value")) != (
            record.get("type"), record.get("current_value"),
        ):
            changed.add(name)
    if not changed:
        return None
    for query_name, script in scripts:
        for read in script_parameter_names(script, changed):
            return (
                f"The parameter {read} cannot be changed, renamed or deleted while the query {query_name} reads it. "
                "Stop the query reading it first."
            )
    return None


def evaluate_m_query(
    script: str, source_id: str, name: str, files: dict[str, bytes] | None = None,
    parameters: list[dict] | None = None, query_names: tuple[str, ...] | None = None,
    query_tables: dict[str, Callable[[], tuple[Any, dict[str, str]]]] | None = None,
) -> ImportCandidate:
    """The table a query script returns, as a candidate of kind ``m_query``. Raises TransformationError when refused.
    ``files`` maps each script path the script reads to the bytes the user chose; an unmapped path raises FileChoiceNeeded
    before anything is evaluated. ``parameters`` are the validated project parameter records; a parameter the script
    reads is bound, converted and checked before the run. ``query_names`` are the other queries' names; an authoring
    caller (create, preview, Advanced Editor, Done) passes them and a script may not read a parameter that shares a name
    with a query, nor with this query's own ``name``. None (project open, refresh) means no same-name check (REF1a).
    ``query_tables`` maps query names to lazy zero-arg providers returning ``(raw_candidate, column_types)``; only
    queries the script reads are bound (as memoized thunks) and evaluated."""
    from analytics_studio.transformations import _check_candidate_limits

    if not isinstance(script, str) or len(script) > MAX_M_SCRIPT_LENGTH or "\0" in script:
        raise _refuse(
            f"A query script must be text of at most {MAX_M_SCRIPT_LENGTH:,} characters with no null characters."
        )
    records = list(parameters or [])
    parameter_names = {record["name"] for record in records}
    provided_queries = dict(query_tables or {})
    node = _checked_let(script, tuple(sorted(parameter_names | set(provided_queries))))
    read_names = set(_parameter_reads(node, parameter_names))
    checked_query_names: tuple[str, ...] = (name, *query_names) if query_names is not None else ()
    if provided_queries:
        checked_query_names = (*checked_query_names, *provided_queries)
    for query_name in checked_query_names:
        if query_name in read_names:
            raise _refuse(
                f"The parameter {query_name} has the same name as a query. Rename the parameter or the query."
            )
    read_query_names = query_reads(node, provided_queries)
    if name in read_query_names:
        raise _refuse(f"The query {name} cannot read itself.")
    if read_query_names:
        _check_unmeasured_reads(node, "another query")
    bound = {record["name"]: parameter_engine_value(record) for record in records if record["name"] in read_names}
    query_thunks = {
        query_name: _query_thunk(query_name, provided_queries[query_name])
        for query_name in read_query_names
    }
    reads = scan_file_reads(node)  # every path is checked before evaluation, so try ... otherwise cannot hide it
    if read_query_names and reads:
        raise _refuse("A query that reads another query cannot also read a file yet.")
    mapping = {} if files is None else files
    unmapped: list[str] = []
    for read in reads:
        if read.script_path not in mapping and read.script_path not in unmapped:
            unmapped.append(read.script_path)
    if unmapped:
        first_kind = next(read.kind for read in reads if read.script_path == unmapped[0])
        raise FileChoiceNeeded(unmapped, folder=first_kind == KIND_FOLDER)
    for read in reads:
        _check_file_bytes(read, mapping[read.script_path])
    try:
        with C.begin_evaluation(), B.limit():  # LIM1: a query has no input rows; its evaluation and its stored rows share one budget
            folder_pairs = [(read.script_path, _folder_text(mapping[read.script_path])) for read in reads if read.kind == KIND_FOLDER]
            with F.use_provider(_ChosenFoldersProvider(folder_pairs)) if folder_pairs else contextlib.nullcontext():
                table = _evaluate_table(node, script, mapping if reads else None, bound, query_thunks)
            # Rows are read only up to the limit: one row past the row or cell limit is enough for _check_candidate_limits
            # to refuse the table, so a huge table is never read to the end.
            column_count = max(1, len(table.columns))
            max_rows = min(MAX_DATA_ROWS, MAX_CELLS // column_count) + 1
            try:
                headers, app_types, rows = stored_table(table, max_rows=max_rows)
            except TransformationError as exc:  # the storage refusal names the query's column, not a script step
                message = str(exc)
                if "cannot be stored by a Power Query script step." in message:
                    raise _refuse(message.replace("cannot be stored by a Power Query script step.", "cannot be stored in this query.")) from exc
                raise
    except B.EvaluationLimit as stop:
        raise _refuse(B.refusal_text(stop)) from None
    _check_candidate_limits(headers, rows, max_cells=file_import.MAX_CELLS)  # FIX23: a file's error cells stay in the candidate (as a literal table's do)
    # WIRE2: the duration columns of the result (kind duration or stored durations), as run_m_script marks them, so a
    # later step never reads a stored duration as a plain number
    from analytics_studio.m_engine.table_fns import _base  # the base kind, not the TypeName (a nullable duration too)
    kind_durations = {col_name for col_name, kind in table.columns if _base(kind) == "duration"}
    stored_durations = {h for h in headers if any(isinstance(row.get(h), DurationDays) for row in rows)}
    return ImportCandidate(
        kind="m_query",
        headers=headers,
        rows=rows,
        options={"name": name},
        notices=[],
        source_id=source_id,
        column_types=dict(zip(headers, app_types)),
        duration_headers=tuple(h for h in headers if h in kind_durations | stored_durations),
    )

