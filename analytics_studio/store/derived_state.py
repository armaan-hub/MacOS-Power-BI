"""Derived-table state kernel for store-backed sources (project format v86).

Pure functions on plain project dicts. No Qt and no store connection: the controller (a later
slice) calls these before and after it runs a Power Query step on the DuckDB store.

A store source keeps ``store.table`` (the table the model reads). After a step runs,
``store.derived`` records the imported table (``raw_table``) and the steps applied, so the
imported table is kept for a later rebuild and the derived table is validated at open.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any, Collection, Iterable, Sequence

from analytics_studio.project import (
    STORE_DERIVED_STEP_FIELDS,
    _ascii_fold,
)

BLOCKING = "blocking"
REMAP = "remap"

_VISUAL_MEASURE_PREFIX = "__dax_measure__:"


class DerivedStateError(Exception):
    """A derived-table rule is broken (name, record, or a column that is still in use)."""


@dataclass(frozen=True)
class Reference:
    """One place in the project that names a column of a table.

    kind "blocking": the column cannot be removed or renamed while this exists.
    kind "remap": bookkeeping keyed by column name; the remap functions update it.
    """

    location: str
    detail: str
    kind: str = BLOCKING


# --------------------------------------------------------------------------- table names

def _sanitized_source_id(source_id: str) -> str:
    # The same rule as ProjectStore.table_name: lower-cased ASCII, [^a-z0-9_] becomes "_".
    if not isinstance(source_id, str) or not source_id:
        raise DerivedStateError("source_id must be a non-empty string.")
    return "".join(
        c if ("a" <= c <= "z" or "0" <= c <= "9" or c == "_") else "_"
        for c in source_id.lower()
    )


def next_derived_table_name(
    source_id: str,
    existing_tables: Iterable[str],
    *,
    generation: int | None = None,
) -> str:
    """Return ``src_<id>_g<n>_d<k>`` for the next derived table of a source.

    ``n`` is the generation of the source's current imported table: pass it as ``generation``,
    or leave it out and the highest ``src_<id>_g<n>`` among the existing tables is used.
    ``k`` is 1 + the highest ``_d<number>`` among existing names of this source and generation
    (names compare without ASCII case; names that do not match exactly are ignored).
    Derived names never match the reload counter, which counts ``src_<id>_g<digits>`` only.
    """
    sanitized = _sanitized_source_id(source_id)
    names = [str(name).lower() for name in existing_tables]
    raw_pattern = re.compile(rf"^src_{re.escape(sanitized)}_g([0-9]+)$")
    derived_pattern = re.compile(rf"^src_{re.escape(sanitized)}_g([0-9]+)_d([0-9]+)$")

    if generation is None:
        raw_generations = [int(m.group(1)) for n in names if (m := raw_pattern.match(n))]
        if not raw_generations:
            raw_generations = [int(m.group(1)) for n in names if (m := derived_pattern.match(n))]
        if not raw_generations:
            raise DerivedStateError(
                f"No imported table of source {source_id!r} exists, so the generation is unknown."
            )
        generation = max(raw_generations)
    elif type(generation) is not int or generation < 0:
        raise DerivedStateError("generation must be a non-negative integer.")

    highest = 0
    for name in names:
        match = derived_pattern.match(name)
        if match and int(match.group(1)) == generation:
            highest = max(highest, int(match.group(2)))
    return f"src_{sanitized}_g{generation}_d{highest + 1}"


# --------------------------------------------------------------------------- store record

def build_derived_record(
    store_record: dict[str, Any],
    *,
    step: dict[str, Any],
    new_table: str,
    new_headers: Sequence[str],
    new_physical_types: Sequence[str],
    new_row_count: int,
) -> dict[str, Any]:
    """Return a new ``store`` dict that reads ``new_table`` and records the step.

    The first derive copies the previous table, headers, types and row count into
    ``derived.raw_*``; later derives keep those and append the step.
    """
    if not isinstance(step, dict) or step.get("op") not in STORE_DERIVED_STEP_FIELDS:
        raise DerivedStateError("The step must be a whitelisted step object.")
    if set(step) != STORE_DERIVED_STEP_FIELDS[step["op"]]:
        raise DerivedStateError(f"The {step['op']} step has missing or unsupported fields.")
    if len(new_headers) != len(new_physical_types):
        raise DerivedStateError("new_physical_types needs one entry per new header.")
    if store_record.get("source_arrow_types"):
        raise DerivedStateError(
            "A store record with source_arrow_types (Parquet) cannot be derived."
        )

    record = deepcopy(store_record)
    previous = record.get("derived")
    if previous is None:
        derived = {
            "raw_table": record["table"],
            "raw_headers": list(record["headers"]),
            "raw_physical_types": list(record["physical_types"]),
            "raw_row_count": record["row_count"],
            "steps": [deepcopy(step)],
        }
    else:
        derived = deepcopy(previous)
        derived["steps"] = [*derived["steps"], deepcopy(step)]
    record["table"] = new_table
    record["headers"] = list(new_headers)
    record["physical_types"] = list(new_physical_types)
    record["row_count"] = new_row_count
    record["derived"] = derived
    return record


def keep_tables(project: dict[str, Any]) -> list[str]:
    """Every store source's table plus its raw table when it has a derived record."""
    keep: list[str] = []
    for source in project.get("data_sources", []):
        store = source.get("store") if isinstance(source, dict) else None
        if not isinstance(store, dict):
            continue
        names = [store.get("table")]
        derived = store.get("derived")
        if isinstance(derived, dict):
            names.append(derived.get("raw_table"))
        for name in names:
            if isinstance(name, str) and name and name not in keep:
                keep.append(name)
    return keep


# --------------------------------------------------------------------------- references

def _extract_ast_references(node: Any) -> set[tuple[str, str]]:
    refs: set[tuple[str, str]] = set()
    if isinstance(node, tuple):
        if len(node) >= 3 and node[0] == "reference":
            refs.add((str(node[1] or ""), str(node[2] or "")))
        for item in node:
            refs |= _extract_ast_references(item)
    elif isinstance(node, list):
        for item in node:
            refs |= _extract_ast_references(item)
    return refs


def _table_scope(project: dict[str, Any], table_id: str) -> tuple[set[str], set[str], list[dict[str, Any]]]:
    """Return (ids, casefolded model table names, model table dicts) for one table."""
    ids = {table_id}
    names: set[str] = set()
    tables: list[dict[str, Any]] = []
    model = project.get("model")
    for table in (model.get("tables", []) if isinstance(model, dict) else []):
        if not isinstance(table, dict):
            continue
        if table.get("id") == table_id or table.get("source_id") == table_id:
            tables.append(table)
            for key in ("id", "source_id"):
                if isinstance(table.get(key), str) and table[key]:
                    ids.add(table[key])
            if isinstance(table.get("name"), str):
                names.add(table["name"].casefold())
    return ids, names, tables


def _store_sources(project: dict[str, Any], ids: set[str]) -> list[dict[str, Any]]:
    return [
        source for source in project.get("data_sources", [])
        if isinstance(source, dict) and source.get("id") in ids
    ]


def _all_references(project: dict[str, Any], table_id: str, columns: Iterable[str]) -> list[Reference]:
    target = {str(column).casefold(): str(column) for column in columns}
    ids, table_names, model_tables = _table_scope(project, table_id)
    found: list[Reference] = []
    seen: set[tuple[str, str, str]] = set()

    def add(location: str, name: Any, kind: str = BLOCKING, note: str = "") -> None:
        original = target.get(str(name if name is not None else "").casefold())
        if original is None:
            return
        key = (location, original, kind)
        if key in seen:
            return
        seen.add(key)
        found.append(Reference(location, f"column {original!r}{note}", kind))

    model = project.get("model") if isinstance(project.get("model"), dict) else {}

    # Relationships (structured ones name table ids; older ones only a "Table[column]" label).
    for rel in model.get("relationships", []):
        if not isinstance(rel, dict):
            continue
        label = f"relationship {rel.get('id', '')!r}"
        if "relationship_version" in rel:
            if rel.get("from_table_id") in ids:
                add(f"{label} from_column", rel.get("from_column"))
            if rel.get("to_table_id") in ids:
                add(f"{label} to_column", rel.get("to_column"))
        else:
            for side in ("from", "to"):
                match = re.match(r"^(.*)\[(.*)\]$", str(rel.get(side, "")))
                if match and match.group(1).casefold() in table_names:
                    add(f"{label} {side}", match.group(2))

    def scan(expression: str, location: str, in_source_table: bool) -> None:
        from analytics_studio.measures import parse_expression

        try:
            refs = _extract_ast_references(parse_expression(expression))
        except Exception:
            # An expression that cannot be parsed is searched as plain text, so a column named in
            # it still counts as used (the same conservative rule as the controller's walker).
            text = expression.casefold()
            for key in target:
                if key in text:
                    add(location, key, note=" (expression text; it could not be parsed)")
            return
        for table_ref, col_ref in sorted(refs):
            if table_ref:
                if table_ref.casefold() in table_names:
                    add(location, col_ref)
            elif in_source_table:
                add(location, col_ref)

    # Calculated columns (a reference with no table counts only inside this table's own columns).
    for table in model.get("tables", []):
        if not isinstance(table, dict):
            continue
        own = (table.get("id") or table.get("source_id")) in ids
        for calc in table.get("calculated_columns", []) or []:
            if isinstance(calc, dict) and calc.get("expression"):
                scan(
                    str(calc["expression"]),
                    f"calculated column {calc.get('name', '')!r} of table {table.get('name', '')!r}",
                    own,
                )

    # Measures: a reference with no table counts for this table (conservative).
    for measure in model.get("measures", []):
        if isinstance(measure, dict) and measure.get("expression"):
            scan(str(measure["expression"]), f"measure {measure.get('name', '')!r}", True)

    # Report: visuals, then filters at report, page and visual level.
    report = project.get("report") if isinstance(project.get("report"), dict) else {}

    def visual_item_columns(item: Any, visual_table: Any) -> str | None:
        """Column named by one well item when it belongs to this table, else None."""
        item_table: Any = None
        if isinstance(item, dict):
            column = item.get("column", "")
            item_table = item.get("table_id", item.get("tableId"))
        elif isinstance(item, (list, tuple)):
            column = item[1] if len(item) > 1 else (item[0] if item else "")
            item_table = item[0] if len(item) > 1 else None
        else:
            column = item
        column = str(column)
        if column.startswith(_VISUAL_MEASURE_PREFIX):
            return None
        owner = item_table or visual_table
        if owner and str(owner) not in ids:
            return None
        return column

    def scan_filters(filters: Any, location: str) -> None:
        if not isinstance(filters, list):
            return
        for report_filter in filters:
            if not isinstance(report_filter, dict):
                continue
            name = report_filter.get("visual_name")
            where = f"{location} for visual {name!r}" if name else location
            if report_filter.get("table_id") in ids:
                add(f"{where} filter column", report_filter.get("column"))
            for clause in report_filter.get("clauses", []) or []:
                order_by = clause.get("order_by") if isinstance(clause, dict) else None
                if isinstance(order_by, dict) and order_by.get("table_id") in ids:
                    add(f"{where} Top N order_by", order_by.get("column"))

    for page in report.get("pages", []):
        if not isinstance(page, dict):
            continue
        page_label = f"page {page.get('name', '')!r}"
        for visual in page.get("visuals", []):
            if not isinstance(visual, dict):
                continue
            label = f"visual {visual.get('title', '')!r} on {page_label}"
            visual_table = visual.get("table_id")
            fields = visual.get("fields", {})
            for well, items in (fields.items() if isinstance(fields, dict) else []):
                if not isinstance(items, list):
                    continue
                for item in items:
                    column = visual_item_columns(item, visual_table)
                    if column is not None:
                        add(f"{label} field well {well!r}", column)
            aggregations = visual.get("field_aggregations", {})
            for field in (aggregations if isinstance(aggregations, dict) else {}):
                column = visual_item_columns(field, visual_table)
                if column is not None:
                    add(f"{label} field_aggregations", column)
        scan_filters(page.get("filters"), f"{page_label} page")
        scan_filters(page.get("visual_filters"), f"{page_label} visual")
    scan_filters(report.get("filters"), "report")

    # Model table settings that name columns.
    for table in model_tables:
        label = f"model table {table.get('name', '')!r}"
        add(f"{label} key_column", table.get("key_column"))
        add(f"{label} date_column", table.get("date_column"))
        sort_by = table.get("column_sort_by", {})
        for category, sort_column in (sort_by.items() if isinstance(sort_by, dict) else []):
            add(f"{label} column_sort_by category", category)
            add(f"{label} column_sort_by sort column", sort_column)
        group_by = table.get("group_by_columns", {})
        for grouped, related in (group_by.items() if isinstance(group_by, dict) else []):
            add(f"{label} group_by_columns key", grouped)
            for column in (related if isinstance(related, list) else []):
                add(f"{label} group_by_columns listed column", column)

    # Bookkeeping maps keyed by column name: the remap functions update these.
    for table in model_tables:
        label = f"model table {table.get('name', '')!r}"
        for key in ("column_types", "column_summarizations"):
            mapping = table.get(key, {})
            for column in (mapping if isinstance(mapping, dict) else {}):
                add(f"{label} {key}", column, REMAP)
        for key in ("hidden_columns", "hiddenColumns"):
            listed = table.get(key)
            for column in (listed if isinstance(listed, list) else []):
                add(f"{label} {key}", column, REMAP)
    for source in _store_sources(project, ids):
        store = source.get("store")
        mapping = store.get("column_types") if isinstance(store, dict) else None
        for column in (mapping if isinstance(mapping, dict) else {}):
            add(f"data source {source.get('id')!r} store.column_types", column, REMAP)
    return found


def find_column_references(
    project: dict[str, Any],
    table_id: str,
    columns: Iterable[str],
    *,
    kinds: Collection[str] = (BLOCKING, REMAP),
) -> list[Reference]:
    """Return every place in the project that names one of ``columns`` of table ``table_id``.

    Names compare without case. A column that shares only a prefix with a name is not a match.
    Each Reference has kind "blocking" or "remap"; ``kinds`` filters them. Expressions are read
    with the controller's rule: a column with no table counts for this table in measures, and in
    this table's own calculated columns; an expression that cannot be parsed is searched as text.
    """
    return [ref for ref in _all_references(project, table_id, columns) if ref.kind in kinds]


def blocking_references(project: dict[str, Any], table_id: str, columns: Iterable[str]) -> list[Reference]:
    return find_column_references(project, table_id, columns, kinds=(BLOCKING,))


# --------------------------------------------------------------------------- remap

def _require_unused(project: dict[str, Any], table_id: str, columns: Sequence[str]) -> None:
    blocking = blocking_references(project, table_id, columns)
    if blocking:
        first = blocking[0]
        raise DerivedStateError(
            f"{first.detail[0].upper()}{first.detail[1:]} is still used by {first.location}."
        )


def _bookkeeping_holders(project: dict[str, Any], table_id: str) -> list[dict[str, Any]]:
    ids, _, model_tables = _table_scope(project, table_id)
    holders = list(model_tables)
    for source in _store_sources(project, ids):
        if isinstance(source.get("store"), dict):
            holders.append(source["store"])
    return holders


def remap_after_remove(project: dict[str, Any], table_id: str, removed: Iterable[str]) -> dict[str, Any]:
    """Return a copy of the project without the removed columns in the bookkeeping maps.

    Raises DerivedStateError, naming the first location, when a blocking reference exists.
    """
    removed = [str(column) for column in removed]
    _require_unused(project, table_id, removed)
    gone = {column.casefold() for column in removed}
    result = deepcopy(project)
    for holder in _bookkeeping_holders(result, table_id):
        for key in ("column_types", "column_summarizations"):
            mapping = holder.get(key)
            if isinstance(mapping, dict):
                for column in [c for c in mapping if str(c).casefold() in gone]:
                    del mapping[column]
        for key in ("hidden_columns", "hiddenColumns"):
            listed = holder.get(key)
            if isinstance(listed, list):
                holder[key] = [c for c in listed if str(c).casefold() not in gone]
    return result


def _known_columns(project: dict[str, Any], table_id: str) -> list[str]:
    ids, _, model_tables = _table_scope(project, table_id)
    names: list[str] = []
    for source in _store_sources(project, ids):
        store = source.get("store")
        if isinstance(store, dict):
            names.extend(str(h) for h in store.get("headers", []))
            if isinstance(store.get("column_types"), dict):
                names.extend(str(c) for c in store["column_types"])
    for table in model_tables:
        if isinstance(table.get("column_types"), dict):
            names.extend(str(c) for c in table["column_types"])
        for calc in table.get("calculated_columns", []) or []:
            if isinstance(calc, dict) and calc.get("name"):
                names.append(str(calc["name"]))
    return names


def remap_after_rename(project: dict[str, Any], table_id: str, old: str, new: str) -> dict[str, Any]:
    """Return a copy of the project with ``old`` renamed to ``new`` in the bookkeeping maps.

    Raises DerivedStateError when a blocking reference to ``old`` exists (naming the first
    location) or when ``new`` equals another column of the table under ASCII case folding.
    """
    if not isinstance(new, str) or not new.strip():
        raise DerivedStateError("The new column name must not be empty.")
    new = new.strip()
    _require_unused(project, table_id, [old])
    old_fold = _ascii_fold(str(old))
    new_fold = _ascii_fold(new)
    if new_fold != old_fold:
        for name in _known_columns(project, table_id):
            if _ascii_fold(name) == new_fold:
                raise DerivedStateError(
                    f"The name {new!r} is already used by column {name!r} (names that differ only by letter case are the same name)."
                )
    old_key = str(old).casefold()
    result = deepcopy(project)
    for holder in _bookkeeping_holders(result, table_id):
        for key in ("column_types", "column_summarizations"):
            mapping = holder.get(key)
            if isinstance(mapping, dict):
                holder[key] = {
                    (new if str(column).casefold() == old_key else column): value
                    for column, value in mapping.items()
                }
        for key in ("hidden_columns", "hiddenColumns"):
            listed = holder.get(key)
            if isinstance(listed, list):
                holder[key] = [new if str(c).casefold() == old_key else c for c in listed]
    return result
