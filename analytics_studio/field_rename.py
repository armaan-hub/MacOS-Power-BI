"""UX10.3: rename a model column or a DAX measure and every saved reference to it (pure functions on the project dict).

Holders of a column name: relationships (from/to column), measure and calculated column DAX, the model table's type,
format, summarization, sort-by, group-by, key, date and hidden-column settings, visual field wells (text or
{table_id, column}), field_aggregations, conditional_formats (key and "field"), sort_field, and every
{table_id, column} item of the report (report / page / visual filters, Top N order_by, drill-through fields, bookmarks).
Holders of a measure name: other DAX, field wells, field_aggregations, conditional_formats, sort_field.
"""

from __future__ import annotations

from typing import Any

from analytics_studio.measures import _TOKEN_PATTERN, _comment_end, _qualified_column_start, MeasureError


class FieldRenameError(ValueError):
    """The rename is refused; the text says why."""


def _bare(token: str) -> str:
    return token.strip()[1:-1].replace("]]", "]")


def rewrite_dax(expression: str, old: str, new: str, *, tables: set[str], unqualified: bool) -> str:
    """Rename [old] in one DAX text: Table[old] when the table (casefold) is in ``tables``, a bare [old] when
    ``unqualified``. A text constant "old" beside such a use could name an extension column, so that is refused."""
    old_fold = old.casefold()
    escaped = "[" + new.replace("]", "]]") + "]"
    output: list[str] = []
    position, changed, quoted = 0, False, False
    while position < len(expression):
        try:
            comment_end = _comment_end(expression, position)
        except MeasureError:
            comment_end = len(expression)
        if comment_end is not None:
            output.append(expression[position:comment_end])
            position = comment_end
            continue
        match = _TOKEN_PATTERN.match(expression, position)
        if match is None:
            output.append(expression[position])
            position += 1
            continue
        token, kind = match.group(), match.lastgroup
        if kind == "table_ref":
            at = _qualified_column_start(token)
            table = token[:at].strip()
            if table.startswith("'"):
                table = table[1:-1].replace("''", "'")
            if table.casefold() in tables and _bare(token[at:]).casefold() == old_fold:
                token, changed = token[:at] + escaped, True
        elif kind == "ref" and unqualified and _bare(token).casefold() == old_fold:
            token, changed = escaped, True
        elif kind == "string" and token[1:-1].strip("[]").casefold() == old_fold:
            quoted = True
        output.append(token)
        position = match.end()
    if changed and quoted:
        raise FieldRenameError(f'a formula also uses the text "{old}", which may name a column of its own')
    return "".join(output) if changed else expression


def _bare_use_and_tables(expression: str, old: str, known: set[str]) -> tuple[bool, set[str]]:
    """(the text has a bare [old], the model tables (casefold) it names) for one DAX text."""
    position, bare, named = 0, False, set()
    while position < len(expression):
        try:
            comment_end = _comment_end(expression, position)
        except MeasureError:
            comment_end = len(expression)
        if comment_end is not None:
            position = comment_end
            continue
        match = _TOKEN_PATTERN.match(expression, position)
        if match is None:
            position += 1
            continue
        token, kind = match.group(), match.lastgroup
        if kind in {"table_ref", "table_name", "identifier"}:
            table = token[:_qualified_column_start(token)].strip() if kind == "table_ref" else token
            if table.startswith("'"):
                table = table[1:-1].replace("''", "'")
            if table.casefold() in known:
                named.add(table.casefold())
        elif kind == "ref" and _bare(token).casefold() == old.casefold():
            bare = True
        position = match.end()
    return bare, named


_ITERATORS = frozenset({
    "sumx", "averagex", "minx", "maxx", "countx", "countax", "productx", "medianx", "filter", "addcolumns",
    "selectcolumns", "concatenatex", "rankx", "generate", "generateall", "topn", "summarize", "groupby",
    "firstnonblank", "lastnonblank", "firstnonblankvalue", "lastnonblankvalue",
})


def _bare_bound_elsewhere(expression: str, old: str, sharing: set[str]) -> bool:
    """True when every bare [old] has, as its INNERMOST row context, an iterator over a table (casefold, in ``sharing``)
    that has its own ``old``, so it cannot mean the renamed column. An inner iterator over any other or unknown table
    (a filter over the renamed table, VALUES(...)) decides, even inside an outer iterator over a sharing table."""
    calls: list[list[Any]] = []  # per open parenthesis: [function, the table it iterates, inside a later argument]
    position, previous, pending = 0, "", ""
    while position < len(expression):
        try:
            comment_end = _comment_end(expression, position)
        except MeasureError:
            comment_end = len(expression)
        if comment_end is not None:
            position = comment_end
            continue
        match = _TOKEN_PATTERN.match(expression, position)
        if match is None:
            position += 1
            continue
        token, kind = match.group(), match.lastgroup
        position = match.end()
        first = pending  # the table name just after "(": it counts only when "," follows it
        pending = ""
        if token == "(":
            calls.append([previous.casefold(), "", False])
        elif token == ")" and calls:
            calls.pop()
        elif token == "," and calls:
            if not calls[-1][2]:
                calls[-1][1:] = [first, True]
        elif kind in {"identifier", "table_name"} and previous == "(":
            pending = (token[1:-1].replace("''", "'") if kind == "table_name" else token).casefold()
        elif kind == "ref" and _bare(token).casefold() == old.casefold():
            inner = next((call for call in reversed(calls) if call[0] in _ITERATORS and call[2]), None)
            if inner is None or inner[1] not in sharing:
                return False
        previous = token
    return True


def _rewrite_formula(expression: str, old: str, new: str, *, where: str, table_name: str, own: bool,
                     known: set[str], sharing: set[str], bare_is_column: bool) -> str:
    """rewrite_dax for a column, refusing when what a bare [old] binds to cannot be told from the text.

    ``own``: the formula is homed on the renamed table. ``sharing``: other tables that have a column ``old``."""
    bare, named = _bare_use_and_tables(expression, old, known)
    renamed = table_name.casefold()
    if bare and bare_is_column and (
            named & sharing if own else renamed in named and not _bare_bound_elsewhere(expression, old, sharing)):
        written = table_name if table_name.replace("_", "a").isalnum() else "'" + table_name.replace("'", "''") + "'"
        raise FieldRenameError(
            f"{where} uses [{old}] without its table name, so it is not clear which column it means. "
            f"Write {written}[{old}] (or the other table's name) in it first"
        )
    return rewrite_dax(expression, old, new, tables={renamed}, unqualified=own and bare_is_column)


def _same(value: Any, old: str) -> bool:
    return isinstance(value, str) and value.casefold() == old.casefold()


def _move_key(mapping: Any, old: str, new: str) -> Any:
    if not isinstance(mapping, dict):
        return mapping
    return {(new if _same(key, old) else key): value for key, value in mapping.items()}


def _rename_in_visual(visual: dict[str, Any], old: str, new: str) -> None:
    """The name-keyed settings of one visual that shows the renamed field."""
    for key in ("field_aggregations", "conditional_formats"):
        if key in visual:
            visual[key] = _move_key(visual[key], old, new)
    for rules in (visual.get("conditional_formats") or {}).values():
        for rule in rules.values() if isinstance(rules, dict) else []:
            if isinstance(rule, dict) and _same(rule.get("field"), old):
                rule["field"] = new
    if _same(visual.get("sort_field"), old):
        visual["sort_field"] = new


def _visuals(project: dict[str, Any]):
    for page in project.get("report", {}).get("pages", []):
        yield from page.get("visuals", [])


def _walk_column_items(node: Any, table_id: str, old: str, new: str) -> None:
    if isinstance(node, dict):
        if str(node.get("table_id", "")) == table_id and _same(node.get("column"), old):
            node["column"] = new
        for value in node.values():
            _walk_column_items(value, table_id, old, new)
    elif isinstance(node, list):
        for value in node:
            _walk_column_items(value, table_id, old, new)


def rename_column(project: dict[str, Any], table_id: str, table_name: str, old: str, new: str, *,
                  known_tables: set[str] = frozenset(), sharing_tables: set[str] = frozenset()) -> None:
    """Rewrite ``project`` in place for column ``old`` of one table becoming ``new`` (the query step is the caller's).

    ``known_tables``: the model's table names; ``sharing_tables``: the other ones with a column ``old`` (casefold)."""
    model = project.get("model", {})
    known = set(known_tables) | {table_name.casefold()}
    sharing = set(sharing_tables)
    measure_names = {str(item.get("name", "")).casefold() for item in model.get("measures", [])}
    bare_is_column = old.casefold() not in measure_names

    for visual in _visuals(project):
        bound = str(visual.get("table_id", "")) or table_id
        shows = False
        for wells in visual.get("fields", {}).values():
            for index, item in enumerate(wells):
                if isinstance(item, str) and bound == table_id and _same(item, old):
                    wells[index], shows = new, True
                elif isinstance(item, dict) and str(item.get("table_id", bound)) == table_id and _same(item.get("column"), old):
                    item["column"], shows = new, True
        if shows or bound == table_id:
            _rename_in_visual(visual, old, new)
    _walk_column_items(project.get("report", {}), table_id, old, new)

    for relationship in model.get("relationships", []):
        for side in ("from", "to"):
            if str(relationship.get(f"{side}_table_id", "")) == table_id and _same(relationship.get(f"{side}_column"), old):
                relationship[f"{side}_column"] = new
                label = relationship.get(side)
                if isinstance(label, str) and "[" in label:
                    relationship[side] = f"{label[:label.index('[')]}[{new}]"

    scope = {"table_name": table_name, "known": known, "sharing": sharing, "bare_is_column": bare_is_column}
    for measure in model.get("measures", []):
        own = str(measure.get("home_table_id", "")) == table_id
        for key, value in list(measure.items()):
            if "expression" in key and isinstance(value, str):
                measure[key] = _rewrite_formula(
                    value, old, new, where=f'the measure "{measure.get('name')}"', own=own, **scope,
                )
    for table in model.get("tables", []):
        own = str(table.get("id", "")) == table_id
        for column in table.get("calculated_columns", []) or []:
            column["expression"] = _rewrite_formula(
                column["expression"], old, new, where=f'the calculated column "{column.get('name')}"', own=own, **scope,
            )
        if not own:
            continue
        for key in ("column_types", "column_summarizations", "column_formats"):
            if key in table:
                table[key] = _move_key(table[key], old, new)
        for key in ("column_sort_by", "group_by_columns"):
            if key in table:
                table[key] = {
                    name: ([new if _same(item, old) else item for item in value] if isinstance(value, list)
                           else new if _same(value, old) else value)
                    for name, value in _move_key(table[key], old, new).items()
                }
        for key in ("key_column", "date_column"):
            if _same(table.get(key), old):
                table[key] = new
        for key in ("hidden_columns", "hiddenColumns"):
            if isinstance(table.get(key), list):
                table[key] = [new if _same(item, old) else item for item in table[key]]


def rename_measure(project: dict[str, Any], old: str, new: str, prefix: str) -> None:
    """Rewrite ``project`` in place for measure ``old`` becoming ``new``. ``prefix`` marks a measure in a field well."""
    model = project.get("model", {})
    tables = {str(item.get("name", "")).casefold() for item in model.get("tables", [])}
    for measure in model.get("measures", []):
        if _same(measure.get("name"), old):
            measure["name"] = new
        for key, value in list(measure.items()):
            if "expression" in key and isinstance(value, str):
                measure[key] = rewrite_dax(value, old, new, tables=tables, unqualified=True)
    for table in model.get("tables", []):
        for column in table.get("calculated_columns", []) or []:
            column["expression"] = rewrite_dax(column["expression"], old, new, tables=tables, unqualified=True)
    old_binding, new_binding = prefix + old, prefix + new

    def rebind(node: Any) -> Any:
        if _same(node, old_binding):
            return new_binding
        if isinstance(node, dict):
            return {(new_binding if _same(key, old_binding) else key): rebind(value) for key, value in node.items()}
        if isinstance(node, list):
            return [rebind(value) for value in node]
        return node

    for visual in _visuals(project):
        shows = any(_same(item.get("column") if isinstance(item, dict) else item, old_binding)
                    for wells in visual.get("fields", {}).values() for item in wells)
        rebound = rebind(visual)
        rebound["title"] = visual.get("title")  # a title is the person's text, never a reference
        visual.clear()
        visual.update(rebound)
        if shows:
            _rename_in_visual(visual, old, new)
    report = project.get("report", {})
    for key in ("bookmarks",):
        if key in report:
            report[key] = rebind(report[key])
