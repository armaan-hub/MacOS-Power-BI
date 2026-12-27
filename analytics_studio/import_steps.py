"""UX2.3: the steps and display rows a Transform Data import of an Excel sheet or a CSV file starts with.

Power BI shows Source, Navigation (Excel only), Promoted Headers and Changed Type for such an import. Here
Promoted Headers and Changed Type are stored steps; Source and Navigation are read-only rows generated from the
source record (they are never stored). The raw rows the first two show are the file as read without headers.
"""
from __future__ import annotations

from typing import Any

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import (
    TransformationError,
    apply_transformations,
    date_rules,
    infer_column_types,
    source_column_types,
)

SOURCE_ROW_NAME = "Source"
NAVIGATION_ROW_NAME = "Navigation"
IMPORT_STEPS_KINDS = frozenset({"parquet", "json", "xml", "sqlite"})
GENERATED_ROW_TOOLTIP = (
    "Generated from the data source. It cannot be deleted, renamed or moved."
)
_CSV_CODE_PAGES = {
    "utf-8": 65001, "utf-8-sig": 65001, "utf8": 65001, "utf-16": 1200, "utf-16-le": 1200,
    "utf-16-be": 1201, "cp1252": 1252, "windows-1252": 1252, "latin-1": 28591,
    "iso-8859-1": 28591, "ascii": 20127,
}


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value == "")


def default_import_steps(raw: ImportCandidate) -> list[dict[str, Any]]:
    """Promoted Headers, then one Changed Type for every column, for a raw (header-less) candidate.

    The types come from ``infer_column_types`` on the promoted rows; a column with no value gets ``any``.
    A table that cannot be promoted (no data row, or an error in the first row) gets no steps."""
    try:
        promoted = apply_transformations(
            raw, [{"op": "promote_headers"}], initial_types=source_column_types(raw)
        )
    except TransformationError:
        return []
    steps: list[dict[str, Any]] = [{"op": "promote_headers"}]
    if not promoted.headers:
        return steps
    with date_rules(raw.options):  # OI-568
        inferred = infer_column_types(promoted.headers, promoted.rows, import_rules=raw.import_rules)
    pairs = [
        [
            header,
            "any" if all(_is_blank(row.get(header)) for row in promoted.rows)
            else inferred.get(header, "text"),
        ]
        for header in promoted.headers
    ]
    steps.append({"op": "transform_column_types", "columns": pairs})
    return steps


def _m_text(value: Any) -> str:
    from analytics_studio.power_query_m import _m_string  # local: power_query_m imports many modules

    return _m_string(str(value))


def import_display_rows(source_record: Any) -> list[tuple[str, str]]:
    """The generated read-only rows (name, M expression) a source shows before its stored steps; none for other sources.

    An Excel source read as raw worksheet rows shows Source and Navigation; a CSV source read without a header row
    shows Source. Sources loaded with a header row keep the plain list."""
    if not isinstance(source_record, dict):
        return []
    path = str(source_record.get("path", "")).strip()
    options = source_record.get("parser_options")
    if not path or not isinstance(options, dict):
        return []
    kind = source_record.get("kind")
    if kind == "excel" and options.get("raw_rows") is True:
        sheet = str(options.get("sheet_name", "")).strip()
        rows = [(
            SOURCE_ROW_NAME,
            f"Excel.Workbook(File.Contents({_m_text(path)}), null, true)",
        )]
        if sheet:
            rows.append((
                NAVIGATION_ROW_NAME,
                f'Source{{[Item={_m_text(sheet)},Kind="Sheet"]}}[Data]',
            ))
        return rows
    if kind in IMPORT_STEPS_KINDS and source_record.get("import_steps") is True:
        # UX6.4 DT-020: a new Parquet, JSON, XML or SQLite import starts with Source and Navigation, as Power BI shows them
        # (the M text is from docs, not measured). A saved query without the key keeps its list.
        location = f"File.Contents({_m_text(path)})"
        if kind == "parquet":
            return [(SOURCE_ROW_NAME, f"Parquet.Document({location})"), (NAVIGATION_ROW_NAME, "Source")]
        if kind == "json":
            return [(SOURCE_ROW_NAME, f"Json.Document({location})"), (NAVIGATION_ROW_NAME, "Table.FromRecords(Source)")]
        if kind == "xml":
            return [(SOURCE_ROW_NAME, f"Xml.Tables({location})"), (NAVIGATION_ROW_NAME, "Source{0}[Table]")]
        table = str(options.get("table_name") or "").strip()
        rows = [(SOURCE_ROW_NAME, f"Sqlite.Database({location}, [CreateNavigationProperties=true])")]
        if table:
            rows.append((NAVIGATION_ROW_NAME, f'Source{{[Name={_m_text(table)},Kind="Table"]}}[Data]'))
        return rows
    if kind == "csv" and options.get("has_header") is False:
        delimiter = str(options.get("delimiter", ","))
        code_page = _CSV_CODE_PAGES.get(str(options.get("encoding", "utf-8-sig")).lower(), 65001)
        return [(
            SOURCE_ROW_NAME,
            f"Csv.Document(File.Contents({_m_text(path)}),"
            f"[Delimiter={_m_text(delimiter)}, Encoding={code_page}])",
        )]
    return []
