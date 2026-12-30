"""Versioned, human-readable project files and crash-safe persistence."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any
from uuid import uuid4

from analytics_studio import analytics_lines, bookmarks, drill_through, report_buttons, tooltip_pages


FORMAT_ID = "com.analytics-studio.project"
FORMAT_VERSION = 95  # the version new and unformatted projects are written at
MAX_FORMAT_VERSION = 101  # the newest version this build reads (99: import rules 2; 100: conditional formats; 101: failed marks)
MAX_IMPORT_RULES = 2  # UX4.1: the newest import-rules version a source may carry (a source without the key is rules 1)
IMPORT_RULES_SOURCE_KINDS = {"csv", "excel", "json", "xml", "parquet", "sqlite"}
MAX_M_SCRIPT_LENGTH = 32_000
# Large-data store settings on a csv/parquet source (format v85). Local copies:
# importing analytics_studio.store here would create an import cycle.
STORE_SOURCE_KINDS = {"csv", "parquet"}
STORE_PHYSICAL_TYPES = ("whole", "decimal", "fixed", "datetime", "text", "boolean")
STORE_MAX_HEADERS = 512
STORE_REQUIRED_KEYS = (
    "table", "row_count", "headers", "physical_types", "source_id",
    "data_file", "fingerprint", "generation", "duckdb_version",
)
STORE_OPTIONAL_KEYS = ("column_types", "notices", "source_arrow_types", "derived")
STORE_ALLOWED_KEYS = frozenset(STORE_REQUIRED_KEYS + STORE_OPTIONAL_KEYS)
STORE_FINGERPRINT_KEYS = ("size", "mtime_ns", "head_tail_sha256")
# Derived-table record on a csv store source (format v86). The op names and fields are a local
# copy of analytics_studio.store.pq_plan (importing the store here would create an import cycle);
# a test compares this copy with the engine's table.
STORE_DERIVED_KEYS = frozenset(
    ("raw_table", "raw_headers", "raw_physical_types", "raw_row_count", "steps")
)
STORE_DERIVED_STEP_FIELDS: dict[str, frozenset[str]] = {
    "rename_column": frozenset(("op", "column", "new_name")),
    "remove_column": frozenset(("op", "column")),
    "keep_columns": frozenset(("op", "columns")),
    "reorder_columns": frozenset(("op", "columns")),
    "duplicate_column": frozenset(("op", "column", "new_name")),
    "keep_top_rows": frozenset(("op", "count")),
    "remove_top_rows": frozenset(("op", "count")),
    # Value steps (format v88). The shapes are the engine's own step shapes for the six store-planned operations:
    # remove_duplicates lists "columns" only when it does not use every column (see the optional table below);
    # replace_value never lists "replacer" (a whole-cell replacement), filter_rows never lists "parameter".
    "filter_rows": frozenset(("op", "column", "operator", "value")),
    "remove_duplicates": frozenset(("op",)),
    "remove_blank_rows": frozenset(("op",)),
    "trim_text": frozenset(("op", "column")),
    "clean_text": frozenset(("op", "column")),
    "replace_value": frozenset(("op", "column", "value", "replacement")),
    # Sort step (format v90): the engine's own step shape; direction is "asc" or "desc".
    "sort_rows": frozenset(("op", "column", "direction")),
    # Convert step (format v92): the engine's own step shape; only the type "text" is stored for now.
    "convert_type": frozenset(("op", "column", "type")),
    # Fill steps: the engine's own step shape.
    "fill_down": frozenset(("op", "columns")),
    "fill_up": frozenset(("op", "columns")),
}
# Fields a step may add to its required fields (the engine omits "columns" when remove_duplicates uses every column).
STORE_DERIVED_OPTIONAL_STEP_FIELDS: dict[str, frozenset[str]] = {
    "remove_duplicates": frozenset(("columns",)),
    "convert_type": frozenset(("cells",)),  # OI-626: the mark pbi_text of a Change Type to Text added from UX28 on
}
# The twelve text operators of a saved filter_rows step and the four that take no comparison value: local copies of
# pq_plan.TEXT_FILTER_OPERATORS and the matching part of transformations.FILTER_OPERATORS_WITHOUT_VALUE (same
# import-cycle reason as above; a test compares them).
STORE_TEXT_FILTER_OPERATORS = (
    "equals",
    "not_equals",
    "contains",
    "does_not_contain",
    "begins_with",
    "does_not_begin_with",
    "ends_with",
    "does_not_end_with",
    "is_blank",
    "is_not_blank",
    "is_null",
    "is_not_null",
)
# The two date operators that take no value are in the same set (v91): the dialog hides the value field for them and the
# validator needs the empty text.
STORE_FILTER_OPERATORS_WITHOUT_VALUE = frozenset(
    ("is_blank", "is_not_blank", "is_null", "is_not_null", "is_earliest", "is_latest")
)
# The four numeric comparisons of a saved filter_rows step (v89), a SEPARATE set from the twelve text operators: a local
# copy of pq_plan.NUMERIC_FILTER_OPERATORS (same import-cycle reason; a test compares them). They always carry a value
# that the engine's number reader accepts.
STORE_NUMERIC_FILTER_OPERATORS = ("greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal")
# The six date operators of a saved filter_rows step (v91): a local copy of pq_plan.DATE_FILTER_OPERATORS (same import-cycle
# reason; a test compares them). The first four carry a value that the engine's own date reader accepts; the last two
# (is_earliest, is_latest) carry none.
STORE_DATE_FILTER_OPERATORS = (
    "date_before", "date_after", "date_on_or_after", "date_on_or_before", "is_earliest", "is_latest",
)
STORE_DATE_VALUE_OPERATORS = STORE_DATE_FILTER_OPERATORS[:4]
# The two directions of a saved sort_rows step (v90): the exact spellings the engine's step validator accepts.
STORE_SORT_DIRECTIONS = ("asc", "desc")
# The column types a saved convert_type step may name (v92: text; v93: the four more the store converts exactly): the
# exact spellings the engine accepts. "number" (an alias the controller never records: it stores the type the user
# picked), "any" and "time" are refused by name in the validator until the store can convert to them.
STORE_CONVERT_TYPES = ("text", "date", "datetime", "whole_number", "decimal_number", "boolean", "duration")
STORE_CONVERT_TYPES_NOT_STORED = ("time", "fixed_decimal", "percentage")  # UX7.3 C: the engine knows the last two; store tables refuse them in words
# The largest count of a Keep top rows or Remove top rows step: the store's row limit (a local copy for the same
# import-cycle reason; a test compares it with pq_plan.STORE_MAX_ROWS).
STORE_DERIVED_MAX_STEP_COUNT = 1_000_000
# The most steps one derived record may list (the same bound as a saved transformation sequence).
STORE_DERIVED_MAX_STEPS = 256
REPORT_THEMES = {
    "Default": {"primary": "#0078D4", "secondary": "#107C71"},
    "Executive": {"primary": "#00188F", "secondary": "#252423"},
    "High Contrast": {"primary": "#FFFF00", "secondary": "#00FFFF"},
    "Sunset": {"primary": "#D83B01", "secondary": "#FF8C00"},
}
SUPPORTED_VIEWS = {"Report", "Data", "Model"}
SUPPORTED_FILE_KINDS = {"csv", "excel", "json", "xml", "parquet", "sqlite"}
REPORT_FILTER_OPERATORS = {
    "equals", "not_equals", "contains", "does_not_contain",
    "begins_with", "does_not_begin_with", "ends_with", "does_not_end_with",
    "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal",
    "is_blank", "is_not_blank", "is_any_of", "is_none_of", "relative_date",
    "relative_time", "top_n",
}
REPORT_FILTER_MULTI_VALUE_OPERATORS = {"is_any_of", "is_none_of"}
REPORT_FILTER_RELATIVE_DATE_UNITS = {
    "days", "weeks", "calendar_weeks", "months", "calendar_months",
    "years", "calendar_years",
}
REPORT_FILTER_RELATIVE_TIME_UNITS = {"minutes", "hours"}
REPORT_FILTER_OPERATORS_WITHOUT_VALUE = {"is_blank", "is_not_blank"}
REPORT_FILTER_OPERATORS_REQUIRING_VALUE = REPORT_FILTER_OPERATORS - {
    "equals", "not_equals", "relative_date", "relative_time", "top_n",
    *REPORT_FILTER_OPERATORS_WITHOUT_VALUE,
}


class ProjectFileError(Exception):
    """A project file is unreadable or does not match its documented schema."""


class UnsupportedProjectVersion(ProjectFileError):
    """The project was written by a format version this app cannot read."""


# OI-136 (d): every visual type this version writes or offers
_VISUAL_TYPES = frozenset(
    "area area100 azureMaps bar bar100 button card column column100 decomposition donut filledMap funnel gauge image keyInfluencers kpi line lineClusteredColumn lineStackedColumn map matrix moreVisuals multiCard multiRowCard navigator paginated pie pythonScript qa quickVisual ribbon rScript scatter scorecard shape shapeMap slicer smartVisual stackedArea stackedBar stackedColumn table text_box treemap visualFilter waterfall".split()
)


def _validate_report_filters(filters: Any, *, scope_name: str, visual: bool = False) -> None:
    if not isinstance(filters, list) or len(filters) > 256:
        raise ProjectFileError(
            f"The {scope_name} filter collection must be a list of at most 256 filters."
        )
    field_keys: set[tuple[str, ...]] = set()
    required = {"table_id", "column", "clauses", "logic"}
    if visual:
        required.add("visual_name")
    for report_filter in filters:
        if not isinstance(report_filter, dict) or set(report_filter) != required:
            fields = ", ".join(sorted(required))
            raise ProjectFileError(
                f"Each {scope_name} filter must define only {fields}."
            )
        table_id = report_filter.get("table_id")
        column = report_filter.get("column")
        if not isinstance(table_id, str) or not table_id.strip():
            raise ProjectFileError(f"A {scope_name} filter needs a non-empty table_id.")
        if not isinstance(column, str) or not column.strip():
            raise ProjectFileError(f"A {scope_name} filter needs a non-empty column name.")
        visual_name = report_filter.get("visual_name") if visual else None
        if visual and (not isinstance(visual_name, str) or not visual_name.strip()):
            raise ProjectFileError("A visual filter needs a non-empty visual_name.")
        field_key = (visual_name, table_id, column) if visual else (table_id, column)
        if field_key in field_keys:
            raise ProjectFileError(
                f"A report {scope_name} filter collection cannot filter the same table column more than once."
            )
        field_keys.add(field_key)

        clauses = report_filter.get("clauses")
        if not isinstance(clauses, list) or not 1 <= len(clauses) <= 2:
            raise ProjectFileError(
                f"A {scope_name} filter needs one or two condition clauses."
        )
        has_relative_date = False
        has_relative_time = False
        has_top_n = False
        for clause in clauses:
            if not isinstance(clause, dict) or not isinstance(clause.get("operator"), str):
                raise ProjectFileError(f"A {scope_name} filter contains an invalid condition.")
            operator = clause["operator"]
            if operator not in REPORT_FILTER_OPERATORS:
                raise ProjectFileError(f"A {scope_name} filter contains an invalid condition.")
            if operator in REPORT_FILTER_MULTI_VALUE_OPERATORS:
                values = clause.get("values")
                if (
                    set(clause) != {"operator", "values"}
                    or not isinstance(values, list)
                    or not 1 <= len(values) <= 1000
                    or any(not isinstance(item, str) for item in values)
                    or len(set(values)) != len(values)
                ):
                    raise ProjectFileError(
                        f"The {operator} condition needs 1–1000 distinct text values."
                    )
                continue
            if operator == "relative_date":
                rule = clause
                if (
                    set(rule) != {
                        "operator", "direction", "count", "unit", "include_today"
                    }
                    or not isinstance(rule.get("direction"), str)
                    or rule["direction"] not in {"last", "this", "next"}
                    or type(rule.get("count")) is not int
                    or not 1 <= rule["count"] <= 1000
                    or (rule["direction"] == "this" and rule["count"] != 1)
                    or not isinstance(rule.get("unit"), str)
                    or rule["unit"] not in REPORT_FILTER_RELATIVE_DATE_UNITS
                    or not isinstance(rule.get("include_today"), bool)
                ):
                    raise ProjectFileError(
                        "A relative-date condition needs a direction, count, date unit, and include_today setting."
                    )
                has_relative_date = True
                continue
            if operator == "relative_time":
                rule = clause
                if (
                    set(rule) != {"operator", "direction", "count", "unit"}
                    or not isinstance(rule.get("direction"), str)
                    or rule["direction"] not in {"last", "this", "next"}
                    or type(rule.get("count")) is not int
                    or not 1 <= rule["count"] <= 1000
                    or (rule["direction"] == "this" and rule["count"] != 1)
                    or not isinstance(rule.get("unit"), str)
                    or rule["unit"] not in REPORT_FILTER_RELATIVE_TIME_UNITS
                ):
                    raise ProjectFileError(
                        "A relative-time condition needs a direction, count, and minute/hour unit."
                    )
                has_relative_time = True
                continue
            if operator == "top_n":
                rule = clause
                order_by = rule.get("order_by")
                if (
                    not visual
                    or set(rule) != {"operator", "direction", "count", "order_by"}
                    or not isinstance(rule.get("direction"), str)
                    or rule["direction"] not in {"top", "bottom"}
                    or type(rule.get("count")) is not int
                    or not 1 <= rule["count"] <= 1000
                    or not isinstance(order_by, dict)
                    or set(order_by) != {"table_id", "column"}
                    or not isinstance(order_by.get("table_id"), str)
                    or not order_by["table_id"].strip()
                    or not isinstance(order_by.get("column"), str)
                    or not order_by["column"].strip()
                ):
                    raise ProjectFileError(
                        "A Top N condition needs a visual scope, Top/Bottom, an item count, and an order-by field."
                    )
                has_top_n = True
                continue
            if set(clause) != {"operator", "value"} or not isinstance(clause.get("value"), str):
                raise ProjectFileError(f"A {scope_name} filter contains an invalid condition.")
            if (
                clause["operator"] in REPORT_FILTER_OPERATORS_WITHOUT_VALUE
                and clause["value"]
            ):
                raise ProjectFileError(
                    f"The {clause['operator']} condition does not take a comparison value."
                )
            if (
                clause["operator"] in REPORT_FILTER_OPERATORS_REQUIRING_VALUE
                and not clause["value"]
            ):
                raise ProjectFileError(
                    f"The {clause['operator']} condition needs a comparison value."
                )
        if has_relative_date and len(clauses) != 1:
            raise ProjectFileError("A relative-date filter must be the only condition for its field.")
        if has_relative_time and len(clauses) != 1:
            raise ProjectFileError("A relative-time filter must be the only condition for its field.")
        if has_top_n and len(clauses) != 1:
            raise ProjectFileError("A Top N filter must be the only condition for its field.")
        logic = report_filter.get("logic")
        if (
            not isinstance(logic, str)
            or logic not in {"and", "or"}
            or (len(clauses) == 1 and logic != "and")
        ):
            raise ProjectFileError(
                f"A {scope_name} filter condition join must be 'and' or 'or'."
            )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_project(name: str = "Untitled Project") -> dict[str, Any]:
    page_id = str(uuid4())
    now = utc_now()
    return {
        "format": FORMAT_ID,
        "format_version": FORMAT_VERSION,
        "project_id": str(uuid4()),
        "name": name,
        "created_at": now,
        "modified_at": now,
        "active_view": "Report",
        "active_source_id": None,
        "data_sources": [],
        "query_parameters": [],
        "query_functions": [],
        "report": {
            "theme": "Default",
            "filters": [],
            "pages": [{
                "id": page_id,
                "name": "Overview",
                "visuals": [],
                "filters": [],
                "visual_filters": [],
                "visual_interactions": [],
            }],
            "active_page_id": page_id,
            "chart_types": {"monthly": "column", "region": "bar"},
        },
        "model": {"tables": [], "relationships": [], "measures": []},
    }


STORE_MAX_INTEGER = 2**63 - 1
_ASCII_UPPER_TO_LOWER = {code: code + 32 for code in range(ord("A"), ord("Z") + 1)}


def _is_whole_number(value: Any, minimum: int) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and minimum <= value <= STORE_MAX_INTEGER
    )


def _is_sha256_hex(value: Any) -> bool:
    # Lowercase only: the store writes hexdigest() and compares by string equality.
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _ascii_fold(name: str) -> str:
    # Matches the store's ASCII-only case rule. str.lower() would also fold non-ASCII letters.
    return name.translate(_ASCII_UPPER_TO_LOWER)


def _validate_store_source(source: dict[str, Any]) -> None:
    """Validate the optional large-data store settings of a source (format v85)."""
    source_id = source.get("id")
    if source.get("kind") not in STORE_SOURCE_KINDS:
        raise ProjectFileError(
            f"Only CSV and Parquet data sources can use large-data store settings ({source_id!r})."
        )

    def fail(detail: str) -> ProjectFileError:
        return ProjectFileError(f"The large-data store settings for {source_id!r} {detail}")

    store = source["store"]
    if not isinstance(store, dict):
        raise fail("must be a JSON object.")
    for key in store:
        if key not in STORE_ALLOWED_KEYS:
            raise fail(f"contain an unknown key {key!r}.")
    for key in STORE_REQUIRED_KEYS:
        if key not in store:
            raise fail(f"need the {key!r} field.")

    if not isinstance(store["table"], str) or not store["table"].strip():
        raise fail("need a non-empty 'table' name.")
    if not _is_whole_number(store["row_count"], 0):
        raise fail("need a row_count that is a whole number of at least 0.")

    headers = store["headers"]
    if not isinstance(headers, list) or len(headers) > STORE_MAX_HEADERS:
        raise fail(f"need a headers list of at most {STORE_MAX_HEADERS} names.")
    if any(not isinstance(header, str) or not header.strip() for header in headers):
        raise fail("need every header to be a non-empty text name.")
    if len({_ascii_fold(header) for header in headers}) != len(headers):
        raise fail("need unique header names; names that differ only by ASCII letter case are the same name.")

    physical_types = store["physical_types"]
    if not isinstance(physical_types, list) or len(physical_types) != len(headers):
        raise fail("need a physical_types list with one entry per header.")
    if any(item not in STORE_PHYSICAL_TYPES for item in physical_types):
        raise fail(f"need physical_types from {', '.join(STORE_PHYSICAL_TYPES)}.")

    if "column_types" in store:
        column_types = store["column_types"]
        if not isinstance(column_types, dict) or not all(
            isinstance(name, str) and isinstance(app_type, str)
            for name, app_type in column_types.items()
        ):
            raise fail("need column_types to map header names to type names.")

    if not isinstance(store["source_id"], str) or not store["source_id"].strip():
        raise fail("need a non-empty source_id.")

    data_file = store["data_file"]
    if (
        not isinstance(data_file, str)
        or not data_file.strip()
        or "/" in data_file
        or "\\" in data_file
        or ".." in data_file
        or "\x00" in data_file
    ):
        raise fail("need data_file to be a bare file name with no folder parts.")

    fingerprint = store["fingerprint"]
    if not isinstance(fingerprint, dict):
        raise fail("need a fingerprint object.")
    for key in fingerprint:
        if key not in STORE_FINGERPRINT_KEYS:
            raise fail(f"contain an unknown fingerprint key {key!r}.")
    for key in STORE_FINGERPRINT_KEYS:
        if key not in fingerprint:
            raise fail(f"need the fingerprint {key!r} field.")
    if not _is_whole_number(fingerprint["size"], 0) or not _is_whole_number(fingerprint["mtime_ns"], 0):
        raise fail("need fingerprint size and mtime_ns to be whole numbers of at least 0.")
    if not _is_sha256_hex(fingerprint["head_tail_sha256"]):
        raise fail("need fingerprint head_tail_sha256 to be 64 hexadecimal characters.")

    if not _is_whole_number(store["generation"], 1):
        raise fail("need a generation that is a whole number of at least 1.")
    if not isinstance(store["duckdb_version"], str) or not store["duckdb_version"].strip():
        raise fail("need a non-empty duckdb_version.")

    if "notices" in store:
        notices = store["notices"]
        if not isinstance(notices, list) or any(not isinstance(item, str) for item in notices):
            raise fail("need notices to be a list of text.")
    if "source_arrow_types" in store:
        arrow_types = store["source_arrow_types"]
        if (
            not isinstance(arrow_types, list)
            or len(arrow_types) != len(headers)
            or any(not isinstance(item, str) for item in arrow_types)
        ):
            raise fail("need source_arrow_types to be a text list with one entry per header.")

    if "derived" in store:
        _validate_store_derived(source, store, fail)

    # The rows live in the store file, so the saved source must not carry rows or steps.
    if "rows" in source:
        raise ProjectFileError(
            f"A store-backed data source must not contain rows ({source_id!r})."
        )
    if "transform_steps" in source and source["transform_steps"] != []:
        raise ProjectFileError(
            f"A store-backed data source must not have transform steps ({source_id!r})."
        )
    if not isinstance(source.get("path"), str) or not source["path"].strip():
        raise ProjectFileError(
            f"A store-backed data source needs a non-empty 'path' field ({source_id!r})."
        )


def store_derived_step_fields_valid(op: str, keys: Any) -> bool:
    """True when ``keys`` (the key names of a step) are exactly the required fields of ``op`` plus any of its optional
    fields. Callers have already checked that ``op`` is in STORE_DERIVED_STEP_FIELDS."""
    required = STORE_DERIVED_STEP_FIELDS[op]
    keys = set(keys)
    return required <= keys <= required | STORE_DERIVED_OPTIONAL_STEP_FIELDS.get(op, frozenset())


def _is_storable_text(value: Any) -> bool:
    """True for text a store plan can write as a literal: no NUL character and no lone surrogate."""
    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _validate_store_derived(source: dict[str, Any], store: dict[str, Any], fail: Any) -> None:
    """Validate store.derived: the raw imported table and the steps that built store.table (v86)."""
    if source.get("kind") != "csv":
        raise fail("can only record derived tables for a CSV source.")
    if "source_arrow_types" in store:
        raise fail("cannot combine derived with source_arrow_types.")
    derived = store["derived"]
    if not isinstance(derived, dict):
        raise fail("need derived to be a JSON object.")
    for key in derived:
        if key not in STORE_DERIVED_KEYS and key != "failed_marks":
            raise fail(f"contain an unknown derived key {key!r}.")
    for key in sorted(STORE_DERIVED_KEYS):
        if key not in derived:
            raise fail(f"need the derived {key!r} field.")

    marks = derived.get("failed_marks", {})
    if not isinstance(marks, dict) or any(
        not isinstance(name, str) or not name or not isinstance(value, bool) for name, value in marks.items()
    ):
        raise fail("need derived failed_marks to map column names to true or false.")
    raw_table = derived["raw_table"]
    if (
        not isinstance(raw_table, str)
        or raw_table != raw_table.strip()
        or not _ascii_fold(raw_table).startswith("src_")
        or any(ord(char) < 32 or ord(char) == 127 for char in raw_table)
    ):
        raise fail("need derived raw_table to be a valid store table name.")
    if _ascii_fold(raw_table) == _ascii_fold(store["table"]):
        raise fail("need derived raw_table to differ from the table name.")

    raw_headers = derived["raw_headers"]
    if not isinstance(raw_headers, list) or len(raw_headers) > STORE_MAX_HEADERS:
        raise fail(f"need derived raw_headers to be a list of at most {STORE_MAX_HEADERS} names.")
    if any(not isinstance(header, str) or not header.strip() for header in raw_headers):
        raise fail("need every derived raw header to be a non-empty text name.")
    if len({_ascii_fold(header) for header in raw_headers}) != len(raw_headers):
        raise fail("need unique derived raw header names; names that differ only by ASCII letter case are the same name.")
    raw_types = derived["raw_physical_types"]
    if not isinstance(raw_types, list) or len(raw_types) != len(raw_headers):
        raise fail("need derived raw_physical_types with one entry per raw header.")
    if any(item not in STORE_PHYSICAL_TYPES for item in raw_types):
        raise fail(f"need derived raw_physical_types from {', '.join(STORE_PHYSICAL_TYPES)}.")
    if not _is_whole_number(derived["raw_row_count"], 0):
        raise fail("need a derived raw_row_count that is a whole number of at least 0.")

    steps = derived["steps"]
    if not isinstance(steps, list) or not steps:
        raise fail("need derived steps to be a non-empty list.")
    if len(steps) > STORE_DERIVED_MAX_STEPS:
        raise fail(f"need at most {STORE_DERIVED_MAX_STEPS} derived steps.")
    for position, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise fail(f"need derived step {position} to be a JSON object.")
        op = step.get("op")
        if not isinstance(op, str) or op not in STORE_DERIVED_STEP_FIELDS:
            raise fail(f"contain a derived step {position} with an unsupported operation.")
        if not store_derived_step_fields_valid(op, step):
            raise fail(f"contain a derived step {position} with missing or unsupported fields for {op}.")
        for field in ("column", "new_name"):
            if field in step and (not isinstance(step[field], str) or not step[field].strip()):
                raise fail(f"need derived step {position} {field} to be a non-empty text name.")
        if "columns" in step and (
            not isinstance(step["columns"], list)
            or any(not isinstance(item, str) or not item.strip() for item in step["columns"])
        ):
            raise fail(f"need derived step {position} columns to be a list of non-empty text names.")
        if "columns" in step and (
            not step["columns"]
            or len({item.strip() for item in step["columns"]}) != len(step["columns"])
        ):
            raise fail(f"need derived step {position} columns to list one or more different names.")
        if "count" in step and not (
            _is_whole_number(step["count"], 0) and step["count"] <= STORE_DERIVED_MAX_STEP_COUNT
        ):
            raise fail(
                f"need derived step {position} count to be a whole number from 0 to {STORE_DERIVED_MAX_STEP_COUNT:,}."
            )
        if op == "filter_rows":
            if step["operator"] not in (
                STORE_TEXT_FILTER_OPERATORS + STORE_NUMERIC_FILTER_OPERATORS + STORE_DATE_FILTER_OPERATORS
            ):
                raise fail(
                    f"need derived step {position} operator to be one of the text filter operators "
                    f"({', '.join(STORE_TEXT_FILTER_OPERATORS)}), the numeric ones "
                    f"({', '.join(STORE_NUMERIC_FILTER_OPERATORS)}) or the date ones "
                    f"({', '.join(STORE_DATE_FILTER_OPERATORS)})."
                )
            if step["operator"] in STORE_FILTER_OPERATORS_WITHOUT_VALUE and step["value"] != "":
                raise fail(
                    f"need derived step {position} value to be empty for the operator {step['operator']}."
                )
            if step["operator"] in STORE_NUMERIC_FILTER_OPERATORS and isinstance(step["value"], str):
                # (a value that is not text is refused by the text rule below)
                if step["value"] == "":
                    raise fail(
                        f"need derived step {position} to have a comparison value for the operator {step['operator']}."
                    )
                from analytics_studio.transformations import TransformationError, _parse_number

                try:
                    _parse_number(step["value"])
                except TransformationError:
                    raise fail(
                        f"need derived step {position} value to be a number for the operator {step['operator']}."
                    ) from None
        if op == "filter_rows" and step["operator"] in STORE_DATE_VALUE_OPERATORS and isinstance(step["value"], str):
            # (a value that is not text is refused by the text rule below)
            if step["value"] == "":
                raise fail(
                    f"need derived step {position} to have a comparison value for the operator {step['operator']}."
                )
            from analytics_studio.transformations import _parse_row_date_or_datetime

            if _parse_row_date_or_datetime(step["value"]) is None:
                raise fail(
                    f"need derived step {position} value to be a date (yyyy-mm-dd) or datetime "
                    f"for the operator {step['operator']}."
                )
        if op == "sort_rows" and step["direction"] not in STORE_SORT_DIRECTIONS:
            raise fail(
                f"need derived step {position} direction to be one of {' or '.join(STORE_SORT_DIRECTIONS)}."
            )
        if op == "convert_type":
            convert_type = step["type"]
            if not isinstance(convert_type, str):
                raise fail(f"need derived step {position} type to be text.")
            accepted = ", ".join(STORE_CONVERT_TYPES)
            if convert_type == "number":
                raise fail(
                    f"need derived step {position} type to be one of {accepted}: the type 'number' is not stored."
                )
            if convert_type == "any":
                raise fail(
                    f"need derived step {position} type to be one of {accepted}: the type 'any' is not stored."
                )
            if convert_type in STORE_CONVERT_TYPES_NOT_STORED:
                raise fail(
                    f"need derived step {position} type to be one of {accepted}: converting to "
                    f"'{convert_type}' is not available for large tables yet."
                )
            if convert_type not in STORE_CONVERT_TYPES:
                raise fail(f"need derived step {position} type to be one of {accepted}.")
        for field in ("value", "replacement"):
            if field in step:
                if not isinstance(step[field], str):
                    raise fail(f"need derived step {position} {field} to be text.")
                if not _is_storable_text(step[field]):
                    raise fail(
                        f"need derived step {position} {field} to be text without a NUL character or a lone surrogate."
                    )


def _move_pie_x_axis_to_legend(value: dict[str, Any]) -> None:
    """UX2.2: a pie or donut has no X-axis well; its X-axis field moves to the Legend well it now draws from."""
    report = value.get("report")
    pages = report.get("pages", []) if isinstance(report, dict) else []
    for page in pages if isinstance(pages, list) else []:
        visuals = page.get("visuals", []) if isinstance(page, dict) else []
        for visual in visuals if isinstance(visuals, list) else []:
            if not isinstance(visual, dict) or visual.get("type") not in {"pie", "donut"}:
                continue
            fields = visual.get("fields")
            if not isinstance(fields, dict) or not fields.get("X-axis"):
                continue
            if not fields.get("Legend"):
                fields["Legend"] = fields.pop("X-axis")
            elif not fields.get("Details"):
                # UX3.4: an old pie with an X-axis and a Legend sliced by the X-axis and coloured by the Legend: that is
                # now Details (slices) and Legend (colours), so no X-axis field is left orphaned in a well the pie hides
                fields["Details"] = fields.pop("X-axis")


def validate_project(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProjectFileError("The project root must be a JSON object.")
    if value.get("format") != FORMAT_ID:
        raise ProjectFileError("This file is not an Analytics Studio project.")

    version = value.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProjectFileError("The project has no valid format_version.")
    if version > MAX_FORMAT_VERSION:
        raise UnsupportedProjectVersion(
            f"This project uses format version {version}; this app supports up to {MAX_FORMAT_VERSION}."
        )
    if version < 1:
        raise UnsupportedProjectVersion(f"Project format version {version} is not supported.")
    value = deepcopy(value)
    _move_pie_x_axis_to_legend(value)
    raw_measures = value.get("model", {}).get("measures", []) if isinstance(value.get("model"), dict) else []
    # The measure-format guard stays at 96, the version that added it: a newer MAX_FORMAT_VERSION must not reject 96.
    if version < 96 and isinstance(raw_measures, list) and any(
        isinstance(item, dict) and "format_string" in item for item in raw_measures
    ):
        raise ProjectFileError("A measure number format needs format version 96 or later.")
    raw_model = value.get("model") if isinstance(value.get("model"), dict) else {}
    raw_tables = raw_model.get("tables", []) if isinstance(raw_model.get("tables", []), list) else []
    if version < 97 and any(isinstance(table, dict) and table.get("column_formats") for table in raw_tables):
        raise ProjectFileError("A column number format needs format version 97 or later.")
    source_format_version = version  # a query written as a script needs the version that added it (checked per source)
    while version < MAX_FORMAT_VERSION:
        if version == 1:
            value = _migrate_v1_to_v2(value)
        elif version == 2:
            value = _migrate_v2_to_v3(value)
        elif version == 3:
            value = _migrate_v3_to_v4(value)
        elif version == 4:
            value = _migrate_v4_to_v5(value)
        elif version == 5:
            value = _migrate_v5_to_v6(value)
        elif version == 6:
            value = _migrate_v6_to_v7(value)
        elif version == 7:
            value = _migrate_v7_to_v8(value)
        elif version == 8:
            value = _migrate_v8_to_v9(value)
        elif version == 9:
            value = _migrate_v9_to_v10(value)
        elif version == 10:
            value = _migrate_v10_to_v11(value)
        elif version == 11:
            value = _migrate_v11_to_v12(value)
        elif version == 12:
            value = _migrate_v12_to_v13(value)
        elif version == 13:
            value = _migrate_v13_to_v14(value)
        elif version == 14:
            value = _migrate_v14_to_v15(value)
        elif version == 15:
            value = _migrate_v15_to_v16(value)
        elif version == 16:
            value = _migrate_v16_to_v17(value)
        elif version == 17:
            value = _migrate_v17_to_v18(value)
        elif version == 18:
            value = _migrate_v18_to_v19(value)
        elif version == 19:
            value = _migrate_v19_to_v20(value)
        elif version == 20:
            value = _migrate_v20_to_v21(value)
        elif version == 21:
            value = _migrate_v21_to_v22(value)
        elif version == 22:
            value = _migrate_v22_to_v23(value)
        elif version == 23:
            value = _migrate_v23_to_v24(value)
        elif version == 24:
            value = _migrate_v24_to_v25(value)
        elif version == 25:
            value = _migrate_v25_to_v26(value)
        elif version == 26:
            value = _migrate_v26_to_v27(value)
        elif version == 27:
            value = _migrate_v27_to_v28(value)
        elif version == 28:
            value = _migrate_v28_to_v29(value)
        elif version == 29:
            value = _migrate_v29_to_v30(value)
        elif version == 30:
            value = _migrate_v30_to_v31(value)
        elif version == 31:
            value = _migrate_v31_to_v32(value)
        elif version == 32:
            value = _migrate_v32_to_v33(value)
        elif version == 33:
            value = _migrate_v33_to_v34(value)
        elif version == 34:
            value = _migrate_v34_to_v35(value)
        elif version == 35:
            value = _migrate_v35_to_v36(value)
        elif version == 36:
            value = _migrate_v36_to_v37(value)
        elif version == 37:
            value = _migrate_v37_to_v38(value)
        elif version == 38:
            value = _migrate_v38_to_v39(value)
        elif version == 39:
            value = _migrate_v39_to_v40(value)
        elif version == 40:
            value = _migrate_v40_to_v41(value)
        elif version == 41:
            value = _migrate_v41_to_v42(value)
        elif version == 42:
            value = _migrate_v42_to_v43(value)
        elif version == 43:
            value = _migrate_v43_to_v44(value)
        elif version == 44:
            value = _migrate_v44_to_v45(value)
        elif version == 45:
            value = _migrate_v45_to_v46(value)
        elif version == 46:
            value = _migrate_v46_to_v47(value)
        elif version == 47:
            value = _migrate_v47_to_v48(value)
        elif version == 48:
            value = _migrate_v48_to_v49(value)
        elif version == 49:
            value = _migrate_v49_to_v50(value)
        elif version == 50:
            value = _migrate_v50_to_v51(value)
        elif version == 51:
            value = _migrate_v51_to_v52(value)
        elif version == 52:
            value = _migrate_v52_to_v53(value)
        elif version == 53:
            value = _migrate_v53_to_v54(value)
        elif version == 54:
            value = _migrate_v54_to_v55(value)
        elif version == 55:
            value = _migrate_v55_to_v56(value)
        elif version == 56:
            value = _migrate_v56_to_v57(value)
        elif version == 57:
            value = _migrate_v57_to_v58(value)
        elif version == 58:
            value = _migrate_v58_to_v59(value)
        elif version == 59:
            value = _migrate_v59_to_v60(value)
        elif version == 60:
            value = _migrate_v60_to_v61(value)
        elif version == 61:
            value = _migrate_v61_to_v62(value)
        elif version == 62:
            value = _migrate_v62_to_v63(value)
        elif version == 63:
            value = _migrate_v63_to_v64(value)
        elif version == 64:
            value = _migrate_v64_to_v65(value)
        elif version == 65:
            value = _migrate_v65_to_v66(value)
        elif version == 66:
            value = _migrate_v66_to_v67(value)
        elif version == 67:
            value = _migrate_v67_to_v68(value)
        elif version == 68:
            value = _migrate_v68_to_v69(value)
        elif version == 69:
            value = _migrate_v69_to_v70(value)
        elif version == 70:
            value = _migrate_v70_to_v71(value)
        elif version == 71:
            value = _migrate_v71_to_v72(value)
        elif version == 72:
            value = _migrate_v72_to_v73(value)
        elif version == 73:
            value = _migrate_v73_to_v74(value)
        elif version == 74:
            value = _migrate_v74_to_v75(value)
        elif version == 75:
            value = _migrate_v75_to_v76(value)
        elif version == 76:
            value = _migrate_v76_to_v77(value)
        elif version == 77:
            value = _migrate_v77_to_v78(value)
        elif version == 78:
            value = _migrate_v78_to_v79(value)
        elif version == 79:
            value = _migrate_v79_to_v80(value)
        elif version == 80:
            value = _migrate_v80_to_v81(value)
        elif version == 81:
            value = _migrate_v81_to_v82(value)
        elif version == 82:
            value = _migrate_v82_to_v83(value)
        elif version == 83:
            value = _migrate_v83_to_v84(value)
        elif version == 84:
            value = _migrate_v84_to_v85(value)
        elif version == 85:
            value = _migrate_v85_to_v86(value)
        elif version == 86:
            value = _migrate_v86_to_v87(value)
        elif version == 87:
            value = _migrate_v87_to_v88(value)
        elif version == 88:
            value = _migrate_v88_to_v89(value)
        elif version == 89:
            value = _migrate_v89_to_v90(value)
        elif version == 90:
            value = _migrate_v90_to_v91(value)
        elif version == 91:
            value = _migrate_v91_to_v92(value)
        elif version == 92:
            value = _migrate_v92_to_v93(value)
        elif version == 93:
            value = _migrate_v93_to_v94(value)
        elif version == 94:
            value = _migrate_v94_to_v95(value)
        elif version == 95:
            value = _migrate_v95_to_v96(value)
        elif version == 96:
            value = _migrate_v96_to_v97(value)
        elif version == 97:
            value = _migrate_v97_to_v98(value)
        elif version == 98:
            value = _migrate_v98_to_v99(value)
        elif version == 99:
            value = _migrate_v99_to_v100(value)
        elif version == 100:
            value = _migrate_v100_to_v101(value)
        else:
            raise UnsupportedProjectVersion(f"Project format version {version} is not supported.")
        version = value.get("format_version")
    if version != MAX_FORMAT_VERSION:
        raise UnsupportedProjectVersion(f"Project format version {version} is not supported.")

    for key in ("project_id", "name", "created_at", "modified_at"):
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise ProjectFileError(f"The project field {key!r} must be a non-empty string.")
    active_view = value.get("active_view")
    if not isinstance(active_view, str) or active_view not in SUPPORTED_VIEWS:
        raise ProjectFileError("The project active_view must be Report, Data, or Model.")

    sources = value.get("data_sources")
    if not isinstance(sources, list):
        raise ProjectFileError("The project data_sources field must be a list.")
    from analytics_studio.query_parameters import (
        QueryParameterError,
        parameter_references,
        validate_query_parameters,
    )

    try:
        value["query_parameters"] = validate_query_parameters(
            value.get("query_parameters", [])
        )
    except QueryParameterError as exc:
        raise ProjectFileError(f"The project query parameters are invalid: {exc}") from exc
    parameter_names = {item["name"] for item in value["query_parameters"]}
    from analytics_studio.query_functions import (
        QueryFunctionError,
        validate_query_functions,
    )

    try:
        value["query_functions"] = validate_query_functions(
            value.get("query_functions", [])
        )
    except QueryFunctionError as exc:
        raise ProjectFileError(f"The project query functions are invalid: {exc}") from exc
    function_names = {item["name"] for item in value["query_functions"]}
    parameter_function_collisions = {
        name.casefold() for name in parameter_names
    } & {name.casefold() for name in function_names}
    if parameter_function_collisions:
        collision = sorted(parameter_function_collisions)[0]
        raise ProjectFileError(
            f"Power Query parameter and function names cannot both use {collision!r}."
        )
    source_ids: set[str] = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ProjectFileError("Each data source must be a JSON object.")
        for key in ("id", "name", "kind"):
            if not isinstance(source.get(key), str) or not source[key].strip():
                raise ProjectFileError(f"Each data source needs a non-empty {key!r} field.")
        if source["id"] in source_ids:
            raise ProjectFileError(f"Data source ID {source['id']!r} is duplicated.")
        source_ids.add(source["id"])
        if any(key.casefold() in {"password", "pwd", "connection_string"} for key in source):
            raise ProjectFileError("Data source credentials must not be stored in the project file.")
        if "m_script" in source:
            m_script = source["m_script"]
            if (
                not isinstance(m_script, str)
                or len(m_script) > MAX_M_SCRIPT_LENGTH
                or "\x00" in m_script
            ):
                raise ProjectFileError(
                    f"A saved M script must be text of at most {MAX_M_SCRIPT_LENGTH:,} characters with no null characters."
                )
        if "query_group" in source:
            query_group = source["query_group"]
            if (
                not isinstance(query_group, str)
                or not query_group.strip()
                or len(query_group.strip()) > 80
                or any(ord(char) < 32 for char in query_group)
            ):
                raise ProjectFileError(
                    "A query_group must be a non-empty name of at most 80 characters."
                )
            source["query_group"] = query_group.strip()
        if "query_name" in source:
            query_name = source["query_name"]
            if (
                not isinstance(query_name, str)
                or not query_name.strip()
                or len(query_name.strip()) > 120
                or any(ord(char) < 32 for char in query_name)
            ):
                raise ProjectFileError(
                    "A query_name must be a non-empty name of at most 120 characters with no control characters."
                )
            source["query_name"] = query_name.strip()
        if "description" in source:
            description = source["description"]
            if (
                not isinstance(description, str)
                or len(description) > 4000
                or "\x00" in description
            ):
                raise ProjectFileError(
                    "A source description must be at most 4,000 characters and contain no null characters."
                )
            if description.strip():
                source["description"] = description.strip()
            else:
                source.pop("description", None)
        if "files" in source and source["kind"] != "m_query":
            raise ProjectFileError("Only a query written as a script may list the files it reads.")
        if source["kind"] == "inline":
            if "path" in source:
                raise ProjectFileError("An inline data source must not contain a file path.")
            if "parser_options" in source:
                raise ProjectFileError("An inline data source must not contain file parser_options.")
            from analytics_studio.inline_data import InlineDataError, normalize_inline_data

            try:
                source["headers"], source["rows"] = normalize_inline_data(
                    source.get("headers"), source.get("rows")
                )
            except InlineDataError as exc:
                raise ProjectFileError(f"The inline data source {source['id']!r} is invalid: {exc}") from exc
        elif source["kind"] == "m_query":
            if source_format_version < 94:
                raise ProjectFileError(
                    f"The query {source['id']!r} is written as a script, which needs project format version 94 or later."
                )
            if not isinstance(source.get("m_script"), str) or not source["m_script"].strip():
                raise ProjectFileError(f"The query {source['id']!r} needs a non-empty M script.")
            if any(key in source for key in (
                "path", "parser_options", "headers", "rows", "connection", "query_definition", "store",
            )):
                raise ProjectFileError(
                    "A query written as a script must not contain file paths, parser options, rows, a connection, "
                    "a query definition, or a store."
                )
            if "files" in source:
                if source_format_version < 95:
                    raise ProjectFileError(
                        f"The query {source['id']!r} reads files, which needs project format version 95 or later."
                    )
                _check_query_files(source)
        elif source["kind"] == "query":
            if any(key in source for key in ("path", "parser_options", "headers", "rows")):
                raise ProjectFileError(
                    "A query source must not contain file paths, parser options, or inline rows."
                )
            if not isinstance(source.get("load_enabled", True), bool):
                raise ProjectFileError("A query source load_enabled setting must be true or false.")
            source["load_enabled"] = source.get("load_enabled", True)
            if not isinstance(source.get("include_in_report_refresh", True), bool):
                raise ProjectFileError(
                    "A query source include_in_report_refresh setting must be true or false."
                )
            source["include_in_report_refresh"] = source.get(
                "include_in_report_refresh", True
            )
        elif source["kind"] == "odata":
            if "path" in source:
                raise ProjectFileError("An OData data source must not contain a file path.")
            from analytics_studio.odata import ODataError, validate_odata_source

            try:
                source["connection"], source["parser_options"] = validate_odata_source(
                    source.get("connection"), source.get("parser_options")
                )
            except ODataError as exc:
                raise ProjectFileError(f"The OData source {source['id']!r} is invalid: {exc}") from exc
        elif source["kind"] == "web":
            if "path" in source:
                raise ProjectFileError("A Web data source must not contain a file path.")
            from analytics_studio.web_import import WebImportError, validate_web_source

            try:
                source["connection"], source["parser_options"] = validate_web_source(
                    source.get("connection"), source.get("parser_options")
                )
            except WebImportError as exc:
                raise ProjectFileError(f"The Web source {source['id']!r} is invalid: {exc}") from exc
        elif source["kind"] == "sql_server":
            if "path" in source:
                raise ProjectFileError("A SQL Server data source must not contain a file path.")
            connection = source.get("connection")
            expected_connection_keys = {
                "server", "port", "database", "username", "driver", "encrypt", "credential_ref",
            }
            if not isinstance(connection, dict) or set(connection) != expected_connection_keys:
                raise ProjectFileError(f"The SQL Server connection for {source['id']!r} is invalid.")
            from analytics_studio.sql_server import SUPPORTED_DRIVERS

            server = connection.get("server")
            if (
                not isinstance(server, str)
                or not server.strip()
                or len(server) > 255
                or any(ord(char) < 32 for char in server)
                or not all(char.isalnum() or char in "_.:%[]-" for char in server)
            ):
                raise ProjectFileError("A SQL Server source needs a valid host name or IP address.")
            for field, maximum in (("database", 128), ("username", 128)):
                text = connection.get(field)
                if (
                    not isinstance(text, str)
                    or not text.strip()
                    or len(text) > maximum
                    or any(ord(char) < 32 for char in text)
                ):
                    raise ProjectFileError(f"A SQL Server source needs a valid {field}.")
            port = connection.get("port")
            if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
                raise ProjectFileError("A SQL Server source port must be between 1 and 65535.")
            if connection.get("driver") not in SUPPORTED_DRIVERS:
                raise ProjectFileError("A SQL Server source has an unsupported ODBC driver.")
            if connection.get("encrypt") is not True:
                raise ProjectFileError("SQL Server connections must use encryption.")
            credential_ref = connection.get("credential_ref")
            if not isinstance(credential_ref, str) or not credential_ref.strip() or len(credential_ref) > 80:
                raise ProjectFileError("A SQL Server source needs a Keychain credential reference.")
            object_options = source.get("parser_options")
            if not isinstance(object_options, dict) or set(object_options) != {
                "schema", "table_name", "object_type",
            }:
                raise ProjectFileError("A SQL Server source needs a selected schema and table name.")
            for field in ("schema", "table_name"):
                text = object_options.get(field)
                if (
                    not isinstance(text, str)
                    or not text.strip()
                    or len(text) > 128
                    or any(ord(char) < 32 for char in text)
                ):
                    raise ProjectFileError(f"A SQL Server source needs a valid {field}.")
            if object_options.get("object_type") not in {"TABLE", "VIEW"}:
                raise ProjectFileError("A SQL Server source has an unsupported selected object type.")
        else:
            if not isinstance(source.get("path"), str) or not source["path"].strip():
                raise ProjectFileError("Each file data source needs a non-empty 'path' field.")
            if "\x00" in source["path"]:
                raise ProjectFileError("A data source path contains an invalid character.")
        if "import_rules" in source:
            rules = source["import_rules"]
            if source["kind"] not in IMPORT_RULES_SOURCE_KINDS:
                raise ProjectFileError("Only a data source read from a file may carry import_rules.")
            if not isinstance(rules, int) or isinstance(rules, bool) or not 2 <= rules <= MAX_IMPORT_RULES:
                raise ProjectFileError(
                    f"The data source {source['id']!r} has an unsupported import_rules value; "
                    f"a source without the key is read under the rules of every earlier build."
                )
        if "store" in source:
            _validate_store_source(source)

    from analytics_studio.query_engine import JOIN_KINDS

    query_dependencies: dict[str, list[str]] = {}
    for source in sources:
        if source.get("kind") != "query":
            continue
        definition = source.get("query_definition")
        if not isinstance(definition, dict):
            raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
        operation = definition.get("operation")
        if operation == "reference":
            if set(definition) != {"operation", "source_ids"}:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 1
            maximum_dependencies = 1
        elif operation == "append":
            if set(definition) != {"operation", "source_ids"}:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 2
            maximum_dependencies = None
        elif operation == "merge":
            if set(definition) != {
                "operation", "source_ids", "left_keys", "right_keys", "join_kind", "right_name",
            }:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 2
            maximum_dependencies = 2
            left_keys = definition.get("left_keys")
            right_keys = definition.get("right_keys")
            if (
                not isinstance(left_keys, list)
                or not isinstance(right_keys, list)
                or not left_keys
                or len(left_keys) != len(right_keys)
                or any(not isinstance(item, str) or not item.strip() for item in left_keys + right_keys)
                or len(set(left_keys)) != len(left_keys)
                or len(set(right_keys)) != len(right_keys)
            ):
                raise ProjectFileError("A merge query needs unique, paired key column names.")
            if (
                not isinstance(definition.get("join_kind"), str)
                or definition.get("join_kind") not in JOIN_KINDS
            ):
                raise ProjectFileError("A merge query has an unsupported join kind.")
            right_name = definition.get("right_name")
            if not isinstance(right_name, str) or not right_name.strip():
                raise ProjectFileError("A merge query needs a right table name for its output columns.")
        elif operation == "calculated_table":
            if set(definition) != {
                "operation", "source_ids", "expression", "source_table",
            }:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 1
            maximum_dependencies = 1
            source_table = definition.get("source_table")
            from analytics_studio.measures import (
                MeasureError,
                normalize_calculated_table_expression,
            )

            try:
                calculated_table_definition = normalize_calculated_table_expression(
                    definition.get("expression"), source_table
                )
            except MeasureError as exc:
                raise ProjectFileError(
                    f"The calculated table {source['id']!r} is invalid: {exc}"
                ) from exc
        elif operation == "calendar":
            if set(definition) != {
                "operation", "source_ids", "start_date", "end_date",
            }:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 0
            maximum_dependencies = 0
            from analytics_studio.calendar_tables import (
                CalendarTableError,
                parse_calendar_date,
                validate_calendar_range,
            )

            try:
                start_date = parse_calendar_date(
                    definition.get("start_date"), label="The calendar start date"
                )
                end_date = parse_calendar_date(
                    definition.get("end_date"), label="The calendar end date"
                )
                validate_calendar_range(start_date, end_date)
            except CalendarTableError as exc:
                raise ProjectFileError(
                    f"The calendar table {source['id']!r} is invalid: {exc}"
                ) from exc
        elif operation == "calendar_auto":
            if set(definition) != {
                "operation", "source_ids", "fiscal_year_end_month",
            }:
                raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
            minimum_dependencies = 0
            maximum_dependencies = None
            fiscal_year_end_month = definition.get("fiscal_year_end_month")
            if (
                not isinstance(fiscal_year_end_month, int)
                or isinstance(fiscal_year_end_month, bool)
                or not 1 <= fiscal_year_end_month <= 12
            ):
                raise ProjectFileError(
                    "A CALENDARAUTO query fiscal year end month must be between 1 and 12."
                )
        else:
            raise ProjectFileError(f"The query_definition for {source['id']!r} is invalid.")
        dependencies = definition.get("source_ids")
        if (
            not isinstance(dependencies, list)
            or len(dependencies) < minimum_dependencies
            or (maximum_dependencies is not None and len(dependencies) != maximum_dependencies)
            or any(not isinstance(item, str) or not item.strip() for item in dependencies)
            or len(set(dependencies)) != len(dependencies)
        ):
            raise ProjectFileError("A query needs the required number of unique source IDs.")
        if operation == "calendar_auto":
            # CALENDARAUTO dependencies are canonicalized after all query
            # definitions are known, so later-added tables enter the scan.
            dependencies = []
        if source["id"] in dependencies:
            raise ProjectFileError("A query cannot depend on itself.")
        missing = next((item for item in dependencies if item not in source_ids), None)
        if missing is not None:
            raise ProjectFileError(f"Query source {missing!r} does not exist in this project.")
        query_dependencies[source["id"]] = list(dependencies)
        if operation == "reference":
            source["query_definition"] = {
                "operation": "reference",
                "source_ids": list(dependencies),
            }
        elif operation == "append":
            source["query_definition"] = {
                "operation": "append",
                "source_ids": list(dependencies),
            }
        elif operation == "merge":
            source["query_definition"] = {
                "operation": "merge",
                "source_ids": list(dependencies),
                "left_keys": list(left_keys),
                "right_keys": list(right_keys),
                "join_kind": definition["join_kind"],
                "right_name": right_name.strip(),
            }
        else:
            if operation == "calculated_table":
                dependency = next(item for item in sources if item["id"] == dependencies[0])
                project_model = value.get("model", {})
                model_tables = project_model.get("tables", []) if isinstance(project_model, dict) else []
                dependency_table = next((
                    table for table in model_tables
                    if isinstance(table, dict)
                    and (table.get("source_id") == dependencies[0] or table.get("id") == dependencies[0])
                ), None)
                expected_table_name = str(
                    dependency_table.get("name") if dependency_table else dependency["name"]
                )
                if expected_table_name.casefold() != source_table.strip().casefold():
                    raise ProjectFileError(
                        "A calculated-table expression must reference its saved source table."
                    )
                source["query_definition"] = {
                    "operation": "calculated_table",
                    "source_ids": list(dependencies),
                    "expression": calculated_table_definition["expression"],
                    "source_table": expected_table_name,
                }
            elif operation == "calendar":
                source["query_definition"] = {
                    "operation": "calendar",
                    "source_ids": [],
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                }
            else:
                source["query_definition"] = {
                    "operation": "calendar_auto",
                    "source_ids": list(dependencies),
                    "fiscal_year_end_month": fiscal_year_end_month,
                }

    project_model = value.get("model", {})
    model_tables = project_model.get("tables", []) if isinstance(project_model, dict) else []
    model_table_ids = {
        str(table.get("source_id") or table.get("id"))
        for table in model_tables if isinstance(table, dict)
    }
    sources_by_id = {str(source["id"]): source for source in sources}

    def derives_from_generated_date_table(source_id: str, visited_ids: set[str]) -> bool:
        if source_id in visited_ids:
            return False
        next_visited_ids = visited_ids | {source_id}
        candidate_source = sources_by_id.get(source_id)
        if candidate_source is None or candidate_source.get("kind") != "query":
            return False
        query_definition = candidate_source.get("query_definition", {})
        query_operation = query_definition.get("operation")
        if query_operation in {"calculated_table", "calendar", "calendar_auto"}:
            return True
        if query_operation in {"append", "merge", "reference"}:
            return any(
                derives_from_generated_date_table(str(dependency), next_visited_ids)
                for dependency in query_definition.get("source_ids", [])
            )
        return False

    for source in sources:
        definition = source.get("query_definition", {}) if source.get("kind") == "query" else {}
        if definition.get("operation") != "calendar_auto":
            continue
        auto_dependencies = []
        for candidate_source in sources:
            candidate_id = str(candidate_source["id"])
            if candidate_id == str(source["id"]) or candidate_id not in model_table_ids:
                continue
            if candidate_source.get("kind") != "query":
                auto_dependencies.append(candidate_id)
                continue
            query_operation = candidate_source.get("query_definition", {}).get("operation")
            if (
                candidate_source.get("load_enabled", True) is True
                and query_operation in {"append", "merge", "reference"}
                and not derives_from_generated_date_table(candidate_id, set())
            ):
                auto_dependencies.append(candidate_id)
        definition["source_ids"] = auto_dependencies
        query_dependencies[str(source["id"])] = auto_dependencies

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit_query(source_id: str) -> None:
        if source_id in visited:
            return
        if source_id in visiting:
            raise ProjectFileError("Query dependencies contain a cycle.")
        visiting.add(source_id)
        for dependency in query_dependencies.get(source_id, []):
            visit_query(dependency)
        visiting.remove(source_id)
        visited.add(source_id)

    for source_id in query_dependencies:
        visit_query(source_id)

    active_source_id = value.get("active_source_id")
    if active_source_id is not None and (
        not isinstance(active_source_id, str)
        or not active_source_id.strip()
        or not any(source.get("id") == active_source_id for source in sources)
    ):
        raise ProjectFileError("The active_source_id must be null or match an existing data source.")

    # Add defaults for early v2 documents that omit options. Validate and canonicalize
    # persisted settings so refresh and reopen interpret the source consistently.
    from analytics_studio.file_import import default_options, normalize_options

    for source in sources:
        if source.get("kind") == "folder":
            from analytics_studio.folder_import import normalize_folder_options

            try:
                source["parser_options"] = normalize_folder_options(
                    source.get("parser_options", {})
                )
            except (TypeError, ValueError) as exc:
                raise ProjectFileError(
                    f"The parser_options for folder source {source['id']!r} are invalid: {exc}"
                ) from exc
            continue
        if source.get("kind") not in SUPPORTED_FILE_KINDS:
            continue
        options = source.get("parser_options", default_options(source["kind"]))
        try:
            source["parser_options"] = normalize_options(source["kind"], options)
        except (TypeError, ValueError) as exc:
            raise ProjectFileError(
                f"The parser_options for data source {source['id']!r} are invalid: {exc}"
            ) from exc

    from analytics_studio.transformations import (
        SUPPORTED_MODEL_COLUMN_TYPES,
        TransformationError,
        canonical_column_type,
        validate_applied_step_metadata,
        validate_steps,
    )

    for source in sources:
        try:
            source["transform_steps"] = validate_steps(source.get("transform_steps", []))
            missing_parameters = (
                parameter_references(
                    source["transform_steps"], function_names=function_names
                ) - parameter_names
            )
            if missing_parameters:
                missing = ", ".join(sorted(missing_parameters))
                raise TransformationError(
                    f"The query references missing Power Query parameter(s): {missing}."
                )
            from analytics_studio.power_query_expression import (
                ExpressionError,
                compile_expression,
                referenced_functions,
            )
            for step in source["transform_steps"]:
                if step.get("op") != "add_custom_column":
                    continue
                try:
                    formula = compile_expression(
                        step["expression"],
                        allowed_symbols=parameter_names,
                        function_names=function_names,
                    )
                except ExpressionError as exc:
                    # A formula the M engine can run (no app parameter or function inside) is valid too.
                    from analytics_studio.m_custom_column import usable_m_formula

                    if usable_m_formula(
                        step["expression"],
                        app_names={*parameter_names, *function_names},
                    ) is None:
                        raise TransformationError(
                            f"Custom column formula: {exc}"
                        ) from exc
                    continue
                unresolved = referenced_functions(formula) - function_names
                if unresolved:
                    raise TransformationError(
                        "The query references missing Power Query function(s): "
                        + ", ".join(sorted(unresolved))
                        + "."
                    )
            step_metadata = validate_applied_step_metadata(
                source.get("step_metadata", []),
                len(source["transform_steps"]),
            )
            if any(step_metadata):
                source["step_metadata"] = step_metadata
            else:
                source.pop("step_metadata", None)
        except TransformationError as exc:
            raise ProjectFileError(
                f"The transformation metadata for data source {source['id']!r} is invalid: {exc}"
            ) from exc

    report = value.get("report")
    theme = report.get("theme", "Default") if isinstance(report, dict) else None
    if not isinstance(theme, str) or theme not in REPORT_THEMES:
        raise ProjectFileError("The report theme must be Default, Executive, High Contrast, or Sunset.")
    report["theme"] = theme
    pages = report.get("pages") if isinstance(report, dict) else None
    if not isinstance(pages, list) or not pages:
        raise ProjectFileError("A project must contain at least one report page.")
    _validate_report_filters(report.get("filters"), scope_name="report")
    if "bookmarks" in report:  # UX8.6: a project without the key has no bookmarks
        bookmark_problem = bookmarks.validate_list(report["bookmarks"])
        if bookmark_problem:
            raise ProjectFileError(bookmark_problem)
        for bookmark in report["bookmarks"]:
            _validate_report_filters(bookmark["report_filters"], scope_name="bookmark report")
            _validate_report_filters(bookmark["page_filters"], scope_name="bookmark page")
            _validate_report_filters(
                [item["filter"] for item in bookmark["visual_filters"]], scope_name="bookmark visual", visual=True,
            )
    page_ids: set[str] = set()
    for page in pages:
        if not isinstance(page, dict):
            raise ProjectFileError("Each report page must be a JSON object.")
        page_id = page.get("id")
        if not isinstance(page_id, str) or not page_id.strip() or page_id in page_ids:
            raise ProjectFileError("Report page IDs must be non-empty and unique.")
        page_ids.add(page_id)
        if not isinstance(page.get("name"), str) or not page["name"].strip():
            raise ProjectFileError("Each report page needs a non-empty name.")
        visuals = page.get("visuals")
        if not isinstance(visuals, list):
            raise ProjectFileError("A report page visuals field must be a list.")
        visual_ids = set()
        visual_group_counts: dict[str, int] = {}
        for visual in visuals:
            if not isinstance(visual, dict):
                raise ProjectFileError("Each report visual must be a dictionary.")
            v_id = visual.get("id")
            if not isinstance(v_id, str) or not v_id:
                raise ProjectFileError("Report visuals must have unique id strings.")
            if v_id in visual_ids:
                raise ProjectFileError("Report visuals must have unique id strings.")
            visual_ids.add(v_id)
            if not isinstance(visual.get("title", ""), str) or not visual.get("title", "").strip():
                raise ProjectFileError("Report visual title must be a non-empty string.")
            if not isinstance(visual.get("type"), str):
                raise ProjectFileError("Report visual type must be a string.")
            if visual["type"] not in _VISUAL_TYPES and not visual["type"].startswith("shape:"):
                raise ProjectFileError(f"Report visual type {visual['type']!r} is not known to this version.")
            button_problem = report_buttons.validate_visual(visual)  # UX9.5: button action keys and the navigator kind
            if button_problem:
                raise ProjectFileError(button_problem)
            field_aggregations = visual.get("field_aggregations", {})
            if not isinstance(field_aggregations, dict) or any(
                not isinstance(field, str)
                or not field.strip()
                or not isinstance(aggregation, str)
                or aggregation not in {"sum", "count", "average", "min", "max", "distinctcount"}
                for field, aggregation in field_aggregations.items()
            ):
                raise ProjectFileError(
                    "Report visual field aggregations must map field names to sum, count, or average (or min, max, distinctcount)."
                )
            for key in ("x", "y", "width", "height"):
                if key in visual and (
                    isinstance(visual[key], bool)
                    or not isinstance(visual[key], (int, float))
                    or not math.isfinite(visual[key])
                    or visual[key] < (10 if key in {"width", "height"} else 0)
                ):
                    raise ProjectFileError(
                        f"Report visual '{key}' must be a finite, non-negative number"
                        + (" of at least 10." if key in {"width", "height"} else ".")
                    )
            color = visual.get("color")
            if color is not None and (
                not isinstance(color, str)
                or len(color) != 7
                or color[0] != "#"
                or any(character not in "0123456789abcdefABCDEF" for character in color[1:])
            ):
                raise ProjectFileError("Report visual colors must use #RRGGBB hex values.")
            image_path = visual.get("image_path")
            if image_path is not None and not isinstance(image_path, str):
                raise ProjectFileError("Report visual image_path must be a string.")
            for key in ("shape_map_file", "shape_map_key", "shape_map_object"):
                if key in visual and not isinstance(visual[key], str):
                    raise ProjectFileError(f"Report visual {key} must be a string.")
            for key in ("show_data_labels", "show_legend", "show_title", "show_x_axis", "show_x_title", "show_y_axis", "show_y_title", "show_secondary_axis", "show_gridlines", "show_background", "show_border"):
                if key in visual and type(visual[key]) is not bool:
                    raise ProjectFileError(f"Report visual {key} must be a boolean.")
            for key in ("matrix_row_subtotals", "matrix_column_subtotals", "table_totals", "matrix_column_date_group"):  # UX8.2 D, UX9.2 D60
                if key in visual and type(visual[key]) is not bool:
                    raise ProjectFileError(f"Report visual {key} must be a boolean.")
            for key in ("title_color", "data_label_color", "background_color", "border_color"):
                color_val = visual.get(key)
                if color_val is not None and (
                    not isinstance(color_val, str)
                    or len(color_val) != 7
                    or color_val[0] != "#"
                    or any(character not in "0123456789abcdefABCDEF" for character in color_val[1:])
                ):
                    raise ProjectFileError(f"Report visual {key} must use #RRGGBB hex values.")
            if "title_font_size" in visual:
                font_size = visual["title_font_size"]
                if isinstance(font_size, bool) or not isinstance(font_size, (int, float)) or not (8 <= font_size <= 40):
                    raise ProjectFileError("Report visual title_font_size must be between 8 and 40.")
            if "title_align" in visual:
                if visual["title_align"] not in {"left", "center", "right"}:
                    raise ProjectFileError("Report visual title_align must be left, center, or right.")
            if "legend_position" in visual:
                if visual["legend_position"] not in {"top", "bottom"}:
                    raise ProjectFileError("Report visual legend_position must be top or bottom.")
            table_sort = visual.get("table_sort")
            if table_sort is not None and not (
                isinstance(table_sort, list) and len(table_sort) == 2 and isinstance(table_sort[0], str)
                and table_sort[1] in {"asc", "desc"}
            ):
                raise ProjectFileError("Report visual table_sort must be a column name and asc or desc.")
            if "conditional_formats" in visual:
                if visual.get("type") not in {"table", "matrix"}:
                    raise ProjectFileError("Only a table or matrix visual can carry conditional_formats.")
                from analytics_studio.conditional_format import validate_conditional_formats

                cf_problem = validate_conditional_formats(visual["conditional_formats"])
                if cf_problem:
                    raise ProjectFileError(cf_problem)
            # UX6.6: drill state (a visual without these keys draws as before)
            if "drillLevel" in visual and (
                isinstance(visual["drillLevel"], bool) or not isinstance(visual["drillLevel"], int) or visual["drillLevel"] < 0
            ):
                raise ProjectFileError("Report visual drillLevel must be a whole number of 0 or more.")
            if "drillPath" in visual and (
                not isinstance(visual["drillPath"], list)
                or any(item is not None and not isinstance(item, str) for item in visual["drillPath"])
            ):
                raise ProjectFileError("Report visual drillPath must be a list of member labels.")
            for drill_key in ("drillMode", "drillExpanded"):
                if drill_key in visual and type(visual[drill_key]) is not bool:
                    raise ProjectFileError(f"Report visual {drill_key} must be true or false.")
            # UX6.7: Analytics pane lines (a visual without the key draws as before)
            if "analyticsLines" in visual:
                lines_problem = analytics_lines.validate_lines(visual["analyticsLines"])
                if lines_problem:
                    raise ProjectFileError(lines_problem)
            if "hidden" in visual and visual["hidden"] is not True:  # UX8.6: a shown visual has no key
                raise ProjectFileError("Report visual hidden must be true when present.")
            tooltip_visual_problem = tooltip_pages.validate_visual(visual)  # UX8.5: report page tooltips
            if tooltip_visual_problem:
                raise ProjectFileError(tooltip_visual_problem)
            if "sort_by" in visual and visual["sort_by"] not in {"value", "category", "field"}:
                raise ProjectFileError("Report visual sort_by must be value, category or field.")
            if "sort_field" in visual and (not isinstance(visual["sort_field"], str) or not visual["sort_field"]):
                raise ProjectFileError("Report visual sort_field must be a field name.")
            if "sort_order" in visual and visual["sort_order"] not in {"desc", "asc"}:
                raise ProjectFileError("Report visual sort_order must be desc or asc.")
            if "background_transparency" in visual:
                trans = visual["background_transparency"]
                if isinstance(trans, bool) or not isinstance(trans, (int, float)) or not (0 <= trans <= 100):
                    raise ProjectFileError("Report visual background_transparency must be between 0 and 100.")
            if "border_radius" in visual:
                radius = visual["border_radius"]
                if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not (0 <= radius <= 30):
                    raise ProjectFileError("Report visual border_radius must be between 0 and 30.")
            group_id = visual.get("group_id")
            if group_id is not None:
                if not isinstance(group_id, str) or not group_id.strip():
                    raise ProjectFileError("Report visual group_id must be a non-empty string.")
                visual_group_counts[group_id] = visual_group_counts.get(group_id, 0) + 1
        if any(count < 2 for count in visual_group_counts.values()):
            raise ProjectFileError("Each report visual group must contain at least two visuals.")
        hidden = page.get("hidden", False)
        if type(hidden) is not bool:
            raise ProjectFileError("A report page hidden field must be a boolean.")
        page["hidden"] = hidden
        if "drillThrough" in page:  # UX7.7: a page without the key is a normal page
            drill_through_problem = drill_through.validate(page["drillThrough"])
            if drill_through_problem:
                raise ProjectFileError(drill_through_problem)
        if "tooltipPage" in page:  # UX8.5: a page without the key is a normal page
            tooltip_problem = tooltip_pages.validate_page(page["tooltipPage"])
            if tooltip_problem:
                raise ProjectFileError(tooltip_problem)
        _validate_report_filters(page.get("filters"), scope_name="page")
        _validate_report_filters(page.get("visual_filters"), scope_name="visual", visual=True)
        interactions = page.get("visual_interactions", [])
        if not isinstance(interactions, list):
            raise ProjectFileError("Report visual_interactions must be a list.")
        interaction_pairs = set()
        for interaction in interactions:
            if not isinstance(interaction, dict):
                raise ProjectFileError("Each report visual interaction must be an object.")
            source_id = interaction.get("source_visual_id")
            target_id = interaction.get("target_visual_id")
            mode = interaction.get("mode")
            pair = (source_id, target_id)
            if (
                not isinstance(source_id, str) or not source_id.strip()
                or not isinstance(target_id, str) or not target_id.strip()
                or source_id == target_id
                or source_id not in visual_ids
                or target_id not in visual_ids
                or pair in interaction_pairs
                or not isinstance(mode, str)
                or mode not in {"filter", "highlight", "none"}
            ):
                raise ProjectFileError(
                    "Report visual interactions need unique source/target IDs and a filter, highlight, or none mode."
                )
            interaction_pairs.add(pair)
        page["visual_interactions"] = interactions
    active_page_id = report.get("active_page_id")
    if not isinstance(active_page_id, str) or active_page_id not in page_ids:
        raise ProjectFileError("The report active_page_id must match an existing page.")
    chart_types = report.get("chart_types")
    if (
        not isinstance(chart_types, dict)
        or not isinstance(chart_types.get("monthly"), str)
        or chart_types.get("monthly") not in {"column", "bar", "line"}
        or not isinstance(chart_types.get("region"), str)
        or chart_types.get("region") not in {"column", "bar", "line"}
    ):
        raise ProjectFileError("The report chart_types must define monthly and region chart types.")

    model = value.get("model")
    if not isinstance(model, dict):
        raise ProjectFileError("The project model field must be an object.")
    model.setdefault("measures", [])
    for key in ("tables", "relationships"):
        if not isinstance(model.get(key), list):
            raise ProjectFileError(f"The project model {key!r} field must be a list.")
    for table in model["tables"]:
        if not isinstance(table, dict) or not isinstance(table.get("name"), str):
            raise ProjectFileError("Each model table must have a name.")
        table.setdefault("calculated_columns", [])
        column_types = table.get("column_types", {})
        if not isinstance(column_types, dict):
            raise ProjectFileError("Each model table column_types field must be an object.")
        normalized_types: dict[str, str] = {}
        for column, type_name in column_types.items():
            if not isinstance(column, str) or not column.strip() or not isinstance(type_name, str):
                raise ProjectFileError("Model column types need non-empty column names and type names.")
            canonical_type = canonical_column_type(type_name)
            if canonical_type == "duration":
                canonical_type = "decimal_number"  # UX8.3 B: Power BI loads a duration column as a double number of days (WIRE1, measured)
            if canonical_type not in SUPPORTED_MODEL_COLUMN_TYPES:
                raise ProjectFileError(f"Unsupported model column type {type_name!r}.")
            normalized_types[column] = canonical_type
        table["column_types"] = normalized_types
        column_summarizations = table.get("column_summarizations", {})
        if not isinstance(column_summarizations, dict):
            raise ProjectFileError(
                "Each model table column_summarizations field must be an object."
            )
        normalized_summarizations: dict[str, str] = {}
        for column, summarization in column_summarizations.items():
            if (
                not isinstance(column, str)
                or not column.strip()
                or not isinstance(summarization, str)
                or summarization not in {"auto", "sum", "average", "count"}
            ):
                raise ProjectFileError(
                    "Model column summarization settings need non-empty column names and a supported summarization."
                )
            normalized_summarizations[column] = summarization
        table["column_summarizations"] = normalized_summarizations
        # COLFMT1: a number format on a loaded numeric source column (display only). Written only when present.
        from analytics_studio.dax_format import is_measure_format

        column_formats = table.get("column_formats", {})
        if not isinstance(column_formats, dict):
            raise ProjectFileError("Each model table column_formats field must be an object.")
        normalized_formats: dict[str, str] = {}
        for column, pattern in column_formats.items():
            if not isinstance(column, str) or not column.strip() or not is_measure_format(pattern):
                raise ProjectFileError(
                    "Model column formats need non-empty column names and a supported number format."
                )
            normalized_formats[column] = pattern
        if normalized_formats:
            table["column_formats"] = normalized_formats
        else:
            table.pop("column_formats", None)
        column_sort_by = table.get("column_sort_by", {})
        if not isinstance(column_sort_by, dict):
            raise ProjectFileError(
                "Each model table column_sort_by field must be an object."
            )
        normalized_sort_by: dict[str, str] = {}
        for category, sort_column in column_sort_by.items():
            if (
                not isinstance(category, str)
                or not category.strip()
                or not isinstance(sort_column, str)
                or not sort_column.strip()
            ):
                raise ProjectFileError(
                    "Model column sort settings need non-empty category and sort column names."
                )
            normalized_sort_by[category] = sort_column
        table["column_sort_by"] = normalized_sort_by
        group_by_columns = table.get("group_by_columns", {})
        if not isinstance(group_by_columns, dict):
            raise ProjectFileError(
                "Each model table group_by_columns field must be an object."
            )
        normalized_group_by: dict[str, list[str]] = {}
        for grouped_column, related_columns in group_by_columns.items():
            if (
                not isinstance(grouped_column, str)
                or not grouped_column.strip()
                or not isinstance(related_columns, list)
                or any(
                    not isinstance(column, str) or not column.strip()
                    for column in related_columns
                )
            ):
                raise ProjectFileError(
                    "Model group by column settings need non-empty column names and lists of column names."
                )
            unique_columns = list(dict.fromkeys(related_columns))
            if grouped_column in unique_columns:
                raise ProjectFileError(
                    f"Model column {grouped_column!r} cannot group by itself."
                )
            if unique_columns:
                normalized_group_by[grouped_column] = unique_columns
        table["group_by_columns"] = normalized_group_by
        key_column = table.get("key_column")
        if key_column is not None:
            if not isinstance(key_column, str) or not key_column.strip():
                raise ProjectFileError(
                    "A model table key_column must be a non-empty column name or null."
                )
            key_column = key_column.strip()
        table["key_column"] = key_column
        date_column = table.get("date_column")
        if date_column is not None:
            if not isinstance(date_column, str) or not date_column.strip():
                raise ProjectFileError("A model date_column must be a non-empty column name or null.")
            date_column = date_column.strip()
            if normalized_types.get(date_column) not in {"date", "datetime"}:
                raise ProjectFileError(
                    f"The marked date column {date_column!r} must have the date or datetime model type."
                )
            table["date_column"] = date_column
        else:
            table["date_column"] = None
        from analytics_studio.measures import MeasureError, validate_calculated_columns

        try:
            table["calculated_columns"] = validate_calculated_columns(
                table["calculated_columns"]
            )
        except MeasureError as exc:
            raise ProjectFileError(
                f"The calculated columns for table {table['name']!r} are invalid: {exc}"
            ) from exc
    from analytics_studio.relationships import RelationshipError, normalize_relationships

    try:
        model["relationships"] = normalize_relationships(
            model["relationships"], model["tables"]
        )
    except RelationshipError as exc:
        raise ProjectFileError(f"The project model relationships are invalid: {exc}") from exc

    from analytics_studio.measures import MeasureError, validate_measures

    try:
        model["measures"] = validate_measures(model["measures"])
    except MeasureError as exc:
        raise ProjectFileError(f"The project model measures are invalid: {exc}") from exc
    model_table_ids = {str(table.get("id", "")) for table in model["tables"]}
    for measure in model["measures"]:
        home_table_id = measure.get("home_table_id")
        if home_table_id is not None and home_table_id not in model_table_ids:
            raise ProjectFileError(
                f"Measure {measure['name']!r} refers to a missing home table."
            )

    # FMT1a: only a project with a measure number format is written at version 96; the rest stay at 95 so older builds open them.
    # COLFMT1: a column format is written at 97; a measure format alone at 96; otherwise FORMAT_VERSION (95) as before.
    has_column_format = any(bool(table.get("column_formats")) for table in value["model"]["tables"])
    has_format = any(
        isinstance(item, dict) and "format_string" in item for item in value["model"]["measures"]
    )
    value["format_version"] = 97 if has_column_format else (96 if has_format else FORMAT_VERSION)
    # REF1a: a script query that reads a parameter is written at 98; a project without one keeps the version above.
    from analytics_studio.m_query_source import script_reads_parameter  # lazy: m_query_source imports this module

    parameter_names = {str(item["name"]) for item in value.get("query_parameters", [])}
    if parameter_names and any(
        isinstance(source, dict) and source.get("kind") == "m_query"
        and script_reads_parameter(str(source.get("m_script", "")), parameter_names)
        for source in value.get("data_sources", [])
    ):
        value["format_version"] = 98
    # UX4.1: a project with a table imported under import rules 2 is written at 99, so an older build refuses it with its
    # normal "newer version" message instead of reading the table again under the old rules; every other project keeps its version.
    if any(
        isinstance(source, dict) and source.get("import_rules", 1) >= 2
        for source in value.get("data_sources", [])
    ):
        value["format_version"] = 99
    # UX4.7: a project with a table or matrix that carries conditional formats is written at 100, so an older build refuses it
    # with its normal "newer version" message instead of dropping the colours; every other project keeps its version.
    if any(
        isinstance(visual, dict) and visual.get("conditional_formats")
        for page in value.get("report", {}).get("pages", []) if isinstance(page, dict)
        for visual in page.get("visuals", []) if isinstance(page.get("visuals"), list)
    ):
        value["format_version"] = 100
    # OI-474: a derived record with failed_marks is written at 101, so an older build refuses it with its normal
    # "newer version" message instead of reading marked cells as empty ones; every other project keeps its version.
    if any(
        isinstance(source, dict) and isinstance(source.get("store"), dict)
        and isinstance(source["store"].get("derived"), dict) and "failed_marks" in source["store"]["derived"]
        for source in value.get("data_sources", [])
    ):
        value["format_version"] = 101
    return deepcopy(value)


def _migrate_v1_to_v2(value: dict[str, Any]) -> dict[str, Any]:
    """Convert v1 in memory, preserving its first CSV/Excel source selection rule."""
    from analytics_studio.file_import import default_options

    migrated = deepcopy(value)
    sources = migrated.get("data_sources")
    if not isinstance(sources, list):
        sources = []
    active = next(
        (source for source in sources
         if isinstance(source, dict) and source.get("kind") in {"csv", "excel"}),
        None,
    )
    migrated["active_source_id"] = active.get("id") if active else None
    for source in sources:
        if isinstance(source, dict) and source.get("kind") in SUPPORTED_FILE_KINDS:
            source.setdefault("parser_options", default_options(source["kind"]))
    migrated["format_version"] = 2
    return migrated


def _migrate_v2_to_v3(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v2 documents to the schema that can store inline table rows."""
    migrated = deepcopy(value)
    migrated["format_version"] = 3
    return migrated


def _migrate_v3_to_v4(value: dict[str, Any]) -> dict[str, Any]:
    """Add an empty transformation pipeline to v3 file and inline sources."""
    migrated = deepcopy(value)
    for source in migrated.get("data_sources", []):
        if isinstance(source, dict):
            source.setdefault("transform_steps", [])
    migrated["format_version"] = 4
    return migrated


def _migrate_v4_to_v5(value: dict[str, Any]) -> dict[str, Any]:
    """Add local calculated measures without changing any existing model state."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        model.setdefault("measures", [])
    migrated["format_version"] = 5
    return migrated


def _migrate_v5_to_v6(value: dict[str, Any]) -> dict[str, Any]:
    """Add persistent column type metadata to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        tables = model.setdefault("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if isinstance(table, dict):
                    table.setdefault("column_types", {})
    migrated["format_version"] = 6
    return migrated


def _migrate_v6_to_v7(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v6 projects to the schema that stores derived query sources."""
    migrated = deepcopy(value)
    migrated["format_version"] = 7
    return migrated


def _migrate_v7_to_v8(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v7 projects to the schema that also stores merge queries."""
    migrated = deepcopy(value)
    migrated["format_version"] = 8
    return migrated


def _migrate_v8_to_v9(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v8 projects to the schema that stores query group names."""
    migrated = deepcopy(value)
    migrated["format_version"] = 9
    return migrated


def _migrate_v9_to_v10(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v9 projects to the schema that supports delimiter split steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 10
    return migrated


def _migrate_v10_to_v11(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v10 projects to the schema that supports split-to-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 11
    return migrated


def _migrate_v11_to_v12(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v11 projects to the schema that supports group-by steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 12
    return migrated


def _migrate_v12_to_v13(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v12 projects to the schema that supports unpivot steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 13
    return migrated


def _migrate_v13_to_v14(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v13 projects to the schema that supports pivot steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 14
    return migrated


def _migrate_v14_to_v15(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v14 projects to the schema that supports custom-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 15
    return migrated


def _migrate_v15_to_v16(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v15 projects to the schema that supports conditional-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 16
    return migrated


def _migrate_v16_to_v17(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v16 projects to the schema that supports merge-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 17
    return migrated


def _migrate_v17_to_v18(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v17 projects to the schema that supports fill-down/up steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 18
    return migrated


def _migrate_v18_to_v19(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v18 projects to the schema that supports duplicate-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 19
    return migrated


def _migrate_v19_to_v20(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v19 projects to query load settings, enabled by default."""
    migrated = deepcopy(value)
    for source in migrated.get("data_sources", []):
        if source.get("kind") == "query":
            source.setdefault("load_enabled", True)
    migrated["format_version"] = 20
    return migrated


def _migrate_v20_to_v21(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v20 projects to saved query refresh settings, enabled by default."""
    migrated = deepcopy(value)
    for source in migrated.get("data_sources", []):
        if source.get("kind") == "query":
            source.setdefault("include_in_report_refresh", True)
    migrated["format_version"] = 21
    return migrated


def _migrate_v21_to_v22(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v21 projects to the schema that supports blank-row steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 22
    return migrated


def _migrate_v22_to_v23(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v22 projects to the schema that supports remove-top-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 23
    return migrated


def _migrate_v23_to_v24(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v23 projects to the schema that supports remove-bottom-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 24
    return migrated


def _migrate_v24_to_v25(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v24 projects to the schema that supports keep-top-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 25
    return migrated


def _migrate_v25_to_v26(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v25 projects to the schema that supports keep-bottom-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 26
    return migrated


def _migrate_v26_to_v27(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v26 projects to the schema that supports keep-range-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 27
    return migrated


def _migrate_v27_to_v28(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v27 projects to the schema that supports remove-alternate-rows steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 28
    return migrated


def _migrate_v28_to_v29(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v28 projects to the schema that supports add-index-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 29
    return migrated


def _migrate_v29_to_v30(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v29 projects to the schema that supports reorder-column steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 30
    return migrated


def _migrate_v30_to_v31(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v30 projects to the schema that supports promote-header steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 31
    return migrated


def _migrate_v31_to_v32(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v31 projects to the schema that supports demote-header steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 32
    return migrated


def _migrate_v32_to_v33(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v32 projects to the schema that supports clean-text steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 33
    return migrated


def _migrate_v33_to_v34(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v33 projects to the schema that supports lowercase-text steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 34
    return migrated


def _migrate_v34_to_v35(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v34 projects to the schema that supports uppercase-text steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 35
    return migrated


def _migrate_v35_to_v36(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v35 projects to the schema that supports locale-aware type steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 36
    return migrated


def _migrate_v36_to_v37(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v36 projects to the schema that supports table transposition."""
    migrated = deepcopy(value)
    migrated["format_version"] = 37
    return migrated


def _migrate_v37_to_v38(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v37 projects to the schema that supports positional split steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 38
    return migrated


def _migrate_v38_to_v39(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v38 projects to the schema that supports every-delimiter splits."""
    migrated = deepcopy(value)
    migrated["format_version"] = 39
    return migrated


def _migrate_v39_to_v40(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v39 projects to the schema that supports delimiter extraction."""
    migrated = deepcopy(value)
    migrated["format_version"] = 40
    return migrated


def _migrate_v40_to_v41(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v40 projects to the schema that supports between-delimiter extraction."""
    migrated = deepcopy(value)
    migrated["format_version"] = 41
    return migrated


def _migrate_v41_to_v42(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v41 projects to the schema that supports proper-case text steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 42
    return migrated


def _migrate_v42_to_v43(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v42 projects to the schema that supports reverse-text steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 43
    return migrated


def _migrate_v43_to_v44(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v43 projects to selected-column duplicate-removal steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 44
    return migrated


def _migrate_v44_to_v45(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v44 projects to keep-duplicates steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 45
    return migrated


def _migrate_v45_to_v46(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v45 projects to multiple-column sort steps."""
    migrated = deepcopy(value)
    migrated["format_version"] = 46
    return migrated


def _migrate_v46_to_v47(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v46 projects to the expanded text-filter operators."""
    migrated = deepcopy(value)
    migrated["format_version"] = 47
    return migrated


def _migrate_v47_to_v48(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v47 projects to inclusive numeric row-filter operators."""
    migrated = deepcopy(value)
    migrated["format_version"] = 48
    return migrated


def _migrate_v48_to_v49(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v48 projects to advanced multi-column row filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 49
    return migrated


def _migrate_v49_to_v50(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v49 projects to blank/nonblank row filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 50
    return migrated


def _migrate_v50_to_v51(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v50 projects to the local SQLite source format."""
    migrated = deepcopy(value)
    migrated["format_version"] = 51
    return migrated


def _migrate_v51_to_v52(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v51 projects to the SQL Server linked-source schema."""
    migrated = deepcopy(value)
    migrated["format_version"] = 52
    return migrated


def _migrate_v52_to_v53(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v52 projects to the pathless OData Feed source schema."""
    migrated = deepcopy(value)
    migrated["format_version"] = 53
    return migrated


def _migrate_v53_to_v54(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v53 projects to the pathless Web source schema."""
    migrated = deepcopy(value)
    migrated["format_version"] = 54
    return migrated


def _migrate_v54_to_v55(value: dict[str, Any]) -> dict[str, Any]:
    """Add saved, page-scoped filter collections."""
    migrated = deepcopy(value)
    report = migrated.get("report", {})
    pages = report.get("pages", []) if isinstance(report, dict) else []
    for page in pages:
        if isinstance(page, dict):
            page.setdefault("filters", [])
    migrated["format_version"] = 55
    return migrated


def _migrate_v55_to_v56(value: dict[str, Any]) -> dict[str, Any]:
    """Add saved visual-scoped filter collections."""
    migrated = deepcopy(value)
    report = migrated.get("report", {})
    pages = report.get("pages", []) if isinstance(report, dict) else []
    for page in pages:
        if isinstance(page, dict):
            page.setdefault("visual_filters", [])
    migrated["format_version"] = 56
    return migrated


def _migrate_v56_to_v57(value: dict[str, Any]) -> dict[str, Any]:
    """Store report filters as one or two typed condition clauses."""
    migrated = deepcopy(value)
    report = migrated.get("report", {})
    pages = report.get("pages", []) if isinstance(report, dict) else []
    for page in pages:
        if not isinstance(page, dict):
            continue
        for collection_name in ("filters", "visual_filters"):
            filters = page.get(collection_name, [])
            if not isinstance(filters, list):
                continue
            for report_filter in filters:
                if not isinstance(report_filter, dict) or "clauses" in report_filter:
                    continue
                value_text = report_filter.pop("value", "")
                report_filter["clauses"] = [{"operator": "equals", "value": value_text}]
                report_filter["logic"] = "and"
    migrated["format_version"] = 57
    return migrated


def _migrate_v57_to_v58(value: dict[str, Any]) -> dict[str, Any]:
    """Enable multi-value report-filter conditions without changing existing filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 58
    return migrated


def _migrate_v58_to_v59(value: dict[str, Any]) -> dict[str, Any]:
    """Enable relative-date report-filter clauses without changing existing filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 59
    return migrated


def _migrate_v59_to_v60(value: dict[str, Any]) -> dict[str, Any]:
    """Enable relative-time report-filter clauses without changing existing filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 60
    return migrated


def _migrate_v60_to_v61(value: dict[str, Any]) -> dict[str, Any]:
    """Enable visual Top N report-filter clauses without changing existing filters."""
    migrated = deepcopy(value)
    migrated["format_version"] = 61
    return migrated


def _migrate_v61_to_v62(value: dict[str, Any]) -> dict[str, Any]:
    """Add a report-wide filter collection without changing page filters."""
    migrated = deepcopy(value)
    report = migrated.get("report", {})
    if isinstance(report, dict):
        report.setdefault("filters", [])
    migrated["format_version"] = 62
    return migrated


def _migrate_v62_to_v63(value: dict[str, Any]) -> dict[str, Any]:
    """Add per-table local calculated-column definitions."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        for table in model.setdefault("tables", []):
            if isinstance(table, dict):
                table.setdefault("calculated_columns", [])
    migrated["format_version"] = 63
    return migrated


def _migrate_v63_to_v64(value: dict[str, Any]) -> dict[str, Any]:
    """Enable saved DAX calculated-table query definitions."""
    migrated = deepcopy(value)
    migrated["format_version"] = 64
    return migrated


def _migrate_v64_to_v65(value: dict[str, Any]) -> dict[str, Any]:
    """Add optional date-table column metadata to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        for table in model.setdefault("tables", []):
            if isinstance(table, dict):
                table.setdefault("date_column", None)
    migrated["format_version"] = 65
    return migrated


def _migrate_v66_to_v67(value: dict[str, Any]) -> dict[str, Any]:
    """Advance v66 projects to the schema that supports hidden report pages."""
    migrated = deepcopy(value)
    report = migrated.get("report")
    if isinstance(report, dict):
        pages = report.get("pages")
        if isinstance(pages, list):
            for page in pages:
                if isinstance(page, dict):
                    page.setdefault("hidden", False)
    migrated["format_version"] = 67
    return migrated


def _migrate_v65_to_v66(value: dict[str, Any]) -> dict[str, Any]:
    """Enable saved CALENDAR and CALENDARAUTO query definitions."""
    migrated = deepcopy(value)
    migrated["format_version"] = 66
    return migrated


def _read_project(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProjectFileError(f"Could not read {path.name}: {exc}") from exc
    return validate_project(value)


def load_project(path: Path) -> tuple[dict[str, Any], bool]:
    """Load a project, falling back to its last known-good .bak after corruption."""
    path = Path(path)
    try:
        return _read_project(path), False
    except UnsupportedProjectVersion:
        # Do not silently replace a newer project with an older backup.
        raise
    except (ProjectFileError, FileNotFoundError) as primary_error:
        backup = Path(f"{path}.bak")
        if not backup.is_file():
            raise ProjectFileError(f"{primary_error} No recovery backup was found.") from primary_error
        try:
            return _read_project(backup), True
        except (ProjectFileError, FileNotFoundError) as backup_error:
            raise ProjectFileError(
                f"The project could not be opened ({primary_error}); its recovery copy also failed ({backup_error})."
            ) from backup_error


def _atomic_write(path: Path, contents: str) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        if os.name == "posix":
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temp_path.unlink(missing_ok=True)


def save_project(
    path: Path,
    document: dict[str, Any],
    *,
    recovered_from_backup: bool = False,
) -> dict[str, Any]:
    """Atomically save JSON and keep the previous good file as ``<name>.bak``."""
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = validate_project(document)
    value["modified_at"] = utc_now()
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"

    backup = Path(f"{path}.bak")
    if path.is_file() and not recovered_from_backup:
        fd, backup_temp_name = tempfile.mkstemp(
            prefix=f".{backup.name}.", suffix=".tmp", dir=backup.parent
        )
        os.close(fd)
        backup_temp = Path(backup_temp_name)
        try:
            shutil.copy2(path, backup_temp)
            with backup_temp.open("rb") as stream:
                os.fsync(stream.fileno())
            os.replace(backup_temp, backup)
        finally:
            backup_temp.unlink(missing_ok=True)

    _atomic_write(path, payload)
    return value


def source_path_for_save(source_path: Path, project_path: Path) -> str:
    """Store linked data relative to the project when it is inside that folder."""
    source_path = Path(source_path).expanduser().resolve()
    project_dir = Path(project_path).expanduser().resolve().parent
    try:
        return source_path.relative_to(project_dir).as_posix()
    except ValueError:
        return str(source_path)


def resolve_source_path(stored_path: str, project_path: Path) -> Path:
    path = Path(stored_path).expanduser()
    if not path.is_absolute():
        path = Path(project_path).expanduser().resolve().parent / path
    return path.resolve()


def _migrate_v67_to_v68(value: dict[str, Any]) -> dict[str, Any]:
    """Migrate report page visuals from strings to explicit placement dictionaries."""
    from uuid import uuid4
    migrated = deepcopy(value)
    report = migrated.get("report")
    if isinstance(report, dict):
        pages = report.get("pages")
        if isinstance(pages, list):
            for page in pages:
                if isinstance(page, dict):
                    visuals = page.get("visuals")
                    if isinstance(visuals, list):
                        new_visuals = []
                        x_offset = 14
                        y_row2 = 108
                        for index, v in enumerate(visuals):
                            if isinstance(v, str):
                                new_visuals.append({
                                    "id": str(uuid4()),
                                    "type": "column" if "revenue" in v.lower() else "card",
                                    "title": v,
                                    "x": x_offset + (index * 344) % 688,
                                    "y": y_row2 if "revenue" in v.lower() else 14,
                                    "width": 330 if "revenue" in v.lower() else 120,
                                    "height": 248 if "revenue" in v.lower() else 80
                                })
                        page["visuals"] = new_visuals
    migrated["format_version"] = 68
    return migrated


def _migrate_v68_to_v69(value: dict[str, Any]) -> dict[str, Any]:
    """Enable saved explicit aggregations for visual measure fields."""
    migrated = deepcopy(value)
    migrated["format_version"] = 69
    return migrated


def _migrate_v69_to_v70(value: dict[str, Any]) -> dict[str, Any]:
    """Add saved source-to-target interaction settings to report pages."""
    migrated = deepcopy(value)
    report = migrated.get("report")
    if isinstance(report, dict):
        for page in report.get("pages", []):
            if isinstance(page, dict):
                page.setdefault("visual_interactions", [])
    migrated["format_version"] = 70
    return migrated


def _migrate_v70_to_v71(value: dict[str, Any]) -> dict[str, Any]:
    """Add saved data-label and legend visibility to report visuals."""
    migrated = deepcopy(value)
    report = migrated.get("report")
    if isinstance(report, dict):
        for page in report.get("pages", []):
            if not isinstance(page, dict):
                continue
            for visual in page.get("visuals", []):
                if isinstance(visual, dict):
                    visual.setdefault("show_data_labels", False)
                    visual.setdefault("show_legend", False)
    migrated["format_version"] = 71
    return migrated


def _migrate_v71_to_v72(value: dict[str, Any]) -> dict[str, Any]:
    """Enable optional page-scoped groups for report visuals."""
    migrated = deepcopy(value)
    migrated["format_version"] = 72
    return migrated


def _migrate_v72_to_v73(value: dict[str, Any]) -> dict[str, Any]:
    """Add a saved report-wide theme, defaulting existing projects to Default."""
    migrated = deepcopy(value)
    report = migrated.get("report")
    if isinstance(report, dict):
        report.setdefault("theme", "Default")
    migrated["format_version"] = 73
    return migrated


def _migrate_v73_to_v74(value: dict[str, Any]) -> dict[str, Any]:
    """Remove untouched demo visuals from projects made by the old starter template."""
    migrated = deepcopy(value)
    layouts = (
        ("card", "Revenue KPI", 14, 14, 120, 80),
        ("card", "Cost KPI", 148, 14, 120, 80),
        ("card", "Margin KPI", 282, 14, 120, 80),
        ("card", "Units KPI", 416, 14, 120, 80),
        ("card", "Orders KPI", 550, 14, 120, 80),
        ("column", "Monthly revenue", 14, 108, 330, 248),
        ("bar", "Region revenue", 358, 108, 330, 248),
    )
    default_keys = {
        "id", "type", "title", "x", "y", "width", "height",
        "show_data_labels", "show_legend",
    }
    report = migrated.get("report")
    if isinstance(report, dict):
        for page in report.get("pages", []):
            if not isinstance(page, dict):
                continue
            if page.get("visual_interactions") or page.get("visual_filters"):
                continue
            visuals = page.get("visuals")
            if not isinstance(visuals, list):
                continue
            matches = []
            for layout in layouts:
                match = next((
                    index for index, visual in enumerate(visuals)
                    if isinstance(visual, dict)
                    and visual.get("type") == layout[0]
                    and visual.get("title") == layout[1]
                    and tuple(visual.get(key) for key in ("x", "y", "width", "height")) == layout[2:]
                    and set(visual).issubset(default_keys)
                    and not visual.get("show_data_labels", False)
                    and not visual.get("show_legend", False)
                ), None)
                if match is None:
                    matches = []
                    break
                matches.append(match)
            if len(matches) == len(layouts):
                starter_indexes = set(matches)
                page["visuals"] = [
                    visual for index, visual in enumerate(visuals)
                    if index not in starter_indexes
                ]
    migrated["format_version"] = 74
    return migrated


def _migrate_v74_to_v75(value: dict[str, Any]) -> dict[str, Any]:
    """Allow optional saved Power Query M editor text on data sources."""
    migrated = deepcopy(value)
    migrated["format_version"] = 75
    return migrated


def _migrate_v75_to_v76(value: dict[str, Any]) -> dict[str, Any]:
    """Add a project-level collection for Power Query parameters."""
    migrated = deepcopy(value)
    migrated.setdefault("query_parameters", [])
    migrated["format_version"] = 76
    return migrated


def _migrate_v76_to_v77(value: dict[str, Any]) -> dict[str, Any]:
    """Allow optional description, display-folder, and hidden measure metadata."""
    migrated = deepcopy(value)
    migrated["format_version"] = 77
    return migrated


def _migrate_v77_to_v78(value: dict[str, Any]) -> dict[str, Any]:
    """Add the project-level Power Query scalar function registry."""
    migrated = deepcopy(value)
    migrated.setdefault("query_functions", [])
    migrated["format_version"] = 78
    return migrated


def _migrate_v78_to_v79(value: dict[str, Any]) -> dict[str, Any]:
    """Add per-column default summarization metadata to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        tables = model.setdefault("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if isinstance(table, dict):
                    table.setdefault("column_summarizations", {})
    migrated["format_version"] = 79
    return migrated


def _migrate_v79_to_v80(value: dict[str, Any]) -> dict[str, Any]:
    """Add per-category Sort by Column metadata to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        tables = model.setdefault("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if isinstance(table, dict):
                    table.setdefault("column_sort_by", {})
    migrated["format_version"] = 80
    return migrated


def _migrate_v80_to_v81(value: dict[str, Any]) -> dict[str, Any]:
    """Add per-column Group by columns metadata to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        tables = model.setdefault("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if isinstance(table, dict):
                    table.setdefault("group_by_columns", {})
    migrated["format_version"] = 81
    return migrated


def _migrate_v81_to_v82(value: dict[str, Any]) -> dict[str, Any]:
    """Add an optional featured-table key column to model tables."""
    migrated = deepcopy(value)
    model = migrated.setdefault("model", {})
    if isinstance(model, dict):
        tables = model.setdefault("tables", [])
        if isinstance(tables, list):
            for table in tables:
                if isinstance(table, dict):
                    table.setdefault("key_column", None)
    migrated["format_version"] = 82
    return migrated


def _migrate_v82_to_v83(value: dict[str, Any]) -> dict[str, Any]:
    """Enable saved M sparse-boundary row transformations."""
    migrated = deepcopy(value)
    migrated["format_version"] = 83
    return migrated


def _migrate_v83_to_v84(value: dict[str, Any]) -> dict[str, Any]:
    """Keep the old explicit "" missing part on saved split steps (Task 209).

    Projects saved before Task 209 replayed a missing split part as "". Steps without a
    missing_part key get missing_part = "" so they keep that behaviour; new UI steps stay keyless (null).
    """
    migrated = deepcopy(value)
    sources = migrated.get("data_sources")
    if isinstance(sources, list):
        for source in sources:
            if not isinstance(source, dict):
                continue
            steps = source.get("transform_steps")
            if not isinstance(steps, list):
                continue
            for step in steps:
                if (
                    isinstance(step, dict)
                    and step.get("op") in ("split_column", "split_column_by_each_delimiter")
                    and "missing_part" not in step
                ):
                    step["missing_part"] = ""
    migrated["format_version"] = 84
    return migrated


def _migrate_v84_to_v85(value: dict[str, Any]) -> dict[str, Any]:
    """Format v85 adds the optional large-data store settings on csv/parquet sources.

    Nothing existing changes: a v84 project has no store key, so only the version moves.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 85
    return migrated


def _migrate_v85_to_v86(value: dict[str, Any]) -> dict[str, Any]:
    """Format v86 adds the optional store.derived record on csv store sources.

    Nothing existing changes: a v85 project has no derived key, so only the version moves. A file
    that is older than v86 but carries one is refused, because no build before v86 writes it.
    """
    for source in value.get("data_sources", []) if isinstance(value.get("data_sources"), list) else []:
        store = source.get("store") if isinstance(source, dict) else None
        if isinstance(store, dict) and "derived" in store:
            raise ProjectFileError(
                "A project saved before format version 86 cannot contain a derived-table record "
                f"({source.get('id')!r})."
            )
    migrated = deepcopy(value)
    migrated["format_version"] = 86
    return migrated


def _migrate_v86_to_v87(value: dict[str, Any]) -> dict[str, Any]:
    """Format v87 raises the largest saved Keep/Remove top rows count on a derived step to 1,000,000.

    Nothing existing changes: every v86 record is still valid, so only the version moves. The bump
    exists so that an older build, whose limit is 100,000, refuses a newer file with
    UnsupportedProjectVersion instead of falling back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 87
    return migrated


def _migrate_v88_to_v89(value: dict[str, Any]) -> dict[str, Any]:
    """Format v89 lets a derived record list filter_rows steps with the four numeric operators (greater_than,
    greater_than_or_equal, less_than, less_than_or_equal).

    Nothing existing changes: every v88 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses these operators, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 89
    return migrated


def _migrate_v89_to_v90(value: dict[str, Any]) -> dict[str, Any]:
    """Format v90 lets a derived record list sort_rows steps (a column and the direction "asc" or "desc").

    Nothing existing changes: every v89 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses this step, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 90
    return migrated


def _migrate_v90_to_v91(value: dict[str, Any]) -> dict[str, Any]:
    """Format v91 lets a derived record list filter_rows steps with the six date operators (date_before, date_after,
    date_on_or_after, date_on_or_before with a date or datetime value; is_earliest and is_latest with none).

    Nothing existing changes: every v90 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses these operators, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 91
    return migrated


def _migrate_v91_to_v92(value: dict[str, Any]) -> dict[str, Any]:
    """Format v92 lets a derived record list convert_type steps (a column and the type "text").

    Nothing existing changes: every v91 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses this step, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 92
    return migrated


def _migrate_v92_to_v93(value: dict[str, Any]) -> dict[str, Any]:
    """Format v93 lets a convert_type step in a derived record name date, datetime, whole_number, decimal_number or
    boolean as well as text.

    Nothing existing changes: every v92 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses these types, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 93
    return migrated


def _check_query_files(source: dict[str, Any]) -> None:
    """The files a query script reads (CSV1): at most 8 entries, each exactly ``script_path`` and ``path``, both text of
    at most 1,024 characters, with each script path listed once."""
    files = source["files"]
    if not isinstance(files, list) or len(files) > 8:
        raise ProjectFileError(f"The query {source['id']!r} must list at most 8 files it reads.")
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {"script_path", "path"}:
            raise ProjectFileError(f"A file entry of the query {source['id']!r} must hold a script_path and a path.")
        for key in ("script_path", "path"):
            if not isinstance(entry[key], str) or not entry[key] or len(entry[key]) > 1024:
                raise ProjectFileError(
                    f"A file entry of the query {source['id']!r} needs a {key} of 1 to 1,024 characters."
                )
        if entry["script_path"] in seen:
            raise ProjectFileError(f"The query {source['id']!r} lists the script path {entry['script_path']!r} twice.")
        seen.add(entry["script_path"])


def _migrate_v99_to_v100(value: dict[str, Any]) -> dict[str, Any]:
    """Version 100 lets a table or matrix visual carry ``conditional_formats`` (UX4.7): per value field a background colour, a
    font colour and data bars. A visual without the key draws as before, so only the version moves."""
    migrated = deepcopy(value)
    migrated["format_version"] = 100
    return migrated


def _migrate_v100_to_v101(value: dict[str, Any]) -> dict[str, Any]:
    """Version 101 lets a derived store record carry ``failed_marks`` (OI-474). A record without the key reads as
    before, so only the version moves."""
    migrated = deepcopy(value)
    migrated["format_version"] = 101
    return migrated


def _migrate_v98_to_v99(value: dict[str, Any]) -> dict[str, Any]:
    """Version 99 lets a data source carry ``import_rules`` (UX4.1): 2 means the table was imported by a build that reads
    grouped numbers as numbers, names a repeated header ``Name_1`` and types a column with no value ``any``. A source without
    the key is rules 1 (every earlier import) and keeps reading as before. Only the version moves."""
    migrated = deepcopy(value)
    migrated["format_version"] = 99
    return migrated


def _migrate_v97_to_v98(value: dict[str, Any]) -> dict[str, Any]:
    """Version 98 lets a query written as a script read a project parameter (REF1a). Nothing existing changes: a v97
    script reads no parameter (it was refused as an unbound name), so only the version moves. The bump makes an
    older build refuse a newer file with UnsupportedProjectVersion."""
    migrated = deepcopy(value)
    migrated["format_version"] = 98
    return migrated


def _migrate_v96_to_v97(value: dict[str, Any]) -> dict[str, Any]:
    """Version 97 lets a model table carry ``column_formats`` (a number format on a loaded numeric source column).

    Nothing existing changes: only the version moves.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 97
    return migrated


def _migrate_v95_to_v96(value: dict[str, Any]) -> dict[str, Any]:
    """Version 96 lets a saved measure carry ``format_string`` (its number format). Nothing existing changes: only the version moves."""
    migrated = deepcopy(value)
    migrated["format_version"] = 96
    return migrated


def _migrate_v94_to_v95(value: dict[str, Any]) -> dict[str, Any]:
    """Format v95 lets a query written as a script list the files it reads (``files``: script path and chosen path).

    Nothing existing changes: every v94 record is still valid, so only the version moves. The bump exists so that an
    older build refuses a newer file with UnsupportedProjectVersion instead of opening the query without its files.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 95
    return migrated


def _migrate_v93_to_v94(value: dict[str, Any]) -> dict[str, Any]:
    """Format v94 lets a data source be a query written as a script (kind ``m_query``): its whole table comes from an
    M script (Enter Data or ``#table``), with no file and no stored rows.

    Nothing existing changes: every v93 record is still valid, so only the version moves. The bump exists so that an
    older build refuses a newer file with UnsupportedProjectVersion instead of opening it without its script.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 94
    return migrated


def _migrate_v87_to_v88(value: dict[str, Any]) -> dict[str, Any]:
    """Format v88 lets a derived record list the value steps: filter_rows (text operators), remove_duplicates,
    remove_blank_rows, trim_text, clean_text and replace_value.

    Nothing existing changes: every v87 record is still valid, so only the version moves. The bump exists so that an
    older build, which refuses these steps, refuses a newer file with UnsupportedProjectVersion instead of falling
    back to the previous backup copy.
    """
    migrated = deepcopy(value)
    migrated["format_version"] = 88
    return migrated
