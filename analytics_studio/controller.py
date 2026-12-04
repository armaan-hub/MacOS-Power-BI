"""Python state and project lifecycle exposed to the Qt Quick interface."""

from __future__ import annotations

from collections import defaultdict
from copy import copy, deepcopy
import base64
import calendar
import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, DecimalException
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from time import monotonic as _monotonic
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from analytics_studio.store.candidate import StoreCandidate
    from analytics_studio.store.large_import import LargeImportResult
    from analytics_studio.store.session import ProjectStore
    from analytics_studio.store.table_model import StoreTableModel

from PySide6.QtCore import (
    QAbstractTableModel,
    QMarginsF,
    QModelIndex,
    QObject,
    Property,
    Qt,
    QSettings,
    QStandardPaths,
    Signal,
    Slot,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QDesktopServices,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
)
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QLineEdit, QMessageBox

from analytics_studio.project import (
    FORMAT_VERSION,
    MAX_FORMAT_VERSION,
    ProjectFileError,
    REPORT_THEMES,
    load_project,
    new_project,
    resolve_source_path,
    save_project,
    source_path_for_save,
    validate_project,
)
from analytics_studio.data_sources import DATA_SOURCE_CATALOG
from analytics_studio.file_import import (
    FileImportError,
    ImportCandidate,
    kind_for_path,
    lineaged_row,
    parse_file,
)
from analytics_studio.folder_import import parse_folder
from analytics_studio.folder_import_dialog import FolderImportDialog
from analytics_studio.inline_data import sample_candidate, source_from_candidate
from analytics_studio.m_query_source import evaluate_m_query, read_query_file, script_file_paths
from analytics_studio.query_parameters import parameter_references, parameter_values
from analytics_studio.query_functions import function_references
from analytics_studio.power_query_values import (
    cell_key,
    cell_to_text,
    is_cell_error,
    is_supported_cell_value,
    model_text_normalizer,
)
from analytics_studio.date_table_dialog import DateTableDialog
from analytics_studio.date_tables import DateTableError, validate_date_table_rows
from analytics_studio.calendar_table_dialog import CalendarTableDialog
from analytics_studio.calendar_tables import (
    calendar_expression,
    generate_calendar,
    generate_calendar_auto,
)
from analytics_studio.local_table_dialogs import (
    AppendQueriesDialog,
    CalculatedTableDialog,
    EnterDataDialog,
    MergeQueriesDialog,
    TransformDataDialog,
)
from analytics_studio.power_query_m import (
    BLANK_QUERY_TEMPLATE,
    PowerQueryMEditorDialog,
    m_compatibility_issues,
    m_script_matches_steps,
    carry_metadata_after_edit,
    script_only_query,
)
from analytics_studio.measure_dialog import MeasureDialog
from analytics_studio.calculated_column_dialog import CalculatedColumnDialog
from analytics_studio.formula_bar import FormulaBarController
from analytics_studio import dax_dates, dax_format
from analytics_studio.measures import (
    MAX_MEASURES,
    MeasureError,
    MeasureEvaluationCancelled,
    VisualAxisContext,
    acquire_engine_lock,
    release_engine_lock,
    evaluate_calculated_table,
    evaluate_calculated_columns,
    evaluate_measures,
    normalize_calculated_column,
    escape_bracket_name,
    normalize_measure,
    rename_table_references,
    tokenize,
    validate_calculated_columns,
)
from analytics_studio.measure_tasks import (
    MeasureEvaluationTask,
    create_measure_thread_pool,
)
from analytics_studio.query_engine import QueryError, append_candidates, merge_candidates
from analytics_studio.recent_sources import RecentSourcesStore
from analytics_studio.sql_server import SQLServerError, read_sql_server_object
from analytics_studio.sql_server_credentials import (
    CredentialStoreError,
    credential_account as sql_server_credential_account,
    delete_password as delete_sql_server_password,
    get_password as get_sql_server_password,
    set_password as set_sql_server_password,
)
from analytics_studio.sql_server_dialog import SQLServerImportDialog
from analytics_studio.odata import ODataError, read_odata_entity_set
from analytics_studio.odata_dialog import ODataFeedImportDialog
from analytics_studio.relationship_dialog import RelationshipDialog
from analytics_studio.group_by_columns_dialog import GroupByColumnsDialog
from analytics_studio.shape_map import (
    ShapeMapError,
    available_topology_objects,
    boundary_key_properties,
    load_boundary_features,
)
from analytics_studio.relationships import (
    RELATIONSHIP_VERSION,
    RelationshipError,
    _relationship_value_key,
    detect_relationship_candidates,
    normalize_relationships,
    propagate_relationship_filters,
    relationship_filter_directions,
)
from analytics_studio.web_import import read_web_source
from analytics_studio.web_import_dialog import WebImportDialog
from analytics_studio.transformations import (
    SUPPORTED_COLUMN_TYPES,
    SUPPORTED_MODEL_COLUMN_TYPES,
    TransformationError,
    apply_transformations,
    canonical_column_type,
    column_types_after_steps,
    count_conversion_errors,
    infer_column_types,
    source_column_types as source_types_of_candidate,
    validate_steps,
)


PREVIEW_ROW_LIMIT = 500
CHART_TYPES = {"column", "bar", "line"}
logger = logging.getLogger(__name__)
# Axis cards offered per chart type: (X-axis header key, Y-axis header key).
# The Title switch works on every listed type; a header key is set only where it
# changes pixels in ChartCard.qml (checked with offscreen grabs), else None.
AXIS_CARD_TOGGLES: dict[str, tuple[str | None, str | None]] = {
    "column": ("show_x_axis", "show_y_axis"),
    "bar": ("show_x_axis", "show_y_axis"),
    "area": ("show_x_axis", "show_y_axis"),
    "lineClusteredColumn": ("show_x_axis", "show_y_axis"),
    "line": ("show_x_axis", "show_y_axis"),
}
X_AXIS_CARD_TYPES = set(AXIS_CARD_TOGGLES)
Y_AXIS_CARD_TYPES = set(AXIS_CARD_TOGGLES)
# Gridlines draw nothing on these types.
NO_GRIDLINES_CARD_TYPES = {"funnel"}
CHART_VISUALS = {"Monthly revenue", "Region revenue"}


def _profile_cell_type(value: Any) -> str:
    if is_cell_error(value):
        return "error"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float, Decimal)):
        return "number"
    if isinstance(value, datetime):
        return "datetime"
    if isinstance(value, date):
        return "date"
    if isinstance(value, time):
        return "time"
    return "text"


def _format_store_cell(
    val: Any,
    app_type: str | None,
    target: str,
    source_arrow_type: str | None = None,
) -> Any:
    """Format a raw store cell for profile topValues or export_data_path CSV.

    target: 'profile' -> (formatted_text, cell_type)
            'export'  -> formatted_text
    """
    if val is None:
        return "" if target == "export" else None

    app_canon = canonical_column_type(app_type) if app_type else ""

    if app_canon == "date":
        if isinstance(val, (datetime, date)):
            formatted = val.strftime("%Y-%m-%d")
            return (formatted, "date") if target == "profile" else formatted

    if app_canon == "datetime":
        if isinstance(val, (datetime, date)):
            if isinstance(val, datetime):
                if target == "profile":
                    return val.isoformat(), "datetime"
                formatted = val.strftime("%Y-%m-%d %H:%M:%S")
                if val.microsecond:
                    formatted += f".{val.microsecond:06d}"
                return formatted
            else:
                formatted = val.strftime("%Y-%m-%d 00:00:00")
                return (val.strftime("%Y-%m-%d"), "date") if target == "profile" else formatted

    if isinstance(val, bool):
        if target == "profile":
            return ("TRUE" if val else "FALSE"), "boolean"
        return "True" if val else "False"

    if isinstance(val, Decimal):
        s = str(val)
        if source_arrow_type and "decimal128" in source_arrow_type:
            m = re.search(r"decimal128\(\d+,\s*(\d+)\)", source_arrow_type)
            if m:
                scale = int(m.group(1))
                parts = s.split(".")
                if len(parts) == 1:
                    s = parts[0] + "." + "0" * scale if scale > 0 else parts[0]
                else:
                    int_part, frac = parts[0], parts[1]
                    if len(frac) < scale:
                        s = int_part + "." + frac.ljust(scale, "0")
                    elif len(frac) > scale:
                        s = int_part + "." + frac[:scale]
        return (s, "number") if target == "profile" else s

    if isinstance(val, (int, float)):
        return (str(val), "number") if target == "profile" else str(val)

    if target == "profile":
        return str(val), "text"
    return str(val)


def _model_candidate_with_format_errors_as_blank(
    candidate: ImportCandidate,
) -> ImportCandidate:
    """Return a model-facing copy where typed conversion errors load as blanks.

    Power Query keeps the original error-bearing candidate for previews and M
    operations. The semantic model receives blank values for the DataFormat.Error
    cells observed during the Power BI Desktop comparison, and its text columns
    follow the VertiPaq load rules (trailing spaces dropped, ASCII-case variants
    stored under their first-seen spelling) observed in the same comparison.
    """
    normalizers = {header: model_text_normalizer() for header in candidate.headers}
    rows = []
    for row in candidate.rows:
        values = {
            key: (
                None
                if is_cell_error(value)
                and getattr(value, "reason", "") == "DataFormat.Error"
                else normalizers[key](value) if key in normalizers else value
            )
            for key, value in row.items()
        }
        rows.append(lineaged_row(values, row))
    return ImportCandidate(
        kind=candidate.kind,
        headers=list(candidate.headers),
        rows=rows,
        options=dict(candidate.options),
        notices=list(candidate.notices),
        source_id=candidate.source_id,
        header_row_used=candidate.header_row_used,
    )


def _rename_table_references_in_project(
    project: dict[str, Any], old_name: str, new_name: str
) -> None:
    """Preserve DAX and calculated-table bindings when a model table is renamed."""
    model = project.get("model", {})
    for measure in model.get("measures", []):
        measure["expression"] = rename_table_references(
            measure["expression"], old_name, new_name
        )
    for table in model.get("tables", []):
        for calculated_column in table.get("calculated_columns", []):
            calculated_column["expression"] = rename_table_references(
                calculated_column["expression"], old_name, new_name
            )
    for source in project.get("data_sources", []):
        definition = source.get("query_definition", {})
        if (
            definition.get("operation") == "calculated_table"
            and str(definition.get("source_table", "")).casefold() == old_name.casefold()
        ):
            definition["source_table"] = new_name
            definition["expression"] = rename_table_references(
                definition["expression"], old_name, new_name
            )


def _query_deletion_blockers(
    project: dict[str, Any],
    deleted_source_ids: set[str],
    *,
    active_source_id: str | None,
) -> list[str]:
    """Describe project objects that would be left pointing at deleted tables."""
    if not deleted_source_ids:
        return []
    model = project.get("model", {})
    sources_by_id = {
        str(source.get("id", "")): source
        for source in project.get("data_sources", [])
    }
    tables_by_source = {
        str(table.get("source_id") or table.get("id")): table
        for table in model.get("tables", [])
    }
    deleted_tables = {
        source_id: tables_by_source.get(source_id)
        for source_id in deleted_source_ids
    }
    table_ids = set(deleted_source_ids)
    table_names: dict[str, str] = {}
    table_headers: dict[str, set[str]] = {}
    for source_id, table in deleted_tables.items():
        source = sources_by_id.get(source_id, {})
        if table is not None:
            table_ids.add(str(table.get("id", "")))
        table_names[source_id] = str(
            (table or {}).get("name")
            or source.get("query_name")
            or source.get("name")
            or source_id
        )
        table_headers[source_id] = {
            str(column).casefold()
            for column in (table or {}).get("column_types", {})
        }

    blockers: list[str] = []
    for source in project.get("data_sources", []):
        source_id = str(source.get("id", ""))
        if source_id in deleted_source_ids or source.get("kind") != "query":
            continue
        dependencies = {
            str(item)
            for item in source.get("query_definition", {}).get("source_ids", [])
        }
        missing = dependencies & deleted_source_ids
        if missing:
            names = ", ".join(table_names.get(item, item) for item in sorted(missing))
            blockers.append(
                f"query {source.get('query_name', source.get('name', source_id))!r} depends on {names}"
            )

    for relationship in model.get("relationships", []):
        endpoints = {
            str(relationship.get("from_table_id", "")),
            str(relationship.get("to_table_id", "")),
        }
        legacy_endpoints = {
            str(relationship.get("from", "")),
            str(relationship.get("to", "")),
        }
        legacy_match = any(
            endpoint == table_names.get(source_id, "")
            or endpoint == source_id
            or endpoint.startswith((
                table_names.get(source_id, "") + ".",
                table_names.get(source_id, "") + "[",
            ))
            for source_id in deleted_source_ids
            for endpoint in legacy_endpoints
        )
        if endpoints & table_ids or legacy_match:
            blockers.append("a saved model relationship uses the table")
            break

    def walk_table_references(value: Any) -> bool:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"table_id", "tableId"} and str(child) in table_ids:
                    return True
                if walk_table_references(child):
                    return True
        elif isinstance(value, list):
            return any(walk_table_references(item) for item in value)
        return False

    report = project.get("report", {})
    if walk_table_references(report):
        blockers.append("a report filter, sort, or visual binding uses the table")

    # Legacy and current visuals can bind through plain field names. The active
    # table supplies their implicit binding when a visual has no table_id.
    if active_source_id in deleted_source_ids:
        active_headers = table_headers.get(str(active_source_id), set())

        def uses_active_table(binding: Any) -> bool:
            if isinstance(binding, str):
                return binding.casefold() in active_headers
            if isinstance(binding, dict):
                bound_table_id = binding.get("table_id") or binding.get("tableId")
                if bound_table_id:
                    return str(bound_table_id) in table_ids
                return str(binding.get("column", "")).casefold() in active_headers
            if isinstance(binding, (list, tuple)):
                if len(binding) >= 2 and str(binding[0]) in table_ids:
                    return str(binding[0]) in table_ids
                return any(uses_active_table(item) for item in binding)
            return False

        for page in report.get("pages", []):
            for visual in page.get("visuals", []):
                if visual.get("table_id"):
                    continue
                fields = visual.get("fields", {})
                if isinstance(fields, dict) and any(
                    uses_active_table(binding)
                    for well in fields.values()
                    if isinstance(well, (list, tuple))
                    for binding in well
                ):
                    blockers.append(
                        f"visual {visual.get('title', 'Untitled')!r} uses a field from the active table"
                    )
                    break
            if blockers and blockers[-1].startswith("visual "):
                break

    for source in project.get("data_sources", []):
        if str(source.get("id", "")) in deleted_source_ids:
            continue
        definition = source.get("query_definition", {})
        source_table = str(definition.get("source_table", "")).casefold()
        if source_table and any(
            source_table == name.casefold() for name in table_names.values()
        ):
            blockers.append(
                f"calculated table {source.get('query_name', source.get('name', 'query'))!r} binds to the table name"
            )

    def dax_references(expression: Any) -> list[tuple[str, str]]:
        try:
            return [
                token.value.split("\0", 1)
                for token in tokenize(str(expression))
                if token.kind == "reference"
            ]
        except MeasureError:
            return []

    for measure in model.get("measures", []):
        references = dax_references(measure.get("expression", ""))
        for source_id in deleted_source_ids:
            table_name = table_names[source_id]
            if any(
                (table and table.casefold() == table_name.casefold())
                or (not table and column.casefold() in table_headers[source_id])
                for table, column in references
            ):
                blockers.append(f"measure {measure.get('name', 'Measure')!r} references {table_name!r}")
                break

    for table in model.get("tables", []):
        table_source_id = str(table.get("source_id") or table.get("id", ""))
        if table_source_id in deleted_source_ids:
            continue
        for calculated_column in table.get("calculated_columns", []):
            references = dax_references(calculated_column.get("expression", ""))
            for source_id in deleted_source_ids:
                table_name = table_names[source_id]
                if any(
                    referenced_table
                    and referenced_table.casefold() == table_name.casefold()
                    for referenced_table, _column in references
                ):
                    blockers.append(
                        "calculated column "
                        f"{calculated_column.get('name', 'Calculated column')!r} "
                        f"references {table_name!r}"
                    )
                    break
    return list(dict.fromkeys(blockers))
SUPPORTED_SOURCE_KINDS = {"csv", "excel", "json", "xml", "parquet", "sqlite", "folder", "query", "sql_server", "odata", "web"}
PATHLESS_SOURCE_KINDS = {"inline", "query", "sql_server", "odata", "web", "m_query"}
_REPORT_FIELD_ALIASES = {
    "revenue": ("revenue", "sales", "net sales", "sales amount", "sales value", "value", "gross total", "amount", "invoice total", "total sales"),
    "cost": ("cost", "total cost", "cogs", "cost amount"),
    "margin": ("margin", "profit", "gross profit", "gross margin"),
    "units": ("units", "quantity", "qty"),
    "date": ("order date", "invoice date", "transaction date", "posting date", "date"),
    "region": ("region", "emirates", "emirate", "state", "province", "country", "city", "location"),
}
_REPORT_FILTER_OPERATOR_LABELS = {
    "equals": "is",
    "not_equals": "is not",
    "is_any_of": "is any of",
    "is_none_of": "is none of",
    "relative_date": "relative date",
    "relative_time": "relative time",
    "top_n": "Top N",
    "contains": "contains",
    "does_not_contain": "does not contain",
    "begins_with": "begins with",
    "does_not_begin_with": "does not begin with",
    "ends_with": "ends with",
    "does_not_end_with": "does not end with",
    "report_month": "month is",
    "greater_than": "is greater than",
    "greater_than_or_equal": "is greater than or equal to",
    "less_than": "is less than",
    "less_than_or_equal": "is less than or equal to",
    "is_blank": "is blank",
    "is_not_blank": "is not blank",
}
_REPORT_FILTER_VALUELESS = {"is_blank", "is_not_blank"}
_REPORT_FILTER_MULTI_VALUE = {"is_any_of", "is_none_of"}
_REPORT_FILTER_RELATIVE_DATE = "relative_date"
_REPORT_FILTER_RELATIVE_TIME = "relative_time"
_REPORT_FILTER_TOP_N = "top_n"
_VISUAL_FIELD_AGGREGATIONS = {
    "sum": "Sum",
    "count": "Count",
    "average": "Average",
}
_MODEL_COLUMN_SUMMARIZATIONS = {"auto", "sum", "average", "count"}
_NUMERIC_MODEL_COLUMN_TYPES = {"whole_number", "decimal_number"}
_MODEL_SORT_COLUMN_TYPES = {
    "text", "whole_number", "decimal_number", "boolean", "date", "datetime", "time", "any",
}
_VISUAL_MEASURE_PREFIX = "__dax_measure__:"


def _visual_measure_name(binding: Any) -> str | None:
    if isinstance(binding, dict):
        value = str(binding.get("column", ""))
    elif isinstance(binding, (list, tuple)):
        value = str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
    else:
        value = str(binding)
    if not value.startswith(_VISUAL_MEASURE_PREFIX):
        return None
    name = value[len(_VISUAL_MEASURE_PREFIX):]
    return name or None


def _visual_field_column(binding: Any) -> str:
    if isinstance(binding, dict):
        return str(binding.get("column", ""))
    if isinstance(binding, (list, tuple)):
        return str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
    return str(binding)


def _visual_well_binding(
    bindings: Any, default_table_id: str
) -> tuple[str, str] | None:
    """Read a well's first field and retain its explicit model-table identity."""
    if not isinstance(bindings, list) or not bindings:
        return None
    binding = bindings[0]
    if isinstance(binding, dict):
        column = str(binding.get("column", ""))
        table_id = str(binding.get("table_id", binding.get("tableId", default_table_id)))
    elif isinstance(binding, (list, tuple)):
        if len(binding) >= 2:
            table_id, column = str(binding[0]), str(binding[1])
        elif binding:
            table_id, column = default_table_id, str(binding[0])
        else:
            return None
    else:
        table_id, column = default_table_id, str(binding)
    return (table_id, column) if column else None


def _visual_measure_binding(name: str) -> str:
    return f"{_VISUAL_MEASURE_PREFIX}{name}"


def _open_external_url(url: QUrl) -> bool:
    return QDesktopServices.openUrl(url)


_REPORT_FILTER_RELATIVE_DATE_UNITS = {
    "days", "weeks", "calendar_weeks", "months", "calendar_months",
    "years", "calendar_years",
}
_REPORT_FILTER_RELATIVE_TIME_UNITS = {"minutes", "hours"}
_REPORT_FILTER_REQUIRED_VALUE = {
    "contains", "does_not_contain", "begins_with", "does_not_begin_with",
    "ends_with", "does_not_end_with", "greater_than", "greater_than_or_equal",
    "less_than", "less_than_or_equal",
}
_REPORT_FILTER_NUMERIC_TYPES = {"whole_number", "decimal_number"}
_REPORT_FILTER_TEMPORAL_TYPES = {"date", "datetime", "time"}
_REPORT_FILTER_NUMERIC_OPERATORS = {
    "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal",
}


def _candidate_snapshot_matches(
    left: ImportCandidate, right: ImportCandidate
) -> bool:
    """Compare evaluated table content without candidate IDs or row addresses."""
    if not isinstance(left, ImportCandidate) or not isinstance(right, ImportCandidate):
        return False

    def cell_snapshot(value: Any) -> tuple[Any, ...]:
        if is_cell_error(value):
            return (
                "error", value.reason, value.message, cell_key(value.value),
                value.target_type, value.culture, value.row,
            )
        return cell_key(value)

    def row_snapshot(candidate: ImportCandidate) -> tuple[Any, ...]:
        return tuple(
            tuple(sorted(
                (str(column), cell_snapshot(value))
                for column, value in row.items()
            ))
            for row in candidate.rows
        )

    return (
        left.kind == right.kind
        and left.headers == right.headers
        and left.options == right.options
        and left.notices == right.notices
        and row_snapshot(left) == row_snapshot(right)
    )


def _report_filter_operators(column_type: str) -> list[str]:
    common = ["equals", "not_equals", "is_any_of", "is_none_of", "is_blank", "is_not_blank"]
    if column_type == "any":
        return common
    if column_type == "date":
        return [
            "equals", "not_equals", "is_any_of", "is_none_of", "relative_date",
            "greater_than", "greater_than_or_equal",
            "less_than", "less_than_or_equal", "is_blank", "is_not_blank",
        ]
    if column_type == "datetime":
        return [
            "equals", "not_equals", "is_any_of", "is_none_of", "relative_time",
            "greater_than", "greater_than_or_equal",
            "less_than", "less_than_or_equal", "is_blank", "is_not_blank",
        ]
    if column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES:
        return [
            "equals", "not_equals", "is_any_of", "is_none_of",
            "greater_than", "greater_than_or_equal",
            "less_than", "less_than_or_equal", "is_blank", "is_not_blank",
        ]
    if column_type == "boolean":
        return common
    return [
        "equals", "not_equals", "is_any_of", "is_none_of",
        "contains", "does_not_contain", "begins_with",
        "does_not_begin_with", "ends_with", "does_not_end_with", "is_blank",
        "is_not_blank",
    ]


def _report_filter_has_relative_date(report_filter: dict[str, Any]) -> bool:
    return any(
        clause.get("operator") == _REPORT_FILTER_RELATIVE_DATE
        for clause in report_filter.get("clauses", [])
    )


def _report_filter_has_relative_time(report_filter: dict[str, Any]) -> bool:
    return any(
        clause.get("operator") == _REPORT_FILTER_RELATIVE_TIME
        for clause in report_filter.get("clauses", [])
    )


def _parse_report_filter_value(value: str, column_type: str) -> Decimal | date | datetime | time | str:
    if column_type in _REPORT_FILTER_NUMERIC_TYPES:
        parsed_number = Decimal(value)
        if not parsed_number.is_finite() or (
            column_type == "whole_number"
            and parsed_number != parsed_number.to_integral_value()
        ):
            raise ValueError("Enter a finite value that matches the field's number type.")
        return parsed_number
    if column_type == "date":
        return date.fromisoformat(value)
    if column_type == "datetime":
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    if column_type == "time":
        return time.fromisoformat(value)
    return value


def _shift_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


def _shift_years(value: date, years: int) -> date:
    year = value.year + years
    return date(year, value.month, min(value.day, calendar.monthrange(year, value.month)[1]))


def _relative_period_start(anchor: date, unit: str) -> date:
    if unit == "days":
        return anchor
    if unit == "weeks":
        return anchor - timedelta(days=(anchor.weekday() + 1) % 7)
    if unit == "months":
        return anchor.replace(day=1)
    if unit == "years":
        return anchor.replace(month=1, day=1)
    raise ValueError("Unsupported relative-date unit.")


def _shift_relative_period(value: date, unit: str, count: int) -> date:
    if unit in {"days", "weeks"}:
        return value + timedelta(days=count * (7 if unit == "weeks" else 1))
    if unit == "months":
        return _shift_months(value, count)
    if unit == "years":
        return _shift_years(value, count)
    raise ValueError("Unsupported relative-date unit.")


def _relative_date_bounds(rule: dict[str, Any], anchor: date) -> tuple[date, date]:
    direction = rule["direction"]
    count = rule["count"]
    unit = rule["unit"]
    calendar_unit = unit.startswith("calendar_")
    base_unit = unit.removeprefix("calendar_")
    current_period_start = _relative_period_start(anchor, base_unit)

    if direction == "this":
        if base_unit == "days":
            return anchor, anchor
        end = _shift_relative_period(current_period_start, base_unit, 1) - timedelta(days=1)
        return current_period_start, end

    if calendar_unit:
        if direction == "last":
            end = current_period_start - timedelta(days=1)
            start = _shift_relative_period(current_period_start, base_unit, -count)
        else:
            start = _shift_relative_period(current_period_start, base_unit, 1)
            end = _shift_relative_period(start, base_unit, count) - timedelta(days=1)
        return start, end

    if direction == "last":
        end = anchor if rule["include_today"] else anchor - timedelta(days=1)
        if base_unit == "days":
            start = end - timedelta(days=count - 1)
        elif base_unit == "weeks":
            start = end - timedelta(days=(count * 7) - 1)
        elif base_unit == "months":
            start = _shift_months(end, -count) + timedelta(days=1)
        else:
            start = _shift_years(end, -count) + timedelta(days=1)
        return start, end

    start = anchor if rule["include_today"] else anchor + timedelta(days=1)
    if base_unit == "days":
        end = start + timedelta(days=count - 1)
    elif base_unit == "weeks":
        end = start + timedelta(days=(count * 7) - 1)
    elif base_unit == "months":
        end = _shift_months(start, count) - timedelta(days=1)
    else:
        end = _shift_years(start, count) - timedelta(days=1)
    return start, end


def _parse_report_datetime_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _relative_time_bounds(
    rule: dict[str, Any], anchor: datetime
) -> tuple[datetime, datetime, bool]:
    unit = rule["unit"]
    period = timedelta(minutes=1) if unit == "minutes" else timedelta(hours=1)
    if rule["direction"] == "this":
        if unit == "minutes":
            start = anchor.replace(second=0, microsecond=0)
        else:
            start = anchor.replace(minute=0, second=0, microsecond=0)
        return start, start + period, False

    span = period * rule["count"]
    if rule["direction"] == "last":
        return anchor - span, anchor, True
    return anchor, anchor + span, True


_REPORT_FILTER_VALUE_TOKEN = "__npa_pqv1__:"
_DATA_VIEW_ERROR_VALUE_TOKEN = "__npa_dvf1__error:"


def _encode_report_filter_value(value: Any) -> str:
    """Keep typed scalar categories distinct across the QML string-value filter API."""
    if value is None:
        return _REPORT_FILTER_VALUE_TOKEN + "null"
    if value == "":
        return _REPORT_FILTER_VALUE_TOKEN + "empty"
    if isinstance(value, str) and value.startswith(_REPORT_FILTER_VALUE_TOKEN):
        encoded = base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii")
        return _REPORT_FILTER_VALUE_TOKEN + "text:" + encoded.rstrip("=")
    if isinstance(value, bool):
        kind, canonical = "boolean", "true" if value else "false"
    elif isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        kind, canonical = "number", str(number.normalize()) if number else "0"
    elif isinstance(value, datetime):
        kind, canonical = "datetime", value.isoformat()
    elif isinstance(value, date):
        kind, canonical = "date", value.isoformat()
    elif isinstance(value, time):
        kind, canonical = "time", value.isoformat()
    else:
        kind, canonical = "text", cell_to_text(value)
    payload = json.dumps(
        [kind, canonical, cell_to_text(value)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return _REPORT_FILTER_VALUE_TOKEN + "value:" + encoded.rstrip("=")


def _encode_data_view_filter_value(value: Any) -> str:
    if is_cell_error(value):
        # Data-view filters operate on displayed cell values, not the source-row
        # lineage attached to each error instance.
        payload = json.dumps(cell_to_text(value), ensure_ascii=False)
        encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
        return _DATA_VIEW_ERROR_VALUE_TOKEN + encoded.rstrip("=")
    encoded = _encode_report_filter_value(value)
    token = _decode_report_filter_value(encoded)
    if token is None or token[0] != "typed":
        return encoded
    kind, canonical, _label = token[1]
    payload = json.dumps([kind, canonical], ensure_ascii=False, separators=(",", ":"))
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return _REPORT_FILTER_VALUE_TOKEN + "value:" + encoded.rstrip("=")


def _data_view_filter_value_label(value: Any, key: str) -> str:
    if is_cell_error(value):
        return f"{cell_to_text(value)} (Error)"
    return _report_filter_token_label(key)


def _disambiguate_data_view_filter_labels(values: dict[str, str]) -> dict[str, str]:
    by_label: defaultdict[str, list[str]] = defaultdict(list)
    for key, label in values.items():
        by_label[label].append(key)
    labels = dict(values)
    for label, keys in by_label.items():
        if len(keys) < 2:
            continue
        for key in keys:
            kind = (
                "Error"
                if key.startswith(_DATA_VIEW_ERROR_VALUE_TOKEN)
                else _report_filter_value_kind_label(key)
            )
            labels[key] = f"{label} ({kind})"

    # A literal value can already look like a generated type suffix (for
    # example, text "1 (Number)" beside numeric 1). Ensure the final visible
    # and accessible labels remain unique after type disambiguation.
    unique_labels: dict[str, str] = {}
    used_labels: set[str] = set()
    for key, label in labels.items():
        candidate = label
        duplicate_index = 2
        while candidate in used_labels:
            candidate = f"{label} (option {duplicate_index})"
            duplicate_index += 1
        unique_labels[key] = candidate
        used_labels.add(candidate)
    return unique_labels


def _decode_report_filter_value(value: Any) -> tuple[str, Any] | None:
    if not isinstance(value, str) or not value.startswith(_REPORT_FILTER_VALUE_TOKEN):
        return None
    payload = value[len(_REPORT_FILTER_VALUE_TOKEN):]
    if payload == "null":
        return ("null", None)
    if payload == "empty":
        return ("empty", "")
    if payload.startswith("text:"):
        encoded = payload[5:]
        try:
            decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            text = decoded.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
        return ("text", text) if text.startswith(_REPORT_FILTER_VALUE_TOKEN) else None
    if payload.startswith("value:"):
        encoded = payload[6:]
        try:
            decoded = json.loads(
                base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if (
            isinstance(decoded, list)
            and len(decoded) in {2, 3}
            and decoded[0] in {"boolean", "number", "datetime", "date", "time", "text"}
            and isinstance(decoded[1], str)
            and (len(decoded) == 2 or isinstance(decoded[2], str))
        ):
            label = decoded[2] if len(decoded) == 3 else decoded[1]
            return ("typed", (decoded[0], decoded[1], label))
    return None


def _report_filter_token_identity(
    token: tuple[str, Any] | None,
) -> tuple[str, Any] | None:
    if token is not None and token[0] == "typed":
        return ("typed", token[1][:2])
    return token


def _report_filter_value_kind_label(value: str) -> str:
    token = _decode_report_filter_value(value)
    if token is None:
        return "Text"
    if token[0] == "null":
        return "Null"
    if token[0] == "empty":
        return "Empty text"
    if token[0] == "text":
        return "Text"
    if token[0] == "typed":
        return {
            "boolean": "Boolean",
            "number": "Number",
            "datetime": "Date/time",
            "date": "Date",
            "time": "Time",
            "text": "Text",
        }.get(token[1][0], "Value")
    return "Value"


def _report_filter_token_label(value: str, *, include_type: bool = False) -> str:
    token = _decode_report_filter_value(value)
    if token is None:
        return "(Blank)" if value == "" else value
    kind, decoded = token
    if kind == "null":
        return "(Null)"
    if kind == "empty":
        return "(Empty text)"
    if kind == "typed":
        scalar_kind, _canonical, label = decoded
        label = label.upper() if scalar_kind == "boolean" else label
        return f"{label} ({_report_filter_value_kind_label(value)})" if include_type else label
    if kind == "text" and include_type:
        return f"{decoded} (Text)"
    return str(decoded)


def _disambiguate_report_filter_labels(values: dict[str, str]) -> dict[str, str]:
    by_label: defaultdict[str, list[str]] = defaultdict(list)
    for token, label in values.items():
        by_label[label].append(token)
    labels = dict(values)
    for label, tokens in by_label.items():
        if len(tokens) < 2:
            continue
        for token in tokens:
            labels[token] = f"{label} ({_report_filter_value_kind_label(token)})"
    for _ in range(len(labels)):
        collisions: defaultdict[str, list[str]] = defaultdict(list)
        for token, label in labels.items():
            collisions[label].append(token)
        duplicated = [tokens for tokens in collisions.values() if len(tokens) > 1]
        if not duplicated:
            break
        for tokens in duplicated:
            for token in tokens:
                labels[token] = (
                    f"{labels[token]} ({_report_filter_value_kind_label(token)})"
                )
    used: set[str] = set()
    for token in sorted(labels):
        label = labels[token]
        suffix = 1
        while label in used:
            label = f"{labels[token]} [{suffix}]"
            suffix += 1
        labels[token] = label
        used.add(label)
    return labels


def _report_filter_clause_matches(
    raw_value: Any,
    clause: dict[str, Any],
    column_type: str,
) -> bool:
    if is_cell_error(raw_value):
        return False
    value = None if raw_value is None else cell_to_text(raw_value)
    operator = clause["operator"]
    if column_type == "any" and operator in {
        "contains", "does_not_contain", "begins_with", "does_not_begin_with",
        "ends_with", "does_not_end_with", "greater_than", "greater_than_or_equal",
        "less_than", "less_than_or_equal", _REPORT_FILTER_RELATIVE_DATE,
        _REPORT_FILTER_RELATIVE_TIME,
    }:
        return False
    if operator == _REPORT_FILTER_TOP_N:
        return False
    if operator == "report_month":
        return value is not None and _report_month(value) == str(clause.get("value", ""))
    if operator == _REPORT_FILTER_RELATIVE_DATE:
        if column_type != "date" or clause.get("_invalid_relative_date") or not value:
            return False
        try:
            actual_date = date.fromisoformat(value)
        except (ValueError, TypeError):
            return False
        return clause["_relative_start"] <= actual_date <= clause["_relative_end"]
    if operator == _REPORT_FILTER_RELATIVE_TIME:
        if column_type != "datetime" or clause.get("_invalid_relative_time") or not value:
            return False
        try:
            actual_time = _parse_report_datetime_utc(value)
        except (ValueError, TypeError):
            return False
        return (
            clause["_relative_start"] <= actual_time
            and (
                actual_time < clause["_relative_end"]
                if not clause["_relative_end_inclusive"]
                else actual_time <= clause["_relative_end"]
            )
        )
    if operator in _REPORT_FILTER_MULTI_VALUE:
        if clause.get("_invalid_values"):
            return False
        selected_values = clause.get("_normalized_values")
        if selected_values is None:
            selected_values = frozenset(clause["values"])
        token_values = clause.get("_normalized_token_values", frozenset())
        if raw_value is None:
            is_selected = (
                ("null", None) in token_values
                or bool(clause.get("_includes_blank", "" in clause.get("values", [])))
            )
        elif raw_value == "":
            is_selected = (
                ("empty", "") in token_values
                or bool(clause.get("_includes_blank", "" in clause.get("values", [])))
            )
        else:
            actual_token = _report_filter_token_identity(
                _decode_report_filter_value(_encode_report_filter_value(raw_value))
            )
            is_selected = actual_token in {
                _report_filter_token_identity(token) for token in token_values
            }
            if not is_selected:
                legacy_values = frozenset(
                    selected for selected in selected_values
                    if _decode_report_filter_value(selected) is None
                )
                if value.startswith(_REPORT_FILTER_VALUE_TOKEN):
                    is_selected = ("text", value) in token_values or value in legacy_values
                elif column_type == "any":
                    is_selected = isinstance(raw_value, str) and raw_value in legacy_values
                elif column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES:
                    try:
                        actual_value = _parse_report_filter_value(value, column_type)
                    except (DecimalException, ValueError, TypeError):
                        return False
                    is_selected = actual_value in legacy_values
                else:
                    is_selected = value in legacy_values
        return is_selected if operator == "is_any_of" else not is_selected
    expected = clause["value"]
    expected_token = _decode_report_filter_value(expected)
    if expected_token is not None and operator in {"equals", "not_equals"}:
        kind, decoded = expected_token
        if kind == "null":
            matches = raw_value is None
        elif kind == "empty":
            matches = raw_value == ""
        elif kind == "typed":
            matches = _report_filter_token_identity(
                _decode_report_filter_value(_encode_report_filter_value(raw_value))
            ) == _report_filter_token_identity(expected_token)
        else:
            matches = raw_value == decoded
        return matches if operator == "equals" else not matches
    if column_type == "any" and operator in {"equals", "not_equals"}:
        matches = isinstance(raw_value, str) and raw_value == expected
        return matches if operator == "equals" else not matches
    if operator == "is_blank":
        return value is None or value == ""
    if operator == "is_not_blank":
        return value is not None and value != ""
    typed_comparison = column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES
    if (value is None or value == "") and typed_comparison:
        return False
    if value is None:
        return operator == "not_equals"
    if operator == "equals":
        if typed_comparison:
            try:
                return _parse_report_filter_value(value, column_type) == _parse_report_filter_value(
                    expected, column_type
                )
            except (DecimalException, ValueError, TypeError):
                return False
        return value == expected
    if operator == "not_equals":
        if typed_comparison:
            try:
                return _parse_report_filter_value(value, column_type) != _parse_report_filter_value(
                    expected, column_type
                )
            except (DecimalException, ValueError, TypeError):
                return False
        return value != expected
    if operator == "contains":
        return expected in value
    if operator == "does_not_contain":
        return expected not in value
    if operator == "begins_with":
        return value.startswith(expected)
    if operator == "does_not_begin_with":
        return not value.startswith(expected)
    if operator == "ends_with":
        return value.endswith(expected)
    if operator == "does_not_end_with":
        return not value.endswith(expected)
    if operator not in _REPORT_FILTER_NUMERIC_OPERATORS:
        return False
    try:
        actual_value = _parse_report_filter_value(value, column_type)
        expected_value = _parse_report_filter_value(expected, column_type)
        if isinstance(actual_value, str) or isinstance(expected_value, str):
            return False
        if operator == "greater_than":
            return actual_value > expected_value
        if operator == "greater_than_or_equal":
            return actual_value >= expected_value
        if operator == "less_than":
            return actual_value < expected_value
        return actual_value <= expected_value
    except (DecimalException, ValueError, TypeError):
        return False


def _report_filter_matches(
    raw_value: Any,
    report_filter: dict[str, Any],
    column_type: str,
) -> bool:
    results = [
        _report_filter_clause_matches(raw_value, clause, column_type)
        for clause in report_filter["clauses"]
    ]
    return all(results) if report_filter["logic"] == "and" else any(results)


def _compile_report_filter(
    report_filter: dict[str, Any],
    column_type: str,
    anchor_date: date,
    anchor_time: datetime,
) -> dict[str, Any]:
    compiled = deepcopy(report_filter)
    for clause in compiled["clauses"]:
        if clause["operator"] == _REPORT_FILTER_RELATIVE_DATE:
            if column_type != "date":
                clause["_invalid_relative_date"] = True
            else:
                try:
                    clause["_relative_start"], clause["_relative_end"] = (
                        _relative_date_bounds(clause, anchor_date)
                    )
                except (OverflowError, ValueError):
                    clause["_invalid_relative_date"] = True
            continue
        if clause["operator"] == _REPORT_FILTER_RELATIVE_TIME:
            if column_type != "datetime":
                clause["_invalid_relative_time"] = True
            else:
                try:
                    (
                        clause["_relative_start"],
                        clause["_relative_end"],
                        clause["_relative_end_inclusive"],
                    ) = _relative_time_bounds(clause, anchor_time)
                except (OverflowError, ValueError, TypeError):
                    clause["_invalid_relative_time"] = True
            continue
        if clause["operator"] not in _REPORT_FILTER_MULTI_VALUE:
            continue
        values = clause["values"]
        clause["_includes_blank"] = "" in values
        clause["_normalized_token_values"] = frozenset(
            _report_filter_token_identity(token) for value in values
            if (token := _decode_report_filter_value(value)) is not None
        )
        try:
            if column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES:
                clause["_normalized_values"] = frozenset(
                    _parse_report_filter_value(value, column_type)
                    for value in values
                    if value != "" and _decode_report_filter_value(value) is None
                )
            else:
                clause["_normalized_values"] = frozenset(
                    value for value in values
                    if _decode_report_filter_value(value) is None
                )
        except (DecimalException, ValueError, TypeError):
            clause["_invalid_values"] = True
    return compiled


def _report_filter_summary(clauses: list[dict[str, Any]], logic: str) -> str:
    summaries = []
    symbols = {
        "equals": "=", "not_equals": "≠", "greater_than": ">",
        "greater_than_or_equal": "≥", "less_than": "<", "less_than_or_equal": "≤",
    }
    for clause in clauses:
        operator = clause["operator"]
        if operator == _REPORT_FILTER_RELATIVE_DATE:
            unit_names = {
                "days": "day", "weeks": "week", "calendar_weeks": "calendar week",
                "months": "month", "calendar_months": "calendar month",
                "years": "year", "calendar_years": "calendar year",
            }
            direction = clause["direction"]
            unit_name = unit_names[clause["unit"]]
            if direction == "this":
                summaries.append(f"in this {unit_name}")
            else:
                count = clause["count"]
                plural_unit = unit_name if count == 1 else f"{unit_name}s"
                summary = f"in the {direction} {count} {plural_unit}"
                if not clause["unit"].startswith("calendar_"):
                    summary += " including today" if clause["include_today"] else " excluding today"
                summaries.append(summary)
        elif operator == _REPORT_FILTER_RELATIVE_TIME:
            unit_name = "minute" if clause["unit"] == "minutes" else "hour"
            if clause["direction"] == "this":
                summaries.append(f"in this {unit_name}")
            else:
                count = clause["count"]
                plural_unit = unit_name if count == 1 else f"{unit_name}s"
                summaries.append(f"in the {clause['direction']} {count} {plural_unit}")
        elif operator == _REPORT_FILTER_TOP_N:
            order_by = clause.get("order_by", {})
            summaries.append(
                f"{clause['direction'].title()} {clause['count']} by {order_by.get('column', 'value')}"
            )
        elif operator in _REPORT_FILTER_VALUELESS:
            summaries.append(_REPORT_FILTER_OPERATOR_LABELS[operator])
        elif operator in _REPORT_FILTER_MULTI_VALUE:
            values = [
                _report_filter_token_label(item, include_type=True)
                for item in clause["values"]
            ]
            preview = ", ".join(values[:3])
            if len(values) > 3:
                preview += f", +{len(values) - 3} more"
            summaries.append(f"{_REPORT_FILTER_OPERATOR_LABELS[operator]} {preview}")
        else:
            label = symbols.get(operator, _REPORT_FILTER_OPERATOR_LABELS[operator])
            value = _report_filter_token_label(clause["value"], include_type=True)
            summaries.append(f"{label} {value}")
    return f" {logic.upper()} ".join(summaries)


def _normalized_header(value: str) -> str:
    return "".join(char for char in value.casefold() if char.isalnum())


def _report_field(headers: list[str], role: str) -> str | None:
    by_key = {_normalized_header(header): header for header in headers}
    for alias in _REPORT_FIELD_ALIASES[role]:
        found = by_key.get(_normalized_header(alias))
        if found is not None:
            return found
    return None


def _report_number(value: Any) -> Decimal | None:
    if value is None or is_cell_error(value):
        return None
    text = cell_to_text(value).strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    for marker in ("AED", "USD", "EUR", "GBP", "د.إ"):
        text = text.replace(marker, "")
    try:
        number = Decimal(text.replace(",", "").strip())
    except (DecimalException, ValueError):
        return None
    if not number.is_finite():
        return None
    return -number if negative else number


def _report_cell_text(value: Any) -> str:
    """Render report cells without hiding Null, Error, false, or numeric zero."""
    return "(null)" if value is None else cell_to_text(value)


def _shape_join_key(value: Any) -> str:
    if value is None or is_cell_error(value):
        return ""
    return _report_cell_text(value).strip().casefold()


def _model_sort_scalar_family(value: Any) -> str | None:
    """Classify supported scalar cells without conflating bools and numbers."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float, Decimal)):
        return "number"
    if isinstance(value, datetime):
        return "datetime-aware" if value.utcoffset() is not None else "datetime-naive"
    if isinstance(value, date):
        return "date"
    if isinstance(value, time):
        return "time-aware" if value.utcoffset() is not None else "time-naive"
    if isinstance(value, str):
        return "text"
    return None


def _model_sort_value_key(value: Any, type_name: str) -> tuple[str, tuple[Any, ...]]:
    """Build a deterministic typed ascending key for a supported model scalar."""
    if not is_supported_cell_value(value) or is_cell_error(value):
        raise ValueError("contains an unsupported value")
    family = _model_sort_scalar_family(value)
    if type_name == "any":
        if family is None:
            raise ValueError("contains an unsupported value")
        declared_family = family
    else:
        declared_family = type_name

    if declared_family in {"whole_number", "decimal_number", "number"}:
        if isinstance(value, bool):
            raise ValueError("does not contain numeric values")
        number = _report_number(value)
        if number is None:
            raise ValueError("does not contain numeric values")
        if declared_family in {"whole_number"} and number != number.to_integral_value():
            raise ValueError("contains a non-integer value for a whole-number column")
        return "number", (number,)

    if declared_family == "boolean":
        if isinstance(value, bool):
            boolean_value = value
        elif isinstance(value, str) and value.strip().casefold() in {"true", "false"}:
            boolean_value = value.strip().casefold() == "true"
        else:
            raise ValueError("does not contain boolean values")
        return "boolean", (boolean_value,)

    if declared_family == "text":
        if not isinstance(value, str):
            raise ValueError("does not contain text values")
        return "text", (value.casefold(), value)

    if declared_family == "date":
        if isinstance(value, datetime):
            raise ValueError("does not contain date-only values")
        if isinstance(value, date):
            parsed_date = value
        elif isinstance(value, str):
            try:
                parsed_date = date.fromisoformat(value)
            except ValueError as exc:
                try:
                    parsed_date = datetime.fromisoformat(
                        value.replace("Z", "+00:00")
                    ).date()
                except ValueError:
                    raise ValueError("contains an invalid date value") from exc
        else:
            raise ValueError("does not contain date values")
        return "date", (parsed_date.toordinal(),)

    if declared_family == "datetime" or declared_family.startswith("datetime-"):
        if isinstance(value, datetime):
            parsed_datetime = value
        elif isinstance(value, str):
            try:
                parsed_datetime = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("contains an invalid datetime value") from exc
        else:
            raise ValueError("does not contain datetime values")
        if parsed_datetime.utcoffset() is None:
            return "datetime-naive", (parsed_datetime.isoformat(),)
        utc_value = parsed_datetime.astimezone(timezone.utc)
        return "datetime-aware", (utc_value.isoformat(), parsed_datetime.isoformat())

    if declared_family == "time" or declared_family == "time-naive":
        if isinstance(value, time):
            parsed_time = value
        elif isinstance(value, str):
            try:
                parsed_time = time.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("contains an invalid time value") from exc
        else:
            raise ValueError("does not contain time values")
        if parsed_time.utcoffset() is not None:
            raise ValueError("timezone-aware time values are unsupported")
        return "time-naive", (
            parsed_time.hour, parsed_time.minute, parsed_time.second,
            parsed_time.microsecond,
        )

    if declared_family == "time-aware":
        raise ValueError("timezone-aware time values are unsupported")

    raise ValueError("has an unsupported model column type")


def _report_month(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m")
    except ValueError:
        pass
    for format_string in ("%d-%b-%Y", "%d-%B-%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, format_string).strftime("%Y-%m")
        except ValueError:
            continue
    return None


def _format_report_number(value: Decimal | bool | str, format_string: str | None = None) -> str:
    """A measure value as shown on cards, tables and the measure list (text and True/False pass through).

    ``format_string`` is the measure's saved number format (FMT1a); None is General, the output without it is unchanged.
    Dates, text, True/False, NaN and infinity keep their output whatever the format.
    """
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, str):
        return value
    if dax_dates.is_date(value):
        return dax_dates.date_text(value)
    if isinstance(value, (int, float)):
        value = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    if format_string is not None and value.is_finite():
        return dax_format.display_measure_number(value, format_string)
    if value.is_nan():
        return "NaN"
    if value.is_infinite():
        return "-Infinity" if value < 0 else "Infinity"
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"


def _chart_value_text(value: object, format_string: str | None) -> str | None:
    """FMT2: a chart value label as the measure's number format shows it, from the exact Decimal value.

    None (no ``text`` key) when the measure has no format, or the value is missing, not a finite Decimal
    (booleans, dates, text, NaN and infinity keep the raw label).
    """
    if format_string is None or not isinstance(value, Decimal) or not value.is_finite():
        return None
    return _format_report_number(value, format_string)


def _require_unique_relationship_values(
    rows: list[dict[str, Any]],
    column: str,
    table_name: str,
    column_type: str,
) -> None:
    seen: set[Any] = set()
    for row in rows:
        try:
            key = _relationship_value_key(row.get(column), column_type)
        except RelationshipError as exc:
            raise RelationshipError(f"{table_name}[{column}] {exc}") from exc
        if key in seen:
            raise RelationshipError(
                f"{table_name}[{column}] must contain unique values, including blanks, "
                "when selected as the one side. Remove duplicates, change cardinality, "
                "or reverse the relationship direction."
            )
        seen.add(key)


def _web_table_name(url: str, options: dict[str, Any]) -> str:
    resource_type = options.get("resource_type")
    if resource_type == "html_table":
        return f"Web Table {options.get('table_index', 0) + 1}"
    if resource_type == "json":
        path = options.get("json_path", [])
        if path:
            return str(path[-1]) if isinstance(path[-1], str) else f"Web Table {path[-1] + 1}"
        return "Web Data"
    leaf = url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    stem = Path(leaf).stem.strip()
    return stem or f"Web {str(resource_type or 'data').title()}"


class CsvTableModel(QAbstractTableModel):
    """Read-only table preview, showing one bounded 500-row page at a time."""

    pageChanged = Signal()
    dataReplaced = Signal()
    sortChanged = Signal()
    filterChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._headers: list[str] = []
        self._column_types: dict[str, str] = {}
        self._rows: list[dict[str, Any]] = []
        self._source_rows: list[dict[str, Any]] = []
        self._all_rows: list[dict[str, Any]] = []
        self._page_index = 0
        self._table_key = ""
        self._sort_by_table: dict[str, tuple[str, str]] = {}
        self._filters_by_table: dict[str, dict[str, dict[str, Any]]] = {}
        self._column_filters: dict[str, dict[str, Any]] = {}
        self._sort_column = ""
        self._sort_direction = ""

    def replace_data(
        self,
        headers: list[str],
        rows: list[dict[str, Any]],
        table_key: str | None = None,
        column_types: dict[str, str] | None = None,
    ) -> None:
        self.beginResetModel()
        self._headers = list(headers)
        self._column_types = dict(column_types or {})
        self._source_rows = list(rows)
        self._table_key = str(table_key or "")
        self._sort_column, self._sort_direction = self._sort_by_table.get(
            self._table_key, ("", "")
        )
        self._column_filters = deepcopy(
            self._filters_by_table.get(self._table_key, {})
        )
        self._column_filters = {
            column: rule for column, rule in self._column_filters.items()
            if column in self._headers
        }
        self._prune_stale_value_filter_keys()
        if self._table_key:
            self._filters_by_table[self._table_key] = deepcopy(self._column_filters)
        if self._sort_column not in self._headers:
            self._sort_column = ""
            self._sort_direction = ""
            self._sort_by_table.pop(self._table_key, None)
        self._apply_sort()
        self._page_index = 0
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()
        self.sortChanged.emit()
        self.dataReplaced.emit()

    def _prune_stale_value_filter_keys(self) -> None:
        for column, rule in list(self._column_filters.items()):
            if rule.get("operator") != "values":
                continue
            requested = {
                key for key in rule.get("keys", []) if isinstance(key, str)
            }
            present: set[str] = set()
            if requested:
                for row in self._source_rows:
                    key = _encode_data_view_filter_value(row.get(column))
                    if key in requested:
                        present.add(key)
                        if present == requested:
                            break
            rule["keys"] = sorted(present)
            if rule.get("all", True) and not present:
                self._column_filters.pop(column, None)

    def _sort_key(self, value: Any, column: str) -> tuple[Any, ...]:
        if value is None:
            return (0, "")
        if is_cell_error(value):
            return (1, cell_to_text(value).casefold())
        column_type = self._column_types.get(column, "text")
        if isinstance(value, str):
            try:
                if column_type == "boolean":
                    lowered = value.strip().casefold()
                    if lowered in {"true", "false"}:
                        value = lowered == "true"
                else:
                    value = _parse_report_filter_value(value, column_type)
            except (ValueError, DecimalException):
                pass
        if isinstance(value, bool):
            return (2, int(value))
        if isinstance(value, (int, float, Decimal)):
            try:
                number = Decimal(str(value))
            except DecimalException:
                return (3, 1, cell_to_text(value).casefold())
            if not number.is_finite():
                return (3, 1, str(number).casefold())
            return (3, 0, number)
        if isinstance(value, datetime):
            return (4, value.isoformat())
        if isinstance(value, (date, time)):
            return (4, value.isoformat())
        if isinstance(value, str):
            return (5, value.casefold())
        return (6, cell_to_text(value).casefold())

    def _apply_sort(self) -> None:
        self._all_rows = self._rows_with_filters()

    def _rows_with_filters(self, exclude_column: str = "") -> list[dict[str, Any]]:
        if self._sort_column and self._sort_column in self._headers:
            column = self._sort_column
            rows = sorted(
                self._source_rows,
                key=lambda row: self._sort_key(row.get(column), column),
                reverse=self._sort_direction == "descending",
            )
        else:
            rows = list(self._source_rows)
        for column, rule in self._column_filters.items():
            if column == exclude_column:
                continue
            rows = [
                row for row in rows
                if self._matches_column_filter(row.get(column), column, rule)
            ]
        return rows

    def _matches_column_filter(
        self, raw_value: Any, column: str, rule: dict[str, Any]
    ) -> bool:
        operator = rule["operator"]
        if operator == "values":
            keys = set(rule.get("keys", []))
            key = _encode_data_view_filter_value(raw_value)
            return key not in keys if rule.get("all", True) else key in keys
        expected = rule["value"]
        if operator == "is_null":
            return raw_value is None
        if operator == "is_not_null":
            return raw_value is not None
        if operator == "is_blank":
            return raw_value is None or raw_value == ""
        if operator == "is_not_blank":
            return raw_value is not None and raw_value != ""
        actual_text = "(null)" if raw_value is None else cell_to_text(raw_value)
        if operator in {"equals", "not_equals"}:
            column_type = self._column_types.get(column, "text")
            if column_type in {
                "whole_number", "decimal_number", "fixed_decimal", "currency",
                "percentage", "date", "datetime", "time", "boolean",
            }:
                matched = self._sort_key(raw_value, column) == self._sort_key(
                    expected, column
                )
            else:
                matched = actual_text.casefold() == expected.casefold()
            return matched if operator == "equals" else not matched
        actual = actual_text.casefold()
        needle = expected.casefold()
        if operator == "contains":
            return needle in actual
        if operator == "does_not_contain":
            return needle not in actual
        if operator == "begins_with":
            return actual.startswith(needle)
        if operator == "does_not_begin_with":
            return not actual.startswith(needle)
        if operator == "ends_with":
            return actual.endswith(needle)
        if operator == "does_not_end_with":
            return not actual.endswith(needle)
        if raw_value is None or is_cell_error(raw_value):
            return False
        actual_key = self._sort_key(raw_value, column)
        expected_key = self._sort_key(expected, column)
        if operator == "greater_than":
            return actual_key > expected_key
        if operator == "greater_than_or_equal":
            return actual_key >= expected_key
        if operator == "less_than":
            return actual_key < expected_key
        if operator == "less_than_or_equal":
            return actual_key <= expected_key
        return True

    @Property("QVariantList", notify=filterChanged)
    def activeFilterColumns(self) -> list[str]:  # noqa: N802
        return list(self._column_filters)

    @Slot(str, result=bool)
    def isColumnFiltered(self, column: str) -> bool:  # noqa: N802
        return column in self._column_filters

    @Slot(str, result="QVariantMap")
    def columnFilter(self, column: str) -> dict[str, Any]:  # noqa: N802
        return deepcopy(self._column_filters.get(column, {}))

    @Slot(str, str, result="QVariantMap")
    def columnFilterValues(self, column: str, search: str) -> dict[str, Any]:  # noqa: N802
        """Search the full distinct preview domain after other-column filters."""
        if column not in self._headers:
            return {
                "values": [], "matchCount": 0, "totalCount": 0, "truncated": False
            }
        distinct: dict[str, str] = {}
        for row in self._rows_with_filters(exclude_column=column):
            raw_value = row.get(column)
            key = _encode_data_view_filter_value(raw_value)
            distinct[key] = _data_view_filter_value_label(raw_value, key)
        labels = _disambiguate_data_view_filter_labels(distinct)
        query = (search or "").strip().casefold()
        matched = [
            (key, label) for key, label in labels.items()
            if not query or query in label.casefold()
        ]
        matched.sort(key=lambda item: (item[1].casefold(), item[1], item[0]))
        return {
            "values": [
                {"key": key, "label": label}
                for key, label in matched[:2_000]
            ],
            "matchCount": len(matched),
            "totalCount": len(distinct),
            "truncated": len(matched) > 2_000,
        }

    @Slot(str, str, str)
    def setColumnFilter(self, column: str, operator: str, value: str) -> None:  # noqa: N802
        """Filter the Data view preview while leaving model and report rows intact."""
        supported = {
            "equals", "not_equals", "is_null", "is_not_null", "is_blank",
            "is_not_blank", "contains", "does_not_contain", "begins_with",
            "does_not_begin_with", "ends_with", "does_not_end_with",
            "greater_than", "greater_than_or_equal", "less_than",
            "less_than_or_equal",
        }
        if column not in self._headers or operator not in supported:
            return
        if len(value) > 2_000:
            return
        self.beginResetModel()
        self._column_filters[column] = {"operator": operator, "value": value}
        if self._table_key:
            self._filters_by_table[self._table_key] = deepcopy(self._column_filters)
        self._apply_sort()
        self._page_index = 0
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()
        self.filterChanged.emit()

    @Slot(str, bool, "QVariantList")
    def setColumnValueFilter(
        self, column: str, all_selected: bool, keys: list[str]
    ) -> None:  # noqa: N802
        """Apply a full-domain include/exclude filter to preview rows only."""
        if (
            column not in self._headers
            or not isinstance(keys, list)
            or len(keys) > 100_000
            or any(not isinstance(key, str) for key in keys)
        ):
            return
        requested = set(keys)
        present: set[str] = set()
        if requested:
            for row in self._source_rows:
                key = _encode_data_view_filter_value(row.get(column))
                if key in requested:
                    present.add(key)
                    if present == requested:
                        break
        normalized = sorted(present)
        if all_selected and not normalized:
            self.clearColumnFilter(column)
            return
        self.beginResetModel()
        self._column_filters[column] = {
            "operator": "values",
            "all": bool(all_selected),
            "keys": normalized,
        }
        if self._table_key:
            self._filters_by_table[self._table_key] = deepcopy(self._column_filters)
        self._apply_sort()
        self._page_index = 0
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()
        self.filterChanged.emit()

    @Slot(str)
    def clearColumnFilter(self, column: str) -> None:  # noqa: N802
        if column not in self._column_filters:
            return
        self.beginResetModel()
        self._column_filters.pop(column, None)
        if self._table_key:
            if self._column_filters:
                self._filters_by_table[self._table_key] = deepcopy(self._column_filters)
            else:
                self._filters_by_table.pop(self._table_key, None)
        self._apply_sort()
        self._page_index = 0
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()
        self.filterChanged.emit()

    @Property(str, notify=sortChanged)
    def sortColumn(self) -> str:  # noqa: N802
        return self._sort_column

    @Property(str, notify=sortChanged)
    def sortDirection(self) -> str:  # noqa: N802
        return self._sort_direction

    @Slot(int)
    def sortByColumn(self, column_index: int) -> None:  # noqa: N802
        if column_index < 0 or column_index >= len(self._headers):
            return
        column = self._headers[column_index]
        if column == self._sort_column:
            direction = "descending" if self._sort_direction == "ascending" else "ascending"
        else:
            direction = "ascending"
        self.beginResetModel()
        self._sort_column = column
        self._sort_direction = direction
        if self._table_key:
            self._sort_by_table[self._table_key] = (column, direction)
        self._apply_sort()
        self._page_index = 0
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()
        self.sortChanged.emit()

    def _update_page_rows(self) -> None:
        start = self._page_index * PREVIEW_ROW_LIMIT
        self._rows = self._all_rows[start:start + PREVIEW_ROW_LIMIT]

    def _set_page(self, page_index: int) -> None:
        page_count = self.pageCount
        next_index = max(0, min(page_index, max(0, page_count - 1)))
        if next_index == self._page_index:
            return
        self.beginResetModel()
        self._page_index = next_index
        self._update_page_rows()
        self.endResetModel()
        self.pageChanged.emit()

    @Property(int, notify=pageChanged)
    def currentPage(self) -> int:  # noqa: N802
        return self._page_index + 1 if self.pageCount else 0

    @Property(int, notify=pageChanged)
    def pageCount(self) -> int:  # noqa: N802
        return (len(self._all_rows) + PREVIEW_ROW_LIMIT - 1) // PREVIEW_ROW_LIMIT

    @Property(str, notify=pageChanged)
    def pageRange(self) -> str:  # noqa: N802
        if not self._all_rows:
            return "No rows"
        first_row = self._page_index * PREVIEW_ROW_LIMIT + 1
        last_row = min(first_row + len(self._rows) - 1, len(self._all_rows))
        return f"Rows {first_row:,}–{last_row:,} of {len(self._all_rows):,}"

    @Property(bool, notify=pageChanged)
    def canGoPrevious(self) -> bool:  # noqa: N802
        return self._page_index > 0

    @Property(bool, notify=pageChanged)
    def canGoNext(self) -> bool:  # noqa: N802
        return self._page_index + 1 < self.pageCount

    @Slot()
    def previousPage(self) -> None:  # noqa: N802
        if self.canGoPrevious:
            self._set_page(self._page_index - 1)

    @Slot()
    def nextPage(self) -> None:  # noqa: N802
        if self.canGoNext:
            self._set_page(self._page_index + 1)

    def clear(self) -> None:
        self._sort_by_table.clear()
        self._filters_by_table.clear()
        self.replace_data([], [])

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802 (Qt API)
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802 (Qt API)
        if parent.isValid():
            return 0
        return len(self._headers)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        if index.row() >= len(self._rows) or index.column() >= len(self._headers):
            return None
        value = self._rows[index.row()].get(self._headers[index.column()], "")
        return "(null)" if value is None else cell_to_text(value)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:  # noqa: N802 (Qt API)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self._headers):
            return self._headers[section]
        if orientation == Qt.Orientation.Vertical:
            return self._page_index * PREVIEW_ROW_LIMIT + section + 1
        return None

    def roleNames(self) -> dict[int, bytes]:  # noqa: N802 (Qt API)
        # Qt Quick TableView delegates can read the standard display role by name.
        return {int(Qt.ItemDataRole.DisplayRole): b"display"}


from analytics_studio.large_table_error import LargeTableError


class _StoreUndoRecord:
    """What "Undo last step" needs for one store table: the state just before its last step and a copy of the project
    just after it (so a later change to the project is seen and named). ``saved`` turns the record into a tombstone:
    after a save the earlier table is reclaimable, so every field that held state is released."""

    def __init__(self, **fields: Any) -> None:
        self.source_id: str = ""
        self.step_text: str = ""
        self.previous_table: str = ""
        self.tables_to_drop: list[str] = []
        self.before_project: dict[str, Any] | None = None
        self.before_candidate: Any = None
        self.before_headers: list[str] = []
        self.before_dirty: bool = False
        self.grid_view: tuple[int, Any, Any] | None = None
        self.after_project: dict[str, Any] | None = None
        self.after_candidate: Any = None
        self.saves: int = 0
        self.run_length: int = 1
        self.first_step: bool = False  # the table before the step is the raw table (no earlier step); kept after release
        self.saved: bool = False
        for name, value in fields.items():
            setattr(self, name, value)

    def release(self) -> None:
        """Become a tombstone: keep the step text and the saved mark, drop everything that held project or table state."""
        self.saved = True
        self.before_project = None
        self.before_candidate = None
        self.after_project = None
        self.after_candidate = None
        self.grid_view = None
        self.tables_to_drop = []


class StudioController(QObject):
    """Owns application state and exposes deliberate, synchronous QML APIs."""

    stateChanged = Signal()
    statusChanged = Signal(str)
    fieldQueryChanged = Signal(str)
    activeSourceReady = Signal()
    reportBusyChanged = Signal(bool)
    storeRequestsIdle = Signal()  # large-table requests: the last pending one was delivered (tests, QML)
    storeUndoChanged = Signal()  # whether "Undo last step" is available for the open large-data table changed
    storeConvertedChanged = Signal()  # the converted columns of the open large-data table changed (M1)

    # Large-table cards, visuals and the preview calculate on a background thread (Stage C3b). False keeps the
    # synchronous reader path (the one lists and validation still use); only tests switch it.
    _store_async = True

    def __init__(
        self,
        parent: QObject | None = None,
        settings: QSettings | None = None,
        *,
        app_data_dir: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._formula_bar = FormulaBarController(self)
        self._project = new_project()
        self._project_path: Path | None = None
        self._recovered_from_backup = False
        self._dirty = False
        self._current_view = "Report"
        self._active_page_id = self._project["report"]["active_page_id"]
        self._active_store_candidate: StoreCandidate | None = None
        self._headers: list[str] = []
        self._rows_backing: list[dict[str, str | None]] = []
        self._source_path: Path | None = None
        self._source_id: str | None = None
        self._active_source_id: str | None = None
        self._active_source_path: Path | None = None
        self._active_source_kind: str | None = None
        self._active_parser_options: dict[str, Any] = {}
        self._loaded_candidates: dict[str, ImportCandidate] = {}
        self._query_candidates: dict[str, ImportCandidate] = {}
        self._raw_candidates: dict[str, ImportCandidate] = {}
        self._source_load_errors: dict[str, str] = {}
        self._sql_server_passwords: dict[str, str] = {}
        self._source_warning = ""
        self._field_query = ""
        self._silent_refusal_notice_shown = False
        self._store_visual_batch_deadline: float | None = None
        self._store_visual_last_end = 0.0
        self._store_requests: Any = None  # StoreRequestManager, created on the first background request of an S1 project
        self._store_state: dict[Any, tuple[Any, str, Any]] = {}  # slot -> (key, "pending" | "done", payload)
        self._store_identity_n = 0
        self._store_identity_obj: tuple[Any, Any] | None = None
        self._store_state_emit_scheduled = False
        self._store_applied = 0  # results applied to the screen state (tests count them)
        self._store_dropped = 0  # results dropped because their key no longer matched
        self._store_preview_params: dict[str, Any] | None = None
        self._store_refresh_after_job = False  # requests were forgotten for a store job (or refused as busy): refresh at its end
        self._table_expanded: dict[str, bool] = {}
        self._field_tree_cache: list[dict[str, Any]] | None = None
        self._field_tree_flat_cache: list[dict[str, Any]] | None = None
        self._field_tree_key: Any = None
        self._field_tree_flat_key: Any = None
        self._current_region: str | None = None
        self._selected_visual = ""
        self._selected_visual_ids: list[str] = []
        self._creating_visual = False
        self._clipboard_visual_config: dict[str, Any] | None = None
        self._clipboard_format_config: dict[str, Any] | None = None
        self._format_painter_active = False
        self._status_message = "Ready · new project"
        self._kpis: dict[str, str] = {}
        self._region_column: str | None = None
        self._measure_values: dict[str, str] = {}
        self._measure_errors: dict[str, str] = {}
        self._visual_kpis: dict[str, str] = {}
        self._cross_filters: dict[str, list[str]] = {}
        self._report_page_capture_state: dict[str, Any] | None = None
        self._filter_context_error = ""
        self._report_filter_context_cache: dict[
            tuple[str | None, bool],
            tuple[
                dict[str, list[dict[str, Any]]],
                list[dict[str, Any]],
                set[str],
                str,
            ],
        ] = {}
        relative_filter_now = datetime.now(timezone.utc)
        self._relative_filter_anchor_date = relative_filter_now.date()
        self._relative_filter_anchor_time = relative_filter_now
        self._relative_filter_timer = QTimer(self)
        self._relative_filter_timer.setSingleShot(True)
        self._relative_filter_timer.timeout.connect(self._on_relative_filter_boundary)
        self._monthly_chart_message = "No date and numeric sales field found in this source."
        self._region_chart_message = "No region and numeric sales field found in this source."
        self._monthly_series: list[dict[str, str | float]] = []
        self._region_series: list[dict[str, str | float]] = []
        self._monthly_visual_series: dict[str, list[dict[str, str | float]]] = {}
        self._region_visual_series: dict[str, list[dict[str, str | float]]] = {}
        self._model_tables: list[str] = []
        self._table_catalog: list[dict[str, Any]] = []
        self._column_sort_orders: dict[
            tuple[str, str], dict[tuple[Any, ...], tuple[str, tuple[Any, ...]]]
        ] = {}
        self._column_sort_attempt_statuses: dict[
            tuple[str, str], dict[str, Any]
        ] = {}
        self._model_relationships: list[str] = []
        self._recent_source_store = RecentSourcesStore(settings)
        self._table_model = CsvTableModel(self)
        self._report_pool = create_measure_thread_pool()
        self._report_request_id: int = 0
        self._report_cancel_event: threading.Event | None = None
        self._report_busy: bool = False
        self._report_tasks: dict[int, Any] = {}
        self._preview_pool = create_measure_thread_pool()
        self._preview_request_id: int = 0
        self._preview_busy_request_id: int | None = None
        self._preview_job: tuple[Any, ...] | None = None
        self._preview_cancel_event: threading.Event | None = None
        self._preview_tasks: dict[int, Any] = {}
        self._project_store: ProjectStore | None = None
        self._store_table_model: StoreTableModel | None = None
        self._large_import_job: Any | None = None
        self._large_import_binder: Any | None = None
        self._large_import_dialog: Any | None = None
        self._large_import_path: Path | None = None
        self._large_import_project_store: Any | None = None
        self._large_import_created_store: bool = False
        self._large_import_is_reload: bool = False
        self._store_column_ctx: dict[str, Any] | None = None  # the Remove column job in flight (it shares the _large_import_* fields)
        self._store_last_move: tuple[str, str, str] | None = None  # (source id, table, column) of the move that made the table
        self._store_undo: dict[str, _StoreUndoRecord] = {}  # per store source: the one step "Undo last step" can take back
        self._store_save_count = 0  # counts the saves of this window; an undo record made before a save is dead
        self._store_undo_shown: tuple[bool, str] = (False, "")
        self._store_converted_shown: list[str] = []  # the last converted-column list sent to QML (M1)
        self.stateChanged.connect(lambda: self._sync_store_undo_signal())  # a lambda: a bound method would become a Qt slot
        self._app_data_dir: str | None = app_data_dir
        no_reap = os.environ.get("ANALYTICS_STUDIO_NO_REAP", "").strip().lower() in ("1", "true", "yes")
        if app_data_dir is not None or not no_reap:
            try:
                from analytics_studio.store.session import ProjectStore as _PS
                _PS.reap_stale(self._effective_app_data_dir())
            except Exception as exc:
                logger.warning("Failed to reap stale project stores: %s", exc)
        self._refresh_model_view()
        self._refresh_report()

    @property
    def _rows(self) -> list[dict[str, str | None]]:
        if self._active_store_candidate is not None:
            return []
        return self._rows_backing

    @_rows.setter
    def _rows(self, value: list[dict[str, str | None]]) -> None:
        self._rows_backing = value if isinstance(value, list) else list(value)

    def _active_row_count(self) -> int:
        if self._active_store_candidate is not None:
            return self._active_store_candidate.row_count
        return len(self._rows_backing)

    def _effective_app_data_dir(self) -> str:
        if self._app_data_dir is not None:
            return self._app_data_dir
        loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        return loc if loc else tempfile.gettempdir()

    def _ensure_project_store(self) -> ProjectStore:
        if self._project_store is not None and not self._project_store.closed:
            return self._project_store

        from analytics_studio.store.session import ProjectStore as _PS

        app_dir = self._effective_app_data_dir()
        if self._project_path:
            data_path = _PS.data_file_for(str(self._project_path))
            self._project_store = _PS.open(data_path)
        else:
            self._project_store = _PS.open_unsaved(app_dir)
        return self._project_store

    def _close_project_store(self) -> None:
        self._store_last_move = None
        self._clear_store_undo()
        self._close_store_requests()  # first: no query may run while the store closes
        if self._project_store is not None:
            store = self._project_store
            try:
                store.shutdown()
            except Exception:
                pass
            try:
                store.close()
            except Exception:
                pass
            if store.closed:
                self._project_store = None

    def shutdown_store(self, timeout: float = 15.0) -> bool:
        if self._large_import_job is not None:
            try:
                self._large_import_job.cancel()
            except Exception:
                pass
        if self._project_store is None:
            self._close_store_requests()
            return True
        store = self._project_store
        had_requests = self._store_requests is not None
        if had_requests:
            # Stop what runs and what is queued, without waiting here: store.shutdown() waits up to `timeout` for the
            # leases to end and says False when a query cannot be stopped (the controller then stays usable).
            self._store_requests.cancel_all(deliver=False)
        closed = store.shutdown(timeout=timeout)
        if closed:
            self._close_store_requests()
            self._project_store = None
        elif had_requests:
            self._refresh_report()  # the requests were dropped by the shutdown attempt: ask again
            self.stateChanged.emit()
        return closed

    def _store_tables_loaded(self) -> bool:
        """Return True if any StoreCandidate is present in loaded candidates."""
        mod = sys.modules.get("analytics_studio.store.candidate")
        if mod is None:
            return False
        candidate_cls = getattr(mod, "StoreCandidate", None)
        if candidate_cls is None:
            return False
        return any(isinstance(c, candidate_cls) for c in self._loaded_candidates.values())

    def _reset_silent_refusal_notice(self) -> None:
        self._silent_refusal_notice_shown = False

    def _notice_silent_refusal(self, what: str) -> None:
        if not self._silent_refusal_notice_shown:
            self._silent_refusal_notice_shown = True
            self._set_status(self._large_data_refusal(what))

    def _notice_silent_message(self, message: str) -> None:
        """Like _notice_silent_refusal, with the route's own sentence: the first one of a store epoch is shown."""
        if not self._silent_refusal_notice_shown:
            self._silent_refusal_notice_shown = True
            self._set_status(message)

    def _report_view_refusal_for_user_action(self) -> None:
        """Write the report-view refusal on every call of a user-initiated slot.

        Those slots refresh the report right after, and the refresh itself only
        writes the refusal once per store epoch. A project in the one shape the large-table path
        answers (S1) shows its visuals, so there is nothing to refuse.
        """
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("Report view"))

    def _large_data_refusal(self, what: str) -> str:
        """Standard refusal message for unsupported large-data table features."""
        return (
            f"{what} is not available for large-data tables yet. Tables up to 100,000 "
            "rows work everywhere; large tables support the data grid, sort, filter, "
            "column statistics and export. Other features arrive in a later release."
        )

    @staticmethod
    def _dax_route() -> Any:
        """The large-table DAX route module, imported on first use (it loads the store stack)."""
        from analytics_studio.store import dax_route

        return dax_route

    def _store_s1(self) -> bool:
        """True when the loaded large tables are in the one shape the large-table DAX path answers (S1).

        Callers have already seen a loaded large table; with no open project store the answer is no.
        """
        if self._project_store is None:
            return False
        return self._dax_route().store_shape(self._project, self._loaded_candidates).ok

    def _store_refusal_note(self) -> str:
        """A mixed model (a large table beside another table or a relationship) says why, after the standard refusal."""
        if self._project_store is None:
            return ""
        reason = self._dax_route().store_shape(self._project, self._loaded_candidates).reason
        return f" {reason}" if reason and reason == self._dax_route().MIXED_MODEL_REASON else ""

    def _route_store_measure(
        self,
        name_or_expression: str,
        *,
        measures: dict[str, str] | None = None,
        deadline: float | None = None,
        filter_context: tuple[str, ...] = (),
        budget_s: float | None = None,
    ) -> Any:
        """A measure value read from a large table ON THE WINDOW THREAD (route_measure, on its own reader).

        Only the synchronous callers use it (measure validation, the field-well check, the preview of the synchronous
        mode): they pass VALIDATE_BUDGET_S. Cards, visuals and the preview of the app run on the background
        request manager instead. Never the in-memory engine.
        """
        route = self._dax_route()
        project_store = self._project_store
        if project_store is None:
            return route.RouteRefusal("The large table is not open.", "no project store", "closed")
        extra: dict[str, Any] = {} if budget_s is None else {"budget_s": budget_s}
        try:
            return route.route_measure(
                self._project,
                name_or_expression,
                project_store=project_store,
                candidates=self._loaded_candidates,
                measures=measures,
                deadline=deadline,
                filter_context=filter_context,
                **extra,
            )
        except Exception as exc:  # nothing from the large-table path may escape into a refresh, a save or a preview
            return route.RouteRefusal(
                f"{name_or_expression} could not be computed ({type(exc).__name__}).", repr(exc), "plan"
            )

    def _measure_format(self, name: str | None) -> str | None:
        """The saved number format of a measure (None is General), matched by name without case."""
        if not name:
            return None
        key = str(name).casefold()
        for item in self._project.get("model", {}).get("measures", []):
            if str(item.get("name", "")).casefold() == key:
                return item.get("format_string")
        return None

    @staticmethod
    def _store_answer_text(answer: Any) -> str:
        return _format_report_number(answer.value) if answer.value is not None else "—"

    def _store_answer_display(self, answer: Any, format_string: str | None) -> str:
        """A large-table measure answer as shown: General text, or the measure's saved number format (FMT1a)."""
        if format_string is not None and answer.value is not None:
            return _format_report_number(answer.value, format_string)
        return self._store_answer_text(answer)

    def _refresh_store_cards(self) -> None:
        """Card and KPI values of a large-table project (shape S1).

        In the app (`_store_async`) every card shows "Calculating..." at once and its request goes to the background
        request manager; the answers are applied by `_on_store_result`. Without it (tests of the synchronous reader
        path) one route_measure call per measure runs here, all under one shared deadline.
        """
        if self._store_async:
            self._refresh_store_cards_async()
            return
        route = self._dax_route()
        deadline = route.refresh_deadline()
        filter_context, filter_refusal = self._store_filter_context(None)
        for measure in self._project.get("model", {}).get("measures", []):
            name = str(measure["name"])
            if filter_refusal:
                self._measure_errors[name] = filter_refusal
                continue
            answer = self._route_store_measure(name, deadline=deadline, filter_context=filter_context)
            if isinstance(answer, route.RouteRefusal):
                self._measure_errors[name] = answer.message
            else:
                text = self._store_answer_display(answer, self._measure_format(name))
                self._measure_values[name] = text
                self._kpis[name] = text

    # --- Visuals, slicers and filters of a large table (Stage C2b). Every answer comes from dax_route. ---
    _STORE_VISUAL_TYPES = frozenset({
        "column", "bar", "line", "area", "pie", "donut", "funnel", "stackedBar", "stackedColumn", "bar100",
        "column100", "stackedArea", "area100", "ribbon", "lineClusteredColumn", "waterfall", "treemap", "slicer",
    })
    _STORE_VALUE_WELLS = frozenset({"Y-axis", "Column Y-axis", "Line Y-axis"})
    _STORE_LEGEND_WELLS = frozenset({"Legend", "Column legend", "Small multiples", "Details"})
    _STORE_VISUAL_BATCH_GAP_S = 0.3

    def _store_table(self) -> dict[str, Any] | None:
        tables = self._project.get("model", {}).get("tables", [])
        return tables[0] if len(tables) == 1 and isinstance(tables[0], dict) else None

    def _store_filter_list(
        self, visual_name: str | None, *, include_highlights: bool = False
    ) -> tuple[list[dict[str, Any]], str]:
        """The filters that apply to one visual (or to the cards when visual_name is None), as the saved filter dicts.

        The same sources, in the same order, as _report_filter_context reads: the region filter, report filters,
        page filters, the visual's own filters and the selections of other visuals (slicers, clicked bars).
        The text is a refusal sentence, or empty.
        """
        filters: list[dict[str, Any]] = []
        page = self._active_page()
        table_id = self._active_model_table_id()
        if self._current_region is not None and self._region_column and table_id:
            filters.append({
                "table_id": table_id, "column": self._region_column, "logic": "and",
                "clauses": [{"operator": "equals", "value": self._current_region}],
            })
        filters.extend(f for f in self._project.get("report", {}).get("filters", []) if isinstance(f, dict))
        filters.extend(f for f in (page.get("filters", []) if page else []) if isinstance(f, dict))
        for visual_filter in (page.get("visual_filters", []) if page else []):
            if visual_name is None or visual_filter.get("visual_name") != visual_name:
                continue
            if any(c.get("operator") == _REPORT_FILTER_TOP_N for c in visual_filter.get("clauses", [])):
                return [], "A Top N filter cannot be used on a large table yet."
            filters.append(visual_filter)
        visuals = [item for item in (page.get("visuals", []) if page else []) if isinstance(item, dict)]
        target = next((item for item in visuals if item.get("title") == visual_name), None)
        for source_title, selected in self._cross_filters.items():
            if source_title == visual_name or not isinstance(selected, list) or not selected:
                continue
            source = next((item for item in visuals if item.get("title") == source_title), None)
            if source is None:
                continue
            if target is not None:
                mode = self._visual_interaction_mode(source, target)
                if mode == "none" or (mode == "highlight" and not include_highlights):
                    continue
            else:
                modes = [self._visual_interaction_mode(source, item) for item in visuals if item is not source]
                if "filter" not in modes:
                    continue
            binding = self._store_category_binding(source)
            if binding is None:
                return [], f"A selection in {source_title} cannot be used on a large table yet."
            filters.append({
                "table_id": binding[0], "column": binding[1], "logic": "and",
                "clauses": [{"operator": "is_any_of", "values": [str(value) for value in selected]}],
            })
        return filters, ""

    def _store_category_binding(self, visual: dict[str, Any]) -> tuple[str, str] | None:
        """(table id, column) a visual groups by (its first category field), or None when it has none we can read."""
        if visual.get("type") not in self._STORE_VISUAL_TYPES:
            return None
        fields = visual.get("fields", {})
        default_table_id = str(visual.get("table_id") or self._active_model_table_id())
        for well in ("Fields", "X-axis"):
            wells = fields.get(well, [])
            if isinstance(wells, list) and len(wells) == 1:
                binding = _visual_well_binding(wells, default_table_id)
                if binding is not None and binding[1] in self._headers and _visual_measure_name(binding[1]) is None:
                    return binding
        return None

    def _store_filter_context(
        self, visual_name: str | None, *, include_highlights: bool = False
    ) -> tuple[tuple[str, ...], str]:
        """(predicate strings, refusal sentence) for the filters of one visual, through route_filter_context."""
        route = self._dax_route()
        filters, refusal = self._store_filter_list(visual_name, include_highlights=include_highlights)
        if refusal:
            return (), refusal
        try:
            context = route.route_filter_context(self._project, filters, candidates=self._loaded_candidates)
        except Exception as exc:  # nothing from the large-table path may escape into a refresh
            return (), f"The filters could not be read ({type(exc).__name__})."
        if isinstance(context, route.RouteRefusal):
            return (), context.message
        return context, ""

    def _store_visual_deadline(self) -> float:
        """One deadline for the visuals of one page refresh: visuals asked for back to back share it."""
        route = self._dax_route()
        now = _monotonic()
        if self._store_visual_batch_deadline is None or now - self._store_visual_last_end > self._STORE_VISUAL_BATCH_GAP_S:
            self._store_visual_batch_deadline = route.refresh_deadline(route.DEFAULT_VISUAL_REFRESH_BUDGET_S)
        return self._store_visual_batch_deadline

    def _store_ordered_rows(
        self,
        rows: list[tuple[str, Any]],
        model_table_id: str,
        column: str,
        row_context_table_id: str,
    ) -> list[dict[str, object]]:
        """The series of a grouped store answer in the app's order, blank values dropped.

        The in-memory path orders the keys with _ordered_category_keys (the model sort-by order when it applies, else
        the case-folded label) and drops the keys whose value is None; this calls the same helpers with the same
        fallback key, so for keys that differ by more than case the two paths list the same labels in the same order.
        """
        # key order: app casefold order applied after the store returns; Power BI answer check pending (is the
        # visual order in Power BI by the label, by the value, or by the sort-by column?)
        values = {cell_key(label): label for label, _ in rows}
        by_key = {cell_key(label): value for label, value in rows}
        order = self._active_model_column_sort_order(model_table_id, column, row_context_table_id, values)
        keys = self._ordered_category_keys(
            list(values), order,
            lambda key: (_report_cell_text(values[key]).casefold(), _report_cell_text(values[key]), repr(key)),
        )
        return [
            {"label": _report_cell_text(values[key]), "value": float(by_key[key])}
            for key in keys if by_key[key] is not None
        ]

    def _store_visual_spec(
        self, visual_name: str, *, include_highlights: bool, value_well: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        """GUI thread, no store query: what one visual asks of the store, or why it asks nothing.

        Returns (spec, notice). spec is None when there is nothing to ask (notice is the sentence to show once per
        store epoch, or empty for a silent empty visual). The spec holds plain values only.
        """
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None:
            return None, ""
        vtype = str(visual.get("type", ""))
        if vtype not in self._STORE_VISUAL_TYPES:
            return None, f"{visual_name} cannot show a large table yet."
        fields = visual.get("fields", {})
        if value_well is None:
            value_well = "Column Y-axis" if vtype == "lineClusteredColumn" else "Y-axis"
        x_axis = fields.get("Fields", []) if vtype == "slicer" and not fields.get("X-axis") else fields.get("X-axis", [])
        y_axis = fields.get(value_well, [])
        if vtype == "lineClusteredColumn" and not y_axis:
            return None, ""
        if not x_axis and not y_axis:
            return None, ""
        grouping = list(x_axis) if isinstance(x_axis, list) else []
        grouping += [item for well in self._STORE_LEGEND_WELLS for item in (fields.get(well) or [])]
        if len(grouping) > 1:
            return None, f"{visual_name} uses more than one grouping field, which large tables do not support yet."
        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        x_binding = _visual_well_binding(x_axis, bound_table_id)
        if x_binding is None or _visual_measure_name(x_binding[1]) is not None:
            return None, ""
        if include_highlights:
            return None, "Highlight interactions are not available on a large table yet."
        table = self._store_table()
        table_name = str(table.get("name", "")) if table else ""
        if table is None or x_binding[0] != str(table.get("id") or table.get("source_id") or "") or not table_name:
            return None, f"{visual_name} refers to a table that large tables cannot show yet."
        if self._project_store is None:
            return None, ""
        context, refusal = self._store_filter_context(visual_name, include_highlights=include_highlights)
        if refusal:
            return None, refusal
        column = x_binding[1]
        measure_name = None
        if vtype != "slicer":
            measure_name = _visual_measure_name(_visual_field_column(y_axis[0])) if y_axis else None
            if measure_name is None:
                return None, f"{visual_name} needs a DAX measure in its value well on a large table."
        return {
            "visual_name": visual_name, "vtype": vtype, "value_well": value_well, "table_name": table_name,
            "column": column, "x_table_id": x_binding[0], "bound_table_id": bound_table_id, "context": context,
            "measure_name": measure_name, "include_highlights": include_highlights,
            "column_type": str(table.get("column_types", {}).get(column, "text")),
        }, ""

    def _store_visual_series(
        self, visual_name: str, *, include_highlights: bool = False, value_well: str | None = None
    ) -> list[dict[str, object]]:
        """The series of one bar, column, line, pie or slicer visual of a large table, from the store.

        Never raises. A refusal returns [] and sets one status line (once per store epoch). In the app the series
        comes from the background request of this visual: the getter returns [] while it is calculating.
        """
        if self._store_async:
            return self._store_visual_series_async(visual_name, include_highlights, value_well)
        started = _monotonic()
        try:
            return self._store_visual_series_inner(
                visual_name, include_highlights=include_highlights, value_well=value_well
            )
        except Exception as exc:
            self._notice_silent_message(f"{visual_name} could not be computed ({type(exc).__name__}).")
            return []
        finally:
            self._store_visual_last_end = max(_monotonic(), started)

    def _store_visual_series_inner(
        self, visual_name: str, *, include_highlights: bool, value_well: str | None
    ) -> list[dict[str, object]]:
        """The synchronous reader path (window thread, shared page deadline): used when `_store_async` is off."""
        route = self._dax_route()
        spec, notice = self._store_visual_spec(visual_name, include_highlights=include_highlights, value_well=value_well)
        if spec is None:
            if notice:
                self._notice_silent_message(notice)
            return []
        project_store = self._project_store
        deadline = self._store_visual_deadline()
        column = spec["column"]
        if spec["vtype"] == "slicer":
            labels = route.route_distinct_values(
                self._project, spec["table_name"], column, project_store=project_store,
                filter_context=spec["context"], deadline=deadline, candidates=self._loaded_candidates,
            )
            if isinstance(labels, route.RouteRefusal):
                self._notice_silent_message(labels.message)
                return []
            return self._store_ordered_rows(
                [(label, Decimal(1)) for label in labels], spec["x_table_id"], column, spec["bound_table_id"]
            )
        answer = route.route_grouped(
            self._project, spec["measure_name"], (spec["table_name"], column), project_store=project_store,
            filter_context=spec["context"], deadline=deadline, candidates=self._loaded_candidates,
        )
        if isinstance(answer, route.RouteRefusal):
            self._notice_silent_message(answer.message)
            return []
        rows = [(route.label_for_key(key, spec["column_type"]), value) for key, value in answer.rows]
        return self._store_ordered_rows(rows, spec["x_table_id"], column, spec["bound_table_id"])

    @staticmethod
    def _store_visual_compute(
        snapshot: Any, project_store: Any, vtype: str, table_name: str, column: str, measure_name: str | None,
        context: tuple[str, ...], reader: Any, cancel: Any,
    ) -> Any:
        """The worker function of a visual: plain arguments only, never the controller. Runs on the request thread."""
        route = StudioController._dax_route()
        if vtype == "slicer":
            return route.route_distinct_values(
                snapshot, table_name, column, project_store=project_store, filter_context=context,
                budget_s=route.BACKGROUND_BUDGET_S, deadline=None, reader=reader, cancel=cancel,
            )
        return route.route_grouped(
            snapshot, str(measure_name), (table_name, column), project_store=project_store, filter_context=context,
            budget_s=route.BACKGROUND_BUDGET_S, deadline=None, reader=reader, cancel=cancel,
        )

    @staticmethod
    def _store_card_compute(
        snapshot: Any, project_store: Any, name: str, context: tuple[str, ...], reader: Any, cancel: Any
    ) -> Any:
        """The worker function of a card: plain arguments only."""
        route = StudioController._dax_route()
        return route.route_measure(
            snapshot, name, project_store=project_store, filter_context=context,
            budget_s=route.BACKGROUND_BUDGET_S, deadline=None, reader=reader, cancel=cancel,
        )

    @staticmethod
    def _store_preview_compute(
        snapshot: Any, project_store: Any, name: str, by_name: dict[str, str], reader: Any, cancel: Any
    ) -> Any:
        """The worker function of the measure preview: plain arguments only."""
        route = StudioController._dax_route()
        return route.route_measure(
            snapshot, name, project_store=project_store, measures=by_name,
            budget_s=route.BACKGROUND_BUDGET_S, deadline=None, reader=reader, cancel=cancel,
        )

    def _store_distinct_values(self, table_id: str, column: str, *, search: str = "") -> list[str] | None:
        """The values of one column of the store table for a slicer or filter list, or None after a refusal (status set)."""
        route = self._dax_route()
        table = self._store_table()
        if self._project_store is None or table is None or table_id != str(table.get("id") or table.get("source_id") or ""):
            self._notice_silent_message("Values of another table cannot be listed on a large table yet.")
            return None
        try:
            values = route.route_distinct_values(
                self._project, str(table.get("name", "")), column, project_store=self._project_store, search=search,
                budget_s=route.GUI_LIST_BUDGET_S,
                deadline=route.refresh_deadline(route.GUI_LIST_BUDGET_S), candidates=self._loaded_candidates,
            )
        except Exception as exc:
            self._notice_silent_message(f"The values could not be listed ({type(exc).__name__}).")
            return None
        if isinstance(values, route.RouteRefusal):
            self._notice_silent_message(values.message)
            return None
        return values

    def _store_regions(self) -> list[str]:
        """The region list of a large table: the different non-blank values of the region column, sorted."""
        column = self._region_column
        table = self._store_table()
        if not column or table is None:
            return ["All regions"]
        values = self._store_distinct_values(str(table.get("id") or table.get("source_id") or ""), column)
        if values is None:
            return ["All regions"]
        return ["All regions", *sorted({value for value in values if value})]

    def _store_filter_values(self, table_id: str, column: str, search: str, cap: int) -> list[dict[str, str]]:
        """The value list of the page-filter pane (label and encoded value), ordered as the in-memory list is."""
        table = next(
            (item for item in self._table_catalog
             if item.get("id") == table_id and item.get("loaded") and item.get("loadEnabled")),
            None,
        )
        if table is None or column not in table.get("headers", []):
            return []
        # The whole list is read and searched here by the label the pane shows (for example "(Empty text)").
        values = self._store_distinct_values(table_id, column)
        if values is None:
            return []
        distinct: dict[str, str] = {}
        for text in values:
            encoded = _encode_report_filter_value(text)
            distinct[encoded] = _report_filter_token_label(encoded)
        distinct = _disambiguate_report_filter_labels(distinct)
        query = (search or "").strip().casefold()
        ordered = sorted(
            ((value, label) for value, label in distinct.items() if not query or query in label.casefold()),
            key=lambda item: (item[1].casefold(), item[1], item[0]),
        )[:cap]
        return [{"label": label, "value": value} for value, label in ordered]

    def _store_well_refusal(self, well_name: str, field_name: str) -> str:
        """Why a field cannot go into a well of a visual of a large table (S1), or the empty text."""
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None:
            return ""
        title, vtype = str(visual.get("title", "")), str(visual.get("type", ""))
        if vtype not in self._STORE_VISUAL_TYPES:
            return f"A {vtype} visual cannot show a large table yet."
        measure_name = _visual_measure_name(field_name)
        if measure_name is not None:
            if well_name not in self._STORE_VALUE_WELLS:
                return ""  # the ordinary rules say where a measure may go
            route = self._dax_route()
            answer = self._route_store_measure(measure_name, budget_s=route.VALIDATE_BUDGET_S)
            return answer.message if isinstance(answer, route.RouteRefusal) else ""
        if well_name in self._STORE_VALUE_WELLS:
            return "A visual of a large table needs a DAX measure in its value well, not a column."
        if well_name in self._STORE_LEGEND_WELLS:
            return f"{title} uses more than one grouping field, which large tables do not support yet."
        if well_name not in ("X-axis", "Fields"):
            return "This well cannot be used with a large table yet."
        table = self._store_table() or {}
        if str(table.get("column_types", {}).get(field_name, "text")) not in ("text", "date", "boolean"):
            return self._dax_route().GROUP_TYPE_MESSAGE
        if visual.get("fields", {}).get(well_name):
            return f"{title} uses more than one grouping field, which large tables do not support yet."
        return ""

    def _store_selection_refusal(self, source_title: str, label: str) -> str:
        """Why a click on a slicer or bar cannot filter the other visuals of a large table, or the empty text."""
        if label in self._cross_filters.get(source_title, []):
            return ""  # clearing a selection is always allowed
        page = self._active_page()
        visuals = [item for item in (page.get("visuals", []) if page else []) if isinstance(item, dict)]
        source = next((item for item in visuals if item.get("title") == source_title), None)
        if source is None:
            return ""
        binding = self._store_category_binding(source)
        if binding is None:
            return f"A selection in {source_title} cannot be used on a large table yet."
        route = self._dax_route()
        checked = route.route_filter_context(self._project, [{
            "table_id": binding[0], "column": binding[1], "logic": "and",
            "clauses": [{"operator": "is_any_of", "values": [str(label)]}],
        }], candidates=self._loaded_candidates)
        if isinstance(checked, route.RouteRefusal):
            return checked.message
        for target in visuals:
            if target is source or self._visual_interaction_mode(source, target) == "none":
                continue
            other = self._store_category_binding(target)
            if other is not None and other[1].casefold() == binding[1].casefold():
                return (
                    f"A slicer on {binding[1]} cannot be used with a visual grouped by the same column "
                    "on a large table yet."
                )
        return ""

    def _validate_store_measures(self, candidate_measures: list[dict[str, Any]], names: list[str]) -> None:
        """Raise MeasureError(message) when the large table cannot compute one of `names` (checked with the candidates)."""
        by_name = {str(item["name"]): str(item["expression"]) for item in candidate_measures}
        route = self._dax_route()
        for name in names:
            answer = self._route_store_measure(name, measures=by_name, budget_s=route.VALIDATE_BUDGET_S)
            if isinstance(answer, route.RouteRefusal):
                raise MeasureError(answer.message)

    # --- Background requests of a large table (Stage C3b). ---
    # Cards, visuals and the measure preview of a project in shape S1 are calculated on one worker thread. A request
    # has a SLOT (what is calculated) and a KEY (everything that decides the answer, computed here without a store
    # query). A result is applied only if the key recomputed from the CURRENT state still equals the key it was
    # computed for; every other result is dropped. The worker reads a RouteSnapshot, its own reader and plain tuples,
    # never the controller; all writes to controller state happen in `_on_store_result` on the window thread.
    _STORE_KPI_DEFAULTS = frozenset({"Revenue", "Cost", "Margin", "Units", "Orders"})

    @staticmethod
    def _route_requests() -> Any:
        """The background request module, imported on first use (it loads the store stack)."""
        from analytics_studio.store import route_requests

        return route_requests

    def _store_ident(self) -> int:
        """The store identity: a counter that changes whenever the project store, or the DuckStore inside it, is replaced."""
        project_store = self._project_store
        inner = None
        if project_store is not None:
            try:
                inner = project_store.store
            except Exception:
                inner = None
        current = self._store_identity_obj
        if current is None or current[0] is not project_store or current[1] is not inner:
            self._store_identity_n += 1
            self._store_identity_obj = (project_store, inner)
        return self._store_identity_n

    def _bump_store_identity(self) -> None:
        self._store_identity_n += 1
        self._store_identity_obj = None

    def _store_key_base(self) -> tuple[Any, ...]:
        """Store identity, physical table names, their versions, the model table and its column types. No store query."""
        table = self._store_table()
        physical = tuple(sorted(
            (str(source_id), str(getattr(candidate, "store_table", "")))
            for source_id, candidate in self._loaded_candidates.items()
            if getattr(candidate, "is_store_backed", False)
        ))
        try:
            inner = self._project_store.store if self._project_store is not None else None
            versions: Any = tuple(inner.table_version(name) for _, name in physical) if inner is not None else None
        except Exception:
            versions = None
        column_types = tuple(sorted((str(c), str(t)) for c, t in dict(table.get("column_types", {})).items())) if table else ()
        return (self._store_ident(), physical, versions, str(table.get("name", "")) if table else "", column_types)

    def _store_closure(self, name_or_expression: str, measures: dict[str, str]) -> tuple[str, ...]:
        """The expression and the text of every measure it uses (through other measures too), case kept."""
        route = self._dax_route()
        folded = {key.casefold(): body for key, body in measures.items()}
        expression = folded.get(name_or_expression.strip().casefold(), name_or_expression)
        texts = [expression]
        seen: set[str] = set()
        pending = [expression]
        while pending:
            found: set[str] = set()
            try:
                route._referenced_measure_names(route.parse_expression(pending.pop()), found)
            except Exception:
                continue
            for reference in sorted(found):
                if reference in folded and reference not in seen:
                    seen.add(reference)
                    texts.append(folded[reference])
                    pending.append(folded[reference])
        return tuple(texts)

    def _store_measure_map(self) -> dict[str, str]:
        return {
            str(item["name"]): str(item["expression"])
            for item in self._project.get("model", {}).get("measures", [])
            if isinstance(item, dict) and "name" in item and "expression" in item
        }

    def _store_slot_key(
        self,
        kind: str,
        name: str,
        *,
        value_well: str | None = None,
        include_highlights: bool = False,
        filter_context: tuple[tuple[str, ...], str] | None = None,
        by_name: dict[str, str] | None = None,
    ) -> tuple[Any, ...] | None:
        """The key of one request (None when the slot cannot be asked any more). Pure: reads state, queries nothing.

        card: the measure, the measures it uses, the card filters; visual: type, wells, filters, the value measure;
        preview: the draft measure and the model's measures. All three start with the store identity, the physical
        table names and their versions.
        """
        base = self._store_key_base()
        if kind == "card":
            measures = self._store_measure_map()
            if not any(key.casefold() == name.casefold() for key in measures):
                return None
            context, refusal = filter_context if filter_context is not None else self._store_filter_context(None)
            return ("card", base, name, self._store_closure(name, measures), context, refusal)
        if kind == "visual":
            spec, notice = self._store_visual_spec(name, include_highlights=include_highlights, value_well=value_well)
            if spec is None:
                return None
            measures = self._store_measure_map()
            closure = self._store_closure(spec["measure_name"], measures) if spec["measure_name"] else ()
            return (
                "visual", base, spec["visual_name"], spec["vtype"], spec["value_well"], spec["table_name"],
                spec["column"], spec["column_type"], spec["x_table_id"], spec["bound_table_id"], spec["context"],
                spec["measure_name"], closure, bool(spec["include_highlights"]),
            )
        if kind == "preview":
            by_name = by_name or {}
            return ("preview", base, name, self._store_closure(name, by_name), tuple(sorted(by_name.items())))
        raise ValueError(f"unknown request kind {kind!r}")

    def _store_key_for_slot(self, slot: tuple[Any, ...]) -> tuple[Any, ...] | None:
        kind = slot[0]
        if kind == "card":
            return self._store_slot_key("card", str(slot[1]))
        if kind == "visual":
            return self._store_slot_key(
                "visual", str(slot[1]), value_well=slot[2], include_highlights=bool(slot[3])
            )
        if kind == "preview":
            params = self._store_preview_params
            if params is None:
                return None
            try:  # the draft measures of NOW: a model change under a running preview makes its answer out of date
                measure, candidate_measures, _ = self._preview_candidate(
                    params["name"], params["expression"],
                    editing_name=params["editing_name"], home_table_id=params["home_table_id"],
                )
            except Exception:
                return None
            by_name = {str(item["name"]): str(item["expression"]) for item in candidate_measures}
            return self._store_slot_key("preview", str(measure["name"]), by_name=by_name)
        return None

    def _store_snapshot(self) -> Any:
        """A deep copy of what the route reads from the project and the candidates (for a worker thread)."""
        return self._dax_route().snapshot_for_route(self._project, self._loaded_candidates)

    def _ensure_store_requests(self) -> Any:
        """The request manager of the open project store (created on first use), or None when no store is open."""
        project_store = self._project_store
        if project_store is None or project_store.closed:
            return None
        manager = self._store_requests
        if manager is not None and manager.project_store is project_store:
            return manager
        if manager is not None:
            self._close_store_requests()
        manager = self._route_requests().StoreRequestManager(project_store, self)
        manager.finished.connect(self._on_store_result)
        manager.idle.connect(self._on_store_idle)
        self._store_requests = manager
        return manager

    def _close_store_requests(self) -> None:
        """Cancel every request, wait for the worker and forget all results. Safe to call at any time."""
        manager = self._store_requests
        self._store_requests = None
        self._store_state.clear()
        self._store_preview_params = None
        if manager is not None:
            try:
                manager.close(wait=True)
            except Exception:
                logger.exception("Closing the large-table request manager failed")
        self._bump_store_identity()

    def _cancel_store_requests_for_job(self) -> None:
        """Before an import, append, reload, Save As or any other exclusive store job: end every read lease.

        The requests are forgotten (their answers never arrive); the report is refreshed when the job ends.
        """
        manager = self._store_requests
        if manager is not None:
            self._store_refresh_after_job = True
            manager.cancel_all(wait=True, deliver=False)
            self._store_show_job_text()

    def _store_show_job_text(self) -> None:
        """Requests forgotten for a store job say so: the cards, KPIs, visuals and preview show one plain sentence
        instead of "Calculating..." (nothing is calculating, so no Cancel). The refresh at the job's end recalculates."""
        route = self._dax_route()
        text = self._route_requests().JOB_RUNNING_TEXT
        refusal = route.RouteRefusal(text, "a store job is running", route.CODE_BUSY)
        for slot, (key, status, _payload) in list(self._store_state.items()):
            if status != "pending":
                continue
            if slot[0] == "card":
                payload: dict[str, Any] = self._apply_store_card(str(slot[1]), refusal)
            elif slot[0] == "visual":
                payload = {"series": [], "text": text, "code": route.CODE_BUSY}
            elif slot[0] == "preview":
                self._apply_store_preview(refusal)
                payload = {"code": ""}
            else:
                continue
            self._store_state[slot] = (key, "done", payload)
        self._schedule_store_state_emit()

    def _reset_store_requests(self) -> None:
        """Forget every result and stop every request except the preview: the next refresh asks again."""
        manager = self._store_requests
        if manager is not None:
            manager.cancel_all(deliver=False, keep=(self._route_requests().PREVIEW_SLOT,))
        keep = self._route_requests().PREVIEW_SLOT
        for slot in [slot for slot in self._store_state if slot != keep]:
            del self._store_state[slot]

    def _schedule_store_state_emit(self) -> None:
        """At most one stateChanged per event-loop turn for the results of the background requests."""
        if self._store_state_emit_scheduled:
            return
        self._store_state_emit_scheduled = True
        QTimer.singleShot(0, self._flush_store_state_emit)

    def _flush_store_state_emit(self) -> None:
        if not self._store_state_emit_scheduled:
            return
        self._store_state_emit_scheduled = False
        self.stateChanged.emit()

    def _on_store_idle(self) -> None:
        self._flush_store_state_emit()
        self.stateChanged.emit()  # storeCalculating is 0 now
        self.storeRequestsIdle.emit()

    def _store_submit(
        self, slot: tuple[Any, ...], key: tuple[Any, ...], work: Any
    ) -> bool:
        """Queue one request for `slot` (replacing an older one) and mark the slot pending. False: no store is open."""
        manager = self._ensure_store_requests()
        if manager is None:
            return False
        self._store_state[slot] = (key, "pending", None)
        manager.submit(slot, key, work)
        self._schedule_store_state_emit()  # storeCalculating changed (not from inside a QML binding: next loop turn)
        return True

    def _refresh_store_cards_async(self) -> None:
        rr = self._route_requests()
        filter_context = self._store_filter_context(None)
        context, filter_refusal = filter_context
        measures = [str(m["name"]) for m in self._project.get("model", {}).get("measures", [])]
        if filter_refusal:
            for name in measures:
                self._measure_errors[name] = filter_refusal
            return
        project_store = self._project_store
        if project_store is None or project_store.closed:
            for name in measures:
                self._measure_errors[name] = "The large table is not open."
            return
        snapshot = self._store_snapshot()
        compute = self._store_card_compute
        for name in measures:
            key = self._store_slot_key("card", name, filter_context=filter_context)
            if key is None:
                continue
            self._measure_values[name] = rr.CALCULATING_TEXT
            self._kpis[name] = rr.CALCULATING_TEXT
            self._store_submit(
                ("card", name), key,
                lambda reader, cancel, name=name: compute(snapshot, project_store, name, context, reader, cancel),
            )

    def _store_visual_series_async(
        self, visual_name: str, include_highlights: bool, value_well: str | None
    ) -> list[dict[str, object]]:
        """Window thread: the series of a visual if its request has finished for the current key; else ask and return []."""
        try:
            spec, notice = self._store_visual_spec(
                visual_name, include_highlights=include_highlights, value_well=value_well
            )
            if spec is None:
                if notice:
                    self._notice_silent_message(notice)
                return []
            slot = ("visual", visual_name, spec["value_well"], bool(include_highlights))
            key = self._store_slot_key(
                "visual", visual_name, value_well=spec["value_well"], include_highlights=include_highlights
            )
            if key is None:
                return []
            state = self._store_state.get(slot)
            if state is not None and state[0] == key:
                if state[1] == "done":
                    return [dict(item) for item in state[2].get("series", [])]
                return []  # still calculating: the same key never starts a second request
            project_store = self._project_store
            if project_store is None or project_store.closed:
                return []
            snapshot = self._store_snapshot()
            compute = self._store_visual_compute
            vtype, table_name, column = spec["vtype"], spec["table_name"], spec["column"]
            measure_name, context = spec["measure_name"], spec["context"]
            self._store_submit(
                slot, key,
                lambda reader, cancel: compute(
                    snapshot, project_store, vtype, table_name, column, measure_name, context, reader, cancel
                ),
            )
            return []
        except Exception as exc:
            self._notice_silent_message(f"{visual_name} could not be computed ({type(exc).__name__}).")
            return []

    def _store_visual_message(self, visual_name: str) -> str:
        """The text a visual of a large table shows instead of data: Calculating..., canceled, timeout, busy or the refusal."""
        rr = self._route_requests()
        for slot in [slot for slot in self._store_state if slot[0] == "visual" and slot[1] == visual_name]:
            key, status, payload = self._store_state[slot]
            if key != self._store_key_for_slot(slot):
                continue
            if status == "pending":
                return rr.CALCULATING_TEXT
            if payload.get("text"):
                return str(payload["text"])
        return ""

    def _apply_store_card(self, name: str, answer: Any) -> dict[str, Any]:
        route = self._dax_route()
        rr = self._route_requests()
        self._measure_values.pop(name, None)
        if isinstance(answer, route.RouteRefusal):
            if self._kpis.get(name) == rr.CALCULATING_TEXT:
                if name in self._STORE_KPI_DEFAULTS:
                    self._kpis[name] = "—"
                else:
                    self._kpis.pop(name, None)
            text = rr.CANCELED_TEXT if answer.code == route.CODE_CANCELED else answer.message
            self._measure_errors[name] = text
            return {"text": text, "code": answer.code}
        text = self._store_answer_display(answer, self._measure_format(name))
        self._measure_errors.pop(name, None)
        self._measure_values[name] = text
        self._kpis[name] = text
        return {"text": "", "code": ""}

    def _apply_store_visual(self, slot: tuple[Any, ...], answer: Any) -> dict[str, Any]:
        route = self._dax_route()
        rr = self._route_requests()
        spec, _notice = self._store_visual_spec(
            str(slot[1]), include_highlights=bool(slot[3]), value_well=slot[2]
        )
        if isinstance(answer, route.RouteRefusal):
            if answer.code == route.CODE_CANCELED:
                return {"series": [], "text": rr.CANCELED_TEXT, "code": answer.code}
            self._notice_silent_message(answer.message)
            return {"series": [], "text": answer.message, "code": answer.code}
        if spec is None:
            return {"series": [], "text": "", "code": ""}
        column = spec["column"]
        if spec["vtype"] == "slicer":
            rows = [(label, Decimal(1)) for label in answer]
        else:
            rows = [(route.label_for_key(key, spec["column_type"]), value) for key, value in answer.rows]
        series = self._store_ordered_rows(rows, spec["x_table_id"], column, spec["bound_table_id"])  # app key order: here, never on the worker
        return {"series": series, "text": "", "code": ""}

    def _apply_store_preview(self, answer: Any) -> None:
        route = self._dax_route()
        params = self._store_preview_params
        if params is None:
            return
        if params["request_id"] != self._preview_request_id:
            return  # a newer preview, a cancel or an engine call replaced this one
        self._store_preview_params = None
        self._preview_job = None
        self._set_preview_busy_for(None)
        if isinstance(answer, route.RouteRefusal):
            text = "Cancelled" if answer.code == route.CODE_CANCELED else answer.message
        else:
            text = self._store_answer_display(answer, params.get("format_string"))
        params["on_done"](text)

    def _on_store_result(self, slot: Any, key: Any, answer: Any, request_id: int) -> None:
        """Window thread: apply a finished background request if its key still matches the current state."""
        try:
            self._apply_store_result(slot, key, answer)
        except Exception:
            logger.exception("Applying a large-table result failed")
            try:
                state = self._store_state.get(slot)
                if state is not None and state[0] == key and state[1] == "pending":
                    text = "This result could not be shown."
                    self._store_state[slot] = (key, "done", {"series": [], "text": text, "code": "plan"})
                    if slot[0] == "card":  # never leave "Calculating..." on a card for a result that was lost
                        name = str(slot[1])
                        self._measure_values.pop(name, None)
                        if name in self._STORE_KPI_DEFAULTS:
                            self._kpis[name] = "—"
                        else:
                            self._kpis.pop(name, None)
                        self._measure_errors[name] = text
                    self._schedule_store_state_emit()
            except Exception:
                pass

    def _apply_store_result(self, slot: Any, key: Any, answer: Any) -> None:
        state = self._store_state.get(slot)
        if state is None or state[0] != key or state[1] != "pending":
            self._store_dropped += 1  # cleared by a refresh, or replaced by a request for another key
            return
        if self._store_key_for_slot(slot) != key:
            # The data, a filter, the measure or the visual changed while this was calculating: it is out of date.
            self._store_dropped += 1
            del self._store_state[slot]
            self._store_after_drop(slot)
            return
        kind = slot[0]
        if kind == "card":
            payload = self._apply_store_card(str(slot[1]), answer)
        elif kind == "visual":
            payload = self._apply_store_visual(slot, answer)
        else:
            payload = {"code": ""}
        self._store_state[slot] = (key, "done", payload)
        if payload.get("code") == self._dax_route().CODE_BUSY:
            self._store_refresh_after_job = True  # an import or save is running: recompute when it ends
        if kind == "preview":
            self._apply_store_preview(answer)
        self._store_applied += 1
        self._schedule_store_state_emit()

    def _store_after_drop(self, slot: tuple[Any, ...]) -> None:
        """A result was out of date: ask again for the current key (cards, preview) or let the next read ask (visuals)."""
        kind = slot[0]
        if kind == "card":
            if self._store_s1():
                filter_context = self._store_filter_context(None)
                context, refusal = filter_context
                name = str(slot[1])
                key = self._store_slot_key("card", name, filter_context=filter_context)
                project_store = self._project_store
                if key is not None and not refusal and project_store is not None and not project_store.closed:
                    snapshot = self._store_snapshot()
                    compute = self._store_card_compute
                    self._measure_values[name] = self._route_requests().CALCULATING_TEXT
                    self._store_submit(
                        slot, key,
                        lambda reader, cancel: compute(snapshot, project_store, name, context, reader, cancel),
                    )
        elif kind == "preview":
            params = self._store_preview_params
            if params is not None and params["request_id"] == self._preview_request_id:
                self._store_preview_params = None
                self._submit_store_preview(
                    params["name"], params["expression"], params["on_done"],
                    params["editing_name"], params["home_table_id"], params["request_id"],
                )
        self._schedule_store_state_emit()

    def _submit_store_preview(
        self, name: str, expression: str, on_done: Any, editing_name: str | None,
        home_table_id: str | None, request_id: int | None = None,
    ) -> None:
        """The measure preview of a large table, on the background request manager (slot "preview")."""
        try:
            measure, candidate_measures, _ = self._preview_candidate(
                name, expression, editing_name=editing_name, home_table_id=home_table_id
            )
        except Exception as exc:
            self._preview_job = None
            self._set_preview_busy_for(None)
            on_done(str(exc))
            return
        by_name = {str(item["name"]): str(item["expression"]) for item in candidate_measures}
        measure_name = str(measure["name"])
        project_store = self._project_store
        if project_store is None or project_store.closed:
            self._preview_job = None
            self._set_preview_busy_for(None)
            on_done("The large table is not open.")
            return
        if request_id is None:
            self._preview_request_id += 1
            request_id = self._preview_request_id
        self._preview_job = (name, expression, on_done, editing_name, home_table_id)
        self._set_preview_busy_for(request_id)
        self._store_preview_params = {
            "request_id": request_id, "name": name, "expression": expression, "on_done": on_done,
            "editing_name": editing_name, "home_table_id": home_table_id, "measure_name": measure_name,
            "by_name": by_name,
            "format_string": self._measure_format(editing_name) if editing_name else None,
        }
        key = self._store_slot_key("preview", measure_name, by_name=by_name)
        snapshot = self._store_snapshot()
        compute = self._store_preview_compute
        self._store_submit(
            self._route_requests().PREVIEW_SLOT, key,
            lambda reader, cancel: compute(snapshot, project_store, measure_name, by_name, reader, cancel),
        )

    @Property(int, notify=stateChanged)
    def storeCalculating(self) -> int:  # noqa: N802
        """How many large-table requests are queued or running."""
        manager = self._store_requests
        return manager.live() if manager is not None else 0

    @Property(bool, notify=stateChanged)
    def storeCanRecalculate(self) -> bool:  # noqa: N802
        """True when a card or a visual of a large table shows the canceled or timeout text (QML offers Calculate again)."""
        if not self._store_state:
            return False
        route = self._dax_route()
        page = self._active_page()
        shown = {item.get("title") for item in (page.get("visuals", []) if page else []) if isinstance(item, dict)}
        for slot, (_key, status, payload) in self._store_state.items():
            if slot[0] == "visual" and slot[1] not in shown:
                continue  # a visual of another page is not on screen: it must not keep the banner
            if status == "done" and isinstance(payload, dict) and payload.get("code") in (route.CODE_CANCELED, route.CODE_TIMEOUT):
                return True
        return False

    @Slot()
    def cancelStoreCalculations(self) -> None:  # noqa: N802
        """Cancel every running or queued large-table request; their cards and visuals say so (Calculate again restarts)."""
        manager = self._store_requests
        if manager is not None:
            manager.cancel_all()

    @Slot()
    def recalculateStore(self) -> None:  # noqa: N802
        """Forget every large-table result (also the canceled ones) and ask again."""
        if not (self._store_async and self._store_requests is not None and self._store_s1()):
            return
        self._reset_store_requests()
        self._refresh_store_cards()
        self.stateChanged.emit()

    # QML-facing state. The dictionaries/lists are returned as fresh QVariant values.
    @Property(str, notify=stateChanged)
    def windowTitle(self) -> str:  # noqa: N802
        suffix = " *" if self._dirty else ""
        return f"Analytics Studio — {self._project.get('name', 'Untitled Project')}{suffix}"

    @Property(str, notify=stateChanged)
    def projectName(self) -> str:  # noqa: N802
        return str(self._project.get("name", "Untitled Project"))

    @Property(str, notify=stateChanged)
    def projectPathLabel(self) -> str:  # noqa: N802
        return self._project_path.name if self._project_path else "Unsaved project"

    @Property(bool, notify=stateChanged)
    def dirty(self) -> bool:
        return self._dirty

    @Property(bool, notify=reportBusyChanged)
    def reportBusy(self) -> bool:  # noqa: N802
        return self._report_busy

    @Property(str, notify=stateChanged)
    def currentView(self) -> str:  # noqa: N802
        return self._current_view

    @Property("QVariantList", notify=stateChanged)
    def pages(self) -> list[dict[str, str]]:
        return [
            {"id": str(page["id"]), "name": str(page["name"]), "hidden": bool(page.get("hidden", False))}
            for page in self._project["report"]["pages"]
        ]

    @Property("QVariantList", constant=True)
    def dataSourceCatalog(self) -> list[dict[str, object]]:  # noqa: N802
        """Return category-specific source rows for the UI-only picker catalog."""
        return [dict(item) for item in DATA_SOURCE_CATALOG]

    @Property(int, notify=stateChanged)
    def activePageIndex(self) -> int:  # noqa: N802
        pages = self._project["report"]["pages"]
        return next(
            (index for index, page in enumerate(pages) if page["id"] == self._active_page_id),
            0,
        )

    @Property(str, notify=stateChanged)
    def activePageName(self) -> str:  # noqa: N802
        pages = self._project["report"]["pages"]
        index = self.activePageIndex
        return str(pages[index]["name"]) if pages else ""

    @Property("QVariantList", notify=stateChanged)
    def activePageVisuals(self) -> list[str]:  # noqa: N802
        pages = self._project["report"]["pages"]
        index = self.activePageIndex
        if not pages:
            return []
        visuals = pages[index].get("visuals", [])
        return [str(v.get("title", "")) if isinstance(v, dict) else str(v) for v in visuals]

    @Property("QVariantList", notify=stateChanged)
    def activeVisualWells(self) -> list[dict[str, object]]:  # noqa: N802
        if not self._selected_visual:
            return []
        pages = self._project["report"]["pages"]
        index = self.activePageIndex
        page = pages[index]
        visual = next((v for v in page.get("visuals", []) if isinstance(v, dict) and v.get("title") == self._selected_visual), None)
        if not visual:
            return []
            
        v_type = visual.get("type", "card")
        if v_type == "scatter":
            wells = ["X-axis", "Y-axis", "Legend", "Details", "Tooltips"]
        elif v_type == "waterfall":
            wells = ["X-axis", "Y-axis", "Tooltips"]
        elif v_type == "treemap":
            wells = ["X-axis", "Y-axis", "Tooltips"]
        elif v_type == "matrix":
            wells = ["Rows", "Columns", "Values", "Tooltips"]
        elif v_type == "lineClusteredColumn":
            wells = ["X-axis", "Column Y-axis", "Line Y-axis", "Tooltips"]
        elif v_type == "lineStackedColumn":
            wells = ["X-axis", "Column Y-axis", "Column legend", "Line Y-axis", "Tooltips"]
        elif v_type == "gauge":
            wells = ["Value", "Minimum", "Maximum", "Target", "Tooltips"]
        elif v_type == "kpi":
            wells = ["Indicator", "Trend axis", "Target goals", "Tooltips"]
        elif v_type == "map":
            wells = ["Location", "Latitude", "Longitude", "Size", "Legend", "Tooltips"]
        elif v_type in {"filledMap", "shapeMap"}:
            wells = ["Location", "Legend", "Values", "Tooltips"]
        elif v_type in {
            "column", "bar", "stackedBar", "stackedColumn", "bar100", "column100",
            "stackedArea", "area100",
            "line", "area", "pie", "donut", "funnel", "ribbon",
        }:
            wells = ["X-axis", "Y-axis", "Legend", "Tooltips"]
        elif v_type in {"shape", "text_box", "image"}:
            return []
        else:
            wells = ["Fields", "Tooltips"]
            
        assigned_fields = visual.get("fields", {})
        return [
            {
                "name": well,
                "fields": assigned_fields.get(well, []),
                "aggregations": dict(visual.get("field_aggregations", {})),
            }
            for well in wells
        ]

    @Property("QVariantList", notify=stateChanged)
    def activeVisualInteractions(self) -> list[dict[str, object]]:  # noqa: N802
        page = self._active_page()
        if not page or not self._selected_visual:
            return []
        visuals = [item for item in page.get("visuals", []) if isinstance(item, dict)]
        source = next((item for item in visuals if item.get("title") == self._selected_visual), None)
        if source is None or source.get("type") == "card":
            return []
        result = []
        for target in visuals:
            if target is source or not target.get("title"):
                continue
            mode = self._visual_interaction_mode(source, target)
            result.append({
                "title": str(target["title"]),
                "mode": mode,
                "mode_index": {"filter": 0, "highlight": 1, "none": 2}[mode],
            })
        return result

    @staticmethod
    def _visual_persistence_id(visual: dict[str, Any]) -> str:
        return str(visual.get("id") or visual.get("title") or "")

    def _visual_interaction_mode(
        self, source: dict[str, Any], target: dict[str, Any]
    ) -> str:
        page = self._active_page()
        source_id = self._visual_persistence_id(source)
        target_id = self._visual_persistence_id(target)
        for interaction in (page.get("visual_interactions", []) if page else []):
            if (
                interaction.get("source_visual_id") == source_id
                and interaction.get("target_visual_id") == target_id
            ):
                mode = str(interaction.get("mode", "filter"))
                return mode if mode in {"filter", "highlight", "none"} else "filter"
        return "filter"

    @Slot(str, str, str)
    def set_visual_interaction(
        self, source_title: str, target_title: str, mode: str
    ) -> None:
        mode = mode.strip().casefold()
        page = self._active_page()
        visuals = [item for item in (page.get("visuals", []) if page else []) if isinstance(item, dict)]
        source = next((item for item in visuals if item.get("title") == source_title), None)
        target = next((item for item in visuals if item.get("title") == target_title), None)
        if source is None or target is None or source is target:
            self._set_status("Choose two different visuals on this page.")
            return
        if source.get("type") == "card":
            self._set_status("A Card visual has no category selection to send to other visuals.")
            return
        if mode not in {"filter", "highlight", "none"}:
            self._set_status("Visual interactions support Filter, Highlight, or None.")
            return
        source_id = self._visual_persistence_id(source)
        target_id = self._visual_persistence_id(target)
        interactions = page.setdefault("visual_interactions", [])
        interaction = next((
            item for item in interactions
            if item.get("source_visual_id") == source_id
            and item.get("target_visual_id") == target_id
        ), None)
        if mode == "filter":
            if interaction is None:
                return
            interactions.remove(interaction)
        elif interaction is not None and interaction.get("mode") == mode:
            return
        elif interaction is None:
            interactions.append({
                "source_visual_id": source_id,
                "target_visual_id": target_id,
                "mode": mode,
            })
        else:
            interaction["mode"] = mode
        self._dirty = True
        self._report_view_refusal_for_user_action()
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(str, str, result=str)
    def visualFieldAggregation(self, well_name: str, field_name: str) -> str:  # noqa: N802
        if _visual_measure_name(field_name) is not None:
            return ""
        if well_name not in {
            "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
            "Maximum", "Target", "Indicator", "Target goals", "Fields", "Values",
        } or not self._selected_visual:
            return ""
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None or (
            well_name in {"Y-axis", "Column Y-axis", "Line Y-axis"}
            and field_name not in visual.get("fields", {}).get(well_name, [])
        ) or (
            well_name in {"Value", "Minimum", "Maximum", "Target"}
            and (
                visual.get("type") != "gauge"
                or field_name not in visual.get("fields", {}).get(well_name, [])
            )
        ) or (
            well_name in {"Indicator", "Target goals"}
            and (
                visual.get("type") != "kpi"
                or field_name not in visual.get("fields", {}).get(well_name, [])
            )
        ) or (
            well_name == "Fields" and (
                visual.get("type") != "card"
                or field_name not in visual.get("fields", {}).get(well_name, [])
            )
        ) or (
            well_name == "Values" and (
                visual.get("type") not in {"matrix", "filledMap", "shapeMap"}
                or field_name not in visual.get("fields", {}).get(well_name, [])
            )
        ):
            return ""
        key = str(visual.get("field_aggregations", {}).get(field_name, "sum")).casefold()
        return _VISUAL_FIELD_AGGREGATIONS.get(key, "Sum")

    @Property("QVariantList", notify=stateChanged)
    def activeVisualPropertyGroups(self) -> list[dict[str, object]]:  # noqa: N802
        if not self._selected_visual:
            return []

        page = self._active_page()
        if not page:
            return []
        visual = next((v for v in page.get("visuals", []) if isinstance(v, dict) and v.get("title") == self._selected_visual), None)
        if not visual:
            return []

        v_type = str(visual.get("type", ""))
        non_chart_types = {"button", "text_box", "image", "shape", "card", "table", "matrix"}
        is_chart = v_type not in non_chart_types and not v_type.startswith("shape:")

        if is_chart:
            # Chart visuals: Visual tab and General tab with toggle keys
            x_toggle, y_toggle = AXIS_CARD_TOGGLES.get(v_type, (None, None))
            visual_tab_groups = [
                {
                    "tab": "Visual",
                    "name": "X-axis",
                    "toggleKey": x_toggle,
                    "toggleValue": bool(visual.get("show_x_axis", True)) if x_toggle else False,
                    "properties": [
                        {"key": "show_x_title", "label": "Title", "type": "boolean", "value": bool(visual.get("show_x_title", False))},
                    ],
                },
                {
                    "tab": "Visual",
                    "name": "Y-axis",
                    "toggleKey": y_toggle,
                    "toggleValue": bool(visual.get("show_y_axis", True)) if y_toggle else False,
                    "properties": [
                        {"key": "show_y_title", "label": "Title", "type": "boolean", "value": bool(visual.get("show_y_title", False))},
                    ],
                },
                {
                    "tab": "Visual",
                    "name": "Gridlines",
                    "toggleKey": "show_gridlines",
                    "toggleValue": bool(visual.get("show_gridlines", True)),
                    "properties": [],
                },
                {
                    "tab": "Visual",
                    "name": "Colors",
                    "toggleKey": None,
                    "toggleValue": False,
                    "properties": [
                        {"key": "color", "label": "Color", "type": "color", "value": visual.get("color", "#0078D4")},
                    ],
                },
                {
                    "tab": "Visual",
                    "name": "Data labels",
                    "toggleKey": "show_data_labels",
                    "toggleValue": bool(visual.get("show_data_labels", False)),
                    "properties": [
                        {"key": "data_label_color", "label": "Color", "type": "color", "value": visual.get("data_label_color", "#425466")},
                    ],
                },
                {
                    "tab": "Visual",
                    "name": "Legend",
                    "toggleKey": "show_legend",
                    "toggleValue": bool(visual.get("show_legend", False)),
                    "properties": [
                        {"key": "legend_position", "label": "Position", "type": "choice", "value": visual.get("legend_position", "top"), "options": ["top", "bottom"]},
                    ],
                },
            ]

            general_tab_groups = [
                {
                    "tab": "General",
                    "name": "Properties",
                    "toggleKey": None,
                    "toggleValue": False,
                    "properties": [
                        {"key": "x", "label": "X Position", "type": "number", "value": visual.get("x", 10)},
                        {"key": "y", "label": "Y Position", "type": "number", "value": visual.get("y", 10)},
                        {"key": "width", "label": "Width", "type": "number", "value": visual.get("width", 300)},
                        {"key": "height", "label": "Height", "type": "number", "value": visual.get("height", 200)},
                    ],
                },
                {
                    "tab": "General",
                    "name": "Title",
                    "toggleKey": "show_title",
                    "toggleValue": bool(visual.get("show_title", True)),
                    "properties": [
                        {"key": "title", "label": "Text", "type": "string", "value": visual.get("title", "")},
                        {"key": "title_font_size", "label": "Font size", "type": "number", "value": visual.get("title_font_size", 14)},
                        {"key": "title_color", "label": "Font color", "type": "color", "value": visual.get("title_color", "#283746")},
                        {"key": "title_align", "label": "Alignment", "type": "choice", "value": visual.get("title_align", "left"), "options": ["left", "center", "right"]},
                    ],
                },
                {
                    "tab": "General",
                    "name": "Effects > Background",
                    "toggleKey": "show_background",
                    "toggleValue": bool(visual.get("show_background", True)),
                    "properties": [
                        {"key": "background_color", "label": "Color", "type": "color", "value": visual.get("background_color", "#FFFFFF")},
                        {"key": "background_transparency", "label": "Transparency", "type": "number", "value": visual.get("background_transparency", 0)},
                    ],
                },
                {
                    "tab": "General",
                    "name": "Effects > Visual border",
                    "toggleKey": "show_border",
                    "toggleValue": bool(visual.get("show_border", True)),
                    "properties": [
                        {"key": "border_color", "label": "Color", "type": "color", "value": visual.get("border_color", "#d9e0e6")},
                        {"key": "border_radius", "label": "Rounded corners px", "type": "number", "value": visual.get("border_radius", 7)},
                    ],
                },
            ]
            if v_type not in X_AXIS_CARD_TYPES:
                visual_tab_groups = [g for g in visual_tab_groups if g["name"] != "X-axis"]
            if v_type not in Y_AXIS_CARD_TYPES:
                visual_tab_groups = [g for g in visual_tab_groups if g["name"] != "Y-axis"]
            if v_type in NO_GRIDLINES_CARD_TYPES:
                visual_tab_groups = [g for g in visual_tab_groups if g["name"] != "Gridlines"]
            return visual_tab_groups + general_tab_groups

        # Non-chart visuals: put under General, keep type-specific group and existing properties
        groups = [
            {
                "tab": "General",
                "name": "General",
                "toggleKey": None,
                "toggleValue": False,
                "properties": [
                    {"key": "title", "label": "Title Text", "type": "string", "value": visual.get("title", "")},
                    {"key": "x", "label": "X Position", "type": "number", "value": visual.get("x", 10)},
                    {"key": "y", "label": "Y Position", "type": "number", "value": visual.get("y", 10)},
                    {"key": "width", "label": "Width", "type": "number", "value": visual.get("width", 300)},
                    {"key": "height", "label": "Height", "type": "number", "value": visual.get("height", 200)},
                ]
            },
            {
                "tab": "General",
                "name": "Data Colors",
                "toggleKey": None,
                "toggleValue": False,
                "properties": [
                    {"key": "color", "label": "Primary Color", "type": "color", "value": visual.get("color", "#0078D4")},
                    {"key": "show_data_labels", "label": "Data Labels", "type": "boolean", "value": visual.get("show_data_labels", False)},
                    {"key": "show_legend", "label": "Legend", "type": "boolean", "value": visual.get("show_legend", False)},
                ]
            },
            {
                "tab": "General",
                "name": "Action",
                "toggleKey": None,
                "toggleValue": False,
                "properties": [
                    {"key": "actionUrl", "label": "Web URL", "type": "string", "value": visual.get("actionUrl", "")},
                    {"key": "text", "label": "Button Text", "type": "string", "value": visual.get("text", "")},
                ]
            } if visual.get("type") == "button" else None
        ]
        if visual.get("type") == "text_box":
            groups.insert(1, {
                "tab": "General",
                "name": "Text",
                "toggleKey": None,
                "toggleValue": False,
                "properties": [
                    {"key": "text", "label": "Text", "type": "string", "value": visual.get("text", "")},
                ],
            })
        if visual.get("type") == "image":
            groups.insert(1, {
                "tab": "General",
                "name": "Image",
                "toggleKey": None,
                "toggleValue": False,
                "properties": [
                    {"key": "image_path", "label": "Image path", "type": "string", "value": visual.get("image_path", "")},
                ],
            })

        return [group for group in groups if group is not None]

    @Property("QVariantList", notify=stateChanged)
    def activeVisualObjects(self) -> list[dict[str, object]]:  # noqa: N802
        pages = self._project["report"]["pages"]
        index = self.activePageIndex
        return list(pages[index].get("visuals", [])) if pages else []

    def _active_page(self) -> dict[str, Any] | None:
        return next(
            (page for page in self._project["report"]["pages"]
             if page.get("id") == self._active_page_id),
            None,
        )

    @Property(str, notify=stateChanged)
    def sourceName(self) -> str:  # noqa: N802
        if self._source_path:
            return self._source_path.name
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == self._active_source_id),
            None,
        )
        return str(source.get("name", "")) if source else ""

    @Property(str, notify=stateChanged)
    def sourceIconName(self) -> str:  # noqa: N802
        return "table" if self._active_source_kind in {"inline", "query", "sql_server", "odata", "web", "m_query"} else (self._active_source_kind or "csv")

    @Property(QObject, constant=True)
    def formulaBar(self) -> QObject:  # noqa: N802
        """The Power BI style formula bar that authors measures and calculated columns."""
        return self._formula_bar

    @Property(bool, notify=stateChanged)
    def sourceLoaded(self) -> bool:  # noqa: N802
        return self._source_id is not None

    @Property(bool, notify=stateChanged)
    def canRefreshSource(self) -> bool:  # noqa: N802
        return (
            self.sourceLoaded
            and not self.activeSourceExcludedFromRefresh
            and (
                self._active_source_kind in {"query", "sql_server", "odata", "web"}
                or self._active_query_reads_files()
                or (
                    self._active_source_path is not None
                    and self._active_source_kind in SUPPORTED_SOURCE_KINDS
                )
            )
        )

    def _active_query_reads_files(self) -> bool:
        """True when the active query is a script that reads chosen files, so Refresh reads them again (CSV1)."""
        if self._active_source_kind != "m_query":
            return False
        source = next(
            (item for item in self._project.get("data_sources", []) if item.get("id") == self._active_source_id),
            None,
        )
        return bool(source and source.get("files"))

    @Property(bool, notify=stateChanged)
    def canRefreshAllSources(self) -> bool:  # noqa: N802
        return any(
            self._source_is_refresh_root(source)
            for source in self._project.get("data_sources", [])
        )

    @Property(bool, notify=stateChanged)
    def activeSourceExcludedFromRefresh(self) -> bool:  # noqa: N802
        if self._active_source_id is None:
            return False
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == self._active_source_id),
            None,
        )
        return source is not None and not self._source_refresh_included(source)

    @Property("QVariantList", notify=stateChanged)
    def recentSources(self) -> list[dict[str, Any]]:  # noqa: N802
        return [
            {
                "path": item.path,
                "name": item.display_name,
                "kind": item.kind,
                "exists": item.exists,
            }
            for item in self._recent_source_store.sources
        ]

    @Property(str, notify=stateChanged)
    def sourceWarning(self) -> str:  # noqa: N802
        return self._source_warning

    @Property(bool, notify=stateChanged)
    def largeTableLoaded(self) -> bool:  # noqa: N802
        return self._active_store_candidate is not None

    @Property(int, notify=stateChanged)
    def rowCount(self) -> int:  # noqa: N802
        if self._active_store_candidate is not None:
            return self._active_store_candidate.row_count
        return len(self._rows_backing)

    @Property(int, notify=stateChanged)
    def columnCount(self) -> int:  # noqa: N802
        return len(self._headers)

    @Property("QVariantList", notify=stateChanged)
    def headers(self) -> list[str]:
        return list(self._headers)

    @Property("QVariantList", notify=stateChanged)
    def columnTypes(self) -> list[dict[str, str]]:  # noqa: N802
        type_map = self._active_column_type_map()
        return [
            {"column": header, "type": type_map.get(header, "text")}
            for header in self._headers
        ]

    @Property(QObject, notify=stateChanged)
    def dataModel(self) -> QObject:  # noqa: N802
        if self._active_store_candidate is not None and self._store_table_model is not None:
            return self._store_table_model
        return self._table_model

    @Property("QVariantList", notify=stateChanged)
    def fieldNames(self) -> list[str]:  # noqa: N802
        return list(self._headers)

    @Property("QVariantList", notify=stateChanged)
    def filteredFields(self) -> list[str]:  # noqa: N802
        query = self._field_query.casefold()
        fields = [field for field in self._headers if query in field.casefold()]
        measures = [
            _visual_measure_binding(str(item["name"]))
            for item in self._project.get("model", {}).get("measures", [])
            if not item.get("is_hidden", False)
            if query in f"measure {item['name']}".casefold()
        ]
        return [*fields, *measures]

    def _tree_state_key(self) -> tuple[Any, ...]:
        active_table_id = self._active_model_table_id()
        model_tables = self._project.get("model", {}).get("tables", [])
        hidden_cols_sig = tuple(
            (str(mt.get("id", "")), tuple(mt.get("hidden_columns") or mt.get("hiddenColumns") or []))
            for mt in model_tables
        )
        measures_sig = tuple(
            (str(m.get("name", "")), str(m.get("home_table_id", "")), bool(m.get("is_hidden", False)))
            for m in self._project.get("model", {}).get("measures", [])
        )
        catalog_sig = tuple(
            (
                str(t.get("id", "")),
                str(t.get("displayName") or t.get("name") or ""),
                bool(t.get("loaded")),
                bool(t.get("loadEnabled")),
                tuple(t.get("headers") or []),
                tuple(sorted((t.get("columnTypes") or {}).items())),
            )
            for t in self._table_catalog
        )
        expanded_sig = tuple(sorted(self._table_expanded.items()))
        return (
            active_table_id,
            self._field_query,
            self._selected_visual,
            expanded_sig,
            hidden_cols_sig,
            measures_sig,
            catalog_sig,
        )

    def _tree_visual_fields_sig(self) -> Any:
        page = self._active_page()
        visual = None
        if self._selected_visual and page:
            visual = next((
                item for item in page.get("visuals", [])
                if isinstance(item, dict) and item.get("title") == self._selected_visual
            ), None)
        if visual is None:
            return None
        f = visual.get("fields")
        if not isinstance(f, dict):
            return None
        return tuple(sorted((k, tuple(str(x) for x in v)) for k, v in f.items() if isinstance(v, list)))

    def _invalidate_field_tree_cache(self) -> None:
        self._field_tree_cache = None
        self._field_tree_flat_cache = None

    @Property("QVariantList", notify=stateChanged)
    def fieldTree(self) -> list[dict[str, Any]]:  # noqa: N802
        key = self._tree_state_key() + (self._tree_visual_fields_sig(),)
        if self._field_tree_cache is not None and getattr(self, "_field_tree_key", None) == key:
            return self._field_tree_cache

        active_table_id = self._active_model_table_id()
        tables = [
            table for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled")
        ]
        tables.sort(key=lambda t: str(t.get("displayName") or t.get("name") or "").casefold())

        # Collect selected visual fields
        selected_bindings: set[tuple[str, str]] = set()
        selected_measures: set[str] = set()
        page = self._active_page()
        visual = None
        if self._selected_visual and page:
            visual = next((
                item for item in page.get("visuals", [])
                if isinstance(item, dict) and item.get("title") == self._selected_visual
            ), None)
        if visual is not None:
            vis_table_id = str(visual.get("table_id") or active_table_id)
            for well_name, well_fields in visual.get("fields", {}).items():
                if not isinstance(well_fields, list):
                    continue
                for item in well_fields:
                    m_name = _visual_measure_name(item)
                    if m_name is not None:
                        selected_measures.add(m_name.casefold())
                    else:
                        c_name = _visual_field_column(item)
                        if isinstance(item, dict):
                            t_id = str(item.get("table_id") or vis_table_id)
                        else:
                            t_id = vis_table_id
                        selected_bindings.add((t_id, c_name))

        model_measures = self._project.get("model", {}).get("measures", [])
        has_query = bool(self._field_query.strip())
        query = self._field_query.casefold()

        model_tables = self._project.get("model", {}).get("tables", [])
        model_tables_by_id = {str(mt.get("id", "")): mt for mt in model_tables}
        model_tables_by_name = {str(mt.get("name", "")): mt for mt in model_tables}

        result = []
        for table in tables:
            t_id = str(table.get("id", ""))
            t_name = str(table.get("displayName") or table.get("name") or "")
            is_date_table = bool(table.get("dateColumn") or table.get("date_column"))

            m_table = model_tables_by_id.get(t_id) or model_tables_by_name.get(t_name) or {}
            hidden_cols = set(table.get("hidden_columns") or table.get("hiddenColumns") or [])
            hidden_cols.update(m_table.get("hidden_columns") or m_table.get("hiddenColumns") or [])

            # Also support per-column is_hidden or hidden_columns list
            fields: list[dict[str, Any]] = []

            # Columns
            col_types = table.get("columnTypes", {})
            headers = list(table.get("headers", []))
            for col in headers:
                if col in hidden_cols:
                    continue
                if has_query and query not in col.casefold():
                    continue
                binding = col
                in_visual = (t_id, col) in selected_bindings
                dtype = str(col_types.get(col, "text"))
                fields.append({
                    "binding": binding,
                    "label": col,
                    "tableId": t_id,
                    "kind": "column",
                    "dataType": dtype,
                    "inVisual": in_visual,
                })

            # Measures belonging to this table
            for m in model_measures:
                if m.get("is_hidden", False):
                    continue
                m_name = str(m.get("name", ""))
                home_id = str(m.get("home_table_id") or "")
                if home_id:
                    if home_id != t_id:
                        continue
                else:
                    if t_id != active_table_id:
                        continue
                if has_query and (query not in m_name.casefold() and query not in f"measure {m_name}".casefold()):
                    continue
                binding = _visual_measure_binding(m_name)
                in_visual = m_name.casefold() in selected_measures
                fields.append({
                    "binding": binding,
                    "label": m_name,
                    "tableId": t_id,
                    "kind": "measure",
                    "dataType": "measure",
                    "inVisual": in_visual,
                })

            # Sort fields A-Z by label
            fields.sort(key=lambda f: str(f.get("label", "")).casefold())

            if has_query:
                if not fields:
                    continue
                expanded = True
            else:
                if t_id in self._table_expanded:
                    expanded = self._table_expanded[t_id]
                else:
                    expanded = (t_id == active_table_id)

            result.append({
                "table": t_name,
                "tableId": t_id,
                "expanded": bool(expanded),
                "isDateTable": is_date_table,
                "fields": fields,
            })

        self._field_tree_cache = result
        self._field_tree_key = key
        return self._field_tree_cache

    @Property("QVariantList", notify=stateChanged)
    def fieldTreeFlatNodes(self) -> list[dict[str, Any]]:  # noqa: N802
        key = self._tree_state_key()
        if self._field_tree_flat_cache is not None and getattr(self, "_field_tree_flat_key", None) == key:
            return self._field_tree_flat_cache

        nodes: list[dict[str, Any]] = []
        active_table_id = self._active_model_table_id()
        for entry in self.fieldTree:
            t_id = str(entry.get("tableId", ""))
            t_name = str(entry.get("table", ""))
            is_expanded = bool(entry.get("expanded", False))
            nodes.append({
                "isTable": True,
                "tableId": t_id,
                "tableName": t_name,
                "expanded": is_expanded,
                "isDateTable": bool(entry.get("isDateTable", False)),
            })
            if is_expanded:
                for f in entry.get("fields", []):
                    b = str(f.get("binding", ""))
                    lbl = str(f.get("label", ""))
                    kind = str(f.get("kind", ""))
                    dtype = str(f.get("dataType", ""))
                    in_vis = bool(f.get("inVisual", False))
                    dax_name = _visual_measure_name(b) or ""
                    
                    if dax_name:
                        report_lbl = f"Measure · {dax_name}"
                        visual_lbl = f"Measure · {dax_name}"
                    else:
                        report_lbl = lbl
                        visual_lbl = f"{t_name} · {lbl}" if (t_id and t_id != active_table_id) else lbl

                    nodes.append({
                        "isTable": False,
                        "tableId": t_id,
                        "tableName": t_name,
                        "binding": b,
                        "label": lbl,
                        "displayLabel": visual_lbl,
                        "reportDisplayLabel": report_lbl,
                        "daxName": dax_name,
                        "kind": kind,
                        "dataType": dtype,
                        "inVisual": in_vis,
                    })

        self._field_tree_flat_cache = nodes
        self._field_tree_flat_key = key
        return self._field_tree_flat_cache

    @Slot(str, result=bool)
    def isTableExpanded(self, table_id: str) -> bool:  # noqa: N802
        if self._field_query.strip():
            return True
        if table_id in self._table_expanded:
            return bool(self._table_expanded[table_id])
        return (table_id == self._active_model_table_id())

    @Slot(str, result=bool)
    def isFieldInVisual(self, binding: str) -> bool:  # noqa: N802
        page = self._active_page()
        if not self._selected_visual or not page:
            return False
        visual = next((
            item for item in page.get("visuals", [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None:
            return False
        m_target = _visual_measure_name(binding)
        for well_fields in visual.get("fields", {}).values():
            if not isinstance(well_fields, list):
                continue
            for item in well_fields:
                if m_target is not None:
                    if _visual_measure_name(item) == m_target:
                        return True
                else:
                    if _visual_field_column(item) == binding:
                        return True
        return False

    @Slot(str, bool)
    def setTableExpanded(self, table_id: str, expanded: bool) -> None:  # noqa: N802
        self._table_expanded[str(table_id)] = bool(expanded)
        self.stateChanged.emit()

    @Slot(str)
    def focusTable(self, table_id: str) -> None:  # noqa: N802
        self.selectTable(str(table_id))
        expanded: dict[str, bool] = {}
        for table in self._table_catalog:
            t_id = str(table.get("id") or table.get("sourceId") or "")
            expanded[t_id] = (t_id == str(table_id))
        self._table_expanded = expanded
        self.stateChanged.emit()

    @Slot()
    def expandAllTables(self) -> None:  # noqa: N802
        for table in self._table_catalog:
            self._table_expanded[str(table.get("id", ""))] = True
        self.stateChanged.emit()

    @Slot()
    def collapseAllTables(self) -> None:  # noqa: N802
        for table in self._table_catalog:
            self._table_expanded[str(table.get("id", ""))] = False
        self.stateChanged.emit()

    @Slot(str, str, bool)
    @Slot(str, bool)
    @Slot(object, bool)
    def toggleFieldInVisual(self, *args) -> None:  # noqa: N802
        if len(args) == 3:
            table_id = str(args[0])
            binding = args[1]
            in_visual = bool(args[2])
        elif len(args) == 2:
            table_id = None
            binding = args[0]
            in_visual = bool(args[1])
        else:
            return

        if not self._selected_visual:
            return
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None:
            return

        active_table_id = self._active_model_table_id()
        vis_table_id = str(visual.get("table_id") or active_table_id)

        # Parse binding if dict
        if isinstance(binding, dict):
            if not table_id:
                table_id = str(binding.get("table_id", ""))
            binding = str(binding.get("column", ""))

        if not in_visual:
            # Remove field from visual matching table and column
            target_table_id = table_id or active_table_id
            for well_name, well_fields in list(visual.get("fields", {}).items()):
                if not isinstance(well_fields, list):
                    continue
                matching = []
                for item in well_fields:
                    if isinstance(binding, str) and _visual_measure_name(binding) is not None:
                        if _visual_measure_name(item) == _visual_measure_name(binding):
                            matching.append(item)
                    else:
                        b_col = str(binding)
                        if isinstance(item, dict):
                            i_col = str(item.get("column", ""))
                            i_tid = str(item.get("table_id", vis_table_id))
                        else:
                            i_col = str(item)
                            i_tid = vis_table_id
                        if b_col == i_col and (not table_id or i_tid == target_table_id):
                            matching.append(item)
                for match in matching:
                    self.remove_field_from_well(well_name, match)
        else:
            # Add field to visual
            is_measure = _visual_measure_name(binding) is not None
            if not is_measure and table_id and table_id != self._active_source_id:
                self.selectTable(table_id)

            options = [str(w.get("name", "")) for w in self.activeVisualWells]
            if not options:
                return

            chart_type = str(self.selectedChartType or visual.get("type", ""))
            binding_to_add = str(binding)

            # Determine preferred well
            if is_measure:
                if chart_type == "matrix":
                    preferred = ["Values"]
                elif chart_type == "gauge":
                    preferred = ["Value"]
                elif chart_type == "kpi":
                    preferred = ["Indicator"]
                elif chart_type in {"lineClusteredColumn", "lineStackedColumn"}:
                    preferred = ["Column Y-axis", "Line Y-axis"]
                else:
                    preferred = ["Y-axis", "Value", "Fields", "Values", "Indicator"]
            else:
                if chart_type in {"slicer", "table", "card"}:
                    preferred = ["Fields"]
                elif chart_type == "matrix":
                    preferred = ["Rows"]
                elif chart_type in {"map", "filledMap", "shapeMap"}:
                    preferred = ["Location", "Values"]
                elif chart_type == "scatter":
                    preferred = ["Details", "X-axis", "Legend"]
                else:
                    preferred = ["X-axis", "Rows", "Fields", "Location", "Details", "Legend"]

            target_well = None
            for p in preferred:
                if p in options:
                    target_well = p
                    break
            if not target_well:
                target_well = options[0]

            self.add_field_to_well(target_well, binding_to_add)

    @Property("QVariantList", notify=stateChanged)
    def activeVisualFieldOptions(self) -> list[str]:  # noqa: N802
        options = self.filteredFields
        page = self._active_page()
        if not self._selected_visual or page is None:
            return options
        visual = next((
            item for item in page.get("visuals", [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is not None and visual.get("type") == "slicer":
            return [item for item in options if _visual_measure_name(item) is None]
        return options

    @Slot("QVariant", result=str)
    def visualFieldLabel(self, binding: Any) -> str:  # noqa: N802
        column = _visual_field_column(binding)
        measure_name = _visual_measure_name(column)
        if measure_name:
            return f"Measure · {measure_name}"
        table_id = str(binding.get("table_id", "")) if isinstance(binding, dict) else ""
        table = next((
            item for item in self._table_catalog
            if table_id and str(item.get("id", "")) == table_id
        ), None)
        if table is not None:
            table_name = str(table.get("displayName") or table.get("name") or table_id)
            return f"{table_name} · {column}"
        return column

    @Slot("QVariant", result=str)
    def reportFieldDisplayLabel(self, binding: Any) -> str:  # noqa: N802
        column = _visual_field_column(binding)
        measure_name = _visual_measure_name(column)
        if measure_name:
            return f"Measure · {measure_name}"
        table_id = self._active_model_table_id()
        table = next((
            item for item in self._table_catalog
            if table_id and str(item.get("id", "")) == table_id
        ), None)
        if table is None:
            return column
        table_name = str(table.get("displayName") or table.get("name") or table_id)
        return f"{table_name} · {column}"

    @Slot("QVariant", result=bool)
    def visualFieldIsMeasure(self, binding: Any) -> bool:  # noqa: N802
        return _visual_measure_name(binding) is not None

    @Property("QVariantMap", notify=stateChanged)
    def reportKpis(self) -> dict[str, str]:  # noqa: N802
        return dict(self._kpis)

    @Property("QVariantMap", notify=stateChanged)
    def visualKpis(self) -> dict[str, str]:  # noqa: N802
        return dict(self._visual_kpis)

    @Property("QVariantList", notify=stateChanged)
    def reportKpiNames(self) -> list[str]:  # noqa: N802
        visible_measures = [
            str(item["name"])
            for item in self._project.get("model", {}).get("measures", [])
            if not item.get("is_hidden", False)
        ]
        return ["Revenue", "Cost", "Margin", "Units", "Orders", *visible_measures]

    @Property("QVariantList", notify=stateChanged)
    def monthlySeries(self) -> list[dict[str, str | float]]:  # noqa: N802
        return [dict(item) for item in self._monthly_series]

    @Property("QVariantList", notify=stateChanged)
    def regionSeries(self) -> list[dict[str, str | float]]:  # noqa: N802
        return [dict(item) for item in self._region_series]

    @Slot(str, result="QVariantList")
    def monthlySeriesForVisual(self, visual_name: str) -> list[dict[str, str | float]]:  # noqa: N802
        series = self._monthly_visual_series.get(visual_name, self._monthly_series)
        return [dict(item) for item in series]

    @Slot(str, result="QVariantList")
    def regionSeriesForVisual(self, visual_name: str) -> list[dict[str, str | float]]:  # noqa: N802
        series = self._region_visual_series.get(visual_name, self._region_series)
        return [dict(item) for item in series]

    @Slot(str, result="QVariantList")
    def visualSeries(self, visual_name: str) -> list[dict[str, object]]:
        series = self._generate_dynamic_visual_series(visual_name)
        return [dict(item) for item in series]

    def _visual_has_cell_errors(
        self,
        visual: dict[str, Any],
        rows_by_table: dict[str, list[dict[str, Any]]],
    ) -> bool:
        fields = visual.get("fields", {})
        visual_type = str(visual.get("type", ""))
        wells_by_type = {
            "map": ("Location", "Latitude", "Longitude", "Size", "Legend"),
            "filledMap": ("Location", "Legend", "Values"),
            "shapeMap": ("Location", "Legend", "Values"),
            "scatter": ("X-axis", "Y-axis", "Legend", "Details"),
            "gauge": ("Value", "Minimum", "Maximum", "Target"),
            "kpi": ("Indicator", "Trend axis", "Target goals"),
            "slicer": ("Fields", "X-axis"),
            "table": ("Fields",),
            "matrix": ("Rows", "Columns", "Values"),
        }
        wells = wells_by_type.get(
            visual_type,
            ("X-axis", "Y-axis", "Column Y-axis", "Column legend", "Line Y-axis", "Legend"),
        )
        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        bound_rows = rows_by_table.get(bound_table_id, [])
        for well_name in wells:
            bindings = fields.get(well_name, [])
            if not isinstance(bindings, list):
                continue
            for binding in bindings:
                binding_table_id = bound_table_id
                if isinstance(binding, dict):
                    column = str(binding.get("column", ""))
                    binding_table_id = str(binding.get("table_id", bound_table_id))
                elif isinstance(binding, (list, tuple)):
                    column = str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
                else:
                    column = str(binding)
                if not column:
                    continue
                if _visual_measure_name(column):
                    # Measure evaluation checks its own referenced columns and
                    # reports a MeasureError. Unrelated table cells must not blank it.
                    continue
                else:
                    binding_rows = rows_by_table.get(binding_table_id, bound_rows)
                    if any(is_cell_error(row.get(column)) for row in binding_rows):
                        return True
        return False

    @Slot(str, result=str)
    def visualErrorMessage(self, visual_name: str) -> str:  # noqa: N802
        if self._store_async and self._store_requests is not None and self._store_s1():
            message = self._store_visual_message(visual_name)
            if message:
                return message
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None:
            return ""
        if visual.get("type") in {"filledMap", "shapeMap"}:
            boundary_path = str(visual.get("shape_map_file", ""))
            if not boundary_path:
                return "Choose a local GeoJSON or TopoJSON boundary file."
            try:
                load_boundary_features(
                    boundary_path,
                    object_name=str(visual.get("shape_map_object", "")),
                )
            except ShapeMapError as exc:
                return str(exc)
            if not _visual_well_binding(
                visual.get("fields", {}).get("Location", []),
                str(visual.get("table_id") or self._active_model_table_id()),
            ):
                return "Add a field to the Location well."
        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(visual_name)
        if self._visual_has_cell_errors(visual, rows_by_table):
            return "Power Query errors are present in this visual's data."
        fields = visual.get("fields", {})
        for bindings in fields.values() if isinstance(fields, dict) else []:
            if not isinstance(bindings, list):
                continue
            for binding in bindings:
                if isinstance(binding, dict):
                    column = str(binding.get("column", ""))
                elif isinstance(binding, (list, tuple)):
                    column = str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
                else:
                    column = str(binding)
                measure_name = _visual_measure_name(column)
                if measure_name is None:
                    continue
                try:
                    self._measure_value_for_visual_group(
                        measure_name,
                        measure_context,
                        filter_table_ids,
                        {},
                        str(visual.get("table_id") or self._active_model_table_id()),
                    )
                except MeasureError as exc:
                    if "Power Query cell error" in str(exc):
                        return "Power Query errors are present in this visual's data."
        return ""

    @Slot(str, result="QVariantList")
    def visualLineSeries(self, visual_name: str) -> list[dict[str, object]]:  # noqa: N802
        series = self._generate_dynamic_visual_series(
            visual_name, value_well="Line Y-axis"
        )
        return [dict(item) for item in series]

    @Slot(str, result="QVariantList")
    def visualLineHighlightSeries(self, visual_name: str) -> list[dict[str, object]]:  # noqa: N802
        if not self.visualHighlightSeries(visual_name):
            return []
        series = self._generate_dynamic_visual_series(
            visual_name, include_highlights=True, value_well="Line Y-axis"
        )
        return [dict(item) for item in series]

    @Slot(str, bool, result="QVariantMap")
    def visualGaugeData(
        self, visual_name: str, include_highlights: bool = False
    ) -> dict[str, object]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return {
                "value": 0.0, "minimum": 0.0, "maximum": 1.0,
                "target": None, "highlight_value": None, "has_value": False,
            }
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "gauge":
            return {
                "value": 0.0, "minimum": 0.0, "maximum": 1.0,
                "target": None, "highlight_value": None, "has_value": False,
            }

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(
            visual_name, include_highlights=include_highlights
        )
        source_rows = rows_by_table.get(bound_table_id, [])
        if self._visual_has_cell_errors(visual, rows_by_table):
            return {
                "value": 0.0, "minimum": 0.0, "maximum": 1.0,
                "target": None, "highlight_value": None, "has_value": False,
            }
        fields = visual.get("fields", {})
        well_formats: dict[str, str | None] = {}

        def aggregate_well(well_name: str) -> Decimal | None:
            bindings = fields.get(well_name, [])
            if not isinstance(bindings, list) or not bindings:
                return None
            binding = bindings[0]
            if isinstance(binding, dict):
                column = str(binding.get("column", ""))
            elif isinstance(binding, (list, tuple)):
                column = str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
            else:
                column = str(binding)
            if not column:
                return None
            measure_name = _visual_measure_name(column)
            if measure_name:
                well_formats[well_name] = self._measure_format(measure_name)  # FMT2: label text
                try:
                    return self._measure_value_for_visual_group(
                        measure_name, measure_context, filter_table_ids, {},
                        bound_table_id,
                    )
                except LargeTableError as exc:
                    self._set_status(str(exc))
                    return None
                except (MeasureError, KeyError, TypeError, ValueError):
                    return None
            aggregation = str(visual.get("field_aggregations", {}).get(column, "sum")).casefold()
            if aggregation not in _VISUAL_FIELD_AGGREGATIONS:
                aggregation = "sum"
            raw_values = [row.get(column) for row in source_rows]
            if aggregation == "count":
                count = sum(value is not None and bool(str(value).strip()) for value in raw_values)
                return Decimal(count) if count else Decimal(0)
            numbers = [number for value in raw_values if (number := _report_number(value)) is not None]
            if not numbers:
                return None
            total = sum(numbers, Decimal(0))
            return total / len(numbers) if aggregation == "average" else total

        value = aggregate_well("Value")
        if value is None:
            return {
                "value": 0.0, "minimum": 0.0, "maximum": 1.0,
                "target": None, "highlight_value": None, "has_value": False,
            }
        minimum = aggregate_well("Minimum")
        maximum = aggregate_well("Maximum")
        target = aggregate_well("Target")
        result = {
            "value": float(value),
            "minimum": float(minimum) if minimum is not None else 0.0,
            "maximum": float(maximum) if maximum is not None else float(max(Decimal(1), value)),
            "target": float(target) if target is not None else None,
            "has_value": True,
        }
        for key, well_name, well_value in (
            ("value", "Value", value), ("minimum", "Minimum", minimum),
            ("maximum", "Maximum", maximum), ("target", "Target", target),
        ):
            # FMT2: a default minimum, maximum or target (no measure bound) keeps the raw label.
            text = _chart_value_text(well_value, well_formats.get(well_name))
            if text is not None:
                result[f"{key}_text"] = text
        if not include_highlights:
            highlight = self.visualGaugeHighlightData(visual_name)
            result["highlight_value"] = highlight.get("value")
        return result

    @Slot(str, result="QVariantMap")
    def visualGaugeHighlightData(self, visual_name: str) -> dict[str, object]:  # noqa: N802
        page = self._active_page()
        target = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if target is None or target.get("type") != "gauge":
            return {"has_value": False}
        has_highlight = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, target) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        if not has_highlight:
            return {"has_value": False}
        return self.visualGaugeData(visual_name, True)

    @Slot(str, bool, result="QVariantMap")
    def visualKpiData(
        self, visual_name: str, include_highlights: bool = False
    ) -> dict[str, object]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return {
                "field": "", "trend_field": "", "value": 0.0, "target": None,
                "trend": [], "highlight_value": None, "has_value": False,
            }
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        empty = {
            "field": "", "trend_field": "", "value": 0.0, "target": None,
            "trend": [], "highlight_value": None, "has_value": False,
        }
        if visual is None or visual.get("type") != "kpi":
            return empty

        def field_name(well_name: str) -> str:
            bindings = visual.get("fields", {}).get(well_name, [])
            if not isinstance(bindings, list) or not bindings:
                return ""
            binding = bindings[0]
            if isinstance(binding, dict):
                return str(binding.get("column", ""))
            if isinstance(binding, (list, tuple)):
                return str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
            return str(binding)

        indicator_field = field_name("Indicator")
        trend_field = field_name("Trend axis")
        target_field = field_name("Target goals")
        if not indicator_field or not trend_field:
            return empty

        values = self._generate_dynamic_visual_series(
            visual_name, include_highlights=include_highlights
        )
        if not values:
            return empty
        targets = self._generate_dynamic_visual_series(
            visual_name,
            include_highlights=include_highlights,
            value_well="Target goals",
        ) if target_field else []
        targets_by_label = {str(item["label"]): float(item["value"]) for item in targets}
        targets_text_by_label = {str(item["label"]): item["text"] for item in targets if "text" in item}
        trend: list[dict[str, object]] = []
        for item in values:
            point: dict[str, object] = {
                "label": str(item["label"]),
                "value": float(item["value"]),
                "target": targets_by_label.get(str(item["label"])),
            }
            if "text" in item:  # FMT2: label text from the source item, never from a float
                point["text"] = item["text"]
            if str(item["label"]) in targets_text_by_label:
                point["target_text"] = targets_text_by_label[str(item["label"])]
            trend.append(point)
        latest = trend[-1]
        result: dict[str, object] = {
            "field": self.visualFieldLabel(indicator_field),
            "trend_field": trend_field,
            "value": latest["value"],
            "target": latest["target"],
            "label": latest["label"],
            "trend": trend,
            "highlight_value": None,
            "has_value": True,
        }
        if "text" in latest:
            result["value_text"] = latest["text"]
        if "target_text" in latest:
            result["target_text"] = latest["target_text"]
        if not include_highlights and self.visualHighlightSeries(visual_name):
            highlighted = self.visualKpiData(visual_name, True)
            if highlighted.get("has_value"):
                result["highlight_value"] = highlighted.get("value")
                if "value_text" in highlighted:
                    result["highlight_text"] = highlighted["value_text"]
        return result

    @Slot(str, bool, result="QVariantList")
    def visualMapData(
        self, visual_name: str, include_highlights: bool = False
    ) -> list[dict[str, object]]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return []
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "map":
            return []

        def field_name(well_name: str) -> str:
            bindings = visual.get("fields", {}).get(well_name, [])
            if not isinstance(bindings, list) or not bindings:
                return ""
            binding = bindings[0]
            if isinstance(binding, dict):
                return str(binding.get("column", ""))
            if isinstance(binding, (list, tuple)):
                return str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
            return str(binding)

        latitude_field = field_name("Latitude")
        longitude_field = field_name("Longitude")
        if not latitude_field or not longitude_field:
            return []
        if include_highlights:
            has_highlight = any(
                selected
                and (source := next((
                    item for item in (page.get("visuals", []) if page else [])
                    if isinstance(item, dict) and item.get("title") == source_title
                ), None)) is not None
                and self._visual_interaction_mode(source, visual) == "highlight"
                for source_title, selected in self._cross_filters.items()
            )
            if not has_highlight:
                return []

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        rows_by_table, _, _ = self._report_filter_context(
            visual_name, include_highlights=include_highlights
        )
        rows = rows_by_table.get(bound_table_id, [])
        if self._visual_has_cell_errors(visual, rows_by_table):
            return []
        location_field = field_name("Location")
        size_field = field_name("Size")
        legend_field = field_name("Legend")
        points: list[dict[str, object]] = []
        for row in rows:
            latitude = _report_number(row.get(latitude_field))
            longitude = _report_number(row.get(longitude_field))
            if latitude is None or longitude is None or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                continue
            location_value = row.get(location_field) if location_field else None
            label = (
                _report_cell_text(location_value)
                if location_field
                else f"{float(latitude):.4g}, {float(longitude):.4g}"
            )
            size = _report_number(row.get(size_field)) if size_field else None
            legend_value = row.get(legend_field) if legend_field else None
            group = _report_cell_text(legend_value) if legend_field else ""
            points.append({
                "id": f"{label}|{latitude}|{longitude}|{group}",
                "label": label,
                "latitude": float(latitude),
                "longitude": float(longitude),
                "size": max(0.0, float(size)) if size is not None else 1.0,
                "group": group,
            })
        return points

    @Slot(str, bool, result="QVariantList")
    def visualShapeMapData(
        self, visual_name: str, include_highlights: bool = False
    ) -> list[dict[str, object]]:  # noqa: N802
        """Join report rows to a local GeoJSON/TopoJSON boundary source."""
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return []
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") not in {"filledMap", "shapeMap"}:
            return []
        boundary_path = str(visual.get("shape_map_file", ""))
        key_property = str(visual.get("shape_map_key", ""))
        if not boundary_path or not key_property:
            return []
        try:
            features = load_boundary_features(
                boundary_path,
                object_name=str(visual.get("shape_map_object", "")),
            )
        except ShapeMapError:
            return []

        if include_highlights:
            has_highlight = any(
                selected
                and (source := next((
                    item for item in (page.get("visuals", []) if page else [])
                    if isinstance(item, dict) and item.get("title") == source_title
                ), None)) is not None
                and self._visual_interaction_mode(source, visual) == "highlight"
                for source_title, selected in self._cross_filters.items()
            )
            if not has_highlight:
                return []

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        fields = visual.get("fields", {})
        location_binding = _visual_well_binding(fields.get("Location", []), bound_table_id)
        if location_binding is None:
            return []
        location_table_id, location_field = location_binding
        if location_table_id != bound_table_id:
            return []
        value_binding = _visual_well_binding(fields.get("Values", []), bound_table_id)
        value_field = value_binding[1] if value_binding else ""
        legend_binding = _visual_well_binding(fields.get("Legend", []), bound_table_id)
        legend_field = legend_binding[1] if legend_binding else ""

        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(
            visual_name, include_highlights=include_highlights
        )
        rows = rows_by_table.get(bound_table_id, [])
        if self._visual_has_cell_errors(visual, rows_by_table):
            return []

        measure_name = _visual_measure_name(value_field)
        aggregation = str(visual.get("field_aggregations", {}).get(value_field, "sum")).casefold()
        if aggregation not in _VISUAL_FIELD_AGGREGATIONS:
            aggregation = "sum"
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            location_value = row.get(location_field)
            join_key = _shape_join_key(location_value)
            if not join_key:
                continue
            bucket = grouped.setdefault(join_key, {
                "count": 0,
                "sum": Decimal(0),
                "number_count": 0,
                "value_count": 0,
                "source_values": {},
                "groups": {},
            })
            bucket["count"] += 1
            bucket["source_values"].setdefault(cell_key(location_value), location_value)
            legend_value = _report_cell_text(row.get(legend_field)) if legend_field else ""
            group = bucket["groups"].setdefault(legend_value, 0)
            bucket["groups"][legend_value] = group + 1
            if not value_field:
                continue
            if measure_name:
                continue
            raw_value = row.get(value_field)
            if aggregation == "count":
                if raw_value is not None and bool(str(raw_value).strip()):
                    bucket["value_count"] += 1
                continue
            number = _report_number(raw_value)
            if number is not None:
                bucket["sum"] += number
                bucket["number_count"] += 1

        feature_rows: list[dict[str, object]] = []
        for feature in features:
            properties = feature.get("properties", {})
            boundary_value = properties.get(key_property) if isinstance(properties, dict) else None
            boundary_label = _report_cell_text(boundary_value) if boundary_value is not None else ""
            join_key = _shape_join_key(boundary_value)
            bucket = grouped.get(join_key, {}) if join_key else {}
            source_values = bucket.get("source_values", {})
            filter_value = next(iter(source_values.values()), None)
            matched = bool(bucket)
            metric: Decimal | None = None
            if matched:
                if measure_name:
                    try:
                        metric = self._measure_value_for_visual_group(
                            measure_name,
                            measure_context,
                            filter_table_ids,
                            {location_field: set(source_values.values())},
                            bound_table_id,
                        )
                    except LargeTableError as exc:
                        self._set_status(str(exc))
                        metric = None
                    except (MeasureError, KeyError, TypeError, ValueError):
                        metric = None
                elif not value_field:
                    metric = Decimal(bucket.get("count", 0))
                elif aggregation == "count":
                    metric = Decimal(bucket.get("value_count", 0))
                elif bucket.get("number_count", 0):
                    metric = bucket["sum"]
                    if aggregation == "average":
                        metric /= bucket["number_count"]
            groups = bucket.get("groups", {})
            group = max(groups, key=lambda value: (groups[value], value.casefold())) if groups else ""
            try:
                metric_value = float(metric) if metric is not None else None
            except (OverflowError, ValueError):
                metric_value = None
            if metric_value is not None and not math.isfinite(metric_value):
                metric_value = None
            feature_rows.append({
                "id": str(feature.get("id", boundary_label)),
                "label": boundary_label or str(feature.get("id", "Region")),
                "filter_value": _report_cell_text(filter_value) if filter_value is not None else "",
                "value": metric_value,
                "group": group,
                "matched": matched,
                "polygons": feature.get("polygons", []),
            })
        return feature_rows

    @Slot(str, bool, result="QVariantList")
    def visualScatterData(
        self, visual_name: str, include_highlights: bool = False
    ) -> list[dict[str, object]]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return []
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "scatter":
            return []

        def field_name(well_name: str) -> str:
            bindings = visual.get("fields", {}).get(well_name, [])
            if not isinstance(bindings, list) or not bindings:
                return ""
            binding = bindings[0]
            if isinstance(binding, dict):
                return str(binding.get("column", ""))
            if isinstance(binding, (list, tuple)):
                return str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
            return str(binding)

        x_field = field_name("X-axis")
        y_field = field_name("Y-axis")
        legend_field = field_name("Legend")
        details_field = field_name("Details")
        if not x_field or not y_field:
            return []

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        rows_by_table, _, _ = self._report_filter_context(
            visual_name, include_highlights=include_highlights
        )
        rows = rows_by_table.get(bound_table_id, [])
        if self._visual_has_cell_errors(visual, rows_by_table):
            return []
        points: list[dict[str, object]] = []
        for row in rows:
            x_value = _report_number(row.get(x_field))
            y_value = _report_number(row.get(y_field))
            if x_value is None or y_value is None:
                continue
            legend_value = row.get(legend_field) if legend_field else None
            group = _report_cell_text(legend_value) if legend_field else "Series"
            category_value = row.get(details_field) if details_field else (
                legend_value if legend_field else row.get(x_field)
            )
            label = _report_cell_text(category_value)
            x_number, y_number = float(x_value), float(y_value)
            points.append({
                "id": f"{label}|{group}|{x_number}|{y_number}",
                "label": label,
                "group": group,
                "x": x_number,
                "y": y_number,
            })
        return points

    def _measure_reference_table_id(
        self, measure_name: str
    ) -> tuple[str | None, str | None]:
        definition = next((
            item for item in self._project.get("model", {}).get("measures", [])
            if str(item.get("name", "")).casefold() == measure_name.casefold()
        ), None)
        if definition is None:
            return None, f"Measure {measure_name!r} no longer exists."
        try:
            references = [
                token.value.split("\0", 1)
                for token in tokenize(str(definition.get("expression", "")))
                if token.kind == "reference"
            ]
        except MeasureError as exc:
            return None, str(exc)
        home_table_id = str(definition.get("home_table_id", ""))
        available_tables = self._measure_table_context()
        if not references:
            if home_table_id and any(
                str(table.get("id", "")) == home_table_id
                for table in available_tables
            ):
                return home_table_id, None
            return None, "A related-table Table visual needs a loaded measure home table."

        table_ids: set[str] = set()
        for reference in references:
            table_name, column = reference if len(reference) == 2 else ("", "")
            matches = (
                [table for table in available_tables
                 if str(table.get("name", "")).casefold() == table_name.casefold()]
                if table_name
                else [table for table in available_tables
                      if str(table.get("id", "")) == home_table_id]
            )
            if len(matches) != 1:
                label = table_name or home_table_id or "home table"
                return None, f"Measure table {label!r} is missing or ambiguous."
            context = matches[0]
            if not any(str(header).casefold() == column.casefold() for header in context["headers"]):
                return None, f"Measure column {table_name}[{column}] is not loaded."
            table_ids.add(str(context["id"]))
        if len(table_ids) != 1:
            return None, "A related-table Table visual supports one measure source table."
        return next(iter(table_ids)), None

    @staticmethod
    def _cross_table_relationship_error(
        dimension_id: str,
        fact_id: str,
        table_context: list[dict[str, Any]],
        relationships: list[dict[str, Any]],
    ) -> str | None:
        contexts = {str(table["id"]): table for table in table_context}
        dimension, fact = contexts.get(dimension_id), contexts.get(fact_id)
        if dimension is None or fact is None:
            return "Both related tables must be loaded and enabled for report visuals."

        supported = [
            relationship for relationship in relationships
            if str(relationship.get("from_table_id", "")) == dimension_id
            and str(relationship.get("to_table_id", "")) == fact_id
            and relationship.get("is_active", True)
            and relationship.get("cardinality") == "one_to_many"
            and relationship_filter_directions(relationship) == ("from_to",)
        ]
        if not supported:
            direct = [
                relationship for relationship in relationships
                if {
                    str(relationship.get("from_table_id", "")),
                    str(relationship.get("to_table_id", "")),
                } == {dimension_id, fact_id}
            ]
            if any(not relationship.get("is_active", True) for relationship in direct):
                return "The related-table Table visual needs a direct active relationship."
            return (
                "The related-table Table visual needs a direct, active, single-direction "
                "one-to-many relationship from its dimension to the measure table."
            )

        adjacency: dict[str, list[str]] = defaultdict(list)
        loaded_ids = set(contexts)
        for relationship in relationships:
            if not relationship.get("is_active", True):
                continue
            from_id = str(relationship.get("from_table_id", ""))
            to_id = str(relationship.get("to_table_id", ""))
            if from_id not in loaded_ids or to_id not in loaded_ids:
                continue
            for direction in relationship_filter_directions(relationship):
                if direction == "from_to":
                    adjacency[from_id].append(to_id)
                elif direction == "to_from":
                    adjacency[to_id].append(from_id)

        def count_paths(current: str, visited: frozenset[str]) -> int:
            if current == fact_id:
                return 1
            count = 0
            for neighbor in adjacency.get(current, set()):
                if neighbor not in visited:
                    count += count_paths(neighbor, visited | {neighbor})
                    if count > 1:
                        return 2
            return count

        if len(supported) != 1 or count_paths(dimension_id, frozenset({dimension_id})) != 1:
            return "Ambiguous active relationship paths connect the dimension and measure tables."

        relationship = supported[0]
        dimension_column = str(relationship.get("from_column", ""))
        fact_column = str(relationship.get("to_column", ""))
        if dimension_column not in dimension["headers"] or fact_column not in fact["headers"]:
            return "The active relationship refers to a column that is no longer loaded."
        dimension_type = str(dimension.get("column_types", {}).get(dimension_column, "text"))
        fact_type = str(fact.get("column_types", {}).get(fact_column, "text"))
        if not (
            dimension_type == fact_type
            or "any" in {dimension_type, fact_type}
            or {dimension_type, fact_type} <= {"whole_number", "decimal_number"}
        ):
            return "The active relationship has incompatible key column types."

        try:
            dimension_keys: set[tuple[str, Any]] = set()
            for row in dimension["rows"]:
                key = _relationship_value_key(row.get(dimension_column), dimension_type)
                if key[0] in {"null", "empty"}:
                    return "The dimension relationship key contains a blank value."
                if key in dimension_keys:
                    return "The dimension relationship key must contain unique values."
                dimension_keys.add(key)
            for row in fact["rows"]:
                key = _relationship_value_key(row.get(fact_column), fact_type)
                if key[0] in {"null", "empty"}:
                    return "The fact relationship key contains a blank value."
                if key not in dimension_keys:
                    return "Unmatched fact relationship keys prevent this visual from rendering."
        except RelationshipError as exc:
            return str(exc)
        return None

    def _cross_table_table_data(
        self,
        visual: dict[str, Any],
        field_bindings: list[Any],
        columns: list[str],
        rows_by_table: dict[str, list[dict[str, Any]]],
        table_context: list[dict[str, Any]],
        filter_table_ids: set[str],
    ) -> dict[str, object] | None:
        bound_table_id = str(
            visual.get("table_id") or self._active_model_table_id()
        )
        dimensions: list[tuple[str, str]] = []
        measures: list[str] = []
        for binding in field_bindings:
            column = _visual_field_column(binding)
            measure_name = _visual_measure_name(column)
            if measure_name is not None:
                measures.append(measure_name)
            else:
                table_id = (
                    str(binding.get("table_id", bound_table_id))
                    if isinstance(binding, dict)
                    else bound_table_id
                )
                dimensions.append((table_id, column))

        explicit_cross_binding = any(
            isinstance(binding, dict)
            and str(binding.get("table_id", bound_table_id)) != bound_table_id
            for binding in field_bindings
        )
        if len(measures) != 1:
            has_cross_measure = explicit_cross_binding
            for measure in measures:
                measure_table_id, measure_error = self._measure_reference_table_id(measure)
                if measure_error:
                    continue
                if any(table_id != measure_table_id for table_id, _column in dimensions):
                    has_cross_measure = True
            if has_cross_measure:
                return {
                    "columns": columns, "rows": [], "total_rows": 0,
                    "error": "A related-table Table visual supports one dimension field and one measure.",
                }
            return None

        measure_table_id, measure_error = self._measure_reference_table_id(measures[0])
        if measure_error:
            if explicit_cross_binding:
                return {
                    "columns": columns, "rows": [], "total_rows": 0,
                    "error": measure_error,
                }
            return None
        if measure_table_id is None or not dimensions or all(
            table_id == measure_table_id for table_id, _column in dimensions
        ):
            return None
        if len(dimensions) != 1:
            return {
                "columns": columns, "rows": [], "total_rows": 0,
                "error": "A related-table Table visual supports one dimension field and one measure.",
            }

        dimension_id, dimension_column = dimensions[0]
        relationship_error = self._cross_table_relationship_error(
            dimension_id,
            measure_table_id,
            table_context,
            self._project.get("model", {}).get("relationships", []),
        )
        if relationship_error:
            return {
                "columns": columns, "rows": [], "total_rows": 0,
                "error": relationship_error,
            }

        dimension_context = next((
            table for table in table_context
            if str(table.get("id", "")) == dimension_id
        ), None)
        if dimension_context is None or dimension_column not in dimension_context["headers"]:
            return {
                "columns": columns, "rows": [], "total_rows": 0,
                "error": f"Dimension field {dimension_column!r} is no longer available.",
            }
        source_rows = rows_by_table.get(dimension_id, [])
        if any(is_cell_error(row.get(dimension_column)) for row in source_rows):
            return {
                "columns": columns, "rows": [], "total_rows": 0,
                "error": "Power Query errors are present in this visual's data.",
            }

        page = self._active_page()
        has_highlight = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, visual) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        highlighted_categories: set[tuple[Any, ...]] = set()
        if has_highlight:
            highlight_rows, _, _ = self._report_filter_context(
                str(visual.get("title", "")), include_highlights=True
            )
            highlighted_categories = {
                cell_key(row.get(dimension_column))
                for row in highlight_rows.get(dimension_id, [])
            }

        grouped_rows: dict[tuple[Any, ...], dict[str, Any]] = {}
        group_values: dict[tuple[Any, ...], Any] = {}
        for row in source_rows:
            value = row.get(dimension_column)
            key = cell_key(value)
            grouped_rows.setdefault(key, row)
            group_values.setdefault(key, value)

        rows: list[dict[str, object]] = []
        for key in list(grouped_rows)[:50]:
            try:
                value = self._measure_value_for_visual_group(
                    measures[0],
                    table_context,
                    set(filter_table_ids),
                    {dimension_column: group_values[key]},
                    dimension_id,
                )
            except LargeTableError as exc:
                return {
                    "columns": columns, "rows": [], "total_rows": 0,
                    "error": str(exc),
                }
            except (MeasureError, KeyError, RelationshipError, TypeError, ValueError) as exc:
                detail = str(exc).strip() or "evaluation failed"
                return {
                    "columns": columns, "rows": [], "total_rows": 0,
                    "error": f"Measure {measures[0]!r} could not be evaluated: {detail}",
                }

            values: list[str] = []
            for binding in field_bindings:
                column = _visual_field_column(binding)
                if _visual_measure_name(column) is not None:
                    values.append("" if value is None else _format_report_number(value, self._measure_format(measures[0])))
                else:
                    values.append(_report_cell_text(grouped_rows[key].get(column)))
            rows.append({
                "values": values,
                "category": _report_cell_text(group_values[key]),
                "highlighted": cell_key(group_values[key]) in highlighted_categories,
            })
        return {"columns": columns, "rows": rows, "total_rows": len(grouped_rows)}

    @Slot(str, result="QVariantMap")
    def visualTableData(self, visual_name: str) -> dict[str, object]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return {"columns": [], "rows": [], "total_rows": 0}
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "table":
            return {"columns": [], "rows": [], "total_rows": 0}

        fields = visual.get("fields", {}).get("Fields", [])
        field_bindings: list[Any] = []
        for binding in fields:
            field = _visual_field_column(binding)
            if field and all(
                _visual_field_column(existing) != field
                or (
                    isinstance(existing, dict) and isinstance(binding, dict)
                    and str(existing.get("table_id", "")) != str(binding.get("table_id", ""))
                )
                for existing in field_bindings
            ):
                field_bindings.append(binding)
        bindings = [_visual_field_column(binding) for binding in field_bindings]
        if not bindings:
            return {"columns": [], "rows": [], "total_rows": 0}

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(visual_name)
        measure_names = {
            binding: _visual_measure_name(binding)
            for binding in bindings
        }
        columns = [measure_names[binding] or binding for binding in bindings]
        cross_table_data = self._cross_table_table_data(
            visual,
            field_bindings,
            columns,
            rows_by_table,
            measure_context,
            filter_table_ids,
        )
        if cross_table_data is not None:
            return cross_table_data
        source_rows = rows_by_table.get(bound_table_id, [])
        dimension_columns = [
            binding for binding in bindings if measure_names[binding] is None
        ]
        model_table = next((
            item for item in self._table_catalog
            if str(item.get("id", "")) == bound_table_id
        ), None)
        candidate = self._loaded_candidates.get(
            str(model_table.get("sourceId", ""))
        ) if model_table else None
        available_columns = set(candidate.headers) if candidate else set()
        missing_dimensions = [
            column for column in dimension_columns
            if column not in available_columns
        ]
        if missing_dimensions:
            names = ", ".join(repr(column) for column in missing_dimensions)
            return {
                "columns": columns,
                "rows": [],
                "total_rows": 0,
                "error": (
                    f"Table fields {names} are no longer available. "
                    "Remove or replace the field after refreshing the source."
                ),
            }
        category_column = dimension_columns[0] if dimension_columns else ""
        highlighted_categories: set[tuple[Any, ...]] = set()
        has_highlight = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, visual) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        if has_highlight and category_column:
            highlight_rows, _, _ = self._report_filter_context(
                visual_name, include_highlights=True
            )
            highlighted_categories = {
                cell_key(row.get(category_column))
                for row in highlight_rows.get(bound_table_id, [])
            }

        if not any(measure_names.values()):
            rows = [
                {
                    "values": [
                        _report_cell_text(row.get(column, ""))
                        for column in bindings
                    ],
                    "category": _report_cell_text(row.get(category_column, "")),
                    "highlighted": cell_key(row.get(category_column)) in highlighted_categories,
                }
                for row in source_rows[:50]
            ]
            return {"columns": columns, "rows": rows, "total_rows": len(source_rows)}

        grouped_rows: dict[tuple[tuple[Any, ...], ...], dict[str, Any]] = {}
        group_values: dict[tuple[tuple[Any, ...], ...], tuple[Any, ...]] = {}
        for row in source_rows:
            raw_values = tuple(row.get(column) for column in dimension_columns)
            key = tuple(cell_key(value) for value in raw_values)
            grouped_rows.setdefault(key, row)
            group_values.setdefault(key, raw_values)
        group_keys = list(grouped_rows)
        if not dimension_columns:
            group_keys = [()]  # A measure-only Table shows its total context.

        rows: list[dict[str, object]] = []
        for key in group_keys[:50]:
            group_filters = dict(zip(dimension_columns, group_values[key], strict=True))
            row_values: list[str] = []
            for binding in bindings:
                measure_name = measure_names[binding]
                if measure_name is None:
                    raw_value = grouped_rows[key].get(binding)
                    row_values.append(_report_cell_text(raw_value))
                    continue
                try:
                    value = self._measure_value_for_visual_group(
                        measure_name,
                        measure_context,
                        filter_table_ids,
                        group_filters,
                        bound_table_id,
                    )
                except LargeTableError as exc:
                    return {
                        "columns": columns,
                        "rows": [],
                        "total_rows": 0,
                        "error": str(exc),
                    }
                except (MeasureError, KeyError, TypeError, ValueError) as exc:
                    detail = str(exc).strip() or "evaluation failed"
                    return {
                        "columns": columns,
                        "rows": [],
                        "total_rows": 0,
                        "error": f"Measure {measure_name!r} could not be evaluated: {detail}",
                    }
                row_values.append(
                    "" if value is None else _format_report_number(value, self._measure_format(measure_name))
                )

            category = _report_cell_text(group_values[key][0]) if key else ""
            rows.append({
                "values": row_values,
                "category": category,
                "highlighted": (
                    cell_key(group_values[key][0]) in highlighted_categories
                    if key else False
                ),
            })
        return {"columns": columns, "rows": rows, "total_rows": len(group_keys)}

    @Slot(str, result="QVariantMap")
    def visualMatrixData(self, visual_name: str) -> dict[str, object]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return {"columns": [], "rows": [], "total_rows": 0}
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "matrix":
            return {"columns": [], "rows": [], "total_rows": 0}

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        fields = visual.get("fields", {})
        row_binding = _visual_well_binding(fields.get("Rows", []), bound_table_id)
        column_binding = _visual_well_binding(fields.get("Columns", []), bound_table_id)
        value_binding = _visual_well_binding(fields.get("Values", []), bound_table_id)
        row_field = row_binding[1] if row_binding else ""
        column_field = column_binding[1] if column_binding else ""
        value_field = value_binding[1] if value_binding else ""
        if not row_field or not column_field or not value_field:
            return {"columns": [], "rows": [], "total_rows": 0}

        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(visual_name)
        source_rows = rows_by_table.get(bound_table_id, [])
        measure_name = _visual_measure_name(value_field)
        aggregation = str(visual.get("field_aggregations", {}).get(value_field, "sum")).casefold()
        if aggregation not in _VISUAL_FIELD_AGGREGATIONS:
            aggregation = "sum"

        from collections import defaultdict
        from decimal import Decimal

        grouped: defaultdict[tuple[tuple[Any, ...], tuple[Any, ...]], Decimal | None] = defaultdict(Decimal)
        counts: defaultdict[tuple[tuple[Any, ...], tuple[Any, ...]], int] = defaultdict(int)
        error_cells: dict[tuple[tuple[Any, ...], tuple[Any, ...]], str] = {}
        row_values: dict[tuple[Any, ...], Any] = {}
        column_values: dict[tuple[Any, ...], Any] = {}
        row_displays: dict[tuple[Any, ...], str] = {}
        column_displays: dict[tuple[Any, ...], str] = {}
        raw_values_by_cell: dict[
            tuple[tuple[Any, ...], tuple[Any, ...]], tuple[set[Any], set[Any]]
        ] = {}
        for row in source_rows:
            row_value = row.get(row_field)
            column_value = row.get(column_field)
            row_key, column_key = cell_key(row_value), cell_key(column_value)
            key = (row_key, column_key)
            row_values.setdefault(row_key, row_value)
            column_values.setdefault(column_key, column_value)
            row_displays.setdefault(row_key, _report_cell_text(row_value))
            column_displays.setdefault(column_key, _report_cell_text(column_value))
            if measure_name:
                row_raw_values, column_raw_values = raw_values_by_cell.setdefault(
                    key, (set(), set())
                )
                row_raw_values.add(row_value)
                column_raw_values.add(column_value)
            else:
                raw_value = row.get(value_field)
                if is_cell_error(raw_value):
                    error_cells[key] = "Error"
                    continue
                if aggregation == "count":
                    if raw_value is None or raw_value == "":
                        continue
                    amount = Decimal(1)
                else:
                    amount = _report_number(raw_value)
                    if amount is None:
                        continue
                grouped[key] += amount
                counts[key] += 1
        if measure_name:
            for key, (row_raw_values, column_raw_values) in raw_values_by_cell.items():
                try:
                    grouped[key] = self._measure_value_for_visual_group(
                        measure_name,
                        measure_context,
                        filter_table_ids,
                        {
                            row_field: row_raw_values,
                            column_field: column_raw_values,
                        },
                        bound_table_id,
                    )
                    counts[key] = 1
                except LargeTableError as exc:
                    error_cells[key] = str(exc).strip() or "table is stored in the large-data store"
                except (MeasureError, KeyError, TypeError, ValueError):
                    error_cells[key] = "Error"

        if aggregation == "average" and not measure_name:
            grouped = defaultdict(
                Decimal,
                {
                    key: total / counts[key]
                    for key, total in grouped.items()
                    if counts[key]
                },
            )

        row_model_order = self._active_model_column_sort_order(
            row_binding[0] if row_binding else "", row_field, bound_table_id, row_values,
        )
        column_model_order = self._active_model_column_sort_order(
            column_binding[0] if column_binding else "", column_field,
            bound_table_id, column_values,
        )
        sorted_rows = self._ordered_category_keys(
            list(row_values), row_model_order,
            lambda key: (row_displays[key].casefold(), row_displays[key], repr(key)),
        )
        sorted_columns = self._ordered_category_keys(
            list(column_values), column_model_order,
            lambda key: (
                column_displays[key].casefold(), column_displays[key], repr(key),
            ),
        )
        columns = [row_field, *(column_displays[key] for key in sorted_columns)]
        highlighted_categories: set[tuple[Any, ...]] = set()
        has_highlight = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, visual) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        if has_highlight:
            highlight_rows, _, _ = self._report_filter_context(
                visual_name, include_highlights=True
            )
            highlighted_categories = {
                cell_key(row.get(row_field))
                for row in highlight_rows.get(bound_table_id, [])
            }

        matrix_rows = []
        for row_key in sorted_rows:
            values = [row_displays[row_key]]
            for column_key in sorted_columns:
                data_key = (row_key, column_key)
                if data_key in error_cells:
                    values.append(error_cells[data_key])
                elif data_key not in grouped:
                    values.append("")
                elif grouped[data_key] is None:
                    values.append("")
                elif not measure_name and aggregation == "count":
                    values.append(f"{int(grouped[data_key]):,}")
                else:
                    values.append(_format_report_number(grouped[data_key], self._measure_format(measure_name) if measure_name else None))
            matrix_rows.append({
                "values": values,
                "category": row_displays[row_key],
                "highlighted": row_key in highlighted_categories,
            })
        return {
            "columns": columns,
            "rows": matrix_rows,
            "total_rows": len(matrix_rows),
        }

    @Slot(str, result="QVariantMap")
    def visualCardData(self, visual_name: str) -> dict[str, object]:  # noqa: N802
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report visual data")
            return {"label": "", "value": "", "aggregation": "", "highlight_value": "", "has_highlights": False}
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None or visual.get("type") != "card":
            return {"label": "", "value": "", "aggregation": "", "highlight_value": "", "has_highlights": False}

        fields = visual.get("fields", {}).get("Fields", [])
        if not fields:
            return {
                "label": visual_name[:-4] if visual_name.endswith(" KPI") else "",
                "value": self._visual_kpis.get(visual_name, "Add a field"),
                "aggregation": "",
                "highlight_value": "",
                "has_highlights": False,
            }
        binding = fields[0]
        if isinstance(binding, dict):
            field_name = str(binding.get("column", ""))
        elif isinstance(binding, (list, tuple)):
            field_name = str(binding[1] if len(binding) > 1 else (binding[0] if binding else ""))
        else:
            field_name = str(binding)
        if not field_name:
            return {"label": "", "value": "—", "aggregation": "", "highlight_value": "", "has_highlights": False}

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        rows_by_table, measure_context, filter_table_ids = self._report_filter_context(visual_name)
        rows = rows_by_table.get(bound_table_id, [])
        measure_name = _visual_measure_name(field_name)
        if measure_name:
            try:
                value = self._measure_value_for_visual_group(
                    measure_name, measure_context, filter_table_ids, {}, bound_table_id
                )
                formatted = (
                    _format_report_number(value, self._measure_format(measure_name)) if value is not None else "—"
                )
            except LargeTableError as exc:
                formatted = str(exc).strip() or "table is stored in the large-data store"
            except (MeasureError, KeyError, TypeError, ValueError):
                formatted = "Error"
            has_highlights = any(
                selected
                and (source := next((
                    item for item in (page.get("visuals", []) if page else [])
                    if isinstance(item, dict) and item.get("title") == source_title
                ), None)) is not None
                and self._visual_interaction_mode(source, visual) == "highlight"
                for source_title, selected in self._cross_filters.items()
            )
            highlight_value = ""
            if has_highlights:
                _, highlight_context, highlight_filter_ids = self._report_filter_context(
                    visual_name, include_highlights=True
                )
                try:
                    highlight_measure_value = self._measure_value_for_visual_group(
                        measure_name, highlight_context,
                        highlight_filter_ids, {}, bound_table_id,
                    )
                    highlight_value = (
                        _format_report_number(highlight_measure_value, self._measure_format(measure_name))
                        if highlight_measure_value is not None else "—"
                    )
                except LargeTableError as exc:
                    highlight_value = str(exc).strip() or "table is stored in the large-data store"
                except (MeasureError, KeyError, TypeError, ValueError):
                    highlight_value = "Error"
            return {
                "label": f"Measure · {measure_name}",
                "value": formatted,
                "aggregation": "Measure",
                "highlight_value": highlight_value,
                "has_highlights": has_highlights,
            }
        aggregation = str(visual.get("field_aggregations", {}).get(field_name, "sum")).casefold()
        if aggregation not in _VISUAL_FIELD_AGGREGATIONS:
            aggregation = "sum"

        def aggregate(source_rows: list[dict[str, Any]]) -> str:
            values = [row.get(field_name) for row in source_rows]
            if any(is_cell_error(value) for value in values):
                return "Error"
            if aggregation == "count":
                count = sum(value is not None and value != "" for value in values)
                return f"{count:,}"
            numbers = [number for value in values if (number := _report_number(value)) is not None]
            if not numbers:
                return "—"
            total = sum(numbers, Decimal(0))
            if aggregation == "average":
                total /= len(numbers)
            return _format_report_number(total)

        has_highlights = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, visual) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        highlight_value = ""
        if has_highlights:
            highlighted_rows, _, _ = self._report_filter_context(
                visual_name, include_highlights=True
            )
            highlight_value = aggregate(highlighted_rows.get(bound_table_id, []))
        return {
            "label": field_name,
            "value": aggregate(rows),
            "aggregation": aggregation.capitalize(),
            "highlight_value": highlight_value,
            "has_highlights": has_highlights,
        }

    @Property(str, notify=stateChanged)
    def monthlyChartMessage(self) -> str:  # noqa: N802
        return self._monthly_chart_message

    @Property(str, notify=stateChanged)
    def regionChartMessage(self) -> str:  # noqa: N802
        return self._region_chart_message

    @Property(str, notify=stateChanged)
    def monthlyChartType(self) -> str:  # noqa: N802
        return str(self._project["report"]["chart_types"]["monthly"])

    @Property(str, notify=stateChanged)
    def regionChartType(self) -> str:  # noqa: N802
        return str(self._project["report"]["chart_types"]["region"])

    @Property(str, notify=stateChanged)
    def selectedVisual(self) -> str:  # noqa: N802
        return self._selected_visual

    @Property("QVariantList", notify=stateChanged)
    def selectedVisualIds(self) -> list[str]:  # noqa: N802
        return list(self._selected_visual_ids)

    @Property(bool, notify=stateChanged)
    def creatingVisual(self) -> bool:  # noqa: N802
        return self._creating_visual

    @Property(str, notify=stateChanged)
    def selectedChartType(self) -> str:  # noqa: N802
        key = self._chart_key(self._selected_visual)
        if key:
            return str(self._project["report"]["chart_types"].get(key, ""))
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        return str(visual.get("type", "")) if visual else ""

    @Property("QVariantList", notify=stateChanged)
    def regions(self) -> list[str]:
        if self._store_tables_loaded():
            if self._store_s1():
                return self._store_regions()
            self._notice_silent_refusal("Region filter")
            return ["All regions"]
        column = self._region_column
        values = sorted({str(row.get(column, "")) for row in self._rows if column and row.get(column)})
        return ["All regions", *values]

    @Property(str, notify=stateChanged)
    def currentRegion(self) -> str:  # noqa: N802
        return self._current_region or "All regions"

    @Property(bool, notify=stateChanged)
    def filterActive(self) -> bool:  # noqa: N802


        page = self._active_page()
        return (
            self._current_region is not None
            or bool(self._cross_filters)
            or bool(self._project.get("report", {}).get("filters"))
            or bool(page and (page.get("filters") or page.get("visual_filters")))
        )

    @Property(str, notify=stateChanged)
    def filterContextError(self) -> str:  # noqa: N802
        return self._filter_context_error

    @Property("QVariantList", notify=stateChanged)
    def pageFilterFields(self) -> list[dict[str, str]]:  # noqa: N802
        fields: list[dict[str, str]] = []
        for table in self._table_catalog:
            if not (table.get("loaded") and table.get("loadEnabled")):
                continue
            table_id = str(table.get("id", ""))
            for column in table.get("headers", []):
                column_name = str(column)
                fields.append({
                    "tableId": table_id,
                    "column": column_name,
                    "columnType": str(table.get("columnTypes", {}).get(column_name, "text")),
                    "label": f"{table.get('displayName', table.get('name', table_id))} · {column_name}",
                })
        return fields

    @Property("QVariantList", notify=stateChanged)
    def activeReportFilters(self) -> list[dict[str, str]]:  # noqa: N802
        report = self._project.get("report", {})
        tables = {str(table.get("id", "")): table for table in self._table_catalog}
        result = []
        for index, report_filter in enumerate(report.get("filters", [])):
            table_id = str(report_filter["table_id"])
            column = str(report_filter["column"])
            display_value = _report_filter_summary(
                report_filter["clauses"], report_filter["logic"]
            )
            table = tables.get(table_id, {})
            result.append({
                "index": str(index),
                "tableId": table_id,
                "tableName": str(table.get("displayName") or table.get("name") or table_id),
                "column": column,
                "displayValue": display_value,
            })
        return result

    @Property("QVariantList", notify=stateChanged)
    def activePageFilters(self) -> list[dict[str, str]]:  # noqa: N802


        page = self._active_page()
        if page is None:
            return []
        tables = {str(table.get("id", "")): table for table in self._table_catalog}
        result = []
        for index, page_filter in enumerate(page.get("filters", [])):
            table_id = str(page_filter["table_id"])
            column = str(page_filter["column"])
            display_value = _report_filter_summary(
                page_filter["clauses"], page_filter["logic"]
            )
            table = tables.get(table_id, {})
            result.append({
                "index": str(index),
                "tableId": table_id,
                "tableName": str(table.get("displayName") or table.get("name") or table_id),
                "column": column,
                "displayValue": display_value,
            })
        return result

    @Property("QVariantList", notify=stateChanged)
    def activeVisualFilters(self) -> list[dict[str, str]]:  # noqa: N802


        page = self._active_page()
        if page is None or not self._selected_visual:
            return []
        tables = {str(table.get("id", "")): table for table in self._table_catalog}
        result = []
        for index, visual_filter in enumerate(page.get("visual_filters", [])):
            if visual_filter["visual_name"] != self._selected_visual:
                continue
            table_id = str(visual_filter["table_id"])
            column = str(visual_filter["column"])
            display_value = _report_filter_summary(
                visual_filter["clauses"], visual_filter["logic"]
            )
            table = tables.get(table_id, {})
            result.append({
                "index": str(index),
                "visualName": self._selected_visual,
                "tableId": table_id,
                "tableName": str(table.get("displayName") or table.get("name") or table_id),
                "column": column,
                "displayValue": display_value,
            })
        return result

    @Property("QVariantList", notify=stateChanged)
    def modelTables(self) -> list[str]:  # noqa: N802
        return list(self._model_tables)

    @Property("QVariantList", notify=stateChanged)
    def tableCatalog(self) -> list[dict[str, Any]]:  # noqa: N802
        return [dict(table) for table in self._table_catalog]

    @Slot(str, str, result="QVariantList")
    def pageFilterValues(self, table_id: str, column: str) -> list[dict[str, str]]:  # noqa: N802
        if self._store_tables_loaded():
            if self._store_s1():
                return self._store_filter_values(table_id, column, "", 1000)
            self._notice_silent_refusal("Page filter values")
            return []
        table = next(
            (item for item in self._table_catalog
             if item.get("id") == table_id and item.get("loaded") and item.get("loadEnabled")),
            None,
        )
        source_id = str(table.get("sourceId", "")) if table else ""
        candidate = self._loaded_candidates.get(source_id)
        if candidate is None or column not in candidate.headers:
            return []
        distinct: dict[str, str] = {}
        for row in candidate.rows:
            raw_value = row.get(column)
            if is_cell_error(raw_value):
                continue
            value = _encode_report_filter_value(raw_value)
            distinct[value] = _report_filter_token_label(value)
        distinct = _disambiguate_report_filter_labels(distinct)
        ordered = sorted(
            distinct.items(),
            key=lambda item: (item[1].casefold(), item[1], item[0]),
        )[:1000]
        return [{"label": label, "value": value} for value, label in ordered]

    @Slot(str, str, str, result="QVariantList")
    def searchPageFilterValues(  # noqa: N802
        self, table_id: str, column: str, search: str
    ) -> list[dict[str, str]]:
        if self._store_tables_loaded():
            if self._store_s1():
                return self._store_filter_values(table_id, column, search, 200)
            self._notice_silent_refusal("Page filter values")
            return []
        table = next(
            (item for item in self._table_catalog
             if item.get("id") == table_id and item.get("loaded") and item.get("loadEnabled")),
            None,
        )
        source_id = str(table.get("sourceId", "")) if table else ""
        candidate = self._loaded_candidates.get(source_id)
        if candidate is None or column not in candidate.headers:
            return []
        query = (search or "").strip().casefold()
        distinct: dict[str, str] = {}
        for row in candidate.rows:
            raw_value = row.get(column)
            if is_cell_error(raw_value):
                continue
            value = _encode_report_filter_value(raw_value)
            distinct[value] = _report_filter_token_label(value)
        distinct = _disambiguate_report_filter_labels(distinct)
        ordered = sorted(
            (
                (value, label) for value, label in distinct.items()
                if not query or query in label.casefold()
            ),
            key=lambda item: (item[1].casefold(), item[1], item[0]),
        )[:200]
        return [{"label": label, "value": value} for value, label in ordered]

    @Slot(str, result="QVariantList")
    def pageFilterOperators(self, column_type: str) -> list[dict[str, str]]:  # noqa: N802
        return [
            {"value": operator, "label": _REPORT_FILTER_OPERATOR_LABELS[operator]}
            for operator in _report_filter_operators(column_type)
        ]

    @Slot(str, str, str, str, result="QVariantList")
    def visualFilterOperators(
        self, table_id: str, column: str, column_type: str, visual_name: str
    ) -> list[dict[str, str]]:  # noqa: N802
        operators = self.pageFilterOperators(column_type)
        active_table_id = self._active_model_table_id()
        region_column = _report_field(self._headers, "region") if self.sourceLoaded else None
        if (
            visual_name == "Region revenue"
            and table_id == active_table_id
            and column == region_column
        ):
            operators.append({"value": _REPORT_FILTER_TOP_N, "label": "Top N"})
        return operators

    @Property("QVariantList", notify=stateChanged)
    def topNOrderByFields(self) -> list[dict[str, str]]:  # noqa: N802
        table_id = self._active_model_table_id()
        table = next((item for item in self._table_catalog if item.get("id") == table_id), None)
        candidate = self._loaded_candidates.get(str(table.get("sourceId", ""))) if table else None
        if candidate is None:
            return []
        type_map = table.get("columnTypes", {})
        semantic_numeric = {
            _report_field(candidate.headers, role)
            for role in ("revenue", "cost", "margin", "units")
        }
        return [
            {
                "column": str(column),
                "label": str(column),
            }
            for column in candidate.headers
            if column != _report_field(candidate.headers, "region")
            and (
                str(type_map.get(column, "text")) in _REPORT_FILTER_NUMERIC_TYPES
                or column in semantic_numeric
            )
        ]

    def _set_active_store_column_type(self, column: str, type_name: str) -> bool:
        """Change-type on the open large-data table (M1): the same store convert as the grid menu, so text and the
        five new types run it; time and any get their named refusal from the plan; other names are not supported."""
        if type_name not in SUPPORTED_MODEL_COLUMN_TYPES:
            self._set_status("That column type is not supported.")
            return False
        return self.convertActiveStoreColumnType(column, type_name)

    @Slot(str, str, result=bool)
    def setColumnType(self, column: str, type_name: str) -> bool:  # noqa: N802
        """Validate, normalize, and persist a type change for one active column."""
        if self._store_tables_loaded():
            if self._active_store_candidate is None:
                self._set_status(self._large_data_refusal("Power Query transformations"))
                return False
            return self._set_active_store_column_type(column, type_name)
        if not self.sourceLoaded or self._active_source_id is None:
            self._set_status("Load a table before changing a column type.")
            return False
        if column not in self._headers:
            self._set_status("Choose a column from the active table.")
            return False
        if type_name not in SUPPORTED_COLUMN_TYPES:
            self._set_status("That column type is not supported.")
            return False
        if self._active_column_type_map().get(column, "text") == type_name:
            self._set_status(f"{column} is already set to {type_name.replace('_', ' ')}")
            return True
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == self._active_source_id),
            None,
        )
        if source is None:
            self._set_status("The active table has no data source record.")
            return False
        try:
            raw_candidate = self._raw_candidate_for_edit(source)
            existing_steps = list(source.get("transform_steps", []))
            new_type_step = {"op": "convert_type", "column": column, "type": type_name}
            if (
                existing_steps
                and existing_steps[-1].get("op") == "convert_type"
                and existing_steps[-1].get("column") == column
            ):
                existing_steps[-1] = new_type_step
            else:
                existing_steps.append(new_type_step)
            steps = validate_steps(existing_steps)
            transformed = apply_transformations(
                raw_candidate, steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=self._source_initial_column_types(
                    source, self._project, raw_candidate
                ),
            )
        except (OSError, ProjectFileError, TypeError, ValueError) as exc:
            self._set_status(f"Could not set {column} to {type_name.replace('_', ' ')}: {exc}")
            return False
        return self._commit_transform_steps(
            self._active_source_id,
            steps,
            transformed,
            previewed_source=raw_candidate,
        )

    @Slot(str, result="QVariantMap")
    def profileColumn(self, column: str) -> dict[str, Any]:  # noqa: N802
        """Summarize quality and value distribution for one active table column."""
        if not self.sourceLoaded or column not in self._headers:
            return {}

        if self._active_store_candidate is not None:
            candidate = self._active_store_candidate
            session = getattr(candidate, "session", None)
            if session is None:
                session = self._project_store
            if session is None:
                return {}
            if getattr(session, "busy", False):
                # P1: while a store job runs (a Change type Apply refreshes this profile), the job owns the status line
                if getattr(self, "_large_import_job", None) is None:
                    self._set_status("The large-data store is busy. Try again in a moment.")
                return {}

            from analytics_studio.store.duck_store import _quote_identifier
            from analytics_studio.store.base import StoreBusyError
            app_type = self._active_column_type_map().get(column, "text")
            table_name = candidate.store_table
            col_idx = self._headers.index(column) if column in self._headers else -1
            phys_types = getattr(candidate, "physical_types", None) or []
            stored_type = phys_types[col_idx] if 0 <= col_idx < len(phys_types) else "text"
            source_arrow_types = getattr(candidate, "source_arrow_types", None) or []
            arrow_type = source_arrow_types[col_idx] if 0 <= col_idx < len(source_arrow_types) else None

            q_col = _quote_identifier(column)
            q_tbl = _quote_identifier(table_name)

            def _query_profile(store: Any) -> dict[str, Any]:
                # Store tables never report conversion errors (errorCount is always 0).
                # The importer decides the column types: a column whose values did not
                # fit its type was already imported as text, so a stored column has no
                # conversion errors. DuckDB's TRY_CAST rules differ from the importer's
                # (a YYYYMMDD date column of 60 valid rows was reported as 60 errors).
                if stored_type == "text":
                    empty_sql = f"COUNT(*) FILTER (WHERE {q_col} = '')"
                    valid_cond = f"{q_col} IS NOT NULL AND {q_col} != ''"
                else:
                    empty_sql = "0"
                    valid_cond = f"{q_col} IS NOT NULL"

                counts_sql = (
                    f"SELECT COUNT(*), COUNT(*) FILTER (WHERE {q_col} IS NULL), "
                    f"{empty_sql} FROM {q_tbl}"
                )
                counts_row = store.execute(counts_sql)[0]
                row_c = int(counts_row[0] or 0)
                null_c = int(counts_row[1] or 0)
                empty_c = int(counts_row[2] or 0)
                err_c = 0
                valid_c = row_c - null_c - empty_c

                # Collision-proof SQL: subquery with __pv_cnt alias
                dist_sql = (
                    f"SELECT COUNT(*), COUNT(CASE WHEN __pv_cnt = 1 THEN 1 END) FROM ("
                    f"SELECT COUNT(*) AS __pv_cnt FROM {q_tbl} "
                    f"WHERE {valid_cond} GROUP BY {q_col})"
                )
                dist_row = store.execute(dist_sql)[0]
                distinct_c = int(dist_row[0] or 0)
                unique_c = int(dist_row[1] or 0)

                # exact tie rule: fetches every group whose count >= the 5th-highest count; on a unique
                # 990,000-row column about 0.7 s and ~100 MB; Stage B caps imports at 1,000,000 rows;
                # revisit when the cap is raised
                # Fetch 5th-highest count c5
                c5_sql = (
                    f"SELECT __pv_c FROM (SELECT COUNT(*) AS __pv_c FROM {q_tbl} "
                    f"WHERE {valid_cond} GROUP BY {q_col}) ORDER BY 1 DESC LIMIT 1 OFFSET 4"
                )
                c5_res = store.execute(c5_sql)
                if c5_res:
                    c5_val = int(c5_res[0][0])
                    candidate_sql = (
                        f"SELECT {q_col}, COUNT(*) FROM {q_tbl} WHERE {valid_cond} "
                        f"GROUP BY 1 HAVING COUNT(*) >= {c5_val}"
                    )
                else:
                    candidate_sql = (
                        f"SELECT {q_col}, COUNT(*) FROM {q_tbl} WHERE {valid_cond} "
                        f"GROUP BY 1"
                    )

                top_rows = store.execute(candidate_sql)
                raw_entries = []
                for raw_val, cnt in top_rows:
                    formatted_val, ptype = _format_store_cell(
                        raw_val, app_type, target="profile", source_arrow_type=arrow_type
                    )
                    raw_entries.append({
                        "value": formatted_val,
                        "count": int(cnt),
                        "type": ptype,
                    })

                # Sort in Python matching ordinary branch:
                sorted_entries = sorted(
                    raw_entries,
                    key=lambda item: (-item["count"], item["value"].casefold(), item["value"], item["type"]),
                )[:5]

                top_list = []
                for item in sorted_entries:
                    entry: dict[str, Any] = {"value": item["value"], "count": item["count"]}
                    if item["type"] != "text":
                        entry["type"] = item["type"]
                    top_list.append(entry)

                return {
                    "column": column,
                    "type": app_type,
                    "rowCount": row_c,
                    "validCount": valid_c,
                    "errorCount": err_c,
                    "emptyCount": empty_c,
                    "nullCount": null_c,
                    "validPercent": round(valid_c * 100 / row_c) if row_c else 0,
                    "errorPercent": round(err_c * 100 / row_c) if row_c else 0,
                    "emptyPercent": round(empty_c * 100 / row_c) if row_c else 0,
                    "nullPercent": round(null_c * 100 / row_c) if row_c else 0,
                    "distinctCount": distinct_c,
                    "uniqueCount": unique_c,
                    "topValues": top_list,
                }

            try:
                return session.call(_query_profile)
            except StoreBusyError:
                self._set_status("The large-data store is busy. Try again in a moment.")
                return {}
            except Exception as exc:
                logger.exception("Could not profile column %s", column)
                self._set_status(f"Could not profile column: {exc}")
                return {}

        values = [row.get(column, "") for row in self._rows]
        null_count = sum(value is None for value in values)
        empty_count = sum(value == "" for value in values if not is_cell_error(value))
        valid_values = [
            value for value in values
            if value is not None and value != "" and not is_cell_error(value)
        ]
        frequencies: dict[tuple[Any, ...], dict[str, Any]] = {}
        for value in valid_values:
            key = cell_key(value)
            entry = frequencies.setdefault(key, {
                "value": cell_to_text(value),
                "type": _profile_cell_type(value),
                "count": 0,
            })
            entry["count"] += 1
        type_name = self._active_column_type_map().get(column, "text")
        errors = count_conversion_errors(values, type_name) if type_name != "text" else sum(
            is_cell_error(value) for value in values
        )
        valid_count = len(values) - null_count - empty_count - errors
        row_count = len(values)
        top_values = sorted(
            frequencies.values(),
            key=lambda item: (-item["count"], item["value"].casefold(), item["value"], item["type"]),
        )[:5]
        return {
            "column": column,
            "type": type_name,
            "rowCount": row_count,
            "validCount": valid_count,
            "errorCount": errors,
            "emptyCount": empty_count,
            "nullCount": null_count,
            "validPercent": round(valid_count * 100 / row_count) if row_count else 0,
            "errorPercent": round(errors * 100 / row_count) if row_count else 0,
            "emptyPercent": round(empty_count * 100 / row_count) if row_count else 0,
            "nullPercent": round(null_count * 100 / row_count) if row_count else 0,
            "distinctCount": len(frequencies),
            "uniqueCount": sum(1 for item in frequencies.values() if item["count"] == 1),
            "topValues": [
                {key: value for key, value in item.items() if key != "type"}
                if item["type"] == "text" else item
                for item in top_values
            ],
        }

    @Property(str, notify=stateChanged)
    def activeTableId(self) -> str:  # noqa: N802
        return self._active_source_id or ""

    @Property(int, notify=stateChanged)
    def activeTableIndex(self) -> int:  # noqa: N802
        return next(
            (index for index, table in enumerate(self._table_catalog)
             if table.get("sourceId") == self._active_source_id),
            -1,
        )

    @Property("QVariantList", notify=stateChanged)
    def modelRelationships(self) -> list[str]:  # noqa: N802
        return list(self._model_relationships)

    @Property("QVariantList", notify=stateChanged)
    def modelRelationshipCatalog(self) -> list[dict[str, Any]]:  # noqa: N802
        relationships = self._project.get("model", {}).get("relationships", [])
        return [dict(relationship) for relationship in relationships if isinstance(relationship, dict)]

    @Property(bool, notify=stateChanged)
    def canManageRelationships(self) -> bool:  # noqa: N802
        has_two_loaded_tables = sum(
            1 for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled") and table.get("headers")
        ) >= 2
        return has_two_loaded_tables or bool(
            self._project.get("model", {}).get("relationships", [])
        )

    @Property("QVariantList", notify=stateChanged)
    def modelMeasures(self) -> list[dict[str, Any]]:  # noqa: N802
        measures = self._project.get("model", {}).get("measures", [])
        result = []
        for measure in measures:
            name = str(measure["name"])
            result.append({
                "name": name,
                "expression": str(measure["expression"]),
                "value": self._measure_values.get(name, "—"),
                "error": self._measure_errors.get(name, ""),
                "description": str(measure.get("description", "")),
                "display_folder": str(measure.get("display_folder", "")),
                "is_hidden": bool(measure.get("is_hidden", False)),
            })
        return result

    @Slot(str, result="QVariantList")
    def selectedCrossFiltersForVisual(self, visual_title: str) -> list[str]:
        return self._cross_filters.get(visual_title, [])

    @Slot(str, result="QVariantList")
    def visualHighlightSeries(self, visual_name: str) -> list[dict[str, str | float]]:  # noqa: N802
        page = self._active_page()
        target = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if target is None:
            return []
        has_highlight = any(
            selected
            and (source := next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_title
            ), None)) is not None
            and self._visual_interaction_mode(source, target) == "highlight"
            for source_title, selected in self._cross_filters.items()
        )
        return self._generate_dynamic_visual_series(visual_name, include_highlights=True) if has_highlight else []

    @Property(bool, notify=stateChanged)
    def formatPainterActive(self) -> bool:  # noqa: N802
        return self._format_painter_active

    @Property(str, notify=statusChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    # Command entry point shared by the ribbon, menu and keyboard shortcuts.
    @Slot(str)
    def executeCommand(self, command_id: str) -> None:  # noqa: N802
        commands = {
            "newProject": self.new_project_dialog,
            "openProject": self.open_project_dialog,
            "saveProject": self.save_current_project,
            "saveProjectAs": self.save_project_as,
            "importCsv": self.import_csv_dialog,
            "importExcel": self.import_excel_dialog,
            "importData": self.import_data_dialog,
            "enterData": self.enter_data_dialog,
            "pasteData": lambda: self.enter_data_dialog(use_clipboard=True),
            "sampleData": self.load_sample_data,
            "transformData": self.transform_data_dialog,
            "powerQueryM": self.power_query_m_editor_dialog,
            "appendQueries": self.append_queries_dialog,
            "mergeQueries": self.merge_queries_dialog,
            "newCalculatedTable": self.calculated_table_dialog,
            "newCalendarTable": self.calendar_table_dialog,
            "markDateTable": self.mark_date_table_dialog,
            "newMeasure": lambda: self._formula_bar.beginNewMeasure(),
            "newCalculatedColumn": lambda: self._formula_bar.beginNewColumn(),
            "quickMeasure": self.quick_measure_dialog,
            "manageRelationships": self.manage_relationships,
            "exportData": self.export_data_dialog,
            "refreshSource": self.refresh_source,
            "refreshAllSources": self.refresh_all_sources,
            "clearFilters": self.clear_filters,
            "addPage": self.add_page,
            "addMonthlyChart": lambda: self.add_chart("Monthly revenue"),
            "addRegionChart": lambda: self.add_chart("Region revenue"),
            "about": self.show_about,
            "shortcuts": self.show_shortcuts,
            "projectFormat": self.show_project_format,
            "quit": self.quit_application,
        }
        action = commands.get(command_id)
        if action is None:
            self._set_status(f"Unsupported command: {command_id}")
            return
        action()

    def _save_validated_relationships(
        self,
        relationships: list[dict[str, Any]],
        *,
        success_message: str | None = None,
    ) -> bool:
        """Validate project with candidate relationships, apply, and refresh."""
        if relationships == self._project.get("model", {}).get("relationships", []):
            self._set_status("No relationship changes to save.")
            return True
        next_project = deepcopy(self._project)
        next_project.setdefault("model", {})["relationships"] = relationships
        try:
            next_project = validate_project(next_project)
        except ProjectFileError as exc:
            QMessageBox.warning(None, "Could not save relationships", str(exc))
            return False
        self._project = next_project
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        msg = success_message or f"Saved {len(relationships):,} model relationship(s)"
        self._set_status(msg)
        self.stateChanged.emit()
        return True

    def _run_relationship_dialog(self, **dialog_kwargs: Any) -> bool:
        """Helper to build, run and save RelationshipDialog."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Model relationships"))
            return False
        eligible_tables = [
            table for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled") and table.get("headers")
        ]
        existing_relationships = self._project.get("model", {}).get("relationships", [])
        if len(eligible_tables) < 2 and not existing_relationships:
            self._set_status("Load at least two tables before managing relationships.")
            return False
        detection_tables = []
        model_tables_by_id = {
            str(item.get("id") or item.get("source_id") or ""): item
            for item in self._project.get("model", {}).get("tables", [])
        }
        for table in eligible_tables:
            source_id = str(table.get("sourceId", ""))
            candidate = self._loaded_candidates.get(source_id)
            if candidate is None:
                continue
            model_table = model_tables_by_id.get(str(table.get("id", "")), {})
            detection_tables.append({
                "id": str(table.get("id", "")),
                "name": str(table.get("name", "")),
                "headers": list(candidate.headers),
                "rows": candidate.rows,
                "column_types": dict(table.get("columnTypes", {})),
                "calculated_columns": [
                    str(item["name"])
                    for item in model_table.get("calculated_columns", [])
                    if isinstance(item, dict) and isinstance(item.get("name"), str)
                ],
                "group_by_columns": dict(model_table.get("group_by_columns", {})),
                "key_column": model_table.get("key_column"),
            })
        dialog = RelationshipDialog(
            self._table_catalog,
            existing_relationships,
            lambda candidate: self._validate_relationship_candidate(
                candidate, allow_unavailable=existing_relationships
            ),
            detect_candidates=lambda current, target_tables=None: detect_relationship_candidates(
                detection_tables, current, target_tables
            ),
            **dialog_kwargs,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        return self._save_validated_relationships(dialog.relationships)

    @Slot(result=bool)
    def manage_relationships(self) -> bool:
        """Create, edit, or remove validated relationships between loaded tables."""
        return self._run_relationship_dialog()

    @Slot(str, str, str, str, result=bool)
    def createRelationshipFromDrag(
        self,
        from_table_id: str,
        from_column: str,
        to_table_id: str,
        to_column: str,
    ) -> bool:
        """Open the relationship dialog prefilled from a drag-and-drop interaction."""
        if not from_table_id or not to_table_id or from_table_id == to_table_id:
            self._set_status("Cannot relate a table to itself.")
            return False
        initial_new = {
            "from_table_id": str(from_table_id),
            "from_column": str(from_column),
            "to_table_id": str(to_table_id),
            "to_column": str(to_column),
        }
        return self._run_relationship_dialog(initial_new=initial_new)

    @Slot(str, result=bool)
    def editRelationship(self, relationship_id: str) -> bool:
        """Open the relationship dialog focusing the given relationship."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Model relationships"))
            return False
        existing_relationships = self._project.get("model", {}).get("relationships", [])
        if not any(str(r.get("id")) == str(relationship_id) for r in existing_relationships):
            self._set_status("Relationship not found.")
            return False
        return self._run_relationship_dialog(initial_edit_id=str(relationship_id))

    @Slot(str, result=bool)
    def deleteRelationship(self, relationship_id: str) -> bool:
        """Prompt confirmation and remove the given relationship."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Model relationships"))
            return False
        existing_relationships = self._project.get("model", {}).get("relationships", [])
        rel = next(
            (r for r in existing_relationships if str(r.get("id")) == str(relationship_id)),
            None,
        )
        if rel is None:
            self._set_status("Relationship not found.")
            return False
        from_name = rel.get("from") or f"{rel.get('from_table_id')}[{rel.get('from_column')}]"
        to_name = rel.get("to") or f"{rel.get('to_table_id')}[{rel.get('to_column')}]"
        label = f"{from_name} → {to_name}"
        answer = QMessageBox.question(
            None,
            "Delete relationship",
            f"Are you sure you want to delete this relationship?\n\n{label}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        remaining = [
            r for r in existing_relationships
            if str(r.get("id")) != str(relationship_id)
        ]
        return self._save_validated_relationships(
            remaining,
            success_message="Deleted model relationship",
        )

    def _validate_relationship_candidate(
        self,
        relationships: list[dict[str, Any]],
        *,
        allow_unavailable: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        if self._store_tables_loaded():
            raise RelationshipError(self._large_data_refusal("Model relationships"))
        model_tables = self._project.get("model", {}).get("tables", [])
        normalized = normalize_relationships(relationships, model_tables)
        unchanged_by_id = {
            str(relationship.get("id")): relationship
            for relationship in (allow_unavailable or [])
            if isinstance(relationship, dict) and relationship.get("id") is not None
        }
        table_catalog = {
            str(table.get("id")): table
            for table in self._table_catalog
            if table.get("id") is not None
        }
        for relationship in normalized:
            if relationship.get("relationship_version") != RELATIONSHIP_VERSION:
                continue
            from_id = str(relationship["from_table_id"])
            to_id = str(relationship["to_table_id"])
            from_table = table_catalog.get(from_id)
            to_table = table_catalog.get(to_id)
            if (
                relationship == unchanged_by_id.get(str(relationship.get("id")))
                and (
                    from_table is None
                    or to_table is None
                    or not from_table.get("loaded")
                    or not to_table.get("loaded")
                )
            ):
                # Preserve existing definitions when a linked source is missing or
                # excluded from model load; users can still edit or delete them.
                continue
            if from_table is None or to_table is None:
                raise RelationshipError("Both relationship tables must still exist in the model.")
            if not all(
                table.get("loaded") and table.get("loadEnabled")
                for table in (from_table, to_table)
            ):
                raise RelationshipError("Both relationship tables must be loaded and enabled for model use.")
            from_column = str(relationship["from_column"])
            to_column = str(relationship["to_column"])
            from_source_id = str(from_table.get("sourceId", ""))
            to_source_id = str(to_table.get("sourceId", ""))
            from_candidate = self._loaded_candidates.get(from_source_id)
            to_candidate = self._loaded_candidates.get(to_source_id)
            if from_candidate is None or to_candidate is None:
                raise RelationshipError("Both relationship sources must be available and loaded.")
            if from_column not in from_candidate.headers or to_column not in to_candidate.headers:
                raise RelationshipError("A relationship column is missing from its loaded table.")
            from_type = str(from_table.get("columnTypes", {}).get(from_column, "text"))
            to_type = str(to_table.get("columnTypes", {}).get(to_column, "text"))
            compatible_types = (
                from_type == to_type
                or "any" in {from_type, to_type}
                or {from_type, to_type} <= {"whole_number", "decimal_number"}
            )
            if not compatible_types:
                raise RelationshipError(
                    f"Relationship column types must match; {from_type.replace('_', ' ')} "
                    f"cannot be related to {to_type.replace('_', ' ')}."
                )

            if relationship["cardinality"] in {"one_to_one", "one_to_many"}:
                _require_unique_relationship_values(
                    from_candidate.rows,
                    from_column,
                    str(from_table.get("name", "From table")),
                    from_type,
                )
            if relationship["cardinality"] in {"one_to_one", "many_to_one"}:
                _require_unique_relationship_values(
                    to_candidate.rows,
                    to_column,
                    str(to_table.get("name", "To table")),
                    to_type,
                )
            relationship["from"] = (
                f"{from_table.get('name', from_id)}[{from_column}]"
            )
            relationship["to"] = f"{to_table.get('name', to_id)}[{to_column}]"
        return normalized

    def _validate_loaded_relationship_candidates(
        self,
        project: dict[str, Any],
        candidate_overrides: dict[str, ImportCandidate] | None = None,
    ) -> None:
        """Validate relationships against the current or staged loaded rows."""
        if self._store_tables_loaded():
            return
        candidates = dict(self._loaded_candidates)
        candidates.update(candidate_overrides or {})
        relationship_tables = []
        for table in project.get("model", {}).get("tables", []):
            table_id = str(table.get("id", ""))
            source_id = str(table.get("source_id") or table_id)
            candidate = candidates.get(source_id)
            if candidate is None:
                continue
            relationship_tables.append({
                **table,
                "id": table_id,
                "headers": list(candidate.headers),
                "rows": list(candidate.rows),
            })
        # Empty filter roots still check loaded endpoint types and one-side keys.
        propagate_relationship_filters(
            relationship_tables,
            project.get("model", {}).get("relationships", []),
            set(),
        )

    def _model_relationship_label(self, relationship: dict[str, Any]) -> str:
        if relationship.get("relationship_version") != RELATIONSHIP_VERSION:
            return f"{relationship.get('from', '?')} → {relationship.get('to', '?')} · legacy"
        tables_by_id = {
            str(table.get("id")): table for table in self._table_catalog
        }
        from_table = tables_by_id.get(str(relationship.get("from_table_id", "")), {})
        to_table = tables_by_id.get(str(relationship.get("to_table_id", "")), {})
        from_label = f"{from_table.get('name', relationship.get('from_table_id'))}[{relationship.get('from_column', '?')}]"
        to_label = f"{to_table.get('name', relationship.get('to_table_id'))}[{relationship.get('to_column', '?')}]"
        cardinality = str(relationship.get("cardinality", "")).replace("_", "-")
        state = "active" if relationship.get("is_active") else "inactive"
        direction = str(relationship.get("cross_filter_direction", "single"))
        return f"{from_label} → {to_label} · {cardinality} · {direction} · {state}"

    @Slot(int)
    def openRecentSource(self, index: int) -> bool:  # noqa: N802
        # task 11: the large-file import must be exempt from this refusal
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        sources = self._recent_source_store.sources
        if index < 0 or index >= len(sources):
            self._set_status("That recent source is no longer in the list.")
            return False
        source = sources[index]
        path = Path(source.path)
        if not source.exists:
            self._set_status(f"Recent source is missing: {source.display_name}")
            self.stateChanged.emit()
            return False
        if source.kind == "folder":
            return self._import_folder_path(
                path,
                initial_options=source.parser_options,
            )
        return self._import_file_path(
            path,
            expected_kind=source.kind,
            initial_options=source.parser_options,
        )

    @Slot(str, result=bool)
    def selectTable(self, source_id: str) -> bool:  # noqa: N802
        """Make one model-loaded local table active for the data and report views."""
        parsed = self._loaded_candidates.get(source_id)
        if parsed is None:
            self._set_status("That table is not currently available.")
            return False
        if source_id == self._active_source_id:
            return True
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == source_id),
            None,
        )
        if source is None:
            self._set_status("The selected table has no data source record.")
            return False
        if not self._source_load_enabled(source):
            self._set_status("Enable load for this query before selecting it as a model table.")
            return False

        next_project = deepcopy(self._project)
        next_project["active_source_id"] = source_id
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not select table: {exc}")
            return False
        self._source_load_errors.pop("__active_selection__", None)
        path = (
            self._resolved_source_path(source)
            if source.get("kind") not in PATHLESS_SOURCE_KINDS
            else None
        )
        self._install_source(path, source_id, parsed)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._table_expanded[str(source_id)] = True
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Selected {self._active_model_table_name()}")
        return True

    @Slot(str, result=bool)
    def editQueryGroup(self, source_id: str) -> bool:  # noqa: N802
        """Assign an item to a named query group, or clear its group."""
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == source_id),
            None,
        )
        if source is None:
            self._set_status("That query is no longer in this project.")
            return False
        group_name, accepted = QInputDialog.getText(
            None,
            "Set query group",
            "Group name (leave empty to remove from its group):",
            text=str(source.get("query_group", "")),
        )
        if not accepted:
            return False
        group_name = group_name.strip()
        if (
            len(group_name) > 80
            or "\x00" in group_name
            or any(ord(char) < 32 for char in group_name)
        ):
            self._set_status("A query group name must be at most 80 characters and contain no control characters.")
            return False

        next_project = deepcopy(self._project)
        next_source = next(
            item for item in next_project["data_sources"]
            if item.get("id") == source_id
        )
        if group_name:
            next_source["query_group"] = group_name
        else:
            next_source.pop("query_group", None)
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not update query group: {exc}")
            return False
        self._dirty = True
        self._refresh_model_view()
        self.stateChanged.emit()
        self._set_status(
            f"Moved {source.get('name', 'query')} to {group_name}"
            if group_name else f"Removed {source.get('name', 'query')} from its group"
        )
        return True

    @Slot(str, bool, result=bool)
    def setQueryLoadEnabled(self, source_id: str, enabled: bool) -> bool:  # noqa: N802
        """Include or exclude one saved query result from the local model."""
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == source_id),
            None,
        )
        if source is None or source.get("kind") != "query":
            self._set_status("Choose a saved query to change its load setting.")
            return False
        enabled = bool(enabled)
        if self._source_load_enabled(source) == enabled:
            return True
        if enabled and source_id not in self._loaded_candidates:
            self._set_status("This query is unavailable and cannot be loaded into the model.")
            return False

        next_project = deepcopy(self._project)
        next_source = next(
            item for item in next_project["data_sources"]
            if item.get("id") == source_id
        )
        next_source["load_enabled"] = enabled
        active_source_id = self._active_source_id
        if not enabled and active_source_id == source_id:
            active_source_id = next(
                (
                    str(item["id"])
                    for item in next_project["data_sources"]
                    if item.get("id") != source_id
                    and self._source_load_enabled(item)
                    and item.get("id") in self._loaded_candidates
                ),
                None,
            )
        elif enabled and active_source_id is None:
            active_source_id = source_id
        next_project["active_source_id"] = active_source_id
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not update query load setting: {exc}")
            return False

        self._source_load_errors.pop("__active_selection__", None)
        if active_source_id != self._active_source_id:
            if active_source_id is None:
                self._clear_source(clear_selection=True)
            else:
                active_source = next(
                    item for item in self._project["data_sources"]
                    if item.get("id") == active_source_id
                )
                active_path = (
                    self._resolved_source_path(active_source)
                    if active_source.get("kind") not in PATHLESS_SOURCE_KINDS
                    else None
                )
                self._install_source(
                    active_path,
                    active_source_id,
                    self._loaded_candidates[active_source_id],
                )
        self._source_warning = self._compose_source_warning()
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(
            f"Enabled model load for {source.get('name', 'query')}"
            if enabled else f"Disabled model load for {source.get('name', 'query')}"
        )
        return True

    @Slot(str, bool, result=bool)
    def setQueryRefreshIncluded(self, source_id: str, included: bool) -> bool:  # noqa: N802
        """Set whether an individual saved query participates in refresh."""
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == source_id),
            None,
        )
        if source is None or source.get("kind") != "query":
            self._set_status("Choose a saved query to change its refresh setting.")
            return False
        included = bool(included)
        if self._source_refresh_included(source) == included:
            return True

        next_project = deepcopy(self._project)
        next_source = next(
            item for item in next_project["data_sources"]
            if item.get("id") == source_id
        )
        next_source["include_in_report_refresh"] = included
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not update query refresh setting: {exc}")
            return False

        self._dirty = True
        self._refresh_model_view()
        self.stateChanged.emit()
        self._set_status(
            f"Included {source.get('name', 'query')} in report refresh"
            if included else f"Excluded {source.get('name', 'query')} from report refresh"
        )
        return True

    @Slot(str, result=bool)
    def removeTable(self, source_id: str) -> bool:  # noqa: N802
        """Remove a table from the project without deleting its external file."""
        source = next(
            (item for item in self._project.get("data_sources", [])
             if item.get("id") == source_id),
            None,
        )
        if source is None:
            self._set_status("That table is no longer in this project.")
            return False
        dependent_queries = [
            str(item.get("name", "query"))
            for item in self._project.get("data_sources", [])
            if item.get("kind") == "query"
            and source_id in item.get("query_definition", {}).get("source_ids", [])
        ]
        if dependent_queries:
            names = ", ".join(dependent_queries)
            self._set_status(f"Remove dependent queries first: {names}")
            QMessageBox.warning(
                None,
                "Table has dependent queries",
                f"Remove these dependent queries before removing this table: {names}",
            )
            return False
        table = next(
            (item for item in self._project.get("model", {}).get("tables", [])
             if item.get("id") == source_id or item.get("source_id") == source_id),
            None,
        )
        table_name = str(table.get("name")) if table else str(source.get("name", "table"))
        removed_table_ids = {source_id}
        if table is not None:
            removed_table_ids.add(str(table.get("id", "")))
        home_table_measures = [
            str(measure.get("name", "Measure"))
            for measure in self._project.get("model", {}).get("measures", [])
            if str(measure.get("home_table_id", "")) in removed_table_ids
        ]
        if home_table_measures:
            names = ", ".join(home_table_measures)
            self._set_status(
                f"Move or remove measures tied to {table_name} before removing the table: {names}"
            )
            QMessageBox.warning(
                None,
                "Table contains measure home tables",
                f"These measures use {table_name} as their home table: {names}. "
                "Edit or remove those measures before removing the table.",
            )
            return False
        answer = QMessageBox.question(
            None,
            "Remove table",
            f"Remove {table_name} and its saved transformations from this project? Linked files on disk will not be deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False

        next_project = deepcopy(self._project)
        next_project["data_sources"] = [
            item for item in next_project.get("data_sources", [])
            if item.get("id") != source_id
        ]
        next_project["model"]["tables"] = [
            item for item in next_project["model"].get("tables", [])
            if item.get("id") != source_id and item.get("source_id") != source_id
        ]
        reference_prefixes = (f"{table_name}.", f"{table_name}[")
        next_project["model"]["relationships"] = [
            relationship
            for relationship in next_project["model"].get("relationships", [])
            if not (
                str(relationship.get("from_table_id", "")) in removed_table_ids
                or str(relationship.get("to_table_id", "")) in removed_table_ids
                or any(
                    str(relationship.get(endpoint, "")) in {source_id, table_name}
                    or str(relationship.get(endpoint, "")).startswith(reference_prefixes)
                    for endpoint in ("from", "to")
                )
            )
        ]

        removing_active = self._active_source_id == source_id
        remaining_source_ids = [
            str(item["id"]) for item in next_project["data_sources"]
        ]
        next_active_id = self._active_source_id
        if removing_active:
            next_active_id = next(
                (
                    str(item["id"])
                    for item in next_project["data_sources"]
                    if item.get("id") in remaining_source_ids
                    and item.get("id") in self._loaded_candidates
                    and self._source_load_enabled(item)
                ),
                None,
            )
        next_project["active_source_id"] = next_active_id
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not remove table: {exc}")
            return False

        credential_cleanup_failed = False
        if source.get("kind") == "sql_server":
            connection = dict(source.get("connection", {}))
            credential_ref = str(connection.get("credential_ref", ""))
            still_used = any(
                item.get("kind") == "sql_server"
                and item.get("connection", {}).get("credential_ref") == credential_ref
                for item in self._project.get("data_sources", [])
            )
            if credential_ref and not still_used:
                self._sql_server_passwords.pop(
                    sql_server_credential_account(credential_ref, connection), None
                )
                try:
                    delete_sql_server_password(credential_ref, connection)
                except CredentialStoreError:
                    credential_cleanup_failed = True

        self._loaded_candidates.pop(source_id, None)
        self._reset_silent_refusal_notice()
        self._query_candidates.pop(source_id, None)
        self._raw_candidates.pop(source_id, None)
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        if removing_active:
            if next_active_id in self._loaded_candidates:
                next_source = next(
                    item for item in self._project["data_sources"]
                    if item.get("id") == next_active_id
                )
                next_path = (
                    self._resolved_source_path(next_source)
                    if next_source.get("kind") not in PATHLESS_SOURCE_KINDS
                    else None
                )
                self._install_source(next_path, next_active_id, self._loaded_candidates[next_active_id])
            else:
                self._clear_source(clear_selection=True)
                self._active_source_id = next_active_id
                next_source = next(
                    (item for item in self._project["data_sources"]
                     if item.get("id") == next_active_id),
                    None,
                )
                self._active_source_path = (
                    self._resolved_source_path(next_source)
                    if next_source and next_source.get("kind") not in PATHLESS_SOURCE_KINDS
                    else None
                )
                self._active_source_kind = str(next_source.get("kind")) if next_source else None
                self._active_parser_options = dict(next_source.get("parser_options", {})) if next_source else {}

        self._source_warning = self._compose_source_warning()
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        suffix = "; its unused SQL Server credential remains in Keychain" if credential_cleanup_failed else ""
        self._set_status(f"Removed {table_name} from this project{suffix}")
        return True

    @Slot(str, result=bool)
    def connectDataSource(self, source_id: str) -> bool:  # noqa: N802
        """Dispatch connector choices that have an implemented local workflow."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        source = next((item for item in DATA_SOURCE_CATALOG if item["id"] == source_id), None)
        if source is None:
            self._set_status("Unknown data source selection")
            return False
        if not source["implemented"]:
            self._set_status(f"{source['name']} is cataloged; its connector is not implemented.")
            return False
        if source_id == "other_blank_query":
            return self.blank_query_dialog()
        source_kind = {
            "file_text_csv": "csv",
            "file_excel_workbook": "excel",
            "file_json": "json",
            "file_xml": "xml",
            "file_parquet": "parquet",
            "database_sqlite_database": "sqlite",
            "microsoft_sql_server": "sql_server",
            "other_odata_feed": "odata",
            "other_web": "web",
        }.get(source_id)
        if source_kind == "sql_server":
            return self._import_sql_server_dialog()
        if source_kind == "odata":
            return self._import_odata_dialog()
        if source_kind == "web":
            return self._import_web_dialog()
        if source_id == "file_folder":
            self.import_folder_dialog()
            return True
        if source_kind:
            self.import_data_dialog(expected_kind=source_kind)
            return True
        self._set_status(f"{source['name']} does not have an importer in this release.")
        return False

    def _import_odata_dialog(self) -> bool:
        dialog = ODataFeedImportDialog()
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if dialog.selected_action == "transform":
            candidate = deepcopy(dialog.candidate)
            options = dict(candidate.options)
            entity_set = str(options.get("entity_set_name", "OData query"))
            source_record = {
                "id": str(uuid4()),
                "name": f"{entity_set} · OData Feed",
                "query_name": entity_set,
                "kind": "odata",
                "connection": {"service_root": dialog.service_root},
                "parser_options": options,
                "transform_steps": [],
            }
            return self.transform_data_dialog(
                pending_source=(candidate, source_record)
            )
        return self._commit_odata_import(
            {"service_root": dialog.service_root},
            dialog.candidate,
        )

    def _import_web_dialog(self) -> bool:
        dialog = WebImportDialog()
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if dialog.selected_action == "transform":
            candidate = deepcopy(dialog.candidate)
            options = dict(candidate.options)
            query_name = _web_table_name(dialog.url, options)
            source_record = {
                "id": str(uuid4()),
                "name": f"{query_name} · Web",
                "query_name": query_name,
                "kind": "web",
                "connection": {"url": dialog.url},
                "parser_options": options,
                "transform_steps": [],
            }
            return self.transform_data_dialog(
                pending_source=(candidate, source_record)
            )
        return self._commit_web_import({"url": dialog.url}, dialog.candidate)

    def _commit_web_import(
        self,
        connection: dict[str, Any],
        parsed: ImportCandidate,
    ) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        options = dict(parsed.options)
        url = connection["url"]
        existing_source = next((
            source for source in self._project.get("data_sources", [])
            if source.get("kind") == "web"
            and source.get("connection", {}).get("url") == url
            and source.get("parser_options") == options
        ), None)
        source_id = str(existing_source["id"]) if existing_source else str(uuid4())
        parsed.set_source_identity(source_id)
        existing_table = next(
            (table for table in self._project.get("model", {}).get("tables", [])
             if table.get("id") == source_id or table.get("source_id") == source_id),
            None,
        )
        desired_table_name = _web_table_name(url, options)
        table_name = (
            str(existing_table.get("name"))
            if existing_table is not None
            else self._unique_table_name(desired_table_name)
        )
        source_name = f"{table_name} · Web"
        transform_steps = list(existing_source.get("transform_steps", [])) if existing_source else []
        source_record = {
            "id": source_id,
            "name": source_name,
            "kind": "web",
            "connection": dict(connection),
            "parser_options": options,
            "transform_steps": transform_steps,
        }
        sources = list(self._project.get("data_sources", []))
        updated_sources = []
        replaced = False
        for source in sources:
            if source.get("id") == source_id:
                updated_sources.append({**source, **source_record})
                replaced = True
            else:
                updated_sources.append(source)
        if not replaced:
            updated_sources.append(source_record)

        next_project = deepcopy(self._project)
        next_project["data_sources"] = updated_sources
        next_project["active_source_id"] = source_id
        model = next_project.setdefault("model", {"tables": [], "relationships": []})
        table_record = {
            "id": source_id,
            "name": table_name,
            "source_id": source_id,
            "column_types": infer_column_types(parsed.headers, parsed.rows),
        }
        tables = list(model.get("tables", []))
        for index, table in enumerate(tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                tables[index] = {**table, **table_record}
                break
        else:
            tables.append(table_record)
        model["tables"] = tables
        try:
            source_candidate = apply_transformations(
                parsed, transform_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=table_record["column_types"],
            )
            base_types = column_types_after_steps(
                parsed.headers,
                transform_steps,
                output_headers=source_candidate.headers,
                initial_types=table_record["column_types"],
            )
            source_table = self._model_table_for_source(next_project, source_id)
            if source_table is not None:
                source_table["column_types"] = base_types
            query_candidate = source_candidate
            source_candidate, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(query_candidate),
                project=next_project,
                column_types=base_types,
            )
            if source_table is not None:
                source_table["column_types"] = {
                    **base_types, **calculated_types
                }
            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                {source_id: source_candidate},
                base_query_candidates={source_id: query_candidate},
            )
            for dependent_id, type_map in dependent_types.items():
                table = next(
                    (item for item in next_project["model"]["tables"]
                     if item.get("id") == dependent_id or item.get("source_id") == dependent_id),
                    None,
                )
                if table is not None:
                    table["column_types"] = type_map
            next_project = validate_project(next_project)
        except (ProjectFileError, QueryError, OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(None, "Could not import Web data", str(exc))
            return False

        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "web"
        self._active_parser_options = options
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = query_candidate
        self._query_candidates.update(dependent_query_candidates)
        self._raw_candidates[source_id] = parsed
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, source_candidate)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        notice = f" · {parsed.notices[0]}" if parsed.notices else ""
        self._set_status(f"Loaded {source_name} · {parsed.row_count:,} rows{notice}")
        self.activeSourceReady.emit()
        return True

    def _commit_odata_import(
        self,
        connection: dict[str, Any],
        parsed: ImportCandidate,
    ) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        options = dict(parsed.options)
        service_root = connection["service_root"]
        existing_source = next((
            source for source in self._project.get("data_sources", [])
            if source.get("kind") == "odata"
            and source.get("connection", {}).get("service_root") == service_root
            and source.get("parser_options") == options
        ), None)
        source_id = str(existing_source["id"]) if existing_source else str(uuid4())
        parsed.set_source_identity(source_id)
        existing_table = next(
            (table for table in self._project.get("model", {}).get("tables", [])
             if table.get("id") == source_id or table.get("source_id") == source_id),
            None,
        )
        entity_set_name = options["entity_set_name"]
        table_name = (
            str(existing_table.get("name"))
            if existing_table is not None
            else self._unique_table_name(entity_set_name)
        )
        source_name = f"{entity_set_name} · OData Feed"
        transform_steps = list(existing_source.get("transform_steps", [])) if existing_source else []
        source_record = {
            "id": source_id,
            "name": source_name,
            "kind": "odata",
            "connection": dict(connection),
            "parser_options": options,
            "transform_steps": transform_steps,
        }
        sources = list(self._project.get("data_sources", []))
        updated_sources = []
        replaced = False
        for source in sources:
            if source.get("id") == source_id:
                updated_sources.append({**source, **source_record})
                replaced = True
            else:
                updated_sources.append(source)
        if not replaced:
            updated_sources.append(source_record)

        next_project = deepcopy(self._project)
        next_project["data_sources"] = updated_sources
        next_project["active_source_id"] = source_id
        model = next_project.setdefault("model", {"tables": [], "relationships": []})
        table_record = {
            "id": source_id,
            "name": table_name,
            "source_id": source_id,
            "column_types": infer_column_types(parsed.headers, parsed.rows),
        }
        tables = list(model.get("tables", []))
        for index, table in enumerate(tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                tables[index] = {**table, **table_record}
                break
        else:
            tables.append(table_record)
        model["tables"] = tables
        try:
            source_candidate = apply_transformations(
                parsed, transform_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=table_record["column_types"],
            )
            base_types = column_types_after_steps(
                parsed.headers,
                transform_steps,
                output_headers=source_candidate.headers,
                initial_types=table_record["column_types"],
            )
            source_table = self._model_table_for_source(next_project, source_id)
            if source_table is not None:
                source_table["column_types"] = base_types
            query_candidate = source_candidate
            source_candidate, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(query_candidate),
                project=next_project,
                column_types=base_types,
            )
            if source_table is not None:
                source_table["column_types"] = {
                    **base_types, **calculated_types
                }
            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                {source_id: source_candidate},
                base_query_candidates={source_id: query_candidate},
            )
            for dependent_id, type_map in dependent_types.items():
                table = next(
                    (item for item in next_project["model"]["tables"]
                     if item.get("id") == dependent_id or item.get("source_id") == dependent_id),
                    None,
                )
                if table is not None:
                    table["column_types"] = type_map
            next_project = validate_project(next_project)
        except (ProjectFileError, QueryError, OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(None, "Could not import OData Feed data", str(exc))
            return False

        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "odata"
        self._active_parser_options = options
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = query_candidate
        self._query_candidates.update(dependent_query_candidates)
        self._raw_candidates[source_id] = parsed
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, source_candidate)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        notice = f" · {parsed.notices[0]}" if parsed.notices else ""
        self._set_status(f"Loaded {source_name} · {parsed.row_count:,} rows{notice}")
        self.activeSourceReady.emit()
        return True

    def _import_sql_server_dialog(self) -> bool:
        dialog = SQLServerImportDialog()
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if dialog.selected_action == "transform":
            candidate = deepcopy(dialog.candidate)
            settings = dialog.connection_settings
            options = dict(candidate.options)
            credential_ref = str(uuid4())
            source_name = (
                f"{settings['database']}.{options['schema']}.{options['table_name']}"
            )
            source_record = {
                "id": str(uuid4()),
                "name": source_name,
                "query_name": str(options["table_name"]),
                "kind": "sql_server",
                "connection": {**settings, "credential_ref": credential_ref},
                "parser_options": options,
                "transform_steps": [],
                "_staged_password": dialog.password,
            }
            return self.transform_data_dialog(
                pending_source=(candidate, source_record)
            )
        return self._commit_sql_server_import(
            dialog.connection_settings,
            dialog.password,
            dialog.candidate,
        )

    def _commit_sql_server_import(
        self,
        settings: dict[str, Any],
        password: str,
        parsed: ImportCandidate,
    ) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        options = dict(parsed.options)
        identity = (settings["server"], settings["port"], settings["database"], settings["username"])
        existing_source = next((
            source for source in self._project.get("data_sources", [])
            if self._sql_server_source_matches(source, identity, options)
        ), None)
        source_id = str(existing_source["id"]) if existing_source else str(uuid4())
        parsed.set_source_identity(source_id)
        connection_source = existing_source or next((
            source for source in self._project.get("data_sources", [])
            if self._sql_server_connection_matches(source, identity)
        ), None)
        credential_ref = (
            str(connection_source.get("connection", {}).get("credential_ref"))
            if connection_source else str(uuid4())
        )
        connection = {
            **settings,
            "credential_ref": credential_ref,
        }
        existing_table = next(
            (table for table in self._project.get("model", {}).get("tables", [])
             if table.get("id") == source_id or table.get("source_id") == source_id),
            None,
        )
        table_name = (
            str(existing_table.get("name"))
            if existing_table is not None
            else self._unique_table_name(options["table_name"])
        )
        source_name = f"{settings['database']}.{options['schema']}.{options['table_name']}"
        transform_steps = list(existing_source.get("transform_steps", [])) if existing_source else []
        source_record = {
            "id": source_id,
            "name": source_name,
            "kind": "sql_server",
            "connection": connection,
            "parser_options": options,
            "transform_steps": transform_steps,
        }
        sources = list(self._project.get("data_sources", []))
        updated_sources = []
        replaced = False
        for source in sources:
            if source.get("id") == source_id:
                updated_sources.append({**source, **source_record})
                replaced = True
            else:
                updated_sources.append(source)
        if not replaced:
            updated_sources.append(source_record)

        next_project = deepcopy(self._project)
        next_project["data_sources"] = updated_sources
        next_project["active_source_id"] = source_id
        model = next_project.setdefault("model", {"tables": [], "relationships": []})
        table_record = {
            "id": source_id,
            "name": table_name,
            "source_id": source_id,
            "column_types": infer_column_types(parsed.headers, parsed.rows),
        }
        tables = list(model.get("tables", []))
        table_replaced = False
        for index, table in enumerate(tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                tables[index] = {**table, **table_record}
                table_replaced = True
                break
        if not table_replaced:
            tables.append(table_record)
        model["tables"] = tables
        try:
            source_candidate = apply_transformations(
                parsed, transform_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=table_record["column_types"],
            )
            base_types = column_types_after_steps(
                parsed.headers,
                transform_steps,
                output_headers=source_candidate.headers,
                initial_types=table_record["column_types"],
            )
            source_table = self._model_table_for_source(next_project, source_id)
            if source_table is not None:
                source_table["column_types"] = base_types
            query_candidate = source_candidate
            source_candidate, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(query_candidate),
                project=next_project,
                column_types=base_types,
            )
            if source_table is not None:
                source_table["column_types"] = {
                    **base_types, **calculated_types
                }
            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                {source_id: source_candidate},
                base_query_candidates={source_id: query_candidate},
            )
            for dependent_id, type_map in dependent_types.items():
                table = next(
                    (item for item in next_project["model"]["tables"]
                     if item.get("id") == dependent_id or item.get("source_id") == dependent_id),
                    None,
                )
                if table is not None:
                    table["column_types"] = type_map
            next_project = validate_project(next_project)
        except (ProjectFileError, QueryError, OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(None, "Could not import SQL Server data", str(exc))
            return False

        try:
            set_sql_server_password(credential_ref, password, connection)
        except CredentialStoreError as exc:
            QMessageBox.critical(None, "Could not save SQL Server credentials", str(exc))
            return False

        self._sql_server_passwords[
            sql_server_credential_account(credential_ref, connection)
        ] = password
        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "sql_server"
        self._active_parser_options = options
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = query_candidate
        self._query_candidates.update(dependent_query_candidates)
        self._raw_candidates[source_id] = parsed
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, source_candidate)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Loaded {source_name} · {parsed.row_count:,} rows")
        self.activeSourceReady.emit()
        return True

    @staticmethod
    def _sql_server_source_matches(
        source: dict[str, Any],
        identity: tuple[str, int, str, str],
        options: dict[str, Any],
    ) -> bool:
        connection = source.get("connection", {})
        return (
            source.get("kind") == "sql_server"
            and connection.get("server") == identity[0]
            and connection.get("port") == identity[1]
            and connection.get("database") == identity[2]
            and connection.get("username") == identity[3]
            and source.get("parser_options") == options
        )

    @staticmethod
    def _sql_server_connection_matches(
        source: dict[str, Any], identity: tuple[str, int, str, str]
    ) -> bool:
        connection = source.get("connection", {})
        return (
            source.get("kind") == "sql_server"
            and connection.get("server") == identity[0]
            and connection.get("port") == identity[1]
            and connection.get("database") == identity[2]
            and connection.get("username") == identity[3]
        )

    @Slot(str, str)
    def reportStagedAction(self, name: str, reason: str) -> None:  # noqa: N802
        """Show honest UI-only feedback for a visible but inactive command."""
        label = (name or "This action").strip()
        detail = (reason or "This workflow is not available in this release.").strip()
        self._set_status(f"{label} · {detail}")

    @Slot(str)
    def setCurrentView(self, view_name: str) -> None:  # noqa: N802
        if view_name not in {"Report", "Data", "Model"}:
            return
        if self._current_view == view_name:
            return
        self._current_view = view_name
        self._dirty = True
        self._set_status(f"{view_name} view")
        self.stateChanged.emit()

    @Slot(int)
    def setActivePage(self, index: int) -> None:  # noqa: N802
        pages = self._project["report"]["pages"]
        if index < 0 or index >= len(pages):
            return
        page_id = pages[index]["id"]
        if self._active_page_id == page_id:
            return
        self._active_page_id = page_id
        self._project["report"]["active_page_id"] = page_id
        self._cross_filters.clear()
        self._selected_visual = ""
        self._selected_visual_ids.clear()
        self._creating_visual = False
        self._dirty = True
        self._report_view_refusal_for_user_action()
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(result=bool)
    def beginReportPageCapture(self) -> bool:  # noqa: N802
        if self._current_view != "Report" or self._report_page_capture_state is not None:
            self._set_status("Switch to Report view before exporting report pages.")
            return False
        capture_directory = tempfile.TemporaryDirectory(prefix="analytics-studio-report-")
        self._report_page_capture_state = {
            "page_id": self._active_page_id,
            "selected_visual": self._selected_visual,
            "selected_visual_ids": list(self._selected_visual_ids),
            "creating_visual": self._creating_visual,
            "cross_filters": deepcopy(self._cross_filters),
            "dirty": self._dirty,
            "capture_directory": capture_directory,
        }
        self._selected_visual = ""
        self._selected_visual_ids = []
        self._creating_visual = False
        self._cross_filters.clear()
        self._refresh_report()
        self.stateChanged.emit()
        return True

    @Slot(int, result=str)
    def reportPageCapturePath(self, capture_index: int) -> str:  # noqa: N802
        state = self._report_page_capture_state
        if state is None or capture_index < 0:
            return ""
        directory = state["capture_directory"].name
        return str(Path(directory) / f"page-{capture_index + 1}.png")

    @Slot(int, result=bool)
    def setReportPageForCapture(self, index: int) -> bool:  # noqa: N802
        if self._report_page_capture_state is None:
            return False
        pages = self._project["report"]["pages"]
        if index < 0 or index >= len(pages):
            return False
        page_id = str(pages[index]["id"])
        if self._active_page_id != page_id:
            self._active_page_id = page_id
            self._project["report"]["active_page_id"] = page_id
            self._refresh_report()
            self.stateChanged.emit()
        return True

    @Slot()
    def endReportPageCapture(self) -> None:  # noqa: N802
        state = self._report_page_capture_state
        if state is None:
            return
        pages = self._project["report"]["pages"]
        page_id = state["page_id"]
        if not any(page["id"] == page_id for page in pages):
            page_id = str(pages[0]["id"])
        self._active_page_id = page_id
        self._project["report"]["active_page_id"] = page_id
        self._selected_visual = str(state["selected_visual"])
        self._selected_visual_ids = list(state["selected_visual_ids"])
        self._creating_visual = bool(state["creating_visual"])
        self._cross_filters = deepcopy(state["cross_filters"])
        self._dirty = bool(state["dirty"])
        self._report_page_capture_state = None
        state["capture_directory"].cleanup()
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(str)
    def selectVisual(self, visual_name: str) -> None:  # noqa: N802
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None:
            return
        visual_id = str(visual.get("id", ""))
        if self._selected_visual == visual_name and self._selected_visual_ids == [visual_id]:
            return
        self._selected_visual = visual_name
        self._selected_visual_ids = [visual_id]
        self._creating_visual = False
        self.stateChanged.emit()

    @Slot(str)
    def toggleVisualSelection(self, visual_name: str) -> None:  # noqa: N802
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == visual_name
        ), None)
        if visual is None:
            return
        self._creating_visual = False
        visual_id = str(visual.get("id", ""))
        if visual_id in self._selected_visual_ids:
            self._selected_visual_ids.remove(visual_id)
            if self._selected_visual == visual_name:
                selected = next((
                    item for item in (page.get("visuals", []) if page else [])
                    if isinstance(item, dict)
                    and str(item.get("id", "")) in self._selected_visual_ids
                ), None)
                self._selected_visual = str(selected.get("title", "")) if selected else ""
        else:
            self._selected_visual_ids.append(visual_id)
            self._selected_visual = visual_name
        self.stateChanged.emit()

    @Slot(str)
    def setChartType(self, chart_type: str) -> None:  # noqa: N802
        key = self._chart_key(self._selected_visual)
        if key is None or chart_type not in CHART_TYPES:
            return
        if self._project["report"]["chart_types"][key] == chart_type:
            return
        self._project["report"]["chart_types"][key] = chart_type
        self._dirty = True
        self.stateChanged.emit()

    def _refresh(self, async_refresh: bool = False) -> None:
        if async_refresh:
            self._refresh_report_async()
        else:
            self._refresh_report()

    def _set_region(self, region: str, async_refresh: bool = False) -> None:
        next_region = None if region in ("", "All regions") else region
        if next_region is not None and next_region not in self.regions:
            return
        if self._current_region == next_region:
            return
        self._current_region = next_region
        self._refresh(async_refresh)
        self.stateChanged.emit()

    @Slot(str)
    def setRegionFilter(self, region: str) -> None:  # noqa: N802
        self._set_region(region)

    @Slot(str)
    def setRegionFilterInteractive(self, region: str) -> None:  # noqa: N802
        self._set_region(region, True)

    def _add_report_filter(
        self,
        *,
        table_id: str,
        column: str,
        operator: str,
        value: str,
        second_operator: str = "",
        second_value: str = "",
        logic: str = "and",
        visual_name: str = "",
        multi_values: list[str] | None = None,
        relative_date_rule: dict[str, Any] | None = None,
        relative_time_rule: dict[str, Any] | None = None,
        top_n_rule: dict[str, Any] | None = None,
        report_scope: bool = False,
        async_refresh: bool = False,
    ) -> bool:
        if self._store_tables_loaded():
            if not self._store_s1():
                self._set_status(self._large_data_refusal("Report filters"))
                return False
            if operator in {_REPORT_FILTER_TOP_N, _REPORT_FILTER_RELATIVE_DATE, _REPORT_FILTER_RELATIVE_TIME}:
                self._set_status(
                    f"The filter on {column} ({_REPORT_FILTER_OPERATOR_LABELS[operator]}) cannot be used on a "
                    "large table yet."
                )
                return False
        table = next(
            (item for item in self._table_catalog
             if item.get("id") == table_id and item.get("loaded") and item.get("loadEnabled")),
            None,
        )
        candidate = self._loaded_candidates.get(str(table.get("sourceId", ""))) if table else None
        if candidate is None or column not in candidate.headers:
            self._set_status("Choose a loaded table field for the filter.")
            return False


        page = self._active_page()
        if page is None:
            self._set_status("Choose a report page before adding a filter.")
            return False
        if visual_name and visual_name not in self.activePageVisuals:
            self._set_status("Select a visual on this page before adding a visual filter.")
            return False
        if report_scope and visual_name:
            self._set_status("A report-wide filter cannot target one visual.")
            return False

        column_type = str(table.get("columnTypes", {}).get(column, "text"))
        allowed_operators = _report_filter_operators(column_type)
        clauses: list[dict[str, Any]] = []
        if operator == _REPORT_FILTER_TOP_N:
            active_table_id = self._active_model_table_id()
            region_column = _report_field(candidate.headers, "region")
            if (
                not visual_name
                or visual_name != "Region revenue"
                or table_id != active_table_id
                or column != region_column
            ):
                self._set_status("Top N is available on the Region revenue chart's category field.")
                return False
            if second_operator or second_value or multi_values is not None:
                self._set_status("Top N filters use one rule per visual category field.")
                return False
            if not isinstance(top_n_rule, dict) or set(top_n_rule) != {
                "direction", "count", "order_by_column"
            }:
                self._set_status("Choose Top or Bottom, an item count, and an order-by field.")
                return False
            direction = top_n_rule.get("direction")
            count = top_n_rule.get("count")
            order_by_column = top_n_rule.get("order_by_column")
            if direction not in {"top", "bottom"}:
                self._set_status("Choose Top or Bottom for the Top N filter.")
                return False
            if type(count) is not int or not 1 <= count <= 1000:
                self._set_status("Choose between 1 and 1000 items for the Top N filter.")
                return False
            if not isinstance(order_by_column, str) or order_by_column not in candidate.headers:
                self._set_status("Choose a numeric field from the active table to order by.")
                return False
            if order_by_column == column:
                self._set_status("Choose a numeric field other than the category field.")
                return False
            if not any(_report_number(row.get(order_by_column)) is not None for row in candidate.rows):
                self._set_status("The order-by field has no numeric values in the active table.")
                return False
            clauses.append({
                "operator": _REPORT_FILTER_TOP_N,
                "direction": direction,
                "count": count,
                "order_by": {"table_id": table_id, "column": order_by_column},
            })
            logic = "and"
        elif operator == _REPORT_FILTER_RELATIVE_DATE:
            if operator not in allowed_operators or column_type != "date":
                self._set_status("Relative-date filters need a date-typed field.")
                return False
            if second_operator or second_value or multi_values is not None:
                self._set_status("Relative-date filters use one condition per field.")
                return False
            if not isinstance(relative_date_rule, dict) or set(relative_date_rule) != {
                "direction", "count", "unit", "include_today"
            }:
                self._set_status("Choose a complete relative-date rule.")
                return False
            direction = relative_date_rule.get("direction")
            count = relative_date_rule.get("count")
            unit = relative_date_rule.get("unit")
            include_today = relative_date_rule.get("include_today")
            if direction not in {"last", "this", "next"}:
                self._set_status("Choose Last, This, or Next for the relative-date rule.")
                return False
            if type(count) is not int or not 1 <= count <= 1000:
                self._set_status("Choose between 1 and 1000 relative periods.")
                return False
            if unit not in _REPORT_FILTER_RELATIVE_DATE_UNITS:
                self._set_status("Choose a supported relative-date unit.")
                return False
            if not isinstance(include_today, bool):
                self._set_status("Choose whether the rolling date range includes today.")
                return False
            clauses.append({
                "operator": _REPORT_FILTER_RELATIVE_DATE,
                "direction": direction,
                "count": 1 if direction == "this" else count,
                "unit": unit,
                "include_today": include_today,
            })
            logic = "and"
        elif operator == _REPORT_FILTER_RELATIVE_TIME:
            if operator not in allowed_operators or column_type != "datetime":
                self._set_status("Relative-time filters need a Date/time-typed field.")
                return False
            if second_operator or second_value or multi_values is not None:
                self._set_status("Relative-time filters use one condition per field.")
                return False
            if not isinstance(relative_time_rule, dict) or set(relative_time_rule) != {
                "direction", "count", "unit"
            }:
                self._set_status("Choose a complete relative-time rule.")
                return False
            direction = relative_time_rule.get("direction")
            count = relative_time_rule.get("count")
            unit = relative_time_rule.get("unit")
            if direction not in {"last", "this", "next"}:
                self._set_status("Choose Last, This, or Next for the relative-time rule.")
                return False
            if type(count) is not int or not 1 <= count <= 1000:
                self._set_status("Choose between 1 and 1000 relative periods.")
                return False
            if unit not in _REPORT_FILTER_RELATIVE_TIME_UNITS:
                self._set_status("Choose Minutes or Hours for the relative-time rule.")
                return False
            clauses.append({
                "operator": _REPORT_FILTER_RELATIVE_TIME,
                "direction": direction,
                "count": 1 if direction == "this" else count,
                "unit": unit,
            })
            logic = "and"
        elif operator in _REPORT_FILTER_MULTI_VALUE:
            if operator not in allowed_operators:
                self._set_status("Choose a filter operator supported by this field's type.")
                return False
            if second_operator or second_value:
                self._set_status("Multi-value filters use one condition per field.")
                return False
            if not isinstance(multi_values, list):
                self._set_status("Choose one or more values for this filter.")
                return False
            if any(not isinstance(item, str) for item in multi_values):
                self._set_status("Filter values must be text values from the selected field.")
                return False
            selected_values = list(dict.fromkeys(multi_values))
            if not 1 <= len(selected_values) <= 1000:
                self._set_status("Choose between 1 and 1000 distinct values.")
                return False
            if column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES:
                try:
                    for selected_value in selected_values:
                        if selected_value and _decode_report_filter_value(selected_value) is None:
                            _parse_report_filter_value(selected_value, column_type)
                except (DecimalException, ValueError) as exc:
                    self._set_status(str(exc) or "A selected value does not match this field's type.")
                    return False
            clauses.append({"operator": operator, "values": selected_values})
            logic = "and"
        else:
            if multi_values is not None:
                self._set_status("Multi-value selections need an any-of or none-of operator.")
                return False
            requested_clauses = [(operator, value)]
            if second_operator:
                requested_clauses.append((second_operator, second_value))
            elif second_value:
                self._set_status("A second comparison value needs a second condition.")
                return False
            for clause_operator, clause_value in requested_clauses:
                if clause_operator in {
                    _REPORT_FILTER_RELATIVE_DATE, _REPORT_FILTER_RELATIVE_TIME
                }:
                    self._set_status("Relative filters must be the only condition for their field.")
                    return False
                if clause_operator in _REPORT_FILTER_MULTI_VALUE:
                    self._set_status("A multi-value filter must be the only condition for its field.")
                    return False
                if clause_operator not in allowed_operators:
                    self._set_status("Choose a filter operator supported by this field's type.")
                    return False
                if clause_operator in _REPORT_FILTER_VALUELESS:
                    if clause_value:
                        self._set_status("Blank checks do not take a comparison value.")
                        return False
                elif clause_operator in _REPORT_FILTER_REQUIRED_VALUE and not clause_value:
                    self._set_status("This filter condition needs a comparison value.")
                    return False
                elif column_type in _REPORT_FILTER_NUMERIC_TYPES | _REPORT_FILTER_TEMPORAL_TYPES:
                    if _decode_report_filter_value(clause_value) is None:
                        try:
                            _parse_report_filter_value(clause_value, column_type)
                        except (DecimalException, ValueError) as exc:
                            self._set_status(str(exc) or "Enter a valid comparison value for this field.")
                            return False
                clauses.append({"operator": clause_operator, "value": clause_value})
        if len(clauses) == 2 and logic not in {"and", "or"}:
            self._set_status("Choose AND or OR for the two filter conditions.")
            return False
        if len(clauses) == 1:
            logic = "and"

        filters_key = "visual_filters" if visual_name else "filters"
        next_project = deepcopy(self._project)
        if report_scope:
            filter_owner = next_project["report"]
        else:
            filter_owner = next(
                item for item in next_project["report"]["pages"]
                if item["id"] == self._active_page_id
            )
        filters = filter_owner.setdefault(filters_key, [])
        if visual_name:
            filters[:] = [
                item for item in filters
                if (item["visual_name"], item["table_id"], item["column"])
                != (visual_name, table_id, column)
            ]
        else:
            filters[:] = [
                item for item in filters
                if (item["table_id"], item["column"]) != (table_id, column)
            ]
        if len(filters) >= 256:
            scope_label = "report" if report_scope else "report page"
            self._set_status(f"A {scope_label} can contain at most 256 {filters_key.replace('_', ' ')}.")
            return False
        report_filter: dict[str, Any] = {
            "table_id": table_id,
            "column": column,
            "clauses": clauses,
            "logic": logic,
        }
        if visual_name:
            report_filter["visual_name"] = visual_name
        if self._store_s1():
            # A filter the large table cannot apply is not created: it would silently do nothing.
            route = self._dax_route()
            checked = route.route_filter_context(self._project, [report_filter], candidates=self._loaded_candidates)
            if isinstance(checked, route.RouteRefusal):
                self._set_status(checked.message)
                return False
        filters.append(report_filter)
        try:
            self._project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not add filter: {exc}")
            return False
        self._dirty = True
        self._refresh(async_refresh)
        self.stateChanged.emit()
        summary = _report_filter_summary(clauses, logic)
        scope = (
            f"{visual_name} · " if visual_name
            else "all report pages · " if report_scope
            else ""
        )
        self._set_status(
            f"Filtered {scope}{table.get('name', 'table')} · {column} {summary}"
        )
        return True

    def _remove_filter(self, scope: str, index: int, async_refresh: bool = False) -> bool:
        """Remove one filter; scope is "report", "page" or "visual"."""
        if scope == "report":
            filters = self._project.get("report", {}).get("filters", [])
        else:
            page = self._active_page()
            if page is None or (scope == "visual" and not self._selected_visual):
                return False
            filters = page.get("visual_filters" if scope == "visual" else "filters", [])
        if index < 0 or index >= len(filters):
            return False
        if scope == "visual" and filters[index].get("visual_name") != self._selected_visual:
            return False
        removed = filters.pop(index)
        self._dirty = True
        self._refresh(async_refresh)
        self.stateChanged.emit()
        if scope == "visual":
            self._set_status(f"Removed filter from {self._selected_visual} · {removed['column']}")
        else:
            self._set_status(f"Removed {scope} filter for {removed['column']}")
        return True

    def _add_filter_rule(
        self,
        table_id: str,
        column: str,
        operator: str,
        value: str,
        second_operator: str,
        second_value: str,
        logic: str,
        async_refresh: bool = False,
        **scope: Any,
    ) -> bool:
        return self._add_report_filter(
            table_id=table_id,
            column=column,
            operator=operator,
            value=value,
            second_operator=second_operator,
            second_value=second_value,
            logic=logic,
            async_refresh=async_refresh,
            **scope,
        )

    def _add_multi_value(
        self,
        table_id: str,
        column: str,
        operator: str,
        values_json: str,
        async_refresh: bool = False,
        **scope: Any,
    ) -> bool:
        try:
            values = json.loads(values_json)
        except (json.JSONDecodeError, TypeError):
            self._set_status("The selected filter values are invalid.")
            return False
        return self._add_report_filter(
            table_id=table_id,
            column=column,
            operator=operator,
            value="",
            multi_values=values,
            async_refresh=async_refresh,
            **scope,
        )

    def _add_relative_date(
        self,
        table_id: str,
        column: str,
        direction: str,
        count: int,
        unit: str,
        include_today: bool,
        async_refresh: bool = False,
        **scope: Any,
    ) -> bool:
        return self._add_report_filter(
            table_id=table_id,
            column=column,
            operator=_REPORT_FILTER_RELATIVE_DATE,
            value="",
            relative_date_rule={
                "direction": direction,
                "count": count,
                "unit": unit,
                "include_today": include_today,
            },
            async_refresh=async_refresh,
            **scope,
        )

    def _add_relative_time(
        self,
        table_id: str,
        column: str,
        direction: str,
        count: int,
        unit: str,
        async_refresh: bool = False,
        **scope: Any,
    ) -> bool:
        return self._add_report_filter(
            table_id=table_id,
            column=column,
            operator=_REPORT_FILTER_RELATIVE_TIME,
            value="",
            relative_time_rule={"direction": direction, "count": count, "unit": unit},
            async_refresh=async_refresh,
            **scope,
        )

    def _add_top_n(
        self,
        visual_name: str,
        table_id: str,
        column: str,
        direction: str,
        count: int,
        order_by_column: str,
        async_refresh: bool = False,
    ) -> bool:
        return self._add_report_filter(
            table_id=table_id,
            column=column,
            operator=_REPORT_FILTER_TOP_N,
            value="",
            visual_name=visual_name,
            top_n_rule={
                "direction": direction,
                "count": count,
                "order_by_column": order_by_column,
            },
            async_refresh=async_refresh,
        )

    @Slot(str, str, str, result=bool)
    def addPageFilter(self, table_id: str, column: str, value: str) -> bool:  # noqa: N802
        return self._add_report_filter(table_id=table_id, column=column, operator="equals", value=value)

    @Slot(str, str, str, str, str, str, str, result=bool)
    def addPageFilterRule(self, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic)

    @Slot(str, str, str, str, str, str, str, result=bool)
    def addPageFilterRuleInteractive(self, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic, True)

    @Slot(str, str, str, str, str, str, str, result=bool)
    def addReportFilterRule(self, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic, report_scope=True)

    @Slot(str, str, str, str, str, str, str, result=bool)
    def addReportFilterRuleInteractive(self, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic, True, report_scope=True)

    @Slot(str, str, str, str, result=bool)
    def addPageMultiValueFilter(self, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json)

    @Slot(str, str, str, str, result=bool)
    def addPageMultiValueFilterInteractive(self, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json, True)

    @Slot(str, str, str, str, result=bool)
    def addReportMultiValueFilter(self, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json, report_scope=True)

    @Slot(str, str, str, str, result=bool)
    def addReportMultiValueFilterInteractive(self, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json, True, report_scope=True)

    @Slot(str, str, str, int, str, bool, result=bool)
    def addPageRelativeDateFilter(self, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today)

    @Slot(str, str, str, int, str, bool, result=bool)
    def addPageRelativeDateFilterInteractive(self, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today, True)

    @Slot(str, str, str, int, str, bool, result=bool)
    def addReportRelativeDateFilter(self, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today, report_scope=True)

    @Slot(str, str, str, int, str, bool, result=bool)
    def addReportRelativeDateFilterInteractive(self, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today, True, report_scope=True)

    @Slot(str, str, str, int, str, result=bool)
    def addPageRelativeTimeFilter(self, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit)

    @Slot(str, str, str, int, str, result=bool)
    def addPageRelativeTimeFilterInteractive(self, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit, True)

    @Slot(str, str, str, int, str, result=bool)
    def addReportRelativeTimeFilter(self, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit, report_scope=True)

    @Slot(str, str, str, int, str, result=bool)
    def addReportRelativeTimeFilterInteractive(self, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit, True, report_scope=True)

    @Slot(int, result=bool)
    def removeReportFilter(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("report", index)

    @Slot(int, result=bool)
    def removeReportFilterInteractive(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("report", index, True)

    @Slot(int, result=bool)
    def removePageFilter(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("page", index)

    @Slot(int, result=bool)
    def removePageFilterInteractive(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("page", index, True)

    @Slot(str, str, str, str, result=bool)
    def addVisualFilter(self, visual_name: str, table_id: str, column: str, value: str) -> bool:  # noqa: N802
        return self._add_report_filter(table_id=table_id, column=column, operator="equals", value=value, visual_name=visual_name)

    @Slot(str, str, str, str, str, str, str, str, result=bool)
    def addVisualFilterRule(self, visual_name: str, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic, visual_name=visual_name)

    @Slot(str, str, str, str, str, str, str, str, result=bool)
    def addVisualFilterRuleInteractive(self, visual_name: str, table_id: str, column: str, operator: str, value: str, second_operator: str, second_value: str, logic: str) -> bool:  # noqa: N802
        return self._add_filter_rule(table_id, column, operator, value, second_operator, second_value, logic, True, visual_name=visual_name)

    @Slot(str, str, str, str, str, result=bool)
    def addVisualMultiValueFilter(self, visual_name: str, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json, visual_name=visual_name)

    @Slot(str, str, str, str, str, result=bool)
    def addVisualMultiValueFilterInteractive(self, visual_name: str, table_id: str, column: str, operator: str, values_json: str) -> bool:  # noqa: N802
        return self._add_multi_value(table_id, column, operator, values_json, True, visual_name=visual_name)

    @Slot(str, str, str, str, int, str, bool, result=bool)
    def addVisualRelativeDateFilter(self, visual_name: str, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today, visual_name=visual_name)

    @Slot(str, str, str, str, int, str, bool, result=bool)
    def addVisualRelativeDateFilterInteractive(self, visual_name: str, table_id: str, column: str, direction: str, count: int, unit: str, include_today: bool) -> bool:  # noqa: N802
        return self._add_relative_date(table_id, column, direction, count, unit, include_today, True, visual_name=visual_name)

    @Slot(str, str, str, str, int, str, result=bool)
    def addVisualRelativeTimeFilter(self, visual_name: str, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit, visual_name=visual_name)

    @Slot(str, str, str, str, int, str, result=bool)
    def addVisualRelativeTimeFilterInteractive(self, visual_name: str, table_id: str, column: str, direction: str, count: int, unit: str) -> bool:  # noqa: N802
        return self._add_relative_time(table_id, column, direction, count, unit, True, visual_name=visual_name)

    @Slot(str, str, str, str, int, str, result=bool)
    def addVisualTopNFilter(self, visual_name: str, table_id: str, column: str, direction: str, count: int, order_by_column: str) -> bool:  # noqa: N802
        return self._add_top_n(visual_name, table_id, column, direction, count, order_by_column)

    @Slot(str, str, str, str, int, str, result=bool)
    def addVisualTopNFilterInteractive(self, visual_name: str, table_id: str, column: str, direction: str, count: int, order_by_column: str) -> bool:  # noqa: N802
        return self._add_top_n(visual_name, table_id, column, direction, count, order_by_column, True)

    @Slot(int, result=bool)
    def removeVisualFilter(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("visual", index)

    @Slot(int, result=bool)
    def removeVisualFilterInteractive(self, index: int) -> bool:  # noqa: N802
        return self._remove_filter("visual", index, True)

    @Slot(str)
    def setFieldQuery(self, query: str) -> None:  # noqa: N802
        query = query or ""
        if self._field_query == query:
            return
        self._field_query = query
        self.fieldQueryChanged.emit(query)
        self.stateChanged.emit()

    @Slot(result=bool)
    def confirmClose(self) -> bool:  # noqa: N802
        return self._confirm_replace_project()

    _STORE_JOB_RUNNING_TEXT = (
        "A large-data job is still running (import, reload or a column change). "
        "Wait for it to finish or cancel it before opening or starting a project."
    )

    def _refuse_while_store_job_runs(self) -> bool:
        """True (with the status text set) while any large-data store job runs: the project must not be replaced under it."""
        project_store = self._project_store
        store_busy = project_store is not None and not project_store.closed and project_store.busy
        if self._large_import_job is None and not store_busy:
            return False  # no job of ours runs and no other store job (Save As, copy_to, a DAX job) holds the store
        self._set_status(self._STORE_JOB_RUNNING_TEXT)
        return True

    def new_project_dialog(self) -> None:
        if self._refuse_while_store_job_runs():
            return
        if not self._confirm_replace_project():
            return
        self._replace_with_new_project()

    def open_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            None,
            "Open Analytics Studio project",
            "",
            "Analytics Studio projects (*.npa);;JSON files (*.json)",
        )
        if path:
            self.open_project_path(Path(path))

    def open_project_path(self, path: Path) -> bool:
        if self._refuse_while_store_job_runs():
            return False
        if not self._confirm_replace_project():
            return False
        path = Path(path).expanduser().resolve()
        try:
            candidate, recovered = load_project(path)
        except ProjectFileError as exc:
            QMessageBox.critical(None, "Could not open project", str(exc))
            return False
        except OSError as exc:
            QMessageBox.critical(None, "Could not open project", str(exc))
            return False

        # Resolve and parse the prospective source before swapping out the live document.
        candidate = deepcopy(candidate)
        for page in candidate.get("report", {}).get("pages", []):
            for visual in page.get("visuals", []):
                image_path = visual.get("image_path") if isinstance(visual, dict) else None
                if isinstance(image_path, str) and image_path:
                    visual["image_path"] = str(resolve_source_path(image_path, path))
        for source in candidate.get("data_sources", []):
            if source.get("kind") not in PATHLESS_SOURCE_KINDS:
                source["path"] = str(resolve_source_path(source["path"], path))
            for entry in source.get("files", []):  # the files a query script reads (CSV1)
                try:
                    entry["path"] = str(resolve_source_path(entry["path"], path))
                except (RuntimeError, ValueError, OSError):
                    pass  # kept as stored: the query is refused on its own when its file is read

        sources = candidate.get("data_sources", [])
        loaded_candidates: dict[str, ImportCandidate] = {}
        query_candidates: dict[str, ImportCandidate] = {}
        raw_candidates: dict[str, ImportCandidate] = {}
        source_paths: dict[str, Path | None] = {}
        load_errors: dict[str, str] = {}
        warnings: list[str] = []
        metadata_changed = False

        from analytics_studio.store.base import StoreError
        from analytics_studio.store.candidate import StoreCandidate
        from analytics_studio.store.session import ProjectStore

        # Check if candidate has store sources
        has_store_sources = any(s.get("store") for s in sources)
        opened_store: ProjectStore | None = None
        reopened_same_store = False
        old_store_to_close: ProjectStore | None = None
        restore_old_store_path: str | None = None

        if has_store_sources:
            target_data_file = ProjectStore.data_file_for(str(path))
            # Plan v2 item 2: two DuckStore on the SAME file raise StoreLockedError
            if self._project_store is not None and not self._project_store.closed:
                try:
                    is_same = os.path.samefile(self._project_store.path, target_data_file)
                except OSError:
                    is_same = (os.path.realpath(self._project_store.path) == os.path.realpath(target_data_file))
                if is_same:
                    restore_old_store_path = self._project_store.path
                    self._close_project_store()
                    reopened_same_store = True
                else:
                    old_store_to_close = self._project_store

        for source in self._source_dependency_order(sources):
            source_id = str(source["id"])
            kind = str(source.get("kind", ""))
            source_path = (
                Path(source["path"])
                if kind not in PATHLESS_SOURCE_KINDS
                else None
            )
            source_paths[source_id] = source_path
            try:
                if source.get("store"):
                    store_info = source["store"]
                    orig_name = source_path.name if source_path else source.get("name", source_id)
                    resolved_file = ProjectStore.resolve_data_file(str(path), store_info.get("data_file"))
                    if resolved_file is None:
                        expected_name = store_info.get("data_file") or f"{path.stem}.npa.data"
                        raise ValueError(
                            f"The large-data file for {source.get('name', source_id)} is missing: {expected_name}. "
                            f"Import {orig_name} again."
                        )
                    if opened_store is None:
                        try:
                            opened_store = ProjectStore.open(resolved_file)
                        except StoreError as s_exc:
                            if reopened_same_store and restore_old_store_path is not None:
                                try:
                                    self._project_store = ProjectStore.open(restore_old_store_path)
                                except Exception:
                                    pass
                            raise ValueError(f"Could not open large-data store: {s_exc}") from s_exc

                    try:
                        opened_store.validate_table(
                            store_info["table"],
                            store_info["headers"],
                            store_info["physical_types"],
                            store_info["row_count"],
                        )
                        derived_info = store_info.get("derived")
                        if isinstance(derived_info, dict):
                            # A derived table is read from its raw table when the steps are rebuilt, so both must be intact.
                            opened_store.validate_table(
                                derived_info["raw_table"],
                                derived_info["raw_headers"],
                                derived_info["raw_physical_types"],
                                derived_info["raw_row_count"],
                            )
                    except StoreError as v_exc:
                        if reopened_same_store and restore_old_store_path is not None and self._project_store is None:
                            try:
                                self._project_store = ProjectStore.open(restore_old_store_path)
                            except Exception:
                                pass
                        raise ValueError(f"Could not load large-data table {source.get('name', source_id)}: {v_exc}") from v_exc

                    # Build StoreCandidate
                    cand_column_types = store_info.get("column_types")
                    if not cand_column_types:
                        for tbl in candidate.get("model", {}).get("tables", []):
                            if tbl.get("id") == source_id or tbl.get("source_id") == source_id:
                                cand_column_types = tbl.get("column_types")
                                break
                    cand_column_types = cand_column_types or {}

                    raw = StoreCandidate(
                        kind,
                        list(store_info["headers"]),
                        dict(source.get("parser_options", {})),
                        list(store_info.get("notices", [])),
                        store_table=store_info["table"],
                        row_count=store_info["row_count"],
                        physical_types=list(store_info["physical_types"]),
                        model_types=dict(cand_column_types),
                        source_id=source_id,
                        session=opened_store,
                        source_arrow_types=list(store_info.get("source_arrow_types", []) or []),
                    )
                    raw_candidates[source_id] = raw
                    query_candidates[source_id] = raw
                    loaded_candidates[source_id] = raw

                    # Fingerprint check (stat only)
                    if source_path is not None and source_path.is_file():
                        try:
                            fp = store_info.get("fingerprint", {})
                            st = source_path.stat()
                            if st.st_size != fp.get("size") or st.st_mtime_ns != fp.get("mtime_ns"):
                                warnings.append(
                                    f"{source.get('name', source_id)} changed on disk since it was imported. "
                                    "Use Import again to load the new version."
                                )
                        except OSError:
                            pass
                    continue
                elif kind == "inline":
                    raw = self._raw_candidate_for_source(source)
                    raw = self._raw_candidate_for_source(source)
                elif kind == "query":
                    raw = self._query_candidate(
                        source,
                        {**loaded_candidates, **query_candidates},
                        project=candidate,
                    )
                elif kind == "sql_server":
                    raw = self._sql_server_candidate_for_source(source)
                elif kind == "odata":
                    raw = self._odata_candidate_for_source(source)
                elif kind == "web":
                    raw = self._web_candidate_for_source(source)
                elif kind == "m_query":
                    raw = self._raw_candidate_for_source(source)
                elif kind == "folder" and source_path is not None:
                    raw = parse_folder(
                        source_path,
                        options=source.get("parser_options", {}),
                    )
                elif kind in SUPPORTED_SOURCE_KINDS and source_path is not None:
                    if not source_path.is_file():
                        raise FileNotFoundError(f"Linked data file is missing: {source_path}")
                    raw = parse_file(
                        source_path,
                        options=source.get("parser_options", {}),
                        expected_kind=kind,
                    )
                else:
                    raise ValueError(f"Unsupported source type: {kind or 'unknown'}")
                if kind != "query":
                    raw.set_source_identity(
                        source_id,
                        preserve_origins=kind == "folder",
                    )
                raw_candidates[source_id] = raw
                source_steps = source.get("transform_steps", [])
                if kind in {"odata", "web"} and raw.notices:
                    warnings.extend(
                        f"{source.get('name', source_id)}: {notice}"
                        for notice in raw.notices
                    )
                initial_types = (
                    self._query_input_column_types(
                        source, candidate, candidate=raw
                    )
                    if kind == "query"
                    else source_types_of_candidate(raw)
                )
                query_candidate = apply_transformations(
                    raw, source_steps,
                    parameters=parameter_values(candidate.get("query_parameters", []), candidate.get("query_functions", [])),
                    initial_types=initial_types,
                )
                query_candidates[source_id] = query_candidate
                model_candidate = _model_candidate_with_format_errors_as_blank(
                    query_candidate
                )
                type_map = column_types_after_steps(
                    raw.headers,
                    source_steps,
                    output_headers=query_candidate.headers,
                    initial_types=initial_types,
                )
                loaded_candidates[source_id], calculated_types = self._apply_calculated_columns(
                    source_id, model_candidate, project=candidate,
                    column_types=type_map,
                )
                type_map.update(calculated_types)
                for table in candidate.get("model", {}).get("tables", []):
                    if table.get("id") == source_id or table.get("source_id") == source_id:
                        if table.get("column_types", {}) != type_map:
                            table["column_types"] = type_map
                            metadata_changed = True
            except (OSError, KeyError, TypeError, ValueError) as exc:
                if kind == "inline":
                    message = f"Could not load embedded table {source.get('name', source_id)}: {exc}"
                elif kind in {"query", "m_query"}:
                    message = f"Could not load query {source.get('name', source_id)}: {exc}"
                elif kind == "sql_server":
                    message = f"Could not load SQL Server table {source.get('name', source_id)}: {exc}"
                elif kind == "odata":
                    message = f"Could not load OData entity set {source.get('name', source_id)}: {exc}"
                elif kind == "web":
                    message = f"Could not load Web source {source.get('name', source_id)}: {exc}"
                elif kind not in SUPPORTED_SOURCE_KINDS:
                    message = f"The source type is unavailable for {source.get('name', source_id)}: {kind or 'unknown'}."
                elif kind == "folder":
                    message = f"Could not load linked data folder {source_path.name if source_path else source_id}: {exc}"
                else:
                    message = f"Could not load linked data file {source_path.name if source_path else source_id}: {exc}"
                load_errors[source_id] = message
                warnings.append(message)

        requested_active_id = candidate.get("active_source_id")
        active_source_id = requested_active_id
        model_loaded_ids = [
            str(source["id"])
            for source in sources
            if self._source_load_enabled(source)
            and str(source["id"]) in loaded_candidates
        ]
        if active_source_id not in model_loaded_ids:
            if model_loaded_ids:
                active_source_id = model_loaded_ids[0]
                candidate["active_source_id"] = active_source_id
                if requested_active_id in loaded_candidates:
                    warning = "The previous active query is excluded from model load; another loaded table was selected."
                elif requested_active_id is None:
                    warning = "No active table was saved; another loaded table was selected."
                else:
                    warning = "The previous active table was unavailable; another loaded table was selected."
            else:
                active_source_id = None
                candidate["active_source_id"] = None
                warning = "No model-loaded table is available in this project."
            if sources:
                warnings.append(warning)
                load_errors["__active_selection__"] = warning

        linked_source = next(
            (item for item in sources if item.get("id") == active_source_id),
            None,
        )
        active_source_path = source_paths.get(active_source_id) if active_source_id else None
        active_source_kind = str(linked_source.get("kind", "")) if linked_source else None
        active_parser_options = dict(linked_source.get("parser_options", {})) if linked_source else {}

        # Swap store state
        self._close_store_requests()  # the requests belong to the store this window is leaving
        if opened_store is not None:
            if old_store_to_close is not None:
                try:
                    old_store_to_close.shutdown()
                except Exception:
                    pass
                try:
                    old_store_to_close.close()
                except Exception:
                    pass
            store_source_ids = [str(s["id"]) for s in sources if s.get("store")]
            validated_store_ids = [
                source_id for source_id in store_source_ids
                if isinstance(loaded_candidates.get(source_id), StoreCandidate)
            ]
            if not validated_store_ids and reopened_same_store:
                # Same project re-opened: this window already held the file, keep it live
                # (nothing is dropped, no store source validated).
                self._project_store = opened_store
            elif not validated_store_ids:
                # No store source validated: this window must not keep the data file locked.
                try:
                    opened_store.shutdown()
                except Exception:
                    pass
                try:
                    opened_store.close()
                except Exception:
                    pass
                self._project_store = None
            else:
                self._project_store = opened_store
                # Drop unreferenced generations only when EVERY store source validated;
                # otherwise a table that a failed source names would be lost for good.
                if len(validated_store_ids) == len(store_source_ids):
                    from analytics_studio.store.derived_state import keep_tables as _keep_store_tables

                    # Every source's table plus the imported (raw) table of a derived source.
                    store_tables = _keep_store_tables(candidate)
                    try:
                        self._project_store.drop_unreferenced(keep=store_tables)
                    except Exception as exc:
                        logger.warning("Could not drop unreferenced store tables: %s", exc)
        else:
            self._close_project_store()

        self._formula_bar.reset()
        self._clear_store_undo()  # the opened project is a different document: nothing of this window can be undone
        self._project = candidate
        self._project_path = path
        self._recovered_from_backup = recovered
        self._dirty = active_source_id != requested_active_id or metadata_changed
        self._current_view = candidate["active_view"]
        self._active_page_id = candidate["report"]["active_page_id"]
        self._cross_filters.clear()
        self._selected_visual = ""
        self._selected_visual_ids.clear()
        self._creating_visual = False
        self._clipboard_visual_config = None
        self._clipboard_format_config = None
        self._format_painter_active = False
        self.setFieldQuery("")
        self._current_region = None
        self._active_source_id = active_source_id
        self._active_source_path = active_source_path
        self._active_source_kind = active_source_kind
        self._active_parser_options = active_parser_options
        self._loaded_candidates = loaded_candidates
        self._reset_silent_refusal_notice()
        self._query_candidates = query_candidates
        self._raw_candidates = raw_candidates
        self._source_load_errors = load_errors
        if active_source_id in loaded_candidates:
            self._install_source(
                active_source_path,
                active_source_id,
                loaded_candidates[active_source_id],
            )
        else:
            self._clear_source(clear_selection=False)
        self._source_warning = self._compose_source_warning()
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Opened {path.name}" + (" from recovery copy" if recovered else ""))
        if active_source_id is not None:
            self.activeSourceReady.emit()

        if recovered:
            QMessageBox.warning(
                None,
                "Project recovered",
                "The project file was unreadable, so its last known-good backup was opened.\n\n"
                f"Saving will repair the project and keep the recovery copy at {path.name}.bak.",
            )
        if warnings:
            QMessageBox.warning(None, "Some project data is unavailable", "\n".join(warnings))
        return True

    def import_csv_dialog(self) -> None:
        self.import_data_dialog(expected_kind="csv")

    def import_excel_dialog(self) -> None:
        self.import_data_dialog(expected_kind="excel")

    def import_data_dialog(self, expected_kind: str | None = None) -> None:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return
        filters = {
            "csv": "CSV files (*.csv);;All files (*)",
            "excel": "Excel workbooks (*.xls *.xlsx *.xlsm);;All files (*)",
            "json": "JSON files (*.json);;All files (*)",
            "xml": "XML files (*.xml);;All files (*)",
            "parquet": "Parquet files (*.parquet);;All files (*)",
            "sqlite": "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)",
            None: (
                "Supported data files (*.csv *.xls *.xlsx *.xlsm *.json *.xml *.parquet *.db *.sqlite *.sqlite3);;"
                "CSV files (*.csv);;Excel workbooks (*.xls *.xlsx *.xlsm);;"
                "JSON files (*.json);;XML files (*.xml);;Parquet files (*.parquet);;"
                "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)"
            ),
        }
        title_kind = "SQLite" if expected_kind == "sqlite" else expected_kind.upper() if expected_kind else ""
        title = f"Import {title_kind} data" if title_kind else "Import data"
        path, _ = QFileDialog.getOpenFileName(None, title, "", filters[expected_kind])
        if path:
            self._import_file_path(Path(path), expected_kind=expected_kind)

    def _new_power_query_folder_candidate(
        self,
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview a local folder combine without committing it."""
        selected_folder = QFileDialog.getExistingDirectory(
            None,
            "New Power Query folder source",
            "",
            QFileDialog.Option.ShowDirsOnly,
        )
        if not selected_folder:
            return None
        folder = Path(selected_folder).expanduser().resolve()
        if not folder.is_dir():
            QMessageBox.critical(
                None, "Folder unavailable", f"Choose an existing folder: {folder}"
            )
            return None
        dialog = FolderImportDialog(
            folder, replacing=False, allow_transform=False
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        source_record = {
            "id": str(uuid4()),
            "name": folder.name or str(folder),
            "query_name": folder.name or "Folder data",
            "kind": "folder",
            "path": str(folder),
            "parser_options": dict(candidate.options),
            "transform_steps": [],
        }
        return candidate, source_record

    def _new_power_query_source_candidate(
        self,
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview a local file for Power Query without committing it."""
        file_filter = (
            "Supported data files (*.csv *.xls *.xlsx *.xlsm *.json *.xml *.parquet *.db *.sqlite *.sqlite3);;"
            "CSV files (*.csv);;Excel workbooks (*.xls *.xlsx *.xlsm);;"
            "JSON files (*.json);;XML files (*.xml);;Parquet files (*.parquet);;"
            "SQLite databases (*.db *.sqlite *.sqlite3);;All files (*)"
        )
        selected_path, _ = QFileDialog.getOpenFileName(
            None, "New Power Query source", "", file_filter
        )
        if not selected_path:
            return None
        path = Path(selected_path).expanduser().resolve()
        try:
            source_kind = kind_for_path(path)
        except ValueError as exc:
            QMessageBox.critical(None, "Unsupported data file", str(exc))
            return None

        from analytics_studio.import_preview_dialog import FileImportPreviewDialog

        dialog = FileImportPreviewDialog(
            path, replacing=False, allow_transform=False
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        if candidate.kind != source_kind:
            QMessageBox.critical(
                None,
                "Could not stage source",
                "The source preview does not match the selected file type.",
            )
            return None
        desired_name = (
            str(candidate.options.get("table_name", "")).strip()
            if candidate.kind == "sqlite"
            else path.stem
        ) or path.stem or "New Source"
        source_record = {
            "id": str(uuid4()),
            "name": path.name,
            "query_name": desired_name,
            "kind": candidate.kind,
            "path": str(path),
            "parser_options": dict(candidate.options),
            "transform_steps": [],
        }
        return candidate, source_record

    def _edit_power_query_source_candidate(
        self,
        source_record: dict[str, Any],
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview changed source settings without replacing query identity."""
        source_kind = str(source_record.get("kind", ""))
        if source_kind == "sql_server":
            old_connection = dict(source_record.get("connection", {}))
            old_credential_ref = str(old_connection.get("credential_ref", ""))
            old_account = sql_server_credential_account(
                old_credential_ref, old_connection
            )
            staged_old_password = source_record.get("_staged_password")
            old_password = (
                staged_old_password
                if isinstance(staged_old_password, str) and staged_old_password
                else self._sql_server_passwords.get(old_account, "")
            )
            if not old_password and old_credential_ref:
                try:
                    old_password = get_sql_server_password(
                        old_credential_ref, old_connection
                    ) or ""
                except CredentialStoreError:
                    # The editor can still accept a replacement password. It
                    # will be written to Keychain only after Close & Apply.
                    old_password = ""
            dialog = SQLServerImportDialog(
                source_editing=True,
                initial_connection=old_connection,
                initial_options=dict(source_record.get("parser_options", {})),
                initial_password=old_password,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
                return None
            candidate = dialog.candidate
            settings = dialog.connection_settings
            password = dialog.password
            old_identity = {
                key: old_connection.get(key)
                for key in ("server", "port", "database", "username", "driver", "encrypt")
            }
            updated_record = deepcopy(source_record)
            if settings == old_identity and password == old_password:
                connection = {**settings, "credential_ref": old_credential_ref}
                if not (isinstance(staged_old_password, str) and staged_old_password):
                    updated_record.pop("_staged_password", None)
            else:
                connection = {**settings, "credential_ref": str(uuid4())}
                updated_record["_staged_password"] = password
            updated_record["connection"] = connection
            updated_record["parser_options"] = dict(candidate.options)
            return candidate, updated_record

        if source_kind == "odata":
            dialog = ODataFeedImportDialog(
                source_editing=True,
                initial_connection=dict(source_record.get("connection", {})),
                initial_options=dict(source_record.get("parser_options", {})),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
                return None
            updated_record = deepcopy(source_record)
            updated_record["connection"] = {"service_root": dialog.service_root}
            updated_record["parser_options"] = dict(dialog.candidate.options)
            return dialog.candidate, updated_record

        if source_kind == "web":
            dialog = WebImportDialog(
                source_editing=True,
                initial_connection=dict(source_record.get("connection", {})),
                initial_options=dict(source_record.get("parser_options", {})),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
                return None
            updated_record = deepcopy(source_record)
            updated_record["connection"] = {"url": dialog.url}
            updated_record["parser_options"] = dict(dialog.candidate.options)
            return dialog.candidate, updated_record

        if source_kind == "folder":
            current_path = self._resolved_source_path(source_record)
            selected_folder = QFileDialog.getExistingDirectory(
                None,
                "Edit Power Query folder settings",
                str(current_path),
                QFileDialog.Option.ShowDirsOnly,
            )
            if not selected_folder:
                return None
            folder = Path(selected_folder).expanduser().resolve()
            if not folder.is_dir():
                QMessageBox.critical(
                    None,
                    "Could not edit folder settings",
                    f"Choose an existing folder: {folder}",
                )
                return None
            dialog = FolderImportDialog(
                folder,
                replacing=False,
                initial_options=dict(source_record.get("parser_options", {})),
                source_editing=True,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
                return None
            candidate = dialog.candidate
            if candidate.kind != "folder":
                QMessageBox.critical(
                    None,
                    "Could not edit folder settings",
                    "The folder preview does not match the existing folder source.",
                )
                return None
            updated_record = deepcopy(source_record)
            updated_record["path"] = str(folder)
            updated_record["parser_options"] = dict(candidate.options)
            return candidate, updated_record

        file_patterns = {
            "csv": ("CSV files", "*.csv"),
            "excel": ("Excel workbooks", "*.xls *.xlsx *.xlsm"),
            "json": ("JSON files", "*.json"),
            "xml": ("XML files", "*.xml"),
            "parquet": ("Parquet files", "*.parquet"),
            "sqlite": ("SQLite databases", "*.db *.sqlite *.sqlite3"),
        }
        if source_kind not in file_patterns:
            QMessageBox.critical(
                None,
                "Source settings unavailable",
                "Edit Source Settings currently supports CSV, Excel, JSON, XML, Parquet, SQLite, and folder roots.",
            )
            return None
        current_path = self._resolved_source_path(source_record)
        label, pattern = file_patterns[source_kind]
        selected_path, _ = QFileDialog.getOpenFileName(
            None,
            "Edit Power Query source settings",
            str(current_path.parent),
            f"{label} ({pattern});;All files (*)",
        )
        if not selected_path:
            return None
        path = Path(selected_path).expanduser().resolve()
        try:
            if kind_for_path(path) != source_kind:
                raise ValueError(
                    "Choose a file with the same type as the existing Power Query source."
                )
        except (OSError, ValueError) as exc:
            QMessageBox.critical(None, "Could not edit source settings", str(exc))
            return None

        from analytics_studio.import_preview_dialog import FileImportPreviewDialog

        dialog = FileImportPreviewDialog(
            path,
            replacing=False,
            initial_options=dict(source_record.get("parser_options", {})),
            source_editing=True,
            allow_transform=False,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        if candidate.kind != source_kind:
            QMessageBox.critical(
                None,
                "Could not edit source settings",
                "The source preview does not match the existing file type.",
            )
            return None
        updated_record = deepcopy(source_record)
        updated_record["path"] = str(path)
        updated_record["parser_options"] = dict(candidate.options)
        return candidate, updated_record

    def _new_power_query_sql_server_candidate(
        self,
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview SQL Server data and keep its password session-local until Apply."""
        dialog = SQLServerImportDialog(allow_transform=False)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        settings = dialog.connection_settings
        options = dict(candidate.options)
        credential_ref = str(uuid4())
        connection = {**settings, "credential_ref": credential_ref}
        source_name = (
            f"{settings['database']}.{options['schema']}.{options['table_name']}"
        )
        source_record = {
            "id": str(uuid4()),
            "name": source_name,
            "query_name": str(options["table_name"]),
            "kind": "sql_server",
            "connection": connection,
            "parser_options": options,
            "transform_steps": [],
            # This field exists only in the editor's in-memory staging state.
            # _commit_transform_session removes it before project validation.
            "_staged_password": dialog.password,
        }
        return candidate, source_record

    def _new_power_query_odata_candidate(
        self,
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview an anonymous OData entity set for staged session import."""
        dialog = ODataFeedImportDialog(allow_transform=False)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        options = dict(candidate.options)
        entity_set = str(options.get("entity_set_name", "OData query"))
        source_record = {
            "id": str(uuid4()),
            "name": f"{entity_set} · OData Feed",
            "query_name": entity_set,
            "kind": "odata",
            "connection": {"service_root": dialog.service_root},
            "parser_options": options,
            "transform_steps": [],
        }
        return candidate, source_record

    def _new_power_query_web_candidate(
        self,
    ) -> tuple[ImportCandidate, dict[str, Any]] | None:
        """Preview an anonymous HTTPS source for staged session import."""
        dialog = WebImportDialog(allow_transform=False)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return None
        candidate = dialog.candidate
        options = dict(candidate.options)
        query_name = _web_table_name(dialog.url, options)
        source_record = {
            "id": str(uuid4()),
            "name": f"{query_name} · Web",
            "query_name": query_name,
            "kind": "web",
            "connection": {"url": dialog.url},
            "parser_options": options,
            "transform_steps": [],
        }
        return candidate, source_record

    def import_folder_dialog(self) -> None:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return
        folder = QFileDialog.getExistingDirectory(
            None,
            "Choose folder to combine",
            "",
            QFileDialog.Option.ShowDirsOnly,
        )
        if folder:
            self._import_folder_path(Path(folder))

    def import_folder_path(self, folder: Path) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        return self._import_folder_path(Path(folder))

    def _import_folder_path(
        self,
        folder: Path,
        *,
        initial_options: dict[str, Any] | None = None,
    ) -> bool:
        folder = Path(folder).expanduser().resolve()
        if not folder.is_dir():
            QMessageBox.critical(None, "Folder unavailable", f"Choose an existing folder: {folder}")
            return False
        dialog = FolderImportDialog(
            folder,
            replacing=self._source_id_for_path(folder) is not None,
            initial_options=initial_options,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if dialog.selected_action == "transform":
            candidate = deepcopy(dialog.candidate)
            source_record = {
                "id": str(uuid4()),
                "name": folder.name or str(folder),
                "query_name": folder.name or "Folder data",
                "kind": "folder",
                "path": str(folder),
                "parser_options": dict(candidate.options),
                "transform_steps": [],
            }
            return self.transform_data_dialog(
                pending_source=(candidate, source_record)
            )
        return self._commit_import(folder, dialog.candidate)

    def import_csv_path(self, path: Path) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        return self._import_file_path(path, expected_kind="csv")

    def import_excel_path(self, path: Path) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        return self._import_file_path(path, expected_kind="excel")

    def import_data_path(self, path: Path) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        return self._import_file_path(path)

    def _import_file_path(
        self,
        path: Path,
        expected_kind: str | None = None,
        initial_options: dict[str, Any] | None = None,
    ) -> bool:
        path = Path(path).expanduser().resolve()
        try:
            source_kind = kind_for_path(path)
            if expected_kind is not None and source_kind != expected_kind:
                expected_label = "SQLite" if expected_kind == "sqlite" else expected_kind.upper()
                raise ValueError(
                    f"Choose a {expected_label} file; this file has the {source_kind.upper()} extension."
                )
        except ValueError as exc:
            QMessageBox.critical(None, "Unsupported data file", str(exc))
            return False

        from analytics_studio.import_preview_dialog import FileImportPreviewDialog

        existing_sqlite_tables: set[str] = set()
        if source_kind == "sqlite":
            target = path.resolve()
            existing_sqlite_tables = {
                str(source.get("parser_options", {}).get("table_name"))
                for source in self._project.get("data_sources", [])
                if source.get("kind") == "sqlite"
                and source.get("path")
                and self._resolved_source_path(source) == target
                and isinstance(source.get("parser_options", {}).get("table_name"), str)
            }
        elif source_kind == "excel" and initial_options is None:
            existing_source_id = self._source_id_for_path(path, kind="excel")
            existing_source = next(
                (
                    source
                    for source in self._project.get("data_sources", [])
                    if str(source.get("id", "")) == existing_source_id
                ),
                None,
            )
            if existing_source is not None:
                initial_options = dict(existing_source.get("parser_options", {}))

        dialog = FileImportPreviewDialog(
            path,
            replacing=(
                self._source_id_for_path(path) is not None
                if source_kind not in {"sqlite", "excel"}
                else False
            ),
            initial_options=initial_options,
            existing_sqlite_tables=existing_sqlite_tables,
            replacement_check=(
                (
                    lambda candidate: self._source_id_for_path(
                        path,
                        kind=candidate.kind,
                        parser_options=candidate.options,
                        header_row_used=candidate.header_row_used,
                    ) is not None
                )
                if source_kind == "excel"
                else None
            ),
            large_mode_enabled=True,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        if dialog.large_request is not None:
            return self._import_large(path, dialog.large_request)
        if dialog.candidate is None:
            return False
        if dialog.selected_action == "transform":
            candidate = deepcopy(dialog.candidate)
            desired_name = (
                str(candidate.options.get("table_name", "")).strip()
                if candidate.kind == "sqlite"
                else str(candidate.options.get("sheet_name", "")).strip()
                if candidate.kind == "excel"
                else path.stem
            ) or path.stem or "New Source"
            staged_source = {
                "id": str(uuid4()),
                "name": path.name,
                "query_name": desired_name,
                "kind": candidate.kind,
                "path": str(path),
                "parser_options": dict(candidate.options),
                "transform_steps": [],
            }
            return self.transform_data_dialog(
                pending_source=(candidate, staged_source)
            )
        checked_sheets = getattr(dialog, "checked_sheets", [])
        if source_kind == "excel":
            if not checked_sheets:
                return True
            success = True
            errors: list[str] = []
            candidate_sheet = str(dialog.candidate.options.get("sheet_name", ""))
            for name in checked_sheets:
                try:
                    if name == candidate_sheet:
                        cand = dialog.candidate
                    else:
                        opts = {**dialog.candidate.options, "sheet_name": name}
                        cand = parse_file(path, options=opts)
                    if not self._commit_import(path, cand):
                        success = False
                        errors.append(f"{name}: Could not commit table import")
                except Exception as exc:
                    success = False
                    errors.append(f"{name}: {exc}")
            if errors:
                QMessageBox.warning(
                    None,
                    "Some items were not loaded",
                    "\n".join(errors),
                )
                return False
            return success
        return self._commit_import(path, dialog.candidate)

    def _commit_import(self, path: Path, parsed: ImportCandidate) -> bool:
        path = Path(path).expanduser().resolve()
        existing_sources = list(self._project.get("data_sources", []))
        source_id = self._source_id_for_path(
            path,
            kind=parsed.kind,
            parser_options=parsed.options,
            header_row_used=parsed.header_row_used,
        ) or str(uuid4())
        parsed.set_source_identity(source_id, preserve_origins=parsed.kind == "folder")
        existing_source = next(
            (source for source in existing_sources if source.get("id") == source_id),
            None,
        )
        transform_steps = list(existing_source.get("transform_steps", [])) if existing_source else []
        existing_table = next(
            (table for table in self._project.get("model", {}).get("tables", [])
             if table.get("id") == source_id or table.get("source_id") == source_id),
            None,
        )
        if parsed.kind == "sqlite":
            desired_table_name = str(parsed.options.get("table_name", "")).strip()
        elif parsed.kind == "excel":
            desired_table_name = str(parsed.options.get("sheet_name", "")).strip()
        else:
            desired_table_name = path.stem
        table_name = (
            str(existing_table.get("name"))
            if existing_table is not None
            else self._unique_table_name(desired_table_name)
        )
        source_record = {
            "id": source_id,
            "name": path.name,
            "kind": parsed.kind,
            "path": str(path),
            "parser_options": dict(parsed.options),
            "transform_steps": transform_steps,
        }
        updated_sources = []
        source_replaced = False
        for source in existing_sources:
            if source.get("id") == source_id:
                updated_sources.append({**source, **source_record})
                source_replaced = True
            else:
                updated_sources.append(source)
        if not source_replaced:
            updated_sources.append(source_record)
        next_project = deepcopy(self._project)
        next_project["data_sources"] = updated_sources
        next_project["active_source_id"] = source_id
        model = next_project.setdefault("model", {"tables": [], "relationships": []})
        tables = list(model.get("tables", []))
        table_record = {
            "id": source_id,
            "name": table_name,
            "source_id": source_id,
            "column_types": infer_column_types(parsed.headers, parsed.rows),
        }
        table_replaced = False
        for index, table in enumerate(tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                tables[index] = {**table, **table_record}
                table_replaced = True
                break
        if not table_replaced:
            tables.append(table_record)
        model["tables"] = tables

        try:
            source_candidate = apply_transformations(
                parsed, transform_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=table_record["column_types"],
            )
            base_types = column_types_after_steps(
                parsed.headers,
                transform_steps,
                output_headers=source_candidate.headers,
                initial_types=table_record["column_types"],
            )
            source_table = self._model_table_for_source(next_project, source_id)
            if source_table is not None:
                source_table["column_types"] = base_types
            query_candidate = source_candidate
            source_candidate, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(query_candidate),
                project=next_project,
                column_types=base_types,
            )
            if source_table is not None:
                source_table["column_types"] = {
                    **base_types, **calculated_types
                }
            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                {source_id: source_candidate},
                base_query_candidates={source_id: query_candidate},
            )
            for dependent_id, type_map in dependent_types.items():
                dependent_table = next(
                    (table for table in next_project["model"]["tables"]
                     if table.get("id") == dependent_id
                     or table.get("source_id") == dependent_id),
                    None,
                )
                if dependent_table is not None:
                    dependent_table["column_types"] = type_map
            next_project = validate_project(next_project)
            relationship_candidates = {source_id: source_candidate}
            relationship_candidates.update(dependent_candidates)
            self._validate_loaded_relationship_candidates(
                next_project, relationship_candidates
            )
        except (ProjectFileError, QueryError, OSError, TypeError, ValueError) as exc:
            QMessageBox.critical(None, "Could not import data", str(exc))
            return False

        # Publish the fully prepared project and its matching table only after every
        # parser and project invariant has passed.
        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = path
        self._active_source_kind = parsed.kind
        self._active_parser_options = dict(parsed.options)
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = query_candidate
        self._query_candidates.update(dependent_query_candidates)
        self._raw_candidates[source_id] = parsed
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(path, source_id, source_candidate)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Loaded {path.name} · {parsed.row_count:,} rows")
        self.activeSourceReady.emit()
        try:
            self._recent_source_store.add(
                path, parsed.kind, parsed.options, display_name=path.name
            )
        except (OSError, TypeError, ValueError) as exc:
            self._set_status(
                f"Loaded {path.name} · {parsed.row_count:,} rows; recent history could not be saved: {exc}"
            )
        else:
            self.stateChanged.emit()
        return True

    def _import_large(self, path: Path, request: dict[str, Any]) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        if self._large_import_job is not None:
            self._set_status("A large-data import is already running.")
            return False
        if self._project_store is not None and not self._project_store.closed and self._project_store.busy:
            self._set_status("The large-data store is busy. Try again in a moment.")
            return False

        has_visuals = any(
            bool(page.get("visuals"))
            for page in self._project.get("report", {}).get("pages", [])
        )
        has_measures = bool(self._project.get("model", {}).get("measures"))
        has_relationships = bool(self._project.get("model", {}).get("relationships"))
        has_queries = any(
            source.get("kind") == "query" or bool(source.get("transform_steps"))
            for source in self._project.get("data_sources", [])
        )
        has_calc_cols = any(
            bool(table.get("calculated_columns"))
            for table in self._project.get("model", {}).get("tables", [])
        )

        if has_visuals or has_measures or has_relationships or has_queries or has_calc_cols:
            answer = QMessageBox.question(
                None,
                "Add a large table",
                "Adding a large table turns off reports, measures, relationships and Power Query for this whole project until a later release. Your existing tables stay in the project. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False

        source_id = self._source_id_for_path(
            path,
            kind=request.get("kind"),
            parser_options=request.get("options"),
        ) or str(uuid4())

        store_already_open = self._project_store is not None and not self._project_store.closed

        from analytics_studio.store.base import StoreError
        try:
            project_store = self._ensure_project_store()
        except StoreError as exc:
            QMessageBox.critical(None, "Could not open the large-data store", str(exc))
            return False

        if project_store.busy:
            self._set_status("The large-data store is busy. Try again in a moment.")
            return False

        from PySide6.QtCore import QThreadPool, Qt
        from PySide6.QtWidgets import QProgressDialog
        from analytics_studio.store.jobs import ProgressDialogBinder, StoreJob
        from analytics_studio.store.large_import import run_large_import

        def fn(store, cancel, progress):
            def adapt_progress(msg: str) -> None:
                if progress is not None:
                    progress(msg, 0, 0)

            return run_large_import(
                store,
                path,
                request["kind"],
                request.get("options"),
                source_id=source_id,
                cancel_event=cancel,
                progress=adapt_progress,
            )

        job = StoreJob(project_store, fn, title=f"Importing {path.name}...")
        dialog = QProgressDialog(f"Importing {path.name}...", "Cancel", 0, 0)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)

        binder = ProgressDialogBinder(job, dialog)

        self._large_import_job = job
        self._large_import_binder = binder
        self._large_import_dialog = dialog
        self._large_import_path = path
        self._large_import_project_store = project_store
        self._large_import_created_store = not store_already_open

        def release() -> None:
            self._discard_progress_dialog(self._large_import_dialog)
            self._large_import_job = None
            self._large_import_binder = None
            self._large_import_dialog = None
            self._large_import_path = None
            self._large_import_project_store = None

        # every failure after the references above are set (connecting the signals and cancelling the read leases
        # included) must release the job and the modal dialog, or every later command answers "already running"
        try:
            job.signals.finished.connect(self._on_large_import_finished)
            job.signals.failed.connect(self._on_large_import_failed)
            job.signals.canceled.connect(self._on_large_import_canceled)
            job.signals.done.connect(self._on_large_import_done)

            self._cancel_store_requests_for_job()  # a read lease would make job() refuse; the report is refreshed when the job ends
            job.start(QThreadPool.globalInstance())
        except StoreError as exc:
            release()
            if self._large_import_created_store and not self._store_tables_loaded():
                self._close_project_store()
            self._large_import_created_store = False
            self._set_status(str(exc))
            self._refresh_store_after_job()
            return False
        except BaseException:
            # not a StoreError (for example the thread pool failing to start the job): close the modal dialog and
            # release the job so the user is not left with a blocked window and "already running", close the empty
            # store a failed first import created, then re-raise
            release()
            if self._large_import_created_store and not self._store_tables_loaded():
                self._close_project_store()
            self._large_import_created_store = False
            self._refresh_after_failed_store_start()
            raise

        return True

    def _on_large_import_finished(self, result: Any) -> None:
        path = self._large_import_path
        store = self._large_import_project_store
        is_reload = self._large_import_is_reload
        if path is not None and store is not None:
            if is_reload:
                ok = self._commit_store_reload(path, result, store)
            else:
                ok = self._commit_store_import(path, result, store)
            if not ok:
                self._drop_orphan_table(store, result.table)

    def _on_large_import_failed(self, message: str) -> None:
        self._set_status(message)

    def _on_large_import_canceled(self) -> None:
        if self._large_import_is_reload:
            self._set_status("Reload canceled.")
        else:
            self._set_status("Import canceled.")

    def _on_large_import_done(self) -> None:
        dialog = self._large_import_dialog
        created_store = self._large_import_created_store
        self._large_import_job = None
        self._large_import_binder = None
        self._large_import_dialog = None
        self._large_import_path = None
        self._large_import_project_store = None
        self._large_import_created_store = False
        self._large_import_is_reload = False
        if dialog is not None:
            dialog.deleteLater()
        if created_store and not self._store_tables_loaded():
            self._close_project_store()
        self._refresh_store_after_job()

    @staticmethod
    def _discard_progress_dialog(dialog: Any | None) -> None:
        """Close a store-job progress dialog whose job never started; it is application-modal and would block every click."""
        if dialog is None:
            return
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass  # the C++ dialog is already deleted; a cleanup handler must never replace the original error

    def _refresh_after_failed_store_start(self) -> None:
        """A store job failed to start with an error that is re-raised: the cards and visuals that were refused as busy
        ask again, and a failure of that refresh never replaces the error being raised."""
        try:
            self._refresh_store_after_job()
        except Exception:
            logger.warning("Could not refresh after a store job failed to start.", exc_info=True)

    def _refresh_store_after_job(self) -> None:
        """A store job ended (or never started): cards and visuals that were refused as busy, or forgotten, ask again."""
        if not self._store_refresh_after_job:
            return
        self._store_refresh_after_job = False
        if self._store_async and self._store_s1():
            self._refresh_report()
            self.stateChanged.emit()

    def _drop_orphan_table(
        self,
        project_store: "ProjectStore",
        table_name: str,
    ) -> bool:
        """Drop an orphan table from the ProjectStore on commit failure. Returns False when the table was left behind."""
        try:
            if project_store.closed or project_store.busy:
                logger.warning(
                    "Project store is closed or busy; leaving orphan table %s for next open cleanup",
                    table_name,
                )
                return False
            project_store.call(lambda s: s.drop_table(table_name))
        except Exception as exc:
            logger.warning("Could not drop orphan table %s: %s", table_name, exc)
            return False
        return True

    def _commit_store_import(
        self,
        path: Path,
        result: "LargeImportResult",
        project_store: "ProjectStore",
    ) -> bool:
        from analytics_studio.store.base import StoreError
        from analytics_studio.store.candidate import StoreCandidate
        from analytics_studio.store.session import ProjectStore

        path = Path(path).expanduser().resolve()
        source_id = result.source_id
        table_name = self._unique_table_name(path.stem)

        candidate = StoreCandidate(
            result.kind,
            list(result.headers),
            dict(result.options),
            list(result.notices),
            store_table=result.table,
            row_count=result.row_count,
            physical_types=list(result.physical_types),
            model_types=dict(result.model_types),
            source_id=source_id,
            session=project_store,
            source_arrow_types=list(getattr(result, "source_arrow_types", []) or []),
        )

        try:
            project_store.validate_table(
                result.table,
                result.headers,
                result.physical_types,
                result.row_count,
            )
        except StoreError as exc:
            QMessageBox.critical(None, "Could not import data", str(exc))
            return False

        data_file = Path(project_store.path).name
        generation = getattr(result, "generation", 1) or 1
        store_dict: dict[str, Any] = {
            "table": result.table,
            "row_count": result.row_count,
            "headers": list(result.headers),
            "physical_types": list(result.physical_types),
            "source_id": result.source_id,
            "data_file": data_file,
            "fingerprint": dict(result.fingerprint),
            "generation": generation,
            "duckdb_version": ProjectStore.duckdb_version(),
            "column_types": dict(result.model_types),
            "notices": list(result.notices),
        }
        if result.source_arrow_types:
            store_dict["source_arrow_types"] = list(result.source_arrow_types)

        source_record: dict[str, Any] = {
            "id": source_id,
            "name": path.name,
            "kind": result.kind,
            "path": str(path),
            "parser_options": dict(result.options),
            "transform_steps": [],
            "store": store_dict,
        }

        table_record: dict[str, Any] = {
            "id": source_id,
            "name": table_name,
            "source_id": source_id,
            "column_types": dict(result.model_types),
        }

        existing_sources = list(self._project.get("data_sources", []))
        updated_sources = []
        source_replaced = False
        for source in existing_sources:
            if source.get("id") == source_id:
                updated_sources.append({**source, **source_record})
                source_replaced = True
            else:
                updated_sources.append(source)
        if not source_replaced:
            updated_sources.append(source_record)

        next_project = deepcopy(self._project)
        next_project["data_sources"] = updated_sources
        next_project["active_source_id"] = source_id

        model = next_project.setdefault("model", {"tables": [], "relationships": []})
        tables = list(model.get("tables", []))
        table_replaced = False
        for index, table in enumerate(tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                tables[index] = {**table, **table_record}
                table_replaced = True
                break
        if not table_replaced:
            tables.append(table_record)
        model["tables"] = tables

        try:
            next_project = validate_project(next_project)
        except (ProjectFileError, ValueError, TypeError) as exc:
            QMessageBox.critical(None, "Could not import data", str(exc))
            return False

        # Snapshot state before publishing
        old_project = deepcopy(self._project)
        old_active_source_id = self._active_source_id
        old_active_source_path = self._active_source_path
        old_active_source_kind = self._active_source_kind
        old_active_parser_options = (
            dict(self._active_parser_options)
            if self._active_parser_options is not None
            else None
        )
        had_loaded = source_id in self._loaded_candidates
        old_loaded = self._loaded_candidates.get(source_id)
        had_raw = source_id in self._raw_candidates
        old_raw = self._raw_candidates.get(source_id)
        had_query = source_id in self._query_candidates
        old_query = self._query_candidates.get(source_id)

        # Publish
        self._project = next_project
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._install_source(path, source_id, candidate)

        # Detect installation failure
        if self._active_store_candidate is not candidate:
            # Restore snapshot
            self._project = old_project
            self._active_source_id = old_active_source_id
            self._active_source_path = old_active_source_path
            self._active_source_kind = old_active_source_kind
            self._active_parser_options = old_active_parser_options
            if had_loaded:
                self._loaded_candidates[source_id] = old_loaded
            else:
                self._loaded_candidates.pop(source_id, None)
            if had_raw:
                self._raw_candidates[source_id] = old_raw
            else:
                self._raw_candidates.pop(source_id, None)
            if had_query:
                self._query_candidates[source_id] = old_query
            else:
                self._query_candidates.pop(source_id, None)
            return False

        # On success
        self._raw_candidates[source_id] = candidate
        self._query_candidates[source_id] = candidate
        candidate.stats = result.stats
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self._reset_silent_refusal_notice()
        self.stateChanged.emit()
        self._set_status(
            f"Loaded {result.row_count:,} rows into the large-data store: {path.name}."
        )
        self.activeSourceReady.emit()
        try:
            self._recent_source_store.add(
                path, result.kind, result.options, display_name=path.name
            )
        except (OSError, TypeError, ValueError) as exc:
            self._set_status(
                f"Loaded {result.row_count:,} rows into the large-data store: {path.name}.; recent history could not be saved: {exc}"
            )
        else:
            self.stateChanged.emit()
        self._offer_large_table_summary(candidate)
        return True

    def _offer_large_table_summary(self, candidate: "StoreCandidate") -> None:
        """Show the summary once after an import that has warnings. Never undoes the import."""
        stats = getattr(candidate, "stats", None)
        if stats is None:
            return
        has_warning = bool(stats.warnings) or any(column.warnings for column in stats.columns)
        if not has_warning:
            return
        try:
            self._run_store_summary_dialog(candidate)
        except Exception:
            logger.warning("Large-data table summary could not be shown.", exc_info=True)

    @Slot()
    def showLargeTableSummary(self) -> None:  # noqa: N802
        candidate = self._active_store_candidate
        if candidate is None:
            self._set_status("Open a large-data table first.")
            return
        if getattr(candidate, "stats", None) is None:
            self._set_status(
                "Summary statistics are not available for this table. Import the file again to compute them."
            )
            return
        self._run_store_summary_dialog(candidate)

    def _run_store_summary_dialog(self, candidate: "StoreCandidate") -> None:
        from analytics_studio.store.summary_dialog import LargeTableSummaryDialog

        name = next(
            (
                str(table.get("name"))
                for table in self._project.get("model", {}).get("tables", [])
                if table.get("source_id") == candidate.source_id
                or table.get("id") == candidate.source_id
            ),
            candidate.store_table,
        )
        dialog = LargeTableSummaryDialog(name, candidate.stats)
        dialog.exec()

    @Slot()
    def reloadLargeTable(self) -> bool:  # noqa: N802
        import shutil
        from analytics_studio.store.base import StoreError
        candidate = self._active_store_candidate
        if candidate is None:
            self._set_status("Open a large-data table first.")
            return False

        if self._large_import_job is not None:
            self._set_status("A large-data import is already running.")
            return False

        project_store = self._project_store
        if project_store is None or project_store.closed or project_store.busy:
            self._set_status("The large-data store is busy. Try again in a moment.")
            return False

        source_id = candidate.source_id
        source_record = next(
            (s for s in self._project.get("data_sources", []) if s.get("id") == source_id),
            None,
        )
        if source_record is None or not source_record.get("path"):
            self._set_status("The source for this table was not found.")
            return False

        stored_path = source_record["path"]
        source_path = Path(stored_path).expanduser()
        if not source_path.is_absolute() and self._project_path is not None:
            source_path = resolve_source_path(stored_path, self._project_path)
        source_path = source_path.resolve()
        if not source_path.is_file():
            self._set_status(f"The file {source_path} was not found. The large-data table was not reloaded.")
            return False

        data_file_path = project_store.path
        try:
            check_dir = os.path.dirname(os.path.abspath(data_file_path))
            while check_dir and not os.path.exists(check_dir):
                parent = os.path.dirname(check_dir)
                if parent == check_dir:
                    break
                check_dir = parent
            free_space = shutil.disk_usage(check_dir).free
            current_data_size = os.path.getsize(data_file_path) if os.path.exists(data_file_path) else 0

            required_space = current_data_size * 1.1
            if free_space < required_space:
                self._set_status("Not enough free disk space to reload the table.")
                return False
        except OSError as exc:
            logger.warning("Could not check disk usage: %s", exc)

        store_dict = source_record.get("store") or {}
        derived_info = store_dict.get("derived")
        if isinstance(derived_info, dict) and derived_info.get("steps"):
            # Asked before anything runs: a declined answer leaves the table, the project and the store as they are.
            step_total = len(derived_info["steps"])
            answer = QMessageBox.question(
                None,
                "Reload table",
                "The saved Power Query steps for this table will be cleared "
                f"({step_total} step{'s' if step_total != 1 else ''}). The file is imported again "
                "and the table keeps no steps.\n\nContinue with reload?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._set_status("Reload canceled.")
                return False
        store_generation = int(store_dict.get("generation", 1) or 1)
        store_tables = project_store.call(lambda s: s.table_names())
        sanitized_id = "".join(
            c if ("a" <= c <= "z" or "0" <= c <= "9" or c == "_") else "_"
            for c in source_id.lower()
        )
        prefix = f"src_{sanitized_id}_g"
        highest_table_gen = 0
        for tbl in store_tables:
            tbl_lower = tbl.lower()
            if tbl_lower.startswith(prefix):
                suffix = tbl_lower[len(prefix):]
                if suffix.isdigit():
                    highest_table_gen = max(highest_table_gen, int(suffix))

        new_generation = max(store_generation, highest_table_gen) + 1
        kind = source_record.get("kind", candidate.kind)
        options = dict(source_record.get("parser_options", candidate.options))

        from PySide6.QtCore import QThreadPool, Qt
        from PySide6.QtWidgets import QProgressDialog
        from analytics_studio.store.jobs import ProgressDialogBinder, StoreJob
        from analytics_studio.store.large_import import run_large_import

        def fn(store, cancel, progress):
            def adapt_progress(msg: str) -> None:
                if progress is not None:
                    progress(msg, 0, 0)

            return run_large_import(
                store,
                source_path,
                kind,
                options,
                source_id=source_id,
                generation=new_generation,
                cancel_event=cancel,
                progress=adapt_progress,
            )

        job = StoreJob(project_store, fn, title=f"Importing {source_path.name}...")
        dialog = QProgressDialog(f"Importing {source_path.name}...", "Cancel", 0, 0)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)

        binder = ProgressDialogBinder(job, dialog)

        self._large_import_job = job
        self._large_import_binder = binder
        self._large_import_dialog = dialog
        self._large_import_path = source_path
        self._large_import_project_store = project_store
        self._large_import_created_store = False
        self._large_import_is_reload = True

        def release() -> None:
            self._discard_progress_dialog(self._large_import_dialog)
            self._large_import_job = None
            self._large_import_binder = None
            self._large_import_dialog = None
            self._large_import_path = None
            self._large_import_project_store = None
            self._large_import_is_reload = False

        try:
            job.signals.finished.connect(self._on_large_import_finished)
            job.signals.failed.connect(self._on_large_import_failed)
            job.signals.canceled.connect(self._on_large_import_canceled)
            job.signals.done.connect(self._on_large_import_done)

            self._cancel_store_requests_for_job()  # a read lease would make job() refuse; the report is refreshed when the job ends
            job.start(QThreadPool.globalInstance())
        except StoreError as exc:
            release()
            self._set_status(str(exc))
            self._refresh_store_after_job()
            return False
        except BaseException:
            # see _import_large: any other failure to start must not leave the modal dialog or the job behind
            release()
            self._refresh_after_failed_store_start()
            raise

        return True

    def _commit_store_reload(
        self,
        path: Path,
        result: "LargeImportResult",
        project_store: "ProjectStore",
    ) -> bool:
        from analytics_studio.store.base import StoreError
        from analytics_studio.store.candidate import StoreCandidate
        from analytics_studio.store.session import ProjectStore

        path = Path(path).expanduser().resolve()
        source_id = result.source_id
        candidate = self._active_store_candidate
        if candidate is None or candidate.source_id != source_id:
            return False

        old_headers = list(candidate.headers)
        old_types = dict(candidate.model_types)
        new_headers = list(result.headers)
        new_types = dict(result.model_types)

        # A derived table is compared by the columns of the imported (raw) table it came from.
        current_source = next(
            (s for s in self._project.get("data_sources", []) if s.get("id") == source_id), None
        )
        current_derived = ((current_source or {}).get("store") or {}).get("derived")
        has_derived = isinstance(current_derived, dict)
        if has_derived:
            old_headers = list(current_derived["raw_headers"])
            old_types = {h: t for h, t in old_types.items() if h in old_headers}

        # Check column differences
        headers_equal = (old_headers == new_headers)
        if has_derived:
            types_equal = all(new_types.get(h) == t for h, t in old_types.items())
        else:
            types_equal = (old_types == new_types)
        columns_changed = not (headers_equal and types_equal)

        if columns_changed:
            old_set = set(old_headers)
            new_set = set(new_headers)
            removed = sorted(old_set - new_set)
            if removed:
                used_removed = self._columns_used_in_project(source_id, removed)
                if used_removed:
                    names_str = ", ".join(used_removed)
                    self._set_status(
                        f"The reloaded file no longer has the columns {names_str} that the project uses. "
                        "The large-data table was not reloaded."
                    )
                    return False

            # Compose confirmation message
            diff_lines = []
            if removed:
                diff_lines.append(f"Removed columns: {', '.join(removed)}")
            added = sorted(new_set - old_set)
            if added:
                diff_lines.append(f"Added columns: {', '.join(added)}")
            if not removed and not added and old_headers != new_headers:
                diff_lines.append("Column order changed.")
            from analytics_studio.store.pq_plan import convert_type_label  # P1: the words, not the ids

            type_diffs = [
                f"{col} ({convert_type_label(str(old_types.get(col)))} -> {convert_type_label(str(new_types.get(col)))})"
                for col in old_headers
                if col in new_types and old_types.get(col) != new_types.get(col)
                and (not has_derived or col in old_types)
            ]
            if type_diffs:
                diff_lines.append(f"Changed column types: {', '.join(type_diffs)}")

            diff_text = "\n".join(diff_lines) if diff_lines else "Columns have changed."
            msg = f"The columns in the reloaded file differ from the current table:\n\n{diff_text}\n\nContinue with reload?"
            answer = QMessageBox.question(
                None,
                "Reload table",
                msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._set_status("Reload canceled.")
                return False

        # Validate new table
        try:
            project_store.validate_table(
                result.table,
                result.headers,
                result.physical_types,
                result.row_count,
            )
        except StoreError as exc:
            QMessageBox.critical(None, "Could not reload data", str(exc))
            return False

        failed_text = (
            "Could not load the reloaded table from the store. "
            "The large-data table was not reloaded."
        )

        new_candidate = StoreCandidate(
            result.kind,
            list(result.headers),
            dict(result.options),
            list(result.notices),
            store_table=result.table,
            row_count=result.row_count,
            physical_types=list(result.physical_types),
            model_types=dict(result.model_types),
            source_id=source_id,
            session=project_store,
            source_arrow_types=list(getattr(result, "source_arrow_types", []) or []),
        )
        new_candidate.stats = result.stats

        # Build the updated project first; nothing live changes until it validates.
        data_file = Path(project_store.path).name
        store_dict: dict[str, Any] = {
            "table": result.table,
            "row_count": result.row_count,
            "headers": list(result.headers),
            "physical_types": list(result.physical_types),
            "source_id": result.source_id,
            "data_file": data_file,
            "fingerprint": dict(result.fingerprint),
            "generation": getattr(result, "generation", 1) or 1,
            "duckdb_version": ProjectStore.duckdb_version(),
            "column_types": dict(result.model_types),
            "notices": list(result.notices),
        }
        if result.source_arrow_types:
            store_dict["source_arrow_types"] = list(result.source_arrow_types)

        source_record = {
            "id": source_id,
            "name": path.name,
            "kind": result.kind,
            "path": str(path),
            "parser_options": dict(result.options),
            "transform_steps": [],
            "store": store_dict,
        }

        next_project = deepcopy(self._project)
        next_project["data_sources"] = [
            {**s, **source_record} if s.get("id") == source_id else s
            for s in next_project.get("data_sources", [])
        ]
        next_model = next_project.setdefault("model", {"tables": [], "relationships": []})
        next_tables = list(next_model.get("tables", []))
        for index, table in enumerate(next_tables):
            if table.get("id") == source_id or table.get("source_id") == source_id:
                next_tables[index] = {**table, "column_types": dict(result.model_types)}
                break
        next_model["tables"] = next_tables

        try:
            next_project = validate_project(next_project)
        except (ProjectFileError, ValueError, TypeError) as exc:
            logger.warning("Reloaded project did not validate: %s", exc)
            self._set_status(failed_text)
            return False

        # Snapshot what the swap changes.
        old_candidate = candidate
        old_project = self._project
        had_loaded = source_id in self._loaded_candidates
        old_loaded = self._loaded_candidates.get(source_id)
        had_raw = source_id in self._raw_candidates
        old_raw = self._raw_candidates.get(source_id)
        had_query = source_id in self._query_candidates
        old_query = self._query_candidates.get(source_id)
        old_headers_live = list(self._headers)
        old_warning = self._source_warning
        old_dirty = self._dirty
        grid = self._store_table_model

        # Switch the grid first; if it cannot show the new table, change nothing.
        try:
            grid_ok = True if grid is None else grid.replace_data(
                table_name=result.table,
                headers=list(result.headers),
                column_types=dict(result.model_types),
                table_key=source_id,
                row_count=result.row_count,
            )
        except Exception as exc:
            logger.warning("Could not show the reloaded table: %s", exc, exc_info=True)
            grid_ok = False
        if not grid_ok:
            self._set_status(failed_text)
            return False

        try:
            self._project = next_project
            self._active_store_candidate = new_candidate
            self._loaded_candidates[source_id] = new_candidate
            self._raw_candidates[source_id] = new_candidate
            self._query_candidates[source_id] = new_candidate
            self._headers = list(result.headers)
            self._source_warning = self._compose_source_warning()
            self._dirty = True
            self._refresh_model_view()
            self._refresh_report()
        except Exception as exc:
            logger.warning("Reload could not be completed; restoring the old table: %s", exc, exc_info=True)
            self._project = old_project
            self._active_store_candidate = old_candidate
            for mapping, had, old in (
                (self._loaded_candidates, had_loaded, old_loaded),
                (self._raw_candidates, had_raw, old_raw),
                (self._query_candidates, had_query, old_query),
            ):
                if had:
                    mapping[source_id] = old
                else:
                    mapping.pop(source_id, None)
            self._headers = old_headers_live
            self._source_warning = old_warning
            self._dirty = old_dirty
            try:
                if grid is not None:
                    grid.replace_data(
                        table_name=old_candidate.store_table,
                        headers=list(old_candidate.headers),
                        column_types=dict(old_candidate.model_types),
                        table_key=source_id,
                        row_count=old_candidate.row_count,
                    )
                self._refresh_model_view()
                self._refresh_report()
            except Exception as restore_exc:
                logger.warning("Could not refresh after restoring the old table: %s", restore_exc)
            self._set_status(failed_text)
            return False

        self._clear_store_undo(source_id)  # a reload starts the table over: there is no earlier step to take back
        self._reset_silent_refusal_notice()
        self.stateChanged.emit()
        self._set_status(
            f"Reloaded {result.row_count:,} rows into the large-data store: {path.name}."
        )
        self.activeSourceReady.emit()
        self._offer_large_table_summary(new_candidate)
        return True

    # --- Column commands on a store-backed CSV table (stages E1a-1 and E1a-2): Remove, Rename, Duplicate, Move. ---
    # One StoreJob plans the NEW step on the current table, builds the next derived table with CREATE TABLE AS SELECT
    # and measures it. The window thread then builds the next project, validates it, swaps the candidate and the grid,
    # and restores everything when any step fails. The previous derived table stays in the store until the next save
    # (drop_unreferenced), so a discard or a crash before the save leaves the saved project readable.
    _STORE_COLUMN_WAIT_S = 5.0  # bounded wait for read leases to end before the job lock is taken

    # Texts per command. "blocking" is True when existing references to the column would break (the project cannot rewrite them).
    _STORE_STEP_KINDS: dict[str, dict[str, Any]] = {
        "remove_column": {
            "command": "Remove column",
            "verb": "remove",
            "disk": "Not enough free disk space to remove the column.",
            "title": "Removing column...",
            "progress": "Removing the column...",
            "canceled": "Remove column canceled.",
            "failed": "Could not remove the column. The table was not changed.",
            "failed_prefix": "Could not remove the column",
            "blocking": True,
        },
        "rename_column": {
            "command": "Rename column",
            "verb": "rename",
            "disk": "Not enough free disk space to rename the column.",
            "title": "Renaming column...",
            "progress": "Renaming the column...",
            "canceled": "Rename column canceled.",
            "failed": "Could not rename the column. The table was not changed.",
            "failed_prefix": "Could not rename the column",
            "blocking": True,
        },
        "duplicate_column": {
            "command": "Duplicate column",
            "verb": "duplicate",
            "disk": "Not enough free disk space to duplicate the column.",
            "title": "Duplicating column...",
            "progress": "Duplicating the column...",
            "canceled": "Duplicate column canceled.",
            "failed": "Could not duplicate the column. The table was not changed.",
            "failed_prefix": "Could not duplicate the column",
            "blocking": False,
        },
        "reorder_columns": {
            "command": "Move column",
            "verb": "move",
            "disk": "Not enough free disk space to move the column.",
            "title": "Moving column...",
            "progress": "Moving the column...",
            "canceled": "Move column canceled.",
            "failed": "Could not move the column. The table was not changed.",
            "failed_prefix": "Could not move the column",
            "blocking": False,
        },
        "keep_columns": {
            "command": "Keep columns",
            "verb": "remove",
            "disk": "Not enough free disk space to keep only these columns.",
            "title": "Keeping columns...",
            "progress": "Keeping the columns...",
            "canceled": "Keep columns canceled.",
            "failed": "Could not keep the columns. The table was not changed.",
            "failed_prefix": "Could not keep the columns",
            "blocking": True,
        },
        "keep_top_rows": {
            "command": "Keep top rows",
            "verb": "keep",
            "disk": "Not enough free disk space to keep the top rows.",
            "title": "Keeping top rows...",
            "progress": "Keeping the top rows...",
            "canceled": "Keep top rows canceled.",
            "failed": "Could not keep the top rows. The table was not changed.",
            "failed_prefix": "Could not keep the top rows",
            "blocking": False,
        },
        "remove_top_rows": {
            "command": "Remove top rows",
            "verb": "remove",
            "disk": "Not enough free disk space to remove the top rows.",
            "title": "Removing top rows...",
            "progress": "Removing the top rows...",
            "canceled": "Remove top rows canceled.",
            "failed": "Could not remove the top rows. The table was not changed.",
            "failed_prefix": "Could not remove the top rows",
            "blocking": False,
        },
        "filter_rows": {
            "command": "Filter rows",
            "verb": "filter",
            "disk": "Not enough free disk space to filter the rows.",
            "title": "Filtering rows...",
            "progress": "Filtering the rows...",
            "canceled": "Filter rows canceled.",
            "failed": "Could not filter the rows. The table was not changed.",
            "failed_prefix": "Could not filter the rows",
            "blocking": False,
        },
        "convert_type": {
            "command": "Convert type",
            "verb": "convert",
            "disk": "Not enough free disk space to change the column type.",
            "title": "Changing column type...",
            "progress": "Changing the column type...",
            "canceled": "Convert type canceled.",
            "failed": "Could not change the column type. The table was not changed.",
            "failed_prefix": "Could not change the column type",
            "blocking": False,
        },
        "sort_rows": {
            "command": "Sort rows",
            "verb": "sort",
            "disk": "Not enough free disk space to sort the rows.",
            "title": "Sorting rows...",
            "progress": "Sorting the rows...",
            "canceled": "Sort rows canceled.",
            "failed": "Could not sort the rows. The table was not changed.",
            "failed_prefix": "Could not sort the rows",
            "blocking": False,
        },
        "remove_duplicates": {
            "command": "Remove duplicates",
            "verb": "remove",
            "disk": "Not enough free disk space to remove the duplicate rows.",
            "title": "Removing duplicate rows...",
            "progress": "Removing the duplicate rows...",
            "canceled": "Remove duplicates canceled.",
            "failed": "Could not remove the duplicate rows. The table was not changed.",
            "failed_prefix": "Could not remove the duplicate rows",
            "blocking": False,
        },
        "remove_blank_rows": {
            "command": "Remove blank rows",
            "verb": "remove",
            "disk": "Not enough free disk space to remove the blank rows.",
            "title": "Removing blank rows...",
            "progress": "Removing the blank rows...",
            "canceled": "Remove blank rows canceled.",
            "failed": "Could not remove the blank rows. The table was not changed.",
            "failed_prefix": "Could not remove the blank rows",
            "blocking": False,
        },
        "trim_text": {
            "command": "Trim text",
            "verb": "trim",
            "disk": "Not enough free disk space to trim the column.",
            "title": "Trimming column...",
            "progress": "Trimming the column...",
            "canceled": "Trim text canceled.",
            "failed": "Could not trim the column. The table was not changed.",
            "failed_prefix": "Could not trim the column",
            "blocking": False,
        },
        "clean_text": {
            "command": "Clean text",
            "verb": "clean",
            "disk": "Not enough free disk space to clean the column.",
            "title": "Cleaning column...",
            "progress": "Cleaning the column...",
            "canceled": "Clean text canceled.",
            "failed": "Could not clean the column. The table was not changed.",
            "failed_prefix": "Could not clean the column",
            "blocking": False,
        },
        "replace_value": {
            "command": "Replace values",
            "verb": "replace",
            "disk": "Not enough free disk space to replace the values.",
            "title": "Replacing values...",
            "progress": "Replacing the values...",
            "canceled": "Replace values canceled.",
            "failed": "Could not replace the values. The table was not changed.",
            "failed_prefix": "Could not replace the values",
            "blocking": False,
        },
    }

    # Steps that change which rows the table holds (the grid's quick filter can then hide every row).
    _ROW_CHANGING_STORE_KINDS = (
        "filter_rows", "remove_duplicates", "remove_blank_rows", "keep_top_rows", "remove_top_rows",
    )
    _ALREADY_TEXT_TEXT = "Column {column!r} is already text."
    _GRID_FILTER_STILL_ON_TEXT = "A grid filter is still on; use Clear filter on the filtered column to see all rows."

    # What a filter_rows step says in the status text, by operator.
    _FILTER_PHRASES = {
        "equals": "equals", "not_equals": "does not equal", "contains": "contains",
        "does_not_contain": "does not contain", "begins_with": "begins with",
        "does_not_begin_with": "does not begin with", "ends_with": "ends with",
        "does_not_end_with": "does not end with", "is_blank": "is blank", "is_not_blank": "is not blank",
        "is_null": "is null", "is_not_null": "is not null",
        "greater_than": "is greater than", "greater_than_or_equal": "is greater than or equal to",
        "less_than": "is less than", "less_than_or_equal": "is less than or equal to",
        "date_before": "is before", "date_after": "is after", "date_on_or_after": "is on or after",
        "date_on_or_before": "is on or before", "is_earliest": "is earliest", "is_latest": "is latest",
    }

    @Property(bool, notify=stateChanged)
    def canRemoveStoreColumn(self) -> bool:  # noqa: N802
        """True for the active table when it is a CSV table held in the large-data store (the grid menu shows the items)."""
        return getattr(self._active_store_candidate, "kind", "") == "csv"

    def _active_store_source_ref(self, kind: str) -> str | None:
        candidate = self._active_store_candidate
        if candidate is None:
            self._set_status(f"{self._STORE_STEP_KINDS[kind]['command']} is available only for large-data tables imported from CSV.")
            return None
        return str(candidate.source_id)

    @Slot(str, result=bool)
    def removeActiveStoreColumn(self, column: str) -> bool:  # noqa: N802
        """The grid header menu entry: Remove column on the table the grid shows."""
        source_ref = self._active_store_source_ref("remove_column")
        return False if source_ref is None else self.removeStoreColumn(source_ref, column)

    @Slot(str, str, result=bool)
    def convertActiveStoreColumnType(self, column: str, type: str) -> bool:  # noqa: N802, A002
        """The grid header menu entry: Convert to text on the table the grid shows."""
        source_ref = self._active_store_source_ref("convert_type")
        return False if source_ref is None else self.convertStoreColumnType(source_ref, column, type)

    @Slot(str, str, result=bool)
    def renameActiveStoreColumn(self, column: str, new_name: str) -> bool:  # noqa: N802
        """The grid header menu entry: Rename column on the table the grid shows."""
        source_ref = self._active_store_source_ref("rename_column")
        return False if source_ref is None else self.renameStoreColumn(source_ref, column, new_name)

    @Slot(str, str, result=bool)
    def duplicateActiveStoreColumn(self, column: str, new_name: str) -> bool:  # noqa: N802
        """The grid header menu entry: Duplicate column on the table the grid shows."""
        source_ref = self._active_store_source_ref("duplicate_column")
        return False if source_ref is None else self.duplicateStoreColumn(source_ref, column, new_name)

    @Slot(str, str, result=bool)
    def moveActiveStoreColumn(self, column: str, direction: str) -> bool:  # noqa: N802
        """The grid header menu entries: Move left and Move right on the table the grid shows."""
        source_ref = self._active_store_source_ref("reorder_columns")
        return False if source_ref is None else self.moveStoreColumn(source_ref, column, direction)

    def _store_free_space(self, directory: str) -> int:
        import shutil

        return shutil.disk_usage(directory).free

    @staticmethod
    def _store_converted_columns(store_record: dict[str, Any]) -> dict[str, str]:
        """The columns that hold converted cells, from the step log of ``store_record`` (an absent or malformed log
        gives an empty answer; a reload clears the log, so a reloaded table has none)."""
        from analytics_studio.store.derived_state import converted_columns

        derived = store_record.get("derived")
        return converted_columns(derived.get("steps")) if isinstance(derived, dict) else {}

    def _store_step_refusal(
        self,
        kind: str,
        source_ref: str,
        column: str,
        *,
        new_name: str | None = None,
        direction: str | None = None,
        columns: list[str] | None = None,
        count: Any = None,
        operator: str | None = None,
        value: str | None = None,
        replacement: str | None = None,
        type_name: str | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        """Return (source record, step, "") when the command may start, else (None, None, the refusal text)."""
        from analytics_studio.project import STORE_DERIVED_MAX_STEPS
        from analytics_studio.store import pq_plan
        from analytics_studio.store.derived_state import blocking_references
        from analytics_studio.store.pq_plan import PlanNeedsFacts, PlanRefusal, plan_step

        texts = self._STORE_STEP_KINDS[kind]
        command = texts["command"]
        sources = [s for s in self._project.get("data_sources", []) if isinstance(s, dict)]
        tables = [t for t in self._project.get("model", {}).get("tables", []) if isinstance(t, dict)]
        source = next((s for s in sources if s.get("id") == source_ref), None)
        if source is None:
            source = next(
                (s for s in sources if isinstance(s.get("store"), dict) and s["store"].get("table") == source_ref), None
            )
        if source is None:
            table = next((t for t in tables if t.get("name") == source_ref or t.get("id") == source_ref), None)
            if table is not None:
                source = next(
                    (s for s in sources if s.get("id") in (table.get("source_id"), table.get("id"))), None
                )
        if source is None:
            return None, None, "The table was not found."
        store_record = source.get("store")
        if not isinstance(store_record, dict):
            return None, None, f"{command} is available only for large-data tables imported from CSV."
        if source.get("kind") == "parquet" or store_record.get("source_arrow_types"):
            return None, None, f"{command} is not available for Parquet tables yet."
        if source.get("kind") != "csv":
            return None, None, f"{command} is available only for large-data tables imported from CSV."
        source_id = str(source["id"])
        candidate = self._active_store_candidate
        if (
            candidate is None
            or candidate.source_id != source_id
            or self._loaded_candidates.get(source_id) is not candidate
        ):
            return None, None, "Open the large-data table first."
        project_store = self._project_store
        if (
            self._large_import_job is not None
            or project_store is None
            or project_store.closed
            or project_store.busy
        ):
            return None, None, "The large-data store is busy. Try again in a moment."
        headers = [str(h) for h in store_record.get("headers", [])]
        removed_columns = [column]
        step: dict[str, Any]
        if kind in ("keep_top_rows", "remove_top_rows"):
            rows_wanted = self._parse_row_count(count)
            if rows_wanted is None:
                return None, None, "The number of rows must be a whole number."
            step = {"op": kind, "count": rows_wanted}
            refused = self._plan_store_step(
                plan_step, str(store_record["table"]), headers, step, row_count=candidate.row_count
            )
            if isinstance(refused, PlanRefusal):
                return None, None, refused.reason
            removed_columns = []
        elif kind == "keep_columns":
            wanted = [str(c) for c in columns] if isinstance(columns, (list, tuple)) else []
            step = {"op": "keep_columns", "columns": wanted}
            refused = plan_step(str(store_record["table"]), headers, step)
            if isinstance(refused, PlanRefusal):
                return None, None, refused.reason
            removed_columns = [h for h in headers if h not in set(wanted)]  # may be empty: the engine accepts a list that keeps every column
        elif kind in ("remove_duplicates", "remove_blank_rows"):
            step = {"op": kind}
            if kind == "remove_duplicates" and columns:
                step["columns"] = [str(c).strip() for c in columns]  # the engine strips each name
            refused = plan_step(str(store_record["table"]), headers, step)
            if isinstance(refused, PlanRefusal):
                return None, None, refused.reason
            if kind == "remove_duplicates":
                # Decimal spellings ("1.5" and "1.50") are one value for the engine and two texts for the store, so a
                # key that holds a converted decimal column is refused by name (the no-list form keys on every column).
                tracked = self._store_converted_columns(store_record)
                key = step.get("columns") or headers
                if any(tracked.get(name) == "decimal_number" for name in key):
                    return None, None, pq_plan.DEDUPE_CONVERTED_DECIMAL_TEXT
            removed_columns = []
        elif kind == "convert_type":
            # The plan runs first, even for a column that is not there: the engine's own step texts (a missing column,
            # an empty name, a bad type) are the answer, then the named refusal of a type the store cannot convert to.
            step = {"op": "convert_type", "column": column, "type": str(type_name if type_name is not None else "")}
            refused = plan_step(str(store_record["table"]), headers, step)
            # The five types answer "needs facts" (a PlanRefusal subclass): no refusal here, the job reads the facts.
            if not isinstance(refused, PlanNeedsFacts) and isinstance(refused, PlanRefusal):
                return None, None, refused.reason
            if column in self._store_converted_columns(store_record):
                return None, None, pq_plan.CONVERT_ALREADY_CONVERTED_TEXT
            if step["type"] == "text" and str(candidate.model_types.get(column, "text")) == "text":
                return None, None, self._ALREADY_TEXT_TEXT.format(column=column)
            removed_columns = []
        elif column not in headers:
            return None, None, f"Column {column!r} does not exist."
        elif kind in ("filter_rows", "trim_text", "clean_text", "replace_value", "sort_rows"):
            type_refusal = self._store_value_step_type_refusal(
                kind, column, candidate, operator, value, tracked_type=self._store_converted_columns(store_record).get(column)
            )
            if type_refusal:
                return None, None, type_refusal
            if kind == "sort_rows":
                # The engine decides numeric or text order from the CONTENT of the column (facts read in the job), so a
                # sort is allowed on every model type; the plan checks the direction's spelling.
                step = {"op": kind, "column": column, "direction": str(direction)}
            elif kind == "filter_rows":
                step = {"op": kind, "column": column, "operator": str(operator), "value": str(value if value is not None else "")}
            elif kind == "replace_value":
                step = {"op": kind, "column": column, "value": str(value if value is not None else ""),
                        "replacement": str(replacement if replacement is not None else "")}
            else:
                step = {"op": kind, "column": column}
            refused = plan_step(str(store_record["table"]), headers, step)
            # A numeric filter or a sort answers "needs facts" (a PlanRefusal subclass): that is no refusal, the job reads
            # the facts and plans again. The subclass test must come BEFORE the refusal test.
            if not isinstance(refused, PlanNeedsFacts) and isinstance(refused, PlanRefusal):
                return None, None, refused.reason
            if kind == "filter_rows" and operator in pq_plan.NUMERIC_FILTER_OPERATORS:
                # The engine raises for a number comparison on a converted date, datetime or true/false column (its text
                # names the typed Python value); the store would read the cell text, so the step is refused by name.
                tracked_type = self._store_converted_columns(store_record).get(column)
                if tracked_type in ("date", "datetime", "boolean"):
                    return None, None, pq_plan.NUMERIC_FILTER_CONVERTED_TEXT
            removed_columns = []
        elif kind == "remove_column":
            if len(headers) == 1:
                return None, None, "Cannot remove the last column from a table."
            step = {"op": "remove_column", "column": column}
        elif kind in ("rename_column", "duplicate_column"):
            stripped = str(new_name if new_name is not None else "").strip()
            if kind == "rename_column" and stripped == column:
                return None, None, f"The column is already named {column!r}."
            step = {"op": kind, "column": column, "new_name": stripped}
            refused = plan_step(str(store_record["table"]), headers, step)
            if isinstance(refused, PlanRefusal):
                return None, None, refused.reason
        else:
            if len(headers) == 1:
                return None, None, "Cannot move the only column of a table."
            position = headers.index(column)
            if direction == "left":
                if position == 0:
                    return None, None, f"Column {column!r} is already the first column."
                headers[position - 1], headers[position] = headers[position], headers[position - 1]
            else:
                if position == len(headers) - 1:
                    return None, None, f"Column {column!r} is already the last column."
                headers[position + 1], headers[position] = headers[position], headers[position + 1]
            step = {"op": "reorder_columns", "columns": headers}
            refused = plan_step(str(store_record["table"]), [str(h) for h in store_record.get("headers", [])], step)
            if isinstance(refused, PlanRefusal):
                return None, None, refused.reason
        derived = store_record.get("derived")
        step_count = len(derived.get("steps", [])) if isinstance(derived, dict) else 0
        if kind == "reorder_columns" and self._move_replaces_last_step(source_id, store_record, column):
            step_count -= 1  # the move takes the place of the move before it, so it uses no new step
        if step_count + 1 > STORE_DERIVED_MAX_STEPS:
            return None, None, (
                f"This table already has {STORE_DERIVED_MAX_STEPS} Power Query steps, the most a table can keep. "
                "Import the table again to start over."
            )
        try:
            data_file_path = project_store.path
            check_dir = os.path.dirname(os.path.abspath(data_file_path))
            while check_dir and not os.path.exists(check_dir):
                parent = os.path.dirname(check_dir)
                if parent == check_dir:
                    break
                check_dir = parent
            current_data_size = os.path.getsize(data_file_path) if os.path.exists(data_file_path) else 0
            if self._store_free_space(check_dir) < current_data_size * 1.1:
                return None, None, texts["disk"]
        except OSError as exc:
            logger.warning("Could not check disk usage: %s", exc)
        if texts["blocking"]:
            blocking = blocking_references(self._project, source_id, removed_columns)
            if blocking:
                first = blocking[0]
                more = f" (and {len(blocking) - 1} more place{'s' if len(blocking) > 2 else ''})" if len(blocking) > 1 else ""
                return None, None, f"Cannot {texts['verb']} {first.detail}: it is still used by {first.location}{more}."
        return source, step, ""

    # Filter operators that compare the cell with a value: on a number or date column the grid compares by value
    # ("5" equals "5.0"), the store compares the text, so they are refused there until the typed-column slice.
    _VALUE_COMPARING_FILTER_OPERATORS = (
        "equals", "not_equals", "contains", "does_not_contain", "begins_with", "does_not_begin_with",
        "ends_with", "does_not_end_with",
    )
    _LABEL_VALUE_LIMIT = 60

    @classmethod
    def _label_text(cls, value: Any) -> str:
        """A step value as the status text and the undo label show it: at most 60 characters, then an ellipsis."""
        text = str(value)
        return text if len(text) <= cls._LABEL_VALUE_LIMIT else text[: cls._LABEL_VALUE_LIMIT] + "\u2026"

    def _store_value_step_type_refusal(
        self, kind: str, column: str, candidate: Any, operator: str | None = None, value: str | None = None,
        tracked_type: str | None = None,
    ) -> str:
        """The refusal text of a value step that is not safe on this column's model type, or "".

        Clean Text on a column that is not text: the engine's own text (read from the engine's type walk, which the
        plan does not run because it knows no types). Trim Text and Replace Values on a column that is not text: refused
        by name for now, because the result can change the type the column would be read as. Filter rows keeps every type;
        its value-comparing text operators are refused by name on a column that is not text (is_blank, is_not_blank,
        is_null and is_not_null do not depend on the type and stay allowed); the four numeric operators are allowed
        on every type; the six date operators follow the engine's own type rule (a text-typed column is refused with
        the engine's text, a number or date column passes).
        """
        if kind == "filter_rows":
            from analytics_studio.store.pq_plan import DATE_FILTER_OPERATORS, NUMERIC_FILTER_OPERATORS

            if operator in DATE_FILTER_OPERATORS:
                # The engine refuses a date filter on a column it knows as text, in its own type walk (which runs after
                # the step's own validation, so a bad value shows the engine's value text first). Same function, same
                # text, on the store table's model type.
                from analytics_studio import transformations as engine

                step = {"op": "filter_rows", "column": column, "operator": str(operator),
                        "value": str(value if value is not None else "")}
                try:
                    # (the small-table path calls it with the table's headers and column types, as here)
                    engine.column_types_after_steps(
                        [str(h) for h in candidate.headers], [step],
                        initial_types={str(h): str(t) for h, t in candidate.model_types.items()},
                    )
                except engine.TransformationError as exc:
                    return str(exc)
                return ""

            if operator in NUMERIC_FILTER_OPERATORS:
                # The four numeric comparisons are allowed on every model type, text included: the engine decides
                # from the CONTENT of the column (facts read in the job), not from the model type.
                return ""
            if operator not in self._VALUE_COMPARING_FILTER_OPERATORS:
                return ""
            # TASK 67 W1: the model type can say text for a column the step log converted to a non-text type (an edited
            # or inconsistent saved file), so the tracker decides too; the same sentence is given for either.
            if str(candidate.model_types.get(column, "text")) == "text" and tracked_type in (None, "text"):
                return ""
            return (
                f"Filter rows with the operator {operator!r} on a column that is not text is coming later. "
                f"Column {column!r} is not a text column."
            )
        if kind not in ("clean_text", "trim_text", "replace_value"):
            return ""
        column_type = str(candidate.model_types.get(column, "text"))
        if column_type == "text":
            return ""
        if kind == "clean_text":
            from analytics_studio import transformations as engine

            try:
                engine.column_types_after_steps(
                    [column], [{"op": "clean_text", "column": column}], initial_types={column: column_type}
                )
            except engine.TransformationError as exc:
                return str(exc)
            return "Clean Text requires a text-typed column."  # the engine accepted it: keep the refusal anyway
        command = self._STORE_STEP_KINDS[kind]["command"]
        return f"{command} on a column that is not text is coming later. Column {column!r} is not a text column."

    @Slot(str, str, str, str, result=bool)
    def filterStoreRows(self, source_ref: str, column: str, operator: str, value: str) -> bool:  # noqa: N802
        """Keep the rows of a store-backed CSV table whose ``column`` matches the text filter ``operator`` / ``value``."""
        return self._run_store_step(
            "filter_rows", str(source_ref), str(column), operator=str(operator), value=str(value)
        )

    @Slot(str, str, str, result=bool)
    def sortStoreRows(self, source_ref: str, column: str, direction: str) -> bool:  # noqa: N802
        """Sort the rows of a store-backed CSV table by ``column`` for good (a step): ``direction`` is "asc" or "desc"."""
        return self._run_store_step("sort_rows", str(source_ref), str(column), direction=str(direction))

    @Slot(str, str, str, result=bool)
    def convertStoreColumnType(self, source_ref: str, column: str, type: str) -> bool:  # noqa: N802, A002
        """Change the model type of one column of a store-backed CSV table for good (a step). Only ``"text"`` is
        available: the cells keep their text, only the column's type changes."""
        return self._run_store_step("convert_type", str(source_ref), str(column), type_name=str(type))

    @Slot(str, "QVariantList", result=bool)
    def removeStoreDuplicates(self, source_ref: str, columns: Any) -> bool:  # noqa: N802
        """Remove the duplicate rows of a store-backed CSV table (an empty list or None: all columns are the key)."""
        listed = [str(c) for c in columns] if isinstance(columns, (list, tuple)) else None
        return self._run_store_step("remove_duplicates", str(source_ref), "", columns=listed)

    @Slot(str, result=bool)
    def removeStoreBlankRows(self, source_ref: str) -> bool:  # noqa: N802
        """Remove the rows of a store-backed CSV table whose every cell is empty."""
        return self._run_store_step("remove_blank_rows", str(source_ref), "")

    @Slot(str, str, result=bool)
    def trimStoreColumn(self, source_ref: str, column: str) -> bool:  # noqa: N802
        """Trim the spaces at both ends of every cell of one column of a store-backed CSV table."""
        return self._run_store_step("trim_text", str(source_ref), str(column))

    @Slot(str, str, result=bool)
    def cleanStoreColumn(self, source_ref: str, column: str) -> bool:  # noqa: N802
        """Remove the control characters from every cell of one column of a store-backed CSV table."""
        return self._run_store_step("clean_text", str(source_ref), str(column))

    @Slot(str, str, str, str, result=bool)
    def replaceStoreValue(self, source_ref: str, column: str, search: str, replacement: str) -> bool:  # noqa: N802
        """Replace the cells of one column that equal ``search`` by ``replacement`` (whole cell, case sensitive)."""
        return self._run_store_step(
            "replace_value", str(source_ref), str(column), value=str(search), replacement=str(replacement)
        )

    @Slot(str, str, result=bool)
    def removeStoreColumn(self, source_ref: str, column: str) -> bool:  # noqa: N802
        """Remove one column of a store-backed CSV table. The result text is in the status message."""
        return self._run_store_step("remove_column", str(source_ref), str(column))

    @Slot(str, str, str, result=bool)
    def renameStoreColumn(self, source_ref: str, column: str, new_name: str) -> bool:  # noqa: N802
        """Rename one column of a store-backed CSV table. The result text is in the status message."""
        return self._run_store_step("rename_column", str(source_ref), str(column), new_name=str(new_name))

    @Slot(str, str, str, result=bool)
    def duplicateStoreColumn(self, source_ref: str, column: str, new_name: str) -> bool:  # noqa: N802
        """Append a copy of one column of a store-backed CSV table under a new name."""
        return self._run_store_step("duplicate_column", str(source_ref), str(column), new_name=str(new_name))

    @Slot(str, str, str, result=bool)
    def moveStoreColumn(self, source_ref: str, column: str, direction: str) -> bool:  # noqa: N802
        """Move one column of a store-backed CSV table one place "left" or "right"."""
        if direction not in ("left", "right"):
            self._set_status("Move column needs the direction left or right.")
            return False
        return self._run_store_step("reorder_columns", str(source_ref), str(column), direction=str(direction))

    @Slot(str, "QVariantList", result=bool)
    def keepStoreColumns(self, source_ref: str, columns: Any) -> bool:  # noqa: N802
        """Keep only the listed columns of a store-backed CSV table (they stay in the table's own order)."""
        listed = [str(c) for c in columns] if isinstance(columns, (list, tuple)) else None
        return self._run_store_step("keep_columns", str(source_ref), "", columns=listed)

    @Slot(result=int)
    def storeRowLimit(self) -> int:  # noqa: N802
        """The most rows a large-data table can hold (the largest count Keep top rows and Remove top rows accept)."""
        from analytics_studio.store.pq_plan import STORE_MAX_ROWS

        return STORE_MAX_ROWS

    @Slot(str, "QVariant", result=bool)
    def keepTopStoreRows(self, source_ref: str, count: Any) -> bool:  # noqa: N802
        """Keep only the first ``count`` rows of a store-backed CSV table."""
        return self._run_store_step("keep_top_rows", str(source_ref), "", count=count)

    @Slot(str, "QVariant", result=bool)
    def removeTopStoreRows(self, source_ref: str, count: Any) -> bool:  # noqa: N802
        """Remove the first ``count`` rows of a store-backed CSV table."""
        return self._run_store_step("remove_top_rows", str(source_ref), "", count=count)

    @Slot(str, result=bool)
    def keepOnlyActiveStoreColumn(self, column: str) -> bool:  # noqa: N802
        """The grid header menu entry: Keep only this column on the table the grid shows."""
        source_ref = self._active_store_source_ref("keep_columns")
        return False if source_ref is None else self.keepStoreColumns(source_ref, [column])

    @Slot("QVariant", result=bool)
    def keepTopActiveStoreRows(self, count: Any) -> bool:  # noqa: N802
        """The grid menu entry: Keep top rows on the table the grid shows."""
        source_ref = self._active_store_source_ref("keep_top_rows")
        return False if source_ref is None else self.keepTopStoreRows(source_ref, count)

    @Slot("QVariant", result=bool)
    def removeTopActiveStoreRows(self, count: Any) -> bool:  # noqa: N802
        """The grid menu entry: Remove top rows on the table the grid shows."""
        source_ref = self._active_store_source_ref("remove_top_rows")
        return False if source_ref is None else self.removeTopStoreRows(source_ref, count)

    @Slot(result="QVariantList")
    def storeFilterOperators(self) -> list[dict[str, Any]]:  # noqa: N802
        """The operators of Filter rows in menu order: the twelve text operators, then the four numeric ones as a second
        group, then the six date ones as a third. Each entry: engine name, plain label, whether a value is typed, its group and whether it starts a group
        after the first (the dialog draws a divider there)."""
        from analytics_studio.project import STORE_FILTER_OPERATORS_WITHOUT_VALUE
        from analytics_studio.store.pq_plan import (
            DATE_FILTER_OPERATORS,
            NUMERIC_FILTER_OPERATORS,
            TEXT_FILTER_OPERATORS,
        )

        entries: list[dict[str, Any]] = []
        for group, names in (
            ("text", TEXT_FILTER_OPERATORS), ("number", NUMERIC_FILTER_OPERATORS), ("date", DATE_FILTER_OPERATORS)
        ):
            for position, name in enumerate(names):
                entries.append({
                    "name": name,
                    "label": self._FILTER_PHRASES[name],
                    "takesValue": name not in STORE_FILTER_OPERATORS_WITHOUT_VALUE,
                    "group": group,
                    "startsGroup": position == 0 and group != "text",
                })
        return entries

    @Slot(str, str, str, result=bool)
    def filterActiveStoreRows(self, column: str, operator: str, value: str) -> bool:  # noqa: N802
        """The grid header menu entry: Filter rows on the table the grid shows."""
        source_ref = self._active_store_source_ref("filter_rows")
        return False if source_ref is None else self.filterStoreRows(source_ref, column, operator, value)

    @Slot(str, str, result=bool)
    def sortActiveStoreRows(self, column: str, direction: str) -> bool:  # noqa: N802
        """The grid header menu entry: Sort rows (permanent step) on the table the grid shows."""
        source_ref = self._active_store_source_ref("sort_rows")
        return False if source_ref is None else self.sortStoreRows(source_ref, column, direction)

    @Slot("QVariantList", result=bool)
    def removeDuplicatesActiveStoreRows(self, columns: Any) -> bool:  # noqa: N802
        """The grid header menu entries: Remove duplicates (an empty list: every column) on the table the grid shows."""
        source_ref = self._active_store_source_ref("remove_duplicates")
        return False if source_ref is None else self.removeStoreDuplicates(source_ref, columns)

    @Slot(result=bool)
    def removeBlankActiveStoreRows(self) -> bool:  # noqa: N802
        """The grid header menu entry: Remove blank rows on the table the grid shows."""
        source_ref = self._active_store_source_ref("remove_blank_rows")
        return False if source_ref is None else self.removeStoreBlankRows(source_ref)

    @Slot(str, result=bool)
    def trimActiveStoreColumn(self, column: str) -> bool:  # noqa: N802
        """The grid header menu entry: Trim text on the table the grid shows."""
        source_ref = self._active_store_source_ref("trim_text")
        return False if source_ref is None else self.trimStoreColumn(source_ref, column)

    @Slot(str, result=bool)
    def cleanActiveStoreColumn(self, column: str) -> bool:  # noqa: N802
        """The grid header menu entry: Clean text on the table the grid shows."""
        source_ref = self._active_store_source_ref("clean_text")
        return False if source_ref is None else self.cleanStoreColumn(source_ref, column)

    @Slot(str, str, str, result=bool)
    def replaceActiveStoreValue(self, column: str, search: str, replacement: str) -> bool:  # noqa: N802
        """The grid dialog: Replace values on the table the grid shows."""
        source_ref = self._active_store_source_ref("replace_value")
        return False if source_ref is None else self.replaceStoreValue(source_ref, column, search, replacement)

    # P2: the regional hint, built once for the success note and the all-fail refusal. Only the types where culture
    # forms matter get it (True/False has none).
    REGIONAL_CLAUSE = (
        " (forms that depend on a regional setting, such as 1,000 or 05/01/2026, are not converted yet)"
    )
    REGIONAL_TYPES = ("whole_number", "decimal_number", "date", "datetime")

    @classmethod
    def _regional_clause(cls, type_name: str) -> str:
        """The regional hint for a type id ("" for a type without culture forms)."""
        return cls.REGIONAL_CLAUSE if type_name in cls.REGIONAL_TYPES else ""

    @classmethod
    def _none_converts_text(cls, values: int, type_name: str) -> str:
        """The all-fail refusal (P1 item 2, P2 items 1 and 2): singular for one value."""
        from analytics_studio.store.pq_plan import convert_type_label

        label = convert_type_label(type_name)
        clause = cls._regional_clause(type_name)
        if values == 1:
            return f"The only value in this column cannot be converted to {label}{clause}."
        return f"None of the {values:,} values in this column can be converted to {label}{clause}."

    @staticmethod
    def _counted(number: int, noun: str) -> str:
        """"1 row", "2 rows", "1,000 rows": the number with its thousands separator and the noun in the right number."""
        return f"{number:,} {noun}{'' if number == 1 else 's'}"

    @staticmethod
    def _plan_store_step(planner: Any, table: str, headers: list[str], step: dict[str, Any], *, row_count: int) -> Any:
        """Plan one step on a store table. Keep top rows and Remove top rows are ALWAYS planned against the store's row
        limit (``STORE_MAX_ROWS``) and the table's row count, so a negative or non-integer count is refused with the
        store's limit text as well; every other step is planned with the engine's rules."""
        from analytics_studio.store.pq_plan import STORE_MAX_ROWS

        if step.get("op") in ("keep_top_rows", "remove_top_rows"):
            return planner(table, headers, step, max_count=STORE_MAX_ROWS, row_count=row_count)
        return planner(table, headers, step)

    @staticmethod
    def _parse_row_count(value: Any) -> int | None:
        """A whole number from an int, an integral float or text of digits; None for anything else (a bool included)."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value) if value.is_integer() else None
        if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
            return int(value.strip())
        return None

    def _move_replaces_last_step(self, source_id: str, store_record: dict[str, Any], column: str) -> bool:
        """True when the last recorded step is the move of ``column`` that made the table as it is now.

        A move after it then takes the place of that step (one reorder that ends in the same column order), so a run of
        clicks on one column does not use a step each. Only a move this window just made counts: the marker is cleared
        by every other command and when the store closes.
        """
        marker = self._store_last_move
        derived = store_record.get("derived")
        steps = derived.get("steps") if isinstance(derived, dict) else None
        if marker != (source_id, str(store_record.get("table")), column) or not steps:
            return False
        last = steps[-1]
        return last.get("op") == "reorder_columns" and last.get("columns") == list(store_record.get("headers", []))

    @staticmethod
    def _store_step_model_types(step: dict[str, Any], previous: dict[str, str], out_headers: list[str]) -> dict[str, str]:
        """Model type per output header: each column keeps the type of the column it came from (a rename keeps the old
        column's type, a duplicate copies the source column's type). The value steps keep every type too: the row steps
        only drop rows, and Trim Text, Clean Text and Replace Values are accepted only on text columns (the controller
        refuses them on any other type before planning), so a text column stays text."""
        origin = {h: h for h in out_headers}
        if step["op"] in ("rename_column", "duplicate_column"):
            origin[step["new_name"]] = step["column"]
        types = {h: previous.get(origin[h], "text") for h in out_headers}
        if step["op"] == "convert_type":
            from analytics_studio.transformations import canonical_column_type

            types[step["column"]] = canonical_column_type(step["type"])
        return types

    def _run_store_step(
        self,
        kind: str,
        source_ref: str,
        column: str,
        *,
        new_name: str | None = None,
        direction: str | None = None,
        columns: list[str] | None = None,
        count: Any = None,
        operator: str | None = None,
        value: str | None = None,
        replacement: str | None = None,
        type_name: str | None = None,
    ) -> bool:
        from PySide6.QtCore import QThreadPool, Qt
        from PySide6.QtWidgets import QProgressDialog
        from analytics_studio.store.base import StoreError
        from analytics_studio.store.derived_state import next_derived_table_name
        from analytics_studio.store.jobs import ProgressDialogBinder, StoreJob
        from analytics_studio.store.pq_plan import PlanNeedsFacts, PlanRefusal, plan_step

        texts = self._STORE_STEP_KINDS[kind]
        source, step, refusal = self._store_step_refusal(
            kind, source_ref, column, new_name=new_name, direction=direction, columns=columns, count=count,
            operator=operator, value=value, replacement=replacement, type_name=type_name,
        )
        if source is None or step is None:
            self._set_status(refusal)
            return False
        project_store = self._project_store
        assert project_store is not None
        source_id = str(source["id"])
        candidate = self._active_store_candidate
        assert candidate is not None
        store_record = source["store"]
        previous_table = str(store_record["table"])
        generation = int(store_record.get("generation", 1) or 1)
        previous_types = dict(candidate.model_types)
        collapse = kind == "reorder_columns" and self._move_replaces_last_step(source_id, store_record, column)

        def fn(store, cancel, progress):
            from analytics_studio.store import stats as store_stats

            def report(message: str) -> None:
                if progress is not None:
                    progress(message, 0, 0)

            if step["op"] == "sort_rows":
                # The text order and the order of empty cells depend on two connection settings: refuse before any
                # query that depends on them (same connection and lease as the facts query and the CTAS).
                self._require_default_text_order(store)
            headers = [name for name, _ in store.columns(previous_table)]
            plan = self._plan_store_step(
                plan_step, previous_table, headers, step, row_count=store.row_count(previous_table)
            )
            # Plan 13.11 (option B): the cells a convert turns into NULL (P1: a count, not a flag), and the non-empty
            # cells of the column (the count the note is about).
            lost_cells = 0
            values_count = 0
            if isinstance(plan, PlanNeedsFacts):
                # A numeric or date filter, or a sort: read the facts of the PREVIOUS table (immutable, the table the
                # new one is built from, under this job's lease), then plan again. Facts are never stored in the step.
                report(texts["progress"])
                if plan.kind == "date_column":
                    facts = self._read_date_facts(store, cancel, plan)
                elif plan.kind == "numeric_column":
                    facts = self._read_numeric_facts(store, cancel, plan)
                elif plan.kind == "convert_column":
                    facts = self._read_convert_facts(store, cancel, plan)
                else:
                    raise StoreError(f"The store does not know the column facts {plan.kind!r}. The table was not changed.")
                plan = plan_step(previous_table, headers, step, facts=facts)
                if not isinstance(plan, PlanRefusal) and step["op"] == "convert_type":
                    values_count = facts.non_empty
                    if facts.non_empty > 0 and facts.safe_ok == 0:
                        # P1 item 2: every non-blank value would become NULL: refused before anything is written
                        raise StoreError(
                            StudioController._none_converts_text(facts.non_empty, step["type"])
                        )
                    lost_cells = facts.non_empty - facts.safe_ok
            if isinstance(plan, PlanRefusal):
                # Reaches the user through the failed signal (the status line); no table exists yet.
                raise StoreError(plan.reason)
            new_table = next_derived_table_name(source_id, store.table_names(), generation=generation)
            try:
                report(texts["progress"])
                store.create_table_as_select(
                    new_table, plan.select_sql, expected_headers=plan.out_headers, cancel_event=cancel
                )
                physical_types = [stored for _, stored in store.columns(new_table)]
                model_types = self._store_step_model_types(step, previous_types, list(plan.out_headers))
                row_count = store.row_count(new_table)
                stats = store_stats.compute_table_stats(
                    store,
                    new_table,
                    [model_types[h] for h in plan.out_headers],
                    cancel_event=cancel,
                    progress=report,
                )
            except BaseException as exc:
                try:
                    if store.has_table(new_table):
                        store.drop_table(new_table)
                except Exception as drop_exc:
                    exc.add_note(f"The new table could not be removed: {drop_exc}")
                raise
            return {
                "kind": kind,
                "source_id": source_id,
                "column": column,
                "new_name": step.get("new_name"),
                "direction": direction,
                "collapse": collapse,
                "step": step,
                "previous_table": previous_table,
                "table": new_table,
                "headers": list(plan.out_headers),
                "physical_types": physical_types,
                "model_types": model_types,
                "row_count": row_count,
                "stats": stats,
                "lost_cells": lost_cells,
                "values_count": values_count,
            }

        job = StoreJob(project_store, fn, title=texts["title"])
        dialog = QProgressDialog(texts["progress"], "Cancel", 0, 0)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        binder = ProgressDialogBinder(job, dialog)

        self._large_import_job = job
        self._large_import_binder = binder
        self._large_import_dialog = dialog
        self._large_import_path = None
        self._large_import_project_store = project_store
        self._large_import_created_store = False
        self._large_import_is_reload = False
        self._store_column_ctx = {"kind": kind, "source_id": source_id, "column": column}

        def release() -> None:
            self._discard_progress_dialog(self._large_import_dialog)
            self._large_import_job = None
            self._large_import_binder = None
            self._large_import_dialog = None
            self._large_import_project_store = None
            self._store_column_ctx = None

        try:
            job.signals.finished.connect(self._on_store_column_finished)
            job.signals.failed.connect(self._on_store_column_failed)
            job.signals.canceled.connect(self._on_store_column_canceled)
            job.signals.done.connect(self._on_store_column_done)

            self._cancel_store_requests_for_job()  # a read lease would make job() refuse; the report is refreshed when the job ends
            with project_store.commit_pending():
                project_store.request_cancel_readers()
                if not project_store.wait_for_readers(self._STORE_COLUMN_WAIT_S):
                    release()
                    self._set_status("The large-data store is busy. Try again in a moment.")
                    self._refresh_store_after_job()
                    return False
                job.start(QThreadPool.globalInstance())
        except StoreError as exc:
            release()
            self._set_status(str(exc))
            self._refresh_store_after_job()
            return False
        except BaseException:
            release()  # any other failure to start: no modal dialog or job may stay behind (commit_pending is cleared by its context manager)
            self._refresh_after_failed_store_start()
            raise
        return True

    _TEXT_ORDER_REFUSAL = (
        "Sort rows needs the store's default text order, but this store is set to collation {collation!r} and "
        "order {order!r}. The table was not changed."
    )

    @classmethod
    def _require_default_text_order(cls, store: Any) -> None:
        """Raise StoreError unless the store connection orders text the default way (``default_collation`` empty =
        code-point order, ``default_order`` ASC). Worker thread, under the job's lease. The check is per job, not per
        connection open, and only the sort uses it so far (the equality-based facts and the other filters do not)."""
        from analytics_studio.store.base import StoreError

        rows = store.execute("SELECT current_setting('default_collation'), current_setting('default_order')")
        collation, order = (str(rows[0][0]), str(rows[0][1])) if rows else ("?", "?")
        # DuckDB reports its own default as "ascending" and a value set with SET default_order='asc' as "ASC".
        if collation != "" or order.lower() not in ("asc", "ascending"):
            raise StoreError(cls._TEXT_ORDER_REFUSAL.format(collation=collation, order=order.lower()))

    @staticmethod
    def _read_numeric_facts(store: Any, cancel: Any, needs: Any) -> Any:
        """Run the facts queries of a numeric filter on the table ``needs`` names (worker thread, under the job's lease).

        ``store.execute`` has no cancel of its own, so a watcher thread interrupts the store's connection as soon as
        ``cancel`` is set (the same watcher the CREATE TABLE AS SELECT has). A query that stops because of the
        interrupt, or any error once cancel is set, is a cancel.
        """
        from analytics_studio.file_import import ImportCancelledError
        from analytics_studio.store import pq_facts

        if cancel.is_set():
            raise ImportCancelledError("Operation canceled.")
        query = pq_facts.numeric_facts_query(needs.table, needs.column)
        stop = threading.Event()

        def watch() -> None:
            while not stop.is_set():
                if cancel.is_set():
                    store.interrupt()
                    break
                stop.wait(0.01)

        def odd_cells() -> Any:
            # The reader never looks past RUN_CAP + 1 of these cells (it stops at the first cell that is no number, or
            # when the run of unusual forms goes over the cap), so the query asks for no more. It runs on the store's
            # own connection, which the watcher can interrupt (a streaming cursor is a connection of its own).
            return store.execute(f"{query.odd_sql} LIMIT {pq_facts.RUN_CAP + 1}")

        watcher = threading.Thread(target=watch, name="facts-cancel-watch", daemon=True)
        watcher.start()
        try:
            counts = store.execute(query.counts_sql)
            return query.read(counts, odd_cells, run_cap=pq_facts.RUN_CAP)
        except ImportCancelledError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise ImportCancelledError("Operation canceled.") from exc
            raise
        finally:
            stop.set()
            watcher.join(5)

    @staticmethod
    def _read_date_facts(store: Any, cancel: Any, needs: Any) -> Any:
        """Run the date facts queries of a date filter on the table ``needs`` names (worker thread, under the job's
        lease): the three counts, then the unusual cells in ``__rn`` order with ``LIMIT cap + 1``.

        Same watcher as the numeric facts (``store.execute`` has no cancel of its own). The cancel flag is also given to
        the reader, which checks it before every cell, so a long loop over many unusual cells stops too. A query or
        loop that stops because of the flag, or any error once it is set, is a cancel.
        """
        from analytics_studio.file_import import ImportCancelledError
        from analytics_studio.store import pq_facts

        if cancel.is_set():
            raise ImportCancelledError("Operation canceled.")
        query = pq_facts.date_facts_query(needs.table, needs.column)
        stop = threading.Event()

        def watch() -> None:
            while not stop.is_set():
                if cancel.is_set():
                    store.interrupt()
                    break
                stop.wait(0.01)

        def odd_cells() -> Any:
            # The reader never looks past DATE_RUN_CAP + 1 of these cells, so the query asks for no more.
            return store.execute(f"{query.odd_sql} LIMIT {pq_facts.DATE_RUN_CAP + 1}")

        watcher = threading.Thread(target=watch, name="facts-cancel-watch", daemon=True)
        watcher.start()
        try:
            counts = store.execute(query.counts_sql)
            return query.read(counts, odd_cells, run_cap=pq_facts.DATE_RUN_CAP, cancel=cancel)
        except ImportCancelledError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise ImportCancelledError("Operation canceled.") from exc
            raise
        finally:
            stop.set()
            watcher.join(5)

    @staticmethod
    def _read_convert_facts(store: Any, cancel: Any, needs: Any) -> Any:
        """Run the convert facts queries of a convert_type on the table ``needs`` names (worker thread, under the job's
        lease): the counts, then the distinct odd cells with ``LIMIT cap + 1``.

        Same watcher as the date facts (``store.execute`` has no cancel of its own): it interrupts the store's
        connection as soon as ``cancel`` is set, around both queries. The cancel flag is also given to the reader, which
        checks it before every cell. A query or loop that stops because of the flag, or any error once it is set, is a
        cancel.
        """
        from analytics_studio.file_import import ImportCancelledError
        from analytics_studio.store import pq_facts

        if cancel.is_set():
            raise ImportCancelledError("Operation canceled.")
        query = pq_facts.convert_facts_query(needs.table, needs.column, needs.target)
        stop = threading.Event()

        def watch() -> None:
            while not stop.is_set():
                if cancel.is_set():
                    store.interrupt()
                    break
                stop.wait(0.01)

        def odd_cells() -> Any:
            # The reader never looks past CONVERT_RUN_CAP + 1 of these cells, so the query asks for no more.
            return store.execute(f"{query.odd_sql} LIMIT {pq_facts.CONVERT_RUN_CAP + 1}")

        watcher = threading.Thread(target=watch, name="facts-cancel-watch", daemon=True)
        watcher.start()
        try:
            counts = store.execute(query.counts_sql)
            return query.read(counts, odd_cells, run_cap=pq_facts.CONVERT_RUN_CAP, cancel=cancel)
        except ImportCancelledError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise ImportCancelledError("Operation canceled.") from exc
            raise
        finally:
            stop.set()
            watcher.join(5)

    def _on_store_column_finished(self, result: Any) -> None:
        store = self._large_import_project_store
        ok = False
        if store is not None:
            try:
                ok = self._commit_store_step(result, store)
            except Exception as exc:
                logger.warning("Store column command could not be completed: %s", exc, exc_info=True)
                self._set_status(self._STORE_STEP_KINDS[result["kind"]]["failed"])
        if not ok and store is not None:
            self._drop_orphan_table(store, result["table"])

    def _on_store_column_failed(self, message: str) -> None:
        self._set_status(message)

    def _on_store_column_canceled(self) -> None:
        kind = (self._store_column_ctx or {}).get("kind", "remove_column")
        self._set_status(self._STORE_STEP_KINDS[kind]["canceled"])

    def _on_store_column_done(self) -> None:
        self._store_column_ctx = None
        self._on_large_import_done()

    @staticmethod
    def _remap_after_convert(project: dict[str, Any], source_id: str, column: str, new_type: str) -> dict[str, Any]:
        """Return a copy of the project where ``column`` has the model type ``new_type`` in BOTH places that keep it for
        this table: the store record's ``column_types`` and the ``column_types`` of the model table(s) that read the
        source (the name is matched exactly: the store tells headers apart by ASCII case only). A table that lists no
        type for the column gets the entry. Dependent queries keep their own types: a query types its own result."""
        result = deepcopy(project)
        holders: list[dict[str, Any]] = []
        for source in result.get("data_sources", []):
            if isinstance(source, dict) and source.get("id") == source_id and isinstance(source.get("store"), dict):
                holders.append(source["store"])
        model = result.get("model")
        for table in (model.get("tables", []) if isinstance(model, dict) else []):
            if isinstance(table, dict) and source_id in (table.get("id"), table.get("source_id")):
                holders.append(table)
        for holder in holders:
            mapping = holder.get("column_types")
            if not isinstance(mapping, dict):
                holder["column_types"] = {column: new_type}
                continue
            matched = [name for name in mapping if name == column]
            for name in matched:
                mapping[name] = new_type
            if not matched:
                mapping[column] = new_type
        return result

    def _commit_store_step(self, result: dict[str, Any], project_store: "ProjectStore") -> bool:
        from analytics_studio.store.base import StoreError
        from analytics_studio.store.candidate import StoreCandidate
        from analytics_studio.store.derived_state import (
            DerivedStateError,
            build_derived_record,
            remap_after_duplicate,
            remap_after_remove,
            remap_after_rename,
        )

        kind = result["kind"]
        texts = self._STORE_STEP_KINDS[kind]
        failed_text = texts["failed"]
        source_id = result["source_id"]
        column = result["column"]
        candidate = self._active_store_candidate
        # Columns that leave the table: their grid filter and sort go with them (a rename carries them over instead).
        removed_columns: list[str] = []
        if kind == "remove_column":
            removed_columns = [column]
        elif kind == "keep_columns" and candidate is not None:
            kept = set(result["headers"])
            removed_columns = [h for h in candidate.headers if h not in kept]
        source = next((s for s in self._project.get("data_sources", []) if s.get("id") == source_id), None)
        if (
            candidate is None
            or candidate.source_id != source_id
            or source is None
            or not isinstance(source.get("store"), dict)
            or source["store"].get("table") != result["previous_table"]
        ):
            self._set_status(failed_text)
            return False

        try:
            project_store.validate_table(
                result["table"], result["headers"], result["physical_types"], result["row_count"]
            )
        except StoreError as exc:
            self._set_status(f"{texts['failed_prefix']}: {exc}")
            return False

        # Build the next project first (record, then remap, the order the kernel states); nothing live changes until it validates.
        try:
            base_store = source["store"]
            if result.get("collapse"):
                # A move that replaces the move before it: record one reorder step that ends in the same column order.
                base_store = deepcopy(base_store)
                base_store["derived"]["steps"] = base_store["derived"]["steps"][:-1]
            new_store = build_derived_record(
                base_store,
                step=result["step"],
                new_table=result["table"],
                new_headers=result["headers"],
                new_physical_types=result["physical_types"],
                new_row_count=result["row_count"],
            )
            next_project = deepcopy(self._project)
            next_project["data_sources"] = [
                {**s, "store": new_store} if s.get("id") == source_id else s
                for s in next_project.get("data_sources", [])
            ]
            if kind == "remove_column":
                next_project = remap_after_remove(next_project, source_id, [column])
            elif kind == "keep_columns":
                next_project = remap_after_remove(next_project, source_id, removed_columns)
            elif kind == "rename_column":
                next_project = remap_after_rename(next_project, source_id, column, result["new_name"])
            elif kind == "duplicate_column":
                next_project = remap_after_duplicate(next_project, source_id, column, result["new_name"])
            elif kind == "convert_type":
                next_project = self._remap_after_convert(next_project, source_id, column, result["model_types"][column])
            next_project = validate_project(next_project)
        except DerivedStateError as exc:
            self._set_status(str(exc))
            return False
        except (ProjectFileError, ValueError, TypeError) as exc:
            logger.warning("Project after %s did not validate: %s", texts["command"], exc)
            self._set_status(failed_text)
            return False

        new_candidate = StoreCandidate(
            candidate.kind,
            list(result["headers"]),
            dict(candidate.options),
            list(candidate.notices),
            store_table=result["table"],
            row_count=result["row_count"],
            physical_types=list(result["physical_types"]),
            model_types=dict(result["model_types"]),
            source_id=source_id,
            session=project_store,
        )
        new_candidate.stats = result["stats"]

        # Snapshot what the swap changes.
        old_candidate = candidate
        old_project = self._project
        had_loaded = source_id in self._loaded_candidates
        old_loaded = self._loaded_candidates.get(source_id)
        had_raw = source_id in self._raw_candidates
        old_raw = self._raw_candidates.get(source_id)
        had_query = source_id in self._query_candidates
        old_query = self._query_candidates.get(source_id)
        old_headers_live = list(self._headers)
        old_warning = self._source_warning
        old_dirty = self._dirty
        grid = self._store_table_model
        cleared: list[str] = []
        grid_view: tuple[int, Any, Any] | None = None
        if grid is not None:
            # The page, filters and sort the grid shows now: a swap that fails after the grid moved to the new table
            # (a row step goes back to page 1, a column step drops the filter and sort of a removed column) puts them back.
            grid_view = (
                grid._page_index,
                deepcopy(grid._filters_by_table.get(source_id)),
                grid._sort_by_table.get(source_id),
            )
            for name in removed_columns:
                if grid.columnFilter(name):
                    cleared.append(f"The filter on {name!r} was cleared.")
                if grid.sortColumn == name:
                    cleared.append(f"The sort on {name!r} was cleared.")

        try:
            grid_ok = True if grid is None else grid.replace_data(
                table_name=result["table"],
                headers=list(result["headers"]),
                column_types=dict(result["model_types"]),
                table_key=source_id,
                row_count=result["row_count"],
                renamed_columns={column: result["new_name"]} if kind == "rename_column" else None,
                keep_page=result["row_count"] == old_candidate.row_count,
            )
        except Exception as exc:
            logger.warning("Could not show the changed table: %s", exc, exc_info=True)
            grid_ok = False
        if not grid_ok:
            self._set_status(failed_text)
            return False

        try:
            self._project = next_project
            self._active_store_candidate = new_candidate
            self._loaded_candidates[source_id] = new_candidate
            self._raw_candidates[source_id] = new_candidate
            self._query_candidates[source_id] = new_candidate
            self._headers = list(result["headers"])
            self._source_warning = self._compose_source_warning()
            self._dirty = True
            self._refresh_model_view()
            self._refresh_report()
        except Exception as exc:
            logger.warning("%s could not be completed; restoring the old table: %s", texts["command"], exc, exc_info=True)
            self._project = old_project
            self._active_store_candidate = old_candidate
            for mapping, had, old in (
                (self._loaded_candidates, had_loaded, old_loaded),
                (self._raw_candidates, had_raw, old_raw),
                (self._query_candidates, had_query, old_query),
            ):
                if had:
                    mapping[source_id] = old
                else:
                    mapping.pop(source_id, None)
            self._headers = old_headers_live
            self._source_warning = old_warning
            self._dirty = old_dirty
            try:
                if grid is not None:
                    if grid_view is not None:
                        old_page, old_filters, old_sort = grid_view
                        for per_table, old_value in ((grid._filters_by_table, old_filters), (grid._sort_by_table, old_sort)):
                            if old_value is None:
                                per_table.pop(source_id, None)
                            else:
                                per_table[source_id] = old_value
                        grid._page_index = old_page  # replace_data(keep_page=True) shows this page again
                    grid.replace_data(
                        table_name=old_candidate.store_table,
                        headers=list(old_candidate.headers),
                        column_types=dict(old_candidate.model_types),
                        table_key=source_id,
                        row_count=old_candidate.row_count,
                        renamed_columns={result["new_name"]: column} if kind == "rename_column" else None,
                        keep_page=True,
                    )
                self._refresh_model_view()
                self._refresh_report()
            except Exception as restore_exc:
                logger.warning("Could not refresh after restoring the old table: %s", restore_exc)
            self._set_status(failed_text)
            return False

        self._store_last_move = (source_id, result["table"], column) if kind == "reorder_columns" else None
        self._reset_silent_refusal_notice()
        shape = f"{self._counted(len(result['headers']), 'column')}, {self._counted(result['row_count'], 'row')}."
        lost_note = ""  # success status only; the undo record keeps the plain step text
        if kind == "remove_column":
            step_text = f"Removed column {column!r}"
        elif kind == "rename_column":
            step_text = f"Renamed column {column!r} to {result['new_name']!r}"
        elif kind == "duplicate_column":
            step_text = f"Duplicated column {column!r} as {result['new_name']!r}"
        elif kind == "reorder_columns":
            step_text = f"Moved column {column!r} {result['direction']}"
        elif kind == "keep_columns":
            kept_count = len(result["headers"])
            step_text = f"Kept {self._counted(kept_count, 'column')}, removed {len(removed_columns)}"
        elif kind == "keep_top_rows":
            step_text = f"Kept the top {self._counted(result['step']['count'], 'row')}"
        elif kind == "remove_top_rows":
            step_text = f"Removed the top {self._counted(result['step']['count'], 'row')}"
        elif kind == "filter_rows":
            wanted = result["step"]
            phrase = self._FILTER_PHRASES[wanted["operator"]]
            from analytics_studio.project import STORE_FILTER_OPERATORS_WITHOUT_VALUE

            no_value = wanted["operator"] in STORE_FILTER_OPERATORS_WITHOUT_VALUE
            shown = phrase if no_value else f"{phrase} {self._label_text(wanted['value'])!r}"
            step_text = f"Filtered rows where {wanted['column']!r} {shown}"
        elif kind == "sort_rows":
            way = "ascending" if result["step"]["direction"] == "asc" else "descending"
            step_text = f"Sorted rows by {column!r} {way}"
        elif kind == "convert_type":
            from analytics_studio.store.pq_plan import convert_type_label

            step_text = f"Changed the type of {column!r} to {convert_type_label(result['step']['type'])}"
            if result.get("lost_cells"):
                lost_note = (
                    f"; {result['lost_cells']:,} of {result['values_count']:,} values could not be converted and are "
                    f"now empty{self._regional_clause(result['step']['type'])}"
                )
        elif kind == "remove_duplicates":
            step_text = f"Removed {self._counted(old_candidate.row_count - result['row_count'], 'duplicate row')}"
        elif kind == "remove_blank_rows":
            step_text = f"Removed {self._counted(old_candidate.row_count - result['row_count'], 'blank row')}"
        elif kind == "trim_text":
            step_text = f"Trimmed spaces in column {column!r}"
        elif kind == "clean_text":
            step_text = f"Cleaned column {column!r}"
        else:
            step_text = (
                f"Replaced {self._label_text(result['step']['value'])!r} with "
                f"{self._label_text(result['step']['replacement'])!r} in column {column!r}"
            )
        if kind in ("filter_rows", "remove_duplicates", "remove_blank_rows", "convert_type"):
            dropped = old_candidate.row_count - result["row_count"]
            message = f"{step_text}{lost_note}; " + (
                f"removed {self._counted(dropped, 'row')}; " if kind == "filter_rows" else ""
            ) + f"{self._counted(result['row_count'], 'row')} left."
        else:
            message = f"{step_text}: {shape}"
        if (
            kind in self._ROW_CHANGING_STORE_KINDS
            and old_candidate.row_count != result["row_count"]
            and grid is not None
            and list(grid.activeFilterColumns)
        ):
            # The grid's own quick filter stays on after a step that really changed the rows (it is a view setting,
            # not a step), so the grid can show fewer rows than the status says are left: say so. A step that removed
            # no row leaves nothing to explain.
            message = f"{message} {self._GRID_FILTER_STILL_ON_TEXT}"
        undo_note = self._remember_store_undo(
            result,
            step_text=step_text,
            before_project=old_project,
            before_candidate=old_candidate,
            before_headers=old_headers_live,
            before_dirty=old_dirty,
            grid_view=grid_view,
            after_project=next_project,
            after_candidate=new_candidate,
        )
        if undo_note:
            message = f"{message} {undo_note}"
        self.stateChanged.emit()
        if cleared:
            message = f"{message} {' '.join(cleared)}"
        self._set_status(message)
        self.activeSourceReady.emit()
        return True

    # ---------------------------------------------------------------- undo of the last store step (same session)

    _UNDO_COMMAND = "Undo last step"
    _STORE_CONVERTED_HINT = (
        "This column was already converted. Undo the last step if it is still available, or use Reload table to "
        "start over (this clears all steps)."
    )

    def _remember_store_undo(self, result: dict[str, Any], *, step_text: str, before_project: dict[str, Any],
                             before_candidate: Any, before_headers: list[str], before_dirty: bool,
                             grid_view: tuple[int, Any, Any] | None, after_project: dict[str, Any],
                             after_candidate: Any) -> str:
        """Keep the one undo record of the step that was just committed. Returns a note for the status text (may be "").

        A move that replaced the move before it (the run of consecutive moves) keeps the record of the FIRST move of
        the run, so one undo goes back to before the run; the tables of the run are all dropped by that undo.
        """
        source_id = str(result["source_id"])
        existing = self._store_undo.get(source_id)
        before_source = next(
            (d for d in before_project.get("data_sources", []) if isinstance(d, dict) and d.get("id") == source_id), {}
        )
        first_step = not (isinstance(before_source.get("store"), dict) and before_source["store"].get("derived"))
        if (
            result.get("collapse")
            and existing is not None
            and not existing.saved
            and existing.saves == self._store_save_count
            and existing.after_candidate is before_candidate
            # Nothing else in the project changed between the two moves; otherwise the undo of the run would also
            # undo that work (it restores the project from before the FIRST move), so the second move starts its own record.
            and self._project_fingerprint_difference(existing.after_project, before_project) is None
        ):
            existing.after_project = deepcopy(after_project)
            existing.after_candidate = after_candidate
            existing.tables_to_drop.append(str(result["table"]))
            existing.run_length += 1
            existing.step_text = f"Moved column {result['column']!r} ({existing.run_length} moves in a row)"
            note = "Undo last step goes back to before the first of these moves."
        else:
            self._store_undo[source_id] = _StoreUndoRecord(
                source_id=source_id,
                step_text=step_text,
                previous_table=str(result["previous_table"]),
                tables_to_drop=[str(result["table"])],
                before_project=deepcopy(before_project),
                before_candidate=before_candidate,
                before_headers=list(before_headers),
                before_dirty=bool(before_dirty),
                grid_view=grid_view,
                after_project=deepcopy(after_project),
                after_candidate=after_candidate,
                saves=self._store_save_count,
                first_step=first_step,
            )
            note = ""
        self._sync_store_undo_signal()
        return note

    def _clear_store_undo(self, source_id: str | None = None) -> None:
        """Forget the undo record of one source (or of every source): the earlier table is no longer held for undo."""
        if source_id is None:
            self._store_undo.clear()
        else:
            self._store_undo.pop(str(source_id), None)
        self._sync_store_undo_signal()

    def _release_store_undo_after_save(self) -> None:
        """A save happened: the earlier tables are reclaimed, so every record becomes a tombstone that refuses by name."""
        self._store_save_count += 1
        for record in self._store_undo.values():
            record.release()
        self._sync_store_undo_signal()

    def _store_undo_state(self) -> tuple[bool, str]:
        """(an undo is available for the open table, the step it takes back). Cheap: no project comparison, no store call."""
        candidate = self._active_store_candidate
        if getattr(candidate, "kind", "") != "csv":
            return False, ""
        record = self._store_undo.get(str(candidate.source_id))
        if (
            record is None
            or record.saved
            or record.saves != self._store_save_count
            or record.after_candidate is not candidate
        ):
            return False, ""
        return True, record.step_text

    def _sync_store_undo_signal(self) -> None:
        state = self._store_undo_state()
        if state != self._store_undo_shown:
            self._store_undo_shown = state
            self.storeUndoChanged.emit()
        self._sync_store_converted_signal()

    def _store_converted_names(self) -> list[str]:
        """The converted columns of the open large-data table, from its saved step log (never stored elsewhere).
        Empty for a small table, a Parquet table and when no project is open."""
        candidate = self._active_store_candidate
        if getattr(candidate, "kind", "") != "csv":
            return []
        source = next(
            (s for s in self._project.get("data_sources", [])
             if isinstance(s, dict) and s.get("id") == str(candidate.source_id)),
            None,
        )
        store_record = source.get("store") if isinstance(source, dict) else None
        if not isinstance(store_record, dict):
            return []
        return list(self._store_converted_columns(store_record))

    def _sync_store_converted_signal(self) -> None:
        names = self._store_converted_names()
        if names != self._store_converted_shown:
            self._store_converted_shown = names
            self.storeConvertedChanged.emit()

    @Property("QVariantList", notify=storeConvertedChanged)
    def storeConvertedColumns(self) -> list[str]:  # noqa: N802
        """The column names of the open large-data table that hold converted cells (the menu hides "Convert to text"
        for them and the Change-type controls are disabled for them)."""
        return self._store_converted_names()

    @Property(str, constant=True)
    def storeConvertedHint(self) -> str:  # noqa: N802
        """The tooltip of a Change-type control for a converted column (one text, read by QML)."""
        return self._STORE_CONVERTED_HINT

    @Property(bool, notify=storeUndoChanged)
    def canUndoStoreStep(self) -> bool:  # noqa: N802
        """True when the open large-data table has a step that "Undo last step" can take back (the grid menu shows the item)."""
        return self._store_undo_state()[0]

    @Property(str, notify=storeUndoChanged)
    def undoStoreStepLabel(self) -> str:  # noqa: N802
        """The grid menu text of the undo item: it names the step it takes back."""
        available, step_text = self._store_undo_state()
        return f"Undo last step: {step_text}" if available else self._UNDO_COMMAND

    @staticmethod
    def _first_project_difference(expected: Any, actual: Any, path: str = "") -> str | None:
        """The path of the first place where two project documents differ (None when they are equal)."""
        if isinstance(expected, dict) and isinstance(actual, dict):
            for key in sorted({*expected, *actual}, key=str):
                here = f"{path}.{key}" if path else str(key)
                if key not in expected or key not in actual:
                    return here
                found = StudioController._first_project_difference(expected[key], actual[key], here)
                if found is not None:
                    return found
            return None
        if isinstance(expected, list) and isinstance(actual, list):
            for position in range(min(len(expected), len(actual))):
                found = StudioController._first_project_difference(expected[position], actual[position], f"{path}[{position}]")
                if found is not None:
                    return found
            return path or "project" if len(expected) != len(actual) else None
        return None if expected == actual else (path or "project")

    @classmethod
    def _project_fingerprint_difference(cls, expected: Any, actual: Any) -> str | None:
        """Like ``_first_project_difference`` for the undo check, but the page the user looks at is not part of the project
        state an undo protects: switching pages must neither block an undo nor be taken back by it."""

        def without_page(project: Any) -> Any:
            report = project.get("report") if isinstance(project, dict) else None
            if isinstance(report, dict) and "active_page_id" in report:
                return {**project, "report": {k: v for k, v in report.items() if k != "active_page_id"}}
            return project

        return cls._first_project_difference(without_page(expected), without_page(actual))

    def _store_undo_refusal(self, source_ref: str) -> tuple[_StoreUndoRecord | None, str]:
        """Return (the undo record, "") when the undo may run, else (None, the refusal text)."""
        from analytics_studio.store.base import StoreError

        command = self._UNDO_COMMAND
        sources = [s for s in self._project.get("data_sources", []) if isinstance(s, dict)]
        source = next((s for s in sources if s.get("id") == source_ref), None)
        if source is None:
            source = next((s for s in sources if isinstance(s.get("store"), dict) and s["store"].get("table") == source_ref), None)
        if source is None:
            table = next(
                (t for t in self._project.get("model", {}).get("tables", [])
                 if isinstance(t, dict) and (t.get("name") == source_ref or t.get("id") == source_ref)),
                None,
            )
            if table is not None:
                source = next((s for s in sources if s.get("id") in (table.get("source_id"), table.get("id"))), None)
        if source is None:
            return None, "The table was not found."
        store_record = source.get("store")
        if not isinstance(store_record, dict):
            return None, f"{command} is available only for large-data tables imported from CSV."
        if source.get("kind") == "parquet" or store_record.get("source_arrow_types"):
            return None, f"{command} is not available for Parquet tables."
        if source.get("kind") != "csv":
            return None, f"{command} is available only for large-data tables imported from CSV."
        source_id = str(source["id"])
        candidate = self._active_store_candidate
        if (
            candidate is None
            or candidate.source_id != source_id
            or self._loaded_candidates.get(source_id) is not candidate
        ):
            return None, "Open the large-data table first."
        project_store = self._project_store
        if (
            self._large_import_job is not None
            or project_store is None
            or project_store.closed
            or project_store.busy
        ):
            return None, "The large-data store is busy. Try again in a moment."
        record = self._store_undo.get(source_id)
        if record is None:
            return None, "There is no step to undo."
        if record.saved or record.saves != self._store_save_count:
            if record.first_step:
                return None, (
                    "Cannot undo the last step: the project was saved after it. The table before it still exists, "
                    "but undo is only available before the next save. Importing the table again starts over and clears all steps."
                )
            return None, (
                "Cannot undo the last step: the project was saved after it, and a save can remove the table before it. "
                "Importing the table again starts over and clears all steps."
            )
        assert record.before_candidate is not None and record.after_project is not None
        try:
            previous_exists = project_store.call(lambda s: s.has_table(record.previous_table))
        except StoreError:
            return None, "The large-data store is busy. Try again in a moment."
        if not previous_exists:
            return None, (
                f"Cannot undo the last step: the table before it ({record.previous_table}) is no longer in the store."
            )
        difference = self._project_fingerprint_difference(record.after_project, self._project)
        if difference is not None or record.after_candidate is not candidate:
            return None, (
                f"Cannot undo the last step: the project changed after it (first change: {difference or 'the open table'}). "
                "Undo works only while nothing else in the project has changed."
            )
        return record, ""

    @Slot(str, result=bool)
    def undoLastStoreStep(self, source_ref: str) -> bool:  # noqa: N802
        """Take back the last step of a store-backed CSV table (same session, before the next save, one level)."""
        from analytics_studio.store.base import StoreError

        record, refusal = self._store_undo_refusal(str(source_ref))
        if record is None:
            self._set_status(refusal)
            return False
        project_store = self._project_store
        assert project_store is not None
        self._cancel_store_requests_for_job()  # a read lease would make the validation refuse; the report is refreshed below
        done = False
        restore: Any = None
        try:
            with project_store.commit_pending():
                project_store.request_cancel_readers()
                if not project_store.wait_for_readers(self._STORE_COLUMN_WAIT_S):
                    self._set_status("The large-data store is busy. Try again in a moment.")
                else:
                    restore = self._apply_store_undo(record, project_store)
            if restore is not None:
                # Readers may run again here: the cards and visuals ask the restored table.
                done = self._finish_store_undo(record, project_store, restore)
        except StoreError as exc:
            self._set_status(f"Could not undo the last step: {exc}")
            done = False
        self._refresh_store_after_job()
        return done

    @Slot(result=bool)
    def undoActiveStoreStep(self) -> bool:  # noqa: N802
        """The grid header menu entry: Undo last step on the table the grid shows."""
        candidate = self._active_store_candidate
        if candidate is None or getattr(candidate, "kind", "") != "csv":
            self._set_status(f"{self._UNDO_COMMAND} is available only for large-data tables imported from CSV.")
            return False
        return self.undoLastStoreStep(str(candidate.source_id))

    def _apply_store_undo(self, record: _StoreUndoRecord, project_store: "ProjectStore") -> Any:
        """Validate the previous table, then swap it back: grid, project, candidate, bookkeeping. No store read runs.

        Returns a function that puts the state after the step back (for a failure of the refresh that follows), or None
        when the undo was refused or failed (the state after the step is then untouched).
        """
        from analytics_studio.store.base import StoreError

        failed_text = "Could not undo the last step. The table was not changed."
        source_id = record.source_id
        before = record.before_candidate
        assert before is not None and record.before_project is not None
        try:
            project_store.validate_table(before.store_table, before.headers, before.physical_types, before.row_count)
        except StoreError as exc:
            self._set_status(f"Could not undo the last step: {exc}")
            return None

        # Snapshot what the swap changes (the state just after the step), so a failure puts it back.
        old_project = self._project
        old_candidate = self._active_store_candidate
        had_loaded = source_id in self._loaded_candidates
        old_loaded = self._loaded_candidates.get(source_id)
        had_raw = source_id in self._raw_candidates
        old_raw = self._raw_candidates.get(source_id)
        had_query = source_id in self._query_candidates
        old_query = self._query_candidates.get(source_id)
        old_headers_live = list(self._headers)
        old_warning = self._source_warning
        old_dirty = self._dirty
        old_move = self._store_last_move
        grid = self._store_table_model
        grid_after: tuple[int, Any, Any] | None = None
        if grid is not None:
            grid_after = (
                grid._page_index,
                deepcopy(grid._filters_by_table.get(source_id)),
                grid._sort_by_table.get(source_id),
            )

        def put_grid_view(view: tuple[int, Any, Any] | None) -> None:
            if grid is None or view is None:
                return
            page, filters, sort = view
            for per_table, value in ((grid._filters_by_table, filters), (grid._sort_by_table, sort)):
                if value is None:
                    per_table.pop(source_id, None)
                else:
                    per_table[source_id] = deepcopy(value)
            grid._page_index = page  # replace_data(keep_page=True) shows this page again

        def show(candidate: Any, view: tuple[int, Any, Any] | None) -> bool:
            if grid is None:
                return True
            put_grid_view(view)
            return bool(grid.replace_data(
                table_name=candidate.store_table,
                headers=list(candidate.headers),
                column_types=dict(candidate.model_types),
                table_key=source_id,
                row_count=candidate.row_count,
                keep_page=True,
            ))

        try:
            grid_ok = show(before, record.grid_view)
        except Exception as exc:
            logger.warning("Could not show the table before the step: %s", exc, exc_info=True)
            grid_ok = False
        if not grid_ok:
            try:
                show(old_candidate, grid_after)
            except Exception as restore_exc:
                logger.warning("Could not show the table after the step again: %s", restore_exc)
            self._set_status(failed_text)
            return None

        def restore_after_step() -> None:
            self._project = old_project
            self._active_store_candidate = old_candidate
            for mapping, had, old in (
                (self._loaded_candidates, had_loaded, old_loaded),
                (self._raw_candidates, had_raw, old_raw),
                (self._query_candidates, had_query, old_query),
            ):
                if had:
                    mapping[source_id] = old
                else:
                    mapping.pop(source_id, None)
            self._headers = old_headers_live
            self._source_warning = old_warning
            self._dirty = old_dirty
            self._store_last_move = old_move
            show(old_candidate, grid_after)

        try:
            self._project = deepcopy(record.before_project)
            if isinstance(old_project.get("report"), dict) and "active_page_id" in old_project["report"]:
                self._project["report"]["active_page_id"] = old_project["report"]["active_page_id"]  # the page stays as the user left it
            self._active_store_candidate = before
            self._loaded_candidates[source_id] = before
            self._raw_candidates[source_id] = before
            self._query_candidates[source_id] = before
            self._headers = list(record.before_headers)
            self._source_warning = self._compose_source_warning()
            self._dirty = bool(record.before_dirty)
            self._store_last_move = None
        except Exception as exc:
            logger.warning("%s could not be completed; restoring the table after the step: %s", self._UNDO_COMMAND, exc, exc_info=True)
            try:
                restore_after_step()
            except Exception as restore_exc:
                logger.warning("Could not show the table after the step again: %s", restore_exc)
            self._set_status(failed_text)
            return None
        return restore_after_step

    def _finish_store_undo(self, record: _StoreUndoRecord, project_store: "ProjectStore", restore_after_step: Any) -> bool:
        """Refresh the model view and the report on the restored table, then drop the tables of the undone step."""
        from analytics_studio.store.derived_state import keep_tables

        failed_text = "Could not undo the last step. The table was not changed."
        try:
            self._refresh_model_view()
            self._refresh_report()
        except Exception as exc:
            logger.warning("%s could not be completed; restoring the table after the step: %s", self._UNDO_COMMAND, exc, exc_info=True)
            try:
                restore_after_step()
                self._refresh_model_view()
                self._refresh_report()
            except Exception as restore_exc:
                logger.warning("Could not refresh after restoring the table after the step: %s", restore_exc)
            self._set_status(failed_text)
            return False

        # The project names the earlier table again; the tables of the undone step are not named by anything, so drop them
        # (never a table the restored project names). Readers are held off while they go.
        keep = {name.lower() for name in keep_tables(self._project)}
        left_behind = False
        with project_store.commit_pending():
            project_store.request_cancel_readers()
            project_store.wait_for_readers(self._STORE_COLUMN_WAIT_S)
            for table in record.tables_to_drop:
                if table.lower() not in keep and not self._drop_orphan_table(project_store, table):
                    left_behind = True
        self._clear_store_undo(record.source_id)
        self._reset_silent_refusal_notice()
        self.stateChanged.emit()
        note = " (a leftover table will be removed at the next save)" if left_behind else ""
        self._set_status(f"Undid the last step: {record.step_text}.{note}")
        self.activeSourceReady.emit()
        return True

    def _columns_used_in_project(self, source_id: str, columns: list[str]) -> list[str]:
        """Return the removed columns the project still uses. Names compare without case."""
        from analytics_studio.measures import parse_expression

        target = {str(column).casefold(): str(column) for column in columns}
        used: set[str] = set()
        model = self._project.get("model", {})

        def mark(name: Any) -> None:
            original = target.get(str(name or "").casefold())
            if original is not None:
                used.add(original)

        # Relationships
        for rel in model.get("relationships", []):
            if not isinstance(rel, dict):
                continue
            if rel.get("from_table_id") == source_id:
                mark(rel.get("from_column"))
            if rel.get("to_table_id") == source_id:
                mark(rel.get("to_column"))

        source_table_name = next(
            (
                str(t.get("name") or "")
                for t in model.get("tables", [])
                if t.get("id") == source_id or t.get("source_id") == source_id
            ),
            "",
        ).casefold()

        def scan(expression: str, label: str, in_source_table: bool) -> None:
            try:
                refs = self._extract_ast_references(parse_expression(expression))
            except Exception as exc:
                # An expression we cannot parse is searched as plain text, so a removed
                # column named in it still counts as used.
                logger.warning(
                    "The %s could not be parsed (%s); searching its text for the removed columns.",
                    label,
                    exc,
                )
                text = expression.casefold()
                for key in target:
                    if key in text:
                        mark(key)
                return
            for table_ref, col_ref in refs:
                if table_ref:
                    if source_table_name and table_ref.casefold() == source_table_name:
                        mark(col_ref)
                elif in_source_table:
                    mark(col_ref)

        # Calculated columns
        for tbl in model.get("tables", []):
            tbl_id = tbl.get("id") or tbl.get("source_id")
            for calc in tbl.get("calculated_columns", []):
                expr = calc.get("expression", "")
                if expr:
                    scan(expr, f"calculated column {calc.get('name', '')}", tbl_id == source_id)

        # Measures: a reference without a table counts for this table (conservative)
        for m in model.get("measures", []):
            expr = m.get("expression", "")
            if expr:
                scan(expr, f"measure {m.get('name', '')}", True)

        return sorted(used)

    @staticmethod
    def _extract_ast_references(node: Any) -> set[tuple[str, str]]:
        refs: set[tuple[str, str]] = set()
        if isinstance(node, tuple):
            if len(node) >= 3 and node[0] == "reference":
                table_ref = str(node[1] or "")
                col_ref = str(node[2] or "")
                refs.add((table_ref, col_ref))
            for item in node:
                refs |= StudioController._extract_ast_references(item)
        elif isinstance(node, list):
            for item in node:
                refs |= StudioController._extract_ast_references(item)
        return refs

    def enter_data_dialog(self, use_clipboard: bool = False) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        initial_text = QApplication.clipboard().text() if use_clipboard else ""
        dialog = EnterDataDialog(
            replacing=False,
            initial_text=initial_text,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        return self._commit_inline(dialog.candidate)

    def load_sample_data(self) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        return self._commit_inline(sample_candidate())

    def _commit_inline(self, parsed: ImportCandidate) -> bool:
        if not isinstance(parsed, ImportCandidate) or parsed.kind != "inline":
            self._set_status("The entered table is invalid.")
            return False
        source_id = str(uuid4())
        parsed.set_source_identity(source_id)
        source_name = str(parsed.options.get("name", "Entered data")).strip() or "Entered data"
        table_name = self._unique_table_name(source_name)
        try:
            source_record = source_from_candidate(parsed, source_id, source_name)
            source_record["transform_steps"] = []
            next_project = deepcopy(self._project)
            sources = list(next_project.get("data_sources", []))
            for index, item in enumerate(sources):
                if item.get("id") == source_id:
                    sources[index] = source_record
                    break
            else:
                sources.append(source_record)
            next_project["data_sources"] = sources
            next_project["active_source_id"] = source_id

            table_record = {
                "id": source_id,
                "name": table_name,
                "source_id": source_id,
                "column_types": infer_column_types(parsed.headers, parsed.rows),
            }
            tables = list(next_project.get("model", {}).get("tables", []))
            for index, table in enumerate(tables):
                if table.get("id") == source_id or table.get("source_id") == source_id:
                    tables[index] = {**table, **table_record}
                    break
            else:
                tables.append(table_record)
            next_project["model"]["tables"] = tables
            next_project = validate_project(next_project)
        except (ProjectFileError, TypeError, ValueError) as exc:
            self._set_status(f"Could not create table: {exc}")
            return False

        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "inline"
        self._active_parser_options = {}
        self._raw_candidates[source_id] = parsed
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, parsed)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Loaded {table_name} · {self._active_row_count():,} rows")
        self.activeSourceReady.emit()
        return True

    def create_query_from_script(
        self, name: str, script: str, candidate: ImportCandidate | None = None, files: dict[str, str] | None = None,
    ) -> bool:
        """Create a query whose whole table comes from its M script (kind m_query). Nothing changes on a refusal.

        ``candidate`` is the result the editor already evaluated for this exact ``script``; without it the script runs here.
        ``files`` maps each script path to the file the user chose on this Mac; only the paths the script reads are stored.
        """
        from analytics_studio.transformations import TransformationError

        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        source_name = str(name).strip() or "Query"
        source_id = str(uuid4())
        try:
            chosen = {
                script_path: files[script_path]
                for script_path in script_file_paths(script) if files and script_path in files
            }
            if candidate is None:
                bytes_by_path = {
                    script_path: read_query_file(str(Path(mac_path).expanduser().resolve()))
                    for script_path, mac_path in chosen.items()
                }
                parsed = evaluate_m_query(script, source_id, source_name, files=bytes_by_path)
            else:
                parsed = candidate
                parsed.source_id = source_id
        except TransformationError as exc:
            self._set_status(f"Could not create query: {exc}")
            return False
        table_name = self._unique_table_name(source_name)
        try:
            source_record = {
                "id": source_id,
                "name": source_name,
                "query_name": table_name,
                "kind": "m_query",
                "m_script": script,
                "transform_steps": [],
            }
            if chosen:
                source_record["files"] = [
                    {"script_path": script_path, "path": str(Path(mac_path).expanduser().resolve())}
                    for script_path, mac_path in chosen.items()
                ]
            next_project = deepcopy(self._project)
            next_project["data_sources"] = [*next_project.get("data_sources", []), source_record]
            next_project["active_source_id"] = source_id
            table_record = {
                "id": source_id,
                "name": table_name,
                "source_id": source_id,
                "column_types": dict(parsed.column_types or {}),
            }
            next_project.setdefault("model", {})["tables"] = [
                *next_project.get("model", {}).get("tables", []), table_record,
            ]
            next_project = validate_project(next_project)
        except (ProjectFileError, TypeError, ValueError) as exc:
            self._set_status(f"Could not create query: {exc}")
            return False

        self._project = next_project
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "m_query"
        self._active_parser_options = {}
        self._raw_candidates[source_id] = parsed
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, parsed)
        self.setFieldQuery("")
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Loaded {table_name} · {self._active_row_count():,} rows")
        self.activeSourceReady.emit()
        return True

    def _next_blank_query_name(self) -> str:
        """The first free QueryN over the table names and the query names."""
        used = {
            str(table.get("name", "")).casefold()
            for table in self._project.get("model", {}).get("tables", [])
        }
        for item in self._project.get("data_sources", []):
            used.update(str(item.get(key) or "").casefold() for key in ("name", "query_name"))
        number = 1
        while f"query{number}" in used:
            number += 1
        return f"Query{number}"

    def blank_query_dialog(self) -> bool:
        """Get Data > Other > Blank Query: write a query script; Done creates the table QueryN."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Import"))
            return False
        name = self._next_blank_query_name()
        empty = ImportCandidate(
            kind="m_query", headers=[], rows=[], options={"name": name}, notices=[],
            source_id="blank-query", column_types={},
        )
        dialog = PowerQueryMEditorDialog(
            empty, [], name, initial_script=BLANK_QUERY_TEMPLATE, whole_query=True,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None or dialog.script is None:
            return False
        files = dialog.previewed_files
        return self.create_query_from_script(name, dialog.script, candidate=dialog.candidate, files=files)

    def append_queries_dialog(self) -> bool:
        """Create a saved append query from two loaded tables."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Append queries"))
            return False
        available = [
            dict(table) for table in self._table_catalog
            if table.get("evaluated") and table.get("sourceId") in self._loaded_candidates
        ]
        if len(available) < 2:
            self._set_status("Load at least two tables before appending queries.")
            return False
        candidates = {
            str(table["sourceId"]): self._loaded_candidates[str(table["sourceId"])]
            for table in available
        }
        dialog = AppendQueriesDialog(available, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        query_name = dialog.query_name
        if not query_name or "\x00" in query_name:
            self._set_status("Enter a valid name for the appended query.")
            return False

        source_ids = dialog.source_ids
        tables_by_source = {
            str(table.get("source_id") or table.get("id")): table
            for table in self._project.get("model", {}).get("tables", [])
        }
        first_types = tables_by_source.get(source_ids[0], {}).get("column_types", {})
        second_types = tables_by_source.get(source_ids[1], {}).get("column_types", {})
        output_types = {
            header: first_types.get(header, "text")
            if first_types.get(header, "text") == second_types.get(header, "text")
            else "text"
            for header in dialog.candidate.headers
        }
        return self._create_saved_query(
            query_name,
            source_ids,
            dialog.candidate,
            {"operation": "append", "source_ids": source_ids},
            output_types,
        )

    def merge_queries_dialog(self) -> bool:
        """Create a saved query by joining two loaded tables on one or more keys."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Merge queries"))
            return False
        available = [
            dict(table) for table in self._table_catalog
            if table.get("evaluated") and table.get("sourceId") in self._loaded_candidates
        ]
        if len(available) < 2:
            self._set_status("Load at least two tables before merging queries.")
            return False
        candidates = {
            str(table["sourceId"]): self._loaded_candidates[str(table["sourceId"])]
            for table in available
        }
        dialog = MergeQueriesDialog(available, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        definition = dialog.query_definition
        source_ids = list(definition.get("source_ids", []))
        query_name = dialog.query_name
        if not query_name or "\x00" in query_name:
            self._set_status("Enter a valid name for the merged query.")
            return False

        tables_by_source = {
            str(table.get("source_id") or table.get("id")): table
            for table in self._project.get("model", {}).get("tables", [])
        }
        output_types: dict[str, str] = {}
        column_sources = dialog.candidate.options.get("column_sources", {})
        for output_column, origin in column_sources.items():
            source_id = source_ids[0] if origin.get("side") == "left" else source_ids[1]
            source_types = tables_by_source.get(source_id, {}).get("column_types", {})
            output_types[output_column] = source_types.get(origin.get("column", ""), "text")
        return self._create_saved_query(
            query_name,
            source_ids,
            dialog.candidate,
            definition,
            output_types,
        )

    def _create_saved_query(
        self,
        query_name: str,
        source_ids: list[str],
        candidate: ImportCandidate,
        definition: dict[str, Any],
        output_types: dict[str, str],
    ) -> bool:
        """Commit a derived query only after its definition and result validate."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Power Query transformations"))
            return False
        if not query_name.strip() or "\x00" in query_name:
            self._set_status("Enter a valid name for the query.")
            return False
        source_id = str(uuid4())
        candidate = copy(candidate)
        candidate.source_id = source_id
        table_name = self._unique_table_name(query_name)
        query_steps = [
            {"op": "convert_type", "column": header, "type": output_types.get(header, "text")}
            for header in candidate.headers
            if output_types.get(header, "text") != "text"
        ]
        try:
            validated_steps = validate_steps(query_steps)
            transformed = apply_transformations(
                candidate, validated_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                # The steps are only type conversions: no formula reads a cell, so no cell is typed first.
                initial_types={},
            )
            source_record = {
                "id": source_id,
                "name": table_name,
                "kind": "query",
                "load_enabled": True,
                "include_in_report_refresh": True,
                "query_definition": deepcopy(definition),
                "transform_steps": validated_steps,
            }
            table_record = {
                "id": source_id,
                "name": table_name,
                "source_id": source_id,
                "column_types": column_types_after_steps(
                    candidate.headers,
                    validated_steps,
                    output_headers=transformed.headers,
                ),
            }
            if definition.get("operation") in {"calendar", "calendar_auto"}:
                table_record["date_column"] = "Date"
            next_project = deepcopy(self._project)
            next_project["data_sources"].append(source_record)
            next_project["model"]["tables"].append(table_record)
            next_project["active_source_id"] = source_id
            next_project = validate_project(next_project)
        except (ProjectFileError, QueryError, TypeError, ValueError) as exc:
            operation = str(definition.get("operation", "query"))
            label = "calculated table" if operation == "calculated_table" else f"{operation} query"
            self._set_status(f"Could not create {label}: {exc}")
            return False

        model_candidate = _model_candidate_with_format_errors_as_blank(transformed)
        self._project = next_project
        self._loaded_candidates[source_id] = model_candidate
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = transformed
        self._raw_candidates[source_id] = candidate
        self._active_source_id = source_id
        self._active_source_path = None
        self._active_source_kind = "query"
        self._active_parser_options = {}
        self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._install_source(None, source_id, model_candidate)
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Created {table_name} · {len(transformed.rows):,} rows")
        return True

    def _transform_pending_import_without_active_source(
        self,
        pending_source: tuple[ImportCandidate, dict[str, Any]],
        *,
        open_advanced_editor: bool = False,
    ) -> bool:
        """Open Power Query for a staged first import without loading it first."""
        candidate, supplied_record = pending_source
        if not isinstance(candidate, ImportCandidate) or not isinstance(supplied_record, dict):
            self._set_status("The staged source preview is invalid.")
            return False
        source_record = deepcopy(supplied_record)
        source_id = str(source_record.get("id", "")).strip()
        source_kind = str(source_record.get("kind", ""))
        source_path = str(source_record.get("path", "")).strip()
        local_source_kinds = {"csv", "excel", "json", "xml", "parquet", "sqlite", "folder"}
        remote_source_kinds = {"sql_server", "odata", "web"}
        connection = source_record.get("connection")
        required_connection_key = {
            "sql_server": "credential_ref",
            "odata": "service_root",
            "web": "url",
        }.get(source_kind)
        if (
            not source_id
            or source_kind != candidate.kind
            or not isinstance(source_record.get("parser_options"), dict)
            or dict(source_record["parser_options"]) != dict(candidate.options)
            or (
                source_kind in local_source_kinds
                and not source_path
            )
            or (
                source_kind not in local_source_kinds | remote_source_kinds
            )
            or (
                source_kind in remote_source_kinds
                and (
                    not isinstance(connection, dict)
                    or not str(connection.get(required_connection_key, "")).strip()
                )
            )
            or (
                source_kind == "sql_server"
                and not str(source_record.get("_staged_password", ""))
            )
        ):
            self._set_status("The staged source details do not match its preview.")
            return False

        candidate = deepcopy(candidate)
        candidate.set_source_identity(
            source_id, preserve_origins=source_kind == "folder"
        )
        used_names = {
            str(table.get("name", "")).strip().casefold()
            for table in self._project.get("model", {}).get("tables", [])
            if str(table.get("name", "")).strip()
        }
        used_names.update(
            str(item.get("query_name", item.get("name", ""))).strip().casefold()
            for item in self._project.get("data_sources", [])
            if str(item.get("query_name", item.get("name", ""))).strip()
        )
        base_name = str(
            source_record.get("query_name") or source_record.get("name") or "New Source"
        ).strip() or "New Source"
        query_name = base_name
        suffix = 2
        while query_name.casefold() in used_names:
            suffix_text = f" ({suffix})"
            query_name = f"{base_name[:120 - len(suffix_text)].rstrip()}{suffix_text}"
            suffix += 1
        source_record.update({
            "id": source_id,
            "query_name": query_name,
            "parser_options": dict(candidate.options),
            "transform_steps": [],
        })
        if source_path:
            source_record["path"] = str(Path(source_path).expanduser().resolve())
        source_types = source_types_of_candidate(candidate)
        staged_query = {
            "id": source_id,
            "name": query_name,
            "display_name": query_name,
            "candidate": candidate,
            "source_candidate": candidate,
            "source_column_types": source_types,
            "column_types": dict(source_types),
            "steps": [],
            "is_new_query": True,
            "is_new_source": True,
            "source_record": source_record,
        }
        try:
            dialog = TransformDataDialog(
                candidate,
                [],
                query_name=query_name,
                queries=[staged_query],
                active_query_id=source_id,
                reserved_query_names=used_names,
                query_parameters=self._project.get("query_parameters", []),
                query_functions=self._project.get("query_functions", []),
                new_source_candidate=self._new_power_query_source_candidate,
                edit_source_candidate=self._edit_power_query_source_candidate,
                new_folder_source_candidate=self._new_power_query_folder_candidate,
                new_sql_server_source_candidate=self._new_power_query_sql_server_candidate,
                new_odata_source_candidate=self._new_power_query_odata_candidate,
                new_web_source_candidate=self._new_power_query_web_candidate,
                refresh_candidate=self._refresh_transform_query_preview,
                script_file_path=self._script_query_file_path,
                script_edit_check=self._script_query_edit_refusal,
            )
        except (OSError, QueryError, ValueError, TypeError) as exc:
            self._set_status(f"Could not open Transform data: {exc}")
            QMessageBox.critical(None, "Could not transform data", str(exc))
            return False
        if open_advanced_editor:
            QTimer.singleShot(0, dialog._open_advanced_editor)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        accepted_queries = dialog.accepted_queries
        if accepted_queries is None:
            return False
        return self._commit_transform_session(
            accepted_queries,
            query_parameters=dialog.accepted_parameters,
            query_functions=dialog.accepted_functions,
        )

    def transform_data_dialog(
        self,
        *,
        open_advanced_editor: bool = False,
        pending_source: tuple[ImportCandidate, dict[str, Any]] | None = None,
    ) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Power Query transformations"))
            return False
        if not self.sourceLoaded or self._active_source_id is None:
            if pending_source is not None:
                return self._transform_pending_import_without_active_source(
                    pending_source,
                    open_advanced_editor=open_advanced_editor,
                )
            self._set_status("Load a table before transforming data.")
            return False
        source = next(
            (item for item in self._project["data_sources"]
             if item.get("id") == self._active_source_id),
            None,
        )
        if source is None:
            self._set_status("The active data source record is unavailable.")
            return False
        try:
            session_queries = []
            session_outputs = dict(self._loaded_candidates)
            session_type_maps: dict[str, dict[str, str]] = {}
            active_raw_candidate: ImportCandidate | None = None
            active_steps: list[dict[str, Any]] = []
            for query_source in self._source_dependency_order(
                self._project.get("data_sources", [])
            ):
                query_id = str(query_source.get("id", ""))
                if not query_id:
                    continue
                session_outputs.pop(query_id, None)
                query_candidate: ImportCandidate | None = None
                source_column_types: dict[str, str] = {}
                query_steps = validate_steps(
                    query_source.get("transform_steps", [])
                )
                try:
                    frozen_query = (
                        query_source.get("kind") == "query"
                        and not self._source_refresh_included(query_source)
                    )
                    if frozen_query:
                        # Keep an excluded saved query on the exact raw snapshot
                        # used for its last evaluation, even if an upstream file
                        # has changed since then. Users can still edit its steps.
                        query_candidate = self._raw_candidates.get(query_id)
                        if query_candidate is None:
                            query_candidate = self._query_candidate(
                                query_source,
                                self._loaded_candidates,
                                project=self._project,
                            )
                    elif query_source.get("kind") == "query":
                        query_candidate = self._query_candidate(
                            query_source, session_outputs, project=self._project
                        )
                    else:
                        query_candidate = self._session_raw_candidate_for_source(query_source)
                    query_definition = query_source.get("query_definition", {})
                    if query_definition.get("operation") == "reference":
                        dependency_ids = query_definition.get("source_ids", [])
                        if dependency_ids:
                            dependency_id = str(dependency_ids[0])
                            source_column_types = dict(
                                session_type_maps.get(dependency_id, {})
                            )
                            if not source_column_types:
                                source_column_types = self._query_input_column_types(
                                    query_source, self._project
                                )
                    elif query_definition.get("operation") in {"append", "merge"}:
                        source_column_types = self._query_input_column_types(
                            query_source,
                            self._project,
                            candidate=query_candidate,
                            dependency_types=session_type_maps,
                        )
                        if not source_column_types:
                            source_column_types = source_types_of_candidate(query_candidate)
                    else:
                        # Start the session with the same detected types used
                        # by import, project open, and refresh. Otherwise an
                        # unrelated edit in Transform Data turns the preview
                        # type map into all-text and can overwrite the model.
                        source_column_types = source_types_of_candidate(query_candidate)
                    transformed = apply_transformations(
                        query_candidate, query_steps,
                        parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                        initial_types=source_column_types,
                    )
                    type_map = column_types_after_steps(
                        query_candidate.headers,
                        query_steps,
                        output_headers=transformed.headers,
                        initial_types=source_column_types,
                    )
                    session_type_maps[query_id] = dict(type_map)
                    if frozen_query:
                        session_output = self._loaded_candidates[query_id]
                    else:
                        session_output, _calculated_types = self._apply_calculated_columns(
                            query_id,
                            transformed,
                            project=self._project,
                            column_types=type_map,
                        )
                except (OSError, QueryError, TransformationError, TypeError, ValueError) as exc:
                    if query_id == self._active_source_id:
                        raise
                    table = self._model_table_for_source(self._project, query_id)
                    query_name = (
                        str(table.get("name", ""))
                        if table is not None
                        else str(query_source.get(
                            "query_name", query_source.get("name", "Current Query")
                        ))
                    )
                    query_group = str(query_source.get("query_group", ""))
                    unavailable = ImportCandidate("query", [], [], {}, [])
                    session_queries.append({
                        "id": query_id,
                        "name": query_name,
                        "display_name": (
                            f"{query_group} / {query_name}" if query_group else query_name
                        ),
                        "description": str(query_source.get("description", "")),
                        "query_group": query_group,
                        "is_saved_query": query_source.get("kind") == "query",
                        "load_enabled": query_source.get("load_enabled", True),
                        "include_in_report_refresh": query_source.get(
                            "include_in_report_refresh", True
                        ),
                        "query_definition": deepcopy(
                            query_source.get("query_definition", {})
                        ),
                        "source_record": deepcopy(query_source),
                        "candidate": unavailable,
                        "source_candidate": query_candidate,
                        "source_column_types": {},
                        "column_types": {},
                        "steps": query_steps,
                        "step_metadata": [],
                        "m_script": query_source.get("m_script"),
                        "is_unavailable": True,
                        "preview_error": str(exc),
                    })
                    continue
                session_outputs[query_id] = session_output
                table = self._model_table_for_source(self._project, query_id)
                query_name = (
                    str(table.get("name", ""))
                    if table is not None
                    else str(
                        query_source.get(
                            "query_name", query_source.get("name", "Current Query")
                        )
                    )
                )
                query_group = str(query_source.get("query_group", ""))
                session_queries.append({
                    "id": query_id,
                    "name": query_name,
                    "display_name": f"{query_group} / {query_name}" if query_group else query_name,
                    "description": str(query_source.get("description", "")),
                    "query_group": query_group,
                    "is_saved_query": query_source.get("kind") == "query",
                    "load_enabled": query_source.get("load_enabled", True),
                    "include_in_report_refresh": query_source.get(
                        "include_in_report_refresh", True
                    ),
                    "query_definition": deepcopy(query_definition),
                    "source_record": deepcopy(query_source),
                    "candidate": query_candidate,
                    "source_column_types": source_column_types,
                    "column_types": dict(type_map),
                    "steps": validate_steps(query_source.get("transform_steps", [])),
                    "step_metadata": deepcopy(query_source.get("step_metadata", [])),
                    "m_script": query_source.get("m_script"),
                })
                if query_id == self._active_source_id:
                    active_raw_candidate = query_candidate
                    active_steps = query_steps
            if active_raw_candidate is None:
                raise ValueError("The active query could not be included in the Power Query session.")
            session_query_ids = {
                str(query.get("id", "")) for query in session_queries
            }
            dialog = TransformDataDialog(
                active_raw_candidate,
                active_steps,
                query_name=self._active_model_table_name(),
                queries=session_queries,
                active_query_id=str(self._active_source_id),
                query_dependents={
                    str(source_id): [
                        str(candidate.get("id", ""))
                        for candidate in self._project.get("data_sources", [])
                        if candidate.get("kind") == "query"
                        and str(source_id) in {
                            str(item)
                            for item in candidate.get("query_definition", {}).get("source_ids", [])
                        }
                    ]
                    for source_id in (
                        str(candidate.get("id", ""))
                        for candidate in self._project.get("data_sources", [])
                    )
                },
                reserved_query_names={
                    str(name).strip()
                    for name in [
                        *(
                            table.get("name", "")
                            for table in self._project.get("model", {}).get("tables", [])
                            if str(table.get("source_id") or table.get("id", ""))
                            not in session_query_ids
                        ),
                        *(
                            source.get("query_name", source.get("name", ""))
                            for source in self._project.get("data_sources", [])
                            if str(source.get("id", "")) not in session_query_ids
                        ),
                    ]
                    if str(name).strip()
                },
                query_parameters=self._project.get("query_parameters", []),
                query_functions=self._project.get("query_functions", []),
                new_source_candidate=self._new_power_query_source_candidate,
                edit_source_candidate=self._edit_power_query_source_candidate,
                new_folder_source_candidate=self._new_power_query_folder_candidate,
                new_sql_server_source_candidate=self._new_power_query_sql_server_candidate,
                new_odata_source_candidate=self._new_power_query_odata_candidate,
                new_web_source_candidate=self._new_power_query_web_candidate,
                refresh_candidate=self._refresh_transform_query_preview,
                script_file_path=self._script_query_file_path,
                script_edit_check=self._script_query_edit_refusal,
            )
            if pending_source is not None:
                query_ids_before = set(dialog._query_states)
                dialog._stage_new_source(lambda: pending_source)
                if len(dialog._query_states) == len(query_ids_before):
                    raise ValueError(
                        dialog.error_label.text()
                        or "The imported source could not be staged in Power Query."
                    )
        except (OSError, QueryError, ValueError) as exc:
            self._set_status(f"Could not open Transform data: {exc}")
            QMessageBox.critical(None, "Could not transform data", str(exc))
            return False
        if open_advanced_editor:
            QTimer.singleShot(0, dialog._open_advanced_editor)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        accepted_queries = dialog.accepted_queries
        accepted_parameters = dialog.accepted_parameters
        accepted_functions = dialog.accepted_functions
        deleted_query_ids = dialog.deleted_query_ids
        if accepted_queries is not None and (
            str(source["id"]) in accepted_queries
            or deleted_query_ids
            or pending_source is not None
        ):
            return self._commit_transform_session(
                accepted_queries,
                deleted_query_ids=deleted_query_ids,
                query_parameters=accepted_parameters,
                query_functions=accepted_functions,
            )
        if dialog.candidate is None:
            return False
        return self._commit_transform_steps(
            source["id"], dialog.steps or [], dialog.candidate,
            previewed_source=active_raw_candidate,
        )

    @Slot(result=bool)
    def power_query_m_editor_dialog(self) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Power Query transformations"))
            return False
        if not self.sourceLoaded or self._active_source_id is None:
            self._set_status("Load a table before opening the Power Query M editor.")
            return False
        source = next(
            (item for item in self._project["data_sources"]
             if item.get("id") == self._active_source_id),
            None,
        )
        if source is None:
            self._set_status("The active data source record is unavailable.")
            return False
        if source.get("kind") == "m_query":
            # The script is the source: the session opens its stored text in the Advanced Editor (S2b-2)
            return self.transform_data_dialog(open_advanced_editor=True)
        if (
            source.get("kind") == "query"
            and source.get("query_definition", {}).get("operation") == "append"
        ):
            # Append's M source is a Table.Combine over query references. Open
            # the full query session so Advanced Editor can preview those
            # staged parents and Close & Apply can commit the result safely.
            return self.transform_data_dialog(open_advanced_editor=True)
        try:
            raw_candidate = self._raw_candidate_for_edit(source)
            steps = validate_steps(source.get("transform_steps", []))
            source_column_types = (
                self._query_input_column_types(
                    source, self._project, candidate=raw_candidate
                )
                if source.get("kind") == "query"
                else {}
            )
            if not source_column_types:
                source_column_types = source_types_of_candidate(raw_candidate)
            current_parameters = parameter_values(
                self._project.get("query_parameters", []),
                self._project.get("query_functions", []),
            )
            query_name = self._active_model_table_name()
            issues = m_compatibility_issues(
                steps,
                parameter_names=set(current_parameters),
                query_functions=self._project.get("query_functions", []),
                initial_column_types=source_column_types,
                query_name=query_name,
            )
            if issues:
                details = "; ".join(
                    f"Step {issue['step']} ({issue['operation']}): {issue['message']}"
                    for issue in issues
                )
                raise ValueError(
                    "Advanced Editor cannot represent every current step in its local M subset. "
                    "Edit the steps in Transform Data first. " + details
                )
            dialog = PowerQueryMEditorDialog(
                raw_candidate,
                steps,
                query_name,
                initial_script=source.get("m_script"),
                parameters=current_parameters,
                query_functions=self._project.get("query_functions", []),
                source_column_types=source_column_types,
                step_names=[
                    str(item.get("name", "")).strip() or None
                    for item in source.get("step_metadata", [])
                    if isinstance(item, dict)
                ],
                script_only=script_only_query(steps),
            )
        except (OSError, ValueError) as exc:
            self._set_status(f"Could not open Power Query M editor: {exc}")
            QMessageBox.critical(None, "Could not open Power Query M editor", str(exc))
            return False
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if not dialog.is_edited() and not script_only_query(steps):
            return True  # unchanged text on a query that is not one script step: nothing to commit
        new_steps = dialog.steps or []
        carried_metadata = carry_metadata_after_edit(
            steps,
            source.get("step_metadata", []),
            dialog.initial_step_bindings,
            new_steps,
            dialog.step_bindings or [],
        )
        return self._commit_transform_steps(
            source["id"], new_steps, dialog.candidate,
            previewed_source=raw_candidate,
            m_script=dialog.script,
            step_metadata=carried_metadata,
        )

    @Slot(result=bool)
    def calculated_table_dialog(self) -> bool:
        """Create a saved DISTINCT calculated table from one loaded model column."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("DAX calculated tables"))
            return False
        self._cancel_and_wait_worker()
        tables = [
            dict(table) for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled")
            and str(table.get("sourceId", "")) in self._loaded_candidates
        ]
        if not tables:
            self._set_status("Load a model table before creating a calculated table.")
            return False
        candidates = {
            str(table["sourceId"]): self._loaded_candidates[str(table["sourceId"])]
            for table in tables
        }
        dialog = CalculatedTableDialog(tables, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        return self._create_saved_query(
            dialog.query_name,
            dialog.source_ids,
            dialog.candidate,
            dialog.query_definition,
            dialog.output_types,
        )

    @Slot(result=bool)
    def calendar_table_dialog(self) -> bool:
        """Create a fixed or model-driven, marked calendar table."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("DAX calendar tables"))
            return False
        tables = [
            dict(table) for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled")
        ]
        candidates = {
            str(table["sourceId"]): self._loaded_candidates[str(table["sourceId"])]
            for table in tables
            if str(table.get("sourceId", "")) in self._loaded_candidates
        }
        dialog = CalendarTableDialog(tables, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        return self._create_saved_query(
            dialog.query_name,
            dialog.source_ids,
            dialog.candidate,
            dialog.query_definition,
            dialog.output_types,
        )

    @Slot(result=bool)
    def mark_date_table_dialog(self) -> bool:
        """Mark or unmark a loaded Date/DateTime model column as a date table."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Date table"))
            return False
        tables = [
            dict(table) for table in self._table_catalog
            if table.get("loaded") and table.get("loadEnabled")
            and str(table.get("sourceId", "")) in self._loaded_candidates
        ]
        if not tables:
            self._set_status("Load a model table before marking a date table.")
            return False
        candidates = {
            str(table["sourceId"]): self._loaded_candidates[str(table["sourceId"])]
            for table in tables
        }
        dialog = DateTableDialog(tables, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.action:
            return False
        source_id = dialog.source_id
        target = self._model_table_for_source(self._project, source_id)
        if target is None:
            self._set_status("The selected model table is unavailable.")
            return False

        next_project = deepcopy(self._project)
        next_target = self._model_table_for_source(next_project, source_id)
        if next_target is None:
            self._set_status("The selected model table is unavailable.")
            return False
        if dialog.action == "clear":
            next_target["date_column"] = None
        else:
            candidate = candidates.get(source_id)
            date_column = dialog.date_column
            column_type = str(target.get("column_types", {}).get(date_column, ""))
            try:
                if candidate is None:
                    raise DateTableError("The selected model table is not loaded.")
                validate_date_table_rows(candidate.rows, date_column, column_type)
                next_target["date_column"] = date_column
            except DateTableError as exc:
                self._set_status(f"Could not mark date table: {exc}")
                return False

        try:
            next_project = validate_project(next_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not update date table: {exc}")
            return False
        self._project = next_project
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        if dialog.action == "clear":
            self._set_status(f"Cleared the date-table mark on {target['name']}.")
        else:
            self._set_status(
                f"Marked {target['name']}[{dialog.date_column}] as the date table."
            )
        return True

    def new_measure_dialog(self) -> bool:
        return self._measure_dialog(quick=False)

    @Slot(str, result=bool)
    def editMeasure(self, measure_name: str) -> bool:  # noqa: N802
        """Open the DAX editor with an existing measure's saved definition."""
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        if not self.sourceLoaded:
            self._set_status("Import a table before editing a measure.")
            return False
        measures = self._project.get("model", {}).get("measures", [])
        measure = next((
            item for item in measures
            if str(item.get("name", "")).casefold() == measure_name.casefold()
        ), None)
        if measure is None:
            self._set_status(f"Measure {measure_name!r} no longer exists.")
            return False
        home_table_id = str(measure.get("home_table_id", "")) or None
        home_table = next((
            item for item in self._table_catalog
            if str(item.get("id", "")) == str(home_table_id or "")
        ), None)
        dialog = MeasureDialog(
            list(self._headers),
            [str(item["name"]) for item in measures],
            field_references=self._dax_field_references(),
            measure_references=[
                str(item["name"]) for item in measures
                if str(item["name"]).casefold() != measure_name.casefold()
            ],
            preview_callback=lambda name, expression: self._preview_measure_expression(
                name, expression, editing_name=measure_name,
                home_table_id=home_table_id,
            ),
            preview_async_callback=lambda name, expression, on_done: self._preview_measure_expression_async(
                name, expression, on_done, editing_name=measure_name,
                home_table_id=home_table_id,
            ),
            cancel_preview_callback=self.cancelPreview,
            home_table_id=home_table_id,
            home_table_name=(
                str(home_table.get("name", "")) if home_table else ""
            ),
            home_table_display_name=(
                str(home_table.get("displayName") or home_table.get("name"))
                if home_table else home_table_id
            ),
            initial_measure={
                "name": str(measure["name"]),
                "expression": str(measure["expression"]),
                "description": str(measure.get("description", "")),
                "display_folder": str(measure.get("display_folder", "")),
                "is_hidden": bool(measure.get("is_hidden", False)),
                "home_table_id": home_table_id,
            },
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.measure is None:
            return False
        return self.update_measure(
            str(measure["name"]),
            dialog.measure["name"],
            dialog.measure["expression"],
            description=dialog.measure.get("description", ""),
            display_folder=dialog.measure.get("display_folder", ""),
            is_hidden=dialog.measure.get("is_hidden", False),
            home_table_id=dialog.measure.get("home_table_id"),
        )

    @Slot(str, result=bool)
    def deleteMeasure(self, measure_name: str) -> bool:  # noqa: N802
        """Confirm removal of a saved measure, then validate dependent formulas."""
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        answer = QMessageBox.question(
            None,
            "Delete measure",
            f"Delete the measure {measure_name!r}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        return self.remove_measure(measure_name)

    def quick_measure_dialog(self) -> bool:
        return self._measure_dialog(quick=True)

    @Slot(result=bool)
    def calculated_column_dialog(self) -> bool:
        """Create, edit, or remove a local DAX calculated column."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("DAX calculated columns"))
            return False
        source_id = self._active_source_id
        if not self.sourceLoaded or source_id is None:
            self._set_status("Load a table before creating a calculated column.")
            return False
        table = self._model_table_for_source(self._project, source_id)
        source = next((
            item for item in self._project.get("data_sources", [])
            if item.get("id") == source_id
        ), None)
        if table is None or source is None:
            self._set_status("The active model table is unavailable.")
            return False
        dialog = CalculatedColumnDialog(table.get("calculated_columns", []))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False

        if dialog.action == "delete":
            definition = None
        else:
            definition = dialog.column
            if definition is None:
                return False
        try:
            plan = self._plan_calculated_column_change(
                source_id, dialog.action, dialog.original_name, definition
            )
        except (
            MeasureError, ProjectFileError, QueryError, OSError, TypeError, ValueError
        ) as exc:
            self._set_status(f"Could not update calculated column: {exc}")
            QMessageBox.warning(None, "Could not update calculated column", str(exc))
            return False
        if plan is None:
            self._set_status("The active model table is unavailable.")
            return False
        self._apply_calculated_column_plan(source_id, plan)
        action_label = "Removed" if dialog.action == "delete" else "Saved"
        self._set_status(f"{action_label} calculated column on {table['name']}")
        return True

    def _plan_calculated_column_change(
        self,
        source_id: str,
        action: str,
        original_name: str,
        definition: dict[str, str] | None,
    ) -> tuple[dict[str, Any], Any, Any] | None:
        """Build (without applying) the project after saving or deleting a calculated column.

        Returns ``None`` when the model table is unavailable and raises the engine's own
        error when the formula does not bind, so callers can validate a draft safely.
        """
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("DAX calculated columns"))
            raise MeasureError(self._large_data_refusal("DAX calculated columns"))
        source = next((
            item for item in self._project.get("data_sources", [])
            if item.get("id") == source_id
        ), None)
        next_project = deepcopy(self._project)
        next_table = self._model_table_for_source(next_project, source_id)
        if next_table is None or source is None:
            return None
        current = list(next_table.get("calculated_columns", []))
        if action == "delete":
            current = [
                item for item in current
                if item["name"].casefold() != original_name.casefold()
            ]
        else:
            if definition is None:
                return None
            duplicate = next((
                item["name"] for item in current
                if item["name"].casefold() == definition["name"].casefold()
                and item["name"].casefold() != original_name.casefold()
            ), None)
            if duplicate:
                raise MeasureError(f"A calculated column named {duplicate!r} already exists.")
            replaced = False
            updated = []
            for item in current:
                if item["name"].casefold() == original_name.casefold():
                    updated.append(definition)
                    replaced = True
                else:
                    updated.append(item)
            current = updated if replaced else [*current, definition]

        next_table["calculated_columns"] = validate_calculated_columns(current)
        raw_candidate = self._raw_candidate_for_edit(source)
        query_candidate = apply_transformations(
            raw_candidate, source.get("transform_steps", []),
            parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
            # The persisted table types describe the output of the steps; a formula sees the types before them.
            initial_types=self._source_initial_column_types(source, self._project, raw_candidate),
        )
        persisted_types = next_table.get("column_types", {})
        initial_types = (
            dict(persisted_types)
            if isinstance(persisted_types, dict) and persisted_types
            else source_types_of_candidate(raw_candidate)
        )
        base_types = column_types_after_steps(
            raw_candidate.headers,
            source.get("transform_steps", []),
            initial_types=initial_types,
            output_headers=query_candidate.headers,
        )
        calculated_candidate, calculated_types = self._apply_calculated_columns(
            source_id,
            _model_candidate_with_format_errors_as_blank(query_candidate),
            project=next_project,
            column_types=base_types,
        )
        next_table["column_types"] = {**base_types, **calculated_types}
        next_project = validate_project(next_project)
        return next_project, query_candidate, calculated_candidate

    def _apply_calculated_column_plan(
        self, source_id: str, plan: tuple[dict[str, Any], Any, Any]
    ) -> None:
        next_project, query_candidate, calculated_candidate = plan
        self._project = next_project
        self._loaded_candidates[source_id] = calculated_candidate
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = query_candidate
        if source_id == self._active_source_id:
            self._install_source(self._active_source_path, source_id, calculated_candidate)
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()

    def validate_calculated_column(
        self, name: str, expression: str, original_name: str = ""
    ) -> str:
        """Dry-run a calculated column; return the engine's error text, or "" when it binds."""
        if self._store_tables_loaded():
            refusal = self._large_data_refusal("DAX calculated columns")
            self._set_status(refusal)
            return refusal
        source_id = self._active_source_id
        if not self.sourceLoaded or source_id is None:
            return "Load a table before creating a calculated column."
        try:
            definition = normalize_calculated_column(name, expression)
            plan = self._plan_calculated_column_change(
                source_id, "save", original_name, definition
            )
        except (
            MeasureError, ProjectFileError, QueryError, OSError, TypeError, ValueError
        ) as exc:
            return str(exc)
        return "" if plan is not None else "The active model table is unavailable."

    def save_calculated_column(
        self, name: str, expression: str, original_name: str = ""
    ) -> str:
        """Add or replace a calculated column on the active table; "" on success, else the error."""
        if self._store_tables_loaded():
            refusal = self._large_data_refusal("DAX calculated columns")
            self._set_status(refusal)
            return refusal
        source_id = self._active_source_id
        if not self.sourceLoaded or source_id is None:
            return "Load a table before creating a calculated column."
        try:
            definition = normalize_calculated_column(name, expression)
            plan = self._plan_calculated_column_change(
                source_id, "save", original_name, definition
            )
        except (
            MeasureError, ProjectFileError, QueryError, OSError, TypeError, ValueError
        ) as exc:
            self._set_status(f"Could not update calculated column: {exc}")
            return str(exc)
        if plan is None:
            return "The active model table is unavailable."
        self._apply_calculated_column_plan(source_id, plan)
        self._set_status(f"Saved calculated column on {self._active_model_table_name()}")
        return ""

    def _measure_dialog(self, *, quick: bool) -> bool:
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        if not self.sourceLoaded:
            self._set_status("Import a table before creating a measure.")
            return False
        quick_table_name = ""
        quick_table_display_name = ""
        if quick:
            active_source_id = self._active_source_id
            active_table_matches = [
                table for table in self._table_catalog
                if active_source_id is not None
                and table.get("sourceId") == active_source_id
            ]
            active_table = (
                active_table_matches[0]
                if len(active_table_matches) == 1 else None
            )
            semantic_name = str(active_table.get("name", "")) if active_table else ""
            if (
                active_table is None
                or not active_table.get("loaded")
                or not active_table.get("loadEnabled")
                or not semantic_name.strip()
            ):
                self._set_status(
                    "Select an active, loaded model table before creating a quick measure."
                )
                return False
            quick_table_name = semantic_name
            quick_table_display_name = str(
                active_table.get("displayName") or semantic_name
            )
        measures = self._project.get("model", {}).get("measures", [])
        home_table_id = self._active_model_table_id()
        home_table = next((
            item for item in self._table_catalog
            if str(item.get("id", "")) == str(home_table_id or "")
        ), None)
        dialog_kwargs: dict[str, Any] = {
            "quick": quick,
            "home_table_id": home_table_id,
            "home_table_name": (
                str(home_table.get("name", "")) if home_table else ""
            ),
            "home_table_display_name": (
                str(home_table.get("displayName") or home_table.get("name"))
                if home_table else ""
            ),
            "default_column": (
                _report_field(self._headers, "revenue")
                or next((
                    header for header in self._headers
                    if any(_report_number(row.get(header, "")) is not None for row in self._rows)
                ), None)
            ),
            "field_references": self._dax_field_references(),
            "measure_references": [str(item["name"]) for item in measures],
            "preview_callback": lambda name, expression: self._preview_measure_expression(
                name, expression, home_table_id=home_table_id
            ),
            "preview_async_callback": lambda name, expression, on_done: self._preview_measure_expression_async(
                name, expression, on_done, home_table_id=home_table_id
            ),
            "cancel_preview_callback": self.cancelPreview,
        }
        if quick:
            dialog_kwargs["quick_table_name"] = quick_table_name
            dialog_kwargs["quick_table_display_name"] = quick_table_display_name
        dialog = MeasureDialog(
            list(self._headers),
            [str(item["name"]) for item in measures],
            **dialog_kwargs,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.measure is None:
            return False
        return self.create_measure(
            dialog.measure["name"],
            dialog.measure["expression"],
            description=dialog.measure.get("description", ""),
            display_folder=dialog.measure.get("display_folder", ""),
            is_hidden=dialog.measure.get("is_hidden", False),
            home_table_id=dialog.measure.get("home_table_id"),
        )

    def _dax_field_references(self) -> list[tuple[str, str]]:
        """Return qualified references for fields in loaded model tables."""
        references: list[tuple[str, str]] = []
        for table in self._table_catalog:
            if not (table.get("loaded") and table.get("loadEnabled")):
                continue
            table_name = str(table.get("name", ""))
            if not table_name:
                continue
            escaped_table = table_name.replace("'", "''")
            display_name = str(table.get("displayName", table_name))
            for raw_column in table.get("headers", []):
                column = str(raw_column)
                # A closing bracket in a column name is written twice in DAX ([Net]] Sales]).
                if not column or "\n" in column or "\r" in column:
                    continue
                references.append((
                    f"{display_name}[{column}]",
                    f"'{escaped_table}'[{escape_bracket_name(column)}]",
                ))
        return references

    def _preview_candidate(
        self,
        name: str,
        expression: str,
        *,
        editing_name: str | None = None,
        home_table_id: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[str] | None]:
        """Validate a draft measure's name and text: (measure, the model's measures with it, names to evaluate).

        Shared by the in-memory preview and the large-table preview. Reads no rows.
        """
        measure = normalize_measure(
            name, expression, home_table_id=home_table_id
        )
        current = list(self._project.get("model", {}).get("measures", []))
        if editing_name is None:
            if any(
                str(item.get("name", "")).casefold() == measure["name"].casefold()
                for item in current
            ):
                raise MeasureError(f"A measure named {measure['name']!r} already exists.")
            candidate_measures = [*current, measure]
            evaluate_names = [measure["name"]]
        else:
            existing_index = next((
                index for index, item in enumerate(current)
                if str(item.get("name", "")).casefold() == editing_name.casefold()
            ), None)
            if existing_index is None:
                raise MeasureError(f"Measure {editing_name!r} no longer exists.")
            if any(
                index != existing_index
                and str(item.get("name", "")).casefold() == measure["name"].casefold()
                for index, item in enumerate(current)
            ):
                raise MeasureError(f"A measure named {measure['name']!r} already exists.")
            candidate_measures = list(current)
            candidate_measures[existing_index] = measure
            evaluate_names = None
        return measure, candidate_measures, evaluate_names

    def _build_preview_inputs(
        self,
        name: str,
        expression: str,
        *,
        editing_name: str | None = None,
        home_table_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate a draft measure and gather what its evaluation needs.

        Shared by the synchronous and the worker-thread preview. Project state
        stays exactly as it was found.
        """
        if self._store_tables_loaded():
            # A large table has no rows to hand over; its preview goes through _preview_store_measure.
            self._set_status(self._large_data_refusal("DAX measures"))
            raise MeasureError(self._large_data_refusal("DAX measures"))
        measure, candidate_measures, evaluate_names = self._preview_candidate(
            name, expression, editing_name=editing_name, home_table_id=home_table_id
        )

        previous_region_column = self._region_column
        previous_filter_context_error = self._filter_context_error
        previous_filter_context_cache = self._report_filter_context_cache
        # Context construction maintains a report cache and compatibility
        # properties for normal rendering. A draft preview must leave those
        # visible controller values exactly as it found them.
        self._report_filter_context_cache = dict(previous_filter_context_cache)
        try:
            filtered_rows, table_context, filter_table_ids = self._report_filter_context()
            active_table_id = self._active_model_table_id()
            rows = filtered_rows.get(active_table_id, list(self._rows))
            headers = self._headers
            active_table_name = self._active_model_table_name()
            relationships = self._project.get("model", {}).get("relationships", [])
        finally:
            self._report_filter_context_cache = previous_filter_context_cache
            self._region_column = previous_region_column
            self._filter_context_error = previous_filter_context_error
        return {
            "measure": measure,
            "candidate_measures": candidate_measures,
            "evaluate_names": evaluate_names,
            "rows": rows,
            "headers": headers,
            "active_table_name": active_table_name,
            "table_context": table_context,
            "relationships": relationships,
            "filter_table_ids": filter_table_ids,
            "active_table_id": active_table_id or None,
        }

    def _preview_measure_expression(
        self,
        name: str,
        expression: str,
        *,
        editing_name: str | None = None,
        home_table_id: str | None = None,
    ) -> str:
        """Validate and evaluate a draft measure without changing project state."""
        if self._store_tables_loaded():
            if not self._store_s1():
                self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
                return "—"
            return self._preview_store_measure(
                name, expression, editing_name=editing_name, home_table_id=home_table_id
            )
        inputs = self._build_preview_inputs(
            name, expression, editing_name=editing_name, home_table_id=home_table_id
        )
        values = evaluate_measures(
            inputs["candidate_measures"],
            inputs["rows"],
            inputs["headers"],
            inputs["active_table_name"],
            measure_names=inputs["evaluate_names"],
            table_context=inputs["table_context"],
            relationships=inputs["relationships"],
            filter_table_ids=inputs["filter_table_ids"],
            active_table_id=inputs["active_table_id"],
        )
        value = values.get(inputs["measure"]["name"])
        if value is None:
            return "—"
        return _format_report_number(value, self._measure_format(editing_name) if editing_name else None)

    def _preview_store_measure(
        self,
        name: str,
        expression: str,
        *,
        editing_name: str | None = None,
        home_table_id: str | None = None,
    ) -> str:
        """The preview value of a draft measure on a large table, from route_measure (window thread, 0.5 s budget).

        A refusal is raised as MeasureError so the dialog shows it in red, like any other preview error.
        """
        measure, candidate_measures, _ = self._preview_candidate(
            name, expression, editing_name=editing_name, home_table_id=home_table_id
        )
        by_name = {str(item["name"]): str(item["expression"]) for item in candidate_measures}
        route = self._dax_route()
        answer = self._route_store_measure(measure["name"], measures=by_name, budget_s=route.VALIDATE_BUDGET_S)
        if isinstance(answer, route.RouteRefusal):
            raise MeasureError(answer.message)
        return self._store_answer_display(answer, self._measure_format(editing_name) if editing_name else None)

    def _preview_measure_expression_async(
        self,
        name: str,
        expression: str,
        on_done: Callable[[str], None],
        *,
        editing_name: str | None = None,
        home_table_id: str | None = None,
    ) -> None:
        """Evaluate a draft measure expression asynchronously off the window thread.

        If another engine call cancels the running preview, it is started again
        once that call has returned. A user cancel drops it.
        """
        # defence in depth: _build_preview_inputs refuses too
        if self._store_tables_loaded():
            if self._store_s1():
                if self._store_async:
                    self._submit_store_preview(name, expression, on_done, editing_name, home_table_id)
                    return
                # The synchronous mode: the preview runs here, on the window thread, on its own reader.
                try:
                    text = self._preview_store_measure(
                        name, expression, editing_name=editing_name, home_table_id=home_table_id
                    )
                except Exception as exc:
                    text = str(exc)
                on_done(text)
                return
            refusal = self._large_data_refusal("DAX measures") + self._store_refusal_note()
            self._set_status(refusal)
            on_done(refusal)
            return
        try:
            inputs = self._build_preview_inputs(
                name, expression, editing_name=editing_name, home_table_id=home_table_id
            )
            # The worker must not see state the window thread goes on to change.
            rows_snapshot = [dict(r) for r in inputs["rows"]]
            headers_snapshot = list(inputs["headers"])
            relationships_snapshot = deepcopy(inputs["relationships"])
            candidate_measures_snapshot = deepcopy(inputs["candidate_measures"])
            table_context_snapshot = [
                {**ctx, "rows": [dict(r) for r in ctx.get("rows", [])]}
                for ctx in inputs["table_context"]
            ] if inputs["table_context"] else []
            filter_table_ids_snapshot = set(inputs["filter_table_ids"])
        except Exception as exc:
            on_done(str(exc))
            return
        evaluate_names = inputs["evaluate_names"]
        active_table_name_snapshot = str(inputs["active_table_name"])
        active_table_id = inputs["active_table_id"]
        target_name = inputs["measure"]["name"]
        format_snapshot = self._measure_format(editing_name) if editing_name else None  # the worker never reads project state

        if self._preview_cancel_event is not None:
            self._preview_cancel_event.set()
        self._preview_request_id += 1
        req_id = self._preview_request_id
        cancel_event = threading.Event()
        self._preview_cancel_event = cancel_event
        self._preview_job = (name, expression, on_done, editing_name, home_table_id)
        self._set_preview_busy_for(req_id)

        def eval_fn(is_cancelled: Callable[[], bool]) -> str:
            values = evaluate_measures(
                candidate_measures_snapshot,
                rows_snapshot,
                headers_snapshot,
                active_table_name_snapshot,
                measure_names=evaluate_names,
                table_context=table_context_snapshot,
                relationships=relationships_snapshot,
                filter_table_ids=filter_table_ids_snapshot,
                active_table_id=active_table_id,
                cancel_check=is_cancelled,
            )
            val = values.get(target_name)
            if val is None:
                return "—"
            return _format_report_number(val, format_snapshot)

        task = MeasureEvaluationTask(req_id, eval_fn, cancel_event)
        self._preview_tasks[req_id] = task

        def finish(r_id: int, text: str) -> None:
            self._preview_tasks.pop(r_id, None)
            if r_id != self._preview_request_id:
                return
            self._preview_job = None
            self._set_preview_busy_for(None)
            on_done(text)

        task.signals.completed.connect(lambda r_id, result: finish(r_id, str(result)))
        task.signals.cancelled.connect(lambda r_id: finish(r_id, "Cancelled"))
        task.signals.failed.connect(lambda r_id, message: finish(r_id, str(message)))
        self._preview_pool.start(task)

    def _set_preview_busy_for(self, req_id: int | None) -> None:
        """Formula bar busy flag follows the newest preview request only."""
        self._preview_busy_request_id = req_id
        bar = getattr(self, "_formula_bar", None)
        if bar is not None:
            bar._set_preview_busy(req_id is not None)

    def _restart_interrupted_preview(self, job: tuple[Any, ...]) -> None:
        if self._preview_job is not job:
            return
        self._preview_job = None
        name, expression, on_done, editing_name, home_table_id = job
        self._preview_measure_expression_async(
            name, expression, on_done,
            editing_name=editing_name, home_table_id=home_table_id,
        )

    def create_measure(
        self,
        name: str,
        expression: str,
        *,
        description: str = "",
        display_folder: str = "",
        is_hidden: bool = False,
        home_table_id: str | None = None,
    ) -> bool:
        """Validate, evaluate, then transactionally add a local DAX measure."""
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        self._cancel_and_wait_worker()
        if not self.sourceLoaded:
            self._set_status("Import a table before creating a measure.")
            return False
        try:
            measure = normalize_measure(
                name, expression, description=description,
                display_folder=display_folder, is_hidden=is_hidden,
                home_table_id=(
                    self._active_model_table_id()
                    if home_table_id is None else home_table_id
                ),
            )
            current = list(self._project.get("model", {}).get("measures", []))
            if any(item["name"].casefold() == measure["name"].casefold() for item in current):
                raise MeasureError(f"A measure named {measure['name']!r} already exists.")
            if len(current) >= MAX_MEASURES:
                raise MeasureError(f"A model can contain at most {MAX_MEASURES} measures.")
            candidate_measures = [*current, measure]
            if self._store_tables_loaded():
                # A large table: the store must be able to compute it, or the card would refuse for ever.
                self._validate_store_measures(candidate_measures, [measure["name"]])
            else:
                table_name = self._active_model_table_name()
                filtered_rows_by_table, measure_table_context, filter_table_ids = (
                    self._report_filter_context()
                )
                active_table_id = self._active_model_table_id()
                filtered_rows = filtered_rows_by_table.get(active_table_id, list(self._rows))
                evaluate_measures(
                    candidate_measures, filtered_rows, self._headers,
                    table_name, measure_names=[measure["name"]],
                    table_context=measure_table_context,
                    relationships=self._project.get("model", {}).get("relationships", []),
                    filter_table_ids=filter_table_ids,
                    active_table_id=active_table_id or None,
                )
            next_project = deepcopy(self._project)
            next_project.setdefault("model", {}).setdefault("measures", []).append(measure)
            next_project = validate_project(next_project)
        except (MeasureError, ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not create measure: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        if self._store_tables_loaded():
            self._set_status(f"Created measure {measure['name']}")  # its value arrives from the background request
            return True
        value = self._measure_values.get(measure["name"], "—")
        self._set_status(f"Created measure {measure['name']} = {value}")
        return True

    def update_measure(
        self,
        existing_name: str,
        name: str,
        expression: str,
        *,
        description: str | None = None,
        display_folder: str | None = None,
        is_hidden: bool | None = None,
        home_table_id: str | None = None,
    ) -> bool:
        """Validate and transactionally replace one saved local DAX measure."""
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        self._cancel_and_wait_worker()
        if not self.sourceLoaded:
            self._set_status("Import a table before editing a measure.")
            return False
        try:
            current = list(self._project.get("model", {}).get("measures", []))
            index = next((
                i for i, item in enumerate(current)
                if str(item["name"]).casefold() == existing_name.casefold()
            ), None)
            if index is None:
                raise MeasureError(f"Measure {existing_name!r} no longer exists.")
            measure = normalize_measure(
                name,
                expression,
                description=(
                    current[index].get("description", "")
                    if description is None else description
                ),
                display_folder=(
                    current[index].get("display_folder", "")
                    if display_folder is None else display_folder
                ),
                is_hidden=(
                    current[index].get("is_hidden", False)
                    if is_hidden is None else is_hidden
                ),
                home_table_id=(
                    current[index].get("home_table_id")
                    if home_table_id is None else home_table_id
                ),
                format_string=current[index].get("format_string"),  # an edit keeps the saved number format
            )
            if any(
                i != index and item["name"].casefold() == measure["name"].casefold()
                for i, item in enumerate(current)
            ):
                raise MeasureError(f"A measure named {measure['name']!r} already exists.")
            candidate_measures = list(current)
            candidate_measures[index] = measure
            if self._store_tables_loaded():
                # A large table: the edited measure and every measure that uses it must be computable by the store.
                by_name = {str(item["name"]): str(item["expression"]) for item in candidate_measures}
                dependents = self._dax_route().measures_depending_on(by_name, {existing_name, measure["name"]})
                self._validate_store_measures(candidate_measures, [measure["name"], *dependents])
            else:
                filtered_rows_by_table, measure_table_context, filter_table_ids = (
                    self._report_filter_context()
                )
                active_table_id = self._active_model_table_id()
                filtered_rows = filtered_rows_by_table.get(active_table_id, list(self._rows))
                # Evaluate all measures so a rename cannot silently break dependents.
                evaluate_measures(
                    candidate_measures,
                    filtered_rows,
                    self._headers,
                    self._active_model_table_name(),
                    table_context=measure_table_context,
                    relationships=self._project.get("model", {}).get("relationships", []),
                    filter_table_ids=filter_table_ids,
                    active_table_id=active_table_id or None,
                )
            next_project = deepcopy(self._project)
            next_project.setdefault("model", {})["measures"] = candidate_measures
            if measure["name"] != existing_name:
                old_binding = _visual_measure_binding(existing_name)
                new_binding = _visual_measure_binding(measure["name"])
                for page in next_project.get("report", {}).get("pages", []):
                    for visual in page.get("visuals", []):
                        fields = visual.get("fields", {})
                        for well_fields in fields.values():
                            if not isinstance(well_fields, list):
                                continue
                            well_fields[:] = [
                                new_binding if str(item).casefold() == old_binding.casefold()
                                else item
                                for item in well_fields
                            ]
                        visual.get("field_aggregations", {}).pop(old_binding, None)
            next_project = validate_project(next_project)
        except (MeasureError, ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not update measure: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        if self._store_tables_loaded():
            self._set_status(f"Updated measure {measure['name']}")  # its value arrives from the background request
            return True
        value = self._measure_values.get(measure["name"], "—")
        self._set_status(f"Updated measure {measure['name']} = {value}")
        return True

    @Slot(str, str, result=bool)
    def setMeasureFormat(self, name: str, format_string: str) -> bool:  # noqa: N802
        """Save (a pattern from dax_format.is_measure_format) or clear ("" means General) a measure's number format.

        Display only: the measure's DAX and its results do not change. A refused pattern or an unknown measure changes nothing.
        """
        self._cancel_and_wait_worker()
        clean = "" if format_string is None else str(format_string).strip()
        try:
            current = list(self._project.get("model", {}).get("measures", []))
            index = next((
                i for i, item in enumerate(current)
                if str(item["name"]).casefold() == str(name).casefold()
            ), None)
            if index is None:
                raise MeasureError(f"Measure {name!r} no longer exists.")
            if clean and not dax_format.is_measure_format(clean):
                raise MeasureError("A measure format must be 0 or #,0, then up to 15 decimals, then an optional %.")
            if str(current[index].get("format_string") or "") == clean:
                return True  # already so: nothing changes and the project is not dirtied
            measure = deepcopy(current[index])
            measure.pop("format_string", None)
            if clean:
                measure["format_string"] = clean
            candidate_measures = list(current)
            candidate_measures[index] = measure
            next_project = deepcopy(self._project)
            next_project.setdefault("model", {})["measures"] = candidate_measures
            next_project["format_version"] = MAX_FORMAT_VERSION  # validate_project writes 95 again when no measure has a format
            next_project = validate_project(next_project)
        except (MeasureError, ProjectFileError, TypeError, ValueError) as exc:
            self._set_status(f"Could not set the format of {name}: {exc}")
            return False
        self._project = next_project
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(
            f"Set the format of {measure['name']} to {clean}" if clean else f"Cleared the format of {measure['name']}"
        )
        return True

    def remove_measure(self, name: str) -> bool:
        """Remove one measure only when the remaining model still evaluates."""
        if self._store_tables_loaded() and not self._store_s1():
            self._set_status(self._large_data_refusal("DAX measures") + self._store_refusal_note())
            return False
        self._cancel_and_wait_worker()
        if not self.sourceLoaded:
            self._set_status("Import a table before removing a measure.")
            return False
        binding = _visual_measure_binding(name).casefold()
        visual_uses = [
            str(visual.get("title", "Untitled"))
            for page in self._project.get("report", {}).get("pages", [])
            for visual in page.get("visuals", [])
            for bindings in visual.get("fields", {}).values()
            if isinstance(bindings, list)
            and any(str(item).casefold() == binding for item in bindings)
        ]
        if visual_uses:
            self._set_status(
                f"Remove {name!r} from visual {visual_uses[0]!r} before deleting the measure."
            )
            return False
        try:
            current = list(self._project.get("model", {}).get("measures", []))
            retained = [item for item in current if item["name"].casefold() != name.casefold()]
            if len(retained) == len(current):
                self._set_status(f"Measure {name!r} no longer exists.")
                return False
            if self._store_tables_loaded():
                # A delete needs no rows: only the dependent-measure check, on the model's measure texts.
                dependents = self._dax_route().measures_depending_on(
                    {str(item["name"]): str(item["expression"]) for item in current}, {name}
                )
                if dependents:
                    raise MeasureError(f"Measure {dependents[0]!r} uses {name!r}; change it before deleting.")
            else:
                filtered_rows_by_table, measure_table_context, filter_table_ids = (
                    self._report_filter_context()
                )
                active_table_id = self._active_model_table_id()
                filtered_rows = filtered_rows_by_table.get(active_table_id, list(self._rows))
                evaluate_measures(
                    retained,
                    filtered_rows,
                    self._headers,
                    self._active_model_table_name(),
                    table_context=measure_table_context,
                    relationships=self._project.get("model", {}).get("relationships", []),
                    filter_table_ids=filter_table_ids,
                    active_table_id=active_table_id or None,
                )
            next_project = deepcopy(self._project)
            next_project.setdefault("model", {})["measures"] = retained
            next_project = validate_project(next_project)
        except (MeasureError, ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not delete measure: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Deleted measure {name}")
        return True

    def _active_model_table_name(self) -> str:
        table = next(
            (item for item in self._project.get("model", {}).get("tables", [])
             if item.get("id") == self._active_source_id or item.get("source_id") == self._active_source_id),
            None,
        )
        return str(table.get("name", "")) if table else self.sourceName

    def _active_model_table_id(self) -> str:
        table = next(
            (item for item in self._table_catalog
             if item.get("sourceId") == self._active_source_id),
            None,
        )
        return str(table.get("id", "")) if table else ""

    @staticmethod
    def _model_table_for_source(
        project: dict[str, Any], source_id: str
    ) -> dict[str, Any] | None:
        return next((
            table for table in project.get("model", {}).get("tables", [])
            if table.get("id") == source_id or table.get("source_id") == source_id
        ), None)

    def _loaded_numeric_model_column(
        self, model_table_id: str, column: str
    ) -> dict[str, Any] | None:
        """Return the model record only when this is its loaded numeric source field."""
        model_table = next((
            table for table in self._project.get("model", {}).get("tables", [])
            if table.get("id") == model_table_id
        ), None)
        catalog_table = next((
            table for table in self._table_catalog
            if table.get("id") == model_table_id
        ), None)
        if model_table is None or catalog_table is None or not catalog_table.get("loaded"):
            return None
        source_id = str(model_table.get("source_id") or model_table.get("id") or "")
        candidate = self._loaded_candidates.get(source_id)
        if (
            candidate is None
            or column not in candidate.headers
            or column not in model_table.get("column_types", {})
            or model_table.get("column_types", {}).get(column)
            not in _NUMERIC_MODEL_COLUMN_TYPES
            or any(
                str(item.get("name", "")) == column
                for item in model_table.get("calculated_columns", [])
            )
        ):
            return None
        return model_table

    def _model_column_sort_table_context(
        self, model_table_id: str
    ) -> tuple[dict[str, Any] | None, ImportCandidate | None, str]:
        """Resolve a model catalog ID to its current, report-loaded source data."""
        table = next((
            item for item in self._project.get("model", {}).get("tables", [])
            if item.get("id") == model_table_id
        ), None)
        if table is None:
            return None, None, "The model table is unavailable."
        source_id = str(table.get("source_id") or table.get("id") or "")
        source = next((
            item for item in self._project.get("data_sources", [])
            if str(item.get("id", "")) == source_id
        ), None)
        if source is not None and not self._source_load_enabled(source):
            return table, None, "The source table is not enabled for report loading."
        candidate = self._loaded_candidates.get(source_id)
        if candidate is None:
            return table, None, "The source table is not currently loaded."
        return table, candidate, ""

    def _validate_model_column_sort_rule(
        self,
        model_table_id: str,
        category_column: str,
        sort_column: str,
    ) -> tuple[dict[tuple[Any, ...], tuple[str, tuple[Any, ...]]] | None, str]:
        """Validate a complete source column pair and return category order keys."""
        if self._store_tables_loaded():
            return None, self._large_data_refusal("Sort by column")
        if not category_column or not sort_column:
            return None, "Choose both a category column and a sort column."
        if category_column == sort_column:
            return None, "A column cannot sort itself."
        table, candidate, unavailable_reason = self._model_column_sort_table_context(
            model_table_id
        )
        if table is None or candidate is None:
            return None, unavailable_reason
        calculated = {
            str(item.get("name", ""))
            for item in table.get("calculated_columns", [])
            if isinstance(item, dict)
        }
        types = table.get("column_types", {})
        for column in (category_column, sort_column):
            if column in calculated:
                return None, f"{column!r} is a calculated column; choose a source column."
            if column not in candidate.headers or column not in types:
                return None, f"{column!r} is missing from the loaded source table."

        def values_and_keys(column: str) -> tuple[list[tuple[Any, tuple[Any, ...], tuple[str, tuple[Any, ...]]]], str]:
            declared_type = str(types[column])
            values: list[tuple[Any, tuple[Any, ...], tuple[str, tuple[Any, ...]]]] = []
            families: set[str] = set()
            for row_index, row in enumerate(candidate.rows, start=1):
                value = row.get(column)
                if value is None or value == "":
                    return [], f"{column!r} contains a blank value at row {row_index}."
                if is_cell_error(value):
                    return [], f"{column!r} contains a cell error at row {row_index}."
                if not is_supported_cell_value(value):
                    return [], f"{column!r} contains an unsupported value at row {row_index}."
                try:
                    order_key = _model_sort_value_key(value, declared_type)
                except (OverflowError, TypeError, ValueError, DecimalException) as exc:
                    return [], f"{column!r} {exc}."
                families.add(order_key[0])
                values.append((value, cell_key(value), order_key))
            if not values:
                return [], f"{column!r} has no nonblank values."
            if declared_type == "any" and len(families) != 1:
                return [], f"{column!r} has heterogeneous values in an any-typed column."
            if len(families) != 1:
                return [], f"{column!r} contains mixed or unsupported temporal values."
            return values, ""

        category_values, reason = values_and_keys(category_column)
        if reason:
            return None, reason
        sort_values, reason = values_and_keys(sort_column)
        if reason:
            return None, reason
        if len(category_values) != len(sort_values):
            return None, "The loaded source rows do not align for the selected columns."

        category_to_sort: dict[tuple[Any, ...], tuple[str, tuple[Any, ...]]] = {}
        typed_category_to_sort: dict[
            tuple[str, tuple[Any, ...]], tuple[str, tuple[Any, ...]]
        ] = {}
        typed_sort_to_category: dict[
            tuple[str, tuple[Any, ...]], tuple[str, tuple[Any, ...]]
        ] = {}
        for (_category_value, category_key, category_order), (
            _sort_value, _sort_key, sort_order,
        ) in zip(category_values, sort_values):
            previous_sort = typed_category_to_sort.get(category_order)
            if previous_sort is not None and previous_sort != sort_order:
                return None, f"{category_column!r} maps to more than one {sort_column!r} value."
            previous_category = typed_sort_to_category.get(sort_order)
            if previous_category is not None and previous_category != category_order:
                return None, f"{sort_column!r} maps to more than one {category_column!r} value."
            typed_category_to_sort[category_order] = sort_order
            typed_sort_to_category[sort_order] = category_order
            category_to_sort[category_key] = sort_order
        return category_to_sort, ""

    @Slot(str, str, str, result=bool)
    def set_model_column_sort_by(
        self, model_table_id: str, category_column: str, sort_column: str
    ) -> bool:
        """Persist a valid one-to-one Sort by Column rule transactionally."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Sort by column"))
            return False
        category_column, sort_column = str(category_column), str(sort_column)
        if sort_column == "":
            return self.clear_model_column_sort_by(model_table_id, category_column)
        sort_order, reason = self._validate_model_column_sort_rule(
            model_table_id, category_column, sort_column
        )
        table = next((
            item for item in self._project.get("model", {}).get("tables", [])
            if item.get("id") == model_table_id
        ), None)
        if sort_order is None or table is None:
            if table is not None and category_column not in table.get("column_sort_by", {}):
                self._column_sort_attempt_statuses[(model_table_id, category_column)] = {
                    "active": False, "reason": reason or "The sort rule is invalid.",
                }
                self._refresh_model_view()
                self.stateChanged.emit()
            self._set_status(f"Could not set Sort by Column: {reason}")
            return False
        current = table.get("column_sort_by", {}).get(category_column)
        if current == sort_column:
            self._column_sort_attempt_statuses.pop((model_table_id, category_column), None)
            self._refresh_model_view()
            return True
        try:
            next_project = deepcopy(self._project)
            next_table = next(
                item for item in next_project.get("model", {}).get("tables", [])
                if item.get("id") == model_table_id
            )
            next_table.setdefault("column_sort_by", {})[category_column] = sort_column
            next_project = validate_project(next_project)
        except (ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not set Sort by Column: {exc}")
            return False
        self._project = next_project
        self._column_sort_attempt_statuses.pop((model_table_id, category_column), None)
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Set {category_column!r} to sort by {sort_column!r}.")
        return True

    @Slot(str, str, result=bool)
    def clear_model_column_sort_by(self, model_table_id: str, category_column: str) -> bool:
        """Clear one saved mapping even when its source field is dormant or missing."""
        table = next((
            item for item in self._project.get("model", {}).get("tables", [])
            if item.get("id") == model_table_id
        ), None)
        if table is None:
            self._set_status("The model table is unavailable.")
            return False
        current = table.get("column_sort_by", {})
        has_rule = category_column in current
        had_attempt = (model_table_id, category_column) in self._column_sort_attempt_statuses
        if not has_rule and not had_attempt:
            return False
        next_project = deepcopy(self._project)
        next_table = next(
            item for item in next_project.get("model", {}).get("tables", [])
            if item.get("id") == model_table_id
        )
        next_table.setdefault("column_sort_by", {}).pop(category_column, None)
        self._project = validate_project(next_project)
        self._column_sort_attempt_statuses.pop((model_table_id, category_column), None)
        self._dirty = self._dirty or has_rule
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        if has_rule:
            self._set_status(f"Cleared Sort by Column for {category_column!r}.")
        return True

    @Slot(str, str, result=bool)
    def edit_model_column_group_by(self, model_table_id: str, column: str) -> bool:
        """Edit the same-table GroupByColumns metadata for one loaded column."""
        model_table = next((
            item for item in self._project.get("model", {}).get("tables", [])
            if str(item.get("id") or item.get("source_id") or "") == model_table_id
        ), None)
        if model_table is None:
            self._set_status("The model table is unavailable.")
            return False
        source_id = str(model_table.get("source_id") or model_table.get("id") or "")
        candidate = self._loaded_candidates.get(source_id)
        if candidate is None or column not in candidate.headers:
            self._set_status("Group by columns requires a loaded source column.")
            return False

        current = list(model_table.get("group_by_columns", {}).get(column, []))
        dialog_headers = list(dict.fromkeys([
            *(str(header) for header in candidate.headers),
            *current,
        ]))
        dialog = GroupByColumnsDialog(
            str(model_table.get("name") or source_id),
            column,
            dialog_headers,
            current,
            available_headers=[str(header) for header in candidate.headers],
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        selected = dialog.selected_columns
        if selected == current:
            self._set_status("No Group by columns changes to save.")
            return True

        try:
            next_project = deepcopy(self._project)
            next_table = next(
                item for item in next_project.get("model", {}).get("tables", [])
                if str(item.get("id") or item.get("source_id") or "") == model_table_id
            )
            group_by = next_table.setdefault("group_by_columns", {})
            if selected:
                group_by[column] = selected
            else:
                group_by.pop(column, None)
            next_project = validate_project(next_project)
        except (ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not update Group by columns: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_model_view()
        self.stateChanged.emit()
        self._set_status(f"Updated Group by columns for {column!r}.")
        return True

    @Slot(str, str, result=bool)
    def set_model_key_column(self, model_table_id: str, column: str) -> bool:
        """Set or clear one unique loaded source column as this table's key."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Key column"))
            return False
        column = str(column)
        model_table = next((
            item for item in self._project.get("model", {}).get("tables", [])
            if str(item.get("id") or item.get("source_id") or "") == model_table_id
        ), None)
        if model_table is None:
            self._set_status("The model table is unavailable.")
            return False
        source_id = str(model_table.get("source_id") or model_table.get("id") or "")
        current = str(model_table.get("key_column") or "")
        if current == column:
            return True
        if column:
            candidate = self._loaded_candidates.get(source_id)
            if candidate is None or column not in candidate.headers:
                self._set_status("Key column requires a loaded source column.")
                return False
            column_types = model_table.get("column_types", {})
            column_type = (
                str(column_types.get(column, "text"))
                if isinstance(column_types, dict)
                else "text"
            )
            seen_values: set[tuple[str, Any]] = set()
            try:
                for row in candidate.rows:
                    if not isinstance(row, dict):
                        self._set_status("Could not validate key values in the loaded table.")
                        return False
                    value_key = _relationship_value_key(row.get(column), column_type)
                    if value_key in seen_values:
                        self._set_status(
                            f"{column!r} cannot be the key column because its values are not unique."
                        )
                        return False
                    seen_values.add(value_key)
            except RelationshipError as exc:
                self._set_status(f"Could not validate key column {column!r}: {exc}")
                return False

        try:
            next_project = deepcopy(self._project)
            next_table = next(
                item for item in next_project.get("model", {}).get("tables", [])
                if str(item.get("id") or item.get("source_id") or "") == model_table_id
            )
            next_table["key_column"] = column or None
            next_project = validate_project(next_project)
        except (ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not update key column: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_model_view()
        self.stateChanged.emit()
        self._set_status(
            f"Set {column!r} as the key column." if column else "Cleared the table key column."
        )
        return True

    def _active_model_column_sort_order(
        self,
        model_table_id: str,
        category_column: str,
        row_context_table_id: str,
        category_values: dict[tuple[Any, ...], Any] | None = None,
    ) -> dict[tuple[Any, ...], tuple[str, tuple[Any, ...]]] | None:
        """Return an active order only for the field's own row context."""
        if not model_table_id or model_table_id != row_context_table_id:
            return None
        order = self._column_sort_orders.get((model_table_id, category_column))
        if order is None:
            return None
        if category_values is not None and any(key not in order for key in category_values):
            return None
        return order

    @staticmethod
    def _ordered_category_keys(
        keys: set[tuple[Any, ...]] | list[tuple[Any, ...]],
        model_order: dict[tuple[Any, ...], tuple[str, tuple[Any, ...]]] | None,
        fallback_key: Any,
    ) -> list[tuple[Any, ...]]:
        if model_order is None:
            return sorted(keys, key=fallback_key)
        return sorted(keys, key=lambda key: (model_order[key], repr(key)))

    @Slot(str, str, str, result=bool)
    def set_column_default_summarization(
        self, model_table_id: str, column: str, summarization: str
    ) -> bool:
        if (
            not isinstance(summarization, str)
            or summarization not in _MODEL_COLUMN_SUMMARIZATIONS
        ):
            self._set_status("Choose Auto, Sum, Average, or Count.")
            return False
        table = self._loaded_numeric_model_column(model_table_id, column)
        if table is None:
            self._set_status(
                "Default summarization requires a loaded numeric source column in the selected model table."
            )
            return False
        current = table.get("column_summarizations", {}).get(column)
        if current == summarization:
            return True
        try:
            next_project = deepcopy(self._project)
            next_table = next(
                item for item in next_project.get("model", {}).get("tables", [])
                if item.get("id") == model_table_id
            )
            next_table.setdefault("column_summarizations", {})[column] = summarization
            next_project = validate_project(next_project)
        except (ProjectFileError, StopIteration, TypeError, ValueError) as exc:
            self._set_status(f"Could not update default summarization: {exc}")
            return False

        self._project = next_project
        self._dirty = True
        self._refresh_model_view()
        self.stateChanged.emit()
        self._set_status(f"Set {column!r} default summarization to {summarization.title()}.")
        return True

    def _model_column_default_summarization(
        self, model_table_id: str, column: str
    ) -> str | None:
        table = self._loaded_numeric_model_column(model_table_id, column)
        if table is None:
            return None
        value = table.get("column_summarizations", {}).get(column)
        return value if value in _MODEL_COLUMN_SUMMARIZATIONS else None

    def _source_initial_column_types(
        self,
        source: dict[str, Any],
        project: dict[str, Any],
        raw: ImportCandidate,
        *,
        dependency_types: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, str]:
        """Return the column types of ``raw`` before the source's steps, the ones the model applies afterwards.

        A file, web, folder, SQL or inline source is typed by what the import detected in its cells. A saved query
        keeps the types of the queries it reads (a text column that holds "2" stays text); only a query that has
        no inherited types is detected from its cells. Custom-column formulas read cells as these types."""
        types: dict[str, str] = {}
        if source.get("kind") == "query":
            types = self._query_input_column_types(
                source, project, candidate=raw, dependency_types=dependency_types
            )
        return types or source_types_of_candidate(raw)

    @classmethod
    def _query_input_column_types(
        cls,
        source: dict[str, Any],
        project: dict[str, Any],
        *,
        candidate: ImportCandidate | None = None,
        dependency_types: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, str]:
        """Return inherited or reconciled types before a saved query's steps."""
        definition = source.get("query_definition", {})
        dependencies = definition.get("source_ids", [])
        operation = definition.get("operation")
        if operation not in {"reference", "append", "merge"}:
            return {}

        tables_by_source = {
            str(table.get("source_id") or table.get("id", "")): table
            for table in project.get("model", {}).get("tables", [])
        }

        def source_types(source_id: str) -> dict[str, str]:
            supplied = (dependency_types or {}).get(source_id)
            table = tables_by_source.get(source_id)
            calculated = {
                str(item.get("name", ""))
                for item in (table or {}).get("calculated_columns", [])
            }
            if supplied:
                return {
                    str(name): str(value)
                    for name, value in supplied.items()
                    if str(name) not in calculated
                }
            if table is None:
                return {}
            return {
                str(name): str(value)
                for name, value in table.get("column_types", {}).items()
                if str(name) not in calculated
            }

        if operation == "reference" and len(dependencies) == 1:
            return source_types(str(dependencies[0]))
        if len(dependencies) != 2:
            return {}
        left_id, right_id = (str(item) for item in dependencies)
        left_types = source_types(left_id)
        right_types = source_types(right_id)
        if operation == "append":
            headers = (
                list(candidate.headers)
                if candidate is not None
                else list(left_types)
            )
            return {
                header: (
                    left_types.get(header, "text")
                    if left_types.get(header, "text") == right_types.get(header, "text")
                    else "text"
                )
                for header in headers
            }
        if operation == "merge" and candidate is not None:
            column_sources = candidate.options.get("column_sources", {})
            if isinstance(column_sources, dict):
                result: dict[str, str] = {}
                for header in candidate.headers:
                    origin = column_sources.get(header, {})
                    if not isinstance(origin, dict):
                        result[header] = "text"
                    elif origin.get("side") == "right":
                        result[header] = right_types.get(
                            str(origin.get("column", "")), "text"
                        )
                    else:
                        result[header] = left_types.get(
                            str(origin.get("column", "")), "text"
                        )
                return result
        return {}

    def _apply_calculated_columns(
        self,
        source_id: str,
        candidate: ImportCandidate,
        *,
        project: dict[str, Any] | None = None,
        column_types: dict[str, str] | None = None,
    ) -> tuple[ImportCandidate, dict[str, str]]:
        """Materialize model calculations after query steps for one table."""
        # Decide ONLY from the candidate, never from controller state or source.get("store").
        # Calculated columns are skipped only for a candidate that is itself a StoreCandidate.
        mod = sys.modules.get("analytics_studio.store.candidate")
        is_store = mod is not None and isinstance(candidate, getattr(mod, "StoreCandidate", ()))
        if is_store:
            return candidate, {}
        document = project or self._project
        table = self._model_table_for_source(document, source_id)
        if table is None:
            return candidate, {}
        effective_types = dict(table.get("column_types", {}))
        if column_types is not None:
            effective_types.update(column_types)
        definitions = table.get("calculated_columns", [])
        if definitions:
            self._cancel_and_wait_worker()
            headers, rows, type_map = evaluate_calculated_columns(
                definitions,
                candidate.rows,
                candidate.headers,
                str(table.get("name", "")),
            )
            candidate = ImportCandidate(
                kind=candidate.kind,
                headers=headers,
                rows=rows,
                options=dict(candidate.options),
                notices=list(candidate.notices),
            )
        else:
            type_map = {}
        effective_types.update(type_map)
        date_column = table.get("date_column")
        if date_column is not None:
            if date_column not in candidate.headers:
                raise DateTableError(
                    f"Marked date column {date_column!r} is no longer present in "
                    f"{table.get('name', 'the model table')!r}."
                )
            column_type = str(effective_types.get(date_column, ""))
            validate_date_table_rows(candidate.rows, str(date_column), column_type)
        return candidate, type_map

    def _measure_table_context(
        self,
        filter_rows_by_table: dict[str, list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        if self._store_tables_loaded():
            raise MeasureError(self._large_data_refusal("DAX measures"))
        filter_rows_by_table = filter_rows_by_table or {}
        context = []
        # Power BI keeps query parameters, custom functions, queries with load off and query folders in the model
        # (INFO.EXPRESSIONS, INFO.QUERYGROUPS); a folder source also adds its helper queries.
        model_expressions = bool(
            self._project.get("query_parameters")
            or self._project.get("query_functions")
            or any(
                source.get("query_group") or source.get("kind") == "folder"
                for source in self._project.get("data_sources", [])
                if isinstance(source, dict)
            )
            or any(not (table.get("loaded") and table.get("loadEnabled")) for table in self._table_catalog)
        )
        for table in self._table_catalog:
            if not (table.get("loaded") and table.get("loadEnabled")):
                continue
            source_id = str(table.get("sourceId", ""))
            candidate = self._loaded_candidates.get(source_id)
            if candidate is None:
                continue
            table_id = str(table.get("id", ""))
            model_table = self._model_table_for_source(self._project, source_id) or {}
            # Model settings that change what INFO.* would report (IsKey, SortByColumn, SummarizeBy, calculated columns, ...)
            customised = [
                setting for setting in (
                    "calculated_columns", "column_summarizations", "column_sort_by", "group_by_columns", "key_column",
                )
                if model_table.get(setting)
            ]
            context.append({
                "id": table_id,
                "name": str(table.get("name", table_id)),
                "headers": list(candidate.headers),
                "rows": candidate.rows,
                "column_types": dict(table.get("columnTypes", {})),
                "date_column": str(table.get("dateColumn") or ""),
                "model_customised": customised,
                "model_expressions": model_expressions,
                "filter_column_rows": {},
                "filter_column_blank_allowed": {},
                "filter_context_complete": True,
                **({"filter_rows": filter_rows_by_table[table_id]}
                   if table_id in filter_rows_by_table else {}),
            })
        return context

    def _active_column_type_map(self, source_id: str | None = None) -> dict[str, str]:
        source_id = self._active_source_id if source_id is None else source_id
        table = next(
            (item for item in self._project.get("model", {}).get("tables", [])
             if item.get("id") == source_id or item.get("source_id") == source_id),
            None,
        )
        stored = table.get("column_types", {}) if table else {}
        if not isinstance(stored, dict):
            return {}
        return {str(column): str(type_name) for column, type_name in stored.items()}

    
    @Slot(str)
    def set_view_as_role(self, role_name: str) -> None:
        """Keep legacy callers from mistaking role preview for enforced RLS."""
        self._set_status(
            "Role previews and row-level security are unavailable in this release."
        )

    def _report_filter_context(
        self,
        visual_name: str | None = None,
        *,
        include_highlights: bool = False,
    ) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], set[str]]:
        """Build page context plus optional filters for one report visual."""
        if self._store_tables_loaded():
            self._notice_silent_refusal("Report filters")
            return {}, [], set()
        cache_key = (visual_name, include_highlights)
        cached = self._report_filter_context_cache.get(cache_key)
        if cached is not None:
            rows_by_id, context, filter_table_ids, error = cached
            self._filter_context_error = error
            return rows_by_id, context, filter_table_ids

        self._region_column = _report_field(self._headers, "region") if self.sourceLoaded else None
        conditions: defaultdict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        active_table_id = self._active_model_table_id()
        if self._current_region is not None and self._region_column and active_table_id:
            conditions[active_table_id].append((
                self._region_column,
                {
                    "clauses": [{"operator": "equals", "value": self._current_region}],
                    "logic": "and",
                },
            ))



        page = self._active_page()
        saved_report_filters = self._project.get("report", {}).get("filters", [])
        saved_page_filters = page.get("filters", []) if page else []
        saved_visual_filters = [
            visual_filter for visual_filter in (page.get("visual_filters", []) if page else [])
            if visual_name is not None and visual_filter.get("visual_name") == visual_name
        ]
        for report_filter in saved_report_filters:
            table_id = str(report_filter.get("table_id", ""))
            column = str(report_filter.get("column", ""))
            conditions[table_id].append((column, report_filter))
        for page_filter in saved_page_filters:
            table_id = str(page_filter.get("table_id", ""))
            column = str(page_filter.get("column", ""))
            conditions[table_id].append((column, page_filter))
        for visual_filter in saved_visual_filters:
            if any(
                clause.get("operator") == _REPORT_FILTER_TOP_N
                for clause in visual_filter.get("clauses", [])
            ):
                continue
            table_id = str(visual_filter.get("table_id", ""))
            column = str(visual_filter.get("column", ""))
            conditions[table_id].append((column, visual_filter))

        context = self._measure_table_context()
        contexts_by_id = {str(table["id"]): table for table in context}

        def visual_category_binding(source_visual: dict[str, Any]) -> tuple[str, str] | None:
            fields = source_visual.get("fields", {})
            preferred_table_id = str(
                source_visual.get("table_id") or self._active_model_table_id()
            )
            if source_visual.get("type") == "table":
                table = contexts_by_id.get(preferred_table_id)
                if table is None:
                    return None
                table_fields = fields.get("Fields", [])
                if not isinstance(table_fields, list):
                    return None
                for binding in table_fields:
                    if isinstance(binding, dict):
                        column = str(binding.get("column", ""))
                    elif isinstance(binding, (list, tuple)):
                        if len(binding) >= 2:
                            table_id, column = str(binding[0]), str(binding[1])
                            candidate_table = contexts_by_id.get(table_id)
                            if candidate_table is not None and column in candidate_table["headers"]:
                                return table_id, column
                            continue
                        column = str(binding[0]) if binding else ""
                    else:
                        column = str(binding)
                    if _visual_measure_name(column) is not None:
                        continue
                    if column in table["headers"]:
                        return preferred_table_id, column
                return None
            if source_visual.get("type") == "scatter":
                well_order = ("Details", "Legend", "X-axis")
            elif source_visual.get("type") == "kpi":
                well_order = ("Trend axis",)
            elif source_visual.get("type") in {"map", "filledMap", "shapeMap"}:
                well_order = ("Location",)
            else:
                well_order = ("Rows", "Fields", "Field", "X-axis", "Category")
            for well_name in well_order:
                well_fields = fields.get(well_name, [])
                if not isinstance(well_fields, list) or not well_fields:
                    continue
                if len(well_fields) >= 2:
                    table_id, column = str(well_fields[0]), str(well_fields[1])
                    table = contexts_by_id.get(table_id)
                    if table is not None and column in table["headers"]:
                        return table_id, column
                binding = well_fields[0]
                if isinstance(binding, dict):
                    table_id = str(binding.get("table_id", preferred_table_id))
                    column = str(binding.get("column", ""))
                    table = contexts_by_id.get(table_id)
                    if table is not None and column in table["headers"]:
                        return table_id, column
                    continue
                if isinstance(binding, (list, tuple)):
                    if len(binding) >= 2:
                        table_id, column = str(binding[0]), str(binding[1])
                        table = contexts_by_id.get(table_id)
                        if table is not None and column in table["headers"]:
                            return table_id, column
                    if not binding:
                        continue
                    binding = binding[0]
                if not isinstance(binding, str):
                    continue
                candidates = [
                    (table_id, table) for table_id, table in contexts_by_id.items()
                    if binding in table["headers"]
                ]
                if preferred_table_id in contexts_by_id:
                    preferred = contexts_by_id[preferred_table_id]
                    if binding in preferred["headers"]:
                        return preferred_table_id, binding
                if len(candidates) == 1:
                    return candidates[0][0], binding
                active_table_id = self._active_model_table_id()
                if (
                    active_table_id in contexts_by_id
                    and binding in contexts_by_id[active_table_id]["headers"]
                ):
                    return active_table_id, binding
            return None

        for source_visual_title, selected_values in self._cross_filters.items():
            if source_visual_title == visual_name or not isinstance(selected_values, list):
                continue
            source_visual = next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == source_visual_title
            ), None)
            if source_visual is None or not selected_values:
                continue
            target_visual = next((
                item for item in (page.get("visuals", []) if page else [])
                if isinstance(item, dict) and item.get("title") == visual_name
            ), None)
            if target_visual is not None:
                mode = self._visual_interaction_mode(source_visual, target_visual)
                if mode == "none" or (mode == "highlight" and not include_highlights):
                    continue
            else:
                target_modes = [
                    self._visual_interaction_mode(source_visual, target)
                    for target in (page.get("visuals", []) if page else [])
                    if isinstance(target, dict) and target is not source_visual
                ]
                if include_highlights:
                    if "highlight" not in target_modes and "filter" not in target_modes:
                        continue
                elif "filter" not in target_modes:
                    continue
            binding = visual_category_binding(source_visual)
            month_bucket = False
            if binding is None:
                active_table_id = self._active_model_table_id()
                active_table = contexts_by_id.get(active_table_id)
                if active_table is not None:
                    if source_visual_title == "Region revenue":
                        column = _report_field(active_table["headers"], "region")
                    elif source_visual_title == "Monthly revenue":
                        column = _report_field(active_table["headers"], "date")
                        month_bucket = column is not None
                    else:
                        column = None
                    if column:
                        binding = (active_table_id, column)
            if binding is None:
                continue
            table_id, column = binding
            if month_bucket:
                cross_filter = {
                    "clauses": [
                        {"operator": "report_month", "value": str(value)}
                        for value in selected_values
                    ],
                    "logic": "or",
                }
            else:
                cross_filter = {
                    "clauses": [{
                        "operator": "is_any_of",
                        "values": [str(value) for value in selected_values],
                    }],
                    "logic": "and",
                }
            conditions[table_id].append((column, cross_filter))

        saved_filters = [*saved_report_filters, *saved_page_filters, *saved_visual_filters]
        def filter_references_unavailable_field(report_filter: dict[str, Any]) -> bool:
            table_id = str(report_filter.get("table_id", ""))
            table = contexts_by_id.get(table_id)
            if table is None or str(report_filter.get("column", "")) not in table["headers"]:
                return True
            for clause in report_filter.get("clauses", []):
                if clause.get("operator") != _REPORT_FILTER_TOP_N:
                    continue
                order_by = clause.get("order_by", {})
                order_table_id = str(order_by.get("table_id", ""))
                order_table = contexts_by_id.get(order_table_id)
                if order_table is None or str(order_by.get("column", "")) not in order_table["headers"]:
                    return True
            return False

        has_unavailable_filter = any(
            filter_references_unavailable_field(report_filter)
            for report_filter in saved_filters
        )
        has_incompatible_relative_date = False
        has_incompatible_relative_time = False
        has_unsupported_top_n_filter = False
        for report_filter in saved_filters:
            table_id = str(report_filter.get("table_id", ""))
            column = str(report_filter.get("column", ""))
            table = contexts_by_id.get(table_id)
            if (
                table is not None
                and column in table["headers"]
                and str(table.get("column_types", {}).get(column, "text")) != "date"
                and _report_filter_has_relative_date(report_filter)
            ):
                has_incompatible_relative_date = True
            if (
                table is not None
                and column in table["headers"]
                and str(table.get("column_types", {}).get(column, "text")) != "datetime"
                and _report_filter_has_relative_time(report_filter)
            ):
                has_incompatible_relative_time = True
            for clause in report_filter.get("clauses", []):
                if clause.get("operator") != _REPORT_FILTER_TOP_N:
                    continue
                order_by = clause.get("order_by", {})
                order_table_id = str(order_by.get("table_id", ""))
                order_table = contexts_by_id.get(order_table_id)
                expected_region = _report_field(table["headers"], "region") if table else None
                if (
                    visual_name != "Region revenue"
                    or table_id != active_table_id
                    or column != expected_region
                    or order_table_id != active_table_id
                    or order_table is None
                    or str(order_by.get("column", "")) not in order_table["headers"]
                ):
                    has_unsupported_top_n_filter = True
        filter_messages = []
        if has_unavailable_filter:
            filter_messages.append(
                "A saved filter refers to a field that is not currently loaded; it is ignored."
            )
        if has_incompatible_relative_date:
            filter_messages.append(
                "Saved relative-date filters need Date-typed fields; those rules are ignored."
            )
        if has_incompatible_relative_time:
            filter_messages.append(
                "Saved relative-time filters need Date/time-typed fields; those rules are ignored."
            )
        if has_unsupported_top_n_filter:
            filter_messages.append(
                "Saved Top N filters apply only to the active table's Region revenue chart fields; unsupported rules are ignored."
            )
        unavailable_message = " ".join(filter_messages)
        filter_table_ids: set[str] = set()
        explicit_rows: dict[str, list[dict[str, Any]]] = {}
        for table_id, table_conditions in conditions.items():
            table = contexts_by_id.get(table_id)
            if table is None or any(column not in table["headers"] for column, _ in table_conditions):
                continue
            compiled_conditions = []
            for column, report_filter in table_conditions:
                column_type = str(table.get("column_types", {}).get(column, "text"))
                if column_type != "date" and _report_filter_has_relative_date(report_filter):
                    continue
                if column_type != "datetime" and _report_filter_has_relative_time(report_filter):
                    continue
                compiled_conditions.append((
                    column,
                    _compile_report_filter(
                        report_filter,
                        column_type,
                        self._relative_filter_anchor_date,
                        self._relative_filter_anchor_time,
                    ),
                ))
            if not compiled_conditions:
                continue
            filtered_rows = [
                row for row in table["rows"]
                if all(_report_filter_matches(
                    row.get(column), report_filter,
                    str(table.get("column_types", {}).get(column, "text")),
                ) for column, report_filter in compiled_conditions)
            ]
            table["filter_rows"] = filtered_rows
            table["filter_column_rows"] = {
                column: [
                    row_index
                    for row_index, row in enumerate(table["rows"])
                    if all(
                        _report_filter_matches(
                            row.get(filtered_column), report_filter,
                            str(table.get("column_types", {}).get(filtered_column, "text")),
                        )
                        for filtered_column, report_filter in compiled_conditions
                        if filtered_column == column
                    )
                ]
                for column, _report_filter in compiled_conditions
            }
            table["filter_column_blank_allowed"] = {
                column: all(
                    _report_filter_matches(
                        "", report_filter,
                        str(table.get("column_types", {}).get(column, "text")),
                    )
                    for filtered_column, report_filter in compiled_conditions
                    if filtered_column == column
                )
                for column, _report_filter in compiled_conditions
            }
            explicit_rows[table_id] = filtered_rows
            filter_table_ids.add(table_id)

        if not filter_table_ids:
            rows_by_id = {table_id: list(table["rows"]) for table_id, table in contexts_by_id.items()}
            self._filter_context_error = unavailable_message
            # Do NOT return early entirely! Cross-filters still need to apply.

        try:
            rows_by_id = propagate_relationship_filters(
                context,
                self._project.get("model", {}).get("relationships", []),
                filter_table_ids,
            )
            self._filter_context_error = unavailable_message
        except RelationshipError as exc:
            self._filter_context_error = " ".join(
                message for message in (unavailable_message, str(exc)) if message
            )
            if self._cross_filters:
                rows_by_id = {table_id: [] for table_id in contexts_by_id}
                source_visual = next((
                    item for item in (page.get("visuals", []) if page else [])
                    if isinstance(item, dict)
                    and item.get("title") == visual_name
                    and visual_name in self._cross_filters
                ), None)
                if source_visual is not None:
                    binding = visual_category_binding(source_visual)
                    source_table_id = (
                        binding[0] if binding
                        else str(source_visual.get("table_id") or active_table_id)
                    )
                    if source_table_id in contexts_by_id:
                        rows_by_id[source_table_id] = explicit_rows.get(
                            source_table_id,
                            list(contexts_by_id[source_table_id]["rows"]),
                        )
            else:
                rows_by_id = {
                    table_id: explicit_rows.get(table_id, list(table["rows"]))
                    for table_id, table in contexts_by_id.items()
                }
            
        result = (rows_by_id, context, filter_table_ids)
        self._report_filter_context_cache[cache_key] = (
            *result,
            self._filter_context_error,
        )
        return result

    def _query_input_candidates(
        self,
        overrides: dict[str, ImportCandidate] | None = None,
    ) -> dict[str, ImportCandidate]:
        """Return error-bearing query outputs with the model cache as fallback."""
        candidates = dict(self._loaded_candidates)
        candidates.update(self._query_candidates)
        candidates.update(overrides or {})
        return candidates

    def _m_query_file_bytes(self, source: dict[str, Any]) -> dict[str, bytes]:
        """The bytes of the files a query script reads (CSV1). Each stored path is resolved like a source path, then read;
        a missing or refused file raises TransformationError, so the query keeps its previous data."""
        used = set(script_file_paths(str(source.get("m_script", ""))))  # only the files the script reads
        files: dict[str, bytes] = {}
        for entry in source.get("files", []):
            if str(entry["script_path"]) not in used:
                continue
            try:
                resolved = self._resolved_source_path({"path": entry["path"]})
            except (RuntimeError, ValueError, OSError) as exc:
                raise TransformationError(f"The file for this query cannot be opened: {entry['path']!r}.") from exc
            files[str(entry["script_path"])] = read_query_file(str(resolved))
        return files

    def _script_query_file_path(self, stored_path: str) -> str:
        """The Mac path a script query's stored file resolves to (S2b-2). Refused when it cannot be resolved."""
        try:
            return str(self._resolved_source_path({"path": stored_path}))
        except (RuntimeError, ValueError, OSError) as exc:
            raise TransformationError(f"The file for this query cannot be opened: {stored_path!r}.") from exc

    def _script_query_edit_refusal(
        self,
        source_id: str,
        staged_record: dict[str, Any],
        final_candidate: ImportCandidate,
        final_types: dict[str, str],
        added_columns: list[str],
    ) -> str | None:
        """Checks for an edited script at the editor's Done, before anything is staged (S2b-2).
        Returns the refusal text, or None when the edit may be staged."""
        next_project = deepcopy(self._project)
        record = next(
            (item for item in next_project.get("data_sources", []) if str(item.get("id", "")) == source_id),
            None,
        )
        if record is None:
            # A staged copy (duplicate) is not in the project yet: check it as the commit will add it
            record = deepcopy(staged_record)
            next_project.setdefault("data_sources", []).append(record)
        record["m_script"] = str(staged_record["m_script"])
        if staged_record.get("files"):
            record["files"] = deepcopy(staged_record["files"])
        else:
            record.pop("files", None)
        table = self._model_table_for_source(next_project, source_id) or {}
        taken = {str(item.get("name", "")).casefold() for item in table.get("calculated_columns", [])}
        taken.update(
            str(item.get("name", "")).casefold()
            for item in next_project.get("model", {}).get("measures", [])
        )
        for column in added_columns:
            if column.casefold() in taken:
                return (
                    f"The added column {column!r} has the same name as a calculated column or a measure. "
                    "Rename it in the script."
                )
        try:
            validate_project(next_project)
            calculated, _calculated_types = self._apply_calculated_columns(
                source_id, final_candidate, project=next_project, column_types=final_types,
            )
            # The downstream queries (with their calculated columns and marked date tables) are checked the way the
            # commit checks them, so a relationship or date-table refusal is found here, before anything is staged.
            dependent_candidates, _dependent_types, _dependent_queries = self._rebuild_query_dependents(
                next_project, {source_id: calculated}, base_query_candidates={source_id: final_candidate},
            )
            relationship_candidates = {source_id: calculated}
            relationship_candidates.update(dependent_candidates)
            self._validate_loaded_relationship_candidates(next_project, relationship_candidates)
        except (OSError, ProjectFileError, QueryError, TransformationError, TypeError, ValueError) as exc:
            if "ordered column schema" in str(exc):
                return "An append needs the same columns in the same order."
            return str(exc)
        return None

    def _raw_candidate_for_source(self, source: dict[str, Any]) -> ImportCandidate:
        source_id = str(source.get("id", ""))
        if source.get("store"):
            source_name = source.get("name", source_id)
            raise ValueError(f"{source_name} is a large-data table. Import the file again to reload it.")
        if source.get("kind") == "inline":
            headers = list(source["headers"])
            rows = [
                {header: row[header] for header in headers}
                for row in source["rows"]
            ]
            candidate = ImportCandidate("inline", headers, rows, {"name": source["name"]}, [])
        elif source.get("kind") == "query":
            return self._query_candidate(
                source, self._query_input_candidates(), project=self._project
            )
        elif source.get("kind") == "sql_server":
            candidate = self._sql_server_candidate_for_source(source)
        elif source.get("kind") == "odata":
            candidate = self._odata_candidate_for_source(source)
        elif source.get("kind") == "web":
            candidate = self._web_candidate_for_source(source)
        elif source.get("kind") == "m_query":
            candidate = evaluate_m_query(
                str(source.get("m_script", "")), source_id, str(source.get("name", source_id)),
                files=self._m_query_file_bytes(source),
            )
        else:
            path = self._resolved_source_path(source)
            if source.get("kind") == "folder":
                candidate = parse_folder(path, options=source.get("parser_options", {}))
            else:
                candidate = parse_file(
                    path,
                    options=source.get("parser_options", self._active_parser_options),
                    expected_kind=source.get("kind"),
                )
        candidate.set_source_identity(
            source_id,
            preserve_origins=source.get("kind") == "folder",
        )
        return candidate

    def _raw_candidate_for_edit(self, source: dict[str, Any]) -> ImportCandidate:
        """Rows an edit builds on. A script query keeps the rows of its last Refresh or open, so an
        edit never publishes a second random or file-read result that the commit would then reject."""
        if source.get("kind") == "m_query":
            return self._session_raw_candidate_for_source(source)
        return self._raw_candidate_for_source(source)

    def _session_raw_candidate_for_source(
        self, source: dict[str, Any]
    ) -> ImportCandidate:
        """Refresh local sources, while keeping inactive remote connectors cache-only."""
        source_id = str(source.get("id", ""))
        if source.get("kind") == "m_query":
            # A script query is evaluated only on Refresh or project open; an
            # open Power Query session reuses the rows it already has.
            cached_script = self._raw_candidates.get(source_id)
            if cached_script is not None:
                return cached_script
            evaluated_script = self._raw_candidate_for_source(source)
            self._raw_candidates[source_id] = evaluated_script
            return evaluated_script
        if source_id == self._active_source_id or source.get("kind") == "query":
            return self._raw_candidate_for_source(source)
        if source.get("kind") in {"sql_server", "odata", "web"}:
            cached = self._raw_candidates.get(source_id)
            if cached is not None:
                return cached
            raise ValueError(
                "This connector has no cached source preview. Load or refresh it before editing its query."
            )
        # Local paths are inexpensive and side-effect free to read. Refresh their
        # previews when navigating so edits never apply to an obsolete file snapshot.
        return self._raw_candidate_for_source(source)

    def _refresh_transform_query_preview(
        self,
        target_id: str,
        session_queries: dict[str, dict[str, Any]] | None = None,
        session_parameter_values: dict[str, Any] | None = None,
    ) -> tuple[
        ImportCandidate,
        dict[str, str],
        dict[str, tuple[
            ImportCandidate,
            ImportCandidate,
            dict[str, str],
            dict[str, str],
        ]],
    ]:
        """Reread a query's dependency sources without committing project changes."""
        if self._store_tables_loaded():
            raise QueryError(self._large_data_refusal("Power Query transformations"))
        session_queries = session_queries or {}
        sources = deepcopy(self._project.get("data_sources", []))
        sources_by_id = {str(source.get("id", "")): source for source in sources}
        for source_id, query_state in session_queries.items():
            source = sources_by_id.get(str(source_id))
            if source is None:
                if query_state.get("is_new_source"):
                    staged_source = query_state.get("source_record")
                    if not isinstance(staged_source, dict):
                        raise QueryError("The staged local source details are unavailable.")
                    source = deepcopy(staged_source)
                    source["transform_steps"] = deepcopy(
                        query_state.get("steps", [])
                    )
                    sources.append(source)
                    sources_by_id[str(source_id)] = source
                    continue
                staged_record = query_state.get("source_record")
                if isinstance(staged_record, dict) and staged_record.get("kind") == "m_query":
                    # A duplicate of a script query carries its own script and files (S2b-2).
                    script_source = deepcopy(staged_record)
                    script_source["id"] = str(source_id)
                    script_source["name"] = str(query_state.get("name", script_source.get("name", "")))
                    script_source["transform_steps"] = deepcopy(query_state.get("steps", []))
                    sources.append(script_source)
                    sources_by_id[str(source_id)] = script_source
                    continue
                if not query_state.get("is_new_query"):
                    continue
                source = {
                    "id": str(source_id),
                    "name": str(query_state.get("name", "")),
                    "kind": "query",
                    "query_definition": deepcopy(
                        query_state.get("query_definition", {})
                    ),
                    "transform_steps": deepcopy(query_state.get("steps", [])),
                    "include_in_report_refresh": query_state.get(
                        "include_in_report_refresh", True
                    ),
                }
                sources.append(source)
                sources_by_id[str(source_id)] = source
                continue
            if source.get("kind") == "query":
                source["query_definition"] = deepcopy(
                    query_state.get("query_definition", source.get("query_definition", {}))
                )
                source["transform_steps"] = deepcopy(
                    query_state.get("steps", source.get("transform_steps", []))
                )
                source["include_in_report_refresh"] = query_state.get(
                    "include_in_report_refresh",
                    source.get("include_in_report_refresh", True),
                )
            elif query_state.get("is_source_settings_changed"):
                staged_source = query_state.get("source_record")
                if (
                    not isinstance(staged_source, dict)
                    or str(staged_source.get("id", "")) != str(source_id)
                    or staged_source.get("kind") != source.get("kind")
                    or source.get("kind") not in {
                        "csv", "excel", "json", "xml", "parquet", "sqlite", "folder",
                        "sql_server", "odata", "web",
                    }
                    or not isinstance(staged_source.get("parser_options"), dict)
                ):
                    raise QueryError("The staged source settings do not match the existing source.")
                if source.get("kind") in {"sql_server", "odata", "web"}:
                    connection = staged_source.get("connection")
                    if not isinstance(connection, dict):
                        raise QueryError("The staged remote connection settings are invalid.")
                    source["connection"] = deepcopy(connection)
                    staged_password = staged_source.get("_staged_password")
                    if isinstance(staged_password, str) and staged_password:
                        source["_staged_password"] = staged_password
                    else:
                        source.pop("_staged_password", None)
                else:
                    source["path"] = str(staged_source.get("path", ""))
                source["parser_options"] = deepcopy(staged_source["parser_options"])
            if query_state.get("is_script_changed") and source.get("kind") == "m_query":
                # An open session evaluates the staged script and files, never the saved ones.
                staged_record = query_state.get("source_record")
                if not isinstance(staged_record, dict) or not isinstance(staged_record.get("m_script"), str):
                    raise QueryError("The staged script for this query is unavailable.")
                source["m_script"] = staged_record["m_script"]
                source["files"] = deepcopy(staged_record.get("files", []))
        target = sources_by_id.get(str(target_id))
        if target is None:
            raise QueryError("The selected source is no longer available.")

        session_functions = getattr(
            session_parameter_values,
            "query_functions",
            self._project.get("query_functions", []),
        )
        parameters = parameter_values(
            self._project.get("query_parameters", []), session_functions
        )
        if session_parameter_values is not None:
            # Keep unsaved typed parameter values while retaining the staged
            # function registry carried by QueryEvaluationContext.
            parameters.update(session_parameter_values)
        if not self._source_refresh_included(target):
            session_state = session_queries.get(str(target_id), {})
            candidate = session_state.get("source_candidate")
            if not isinstance(candidate, ImportCandidate):
                candidate = self._raw_candidates.get(str(target_id))
            if candidate is None:
                candidate = self._query_candidate(
                    target, self._loaded_candidates, project=self._project
                )
            if target.get("query_definition", {}).get("operation") == "reference":
                source_types = dict(session_state.get("source_column_types", {}))
                if not source_types:
                    source_types = self._query_input_column_types(target, self._project)
            else:
                source_types = dict(session_state.get("source_column_types", {}))
                if not source_types:
                    source_types = source_types_of_candidate(candidate)
            return candidate, source_types, {}

        dependency_ids: set[str] = set()

        def include_dependencies(source_id: str) -> None:
            if source_id in dependency_ids:
                return
            source = sources_by_id.get(source_id)
            if source is None:
                raise QueryError(f"Query source {source_id!r} is not currently available.")
            dependency_ids.add(source_id)
            if (
                source.get("kind") == "query"
                and self._source_refresh_included(source)
            ):
                for dependency_id in source.get("query_definition", {}).get("source_ids", []):
                    include_dependencies(str(dependency_id))

        is_root_target = target.get("kind") != "query"
        if is_root_target:
            dependency_ids.add(str(target_id))
            added = True
            while added:
                added = False
                for source in sources:
                    source_id = str(source.get("id", ""))
                    if source_id in dependency_ids or source.get("kind") != "query":
                        continue
                    parents = {
                        str(item)
                        for item in source.get("query_definition", {}).get("source_ids", [])
                    }
                    if parents & dependency_ids:
                        dependency_ids.add(source_id)
                        added = True
        else:
            for dependency_id in target.get("query_definition", {}).get("source_ids", []):
                include_dependencies(str(dependency_id))

        refreshed_outputs: dict[str, ImportCandidate] = (
            dict(self._loaded_candidates) if is_root_target else {}
        )
        refreshed_types: dict[str, dict[str, str]] = {}
        refreshed_session_queries: dict[str, tuple[
            ImportCandidate,
            ImportCandidate,
            dict[str, str],
            dict[str, str],
        ]] = {}
        if is_root_target:
            # Other parents of these dependents are not re-read: use what this session holds, built the way the commit builds it.
            others = {
                str(parent_id)
                for dependent_id in dependency_ids
                for parent_id in sources_by_id[dependent_id].get("query_definition", {}).get("source_ids", [])
                if str(parent_id) not in dependency_ids
            }
            saved = {str(item.get("id", "")): item for item in self._project.get("data_sources", [])}
            for parent_id in others:
                state = session_queries.get(parent_id, {})
                raw_item = state.get("source_candidate")
                if state.get("is_unavailable") or not isinstance(raw_item, ImportCandidate):
                    continue
                if parent_id in saved:
                    item_steps = validate_steps(saved[parent_id].get("transform_steps", []))
                else:
                    item_steps = validate_steps(state.get("steps", []))
                item_types = dict(state.get("source_column_types", {})) or source_types_of_candidate(raw_item)
                item_out = apply_transformations(raw_item, item_steps, parameters=parameters, initial_types=item_types)
                item_map = column_types_after_steps(raw_item.headers, item_steps, output_headers=item_out.headers, initial_types=item_types)
                refreshed_outputs[parent_id] = self._apply_calculated_columns(parent_id, item_out, project=self._project, column_types=item_map)[0]
                refreshed_types[parent_id] = item_map
        for source in self._source_dependency_order(sources):
            source_id = str(source.get("id", ""))
            if source_id not in dependency_ids:
                continue
            if source.get("kind") == "query" and not self._source_refresh_included(source):
                state = session_queries.get(source_id, {})
                raw_cached = state.get("source_candidate")
                if not isinstance(raw_cached, ImportCandidate):
                    raw_cached = self._raw_candidates.get(source_id)
                cached = self._loaded_candidates.get(source_id)
                if cached is None:
                    cached = state.get("preview_candidate")
                if cached is None:
                    raise QueryError(
                        f"Cannot refresh this preview because dependent query "
                        f"{source.get('name', source_id)!r} is excluded from report refresh "
                        "and has no cached result."
                    )
                refreshed_outputs[source_id] = cached
                initial_types = dict(state.get("source_column_types", {}))
                if not initial_types and isinstance(raw_cached, ImportCandidate):
                    initial_types = source_types_of_candidate(raw_cached)
                steps = validate_steps(
                    state.get("steps", source.get("transform_steps", []))
                )
                if isinstance(raw_cached, ImportCandidate):
                    preview = apply_transformations(
                        raw_cached, steps, parameters=parameters,
                        initial_types=initial_types,
                    )
                    result_types = column_types_after_steps(
                        raw_cached.headers,
                        steps,
                        output_headers=preview.headers,
                        initial_types=initial_types,
                    )
                    cached_output, _calculated_types = self._apply_calculated_columns(
                        source_id,
                        preview,
                        project=self._project,
                        column_types=result_types,
                    )
                    # An excluded query keeps its cached source snapshot, but
                    # explicit session edits (including changed parameter values)
                    # still need the same transformed result in both the parent
                    # preview and any dependent query preview.
                    refreshed_outputs[source_id] = cached_output
                    refreshed_session_queries[source_id] = (
                        raw_cached, preview, initial_types, result_types
                    )
                else:
                    refreshed_outputs[source_id] = cached
                table = self._model_table_for_source(self._project, source_id) or {}
                calculated = {
                    str(item.get("name", ""))
                    for item in table.get("calculated_columns", [])
                }
                refreshed_types[source_id] = (
                    dict(result_types)
                    if isinstance(raw_cached, ImportCandidate)
                    else {
                        str(name): str(type_name)
                        for name, type_name in table.get("column_types", {}).items()
                        if name not in calculated
                    }
                )
                continue

            if source.get("kind") == "query":
                raw = self._query_candidate(
                    source, refreshed_outputs, project=self._project
                )
            else:
                raw = self._raw_candidate_for_source(source)
            source_state = session_queries.get(source_id, {})
            steps = validate_steps(
                source_state.get("steps", source.get("transform_steps", []))
            )
            definition = source.get("query_definition", {})
            dependencies = [
                str(item) for item in definition.get("source_ids", [])
            ]
            if definition.get("operation") == "reference" and dependencies:
                source_types = dict(refreshed_types.get(dependencies[0], {}))
                if not source_types:
                    source_types = self._query_input_column_types(
                        source,
                        self._project,
                        candidate=raw,
                        dependency_types=refreshed_types,
                    )
            elif definition.get("operation") in {"append", "merge"}:
                source_types = self._query_input_column_types(
                    source,
                    self._project,
                    candidate=raw,
                    dependency_types=refreshed_types,
                )
                if not source_types:
                    source_types = source_types_of_candidate(raw)
            else:
                source_types = source_types_of_candidate(raw)
            transformed = apply_transformations(
                raw, steps, parameters=parameters, initial_types=source_types
            )
            type_map = column_types_after_steps(
                raw.headers,
                steps,
                output_headers=transformed.headers,
                initial_types=source_types,
            )
            refreshed_session_queries[source_id] = (
                raw, transformed, source_types, type_map
            )
            output, _calculated_types = self._apply_calculated_columns(
                source_id,
                transformed,
                project=self._project,
                column_types=type_map,
            )
            refreshed_outputs[source_id] = output
            refreshed_types[source_id] = type_map

        if is_root_target:
            refreshed_target = refreshed_session_queries.get(str(target_id))
            if refreshed_target is None:
                raise QueryError("The edited file source could not be refreshed.")
            raw_target = refreshed_target[0]
            source_types = refreshed_target[2]
        else:
            raw_target = self._query_candidate(
                target, refreshed_outputs, project=self._project
            )
            definition = target.get("query_definition", {})
            dependencies = [str(item) for item in definition.get("source_ids", [])]
            if definition.get("operation") == "reference" and dependencies:
                source_types = dict(refreshed_types.get(dependencies[0], {}))
                if not source_types:
                    source_types = self._query_input_column_types(
                        target,
                        self._project,
                        candidate=raw_target,
                        dependency_types=refreshed_types,
                    )
            elif definition.get("operation") in {"append", "merge"}:
                source_types = self._query_input_column_types(
                    target,
                    self._project,
                    candidate=raw_target,
                    dependency_types=refreshed_types,
                )
                if not source_types:
                    source_types = source_types_of_candidate(raw_target)
            else:
                source_types = source_types_of_candidate(raw_target)
        return raw_target, source_types, refreshed_session_queries

    def _sql_server_candidate_for_source(self, source: dict[str, Any]) -> ImportCandidate:
        connection = dict(source.get("connection", {}))
        credential_ref = str(connection.get("credential_ref", ""))
        credential_account = sql_server_credential_account(
            credential_ref, connection
        )
        staged_password = source.get("_staged_password")
        password = (
            str(staged_password)
            if isinstance(staged_password, str) and staged_password
            else self._sql_server_passwords.get(credential_account)
        )
        is_staged_password = isinstance(staged_password, str) and bool(staged_password)
        prompted = False
        if not password:
            try:
                password = get_sql_server_password(credential_ref, connection)
            except CredentialStoreError as exc:
                raise SQLServerError(str(exc)) from exc
        if not password:
            password, accepted = QInputDialog.getText(
                None,
                "SQL Server credentials required",
                f"Password for {connection.get('username', 'SQL Server user')} "
                f"on {connection.get('server', 'server')}/{connection.get('database', 'database')}:",
                QLineEdit.EchoMode.Password,
            )
            if not accepted or not password:
                raise SQLServerError("A SQL Server password is required to load this table.")
            prompted = True
        candidate = read_sql_server_object(
            connection,
            dict(source.get("parser_options", {})),
            password,
        )
        if prompted and not is_staged_password:
            try:
                set_sql_server_password(credential_ref, password, connection)
            except CredentialStoreError as exc:
                raise SQLServerError(str(exc)) from exc
        if not is_staged_password:
            self._sql_server_passwords[credential_account] = password
        return candidate

    def _candidate_for_staged_source(
        self,
        source: dict[str, Any],
        *,
        sql_server_password: str = "",
    ) -> ImportCandidate:
        """Re-read a staged connector source without committing credentials."""
        kind = str(source.get("kind", ""))
        connection = dict(source.get("connection", {}))
        options = dict(source.get("parser_options", {}))
        if kind == "sql_server":
            if not sql_server_password:
                raise SQLServerError("A SQL Server password is required before Apply.")
            candidate = read_sql_server_object(connection, options, sql_server_password)
        elif kind == "odata":
            candidate = read_odata_entity_set(connection, options)
        elif kind == "web":
            candidate = read_web_source(connection, options)
        else:
            raise ValueError("The staged source connector is not supported.")
        candidate.set_source_identity(str(source.get("id", "")))
        return candidate

    @staticmethod
    def _odata_candidate_for_source(source: dict[str, Any]) -> ImportCandidate:
        return read_odata_entity_set(
            dict(source.get("connection", {})),
            dict(source.get("parser_options", {})),
        )

    @staticmethod
    def _web_candidate_for_source(source: dict[str, Any]) -> ImportCandidate:
        return read_web_source(
            dict(source.get("connection", {})),
            dict(source.get("parser_options", {})),
        )

    @staticmethod
    def _query_candidate(
        source: dict[str, Any],
        candidates: dict[str, ImportCandidate],
        *,
        project: dict[str, Any] | None = None,
    ) -> ImportCandidate:
        mod = sys.modules.get("analytics_studio.store.candidate")
        if mod is not None:
            candidate_cls = getattr(mod, "StoreCandidate", None)
            if candidate_cls is not None and any(isinstance(c, candidate_cls) for c in candidates.values()):
                raise QueryError(
                    StudioController._large_data_refusal(
                        None, "Power Query transformations"
                    )
                )
        definition = source.get("query_definition", {})
        source_ids = definition.get("source_ids", [])
        try:
            inputs = [candidates[source_id] for source_id in source_ids]
        except KeyError as exc:
            raise QueryError(
                f"Query source {exc.args[0]!r} is not currently available."
            ) from exc
        operation = definition.get("operation")
        if operation == "reference" and len(inputs) == 1:
            candidate = inputs[0]
            source_id = str(source_ids[0])
            table = StudioController._model_table_for_source(project or {}, source_id)
            calculated_columns = {
                str(item.get("name", ""))
                for item in (table or {}).get("calculated_columns", [])
            }
            headers = [
                header for header in candidate.headers
                if header not in calculated_columns
            ]
            result = ImportCandidate(
                kind="query",
                headers=headers,
                rows=[
                    lineaged_row(
                        {header: row.get(header, "") for header in headers}, row
                    )
                    for row in candidate.rows
                ],
                options={},
                notices=[],
                source_id=str(source.get("id", "")),
            )
        elif operation == "append":
            result = append_candidates(inputs)
        elif operation == "merge" and len(inputs) == 2:
            result = merge_candidates(
                inputs[0],
                inputs[1],
                left_keys=definition.get("left_keys", []),
                right_keys=definition.get("right_keys", []),
                join_kind=definition.get("join_kind", ""),
                right_name=definition.get("right_name", "Right"),
            )
        elif operation == "calculated_table" and len(inputs) == 1:
            headers, rows = evaluate_calculated_table(
                definition.get("expression"),
                inputs[0],
                definition.get("source_table"),
            )
            result = ImportCandidate(
                kind="query", headers=headers, rows=rows, options={}, notices=[],
                source_id=str(source.get("id", "")),
            )
        elif operation == "calendar":
            result = generate_calendar(
                definition.get("start_date"), definition.get("end_date")
            )
        elif operation == "calendar_auto":
            table_by_source = {
                str(table.get("source_id") or table.get("id")): table
                for table in (project or {}).get("model", {}).get("tables", [])
            }
            date_columns: list[dict[str, str]] = []
            for source_id in source_ids:
                table = table_by_source.get(source_id)
                if table is None:
                    continue
                calculated = {
                    str(item.get("name"))
                    for item in table.get("calculated_columns", [])
                }
                for column, column_type in table.get("column_types", {}).items():
                    if column_type in {"date", "datetime"} and column not in calculated:
                        date_columns.append({
                            "source_id": source_id,
                            "column": str(column),
                            "type": str(column_type),
                        })
            result = generate_calendar_auto(
                dict(zip(source_ids, inputs)),
                date_columns,
                definition.get("fiscal_year_end_month", 12),
            )
        else:
            raise QueryError(f"Unsupported saved query operation: {operation!r}.")
        result.source_id = str(source.get("id", "")) or result.source_id
        return result

    @staticmethod
    def _source_load_enabled(source: dict[str, Any]) -> bool:
        """Return whether a saved source participates in the model tables."""
        return source.get("kind") != "query" or source.get("load_enabled", True) is True

    @staticmethod
    def _source_refresh_included(source: dict[str, Any]) -> bool:
        """Return whether a saved query participates in report refresh."""
        return (
            source.get("kind") != "query"
            or source.get("include_in_report_refresh", True) is True
        )

    @classmethod
    def _source_is_refresh_root(cls, source: dict[str, Any]) -> bool:
        """Return whether a source should refresh independently in Refresh All."""
        if source.get("store"):
            return False
        kind = source.get("kind")
        if kind == "query":
            return cls._source_refresh_included(source)
        if kind in {"sql_server", "odata", "web"}:
            return True
        if kind == "m_query":
            return bool(source.get("files"))  # a query with chosen files refreshes from them (CSV1)
        return kind in SUPPORTED_SOURCE_KINDS - {"inline", "query"} and bool(
            source.get("path")
        )

    @staticmethod
    def _source_dependency_order(
        sources: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return sources before the append queries that depend on them."""
        sources_by_id = {str(source["id"]): source for source in sources}
        ordered: list[dict[str, Any]] = []
        visited: set[str] = set()

        def visit(source_id: str) -> None:
            if source_id in visited:
                return
            source = sources_by_id[source_id]
            if source.get("kind") == "query":
                for dependency in source["query_definition"]["source_ids"]:
                    visit(dependency)
            visited.add(source_id)
            ordered.append(source)

        for source in sources:
            visit(str(source["id"]))
        return ordered

    def _rebuild_query_dependents(
        self,
        project: dict[str, Any],
        base_candidates: dict[str, ImportCandidate],
        *,
        base_query_candidates: dict[str, ImportCandidate] | None = None,
    ) -> tuple[
        dict[str, ImportCandidate],
        dict[str, dict[str, str]],
        dict[str, ImportCandidate],
    ]:
        """Re-evaluate included queries downstream of changed candidates."""
        query_updates = dict(base_query_candidates or {})
        candidates = self._query_input_candidates(query_updates)
        updates = dict(base_candidates)
        changed_ids = set(base_candidates) | set(query_updates)
        type_maps: dict[str, dict[str, str]] = {}
        for source in self._source_dependency_order(project.get("data_sources", [])):
            if source.get("kind") != "query":
                continue
            source_id = str(source["id"])
            dependencies = source["query_definition"]["source_ids"]
            if source_id in changed_ids or not any(item in changed_ids for item in dependencies):
                continue
            if not self._source_refresh_included(source):
                previous_query = candidates.get(source_id)
                previous_model = self._loaded_candidates.get(source_id)
                if previous_query is None or previous_model is None:
                    raise QueryError(
                        f"Cannot refresh dependent query {source.get('name', source_id)!r}: "
                        "it is excluded from report refresh and has no cached result. "
                        "Include it in report refresh and try again."
                    )
                # Preserve this query's last evaluated data, then let included
                # downstream queries continue from that saved in-memory result.
                query_updates[source_id] = previous_query
                candidates[source_id] = previous_query
                updates[source_id] = previous_model
                changed_ids.add(source_id)
                continue
            if not all(item in candidates for item in dependencies):
                continue
            raw = self._query_candidate(source, candidates, project=project)
            input_types = self._query_input_column_types(
                source,
                project,
                candidate=raw,
                dependency_types=type_maps,
            )
            query_candidate = apply_transformations(
                raw, source.get("transform_steps", []),
                parameters=parameter_values(project.get("query_parameters", []), project.get("query_functions", [])),
                initial_types=input_types,
            )
            type_map = column_types_after_steps(
                raw.headers,
                source.get("transform_steps", []),
                output_headers=query_candidate.headers,
                initial_types=input_types,
            )
            transformed, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(query_candidate),
                project=project,
                column_types=type_map,
            )
            candidates[source_id] = query_candidate
            query_updates[source_id] = query_candidate
            updates[source_id] = transformed
            type_maps[source_id] = type_map
            type_maps[source_id].update(calculated_types)
            changed_ids.add(source_id)
        return updates, type_maps, query_updates

    def _resolved_source_path(self, source: dict[str, Any]) -> Path:
        stored_path = str(source["path"])
        if self._project_path is not None:
            return resolve_source_path(stored_path, self._project_path)
        return Path(stored_path).expanduser().resolve()

    def _sqlite_binding_conflict(
        self,
        sources: list[dict[str, Any]],
        affected_source_ids: set[str],
    ) -> bool:
        """Check final SQLite bindings changed in this session for duplicates."""
        if not affected_source_ids:
            return False
        seen: dict[tuple[tuple[Any, ...], str], str] = {}
        for source in sources:
            if source.get("kind") != "sqlite":
                continue
            source_id = str(source.get("id", ""))
            options = source.get("parser_options", {})
            if not isinstance(options, dict):
                continue
            table_name = str(options.get("table_name", ""))
            if not table_name.strip():
                continue
            try:
                path = self._resolved_source_path(source)
                stat = path.stat()
                path_identity: tuple[Any, ...] = ("file", stat.st_dev, stat.st_ino)
            except (KeyError, OSError, RuntimeError, TypeError, ValueError):
                try:
                    path_identity = ("path", os.path.normcase(str(self._resolved_source_path(source))))
                except (KeyError, OSError, RuntimeError, TypeError, ValueError):
                    continue
            # SQLite folds ASCII identifier letters for object-name matching;
            # Unicode casefolding would incorrectly merge distinct names such
            # as "Straße" and "STRASSE".
            sqlite_name_key = "".join(
                chr(ord(character) + 32)
                if "A" <= character <= "Z"
                else character
                for character in table_name
            )
            key = (path_identity, sqlite_name_key)
            previous_id = seen.get(key)
            if previous_id is not None and (
                source_id in affected_source_ids
                or previous_id in affected_source_ids
            ):
                return True
            seen.setdefault(key, source_id)
        return False

    def _commit_transform_steps(
        self,
        source_id: str,
        steps: list[dict[str, str]],
        transformed: ImportCandidate,
        *,
        previewed_source: ImportCandidate | None = None,
        m_script: str | None = None,
        step_metadata: list[dict[str, str]] | None = None,
    ) -> bool:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Power Query transformations"))
            return False
        try:
            validated_steps = validate_steps(steps)
            source = next(
                item for item in self._project["data_sources"]
                if item.get("id") == source_id
            )
            raw_candidate = self._raw_candidate_for_edit(source)
            if previewed_source is not None and not _candidate_snapshot_matches(
                raw_candidate, previewed_source
            ):
                self._set_status(
                    "The source changed while Transform data was open. Reopen Transform data to preview the latest rows."
                )
                return False
            source_column_types = (
                self._query_input_column_types(
                    source, self._project, candidate=raw_candidate
                )
                if source.get("kind") == "query"
                else {}
            )
            if not source_column_types:
                source_column_types = source_types_of_candidate(raw_candidate)
            confirmed = apply_transformations(
                raw_candidate, validated_steps,
                parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                initial_types=source_column_types,
            )
            if not _candidate_snapshot_matches(confirmed, transformed):
                self._set_status(
                    "The transformation result no longer matches its preview. Reopen Transform data and try again."
                )
                return False
            next_project = deepcopy(self._project)
            target = next(
                item for item in next_project["data_sources"]
                if item.get("id") == source_id
            )
            target["transform_steps"] = validated_steps
            table_name = self._active_model_table_name() if source_id == self._active_source_id else str(
                target.get("query_name", target.get("name", "Table"))
            )
            # A script-only query's text is checked as a script (the step is stored as typed), not by the translator.
            script_text_matches = (
                script_only_query(validated_steps)
                and isinstance(m_script, str)
                and m_script.strip() == validated_steps[0]["script"]
            ) or (
                isinstance(m_script, str) and m_script_matches_steps(
                    m_script, table_name, validated_steps,
                    parameter_names=set(parameter_values(
                        self._project.get("query_parameters", [])
                    )),
                    query_functions=self._project.get("query_functions", []),
                    initial_column_types=source_column_types,
                )
            )
            if target.get("kind") == "m_query":
                pass  # an M query's script is the source itself: a transform step never replaces or drops it
            elif script_text_matches:
                target["m_script"] = m_script
            else:
                target.pop("m_script", None)
            if step_metadata is not None:
                target["step_metadata"] = deepcopy(step_metadata)
            type_map = column_types_after_steps(
                raw_candidate.headers,
                validated_steps,
                output_headers=confirmed.headers,
                initial_types=source_column_types,
            )
            calculated_candidate, calculated_types = self._apply_calculated_columns(
                source_id,
                _model_candidate_with_format_errors_as_blank(confirmed),
                project=next_project,
                column_types=type_map,
            )
            type_map.update(calculated_types)
            table = next(
                (item for item in next_project.get("model", {}).get("tables", [])
                 if item.get("id") == source_id or item.get("source_id") == source_id),
                None,
            )
            if table is not None:
                table["column_types"] = type_map
            else:
                next_project.setdefault("model", {}).setdefault("tables", []).append({
                    "id": source_id,
                    "source_id": source_id,
                    "name": str(target.get("name", "Table")),
                    "column_types": type_map,
                })
            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                {source_id: calculated_candidate},
                base_query_candidates={source_id: confirmed},
            )
            for dependent_id, dependent_type_map in dependent_types.items():
                dependent_table = next(
                    (item for item in next_project["model"]["tables"]
                     if item.get("id") == dependent_id
                     or item.get("source_id") == dependent_id),
                    None,
                )
                if dependent_table is not None:
                    dependent_table["column_types"] = dependent_type_map
            next_project = validate_project(next_project)
            relationship_candidates = {source_id: calculated_candidate}
            relationship_candidates.update(dependent_candidates)
            self._validate_loaded_relationship_candidates(
                next_project, relationship_candidates
            )
        except (StopIteration, OSError, ProjectFileError, QueryError, TypeError, ValueError) as exc:
            self._set_status(f"Could not apply transformations: {exc}")
            return False

        self._project = next_project
        self._raw_candidates[source_id] = raw_candidate
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates[source_id] = confirmed
        self._query_candidates.update(dependent_query_candidates)
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        if source_id == self._active_source_id:
            self._headers = list(calculated_candidate.headers)
            self._rows = [dict(row) for row in calculated_candidate.rows]
            self._table_model.replace_data(
                self._headers,
                self._rows,
                table_key=self._active_source_id,
                column_types=self._active_column_type_map(),
            )
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Applied {len(validated_steps)} transformation step(s)")
        return True

    def _commit_transform_session(
        self,
        query_results: dict[str, dict[str, Any]],
        *,
        deleted_query_ids: set[str] | None = None,
        query_parameters: list[dict[str, str]] | None = None,
        query_functions: list[dict[str, str]] | None = None,
    ) -> bool:
        """Validate and commit edits from the multi-query Power Query session atomically."""
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Power Query transformations"))
            return False
        deleted_query_ids = set(deleted_query_ids or set())
        session_project = deepcopy(self._project)
        original_parameters = deepcopy(
            session_project.get("query_parameters", [])
        )
        if query_parameters is not None:
            session_project["query_parameters"] = deepcopy(query_parameters)
        original_functions = deepcopy(session_project.get("query_functions", []))
        if query_functions is not None:
            session_project["query_functions"] = deepcopy(query_functions)
        parameters_changed = (
            session_project.get("query_parameters", []) != original_parameters
        )
        old_parameters = {
            item.get("name"): item
            for item in original_parameters if isinstance(item, dict)
        }
        new_parameters = {
            item.get("name"): item
            for item in session_project.get("query_parameters", [])
            if isinstance(item, dict)
        }
        changed_parameter_names = {
            name for name in old_parameters.keys() | new_parameters.keys()
            if old_parameters.get(name) != new_parameters.get(name)
        }
        old_functions = {
            item.get("name"): item
            for item in original_functions if isinstance(item, dict)
        }
        new_functions = {
            item.get("name"): item
            for item in session_project.get("query_functions", [])
            if isinstance(item, dict)
        }
        changed_function_names = {
            name for name in old_functions.keys() | new_functions.keys()
            if old_functions.get(name) != new_functions.get(name)
        }
        functions_changed = bool(changed_function_names)
        source_by_id = {
            str(source.get("id", "")): source
            for source in session_project.get("data_sources", [])
        }
        missing_deletions = deleted_query_ids - source_by_id.keys()
        if missing_deletions:
            self._set_status("A query selected for deletion no longer exists in this project.")
            return False
        deleted_sql_credentials = [
            (
                str(source.get("connection", {}).get("credential_ref", "")),
                dict(source.get("connection", {})),
            )
            for source in self._project.get("data_sources", [])
            if str(source.get("id", "")) in deleted_query_ids
            and source.get("kind") == "sql_server"
        ]
        if deleted_query_ids & query_results.keys():
            self._set_status("A query cannot be edited and deleted in the same Power Query session.")
            return False
        if deleted_query_ids and len(source_by_id) <= len(deleted_query_ids):
            self._set_status("At least one query must remain in the project.")
            return False
        source_settings_change_ids: set[str] = set()
        staged_sql_passwords: dict[str, str] = {}
        local_source_kinds = {
            "csv", "excel", "json", "xml", "parquet", "sqlite", "folder",
        }
        remote_source_kinds = {"sql_server", "odata", "web"}
        for source_id, result in query_results.items():
            if result.get("is_source_settings_changed") is not True:
                continue
            current_source = source_by_id.get(str(source_id))
            staged_source = result.get("source_record")
            candidate = result.get("source_candidate")
            if (
                current_source is None
                or not isinstance(staged_source, dict)
                or not isinstance(candidate, ImportCandidate)
                or current_source.get("kind") not in (
                    local_source_kinds | remote_source_kinds
                )
                or str(staged_source.get("id", "")) != str(source_id)
                or staged_source.get("kind") != current_source.get("kind")
                or candidate.kind != current_source.get("kind")
                or not isinstance(staged_source.get("parser_options"), dict)
            ):
                self._set_status("The staged source settings do not match the existing source.")
                return False
            stable_keys = (set(current_source) | set(staged_source)) - {
                "path", "parser_options", "connection", "_staged_password",
            }
            if any(
                current_source.get(key) != staged_source.get(key)
                for key in stable_keys
            ):
                self._set_status("Source settings cannot replace the existing query definition.")
                return False
            if dict(staged_source["parser_options"]) != dict(candidate.options):
                self._set_status("The staged parser options do not match the source preview.")
                return False
            if current_source.get("kind") in local_source_kinds:
                staged_path = str(staged_source.get("path", "")).strip()
                try:
                    if not staged_path:
                        raise ValueError("Choose a valid path for this source.")
                    if current_source.get("kind") == "folder":
                        if not Path(staged_path).expanduser().resolve().is_dir():
                            raise ValueError("Choose an existing folder for this source.")
                    elif kind_for_path(Path(staged_path)) != current_source.get("kind"):
                        raise ValueError(
                            "Choose a path with the same file type as the existing source."
                        )
                except (OSError, ValueError) as exc:
                    self._set_status(f"The staged source path is invalid: {exc}")
                    return False
            else:
                staged_connection = staged_source.get("connection")
                required_key = {
                    "sql_server": "credential_ref",
                    "odata": "service_root",
                    "web": "url",
                }[str(current_source.get("kind"))]
                if (
                    not isinstance(staged_connection, dict)
                    or not str(staged_connection.get(required_key, "")).strip()
                ):
                    self._set_status("The staged remote connection settings are incomplete.")
                    return False
                if current_source.get("kind") == "sql_server":
                    old_connection = dict(current_source.get("connection", {}))
                    new_credential_ref = str(
                        staged_connection.get("credential_ref", "")
                    )
                    old_credential_ref = str(old_connection.get("credential_ref", ""))
                    staged_password = staged_source.get("_staged_password")
                    if (
                        new_credential_ref != old_credential_ref
                        and not (isinstance(staged_password, str) and staged_password)
                    ):
                        self._set_status(
                            "A changed SQL Server connection needs a password before Apply."
                        )
                        return False
                    if isinstance(staged_password, str) and staged_password:
                        staged_sql_passwords[str(source_id)] = staged_password
                    if old_credential_ref and new_credential_ref != old_credential_ref:
                        deleted_sql_credentials.append(
                            (old_credential_ref, old_connection)
                        )
                current_source["connection"] = deepcopy(staged_connection)
            if current_source.get("kind") == "sqlite":
                staged_path_resolved = Path(staged_path).expanduser().resolve()
                staged_table_name = str(candidate.options.get("table_name", ""))
                for other_id, other_source in source_by_id.items():
                    if other_id == str(source_id) or other_id in deleted_query_ids:
                        continue
                    other_record = other_source
                    other_result = query_results.get(other_id)
                    if (
                        other_result is not None
                        and other_result.get("is_source_settings_changed") is True
                        and isinstance(other_result.get("source_record"), dict)
                    ):
                        other_record = other_result["source_record"]
                    if other_record.get("kind") != "sqlite":
                        continue
                    other_options = other_record.get("parser_options", {})
                    if not isinstance(other_options, dict):
                        continue
                    other_path = str(other_record.get("path", "")).strip()
                    if not other_path:
                        continue
                    try:
                        same_path = Path(other_path).expanduser().resolve() == staged_path_resolved
                    except (OSError, RuntimeError, TypeError, ValueError):
                        continue
                    if same_path and str(other_options.get("table_name", "")) == staged_table_name:
                        self._set_status(
                            "This SQLite database table is already linked to another source in the project."
                        )
                        return False
            if current_source.get("kind") in local_source_kinds:
                current_source["path"] = str(Path(staged_path).expanduser().resolve())
            current_source["parser_options"] = deepcopy(staged_source["parser_options"])
            source_settings_change_ids.add(str(source_id))
        script_change_ids: set[str] = set()
        for source_id, result in query_results.items():
            if result.get("is_script_changed") is not True or str(source_id) not in source_by_id:
                continue
            current_source = source_by_id[str(source_id)]
            staged_record = result.get("source_record")
            candidate = result.get("source_candidate")
            staged_script = staged_record.get("m_script") if isinstance(staged_record, dict) else None
            if (
                current_source.get("kind") != "m_query"
                or not isinstance(staged_record, dict)
                or staged_record.get("kind") != "m_query"
                or str(staged_record.get("id", "")) != str(source_id)
                or not isinstance(staged_script, str)
                or not staged_script.strip()
                or not isinstance(candidate, ImportCandidate)
            ):
                self._set_status("The staged script for this query does not match the existing query.")
                return False
            staged_files = deepcopy(staged_record.get("files", []))
            original_record = next(
                (item for item in self._project.get("data_sources", [])
                 if str(item.get("id", "")) == str(source_id)),
                {},
            )
            # Compare with the saved project, not the session copy that is being updated here.
            if (
                staged_script != original_record.get("m_script")
                or staged_files != original_record.get("files", [])
            ):
                current_source["m_script"] = staged_script
                if staged_files:
                    current_source["files"] = staged_files
                else:
                    current_source.pop("files", None)
                script_change_ids.add(str(source_id))
        new_source_ids: set[str] = set()
        reserved_model_names = {
            str(table.get("name", "")).strip().casefold()
            for table in session_project.get("model", {}).get("tables", [])
            if str(table.get("source_id") or table.get("id", ""))
            not in deleted_query_ids
            if str(table.get("name", "")).strip()
        }
        reserved_model_names.update(
            str(source.get("query_name", source.get("name", ""))).strip().casefold()
            for source in session_project.get("data_sources", [])
            if str(source.get("id", "")) not in deleted_query_ids
            if str(source.get("query_name", source.get("name", ""))).strip()
        )
        for query_id, result in query_results.items():
            if query_id in source_by_id:
                if result.get("is_new_query"):
                    self._set_status("A new query ID conflicts with an existing data source.")
                    return False
                continue
            if not result.get("is_new_query"):
                self._set_status("A query was removed while the Power Query session was open.")
                return False
            query_name = str(result.get("name", "")).strip()
            is_new_source = result.get("is_new_source") is True
            is_duplicate = result.get("is_duplicate") is True
            duplicate_of_id = str(result.get("duplicate_of_id", ""))
            original_source = source_by_id.get(duplicate_of_id) if is_duplicate else None
            definition = (
                deepcopy(original_source.get("query_definition", {}))
                if original_source is not None
                else result.get("query_definition")
            )
            staged_source_record = result.get("source_record")
            valid_new_source = False
            if isinstance(staged_source_record, dict):
                staged_kind = str(staged_source_record.get("kind", ""))
                local_source = staged_kind in {
                    "csv", "excel", "json", "xml", "parquet", "sqlite", "folder"
                }
                remote_source = staged_kind in {"sql_server", "odata", "web"}
                connection = staged_source_record.get("connection", {})
                required_connection_key = {
                    "sql_server": "credential_ref",
                    "odata": "service_root",
                    "web": "url",
                }.get(staged_kind)
                valid_new_source = (
                    str(staged_source_record.get("id", "")) == query_id
                    and isinstance(staged_source_record.get("parser_options", {}), dict)
                    and (
                        (
                            local_source
                            and isinstance(staged_source_record.get("path"), str)
                            and bool(staged_source_record.get("path", "").strip())
                        )
                        or (
                            remote_source
                            and isinstance(connection, dict)
                            and bool(str(connection.get(required_connection_key, "")).strip())
                        )
                    )
                    and (
                        staged_kind != "sql_server"
                        or bool(str(staged_source_record.get("_staged_password", "")))
                    )
                )
            if (
                (not is_new_source and not isinstance(definition, dict))
                or (
                    not is_new_source
                    and not is_duplicate
                    and isinstance(definition, dict)
                    and definition.get("operation")
                    not in {"reference", "append", "merge"}
                )
                or (is_new_source and not valid_new_source)
                or (not is_new_source and is_duplicate and original_source is None)
                or not query_name
                or len(query_name) > 120
                or any(ord(char) < 32 for char in query_name)
            ):
                self._set_status("The new query definition or name is invalid.")
                return False
            if query_name.casefold() in reserved_model_names:
                self._set_status(
                    f"A model table or query named {query_name!r} already exists."
                )
                return False
            reserved_model_names.add(query_name.casefold())
            if is_new_source:
                source_record = deepcopy(staged_source_record)
                source_record["query_name"] = query_name
                source_record["transform_steps"] = []
            elif is_duplicate:
                source_record = deepcopy(original_source)
                source_record["id"] = query_id
                source_record["name"] = query_name
                source_record["query_name"] = query_name
                source_record["transform_steps"] = deepcopy(result.get("steps", []))
                source_record["step_metadata"] = deepcopy(
                    result.get("step_metadata", [])
                )
                if source_record.get("kind") == "m_query":
                    # The copy owns its script and files; the original's saved record is not used.
                    copy_record = result.get("source_record")
                    copy_script = result.get("m_script")
                    if (
                        not isinstance(copy_record, dict)
                        or not isinstance(copy_script, str)
                        or not copy_script.strip()
                    ):
                        self._set_status("The duplicated script query is unavailable.")
                        return False
                    source_record["m_script"] = copy_script
                    copy_files = deepcopy(copy_record.get("files", []))
                    if copy_files:
                        source_record["files"] = copy_files
                    else:
                        source_record.pop("files", None)
                if source_record.get("kind") == "query":
                    source_record["query_definition"] = definition
                    source_record["load_enabled"] = result.get("load_enabled", True)
                    if result.get("include_in_report_refresh", True):
                        source_record.pop("include_in_report_refresh", None)
                    else:
                        source_record["include_in_report_refresh"] = False
                else:
                    source_record.pop("query_definition", None)
                    source_record.pop("load_enabled", None)
                    source_record.pop("include_in_report_refresh", None)
            else:
                source_record = {
                    "id": query_id,
                    "name": query_name,
                    "query_name": query_name,
                    "kind": "query",
                    "query_definition": deepcopy(definition),
                    "transform_steps": [],
                    "load_enabled": result.get("load_enabled", True),
                }
                if not result.get("include_in_report_refresh", True):
                    source_record["include_in_report_refresh"] = False
            staged_password = source_record.pop("_staged_password", None)
            if isinstance(staged_password, str) and staged_password:
                if source_record.get("kind") != "sql_server":
                    self._set_status("Only SQL Server sources can stage connector credentials.")
                    return False
                staged_sql_passwords[query_id] = staged_password
            if result.get("description"):
                source_record["description"] = str(result["description"])
            else:
                source_record.pop("description", None)
            if result.get("query_group"):
                source_record["query_group"] = str(result["query_group"])
            else:
                source_record.pop("query_group", None)
            session_project["data_sources"].append(source_record)
            source_by_id[query_id] = source_record
            new_source_ids.add(query_id)
        if deleted_query_ids:
            blockers = _query_deletion_blockers(
                session_project,
                deleted_query_ids,
                active_source_id=self._active_source_id,
            )
            if blockers:
                details = "; ".join(blockers[:4])
                if len(blockers) > 4:
                    details += f"; and {len(blockers) - 4} more dependency/dependencies"
                self._set_status(
                    "Cannot delete the selected query while project objects depend on it: "
                    + details
                    + ". Remove or rebind those objects first."
                )
                return False
            session_project["data_sources"] = [
                source for source in session_project.get("data_sources", [])
                if str(source.get("id", "")) not in deleted_query_ids
            ]
            session_project["model"]["tables"] = [
                table for table in session_project.get("model", {}).get("tables", [])
                if str(table.get("id", "")) not in deleted_query_ids
                and str(table.get("source_id", "")) not in deleted_query_ids
            ]
            if session_project.get("active_source_id") in deleted_query_ids:
                surviving = self._source_dependency_order(session_project["data_sources"])
                next_active = next((
                    str(item.get("id", ""))
                    for item in surviving
                    if str(item.get("id", "")) in self._loaded_candidates
                    and self._source_load_enabled(item)
                ), None)
                if next_active is None:
                    next_active = next((
                        str(item.get("id", "")) for item in surviving
                    ), None)
                session_project["active_source_id"] = next_active
        try:
            session_project = validate_project(session_project)
        except ProjectFileError as exc:
            self._set_status(f"Could not validate the Power Query session: {exc}")
            return False
        validated_results: dict[str, tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], ImportCandidate, ImportCandidate]] = {}
        baseline_outputs = dict(self._loaded_candidates)
        raw_snapshots: dict[str, ImportCandidate] = {}
        session_type_maps: dict[str, dict[str, str]] = {}
        staged_reference_sources = {
            str(result.get("query_definition", {}).get("source_ids", [""])[0])
            for result in query_results.values()
            if result.get("is_new_query")
            and result.get("query_definition", {}).get("operation") == "reference"
            and result.get("query_definition", {}).get("source_ids")
        }
        source_settings_affected_ids = set(source_settings_change_ids)
        while True:
            affected_dependents = {
                str(source.get("id", ""))
                for source in session_project.get("data_sources", [])
                if source.get("kind") == "query"
                and any(
                    str(parent_id) in source_settings_affected_ids
                    for parent_id in source.get("query_definition", {}).get("source_ids", [])
                )
            }
            added_dependents = affected_dependents - source_settings_affected_ids
            if not added_dependents:
                break
            source_settings_affected_ids.update(added_dependents)
        function_affected_query_ids = {
            str(query_id)
            for query_id, result in query_results.items()
            if function_references(
                result.get("steps", []), session_project.get("query_functions", [])
            ) & changed_function_names
        }
        # A function edit can change an upstream result even when a saved
        # Reference Query's own steps are empty. Propagate that invalidation
        # through reference/append/merge dependencies before validating their
        # session snapshots.
        while True:
            downstream_ids = {
                str(query_id)
                for query_id, result in query_results.items()
                if any(
                    str(parent_id) in function_affected_query_ids
                    for parent_id in result.get("query_definition", {}).get(
                        "source_ids", []
                    )
                )
            }
            added_ids = downstream_ids - function_affected_query_ids
            if not added_ids:
                break
            function_affected_query_ids.update(added_ids)
        # A changed parameter reaches a query's rows only through the steps
        # that read it. Its reference, append and merge dependents then take
        # the session preview of their parents, as after a function edit.
        parameter_affected_query_ids = {
            str(query_id)
            for query_id, result in query_results.items()
            if parameter_references(
                result.get("steps", []),
                function_names={
                    item["name"]
                    for item in session_project.get("query_functions", [])
                },
            ) & changed_parameter_names
        }
        while True:
            downstream_ids = {
                str(query_id)
                for query_id, result in query_results.items()
                if any(
                    str(parent_id) in parameter_affected_query_ids
                    for parent_id in result.get("query_definition", {}).get(
                        "source_ids", []
                    )
                )
            }
            added_ids = downstream_ids - parameter_affected_query_ids
            if not added_ids:
                break
            parameter_affected_query_ids.update(added_ids)
        for source in self._source_dependency_order(session_project.get("data_sources", [])):
            source_id = str(source.get("id", ""))
            if source_id not in query_results:
                continue
            result = query_results[source_id]
            if source_id not in source_by_id:
                self._set_status("A query was removed while the Power Query session was open.")
                return False
            try:
                validated = validate_steps(result.get("steps", []))
            except (TransformationError, TypeError, ValueError) as exc:
                self._set_status(f"Could not validate query {source.get('name', source_id)!r}: {exc}")
                return False
            try:
                baseline_outputs.pop(source_id, None)
                frozen_query = (
                    source_id not in new_source_ids
                    and source.get("kind") == "query"
                    and not self._source_refresh_included(source)
                )
                if frozen_query:
                    raw_candidate = self._raw_candidates.get(source_id)
                    if raw_candidate is None:
                        raw_candidate = self._query_candidate(
                            source, self._loaded_candidates, project=self._project
                        )
                elif source.get("kind") == "query":
                    definition = source.get("query_definition", {})
                    operation = definition.get("operation")
                    if (
                        source_id in new_source_ids
                        and not result.get("is_duplicate")
                        and operation in {"append", "merge"}
                    ):
                        # A newly staged combine must use the selected parents'
                        # current session previews, including edits that have
                        # not yet been saved on those parents. Existing saved
                        # dependencies keep their normal refresh/cache rules.
                        combine_inputs = dict(baseline_outputs)
                        for dependency_id in definition.get("source_ids", []):
                            dependency_id = str(dependency_id)
                            dependency_result = query_results.get(dependency_id)
                            dependency_preview = (
                                dependency_result.get("candidate")
                                if dependency_result is not None
                                else None
                            )
                            if isinstance(dependency_preview, ImportCandidate):
                                combine_inputs[dependency_id] = dependency_preview
                        raw_candidate = self._query_candidate(
                            source, combine_inputs, project=session_project
                        )
                    else:
                        raw_candidate = self._query_candidate(
                            source, baseline_outputs, project=session_project
                        )
                elif source_id in new_source_ids and result.get("is_new_source"):
                    if source.get("kind") in {"sql_server", "odata", "web"}:
                        if (
                            result.get("preview_refreshed") is True
                            and isinstance(
                                result.get("source_candidate"), ImportCandidate
                            )
                        ):
                            # Apply the remote snapshot explicitly previewed in
                            # this session. Re-fetching here can invalidate an
                            # otherwise current preview for a changing endpoint.
                            raw_candidate = result["source_candidate"]
                        else:
                            raw_candidate = deepcopy(
                                self._candidate_for_staged_source(
                                    source,
                                    sql_server_password=staged_sql_passwords.get(
                                        source_id, ""
                                    ),
                                )
                            )
                            raw_candidate.set_source_identity(source_id)
                    else:
                        raw_candidate = self._session_raw_candidate_for_source(source)
                elif (
                    source_id in new_source_ids
                    and source.get("kind") == "m_query"
                    and isinstance(result.get("source_candidate"), ImportCandidate)
                ):
                    raw_candidate = result["source_candidate"]
                elif source_id in new_source_ids:
                    duplicate_of_id = str(result.get("duplicate_of_id", ""))
                    raw_candidate = raw_snapshots.get(duplicate_of_id)
                    if raw_candidate is None:
                        raw_candidate = self._raw_candidates.get(duplicate_of_id)
                    if raw_candidate is None:
                        raise QueryError(
                            f"The source preview for duplicate query {source.get('name', source_id)!r} is unavailable."
                        )
                elif (
                    source.get("kind") in {"sql_server", "odata", "web"}
                    and result.get("preview_refreshed") is True
                    and isinstance(result.get("source_candidate"), ImportCandidate)
                ):
                    # Explicit Preview refresh captures a remote source snapshot.
                    # Reuse that snapshot through Apply instead of switching back
                    # to the inactive-connector cache and rejecting its own preview.
                    raw_candidate = result["source_candidate"]
                elif (
                    source.get("kind") == "m_query"
                    and isinstance(result.get("source_candidate"), ImportCandidate)
                ):
                    # A script query is evaluated only on Refresh or project open.
                    # Commit the rows previewed in this session, so a change to
                    # another query cannot re-run Number.Random() and fail here.
                    raw_candidate = result["source_candidate"]
                else:
                    raw_candidate = self._session_raw_candidate_for_source(source)
                previewed_source = result.get("source_candidate")
                previewed_result = result.get("candidate")
                is_staged_reference_or_duplicate = (
                    source_id in new_source_ids
                    and (
                        source.get("query_definition", {}).get("operation")
                        == "reference"
                        or result.get("is_duplicate") is True
                    )
                )
                is_function_dependent_reference = (
                    source.get("query_definition", {}).get("operation") == "reference"
                    and any(
                        str(parent_id) in function_affected_query_ids
                        or str(parent_id) in parameter_affected_query_ids
                        for parent_id in source.get("query_definition", {}).get(
                            "source_ids", []
                        )
                    )
                )
                if (
                    is_function_dependent_reference
                    and isinstance(previewed_source, ImportCandidate)
                ):
                    # The session preview already contains staged parent steps
                    # and function definitions. Reuse it for this saved
                    # Reference Query so Apply persists the same rows the user
                    # just reviewed.
                    raw_candidate = previewed_source
                # An append or merge over a parameter-affected parent is rebuilt
                # from the committed parents below, as a reference is.
                is_parameter_dependent_combine = (
                    source.get("query_definition", {}).get("operation") in {"append", "merge"}
                    and any(
                        str(parent_id) in parameter_affected_query_ids
                        for parent_id in source.get("query_definition", {}).get(
                            "source_ids", []
                        )
                    )
                )
                can_rebuild_from_staged_dependency = (
                    is_staged_reference_or_duplicate
                    or is_function_dependent_reference
                    or is_parameter_dependent_combine
                )
                if (
                    source.get("kind") == "query"
                    and source_id not in new_source_ids
                    and isinstance(previewed_source, ImportCandidate)
                    and not _candidate_snapshot_matches(raw_candidate, previewed_source)
                ):
                    # A parent step committed with a parameter change: the window built this
                    # input from the parents' session results. Accept that input only when it
                    # matches the preview; the saved-steps rebuild stays the baseline.
                    session_inputs = dict(baseline_outputs)
                    for dependency_id in source.get("query_definition", {}).get("source_ids", []):
                        dependency_result = query_results.get(str(dependency_id))
                        dependency_preview = (
                            dependency_result.get("candidate")
                            if dependency_result is not None
                            else None
                        )
                        if isinstance(dependency_preview, ImportCandidate):
                            session_inputs[str(dependency_id)] = dependency_preview
                    session_raw = self._query_candidate(
                        source, session_inputs, project=session_project
                    )
                    if _candidate_snapshot_matches(session_raw, previewed_source):
                        raw_candidate = session_raw
                if (
                    not _candidate_snapshot_matches(raw_candidate, previewed_source)
                    and not can_rebuild_from_staged_dependency
                ):
                    self._set_status(
                        f"The source for {source.get('name', source_id)!r} changed during the Power Query session. Reopen it and preview again."
                    )
                    return False
                # Downstream query source candidates in the open session were
                # built from these saved upstream steps and refreshed root data.
                definition = source.get("query_definition", {})
                initial_types: dict[str, str] = {}
                if definition.get("operation") == "reference":
                    dependency_ids = definition.get("source_ids", [])
                    if dependency_ids:
                        dependency_id = str(dependency_ids[0])
                        if dependency_id in staged_reference_sources or dependency_id in new_source_ids:
                            initial_types = dict(session_type_maps.get(dependency_id, {}))
                        if not initial_types:
                            initial_types = self._query_input_column_types(
                                source, session_project
                            )
                elif definition.get("operation") in {"append", "merge"}:
                    initial_types = self._query_input_column_types(
                        source,
                        session_project,
                        candidate=raw_candidate,
                        dependency_types=session_type_maps,
                    )
                    if not initial_types:
                        initial_types = source_types_of_candidate(raw_candidate)
                else:
                    # Keep commit-time validation aligned with the types shown
                    # in the editor preview for root and combined queries.
                    initial_types = source_types_of_candidate(raw_candidate)
                transformed = apply_transformations(
                    raw_candidate, validated,
                    parameters=parameter_values(session_project.get("query_parameters", []), session_project.get("query_functions", [])),
                    initial_types=initial_types,
                )
                if (
                    not _candidate_snapshot_matches(transformed, previewed_result)
                    and not can_rebuild_from_staged_dependency
                ):
                    self._set_status(
                        f"The preview for {source.get('name', source_id)!r} no longer matches its steps. Reopen it and preview again."
                    )
                    return False
                result_types = column_types_after_steps(
                    raw_candidate.headers,
                    validated,
                    output_headers=transformed.headers,
                    initial_types=initial_types,
                )
                if source_id in source_settings_affected_ids:
                    old_output = self._loaded_candidates.get(source_id)
                    model_table = self._model_table_for_source(self._project, source_id)
                    calculated_names = {
                        str(item.get("name", ""))
                        for item in (model_table or {}).get("calculated_columns", [])
                    }
                    old_type_map = {
                        str(column): str(column_type)
                        for column, column_type in (model_table or {}).get(
                            "column_types", {}
                        ).items()
                        if str(column) not in calculated_names
                    }
                    old_headers = (
                        [header for header in old_output.headers if header not in calculated_names]
                        if old_output is not None else None
                    )
                    if (
                        (old_headers is not None and transformed.headers != old_headers)
                        or (model_table is not None and result_types != old_type_map)
                    ):
                        self._set_status(
                            "Source settings must preserve existing column names or data types for "
                            f"{source.get('name', source_id)!r} so model and report references remain valid."
                        )
                        return False
                session_type_maps[source_id] = result_types
                staged_output, _calculated_types = self._apply_calculated_columns(
                    source_id,
                    transformed,
                    project=session_project,
                    column_types=result_types,
                )
                existing_steps = validate_steps(source.get("transform_steps", []))
                parameter_affects_query = bool(
                    parameter_references(
                        validated,
                        function_names={
                            item["name"]
                            for item in session_project.get("query_functions", [])
                        },
                    ) & changed_parameter_names
                )
                function_affects_query = bool(
                    function_references(
                        validated, session_project.get("query_functions", [])
                    ) & changed_function_names
                )
                if (
                    frozen_query
                    and validated == existing_steps
                    and not parameter_affects_query
                    and not function_affects_query
                    and not is_function_dependent_reference
                ):
                    # An untouched excluded query remains frozen at its last
                    # evaluated output, even when an upstream source changed.
                    baseline_output = self._loaded_candidates[source_id]
                elif frozen_query:
                    # A user-edited excluded query replays from its cached raw
                    # input, but still does not re-read its external source.
                    baseline_output = staged_output
                elif source_id in staged_reference_sources or source_id in new_source_ids:
                    baseline_output = staged_output
                else:
                    baseline_steps = existing_steps
                    baseline_transformed = apply_transformations(
                        raw_candidate, baseline_steps,
                        parameters=parameter_values(session_project.get("query_parameters", []), session_project.get("query_functions", [])),
                        initial_types=initial_types,
                    )
                    baseline_types = column_types_after_steps(
                        raw_candidate.headers,
                        baseline_steps,
                        output_headers=baseline_transformed.headers,
                        initial_types=initial_types,
                    )
                    baseline_output, _baseline_calculated_types = self._apply_calculated_columns(
                        source_id,
                        baseline_transformed,
                        project=session_project,
                        column_types=baseline_types,
                    )
                baseline_outputs[source_id] = baseline_output
            except (OSError, QueryError, TransformationError, TypeError, ValueError) as exc:
                self._set_status(f"Could not validate the preview for {source.get('name', source_id)!r}: {exc}")
                return False
            validated_results[source_id] = (
                source, result, validated, raw_candidate, transformed
            )
            raw_snapshots[source_id] = raw_candidate

        parameter_change_sources = {
            source_id
            for source_id, (_source, _result, steps, _raw, _transformed)
            in validated_results.items()
            if parameter_references(
                steps,
                function_names={
                    item["name"]
                    for item in session_project.get("query_functions", [])
                },
            ) & changed_parameter_names
        }
        function_change_sources = {
            source_id
            for source_id, (source, _result, steps, _raw, _transformed)
            in validated_results.items()
            if function_references(
                steps, session_project.get("query_functions", [])
            ) & changed_function_names
        }
        function_change_sources.update(
            source_id
            for source_id in function_affected_query_ids
            if source_id in validated_results
            and validated_results[source_id][0].get("query_definition", {}).get(
                "operation"
            ) == "reference"
        )

        dependencies = {
            str(source.get("id", "")): [
                str(item) for item in source.get("query_definition", {}).get("source_ids", [])
            ]
            for source in session_project.get("data_sources", [])
            if source.get("kind") == "query"
        }

        def depends_on(source_id: str, ancestor_id: str) -> bool:
            pending = list(dependencies.get(source_id, []))
            visited: set[str] = set()
            while pending:
                current = pending.pop()
                if current == ancestor_id:
                    return True
                if current in visited:
                    continue
                visited.add(current)
                pending.extend(dependencies.get(current, []))
            return False

        try:
            next_project = deepcopy(session_project)
            base_candidates: dict[str, ImportCandidate] = {}
            base_query_candidates: dict[str, ImportCandidate] = {}
            changes: dict[str, tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]] = {}
            step_change_ids: set[str] = set()
            metadata_change_ids: set[str] = set()
            for source_id, (current_source, result, steps, raw_candidate, transformed) in validated_results.items():
                target = next(
                    item for item in next_project["data_sources"]
                    if item.get("id") == source_id
                )
                if current_source.get("kind") == "query":
                    load_enabled = result.get(
                        "load_enabled", current_source.get("load_enabled", True)
                    )
                    refresh_included = result.get(
                        "include_in_report_refresh",
                        current_source.get("include_in_report_refresh", True),
                    )
                    if not isinstance(load_enabled, bool):
                        raise ProjectFileError(
                            f"The load setting for {current_source.get('name', source_id)!r} must be true or false."
                        )
                    if not isinstance(refresh_included, bool):
                        raise ProjectFileError(
                            f"The refresh setting for {current_source.get('name', source_id)!r} must be true or false."
                        )
                    target["load_enabled"] = load_enabled
                    if load_enabled != self._source_load_enabled(current_source):
                        metadata_change_ids.add(source_id)
                    if refresh_included:
                        target.pop("include_in_report_refresh", None)
                    else:
                        target["include_in_report_refresh"] = False
                    if refresh_included != self._source_refresh_included(current_source):
                        metadata_change_ids.add(source_id)
                model_table = self._model_table_for_source(next_project, source_id)
                old_query_name = (
                    str(model_table.get("name", ""))
                    if model_table is not None
                    else str(current_source.get("query_name", current_source.get("name", "")))
                )
                query_name = str(result.get("name", old_query_name)).strip()
                if (
                    not query_name
                    or len(query_name) > 120
                    or any(ord(char) < 32 for char in query_name)
                ):
                    raise ProjectFileError(
                        "Query names must be 1–120 characters and contain no control characters."
                    )
                if model_table is not None and query_name != old_query_name:
                    model_name_collision = next((
                        item for item in next_project.get("model", {}).get("tables", [])
                        if item is not model_table
                        and str(item.get("name", "")).casefold() == query_name.casefold()
                    ), None)
                    unloaded_name_collision = next((
                        item for item in next_project.get("data_sources", [])
                        if item.get("id") != source_id
                        and self._model_table_for_source(
                            next_project, str(item.get("id", ""))
                        ) is None
                        and item.get("kind") == "query"
                        and str(item.get("query_name", item.get("name", ""))).casefold()
                        == query_name.casefold()
                    ), None)
                    if model_name_collision is not None or unloaded_name_collision is not None:
                        raise ProjectFileError(
                            f"A model table named {query_name!r} already exists."
                        )
                    if query_name.casefold() != old_query_name.casefold():
                        _rename_table_references_in_project(
                            next_project, old_query_name, query_name
                        )
                    model_table["name"] = query_name
                    metadata_change_ids.add(source_id)
                if target.get("query_name") != query_name:
                    metadata_change_ids.add(source_id)
                target["query_name"] = query_name
                previous_m_script = target.get("m_script")
                accepted_m_script = result.get("m_script")
                query_definition = result.get(
                    "query_definition", current_source.get("query_definition", {})
                )
                source_query_names = None
                if query_definition.get("operation") == "append":
                    def query_reference_name(parent_id: Any) -> str:
                        parent_id = str(parent_id)
                        parent_source = source_by_id.get(parent_id, {})
                        staged_parent = query_results.get(parent_id, {})
                        staged_name = str(staged_parent.get("name", "")).strip()
                        if staged_name:
                            return staged_name
                        parent_table = self._model_table_for_source(
                            session_project, parent_id
                        )
                        return str(
                            (parent_table or {}).get("name")
                            or parent_source.get("query_name")
                            or parent_source.get("name", "")
                        )

                    source_query_names = [
                        query_reference_name(parent_id)
                        for parent_id in query_definition.get("source_ids", [])
                    ]
                if target.get("kind") == "m_query":
                    pass  # the script is the source: a session never replaces or drops it
                elif (
                    isinstance(accepted_m_script, str)
                    and m_script_matches_steps(
                        accepted_m_script, query_name, steps,
                        parameter_names=set(parameter_values(
                            session_project.get("query_parameters", [])
                        )),
                        query_functions=session_project.get("query_functions", []),
                        source_query_names=source_query_names,
                        initial_column_types=result.get(
                            "source_column_types", {}
                        ),
                    )
                ):
                    target["m_script"] = accepted_m_script
                else:
                    target.pop("m_script", None)
                if target.get("m_script") != previous_m_script:
                    metadata_change_ids.add(source_id)
                description = str(
                    result.get("description", current_source.get("description", ""))
                ).strip()
                if description:
                    target["description"] = description
                else:
                    target.pop("description", None)
                if description != str(current_source.get("description", "")):
                    metadata_change_ids.add(source_id)
                target["transform_steps"] = steps
                query_group = str(
                    result.get("query_group", current_source.get("query_group", ""))
                ).strip()
                if query_group:
                    target["query_group"] = query_group
                else:
                    target.pop("query_group", None)
                if query_group != str(current_source.get("query_group", "")):
                    metadata_change_ids.add(source_id)
                step_metadata = result.get(
                    "step_metadata", current_source.get("step_metadata", [])
                )
                if step_metadata != current_source.get("step_metadata", []):
                    metadata_change_ids.add(source_id)
                target["step_metadata"] = deepcopy(step_metadata)
                accepted_type_map = result.get("column_types")
                if (
                    source_id in new_source_ids
                    and current_source.get("query_definition", {}).get("operation") == "reference"
                    and source_id in session_type_maps
                ):
                    accepted_type_map = session_type_maps[source_id]
                type_map = (
                    dict(accepted_type_map)
                    if isinstance(accepted_type_map, dict)
                    else column_types_after_steps(
                        raw_candidate.headers,
                        steps,
                        output_headers=transformed.headers,
                    )
                )
                calculated_candidate, calculated_types = self._apply_calculated_columns(
                    source_id,
                    _model_candidate_with_format_errors_as_blank(transformed),
                    project=next_project,
                    column_types=type_map,
                )
                type_map.update(calculated_types)
                table = self._model_table_for_source(next_project, source_id)
                if table is not None:
                    table["column_types"] = type_map
                else:
                    next_project.setdefault("model", {}).setdefault("tables", []).append({
                        "id": source_id,
                        "source_id": source_id,
                        "name": str(
                            target.get("query_name", target.get("name", "Table"))
                        ),
                        "column_types": type_map,
                    })
                raw_snapshots[source_id] = raw_candidate
                existing_steps = validate_steps(current_source.get("transform_steps", []))
                if steps != existing_steps:
                    step_change_ids.add(source_id)
                output_changed = calculated_candidate != self._loaded_candidates.get(source_id)
                is_derived_query = current_source.get("kind") == "query"
                # A refreshed dependent query is a derived preview, not an
                # independent staged edit. Rebuild it from the committed
                # upstream result below; only an explicit query-step edit may
                # become a query base candidate.
                if (
                    source_id in new_source_ids
                    or source_id in source_settings_change_ids
                    or source_id in script_change_ids
                    or steps != existing_steps
                    or (output_changed and not is_derived_query)
                    or source_id in parameter_change_sources
                    or source_id in function_change_sources
                ):
                    changes[source_id] = (current_source, result, steps)
                    base_candidates[source_id] = calculated_candidate
                    base_query_candidates[source_id] = transformed

            # A dependent whose own steps did not change is rebuilt from the committed parent, never from its preview.
            for derived_id in list(changes):
                derived_source, _derived_result, derived_steps = changes[derived_id]
                if (
                    derived_source.get("kind") == "query"
                    and derived_id not in new_source_ids
                    and self._source_refresh_included(derived_source)
                    and derived_steps == validate_steps(derived_source.get("transform_steps", []))
                    and any(depends_on(derived_id, other) for other in changes if other != derived_id)
                ):
                    changes.pop(derived_id)
                    base_candidates.pop(derived_id, None)
                    base_query_candidates.pop(derived_id, None)

            affected_sqlite_source_ids = set(source_settings_change_ids)
            affected_sqlite_source_ids.update(
                source_id
                for source_id in new_source_ids
                if source_by_id.get(source_id, {}).get("kind") == "sqlite"
            )
            if self._sqlite_binding_conflict(
                next_project.get("data_sources", []),
                affected_sqlite_source_ids,
            ):
                self._set_status(
                    "This SQLite database table is already linked to another source in the project."
                )
                return False

            eligible_sources = [
                item for item in self._source_dependency_order(
                    next_project.get("data_sources", [])
                )
                if self._source_load_enabled(item)
                and (
                    str(item.get("id", "")) in self._loaded_candidates
                    or str(item.get("id", "")) in new_source_ids
                )
            ]
            selected_new_source = next(
                (
                    source_id for source_id, (_source, result, *_rest)
                    in validated_results.items()
                    if source_id in new_source_ids
                    and result.get("is_active")
                    and self._source_load_enabled(source_by_id[source_id])
                ),
                None,
            )
            if selected_new_source is not None:
                next_project["active_source_id"] = selected_new_source
            active_source = next((
                item for item in eligible_sources
                if str(item.get("id", "")) == str(self._active_source_id or "")
            ), None)
            if active_source is None:
                next_project["active_source_id"] = (
                    selected_new_source
                    or (str(eligible_sources[0]["id"]) if eligible_sources else None)
                )

            if not changes and not deleted_query_ids:
                # Close & Apply also refreshes the active query preview. Keep the
                # accepted raw snapshots so switching queries cannot restore stale rows.
                if metadata_change_ids or parameters_changed or functions_changed:
                    try:
                        next_project = validate_project(next_project)
                    except ProjectFileError as exc:
                        self._set_status(f"Could not apply Power Query query settings: {exc}")
                        return False
                    self._project = next_project
                    self._raw_candidates.update(raw_snapshots)
                    self._sync_active_source_after_session_settings()
                    self._dirty = True
                    self._refresh_model_view()
                    self._refresh_report()
                    self.stateChanged.emit()
                    if functions_changed and not parameters_changed and not metadata_change_ids:
                        self._set_status("Updated Power Query functions")
                    elif functions_changed and parameters_changed and not metadata_change_ids:
                        self._set_status("Updated Power Query parameters and functions")
                    elif parameters_changed and not metadata_change_ids:
                        self._set_status("Updated Power Query parameters")
                    elif parameters_changed:
                        self._set_status(
                            f"Updated Power Query parameters"
                            f"{' and functions' if functions_changed else ''} and settings for "
                            f"{len(metadata_change_ids)} quer"
                            f"{'y' if len(metadata_change_ids) == 1 else 'ies'}"
                        )
                    else:
                        self._set_status(
                            f"Updated query settings for {len(metadata_change_ids)} quer"
                            f"{'y' if len(metadata_change_ids) == 1 else 'ies'}"
                        )
                else:
                    self._raw_candidates.update(raw_snapshots)
                    self._set_status("Power Query previews are current; there are no query changes to apply.")
                return True

            # A new query's stored conversion steps are part of staging its
            # typed result against the current parent previews. It has no
            # previously saved output that can conflict with a parent edit.
            changed_ids = sorted(step_change_ids - new_source_ids)
            for index, left_id in enumerate(changed_ids):
                for right_id in changed_ids[index + 1:]:
                    if depends_on(left_id, right_id) or depends_on(right_id, left_id):
                        self._set_status(
                            "Apply transformations to dependent queries one at a time so each preview uses the latest upstream result."
                        )
                        return False

            next_project = validate_project(next_project)
            dependent_candidates, dependent_types, dependent_query_candidates = self._rebuild_query_dependents(
                next_project,
                base_candidates,
                base_query_candidates=base_query_candidates,
            )
            for dependent_id, type_map in dependent_types.items():
                table = self._model_table_for_source(next_project, dependent_id)
                if table is not None:
                    table["column_types"] = type_map
            next_project = validate_project(next_project)
            relationship_candidates = dict(base_candidates)
            relationship_candidates.update(dependent_candidates)
            self._validate_loaded_relationship_candidates(
                next_project, relationship_candidates
            )
        except (
            StopIteration,
            OSError,
            ProjectFileError,
            QueryError,
            TransformationError,
            TypeError,
            ValueError,
        ) as exc:
            self._set_status(f"Could not apply the Power Query session: {exc}")
            return False

        credential_updates: dict[str, tuple[str, dict[str, Any]]] = {}
        for source_id, password in staged_sql_passwords.items():
            source = source_by_id.get(source_id, {})
            connection = dict(source.get("connection", {}))
            credential_ref = str(connection.get("credential_ref", ""))
            if not credential_ref:
                self._set_status("The staged SQL Server credential reference is missing.")
                return False
            previous = credential_updates.get(credential_ref)
            if previous is not None and previous[0] != password:
                self._set_status(
                    "Staged SQL Server sources cannot reuse one credential reference for different passwords."
                )
                return False
            credential_updates[credential_ref] = (password, connection)
        existing_credential_refs = {
            str(source.get("connection", {}).get("credential_ref", ""))
            for source in self._project.get("data_sources", [])
            if source.get("kind") == "sql_server"
        }
        if existing_credential_refs & credential_updates.keys():
            self._set_status(
                "A staged SQL Server source reused an existing credential reference. Reopen the connector and try again."
            )
            return False

        attempted_credentials: list[tuple[str, dict[str, Any]]] = []
        for credential_ref, (password, connection) in credential_updates.items():
            attempted_credentials.append((credential_ref, connection))
            try:
                set_sql_server_password(credential_ref, password, connection)
            except CredentialStoreError as exc:
                cleanup_failed = False
                for attempted_ref, attempted_connection in reversed(
                    attempted_credentials
                ):
                    self._sql_server_passwords.pop(
                        sql_server_credential_account(
                            attempted_ref, attempted_connection
                        ),
                        None,
                    )
                    try:
                        delete_sql_server_password(
                            attempted_ref, attempted_connection
                        )
                    except CredentialStoreError:
                        cleanup_failed = True
                suffix = (
                    " Some staged Keychain entries could not be removed."
                    if cleanup_failed else ""
                )
                self._set_status(
                    f"Could not save SQL Server credentials: {exc}.{suffix}"
                )
                return False
        for credential_ref, (password, connection) in credential_updates.items():
            self._sql_server_passwords[
                sql_server_credential_account(credential_ref, connection)
            ] = password

        self._project = next_project
        credential_cleanup_failed = False
        remaining_credential_refs = {
            str(source.get("connection", {}).get("credential_ref", ""))
            for source in next_project.get("data_sources", [])
            if source.get("kind") == "sql_server"
        }
        for credential_ref, connection in deleted_sql_credentials:
            if not credential_ref or credential_ref in remaining_credential_refs:
                continue
            self._sql_server_passwords.pop(
                sql_server_credential_account(credential_ref, connection), None
            )
            try:
                delete_sql_server_password(credential_ref, connection)
            except CredentialStoreError:
                credential_cleanup_failed = True
        for deleted_id in deleted_query_ids:
            self._loaded_candidates.pop(deleted_id, None)
            self._reset_silent_refusal_notice()
            self._query_candidates.pop(deleted_id, None)
            self._raw_candidates.pop(deleted_id, None)
            self._source_load_errors.pop(deleted_id, None)
        self._raw_candidates.update(raw_snapshots)
        self._loaded_candidates.update(dependent_candidates)
        self._reset_silent_refusal_notice()
        self._query_candidates.update(dependent_query_candidates)
        for updated_id in dependent_candidates:
            self._source_load_errors.pop(updated_id, None)
        self._sync_active_source_after_session_settings()
        active_candidate = dependent_candidates.get(str(self._active_source_id or ""))
        if active_candidate is not None and self._active_source_id:
            active_source = source_by_id.get(self._active_source_id)
            active_path = (
                self._resolved_source_path(active_source)
                if active_source and active_source.get("kind") not in PATHLESS_SOURCE_KINDS
                else None
            )
            self._install_source(active_path, self._active_source_id, active_candidate)
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._dirty = True
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        recent_source_errors: list[str] = []
        for source_id in new_source_ids:
            source = source_by_id.get(source_id, {})
            if not source.get("path"):
                continue
            try:
                self._recent_source_store.add(
                    self._resolved_source_path(source),
                    str(source.get("kind", "")),
                    dict(source.get("parser_options", {})),
                    display_name=str(source.get("name", "")),
                )
            except (OSError, TypeError, ValueError) as exc:
                recent_source_errors.append(str(exc))
        if deleted_query_ids and changes:
            self._set_status(
                f"Applied changes to {len(changes)} quer{'y' if len(changes) == 1 else 'ies'} "
                f"and deleted {len(deleted_query_ids)} quer{'y' if len(deleted_query_ids) == 1 else 'ies'}"
            )
        elif deleted_query_ids:
            self._set_status(
                f"Deleted {len(deleted_query_ids)} quer{'y' if len(deleted_query_ids) == 1 else 'ies'}"
            )
        else:
            self._set_status(
                f"Applied Power Query changes to {len(changes)} quer{'y' if len(changes) == 1 else 'ies'}"
            )
        if recent_source_errors:
            self._set_status(
                self.statusMessage + "; recent source history could not be saved"
            )
        if credential_cleanup_failed:
            self._set_status(
                self.statusMessage + "; an unused SQL Server credential remains in Keychain"
            )
        return True

    def _sync_active_source_after_session_settings(self) -> None:
        """Keep the data view on a model-loaded source after query load changes."""
        active_source_id = self._project.get("active_source_id")
        if active_source_id == self._active_source_id:
            return
        if not active_source_id:
            self._clear_source(clear_selection=True)
            return
        source_id = str(active_source_id)
        candidate = self._loaded_candidates.get(source_id)
        source = next(
            (item for item in self._project.get("data_sources", [])
             if str(item.get("id", "")) == source_id),
            None,
        )
        if candidate is None or source is None or not self._source_load_enabled(source):
            self._clear_source(clear_selection=True)
            return
        path = (
            self._resolved_source_path(source)
            if source.get("kind") not in PATHLESS_SOURCE_KINDS
            else None
        )
        self._install_source(path, source_id, candidate)
        self._source_warning = self._compose_source_warning()

    def _source_id_for_path(
        self,
        path: Path,
        *,
        kind: str | None = None,
        parser_options: dict[str, Any] | None = None,
        header_row_used: int | None = None,
    ) -> str | None:
        target = Path(path).expanduser().resolve()
        legacy_auto_header_source_id: str | None = None
        for source in self._project.get("data_sources", []):
            if source.get("kind") == "inline" or not source.get("path"):
                continue
            if kind is not None and source.get("kind") != kind:
                continue
            try:
                if self._resolved_source_path(source) != target:
                    continue
            except (OSError, RuntimeError, TypeError, ValueError):
                continue

            if kind == "sqlite" and parser_options is not None:
                existing_options = source.get("parser_options", {})
                if existing_options.get("table_name") != parser_options.get("table_name"):
                    continue
            elif kind == "excel" and parser_options is not None:
                existing_options = source.get("parser_options", {})
                if existing_options.get("sheet_name") != parser_options.get("sheet_name"):
                    continue
                # Raw worksheet rows and header-promoted rows are distinct
                # sources even when both store automatic header selection.
                if bool(existing_options.get("raw_rows", False)) != bool(
                    parser_options.get("raw_rows", False)
                ):
                    continue
                saved_header_row = existing_options.get("header_row")
                requested_header_row = parser_options.get("header_row")
                if saved_header_row == requested_header_row:
                    return str(source["id"])
                # Older auto-detect imports persisted the detected row number.
                # Reimporting that same detected row should replace the source
                # and normalize its options instead of silently adding a table.
                legacy_auto_header_match = (
                    requested_header_row is None
                    and isinstance(saved_header_row, int)
                    and not isinstance(saved_header_row, bool)
                    and saved_header_row == header_row_used
                )
                if legacy_auto_header_match and legacy_auto_header_source_id is None:
                    legacy_auto_header_source_id = str(source["id"])
                continue
            return str(source["id"])
        return legacy_auto_header_source_id

    def _unique_table_name(self, desired_name: str) -> str:
        base = desired_name.strip() or "Table"
        used = {
            str(table.get("name", "")).casefold()
            for table in self._project.get("model", {}).get("tables", [])
        }
        if base.casefold() not in used:
            return base
        suffix = 2
        while f"{base} ({suffix})".casefold() in used:
            suffix += 1
        return f"{base} ({suffix})"

    def refresh_source(self) -> None:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Report refresh"))
            return
        if self.activeSourceExcludedFromRefresh:
            source = next(
                (item for item in self._project.get("data_sources", [])
                 if item.get("id") == self._active_source_id),
                None,
            )
            self._set_status(
                f"{source.get('name', 'This query')} is excluded from report refresh."
                if source else "The active query is excluded from report refresh."
            )
            return
        if not self.canRefreshSource or self._active_source_id is None:
            self._set_status(
                "This query holds its own data; there is nothing to refresh."
                if self._active_source_kind == "m_query"
                else "The active source cannot be refreshed"
            )
            return

        self._refresh_sources([self._active_source_id], refresh_all=False)

    def refresh_all_sources(self) -> None:
        if self._store_tables_loaded():
            self._set_status(self._large_data_refusal("Report refresh"))
            return
        if not self.canRefreshAllSources:
            self._set_status("There are no linked sources available to refresh.")
            return
        roots = [
            str(source["id"])
            for source in self._project.get("data_sources", [])
            if self._source_is_refresh_root(source)
        ]
        self._refresh_sources(roots, refresh_all=True)

    def _refresh_sources(self, root_ids: list[str], *, refresh_all: bool) -> None:
        sources = self._project.get("data_sources", [])
        sources_by_id = {str(source["id"]): source for source in sources}
        valid_roots = [source_id for source_id in root_ids if source_id in sources_by_id]
        if not valid_roots:
            self._set_status("There are no linked sources available to refresh.")
            return
        active_source = sources_by_id.get(self._active_source_id or "")
        if not refresh_all and active_source is not None and active_source.get("store"):
            self._set_status(f"{active_source.get('name', 'This table')} is a large-data table. Import the file again to reload it.")
            return
        if not refresh_all and active_source is None:
            self._set_status("The active source record is unavailable.")
            return
        affected_ids: set[str] = set()

        def include_dependencies(source_id: str) -> None:
            if source_id in affected_ids:
                return
            source = sources_by_id[source_id]
            affected_ids.add(source_id)
            if (
                source.get("kind") == "query"
                and self._source_refresh_included(source)
            ):
                for dependency in source["query_definition"]["source_ids"]:
                    include_dependencies(dependency)

        refreshing_source_id: str | None = None
        try:
            for root_id in valid_roots:
                include_dependencies(root_id)
            changed = True
            while changed:
                changed = False
                for source in sources:
                    if source.get("kind") != "query" or source["id"] in affected_ids:
                        continue
                    if any(
                        dependency in affected_ids
                        for dependency in source["query_definition"]["source_ids"]
                    ):
                        include_dependencies(str(source["id"]))
                        changed = True

            ordered = [
                source for source in self._source_dependency_order(sources)
                if str(source["id"]) in affected_ids
            ]
            refreshed: dict[str, ImportCandidate] = {}
            raw_candidates: dict[str, ImportCandidate] = {}
            query_candidates: dict[str, ImportCandidate] = {}
            calculated_type_maps: dict[str, dict[str, str]] = {}
            query_type_maps: dict[str, dict[str, str]] = {}
            for source in ordered:
                source_id = str(source["id"])
                refreshing_source_id = source_id
                kind = source.get("kind")
                if kind == "query":
                    if not self._source_refresh_included(source):
                        previous = self._loaded_candidates.get(source_id)
                        if previous is None:
                            raise QueryError(
                                f"Cannot refresh dependent query {source.get('name', source_id)!r}: "
                                "it is excluded from report refresh and has no cached result. "
                                "Include it in report refresh and try again."
                            )
                        refreshed[source_id] = previous
                        query_candidates[source_id] = self._query_candidates.get(
                            source_id, previous
                        )
                        continue
                    # Downstream queries consume error-bearing query results, not
                    # the blanked model projection.
                    raw = self._query_candidate(
                        source, {**refreshed, **query_candidates},
                        project=self._project,
                    )
                elif kind in {"inline", "m_query"}:
                    raw = self._raw_candidate_for_source(source)
                elif kind == "sql_server":
                    raw = self._sql_server_candidate_for_source(source)
                elif kind == "odata":
                    raw = self._odata_candidate_for_source(source)
                elif kind == "web":
                    raw = self._web_candidate_for_source(source)
                elif kind == "folder":
                    if source.get("store"):
                        raise ValueError(f"{source.get('name', source_id)} is a large-data table. Import the file again to reload it.")
                    raw = parse_folder(
                        self._resolved_source_path(source),
                        options=source.get("parser_options", {}),
                    )
                else:
                    if source.get("store"):
                        raise ValueError(f"{source.get('name', source_id)} is a large-data table. Import the file again to reload it.")
                    raw = parse_file(
                        self._resolved_source_path(source),
                        options=source.get("parser_options", {}),
                        expected_kind=kind,
                    )
                if kind != "query":
                    raw.set_source_identity(
                        source_id,
                        preserve_origins=kind == "folder",
                    )
                raw_candidates[source_id] = raw
                definition = source.get("query_definition", {})
                input_types: dict[str, str] = (
                    self._query_input_column_types(
                        source,
                        self._project,
                        candidate=raw,
                        dependency_types=query_type_maps,
                    )
                    if kind == "query"
                    else source_types_of_candidate(raw)
                )
                query_candidate = apply_transformations(
                    raw, source.get("transform_steps", []),
                    parameters=parameter_values(self._project.get("query_parameters", []), self._project.get("query_functions", [])),
                    initial_types=input_types,
                )
                base_types = column_types_after_steps(
                    raw.headers,
                    source.get("transform_steps", []),
                    output_headers=query_candidate.headers,
                    initial_types=input_types,
                )
                query_type_maps[source_id] = base_types
                query_candidates[source_id] = query_candidate
                refreshed[source_id], calculated_type_maps[source_id] = (
                    self._apply_calculated_columns(
                        source_id,
                        _model_candidate_with_format_errors_as_blank(query_candidate),
                        column_types=base_types,
                    )
                )

            next_project = deepcopy(self._project)
            metadata_changed = False
            for source_id, raw in raw_candidates.items():
                source = sources_by_id[source_id]
                type_map = dict(query_type_maps[source_id])
                type_map.update(calculated_type_maps.get(source_id, {}))
                table = next(
                    (item for item in next_project.get("model", {}).get("tables", [])
                     if item.get("id") == source_id or item.get("source_id") == source_id),
                    None,
                )
                if table is not None and table.get("column_types", {}) != type_map:
                    table["column_types"] = type_map
                    metadata_changed = True
            next_project = validate_project(next_project)
            self._validate_loaded_relationship_candidates(next_project, refreshed)
        except (KeyError, OSError, ProjectFileError, TypeError, ValueError) as exc:
            failed_source = sources_by_id.get(refreshing_source_id or "", active_source or {})
            failed_name = str(failed_source.get("name", "the source"))
            failed_id = refreshing_source_id or self._active_source_id
            if failed_id:
                self._source_load_errors[failed_id] = f"Could not refresh {failed_name}: {exc}"
            self._source_warning = self._compose_source_warning()
            self.stateChanged.emit()
            title = "Could not refresh all sources" if refresh_all else "Could not refresh source"
            detail = f"Could not refresh {failed_name}:\n\n{exc}" if refresh_all else str(exc)
            QMessageBox.critical(None, title, detail)
            return

        self._project = next_project
        self._loaded_candidates.update(refreshed)
        self._reset_silent_refusal_notice()
        self._query_candidates.update(query_candidates)
        self._raw_candidates.update(raw_candidates)
        if metadata_changed:
            self._dirty = True
        for source_id in affected_ids:
            self._source_load_errors.pop(source_id, None)
        self._source_load_errors.pop("__active_selection__", None)
        active_candidate = (
            refreshed.get(self._active_source_id or "")
            or self._loaded_candidates.get(self._active_source_id or "")
        )
        if self._active_source_id and active_candidate is not None:
            self._install_source(
                self._active_source_path,
                self._active_source_id,
                active_candidate,
            )
        self._source_warning = self._compose_source_warning()
        self._current_region = None
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        if refresh_all:
            notice = next(
                (candidate.notices[0] for candidate in refreshed.values() if candidate.notices),
                "",
            )
            suffix = f" · {notice}" if notice else ""
            skipped_store_names = [
                str(source.get("name", source.get("id", "")))
                for source in self._project.get("data_sources", [])
                if source.get("store")
            ]
            skipped_note = (
                f" Large-data tables are skipped: {', '.join(skipped_store_names)}."
                if skipped_store_names
                else ""
            )
            self._set_status(
                f"Refreshed all supported linked sources and dependent queries{suffix}{skipped_note}"
            )
        else:
            refreshed_active = refreshed.get(self._active_source_id or "")
            notices = refreshed_active.notices if refreshed_active else []
            suffix = f" · {notices[0]}" if notices else ""
            self._set_status(
                f"Refreshed {active_source.get('name', 'the active source')}{suffix}"
            )


    @Slot()
    def add_page(self) -> None:
        pages = self._project["report"]["pages"]
        page = {
            "id": str(uuid4()),
            "name": f"Page {len(pages) + 1}",
            "visuals": [],
            "filters": [],
            "visual_filters": [],
            "visual_interactions": [],
            "hidden": False,
        }
        pages.append(page)
        self._active_page_id = page["id"]
        self._project["report"]["active_page_id"] = page["id"]
        self._cross_filters.clear()
        self._selected_visual = ""
        self._selected_visual_ids.clear()
        self._creating_visual = False
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Added {page['name']}")

    @Slot(str, str)
    def rename_page(self, page_id: str, new_name: str) -> None:
        if not new_name.strip():
            return
        pages = self._project["report"]["pages"]
        for page in pages:
            if page["id"] == page_id:
                page["name"] = new_name.strip()
                self._dirty = True
                self.stateChanged.emit()
                self._set_status(f"Renamed page to {new_name}")
                return

    @Slot(str)
    def delete_page(self, page_id: str) -> None:
        pages = self._project["report"]["pages"]
        if len(pages) <= 1:
            return # Must preserve at least one page
        
        index_to_remove = -1
        for i, page in enumerate(pages):
            if page["id"] == page_id:
                index_to_remove = i
                break
        
        if index_to_remove != -1:
            deleted_name = pages[index_to_remove]["name"]
            del pages[index_to_remove]
            if self._active_page_id == page_id:
                new_idx = max(0, index_to_remove - 1)
                self._active_page_id = pages[new_idx]["id"]
                self._project["report"]["active_page_id"] = self._active_page_id
                self._cross_filters.clear()
                self._selected_visual = ""
                self._selected_visual_ids.clear()
                self._creating_visual = False
            self._dirty = True
            self._refresh_report()
            self.stateChanged.emit()
            self._set_status(f"Deleted {deleted_name}")

    @Slot(str)

    @Slot(str, int, int)
    def move_visual(self, visual_id: str, x: int, y: int) -> None:
        page = self._active_page()
        if page is None:
            return
        visuals = page.get("visuals", [])
        visual = next((
            item for item in visuals
            if isinstance(item, dict) and item.get("id") == visual_id
        ), None)
        if visual is None:
            return
        next_x = max(0, int(x))
        next_y = max(0, int(y))
        delta_x = next_x - float(visual.get("x", 0))
        delta_y = next_y - float(visual.get("y", 0))
        group_id = visual.get("group_id")
        moving = [
            item for item in visuals
            if isinstance(item, dict)
            and (item is visual or (group_id and item.get("group_id") == group_id))
        ]
        if moving:
            left = min(float(item.get("x", 0)) for item in moving)
            top = min(float(item.get("y", 0)) for item in moving)
            right = max(
                float(item.get("x", 0)) + min(1280.0, max(10.0, float(item.get("width", 300))))
                for item in moving
            )
            bottom = max(
                float(item.get("y", 0)) + min(720.0, max(10.0, float(item.get("height", 200))))
                for item in moving
            )
            delta_x = max(-left, min(delta_x, 1280.0 - right))
            delta_y = max(-top, min(delta_y, 720.0 - bottom))
            for item in moving:
                item["x"] = max(0.0, float(item.get("x", 0)) + delta_x)
                item["y"] = max(0.0, float(item.get("y", 0)) + delta_y)
        self._dirty = True
        self.stateChanged.emit()


    @Slot(str, str)
    def add_field_to_well(self, well_name: str, field_name: str) -> None:
        if self._store_tables_loaded():
            if not self._store_s1():
                self._set_status(self._large_data_refusal("Visual fields"))
                return
            refusal = self._store_well_refusal(well_name, field_name)
            if refusal:
                self._set_status(refusal)
                return
        if not self._selected_visual:
            return
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        table_id = self._active_model_table_id()
        if visual is None or well_name not in {
            str(item["name"]) for item in self.activeVisualWells
        }:
            self._set_status("Choose an available field well first.")
            return
        measure_name = _visual_measure_name(field_name)
        is_measure = measure_name is not None
        if is_measure:
            actual_measure = next((
                str(item["name"])
                for item in self._project.get("model", {}).get("measures", [])
                if str(item.get("name", "")).casefold() == measure_name.casefold()
            ), None)
            if actual_measure is None:
                self._set_status("That DAX measure is no longer available.")
                return
            field_name = _visual_measure_binding(actual_measure)
            if visual.get("type") == "slicer":
                self._set_status(
                    "A Slicer needs a column field so its values can filter the report."
                )
                return
            allowed_measure_wells = {
                "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
                "Maximum", "Target", "Indicator", "Target goals", "Fields", "Values",
            }
            if well_name not in allowed_measure_wells or visual.get("type") == "scatter":
                self._set_status(
                    "Add DAX measures to a visual value well. Category, map, and scatter wells use columns."
                )
                return
        if not table_id or (not is_measure and field_name not in self._headers):
            self._set_status("Choose a field from the loaded table.")
            return

        fields = visual.setdefault("fields", {})
        well_fields = fields.setdefault(well_name, [])
        table_field_well = visual.get("type") == "table" and well_name == "Fields"
        bound_table_id = str(visual.get("table_id", ""))
        stored_binding: Any = field_name
        if (
            bound_table_id
            and bound_table_id != table_id
            and not is_measure
            and table_field_well
        ):
            measures = [
                _visual_measure_name(item)
                for item in well_fields
                if _visual_measure_name(item) is not None
            ]
            dimensions = [
                item for item in well_fields
                if _visual_measure_name(item) is None
            ]
            if len(measures) != 1 or dimensions:
                self._set_status(
                    "A related-table field needs one existing DAX measure and no other table fields."
                )
                return
            measure_table_id, measure_error = self._measure_reference_table_id(
                measures[0]
            )
            if measure_error or measure_table_id != bound_table_id:
                self._set_status(
                    measure_error
                    or "The related-table field must group a measure from the visual's current table."
                )
                return
            stored_binding = {"table_id": table_id, "column": field_name}
            visual["table_id"] = table_id
        elif bound_table_id and bound_table_id != table_id and not is_measure:
            self._set_status(
                "This visual is bound to another table. Select a related-table field only for a Table visual with one measure."
            )
            return
        elif not bound_table_id and not is_measure:
            visual["table_id"] = table_id

        if any(
            _visual_field_column(item) == field_name
            and (
                not isinstance(item, dict)
                or str(item.get("table_id", table_id)) == table_id
            )
            for item in well_fields
        ):
            return
        if is_measure and well_fields and not table_field_well:
            self._set_status("This value well uses one DAX measure at a time.")
            return
        if (
            not is_measure
            and not table_field_well
            and well_name in {
                "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
                "Maximum", "Target", "Indicator", "Target goals", "Fields", "Values",
            }
            and any(_visual_measure_name(item) is not None for item in well_fields)
        ):
            self._set_status("Remove the DAX measure before adding a column to this value well.")
            return
        if visual.get("type") == "card" and well_name == "Fields" and well_fields:
            self._set_status("A Card visual uses one field. Remove the current field to replace it.")
            return
        if visual.get("type") == "matrix" and well_name in {"Rows", "Columns", "Values"} and well_fields:
            self._set_status("This Matrix visual supports one field in each row, column, and value well.")
            return
        if visual.get("type") == "scatter" and well_name in {"X-axis", "Y-axis", "Legend", "Details"} and well_fields:
            self._set_status("This Scatter chart supports one field in each axis, legend, and details well.")
            return
        if visual.get("type") in {"lineClusteredColumn", "lineStackedColumn"} and well_name in {"Column Y-axis", "Line Y-axis", "Column legend"} and well_fields:
            self._set_status("This Combo chart supports one field in each value well.")
            return
        if visual.get("type") == "gauge" and well_name in {"Value", "Minimum", "Maximum", "Target"} and well_fields:
            self._set_status("This Gauge supports one field in each value well.")
            return
        if visual.get("type") == "kpi" and well_name in {"Indicator", "Trend axis", "Target goals"} and well_fields:
            self._set_status("This KPI supports one field in each indicator, trend, and target well.")
            return
        if visual.get("type") == "map" and well_name in {"Location", "Latitude", "Longitude", "Size", "Legend"} and well_fields:
            self._set_status("This Map supports one field in each location, coordinate, size, and legend well.")
            return
        if visual.get("type") in {"filledMap", "shapeMap"} and well_name in {"Location", "Legend", "Values"} and well_fields:
            self._set_status("This map supports one field in each Location, Legend, and Values well.")
            return

        if is_measure and table_field_well:
            existing_dimensions = [
                item for item in well_fields
                if _visual_measure_name(item) is None
            ]
            if existing_dimensions:
                measure_table_id, measure_error = self._measure_reference_table_id(
                    measure_name or ""
                )
                if (
                    not measure_error
                    and measure_table_id != str(visual.get("table_id", table_id))
                ):
                    if len(existing_dimensions) != 1:
                        self._set_status(
                            "A related-table Table visual supports one dimension field and one measure."
                        )
                        return
                    dimension = existing_dimensions[0]
                    if isinstance(dimension, dict):
                        dimension_table_id = str(dimension.get("table_id", table_id))
                        dimension_column = _visual_field_column(dimension)
                    else:
                        dimension_table_id = str(visual.get("table_id", table_id))
                        dimension_column = _visual_field_column(dimension)
                    well_fields[well_fields.index(dimension)] = {
                        "table_id": dimension_table_id,
                        "column": dimension_column,
                    }
        visual.setdefault("table_id", table_id)
        well_fields.append(stored_binding)
        if not is_measure:
            visual_type = str(visual.get("type", ""))
            fallback_aggregation: str | None = None
            supports_model_default = (
                (well_name == "Y-axis" and visual_type != "scatter")
                or (
                    visual_type in {"lineClusteredColumn", "lineStackedColumn"}
                    and well_name in {"Column Y-axis", "Line Y-axis"}
                )
                or (
                    visual_type == "gauge"
                    and well_name in {"Value", "Minimum", "Maximum", "Target"}
                )
                or (visual_type == "card" and well_name == "Fields")
                or (visual_type == "matrix" and well_name == "Values")
                or (visual_type in {"filledMap", "shapeMap"} and well_name == "Values")
            )
            if well_name in {
                "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
                "Maximum", "Target", "Indicator", "Target goals",
            } and visual_type != "scatter":
                fallback_aggregation = "sum"
            elif visual_type == "card" and well_name == "Fields":
                has_numeric = any(
                    _report_number(row.get(field_name)) is not None
                    for row in self._rows
                )
                fallback_aggregation = "sum" if has_numeric else "count"
            elif visual_type == "matrix" and well_name == "Values":
                has_numeric = any(
                    _report_number(row.get(field_name)) is not None
                    for row in self._rows
                )
                fallback_aggregation = "sum" if has_numeric else "count"
            elif visual_type in {"filledMap", "shapeMap"} and well_name == "Values":
                has_numeric = any(
                    _report_number(row.get(field_name)) is not None
                    for row in self._rows
                )
                fallback_aggregation = "sum" if has_numeric else "count"
            if fallback_aggregation is not None:
                model_default = (
                    self._model_column_default_summarization(table_id, field_name)
                    if supports_model_default else None
                )
                aggregation = (
                    model_default
                    if model_default not in {None, "auto"}
                    else fallback_aggregation
                )
                visual.setdefault("field_aggregations", {}).setdefault(
                    field_name, aggregation
                )
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(str, "QVariant")
    def remove_field_from_well(self, well_name: str, field_binding: Any) -> None:
        if not self._selected_visual:
            return
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None:
            return
        well_fields = visual.get("fields", {}).get(well_name, [])
        if field_binding not in well_fields:
            return
        field_name = _visual_field_column(field_binding)
        well_fields.remove(field_binding)
        if well_name in {
            "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
            "Maximum", "Target", "Indicator", "Target goals",
        } or (
            well_name == "Fields" and visual.get("type") == "card"
        ) or (
            well_name == "Values" and visual.get("type") in {"matrix", "filledMap", "shapeMap"}
        ):
            visual.get("field_aggregations", {}).pop(field_name, None)
        self._dirty = True
        self._report_view_refusal_for_user_action()
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(str, str, str)
    def set_field_aggregation(
        self, well_name: str, field_name: str, aggregation: str
    ) -> None:
        if _visual_measure_name(field_name) is not None:
            self._set_status("DAX measures are already evaluated values and cannot be re-aggregated.")
            return
        key = aggregation.strip().casefold()
        if key not in _VISUAL_FIELD_AGGREGATIONS:
            self._set_status("Choose Sum, Count, or Average for this field.")
            return
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        allowed_well = (
            well_name in {"Y-axis", "Column Y-axis", "Line Y-axis"}
            or (
                well_name in {"Value", "Minimum", "Maximum", "Target"}
                and visual is not None and visual.get("type") == "gauge"
            )
            or (
                well_name in {"Indicator", "Target goals"}
                and visual is not None and visual.get("type") == "kpi"
            )
            or (well_name == "Fields" and visual is not None and visual.get("type") == "card")
            or (well_name == "Values" and visual is not None and visual.get("type") == "matrix")
            or (
                well_name == "Values" and visual is not None
                and visual.get("type") in {"filledMap", "shapeMap"}
            )
        )
        if visual is None or not allowed_well or field_name not in visual.get("fields", {}).get(well_name, []):
            self._set_status("Choose an assigned field first.")
            return
        aggregations = visual.setdefault("field_aggregations", {})
        if aggregations.get(field_name, "sum") == key:
            return
        aggregations[field_name] = key
        self._dirty = True
        self._report_view_refusal_for_user_action()
        self._refresh_report()
        self.stateChanged.emit()

    @Slot(str, str)
    def set_visual_type(self, title: str, v_type: str) -> None:
        page = self._project["report"]["pages"][self.activePageIndex]
        for visual in page.get("visuals", []):
            if isinstance(visual, dict) and visual.get("title") == title:
                visual["type"] = v_type
                self._report_filter_context_cache.clear()
                self._dirty = True
                self.stateChanged.emit()
                return

    @Slot()
    def begin_new_visual(self) -> None:
        self._selected_visual = ""
        self._selected_visual_ids = []
        self._creating_visual = True
        self.stateChanged.emit()
        self._set_status("Choose a supported visual type to add it to the report.")

    @Slot(str)
    def add_blank_visual(self, visual_type: str) -> None:
        labels = {
            "bar": "Bar chart",
            "column": "Column chart",
            "stackedBar": "Stacked bar chart",
            "stackedColumn": "Stacked column chart",
            "bar100": "100% stacked bar chart",
            "column100": "100% stacked column chart",
            "stackedArea": "Stacked area chart",
            "area100": "100% stacked area chart",
            "waterfall": "Waterfall chart",
            "treemap": "Treemap",
            "ribbon": "Ribbon chart",
            "matrix": "Matrix",
            "scatter": "Scatter chart",
            "line": "Line chart",
            "lineStackedColumn": "Line and stacked column chart",
            "lineClusteredColumn": "Line and clustered column chart",
            "gauge": "Gauge",
            "kpi": "KPI",
            "map": "Map",
            "filledMap": "Filled map",
            "shapeMap": "Shape map",
            "area": "Area chart",
            "pie": "Pie chart",
            "donut": "Donut chart",
            "funnel": "Funnel chart",
            "card": "Card",
            "table": "Table",
            "slicer": "Slicer",
        }
        base_title = labels.get(visual_type)
        if base_title is None:
            self._set_status("Choose a supported visual type.")
            return
        page = self._active_page()
        if page is None:
            return
        visuals = page.setdefault("visuals", [])
        existing_titles = {
            str(item.get("title", "")) for item in visuals if isinstance(item, dict)
        }
        title = base_title
        suffix = 2
        while title in existing_titles:
            title = f"{base_title} {suffix}"
            suffix += 1

        if visual_type == "slicer":
            width, height = 260, 300
        elif visual_type == "card":
            width, height = 250, 150
        else:
            width, height = 330, 248
        position = None
        for y in range(14, 720 - height + 1, 20):
            for x in range(14, 1280 - width + 1, 20):
                overlaps = False
                for item in visuals:
                    if not isinstance(item, dict):
                        continue
                    other_x = float(item.get("x", 0))
                    other_y = float(item.get("y", 0))
                    other_width = float(item.get("width", 300))
                    other_height = float(item.get("height", 200))
                    if (
                        x < other_x + other_width
                        and x + width > other_x
                        and y < other_y + other_height
                        and y + height > other_y
                    ):
                        overlaps = True
                        break
                if not overlaps:
                    position = (x, y)
                    break
            if position is not None:
                break
        if position is None:
            position = (14, 14)

        self._creating_visual = False
        self.add_visual(visual_type, title, *position, width, height)

    @Slot(str, "QVariant")
    def set_visual_property(self, property_key: str, value: object) -> None:
        if not self._selected_visual:
            return
        page = self._active_page()
        if page is None:
            return
        visual = next((
            item for item in page.get("visuals", [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None:
            return
        if property_key == "title":
            normalized: object = str(value).strip()
            if not normalized:
                self._set_status("A visual needs a title.")
                return
            if any(
                item is not visual and isinstance(item, dict)
                and item.get("title") == normalized
                for item in page.get("visuals", [])
            ):
                self._set_status("Each visual on a page needs a unique title.")
                return
        elif property_key in {"x", "y", "width", "height"}:
            if isinstance(value, bool):
                self._set_status("Enter a finite number for the visual position or size.")
                return
            try:
                normalized = float(value)
            except (TypeError, ValueError):
                self._set_status("Enter a finite number for the visual position or size.")
                return
            if not math.isfinite(normalized):
                self._set_status("Enter a finite number for the visual position or size.")
                return
            if property_key == "x":
                width = min(1280.0, max(10.0, float(visual.get("width", 300))))
                normalized = min(max(0.0, normalized), 1280.0 - width)
            elif property_key == "y":
                height = min(720.0, max(10.0, float(visual.get("height", 200))))
                normalized = min(max(0.0, normalized), 720.0 - height)
            elif property_key == "width":
                x = min(1270.0, max(0.0, float(visual.get("x", 0))))
                normalized = min(max(10.0, normalized), 1280.0 - x)
            else:
                y = min(710.0, max(0.0, float(visual.get("y", 0))))
                normalized = min(max(10.0, normalized), 720.0 - y)
        elif property_key in {"color", "title_color", "data_label_color", "background_color", "border_color"}:
            normalized = str(value)
            if (
                len(normalized) != 7
                or normalized[0] != "#"
                or any(character not in "0123456789abcdefABCDEF" for character in normalized[1:])
            ):
                self._set_status("Enter a color in #RRGGBB format.")
                return
        elif property_key in {
            "show_data_labels", "show_legend", "show_title",
            "show_x_axis", "show_x_title", "show_y_axis", "show_y_title",
            "show_gridlines", "show_background", "show_border"
        }:
            if type(value) is not bool:
                self._set_status("Choose whether to show this visual element.")
                return
            normalized = value
        elif property_key == "title_font_size":
            if isinstance(value, bool):
                self._set_status("Enter a font size between 8 and 40.")
                return
            try:
                normalized = float(value)
            except (TypeError, ValueError):
                self._set_status("Enter a font size between 8 and 40.")
                return
            if not math.isfinite(normalized) or not (8 <= normalized <= 40):
                self._set_status("Enter a font size between 8 and 40.")
                return
        elif property_key == "title_align":
            normalized = str(value)
            if normalized not in {"left", "center", "right"}:
                self._set_status("Choose an alignment of left, center, or right.")
                return
        elif property_key == "legend_position":
            normalized = str(value)
            if normalized not in {"top", "bottom"}:
                self._set_status("Choose a legend position of top or bottom.")
                return
        elif property_key == "background_transparency":
            if isinstance(value, bool):
                self._set_status("Enter a transparency between 0 and 100.")
                return
            try:
                normalized = float(value)
            except (TypeError, ValueError):
                self._set_status("Enter a transparency between 0 and 100.")
                return
            if not math.isfinite(normalized) or not (0 <= normalized <= 100):
                self._set_status("Enter a transparency between 0 and 100.")
                return
        elif property_key == "border_radius":
            if isinstance(value, bool):
                self._set_status("Enter a border radius between 0 and 30.")
                return
            try:
                normalized = float(value)
            except (TypeError, ValueError):
                self._set_status("Enter a border radius between 0 and 30.")
                return
            if not math.isfinite(normalized) or not (0 <= normalized <= 30):
                self._set_status("Enter a border radius between 0 and 30.")
                return
        elif property_key == "text" and visual.get("type") in {"button", "text_box"}:
            normalized = str(value)
        elif property_key == "actionUrl" and visual.get("type") == "button":
            normalized = str(value)
        elif property_key == "image_path" and visual.get("type") == "image":
            image_path = str(value).strip()
            if image_path:
                path = Path(image_path).expanduser().resolve()
                if not path.is_file() or QImage(str(path)).isNull():
                    self._set_status("Choose a readable image file.")
                    return
                normalized = str(path)
            else:
                normalized = ""
        else:
            self._set_status("This visual property is unavailable.")
            return

        previous = visual.get(property_key)
        if previous == normalized:
            return
        if property_key == "title":
            old_title = str(visual.get("title", ""))
            self._selected_visual = str(normalized)
            for visual_filter in page.get("visual_filters", []):
                if visual_filter.get("visual_name") == old_title:
                    visual_filter["visual_name"] = str(normalized)
            self._cross_filters.pop(old_title, None)
        visual[property_key] = normalized
        self._report_filter_context_cache.clear()
        self._report_view_refusal_for_user_action()
        self._refresh_report()
        self._dirty = True
        self.stateChanged.emit()

    @Slot()
    def choose_shape_map_file(self) -> None:
        """Attach one bounded local GeoJSON/TopoJSON boundary source."""
        page = self._active_page()
        visual = next((
            item for item in (page.get("visuals", []) if page else [])
            if isinstance(item, dict) and item.get("title") == self._selected_visual
        ), None)
        if visual is None or visual.get("type") not in {"filledMap", "shapeMap"}:
            return
        path_text, _ = QFileDialog.getOpenFileName(
            None,
            "Choose map boundary file",
            "",
            "Map boundaries (*.geojson *.json);;All files (*)",
        )
        if not path_text:
            return
        object_name = ""
        try:
            object_names = available_topology_objects(path_text)
            if len(object_names) > 1:
                object_name, accepted = QInputDialog.getItem(
                    None,
                    "Choose geometry object",
                    "TopoJSON geometry object:",
                    object_names,
                    0,
                    False,
                )
                if not accepted:
                    return
            features = load_boundary_features(path_text, object_name=object_name)
            key_properties = boundary_key_properties(features)
        except ShapeMapError as exc:
            QMessageBox.warning(None, "Could not load map boundary", str(exc))
            return
        if not key_properties:
            QMessageBox.warning(
                None,
                "Could not join map boundary",
                "Each map region needs a populated property that can match the Location field.",
            )
            return
        preferred = next((
            key for key in key_properties
            if key.casefold() in {"name", "name_1", "admin", "iso_a3", "code", "id"}
        ), key_properties[0])
        key_property, accepted = QInputDialog.getItem(
            None,
            "Choose location key",
            "Match the report's Location values to this boundary property:",
            key_properties,
            key_properties.index(preferred),
            False,
        )
        if not accepted:
            return
        visual["shape_map_file"] = str(Path(path_text).expanduser().resolve())
        visual["shape_map_object"] = object_name
        visual["shape_map_key"] = str(key_property)
        self._report_filter_context_cache.clear()
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Loaded {len(features):,} map boundary region(s)")

    @Slot(str, int, int)
    def resize_visual(self, visual_id: str, width: int, height: int) -> None:
        page = self._active_page()
        if page is None:
            return
        for visual in page.get("visuals", []):
            if isinstance(visual, dict) and visual.get("id") == visual_id:
                x = min(1270.0, max(0.0, float(visual.get("x", 0))))
                y = min(710.0, max(0.0, float(visual.get("y", 0))))
                visual["x"] = x
                visual["y"] = y
                visual["width"] = min(1280 - int(x), max(10, width))
                visual["height"] = min(720 - int(y), max(10, height))
                self._dirty = True
                self.stateChanged.emit()
                return

    @Slot(str)
    def remove_visual(self, visual_id: str) -> None:
        page = self._project["report"]["pages"][self.activePageIndex]
        visuals = page.get("visuals", [])
        index_to_remove = -1
        for i, visual in enumerate(visuals):
            if isinstance(visual, dict) and visual.get("id") == visual_id:
                index_to_remove = i
                break
        if index_to_remove != -1:
            removed_visual = visuals[index_to_remove]
            name = removed_visual.get("title", "")
            removed_id = self._visual_persistence_id(removed_visual)
            del visuals[index_to_remove]
            page["visual_interactions"] = [
                interaction
                for interaction in page.get("visual_interactions", [])
                if interaction.get("source_visual_id") != removed_id
                and interaction.get("target_visual_id") != removed_id
            ]
            if not any(
                isinstance(visual, dict) and visual.get("title") == name
                for visual in visuals
            ):
                self._cross_filters.pop(str(name), None)
            self._selected_visual_ids = [
                selected_id for selected_id in self._selected_visual_ids
                if selected_id != removed_id
            ]
            if self._selected_visual == name:
                selected = next((
                    visual for visual in visuals
                    if isinstance(visual, dict)
                    and str(visual.get("id", "")) in self._selected_visual_ids
                ), None)
                self._selected_visual = str(selected.get("title", "")) if selected else ""
            remaining_group = removed_visual.get("group_id")
            if remaining_group:
                members = [
                    visual for visual in visuals
                    if isinstance(visual, dict)
                    and visual.get("group_id") == remaining_group
                ]
                if len(members) == 1:
                    members[0].pop("group_id", None)
            if not self._selected_visual_ids:
                self._selected_visual = ""
                self._creating_visual = False
            self._dirty = True
            self._refresh_report()
            self.stateChanged.emit()
            self._set_status("Removed visual")

    @Slot(str, str, int, int, int, int)
    def add_visual(self, v_type: str, title: str, x: int, y: int, width: int, height: int) -> str:
        from uuid import uuid4
        page = self._project["report"]["pages"][self.activePageIndex]
        visuals = page.setdefault("visuals", [])
        width = min(1280, max(10, int(width)))
        height = min(720, max(10, int(height)))
        x = min(1280 - width, max(0, int(x)))
        y = min(720 - height, max(0, int(y)))
        new_id = str(uuid4())
        visuals.append({
            "id": new_id,
            "type": v_type,
            "title": title,
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "show_data_labels": False,
            "show_legend": False,
        })
        self._dirty = True
        self._selected_visual = title
        self._selected_visual_ids = [new_id]
        self._creating_visual = False
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Added visual {title}")
        return new_id

    @Slot()
    def insert_image(self) -> None:
        path_text, _ = QFileDialog.getOpenFileName(
            None,
            "Insert image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;All files (*)",
        )
        if not path_text:
            return
        image_path = Path(path_text).expanduser().resolve()
        if not image_path.is_file() or QImage(str(image_path)).isNull():
            self._set_status("Choose a readable image file.")
            return

        base_title = image_path.stem or "Image"
        title = base_title
        existing_titles = {
            str(item.get("title", ""))
            for item in self._active_page().get("visuals", [])
            if isinstance(item, dict)
        }
        suffix = 2
        while title in existing_titles:
            title = f"{base_title} {suffix}"
            suffix += 1
        visual_id = self.add_visual("image", title, 100, 100, 250, 150)
        visual = next(
            item for item in self._active_page().get("visuals", [])
            if isinstance(item, dict) and item.get("id") == visual_id
        )
        visual["image_path"] = str(image_path)
        self.stateChanged.emit()

    def duplicate_page(self, page_id: str) -> None:
        pages = self._project["report"]["pages"]
        source_page = next((p for p in pages if p["id"] == page_id), None)
        if not source_page:
            return
            
        import copy
        new_page = copy.deepcopy(source_page)
        new_page["id"] = str(uuid4())
        new_page["name"] = source_page["name"] + " (Copy)"
        
        # Insert adjacent to the source page
        original_idx = pages.index(source_page)
        pages.insert(original_idx + 1, new_page)
        
        self._active_page_id = new_page["id"]
        self._project["report"]["active_page_id"] = new_page["id"]
        self._cross_filters.clear()
        self._selected_visual = ""
        self._selected_visual_ids.clear()
        self._creating_visual = False
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Duplicated {source_page['name']}")

    @Slot(str, bool)
    def hide_page(self, page_id: str, hidden: bool) -> None:
        pages = self._project["report"]["pages"]
        for page in pages:
            if page["id"] == page_id:
                page["hidden"] = hidden
                self._dirty = True
                self.stateChanged.emit()
                status_str = "Hid" if hidden else "Unhid"
                self._set_status(f"{status_str} {page['name']}")
                return

    @Slot(str, int)
    def reorder_page(self, page_id: str, new_index: int) -> None:
        pages = self._project["report"]["pages"]
        current_index = -1
        for i, page in enumerate(pages):
            if page["id"] == page_id:
                current_index = i
                break
                
        if current_index != -1 and 0 <= new_index < len(pages) and current_index != new_index:
            page = pages.pop(current_index)
            pages.insert(new_index, page)
            self._dirty = True
            self.stateChanged.emit()
            self._set_status(f"Reordered {page['name']}")


    def add_chart(self, visual_name: str) -> None:
        if visual_name not in CHART_VISUALS:
            return
        page = self._project["report"]["pages"][self.activePageIndex]
        visuals = page.setdefault("visuals", [])
        added = not any(
            isinstance(v, dict) and v.get("title") == visual_name for v in visuals
        )
        if added:
            from uuid import uuid4
            is_monthly = "Monthly" in visual_name
            visuals.append({
                "id": str(uuid4()),
                "type": "column" if is_monthly else "bar",
                "title": visual_name,
                "x": 14 if is_monthly else 358,
                "y": 108,
                "width": 330,
                "height": 248
            })
            self._dirty = True
            self._refresh_report()
        selected = next((
            visual for visual in visuals
            if isinstance(visual, dict) and visual.get("title") == visual_name
        ), None)
        self._selected_visual = visual_name
        self._selected_visual_ids = [str(selected.get("id", ""))] if selected else []
        self._creating_visual = False
        self.stateChanged.emit()
        self._set_status(f"Added {visual_name}")

    def clear_filters(self) -> None:
        page = self._active_page()
        report_filters = self._project.get("report", {}).get("filters", [])
        page_filters = page.get("filters", []) if page else []
        visual_filters = page.get("visual_filters", []) if page else []
        if (
            self._current_region is None
            and not report_filters
            and not page_filters
            and not visual_filters
            and not self._cross_filters
        ):
            return
        self._current_region = None
        self._cross_filters.clear()
        self._project.setdefault("report", {})["filters"] = []
        if page is not None:
            page["filters"] = []
            page["visual_filters"] = []
        if report_filters or page_filters or visual_filters:
            self._dirty = True
        # Stays synchronous: a one-shot reset whose callers read the refreshed results at once.
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status("Report, current-page, and visual selections cleared")

    def show_about(self) -> None:
        QMessageBox.about(
            None,
            "About Analytics Studio",
            "Analytics Studio\nA native desktop analytics authoring workspace.",
        )

    def show_shortcuts(self) -> None:
        QMessageBox.information(
            None,
            "Keyboard shortcuts",
            "New Project: ⌘N / Ctrl+N\nOpen Project: ⌘O / Ctrl+O\n"
            "Save Project: ⌘S / Ctrl+S\nSave As: ⇧⌘S / Ctrl+Shift+S",
        )

    def show_project_format(self) -> None:
        QMessageBox.information(
            None,
            "Project format",
            f"Analytics Studio projects use the versioned .npa JSON format (currently v{FORMAT_VERSION}). "
            "Imported files stay linked as external sources; SQL Server passwords use a local Keychain reference, OData Feed sources store an anonymous HTTPS service root, and Web sources store their anonymous HTTPS URL; "
            "entered tables, append and merge query definitions, "
            "transform steps, and local measure formulas are saved in the project. A .bak recovery copy is kept on later saves.",
        )

    def quit_application(self) -> None:
        if self._confirm_replace_project():
            QApplication.quit()

    def save_current_project(self) -> bool:
        if self._project_path is None:
            return self.save_project_as()
        return self._save_to(self._project_path)

    def save_project_as(self) -> bool:
        suggested = f"{self.projectName}.npa"
        path, _ = QFileDialog.getSaveFileName(
            None, "Save Analytics Studio project", suggested, "Analytics Studio project (*.npa)"
        )
        if not path:
            return False
        if not path.lower().endswith(".npa"):
            path += ".npa"
        return self._save_to(Path(path))

    def export_data_dialog(self) -> bool:
        if not self.sourceLoaded or not self._headers:
            self._set_status("Load a table before exporting data.")
            return False
        path, _ = QFileDialog.getSaveFileName(
            None,
            "Export active table as CSV",
            f"{self.sourceName or 'table'}.csv",
            "CSV files (*.csv)",
        )
        if not path:
            return False
        target = Path(path)
        if target.suffix.casefold() != ".csv":
            target = target.with_suffix(".csv")
        return self.export_data_path(target)

    @Slot("QVariantList", str, result=bool)
    def exportReportPdfImages(self, page_images: list[object], path: str) -> bool:  # noqa: N802
        """Write rendered, chrome-free report pages to an A4 landscape PDF."""
        images: list[QImage] = []
        for source in page_images:
            if isinstance(source, QImage):
                image = source
            elif isinstance(source, str):
                image = QImage(source)
            else:
                continue
            if not image.isNull():
                images.append(image)
        if not images:
            self._set_status("Capture at least one report page before exporting a PDF.")
            return False
        target = Path(path).expanduser().resolve()
        if target.suffix.casefold() != ".pdf":
            target = target.with_suffix(".pdf")
        if self._project_path is not None and target == self._project_path.resolve():
            self._set_status("Choose a separate PDF path so the report project is preserved.")
            return False

        temp_path: Path | None = None
        painter: QPainter | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{target.stem}.", suffix=".pdf", dir=target.parent
            )
            os.close(fd)
            temp_path = Path(temp_name)
            writer = QPdfWriter(str(temp_path))
            writer.setCreator("Analytics Studio")
            writer.setTitle(f"{self.projectName} report")
            writer.setResolution(300)
            writer.setPageLayout(QPageLayout(
                QPageSize(QPageSize.PageSizeId.A4),
                QPageLayout.Orientation.Landscape,
                QMarginsF(12, 12, 12, 12),
                QPageLayout.Unit.Millimeter,
            ))
            painter = QPainter(writer)
            if not painter.isActive():
                raise OSError("Qt could not start the PDF writer.")
            page_rect = writer.pageLayout().paintRectPixels(writer.resolution())
            for index, image in enumerate(images):
                if index and not writer.newPage():
                    raise OSError("Qt could not add a page to the PDF.")
                scaled = image.scaled(
                    page_rect.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = page_rect.x() + (page_rect.width() - scaled.width()) / 2
                y = page_rect.y() + (page_rect.height() - scaled.height()) / 2
                painter.drawImage(x, y, scaled)
            painter.end()
            painter = None
            if not temp_path.is_file() or temp_path.stat().st_size == 0:
                raise OSError("Qt produced an empty PDF file.")
            os.replace(temp_path, target)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            if painter is not None and painter.isActive():
                painter.end()
            self._set_status(f"Could not export report PDF: {exc}")
            return False
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        self._set_status(f"Exported {len(images)} report pages to {target.name}")
        return True

    def export_data_path(self, path: Path) -> bool:
        """Export the current transformed table as UTF-8 CSV, without changing it."""
        if not self.sourceLoaded or not self._headers:
            self._set_status("Load a table before exporting data.")
            return False

        # Large exports block the UI thread (about 1 s per million rows); move to a StoreJob with progress in a later task.
        if self._active_store_candidate is not None:
            candidate = self._active_store_candidate
            session = getattr(candidate, "session", None)
            if session is None:
                session = self._project_store
            if session is None:
                self._set_status("Could not export data: Store session not available.")
                return False
            if getattr(session, "busy", False):
                self._set_status("The large-data store is busy. Try again in a moment.")
                return False

            path = Path(path).expanduser().resolve()
            temp_path: Path | None = None
            try:
                from analytics_studio.store.duck_store import _quote_identifier
                from analytics_studio.store.base import StoreBusyError
                table_name = candidate.store_table
                q_tbl = _quote_identifier(table_name)
                cols_sql = ", ".join(_quote_identifier(h) for h in self._headers)
                select_sql = f"SELECT {cols_sql} FROM {q_tbl} ORDER BY \"__rn\" ASC"

                type_map = self._active_column_type_map()
                headers = list(self._headers)
                source_arrow_types = getattr(candidate, "source_arrow_types", None) or []
                col_arrow_types = [
                    source_arrow_types[i] if 0 <= i < len(source_arrow_types) else None
                    for i in range(len(headers))
                ]
                col_app_types = [type_map.get(h, "text") for h in headers]

                def _stream_to_csv(store: Any) -> int:
                    nonlocal temp_path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp_name = tempfile.mkstemp(
                        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
                    )
                    temp_path = Path(temp_name)
                    exported_count = 0
                    chunk_size = 50_000

                    with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
                        writer = csv.writer(stream, lineterminator="\n")
                        writer.writerow(headers)
                        for chunk in store.iter_rows(select_sql, chunk_size=chunk_size):
                            for row_tuple in chunk:
                                writer.writerow([
                                    _format_store_cell(
                                        val, col_app_types[i], target="export", source_arrow_type=col_arrow_types[i]
                                    )
                                    for i, val in enumerate(row_tuple)
                                ])
                            exported_count += len(chunk)
                        stream.flush()
                        os.fsync(stream.fileno())
                    return exported_count

                exported_rows = session.call(_stream_to_csv)
                os.replace(temp_path, path)
                temp_path = None
            except StoreBusyError:
                self._set_status("The large-data store is busy. Try again in a moment.")
                return False
            except Exception as exc:
                logger.exception("Could not export data to %s", path)
                self._set_status(f"Could not export data: {exc}")
                return False
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)

            self._set_status(f"Exported {exported_rows:,} rows to {path.name}")
            return True

        path = Path(path).expanduser().resolve()
        temp_path: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
            )
            temp_path = Path(temp_name)
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(self._headers)
                for row in self._rows:
                    writer.writerow([
                        "" if row.get(header) is None else str(row.get(header, ""))
                        for header in self._headers
                    ])
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
        except (OSError, csv.Error) as exc:
            self._set_status(f"Could not export data: {exc}")
            return False
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        self._set_status(f"Exported {self._active_row_count():,} rows to {path.name}")
        return True

    def _save_to(self, path: Path) -> bool:
        try:
            return self._save_to_inner(path)
        finally:
            self._refresh_store_after_job()  # the save forgot the large-table requests (a read lease blocks copy and rebind)

    def _save_to_inner(self, path: Path) -> bool:
        import shutil
        from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog
        from analytics_studio.store.base import StoreError
        from analytics_studio.store.session import ProjectStore

        path = Path(path).expanduser().resolve()
        from analytics_studio.store.candidate import StoreCandidate
        loaded_store_candidates = [
            c for c in self._loaded_candidates.values()
            if isinstance(c, StoreCandidate) and getattr(c, "session", None) is self._project_store
        ]
        has_store = len(loaded_store_candidates) > 0
        old_store = self._project_store if has_store else None

        target_data_file = ProjectStore.data_file_for(str(path))
        copy_made = False
        target_existed = False

        if old_store is not None:
            self._cancel_store_requests_for_job()  # copy_to and rebind are refused while a read lease is open
            if old_store.busy:
                self._set_status("The large-data store is busy. Try again in a moment.")
                self._refresh_store_after_job()
                return False

            old_store_file = os.path.realpath(old_store.path)
            target_data_file_real = os.path.realpath(target_data_file)
            needs_copy = old_store_file != target_data_file_real

            # (a) Checkpoint
            try:
                old_store.checkpoint()
            except StoreError as exc:
                self._set_status(f"Could not checkpoint large-data store: {exc}")
                return False

            if needs_copy:
                # Recorded before anything is copied: a failed copy removes only what this save created.
                target_existed = os.path.exists(target_data_file)
                # Overwrite prompt if target already exists and is not this store's file
                if target_existed:
                    ans = QMessageBox.question(
                        None,
                        "Replace existing data file",
                        "A data file with this name already exists next to the project and will be replaced. Continue?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if ans != QMessageBox.StandardButton.Yes:
                        return False

                # Free-space check
                try:
                    data_file_size = os.path.getsize(old_store.path)
                    check_dir = os.path.abspath(os.path.dirname(target_data_file))
                    while check_dir and not os.path.exists(check_dir):
                        parent = os.path.dirname(check_dir)
                        if parent == check_dir:
                            break
                        check_dir = parent
                    if os.path.exists(check_dir):
                        free_space = shutil.disk_usage(check_dir).free
                        required_space = int(data_file_size * 1.05)
                        if free_space < required_space:
                            self._set_status("Not enough free space to save the large-data table next to the project.")
                            return False
                except OSError as exc:
                    logger.warning("Could not check disk usage: %s", exc)
                except Exception as exc:
                    QMessageBox.critical(None, "Could not save project", str(exc))
                    return False

                # Modal progress dialog with Cancel
                dialog = QProgressDialog(f"Saving {os.path.basename(target_data_file)}...", "Cancel", 0, 100)
                dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
                dialog.setMinimumDuration(0)
                dialog.setAutoClose(False)
                dialog.setAutoReset(False)
                dialog.setValue(0)
                dialog.show()

                cancel_event = threading.Event()
                dialog.canceled.connect(cancel_event.set)

                def on_progress(copied: int, total: int) -> None:
                    if total > 0:
                        pct = min(100, max(0, int(copied * 100 / total)))
                        dialog.setValue(pct)
                    app = QApplication.instance()
                    if app is not None:
                        app.processEvents()

                try:
                    old_store.copy_to(
                        target_data_file,
                        overwrite=True,
                        progress=on_progress,
                        cancel_event=cancel_event,
                    )
                    copy_made = True
                except Exception as exc:
                    was_canceled = cancel_event.is_set()
                    try:
                        dialog.canceled.disconnect(cancel_event.set)
                    except Exception:
                        pass
                    dialog.close()
                    # copy_to writes a temp file and replaces atomically (and cleans the temp on
                    # failure), so a target that existed before this save was never touched.
                    if not target_existed:
                        try:
                            old_store.discard_copy(target_data_file)
                        except Exception:
                            pass
                    if was_canceled:
                        self._set_status("Save canceled.")
                        return False
                    if isinstance(exc, (OSError, StoreError)):
                        failure_text = f"Could not save the large-data table: {exc}"
                        self._set_status(failure_text)
                        QMessageBox.critical(
                            None,
                            "Could not save the large-data table",
                            failure_text,
                        )
                    else:
                        self._set_status(f"Could not save project: {exc}")
                        QMessageBox.critical(None, "Could not save project", str(exc))
                    return False
                finally:
                    dialog.close()

        candidate = self._document_for_save(path)
        try:
            saved = save_project(
                path,
                candidate,
                recovered_from_backup=(
                    self._recovered_from_backup and path == self._project_path
                ),
            )
        except (OSError, ProjectFileError) as exc:
            if copy_made and old_store is not None:
                try:
                    old_store.discard_copy(target_data_file)
                except Exception:
                    pass
            QMessageBox.critical(None, "Could not save project", str(exc))
            return False

        if old_store is not None:
            old_store_file = os.path.realpath(old_store.path)
            target_data_file_real = os.path.realpath(target_data_file)
            if old_store_file != target_data_file_real:
                was_unsaved = old_store.unsaved
                try:
                    old_store.rebind(target_data_file, delete_old=was_unsaved)
                except StoreError as exc:
                    QMessageBox.critical(None, "Could not save project", str(exc))
                    return False
                self._bump_store_identity()  # the DuckStore inside the session was replaced
                if self._store_table_model is not None and hasattr(self._store_table_model, "set_store"):
                    self._store_table_model.set_store(old_store.store)

        self._project = saved
        self._project_path = path
        self._recovered_from_backup = False
        self._dirty = False
        self._release_store_undo_after_save()  # the save reclaims the tables before the last step
        self._active_page_id = saved["report"]["active_page_id"]
        self.stateChanged.emit()
        self._set_status(f"Saved {path.name}")

        if old_store is not None:
            active_store = self._project_store or old_store
            if not active_store.closed and not active_store.busy:
                from analytics_studio.store.derived_state import keep_tables as _keep_store_tables

                # The tables the saved project names, plus the imported (raw) table of a derived source.
                keep_tables = _keep_store_tables(saved)
                try:
                    active_store.drop_unreferenced(keep=keep_tables)
                except Exception as exc:
                    logger.warning("Could not drop unreferenced store tables after save: %s", exc)

        return True

    def _document_for_save(self, path: Path) -> dict[str, Any]:
        from analytics_studio.store.session import ProjectStore

        document = deepcopy(self._project)
        document["active_source_id"] = self._active_source_id
        document["name"] = path.stem if path != self._project_path else self.projectName
        document["active_view"] = self._current_view
        document["report"]["active_page_id"] = self._active_page_id
        document["report"]["chart_types"] = {
            "monthly": self.monthlyChartType,
            "region": self.regionChartType,
        }
        for page in document["report"].get("pages", []):
            for visual in page.get("visuals", []):
                image_path = visual.get("image_path") if isinstance(visual, dict) else None
                if isinstance(image_path, str) and image_path:
                    visual["image_path"] = self._source_path_for_save(image_path, path)

        active_id = self._active_source_id
        active_path = self._active_source_path
        active_is_store = False
        if active_id is not None:
            active_src = next((s for s in document.get("data_sources", []) if s.get("id") == active_id), None)
            if active_src and active_src.get("store"):
                active_is_store = True

        if active_is_store:
            # For store sources, keep the record as imported (do not regenerate from _active_source_path)
            for source in document.get("data_sources", []):
                if source.get("kind") not in PATHLESS_SOURCE_KINDS and "path" in source:
                    source["path"] = self._source_path_for_save(source["path"], path)
        elif active_id is not None and self._active_source_kind == "inline":
            for source in document.get("data_sources", []):
                if source.get("id") != active_id and source.get("kind") not in PATHLESS_SOURCE_KINDS:
                    source["path"] = self._source_path_for_save(source["path"], path)
            existing_table = next(
                (table for table in document["model"].get("tables", [])
                 if table.get("id") == active_id or table.get("source_id") == active_id),
                None,
            )
            table_record = {
                "id": active_id,
                "name": str(existing_table.get("name")) if existing_table else (self.sourceName or "Entered data"),
                "source_id": active_id,
            }
            tables = document["model"].setdefault("tables", [])
            for index, table in enumerate(tables):
                if table.get("id") == active_id or table.get("source_id") == active_id:
                    tables[index] = {**table, **table_record}
                    break
            else:
                tables.append(table_record)
        elif active_id is not None and active_path is not None:
            source_record = {
                "id": active_id,
                "name": active_path.name,
                "kind": self._active_source_kind or self._source_kind_for_path(active_path),
                "path": source_path_for_save(active_path, path),
                "parser_options": dict(self._active_parser_options),
            }
            source_replaced = False
            for index, source in enumerate(document.get("data_sources", [])):
                if source.get("id") == active_id:
                    document["data_sources"][index] = {**source, **source_record}
                    source_replaced = True
                elif source.get("kind") not in PATHLESS_SOURCE_KINDS:
                    source["path"] = self._source_path_for_save(source["path"], path)
            if not source_replaced:
                document.setdefault("data_sources", []).append(source_record)

            if self.sourceLoaded:
                existing_table = next(
                    (table for table in document["model"].get("tables", [])
                     if table.get("id") == active_id or table.get("source_id") == active_id),
                    None,
                )
                table_record = {
                    "id": active_id,
                    "name": str(existing_table.get("name")) if existing_table else active_path.stem,
                    "source_id": active_id,
                }
                tables = document["model"].setdefault("tables", [])
                for index, table in enumerate(tables):
                    if table.get("id") == active_id or table.get("source_id") == active_id:
                        tables[index] = {**table, **table_record}
                        break
                else:
                    tables.append(table_record)
        else:
            # Paths were resolved on open so Save As can preserve links from the new location.
            for source in document.get("data_sources", []):
                if source.get("kind") not in PATHLESS_SOURCE_KINDS:
                    source["path"] = self._source_path_for_save(source["path"], path)

        for source in document.get("data_sources", []):  # the files a query script reads (CSV1)
            for entry in source.get("files", []):
                try:
                    entry["path"] = self._source_path_for_save(entry["path"], path)
                except (RuntimeError, ValueError, OSError):
                    pass  # saved as stored, so the record and its file survive the save

        # Update data_file only for loaded StoreCandidates whose session is _project_store
        # A store source that failed to load keeps its store record UNCHANGED.
        bare_data_file = os.path.basename(ProjectStore.data_file_for(str(path)))
        from analytics_studio.store.candidate import StoreCandidate
        loaded_store_source_ids = {
            source_id
            for source_id, c in self._loaded_candidates.items()
            if isinstance(c, StoreCandidate) and getattr(c, "session", None) is self._project_store
        }
        for source in document.get("data_sources", []):
            if isinstance(source.get("store"), dict) and source.get("id") in loaded_store_source_ids:
                source["store"]["data_file"] = bare_data_file

        return document

    def _source_path_for_save(self, stored_path: str, destination: Path) -> str:
        source_path = Path(stored_path).expanduser()
        if not source_path.is_absolute() and self._project_path is not None:
            source_path = resolve_source_path(stored_path, self._project_path)
        if source_path.is_absolute():
            return source_path_for_save(source_path, destination)
        return stored_path

    def _confirm_replace_project(self) -> bool:
        if not self._formula_bar.confirmDiscardDraft():
            return False
        if not self._dirty:
            return True
        answer = QMessageBox.question(
            None,
            "Unsaved project changes",
            "Save changes to this project before continuing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_current_project()
        return answer == QMessageBox.StandardButton.Discard

    def _replace_with_new_project(self) -> None:
        self._close_project_store()
        self._formula_bar.reset()
        self._project = new_project()
        self._project_path = None
        self._recovered_from_backup = False
        self._dirty = False
        self._current_view = "Report"
        self._active_page_id = self._project["report"]["active_page_id"]
        self._cross_filters.clear()
        self._active_source_id = None
        self._active_source_path = None
        self._active_source_kind = None
        self._active_parser_options = {}
        self._loaded_candidates = {}
        self._reset_silent_refusal_notice()
        self._query_candidates = {}
        self._raw_candidates = {}
        self._source_load_errors = {}
        self._selected_visual = ""
        self._selected_visual_ids.clear()
        self._creating_visual = False
        self._clipboard_visual_config = None
        self._clipboard_format_config = None
        self._format_painter_active = False
        self.setFieldQuery("")
        self._current_region = None
        self._clear_source(clear_selection=True)
        self._refresh_model_view()
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status("New project")

    @staticmethod
    def _source_kind_for_path(path: Path) -> str:
        return kind_for_path(path)

    def _install_source(
        self,
        path: Path | None,
        source_id: str,
        parsed: ImportCandidate,
    ) -> None:
        from analytics_studio.store.candidate import StoreCandidate
        if isinstance(parsed, StoreCandidate):
            # The old source stays fully in place until the store table is attached successfully.
            from analytics_studio.store.base import StoreError
            from analytics_studio.store.table_model import StoreTableModel
            old_model = self._store_table_model
            reuse = old_model is not None and old_model._store is parsed.session.store
            model = old_model if reuse else StoreTableModel(parsed.session.store, parent=self)
            try:
                success = model.replace_store(
                    table_name=parsed.store_table,
                    headers=list(parsed.headers),
                    column_types=self._active_column_type_map(source_id),
                    row_count=parsed.row_count,
                    table_key=source_id,
                )
            except StoreError:
                success = False
            if not success:
                if not reuse:
                    model.deleteLater()
                self._set_status(f"Could not load table from store: {parsed.store_table}")
                return
            if not reuse:
                if old_model is not None:
                    old_model.clear()
                    old_model.deleteLater()
                self._store_table_model = model

        self._loaded_candidates[source_id] = parsed
        self._reset_silent_refusal_notice()
        self._source_path = path
        self._source_id = source_id
        self._active_source_id = source_id
        self._active_source_path = path
        self._active_source_kind = parsed.kind
        self._active_parser_options = dict(parsed.options)
        self._headers = list(parsed.headers)

        if isinstance(parsed, StoreCandidate):
            self._active_store_candidate = parsed
            self._rows = []
        else:
            self._active_store_candidate = None
            if self._store_table_model is not None:
                self._store_table_model.clear()
            self._rows = list(parsed.rows)
            self._table_model.replace_data(
                self._headers,
                self._rows,
                table_key=self._active_source_id,
                column_types=self._active_column_type_map(),
            )

        if self._current_region not in self.regions:
            self._current_region = None
        self.stateChanged.emit()

    def _clear_source(self, *, clear_selection: bool = True) -> None:
        self._reset_silent_refusal_notice()
        self._active_store_candidate = None
        self._source_path = None
        self._source_id = None
        self._headers = []
        self._rows = []
        self._current_region = None
        self._source_warning = ""
        self._table_model.clear()
        if self._store_table_model is not None:
            self._store_table_model.clear()
        if clear_selection:
            self._active_source_id = None
            self._active_source_path = None
            self._active_source_kind = None
            self._active_parser_options = {}
        self.stateChanged.emit()

    def _page_relative_filter_kinds(self) -> tuple[bool, bool]:


        page = self._active_page()
        report_filters = [
            report_filter
            for report_filter in self._project.get("report", {}).get("filters", [])
        ]
        if page is not None:
            report_filters.extend(
                report_filter
                for key in ("filters", "visual_filters")
                for report_filter in page.get(key, [])
            )
        return (
            any(_report_filter_has_relative_date(item) for item in report_filters),
            any(_report_filter_has_relative_time(item) for item in report_filters),
        )

    def _schedule_relative_filter_refresh(self, now: datetime) -> None:
        has_relative_date, has_relative_time = self._page_relative_filter_kinds()
        if not has_relative_date and not has_relative_time:
            self._relative_filter_timer.stop()
            return
        next_boundaries = []
        if has_relative_date:
            next_boundaries.append(datetime.combine(
                now.date() + timedelta(days=1), time.min, tzinfo=timezone.utc
            ))
        if has_relative_time:
            next_boundaries.append(
                now.replace(second=0, microsecond=0) + timedelta(minutes=1)
            )
        next_boundary = min(next_boundaries)
        milliseconds = int((next_boundary - now).total_seconds() * 1000) + 1
        self._relative_filter_timer.start(max(1, milliseconds))

    def _on_relative_filter_boundary(self) -> None:
        self._refresh_report()
        self.stateChanged.emit()

    def _apply_visual_top_n_rows(
        self,
        visual_name: str,
        source_rows: list[dict[str, Any]],
        active_table_id: str,
    ) -> list[dict[str, Any]]:
        if visual_name != "Region revenue":
            return source_rows


        page = self._active_page()
        if page is None:
            return source_rows
        table = next(
            (item for item in self._table_catalog if item.get("id") == active_table_id),
            None,
        )
        candidate = self._loaded_candidates.get(str(table.get("sourceId", ""))) if table else None
        if candidate is None:
            return source_rows
        region_column = _report_field(candidate.headers, "region")
        if region_column is None:
            return source_rows

        for report_filter in page.get("visual_filters", []):
            if report_filter.get("visual_name") != visual_name:
                continue
            clause = next((
                item for item in report_filter.get("clauses", [])
                if item.get("operator") == _REPORT_FILTER_TOP_N
            ), None)
            if clause is None:
                continue
            order_by = clause.get("order_by", {})
            target_column = str(report_filter.get("column", ""))
            order_table_id = str(order_by.get("table_id", ""))
            order_column = str(order_by.get("column", ""))
            if (
                str(report_filter.get("table_id", "")) != active_table_id
                or target_column != region_column
                or order_table_id != active_table_id
                or order_column not in candidate.headers
                or order_column == target_column
            ):
                continue

            totals: defaultdict[str, Decimal] = defaultdict(Decimal)
            for row in source_rows:
                label = str(row.get(target_column, "") or "Unknown").strip() or "Unknown"
                amount = _report_number(row.get(order_column, ""))
                if amount is not None:
                    totals[label] += amount
            if clause.get("direction") == "bottom":
                ranked = sorted(totals.items(), key=lambda item: (item[1], item[0].casefold(), item[0]))
            else:
                ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))
            selected = {label for label, _ in ranked[:int(clause.get("count", 0))]}
            return [
                row for row in source_rows
                if (str(row.get(target_column, "") or "Unknown").strip() or "Unknown") in selected
            ]
        return source_rows

    def _cancel_and_wait_worker(self) -> None:
        """Cancel any running report or preview worker task and wait for it to finish."""
        self._report_request_id += 1
        if self._report_cancel_event is not None:
            self._report_cancel_event.set()
        if hasattr(self, "_report_pool") and self._report_pool is not None:
            if not self._report_pool.waitForDone(2000):
                self._set_status("Waiting for background report evaluation to cancel...")
                if self._report_cancel_event is not None:
                    self._report_cancel_event.set()
                self._report_pool.waitForDone(5000)
        self._set_report_busy(False)
        self._cancel_and_wait_preview()

    def _cancel_and_wait_preview(self) -> None:
        """Cancel any running preview worker task and wait for it to finish.

        A result already queued for the window thread is dropped. The preview is
        started again after the calling engine operation returns.
        """
        job = self._preview_job
        self._preview_request_id += 1
        if self._preview_cancel_event is not None:
            self._preview_cancel_event.set()
        if hasattr(self, "_preview_pool") and self._preview_pool is not None:
            if not self._preview_pool.waitForDone(2000):
                if self._preview_cancel_event is not None:
                    self._preview_cancel_event.set()
                self._preview_pool.waitForDone(5000)
        self._set_preview_busy_for(None)
        if job is not None:
            self._preview_job = job
            QTimer.singleShot(0, lambda: self._restart_interrupted_preview(job))

    @Slot()
    def cancelPreview(self) -> None:  # noqa: N802
        """Cancel any running preview worker task cooperatively (user cancel)."""
        self._preview_request_id += 1
        self._preview_job = None
        self._store_preview_params = None
        if self._store_requests is not None:
            self._store_requests.cancel(self._route_requests().PREVIEW_SLOT, deliver=False)
        if self._preview_cancel_event is not None:
            self._preview_cancel_event.set()
        self._set_preview_busy_for(None)

    def _set_report_busy(self, busy: bool) -> None:
        if self._report_busy != busy:
            self._report_busy = busy
            self.reportBusyChanged.emit(busy)

    @Slot()
    def cancelReportEvaluation(self) -> None:  # noqa: N802
        """Cooperatively cancel active report worker evaluation, leaving prior values shown."""
        if self._report_cancel_event is not None:
            self._report_cancel_event.set()
        self._set_report_busy(False)

    def _refresh_report(self) -> None:
        self._cancel_and_wait_worker()
        self._report_filter_context_cache.clear()
        now = datetime.now(timezone.utc)
        self._relative_filter_anchor_date = now.date()
        self._relative_filter_anchor_time = now
        self._schedule_relative_filter_refresh(now)
        defaults = {name: "—" for name in ("Revenue", "Cost", "Margin", "Units", "Orders")}
        self._measure_values = {}
        self._measure_errors = {}
        self._visual_kpis = {}
        self._monthly_visual_series = {}
        self._region_visual_series = {}
        self._report_theme = self._project.get("report", {}).get("theme", "Default")
        self._themes = REPORT_THEMES
        self._region_column = _report_field(self._headers, "region") if self.sourceLoaded else None
        if not self.sourceLoaded:
            self._kpis = defaults
            self._monthly_series = []
            self._region_series = []
            self._filter_context_error = ""
            self._monthly_chart_message = "No date and numeric sales field found in this source."
            self._region_chart_message = "No region and numeric sales field found in this source."
            return

        if self._store_tables_loaded():
            self._kpis = defaults
            self._monthly_series = []
            self._region_series = []
            self._filter_context_error = ""
            self._monthly_chart_message = self._large_data_refusal("Report view")
            self._region_chart_message = self._large_data_refusal("Report view")
            if self._store_s1():
                self._reset_store_requests()  # earlier results and requests belong to the old state: never kept
                self._refresh_store_cards()  # the cards; the visuals ask the store when they are drawn
            else:
                self._notice_silent_refusal("Report view")
            return

        if self._current_region is not None and self._current_region not in self.regions:
            self._current_region = None
        filtered_rows_by_table, measure_table_context, filter_table_ids = (
            self._report_filter_context()
        )
        active_table_id = self._active_model_table_id()
        rows = filtered_rows_by_table.get(active_table_id, list(self._rows))
        revenue_column = _report_field(self._headers, "revenue")
        cost_column = _report_field(self._headers, "cost")
        margin_column = _report_field(self._headers, "margin")
        units_column = _report_field(self._headers, "units")
        date_column = _report_field(self._headers, "date")
        region_column = self._region_column

        def standard_kpis(source_rows: list[dict[str, Any]]) -> dict[str, str]:
            def total(column: str | None) -> Decimal | None:
                if column is None:
                    return None
                values = [_report_number(row.get(column, "")) for row in source_rows]
                numbers = [value for value in values if value is not None]
                return sum(numbers, Decimal(0)) if numbers else None

            revenue_total = total(revenue_column)
            cost_total = total(cost_column)
            margin_total = total(margin_column)
            if margin_total is None and revenue_total is not None and cost_total is not None:
                margin_total = revenue_total - cost_total
            units_total = total(units_column)
            return {
                "Revenue": _format_report_number(revenue_total) if revenue_total is not None else "—",
                "Cost": _format_report_number(cost_total) if cost_total is not None else "—",
                "Margin": _format_report_number(margin_total) if margin_total is not None else "—",
                "Units": _format_report_number(units_total) if units_total is not None else "—",
                "Orders": f"{len(source_rows):,}",
            }

        def chart_series(
            source_rows: list[dict[str, Any]],
        ) -> tuple[list[dict[str, str | float]], list[dict[str, str | float]]]:
            monthly: defaultdict[str, Decimal] = defaultdict(Decimal)
            regions: defaultdict[str, Decimal] = defaultdict(Decimal)
            if revenue_column:
                for row in source_rows:
                    amount = _report_number(row.get(revenue_column, ""))
                    if amount is None:
                        continue
                    month = _report_month(row.get(date_column, "")) if date_column else None
                    if month:
                        monthly[month] += amount
                    if region_column:
                        region = str(row.get(region_column, "") or "Unknown").strip() or "Unknown"
                        regions[region] += amount
            return (
                [{"label": key, "value": float(value)} for key, value in sorted(monthly.items())],
                [{"label": key, "value": float(value)} for key, value in sorted(regions.items())],
            )

        self._kpis = standard_kpis(rows)
        self._monthly_series, self._region_series = chart_series(rows)
        self._monthly_chart_message = (
            "No sales or revenue column found in this source."
            if revenue_column is None else
            "No date column found in this source."
            if date_column is None else
            "No usable dates and numeric sales values found in this source."
        )
        self._region_chart_message = (
            "No sales or revenue column found in this source."
            if revenue_column is None else
            "No region or geographic column found in this source."
            if region_column is None else
            "No numeric sales values found for the region chart."
        )

        measures = self._project.get("model", {}).get("measures", [])
        relationships = self._project.get("model", {}).get("relationships", [])

        # Bounded acquire of engine lock for synchronous evaluation
        lock_acquired = acquire_engine_lock(timeout=2.0)
        if not lock_acquired:
            self._set_status("Waiting for engine lock...")
            self._cancel_and_wait_worker()
            lock_acquired = acquire_engine_lock(timeout=5.0)
            if not lock_acquired:
                self._set_status("Could not acquire engine lock; aborting synchronous evaluation.")
                return

        try:
            def evaluate_one_measure(
                name: str,
                measure_rows: list[dict[str, Any]],
                table_context: list[dict[str, Any]],
                filter_ids: set[str],
            ) -> Decimal | None:
                return evaluate_measures(
                    measures,
                    measure_rows,
                    self._headers,
                    self._active_model_table_name(),
                    measure_names=[name],
                    table_context=table_context,
                    relationships=relationships,
                    filter_table_ids=filter_ids,
                    active_table_id=active_table_id or None,
                )[name]

            for measure in measures:
                name = str(measure["name"])
                try:
                    value = evaluate_one_measure(
                        name, rows, measure_table_context, filter_table_ids
                    )
                except MeasureError as exc:
                    self._measure_errors[name] = str(exc)
                else:
                    formatted = (
                        _format_report_number(value, self._measure_format(name)) if value is not None else "—"
                    )
                    self._measure_values[name] = formatted
                    self._kpis[name] = formatted

            filter_errors = [self._filter_context_error] if self._filter_context_error else []


            page = self._active_page()
            visuals_with_filters = {
                str(item.get("visual_name", ""))
                for item in (page.get("visual_filters", []) if page else [])
            }
            measure_names = {str(measure["name"]) for measure in measures}
            for visual_name in self.activePageVisuals:
                visual_rows = rows
                visual_context = measure_table_context
                visual_filter_ids = filter_table_ids
                if visual_name in visuals_with_filters or self._cross_filters:
                    (
                        visual_rows_by_table,
                        visual_context,
                        visual_filter_ids,
                    ) = self._report_filter_context(visual_name)
                    visual_rows = visual_rows_by_table.get(active_table_id, list(self._rows))
                    if self._filter_context_error:
                        filter_errors.append(self._filter_context_error)

                if visual_name == "Monthly revenue":
                    self._monthly_visual_series[visual_name] = chart_series(visual_rows)[0]
                elif visual_name == "Region revenue":
                    visual_rows = self._apply_visual_top_n_rows(
                        visual_name, visual_rows, active_table_id
                    )
                    self._region_visual_series[visual_name] = chart_series(visual_rows)[1]
                elif visual_name.endswith(" KPI"):
                    kpi_name = visual_name[:-4]
                    if kpi_name in measure_names:
                        try:
                            visual_value = evaluate_one_measure(
                                kpi_name, visual_rows, visual_context, visual_filter_ids
                            )
                        except MeasureError:
                            self._visual_kpis[visual_name] = "—"
                        else:
                            self._visual_kpis[visual_name] = (
                                _format_report_number(visual_value, self._measure_format(kpi_name))
                                if visual_value is not None else "—"
                            )
                    else:
                        self._visual_kpis[visual_name] = standard_kpis(visual_rows).get(kpi_name, "—")

            self._filter_context_error = "; ".join(dict.fromkeys(filter_errors))
        finally:
            release_engine_lock()

    def _refresh_report_async(self) -> None:
        """Asynchronously evaluate report measures and visual data off the window thread."""
        self._report_filter_context_cache.clear()
        now = datetime.now(timezone.utc)
        self._relative_filter_anchor_date = now.date()
        self._relative_filter_anchor_time = now
        self._schedule_relative_filter_refresh(now)
        defaults = {name: "—" for name in ("Revenue", "Cost", "Margin", "Units", "Orders")}
        self._report_theme = self._project.get("report", {}).get("theme", "Default")
        self._themes = REPORT_THEMES
        self._region_column = _report_field(self._headers, "region") if self.sourceLoaded else None
        if not self.sourceLoaded:
            self._cancel_and_wait_worker()
            self._kpis = defaults
            self._measure_values = {}
            self._measure_errors = {}
            self._visual_kpis = {}
            self._monthly_visual_series = {}
            self._region_visual_series = {}
            self._monthly_series = []
            self._region_series = []
            self._filter_context_error = ""
            self._monthly_chart_message = "No date and numeric sales field found in this source."
            self._region_chart_message = "No region and numeric sales field found in this source."
            self.stateChanged.emit()
            return

        if self._store_tables_loaded():
            self._cancel_and_wait_worker()
            self._kpis = defaults
            self._measure_values = {}
            self._measure_errors = {}
            self._visual_kpis = {}
            self._monthly_visual_series = {}
            self._region_visual_series = {}
            self._monthly_series = []
            self._region_series = []
            self._filter_context_error = ""
            self._monthly_chart_message = self._large_data_refusal("Report view")
            self._region_chart_message = self._large_data_refusal("Report view")
            if self._store_s1():
                self._reset_store_requests()
                self._refresh_store_cards()  # background requests (or, with _store_async off, the window thread)
            else:
                self._notice_silent_refusal("Report view")
            self.stateChanged.emit()
            return

        if self._current_region is not None and self._current_region not in self.regions:
            self._current_region = None
        filtered_rows_by_table, measure_table_context, filter_table_ids = (
            self._report_filter_context()
        )
        active_table_id = self._active_model_table_id()
        rows = filtered_rows_by_table.get(active_table_id, list(self._rows))
        revenue_column = _report_field(self._headers, "revenue")
        cost_column = _report_field(self._headers, "cost")
        margin_column = _report_field(self._headers, "margin")
        units_column = _report_field(self._headers, "units")
        date_column = _report_field(self._headers, "date")
        region_column = self._region_column

        def standard_kpis(source_rows: list[dict[str, Any]]) -> dict[str, str]:
            def total(column: str | None) -> Decimal | None:
                if column is None:
                    return None
                values = [_report_number(row.get(column, "")) for row in source_rows]
                numbers = [value for value in values if value is not None]
                return sum(numbers, Decimal(0)) if numbers else None

            revenue_total = total(revenue_column)
            cost_total = total(cost_column)
            margin_total = total(margin_column)
            if margin_total is None and revenue_total is not None and cost_total is not None:
                margin_total = revenue_total - cost_total
            units_total = total(units_column)
            return {
                "Revenue": _format_report_number(revenue_total) if revenue_total is not None else "—",
                "Cost": _format_report_number(cost_total) if cost_total is not None else "—",
                "Margin": _format_report_number(margin_total) if margin_total is not None else "—",
                "Units": _format_report_number(units_total) if units_total is not None else "—",
                "Orders": f"{len(source_rows):,}",
            }

        def chart_series(
            source_rows: list[dict[str, Any]],
        ) -> tuple[list[dict[str, str | float]], list[dict[str, str | float]]]:
            monthly: defaultdict[str, Decimal] = defaultdict(Decimal)
            regions: defaultdict[str, Decimal] = defaultdict(Decimal)
            if revenue_column:
                for row in source_rows:
                    amount = _report_number(row.get(revenue_column, ""))
                    if amount is None:
                        continue
                    month = _report_month(row.get(date_column, "")) if date_column else None
                    if month:
                        monthly[month] += amount
                    if region_column:
                        region = str(row.get(region_column, "") or "Unknown").strip() or "Unknown"
                        regions[region] += amount
            return (
                [{"label": key, "value": float(value)} for key, value in sorted(monthly.items())],
                [{"label": key, "value": float(value)} for key, value in sorted(regions.items())],
            )

        immediate_kpis = standard_kpis(rows)
        immediate_monthly, immediate_region = chart_series(rows)
        monthly_chart_message = (
            "No sales or revenue column found in this source."
            if revenue_column is None else
            "No date column found in this source."
            if date_column is None else
            "No usable dates and numeric sales values found in this source."
        )
        region_chart_message = (
            "No sales or revenue column found in this source."
            if revenue_column is None else
            "No region or geographic column found in this source."
            if region_column is None else
            "No numeric sales values found for the region chart."
        )

        measures_snapshot = deepcopy(self._project.get("model", {}).get("measures", []))
        formats_snapshot = {str(m["name"]): m.get("format_string") for m in measures_snapshot}  # the worker reads this copy only
        relationships_snapshot = deepcopy(self._project.get("model", {}).get("relationships", []))
        headers_snapshot = list(self._headers)
        active_table_name_snapshot = str(self._active_model_table_name())
        rows_snapshot = [dict(r) for r in rows]
        measure_table_context_snapshot = [
            {**ctx, "rows": [dict(r) for r in ctx.get("rows", [])]}
            for ctx in measure_table_context
        ] if measure_table_context else []
        filter_table_ids_snapshot = set(filter_table_ids)

        page = self._active_page()
        visuals_with_filters = {
            str(item.get("visual_name", ""))
            for item in (page.get("visual_filters", []) if page else [])
        }
        active_visuals_snapshot = list(self.activePageVisuals)

        visual_specs: dict[str, Any] = {}
        filter_errors = [self._filter_context_error] if self._filter_context_error else []
        for visual_name in active_visuals_snapshot:
            v_rows = rows_snapshot
            v_context = measure_table_context_snapshot
            v_filter_ids = filter_table_ids_snapshot
            if visual_name in visuals_with_filters or self._cross_filters:
                (
                    visual_rows_by_table,
                    v_context_raw,
                    v_filter_ids,
                ) = self._report_filter_context(visual_name)
                v_rows = [dict(r) for r in visual_rows_by_table.get(active_table_id, list(self._rows))]
                v_context = [
                    {**ctx, "rows": [dict(r) for r in ctx.get("rows", [])]}
                    for ctx in v_context_raw
                ] if v_context_raw else []
                if self._filter_context_error:
                    filter_errors.append(self._filter_context_error)
            if visual_name == "Region revenue":
                v_rows = self._apply_visual_top_n_rows(visual_name, v_rows, active_table_id)
            visual_specs[visual_name] = {
                "rows": v_rows,
                "context": v_context,
                "filter_ids": v_filter_ids,
            }

        filter_error_str = "; ".join(dict.fromkeys(filter_errors))

        # Cancel previous task and create new cancel event
        if self._report_cancel_event is not None:
            self._report_cancel_event.set()
        self._report_request_id += 1
        req_id = self._report_request_id
        cancel_event = threading.Event()
        self._report_cancel_event = cancel_event
        self._set_report_busy(True)

        def eval_fn(is_cancelled: Callable[[], bool]) -> dict[str, Any]:
            def evaluate_one_measure(
                name: str,
                measure_rows: list[dict[str, Any]],
                table_context: list[dict[str, Any]],
                filter_ids: set[str],
            ) -> Decimal | None:
                return evaluate_measures(
                    measures_snapshot,
                    measure_rows,
                    headers_snapshot,
                    active_table_name_snapshot,
                    measure_names=[name],
                    table_context=table_context,
                    relationships=relationships_snapshot,
                    filter_table_ids=filter_ids,
                    active_table_id=active_table_id or None,
                    cancel_check=is_cancelled,
                )[name]

            measure_vals: dict[str, str] = {}
            measure_errs: dict[str, str] = {}
            kpis_res = dict(immediate_kpis)
            for measure in measures_snapshot:
                if is_cancelled():
                    raise MeasureEvaluationCancelled("Evaluation cancelled.")
                name = str(measure["name"])
                try:
                    val = evaluate_one_measure(name, rows_snapshot, measure_table_context_snapshot, filter_table_ids_snapshot)
                except MeasureEvaluationCancelled:
                    raise
                except MeasureError as exc:
                    measure_errs[name] = str(exc)
                else:
                    fmt = _format_report_number(val, formats_snapshot.get(name)) if val is not None else "—"
                    measure_vals[name] = fmt
                    kpis_res[name] = fmt

            visual_kpis_res: dict[str, str] = {}
            monthly_v_res: dict[str, Any] = {}
            region_v_res: dict[str, Any] = {}
            measure_names_set = {str(m["name"]) for m in measures_snapshot}

            for v_name in active_visuals_snapshot:
                if is_cancelled():
                    raise MeasureEvaluationCancelled("Evaluation cancelled.")
                spec = visual_specs.get(v_name)
                if not spec:
                    continue
                v_rows = spec["rows"]
                v_ctx = spec["context"]
                v_fids = spec["filter_ids"]

                if v_name == "Monthly revenue":
                    monthly_v_res[v_name] = chart_series(v_rows)[0]
                elif v_name == "Region revenue":
                    region_v_res[v_name] = chart_series(v_rows)[1]
                elif v_name.endswith(" KPI"):
                    kpi_n = v_name[:-4]
                    if kpi_n in measure_names_set:
                        try:
                            v_val = evaluate_one_measure(kpi_n, v_rows, v_ctx, v_fids)
                        except MeasureEvaluationCancelled:
                            raise
                        except MeasureError:
                            visual_kpis_res[v_name] = "—"
                        else:
                            visual_kpis_res[v_name] = _format_report_number(v_val, formats_snapshot.get(kpi_n)) if v_val is not None else "—"
                    else:
                        visual_kpis_res[v_name] = standard_kpis(v_rows).get(kpi_n, "—")

            return {
                "kpis": kpis_res,
                "measure_values": measure_vals,
                "measure_errors": measure_errs,
                "visual_kpis": visual_kpis_res,
                "monthly_visual_series": monthly_v_res,
                "region_visual_series": region_v_res,
                "monthly_series": immediate_monthly,
                "region_series": immediate_region,
                "monthly_chart_message": monthly_chart_message,
                "region_chart_message": region_chart_message,
                "filter_context_error": filter_error_str,
            }

        task = MeasureEvaluationTask(req_id, eval_fn, cancel_event)
        self._report_tasks[req_id] = task
        task.signals.completed.connect(self._on_report_task_completed)
        task.signals.cancelled.connect(self._on_report_task_cancelled)
        task.signals.failed.connect(self._on_report_task_failed)
        self._report_pool.start(task)

    @Slot(int, object)
    def _on_report_task_completed(self, request_id: int, result: dict[str, Any]) -> None:
        self._report_tasks.pop(request_id, None)
        if request_id != self._report_request_id:
            return
        self._set_report_busy(False)
        self._kpis = result["kpis"]
        self._measure_values = result["measure_values"]
        self._measure_errors = result["measure_errors"]
        self._visual_kpis = result["visual_kpis"]
        self._monthly_visual_series = result["monthly_visual_series"]
        self._region_visual_series = result["region_visual_series"]
        self._monthly_series = result["monthly_series"]
        self._region_series = result["region_series"]
        self._monthly_chart_message = result["monthly_chart_message"]
        self._region_chart_message = result["region_chart_message"]
        self._filter_context_error = result["filter_context_error"]
        self.stateChanged.emit()

    @Slot(int)
    def _on_report_task_cancelled(self, request_id: int) -> None:
        self._report_tasks.pop(request_id, None)
        if request_id == self._report_request_id:
            self._set_report_busy(False)

    @Slot(int, str)
    def _on_report_task_failed(self, request_id: int, message: str) -> None:
        self._report_tasks.pop(request_id, None)
        if request_id == self._report_request_id:
            self._set_report_busy(False)
            self._set_status(f"Report evaluation error: {message}")

    def _measure_value_for_visual_group(
        self,
        measure_name: str,
        table_context: list[dict[str, Any]],
        filter_table_ids: set[str],
        group_filters: dict[str, Any | set[Any]],
        group_table_id: str,
        *,
        visual_axis_context: VisualAxisContext | None = None,
    ) -> Decimal | None:
        """Evaluate one saved measure with chart-category filters applied."""
        contexts: list[dict[str, Any]] = []
        contexts_by_id: dict[str, dict[str, Any]] = {}
        for source_context in table_context:
            context = dict(source_context)
            context["filter_column_rows"] = {
                str(column): frozenset(indexes)
                for column, indexes in source_context.get(
                    "filter_column_rows", {}
                ).items()
            }
            context["filter_column_blank_allowed"] = dict(
                source_context.get("filter_column_blank_allowed", {})
            )
            contexts.append(context)
            contexts_by_id[str(context["id"])] = context

        for table_id, context in contexts_by_id.items():
            if table_id != group_table_id:
                continue
            table_filters = {
                column: value
                for column, value in group_filters.items()
                if column in context["headers"]
            }
            if not table_filters:
                continue
            rows = context["rows"]
            count = len(rows)
            column_rows = dict(context.get("filter_column_rows", {}))
            blank_allowed = dict(context.get("filter_column_blank_allowed", {}))
            for column, value in table_filters.items():
                selected_values = value if isinstance(value, set) else {value}
                selected_keys = {cell_key(item) for item in selected_values}
                matching = frozenset(
                    index for index, row in enumerate(rows)
                    if cell_key(row.get(column)) in selected_keys
                )
                existing = column_rows.get(column)
                column_rows[column] = (
                    matching if existing is None else matching & existing
                )
                blank_allowed[column] = (
                    any(item is None or item == "" for item in selected_values)
                    and blank_allowed.get(column, True)
                )
            context["filter_column_rows"] = column_rows
            context["filter_column_blank_allowed"] = blank_allowed
            context["filter_context_complete"] = True
            base_rows = context.get("filter_rows")
            base_row_ids = None if base_rows is None else {id(row) for row in base_rows}
            context["filter_rows"] = [
                row
                for index, row in enumerate(rows)
                if (base_row_ids is None or id(row) in base_row_ids)
                and all(index in indexes for indexes in column_rows.values())
            ]
            filter_table_ids = {*filter_table_ids, table_id}

        active_table_id = group_table_id
        active_context = contexts_by_id.get(active_table_id)
        if active_context is None:
            raise MeasureError("The visual's bound model table is unavailable.")
        target_measure = next((
            str(item["name"])
            for item in self._project.get("model", {}).get("measures", [])
            if str(item.get("name", "")).casefold() == measure_name.casefold()
        ), None)
        if target_measure is None:
            raise MeasureError(f"Measure {measure_name!r} no longer exists.")
        active_rows = active_context.get("filter_rows", active_context["rows"])
        values = evaluate_measures(
            self._project.get("model", {}).get("measures", []),
            list(active_rows),
            list(active_context["headers"]),
            str(active_context.get("name", active_table_id)),
            measure_names=[target_measure],
            table_context=contexts,
            relationships=self._project.get("model", {}).get("relationships", []),
            filter_table_ids=filter_table_ids,
            active_table_id=active_table_id or None,
            visual_axis_context=visual_axis_context,
        )
        return values[target_measure]

    def _measure_visual_series(
        self,
        measure_name: str,
        category_column: str,
        legend_column: str | None,
        visual_rows: list[dict[str, Any]],
        table_context: list[dict[str, Any]],
        filter_table_ids: set[str],
        group_table_id: str,
        *,
        stacked: bool,
        category_model_table_id: str,
        legend_model_table_id: str,
        visual_axis_values: tuple[Any, ...] | None = None,
    ) -> list[dict[str, object]]:
        if not category_column:
            return []
        groups: set[tuple[tuple[Any, ...], tuple[Any, ...]]] = set()
        category_values: dict[tuple[Any, ...], Any] = {}
        legend_values: dict[tuple[Any, ...], Any] = {}
        for row in visual_rows:
            category = row.get(category_column)
            legend = row.get(legend_column) if legend_column else ""
            category_key, legend_key = cell_key(category), cell_key(legend)
            category_values.setdefault(category_key, category)
            legend_values.setdefault(legend_key, legend)
            groups.add((category_key, legend_key))
        visual_axis_context = None
        if (
            not legend_column
            and not stacked
            and category_model_table_id == group_table_id
        ):
            axis_table = next(
                (
                    context for context in table_context
                    if str(context.get("id", "")) == group_table_id
                ),
                None,
            )
            if axis_table is not None:
                axis_column = next(
                    (
                        str(header) for header in axis_table["headers"]
                        if str(header).casefold() == category_column.casefold()
                    ),
                    None,
                )
                if axis_column is not None:
                    axis_selection_values = (
                        category_values.values()
                        if visual_axis_values is None
                        else visual_axis_values
                    )
                    selected_keys = {
                        cell_key(value) for value in axis_selection_values
                    }
                    selected_rows = frozenset(
                        index for index, row in enumerate(axis_table["rows"])
                        if cell_key(row.get(axis_column)) in selected_keys
                    )
                    visual_axis_context = VisualAxisContext(
                        table_id=group_table_id,
                        column=axis_column,
                        selected_rows=selected_rows,
                        blank_allowed=any(
                            value is None or value == ""
                            for value in axis_selection_values
                        ),
                        filter_table_ids=frozenset(filter_table_ids),
                    )
        grouped_values: dict[
            tuple[tuple[Any, ...], tuple[Any, ...]], Decimal | None
        ] = {}
        for category_key, legend_key in groups:
            filters = {category_column: category_values[category_key]}
            if stacked and legend_column:
                filters[legend_column] = legend_values[legend_key]
            grouped_values[(category_key, legend_key)] = self._measure_value_for_visual_group(
                measure_name, table_context, set(filter_table_ids), filters,
                group_table_id,
                visual_axis_context=visual_axis_context,
            )
        category_keys = {category for category, _ in groups}
        category_order = self._active_model_column_sort_order(
            category_model_table_id, category_column, group_table_id, category_values,
        )
        categories = self._ordered_category_keys(
            category_keys, category_order,
            lambda key: (
                _report_cell_text(category_values[key]).casefold(),
                _report_cell_text(category_values[key]), repr(key),
            ),
        )
        format_string = self._measure_format(measure_name)  # FMT2: "text" keys only for a formatted measure
        if not stacked or not legend_column:
            series: list[dict[str, object]] = []
            for category in categories:
                value = grouped_values.get((category, cell_key("")))
                if value is not None:
                    point: dict[str, object] = {
                        "label": _report_cell_text(category_values[category]),
                        "value": float(value),
                    }
                    text = _chart_value_text(value, format_string)
                    if text is not None:
                        point["text"] = text
                    series.append(point)
            return series
        legend_keys = {legend for _, legend in groups}
        legend_order = self._active_model_column_sort_order(
            legend_model_table_id, legend_column, group_table_id, legend_values,
        )
        legends = self._ordered_category_keys(
            legend_keys, legend_order,
            lambda key: (
                _report_cell_text(legend_values[key]).casefold(),
                _report_cell_text(legend_values[key]), repr(key),
            ),
        )
        series = []
        for category in categories:
            present = [
                (legend, value)
                for legend in legends
                if (value := grouped_values.get((category, legend))) is not None
            ]
            if not present:
                continue
            segments: list[dict[str, object]] = []
            for legend, value in present:
                segment: dict[str, object] = {
                    "label": _report_cell_text(legend_values[legend]), "value": float(value),
                }
                segment_text = _chart_value_text(value, format_string)
                if segment_text is not None:
                    segment["text"] = segment_text
                segments.append(segment)
            total = sum((value for _legend, value in present), Decimal(0))
            point = {
                "label": _report_cell_text(category_values[category]),
                "value": float(total),
                "segments": segments,
            }
            total_text = _chart_value_text(total, format_string)
            if total_text is not None:
                point["text"] = total_text
            series.append(point)
        return series

    def _generate_dynamic_visual_series(
        self,
        visual_name: str,
        *,
        include_highlights: bool = False,
        value_well: str | None = None,
    ) -> list[dict[str, object]]:
        if self._store_tables_loaded():
            if self._store_s1():
                return self._store_visual_series(
                    visual_name, include_highlights=include_highlights, value_well=value_well
                )
            self._notice_silent_refusal("Report visual data")
            return []
        page = self._active_page()
        if not page:
            return []
        visual = next((v for v in page.get("visuals", []) if isinstance(v, dict) and v.get("title") == visual_name), None)
        if not visual:
            return []
            
        fields = visual.get("fields", {})
        x_axis = fields.get("X-axis", [])
        if visual.get("type") == "kpi":
            x_axis = fields.get("Trend axis", [])
        if value_well is None:
            value_well = (
                "Column Y-axis"
                if visual.get("type") in {"lineClusteredColumn", "lineStackedColumn"}
                else "Indicator" if visual.get("type") == "kpi" else "Y-axis"
            )
        if visual.get("type") in {"lineClusteredColumn", "lineStackedColumn"} and not fields.get(value_well):
            return []
        y_axis = fields.get(value_well, [])
        if visual.get("type") == "slicer" and not x_axis and not y_axis:
            x_axis = fields.get("Fields", [])

        # If no fields are mapped in dynamic wells, fall back to legacy series for initial views
        if not x_axis and not y_axis:
            if visual_name == "Monthly revenue":
                return self._monthly_visual_series.get(visual_name, self._monthly_series)
            elif visual_name == "Region revenue":
                return self._region_visual_series.get(visual_name, self._region_series)
            return []

        bound_table_id = str(visual.get("table_id") or self._active_model_table_id())
        x_binding = _visual_well_binding(x_axis, bound_table_id)
        y_binding = _visual_well_binding(y_axis, bound_table_id)
        legend_well_name = "Column legend" if visual.get("type") == "lineStackedColumn" else "Legend"
        legend_binding = _visual_well_binding(fields.get(legend_well_name, []), bound_table_id)
        if visual.get("type") == "lineStackedColumn" and value_well == "Line Y-axis":
            # The line is never split by the column legend.
            legend_binding = None
        x_col = x_binding[1] if x_binding else None
        y_col = y_binding[1] if y_binding else None
        legend_col = legend_binding[1] if legend_binding else None
        aggregation = str(
            visual.get("field_aggregations", {}).get(y_col, "sum")
        ).casefold()
        if aggregation not in _VISUAL_FIELD_AGGREGATIONS:
            aggregation = "sum"
        visual_rows_by_table, visual_measure_context, visual_filter_table_ids = self._report_filter_context(
            visual_name, include_highlights=include_highlights
        )
        visual_rows = visual_rows_by_table.get(bound_table_id)
        if visual_rows is None:
            return []
        if self._visual_has_cell_errors(visual, visual_rows_by_table):
            return []

        if visual.get("type") == "slicer":
            if not x_col or _visual_measure_name(x_col) is not None:
                return []
            values = {
                cell_key(row.get(x_col)): row.get(x_col)
                for row in visual_rows
            }
            model_order = self._active_model_column_sort_order(
                x_binding[0] if x_binding else "", x_col, bound_table_id, values,
            )
            ordered_keys = self._ordered_category_keys(
                list(values), model_order,
                lambda key: (
                    _report_cell_text(values[key]).casefold(),
                    _report_cell_text(values[key]), repr(key),
                ),
            )
            ordered = [values[key] for key in ordered_keys]
            return [
                {"label": _report_cell_text(value), "value": 1.0}
                for value in ordered
            ]

        visual_axis_values = (
            tuple(row.get(x_col) for row in visual_rows)
            if x_col is not None
            else None
        )
        visual_rows = self._apply_visual_top_n_rows(
            visual_name, visual_rows, bound_table_id
        )

        measure_name = _visual_measure_name(y_col)
        is_stacked_chart = visual.get("type") in {
            "stackedBar", "stackedColumn", "bar100", "column100",
            "stackedArea", "area100", "ribbon",
        } or (visual.get("type") == "lineStackedColumn" and value_well != "Line Y-axis" and bool(legend_col))
        if measure_name:
            stacked = is_stacked_chart
            try:
                return self._measure_visual_series(
                    measure_name,
                    x_col or "",
                    legend_col,
                    visual_rows,
                    visual_measure_context,
                    visual_filter_table_ids,
                    bound_table_id,
                    stacked=stacked,
                    category_model_table_id=(x_binding[0] if x_binding else ""),
                    legend_model_table_id=(
                        legend_binding[0] if legend_binding else ""
                    ),
                    visual_axis_values=visual_axis_values,
                )
            except LargeTableError as exc:
                self._set_status(str(exc))
                return []
            except (MeasureError, KeyError, TypeError, ValueError):
                return []

        if is_stacked_chart:
            if not x_col or not y_col:
                return []

            from collections import defaultdict
            from decimal import Decimal

            grouped: defaultdict[
                tuple[tuple[Any, ...], tuple[Any, ...]], Decimal
            ] = defaultdict(Decimal)
            counts: defaultdict[
                tuple[tuple[Any, ...], tuple[Any, ...]], int
            ] = defaultdict(int)
            category_values: dict[tuple[Any, ...], Any] = {}
            segment_values: dict[tuple[Any, ...], Any] = {}
            for row in visual_rows:
                raw_value = row.get(y_col)
                if aggregation == "count":
                    if raw_value is None or raw_value == "" or is_cell_error(raw_value):
                        continue
                    amount = Decimal(1)
                else:
                    amount = _report_number(raw_value)
                    if amount is None:
                        continue
                category_value = row.get(x_col)
                legend_value = row.get(legend_col) if legend_col else y_col
                category_key, segment_key = cell_key(category_value), cell_key(legend_value)
                category_values.setdefault(category_key, category_value)
                segment_values.setdefault(segment_key, legend_value)
                key = (category_key, segment_key)
                grouped[key] += amount
                counts[key] += 1

            if aggregation == "average":
                grouped = defaultdict(
                    Decimal,
                    {
                        key: total / counts[key]
                        for key, total in grouped.items()
                        if counts[key]
                    },
                )

            category_order = self._active_model_column_sort_order(
                x_binding[0] if x_binding else "", x_col, bound_table_id,
                category_values,
            )
            legend_order = self._active_model_column_sort_order(
                legend_binding[0] if legend_binding else "",
                legend_col or "", bound_table_id, segment_values,
            )
            categories = self._ordered_category_keys(
                {category for category, _ in grouped}, category_order,
                lambda key: (
                    _report_cell_text(category_values[key]).casefold(),
                    _report_cell_text(category_values[key]), repr(key),
                ),
            )
            segments = self._ordered_category_keys(
                {segment for _, segment in grouped}, legend_order,
                lambda key: (
                    _report_cell_text(segment_values[key]).casefold(),
                    _report_cell_text(segment_values[key]), repr(key),
                ),
            )
            return [
                {
                    "label": _report_cell_text(category_values[category]),
                    "value": float(sum((grouped.get((category, segment), Decimal(0)) for segment in segments), Decimal(0))),
                    "segments": [
                        {
                            "label": _report_cell_text(segment_values[segment]),
                            "value": float(grouped.get((category, segment), Decimal(0))),
                        }
                        for segment in segments
                    ],
                }
                for category in categories
            ]

        from collections import defaultdict
        from decimal import Decimal
        aggregated: defaultdict[tuple[Any, ...], Decimal] = defaultdict(Decimal)
        value_counts: defaultdict[tuple[Any, ...], int] = defaultdict(int)
        category_values: dict[tuple[Any, ...], Any] = {}
        for row in visual_rows:
            if y_col:
                val = row.get(y_col, "")
                if aggregation == "count":
                    if val is None or val == "" or is_cell_error(val):
                        continue
                    amount = Decimal(1)
                else:
                    amount = _report_number(val)
                    if amount is None:
                        continue
            else:
                amount = Decimal(1)

            category = row.get(x_col) if x_col else "(Blank)"
            key = cell_key(category)
            category_values.setdefault(key, category)
            aggregated[key] += amount
            value_counts[key] += 1

        if aggregation == "average":
            aggregated = defaultdict(
                Decimal,
                {
                    key: total / value_counts[key]
                    for key, total in aggregated.items()
                    if value_counts[key]
                },
            )

        model_order = self._active_model_column_sort_order(
            x_binding[0] if x_binding else "", x_col or "", bound_table_id,
            category_values,
        )
        if visual.get("type", "bar") in {
            "column", "area", "line", "lineClusteredColumn", "lineStackedColumn", "waterfall", "ribbon", "kpi",
        }:
            if model_order is not None:
                ordered_values = [
                    (key, aggregated[key])
                    for key in self._ordered_category_keys(
                        list(aggregated), model_order,
                        lambda key: (repr(key),),
                    )
                ]
            elif visual.get("type") == "kpi":
                def kpi_sort_key(item: tuple[tuple[Any, ...], Decimal]) -> tuple[int, Decimal | str]:
                    label = _report_cell_text(category_values[item[0]])
                    try:
                        numeric = Decimal(label)
                    except (DecimalException, ValueError):
                        return (1, label.casefold())
                    return (0, numeric) if numeric.is_finite() else (1, label.casefold())

                ordered_values = sorted(aggregated.items(), key=kpi_sort_key)
            else:
                ordered_values = sorted(
                    aggregated.items(),
                    key=lambda item: (
                        _report_cell_text(category_values[item[0]]).casefold(),
                        _report_cell_text(category_values[item[0]]), repr(item[0]),
                    ),
                )
            series = [
                {"label": _report_cell_text(category_values[key]), "value": float(value)}
                for key, value in ordered_values
            ]
        elif model_order is not None:
            ordered_values = [
                (key, aggregated[key])
                for key in self._ordered_category_keys(
                    list(aggregated), model_order,
                    lambda key: (repr(key),),
                )
            ]
            series = [
                {"label": _report_cell_text(category_values[key]), "value": float(value)}
                for key, value in ordered_values
            ]
        else:
            series = [
                {"label": _report_cell_text(category_values[key]), "value": float(value)}
                for key, value in sorted(aggregated.items(), key=lambda item: item[1], reverse=True)
            ]

        return series

    def _refresh_model_view(self) -> None:
        model = self._project.get("model", {})
        sources = self._project.get("data_sources", [])
        sources_by_id = {str(source.get("id")): source for source in sources}
        catalog: list[dict[str, Any]] = []
        self._column_sort_orders = {}
        catalog_source_ids: set[str] = set()
        for table in model.get("tables", []):
            table.setdefault("column_sort_by", {})
            model_table_id = str(table.get("id") or table.get("source_id") or "")
            source_id = str(table.get("source_id") or table.get("id") or "")
            source = sources_by_id.get(source_id)
            parsed = self._loaded_candidates.get(source_id)
            sort_rules = dict(table.get("column_sort_by", {}))
            sort_statuses: dict[str, dict[str, Any]] = {}
            for category_column, sort_column in sort_rules.items():
                order, reason = self._validate_model_column_sort_rule(
                    model_table_id, category_column, sort_column
                )
                active = order is not None
                sort_statuses[category_column] = {
                    "active": active,
                    "reason": "Active" if active else reason,
                }
                if order is not None:
                    self._column_sort_orders[(model_table_id, category_column)] = order
            for (attempt_table_id, category_column), status in list(
                self._column_sort_attempt_statuses.items()
            ):
                if attempt_table_id == model_table_id and category_column not in sort_rules:
                    sort_statuses[category_column] = dict(status)
            name = str(table.get("name", "Unnamed table"))
            query_group = str(source.get("query_group", "")) if source else ""
            load_enabled = self._source_load_enabled(source) if source else True
            query_definition = source.get("query_definition", {}) if source else {}
            query_operation = str(query_definition.get("operation", ""))
            query_expression = (
                calendar_expression(query_definition)
                if query_operation in {"calendar", "calendar_auto"}
                else str(query_definition.get("expression", ""))
            )
            catalog.append({
                "id": str(table.get("id") or source_id),
                "sourceId": source_id,
                "hasModelMetadata": True,
                "columnSummarizations": dict(
                    table.get("column_summarizations", {})
                ),
                "columnSortBy": sort_rules,
                "columnSortByStatuses": sort_statuses,
                "groupByColumns": dict(table.get("group_by_columns", {})),
                "keyColumnName": str(table.get("key_column") or ""),
                "name": name,
                "displayName": f"{query_group} / {name}" if query_group else name,
                "queryGroup": query_group,
                "kind": str(source.get("kind", "")) if source else "",
                "queryOperation": query_operation,
                "queryExpression": query_expression,
                "querySourceIds": list(query_definition.get("source_ids", [])),
                "loaded": parsed is not None and load_enabled,
                "evaluated": parsed is not None,
                "loadEnabled": load_enabled,
                "includeInReportRefresh": (
                    self._source_refresh_included(source) if source else True
                ),
                "active": source_id == self._active_source_id,
                "rowCount": parsed.row_count if parsed else 0,
                "columnCount": len(parsed.headers) if parsed else 0,
                "headers": list(parsed.headers) if parsed else [],
                "columnTypes": dict(table.get("column_types", {})),
                "dateColumn": str(table.get("date_column") or ""),
                "calculatedColumns": [
                    dict(item) for item in table.get("calculated_columns", [])
                ],
            })
            if source_id:
                catalog_source_ids.add(source_id)

        for source in sources:
            source_id = str(source.get("id", ""))
            if not source_id or source_id in catalog_source_ids:
                continue
            parsed = self._loaded_candidates.get(source_id)
            name = str(source.get("name", "Unnamed table"))
            query_group = str(source.get("query_group", ""))
            load_enabled = self._source_load_enabled(source)
            query_definition = source.get("query_definition", {})
            query_operation = str(query_definition.get("operation", ""))
            query_expression = (
                calendar_expression(query_definition)
                if query_operation in {"calendar", "calendar_auto"}
                else str(query_definition.get("expression", ""))
            )
            catalog.append({
                "id": source_id,
                "sourceId": source_id,
                "hasModelMetadata": False,
                "columnSummarizations": {},
                "columnSortBy": {},
                "columnSortByStatuses": {},
                "groupByColumns": {},
                "keyColumnName": "",
                "name": name,
                "displayName": f"{query_group} / {name}" if query_group else name,
                "queryGroup": query_group,
                "kind": str(source.get("kind", "")),
                "queryOperation": query_operation,
                "queryExpression": query_expression,
                "querySourceIds": list(query_definition.get("source_ids", [])),
                "loaded": parsed is not None and load_enabled,
                "evaluated": parsed is not None,
                "loadEnabled": load_enabled,
                "includeInReportRefresh": self._source_refresh_included(source),
                "active": source_id == self._active_source_id,
                "rowCount": parsed.row_count if parsed else 0,
                "columnCount": len(parsed.headers) if parsed else 0,
                "headers": list(parsed.headers) if parsed else [],
                "columnTypes": {},
                "calculatedColumns": [],
            })

        self._table_catalog = catalog
        self._model_tables = [
            str(table["name"]) for table in catalog if table["loadEnabled"]
        ]
        self._model_relationships = [
            self._model_relationship_label(relationship)
            for relationship in model.get("relationships", [])
        ]
        self._invalidate_field_tree_cache()

    @staticmethod
    def _source_metadata_warning(sources: list[dict[str, Any]]) -> str:
        notices = []
        unsupported = sorted(
            {str(item.get("kind", "unknown")) for item in sources
             if item.get("kind") not in SUPPORTED_SOURCE_KINDS | {"inline", "m_query"}}
        )
        if unsupported:
            notices.append(f"Unsupported source type(s): {', '.join(unsupported)}.")
        return "\n".join(notices)

    def _compose_source_warning(self) -> str:
        warnings = list(self._source_load_errors.values())
        metadata_warning = self._source_metadata_warning(self._project.get("data_sources", []))
        if metadata_warning and metadata_warning not in warnings:
            warnings.append(metadata_warning)
        return "\n".join(warnings)

    def _chart_key(self, visual_name: str) -> str | None:
        return {"Monthly revenue": "monthly", "Region revenue": "region"}.get(visual_name)

    def _set_status(self, message: str) -> None:
        self._status_message = message
        self.statusChanged.emit(message)

    # Advanced Authoring Commands

    @Slot()
    def copy_selected_visual(self) -> None:
        if not self._selected_visual: return


        page = self._active_page()
        visual = next((v for v in page.get("visuals", []) if isinstance(v, dict) and v.get("title") == self._selected_visual), None)
        if visual:
            from copy import deepcopy
            self._clipboard_visual_config = deepcopy(visual)
            self._set_status(f"Copied visual {self._selected_visual}")

    @Property(str, notify=stateChanged)
    def reportTheme(self) -> str:  # noqa: N802
        return self._report_theme

    @Slot(str)
    def set_report_theme(self, theme_name: str) -> None:
        if theme_name not in self._themes: return
        report = self._project.get("report", {})
        if report.get("theme", "Default") == theme_name:
            return
        report["theme"] = theme_name
        self._report_theme = theme_name
        colors = self._themes[theme_name]
        
        # Apply theme colors to visualizations
        for page in self._project["report"]["pages"]:
            for v in page.get("visuals", []):
                 # Let's say all charts get primary color
                 if isinstance(v, dict):
                     v["color"] = colors["primary"]
        self._dirty = True
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status(f"Theme applied: {theme_name}")

    @Slot(str, result=bool)
    def open_button_action(self, action_url: str) -> bool:
        """Open an absolute HTTP(S) button URL through the desktop handler."""
        target = QUrl(str(action_url).strip())
        if (
            not target.isValid()
            or target.scheme().casefold() not in {"http", "https"}
            or not target.host()
        ):
            self._set_status("Button actions require an absolute HTTP or HTTPS URL.")
            return False
        opened = _open_external_url(target)
        if not opened:
            self._set_status("Could not open the button URL.")
            return False
        self._set_status(f"Opened {target.toString()}")
        return True

    @Slot(str, str)
    def toggle_cross_filter(self, visual_title: str, label: str) -> None:
        if self._store_s1():
            refusal = self._store_selection_refusal(visual_title, label)
            if refusal:
                self._set_status(refusal)
                return
        selected_list = self._cross_filters.setdefault(visual_title, [])
        if label in selected_list:
            selected_list.remove(label)
        else:
            selected_list.append(label)
            
        if not selected_list:
            del self._cross_filters[visual_title]

        self._report_view_refusal_for_user_action()
        self._refresh_report_async()
        self.stateChanged.emit()

    @Slot()
    def cut_selected_visual(self) -> None:
        if not self._selected_visual: return
        self.copy_selected_visual()
        for v in self._active_page().get("visuals", []):
             if isinstance(v, dict) and v.get("title") == self._selected_visual:
                 self.remove_visual(v.get("id"))
                 break
        self._set_status("Cut visual")

    @Slot()
    def paste_visual(self) -> None:
        if not self._clipboard_visual_config: return
        from uuid import uuid4
        from copy import deepcopy


        page = self._active_page()
        visuals = page.setdefault("visuals", [])
        new_visual = deepcopy(self._clipboard_visual_config)
        new_visual["id"] = str(uuid4())
        new_visual.pop("group_id", None)
        
        # Offset coordinates by a small amount to make it visible it was pasted
        new_visual["x"] = new_visual.get("x", 10) + 20
        new_visual["y"] = new_visual.get("y", 10) + 20
        
        # Deal with duplicate titles
        base_title = new_visual.get("title", "Visual")
        title = base_title
        num = 1
        while any(isinstance(v, dict) and v.get("title") == title for v in visuals):
            num += 1
            title = f"{base_title} ({num})"
        new_visual["title"] = title
        
        visuals.append(new_visual)
        self._dirty = True
        self._selected_visual = title
        self._selected_visual_ids = [str(new_visual["id"])]
        self._refresh_report()
        self.stateChanged.emit()
        self._set_status("Pasted visual")

    @Slot()
    def copy_format(self) -> None:
        if not self._selected_visual:
            return
        page = self._active_page()
        visual = next((v for v in page.get("visuals", []) if isinstance(v, dict) and v.get("title") == self._selected_visual), None)
        if visual is None:
            return
        self._clipboard_format_config = {
            "color": visual.get("color", "#0078D4"),
            "show_data_labels": visual.get("show_data_labels", False),
            "show_legend": visual.get("show_legend", False),
        }
        self._format_painter_active = True
        self.stateChanged.emit()
        self._set_status("Format copied. Select another visual to apply it.")

    @Slot(str)
    def apply_format_painter(self, visual_title: str) -> None:
        if not self._format_painter_active or not self._clipboard_format_config:
            return
        page = self._active_page()
        for visual in page.get("visuals", []):
            if isinstance(visual, dict) and visual.get("title") == visual_title:
                for key, value in self._clipboard_format_config.items():
                    visual[key] = value
                self._dirty = True
                self._format_painter_active = False
                self._refresh_report()
                self.stateChanged.emit()
                self._set_status(f"Format applied to {visual_title}")
                break

    @Slot()
    def bring_forward(self) -> None:
        if not self._selected_visual: return


        page = self._active_page()
        visuals = page.setdefault("visuals", [])
        idx = next((i for i, v in enumerate(visuals) if isinstance(v, dict) and v.get("title") == self._selected_visual), -1)
        if idx >= 0 and idx < len(visuals) - 1:
            visuals[idx], visuals[idx + 1] = visuals[idx + 1], visuals[idx]
            self._dirty = True
            self.stateChanged.emit()

    @Slot()
    def send_backward(self) -> None:
        if not self._selected_visual: return


        page = self._active_page()
        visuals = page.setdefault("visuals", [])
        idx = next((i for i, v in enumerate(visuals) if isinstance(v, dict) and v.get("title") == self._selected_visual), -1)
        if idx > 0:
            visuals[idx], visuals[idx - 1] = visuals[idx - 1], visuals[idx]
            self._dirty = True
            self.stateChanged.emit()

    @Slot()
    def bring_to_front(self) -> None:
        if not self._selected_visual: return


        page = self._active_page()
        visuals = page.setdefault("visuals", [])
        idx = next((i for i, v in enumerate(visuals) if isinstance(v, dict) and v.get("title") == self._selected_visual), -1)
        if idx >= 0 and idx != len(visuals) - 1:
            item = visuals.pop(idx)
            visuals.append(item)
            self._dirty = True
            self.stateChanged.emit()

    @Slot()
    def group_visuals(self) -> None:
        page = self._active_page()
        if page is None:
            return
        visuals = [item for item in page.get("visuals", []) if isinstance(item, dict)]
        selected = [
            item for item in visuals
            if str(item.get("id", "")) in self._selected_visual_ids
        ]
        selected_group_ids = {
            str(item["group_id"]) for item in selected if item.get("group_id")
        }
        if selected_group_ids:
            selected_ids = {str(item.get("id", "")) for item in selected}
            selected.extend(
                item for item in visuals
                if item.get("group_id") in selected_group_ids
                and str(item.get("id", "")) not in selected_ids
            )
        if len(selected) < 2:
            self._set_status("Select at least two visuals to group.")
            return
        group_id = str(uuid4())
        for visual in selected:
            visual["group_id"] = group_id
        self._dirty = True
        self.stateChanged.emit()
        self._set_status(f"Grouped {len(selected)} visuals")

    @Slot()
    def ungroup_visuals(self) -> None:
        page = self._active_page()
        if page is None:
            return
        visuals = [item for item in page.get("visuals", []) if isinstance(item, dict)]
        selected_group_ids = {
            str(item["group_id"])
            for item in visuals
            if str(item.get("id", "")) in self._selected_visual_ids
            and item.get("group_id")
        }
        if not selected_group_ids:
            self._set_status("Select a grouped visual to ungroup.")
            return
        for visual in visuals:
            if visual.get("group_id") in selected_group_ids:
                visual.pop("group_id", None)
        self._dirty = True
        self.stateChanged.emit()
        self._set_status("Ungrouped visuals")

    @Slot()
    def send_to_back(self) -> None:
        if not self._selected_visual: return


        page = self._active_page()
        visuals = page.setdefault("visuals", [])
        idx = next((i for i, v in enumerate(visuals) if isinstance(v, dict) and v.get("title") == self._selected_visual), -1)
        if idx > 0:
            item = visuals.pop(idx)
            visuals.insert(0, item)
            self._dirty = True
            self.stateChanged.emit()
