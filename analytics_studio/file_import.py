"""Bounded importers for local tabular files.

Parsing is deliberately independent of Qt. ``parse_file`` returns a complete
candidate; callers can show a limited preview and only install the candidate
after the user confirms it.
"""

from __future__ import annotations

import codecs
import contextvars
import csv
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as datetime_time, timedelta
from decimal import Decimal
import hashlib
import io
import json
import math
import posixpath
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from typing import Any, Callable, Mapping
import zipfile
import zlib
from xml.etree import ElementTree

from analytics_studio.power_query_values import (
    MAX_NESTED_DEPTH,
    MAX_SOURCE_LINEAGE_ROWS,
    NestedRecord,
    NestedTable,
    PowerQueryCellError,
    cell_to_text,
    to_nested,
)


MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_WORKBOOK_EXPANDED_BYTES = 80 * 1024 * 1024
MAX_WORKBOOK_XML_PART_BYTES = 80 * 1024 * 1024
MAX_PARQUET_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_PARQUET_TEXT_BYTES = 80 * 1024 * 1024
MAX_SQLITE_TEXT_BYTES = 80 * 1024 * 1024
PARQUET_BATCH_SIZE = 1024
MAX_DATA_ROWS = 100_000
# OI-488: the row limit of a query result (Append, Merge, a reference of one), apart from the import limit above.
MAX_QUERY_ROWS = 200_000
MAX_COLUMNS = 512
# UX4.1: the import-rules version of a table imported by this build. A source record without ``import_rules`` is rules 1,
# today's behaviour forever (open, refresh, re-apply, Transform data); a NEW import writes rules 2: grouped numbers
# ("1,234.50") are numbers, a repeated header is Name, Name_1, Name_2 (Table.PromoteHeaders, tests/pq_promote_headers_answers.json
# h0128), a column with no value is ``any``.
IMPORT_RULES_LEGACY = 1
IMPORT_RULES_CURRENT = 2
_IMPORT_RULES: contextvars.ContextVar[int] = contextvars.ContextVar("import_rules", default=IMPORT_RULES_LEGACY)
MAX_CELLS = 500_000
MAX_STEP_CELLS = 2_000_000  # UX21.A4 OI-430: the result of a Power Query step (100,000 rows x 20 columns)
HEAD_PREFIX_BYTES = 8 * 1024 * 1024
AUTO_HEADER_PREFIX_ROWS = 64

EXCEL_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
EXCEL_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WORKSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_EXCEL_XSTRING_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")


class FileImportError(ValueError):
    """An unsupported, malformed, or over-limit source file."""


class ImportLimitError(FileImportError):
    """A file over a limit of the normal importer; a large-data path may accept it.

    ``limit_kind`` is one of "bytes", "rows", "cells", "row_groups",
    "uncompressed", or "text".
    """

    def __init__(self, message: str, *, limit_kind: str = "") -> None:
        super().__init__(message)
        self.limit_kind = limit_kind

    def __reduce__(self) -> tuple[Any, ...]:
        # Rebuild with the message as the only argument and restore limit_kind
        # as state, so pickle, copy and deepcopy keep both.
        return (type(self), (str(self),), {"limit_kind": self.limit_kind})

    def __repr__(self) -> str:
        return f"{type(self).__name__}({str(self)!r}, limit_kind={self.limit_kind!r})"


class ImportCancelledError(FileImportError):
    """A caller canceled a local import before its candidate was complete."""


@dataclass(frozen=True)
class _ImportControl:
    cancel_event: threading.Event | None = None
    progress_callback: Callable[[str], None] | None = None

    def check_cancelled(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise ImportCancelledError("Import canceled.")

    def report(self, message: str) -> None:
        if self.progress_callback is not None:
            self.progress_callback(message)


_PROGRESS_ROW_INTERVAL = 5_000


@dataclass
class ImportCandidate:
    """A fully parsed table that has not yet been committed to the project."""

    kind: str
    headers: list[str]
    rows: list[dict[str, Any]]
    options: dict[str, Any]
    notices: list[str]
    source_id: str | None = None
    header_row_used: int | None = None
    column_types: dict[str, str] | None = None  # None: guessed from the values; set by an M query source
    # UX4.1: the import-rules version this table was read under (1: a source record without the key; 2: a new import).
    import_rules: int = field(default=IMPORT_RULES_LEGACY, compare=False)
    # Model calculated columns materialised on this candidate. Appends and merges never take them (CALC1).
    calculated_headers: tuple[str, ...] = ()
    # WIRE1: columns holding durations (stored as days) from an earlier script step; a later script step refuses to read them.
    duration_headers: tuple[str, ...] = ()
    # CALC2: the model column types of a model candidate (what a calculated table over it sees).
    model_types: dict[str, str] | None = field(default=None, compare=False)
    # CALC2: on the raw result of a calculated table: (table name, column, input name, input column type).
    calculated_input: tuple[str, str, str, str] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not self.source_id:
            locator = next((
                str(self.options[key]) for key in (
                    "path", "source_id", "url", "server", "database", "schema",
                    "table_name", "sheet_name", "name",
                ) if self.options.get(key)
            ), None)
            stable_input = (
                f"{self.kind}\0{locator}" if locator is not None
                else repr((self.kind, sorted(self.options.items()), self.headers))
            )
            self.source_id = hashlib.sha256(stable_input.encode("utf-8")).hexdigest()[:24]
        for row_number, row in enumerate(self.rows, 1):
            if not isinstance(row, LineagedRow):
                self.rows[row_number - 1] = LineagedRow(
                    row, source_rows=((self.source_id, row_number),)
                )

    def set_source_identity(
        self,
        source_id: str,
        *,
        preserve_origins: bool = False,
    ) -> None:
        """Attach the saved source identity to each root row."""
        self.source_id = source_id
        for row_number, row in enumerate(self.rows, 1):
            if not isinstance(row, LineagedRow):
                row = LineagedRow(row)
                self.rows[row_number - 1] = row
            if preserve_origins and row.source_rows:
                row.source_rows = tuple(
                    (
                        origin_id
                        if origin_id.startswith(f"{source_id}:")
                        else f"{source_id}:{origin_id}",
                        origin_row,
                    )
                    for origin_id, origin_row in row.source_rows[:MAX_SOURCE_LINEAGE_ROWS]
                )
            else:
                row.source_rows = ((source_id, row_number),)
                row.source_rows_truncated = False
            for column, value in list(row.items()):
                if isinstance(value, PowerQueryCellError):
                    row[column] = replace(
                        value,
                        source_rows=row.source_rows,
                        source_rows_truncated=row.source_rows_truncated,
                    )

    @property
    def row_count(self) -> int:
        return len(self.rows)


class LineagedRow(dict[str, Any]):
    """A row mapping with bounded, non-column source-row provenance."""

    def __init__(
        self,
        values: Mapping[str, Any] | None = None,
        *,
        source_rows: tuple[tuple[str, int], ...] = (),
        source_rows_truncated: bool = False,
    ) -> None:
        super().__init__(values or {})
        self.source_rows = source_rows
        self.source_rows_truncated = source_rows_truncated


def lineaged_row(values: Mapping[str, Any], *parents: Mapping[str, Any]) -> LineagedRow:
    """Copy output row values and carry a bounded union of parent row origins."""
    origins: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    truncated = False
    for parent in parents:
        truncated = truncated or bool(getattr(parent, "source_rows_truncated", False))
        for origin in getattr(parent, "source_rows", ()):
            if origin in seen:
                continue
            seen.add(origin)
            if len(origins) == MAX_SOURCE_LINEAGE_ROWS:
                truncated = True
                break
            origins.append(origin)
    return LineagedRow(
        values,
        source_rows=tuple(origins),
        source_rows_truncated=truncated,
    )


def without_calculated_columns(candidate: ImportCandidate) -> ImportCandidate:
    """Return the candidate without its marked calculated columns (CALC1).

    Only columns named in ``calculated_headers`` are removed; row origins and
    error cells in the other columns are kept. A candidate with no marks is
    returned as the same object, so a pre-calculation candidate passes through.
    """
    marked = set(candidate.calculated_headers)
    if not marked:
        return candidate
    result = copy(candidate)
    result.headers = [header for header in candidate.headers if header not in marked]
    result.rows = [_row_without_columns(row, marked) for row in candidate.rows]
    if candidate.column_types is not None:
        result.column_types = {
            column: column_type
            for column, column_type in candidate.column_types.items()
            if column not in marked
        }
    result.calculated_headers = ()
    return result


def _row_without_columns(row: Mapping[str, Any], columns: set[str]) -> Any:
    values = {key: value for key, value in row.items() if key not in columns}
    if isinstance(row, LineagedRow):
        return LineagedRow(
            values,
            source_rows=row.source_rows,
            source_rows_truncated=row.source_rows_truncated,
        )
    return values


def kind_for_path(path: str | Path) -> str:
    """Return the importer kind for a supported suffix, case-insensitively."""
    suffix = Path(path).suffix.casefold()
    if suffix == ".csv":
        return "csv"
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        return "excel"
    if suffix == ".parquet":
        return "parquet"
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        return "sqlite"
    if suffix == ".json":
        return "json"
    if suffix == ".xml":
        return "xml"
    raise FileImportError(f"Unsupported file type {suffix or '(no extension)'!r}.")


def default_options(kind: str) -> dict[str, Any]:
    """Return fresh, JSON-serializable defaults for a source kind."""
    if kind == "csv":
        return {"delimiter": ",", "encoding": "utf-8-sig", "has_header": True}
    if kind == "excel":
        # ``None`` means choose the worksheet and detect the header row. Raw
        # rows are an opt-in extension for Excel.Workbook(..., null, false).
        return {"sheet_name": None, "header_row": None}
    if kind in {"json", "xml", "parquet"}:
        return {}
    if kind == "sqlite":
        return {"table_name": None}
    raise FileImportError(f"Unsupported file import kind {kind!r}.")


_CSV_DELIMITER_CANDIDATES = (",", ";", "\t", "|")
_CSV_SNIFF_BYTES = 64 * 1024
_CSV_SNIFF_RECORDS = 25


def detect_csv_encoding(path: str | Path) -> str:
    """File origin a new CSV import starts with (UX4.2 DT-015): UTF-16 for a UTF-16 byte-order mark, UTF-8 when the first 64 KiB
    decode as UTF-8 (a multi-byte character cut at the end of the sample is allowed), else Windows-1252. The From Text/CSV
    dialog of Power BI detects the file origin of a new file (from docs, not measured). A project keeps the origin it stored."""
    try:
        with Path(path).expanduser().open("rb") as handle:
            blob = handle.read(_CSV_SNIFF_BYTES)
    except OSError:
        return "utf-8-sig"
    if blob.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    try:
        codecs.getincrementaldecoder("utf-8")().decode(blob, final=False)
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "cp1252"


def detect_csv_delimiter(path: str | Path, encoding: str = "utf-8-sig") -> str:
    """Delimiter a new CSV import starts with (UX3.1): the candidate (comma, semicolon, tab, pipe) that splits the first records
    into the same number of fields, two or more, with the most fields; comma when none does. The From Text/CSV dialog of Power BI
    infers the delimiter the same way (from docs, not measured). Quotes are respected; blank records are ignored."""
    try:
        with Path(path).expanduser().open("rb") as handle:
            blob = handle.read(_CSV_SNIFF_BYTES)
        truncated = len(blob) == _CSV_SNIFF_BYTES
        text = blob.decode(encoding or "utf-8-sig", errors="replace")
    except (OSError, LookupError):
        return ","
    best: tuple[int, str] | None = None
    for delimiter in _CSV_DELIMITER_CANDIDATES:
        try:
            records = [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if r]
        except csv.Error:
            continue
        if truncated and len(records) > 1:
            records = records[:-1]  # the last record of a cut sample may be short
        records = records[:_CSV_SNIFF_RECORDS]
        counts = {len(r) for r in records}
        if len(counts) == 1 and records and next(iter(counts)) >= 2:
            width = next(iter(counts))
            if best is None or width > best[0]:
                best = (width, delimiter)
    return best[1] if best is not None else ","


def normalize_options(kind: str, options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate options and return canonical values suitable for persistence."""
    if kind not in {"csv", "excel", "json", "xml", "parquet", "sqlite"}:
        raise FileImportError(f"Unsupported file import kind {kind!r}.")
    if options is None:
        supplied: dict[str, Any] = {}
    elif isinstance(options, Mapping):
        supplied = dict(options)
    else:
        raise FileImportError("Import options must be an object.")

    defaults = default_options(kind)
    allowed = set(defaults)
    if kind == "excel":
        allowed.update({"raw_rows", "range_ref", "range_name", "range_kind"})
    if kind in {"csv", "excel"}:
        allowed.add("power_bi_cells")  # OI-407, OI-036, OI-317: set by a new import only, so a saved project reads as before
        allowed.add("power_bi_merge")  # OI-317: apart from power_bi_cells, which projects saved by fix37 already hold
        allowed.add("power_bi_dates")  # OI-375: a new import only, so a saved project keeps "24:00 = the next day"
        allowed.add("power_bi_typed")  # UX25.B1: a new import only: cleaning steps read typed cells as values
        allowed.add("power_bi_word_ids")  # UX26.B2 OI-671: a new import only; fix37 projects already hold power_bi_typed
        allowed.add("power_bi_numbers")  # OI-570: a new import only, so a saved project keeps reading "1_000" as 1000
    if kind in {"csv", "excel", "xml"}:
        allowed.add("power_bi_ux28")  # OI-729, OI-686: a new import only, so a saved project keeps spelling and types
    if kind == "xml":
        allowed.add("root_attributes")  # set by a new import only, so a saved project reads as before
        allowed.add("power_bi_typed")  # UX27.B4 OI-723: as CSV and Excel, a new import only
    if kind in {"json", "xml"}:
        allowed.add("power_bi_numbers")  # OI-724: as CSV and Excel, a new import only
    unknown = sorted(map(str, set(supplied) - allowed))
    if unknown:
        raise FileImportError(f"Unsupported {kind.upper()} import option(s): {', '.join(map(str, unknown))}.")
    result = {**defaults, **supplied}
    if kind in {"json", "xml"} and not isinstance(result.get("power_bi_numbers", False), bool):
        raise FileImportError(f"The {kind.upper()} Power BI numbers option must be true or false.")
    if not isinstance(result.get("power_bi_ux28", False), bool):
        raise FileImportError(f"The {kind.upper()} Power BI spelling option must be true or false.")
    if kind == "xml" and not isinstance(result.get("power_bi_typed", False), bool):
        raise FileImportError("The XML Power BI typed cells option must be true or false.")

    if kind == "csv":
        delimiter = result["delimiter"]
        if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter not in {",", ";", "\t", "|"}:
            raise FileImportError("Choose comma, semicolon, tab, or pipe as the CSV delimiter.")
        if not isinstance(result["encoding"], str):
            raise FileImportError("Choose a supported CSV text encoding.")
        encoding_aliases = {
            "utf-8-sig": "utf-8-sig",
            "utf-8": "utf-8",
            "utf-16": "utf-16",
            "cp1252": "cp1252",
            "windows-1252": "cp1252",
        }
        encoding = encoding_aliases.get(result["encoding"].casefold())
        if encoding is None:
            raise FileImportError("Choose UTF-8, UTF-8 with BOM, UTF-16, or Windows-1252 encoding.")
        result["encoding"] = encoding
        if not isinstance(result["has_header"], bool):
            raise FileImportError("The CSV header option must be true or false.")
        if not isinstance(result.get("power_bi_cells", False), bool):
            raise FileImportError("The CSV Power BI cells option must be true or false.")
        if not isinstance(result.get("power_bi_merge", False), bool):
            raise FileImportError("The CSV Power BI merge option must be true or false.")
        if not isinstance(result.get("power_bi_dates", False), bool):
            raise FileImportError("The CSV Power BI dates option must be true or false.")
        if not isinstance(result.get("power_bi_typed", False), bool):
            raise FileImportError("The CSV Power BI typed cells option must be true or false.")
        if not isinstance(result.get("power_bi_word_ids", False), bool):
            raise FileImportError("The CSV Power BI identifier words option must be true or false.")
        if not isinstance(result.get("power_bi_numbers", False), bool):
            raise FileImportError("The CSV Power BI numbers option must be true or false.")
    elif kind == "excel":
        if not isinstance(result.get("power_bi_merge", False), bool):
            raise FileImportError("The Excel Power BI merge option must be true or false.")
        if not isinstance(result.get("power_bi_dates", False), bool):
            raise FileImportError("The Excel Power BI dates option must be true or false.")
        if not isinstance(result.get("power_bi_typed", False), bool):
            raise FileImportError("The Excel Power BI typed cells option must be true or false.")
        if not isinstance(result.get("power_bi_word_ids", False), bool):
            raise FileImportError("The Excel Power BI identifier words option must be true or false.")
        if not isinstance(result.get("power_bi_numbers", False), bool):
            raise FileImportError("The Excel Power BI numbers option must be true or false.")
        if not isinstance(result.get("power_bi_cells", False), bool):
            raise FileImportError("The Excel Power BI cells option must be true or false.")
        sheet_name = result["sheet_name"]
        if sheet_name is not None and not isinstance(sheet_name, str):
            raise FileImportError("Choose an Excel worksheet by name.")
        header_row = result["header_row"]
        if header_row is not None and (
            not isinstance(header_row, int) or isinstance(header_row, bool) or header_row < 1
        ):
            raise FileImportError("The Excel header row must be a positive row number or automatic selection.")
        raw_rows = supplied.get("raw_rows", False)
        if not isinstance(raw_rows, bool):
            raise FileImportError("The Excel raw-rows option must be true or false.")
        if raw_rows and header_row is not None:
            raise FileImportError("Raw worksheet rows cannot be combined with a selected header row.")
        if raw_rows:
            result["raw_rows"] = True
        else:
            result.pop("raw_rows", None)
        # UX6.4 DT-017: an Excel Table or a defined name loads one range of its sheet (the first row is the header row).
        range_ref = result.get("range_ref")
        if range_ref is None:
            for key in ("range_ref", "range_name", "range_kind"):
                result.pop(key, None)
        else:
            if (
                not isinstance(range_ref, str)
                or _parse_excel_range(range_ref) is None
                or not isinstance(result.get("range_name"), str)
                or not result["range_name"].strip()
                or result.get("range_kind") not in {"Table", "DefinedName"}
            ):
                raise FileImportError("The Excel Table or named range option is not valid.")
            if raw_rows:
                raise FileImportError("Raw worksheet rows cannot be combined with an Excel Table or named range.")
            if sheet_name is None:
                raise FileImportError("An Excel Table or named range needs its worksheet name.")
    elif kind == "sqlite":
        table_name = result["table_name"]
        if table_name is not None and (
            not isinstance(table_name, str) or not table_name.strip() or "\x00" in table_name
        ):
            raise FileImportError("Choose a valid SQLite table or view name.")
    return result


def list_sqlite_tables(
    path: str | Path,
    *,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """Return user tables and views from a bounded SQLite database opened read-only."""
    control = _ImportControl(cancel_event)
    control.check_cancelled()
    source_path = Path(path).expanduser().resolve()
    database_size = _sqlite_source_size(source_path)
    if database_size > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{source_path.name} and its write-ahead log exceed the "
            f"{MAX_SOURCE_BYTES // (1024 * 1024)} MiB SQLite import limit.",
            limit_kind="bytes",
        )
    connection = _open_sqlite_readonly(source_path, cancel_event)
    try:
        control.check_cancelled()
        rows = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name COLLATE NOCASE, name"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise ImportCancelledError("Import canceled.") from exc
        raise FileImportError(f"Could not read SQLite tables from {source_path.name}: {exc}") from exc
    finally:
        connection.close()
    control.check_cancelled()
    return [str(row[0]) for row in rows]


def _sqlite_source_size(path: Path) -> int:
    """Count the database and its optional WAL file against one input limit."""
    _source_size(path)
    total = path.stat().st_size
    wal_path = Path(f"{path}-wal")
    try:
        total += wal_path.stat().st_size
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise FileImportError(f"Could not read SQLite write-ahead log {wal_path.name}: {exc}") from exc
    return total


def parse_file(
    path: str | Path,
    options: Mapping[str, Any] | None = None,
    expected_kind: str | None = None,
    *,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[str], None] | None = None,
    import_rules: int = IMPORT_RULES_LEGACY,
) -> ImportCandidate:
    """Parse a supported file completely without changing application state.

    ``import_rules`` (UX4.1): 1 reads the file as every earlier build did; a new import passes IMPORT_RULES_CURRENT."""
    source_path = Path(path).expanduser()
    control = _ImportControl(cancel_event, progress_callback)
    control.check_cancelled()
    kind = kind_for_path(source_path)
    if expected_kind is not None and expected_kind != kind:
        if expected_kind not in {"csv", "excel", "json", "xml", "parquet", "sqlite"}:
            raise FileImportError(f"Unsupported expected file kind {expected_kind!r}.")
        raise FileImportError(
            f"The selected file is {kind.upper()}, but this action expects {expected_kind.upper()}."
        )
    normalized = normalize_options(kind, options)
    size = _source_size(source_path)
    if size > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{source_path.name} is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.",
            limit_kind="bytes",
        )

    control.report(f"Reading {source_path.name}…")
    control.check_cancelled()
    parser = {
        "csv": _parse_csv,
        "excel": _parse_excel,
        "json": _parse_json,
        "parquet": _parse_parquet,
        "sqlite": _parse_sqlite,
        "xml": _parse_xml,
    }[kind]
    token = _IMPORT_RULES.set(int(import_rules))
    try:
        candidate = parser(source_path, normalized, control)
    finally:
        _IMPORT_RULES.reset(token)
    candidate.import_rules = int(import_rules)
    if kind == "excel":  # OI-317: the worksheet parsers list their own options
        candidate.options.update({key: True for key in ("power_bi_cells", "power_bi_merge", "power_bi_dates", "power_bi_typed",
                                                      "power_bi_word_ids", "power_bi_numbers", "power_bi_ux28")
                                  if normalized.get(key)})
    source_key = hashlib.sha256(
        f"{kind}\0{source_path.resolve()}\0{json.dumps(normalized, sort_keys=True, default=str)}".encode("utf-8")
    ).hexdigest()[:24]
    candidate.set_source_identity(source_key)
    return candidate


def _open_sqlite_readonly(
    path: Path,
    cancel_event: threading.Event | None = None,
) -> sqlite3.Connection:
    """Open one SQLite file with writes disabled and extension loading unavailable."""
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            timeout=5,
        )
        connection.execute("PRAGMA query_only = ON")
        deadline = time.monotonic() + 10
        connection.set_progress_handler(
            lambda: int(
                time.monotonic() > deadline
                or (cancel_event is not None and cancel_event.is_set())
            ),
            10_000,
        )
        return connection
    except (OSError, sqlite3.DatabaseError) as exc:
        if connection is not None:
            connection.close()
        raise FileImportError(f"Could not open {path.name} as a SQLite database: {exc}") from exc


def _parse_sqlite(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    """Read one flat SQLite table into the text-backed local table model."""
    table_names = list_sqlite_tables(
        path, cancel_event=control.cancel_event if control is not None else None
    )
    table_name = options.get("table_name")
    if table_name is None:
        table_name = table_names[0] if table_names else None
    if table_name not in table_names:
        if not table_names:
            raise FileImportError(f"{path.name} does not contain any user tables or views.")
        raise FileImportError(f"The SQLite table or view {table_name!r} is not present in {path.name}.")

    connection = _open_sqlite_readonly(
        path, control.cancel_event if control is not None else None
    )
    try:
        escaped_table = table_name.replace('"', '""')
        cursor = connection.execute(
            f'SELECT * FROM "{escaped_table}" LIMIT ?',
            (MAX_DATA_ROWS + 1,),
        )
        description = cursor.description or ()
        raw_headers = [str(item[0]) if item[0] is not None else "" for item in description]
        width = len(raw_headers)
        if width == 0:
            raise FileImportError(f"SQLite object {table_name!r} has no columns.")
        headers = _normalize_headers(raw_headers, width)
        rows: list[dict[str, Any]] = []
        rendered_bytes = 0
        for values in cursor:
            if control is not None:
                control.check_cancelled()
            row_number = len(rows) + 1
            _check_row_limit(row_number)
            _check_cell_limit(row_number, width)
            normalized_values: list[Any] = []
            for value in values:
                if isinstance(value, bytes):
                    raise FileImportError(
                        f"SQLite table {table_name!r} contains binary data; BLOB columns are not supported."
                    )
                elif isinstance(value, float) and not math.isfinite(value):
                    raise FileImportError(
                        f"SQLite table {table_name!r} contains a non-finite number."
                    )
                else:
                    rendered = value
                rendered_bytes += len(cell_to_text(rendered).encode("utf-8"))
                if rendered_bytes > MAX_SQLITE_TEXT_BYTES:
                    raise FileImportError(
                        "The SQLite object exceeds the 80 MiB rendered-text import limit."
                    )
                normalized_values.append(rendered)
            rows.append(dict(zip(headers, normalized_values)))
            if control is not None and row_number % _PROGRESS_ROW_INTERVAL == 0:
                control.report(f"Read {row_number:,} SQLite rows…")
        return ImportCandidate(
            "sqlite",
            headers,
            rows,
            {"table_name": table_name},
            [],
        )
    except sqlite3.DatabaseError as exc:
        if control is not None:
            control.check_cancelled()
        raise FileImportError(f"Could not read SQLite table {table_name!r}: {exc}") from exc
    finally:
        connection.close()


def _parse_parquet(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    """Read a bounded, flat Parquet table into the string-based table model."""
    try:
        import pyarrow.parquet as pq
    except (ImportError, OSError) as exc:
        raise FileImportError(
            "Parquet import requires PyArrow. Install the app's listed dependencies and try again."
        ) from exc

    parquet_file = None
    try:
        parquet_file = pq.ParquetFile(
            path,
            thrift_string_size_limit=MAX_SOURCE_BYTES,
            thrift_container_size_limit=MAX_CELLS,
        )
        metadata = parquet_file.metadata
        if metadata is None:
            raise FileImportError(f"{path.name} has no readable Parquet metadata.")

        declared_rows = int(metadata.num_rows)
        if declared_rows < 0:
            raise FileImportError(f"{path.name} has invalid Parquet row metadata.")
        _check_row_limit(declared_rows)
        if metadata.num_row_groups > MAX_DATA_ROWS:
            raise ImportLimitError(
                f"{path.name} contains more than {MAX_DATA_ROWS:,} Parquet row groups.",
                limit_kind="row_groups",
            )

        schema = parquet_file.schema_arrow
        raw_headers = list(schema.names)
        _check_column_limit(len(raw_headers))
        if not raw_headers:
            raise FileImportError("Parquet import requires at least one column.")
        headers = _normalize_headers(raw_headers, len(raw_headers))
        _check_cell_limit(declared_rows, len(headers))

        uncompressed_bytes = 0
        for group_index in range(metadata.num_row_groups):
            if control is not None:
                control.check_cancelled()
            group_bytes = int(metadata.row_group(group_index).total_byte_size)
            if group_bytes < 0:
                raise FileImportError(f"{path.name} has invalid Parquet row-group metadata.")
            uncompressed_bytes += group_bytes
            if uncompressed_bytes > MAX_PARQUET_UNCOMPRESSED_BYTES:
                raise ImportLimitError(
                    f"{path.name} expands beyond the "
                    f"{MAX_PARQUET_UNCOMPRESSED_BYTES // (1024 * 1024)} MiB Parquet data limit.",
                    limit_kind="uncompressed",
                )

        field_types = _parquet_field_types(schema, headers, control)

        rows: list[dict[str, Any]] = []
        rendered_text_bytes = sum(len(header.encode("utf-8")) for header in headers)
        if rendered_text_bytes > MAX_PARQUET_TEXT_BYTES:
            raise ImportLimitError(
                "Parquet column names exceed the converted-text result limit.", limit_kind="text"
            )
        for batch in parquet_file.iter_batches(
            batch_size=PARQUET_BATCH_SIZE,
            use_threads=False,
        ):
            if control is not None:
                control.check_cancelled()
            if batch.num_columns != len(headers):
                raise FileImportError(f"{path.name} has inconsistent Parquet batch columns.")
            next_count = len(rows) + batch.num_rows
            _check_row_limit(next_count)
            _check_cell_limit(next_count, len(headers))

            values_by_column, rendered_text_bytes = _parquet_batch_columns(
                batch, schema, field_types, headers, rendered_text_bytes, MAX_PARQUET_TEXT_BYTES,
            )

            for row_index in range(batch.num_rows):
                row_number = len(rows) + 1
                if control is not None:
                    if row_number % _PROGRESS_ROW_INTERVAL == 0:
                        control.report(f"Read {row_number:,} Parquet rows…")
                    control.check_cancelled()
                rows.append({
                    header: values_by_column[column_index][row_index]
                    for column_index, header in enumerate(headers)
                })

        if len(rows) != declared_rows:
            raise FileImportError(
                f"{path.name} declares {declared_rows:,} rows but yielded {len(rows):,}."
            )
        notices = [
            "Parquet scalar values retain their source types; nested and binary values are not supported."
        ]
        return ImportCandidate("parquet", headers, rows, options, notices)
    except FileImportError:
        raise
    except Exception as exc:
        raise FileImportError(f"Could not read {path.name} as Parquet: {exc}") from exc
    finally:
        if parquet_file is not None:
            parquet_file.close()


def _parse_parquet_head(path: Path, options: dict[str, Any], rows_wanted: int) -> ImportCandidate:
    """Read the first ``rows_wanted`` rows of a Parquet file, with the same types and conversion as _parse_parquet.

    Only the column limit applies: no row, cell, byte or text limit.
    """
    try:
        import pyarrow.parquet as pq
    except (ImportError, OSError) as exc:
        raise FileImportError(
            "Parquet import requires PyArrow. Install the app's listed dependencies and try again."
        ) from exc

    parquet_file = None
    try:
        parquet_file = pq.ParquetFile(
            path,
            thrift_string_size_limit=MAX_SOURCE_BYTES,
            thrift_container_size_limit=MAX_CELLS,
        )
        metadata = parquet_file.metadata
        if metadata is None:
            raise FileImportError(f"{path.name} has no readable Parquet metadata.")
        declared_rows = int(metadata.num_rows)
        if declared_rows < 0:
            raise FileImportError(f"{path.name} has invalid Parquet row metadata.")

        schema = parquet_file.schema_arrow
        raw_headers = list(schema.names)
        _check_column_limit(len(raw_headers))
        if not raw_headers:
            raise FileImportError("Parquet import requires at least one column.")
        headers = _normalize_headers(raw_headers, len(raw_headers))
        field_types = _parquet_field_types(schema, headers, None)

        rows: list[dict[str, Any]] = []
        rendered_text_bytes = sum(len(header.encode("utf-8")) for header in headers)
        for batch in parquet_file.iter_batches(
            batch_size=PARQUET_BATCH_SIZE,
            use_threads=False,
        ):
            if len(rows) >= rows_wanted:
                break
            if batch.num_columns != len(headers):
                raise FileImportError(f"{path.name} has inconsistent Parquet batch columns.")
            if batch.num_rows > rows_wanted - len(rows):
                batch = batch.slice(0, rows_wanted - len(rows))
            values_by_column, rendered_text_bytes = _parquet_batch_columns(
                batch, schema, field_types, headers, rendered_text_bytes, None,
            )
            for row_index in range(batch.num_rows):
                rows.append({
                    header: values_by_column[column_index][row_index]
                    for column_index, header in enumerate(headers)
                })

        notices = [
            "Parquet scalar values retain their source types; nested and binary values are not supported."
        ]
        if declared_rows > len(rows):
            notices.append(f"Showing the first {rows_wanted:,} of a large file.")
        return ImportCandidate("parquet", headers, rows, options, notices)
    except FileImportError:
        raise
    except Exception as exc:
        raise FileImportError(f"Could not read {path.name} as Parquet: {exc}") from exc
    finally:
        if parquet_file is not None:
            parquet_file.close()


def _parquet_field_types(schema: Any, headers: list[str], control: _ImportControl | None) -> list[Any]:
    """Return the scalar type of each column, refusing nested and binary types."""
    import pyarrow as pa

    supported_type = (
        pa.types.is_null,
        pa.types.is_boolean,
        pa.types.is_integer,
        pa.types.is_floating,
        pa.types.is_decimal,
        pa.types.is_string,
        pa.types.is_large_string,
        pa.types.is_date,
        pa.types.is_time,
        pa.types.is_timestamp,
    )
    field_types = []
    for column_index, field in enumerate(schema):
        if control is not None:
            control.check_cancelled()
        data_type = field.type
        if pa.types.is_dictionary(data_type):
            data_type = data_type.value_type
        if not any(is_type(data_type) for is_type in supported_type):
            raise FileImportError(
                f"Parquet column {headers[column_index]!r} has unsupported type "
                f"{field.type}. Supported columns must contain scalar values; "
                "nested and binary types are not supported."
            )
        field_types.append(data_type)
    return field_types


def _parquet_batch_columns(
    batch: Any,
    schema: Any,
    field_types: list[Any],
    headers: list[str],
    rendered_text_bytes: int,
    text_limit: int | None,
) -> tuple[list[list[Any]], int]:
    """Convert one record batch to per-column Python values; returns the running text byte count."""
    import pyarrow as pa
    from analytics_studio.m_engine.parquet_document import arrow_to_pylist

    values_by_column: list[list[Any]] = []
    for column_index in range(len(schema)):
        array = batch.column(column_index)
        if pa.types.is_dictionary(array.type):
            array = array.dictionary_decode()
        rendered = arrow_to_pylist(pa, array)

        if pa.types.is_floating(field_types[column_index]):
            for value in rendered:
                if isinstance(value, float) and not math.isfinite(value):
                    raise FileImportError(
                        f"Parquet column {headers[column_index]!r} contains a non-finite number."
                    )
        for value in rendered:
            if value is not None:
                rendered_text_bytes += len(cell_to_text(value).encode("utf-8"))
                if text_limit is not None and rendered_text_bytes > text_limit:
                    raise ImportLimitError(
                        f"Converted Parquet text exceeds the "
                        f"{MAX_PARQUET_TEXT_BYTES // (1024 * 1024)} MiB result limit.",
                        limit_kind="text",
                    )
        values_by_column.append(rendered)
    return values_by_column, rendered_text_bytes


def list_excel_sheets(path: str | Path) -> list[str]:
    """List readable worksheet names for the import-options dialog."""
    source_path = Path(path).expanduser()
    if kind_for_path(source_path) != "excel":
        raise FileImportError("Choose an .xls, .xlsx, or .xlsm workbook.")
    if _source_size(source_path) > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{source_path.name} is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.",
            limit_kind="bytes",
        )
    if source_path.suffix.casefold() == ".xls":
        xlrd, book = _open_legacy_excel(source_path)
        try:
            sheets = book.sheet_names()
            if not sheets:
                raise FileImportError(f"{source_path.name} does not contain a worksheet.")
            return sheets
        finally:
            book.release_resources()
    try:
        with zipfile.ZipFile(source_path) as workbook:
            _, sheets = _read_excel_sheet_index(workbook, source_path.name)
            return [name for name, _ in sheets]
    except FileImportError:
        raise
    except (
        zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError,
        ValueError, IndexError, EOFError, zlib.error, NotImplementedError,
    ) as exc:
        raise FileImportError("This is not a readable Excel .xlsx/.xlsm workbook.") from exc


def recommend_excel_sheet(path: str | Path) -> str:
    """Recommend the worksheet with the strongest tabular data for import."""
    source_path = Path(path).expanduser()
    if kind_for_path(source_path) != "excel":
        raise FileImportError("Choose an .xls, .xlsx, or .xlsm workbook.")
    if _source_size(source_path) > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{source_path.name} is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.",
            limit_kind="bytes",
        )
    if source_path.suffix.casefold() == ".xls":
        xlrd, book = _open_legacy_excel(source_path)
        try:
            return _recommend_legacy_excel_sheet(xlrd, book)
        finally:
            book.release_resources()
    try:
        with zipfile.ZipFile(source_path) as workbook:
            names, sheets = _read_excel_sheet_index(workbook, source_path.name)
            shared_strings = _read_excel_shared_strings(workbook, names)
            main_ns = f"{{{EXCEL_MAIN_NS}}}"
            date_styles, time_styles = _read_excel_styles(workbook, main_ns, names)
            workbook_root = ElementTree.fromstring(
                _read_zip_part_bounded(workbook, workbook.getinfo("xl/workbook.xml"))
            )
            workbook_properties = workbook_root.find(f"{main_ns}workbookPr")
            date_1904 = bool(
                workbook_properties is not None
                and workbook_properties.attrib.get("date1904", "0").casefold() in {"1", "true"}
            )
            return _recommend_excel_sheet_from_parts(
                workbook, sheets, shared_strings, date_styles, time_styles, date_1904, main_ns
            )
    except FileImportError:
        raise
    except (
        zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError,
        ValueError, IndexError, EOFError, zlib.error, NotImplementedError,
        ) as exc:
        raise FileImportError("This is not a readable Excel .xlsx/.xlsm workbook.") from exc


def inspect_excel_options(
    path: str | Path,
    preferred_sheet: str | None = None,
    *,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[list[str], str]:
    """Read worksheet choices and a recommendation in one cancellable pass."""
    control = _ImportControl(cancel_event, progress_callback)
    control.check_cancelled()
    source_path = Path(path).expanduser()
    if kind_for_path(source_path) != "excel":
        raise FileImportError("Choose an .xls, .xlsx, or .xlsm workbook.")
    if _source_size(source_path) > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{source_path.name} is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.",
            limit_kind="bytes",
        )

    if source_path.suffix.casefold() == ".xls":
        control.report("Opening the legacy Excel workbook…")
        xlrd, book = _open_legacy_excel(source_path, cancel_event)
        try:
            control.check_cancelled()
            sheets = book.sheet_names()
            if not sheets:
                raise FileImportError(f"{source_path.name} does not contain a worksheet.")
            if preferred_sheet in sheets:
                return sheets, preferred_sheet
            control.report("Checking worksheet data to choose a preview…")
            recommendation = _recommend_legacy_excel_sheet(xlrd, book, control)
            control.check_cancelled()
            return sheets, recommendation
        finally:
            book.release_resources()

    try:
        with zipfile.ZipFile(source_path) as workbook:
            control.report("Checking workbook contents…")
            names, sheets = _read_excel_sheet_index(
                workbook, source_path.name, control
            )
            sheet_names = [name for name, _ in sheets]
            if preferred_sheet in sheet_names:
                return sheet_names, preferred_sheet

            control.report("Checking worksheet data to choose a preview…")
            main_ns = f"{{{EXCEL_MAIN_NS}}}"
            shared_strings = _read_excel_shared_strings(workbook, names, control)
            date_styles, time_styles = _read_excel_styles(
                workbook, main_ns, names, control
            )
            workbook_root = ElementTree.fromstring(
                _read_zip_part_bounded(workbook, workbook.getinfo("xl/workbook.xml"))
            )
            control.check_cancelled()
            workbook_properties = workbook_root.find(f"{main_ns}workbookPr")
            date_1904 = bool(
                workbook_properties is not None
                and workbook_properties.attrib.get("date1904", "0").casefold() in {"1", "true"}
            )
            recommendation = _recommend_excel_sheet_from_parts(
                workbook, sheets, shared_strings, date_styles, time_styles,
                date_1904, main_ns, control,
            )
            control.check_cancelled()
            return sheet_names, recommendation
    except FileImportError:
        raise
    except (
        zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError,
        ValueError, IndexError, EOFError, zlib.error, NotImplementedError,
    ) as exc:
        raise FileImportError("This is not a readable Excel .xlsx/.xlsm workbook.") from exc


_RANGE_RE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?$")
_QUALIFIED_RANGE_RE = re.compile(r"^(?:'((?:[^']|'')+)'|([^'!]+))!(.+)$")


def _column_number(letters: str) -> int:
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - ord("A") + 1
    return column


def _parse_excel_range(reference: str) -> tuple[int, int, int, int] | None:
    """(first row, first column, last row, last column), 1-based, of an A1 or A1:C9 reference, or None."""
    match = _RANGE_RE.match(str(reference).strip().upper())
    if not match:
        return None
    first_col = _column_number(match.group(1))
    first_row = int(match.group(2))
    last_col = _column_number(match.group(3)) if match.group(3) else first_col
    last_row = int(match.group(4)) if match.group(4) else first_row
    if first_row < 1 or last_row < first_row or last_col < first_col or last_row > 1_048_576 or last_col > 16_384:
        return None
    return first_row, first_col, last_row, last_col


def list_excel_ranges(
    path: str | Path,
    *,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, str]]:
    """Excel Tables (xl/tables/tableN.xml) and workbook defined names a workbook holds (UX6.4 DT-017).

    Each item is {"kind": "Table" | "DefinedName", "name", "sheet", "ref"}. Only .xlsx / .xlsm files have them. A Table without
    a header row is skipped; a defined name is kept only when it is one area of one sheet (a formula, a constant, a union,
    a hidden name, an ``_xlnm.*`` name or a name local to one sheet is skipped). The Navigator of Power BI lists Tables and
    defined names beside the sheets (from docs, not measured)."""
    source_path = Path(path).expanduser()
    if source_path.suffix.casefold() not in {".xlsx", ".xlsm"}:
        return []
    control = _ImportControl(cancel_event, None)
    found: list[dict[str, str]] = []
    try:
        with zipfile.ZipFile(source_path) as workbook:
            names, sheets = _read_excel_sheet_index(workbook, source_path.name, control)
            main_ns = f"{{{EXCEL_MAIN_NS}}}"
            sheet_names = {name for name, _ in sheets}
            for sheet_name, sheet_path in sheets:
                control.check_cancelled()
                rels_path = posixpath.join(
                    posixpath.dirname(sheet_path), "_rels", posixpath.basename(sheet_path) + ".rels"
                )
                if rels_path not in names:
                    continue
                rels_root = ElementTree.fromstring(
                    _read_zip_part_bounded(workbook, workbook.getinfo(rels_path))
                )
                for rel in rels_root.findall(f"{{{PACKAGE_REL_NS}}}Relationship"):
                    if not str(rel.attrib.get("Type", "")).endswith("/table"):
                        continue
                    if rel.attrib.get("TargetMode", "Internal").casefold() == "external":
                        continue
                    target = rel.attrib.get("Target", "")
                    table_path = (
                        posixpath.normpath(target.lstrip("/"))
                        if target.startswith("/")
                        else posixpath.normpath(posixpath.join(posixpath.dirname(sheet_path), target))
                    )
                    if table_path.startswith("../") or table_path not in names:
                        continue
                    table_root = ElementTree.fromstring(
                        _read_zip_part_bounded(workbook, workbook.getinfo(table_path))
                    )
                    table_name = (table_root.attrib.get("displayName") or table_root.attrib.get("name") or "").strip()
                    ref = table_root.attrib.get("ref", "")
                    if not table_name or _parse_excel_range(ref) is None:
                        continue
                    if str(table_root.attrib.get("headerRowCount", "1")) == "0":
                        continue
                    found.append({"kind": "Table", "name": table_name, "sheet": sheet_name, "ref": ref.replace("$", "")})
            workbook_root = ElementTree.fromstring(
                _read_zip_part_bounded(workbook, workbook.getinfo("xl/workbook.xml"))
            )
            taken = {item["name"].casefold() for item in found}
            for node in workbook_root.findall(f"{main_ns}definedNames/{main_ns}definedName"):
                control.check_cancelled()
                name = (node.attrib.get("name") or "").strip()
                if (
                    not name
                    or name.startswith("_xlnm.")
                    or node.attrib.get("hidden", "0").casefold() in {"1", "true"}
                    or "localSheetId" in node.attrib
                    or name.casefold() in taken
                ):
                    continue
                match = _QUALIFIED_RANGE_RE.match((node.text or "").strip())
                if not match:
                    continue
                target_sheet = (match.group(1) or match.group(2) or "").replace("''", "'")
                area = match.group(3).replace("$", "")
                parsed = _parse_excel_range(area)
                if target_sheet not in sheet_names or parsed is None or parsed[0] == parsed[2]:
                    continue
                found.append({"kind": "DefinedName", "name": name, "sheet": target_sheet, "ref": area.upper()})
                taken.add(name.casefold())
    except FileImportError:
        raise
    except (
        zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError,
        ValueError, IndexError, EOFError, zlib.error, NotImplementedError,
    ):
        return []
    return found


def _open_legacy_excel(
    path: Path,
    cancel_event: threading.Event | None = None,
) -> tuple[Any, Any]:
    """Open a capped BIFF workbook with xlrd, loaded one worksheet at a time."""
    if cancel_event is not None and cancel_event.is_set():
        raise ImportCancelledError("Import canceled.")
    try:
        import xlrd
    except (ImportError, OSError) as exc:
        raise FileImportError(
            "Legacy .xls import requires xlrd. Install the app's listed dependencies and try again."
        ) from exc
    try:
        contents = _read_source_bytes(path)
        if cancel_event is not None and cancel_event.is_set():
            raise ImportCancelledError("Import canceled.")
        book = xlrd.open_workbook(
            file_contents=contents,
            on_demand=True,
            ragged_rows=True,
        )
    except FileImportError:
        raise
    except Exception as exc:
        raise FileImportError(f"Could not read {path.name} as a legacy Excel .xls workbook: {exc}") from exc
    if cancel_event is not None and cancel_event.is_set():
        book.release_resources()
        raise ImportCancelledError("Import canceled.")
    if not book.sheet_names():
        book.release_resources()
        raise FileImportError(f"{path.name} does not contain a worksheet.")
    return xlrd, book


def _legacy_excel_sheet_quality(
    xlrd: Any,
    book: Any,
    sheet: Any,
    control: _ImportControl | None = None,
) -> tuple[tuple[int, int, int, int], int] | None:
    records: list[tuple[int, list[str]]] = []
    for row_index in range(sheet.nrows):
        if control is not None:
            control.check_cancelled()
        values = [
            _legacy_excel_cell_text(xlrd, book, sheet, row_index, column_index)
            for column_index in range(sheet.row_len(row_index))
        ]
        if any(value.strip() for value in values):
            records.append((row_index + 1, values))
            if len(records) >= AUTO_HEADER_PREFIX_ROWS:
                break
    return _excel_sheet_quality(records)


def _recommend_legacy_excel_sheet(
    xlrd: Any,
    book: Any,
    control: _ImportControl | None = None,
) -> str:
    best: tuple[tuple[int, int, int, int, int], str] | None = None
    names = book.sheet_names()
    for index, name in enumerate(names):
        if control is not None:
            control.check_cancelled()
            control.report(f"Checking worksheet {index + 1} of {len(names)}: {name}…")
        try:
            sheet = book.sheet_by_index(index)
            quality = _legacy_excel_sheet_quality(xlrd, book, sheet, control)
            if quality is not None:
                score = (*quality[0], -index)
                if best is None or score > best[0]:
                    best = (score, name)
        finally:
            book.unload_sheet(index)
    return best[1] if best is not None else names[0]


def _legacy_excel_cell_text(
    xlrd: Any,
    book: Any,
    sheet: Any,
    row_index: int,
    column_index: int,
) -> str:
    cell_type = sheet.cell_type(row_index, column_index)
    value = sheet.cell_value(row_index, column_index)
    if cell_type in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
        return ""
    if cell_type == xlrd.XL_CELL_TEXT:
        return str(value)
    if cell_type == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if value else "FALSE"
    if cell_type == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(value, f"#ERROR({value})")
    if cell_type == xlrd.XL_CELL_DATE:
        try:
            year, month, day, hour, minute, second = xlrd.xldate_as_tuple(
                value, book.datemode
            )
            if year == month == day == 0:
                return f"{hour:02d}:{minute:02d}:{second:02d}"
            if hour or minute or second:
                return datetime(year, month, day, hour, minute, second).isoformat(
                    sep=" ", timespec="seconds"
                )
            return datetime(year, month, day).date().isoformat()
        except (OverflowError, ValueError, xlrd.xldate.XLDateError):
            # Preserve ambiguous or out-of-range date serials as their numeric value.
            pass
    if cell_type in {xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE}:
        try:
            number = Decimal(str(value))
        except (ArithmeticError, ValueError) as exc:
            raise FileImportError(
                f"Worksheet {sheet.name!r} contains an unreadable numeric cell."
            ) from exc
        if not number.is_finite():
            raise FileImportError(
                f"Worksheet {sheet.name!r} contains a non-finite numeric cell."
            )
        rendered = format(number, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
    return str(value) if value is not None else ""


def _legacy_excel_cell_value(
    xlrd: Any,
    book: Any,
    sheet: Any,
    row_index: int,
    column_index: int,
) -> Any:
    cell_type = sheet.cell_type(row_index, column_index)
    value = sheet.cell_value(row_index, column_index)
    if cell_type in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
        return None
    if cell_type == xlrd.XL_CELL_TEXT:
        return str(value)
    if cell_type == xlrd.XL_CELL_BOOLEAN:
        return bool(value)
    if cell_type == xlrd.XL_CELL_ERROR:
        message = xlrd.error_text_from_code.get(value, f"#ERROR({value})")
        return PowerQueryCellError("Expression.Error", message)
    if cell_type == xlrd.XL_CELL_DATE:
        try:
            year, month, day, hour, minute, second = xlrd.xldate_as_tuple(
                value, book.datemode
            )
            if year == month == day == 0:
                return datetime_time(hour, minute, second)
            if hour or minute or second:
                return datetime(year, month, day, hour, minute, second)
            return date(year, month, day)
        except (OverflowError, ValueError, xlrd.xldate.XLDateError):
            pass
    if cell_type in {xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE}:
        try:
            number = Decimal(str(value))
        except (ArithmeticError, ValueError) as exc:
            raise FileImportError(
                f"Worksheet {sheet.name!r} contains an unreadable numeric cell."
            ) from exc
        if not number.is_finite():
            raise FileImportError(
                f"Worksheet {sheet.name!r} contains a non-finite numeric cell."
            )
        return int(number) if number == number.to_integral_value() else number
    return value if value is not None else None


def _read_excel_sheet_index(
    workbook: zipfile.ZipFile,
    display_name: str,
    control: _ImportControl | None = None,
) -> tuple[set[str], list[tuple[str, str]]]:
    if control is not None:
        control.check_cancelled()
    names = _validate_workbook_archive(workbook, display_name, control)
    if control is not None:
        control.check_cancelled()
    if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
        raise FileImportError(f"{display_name} is not a readable Excel workbook.")
    main_ns = f"{{{EXCEL_MAIN_NS}}}"
    relation_id_attr = f"{{{EXCEL_REL_NS}}}id"
    workbook_root = ElementTree.fromstring(
        _read_zip_part_bounded(workbook, workbook.getinfo("xl/workbook.xml"))
    )
    relationship_root = ElementTree.fromstring(
        _read_zip_part_bounded(workbook, workbook.getinfo("xl/_rels/workbook.xml.rels"))
    )
    relationships = {
        item.attrib.get("Id", ""): item
        for item in relationship_root.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
    }
    sheets = []
    for sheet in workbook_root.findall(f"{main_ns}sheets/{main_ns}sheet"):
        if control is not None:
            control.check_cancelled()
        name = sheet.attrib.get("name", "")
        relation = relationships.get(sheet.attrib.get(relation_id_attr, ""))
        if not name or relation is None or relation.attrib.get("Type") != WORKSHEET_REL:
            continue
        if relation.attrib.get("TargetMode", "Internal").casefold() == "external":
            continue
        target = relation.attrib.get("Target", "")
        sheet_path = (
            posixpath.normpath(target.lstrip("/"))
            if target.startswith("/")
            else posixpath.normpath(posixpath.join("xl", target))
        )
        if not sheet_path.startswith("../") and sheet_path in names:
            sheets.append((name, sheet_path))
    if not sheets:
        raise FileImportError("The workbook does not contain a readable worksheet.")
    if len({name for name, _ in sheets}) != len(sheets):
        raise FileImportError("The workbook has duplicate worksheet names.")
    return names, sheets


def _read_excel_shared_strings(
    workbook: zipfile.ZipFile,
    names: set[str],
    control: _ImportControl | None = None,
) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    main_ns = f"{{{EXCEL_MAIN_NS}}}"
    strings: list[str] = []
    if control is not None:
        control.check_cancelled()
    with workbook.open("xl/sharedStrings.xml") as stream:
        for event, item in ElementTree.iterparse(stream, events=("end",)):
            if control is not None:
                control.check_cancelled()
            if event == "end" and item.tag == f"{main_ns}si":
                text = "".join(node.text or "" for node in item.iter(f"{main_ns}t"))
                strings.append(_decode_excel_xstring(text))
                item.clear()
    return strings


def _decode_excel_xstring(value: str) -> str:
    """Decode SpreadsheetML ``_xHHHH_`` escapes in one left-to-right pass."""
    if "_x" not in value:
        return value
    pieces: list[str] = []
    position = 0
    for match in _EXCEL_XSTRING_ESCAPE.finditer(value):
        pieces.append(value[position:match.start()])
        pieces.append(chr(int(match.group(1), 16)))
        position = match.end()
    pieces.append(value[position:])
    return "".join(pieces)


def _auto_header_index(
    records: list[tuple[int, list[Any]]], minimum_support_rows: int
) -> int | None:
    """Find a broad row whose populated columns recur in following records."""
    best: tuple[tuple[int, int, int, int], int] | None = None
    for index, (_, values) in enumerate(records):
        positions = [
            column for column, value in enumerate(values)
            if cell_to_text(value).strip()
        ]
        width = len(positions)
        if width < 2:
            continue
        following = records[index + 1:index + 6]
        overlaps = [
            sum(
                column < len(row) and bool(cell_to_text(row[column]).strip())
                for column in positions
            )
            for _, row in following
        ]
        supported = [count for count in overlaps if count >= 2]
        if len(supported) < minimum_support_rows:
            continue
        score = (width, len(supported), sum(supported), -index)
        if best is None or score > best[0]:
            best = (score, index)
    return best[1] if best is not None else None


def _excel_prefix_rows(
    workbook: zipfile.ZipFile,
    sheet_path: str,
    shared_strings: list[str],
    date_styles: set[int],
    time_styles: set[int],
    date_1904: bool,
    main_ns: str,
    control: _ImportControl | None = None,
) -> list[tuple[int, list[str]]]:
    """Read a bounded worksheet prefix for header and sheet recommendations."""
    rows: list[tuple[int, list[str]]] = []
    row_tag = f"{main_ns}row"
    cell_tag = f"{main_ns}c"
    sheet_data_tag = f"{main_ns}sheetData"
    stack: list[ElementTree.Element] = []
    current_row_number: int | None = None
    current_values: dict[int, str] | None = None
    implicit_row_number = 0
    next_column = 0
    with workbook.open(sheet_path) as stream:
        for event, element in ElementTree.iterparse(stream, events=("start", "end")):
            if control is not None:
                control.check_cancelled()
            if event == "start":
                parent = stack[-1] if stack else None
                if element.tag == row_tag and parent is not None and parent.tag == sheet_data_tag:
                    implicit_row_number += 1
                    try:
                        current_row_number = int(element.attrib.get("r", implicit_row_number))
                    except (TypeError, ValueError):
                        current_row_number = implicit_row_number
                    if current_row_number <= 0:
                        raise FileImportError("The workbook contains an invalid worksheet row number.")
                    current_values = {}
                    next_column = 0
                stack.append(element)
                continue

            parent = stack[-2] if len(stack) > 1 else None
            if (
                element.tag == cell_tag and parent is not None and parent.tag == row_tag
                and current_values is not None and current_row_number is not None
            ):
                column, referenced_row = _excel_cell_position(
                    element.attrib.get("r", ""), next_column, current_row_number
                )
                if referenced_row != current_row_number:
                    raise FileImportError("The workbook contains a cell outside its worksheet row.")
                _check_column_limit(column + 1)
                next_column = column + 1
                current_values[column] = _excel_cell_text(
                    element, shared_strings, date_styles, time_styles, date_1904, main_ns
                )
                element.clear()
            elif (
                element.tag == row_tag and parent is not None and parent.tag == sheet_data_tag
                and current_values is not None and current_row_number is not None
            ):
                row_width = max(current_values.keys(), default=-1) + 1
                values = [current_values.get(column, "") for column in range(row_width)]
                if any(value.strip() for value in values):
                    rows.append((current_row_number, values))
                    if len(rows) >= AUTO_HEADER_PREFIX_ROWS:
                        break
                element.clear()
                parent.clear()
                current_row_number = None
                current_values = None
            elif (
                element.tag == row_tag and parent is not None and parent.tag == sheet_data_tag
                and current_values is None
            ):
                element.clear()
                parent.clear()
                current_row_number = None

            stack.pop()
    return rows


def _excel_sheet_quality(
    records: list[tuple[int, list[Any]]],
) -> tuple[tuple[int, int, int, int], int] | None:
    header_index = _auto_header_index(records, minimum_support_rows=1)
    if header_index is None:
        return None
    raw_headers = records[header_index][1]
    headers = [
        re.sub(r"[^a-z0-9]+", " ", cell_to_text(value).casefold()).strip()
        for value in raw_headers
    ]

    def has_header_term(*terms: str) -> bool:
        return any(term in header for header in headers for term in terms)

    semantic_score = sum((
        has_header_term("date"),
        has_header_term("emirates", "region", "location", "country", "state"),
        has_header_term("quantity", "qty"),
        has_header_term("sales", "revenue", "turnover"),
        has_header_term("vat", "tax"),
    ))
    data_rows = records[header_index + 1:]
    header_positions = [
        index for index, value in enumerate(raw_headers)
        if cell_to_text(value).strip()
    ]
    populated_cells = sum(
        sum(
            column < len(row) and bool(cell_to_text(row[column]).strip())
            for column in header_positions
        )
        for _, row in data_rows
    )
    density = int(1000 * populated_cells / max(1, len(data_rows) * len(header_positions)))
    # Semantic matches select useful reporting tables; data depth and density
    # break ties, then a wider field set wins. The final index stabilizes ties.
    score = (semantic_score, len(data_rows), density, len(header_positions))
    return score, header_index


def _recommend_excel_sheet_from_parts(
    workbook: zipfile.ZipFile,
    sheets: list[tuple[str, str]],
    shared_strings: list[str],
    date_styles: set[int],
    time_styles: set[int],
    date_1904: bool,
    main_ns: str,
    control: _ImportControl | None = None,
) -> str:
    best: tuple[tuple[int, int, int, int, int], str] | None = None
    for order, (name, sheet_path) in enumerate(sheets):
        if control is not None:
            control.check_cancelled()
            control.report(f"Checking worksheet {order + 1} of {len(sheets)}: {name}…")
        records = _excel_prefix_rows(
            workbook, sheet_path, shared_strings, date_styles, time_styles,
            date_1904, main_ns, control,
        )
        quality = _excel_sheet_quality(records)
        if quality is None:
            continue
        score = (*quality[0], -order)
        if best is None or score > best[0]:
            best = (score, name)
    return best[1] if best is not None else sheets[0][0]


def _source_size(path: Path) -> int:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise FileImportError(f"Could not read {path.name}: {exc.strerror or exc}.") from exc
    if not path.is_file():
        raise FileImportError(f"{path.name} is not a regular file.")
    return size


def _read_source_bytes(path: Path) -> bytes:
    try:
        with path.open("rb") as stream:
            contents = stream.read(MAX_SOURCE_BYTES + 1)
    except OSError as exc:
        raise FileImportError(f"Could not read {path.name}: {exc.strerror or exc}.") from exc
    if len(contents) > MAX_SOURCE_BYTES:
        raise ImportLimitError(
            f"{path.name} is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB import limit.",
            limit_kind="bytes",
        )
    return contents


def _parse_csv(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    content = _read_source_bytes(path)
    if control is not None:
        control.check_cancelled()
    try:
        text = content.decode(options["encoding"])
    except UnicodeDecodeError as exc:
        raise FileImportError(f"Could not decode {path.name} as {options['encoding']}.") from exc
    return _parse_csv_text(text, path, options, control)


def _parse_csv_text(
    text: str,
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
    *,
    truncated: bool = False,
    max_rows: int | None = None,
) -> ImportCandidate:
    """Turn decoded CSV text into a candidate.

    ``max_rows`` is for the head preview only: it keeps the first ``max_rows``
    data rows, reads the rest of ``text`` only for the column width, and skips
    the row and cell limits. ``truncated`` means ``text`` is a prefix of a
    larger file, so a notice is added.
    """
    header_count = 1 if options["has_header"] else 0
    raw_rows: list[list[str]] = []
    record_total = 0
    # csv.field_size_limit is process-global. Guard and restore it so a valid
    # field up to the bounded file size is accepted without leaking settings.
    with _CSV_FIELD_LIMIT_LOCK:
        old_field_limit = csv.field_size_limit()
        csv.field_size_limit(MAX_SOURCE_BYTES)
        try:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=options["delimiter"], strict=True)
            widest_record = 0
            keep_blank = bool(options.get("power_bi_cells"))
            empty_lines: list[list[str]] = []  # kept only when a later line follows them
            # OI-428: blank lines wider than the table so far, by field count. They are dropped at the
            # end unless a later line widens the table, so until then they are not rows.
            wide_blanks: dict[int, int] = {}
            pending = 0
            for record in reader:
                if control is not None:
                    control.check_cancelled()
                # A delimiter-only first record can intentionally supply blank
                # header cells; a physically blank line before it is ignored.
                is_blank_header = (
                    options["has_header"] and not raw_rows and len(record) > 1
                )
                if _is_empty_record(record) and not is_blank_header:
                    # OI-407: Csv.Document keeps a ',' line and an empty line between data lines as blanks.
                    if not (keep_blank and raw_rows):
                        continue
                    if len(record) <= 1:
                        empty_lines.append(record)
                        continue
                for kept in (*empty_lines, record):
                    blank = record_total > 0 and _is_empty_record(kept)  # a blank line sets no width
                    if not blank:
                        _check_column_limit(len(kept))
                    # OI-428: a line that may still be dropped takes no preview place.
                    if max_rows is None or len(raw_rows) - pending < max_rows + header_count:
                        raw_rows.append(kept)
                    record_total += 1
                    if blank and len(kept) > widest_record:
                        wide_blanks[len(kept)] = wide_blanks.get(len(kept), 0) + 1
                        pending += 1
                    elif not blank and len(kept) > widest_record:
                        widest_record = len(kept)
                        for size in [size for size in wide_blanks if size <= widest_record]:
                            pending -= wide_blanks.pop(size)
                    data_count = record_total - header_count - pending
                    if max_rows is None:
                        _check_row_limit(data_count)
                        _check_cell_limit(data_count, widest_record)
                    if (
                        control is not None
                        and record_total % _PROGRESS_ROW_INTERVAL == 0
                    ):
                        control.report(f"Read {data_count:,} CSV rows…")
                empty_lines.clear()
        except csv.Error as exc:
            raise FileImportError(f"Could not parse {path.name} as CSV: {exc}") from exc
        finally:
            csv.field_size_limit(old_field_limit)

    if not raw_rows:
        raise FileImportError(f"{path.name} is empty and has no header row.")

    # OI-407: no saved answer covers a blank line with more fields than the table, so it is dropped.
    raw_rows[1:] = [
        row for row in raw_rows[1:] if len(row) <= widest_record or not _is_empty_record(row)
    ]
    if max_rows is not None:
        del raw_rows[max_rows + header_count:]

    if options["has_header"]:
        raw_headers = raw_rows[0]
        data_records = raw_rows[1:]
    else:
        raw_headers = []
        data_records = raw_rows

    if max_rows is None:
        width = max([len(raw_headers), *(len(record) for record in data_records)], default=0)
    else:
        width = widest_record
    _check_column_limit(width)
    # UX3.1: Power BI names (Column1, Column2 for a missing or blank header; a repeated one stays Name_2), also for a CSV read
    # without a header row (Csv.Document names its columns Column1..; from docs, not measured).
    headers = _normalize_headers(raw_headers, width, power_bi_names=True)
    if max_rows is None:
        _check_cell_limit(len(data_records), len(headers))

    rows = []
    for row_number, record in enumerate(data_records, 1):
        if control is not None:
            control.check_cancelled()
            if row_number % _PROGRESS_ROW_INTERVAL == 0:
                control.report(f"Preparing {row_number:,} CSV rows…")
        values = record + [""] * (width - len(record))
        rows.append(dict(zip(headers, values)))
    notices: list[str] = []
    if max_rows is not None and (truncated or record_total - pending - header_count > max_rows):
        notices.append(f"Showing the first {max_rows:,} of a large file.")
    if max_rows is not None and truncated:
        notices.append("Column count taken from the first part of the file.")
    return ImportCandidate("csv", headers, rows, options, notices)


_CSV_FIELD_LIMIT_LOCK = threading.RLock()


_CSV_LINE_PATTERN = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")


def _last_complete_csv_record_end(text: str, options: dict[str, Any], path: Path) -> tuple[int, int]:
    """Return (offset just after the last complete record, number of complete non-blank records).

    Records are read with the csv module. A record counts only when the line
    that ended it has a line terminator, so a partial record at the cut is never
    accepted. A malformed record before the cut raises FileImportError with the
    same message as the full parse; only the end-of-data error that the cut
    itself causes (a quote still open at the end of the prefix) is dropped.
    """
    lines = _CSV_LINE_PATTERN.findall(text)
    pulled_lines = 0
    pulled_chars = 0
    end = 0
    complete = 0

    def feed() -> Any:
        nonlocal pulled_lines, pulled_chars
        for line in lines:
            pulled_lines += 1
            pulled_chars += len(line)
            yield line

    with _CSV_FIELD_LIMIT_LOCK:
        old_field_limit = csv.field_size_limit()
        csv.field_size_limit(MAX_SOURCE_BYTES)
        try:
            for record in csv.reader(feed(), delimiter=options["delimiter"], strict=True):
                if lines[pulled_lines - 1][-1:] in {"\r", "\n"}:
                    end = pulled_chars
                    if not _is_empty_record(record) or len(record) > 1:
                        complete += 1
        except csv.Error as exc:
            # Only the end-of-data error after every line was read means the
            # prefix ended inside the last record. Any other error is real.
            if not (pulled_lines == len(lines) and str(exc) == "unexpected end of data"):
                raise FileImportError(f"Could not parse {path.name} as CSV: {exc}") from exc
        finally:
            csv.field_size_limit(old_field_limit)
    return end, complete


def _parse_csv_head(path: Path, options: dict[str, Any], rows_wanted: int) -> ImportCandidate:
    """Parse the first ``rows_wanted`` rows of a CSV file from at most HEAD_PREFIX_BYTES."""
    try:
        with path.open("rb") as stream:
            chunk = stream.read(HEAD_PREFIX_BYTES + 1)
    except OSError as exc:
        raise FileImportError(f"Could not read {path.name}: {exc.strerror or exc}.") from exc
    truncated = len(chunk) > HEAD_PREFIX_BYTES
    if truncated:
        chunk = chunk[:HEAD_PREFIX_BYTES]
    try:
        codec = options["encoding"]
        if codec == "utf-16" and not chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            # bytes.decode("utf-16") without a BOM reads native byte order, but the
            # incremental decoder requires a BOM, so name the byte order explicitly.
            codec = "utf-16-le" if sys.byteorder == "little" else "utf-16-be"
        decoder = codecs.getincrementaldecoder(codec)(errors="strict")
        text = decoder.decode(chunk, final=not truncated)
    except UnicodeDecodeError as exc:
        raise FileImportError(f"Could not decode {path.name} as {options['encoding']}.") from exc
    if truncated:
        cut, complete = _last_complete_csv_record_end(text, options, path)
        header_count = 1 if options["has_header"] else 0
        if complete <= header_count:
            raise FileImportError("The first record is larger than the head preview window.")
        text = text[:cut]
    return _parse_csv_text(
        text, path, options, None, truncated=truncated, max_rows=rows_wanted,
    )


def parse_head(
    path: str | Path,
    options: Mapping[str, Any] | None = None,
    rows: int = 1000,
    *,
    import_rules: int = IMPORT_RULES_LEGACY,
) -> ImportCandidate:
    """Parse the first ``rows`` data rows of a CSV or Parquet file.

    CSV: at most HEAD_PREFIX_BYTES + 1 bytes are read, to detect truncation;
    the decoded text is cut back to the last complete record. Parquet: batches
    are read until ``rows`` rows are collected. Only the column limit applies;
    the byte, row and cell limits of parse_file do not.
    """
    source_path = Path(path).expanduser()
    kind = kind_for_path(source_path)
    if kind not in {"csv", "parquet"}:
        raise FileImportError("A head preview is only available for CSV and Parquet files.")
    if isinstance(rows, bool) or not isinstance(rows, int) or rows < 1:
        raise FileImportError("A head preview needs at least one row.")
    normalized = normalize_options(kind, options)
    _source_size(source_path)
    token = _IMPORT_RULES.set(int(import_rules))
    try:
        if kind == "csv":
            candidate = _parse_csv_head(source_path, normalized, rows)
        else:
            candidate = _parse_parquet_head(source_path, normalized, rows)
    finally:
        _IMPORT_RULES.reset(token)
    candidate.import_rules = int(import_rules)
    source_key = hashlib.sha256(
        f"{kind}\0{source_path.resolve()}\0{json.dumps(normalized, sort_keys=True, default=str)}".encode("utf-8")
    ).hexdigest()[:24]
    candidate.set_source_identity(source_key)
    return candidate


def _parse_json(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    content = _read_source_bytes(path)
    if control is not None:
        control.check_cancelled()
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileImportError(f"{path.name} must be UTF-8 encoded JSON.") from exc
    decoder = json.JSONDecoder(
        object_pairs_hook=_unique_object_pairs,
        parse_constant=_reject_json_constant,
        parse_int=_parse_json_int,
        parse_float=_parse_json_float,
    )
    headers: list[str] = []
    header_by_key: dict[str, str] = {}
    used_headers: set[str] = set()
    rows: list[dict[str, Any]] = []
    try:
        for row_index, record in enumerate(_iter_json_array(decoded, decoder), 1):
            if control is not None:
                control.check_cancelled()
            _check_row_limit(row_index)
            if not isinstance(record, dict):
                raise FileImportError(f"JSON row {row_index} must be an object.")
            for key, value in record.items():
                if not isinstance(key, str):
                    raise FileImportError(f"JSON row {row_index} has an invalid column name.")
                if key not in header_by_key:
                    base = key.strip() or f"Column {len(headers) + 1}"
                    header = base
                    suffix = 2
                    while header in used_headers:
                        header = f"{base}_{suffix}"
                        suffix += 1
                    used_headers.add(header)
                    header_by_key[key] = header
                    headers.append(header)
                    _check_column_limit(len(headers))
                if not _is_json_scalar(value):
                    # UX6.3: a nested object is a Record cell, an array a List cell (Power Query, from docs, not measured).
                    if not isinstance(value, (dict, list)):
                        raise FileImportError(f"JSON row {row_index}, field {key!r} has an unsupported value.")
                    try:
                        record[key] = to_nested(value)
                    except ValueError as exc:
                        raise FileImportError(f"JSON row {row_index}, field {key!r}: {exc}") from exc
            _check_cell_limit(row_index, len(headers))
            rows.append({header_by_key[key]: value for key, value in record.items()})
            if control is not None and row_index % _PROGRESS_ROW_INTERVAL == 0:
                control.report(f"Read {row_index:,} JSON rows…")
    except json.JSONDecodeError as exc:
        raise FileImportError(
            f"Could not parse {path.name} as JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}."
        ) from exc
    except RecursionError as exc:
        raise FileImportError(
            "JSON nesting exceeds the supported flat-record structure."
        ) from exc

    if not rows:
        raise FileImportError("JSON import requires a non-empty top-level array of objects.")
    if not headers:
        raise FileImportError("JSON records must contain at least one field.")
    for row_index, row in enumerate(rows, 1):
        if control is not None:
            control.check_cancelled()
        for header in headers:
            row.setdefault(header, None)
        if control is not None and row_index % _PROGRESS_ROW_INTERVAL == 0:
            control.report(f"Preparing {row_index:,} JSON rows…")
    return ImportCandidate("json", headers, rows, options, [])


def _iter_json_array(
    text: str,
    decoder: json.JSONDecoder,
):
    """Decode a top-level array one record at a time, respecting row/cell caps."""
    index = _skip_json_whitespace(text, 0)
    if index >= len(text) or text[index] != "[":
        raise FileImportError("JSON import requires a non-empty top-level array of objects.")
    index += 1
    saw_record = False
    after_comma = False
    while True:
        index = _skip_json_whitespace(text, index)
        if index >= len(text):
            raise json.JSONDecodeError("Expecting value", text, index)
        if text[index] == "]":
            if after_comma:
                raise json.JSONDecodeError("Trailing comma", text, index)
            index += 1
            break
        record, index = decoder.raw_decode(text, index)
        saw_record = True
        after_comma = False
        yield record
        index = _skip_json_whitespace(text, index)
        if index >= len(text):
            raise json.JSONDecodeError("Expecting ',' delimiter", text, index)
        if text[index] == ",":
            index += 1
            after_comma = True
            continue
        if text[index] == "]":
            index += 1
            break
        raise json.JSONDecodeError("Expecting ',' delimiter", text, index)

    if not saw_record:
        return
    index = _skip_json_whitespace(text, index)
    if index != len(text):
        raise json.JSONDecodeError("Extra data", text, index)


def _skip_json_whitespace(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    return index


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FileImportError(f"JSON object contains duplicate field {key!r}.")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise FileImportError(f"JSON value {value} is not supported; use standard JSON numbers.")


def _parse_json_float(value: str) -> Decimal:
    try:
        decimal_value = Decimal(value)
        finite_as_float = float(value)
    except (ArithmeticError, ValueError, OverflowError) as exc:
        raise FileImportError(f"JSON number {value!r} is outside the supported numeric range.") from exc
    if not decimal_value.is_finite() or finite_as_float in {float("inf"), float("-inf")}:
        raise FileImportError(f"JSON number {value!r} is outside the supported numeric range.")
    return decimal_value


def _parse_json_int(value: str) -> int:
    try:
        integer_value = int(value)
        finite_as_float = float(value)
    except (ValueError, OverflowError) as exc:
        raise FileImportError(f"JSON number {value!r} is outside the supported numeric range.") from exc
    if finite_as_float in {float("inf"), float("-inf")}:
        raise FileImportError(f"JSON number {value!r} is outside the supported numeric range.")
    return integer_value


def _is_json_scalar(value: Any) -> bool:
    if isinstance(value, Decimal):
        return value.is_finite()
    return value is None or isinstance(value, (str, bool, int, float))


def _parse_xml(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    content = _read_source_bytes(path)
    if control is not None:
        control.check_cancelled()
    # ElementTree does not resolve external entities, but explicitly disallow
    # DTD/entity declarations (including UTF-16 markup) for a smaller safe subset.
    _reject_unsafe_xml_markup(content, path.name)
    stack: list[ElementTree.Element] = []
    root: ElementTree.Element | None = None
    record_tag: str | None = None
    pending_record: ElementTree.Element | None = None
    headers: list[str] | None = None
    rows: list[dict[str, Any]] = []
    empty_records: list[int] = []  # records with no child, attribute or text
    mixed = False  # the records do not all have the same fields
    text_record: str | None = None  # the name of a record that is only text
    xsi_nil = "{http://www.w3.org/2001/XMLSchema-instance}nil"
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(content), events=("start", "end")
        ):
            if control is not None:
                control.check_cancelled()
            if pending_record is not None and element is not pending_record:
                if (pending_record.tail or "").strip():
                    raise FileImportError("XML mixed content is not supported between records.")
                if root is not None:
                    root.remove(pending_record)
                pending_record.clear()
                pending_record = None

            if event == "start":
                parent = stack[-1] if stack else None
                if parent is None:
                    root = element
                elif parent is root:
                    if record_tag is None:
                        record_tag = element.tag
                    elif element.tag != record_tag:
                        fields = _xml_text_fields(content)  # OI-731
                        if fields is None:
                            raise FileImportError(
                                "XML contains multiple record groups; use one repeated record tag under the root."
                            )
                        headers, rows, empty_records = list(fields), [fields], []
                        break
                elif len(stack) > MAX_NESTED_DEPTH:
                    raise FileImportError("XML nesting exceeds the supported depth.")
                stack.append(element)
                continue

            parent = stack[-2] if len(stack) > 1 else None
            if parent is root:
                row_index = len(rows) + 1
                _check_row_limit(row_index)
                # UX26.B2 OI-683: beside child elements the text is dropped (tests/pq_xml_tables_answers.json a02)
                text_only = not len(element) and (element.text or "").strip()
                if text_only and (element.attrib or rows and text_record is None):
                    raise FileImportError(f"XML record {row_index} contains mixed content.")
                if text_record is not None and not text_only:
                    raise FileImportError("XML record 1 contains mixed content.")
                values = _xml_instance_cells(element, xsi_nil, 0, f"XML record {row_index}")
                if text_only and text_record is not None:
                    # UX27.B5 OI-720: two or more text records are the rows of the column Element:Text
                    # (Power BI: the table inside Xml.Tables' one row, pbi answer "OI-720 two text records").
                    if len(rows) == 1:
                        rows[0] = {"Element:Text": rows[0][text_record]}
                        headers = ["Element:Text"]
                elif text_only:
                    # UX27.B1 OI-708: one child with text only is one row, the column named after the child
                    # (tests/pq_xml_tables_answers.json r527_T, r309_T, a09b_one_child_T). More than one: no answer.
                    text_record = _local_name(element.tag)
                    values = {text_record: values["Element:Text"]}
                if not values:
                    raise FileImportError(f"XML record {row_index} has no fields.")
                field_names = list(values)
                if headers is None:
                    headers = field_names
                    _check_column_limit(len(headers))
                elif field_names != headers:
                    # UX26.B1: a record may leave a field out or add one: the columns are all the names, in the order
                    # first seen, and a missing field is null (tests/pq_xml_tables_answers.json a01).
                    mixed = True
                    known = set(headers)
                    headers.extend(name for name in field_names if name not in known)
                    _check_column_limit(len(headers))
                if not len(element) and not element.attrib and not (element.text or "").strip():
                    empty_records.append(len(rows))
                rows.append(values)
                _check_cell_limit(len(rows), len(headers))
                if control is not None and row_index % _PROGRESS_ROW_INTERVAL == 0:
                    control.report(f"Read {row_index:,} XML rows…")
                pending_record = element
            elif element is root:
                if (root.text or "").strip():
                    raise FileImportError("XML mixed content is not supported between records.")
            stack.pop()
    except ElementTree.ParseError as exc:
        raise FileImportError(f"Could not parse {path.name} as XML: {exc}.") from exc
    if not rows:
        raise FileImportError("XML must contain a repeated record collection under its root element.")
    if headers is None:
        raise FileImportError("XML contains no tabular records.")
    _check_cell_limit(len(rows), len(headers))  # a later record may have added a column
    if mixed:  # Power BI gives '' here (s11b_hetero_rows_empty_T); a file of one structure stays as it was
        for index in empty_records:
            rows[index]["Element:Text"] = ""
    for index, row in enumerate(rows):
        if len(row) != len(headers) or list(row) != headers:
            rows[index] = {name: row.get(name) for name in headers}
    normalized_headers = _normalize_headers(headers, len(headers))
    if normalized_headers != headers:
        normalized_rows: list[dict[str, Any]] = []
        for row_index, row in enumerate(rows, 1):
            if control is not None:
                control.check_cancelled()
            normalized_rows.append({
                new: row[old] for old, new in zip(headers, normalized_headers)
            })
        rows = normalized_rows
    saved = dict(options)
    root_cells = [] if not saved.pop("root_attributes", False) or root is None else [
        (f"Attribute:{_local_name(name)}", value) for name, value in root.attrib.items() if name != xsi_nil
    ]
    for name, value in root_cells:  # OI-024: the root row's attributes, repeated on every record row
        column, suffix = name, 0
        while column in normalized_headers:
            suffix += 1
            column = f"{name}.{suffix}"
        normalized_headers.append(column)
        for row in rows:
            row[column] = value
    if root_cells:
        saved["root_attributes"] = True
        _check_column_limit(len(normalized_headers))
        _check_cell_limit(len(rows), len(normalized_headers))
    return ImportCandidate("xml", normalized_headers, rows, saved, [])


def _xml_text_fields(content: bytes) -> dict[str, str] | None:
    """OI-731: a root whose children are only text, each name once, is one row with a column per name (Power BI
    answer "OI-720 two text names"). None for any other shape: repeated names, nesting, attributes or blanks."""
    root = ElementTree.fromstring(content)
    fields: dict[str, str] = {}
    for child in root:
        name = _local_name(child.tag)
        if (name in fields or len(child) or child.attrib or not (child.text or "").strip()
                or (child.tail or "").strip()):
            return None
        fields[name] = child.text
    if (root.text or "").strip():
        return None
    _check_column_limit(len(fields))
    return fields


def _xml_instance_cells(
    element: ElementTree.Element,
    xsi_nil: str,
    depth: int,
    where: str,
) -> dict[str, Any]:
    """The cells of one XML element as Xml.Tables shapes them (rules measured in tests/pq_xml_tables_answers.json).

    One column per child-name group (a group of one simple leaf is a text cell; any other group is a nested Table of
    its instances), then one ``Attribute:<name>`` column per attribute. An element with no child elements gets an
    ``Element:Text`` column (null when the text is blank).
    """
    if depth > MAX_NESTED_DEPTH:
        raise FileImportError("XML nesting exceeds the supported depth.")
    cells: dict[str, Any] = {}
    children = list(element)
    groups: dict[str, list[ElementTree.Element]] = {}
    for child in children:
        groups.setdefault(_local_name(child.tag), []).append(child)
    attributes = [(name, value) for name, value in element.attrib.items() if name != xsi_nil]
    if not children and ((element.text or "").strip() or not attributes):
        cells["Element:Text"] = element.text if (element.text or "").strip() else None
    for name, instances in groups.items():
        first = instances[0]
        if len(instances) == 1 and not len(first) and not (set(first.attrib) - {xsi_nil}):
            nil_text = first.attrib.get(xsi_nil)
            if nil_text is not None and nil_text.casefold() not in {"true", "1", "false", "0"}:
                raise FileImportError(f"XML field {name!r} has an invalid xsi:nil value.")
            is_nil = nil_text is not None and nil_text.casefold() in {"true", "1"}
            if is_nil and (first.text or "").strip():
                raise FileImportError(f"XML field {name!r} is marked nil but contains a value.")
            cells[name] = None if is_nil else first.text or ""
            continue
        table_rows = [_xml_instance_cells(instance, xsi_nil, depth + 1, where) for instance in instances]
        columns: list[str] = []
        for table_row in table_rows:
            columns.extend(key for key in table_row if key not in columns)
        cells[name] = NestedTable(
            NestedRecord((key, table_row.get(key)) for key in columns) for table_row in table_rows
        )
    seen_attributes: set[str] = set()
    for name, value in attributes:
        column = f"Attribute:{_local_name(name)}"
        if column in seen_attributes:
            raise FileImportError(f"{where} has attribute names that collide after namespace removal.")
        seen_attributes.add(column)
        cells[column] = value
    return cells


def _reject_unsafe_xml_markup(content: bytes, part_name: str) -> None:
    declaration_scan = content.replace(b"\x00", b"")
    # Ignore comments, CDATA, and processing instructions so a literal marker
    # there is not mistaken for a declaration.
    declaration_scan = re.sub(
        rb"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>",
        b"",
        declaration_scan,
        flags=re.DOTALL,
    )
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", declaration_scan, re.IGNORECASE):
        raise FileImportError(f"{part_name} uses unsupported XML DTD or entity declarations.")


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        raise FileImportError("XML comments and processing instructions are not data fields.")
    if tag.startswith("{"):
        _, separator, local = tag.rpartition("}")
        if separator:
            return local
    return tag


def _parse_excel(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    if path.suffix.casefold() == ".xls":
        return _parse_legacy_excel(path, options, control)
    if path.suffix.casefold() not in {".xlsx", ".xlsm"}:
        raise FileImportError("Choose an .xls, .xlsx, or .xlsm workbook.")
    notices: list[str] = []
    # UX6.4 DT-017: a Table or defined name reads one range; its first row is the header row.
    range_box = _parse_excel_range(options["range_ref"]) if options.get("range_ref") else None
    if range_box is not None:
        options = {**options, "header_row": range_box[0]}
    try:
        if control is not None:
            control.check_cancelled()
        with zipfile.ZipFile(path) as workbook:
            main_ns = f"{{{EXCEL_MAIN_NS}}}"
            names, sheets = _read_excel_sheet_index(workbook, path.name, control)
            if control is not None:
                control.check_cancelled()
            workbook_root = ElementTree.fromstring(
                _read_zip_part_bounded(workbook, workbook.getinfo("xl/workbook.xml"))
            )
            shared_strings = _read_excel_shared_strings(workbook, names, control)
            if control is not None:
                control.check_cancelled()
            date_styles, time_styles = _read_excel_styles(
                workbook, main_ns, names, control
            )
            workbook_properties = workbook_root.find(f"{main_ns}workbookPr")
            date_1904 = bool(
                workbook_properties is not None
                and workbook_properties.attrib.get("date1904", "0").casefold() in {"1", "true"}
            )
            requested_sheet = options["sheet_name"]
            sheet_name = requested_sheet or _recommend_excel_sheet_from_parts(
                workbook, sheets, shared_strings, date_styles, time_styles,
                date_1904, main_ns, control,
            )
            selected_sheet = next((item for item in sheets if item[0] == sheet_name), None)
            if selected_sheet is None:
                raise FileImportError(f"Worksheet {sheet_name!r} was not found in {path.name}.")
            sheet_path = selected_sheet[1]
            header_row = options["header_row"]
            raw_rows = bool(options.get("raw_rows", False))
            raw_headers: list[Any] | None = [] if raw_rows else None
            data_records: list[list[Any]] = []
            auto_header_records: list[tuple[int, list[Any]]] = []
            data_width = 0
            preserve_source_rows = raw_rows or options["header_row"] is not None
            last_data_row_number: int | None = 0 if raw_rows else None
            declared_last_row = 0
            declared_width = 0
            formula_seen = False
            formula_cache_missing = False
            implicit_row_number = 0
            row_tag = f"{main_ns}row"
            cell_tag = f"{main_ns}c"
            sheet_data_tag = f"{main_ns}sheetData"
            dimension_tag = f"{main_ns}dimension"
            stack: list[ElementTree.Element] = []
            current_row_number: int | None = None
            current_values: dict[int, Any] | None = None
            next_column = 0

            def append_data_record(values: list[Any]) -> None:
                nonlocal data_width
                if control is not None:
                    control.check_cancelled()
                assert raw_headers is not None
                data_records.append(values)
                _check_row_limit(len(data_records))
                data_width = max(data_width, len(raw_headers), len(values))
                _check_column_limit(data_width)
                _check_cell_limit(len(data_records), data_width)
                if control is not None and len(data_records) % _PROGRESS_ROW_INTERVAL == 0:
                    control.report(f"Read {len(data_records):,} Excel rows…")

            def append_data_record_at_row(row_number: int, values: list[Any]) -> None:
                nonlocal last_data_row_number
                populated = any(cell_to_text(value).strip() for value in values)
                if not preserve_source_rows and not populated:
                    return
                if preserve_source_rows and last_data_row_number is not None:
                    for _ in range(last_data_row_number + 1, row_number):
                        append_data_record([])
                append_data_record(values)
                if preserve_source_rows and (
                    last_data_row_number is None or row_number > last_data_row_number
                ):
                    last_data_row_number = row_number

            def commit_auto_header(index: int) -> None:
                nonlocal raw_headers, header_row, last_data_row_number
                header_row = auto_header_records[index][0]
                raw_headers = auto_header_records[index][1]
                last_data_row_number = header_row
                for row_number, buffered_values in auto_header_records[index + 1:]:
                    append_data_record_at_row(row_number, buffered_values)
                auto_header_records.clear()

            with workbook.open(sheet_path) as sheet_stream:
                for event, element in ElementTree.iterparse(
                    sheet_stream, events=("start", "end")
                ):
                    if control is not None:
                        control.check_cancelled()
                    if event == "start":
                        parent = stack[-1] if stack else None
                        if raw_rows and element.tag == dimension_tag:
                            dimension = element.attrib.get("ref", "")
                            if dimension:
                                last_cell = dimension.rsplit(":", 1)[-1]
                                last_column, last_row = _excel_cell_position(
                                    last_cell, 0, 0
                                )
                                _check_row_limit(last_row)
                                _check_column_limit(last_column + 1)
                                declared_last_row = max(declared_last_row, last_row)
                                declared_width = max(declared_width, last_column + 1)
                        elif element.tag == row_tag and parent is not None and parent.tag == sheet_data_tag:
                            implicit_row_number += 1
                            try:
                                current_row_number = int(
                                    element.attrib.get("r", implicit_row_number)
                                )
                            except (TypeError, ValueError):
                                current_row_number = implicit_row_number
                            if current_row_number <= 0:
                                raise FileImportError(
                                    f"Worksheet {sheet_name!r} contains an invalid row number."
                                )
                            current_values = {} if raw_rows or header_row is None or current_row_number >= header_row else None
                            if range_box is not None and current_row_number > range_box[2]:
                                current_values = None
                            next_column = 0
                        stack.append(element)
                        continue

                    parent = stack[-2] if len(stack) > 1 else None
                    if (
                        element.tag == cell_tag
                        and parent is not None
                        and parent.tag == row_tag
                        and current_values is not None
                        and current_row_number is not None
                    ):
                        column, referenced_row = _excel_cell_position(
                            element.attrib.get("r", ""), next_column, current_row_number
                        )
                        if referenced_row != current_row_number:
                            raise FileImportError(
                                f"Worksheet {sheet_name!r} contains a cell outside its row."
                            )
                        _check_column_limit(column + 1)
                        next_column = column + 1
                        formula = element.find(f"{main_ns}f")
                        value = element.find(f"{main_ns}v")
                        if formula is not None:
                            formula_seen = True
                            if value is None or value.text is None:
                                formula_cache_missing = True
                        if range_box is None:
                            current_values[column] = _excel_cell_value(
                                element, shared_strings, date_styles, time_styles, date_1904, main_ns
                            )
                        elif range_box[1] - 1 <= column <= range_box[3] - 1:
                            current_values[column - (range_box[1] - 1)] = _excel_cell_value(
                                element, shared_strings, date_styles, time_styles, date_1904, main_ns
                            )
                        element.clear()
                    elif (
                        element.tag == cell_tag
                        and parent is not None
                        and parent.tag == row_tag
                    ):
                        # Rows before an explicitly selected header are not
                        # imported; release their cell XML as the stream passes.
                        element.clear()
                    elif (
                        element.tag == row_tag
                        and parent is not None
                        and parent.tag == sheet_data_tag
                        and current_values is not None
                        and current_row_number is not None
                    ):
                        row_width = max(current_values.keys(), default=-1) + 1
                        row_values = [
                            current_values.get(index) for index in range(row_width)
                        ]
                        if raw_rows:
                            assert raw_headers is not None
                            append_data_record_at_row(current_row_number, row_values)
                        elif options["header_row"] is None and raw_headers is None:
                            if any(cell_to_text(value).strip() for value in row_values):
                                auto_header_records.append((current_row_number, row_values))
                                header_index = _auto_header_index(
                                    auto_header_records, minimum_support_rows=2
                                )
                                if header_index is not None:
                                    commit_auto_header(header_index)
                                elif len(auto_header_records) >= AUTO_HEADER_PREFIX_ROWS:
                                    fallback_index = _auto_header_index(
                                        auto_header_records, minimum_support_rows=1
                                    )
                                    commit_auto_header(fallback_index if fallback_index is not None else 0)
                        elif raw_headers is None:
                            if current_row_number == header_row:
                                raw_headers = row_values
                                last_data_row_number = current_row_number
                        elif current_row_number > header_row:
                            append_data_record_at_row(current_row_number, row_values)
                        element.clear()
                        parent.clear()
                        current_row_number = None
                        current_values = None
                    elif (
                        element.tag == row_tag
                        and parent is not None
                        and parent.tag == sheet_data_tag
                        and current_values is None
                    ):
                        element.clear()
                        parent.clear()
                        current_row_number = None

                    stack.pop()

            if options["header_row"] is None and raw_headers is None and auto_header_records:
                header_index = _auto_header_index(auto_header_records, minimum_support_rows=1)
                if header_index is None:
                    header_index = 0
                commit_auto_header(header_index)

            if preserve_source_rows:
                # Worksheet dimensions may include omitted blank <row> elements,
                # including trailing rows used by Power Query's source table.
                while last_data_row_number < declared_last_row:
                    append_data_record_at_row(last_data_row_number + 1, [])

            if formula_seen:
                notices.append("Excel formulas are not recalculated; saved cached values are imported.")
            if formula_cache_missing:
                notices.append("Some formula cells have no saved value and will import as blank.")

    except FileImportError:
        raise
    except (
        zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError,
        ValueError, IndexError, EOFError, zlib.error, NotImplementedError,
    ) as exc:
        raise FileImportError("This is not a readable Excel .xlsx/.xlsm workbook.") from exc

    if raw_headers is None:
        if options["header_row"] is None:
            raise FileImportError(f"Worksheet {sheet_name!r} has no non-empty header row.")
        raise FileImportError(f"Header row {options['header_row']} is empty or missing in worksheet {sheet_name!r}.")
    width = max(
        [
            len(raw_headers),
            data_width,
            declared_width if raw_rows else 0,
            *(len(record) for record in data_records),
        ],
        default=0,
    )
    _check_column_limit(width)
    _check_row_limit(len(data_records))
    _check_cell_limit(len(data_records), width)
    headers = (
        [f"Column{index}" for index in range(1, width + 1)]
        if raw_rows
        else _normalize_headers([cell_to_text(value) for value in raw_headers], width, power_bi_names=True)
    )
    rows = []
    for row_number, record in enumerate(data_records, 1):
        if control is not None:
            control.check_cancelled()
            if row_number % _PROGRESS_ROW_INTERVAL == 0:
                control.report(f"Preparing {row_number:,} Excel rows…")
        padded = record + [None] * (width - len(record))
        rows.append(dict(zip(headers, padded)))

    if header_row is not None and header_row > 1 and range_box is None:
        notices.insert(
            0,
            f"Using worksheet row {header_row} as column names; rows 1–{header_row - 1} are excluded from the imported table.",
        )
    normalized_options = {"sheet_name": sheet_name, "header_row": options["header_row"]}
    if range_box is not None:
        normalized_options.update(
            range_ref=options["range_ref"], range_name=options["range_name"], range_kind=options["range_kind"]
        )
    if raw_rows:
        normalized_options["raw_rows"] = True
    if raw_rows:
        notices.insert(
            0,
            "Starting with raw worksheet rows; headers are not promoted and empty rows in the declared worksheet range are preserved.",
        )
    return ImportCandidate(
        "excel",
        headers,
        rows,
        normalized_options,
        notices,
        header_row_used=header_row,
    )


def _parse_legacy_excel(
    path: Path,
    options: dict[str, Any],
    control: _ImportControl | None = None,
) -> ImportCandidate:
    """Import one worksheet from a bounded legacy BIFF `.xls` workbook."""
    xlrd, book = _open_legacy_excel(
        path, control.cancel_event if control is not None else None
    )
    try:
        requested_sheet = options["sheet_name"]
        sheet_name = requested_sheet or _recommend_legacy_excel_sheet(
            xlrd, book, control
        )
        try:
            sheet = book.sheet_by_name(sheet_name)
        except Exception as exc:
            raise FileImportError(
                f"Worksheet {sheet_name!r} was not found in {path.name}."
            ) from exc
        _check_column_limit(sheet.ncols)
        if sheet.ncols == 0:
            raise FileImportError(f"Worksheet {sheet_name!r} has no tabular columns.")

        header_row = options["header_row"]
        raw_rows = bool(options.get("raw_rows", False))
        raw_headers: list[str] | None = [] if raw_rows else None
        data_records: list[list[Any]] = []
        auto_header_records: list[tuple[int, list[Any]]] = []
        data_width = 0
        preserve_source_rows = raw_rows or options["header_row"] is not None
        last_data_row_number: int | None = 0 if raw_rows else None
        declared_rows = max(sheet.nrows, int(getattr(sheet, "_dimnrows", sheet.nrows)))
        declared_columns = max(sheet.ncols, int(getattr(sheet, "_dimncols", sheet.ncols)))
        if raw_rows:
            _check_row_limit(declared_rows)
            _check_column_limit(declared_columns)

        def append_data_record(values: list[Any]) -> None:
            nonlocal data_width
            if control is not None:
                control.check_cancelled()
            assert raw_headers is not None
            data_records.append(values)
            _check_row_limit(len(data_records))
            data_width = max(data_width, len(raw_headers), len(values))
            _check_column_limit(data_width)
            _check_cell_limit(len(data_records), data_width)
            if control is not None and len(data_records) % _PROGRESS_ROW_INTERVAL == 0:
                control.report(f"Read {len(data_records):,} Excel rows…")

        def append_data_record_at_row(row_number: int, values: list[Any]) -> None:
            nonlocal last_data_row_number
            populated = any(cell_to_text(value).strip() for value in values)
            if not preserve_source_rows and not populated:
                return
            if preserve_source_rows and last_data_row_number is not None:
                for _ in range(last_data_row_number + 1, row_number):
                    append_data_record([])
            append_data_record(values)
            if preserve_source_rows and (
                last_data_row_number is None or row_number > last_data_row_number
            ):
                last_data_row_number = row_number

        def commit_auto_header(index: int) -> None:
            nonlocal raw_headers, header_row, last_data_row_number
            header_row = auto_header_records[index][0]
            raw_headers = auto_header_records[index][1]
            last_data_row_number = header_row
            for row_number, buffered_values in auto_header_records[index + 1:]:
                append_data_record_at_row(row_number, buffered_values)
            auto_header_records.clear()

        parse_row_count = declared_rows if raw_rows else sheet.nrows
        for row_index in range(parse_row_count):
            if control is not None:
                control.check_cancelled()
                if row_index and row_index % _PROGRESS_ROW_INTERVAL == 0:
                    control.report(f"Read worksheet row {row_index:,}…")
            row_number = row_index + 1
            if header_row is not None and row_number < header_row:
                continue
            row_width = sheet.row_len(row_index) if row_index < sheet.nrows else 0
            _check_column_limit(row_width)
            values = [
                _legacy_excel_cell_value(xlrd, book, sheet, row_index, column_index)
                for column_index in range(row_width)
            ]
            is_populated = any(cell_to_text(value).strip() for value in values)
            if raw_rows:
                assert raw_headers is not None
                append_data_record_at_row(row_number, values)
            elif options["header_row"] is None and raw_headers is None:
                if not is_populated:
                    continue
                auto_header_records.append((row_number, values))
                header_index = _auto_header_index(
                    auto_header_records,
                    minimum_support_rows=2,
                )
                if header_index is not None:
                    commit_auto_header(header_index)
                elif len(auto_header_records) >= AUTO_HEADER_PREFIX_ROWS:
                    fallback_index = _auto_header_index(
                        auto_header_records,
                        minimum_support_rows=1,
                    )
                    commit_auto_header(
                        fallback_index if fallback_index is not None else 0
                    )
            elif header_row is not None and raw_headers is None:
                if row_number == header_row:
                    raw_headers = values
                    last_data_row_number = row_number
            elif raw_headers is not None and header_row is not None and row_number > header_row:
                append_data_record_at_row(row_number, values)

        if options["header_row"] is None and raw_headers is None and auto_header_records:
            header_index = _auto_header_index(
                auto_header_records,
                minimum_support_rows=1,
            )
            commit_auto_header(header_index if header_index is not None else 0)

        if raw_headers is None or (not raw_rows and not any(
            cell_to_text(value).strip() for value in raw_headers
        )):
            if options["header_row"] is None:
                raise FileImportError(f"Worksheet {sheet_name!r} has no non-empty header row.")
            raise FileImportError(
                f"Header row {options['header_row']} is empty or missing in worksheet {sheet_name!r}."
            )

        width = max([
            len(raw_headers),
            data_width,
            declared_columns if raw_rows else sheet.ncols,
            *(len(record) for record in data_records),
        ], default=0)
        _check_column_limit(width)
        _check_row_limit(len(data_records))
        _check_cell_limit(len(data_records), width)
        headers = (
            [f"Column{index}" for index in range(1, width + 1)]
            if raw_rows
            else _normalize_headers([cell_to_text(value) for value in raw_headers], width, power_bi_names=True)
        )
        rows = []
        for row_number, record in enumerate(data_records, 1):
            if control is not None:
                control.check_cancelled()
                if row_number % _PROGRESS_ROW_INTERVAL == 0:
                    control.report(f"Preparing {row_number:,} Excel rows…")
            padded = record + [None] * (width - len(record))
            rows.append(dict(zip(headers, padded)))

        notices = [
            "Formula expressions are not recalculated; saved formula results are imported when present.",
            "Date-formatted numbers use the workbook's 1900 or 1904 date system; ambiguous or invalid date serials remain numeric.",
        ]
        if header_row is not None and header_row > 1:
            notices.insert(
                0,
                f"Using worksheet row {header_row} as column names; rows 1–{header_row - 1} are excluded from the imported table.",
            )
        normalized_options = {"sheet_name": sheet_name, "header_row": options["header_row"]}
        if raw_rows:
            normalized_options["raw_rows"] = True
            notices.insert(
                0,
                "Starting with raw worksheet rows; headers are not promoted.",
            )
        return ImportCandidate(
            "excel",
            headers,
            rows,
            normalized_options,
            notices,
            header_row_used=header_row,
        )
    except FileImportError:
        raise
    except Exception as exc:
        raise FileImportError(
            f"Could not read {path.name} as a legacy Excel .xls workbook: {exc}"
        ) from exc
    finally:
        book.release_resources()


def _excel_cell_position(reference: str, fallback_column: int, fallback_row: int) -> tuple[int, int]:
    match = re.fullmatch(r"\$?([A-Z]+)\$?(\d+)", reference.upper()) if reference else None
    if not match:
        return fallback_column, fallback_row
    column = 0
    for letter in match.group(1):
        column = column * 26 + ord(letter) - ord("A") + 1
    return column - 1, int(match.group(2))


def _validate_workbook_archive(
    workbook: zipfile.ZipFile,
    display_name: str,
    control: _ImportControl | None = None,
) -> set[str]:
    infos = workbook.infolist()
    expanded_size = sum(info.file_size for info in infos)
    if expanded_size > MAX_WORKBOOK_EXPANDED_BYTES:
        raise FileImportError(
            f"The workbook expands beyond the {MAX_WORKBOOK_EXPANDED_BYTES // (1024 * 1024)} MiB workbook limit."
        )
    names = {info.filename for info in infos}
    for info in infos:
        if control is not None:
            control.check_cancelled()
        if not info.filename.casefold().endswith((".xml", ".rels")):
            continue
        if info.file_size > MAX_WORKBOOK_XML_PART_BYTES:
            raise FileImportError(
                f"Workbook part {info.filename!r} exceeds the {MAX_WORKBOOK_XML_PART_BYTES // (1024 * 1024)} MiB XML-part limit."
            )
        content = _read_zip_part_bounded(workbook, info)
        if control is not None:
            control.check_cancelled()
        _reject_unsafe_xml_markup(content, f"Workbook part {info.filename!r}")
    if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
        raise FileImportError(f"{display_name} is not a readable Excel workbook.")
    return names


def _read_zip_part_bounded(workbook: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read one workbook XML part without trusting its declared uncompressed size."""
    if info.file_size > MAX_WORKBOOK_XML_PART_BYTES:
        raise FileImportError(
            f"Workbook part {info.filename!r} exceeds the {MAX_WORKBOOK_XML_PART_BYTES // (1024 * 1024)} MiB XML-part limit."
        )
    with workbook.open(info) as stream:
        content = stream.read(MAX_WORKBOOK_XML_PART_BYTES + 1)
    if len(content) > MAX_WORKBOOK_XML_PART_BYTES:
        raise FileImportError(
            f"Workbook part {info.filename!r} exceeds the {MAX_WORKBOOK_XML_PART_BYTES // (1024 * 1024)} MiB XML-part limit."
        )
    return content


class _TimeStyles(set):
    """Styles that carry a time part. ``with_date`` (UX4.2, rules 2) holds the ones that also carry a calendar part."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.with_date: set[int] = set()


def _read_excel_styles(
    workbook: zipfile.ZipFile,
    main_ns: str,
    names: set[str],
    control: _ImportControl | None = None,
) -> tuple[set[int], set[int]]:
    if "xl/styles.xml" not in names:
        return set(), set()
    if control is not None:
        control.check_cancelled()
    root = ElementTree.fromstring(workbook.read("xl/styles.xml"))
    if control is not None:
        control.check_cancelled()
    custom_formats = {
        int(item.attrib["numFmtId"]): item.attrib.get("formatCode", "")
        for item in root.findall(f"{main_ns}numFmts/{main_ns}numFmt")
        if "numFmtId" in item.attrib
    }
    cell_xfs = root.find(f"{main_ns}cellXfs")
    if cell_xfs is None:
        return set(), set()

    date_styles: set[int] = set()
    time_styles: set[int] = _TimeStyles()
    built_in_dates = set(range(14, 23)) | {45, 46, 47}
    built_in_times = {18, 19, 20, 21, 45, 46, 47}
    for style_index, style in enumerate(cell_xfs):
        if control is not None:
            control.check_cancelled()
        number_format = int(style.attrib.get("numFmtId", "0"))
        format_code = custom_formats.get(number_format, "")
        is_elapsed_time = re.search(r"\[(?:h+|m+|s+)\]", format_code, re.IGNORECASE) is not None
        normalized = re.sub(r'"[^"]*"|\\.|\[[^]]+\]', "", format_code).casefold()
        has_calendar_part = any(char in normalized for char in "yd")
        has_clock_part = any(char in normalized for char in "hs")
        is_temporal = not is_elapsed_time and (
            number_format in built_in_dates
            or any(char in normalized for char in "ymdhs")
        )
        if is_temporal:
            date_styles.add(style_index)
            if number_format in built_in_times or (has_clock_part and not has_calendar_part):
                time_styles.add(style_index)
            elif has_clock_part and has_calendar_part and _IMPORT_RULES.get() >= IMPORT_RULES_CURRENT:
                # UX4.2 DT-013 (rules 2): a cell formatted with a date AND a time holds a date-time; under rules 1 the time was dropped.
                time_styles.add(style_index)
                time_styles.with_date.add(style_index)
    return date_styles, time_styles


def _excel_cell_text(
    cell: ElementTree.Element,
    shared_strings: list[str],
    date_styles: set[int],
    time_styles: set[int],
    date_1904: bool,
    main_ns: str,
) -> str:
    cell_type = cell.attrib.get("t", "")
    try:
        style_index = int(cell.attrib.get("s", "0"))
    except ValueError:
        style_index = 0
    if cell_type == "inlineStr":
        inline = cell.find(f"{main_ns}is")
        text = "".join(item.text or "" for item in inline.iter(f"{main_ns}t")) if inline is not None else ""
        return _decode_excel_xstring(text)

    value = cell.find(f"{main_ns}v")
    raw = value.text if value is not None and value.text is not None else ""
    if cell_type == "s":
        try:
            shared_string_index = int(raw)
            if shared_string_index < 0:
                raise IndexError
            return shared_strings[shared_string_index]
        except (ValueError, IndexError) as exc:
            reference = cell.attrib.get("r", "unknown")
            raise FileImportError(
                f"Excel cell {reference} points to an invalid shared-string entry."
            ) from exc
    if cell_type == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if cell_type == "str":
        return _decode_excel_xstring(raw)
    if cell_type == "e" or not raw:
        return raw
    if style_index in date_styles:
        try:
            serial = Decimal(raw)
            epoch = datetime(1904, 1, 1) if date_1904 else datetime(1899, 12, 30)
            value_as_date = epoch + timedelta(days=float(serial))
            if style_index in time_styles:
                return value_as_date.isoformat(sep=" ", timespec="seconds")
            return value_as_date.date().isoformat()
        except (ArithmeticError, ValueError, OverflowError):
            return raw
    try:
        number = Decimal(raw)
        return str(number.quantize(Decimal(1))) if number == number.to_integral_value() else format(number.normalize(), "f")
    except (ArithmeticError, ValueError):
        return raw


def _excel_cell_value(
    cell: ElementTree.Element,
    shared_strings: list[str],
    date_styles: set[int],
    time_styles: set[int],
    date_1904: bool,
    main_ns: str,
) -> Any:
    cell_type = cell.attrib.get("t", "")
    try:
        style_index = int(cell.attrib.get("s", "0"))
    except ValueError:
        style_index = 0
    if cell_type == "inlineStr":
        inline = cell.find(f"{main_ns}is")
        text = "" if inline is None else "".join(
            item.text or "" for item in inline.iter(f"{main_ns}t")
        )
        return _decode_excel_xstring(text)

    value = cell.find(f"{main_ns}v")
    if value is None or value.text is None:
        return None
    raw = value.text
    if cell_type == "s":
        try:
            shared_string_index = int(raw)
            if shared_string_index < 0:
                raise IndexError
            return shared_strings[shared_string_index]
        except (ValueError, IndexError) as exc:
            reference = cell.attrib.get("r", "unknown")
            raise FileImportError(
                f"Excel cell {reference} points to an invalid shared-string entry."
            ) from exc
    if cell_type == "b":
        if raw not in {"0", "1"}:
            raise FileImportError(
                f"Excel cell {cell.attrib.get('r', 'unknown')} has an invalid Boolean value."
            )
        return raw == "1"
    if cell_type == "e":
        return PowerQueryCellError("Expression.Error", raw or "Excel cell error")
    if cell_type in {"str", "d"}:
        if cell_type == "str":
            return _decode_excel_xstring(raw)
        if cell_type == "d":
            try:
                parsed_datetime = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                try:
                    return date.fromisoformat(raw)
                except ValueError:
                    raise FileImportError(
                        f"Excel cell {cell.attrib.get('r', 'unknown')} has an invalid date value."
                    ) from None
            return parsed_datetime
        return raw

    try:
        number = Decimal(raw)
    except (ArithmeticError, ValueError) as exc:
        raise FileImportError(
            f"Excel cell {cell.attrib.get('r', 'unknown')} has an invalid numeric value."
        ) from exc
    if not number.is_finite():
        raise FileImportError(
            f"Excel cell {cell.attrib.get('r', 'unknown')} has a non-finite numeric value."
        )
    if style_index in date_styles:
        try:
            epoch = datetime(1904, 1, 1) if date_1904 else datetime(1899, 12, 30)
            parsed = epoch + timedelta(days=float(number))
            if style_index in time_styles:
                if style_index in getattr(time_styles, "with_date", ()):
                    # UX4.2 DT-013 (rules 2): a serial is a float, so 09:30:15 reads as 09:30:14.999999; keep milliseconds (a guess: not measured).
                    nearest_ms = parsed + timedelta(microseconds=500)
                    return nearest_ms.replace(microsecond=nearest_ms.microsecond // 1000 * 1000)
                if Decimal(0) <= number < Decimal(1):
                    return datetime_time(
                        parsed.hour, parsed.minute, parsed.second, parsed.microsecond
                    )
                return parsed
            return parsed.date()
        except (ArithmeticError, ValueError, OverflowError):
            # Invalid/ambiguous serials remain the original numeric value.
            pass
    if number == number.to_integral_value():
        return int(number)
    # Excel stores IEEE doubles and writes 17 digits (66.15 as 66.150000000000006); Power Query
    # reads the double, so keep its shortest round-trip text instead of the file's raw digits.
    try:
        return Decimal(repr(float(number)))
    except OverflowError:
        return number


def _normalize_headers(
    raw_headers: list[str], width: int, *, power_bi_names: bool = False, rules: int | None = None,
) -> list[str]:
    """Header names of a parsed file. ``power_bi_names`` (CSV and Excel imports, UX3.1): a blank header is ``Column2``
    (user's Power BI screens, briefs/UX1_7_import_steps_survey.md: "the nulls became Column2.."; from docs, not measured).
    The other file kinds keep ``Column 2``. A repeated header is ``Name_2`` for every file kind (fix37 behaviour; the
    Power BI name of a repeated import header is not measured, see docs/audits/ux3-data-transfer-gaps.md DT-006).
    UX4.1 rules 2 (``rules``, else the import in progress): ``Name``, ``Name_1``, ``Name_2``, the answer of
    Table.PromoteHeaders (tests/pq_promote_headers_answers.json h0128: ``a``, ``a_1``), for CSV and Excel only."""
    _check_column_limit(width)
    if rules is None:
        rules = _IMPORT_RULES.get()
    first_suffix = 1 if (rules >= IMPORT_RULES_CURRENT and power_bi_names) else 2
    headers: list[str] = []
    used: set[str] = set()
    for index in range(width):
        value = raw_headers[index] if index < len(raw_headers) else ""
        base = value.strip() or (f"Column{index + 1}" if power_bi_names else f"Column {index + 1}")
        name = base
        suffix = first_suffix
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        headers.append(name)
    return headers


def normalize_promoted_headers(
    raw_headers: list[str], width: int, rules: int | None = None, *, keep_spaces: bool = False,
) -> list[str]:
    """Normalize names promoted from the first data row.

    Rules 1 (``rules``, else the import in progress): Power Query disambiguates duplicate promoted names with a dot and
    a one-based suffix (``Name.1``). Rules 2 (UX4.1): ``Name_1``, the measured answer of Table.PromoteHeaders
    (tests/pq_promote_headers_answers.json h0128), the same names Load gives. A blank (null) name is ``Column`` plus its position with
    no space, ``Column2`` (UX3.1; user's Power BI screens, from docs, not measured).
    """
    _check_column_limit(width)
    if rules is None:
        rules = _IMPORT_RULES.get()
    joiner = "_" if rules >= IMPORT_RULES_CURRENT else "."
    headers: list[str] = []
    used: set[str] = set()
    for index in range(width):
        value = raw_headers[index] if index < len(raw_headers) else ""
        # OI-331: a promoted name keeps its spaces (h0004); only steps that ask for it, so saved steps keep their names.
        base = (value if keep_spaces and value.strip() else value.strip()) or f"Column{index + 1}"
        name = base
        suffix = 1
        while name in used:
            name = f"{base}{joiner}{suffix}"
            suffix += 1
        used.add(name)
        headers.append(name)
    return headers


def _is_empty_record(record: list[str]) -> bool:
    return not record or (len(record) == 1 and record[0] == "") or not any(value != "" for value in record)


def _check_row_limit(count: int) -> None:
    if count > MAX_DATA_ROWS:
        raise ImportLimitError(
            f"The file exceeds the {MAX_DATA_ROWS:,}-row import limit.", limit_kind="rows"
        )


def _check_column_limit(count: int) -> None:
    if count > MAX_COLUMNS:
        raise FileImportError(f"The file exceeds the {MAX_COLUMNS}-column import limit.")


def _check_cell_limit(row_count: int, column_count: int) -> None:
    if row_count * column_count > MAX_CELLS:
        raise ImportLimitError(
            f"The file exceeds the {MAX_CELLS:,}-cell import limit.", limit_kind="cells"
        )
