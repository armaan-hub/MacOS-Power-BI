"""UX11.4: a large table related to small tables (a star), answered through a wide copy.

The one-table planner stays as it is. When the model is one store table (the fact) plus small in-memory tables, each
related to the fact by one active many-to-one single-direction relationship, the store holds a wide table: the fact's
columns (and its row order column) plus the columns of the related small tables, joined on the key. The route then
sees one table. The fact's rows are never read into Python: only its distinct key values are.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Mapping

from analytics_studio.power_query_values import cell_to_text, is_cell_error
from analytics_studio.relationships import _relationship_value_key, relationship_filter_directions
from analytics_studio.store.base import StoreError

REASON_TWO_LARGE = "Two large tables cannot be combined yet."
REASON_UNRELATED = "Every other table must be related directly to the large table before reports can use it."
REASON_MANY_TO_MANY = "A many-to-many relationship is not available beside a large table yet."
REASON_ONE_TO_ONE = "A one-to-one relationship is not available beside a large table yet."
REASON_INACTIVE = "An inactive relationship is not available beside a large table yet."
REASON_DIRECTION = (
    "Beside a large table a relationship must filter in one direction only, from the small table to the large table."
)
REASON_CHAIN = "A chain of tables is not available beside a large table yet: relate each small table to the large table."
REASON_SECOND_LINK = "A small table can have only one relationship to the large table for now."
class DuplicateKeyError(StoreError):
    """The one side holds a key twice: nothing is joined, so no number comes from the first match."""

    def __init__(self, link: "Link", value: Any) -> None:
        super().__init__(f"duplicate key {value!r} in {link.column}")
        self.link, self.value = link, value


_INVISIBLE = "\u2063"  # keeps a small table's column apart from a same-named one; the user sees the usual label


@dataclass(frozen=True)
class Link:
    table_id: str  # the small table
    fact_column: str
    column: str  # the key in the small table


@dataclass
class WideTable:
    """What the fact candidate carries while the wide copy is valid (`candidate.wide`)."""

    name: str
    columns: dict[tuple[str, str], str]  # (small table id, column) -> column of the wide table
    column_types: dict[str, str]  # the added columns only


def _tables(project: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [t for t in (project.get("model", {}) or {}).get("tables", []) if isinstance(t, Mapping)]


def _source_id(table: Mapping[str, Any]) -> str:
    return str(table.get("source_id") or table.get("id") or "")


def analyze(
    tables: list[Mapping[str, Any]], relationships: list[Any], store_source_ids: set[str], *, complete: bool = True
) -> tuple[Mapping[str, Any] | None, list[Link], str]:
    """(fact table, links, "") for a star, else (None, [], reason). `complete` False lets a small table stay unrelated
    (the relationship dialog builds the star one link at a time)."""
    stores = [t for t in tables if _source_id(t) in store_source_ids]
    if len(stores) != 1:
        return None, [], REASON_TWO_LARGE
    fact = stores[0]
    fact_id = str(fact.get("id") or fact.get("source_id") or "")
    links: list[Link] = []
    for item in relationships:
        if not isinstance(item, Mapping):
            continue
        ends = (str(item.get("from_table_id", "")), str(item.get("to_table_id", "")))
        cardinality = str(item.get("cardinality", ""))
        if fact_id not in ends:
            return None, [], REASON_CHAIN
        if not item.get("is_active", True):
            return None, [], REASON_INACTIVE
        if cardinality == "many_to_many":
            return None, [], REASON_MANY_TO_MANY
        if cardinality == "one_to_one":
            return None, [], REASON_ONE_TO_ONE
        fact_is_from = ends[0] == fact_id
        if cardinality != ("many_to_one" if fact_is_from else "one_to_many"):
            return None, [], REASON_DIRECTION
        if relationship_filter_directions(dict(item)) != (("to_from",) if fact_is_from else ("from_to",)):
            return None, [], REASON_DIRECTION
        small_id = ends[1] if fact_is_from else ends[0]
        if any(link.table_id == small_id for link in links):
            return None, [], REASON_SECOND_LINK
        links.append(Link(
            small_id,
            str(item.get("from_column" if fact_is_from else "to_column", "")),
            str(item.get("to_column" if fact_is_from else "from_column", "")),
        ))
    if complete:
        related = {link.table_id for link in links}
        for table in tables:
            if table is not fact and str(table.get("id") or table.get("source_id") or "") not in related:
                return None, [], REASON_UNRELATED
    return fact, links, ""


def view(project: Mapping[str, Any], candidates: Mapping[str, Any] | None) -> tuple[Any, Mapping[str, Any] | None]:
    """The project and candidates as the one-table planner sees them; unchanged when there is no valid wide copy."""
    if candidates is None:
        return project, candidates
    stores = {str(k) for k, c in candidates.items() if getattr(c, "is_store_backed", False)}
    if len(stores) != 1:
        return project, candidates
    source_id = next(iter(stores))
    candidate = candidates[source_id]
    wide = getattr(candidate, "wide", None)
    if wide is None:
        return project, candidates
    model = project.get("model", {})
    fact, links, _reason = analyze(_tables(project), list(model.get("relationships") or []), stores)
    if fact is None or not links:
        return project, candidates
    merged = dict(fact)
    merged["column_types"] = {**dict(fact.get("column_types", {})), **wide.column_types}
    merged["wide_columns"] = list(wide.column_types)  # not the fact's own: a measure must not name them
    seen = SimpleNamespace(is_store_backed=True, store_table=wide.name, kind=getattr(candidate, "kind", ""))
    return (
        {**project, "model": {**model, "tables": [merged], "relationships": []}},
        {source_id: seen},
    )


def _typed(value: Any, column_type: str) -> tuple[Any, str]:
    """(value as the store takes it, store type) of one cell of a small table. Blank is NULL."""
    kinds = {"whole_number": "whole", "decimal_number": "decimal", "boolean": "boolean", "datetime": "datetime"}
    kind = kinds.get(column_type, "text")
    if value is None or is_cell_error(value):
        return None, kind
    if kind == "text":
        return (value if isinstance(value, str) else cell_to_text(value)), kind
    if isinstance(value, str) and not value.strip():
        return None, kind
    try:
        if kind == "whole":
            return int(Decimal(cell_to_text(value))), kind
        if kind == "decimal":
            return float(Decimal(cell_to_text(value))), kind
        if kind == "boolean":
            return (value if isinstance(value, bool) else str(value).strip().casefold() == "true"), kind
        return (value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip())), kind
    except (ArithmeticError, ValueError) as exc:
        raise StoreError(f"A value of a {column_type.replace('_', ' ')} column could not be read: {value!r}.") from exc


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def build(
    store: Any,
    fact_table: str,
    fact_types: Mapping[str, str],
    links: list[Link],
    small: Mapping[str, tuple[list[str], list[Mapping[str, Any]], Mapping[str, str]]],
    name: str,
    *,
    cancel_event: Any = None,
) -> WideTable:
    """Create table `name`: the fact joined to the small tables. `small` is {table id: (headers, rows, column types)}."""
    fact_columns = [column for column, _type in store.columns(fact_table)]
    used = {column.casefold() for column in fact_columns}
    selected = [f"f.{_quoted(column)} AS {_quoted(column)}" for column in fact_columns]
    joins: list[str] = []
    columns: dict[tuple[str, str], str] = {}
    column_types: dict[str, str] = {}
    headers_out = list(fact_columns)
    maps: list[str] = []
    try:
        for index, link in enumerate(links):
            headers, rows, types = small[link.table_id]
            key_type = str(types.get(link.column, "text"))
            fact_type = str(fact_types.get(link.fact_column, "text"))
            by_key: dict[tuple[str, Any], Mapping[str, Any]] = {}
            for row in rows:
                key = _relationship_value_key(row.get(link.column), key_type)
                if key[0] not in {"null", "empty"}:
                    if key in by_key:
                        raise DuplicateKeyError(link, row.get(link.column))
                    by_key[key] = row
            # one row of the map per distinct key value of the fact that has a partner: the join is then exact
            found = store.execute(
                f"SELECT DISTINCT {_quoted(link.fact_column)} FROM {_quoted(fact_table)} "
                f"WHERE {_quoted(link.fact_column)} IS NOT NULL"
            )
            pairs = []
            for (value,) in found:
                key = _relationship_value_key(value, fact_type)
                if key[0] not in {"null", "empty"} and key in by_key:
                    pairs.append((value, by_key[key]))
            physical_key = dict(store.columns(fact_table))[link.fact_column]
            spec = [("__k", physical_key)]
            for position, header in enumerate(headers):
                spec.append((f"c{position}", _typed(None, str(types.get(header, "text")))[1]))
            map_name = f"src_widemap_{name}_{index}"
            if store.has_table(map_name):
                store.drop_table(map_name)
            store.create_table(map_name, spec)
            maps.append(map_name)
            store.append_rows(map_name, [
                (value, *(_typed(row.get(header), str(types.get(header, "text")))[0] for header in headers))
                for value, row in pairs
            ])
            alias = f"m{index}"
            joins.append(
                f"LEFT JOIN {_quoted(map_name)} {alias} ON f.{_quoted(link.fact_column)} = {alias}.{_quoted('__k')}"
            )
            for position, header in enumerate(headers):
                wide_name = header
                while wide_name.casefold() in used:
                    wide_name += _INVISIBLE
                used.add(wide_name.casefold())
                selected.append(f"{alias}.{_quoted(f'c{position}')} AS {_quoted(wide_name)}")
                headers_out.append(wide_name)
                columns[(link.table_id, header)] = wide_name
                column_types[wide_name] = str(types.get(header, "text"))
        selected.append('f."__rn" AS "__rn"')
        store.create_table_as_select(
            name,
            f"SELECT {', '.join(selected)} FROM {_quoted(fact_table)} f {' '.join(joins)}",
            expected_headers=headers_out,
            cancel_event=cancel_event,
        )
    finally:
        for map_name in maps:
            try:
                store.drop_table(map_name)
            except StoreError:
                pass
    return WideTable(name, columns, column_types)
