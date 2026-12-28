"""Power Query ``Table.*`` functions, the ``#table`` literal, table item and column access, ``Table.Type``,
``Type.TableSchema``, JoinKind, Splitter and Combiner (Task 107, m-table-97).

A table is ``V.Table(columns, rows)``: columns are ``(name, kind)`` pairs (kind "any", "number" or "text" here) and
rows are tuples of cells (values or Thunks). Cells stay lazy where a function keeps them lazy and are forced where a
function reads them.

Every answer is computed from the arguments. Messages are copied from the spec; a message pattern is generalised
only where the spec shows it (a column that is not in the table). A case whose answer is not measured raises
``_unsupported``: an explicit ERR, never a guessed value.
"""

from __future__ import annotations

import base64
import copy
import datetime as _dt
import functools
import math
from functools import cmp_to_key
from typing import Callable, Optional

from . import ast as A
from . import column_types
from . import budget as B
from . import join_order as J
from . import values as V
from .canonical import duration_text, number_text, to_canonical
from .live_source_names import is_gap_message
from .list_fns import _average, _hash_key, _order, _standard_deviation, compare, last_n_count
from .record_fns import MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL, _exists, _missing, _missing_option
from .return_types import RETURN_TYPES
from .text import _ALL, _FIRST, _fold, _occurrence, _units
from .values import MError, MValue

_JOIN_INNER, _JOIN_LEFT_OUTER, _JOIN_RIGHT_OUTER, _JOIN_FULL_OUTER = 0, 1, 2, 3
_JOIN_LEFT_ANTI, _JOIN_RIGHT_ANTI, _JOIN_LEFT_SEMI, _JOIN_RIGHT_SEMI = 4, 5, 6, 7
_GROUP_LOCAL, _GROUP_GLOBAL = 0, 1


# ---- helpers ----------------------------------------------------------------

# Names of measured key-propagating functions (plus AddKey/ReplaceKeys)
_MEASURED_KEY_PROPAGATORS = {
    "_sort",
    "_select_rows",
    "_rename_columns",
    "_remove_columns",
    "_add_column",
    "_add_key",
    "_replace_keys",
    "_buffer",
    "_first_n",
    "_distinct",
    "_remove_first_n",
    "_transform_column_types",
    "_reorder_columns",
    "_combine",
    "_group",
    "_range",
    "_duplicate_column",
    "_add_index_column",
    "_fill_down",
    "_fill_up",
    "_remove_rows",
    "_select_columns",
    "_transform_columns",
    "_replace_value_table",
}


def _carries_keys(val: MValue) -> bool:
    if isinstance(val, V.Table):
        return bool(val.keys or val.keys_unmeasured)
    if isinstance(val, V.List):
        for item in val.items:
            # Don't force thunks to check keys unless it's already computed
            actual = item._value if isinstance(item, V.Thunk) and getattr(item, '_computed', False) else item
            if not isinstance(actual, V.Thunk) and _carries_keys(actual):
                return True
        return False
    if isinstance(val, V.Record):
        for _, item in val.fields:
            actual = item._value if isinstance(item, V.Thunk) and getattr(item, '_computed', False) else item
            if not isinstance(actual, V.Thunk) and _carries_keys(actual):
                return True
        return False
    return False


def _mark_unmeasured(val: MValue) -> MValue:
    if isinstance(val, V.Table):
        import dataclasses
        return dataclasses.replace(val, keys_unmeasured=True)
    # FIX27: the items are marked when they are read, never forced here (an error cell stays that cell's error)
    if isinstance(val, V.List) and not isinstance(val.items, tuple):
        return val  # FIX37b-2: a deferred list (error past its readable prefix) is not enumerated here
    if isinstance(val, V.List):
        return V.List(tuple(V.Thunk(lambda item=item: _mark_unmeasured(V.force(item))) for item in val.items),
                      val.meta, val.literal, val.item_kind)
    if isinstance(val, V.Record):
        return V.Record(tuple((name, V.Thunk(lambda item=item: _mark_unmeasured(V.force(item))))
                              for name, item in val.fields), val.meta)
    return val


def _native(params: tuple, fn: Callable[..., MValue], return_type: Optional[V.TypeValue] = None) -> V.Function:
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> MValue:
        if fn is _table_literal:
            args = [V.force(bound[0]), _literal_rows(bound[1])]
        else:
            args = [V.force(item) for item in bound]
        result = fn(*args)
        # Central key propagation check
        # If any Table argument carries keys (or keys_unmeasured) directly or nested,
        # and fn is not one of the 5 measured propagators, mark returned Table(s) keys_unmeasured.
        fn_name = getattr(fn, "__name__", "")
        if fn_name not in _MEASURED_KEY_PROPAGATORS:
            if any(_carries_keys(a) for a in args):
                result = _mark_unmeasured(result)
        # JOIN1 central sort-tag propagation: the unbuffered result of Table.Sort taints the tables derived from it
        # until a step that removes the effect (_SORT_TAG_CLEARERS). Table.Sort itself sets its own tag.
        tagged_args = [a for a in args if isinstance(a, V.Table) and a.expand_order is not None]
        if tagged_args and fn_name not in _EXPAND_CONSUMERS:
            tag = tagged_args[0].expand_order
            if fn_name in _EXPAND_CLEARERS:
                result = _set_expand_tag(result, None)
            elif fn_name in _EXPAND_KEEPERS and isinstance(result, V.Table) \
                    and not tag.refuse and len(result.rows) == len(tagged_args[0].rows):
                result = _set_expand_tag(result, tag)
            else:
                result = _set_expand_tag(result, _REFUSED_EXPAND)
        if fn_name in _SORT_TAG_CLEARERS:
            result = _set_sort_tag(result, None)
        elif fn_name not in _SORT_TAG_JOINS and fn_name != "_sort" and any(_has_sort_tag(a) for a in args):
            result = _set_sort_tag(result, True)
        if fn_name not in _PEND_CONSUMERS:  # SORT2: a pending Table.Sort is carried through this step
            result = _propagate_pend(fn, fn_name, args, result)
        result = _carry_sort_dropped(fn_name, args, result)  # FIX3a: a dropped sort key stays dropped (see _pivot)
        result = _top_propagate(fn_name, args, result)
        return result

    return V.Function(specs, invoke, return_type)


def _has_sort_dropped(val) -> bool:
    """A table marked sort_dropped (FIX3a), or a list holding one."""
    if isinstance(val, V.Table):
        return val.sort_dropped
    if isinstance(val, V.List):  # FIX37: an item that raises is not a table here (the table step does not read it)
        return any(_has_sort_dropped(_quiet_force(item)) for item in val.items)
    return False


def _quiet_force(item):
    """FIX37: the item's value, or None when reading it raises (a table step does not raise for a lazy item)."""
    try:
        return V.force(item)
    except MError:
        return None


def _carry_sort_dropped(fn_name: str, args: tuple, result):
    """FIX3a (Power BI answer check 2026-12-08, pivot_ord_id and the reviewer's chains): a table marked sort_dropped
    (a pending Table.Sort whose key a projection removed) keeps the mark through every later table step, so a
    Table.Pivot anywhere after it still raises the explicit gap. Table.Buffer applies the sort physically, which is
    the measured Buffer(Sort) rule: its result is not marked, and the sorted order is the base."""
    import dataclasses
    if not isinstance(result, V.Table):
        return result
    if fn_name == "_buffer":
        return dataclasses.replace(result, sort_dropped=False) if result.sort_dropped else result
    if result.sort_dropped or not any(_has_sort_dropped(a) for a in args):
        return result
    return dataclasses.replace(result, sort_dropped=True)


# JOIN1: steps that remove the sort-before-join effect (measured: Buffer, FromRows(ToRows), ReverseRows, LastN,
# RemoveLastN, RemoveRows, FromRecords(TransformRows)); the function names of the engine's implementations
_SORT_TAG_JOINS = frozenset({"_join", "_join_algorithm", "_nested_join", "_nested_join_checked"})  # own refusal/order
_SORT_TAG_CLEARERS = frozenset({"_buffer", "_from_rows", "_reverse_rows", "_last_n", "_remove_last_n",
                                "_remove_rows", "_from_records"})


def _has_sort_tag(val) -> bool:
    """A tagged table, or a list holding one (already evaluated items only, like _carries_keys)."""
    if isinstance(val, V.Table):
        return val.sort_tag is not None
    if isinstance(val, V.List):  # FIX37: an item that raises is not a table here
        return any(_has_sort_tag(_quiet_force(item)) for item in val.items)
    return False


class _ExpandTag:
    """JOIN1 (LIM-step): the expanded order of a Table.NestedJoin result. order = (row, nested position or None) in
    the join's own order, static = the declared kinds of the nested columns, cells = the nested cell of each row (its
    identity finds the column after keeper steps). refuse: a step whose effect on the order is not measured."""

    __slots__ = ("order", "static", "cells", "refuse")

    def __init__(self, order: tuple, static: tuple, cells: tuple, refuse: bool) -> None:
        self.order, self.static, self.cells, self.refuse = order, static, cells, refuse


_REFUSED_EXPAND = _ExpandTag((), (), (), True)
# steps that keep every row in place (Power BI keeps the join's order through them, measured): the tag moves with them
_EXPAND_KEEPERS = frozenset({"_select_rows", "_rename_columns", "_remove_columns", "_reorder_columns", "_add_column",
                             "_transform_column_types"})
_EXPAND_CLEARERS = frozenset({"_buffer"})  # Table.Buffer: the expansion takes the left order (measured)
_EXPAND_CONSUMERS = frozenset({"_join", "_join_algorithm", "_nested_join", "_nested_join_checked",
                               "_expand_table_column"})  # they build their own tables


def _tag_column(t: V.Table, tag: _ExpandTag):
    """The column whose cells are the tag's nested cells, row by row (None when the rows no longer match)."""
    if len(t.rows) != len(tag.cells):
        return None
    for j in range(len(t.columns)):
        if all(row[j] is cell for row, cell in zip(t.rows, tag.cells)):
            return j
    return None


def _set_expand_tag(val: MValue, tag) -> MValue:
    if isinstance(val, V.Table):
        import dataclasses
        return dataclasses.replace(val, expand_order=tag)
    return val


def _set_sort_tag(val: MValue, tag) -> MValue:
    if isinstance(val, V.Table):
        import dataclasses
        return dataclasses.replace(val, sort_tag=tag)
    return val


# SORT1: the fused top-N of Power BI (join_order.top_n). A Table.Sort result carries a _TopTag: keys[e] = the sort key
# values of entry e (the rows in the order they entered the sort), ent[k] = the entry of current row k (None = a step
# whose effect on the order is not measured). FirstN(n), Range(0, n) and MaxN/MinN run the heap over the entries in
# table order; a tie in an unmeasured shape is an explicit gap, never another order.
class _TopTag:
    __slots__ = ("keys", "descs", "ent", "cols")

    def __init__(self, keys, descs: tuple, ent, cols: tuple = None) -> None:
        self.keys, self.descs, self.ent, self.cols = keys, descs, ent, cols


# steps that keep every row with its entry (measured): SelectRows, AddColumn, SelectColumns
_TOP_KEEPERS = frozenset({"_select_rows", "_add_column", "_select_columns"})
# implementations that return a plain (R1) table or the consumer itself: no pending top-N after them
_TOP_CLEAR_IMPLS = frozenset({"_buffer", "_remove_first_n", "_last_n", "_first_n", "_range", "_max_n", "_min_n",
                              "_add_rank_column"})


def _kept_entries(in_rows: tuple, out_rows: tuple, ent: tuple):
    """Entries of the output rows of SelectRows (the same row objects, in order), or None when they do not match."""
    kept = []
    j = 0
    for k, row in enumerate(in_rows):
        if j < len(out_rows) and out_rows[j] is row:
            kept.append(ent[k])
            j += 1
    return tuple(kept) if j == len(out_rows) else None


def _top_propagate(fn_name: str, args: list, result):
    import dataclasses
    if not isinstance(result, V.Table) or fn_name == "_sort" or result.top_tag is not None:
        return result
    src = next((a for a in args if isinstance(a, V.Table) and a.top_tag is not None), None)
    if src is None or result is src:
        return result
    tag = src.top_tag
    if fn_name in _TOP_CLEAR_IMPLS:  # plain order after a measured sort; still unmeasured after an unmeasured one
        if tag.ent is None:
            return dataclasses.replace(result, top_tag=_TopTag(tag.keys, tag.descs, None, tag.cols))
        return result
    if fn_name in _TOP_KEEPERS and args and args[0] is src and tag.ent is not None:
        if fn_name == "_select_rows":
            ent = _kept_entries(src.rows, result.rows, tag.ent)
        else:
            ent = tag.ent if len(result.rows) == len(src.rows) else None
        if ent is not None:
            return dataclasses.replace(result, top_tag=_TopTag(tag.keys, tag.descs, ent, tag.cols))
    return dataclasses.replace(result, top_tag=_TopTag(tag.keys, tag.descs, None, tag.cols))


def _unmeasured_after(t: V.Table):
    """The marker of a fused top-N result: its heap order is not a sort order, so a further top-N, Range or Skip
    with tied keys is an explicit gap (no tie, no gap)."""
    return _TopTag(t.top_tag.keys, t.top_tag.descs, None, t.top_tag.cols)


def _guard_unmeasured(t: V.Table) -> None:
    """A row-count step (Skip, Range) on a fused top-N result: its heap order is unmeasured, so tied keys are the gap."""
    tag = t.top_tag
    if tag is not None and tag.ent is None and _keys_tie(tag.keys, _sort_order_cmp(tag.keys, tag.descs)):
        raise _unsupported("first rows of a sort after a step whose order is not measured, with tied keys")


def _keys_tie(keys, cmp) -> bool:
    order = sorted(range(len(keys)), key=cmp_to_key(cmp))
    return any(cmp(a, b) == 0 for a, b in zip(order, order[1:]))


def _top_rows(t: V.Table, count: int):
    """The fused top-N rows of a table with a pending Table.Sort, or None when the table has no pending sort measured
    up to here and no tie (then the plain first rows are the answer). Raises the explicit gap for a tie after an
    unmeasured step."""
    tag = t.top_tag
    cmp = _sort_order_cmp(tag.keys, tag.descs)
    untyped = any(kind == "any" for _, kind in t.columns)
    try:
        if tag.ent is None:
            if _keys_tie(tag.keys, cmp):
                raise _unsupported("first rows of a sort after a step whose order is not measured, with tied keys")
            return None
        position = {entry: k for k, entry in enumerate(tag.ent)}
        top = J.top_n(sorted(tag.ent), count, cmp)
    except MError as e:
        if untyped and "We cannot apply operator <" in str(e):
            raise _unsupported("sort on table with uncomparable values")
        raise
    return [t.rows[position[entry]] for entry in top]


def _unsupported(what: str) -> MError:
    """Not a Power BI answer this engine has measured: an explicit ERR, never a guessed value."""
    return V.generic_error(f"The {what} is not supported by this engine yet.")


# ---- column types -------------------------------------------------------------
#
# A column's kind is a string. "any", "number" and "text" are the plain kinds: Any.Type (nullable), Number.Type and
# Text.Type (not nullable), exactly what ``#table(type table [c = number], ...)`` gives. Every other column type is
# written ``<kind>~<TypeName>~<1 or 0 for nullable>``, for example "text~Text.Type~1" or "number~Int32.Type~1".
# Table.Schema prints the TypeName and IsNullable, the table value prints the kind.

_PRIMITIVES = ("any", "anynonnull", "number", "text", "logical", "date", "time", "datetime", "datetimezone",
               "duration", "binary", "list", "record", "table", "function", "type", "null", "none")
_NUMBER_TYPE_NAMES = ("Number", "Int8", "Int16", "Int32", "Int64", "Byte", "Double", "Decimal", "Currency",
                      "Percentage", "Single")
_PRIMITIVE_TYPE_NAMES = {"any": "Any", "number": "Number", "text": "Text", "logical": "Logical", "date": "Date",
                         "time": "Time", "datetime": "DateTime", "datetimezone": "DateTimeZone",
                         "duration": "Duration", "binary": "Binary", "list": "List", "record": "Record",
                         "table": "Table", "function": "Function", "type": "Type", "null": "Null", "none": "None"}
_KIND_OF_TYPE_NAME = {name + ".Type": kind for kind, name in _PRIMITIVE_TYPE_NAMES.items()}
_KIND_OF_TYPE_NAME.update({name + ".Type": "number" for name in _NUMBER_TYPE_NAMES})
_KIND_OF_TYPE_NAME["Character.Type"] = "text"
_NULLABLE_BY_DEFAULT = ("any", "null")
# FIX3a (Power BI answer check 2026-12-08, b2_list_split): a Table.FromList text splitter gives nullable Text.Type
_TEXT_SPLIT_KIND = "text~Text.Type~1"


def _col(type_name: str, nullable: bool) -> str:
    """The kind string of a column with this Table.Schema TypeName and nullability."""
    base = _KIND_OF_TYPE_NAME.get(type_name)
    if base is None:
        raise _unsupported("column type " + type_name)
    if type_name == _PRIMITIVE_TYPE_NAMES[base] + ".Type" and nullable == (base in _NULLABLE_BY_DEFAULT):
        return base
    return f"{base}~{type_name}~{int(nullable)}"


def _parts(kind: str) -> tuple:
    """(base kind, TypeName, nullable) of a column kind string."""
    if "~" in kind:
        base, type_name, nullable = kind.split("~")
        return base, type_name, nullable == "1"
    return kind, _PRIMITIVE_TYPE_NAMES[kind] + ".Type", kind in _NULLABLE_BY_DEFAULT


def _base(kind: str) -> str:
    return kind.split("~")[0]


def _plain(kind: str) -> str:
    """A kind that the caller's rule was measured with: refuse the richer column types."""
    if "~" in kind:
        raise _unsupported("column of type " + kind.split("~")[1] + " here")
    return kind


class _DeclKind(str):
    """A column kind string that also carries the nested type declared for the column (KIND1). ``decl`` is
    ("table", ((name, kind), ...)) for a declared table type, ("record", ...) for a declared record type, and
    ("item", kind) for a declared list type.
    It is a plain str everywhere else: comparisons, canonical text and every step that copies the columns keep it, and
    a step that builds a new kind (a non-identity TransformColumns, TransformColumnTypes) drops it."""

    def __new__(cls, kind: str, decl: Optional[tuple] = None):
        obj = str.__new__(cls, kind)
        obj.decl = decl
        return obj


def _declared_nested(type_value: MValue) -> Optional[tuple]:
    """The declared nested type of a type value (KIND1): its field kinds for a typed table or record, its item kind for
    a list. A plain ``type table``, ``type list`` or primitive has none."""
    if not isinstance(type_value, V.TypeValue):
        return None
    if type_value.name in ("table", "record") and type_value.fields:
        fields = tuple((name, _type_spec(field_type)) for name, field_type, _optional in type_value.fields)
        return (type_value.name, fields)
    if type_value.name == "list" and type_value.item is not None:
        return ("item", _type_spec(type_value.item))
    return None


def _decl_of(kind: str) -> Optional[tuple]:
    return getattr(kind, "decl", None)


class _ShownKind(str):
    """A column kind of Table.Combine with a columns argument (KIND1 pass 2): ``shown`` is what Table.Schema and the
    answer text report; ``natural`` is the kind the next shape-rebuilding step reveals (measured k13, k15, k16, v21)."""

    def __new__(cls, shown: str, natural: str):
        obj = str.__new__(cls, shown)
        obj.natural = natural
        return obj

    def __getnewargs__(self):  # copy.copy, copy.deepcopy and pickle rebuild it with both arguments
        return (str(self), self.natural)


def _revealed(columns: tuple) -> tuple:
    return tuple((name, getattr(kind, "natural", kind)) for name, kind in columns)


def _reveals_shape(fn):
    """A shape-rebuilding step (AddColumn, Rename, Select/Remove/ReorderColumns, Distinct, Group, TransformColumns,
    TransformColumnTypes): the columns it returns show the natural kinds of a Table.Combine (KIND1 pass 2)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        out = fn(*args, **kwargs)
        if isinstance(out, V.Table) and any(hasattr(kind, "natural") for _name, kind in out.columns):
            out = copy.copy(out)  # no second __post_init__ (LIM1 counts the rows once)
            object.__setattr__(out, "columns", _revealed(out.columns))
        return out

    return wrapper


def _type_spec(type_value: MValue) -> str:
    """The column kind a type value ascribes: ``type nullable text`` is a nullable Text.Type column. A declared nested
    type is carried on the kind (KIND1)."""
    kind = _plain_type_spec(type_value)
    decl = _declared_nested(type_value)
    return _DeclKind(kind, decl) if decl is not None else kind


def _plain_type_spec(type_value: MValue) -> str:
    if not isinstance(type_value, V.TypeValue) or type_value.name not in _PRIMITIVES:
        raise _unsupported("column type")
    if type_value.name == "anynonnull":
        return _col("Any.Type", type_value.nullable)
    nullable = type_value.nullable or type_value.name in _NULLABLE_BY_DEFAULT
    if type_value.label is not None:  # a subtype constant such as Int64.Type keeps its own TypeName
        return _col(type_value.label, nullable)
    return _col(_PRIMITIVE_TYPE_NAMES[type_value.name] + ".Type", nullable)


def _type_argument(value: MValue) -> Optional[str]:
    """An optional columnType argument: null means "not given", a type gives its kind, anything else is Power BI's
    conversion error."""
    if isinstance(value, V.Null):
        return None
    if not isinstance(value, V.TypeValue):
        raise V.convert_error(value, V.TypeValue("type"))
    return _type_spec(value)


_LIBRARY_NAMES: dict = {}


def _library_name(fn: V.Function) -> Optional[str]:
    if not _LIBRARY_NAMES:
        from .stdlib import GLOBALS  # local import: the stdlib imports this module

        for name, value in GLOBALS.items():
            if isinstance(value, V.Function):
                _LIBRARY_NAMES.setdefault(id(value), name)
    return _LIBRARY_NAMES.get(id(fn))


def _function_spec(fn: V.Function) -> str:
    """The column kind Power BI gives to a column that this function produces: the function's declared return type.
    A function written in M without a return type (``each ...``) is any. A library function uses the type measured
    for it. A function whose type is not known is refused."""
    if fn.origin is not None:
        return _type_spec(fn.return_type) if fn.return_type is not None else "any"
    name = _library_name(fn)
    if name == "Json.Document":
        return "any"  # OI-408 (oi099_col): TransformColumns with it and no type gives an Any.Type column
    if name in RETURN_TYPES:
        return _col(*RETURN_TYPES[name])
    if fn.return_type is not None and fn.return_type.name == "list":
        return "any"  # KIND1 (measured s6_tc_none): a splitter made by Splitter.* used as a transform gives any
    if fn.return_type is not None:  # a combiner made by Combiner.CombineTextByDelimiter
        return _type_spec(fn.return_type)
    raise _unsupported("column type of this function")


def _is_library(fn: MValue, name: str) -> bool:
    return isinstance(fn, V.Function) and fn.origin is None and _library_name(fn) == name


def _apply(fn: MValue, *args) -> MValue:
    from .evaluator import apply_function  # local import: the evaluator imports the stdlib

    return apply_function(fn, list(args))


def _equals(a: MValue, b: MValue) -> bool:
    from .evaluator import equals  # local import: the evaluator imports the stdlib

    return equals(a, b)


def _column_missing(name: str) -> MError:
    return MError("Expression.Error", f"The column '{name}' of the table wasn't found.",
                  fmt="The column '#{0}' of the table wasn't found.", params=(V.Text(name),))


def _sort_invalid() -> MError:
    return MError("Expression.Error", "The specified sort criteria is invalid.",
                  fmt="The specified sort criteria is invalid.")


def _sort_requires_criterion() -> MError:
    return MError("Expression.Error", "'Table.Sort' requires at least one sort criterion.",
                  fmt="'Table.Sort' requires at least one sort criterion.")


def _distinct_invalid() -> MError:
    return MError("Expression.Error", "The specified distinct criteria is invalid.",
                  fmt="The specified distinct criteria is invalid.")


def _table(value: MValue) -> V.Table:
    if isinstance(value, V.Table):
        return value
    raise V.convert_error(value, V.TypeValue("table"))


def _text(value: MValue) -> str:
    if isinstance(value, V.Text):
        return value.value
    raise V.convert_error(value, V.TypeValue("text"))


def _items(value: MValue) -> list:
    if isinstance(value, V.List):
        return [V.force(item) for item in value.items]
    raise V.convert_error(value, V.TypeValue("list"))


def _count(value: MValue) -> int:
    """A whole, non-negative number (a count or an offset)."""
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    x = value.value
    if math.isfinite(x) and x == math.floor(x) and 0 <= x < 2 ** 31:
        return int(x)
    raise _unsupported("count that is not a whole number")


def _count_or(value: MValue, default: int) -> int:
    return default if isinstance(value, V.Null) else _count(value)


def _integer(value: MValue, default: int) -> int:
    """A whole number that may be negative (an index start or increment)."""
    if isinstance(value, V.Null):
        return default
    if isinstance(value, V.Number) and math.isfinite(value.value) and value.value == math.floor(value.value) \
            and abs(value.value) < 2 ** 31:
        return int(value.value)
    raise _unsupported("number that is not a whole number")


def _names(value: MValue) -> list:
    """A column name, or a list of column names."""
    if isinstance(value, V.Text):
        return [value.value]
    return [_text(item) for item in _items(value)]


def _names_of(table: V.Table) -> list:
    return [name for name, _ in table.columns]


def _index(table: V.Table, name: str) -> int:
    names = _names_of(table)
    if name not in names:
        raise _column_missing(name)
    return names.index(name)


def _no_repeat(names: list) -> None:
    if len(set(names)) != len(names):
        raise _unsupported("column list with a repeated name")


def _no_repeat_exists(names: list) -> None:
    """The duplicate-field error for the first repeated name (measured: review 3 rows r3_136..r3_161)."""
    for i, name in enumerate(names):
        if name in names[:i]:
            raise _exists(name)


def _unique_or_refuse(names: list) -> None:
    if len(set(names)) != len(names):
        raise _unsupported("result with a repeated column name")


def _record(names: list, row: tuple) -> V.Record:
    marker = _whole_row_marker(row)
    if marker is None:
        return V.Record(tuple(zip(names, row)))
    return _WholeRowRecord(tuple(zip(names, row)), marker)


def _whole_row_marker(row: tuple):
    """FIX26b: the row's whole-row error cell (a V.RowErrorThunk), or None for a good row."""
    for cell in row:
        if isinstance(cell, V.RowErrorThunk):
            return cell
    return None


def _whole_row_checked(row: tuple) -> None:
    """FIX26e: called when a new cell of this row is read, never at call time. Cell 0 is looked at: its whole-row error
    (an MError with row_kind) is the new cell's error, Power BI measured. Any other error of cell 0 is ignored here, and
    the caller runs as before. A plain first cell costs nothing."""
    first = row[0] if row else None
    if isinstance(first, V.Thunk):
        try:
            first.force()
        except MError as err:
            if getattr(err, "row_kind", None):
                raise


def _add_column_cell(row: tuple, selector, names: list):
    _whole_row_checked(row)
    return _apply(selector, V.Record(tuple(zip(names, row))))  # a row that passed the check has no whole-row error


def _transform_row_cell(row: tuple, transform, names: list):
    _whole_row_checked(row)
    return _apply(transform, V.Record(tuple(zip(names, row))))


class _WholeRowRecord(V.Record):
    """FIX26b: the each-record of a whole-row error. Any field lookup raises the row error, whatever the name
    (Power BI, measured): a field that is missing from the record and a field that is present both raise."""

    def __init__(self, fields: tuple, marker):
        super().__init__(fields)
        object.__setattr__(self, "_marker", marker)

    def has(self, name: str) -> bool:
        V.force(self._marker)  # always raises the row error
        return False

    def get(self, name: str):
        V.force(self._marker)
        return None


def _truth(value: MValue) -> bool:
    if isinstance(value, V.Logical):
        return value.value
    raise V.convert_error(value, V.TypeValue("logical"))


def _record_arg(value: MValue) -> V.Record:
    if isinstance(value, V.Record):
        return value
    raise V.convert_error(value, V.TypeValue("record"))


def _missing_mode(value: MValue, allowed: tuple) -> int:
    mode = _missing_option(value)
    if mode not in allowed:
        raise _unsupported("MissingField option")
    return mode


def _no_option(value: MValue, what: str) -> None:
    """An optional argument this module does not model: given (not null) means refused."""
    if not isinstance(value, V.Null):
        raise _unsupported(what)


def _key(values: tuple) -> tuple:
    keys = tuple(_hash_key(value) for value in values)
    if any(key is None for key in keys):
        raise _unsupported("value without an equality key")
    return keys


def _cell_text(value: MValue):
    """Text of a cell for FindText: None for null, the text, "true"/"false", or a whole number's text."""
    if isinstance(value, V.Null):
        return None
    if isinstance(value, V.Text):
        return value.value
    if isinstance(value, V.Logical):
        return "true" if value.value else "false"
    if isinstance(value, V.Number) and math.isfinite(value.value) and value.value == math.floor(value.value) \
            and abs(value.value) < 2 ** 53:
        return number_text(value.value)
    raise _unsupported("cell that is not text, a whole number or a logical value in FindText")


def _projection_matches(names: list, row: tuple, criteria: V.Record) -> bool:
    """A row matches a record when every field of the record is a column whose cell equals the field value."""
    for field, item in criteria.fields:
        if field not in names:
            return False
        if not _equals(V.force(row[names.index(field)]), V.force(item)):
            return False
    return True


def _check_cell(value: MValue, kind: str) -> None:
    base, _type_name, _nullable = _parts(kind)
    # Power BI accepts a null cell in any typed column (Task 214 answer check); the column type and
    # its IsNullable metadata are kept unchanged.
    if isinstance(value, V.Null):
        return
    if base != "any" and V.kind_of(value) != base:
        raise _unsupported(f"{base} column with a cell of another type")


def _row_has_error(row: tuple) -> bool:
    for cell in row:
        try:
            V.force(cell)
        except MError:
            return True
    return False


# ---- the #table literal, the table type and schema -----------------------------

def _literal_columns(columns: MValue) -> list:
    if isinstance(columns, V.Number):
        return [(f"Column{i}", "any") for i in range(1, _count(columns) + 1)]
    if isinstance(columns, V.TypeValue) and columns.name == "table":
        if not columns.fields:
            raise _unsupported("table type without columns")
        if columns.keys:
            raise _unsupported("table type with keys applied to a table")
        out = []
        for name, field_type, optional in columns.fields:
            if optional:
                raise _unsupported("optional column in a table type")
            out.append((name, _type_spec(field_type)))
        return out
    return [(name, "any") for name in _names(columns)]


def _literal_rows(item: object) -> MValue:
    """The rows argument of #table. The evaluator builds the row lists and their cells eagerly, so an error cell is
    raised here, while Power BI keeps the cell lazy. A try ... otherwise would hide it, so the error is re-raised
    unchanged and noted as an engine gap (a row that is itself an error is noted the same way: refusing is the safe side)."""
    before = V.engine_gap_count()
    try:
        return V.force(item)
    except MError:
        if V.engine_gap_count() == before:
            V.note_engine_gap()
        raise


def _table_literal(columns: MValue, rows: MValue) -> V.Table:
    cols = _literal_columns(columns)
    seen = set()
    for name, _kind in cols:
        if name in seen:
            raise _exists(name)
        seen.add(name)
    out = []
    for row in _items(rows):
        cells = list(row.items) if isinstance(row, V.List) else _items(row)  # FIX37 (measured): cells stay lazy
        if len(cells) != len(cols):
            raise _unsupported("table row whose length differs from the column count")
        checked = []
        for (_name, kind), cell in zip(cols, cells):
            if isinstance(cell, V.Thunk):
                checked.append(V.Thunk(lambda cell=cell, kind=kind: _checked_cell(cell, kind)))
            else:
                _check_cell(cell, kind)
                checked.append(cell)
        out.append(tuple(checked))
    return V.Table(tuple(cols), tuple(out))


def _checked_cell(cell, kind: str) -> MValue:
    """FIX37: a lazy #table cell, read and checked against its column type when it is read."""
    value = V.force(cell)
    _check_cell(value, kind)
    return value


_SCHEMA_COLUMNS = (
    ("Name", "text"), ("Position", "number"), ("TypeName", "text"), ("Kind", "text"), ("IsNullable", "logical"),
    ("NumericPrecisionBase", "number"), ("NumericPrecision", "number"), ("NumericScale", "number"),
    ("IsSigned", "logical"), ("DateTimePrecision", "number"), ("MaxLength", "number"),
    ("IsVariableLength", "logical"), ("NativeTypeName", "text"), ("NativeDefaultExpression", "text"),
    ("NativeExpression", "text"), ("Description", "text"), ("IsWritable", "logical"), ("FieldCaption", "text"),
)


def _schema_of(entries: list) -> V.Table:
    rows = []
    for position, (name, spec) in enumerate(entries):
        base, type_name, nullable = _parts(spec)
        cells = [V.Text(name), V.Number(float(position)), V.Text(type_name), V.Text(base), V.Logical(nullable)]
        cells += [V.Null()] * (len(_SCHEMA_COLUMNS) - len(cells))
        rows.append(tuple(cells))
    return V.Table(_SCHEMA_COLUMNS, tuple(rows))


def _type_table_schema(value: MValue) -> V.Table:
    if not (isinstance(value, V.TypeValue) and value.name == "table" and value.fields is not None):
        raise _unsupported("schema of this type")
    entries = []
    for name, field_type, optional in value.fields:
        if optional:
            raise _unsupported("optional column in a table type")
        entries.append((name, _type_spec(field_type)))
    return _schema_of(entries)


# ---- counting, access and conversion of rows and columns ----------------------

def _row_count(table: MValue) -> MValue:
    return V.Number(float(len(_table(table).rows)))


def _column_count(table: MValue) -> MValue:
    return V.Number(float(len(_table(table).columns)))


def _column_names(table: MValue) -> MValue:
    return V.List(tuple(V.Text(name) for name in _names_of(_table(table))))


def _to_records(table: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    return V.List(tuple(_record(names, row) for row in t.rows))


def _to_rows(table: MValue) -> MValue:
    t = _table(table)
    return V.List(tuple(_row_item(row) for row in t.rows))


def _row_item(row: tuple) -> MValue:
    """One row of Table.ToRows; a row error (FILE1 Csv.Document) is an item that raises when it is read."""
    error = getattr(row, "row_error", None)
    if error is not None:
        return V.Thunk(lambda: _raise_row_error(error))
    return V.List(tuple(row))


def _raise_row_error(error: MValue):
    raise error


def _to_columns(table: MValue) -> MValue:
    t = _table(table)
    return V.List(tuple(V.List(tuple(row[i] for row in t.rows), None, False, t.columns[i][1])
                        for i in range(len(t.columns))))


def _to_list(table: MValue, combiner: MValue) -> MValue:
    t = _table(table)
    if isinstance(combiner, V.Null):
        combiner = _combine_by_delimiter(V.Text(","), V.Null())
    elif not isinstance(combiner, V.Function):
        raise V.convert_error(combiner, V.TypeValue("function"))
    return V.List(tuple(V.Thunk(lambda row=row: _apply(combiner, V.List(tuple(row)))) for row in t.rows))


def _first(table: MValue, default: MValue) -> MValue:
    t = _table(table)
    if t.rows:
        return _record(_names_of(t), t.rows[0])
    return default


def _last(table: MValue, default: MValue) -> MValue:
    t = _table(table)
    if t.rows:
        return _record(_names_of(t), t.rows[-1])
    return default


def _is_empty(table: MValue) -> MValue:
    return V.Logical(not _table(table).rows)


def _column(table: MValue, name: MValue) -> MValue:
    t = _table(table)
    i = _index(t, _text(name))
    return V.List(tuple(row[i] for row in t.rows), None, False, t.columns[i][1])


def _keys(table: MValue) -> MValue:
    t = _table(table)
    if t.keys_unmeasured:
        raise _unsupported("Table.Keys on a table with unmeasured key propagation")
    if t.keys is not None:
        return V.List(t.keys)
    return V.List(())


def _add_key(table: MValue, columns: MValue, is_primary: MValue) -> MValue:
    t = _table(table)
    if isinstance(columns, V.Null) or isinstance(is_primary, V.Null):
        raise _unsupported("AddKey with null argument")
    if not isinstance(columns, V.List):
        raise _unsupported("AddKey with non-list columns argument")
    if not columns.items:
        raise _unsupported("AddKey with empty column list")
    cols = []
    seen = set()
    for item in columns.items:
        forced = V.force(item)
        if not isinstance(forced, V.Text):
            raise _unsupported("AddKey with non-text column in list")
        c = forced.value
        if c in seen:
            raise _unsupported("AddKey with duplicate column name in list")
        seen.add(c)
        cols.append(c)

    current_names = _names_of(t)
    for col in cols:
        if col not in current_names:
            raise _column_missing(col)
    primary = _truth(is_primary)
    key_record = V.Record((
        ("Columns", V.List(tuple(V.Text(c) for c in cols))),
        ("Primary", V.Logical(primary)),
    ))
    new_keys = (t.keys or ()) + (key_record,)
    return V.Table(t.columns, t.rows, meta=t.meta, keys=new_keys, keys_unmeasured=t.keys_unmeasured)


def _replace_keys(table: MValue, keys: MValue) -> MValue:
    t = _table(table)
    if isinstance(keys, V.Null):
        raise _unsupported("ReplaceKeys with null keys argument")
    items = _items(keys)
    new_keys = []
    seen_key_sigs = set()
    current_names = set(_names_of(t))

    for item in items:
        if not isinstance(item, V.Record):
            raise V.convert_error(item, V.TypeValue("record"))
        field_names = [name for name, _ in item.fields]
        if set(field_names) != {"Columns", "Primary"}:
            raise _unsupported("key record without exactly Columns and Primary fields")

        cols_val = item.get("Columns")
        if not isinstance(cols_val, V.List):
            raise _unsupported("key record Columns that is not a list")
        if not cols_val.items:
            raise _unsupported("key record with empty Columns")

        cols = []
        for c_item in cols_val.items:
            c_forced = V.force(c_item)
            if not isinstance(c_forced, V.Text):
                raise _unsupported("key record with non-text column in Columns")
            c_name = c_forced.value
            if c_name not in current_names:
                raise _unsupported("key record Columns naming column not in table")
            cols.append(c_name)

        primary_val = item.get("Primary")
        if not isinstance(primary_val, V.Logical):
            raise _unsupported("key record Primary that is not logical")
        primary = primary_val.value

        sig = (tuple(cols), primary)
        if sig in seen_key_sigs:
            raise _unsupported("two identical keys in ReplaceKeys")
        seen_key_sigs.add(sig)

        new_keys.append(V.Record((
            ("Columns", V.List(tuple(V.Text(c) for c in cols))),
            ("Primary", V.Logical(primary)),
        )))
    return V.Table(t.columns, t.rows, meta=t.meta, keys=tuple(new_keys), keys_unmeasured=t.keys_unmeasured)


def _has_columns(table: MValue, names: MValue) -> MValue:
    t = _table(table)
    current = _names_of(t)
    return V.Logical(all(name in current for name in _names(names)))


def _transpose(table: MValue) -> MValue:
    t = _table(table)
    if not t.rows:
        return V.Table((), ())
    if not t.columns:
        raise _unsupported("transpose of a table with rows and no columns")
    columns = tuple((f"Column{i}", "any") for i in range(1, len(t.rows) + 1))
    rows = tuple(tuple(row[i] for row in t.rows) for i in range(len(t.columns)))
    return V.Table(columns, rows)


def _schema(table: MValue) -> MValue:
    t = _table(table)
    from .parquet_document import parquet_schema  # PARQ1: the native Parquet schema of a Parquet.Document table
    native = parquet_schema(t)
    if native is not None:
        return native
    return _schema_of([(name, kind) for name, kind in t.columns])


def _buffer(table: MValue) -> MValue:
    t = _table(table)
    return V.Table(t.columns, t.rows, keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _demote_headers(table: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    if not names:
        raise _unsupported("demoted headers of a table without columns")
    header = tuple(V.Text(name) for name in names)
    columns = tuple((f"Column{i}", "any") for i in range(1, len(names) + 1))
    meta_rec = V.Record((("ShouldInferTableType", V.Null()),))
    return V.Table(columns, (header,) + t.rows, meta=meta_rec)


# Culture name -> (date style, decimal separator), the measured cultures only; "" is the invariant culture.
_PROMOTE_STYLES = {
    "en-US": ("us", "."), "en-GB": ("gb", "."), "en-IN": ("in", "."), "de-DE": ("de", ","), "fr-FR": ("fr", ","),
    "": ("inv", "."),
}


def _promote_style(culture: str) -> tuple:
    style = _PROMOTE_STYLES.get(culture)
    if style is None:
        raise _unsupported("PromoteHeaders culture")
    return style


def _promote_number(x: float, scalars: bool, sep: str) -> str:
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return ("-" if x < 0 else "") + ("\u221e" if scalars else "Infinity")
    magnitude = abs(x)
    if magnitude >= 1e16 or (magnitude >= 1e15 and x != math.floor(x)):
        raise _unsupported("PromoteHeaders number of this size")
    text = number_text(x)
    if "E" in text and "." in text:
        raise _unsupported("PromoteHeaders number in exponent form with a fraction")
    return text.replace(".", sep)


def _promote_date(day, style: str) -> str:
    dd, mm, yyyy = f"{day.day:02d}", f"{day.month:02d}", f"{day.year:04d}"
    if style == "us":
        return f"{day.month}/{day.day}/{yyyy}"
    if style == "inv":
        return f"{mm}/{dd}/{yyyy}"
    if style == "in":
        return f"{dd}-{mm}-{yyyy}"
    if style == "de":
        return f"{dd}.{mm}.{yyyy}"
    return f"{dd}/{mm}/{yyyy}"


def _promote_clock(ticks: int, style: str, seconds: bool) -> str:
    rest = ticks % V.TICKS_PER_DAY
    hours, rest = divmod(rest, V.TICKS_PER_HOUR)
    minutes, rest = divmod(rest, V.TICKS_PER_MINUTE)
    tail = f":{rest // V.TICKS_PER_SECOND:02d}" if seconds else ""  # a fraction of a second is not written
    if style == "us":
        return f"{hours % 12 or 12}:{minutes:02d}{tail} {'AM' if hours < 12 else 'PM'}"
    return f"{hours:02d}:{minutes:02d}{tail}"


def _promote_cell(value: MValue, culture: str, scalars: bool):
    """Column name text of a header cell, or None when the cell becomes Column{i}."""
    if isinstance(value, V.Text):
        return value.value
    if isinstance(value, V.Number):
        if value.exact is not None:
            raise _unsupported("PromoteHeaders number with exact literal text")
        return _promote_number(value.value, scalars, _promote_style(culture)[1])
    if not scalars:
        return None
    if isinstance(value, V.Logical):
        return "true" if value.value else "false"
    if isinstance(value, V.Binary):
        if value.bad:
            raise _unsupported("PromoteHeaders binary that Power BI cannot serialize")
        return base64.b64encode(value.value).decode("ascii")
    if isinstance(value, V.Duration):
        return duration_text(value.ticks)
    if isinstance(value, (V.Date, V.Time, V.DateTime, V.DateTimeZone)):
        style = _promote_style(culture)[0]
        if isinstance(value, V.Date):
            return _promote_date(value.value, style)
        if isinstance(value, V.Time):
            return _promote_clock(value.ticks, style, False)
        text = f"{_promote_date(V.ticks_to_date(value.ticks), style)} {_promote_clock(value.ticks, style, True)}"
        if isinstance(value, V.DateTimeZone):
            minutes = value.offset_minutes
            hours, rest = divmod(abs(minutes), 60)
            text += f" {'-' if minutes < 0 else '+'}{hours:02d}:{rest:02d}"
        return text
    return None  # null, record, list, table, function, type: Column{i}


def _promote_options(options: MValue) -> tuple:
    """(PromoteAllScalars, Culture) of the options argument; null options and unknown fields are ignored."""
    if isinstance(options, V.Null):
        return False, "en-US"
    if not isinstance(options, V.Record):
        raise V.convert_error(options, V.TypeValue("record"))
    scalars, culture = False, "en-US"
    flag = options.get("PromoteAllScalars")
    if flag is not None:
        if not isinstance(flag, V.Logical):
            raise V.convert_error(flag, V.TypeValue("logical"))
        scalars = flag.value
    name = options.get("Culture")
    if name is not None:
        if not isinstance(name, V.Text):
            raise V.convert_error(name, V.TypeValue("text"))
        culture = name.value
    return scalars, culture


def _promote_unique_names(names: list) -> list:
    """Left to right, case-sensitive. A taken name becomes name_k; k is one counter for the whole table."""
    taken: set = set()
    counter = 0
    out = []
    for name in names:
        candidate = name
        while candidate in taken:
            counter += 1
            candidate = f"{name}_{counter}"
        taken.add(candidate)
        out.append(candidate)
    return out


def _promote_headers(table: MValue, options: MValue) -> MValue:
    scalars, culture = _promote_options(options)
    t = _table(table)
    if not t.rows:
        return V.Table(t.columns, ())
    names = []
    for i, cell in enumerate(t.rows[0]):
        text = _promote_cell(V.force(cell), culture, scalars)
        names.append(f"Column{i + 1}" if text is None else text)
    names = _promote_unique_names(names)
    columns = tuple((name, kind) for name, (_, kind) in zip(names, t.columns))
    meta_rec = V.Record((("ShouldInferTableType", V.Null()),))
    return V.Table(columns, t.rows[1:], meta=meta_rec)


def _reverse_rows(table: MValue) -> MValue:
    t = _table(table)
    return V.Table(t.columns, tuple(reversed(t.rows)))


def _first_n(table: MValue, countOrCondition: MValue) -> MValue:
    t = _table(table)
    if isinstance(countOrCondition, V.Function):
        if len(countOrCondition.params) != 1:
            raise _unsupported("predicate function with arity != 1")
        names = _names_of(t)
        kept = []
        for row in t.rows:
            verdict = _apply(countOrCondition, _record(names, row))
            if not isinstance(verdict, V.Logical):
                raise _unsupported("predicate returning non-logical value")
            if not verdict.value:
                break
            kept.append(row)
        return V.Table(t.columns, tuple(kept), keys=t.keys, keys_unmeasured=t.keys_unmeasured)
    if t.top_tag is not None:
        rows = _top_rows(t, _count(countOrCondition))
        if rows is not None:
            return V.Table(t.columns, tuple(rows), keys=t.keys, keys_unmeasured=t.keys_unmeasured,
                           top_tag=_unmeasured_after(t))
    return V.Table(t.columns, t.rows[:_count(countOrCondition)], keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _last_n(table: MValue, countOrCondition: MValue) -> MValue:
    t = _table(table)
    if isinstance(countOrCondition, V.Function):
        if len(countOrCondition.params) != 1:
            raise _unsupported("predicate function with arity != 1")
        names = _names_of(t)
        kept_rev = []
        for row in reversed(t.rows):
            verdict = _apply(countOrCondition, _record(names, row))
            if not isinstance(verdict, V.Logical):
                raise _unsupported("predicate returning non-logical value")
            if not verdict.value:
                break
            kept_rev.append(row)
        return V.Table(t.columns, tuple(reversed(kept_rev)))
    n = last_n_count(countOrCondition, t)
    return V.Table(t.columns, t.rows[max(0, len(t.rows) - n):])


def _remove_first_n(table: MValue, countOrCondition: MValue) -> MValue:
    t = _table(table)
    if not isinstance(countOrCondition, V.Function):
        _guard_unmeasured(t)  # SORT1: Skip on an unmeasured top-N with tied keys
    if isinstance(countOrCondition, V.Function):
        if len(countOrCondition.params) != 1:
            raise _unsupported("predicate function with arity != 1")
        names = _names_of(t)
        drop_count = 0
        for row in t.rows:
            verdict = _apply(countOrCondition, _record(names, row))
            if not isinstance(verdict, V.Logical):
                raise _unsupported("predicate returning non-logical value")
            if not verdict.value:
                break
            drop_count += 1
        return V.Table(t.columns, t.rows[drop_count:], keys=t.keys, keys_unmeasured=t.keys_unmeasured)
    cnt = _count_or(countOrCondition, 1)
    if cnt == 0 and t.meta is not None and len(t.meta.fields) > 0:
        raise _unsupported("Table.Skip(T, 0) or Table.RemoveFirstN(T, 0) on a table with metadata")
    return V.Table(t.columns, t.rows[cnt:], keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _remove_last_n(table: MValue, countOrCondition: MValue) -> MValue:
    t = _table(table)
    if isinstance(countOrCondition, V.Function):
        if len(countOrCondition.params) != 1:
            raise _unsupported("predicate function with arity != 1")
        names = _names_of(t)
        drop_count = 0
        for row in reversed(t.rows):
            verdict = _apply(countOrCondition, _record(names, row))
            if not isinstance(verdict, V.Logical):
                raise _unsupported("predicate returning non-logical value")
            if not verdict.value:
                break
            drop_count += 1
        return V.Table(t.columns, t.rows[:len(t.rows) - drop_count])
    n = _count_or(countOrCondition, 1)
    return V.Table(t.columns, t.rows[:max(0, len(t.rows) - n)])


def _range(table: MValue, offset: MValue, count: MValue) -> MValue:
    t = _table(table)
    start = _count(offset)
    _guard_unmeasured(t)  # SORT1: Range on an unmeasured top-N with tied keys
    if isinstance(count, V.Null):
        return V.Table(t.columns, t.rows[start:], keys=t.keys, keys_unmeasured=t.keys_unmeasured)
    if start == 0 and t.top_tag is not None:  # SORT1: Range(sorted, 0, n) is the fused top-N
        rows = _top_rows(t, _count(count))
        if rows is not None:
            return V.Table(t.columns, tuple(rows), keys=t.keys, keys_unmeasured=t.keys_unmeasured,
                           top_tag=_unmeasured_after(t))
    return V.Table(t.columns, t.rows[start:start + _count(count)], keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _repeat(table: MValue, count: MValue) -> MValue:
    t = _table(table)
    n = _count(count)
    from ..file_import import MAX_QUERY_ROWS  # here: file_import reaches this package when it loads
    if len(t.rows) * n > MAX_QUERY_ROWS:
        raise _unsupported("repeat of this size")
    B.will_items(len(t.rows) * n)
    if n == 0:  # FIX6 item 5 (saved answer c4_177): Power BI returns a table with no columns and no rows
        return V.Table((), ())
    return V.Table(t.columns, t.rows * n)


# ---- columns ----------------------------------------------------------------

def project_table(table: V.Table, names: tuple) -> V.Table:
    """A table projection t[[A],[B]]: only the named columns, in that order, keeping their types.
    TODO: missing column and the optional form on a table are unchecked against Power BI; a missing column
    raises the Table.SelectColumns error for now."""
    return _select_columns(table, V.List(tuple(V.Text(name) for name in names)), V.Null())


@_reveals_shape
def _select_columns(table: MValue, names: MValue, missing: MValue) -> MValue:
    t = _table(table)
    mode = _missing_mode(missing, (MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL))
    wanted = _names(names)
    current = _names_of(t)
    columns, picks = [], []
    for name in wanted:
        if name in current:
            i = current.index(name)
            columns.append((name, t.columns[i][1]))
            picks.append(i)
        elif mode == MISSING_ERROR:
            raise _column_missing(name)
        elif mode == MISSING_IGNORE:
            continue
        else:
            columns.append((name, "null"))
            picks.append(None)
    # measured: a repeated name in the result is the record's duplicate-field error; repeated missing names under
    # Ignore leave no column and no error (r3_149, r3_151, r3_161)
    _no_repeat_exists([name for name, _ in columns])
    if None in picks:
        B.will_items(len(t.rows) * len(picks))  # LIM1: rows x names asked for, before the cells are built
    rows = tuple(tuple(row[i] if i is not None else V.Null() for i in picks) for row in t.rows)
    new_keys = None
    if t.keys is not None:
        kept_keys = []
        wanted_set = set(wanted)
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            if all(c in wanted_set for c in cols):
                kept_keys.append(k)
        new_keys = tuple(kept_keys)
    return V.Table(tuple(columns), rows, keys=new_keys, keys_unmeasured=t.keys_unmeasured)


@_reveals_shape
def _remove_columns(table: MValue, names: MValue, missing: MValue) -> MValue:
    t = _table(table)
    mode = _missing_mode(missing, (MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL))
    wanted = _names(names)
    current = _names_of(t)
    for name in wanted:
        if name not in current and mode == MISSING_ERROR:
            raise _column_missing(name)
    wanted = [name for name in wanted if name in current]
    _no_repeat_exists(wanted)  # measured (r3_155..r3_159): repeated missing names are no error; all columns removed
    keep = [i for i, (name, _) in enumerate(t.columns) if name not in wanted]
    # Key propagation: RemoveColumns of a key column drops that key
    new_keys = None
    if t.keys is not None:
        kept_keys = []
        wanted_set = set(wanted)
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            if not any(c in wanted_set for c in cols):
                kept_keys.append(k)
        new_keys = tuple(kept_keys)
    return V.Table(tuple(t.columns[i] for i in keep), tuple(tuple(row[i] for i in keep) for row in t.rows),
                   keys=new_keys, keys_unmeasured=t.keys_unmeasured)


@_reveals_shape
def _reorder_columns(table: MValue, names: MValue, missing: MValue) -> MValue:
    t = _table(table)
    mode = _missing_mode(missing, (MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL))
    wanted = _names(names)
    current = _names_of(t)
    extra, kept = [], []
    for name in wanted:
        if name in current:
            kept.append(name)
        elif mode == MISSING_ERROR:
            raise _column_missing(name)
        elif mode == MISSING_USE_NULL:
            extra.append(name)
            kept.append(name)
    _no_repeat_exists(kept)  # measured (r3_160, r3_161): a repeated name is the duplicate-field error
    # a UseNull column is appended at the end, then the named columns fill their slots in order
    all_names = current + extra
    specified_slots = sorted(all_names.index(name) for name in kept)
    order = list(range(len(all_names)))
    for slot, name in zip(specified_slots, kept):
        order[slot] = all_names.index(name)
    columns = list(t.columns) + [(name, "null") for name in extra]
    rows = [tuple(row) + (V.Null(),) * len(extra) for row in t.rows]
    return V.Table(tuple(columns[i] for i in order), tuple(tuple(row[i] for i in order) for row in rows),
                   keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _rename_pairs(renames: MValue) -> list:
    items = _items(renames)
    if items and isinstance(items[0], V.Text):  # one flat pair: {old, new}
        if len(items) != 2 or not isinstance(items[1], V.Text):
            raise _unsupported("rename list")
        return [(items[0].value, items[1].value)]
    pairs = []
    for item in items:
        pair = _items(item)
        if len(pair) != 2:
            raise _unsupported("rename pair")
        pairs.append((_text(pair[0]), _text(pair[1])))
    return pairs


@_reveals_shape
def _rename_columns(table: MValue, renames: MValue, missing: MValue) -> MValue:
    t = _table(table)
    mode = _missing_mode(missing, (MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL))
    pairs = _rename_pairs(renames)
    _no_repeat_exists([old for old, _ in pairs])  # measured (r3_136): a repeated source name is the duplicate error
    # measured (r3_137..r3_139): every source is looked up in the original names, so a rename never chains
    original = _names_of(t)
    names = list(original)
    extra = []
    for old, new in pairs:
        if old in original:
            names[original.index(old)] = new
            continue
        if mode == MISSING_ERROR:
            raise _column_missing(old)
        if mode == MISSING_IGNORE:
            continue
        extra.append(new)  # UseNull: the new name is appended at the end as a null column
    _no_repeat_exists(names + extra)  # measured (r3_129): a target name that repeats is the duplicate error
    # Key propagation: RenameColumns renames the key's column names
    new_keys = None
    if t.keys is not None:
        rename_map = dict(pairs)
        renamed_keys = []
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            new_cols = tuple(V.Text(rename_map.get(c, c)) for c in cols)
            renamed_keys.append(V.Record((
                ("Columns", V.List(new_cols)),
                ("Primary", k.get("Primary")),
            )))
        new_keys = tuple(renamed_keys)
    columns = [(name, kind) for name, (_, kind) in zip(names, t.columns)] + [(name, "null") for name in extra]
    rows = tuple(tuple(row) + (V.Null(),) * len(extra) for row in t.rows)
    return V.Table(tuple(columns), rows, keys=new_keys, keys_unmeasured=t.keys_unmeasured)


def _prefix_columns(table: MValue, prefix: MValue) -> MValue:
    t = _table(table)
    p = _text(prefix)
    names = [f"{p}.{name}" for name in _names_of(t)]
    for i, name in enumerate(names):
        if name in names[:i]:  # the same duplicate-name error Table.RenameColumns gives
            raise _exists(name)
    return V.Table(tuple((name, kind) for name, (_, kind) in zip(names, t.columns)), t.rows)


def _transform_pairs(transforms: MValue) -> list:
    """The ``{name, function}`` or ``{name, function, type}`` entries as (name, function, kind or None)."""
    items = _items(transforms)
    entries = [items] if items and isinstance(items[0], V.Text) else [_items(item) for item in items]
    pairs = []
    for entry in entries:
        if len(entry) not in (2, 3):
            raise _unsupported("transform list")
        explicit = None
        if len(entry) == 3:
            if not isinstance(entry[2], V.TypeValue):
                raise _unsupported("column type of a transform")
            explicit = _type_spec(entry[2])
        pairs.append((_text(entry[0]), entry[1], explicit))
    return pairs


def _identity_body(fn: V.Function) -> bool:
    """A function whose body is just its only parameter (``each _``, ``(x as number) as number => x``) (KIND1)."""
    body = fn.ast
    return (fn.origin == "identity" or (isinstance(body, A.Identifier) and not body.inclusive
                                         and len(fn.params) == 1 and body.name == fn.params[0].name))


def _transformed_kind(fn: V.Function, explicit: Optional[str], old: str) -> str:
    """The kind of a column rewritten by ``fn``. A function that only returns its argument (``each _``) leaves the
    column as it is when its declared parameter and return kinds admit the column (KIND1: an absent or any declared
    kind admits every column). Otherwise an explicit type wins, then the function's declared return type."""
    if _identity_body(fn) and _identity_admits(fn, old):
        return old
    return explicit if explicit is not None else _function_spec(fn)


def _identity_admits(fn: V.Function, old: str) -> bool:
    declared = [param.type_ for param in fn.params[:1] if param.type_ is not None] + \
        ([fn.return_type] if fn.return_type is not None else [])
    for type_value in declared:
        kind = _base(_plain_type_spec(type_value))
        if kind not in ("any", _base(old)):
            return False
    return True


def _transform_cell(fn: V.Function, cell: MValue) -> MValue:
    """One cell of Table.TransformColumns. An error cell stays that error: Power BI does not pass it to the function,
    so ``each try _ otherwise "ERR"`` never catches it (Power BI answer check 2026-11-17, items 20-24)."""
    V.force(cell)  # raises the cell's own error without calling fn
    return _apply(fn, cell)


@_reveals_shape
def _transform_columns(table: MValue, transforms: MValue, default: MValue, missing: MValue) -> MValue:
    t = _table(table)
    mode = _missing_mode(missing, (MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL))
    if not isinstance(default, V.Null) and not isinstance(default, V.Function):
        raise _unsupported("defaultTransformation argument that is not a function")
    fns: dict = {}
    extra: list = []
    pairs = list(_transform_pairs(transforms))
    _no_repeat_exists([name for name, _fn, _explicit in pairs])  # measured (r3_141..r3_146): checked before missing
    for name, fn, explicit in pairs:
        if name not in _names_of(t) and mode != MISSING_ERROR:
            if mode == MISSING_USE_NULL and name not in extra:
                extra.append(name)
            continue
        i = _index(t, name)
        if i in fns:
            raise _unsupported("column transformed twice")
        if not isinstance(fn, V.Function):
            raise V.convert_error(fn, V.TypeValue("function"))
        fns[i] = (fn, explicit)
    if isinstance(default, V.Function):
        for i in range(len(t.columns)):
            fns.setdefault(i, (default, None))
    rows = []
    for row in t.rows:
        cells = list(row)
        for i, (fn, _explicit) in fns.items():
            if _identity_body(fn) and _identity_admits(fn, t.columns[i][1]):
                continue
            cells[i] = V.Thunk(lambda cell=row[i], fn=fn: _transform_cell(fn, cell))
        rows.append(tuple(cells))
    columns = [(name, _transformed_kind(fns[i][0], fns[i][1], kind) if i in fns else kind)
               for i, (name, kind) in enumerate(t.columns)]
    columns += [(name, "null") for name in extra]
    rows = [tuple(row) + (V.Null(),) * len(extra) for row in rows]
    new_keys = None
    if t.keys is not None:
        kept_keys = []
        non_identity_transforms = {t.columns[i][0] for i, (fn, _) in fns.items() if getattr(fn, "origin", None) != "identity"}
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            if not any(c in non_identity_transforms for c in cols):
                kept_keys.append(k)
        new_keys = tuple(kept_keys)
    return V.Table(tuple(columns), tuple(rows), keys=new_keys, keys_unmeasured=t.keys_unmeasured)


def _conversion_culture(culture: MValue) -> Optional[str]:
    """The culture argument of Table.TransformColumnTypes: null is not given; a text is checked by column_types."""
    if isinstance(culture, V.Null):
        return None
    if not isinstance(culture, V.Text):
        raise _unsupported("culture argument")
    return culture.value


@_reveals_shape
def _transform_column_types(table: MValue, transforms: MValue, culture: MValue) -> MValue:
    t = _table(table)
    use_culture = _conversion_culture(culture)
    changes: dict = {}  # column index -> target TypeName (Table.Schema)
    anys: set = set()  # KIND1: columns given type any
    for item in _items(transforms):
        pair = _items(item)
        if len(pair) != 2 or not isinstance(pair[1], V.TypeValue):
            raise _unsupported("column type transform")
        i = _index(t, _text(pair[0]))
        type_value = pair[1]
        if type_value.name == "table":  # measured (c3_xl_transformed): a table type is not a column type
            raise V.generic_error("The type specified wasn't recognized.")
        if i in changes:
            raise _unsupported("column type transform")
        if type_value.name == "any" and not type_value.nullable:  # KIND1 (measured v17_tct_any): type any gives any, values kept
            anys.add(i)
            continue
        _base_kind, type_name, _nullable = _parts(_type_spec(type_value))
        if type_name not in column_types.BASE_OF_TYPE:
            raise _unsupported("column type transform")
        changes[i] = type_name
    rows = []
    for row in t.rows:
        cells = list(row)
        for i, type_name in changes.items():
            # lazy, as Power BI's cell errors are: a failed conversion raises only when the cell is read
            cells[i] = V.Thunk(lambda cell=row[i], tn=type_name: column_types.convert_cell(V.force(cell), tn,
                                                                                         use_culture))
        rows.append(tuple(cells))
    columns = tuple((name, _col(changes[i], True) if i in changes else "any" if i in anys else kind)
                    for i, (name, kind) in enumerate(t.columns))
    new_keys = None
    if t.keys is not None:
        kept_keys = []
        transformed_names = {t.columns[i][0] for i in changes}
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            if not any(c in transformed_names for c in cols):
                kept_keys.append(k)
        new_keys = tuple(kept_keys)
    return V.Table(tuple(columns), tuple(rows), keys=new_keys, keys_unmeasured=t.keys_unmeasured)


def _replaced_kind(replacer: V.Function, old_kind: str, new: MValue, old: MValue = V.Null()) -> str:
    """The kind of a column after Table.ReplaceValue. Replacer.ReplaceValue keeps the column's type when the new
    value fits it, makes it nullable for a null, and otherwise turns it into any; any other replacer gives the
    column its declared return type."""
    if not _is_library(replacer, "Replacer.ReplaceValue"):
        return _function_spec(replacer)
    base, type_name, _nullable = _parts(old_kind)
    if base == "date" and isinstance(new, V.Date):  # a date replacement keeps Date.Type (Power BI answer check)
        return old_kind
    if base == "date" and isinstance(new, V.Null):  # a null makes the date column nullable Date? (same check)
        return _col(type_name, True)
    if base == "logical" and isinstance(new, V.Logical) and new.value is False and old is not None and isinstance(old, V.Null):
        return old_kind  # measured only: null -> false keeps the logical column (c3_133); other pairs stay refused
    if base not in ("any", "number", "text"):
        raise _unsupported("replacement in a " + base + " column")
    if base == "any":
        return old_kind
    if isinstance(new, V.Null):
        return _col(type_name, True)
    if base == "number" and type_name != "number" and isinstance(new, V.Number):
        # a facet column (Int64/Int32/Currency) becomes Number.Type for a non-null number replacement
        return _col("Number.Type", _nullable)
    return old_kind if V.kind_of(new) == base else "any"


def _replace_value_table(table: MValue, old: MValue, new: MValue, replacer: MValue, columns: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t) if isinstance(columns, V.Null) else _names(columns)
    _no_repeat(names)
    targets = [_index(t, name) for name in names]
    if not isinstance(replacer, V.Function):
        raise V.convert_error(replacer, V.TypeValue("function"))
    rows = []
    for row in t.rows:
        cells = list(row)
        for i in targets:
            cells[i] = V.Thunk(lambda cell=row[i]: _apply(replacer, V.force(cell), old, new))
        rows.append(tuple(cells))
    kinds = {i: _replaced_kind(replacer, t.columns[i][1], new, old) for i in targets}

    # Key propagation:
    # Table.ReplaceValue on a key column: key dropped.
    # Replacing only non-key columns keeps keys.
    new_keys = None
    new_unmeasured = t.keys_unmeasured
    if t.keys is not None:
        kept_keys = []
        replaced_set = set(names)
        for k in t.keys:
            cols_val = k.get("Columns")
            cols = [c.value for c in cols_val.items] if isinstance(cols_val, V.List) else []
            if not any(c in replaced_set for c in cols):
                kept_keys.append(k)
        new_keys = tuple(kept_keys)
    elif t.keys_unmeasured:
        new_unmeasured = True

    return V.Table(tuple((name, kinds.get(i, kind)) for i, (name, kind) in enumerate(t.columns)), tuple(rows),
                   keys=new_keys, keys_unmeasured=new_unmeasured)


def _fill(table: MValue, columns: MValue, down: bool) -> MValue:
    t = _table(table)
    names = _names(columns)
    _no_repeat(names)
    targets = [_index(t, name) for name in names]
    rows = [list(row) for row in t.rows]
    order = list(range(len(rows))) if down else list(range(len(rows) - 1, -1, -1))
    for i in targets:
        last = None
        for r in order:
            err = _force_checked(rows[r][i])
            if err is not None:  # FIX27: an error cell is a value, not null: it stays and fills the nulls after it
                last = _ordinary_error_cell(err)  # FIX27f: a copy is an ordinary cell error, never a whole-row marker
                continue
            value = V.force(rows[r][i])
            if isinstance(value, V.Null):
                if last is not None:
                    rows[r][i] = last
            else:
                last = value
                rows[r][i] = value
    return V.Table(t.columns, tuple(tuple(row) for row in rows), keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _ordinary_error_cell(err: MError) -> V.Thunk:
    """FIX27f: a plain cell whose error is the same error (message, reason, detail), without a whole-row marker."""
    def fail():
        raise MError(err.reason, err.message, detail=err.detail, fmt=err.fmt, params=err.params, code=err.code)

    return V.Thunk(fail)


def _fill_down(t: MValue, c: MValue) -> MValue:
    return _fill(t, c, True)


def _fill_up(t: MValue, c: MValue) -> MValue:
    return _fill(t, c, False)


@_reveals_shape
def _add_column(table: MValue, name: MValue, selector: MValue, kind: MValue) -> MValue:
    t = _table(table)
    new = _text(name)
    names = _names_of(t)
    if new in names:
        raise _exists(new)
    if not isinstance(selector, V.Function):
        raise V.convert_error(selector, V.TypeValue("function"))
    explicit = _type_argument(kind)
    new_kind = explicit if explicit is not None else _function_spec(selector)
    rows = []
    for row in t.rows:  # FIX26d/e: a bad row of either kind gives the row error, decided when the cell is read
        cell = V.Thunk(lambda row=row: _add_column_cell(row, selector, names))
        rows.append(tuple(row) + (cell,))
    return V.Table(t.columns + ((new, new_kind),), tuple(rows),
                   keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _add_index_column(table: MValue, name: MValue, start: MValue, step: MValue, kind: MValue) -> MValue:
    t = _table(table)
    new = _text(name)
    explicit = _type_argument(kind)
    if new in _names_of(t):
        raise _exists(new)  # Power BI answer check 2026-11-17, item 18
    first = _integer(start, 0)
    increment = _integer(step, 1)
    rows = tuple(tuple(row) + (V.Number(float(first + i * increment)),) for i, row in enumerate(t.rows))
    return V.Table(t.columns + ((new, explicit if explicit is not None else "number"),), rows,
                   keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _duplicate_column(table: MValue, source: MValue, name: MValue, kind: MValue) -> MValue:
    t = _table(table)
    i = _index(t, _text(source))
    new = _text(name)
    explicit = _type_argument(kind)
    if new in _names_of(t):
        raise _exists(new)
    rows = tuple(tuple(row) + (row[i],) for row in t.rows)
    return V.Table(t.columns + ((new, explicit if explicit is not None else t.columns[i][1]),), rows,
                   keys=t.keys, keys_unmeasured=t.keys_unmeasured)


_EXTRA_LIST, _EXTRA_ERROR, _EXTRA_IGNORE = 0, 1, 2
_SPLIT_MAX_COLUMNS = 1000


def _split_column(table: MValue, column: MValue, splitter: MValue, names_arg: MValue, default: MValue,
                  extra: MValue) -> MValue:
    """Table.SplitColumn with a splitter made by the Splitter functions. Without columnNamesOrNumber the number of
    new columns is the number of parts of the FIRST row (none if that cell is null); later rows are padded with
    the default (null) or cut (ExtraValues.Ignore, the default). ExtraValues.List puts the parts from the last
    new column on into that column as a list."""
    from .value_fns import SPLIT_BY_NOTHING_VALUE  # local import: value_fns imports this module
    t = _table(table)
    name = _text(column)
    names = _names_of(t)
    if name not in names:
        raise _missing(name)
    i = names.index(name)
    if not isinstance(splitter, V.Function):
        raise V.convert_error(splitter, V.TypeValue("function"))
    # KIND1 (measured sc12_*, v17_split_nothing): new columns are text for a library text splitter; any for
    # Splitter.SplitByNothing and for a splitter written in M, whatever the source kind
    new_kind = _col("Text.Type", True) if splitter.origin is None and splitter is not SPLIT_BY_NOTHING_VALUE else "any"
    if isinstance(extra, V.Null) or isinstance(extra, V.TypeValue):  # sc12_T_ttypes: a type here does not change the kinds (guess: ignored)
        mode = _EXTRA_IGNORE
    elif isinstance(extra, V.Number) and extra.value in (_EXTRA_LIST, _EXTRA_ERROR, _EXTRA_IGNORE):
        mode = int(extra.value)
    else:
        raise _unsupported("extraColumns argument")

    def parts_of(cell: MValue):
        if _force_checked(cell) is not None:  # FIX27: an error cell is that row's error in every new column
            return _ErrorCell(cell)
        cell = V.force(cell)
        if isinstance(cell, V.Null):
            return None
        if splitter is SPLIT_BY_NOTHING_VALUE:  # KIND1 (sc12_T_Ncol): SplitByNothing keeps a non-text value as the part
            return [_text(part) if isinstance(V.force(part), V.Text) else V.force(part) for part in _items(_apply(splitter, cell))]
        if splitter.origin is not None:  # M-written splitter: text and null parts only (unmeasured otherwise)
            out = []
            for part in _items(_apply(splitter, cell)):
                value = V.force(part)
                if isinstance(value, V.Text):
                    out.append(value.value)
                elif isinstance(value, V.Null):
                    out.append(V.Null())
                else:
                    raise _unsupported("M-written splitter whose parts are not text")
            return out
        if isinstance(cell, V.Number) and splitter.origin is None:  # OI-513: measured, the number cell is an error
            return _ErrorCell(V.Thunk(lambda: _not_text(cell)))
        return [_text(part) for part in _items(_apply(splitter, cell))]

    def _part_cell(part) -> MValue:
        return part if isinstance(part, MValue) else V.Text(part)

    new_names = None
    if isinstance(names_arg, V.Null):
        count = None
    elif isinstance(names_arg, V.List):
        new_names = []
        for item in _items(names_arg):
            if isinstance(item, V.Null):
                raise V.convert_error(item, V.TypeValue("text"))
            if not isinstance(item, V.Text):
                raise _unsupported("column name that is not text")
            new_names.append(item.value)
        if len(set(new_names)) != len(new_names):
            raise _unsupported("repeated new column name")
        count = len(new_names)
    elif isinstance(names_arg, V.Number):
        if names_arg.value < 0:
            raise _split_argument_invalid()
        if names_arg.value != math.floor(names_arg.value) or names_arg.value > _SPLIT_MAX_COLUMNS:
            raise _unsupported("number of columns that is not a small whole number")
        count = int(names_arg.value)
    elif isinstance(names_arg, (V.Text, V.Logical)):
        raise _split_argument_invalid()
    else:
        raise _unsupported("columnNamesOrNumberOfColumns argument")
    first = None
    if count is None:
        first = parts_of(t.rows[0][i]) if t.rows else None
        if isinstance(first, _ErrorCell):
            raise _unsupported("split whose first row is an error (the number of new columns is not measured)")
        count = len(first) if first is not None else 0
        if count > _SPLIT_MAX_COLUMNS:
            raise _unsupported("split into this many columns")
    if new_names is None:
        new_names = [f"{name}.{k}" for k in range(1, count + 1)]
    for new in new_names:
        if new != name and new in names:
            raise _exists(new)
    B.will_items(len(t.rows) * max(1, count))  # LIM1: rows x new columns, before the cells are built
    parts_per_row = [first if (r == 0 and first is not None) else parts_of(row[i]) for r, row in enumerate(t.rows)] \
        if count else [None] * len(t.rows)
    if mode == _EXTRA_ERROR and any(isinstance(parts, list) and len(parts) > count for parts in parts_per_row):
        raise _unsupported("extra values that are an error")
    columns = []
    for j, (cname, kind) in enumerate(t.columns):
        if j == i:
            columns += [(new, new_kind) for new in new_names]
        else:
            columns.append((cname, kind))
    rows = []
    for row, parts in zip(t.rows, parts_per_row):
        cells = []
        for j, cell in enumerate(row):
            if j != i:
                cells.append(cell)
                continue
            if isinstance(parts, _ErrorCell):  # FIX27 (Power BI, measured): the error cell's error in every new column
                cells.extend([parts.cell] * count)
                continue
            for k in range(count):
                if mode == _EXTRA_LIST and k == count - 1:
                    cells.append(V.List(tuple(_part_cell(part) for part in (parts or [])[k:])))
                elif parts is not None and k < len(parts):
                    cells.append(parts[k] if isinstance(parts[k], MValue) else V.Text(parts[k]))
                else:
                    cells.append(default)
        rows.append(tuple(cells))
    return V.Table(tuple(columns), tuple(rows))


class _ErrorCell:
    """FIX27: the source cell of a split row is an error: the row's new cells are that same error."""

    __slots__ = ("cell",)

    def __init__(self, cell):
        self.cell = cell


def _not_text(cell: MValue) -> MValue:
    number = cell.value
    shown = int(number) if number.is_integer() and abs(number) < 1e15 else None
    if shown is None:
        raise _unsupported("split of a number that is not a small whole number")  # its text is not measured
    raise MError("Expression.Error", f"We cannot convert the value {shown} to type Text.")


def _split_argument_invalid() -> MError:
    message = "The argument 'columnNamesOrNumber' should be a list or a non-negative number."
    return MError("Expression.Error", message, fmt=message)


def _combine_columns(table: MValue, columns: MValue, combiner: MValue, name: MValue) -> MValue:
    """The combined column goes where the last listed column was (among the columns that stay) and has the
    combiner's declared return type."""
    t = _table(table)
    if not isinstance(columns, V.List):
        raise V.convert_error(columns, V.TypeValue("list"))
    selected = _names(columns)
    for k, column in enumerate(selected):
        if column in selected[:k]:
            raise _exists(column)
    indexes = [_index(t, column) for column in selected]
    new = _text(name)
    if not isinstance(combiner, V.Function):
        raise V.convert_error(combiner, V.TypeValue("function"))
    if not indexes:
        raise _unsupported("combination of no columns")
    kept = [j for j in range(len(t.columns)) if j not in indexes]
    if new in [t.columns[j][0] for j in kept]:
        raise _exists(new)
    new_kind = _function_spec(combiner)
    position = sum(1 for j in kept if j < indexes[-1])
    columns_out = [t.columns[j] for j in kept]
    columns_out.insert(position, (new, new_kind))
    rows = []
    for row in t.rows:
        cells = [row[j] for j in kept]
        cells.insert(position, V.Thunk(lambda row=row: _apply(combiner, V.List(tuple(row[j] for j in indexes)))))
        rows.append(tuple(cells))
    return V.Table(tuple(columns_out), tuple(rows))


def _expand_record_column(table: MValue, column: MValue, fields: MValue, new_names: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    i = _index(t, _text(column))
    field_names = _names(fields)
    _no_repeat(field_names)
    out_names = field_names if isinstance(new_names, V.Null) else _names(new_names)
    if len(out_names) != len(field_names):
        raise _unsupported("expansion with a different number of new names")
    rest = [name for j, name in enumerate(names) if j != i]
    _unique_or_refuse(rest + out_names)
    decl = _decl_of(t.columns[i][1])  # KIND1: the field kinds of a declared record type; otherwise any
    declared = dict(decl[1]) if decl is not None and decl[0] == "record" else {}
    columns = list(t.columns[:i]) + [(name, declared.get(field, "any")) for name, field in zip(out_names, field_names)] \
        + list(t.columns[i + 1:])
    B.will_items(len(t.rows) * max(1, len(field_names)))  # LIM1: rows x fields, before the cells are built
    rows = []
    for row in t.rows:
        if _force_checked(row[i]) is not None:  # FIX27: an error cell is that row's error in every new column
            rows.append(tuple(row[:i]) + (row[i],) * len(field_names) + tuple(row[i + 1:]))
            continue
        cell = V.force(row[i])
        if isinstance(cell, V.Null):  # measured (r7_tbl_nullrow): a null record gives null in every new column
            rows.append(tuple(row[:i]) + (V.Null(),) * len(field_names) + tuple(row[i + 1:]))
            continue
        if not isinstance(cell, V.Record):  # FIX27 (Power BI, measured): a per-cell error, not a query error
            fail_err = V.convert_error(cell, V.TypeValue("record"))
            values = tuple(_error_thunk(fail_err) for _ in field_names)
            rows.append(tuple(row[:i]) + values + tuple(row[i + 1:]))
            continue
        values = []
        fields = dict(cell.fields)
        for field in field_names:
            # measured (r7_ac_rec_missing): a field the record lacks is null; a field keeps its own cell (lazy)
            values.append(fields[field] if field in fields else V.Null())
        rows.append(tuple(row[:i]) + tuple(values) + tuple(row[i + 1:]))
    return V.Table(tuple(columns), tuple(rows))


def _error_thunk(err: MError) -> V.Thunk:
    """FIX27: a cell whose value is this error; the error is raised only when the cell is read."""
    def fail():
        raise err

    return V.Thunk(fail)


def _list_of_text(value: MValue) -> list:
    """The columnNames argument of Table.ExpandTableColumn: a list of text (a bare text is refused)."""
    if not isinstance(value, V.List):
        raise V.convert_error(value, V.TypeValue("list"))
    return _names(value)


def _expand_count_mismatch() -> MError:
    msg = "We expected newColumnNames to have the same number of items as columnNames."
    return MError("Expression.Error", msg, fmt=msg)


def _expand_table_column(table: MValue, column: MValue, names_arg: MValue, new_arg: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    i = _index(t, _text(column))
    field_names = _list_of_text(names_arg)
    out_names = field_names if isinstance(new_arg, V.Null) else _list_of_text(new_arg)
    if len(out_names) != len(field_names):
        raise _expand_count_mismatch()
    for group in (field_names, out_names):
        for k, name in enumerate(group):
            if name in group[:k]:
                raise _exists(name)
    rest = [name for j, name in enumerate(names) if j != i]
    for name in out_names:
        if name in rest:
            raise _exists(name)
    count = len(field_names)
    # JOIN1: an expanded column keeps the type of the nested table's column (nullable once a row is null-filled)
    source_kind: list = [None] * count
    null_filled = [False] * count
    # JOIN1: a NestedJoin result expands in the join's own order (entries of (row, nested position or None));
    # any other table expands row by row
    tag = t.expand_order
    tagged = False
    if tag is not None:
        if tag.refuse:
            raise _unsupported("expansion of a join after a step that changes the order of its rows")
        if t.rows:
            found = _tag_column(t, tag)
            if found is None:
                raise _unsupported("expansion of a join after a step that changes its rows")
            tagged = found == i
        else:
            tagged = True  # no rows: only the declared kinds of the nested table matter
    entries = list(tag.order) if tagged else [(r, _ALL_NESTED) for r in range(len(t.rows))]
    if tagged:  # the static column types of the join's nested table (they hold even when no row is left)
        static = dict(tag.static)
        source_kind = [static.get(name) for name in field_names]
    rows = []
    for r, pos in entries:
        row = t.rows[r]
        cell = V.force(row[i])
        before, after = tuple(row[:i]), tuple(row[i + 1:])
        if isinstance(cell, V.Null):
            rows.append(before + (V.Null(),) * count + after)
            null_filled = [True] * count
            continue
        if not isinstance(cell, V.Table):
            # Power BI is lazy per row and may expand a list cell like a table: an engine gap, so a try ... otherwise
            # guard refuses instead of storing a fallback (the error text is unchanged)
            V.note_engine_gap()
            raise V.convert_error(cell, V.TypeValue("table"))
        cell_names = _names_of(cell)
        picks = [cell_names.index(name) if name in cell_names else None for name in field_names]
        for k, pick in enumerate(picks):
            if pick is not None and source_kind[k] is None:
                source_kind[k] = cell.columns[pick][1]
            if pick is None:
                null_filled[k] = True
        if pos is None or not cell.rows:
            rows.append(before + (V.Null(),) * count + after)
            null_filled = [True] * count
            continue
        nested_rows = cell.rows if pos is _ALL_NESTED else (cell.rows[pos],)
        B.will_items((len(rows) + len(nested_rows)) * max(1, count))  # LIM1: before the rows are built
        for nested in nested_rows:
            values = tuple(nested[k] if k is not None else V.Null() for k in picks)
            rows.append(before + values + after)
    # Power BI's kind comes from the DECLARED nested type (model.expanded_column_kind): the typed right table of a
    # NestedJoin; an untyped nested column is "any" (cell tables do not decide it); a name not in the declared type is "null"
    decl = _decl_of(t.columns[i][1])  # KIND1: a declared nested table type gives the field kinds; otherwise any
    declared = dict(decl[1]) if decl is not None and decl[0] == "table" else {}
    kinds = []
    for source, name in zip(field_names, out_names):
        kinds.append((name, static.get(source, "null") if tagged else declared.get(source, "any")))
    columns = tuple(t.columns[:i]) + tuple(kinds) + tuple(t.columns[i + 1:])
    return V.Table(columns, tuple(rows))


_ALL_NESTED = object()  # JOIN1: expand every row of a nested table


# ---- rows: selection, order, search ---------------------------------------------

def _criteria_indexes(table: V.Table, criteria: MValue) -> list:
    if isinstance(criteria, V.Null):
        return list(range(len(table.columns)))
    current = _names_of(table)
    out = []
    for name in _names(criteria):
        if name not in current:
            raise _distinct_invalid()
        out.append(current.index(name))
    return out


def _is_library_comparer(value: MValue) -> bool:
    """A comparer the engine knows (Comparer.Ordinal, Comparer.OrdinalIgnoreCase, Comparer.FromCulture): a library
    function. A function written in M is not a comparer for Table.Distinct (measured: the criteria are invalid)."""
    return isinstance(value, V.Function) and value.origin is None


def _distinct_criteria(table: V.Table, criteria: MValue) -> tuple:
    """(indexes, comparers) of Table.Distinct: comparers[k] is None for an exact comparison of column indexes[k], or the
    comparer function of a {column, comparer} pair. Measured: a list of names, a single name, a list of pairs, or a
    single pair {name, comparer}; mixing names and pairs is invalid, and so is a pair whose comparer is not a library
    comparer. A null criteria means every column."""
    names = _names_of(table)
    if isinstance(criteria, V.Null):
        return list(range(len(names))), [None] * len(names)
    if isinstance(criteria, V.Text):
        items = [criteria]
    elif isinstance(criteria, V.List):
        items = _items(criteria)
    else:
        raise _distinct_invalid()
    if not items or all(isinstance(item, V.Text) for item in items):
        pairs = [(item.value, None) for item in items]  # an empty list: no criteria, so one row survives
    elif len(items) == 2 and isinstance(items[0], V.Text) and isinstance(items[1], V.Function):
        pairs = [(items[0].value, items[1])]  # one pair written flat: {name, comparer}
    elif items and all(isinstance(item, V.List) for item in items):
        pairs = []
        for item in items:
            entry = _items(item)
            if len(entry) != 2 or not isinstance(entry[0], V.Text) or not isinstance(entry[1], V.Function):
                raise _distinct_invalid()
            pairs.append((entry[0].value, entry[1]))
    else:
        raise _distinct_invalid()
    indexes, comparers = [], []
    for name, comparer in pairs:
        if name not in names:
            raise _distinct_invalid()
        if comparer is not None and not _is_library_comparer(comparer):
            raise _distinct_invalid()
        indexes.append(names.index(name))
        comparers.append(comparer)
    return indexes, comparers


def _same_by(comparer: Optional[MValue], x: MValue, y: MValue) -> bool:
    if comparer is None:
        return _key((x,)) == _key((y,))
    if isinstance(x, V.Null) or isinstance(y, V.Null):
        return isinstance(x, V.Null) and isinstance(y, V.Null)  # nulls are one group
    result = V.force(_apply(comparer, x, y))
    if not isinstance(result, V.Number):
        raise V.convert_error(result, V.TypeValue("number"))
    return result.value == 0.0


def _first_of_groups(table: V.Table, indexes: list, comparers: list) -> list:
    """The first row of each group of rows equal on the criteria columns (nulls form one group)."""
    if all(comparer is None for comparer in comparers):
        seen, keep = set(), []
        for row in table.rows:
            key = _key(tuple(V.force(row[i]) for i in indexes))
            if key not in seen:
                seen.add(key)
                keep.append(row)
        return keep
    reps, keep = [], []
    for row in table.rows:
        values = [V.force(row[i]) for i in indexes]
        if any(all(_same_by(c, r, v) for c, r, v in zip(comparers, rep, values)) for rep in reps):
            continue
        reps.append(values)
        keep.append(row)
    return keep


def _same_bare(comparer: MValue, x: MValue, y: MValue) -> bool:
    """Cell equality of a bare comparer (Table.Distinct, Table.IsDistinct, Table.RemoveMatchingRows, measured in the
    review 3 rows r3_074..r3_126): two text cells compare with the comparer; every other pair is exact (1 and 1.0 are
    equal, 1 and "1" are not, nulls are one group)."""
    x, y = V.force(x), V.force(y)
    if isinstance(x, V.Text) and isinstance(y, V.Text):
        return _same_by(comparer, x, y)
    return _key((x,)) == _key((y,))


def _first_of_bare_rows(table: V.Table, comparer: MValue) -> list:
    """The first row of each group of whole rows equal under a bare comparer (every column compared)."""
    reps, keep = [], []
    for row in table.rows:
        values = [V.force(cell) for cell in row]
        if any(all(_same_bare(comparer, r, v) for r, v in zip(rep, values)) for rep in reps):
            continue
        reps.append(values)
        keep.append(row)
    return keep


@_reveals_shape
def _distinct(table: MValue, criteria: MValue) -> MValue:
    t = _table(table)
    if isinstance(criteria, V.Function):
        # measured: a bare comparer compares whole rows (r3_074..r3_093); a function written in M is invalid
        if not _is_library_comparer(criteria):
            raise _distinct_invalid()
        return V.Table(t.columns, tuple(_first_of_bare_rows(t, criteria)), keys=t.keys, keys_unmeasured=t.keys_unmeasured)
    indexes, comparers = _distinct_criteria(t, criteria)
    rows = _first_of_groups(t, indexes, comparers)
    return V.Table(t.columns, tuple(rows), keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _is_distinct(table: MValue, criteria: MValue) -> MValue:
    t = _table(table)
    if isinstance(criteria, V.Function) and _is_library_comparer(criteria):
        return V.Logical(len(_first_of_bare_rows(t, criteria)) == len(t.rows))
    indexes, comparers = _distinct_criteria(t, criteria)
    return V.Logical(len(_first_of_groups(t, indexes, comparers)) == len(t.rows))


def _sort_order(order_val: MValue) -> bool:
    if isinstance(order_val, V.Number) and order_val.value in (0.0, 1.0):
        return order_val.value == 1.0
    if isinstance(order_val, V.Number) and order_val.value in (2.0, -1.0, 5.0):
        raise _sort_invalid()
    raise _order(order_val)


def _rank_sort_specs(table: V.Table, criteria: MValue) -> list:
    names = _names_of(table)
    if isinstance(criteria, V.Text):  # SORT1: a single column name is ascending (measured: probe v09)
        if criteria.value not in names:
            raise _sort_invalid()
        return [(names.index(criteria.value), False)]
    items = _items(criteria)
    if len(items) == 2 and isinstance(items[0], V.Text) and isinstance(items[1], V.Number):
        name = items[0].value
        if name not in names:
            raise _sort_invalid()
        return [(names.index(name), _order(items[1]))]
    specs = []
    for item in items:
        if isinstance(item, V.Text):
            name, descending = item.value, False
        else:
            pair = _items(item)
            if len(pair) != 2 or not isinstance(pair[0], V.Text):
                raise _unsupported("sort criteria")
            name, descending = pair[0].value, _order(pair[1])
        if name not in names:
            raise _sort_invalid()
        specs.append((names.index(name), descending))
    return specs


def _is_literal_expr(node: A.Node) -> bool:
    if isinstance(node, (A.NumberLiteral, A.TextLiteral, A.NullLiteral, A.LogicalLiteral)):
        return True
    if isinstance(node, A.UnaryOp) and node.op in ("+", "-") and isinstance(node.operand, A.NumberLiteral):
        return True
    return False


def _fn_is_constant_key(fn: V.Function) -> bool:
    ast = getattr(fn, "ast", None)
    if ast is None:
        return False
    body = ast.body if hasattr(ast, "body") else ast
    if not isinstance(body, A.ListExpr):
        return False
    return all(_is_literal_expr(item) for item in body.items)


def _sort_specs(table: V.Table, criteria: MValue) -> list:
    names = _names_of(table)
    if isinstance(criteria, V.Null):
        raise _sort_invalid()
    if isinstance(criteria, V.Text):
        name = criteria.value
        if name not in names:
            raise _sort_invalid()
        return [(names.index(name), False)]
    if isinstance(criteria, V.Function):
        if len(criteria.params) != 1:
            raise V.convert_error(criteria, V.TypeValue("list"))
        return [(criteria, False)]
    if not isinstance(criteria, V.List):
        raise V.convert_error(criteria, V.TypeValue("list"))

    items = list(criteria.items)
    if not items:
        raise _sort_requires_criterion()

    # Flat list check: if len == 2 and first is text, second is number/order
    if len(items) == 2 and isinstance(V.force(items[0]), V.Text):
        second = V.force(items[1])
        if isinstance(second, (V.Null, V.Logical)):
            raise _sort_invalid()
        if isinstance(second, V.Function) and len(second.params) != 1:
            raise _items(second)
        if isinstance(second, V.Number):
            name = V.force(items[0]).value
            if name not in names:
                raise _sort_invalid()
            return [(names.index(name), _sort_order(second))]

    # Flat list check: if len == 2 and first is function, second is null or order
    if len(items) == 2 and isinstance(V.force(items[0]), V.Function):
        second = V.force(items[1])
        if isinstance(second, V.Null):
            raise _sort_invalid()
        if isinstance(second, V.Number) and second.value in (0.0, 1.0):
            # Unmeasured: {each [V], Order.Descending} -> error like main
            raise _items(V.force(items[0]))

    # Flat list check: if len > 2 and any item after the first is an order number
    if len(items) > 2 and any(isinstance(V.force(it), V.Number) and V.force(it).value in (0.0, 1.0) for it in items):
        raise _sort_invalid()

    specs = []
    for raw_item in items:
        item = V.force(raw_item)
        if isinstance(item, V.Text):
            name, descending = item.value, False
            if name not in names:
                raise _sort_invalid()
            specs.append((names.index(name), descending))
        elif isinstance(item, V.Function):
            if len(item.params) != 1:
                raise _sort_invalid()
            specs.append((item, False))
        elif isinstance(item, V.List):
            pair = list(item.items)
            if len(pair) == 0 or len(pair) == 1:
                raise _sort_invalid()
            if len(pair) > 2:
                p1 = V.force(pair[1])
                if isinstance(p1, V.Number) and p1.value == 1.0:
                    third = V.force(pair[2])
                    if isinstance(third, V.Text) or (isinstance(third, V.Number) and third.value in (0.0, 1.0)):
                        raise _sort_invalid()
                raise _unsupported("sort criteria")
            crit, ord_val = V.force(pair[0]), V.force(pair[1])
            if isinstance(ord_val, (V.Logical, V.Text)) or (isinstance(ord_val, V.Number) and ord_val.value in (2.0, -1.0, 5.0)):
                raise _sort_invalid()
            if isinstance(crit, V.Function) and isinstance(ord_val, V.Null):
                raise _sort_invalid()
            descending = _order(ord_val)
            if isinstance(crit, V.Text):
                if crit.value not in names:
                    raise _sort_invalid()
                specs.append((names.index(crit.value), descending))
            elif isinstance(crit, V.Function):
                if len(crit.params) != 1:
                    raise _sort_invalid()
                specs.append((crit, descending))
            else:
                raise _unsupported("sort criteria")
        else:
            raise _items(item)
    return specs


def _sorted_rows(table: V.Table, specs: list) -> list:
    names = _names_of(table)
    # Decorate: compute keys for each spec across all rows once
    # Each row is represented as: [computed_key_0, computed_key_1, ..., orig_index, orig_row]
    num_specs = len(specs)
    computed_rows = []
    for orig_idx, row in enumerate(table.rows):
        rec = None
        row_keys = []
        for spec, _desc in specs:
            if isinstance(spec, int):
                row_keys.append(V.force(row[spec]))
            else:
                if rec is None:
                    rec = _record(names, row)
                row_keys.append(V.force(_apply(spec, rec)))
        computed_rows.append(row_keys + [orig_idx, row])

    # Sort stably for each spec in reverse order
    for spec_pos, (spec, descending) in enumerate(reversed(specs)):
        k_pos = num_specs - 1 - spec_pos
        if not isinstance(spec, int) and _fn_is_constant_key(spec):
            continue
        try:
            computed_rows.sort(key=cmp_to_key(lambda a, b, kp=k_pos: compare(a[kp], b[kp])),
                               reverse=descending)
        except MError as e:
            if "We cannot apply operator <" in str(e) and any(kind == "any" for _, kind in table.columns):
                raise _unsupported("sort on table with uncomparable values")
            raise

    return [cr[-1] for cr in computed_rows]


class _SortTag:
    """JOIN1 pass 2: the tag of an unbuffered Table.Sort result. orig = the rows before the first sort of the chain,
    perm[k] = the orig index of sorted row k, keys[o] = the last sort's key values of orig row o, descs = its
    descending flags. A join reads the sorted rows (physical sort); a fused ExpandTableColumn(NestedJoin(...)) uses
    orig rows with the last sort applied to its output."""

    __slots__ = ("orig", "perm", "keys", "descs")

    def __init__(self, orig: tuple, perm: tuple, keys: tuple, descs: tuple) -> None:
        self.orig, self.perm, self.keys, self.descs = orig, perm, keys, descs


def _sort_keys(table: V.Table, specs: list) -> list:
    names = _names_of(table)
    out = []
    for row in table.rows:
        rec = None
        row_keys = []
        for spec, _desc in specs:
            if isinstance(spec, int):
                row_keys.append(V.force(row[spec]))
            else:
                if rec is None:
                    rec = _record(names, row)
                row_keys.append(V.force(_apply(spec, rec)))
        out.append(tuple(row_keys))
    return out


# ---- SORT2 pass 2: a pending Table.Sort (lazy sort) -----------------------------------------------------------
# Measured (corpus1/sort2 model.py): Table.Group (GroupKind.Global), Table.Pivot and Table.Distinct(cols) ignore a
# pending Table.Sort when the steps between the sort and them pass it (PASS list); they see the sorted rows after a
# BLOCK step, after Table.Buffer, and for GroupKind.Local. A step that is in neither list is decided at the consumer:
# the sorted view and the base rows are both computed and must agree, else the explicit gap.
class _Pend:
    """base = the rows the chain shows when the sort is ignored (a plain Table; None = not computable), gap = a step
    whose effect on the sort is not measured, criteria = the criteria of the last Table.Sort, key_names = its key
    column names (None when a key is a function), resorted = a second Table.Sort in the chain."""

    __slots__ = ("base", "gap", "criteria", "key_names", "resorted")

    def __init__(self, base, gap: bool, criteria, key_names, resorted: bool) -> None:
        self.base, self.gap, self.criteria, self.key_names, self.resorted = base, gap, criteria, key_names, resorted


_PEND_CONSUMERS = frozenset({"_group", "_pivot", "_distinct", "_sort"})  # read or create the pending sort themselves
_PEND_ALWAYS_PASS = frozenset({"_select_rows", "_value_replace_metadata"})
_PEND_IDENTITY_PASS = frozenset({"_remove_first_n", "_rename_columns", "_transform_column_names", "_transform_columns"})
_PEND_REORDER = frozenset({"_reorder_columns"})  # passes only when the column order does not change
_PEND_PROJECTIONS = frozenset({"_select_columns", "_remove_columns"})  # passes when every key stays in the same order
# steps that observe the sorted rows (measured): the sort is applied, the pending sort is dropped
_PEND_BLOCK = frozenset({
    "_buffer", "_add_index_column", "_first_n", "_range", "_last_n", "_remove_last_n", "_reverse_rows",
    "_transform_column_types", "_replace_value_table", "_replace_matching_rows", "_replace_rows",
    "_replace_error_values", "_select_rows_with_errors", "_fill_down", "_fill_up", "_remove_rows_with_errors",
    "_remove_matching_rows", "_insert_rows", "_from_rows", "_from_columns", "_from_list", "_from_value",
    "_remove_rows", "_transform_rows", "_alternate_rows", "_split_at", "_partition", "_demote_headers",
    "_promote_headers", "_unpivot", "_unpivot_other_columns", "_to_rows", "_to_columns", "_to_records", "_to_list",
    "_join_algorithm", "_nested_join_checked", "_add_join_column", "_add_rank_column",
})
_PEND_GAP_TEXT = "pending Table.Sort followed by a step whose effect on the sort is not measured"


def _plain(t: V.Table) -> V.Table:
    import dataclasses
    return dataclasses.replace(t, pend=None) if t.pend is not None else t


def _sort_key_names(t: V.Table, criteria: MValue):
    """The sort key column names of a Table.Sort (None when a key is a function of the row)."""
    specs = _sort_specs(t, criteria)
    keep = [k for k, (spec, _d) in enumerate(specs) if isinstance(spec, int) or not _fn_is_constant_key(spec)]
    names = _names_of(t)
    out = [names[specs[k][0]] if isinstance(specs[k][0], int) else None for k in keep]
    return None if any(n is None for n in out) else tuple(out)


def _attach_sort_pend(t: V.Table, criteria: MValue, result):
    """Record the pending sort on the result of Table.Sort (the rows of t are the base unless t is pending already)."""
    import dataclasses
    if not isinstance(result, V.Table):
        return result
    key_names = _sort_key_names(t, criteria)
    identity = len(result.rows) == len(t.rows) and all(a is b for a, b in zip(result.rows, t.rows))
    p = t.pend
    if p is None:
        if identity:  # no effect: nothing to ignore
            return result
        return dataclasses.replace(result, pend=_Pend(V.Table(t.columns, t.rows), False, criteria, key_names, False))
    names = None if p.key_names is None or key_names is None else tuple(p.key_names) + tuple(key_names)
    return dataclasses.replace(result, pend=_Pend(p.base, p.gap, criteria, names, True))


def _pend_sort(table: MValue, criteria: MValue) -> MValue:
    t = _table(table)
    return _attach_sort_pend(t, criteria, _sort(t, criteria))


def _pend_view(t: V.Table, run, compare: bool = False):
    """The value of a consumer (Group Global, Pivot, Distinct(cols)) of a pending sort. Ignored when the steps pass it;
    with an unmeasured step (or compare=True) the sorted view and the base rows are both computed and must agree."""
    p = t.pend
    if p is None:
        return run(t)
    if p.base is None:
        raise _unsupported(_PEND_GAP_TEXT)
    if not (p.gap or compare):
        return run(p.base)
    sorted_value = run(_plain(t))
    try:
        ignored_value = run(p.base)
        same = to_canonical(sorted_value) == to_canonical(ignored_value)
    except MError:
        same = False
    if same:
        return sorted_value
    raise _unsupported(_PEND_GAP_TEXT)


def _pend_group(table: MValue, keys: MValue, aggregates: MValue, kind: MValue, comparer: MValue) -> MValue:
    t = _table(table)
    if _group_kind(kind) == _GROUP_LOCAL:  # GroupKind.Local sees the sorted rows
        return _group(_plain(t), keys, aggregates, kind, comparer)
    return _pend_view(t, lambda tt: _group(tt, keys, aggregates, kind, comparer))


def _pend_pivot(table: MValue, values: MValue, attribute: MValue, value_column: MValue, aggregate: MValue) -> MValue:
    return _pend_view(_table(table), lambda tt: _pivot(tt, values, attribute, value_column, aggregate))


def _pend_distinct(table: MValue, criteria: MValue) -> MValue:
    """Table.Distinct(Sort(T), criteria) = Sort(Distinct(T, criteria)) (measured for column criteria; whole-row Distinct
    answers the same in the probes 'sel_distinct', 'group_after_distinct', so it is treated the same way)."""
    import dataclasses
    t = _table(table)
    p = t.pend
    if p is None:
        return _distinct(_plain(t), criteria)
    if p.base is None:
        raise _unsupported(_PEND_GAP_TEXT)
    if isinstance(criteria, (V.Null, V.Function)) and len(p.base.rows) > 16:
        # whole-row Distinct with duplicate rows: the unstable introsort makes the two readings differ (not measured)
        if len(_distinct(p.base, criteria).rows) < len(p.base.rows):
            raise _unsupported("whole-row Table.Distinct under a pending Table.Sort with duplicate rows and more than 16 rows")
    if p.gap or p.resorted:
        sorted_value = _distinct(_plain(t), criteria)
        try:
            base_d = _distinct(p.base, criteria)
            same = to_canonical(sorted_value) == to_canonical(_sort(base_d, p.criteria))
        except MError:
            base_d, same = None, False
        if not same:
            raise _unsupported(_PEND_GAP_TEXT)
        # the views agree, but the ambiguity survives: the result keeps a pending sort (base = Distinct of the base
        # rows, gap set) so that a later step or consumer decides again instead of seeing silently sorted rows
        return dataclasses.replace(sorted_value, pend=_Pend(base_d, True, p.criteria, p.key_names, p.resorted))
    base_d = _distinct(p.base, criteria)
    res = _attach_sort_pend(base_d, p.criteria, _sort(base_d, p.criteria))
    if t.top_tag is not None and isinstance(res, V.Table) and res.top_tag is not None:
        # SORT1 keeps its gap: a top-N after Distinct of a sort with ties stays unmeasured (test_sort1)
        import dataclasses
        res = dataclasses.replace(res, top_tag=_unmeasured_after(t))
    return res


def _names_equal(a: V.Table, b: V.Table) -> bool:
    return [n for n, _k in a.columns] == [n for n, _k in b.columns]


def _propagate_pend(fn, fn_name: str, args: list, result):
    """Carry the pending sort through one step (called by _native). PASS steps re-run on the base rows, BLOCK steps
    drop the pending sort, any other step marks the gap (decided by comparison at the consumer)."""
    import dataclasses
    if not isinstance(result, V.Table):
        return result
    if fn_name == "_combine":
        items = [V.force(item) for item in V.force(args[0]).items] if isinstance(args[0], V.List) else []
        if not any(isinstance(x, V.Table) and x.pend is not None for x in items):
            return result
        if len(items) != 1:  # Combine of 2+ tables observes the sorted rows
            return dataclasses.replace(result, pend=None)
        src = items[0]
        base_args = [V.List((src.pend.base,)) if src.pend.base is not None else None] + list(args[1:])
    else:
        sources = [a for a in args if isinstance(a, V.Table) and a.pend is not None]
        if not sources:
            return result
        src = sources[0]
        base_args = [a.pend.base if isinstance(a, V.Table) and a.pend is not None else a for a in args]
    if result is src:
        return result
    if fn_name in _PEND_BLOCK:
        return dataclasses.replace(result, pend=None)
    p = src.pend
    base_res = None
    if fn_name == "_combine" or all(b is not None for b in base_args):
        try:
            value = fn(*base_args)
            base_res = value if isinstance(value, V.Table) else None
        except MError:
            base_res = None
    passed = None  # unmeasured unless decided below
    if fn_name in _PEND_ALWAYS_PASS or fn_name == "_combine":
        passed = True
    elif fn_name == "_remove_first_n":
        passed = len(result.rows) == len(src.rows)
    elif fn_name == "_transform_columns":
        passed = _names_equal(result, src) and isinstance(args[1], V.List) and not args[1].items
    elif fn_name in _PEND_IDENTITY_PASS or fn_name in _PEND_REORDER:
        # a column rename or reorder: identity passes; a real change depends on the consumer (named columns pass,
        # each _ observes the sort: answers 'reorder', 'rename_sel_ids', a5_selcols_perm), so it is decided by comparison
        passed = True if _names_equal(result, src) else None
    elif fn_name in _PEND_PROJECTIONS:
        if p.key_names is None:
            passed = None
        else:
            new_names = [n for n, _k in result.columns]
            base_names = [n for n, _k in src.columns]
            if not set(p.key_names) <= set(new_names):
                passed = False  # a projection that drops a sort key: the sort is applied (measured)
            elif new_names == [n for n in base_names if n in new_names]:
                passed = True
            else:
                passed = None  # keeps the keys, changes the column order: decided by comparison
    if passed is False:  # FIX3a: marked, so that a Table.Pivot right after it refuses (pivot_ord_id, see _pivot)
        return dataclasses.replace(result, pend=None, sort_dropped=True)
    gap = p.gap or passed is None
    if base_res is None:
        base = None
    else:
        base = base_res
    return dataclasses.replace(result, pend=_Pend(base, gap, p.criteria, p.key_names, p.resorted))



# the pending-sort wrappers keep the names of the consumers (the _native wrapper and the budget frames read them)
_pend_sort.__name__ = "_sort"
_pend_group.__name__ = "_group"
_pend_pivot.__name__ = "_pivot"
_pend_distinct.__name__ = "_distinct"

def _sort_order_cmp(keys: list, descs: tuple):
    def cmp(a: int, b: int) -> int:
        ka, kb = keys[a], keys[b]
        for x, y, desc in zip(ka, kb, descs):
            c = compare(x, y)
            if c:
                return -c if desc else c
        return 0
    return cmp


def _sort(table: MValue, criteria: MValue) -> MValue:
    """Table.Sort: the .NET introsort order (JOIN1 pass 2; ties above 16 rows are not stable)."""
    t = _table(table)
    specs = _sort_specs(t, criteria)
    # a constant key (a function whose value does not depend on the row) is never compared (as before JOIN1)
    keep = [k for k, (spec, _d) in enumerate(specs) if isinstance(spec, int) or not _fn_is_constant_key(spec)]
    descs = tuple(bool(specs[k][1]) for k in keep)

    def reduce(rows_keys: list) -> list:
        return [tuple(row[k] for k in keep) for row in rows_keys]

    untyped = any(kind == "any" for _, kind in t.columns)
    if t.sort_tag is True:  # a step between a sort and this one: keep the rows sorted, no fused view
        keys = reduce(_sort_keys(t, specs))
        order = _introsort(list(range(len(t.rows))), keys, descs, untyped)
        return V.Table(t.columns, tuple(t.rows[k] for k in order), keys=t.keys,
                       keys_unmeasured=t.keys_unmeasured, sort_tag=True,
                       top_tag=_TopTag(keys, descs, tuple(order), _kept_cols(t, specs, keep)))
    keys = reduce(_sort_keys(t, specs))
    order = _introsort(list(range(len(t.rows))), keys, descs, untyped)
    rows = tuple(t.rows[k] for k in order)
    top = _TopTag(keys, descs, tuple(order), _kept_cols(t, specs, keep))  # SORT1: the rows entering this sort are the entries of its fused top-N
    if isinstance(t.sort_tag, _SortTag):
        orig = t.sort_tag.orig
        perm = tuple(t.sort_tag.perm[k] for k in order)
        orig_keys = reduce(_sort_keys(V.Table(t.columns, orig), specs))
    else:
        orig = t.rows
        perm = tuple(order)
        orig_keys = keys
    tag = _SortTag(orig, perm, tuple(orig_keys), descs)
    return V.Table(t.columns, rows, keys=t.keys, keys_unmeasured=t.keys_unmeasured, sort_tag=tag, top_tag=top)


def _kept_cols(t: V.Table, specs: list, keep: list) -> tuple:
    names = _names_of(t)
    return tuple(names[specs[k][0]] if isinstance(specs[k][0], int) else None for k in keep)


def _introsort(items: list, keys: list, descs: tuple, untyped: bool = True) -> list:
    try:
        return J.intro_sort(items, _sort_order_cmp(keys, descs))
    except MError as e:
        # as before JOIN1: the engine gap only for a table with an untyped column; otherwise Power BI's error
        if untyped and "We cannot apply operator <" in str(e):
            raise _unsupported("sort on table with uncomparable values")
        raise


def _extreme_rows(table: V.Table, column: MValue, descending: bool) -> list:
    """SORT1 (R4): Table.Max / Table.Min: the extreme row; among tied extreme values Power BI answers the LAST one in
    table order (value order of R5 through compare)."""
    if isinstance(column, V.List):
        # FIX7b item 3 (probe P4.10): Table.Min(t, {"Col", Order.Descending}) with one column pair; Table.Max with a
        # list criteria is not measured and is refused
        if descending:
            raise _unsupported("Table.Max with a list criteria")
        items = [V.force(i) for i in column.items]
        if len(items) != 2 or not isinstance(items[0], V.Text) or not isinstance(items[1], V.Number) \
                or items[1].value not in (0.0, 1.0):
            raise _unsupported("Table.Min with this list criteria")
        return _extreme_rows(table, items[0], items[1].value == 1.0)
    if isinstance(column, V.Function):
        # FIX7 item 2 (c4_165 min_func), FIX7c item 2 (probe 9.1): Table.Min / Table.Max(t, each f) keep the row with the
        # lowest / highest f; ties give the last row (saved FIX7B-29, probe 9.1)
        if len(column.params) != 1:
            raise _unsupported("Table.Min / Table.Max with a function criteria of this arity")
        names = _names_of(table)
        keyed = [(V.force(_apply(column, _record(names, row))), row) for row in table.rows]
        best = None
        best_key = None
        for key, row in keyed:
            if best is None:
                best, best_key = row, key
                continue
            if (compare(key, best_key) >= 0) if descending else (compare(key, best_key) <= 0):
                best, best_key = row, key
        if best is None:
            return []
        # FIX7c: Power BI is inconsistent on a tie for the extreme key (probe 8.8: Min gives the first tied row; probe 9.1:
        # Max gives the last), so a tie on the extreme key is refused for both, typed and untyped
        if sum(1 for key, _ in keyed if compare(key, best_key) == 0) > 1:
            raise _unsupported("Table.Min / Table.Max with a function criteria and rows that tie on the extreme key "
                               "(Power BI's pick among them is not reproducible)")
        return [best]
    if not isinstance(column, V.Text):
        raise _sort_invalid()
    name = column.value
    names = _names_of(table)
    if name not in names:
        raise _sort_invalid()
    idx = names.index(name)
    untyped = any(kind == "any" for _, kind in table.columns)
    best = None
    best_key = None
    try:
        for row in table.rows:
            key = V.force(row[idx])
            if best is None:
                best, best_key = row, key
                continue
            c = compare(key, best_key)
            if (c >= 0) if descending else (c <= 0):
                best, best_key = row, key
    except MError as e:
        if untyped and "We cannot apply operator <" in str(e):
            raise _unsupported("sort on table with uncomparable values")
        raise
    return [] if best is None else [best]


def _same_key(a, b) -> bool:
    """FIX7c item 3: two sort keys are equal (a tuple key: every part equal; null equals null)."""
    if isinstance(a, tuple):
        return all(compare(x, y) == 0 for x, y in zip(a, b))
    return compare(a, b) == 0


TIE_MESSAGE = "MinN / MaxN with rows that have equal sort keys at the selection or its boundary (Power BI's order among them is not reproducible)"


def _tie_guard(t: V.Table, keys: list, chosen: list) -> None:
    """FIX7c item 3: MinN / MaxN refuse when a chosen row (the selection, or the first row after it) shares its sort key
    with another row of the table. Ties entirely outside the selection and the boundary are fine. Typed and untyped
    tables alike (FIX7c probes 10.x: Power BI's answers on untyped tables are not the heap order either)."""
    for i in chosen:
        for j in range(len(keys)):
            if j != i and _same_key(keys[i], keys[j]):
                raise _unsupported(TIE_MESSAGE)


def _top_extreme(t: V.Table, column: MValue, descending: bool, count: MValue) -> list:
    """SORT1 (R2): Table.MaxN / MinN: the fused top-N. A pending Table.Sort gives its own top-N (see _top_rows); else the
    heap runs over the table rows in table order with the column's comparer."""
    if not isinstance(column, V.Text) or column.value not in _names_of(t):
        raise _sort_invalid()
    cnt = _count(count)
    tag = t.top_tag
    if (tag is not None and tag.ent is not None and tag.cols == (column.value,)
            and tuple(tag.descs) == (bool(descending),)):
        return _top_rows(t, cnt)  # the measured case: MaxN/MinN on the sort's own key and direction
    idx = _names_of(t).index(column.value)
    untyped = any(kind == "any" for _, kind in t.columns)
    try:
        keys = _sort_keys(t, [(idx, descending)])
        cmp = _sort_order_cmp(keys, (descending,))
        order = J.top_n(list(range(len(t.rows))), cnt, cmp)
    except MError as e:
        if untyped and "We cannot apply operator <" in str(e):
            raise _unsupported("sort on table with uncomparable values")
        raise
    return [t.rows[k] for k in order]


def _max(table: MValue, column: MValue, default: MValue) -> MValue:
    t = _table(table)
    rows = _extreme_rows(t, column, True)
    return _record(_names_of(t), rows[0]) if rows else default


def _min(table: MValue, column: MValue, default: MValue) -> MValue:
    t = _table(table)
    rows = _extreme_rows(t, column, False)
    return _record(_names_of(t), rows[0]) if rows else default


def _extreme_result(t: V.Table, column: MValue, descending: bool, rows: list) -> V.Table:
    """A MaxN / MinN result: its order is the heap order (unmeasured for a further top-N with tied keys)."""
    idx = _names_of(t).index(column.value)
    keys = _sort_keys(t, [(idx, descending)])
    return V.Table(t.columns, tuple(rows), top_tag=_TopTag(keys, (bool(descending),), None, (column.value,)))


def _top_by_function(t: V.Table, fn: V.Function, descending: bool, count: MValue) -> list:
    """FIX7b item 3 (probes P4.9, P6.4): MinN / MaxN(t, each f, count) sort the rows by f(row) and keep count rows."""
    cnt = _count(count)
    names = _names_of(t)
    keys = [V.force(_apply(fn, _record(names, row))) for row in t.rows]

    def cmp(a: int, b: int) -> int:
        c = compare(keys[a], keys[b])
        return -c if descending else c

    _tie_guard(t, keys, J.top_n(list(range(len(t.rows))), cnt + 1, cmp)[:cnt + 1])  # FIX7c item 3 (function form)
    order = J.top_n(list(range(len(t.rows))), cnt, cmp)
    return [t.rows[k] for k in order]


def _top_while(t: V.Table, column: MValue, predicate: V.Function, descending: bool) -> list:
    """FIX7 item 2 (c4_165 minn_cond), FIX7b item 3 (probes P6.1, P6.2): MinN / MaxN(t, column, each cond) keep the rows
    in ascending (MinN) or descending (MaxN) order while cond holds: a TAKE-WHILE over the sorted rows."""
    if not isinstance(column, V.Text) or column.value not in _names_of(t):
        raise _sort_invalid()
    if len(predicate.params) != 1:
        raise _unsupported("predicate function with arity != 1")
    idx = _names_of(t).index(column.value)
    keys = _sort_keys(t, [(idx, descending)])
    cmp = _sort_order_cmp(keys, (descending,))
    order = J.top_n(list(range(len(t.rows))), len(t.rows), cmp)
    names = _names_of(t)
    kept = []  # FIX7c item 3: the kept rows and the boundary row (first row whose predicate fails) are the chosen rows
    boundary = []
    for k in order:
        verdict = _apply(predicate, _record(names, t.rows[k]))
        if not isinstance(verdict, V.Logical):
            raise _unsupported("predicate returning non-logical value")
        if not verdict.value:
            boundary = [k]
            break
        kept.append(k)
    _tie_guard(t, keys, kept + boundary)
    return [t.rows[k] for k in kept]


def _function_result(t: V.Table, rows: list) -> V.Table:
    return V.Table(t.columns, tuple(rows))


def _max_n(table: MValue, column: MValue, count: MValue) -> MValue:
    t = _table(table)
    if isinstance(column, V.List):
        raise _unsupported("Table.MaxN with a list criteria")
    if isinstance(column, V.Function):
        if isinstance(count, V.Function):
            raise _unsupported("Table.MaxN with a function criteria and a condition")
        return _function_result(t, _top_by_function(t, column, True, count))
    if isinstance(count, V.Function):
        return _extreme_result(t, column, True, _top_while(t, column, count, True))
    rows = _top_extreme(t, column, True, count)
    return _extreme_result(t, column, True, rows)


def _min_n(table: MValue, column: MValue, count: MValue) -> MValue:
    t = _table(table)
    if isinstance(column, V.List):
        raise _unsupported("Table.MinN with a list criteria")
    if isinstance(column, V.Function):
        if isinstance(count, V.Function):
            raise _unsupported("Table.MinN with a function criteria and a condition")
        return _function_result(t, _top_by_function(t, column, False, count))
    if isinstance(count, V.Function):
        return _extreme_result(t, column, False, _top_while(t, column, count, False))
    rows = _top_extreme(t, column, False, count)
    return _extreme_result(t, column, False, rows)


def _equation_keys(names: list, criteria: V.Record, equation: MValue):
    """FIX7 item 5 (c4_162, c4_166): an equationCriteria of one column name or a list of names (c4_162 equation_cols,
    equation_col_text; c4_166/c4_167 "Id", "Name"). None means every field of the record (the default)."""
    if isinstance(equation, V.Null):
        return None
    if isinstance(equation, V.Text):
        cols = [equation.value]
    elif isinstance(equation, V.List) and all(isinstance(V.force(i), V.Text) for i in equation.items):
        cols = [V.force(i).value for i in equation.items]
    else:
        raise _unsupported("equationCriteria argument")
    fields = [f for f, _ in criteria.fields]
    if not cols or any(c not in names or c not in fields for c in cols):
        raise _unsupported("equationCriteria argument for columns outside the record or table")
    return cols


def _matches_on(names: list, row: tuple, criteria: V.Record, keys) -> bool:
    if keys is None:
        return _projection_matches(names, row, criteria)
    return all(_equals(V.force(row[names.index(k)]), V.force(criteria.get(k))) for k in keys)


def _contains(table: MValue, record: MValue, equation: MValue = V.Null()) -> MValue:
    t = _table(table)
    criteria = _record_arg(record)
    names = _names_of(t)
    keys = _equation_keys(names, criteria, equation)
    return V.Logical(any(_matches_on(names, row, criteria, keys) for row in t.rows))


def _contains_any(table: MValue, records: MValue, equation: MValue = V.Null()) -> MValue:
    t = _table(table)
    names = _names_of(t)
    criteria = [_record_arg(item) for item in _items(records)]
    # FIX7 item 5 (c4_163 any_hit, c4_268 any): the equationCriteria column names pick the matching fields
    pairs = [(c, _equation_keys(names, c, equation)) for c in criteria]
    return V.Logical(any(_matches_on(names, row, c, keys) for row in t.rows for c, keys in pairs))


def _position_matches(names: list, row: tuple, criteria: V.Record, keys) -> bool:
    """FIX7b item 2 (probes P3.7, P5.4, P5.8): without an equation a position needs WHOLE-row equality (a partial record
    finds nothing), unlike Table.Contains, which accepts a partial record."""
    if keys is None:
        if sorted(f for f, _ in criteria.fields) != sorted(names):
            return False
    return _matches_on(names, row, criteria, keys)


def _position_of(table: MValue, record: MValue, occurrence: MValue, criteria_fn: MValue) -> MValue:
    # FIX7 item 5 (c4_166, c4_167): Occurrence.First / Last / All and an equation column are measured
    t = _table(table)
    criteria = _record_arg(record)
    names = _names_of(t)
    keys = _equation_keys(names, criteria, criteria_fn)
    hits = [pos for pos, row in enumerate(t.rows) if _position_matches(names, row, criteria, keys)]
    mode = _occurrence(occurrence)
    if mode == _ALL:
        return V.List(tuple(V.Number(float(p)) for p in hits))
    if not hits:
        return V.Number(-1.0)
    return V.Number(float(hits[0] if mode == _FIRST else hits[-1]))


def _matches_all_rows(table: MValue, predicate: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    for row in t.rows:
        if not _truth(_apply(predicate, _record(names, row))):
            return V.Logical(False)
    return V.Logical(True)


def _matches_any_rows(table: MValue, predicate: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    for row in t.rows:
        if _truth(_apply(predicate, _record(names, row))):
            return V.Logical(True)
    return V.Logical(False)


def _cell_has_text(value: MValue, needle: str) -> bool:
    """Table.FindText looks at text inside a cell: a text value, or text inside a record's fields or a list's items
    (any depth). Numbers, dates and logicals never match, and a nested table is not searched (review 3 rows
    r3_162..r3_176)."""
    value = V.force(value)
    if isinstance(value, V.Text):
        return needle in value.value
    if isinstance(value, V.Record):
        return any(_cell_has_text(value.get(field), needle) for field in value.names())
    if isinstance(value, V.List):
        return any(_cell_has_text(item, needle) for item in value.items)
    return False


def _row_has_text(row: tuple, needle: str) -> bool:
    return any(_cell_has_text(cell, needle) for cell in row)


def _find_text(table: MValue, text: MValue) -> MValue:
    t = _table(table)
    needle = _text(text)
    return V.Table(t.columns, tuple(row for row in t.rows if _row_has_text(row, needle)))


def _select_rows(table: MValue, predicate: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    # Power BI answer (Task 214, item 41): a null predicate result drops the row instead of raising.
    kept = []
    try:
        for row in t.rows:
            verdict = _apply(predicate, _record(names, row))
            if isinstance(verdict, V.Null):
                continue
            if _truth(verdict):
                kept.append(row)
    except MError as err:
        if not is_gap_message(err.message):
            err.unforced_select = True  # evaluator._try: Power BI keeps this error in a lazy table (try cannot catch it)
        raise
    return V.Table(t.columns, tuple(kept),
                   meta=None, keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _remove_rows(table: MValue, offset: MValue, count: MValue) -> MValue:
    t = _table(table)
    start = _count(offset)
    n = _count_or(count, 1)
    if start + n > len(t.rows):
        raise _unsupported("removal past the last row")
    return V.Table(t.columns, t.rows[:start] + t.rows[start + n:],
                   keys=(), keys_unmeasured=False)


def _insert_rows(table: MValue, offset: MValue, records: MValue) -> MValue:
    t = _table(table)
    start = _count(offset)
    if start > len(t.rows):
        raise _unsupported("insertion past the last row")
    names = _names_of(t)
    new_rows = []
    for item in _items(records):
        record = _record_arg(item)
        if sorted(record.names()) != sorted(names):
            raise _unsupported("inserted record whose fields differ from the columns")
        cells = tuple(record.get(name) for name in names)
        for (_name, kind), cell in zip(t.columns, cells):
            _check_cell(cell, kind)
        new_rows.append(cells)
    return V.Table(t.columns, t.rows[:start] + tuple(new_rows) + t.rows[start:])


def _transform_rows(table: MValue, transform: MValue) -> MValue:
    t = _table(table)
    if not isinstance(transform, V.Function):
        raise V.convert_error(transform, V.TypeValue("function"))
    names = _names_of(t)
    # FIX26e: the element decides lazily whether its row is a whole-row error (both kinds)
    return V.List(tuple(V.Thunk(lambda row=row: _transform_row_cell(row, transform, names)) for row in t.rows))


def _single_row(table: MValue) -> MValue:
    t = _table(table)
    if len(t.rows) > 1:
        raise MError("Expression.Error", "There were too many elements in the enumeration to complete the operation.",
                     fmt="There were too many elements in the enumeration to complete the operation.")
    if len(t.rows) < 1:
        raise MError("Expression.Error", "There weren't enough elements in the enumeration to complete the operation.",
                     fmt="There weren't enough elements in the enumeration to complete the operation.")
    return _record(_names_of(t), t.rows[0])


def _alternate_rows(table: MValue, offset: MValue, skip: MValue, take: MValue) -> MValue:
    t = _table(table)
    start = _integer(offset, 0)
    if start < 0:
        raise MError("Expression.Error", "The 'offset' argument is out of range.",
                     fmt="The 'offset' argument is out of range.")
    s = _count(skip)
    k = _count(take)
    if s == 0 and k == 0:
        raise _unsupported("skip and take both zero in AlternateRows")
    kept = list(t.rows[:start])
    i = start
    n = len(t.rows)
    while i < n:
        i += s
        if i >= n:
            break
        kept.extend(t.rows[i:i + k])
        i += k
    return V.Table(t.columns, tuple(kept))


def _expand_list_column(table: MValue, column: MValue) -> MValue:
    t = _table(table)
    col_name = _text(column)
    idx = _index(t, col_name)
    if t.meta and t.meta.has("FirstRowMayContainHeaders"):
        base, type_name, _ = _parts(t.columns[idx][1])
        if base == "list" or type_name == "List.Type":
            raise _unsupported("Table.ExpandListColumn on Csv.Document table with ExtraValues.List")
    decl = _decl_of(t.columns[idx][1])  # KIND1: the item kind of a declared list type; otherwise any
    if decl is not None and decl[0] == "table":  # guess (measured l5_T_tbl): a list of a declared table type gives record
        col_type = _col("Record.Type", True)
    elif decl is not None and decl[0] == "item":  # the expanded items are nullable (measured r3_r3_r3_eln_4: IsNullable true)
        col_type = _col(_parts(decl[1])[1], True)
    else:
        col_type = "any"
    columns = tuple(t.columns[:idx]) + ((col_name, col_type),) + tuple(t.columns[idx + 1:])
    rows = []
    for row in t.rows:
        cell = V.force(row[idx])
        if isinstance(cell, V.Null):
            rows.append(tuple(row[:idx]) + (V.Null(),) + tuple(row[idx + 1:]))
        elif isinstance(cell, V.List):
            if not cell.items:
                rows.append(tuple(row[:idx]) + (V.Null(),) + tuple(row[idx + 1:]))
            else:
                B.will_items(len(rows) + len(cell.items))  # LIM1: before the rows are built
                for item in cell.items:
                    rows.append(tuple(row[:idx]) + (item,) + tuple(row[idx + 1:]))
        else:
            def _raise_cell_err(c=cell):
                raise V.convert_error(c, V.TypeValue("list"))
            rows.append(tuple(row[:idx]) + (V.Thunk(_raise_cell_err),) + tuple(row[idx + 1:]))
    return V.Table(columns, tuple(rows))


def _replace_rows(table: MValue, offset: MValue, count: MValue, rows_arg: MValue) -> MValue:
    t = _table(table)
    start = _count(offset)
    n = _count(count)
    if start + n > len(t.rows):
        def _err():
            raise MError("Expression.Error", "The 'offset' or 'count' argument is out of range.")
        cols = tuple((col, "any") for col, _ in t.columns)
        return V.Table(cols, (tuple(V.Thunk(_err) for _ in t.columns),))
    names = _names_of(t)
    new_rows = []
    for item in _items(rows_arg):
        record = _record_arg(item)
        cells = tuple(record.get(name) for name in names)
        new_rows.append(cells)
    # FIX6 item 6 (saved answers c4_179, c4_180, c4_181): the replaced table keeps the original column types
    return V.Table(t.columns, t.rows[:start] + tuple(new_rows) + t.rows[start + n:])


def _replace_matching_rows(table: MValue, replacements: MValue, equation_criteria: MValue = V.Null()) -> MValue:
    _table(table)
    if isinstance(replacements, V.List):
        items = replacements.items
        # Measured error check for invalid replacement operations list (e.g. answers 24/25)
        if any(not (isinstance(V.force(it), V.List) and len(V.force(it).items) == 2) for it in items):
            raise MError("Expression.Error", "We expected a ListReplacementOperations value.",
                         fmt="We expected a ListReplacementOperations value.")
        # FIX7 item 4 (c4_182, c4_183, c4_184, c4_277) and FIX7b item 1 (probes P2.10, P3.1-P3.4, P5.10): each (old, new)
        # pair is applied in order. An equation column name matches on those columns; without one, the old record must
        # hold EVERY column of the table (a partial record replaces nothing).
        if not items:
            raise _unsupported("Table.ReplaceMatchingRows with an empty list of operations")
        t = _table(table)
        names = _names_of(t)
        # FIX7c item 1 (probes 7.1, 9.7-9.9): every pair is matched against the ORIGINAL rows at once (not one after
        # another). Two pairs with equal old records (or equal keys through an equation column) make Power BI fail with
        # an internal error, so they are refused.
        matches = []  # (key (name, value) pairs, new cells or None for a partial record, old field names)
        for item in items:
            pair = V.force(item)
            old = _record_arg(V.force(pair.items[0]))
            new = _record_arg(V.force(pair.items[1]))
            old_names = [f for f, _ in old.fields]
            if sorted(f for f, _ in new.fields) != sorted(names):
                raise _unsupported("Table.ReplaceMatchingRows with a replacement that is not the table's columns")
            if isinstance(equation_criteria, V.Null):
                if any(f not in names for f in old_names):
                    raise _unsupported("Table.ReplaceMatchingRows with columns outside the table")
                if sorted(old_names) != sorted(names):
                    # a partial record matches no row (its equal-record check still applies)
                    matches.append((tuple((k, V.force(old.get(k))) for k in old_names), None, old_names))
                    continue
                keys = list(names)
            elif isinstance(equation_criteria, V.Text):
                keys = [equation_criteria.value]
                if not keys or any(k not in names or k not in old_names for k in keys):
                    raise _unsupported("Table.ReplaceMatchingRows with columns outside the table")
            else:
                raise _unsupported("Table.ReplaceMatchingRows equation criteria")
            new_cells = tuple(new.get(n) for n in names)
            matches.append((tuple((k, V.force(old.get(k))) for k in keys), new_cells, old_names))
        for a in range(len(matches)):
            for b in range(a + 1, len(matches)):
                va, vb = dict(matches[a][0]), dict(matches[b][0])
                if isinstance(equation_criteria, V.Text) or sorted(matches[a][2]) == sorted(matches[b][2]):
                    same_key = all(_equals(va[k], vb[k]) for k in va) if isinstance(equation_criteria, V.Null) \
                        else all(_equals(va[k], vb[k]) for k in [equation_criteria.value])
                else:
                    same_key = False
                if same_key:
                    raise _unsupported("Table.ReplaceMatchingRows with two pairs that have equal old records (or equal "
                                       "keys through an equation column): Power BI fails there with an internal error, "
                                       "so this engine refuses")
        rows = []
        for row in t.rows:
            hit = None
            for key_pairs, new_cells, _ in matches:
                if new_cells is None:
                    continue
                if all(_equals(V.force(row[names.index(k)]), v) for k, v in key_pairs):
                    hit = new_cells
                    break
            rows.append(row if hit is None else hit)
        return V.Table(t.columns, tuple(rows))
    raise _unsupported("Table.ReplaceMatchingRows")


def _split_table(table: MValue, page_size: MValue) -> MValue:
    t = _table(table)
    size = _whole_count(page_size)
    if size <= 0:
        raise MError("Expression.Error", "The 'pageSize' argument is out of range.",
                     fmt="The 'pageSize' argument is out of range.")
    chunks = [V.Table(t.columns, t.rows[i:i + size]) for i in range(0, len(t.rows), size)]
    return V.List(tuple(chunks))


def _whole_count(value: MValue) -> int:
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    x = value.value
    if math.isfinite(x) and x == math.floor(x) and 0 <= x < 2 ** 31:
        return int(x)
    raise _unsupported("value that is not a non-negative whole number")


def _split_at(table: MValue, count: MValue) -> MValue:
    t = _table(table)
    # FIX7 item 6 (c4_185 splitat_neg): a negative whole count gives an empty first part and every row second
    if isinstance(count, V.Number) and math.isfinite(count.value) and count.value == math.floor(count.value) \
            and count.value < 0:
        n = 0
    else:
        n = _count(count)
    t1 = V.Table(t.columns, t.rows[:n])
    t2 = V.Table(t.columns, t.rows[n:])
    return V.List((t1, t2))


def _partition(table: MValue, column: MValue, groups: MValue, hash_fn: MValue) -> MValue:
    t = _table(table)
    idx = _index(t, _text(column))
    num_groups = _count(groups)
    # FIX7b item 5 (probe P1.8): the hash argument is checked before the zero-groups shortcut
    if not isinstance(hash_fn, V.Function):
        raise V.convert_error(hash_fn, V.TypeValue("function"))
    if num_groups == 0:
        return V.List(())  # FIX7 item 6 (c4_186 partition_zero): zero groups give an empty list
    buckets = [[] for _ in range(num_groups)]
    for row in t.rows:
        val = V.force(row[idx])
        bucket_val = V.force(_apply(hash_fn, val))
        if not isinstance(bucket_val, V.Number):
            raise _unsupported("hash result that is not a number")
        x = bucket_val.value
        if not (math.isfinite(x) and x == math.floor(x)):
            raise _unsupported("hash result that is not a whole number")
        # FIX7b item 5 (probe P1.7): the hash is a remainder with C# sign semantics; a negative remainder is in no group
        # and the row is dropped (5 with two groups is group 1, c4_186)
        b = int(math.fmod(x, num_groups))
        if b < 0:
            continue
        buckets[b].append(row)
    return V.List(tuple(V.Table(t.columns, tuple(b_rows)) for b_rows in buckets))


def _from_partitions(partition_column: MValue, partitions: MValue) -> MValue:
    col = _text(partition_column)
    if isinstance(partitions, V.List):
        for part in partitions.items:
            part_val = V.force(part)
            if isinstance(part_val, V.List) and len(part_val.items) >= 2:
                tbl_val = V.force(part_val.items[1])
                if isinstance(tbl_val, V.Table):
                    if col in _names_of(tbl_val):
                        raise _exists(col)
    raise _unsupported("Table.FromPartitions")


def _table_partition_key(table: MValue) -> MValue:
    _table(table)
    return V.Null()


def _table_partition_values(table: MValue) -> MValue:
    _table(table)
    return V.Table((), [()])


_RANK_COMPETITION = 0
_RANK_DENSE = 1
_RANK_ORDINAL = 2


def _add_rank_column(table: MValue, new_name: MValue, criteria: MValue, options: MValue) -> MValue:
    t = _table(table)
    name = _text(new_name)
    if name in _names_of(t):
        raise _exists(name)
    rank_kind = _RANK_COMPETITION
    if not isinstance(options, V.Null):
        rec = _record_arg(options)
        if rec.has("RankKind"):
            rk = V.force(rec.get("RankKind"))
            if isinstance(rk, V.Number):
                rank_kind = int(rk.value)
            else:
                raise _unsupported("RankKind option that is not a number")
    specs = _rank_sort_specs(t, criteria)
    names = _names_of(t)
    spec_indices = [idx for idx, _ in specs]
    decorated = []
    for orig_idx, row in enumerate(t.rows):
        key_vals = tuple(V.force(row[idx]) for idx in spec_indices)
        decorated.append((orig_idx, key_vals, row))
    # SORT1 (R3): the rows come out in Power BI's Table.Sort order (introsort, ties not stable), ranks from that order
    untyped = any(kind == "any" for _, kind in t.columns)
    order = _introsort(list(range(len(decorated))), [d[1] for d in decorated],
                       tuple(bool(descending) for _idx, descending in specs), untyped)
    decorated = [decorated[k] for k in order]
    ranked_rows = []
    dense_rank = 0
    competition_rank = 0
    ordinal_rank = 0
    prev_key = None
    for i, (orig_idx, key_vals, row) in enumerate(decorated):
        ordinal_rank += 1
        if prev_key is None or any(compare(k1, k2) != 0 for k1, k2 in zip(key_vals, prev_key)):
            dense_rank += 1
            competition_rank = i + 1
            prev_key = key_vals
        if rank_kind == _RANK_COMPETITION:
            r = competition_rank
        elif rank_kind == _RANK_DENSE:
            r = dense_rank
        elif rank_kind == _RANK_ORDINAL:
            r = ordinal_rank
        else:
            raise _unsupported("unknown RankKind")
        ranked_rows.append(tuple(row) + (V.Number(float(r)),))
    new_col_kind = _col("Int64.Type", True)
    return V.Table(t.columns + ((name, new_col_kind),), tuple(ranked_rows))


def _transform_column_names(table: MValue, name_generator: MValue) -> MValue:
    t = _table(table)
    if not isinstance(name_generator, V.Function):
        raise V.convert_error(name_generator, V.TypeValue("function"))
    generated = [_text(_apply(name_generator, V.Text(name))) for name, _ in t.columns]
    # FIX9b: Power BI de-duplicates in two phases (40 measured probes, c5_134, batch 27). Phase 1: a column whose new
    # name equals its old name keeps it and reserves it. Phase 2: the other columns left to right take their new name
    # if it is free, else the first free of name1, name2, ... (the used set holds reserved and assigned names only).
    used = set()
    final = [None] * len(generated)
    for i, ((name, _), gen) in enumerate(zip(t.columns, generated)):
        if gen == name:
            final[i] = gen
            used.add(gen)
    for i, gen in enumerate(generated):
        if final[i] is not None:
            continue
        candidate = gen
        k = 0
        while candidate in used:
            k += 1
            candidate = f"{gen}{k}"
        final[i] = candidate
        used.add(candidate)
    return V.Table(tuple((n, kind) for n, (_, kind) in zip(final, t.columns)), t.rows)


def _first_value(table: MValue, default: MValue) -> MValue:
    t = _table(table)
    if t.rows:
        return V.force(t.rows[0][0])
    return default


def _contains_all_rows(table: MValue, rows_arg: MValue, equation: MValue = V.Null()) -> MValue:
    t = _table(table)
    names = _names_of(t)
    criteria = [_record_arg(item) for item in _items(rows_arg)]
    # FIX7 item 5 (c4_163 all_hit, c4_268 two): as ContainsAny, with the equationCriteria column names
    pairs = [(c, _equation_keys(names, c, equation)) for c in criteria]
    return V.Logical(all(any(_matches_on(names, row, c, keys) for row in t.rows) for c, keys in pairs))


def _position_of_any_rows(table: MValue, rows_arg: MValue, occurrence: MValue, criteria_fn: MValue) -> MValue:
    t = _table(table)
    names = _names_of(t)
    criteria = [_record_arg(item) for item in _items(rows_arg)]
    hits = []
    for pos, row in enumerate(t.rows):
        if any(_position_matches(names, row, c, _equation_keys(names, c, criteria_fn)) for c in criteria):
            hits.append(pos)
    mode = _occurrence(occurrence)
    if mode == _ALL:
        return V.List(tuple(V.Number(float(p)) for p in hits))
    if not hits:
        return V.Number(-1.0)
    return V.Number(float(hits[0] if mode == _FIRST else hits[-1]))


def _combine_columns_to_record(table: MValue, new_name: MValue, columns: MValue) -> MValue:
    t = _table(table)
    new_col = _text(new_name)
    cols_to_combine = _names(columns)
    _no_repeat(cols_to_combine)
    indices = [_index(t, c) for c in cols_to_combine]
    remaining_cols = [(name, kind) for j, (name, kind) in enumerate(t.columns) if j not in indices]
    remaining_names = {name for name, _ in remaining_cols}
    if new_col in remaining_names:
        raise _exists(new_col)
    # FIX6 item 4 (saved answers c4_187, c4_188 fields/cols_after, c4_230, c4_276): the new column takes the place of
    # the combined columns. FIX6b B1 rule (inferred from those saved shapes, a guess beyond them): the new column sits
    # at (table index of the LAST listed column) minus (number of listed columns before it in table order). The
    # record's field order is the list order.
    # Empty column list: the only measured shape is c4_188 empty_cols (3 columns, new column at index 2 = the last
    # position before the table's last column). Taken as a guess from that one case.
    if not indices:
        start = max(len(remaining_cols) - 1, 0)
    else:
        last = indices[-1]
        start = last - sum(1 for i in indices if i < last)
    new_columns = tuple(remaining_cols[:start]) + ((new_col, "record~Record.Type~0"),) + tuple(remaining_cols[start:])
    new_rows = []
    for row in t.rows:
        rec_fields = tuple((cols_to_combine[pos], row[idx]) for pos, idx in enumerate(indices))
        rec = V.Record(rec_fields)
        rem_cells = tuple(row[j] for j in range(len(t.columns)) if j not in indices)
        new_rows.append(rem_cells[:start] + (rec,) + rem_cells[start:])
    return V.Table(new_columns, tuple(new_rows))


# FIX6b B2 scope: only these three aggregators are measured on an empty nested table (saved answers c4_197, c4_275,
# c4_230, c4_276). Named or as `each List.X(_)`. Every other aggregator refuses on that input.
_EMPTY_NESTED_AGGREGATORS = ("List.Count", "List.Sum", "List.Average")


def _empty_nested_aggregator_measured(agg_fn: V.Function) -> bool:
    if agg_fn.origin is None:
        return _library_name(agg_fn) in _EMPTY_NESTED_AGGREGATORS
    body = agg_fn.ast
    if agg_fn.origin != "closure" or not isinstance(body, A.Invocation) or len(body.args) != 1 \
            or len(agg_fn.params) != 1 or agg_fn.params[0].name != "_":
        return False
    target, arg = body.target, body.args[0]
    return (isinstance(target, A.Identifier) and not target.inclusive and target.name in _EMPTY_NESTED_AGGREGATORS
            and isinstance(arg, A.Identifier) and not arg.inclusive and arg.name == "_")


def _aggregate_table_column(table: MValue, column: MValue, aggregations: MValue) -> MValue:
    t = _table(table)
    col_name = _text(column)
    idx = _index(t, col_name)
    agg_specs = []
    for item in _items(aggregations):
        parts = _items(item)
        if len(parts) != 3:
            raise _unsupported("aggregation specification not length 3")
        agg_col = _text(parts[0])
        agg_fn = parts[1]
        new_name = _text(parts[2])
        if not isinstance(agg_fn, V.Function):
            raise V.convert_error(agg_fn, V.TypeValue("function"))
        agg_specs.append((agg_col, agg_fn, new_name))
    out_cols = list(t.columns[:idx])
    for agg_col, agg_fn, new_name in agg_specs:
        # FIX6b B1/B2: List.Count always returns a number (saved answers c4_197 N, c4_275 BigN are "number")
        is_count = agg_fn.origin is None and _library_name(agg_fn) == "List.Count"
        out_cols.append((new_name, "number" if is_count else "any"))
    out_cols.extend(t.columns[idx + 1:])
    new_rows = []
    for row in t.rows:
        nested = V.force(row[idx])
        if not isinstance(nested, V.Table):
            raise V.convert_error(nested, V.TypeValue("table"))
        agg_cells = []
        for agg_col, agg_fn, new_name in agg_specs:
            nested_idx = _index(nested, agg_col)
            if not nested.rows:
                # FIX6 item 7 / FIX6b B2 (saved answers c4_197, c4_275, c4_230, c4_276): Power BI aggregates an empty
                # nested table as one null row, so List.Count, List.Sum and List.Average receive a list holding one
                # null (List.Count 1, List.Sum and List.Average null). Other aggregators are not measured: refuse.
                if not _empty_nested_aggregator_measured(agg_fn):
                    raise _unsupported("Table.AggregateTableColumn aggregator over an empty nested table")
                col_list = V.List((V.Null(),))
            else:
                col_list = V.List(tuple(nested_row[nested_idx] for nested_row in nested.rows))
            val = V.Thunk(lambda agg_fn=agg_fn, col_list=col_list: _apply(agg_fn, col_list))
            agg_cells.append(val)
        new_rows.append(tuple(row[:idx]) + tuple(agg_cells) + tuple(row[idx + 1:]))
    return V.Table(tuple(out_cols), tuple(new_rows))


def _add_join_column(table1: MValue, key1: MValue, table2: MValue, key2: MValue, new_name: MValue) -> MValue:
    return _nested_join(table1, key1, table2, key2, new_name, V.Null())


def _approximate_row_count(table: MValue) -> MValue:
    t = _table(table)
    return V.Number(float(len(t.rows)))


def _stop_folding(table: MValue) -> MValue:
    return _table(table)


_RMR_PAIR_FORMAT = "The specified comparer doesn't have the correct format."


def _rmr_criteria(table: V.Table, criteria: MValue) -> tuple:
    """(names, comparers) of Table.RemoveMatchingRows' equationCriteria; comparers[k] is None for equality or the
    library comparer of column names[k]. Measured: null means every column, a name or a list of names means those
    columns, an empty list means no columns (every row matches), a flat {name, comparer} pair works, a list of
    {name, comparer} pairs is an error (one pair: the format message; two or more: the List-to-Function message)."""
    all_names = _names_of(table)
    if isinstance(criteria, V.Null):
        return list(all_names), [None] * len(all_names)
    if isinstance(criteria, V.Text):
        items = [criteria]
    elif isinstance(criteria, V.List):
        items = _items(criteria)
    else:
        raise _unsupported("equationCriteria argument")
    if not items or all(isinstance(item, V.Text) for item in items):
        names = [item.value for item in items]
        for name in names:
            if name not in all_names:
                raise _column_missing(name)
        return names, [None] * len(names)
    if len(items) == 2 and isinstance(items[0], V.Text) and isinstance(items[1], V.Function):
        if not _is_library_comparer(items[1]):
            raise V.generic_error(_RMR_PAIR_FORMAT)
        if items[0].value not in all_names:
            raise _column_missing(items[0].value)
        return [items[0].value], [items[1]]
    if all(isinstance(item, V.List) for item in items):
        if len(items) == 1:
            raise V.generic_error(_RMR_PAIR_FORMAT)
        raise V.convert_error(items[0], V.TypeValue("function"))
    raise _unsupported("equationCriteria argument")


def _remove_matching_rows(table: MValue, records: MValue, criteria_fn: MValue) -> MValue:
    t = _table(table)
    if isinstance(criteria_fn, V.Function):
        # measured: a bare comparer compares whole rows with each criteria record (r3_104..r3_126)
        if not _is_library_comparer(criteria_fn):
            raise _unsupported("equationCriteria function written in M")
        names = _names_of(t)
        # measured (r3_121..r3_123): a criteria record without exactly the table's columns matches no row
        bare_records = [record for record in (_record_arg(item) for item in _items(records))
                        if sorted(record.names()) == sorted(names)]

        def bare_matches(row: tuple) -> bool:
            return any(all(_same_bare(criteria_fn, row[i], record.get(name)) for i, name in enumerate(names))
                       for record in bare_records)

        return V.Table(t.columns, tuple(row for row in t.rows if not bare_matches(row)))
    names = _names_of(t)
    columns, comparers = _rmr_criteria(t, criteria_fn)
    criteria = [_record_arg(item) for item in _items(records)]

    def same(comparer, cell: MValue, value: MValue) -> bool:
        return _equals(cell, value) if comparer is None else _same_by(comparer, cell, value)

    def matches(row: tuple) -> bool:
        for record in criteria:
            if isinstance(criteria_fn, V.Null) and sorted(record.names()) != sorted(names):
                continue
            if any(name not in record.names() for name in columns):
                # no measured Power BI message for a criteria record that misses a criteria column (the rows are
                # UNREPRESENTABLE): an explicit engine gap, not an internal error
                raise _unsupported("criteria record without one of the criteria columns")
            if all(same(c, V.force(row[names.index(name)]), record.get(name))
                   for name, c in zip(columns, comparers)):
                return True
        return False

    return V.Table(t.columns, tuple(row for row in t.rows if not matches(row)))


def _error_check_indexes(t: V.Table, columns: MValue) -> list:
    """The column positions an error check looks at: all of them when null, the listed ones otherwise.

    An empty list means no columns (Power BI: nothing has an error). A text argument is refused.
    """
    if isinstance(columns, V.Null):
        return list(range(len(t.columns)))
    return [_index(t, _text(item)) for item in _items(columns)]


def _row_has_error_at(row: tuple, indexes: list) -> bool:
    for i in indexes:
        if _force_checked(row[i]) is not None:
            return True
    return False


def _select_rows_with_errors(table: MValue, columns: MValue) -> MValue:
    t = _table(table)
    indexes = _error_check_indexes(t, columns)
    return V.Table(t.columns, tuple(row for row in t.rows if _row_has_error_at(row, indexes)))


def _remove_rows_with_errors(table: MValue, columns: MValue) -> MValue:
    t = _table(table)
    indexes = _error_check_indexes(t, columns)
    # Keys are carried over, but Power BI's key propagation here is not measured: the central wrapper marks them
    # unmeasured, so Table.Keys and Value.Type of the result refuse instead of storing a value.
    return V.Table(t.columns, tuple(row for row in t.rows if not _row_has_error_at(row, indexes)),
                   keys=t.keys, keys_unmeasured=t.keys_unmeasured)


def _error_replacement_pairs(value: MValue) -> list:
    """{{column, value}, ...}, or one flat pair {column, value}."""
    items = _items(value)
    if items and isinstance(items[0], V.Text):
        if len(items) != 2:
            raise _unsupported("error replacement pair")
        return [(items[0].value, items[1])]
    pairs = []
    for item in items:
        pair = _items(item)
        if len(pair) != 2 or not isinstance(pair[0], V.Text):
            raise _unsupported("error replacement pair")
        pairs.append((pair[0].value, pair[1]))
    return pairs


def _force_checked(cell: MValue):
    """Force one cell for an error check. Returns the MError a real M error raised, or None when the cell is a value.

    FIX9 item 3 (c5_291, c5_292, c5_302, c5_337-339, c5_341, c5_342) and FIX9b: an engine refusal (a gap noted on this
    thread) is never a Power BI error cell. If the cell raises a refusal, or the gap counter moved while the cell was
    forced, the refusal is re-raised so error handling cannot turn it into null or drop the row."""
    before = V.engine_gap_count()
    try:
        V.force(cell)
    except MError as exc:
        if is_gap_message(exc.message) or V.engine_gap_count() != before:
            raise
        return exc
    if V.engine_gap_count() != before:
        raise V.same_gap_refusal(V.last_engine_gap_message() or "The error check is not supported by this engine yet.")
    return None


def _replace_error_values(table: MValue, errorReplacement: MValue) -> MValue:
    t = _table(table)
    pairs = _error_replacement_pairs(errorReplacement)
    replacement = {}
    for name, value in pairs:
        replacement[_index(t, name)] = value
    rows = []
    for row in t.rows:
        cells = list(row)
        for i, value in replacement.items():
            err = _force_checked(cells[i])
            if err is None or getattr(err, "row_kind", None):  # FIX26c: a whole-row error stays (Power BI, measured)
                continue
            cells[i] = value  # the column type is kept, as Power BI does
        rows.append(tuple(cells))
    # FIX27d (Power BI, measured): the named columns take the slots they occupy, in replacement-list order; their cells
    # and kinds move with them; unnamed columns keep their slots. A duplicate name keeps the table's order (as before).
    named = [_index(t, name) for name, _value in pairs]
    if len(set(named)) == len(named) and named:
        slots = sorted(named)
        source = list(range(len(t.columns)))
        for slot, column in zip(slots, named):
            source[slot] = column
        if source != list(range(len(t.columns))):
            rows = [tuple(row[j] for j in source) for row in rows]
            return V.Table(tuple(t.columns[j] for j in source), tuple(rows))
    return V.Table(t.columns, tuple(rows))


# ---- grouping, pivoting and reshaping -------------------------------------------

def _aggregates(value: MValue) -> list:
    out = []
    for item in _items(value):
        pair = _items(item)
        if len(pair) not in (2, 3) or not isinstance(pair[0], V.Text):
            raise _unsupported("aggregate list")
        if not isinstance(pair[1], V.Function):
            raise V.convert_error(pair[1], V.TypeValue("function"))
        explicit = None
        if len(pair) == 3:
            if not isinstance(pair[2], V.TypeValue):
                raise _unsupported("column type of an aggregate")
            explicit = _type_spec(pair[2])
        out.append((pair[0].value, pair[1], explicit))
    return out


def _group_kind(value: MValue) -> int:
    if isinstance(value, V.Null):
        return _GROUP_GLOBAL
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    x = value.value
    if math.isnan(x) or math.isinf(x) or x not in (_GROUP_LOCAL, _GROUP_GLOBAL):
        msg = "The value for a 'GroupKind.Type' enumeration was not one of the allowed values: 'GroupKind.Local, GroupKind.Global'."
        raise MError("Expression.Error", msg, fmt=msg)
    return int(x)


@_reveals_shape
def _group(table: MValue, keys: MValue, aggregates: MValue, kind: MValue, comparer: MValue) -> MValue:
    group_kind = _group_kind(kind)
    t = _table(table)
    key_names = _names(keys)
    # FIX16: an empty key list (a list value, e.g. {}) is the total row: all rows form one group (zero rows give none).
    if not key_names and not isinstance(keys, V.List):
        raise _unsupported("grouping without key columns")
    _no_repeat(key_names)
    key_indexes = [_index(t, name) for name in key_names]
    aggs = _aggregates(aggregates)
    _no_repeat_exists(key_names + [name for name, _fn, _kind in aggs])

    # Validate keys for hashability / equality key support
    for row in t.rows:
        _key(tuple(V.force(row[i]) for i in key_indexes))

    # FIX21 (Power BI answer check 2026-12-09, CORP11 c11_332): Comparer.OrdinalIgnoreCase and
    # Comparer.FromCulture("en-US", true) group text keys by the engine's OrdinalIgnoreCase fold; Comparer.Ordinal and
    # Comparer.FromCulture("en-US", false) group as ordinal. The group's key is the first-seen row's cells.
    fold_keys = False
    if not isinstance(comparer, V.Null):
        if not isinstance(comparer, V.Function):
            raise _unsupported("comparer argument of Table.Group")
        from .value_fns import case_fold_mode
        mode = case_fold_mode(comparer)
        if mode is True:
            _refuse_mixed_key_kinds(t, key_indexes)
            fold_keys = True
        elif mode is False:
            pass
        else:
            _refuse_unmeasured_comparer(t, key_indexes, group_kind, comparer)

    def cells_of(row) -> tuple:
        return tuple(V.force(row[i]) for i in key_indexes)

    rows = []
    if group_kind == _GROUP_LOCAL:
        grouped_runs: list[tuple[tuple, list]] = []
        for row in t.rows:
            key_cells = cells_of(row)
            if grouped_runs and _same_group_key(key_cells, grouped_runs[-1][0], fold_keys):
                grouped_runs[-1][1].append(row)
            else:
                grouped_runs.append((key_cells, [row]))
        for key_cells, members in grouped_runs:
            group_table = V.Table(t.columns, tuple(members), meta=t.meta, keys=t.keys, keys_unmeasured=t.keys_unmeasured)
            rows.append(key_cells + tuple(V.Thunk(lambda fn=fn, g=group_table: _apply(fn, g)) for _name, fn, _kind in aggs))
    else:
        # Fast hash-based path for Global grouping (O(N) instead of O(N^2))
        groups: dict = {}
        order = []
        for row in t.rows:
            key = _fold_key(cells_of(row)) if fold_keys else _key(cells_of(row))
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)
        for key in order:
            members = groups[key]
            key_cells = tuple(members[0][i] for i in key_indexes)
            group_table = V.Table(t.columns, tuple(members), meta=t.meta, keys=t.keys, keys_unmeasured=t.keys_unmeasured)
            rows.append(key_cells + tuple(V.Thunk(lambda fn=fn, g=group_table: _apply(fn, g)) for _name, fn, _kind in aggs))

    columns = tuple((name, t.columns[i][1]) for name, i in zip(key_names, key_indexes))
    columns += tuple((name, kind if kind is not None else _function_spec(fn)) for name, fn, kind in aggs)

    # Key propagation for Table.Group (any input, keyed or keyless, one or several group columns, group column equal to a key or not):
    # result keys = exactly one record [Columns = the group columns in the order given, Primary = true]
    group_key_record = V.Record((
        ("Columns", V.List(tuple(V.Text(name) for name in key_names))),
        ("Primary", V.Logical(True)),
    ))
    return V.Table(columns, tuple(rows), keys=(group_key_record,), keys_unmeasured=False)


def _fold_key(cells: tuple) -> tuple:
    """FIX21: group key under OrdinalIgnoreCase: text folds with the engine's fold (it refuses what it cannot fold);
    other kinds keep their ordinal key, and null is its own key."""
    out = []
    for value in cells:
        if isinstance(value, V.Text):
            out.append(("text", _fold(_units(value.value))))
        else:
            hk = _hash_key(value)
            if hk is None:
                raise _unsupported("value without an equality key")
            out.append(hk)
    return tuple(out)


def _same_group_key(a: tuple, b: tuple, fold_keys: bool) -> bool:
    if fold_keys:
        return _fold_key(a) == _fold_key(b)
    return all(_equals(x, y) for x, y in zip(a, b))


def _refuse_mixed_key_kinds(t: V.Table, key_indexes: list) -> None:
    """FIX21: under OrdinalIgnoreCase a key column that mixes text with other non-null kinds is unmeasured: refuse."""
    for i in key_indexes:
        kinds = {V.kind_of(V.force(row[i])) for row in t.rows if not isinstance(V.force(row[i]), V.Null)}
        if len(kinds) > 1:
            raise _unsupported("comparer whose behavior differs from ordinal equality on actual keys")


def _refuse_unmeasured_comparer(t: V.Table, key_indexes: list, group_kind: int, comparer: V.Function) -> None:
    """Refuse any other non-null comparer whose behavior differs from ordinal equality on actual keys."""
    from .value_fns import _equal_for
    cell_eq = _equal_for(comparer)
    # Refuse any non-null comparer whose behavior differs from ordinal equality on actual keys
    if group_kind == _GROUP_LOCAL:
        # Local grouping only compares adjacent runs
        last_key = None
        for row in t.rows:
            k = tuple(V.force(row[i]) for i in key_indexes)
            if last_key is not None:
                ord_eq = all(_equals(a, b) for a, b in zip(k, last_key))
                cmp_eq = all(cell_eq(a, b) for a, b in zip(k, last_key))
                if ord_eq != cmp_eq:
                    raise _unsupported("comparer whose behavior differs from ordinal equality on actual keys")
            last_key = k
    else:
        # Global grouping: distinct keys by ordinal equality
        from .text import COMPARER_ORDINAL
        if comparer is not COMPARER_ORDINAL:
            distinct_keys = []
            seen_keys = set()
            for row in t.rows:
                k = tuple(V.force(row[i]) for i in key_indexes)
                hk = _key(k)
                if hk not in seen_keys:
                    seen_keys.add(hk)
                    distinct_keys.append(k)
            if len(distinct_keys) > 500:
                raise _unsupported("Table.Group with comparer on more than 500 distinct keys")
            for i in range(len(distinct_keys)):
                for j in range(i + 1, len(distinct_keys)):
                    k1, k2 = distinct_keys[i], distinct_keys[j]
                    cmp_eq = all(cell_eq(a, b) for a, b in zip(k1, k2))
                    if cmp_eq:  # Since k1 != k2 ordinally, if comparer considers them equal, it differs
                        raise _unsupported("comparer whose behavior differs from ordinal equality on actual keys")


# FIX3a (Power BI answer check 2026-12-08, corpus 2 Part C, 129 + 18 probes): the kind of a Table.Pivot column made by
# an aggregation. A library List function in _PIVOT_NUMBER_KIND gives number over any column; one in _PIVOT_VALUE_KIND
# gives the value column's kind (Int64 and Currency come out as number, an untyped column as any); any other function,
# including each ..., gives the kind of its declared return type, or any when it declares none.
_PIVOT_NUMBER_KIND = ("List.Count", "List.NonNullCount", "List.Product", "List.StandardDeviation")
_PIVOT_VALUE_KIND = ("List.Sum", "List.Average", "List.Median", "List.Max", "List.Min", "List.First", "List.Last",
                     "List.Mode")


def _aggregate_kind(fn: V.Function, column_kind: str) -> str:
    if fn.origin is None:  # a library function
        name = _library_name(fn)
        if name in _PIVOT_NUMBER_KIND:
            return _function_spec(fn)
        if name in _PIVOT_VALUE_KIND:  # Int64 and Currency come out as Number.Type (saved script-step answers)
            base, type_name, _nullable = _parts(column_kind)
            return _col("Number.Type" if base == "number" else type_name, True)
        return "any"
    return _function_spec(fn)


def _pivot_sorted_rows(t: V.Table, others: list) -> list:
    """SORT2 pass 1 (finding B2, measured 24/24 corp_sales cells and 48/48 synthetic cells): Table.Pivot first sorts ALL
    rows by the key columns (every column except the attribute and value columns), ascending, with the .NET introsort
    permutation (ties above 16 rows are not stable). The output rows and each cell's list follow that sorted order.
    Returns the row indexes in that order."""
    if not others:  # no key column: Power BI keeps the base order (measured: 22:pv_sum, a permutation would change the sum)
        return list(range(len(t.rows)))
    keys = [tuple(V.force(row[j]) for j in others) for row in t.rows]
    untyped = any(kind == "any" for _, kind in t.columns)
    return _introsort(list(range(len(t.rows))), keys, (False,) * len(others), untyped)


_TOO_MANY_ELEMENTS = "There were too many elements in the enumeration to complete the operation."


def _too_many_elements() -> MValue:
    """The error cell of a Table.Pivot without an aggregation where one attribute repeats (Power BI answer check
    2026-11-17: the step succeeds; each repeated cell is an Expression.Error with this message, raised only when read)."""
    raise MError("Expression.Error", _TOO_MANY_ELEMENTS, fmt=_TOO_MANY_ELEMENTS)


def _pivot(table: MValue, values: MValue, attribute: MValue, value_column: MValue, aggregate: MValue) -> MValue:
    if not isinstance(aggregate, (V.Null, V.Function)):
        raise _unsupported("aggregationFunction argument")
    fn = aggregate if isinstance(aggregate, V.Function) else None
    t = _table(table)
    if t.sort_dropped:  # FIX3a: Power BI (saved answer pivot_ord_id) ignores the sort here; the engine's rule does not
        raise _unsupported("Table.Pivot after a pending Table.Sort whose key column a projection removed")
    pivots = _names(values)
    _no_repeat(pivots)
    ai = _index(t, _text(attribute))
    vi = _index(t, _text(value_column))
    if ai == vi:
        raise _unsupported("pivot over the value column")
    others = [j for j in range(len(t.columns)) if j not in (ai, vi)]
    if any(t.columns[j][0] in pivots for j in others):
        raise _unsupported("pivot value that is also a column name")
    _base_kind, value_type, _nullable = _parts(t.columns[vi][1])
    # a pivot cell is null where there is no row; with an aggregation the column has the function's return type
    value_kind = _col(value_type, True) if fn is None else _aggregate_kind(fn, t.columns[vi][1])
    groups: dict = {}
    order = []
    for index in _pivot_sorted_rows(t, others):
        row = t.rows[index]
        key = _key(tuple(V.force(row[j]) for j in others))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    columns = tuple(t.columns[j] for j in others) + tuple((p, value_kind) for p in pivots)
    B.will_items(len(order) * max(1, len(pivots)))  # LIM1: groups x pivot columns, before the cells are built
    rows = []
    for key in order:
        members = groups[key]
        cells = [members[0][j] for j in others]
        for p in pivots:
            hits = [row for row in members
                    if isinstance(V.force(row[ai]), V.Text) and V.force(row[ai]).value == p]
            if fn is not None:  # the aggregation sees every value of the group, nulls included, and no rows at all
                cells.append(V.Thunk(lambda hits=hits: _apply(fn, V.List(tuple(row[vi] for row in hits)))))
                continue
            if len(hits) > 1:  # Power BI answer check 2026-11-17: the table is built, the repeated cell is an error
                cells.append(V.Thunk(_too_many_elements))
                continue
            cells.append(hits[0][vi] if hits else V.Null())
        rows.append(tuple(cells))
    return V.Table(columns, tuple(rows))


def _unpivot_table(t: V.Table, unpivot: list, others: list, attr: str, value_name: str) -> V.Table:
    # FIX27e (Power BI, measured): an attribute or value name that is a column of the input (kept or unpivoted), or
    # equal to the other new name, is an error; the attribute name is reported first.
    input_names = [name for name, _kind in t.columns]
    if attr in input_names or attr == value_name:
        raise _exists(attr)
    if value_name in input_names:
        raise _exists(value_name)
    kinds = {t.columns[j][1] for j in unpivot}
    if not kinds:
        raise _unsupported("unpivot of no columns")
    details = {_parts(kind)[:2] for kind in kinds}
    if len(details) == 1:
        value_kind = _col(next(iter(details))[1], False)  # unpivoted nulls are dropped: the column is never null
    elif len({base for base, _ in details}) == 1:  # same base kind, different facets: Number.Type (Power BI)
        value_kind = _col(_PRIMITIVE_TYPE_NAMES[next(iter(details))[0]] + ".Type", False)
    elif "any" in kinds:
        # an untyped column among different base kinds: Any.Type NOT nullable, the same kind the
        # all-columns-untyped case produces (Power BI answer check 2026-11-18). A temporal mix among the
        # other unpivoted columns (date + datetime + untyped) is the one shape Power BI answers with the
        # NULLABLE Any, whose rule this engine has not measured: refuse that shape instead of guessing
        # (Power BI answer check 2026-11-18, batch 23 item 1).
        bases = {_parts(kind)[0] for kind in kinds if kind != "any"}
        if len(bases) >= 2 and any(base not in ("number", "text") for base in bases):
            raise _unsupported("unpivot of different temporal types with an untyped column")
        value_kind = _col("Any.Type", False)
    else:
        value_kind = "any"  # different base kinds: Any.Type (Power BI)
    columns = tuple(t.columns[j] for j in others) + ((attr, "text"), (value_name, value_kind))
    rows = []
    for row in t.rows:
        B.will_items(len(rows) + len(unpivot))  # LIM1: before the rows are built
        # FIX27f: one guard per input row, only when a kept cell is still lazy (a plain kept value cannot be an error)
        guard = _RowKeptGuard(row, others) if any(isinstance(row[k], V.Thunk) for k in others) else None
        # the kept cells of this input row: one object per cell, shared by every output row made from the row
        kept = tuple(_guarded_cell(guard, row[k]) for k in others) if guard is not None else tuple(row[k] for k in others)
        for j in unpivot:
            if _force_checked(row[j]) is not None:  # FIX27: an error cell of an unpivoted column is the Value cell's error
                value = row[j]
            else:
                value = V.force(row[j])
                if isinstance(value, V.Null):
                    continue
            # FIX27c (Power BI, measured): a kept-column error makes every cell of the output rows of this input row an error
            if guard is None:
                rows.append(kept + (V.Text(t.columns[j][0]), value))
            else:
                rows.append(kept + (_guarded_cell(guard, V.Text(t.columns[j][0])), _guarded_cell(guard, value)))
    return V.Table(columns, tuple(rows))


class _RowKeptGuard:
    """FIX27f: the kept cells of one Unpivot input row, looked at once, when an output cell of the row is first read."""

    __slots__ = ("row", "others", "_done", "_error")

    def __init__(self, row: tuple, others: list):
        self.row = row
        self.others = others
        self._done = False
        self._error = None

    def error(self):
        if not self._done:
            self._error = _first_kept_error(self.row, self.others)
            self._done = True
        return self._error


def _first_kept_error(row: tuple, others: list):
    """The first error among the kept cells of an input row (column order), or None. An engine refusal is not a cell
    error here: the consumer raises it only when it reads that kept column itself."""
    for k in others:
        cell = row[k]
        if not isinstance(cell, V.Thunk):
            continue
        try:
            cell.force()
        except MError as err:
            if is_gap_message(err.message):
                continue
            return err
    return None


class _GuardedCell(V.Thunk):
    """FIX27c/f: an output cell of an Unpivot row, one object. Read: the row's kept-cell error (if any) is this cell's
    error, flagged as a whole-row error (FIX26: row_kind "rows", or the kept error's own row_kind); otherwise the source."""

    __slots__ = ("guard", "source")

    def __init__(self, guard: _RowKeptGuard, source):
        super().__init__(None)
        self.guard = guard
        self.source = source

    def force(self):
        if self._value is None:  # a kept cell is an input cell: it cannot depend on this output cell (no cycle)
            guard = self.guard
            if not guard._done:
                guard.error()
            err = guard._error
            if err is not None:
                if getattr(err, "row_kind", None):
                    raise err
                flagged = MError(err.reason, err.message, err.detail, err.fmt, err.params, err.code)
                flagged.row_kind = "rows"
                raise flagged
            source = self.source
            self._value = source.force() if isinstance(source, V.Thunk) else source
            V.note_cache_write()
        return self._value


def _guarded_cell(guard: _RowKeptGuard, source) -> V.Thunk:
    return _GuardedCell(guard, source)


def _unpivot(table: MValue, columns: MValue, attr: MValue, value_name: MValue) -> MValue:
    t = _table(table)
    names = _names(columns)
    _no_repeat(names)
    unpivot = sorted(_index(t, name) for name in names)
    others = [j for j in range(len(t.columns)) if j not in unpivot]
    return _unpivot_table(t, unpivot, others, _text(attr), _text(value_name))


def _unpivot_other_columns(table: MValue, keep: MValue, attr: MValue, value_name: MValue) -> MValue:
    t = _table(table)
    names = _names(keep)
    _no_repeat(names)
    others = sorted(_index(t, name) for name in names)
    unpivot = [j for j in range(len(t.columns)) if j not in others]
    return _unpivot_table(t, unpivot, others, _text(attr), _text(value_name))


def combine_tables(parts: list) -> V.Table:
    """Table.Combine and the & operator on tables: the columns of all tables by first appearance, a missing cell is
    null. A column keeps its type when every table has it with the same type (it is nullable if any table has it
    nullable or lacks it); tables that disagree on the type give any."""
    if not parts:
        return V.Table((), ())
    names: list = []
    for part in parts:
        for name, _kind in part.columns:
            if name not in names:
                names.append(name)
    columns = [(name, _presence_kind(name, parts)) for name in names]  # KIND1: the same rule as the columns argument
    B.will_items(sum(len(part.rows) for part in parts))  # LIM1: before the rows are built
    rows = []
    for part in parts:
        current = _names_of(part)
        for row in part.rows:
            rows.append(tuple(row[current.index(name)] if name in current else V.Null() for name in names))
    if len(parts) == 1:
        single = parts[0]
        return V.Table(tuple(columns), tuple(rows), meta=single.meta,
                       keys=single.keys, keys_unmeasured=single.keys_unmeasured)
    unmeasured = any(bool(part.keys or part.keys_unmeasured) for part in parts)
    return V.Table(tuple(columns), tuple(rows), keys_unmeasured=unmeasured)


def _presence_kind(name: str, parts: list, absent: str = "any") -> str:
    """The kind of a combined column: as combine_tables gives it (same type in every table, nullable when a table lacks
    the column); a column no table has is ``absent``."""
    present = [kind for part in parts for column, kind in part.columns if column == name]
    if not present:
        return absent
    full = len(present) == len(parts)
    if full and _decl_of(present[0]) is not None and all(_decl_of(k) == _decl_of(present[0]) and k == present[0]
                                                         for k in present):
        return present[0]  # KIND1 (m19_combine_one): the same declared nested type in every table is kept
    details = {_parts(kind)[:2] for kind in present}
    if len(details) > 1 and len({base for base, _ in details}) == 1:
        base = next(iter(details))[0]
        nullable = (not full) or any(_parts(kind)[2] for kind in present)
        return _col(_PRIMITIVE_TYPE_NAMES[base] + ".Type", nullable)
    if len(details) > 1:
        return "any"
    _, type_name = next(iter(details))
    nullable = (not full) or any(_parts(kind)[2] for kind in present)
    return _col(type_name, nullable)


_COMBINE_COLUMNS_MESSAGE = ("The columns parameter must be null, specify the number of columns, specify a list of "
                            "column names, or specify a table type.")  # measured: review 3 rows r3_179..r3_199


def _combine_with_columns(parts: list, columns: MValue) -> MValue:
    """Table.Combine(tables, columns): the named columns in that order, a missing column is null, extra columns are
    dropped; a table type gives the names and declared kinds. A repeated name is the duplicate-field error. A number n
    gives Column1..Columnn (all null); a text, a list with a non-text item, or any other value is the columns error."""
    if isinstance(columns, V.TypeValue) and columns.name == "table" and not columns.fields:
        names, kinds = [], []  # measured (r3_198): a table type without columns gives no columns, rows kept
    elif isinstance(columns, V.TypeValue) and columns.name == "table":
        typed = _literal_columns(columns)
        names = [name for name, _ in typed]
        kinds = [_ShownKind(kind, _presence_kind(name, parts, absent="null")) for name, kind in typed]
    elif isinstance(columns, V.Number):
        if columns.value != math.floor(columns.value):
            raise V.generic_error("The number is out of range of a 32 bit integer value.")
        if columns.value < 0:
            raise V.generic_error(_COMBINE_COLUMNS_MESSAGE)
        names = [f"Column{k}" for k in range(1, int(columns.value) + 1)]
        kinds = [_presence_kind(name, parts) for name in names]
    elif isinstance(columns, V.List) and all(isinstance(item, V.Text) for item in columns.items):
        names = _names(columns)
        kinds = [_ShownKind("any", _presence_kind(name, parts, absent="null")) for name in names]
    else:
        raise V.generic_error(_COMBINE_COLUMNS_MESSAGE)
    for i, name in enumerate(names):
        if name in names[:i]:
            raise _exists(name)
    B.will_items(sum(len(part.rows) for part in parts))  # LIM1: before the rows are built
    rows = []
    for part in parts:
        current = _names_of(part)
        for row in part.rows:
            rows.append(tuple(row[current.index(name)] if name in current else V.Null() for name in names))
    unmeasured = any(bool(part.keys or part.keys_unmeasured) for part in parts)
    return V.Table(tuple(zip(names, kinds)), tuple(rows), keys_unmeasured=unmeasured)


def _combine(tables: MValue, columns: MValue) -> MValue:
    parts = [_table(item) for item in _items(tables)]
    if isinstance(columns, V.Null):
        return combine_tables(parts)
    return _combine_with_columns(parts, columns)


def _join_key_indexes(table: V.Table, keys: MValue) -> list:
    names = _names(keys)
    _no_repeat_exists(names)
    return [_index(table, name) for name in names]


def _join_kind(value: MValue, default: int) -> int:
    if isinstance(value, V.Null):
        return default
    return _count(value)


_JOIN_NAMES = {_JOIN_INNER: "Inner", _JOIN_LEFT_OUTER: "LeftOuter", _JOIN_RIGHT_OUTER: "RightOuter",
               _JOIN_FULL_OUTER: "FullOuter", _JOIN_LEFT_ANTI: "LeftAnti", _JOIN_RIGHT_ANTI: "RightAnti"}


def _join_row_keys(table: V.Table, indexes: list, side: str) -> list:
    """One equality key per row (JOIN1). Keys are ordinal and case-sensitive, null equals null, numbers compare by
    value (1, 1.0 and -0 agree). A key with NaN is unique to its row, so it never matches."""
    keys: list = []
    for pos, row in enumerate(table.rows):
        values = tuple(V.force(row[i]) for i in indexes)
        if any(isinstance(v, V.Number) and math.isnan(v.value) for v in values):
            keys.append(("nan", side, pos))
        else:
            keys.append(_key(values))
    return keys


def _guard_join_size(left_keys: list, right_keys: list) -> None:
    """LIM1: a many-to-many join refuses with the standard limit before its rows are built (the pair count is
    counted from the keys first; nothing is allocated)."""
    counts: dict = {}
    for key in right_keys:
        counts[key] = counts.get(key, 0) + 1
    pairs = sum(counts.get(key, 0) for key in left_keys)
    B.will_items(pairs + len(left_keys) + len(right_keys))


def _nullable_columns(columns: tuple) -> tuple:
    return tuple((name, _col(_parts(kind)[1], True)) for name, kind in columns)


def _key_count_mismatch() -> MError:
    msg = "A join operation requires the same number and type of columns for each key."
    return MError("Expression.Error", msg, fmt=msg)


def _refuse_sorted_input(*tables: V.Table) -> None:
    """JOIN1 pass 1: a join over an unbuffered Table.Sort result is an explicit gap (pass 2 implements the measured
    order of the sorted input)."""
    if any(t.sort_tag is True for t in tables):
        raise V.generic_error("A join over a table that is sorted without Table.Buffer is not supported by this "
                              "engine yet.")


def _join_algorithm(table1: MValue, key1: MValue, table2: MValue, key2: MValue, kind: MValue,
                    algorithm: MValue, comparers: MValue) -> MValue:
    """Table.Join (JOIN1). Dynamic and PairwiseHash give the measured order. An explicit algorithm with an anti kind,
    or LeftIndex with RightOuter/FullOuter, or RightIndex with LeftOuter/FullOuter, is Power BI's refusal. The other
    algorithms (SortMerge, LeftHash, RightHash, LeftIndex, RightIndex) are engine gaps. Key equality comparers raise
    Power BI's error (eager here; Power BI raises when the rows are read)."""
    _check_comparers(comparers)
    name = "Dynamic"
    if isinstance(algorithm, V.Number):
        name = _JOIN_ALGORITHM_NAMES.get(algorithm.value, "?")
    elif not isinstance(algorithm, V.Null):
        raise _unsupported("join algorithm argument")
    if name == "?":
        raise _unsupported("join algorithm argument")
    join_kind = _JOIN_INNER if isinstance(kind, V.Null) else _count(kind)
    if name not in ("Dynamic", "PairwiseHash"):
        kind_name = _JOIN_NAMES.get(join_kind)
        if join_kind in (_JOIN_LEFT_ANTI, _JOIN_RIGHT_ANTI) or \
                (name == "LeftIndex" and kind_name in ("RightOuter", "FullOuter")) or \
                (name == "RightIndex" and kind_name in ("LeftOuter", "FullOuter")):
            msg = "The specified join algorithm doesn't support the specified join kind."
            raise MError("Expression.Error", msg, fmt=msg)
        raise V.generic_error(f"The Table.Join JoinAlgorithm.{name} is not supported by this engine yet.")
    if join_kind in (_JOIN_LEFT_ANTI, _JOIN_RIGHT_ANTI) and name == "PairwiseHash":
        msg = "The specified join algorithm doesn't support the specified join kind."
        raise MError("Expression.Error", msg, fmt=msg)
    return _join(table1, key1, table2, key2, kind)


_JOIN_ALGORITHM_NAMES = {0.0: "Dynamic", 1.0: "PairwiseHash", 2.0: "SortMerge", 3.0: "LeftHash", 4.0: "RightHash",
                         5.0: "LeftIndex", 6.0: "RightIndex"}


def _check_comparers(comparers: MValue) -> None:
    """keyEqualityComparers (JOIN1, measured): a bare function is a type error (the argument is a list). A list of
    comparers is an engine gap: Power BI's answer depends on what reads the rows (Table.RowCount raises
    "Local evaluation of Table.Join or Table.NestedJoin with key equality comparers is not supported.", Table.ToRows
    does not), so no single value is safe."""
    if isinstance(comparers, V.Null):
        return
    if not isinstance(comparers, V.List):
        raise V.convert_error(comparers, V.TypeValue("list"))
    raise _unsupported("join with key equality comparers")


def _join(table1: MValue, key1: MValue, table2: MValue, key2: MValue, kind: MValue) -> MValue:
    """The six JoinKinds (order and values measured; see join_order.py) and the semi kinds of the engine."""
    join_kind = _JOIN_INNER if isinstance(kind, V.Null) else _count(kind)
    left, right = _table(table1), _table(table2)
    left_idx = _join_key_indexes(left, key1)
    right_idx = _join_key_indexes(right, key2)
    if len(left_idx) != len(right_idx):
        raise _key_count_mismatch()
    if join_kind not in _JOIN_NAMES and join_kind not in (_JOIN_LEFT_SEMI, _JOIN_RIGHT_SEMI):
        raise _unsupported("join kind other than Inner, LeftOuter, RightOuter, FullOuter, LeftAnti or RightAnti")
    _refuse_sorted_input(left, right)

    dedup_right_indexes = set()
    if join_kind == _JOIN_INNER:
        for l_i, r_i in zip(left_idx, right_idx):
            if left.columns[l_i][0] == right.columns[r_i][0]:
                dedup_right_indexes.add(r_i)
    right_non_key = [i for i in range(len(right.columns)) if i not in dedup_right_indexes]
    right_cols = tuple(right.columns[i] for i in right_non_key)

    seen = set()
    for col_name, _ in left.columns + right_cols:
        if col_name in seen:
            msg = f'A join operation cannot result in a table with duplicate column names ("{col_name}").'
            raise MError("Expression.Error", msg, fmt=msg)
        seen.add(col_name)

    left_keys = _join_row_keys(left, left_idx, "L")
    right_keys = _join_row_keys(right, right_idx, "R")
    _guard_join_size(left_keys, right_keys)
    absent_left = (V.Null(),) * len(left.columns)
    absent_right = (V.Null(),) * len(right_cols)

    if join_kind in (_JOIN_LEFT_SEMI, _JOIN_RIGHT_SEMI):
        result_cols = left.columns + _nullable_columns(right_cols) if join_kind == _JOIN_LEFT_SEMI \
            else _nullable_columns(left.columns) + right_cols
        right_set, left_set = set(right_keys), set(left_keys)
        if join_kind == _JOIN_LEFT_SEMI:
            rows = [tuple(row) + absent_right for row, key in zip(left.rows, left_keys) if key in right_set]
        else:
            rows = [absent_left + tuple(row[i] for i in right_non_key)
                    for row, key in zip(right.rows, right_keys) if key in left_set]
        return V.Table(result_cols, tuple(rows))

    name = _JOIN_NAMES[join_kind]
    left_nullable = join_kind in (_JOIN_RIGHT_OUTER, _JOIN_FULL_OUTER, _JOIN_RIGHT_ANTI)
    right_nullable = join_kind in (_JOIN_LEFT_OUTER, _JOIN_FULL_OUTER, _JOIN_LEFT_ANTI)
    result_left = _nullable_columns(left.columns) if left_nullable else left.columns
    result_right = _nullable_columns(right_cols) if right_nullable else right_cols
    rows = []
    for i, j in J.join_pairs(left_keys, right_keys, name):
        lrow = tuple(left.rows[i - 1]) if i is not None else absent_left
        rrow = tuple(right.rows[j - 1][k] for k in right_non_key) if j is not None else absent_right
        rows.append(lrow + rrow)
    return V.Table(result_left + result_right, tuple(rows))


def _nested_join(table1: MValue, key1: MValue, table2: MValue, key2: MValue, new_name: MValue,
                 kind: MValue) -> MValue:
    join_kind = _join_kind(kind, _JOIN_LEFT_OUTER)
    if join_kind not in _JOIN_NAMES:
        raise _unsupported("nested join kind other than the six JoinKinds")
    left, right = _table(table1), _table(table2)
    left_idx = _join_key_indexes(left, key1)
    right_idx = _join_key_indexes(right, key2)
    if len(left_idx) != len(right_idx):
        raise _key_count_mismatch()
    new = _text(new_name)
    if new in _names_of(left):
        msg = f"The column '{new}' already exists in the table."
        raise MError("Expression.Error", msg, fmt=msg)
    _refuse_sorted_input(left, right)
    name = _JOIN_NAMES[join_kind]
    # the nested table rows are read from the rows as they are: a sorted input is its physical (sorted) order
    left_keys = _join_row_keys(left, left_idx, "L")
    right_keys = _join_row_keys(right, right_idx, "R")
    _guard_join_size(left_keys, right_keys)
    null_left = (V.Null(),) * len(left.columns)
    null_right = (V.Null(),) * len(right.columns)
    rows = []
    row_of: dict = {}
    position_of: list = []
    for i, js in J.nested_rows(left_keys, right_keys, name):
        lrow = tuple(left.rows[i - 1]) if i is not None else null_left
        nested = tuple(right.rows[j - 1] if j else null_right for j in js)
        row_of[i] = len(rows)
        position_of.append({j: p for p, j in enumerate(js)})
        rows.append(lrow + (V.Table(right.columns, nested),))
    # the expanded order (Table.ExpandTableColumn follows it). A sorted left input is the fused form: the join runs on
    # the unsorted left rows (and the unsorted right rows when the right is sorted), then the last left sort is applied
    # to the join output (model.join_then_sort: the right sort is ignored in that form)
    fused = left.sort_tag if isinstance(left.sort_tag, _SortTag) else None
    rtag = right.sort_tag if isinstance(right.sort_tag, _SortTag) else None
    lkeys_j, rkeys_j = left_keys, right_keys
    lphys = rphys = None
    if fused is not None:
        lkeys_j = _join_row_keys(V.Table(left.columns, fused.orig), left_idx, "L")
        lphys = {orig: phys for phys, orig in enumerate(fused.perm)}
    if rtag is not None:  # the expanded order ignores a right sort (model.join_then_sort): unsorted right rows
        rkeys_j = _join_row_keys(V.Table(right.columns, rtag.orig), right_idx, "R")
        rphys = {orig: phys for phys, orig in enumerate(rtag.perm)}
    pairs = J.join_pairs(lkeys_j, rkeys_j, name)
    if fused is not None:
        pairs = J.intro_sort(pairs, _fused_pair_cmp(fused))
    order = []
    for i, j in pairs:
        pi = None if i is None else (lphys[i - 1] + 1 if lphys is not None else i)
        pj = None if j is None else (rphys[j - 1] + 1 if rphys is not None else j)
        r = row_of[pi]
        order.append((r, position_of[r].get(pj) if pj is not None else None))
    rows_t = tuple(rows)
    static = _nullable_columns(right.columns) if join_kind in (_JOIN_LEFT_OUTER, _JOIN_FULL_OUTER, _JOIN_LEFT_ANTI) \
        else tuple(right.columns)
    cells = tuple(row[-1] for row in rows_t)
    return V.Table(left.columns + ((new, "table"),), rows_t,
                   expand_order=_ExpandTag(tuple(order), tuple(static), cells, False))


def _fused_pair_cmp(fused: "_SortTag"):
    """Order of the join output by the last left sort: a pair with no left row (unmatched right) has null keys."""
    def key(pair, k):
        return V.Null() if pair[0] is None else fused.keys[pair[0] - 1][k]

    def cmp(a, b) -> int:
        for k, desc in enumerate(fused.descs):
            c = compare(key(a, k), key(b, k))
            if c:
                return -c if desc else c
        return 0
    return cmp


def _nested_join_checked(table1: MValue, key1: MValue, table2: MValue, key2: MValue, new_name: MValue,
                         kind: MValue, comparers: MValue) -> MValue:
    _check_comparers(comparers)
    return _nested_join(table1, key1, table2, key2, new_name, kind)



# ---- constructors -----------------------------------------------------------

def _from_rows(rows: MValue, columns: MValue) -> MValue:
    if not isinstance(rows, V.List):
        raise V.convert_error(rows, V.TypeValue("list"))
    raw_rows = [V.force(r) for r in rows.items]
    for r in raw_rows:
        if not isinstance(r, V.List):
            raise V.convert_error(r, V.TypeValue("list"))
    if isinstance(columns, V.Null):
        if not raw_rows:
            raise _unsupported("table of no rows and no column names")
        cols = [(f"Column{k}", "any") for k in range(1, len(raw_rows[0].items) + 1)]
    elif isinstance(columns, V.TypeValue) and columns.name == "table":
        cols = _literal_columns(columns)
    else:
        names = _names(columns)
        cols = [(name, "any") for name in names]
    names = [c[0] for c in cols]
    _no_repeat(names)
    out_rows = []
    for r in raw_rows:
        if len(r.items) != len(cols):
            # FIX26 (measured 2026-12-10): a row whose length differs from the column count is a whole-row error
            out_rows.append(tuple(_ragged_row_cell(len(cols), r) for _c in cols))
        else:
            out_rows.append(tuple(r.items))
    return V.Table(tuple(cols), tuple(out_rows))


def _ragged_row_cell(ncols: int, row: V.List):
    """The lazy error of one cell of a row whose length differs from the column count (FIX26, measured): the message
    counts the names and the values; the Detail is the row as a list."""
    def fail(row=row):
        err = MError("Expression.Error",
                     f"{ncols} keys were specified, but {len(row.items)} values were provided.",
                     detail=V.List(tuple(row.items)))
        err.row_kind = "rows"  # FIX26c
        raise err

    return V.RowErrorThunk(fail, "rows")


def _list_column_kind(lst: V.List) -> str:
    """The kind Table.FromColumns gives a column made from this list: its item type, always nullable."""
    if lst.literal:  # a list written in the query, or built by a producer proven literal (list_provenance.py)
        return "any"
    if lst.item_kind is not None:  # a list made by Table.Column of a typed table inherits the column's type
        base, type_name, _nullable = _parts(lst.item_kind)  # (not _plain: that name is the SORT2 table helper below)
        return "any" if base == "any" else _col(type_name, True)
    # every other list is refused unless its provenance is proven literal (list_provenance.py, FIX3a)
    raise _unsupported("column type of a list that is computed")


def _count_mismatch(lists: int, names: int, detail: MValue | None) -> MError:
    """Power BI's count error for Table.FromColumns. Measured: the message, Message.Format, Message.Parameters (the
    list count, then the name count), ErrorCode 10281, and Detail = the columns argument for a number or a list of
    names. The Detail for a table type is not measured (the probe row is unrepresentable), so it stays null."""
    return MError("Expression.Error",
                  f"The count of 'columns' ({lists}) doesn't match that of 'columnNames' ({names}).",
                  detail=detail, fmt="The count of 'columns' (#{0}) doesn't match that of 'columnNames' (#{1}).",
                  params=(V.Number(float(lists)), V.Number(float(names))), code="10281")


def _from_columns(lists: MValue, columns: MValue) -> MValue:
    typed = isinstance(columns, V.TypeValue)
    column_items = _items(lists)
    for item in column_items:
        if not isinstance(item, V.List):
            # Measured in Power BI for a table type: the names and schema work and only the row count fails. Refused
            # here; the other forms are not measured.
            raise _unsupported("column that is not a list for Table.FromColumns")
    kinds = [_list_column_kind(item) for item in column_items]
    cols = [list(item.items) for item in column_items]  # FIX37 (measured): a cell error is raised only when read
    if not cols:
        # Empty lists keep the empty table only for null, number 0 or an empty table type with no columns.
        if isinstance(columns, V.Null) or (isinstance(columns, V.Number) and columns.value == 0):
            return V.Table((), ())
        if isinstance(columns, V.TypeValue) and columns.name == "table" and columns.fields == () and not columns.keys:
            return V.Table((), ())
        if isinstance(columns, V.TypeValue) and columns.name == "table" and columns.fields and not columns.keys:
            raise _count_mismatch(0, len(_literal_columns(columns)), None)
        if isinstance(columns, V.Number):
            count = _count(columns)
            raise _count_mismatch(0, count, columns)
        raise _unsupported("empty lists with columns for Table.FromColumns")
    height = max(len(col) for col in cols)  # FIX3a: ragged lists are padded with null, with or without a table type
    if typed:
        # A table type is used as given: its names and column types (no check of the lists against them). Ragged
        # lists are measured: the row count is the longest list and shorter lists pad with null.
        if columns.name != "table" or columns.keys:
            raise _unsupported("columns argument of Table.FromColumns")
        spec = _literal_columns(columns)
        names, kinds = [name for name, _kind in spec], [kind for _name, kind in spec]
        if len(names) != len(cols):
            raise _count_mismatch(len(cols), len(names), None)
    elif isinstance(columns, V.Number):
        count = _count(columns)
        if count != len(cols):
            raise _count_mismatch(len(cols), count, columns)
        names = [f"Column{k}" for k in range(1, count + 1)]
    elif isinstance(columns, V.Null):
        names = [f"Column{k}" for k in range(1, len(cols) + 1)]
    elif isinstance(columns, V.List) and any(isinstance(item, V.Null) for item in _items(columns)):
        # FIX3a (Power BI answer check 2026-12-08, b3_namenull): a null name is the columns-argument error
        raise V.generic_error("The columns parameter must be null, specify the number of columns, specify a list of "
                              "column names, or specify a table type.")
    elif isinstance(columns, V.List) and all(isinstance(item, V.Text) for item in _items(columns)):
        # HEAD's names path, with the count error measured for a names list.
        names = _names(columns)
        if len(names) != len(cols):
            raise _count_mismatch(len(cols), len(names), columns)
    else:
        raise _unsupported("columns argument of Table.FromColumns")
    _no_repeat_exists(names)  # FIX3a: "The field 'a' already exists in the record." (b3_dupn)
    B.will_items(height * len(cols))  # LIM1: rows x columns, before the cells are built
    rows = tuple(tuple(col[r] if r < len(col) else V.Null() for col in cols) for r in range(height))
    return V.Table(tuple(zip(names, kinds)), rows)


def _extra_values_mode(value: MValue) -> int:
    """ExtraValues.List (0), Error (1), Ignore (2). Null, and an omitted argument, act as Error (measured: a single
    column with no surplus is not a list)."""
    if isinstance(value, V.Null):
        return 1
    if isinstance(value, V.Number) and value.value in (0.0, 1.0, 2.0):
        return int(value.value)
    raise V.generic_error("The value for a 'ExtraValues.Type' enumeration was not one of the allowed values: "
                          "'ExtraValues.List, ExtraValues.Error, ExtraValues.Ignore'.")


def _from_list_parts(item: MValue, splitter: MValue) -> list:
    """The cells one list item splits into. SplitByNothing keeps the item as one cell of any type. A null splitter
    (the default) splits text items on "," with CSV quoting (measured, review 3 rows r3_*: a null item gives no cells,
    the same as any other splitter's null item, and a non-text item is the convert error)."""
    from .value_fns import SPLIT_BY_NOTHING_VALUE, _split_by_delimiter  # local import: value_fns loads before this module
    if splitter is SPLIT_BY_NOTHING_VALUE:
        return [item]
    if isinstance(splitter, V.Null):
        if isinstance(item, V.Null):
            return []
        if not isinstance(item, V.Text):
            raise V.convert_error(item, V.TypeValue("text"))
        return _items(_apply(_split_by_delimiter(V.Text(","), V.Null(), V.Null()), item))
    if isinstance(item, V.Null):
        return []
    return _items(_apply(splitter, item))


_SURPLUS_CELL_MESSAGE = "The list item has more values than the table has columns."  # text not measured (guess)


def _surplus_cell() -> V.Thunk:
    """An error cell for a row with surplus values under ExtraValues.Error: raised only when read, like the
    Table.Pivot error cell (review 3 rows r3_016, r3_026: every cell of such a row reads as an error)."""
    def fail() -> MValue:
        raise MError("Expression.Error", _SURPLUS_CELL_MESSAGE, fmt=_SURPLUS_CELL_MESSAGE)
    return V.Thunk(fail)


def _from_list_parts_lazy(item, splitter: MValue) -> list:
    """FIX37 (measured): an item whose read or split fails is one error cell, raised only when that cell is read
    (Table.Keys and Table.RowCount do not read it). FIX37b: the item itself is read here, not before."""
    try:
        return _from_list_parts(V.force(item), splitter)
    except MError as err:
        def fail(err=err) -> MValue:
            raise err
        return [V.Thunk(fail)]


def _from_list(items: MValue, splitter: MValue, columns: MValue, default: MValue, extra: MValue) -> MValue:
    mode = _extra_values_mode(extra)  # 0 List, 1 Error, 2 Ignore
    values = list(items.items) if isinstance(items, V.List) else _items(items)  # FIX37b: items read per cell
    # FIX37: with the columns named, a failed split is a lazy error cell; with columns null the first item's cells
    # set the width, so its failure is raised here (measured: b3_listdef)
    # FIX38 (measured, saved answers L-z225, L-z226): with columns null only the first item is split here (it sets the
    # width); a later item that fails is one lazy error cell, so Table.RowCount counts the rows without reading it
    if isinstance(columns, V.Null) and values:
        split = [_from_list_parts(V.force(values[0]), splitter)] + [_from_list_parts_lazy(v, splitter) for v in values[1:]]
    else:
        split = [_from_list_parts_lazy(value, splitter) for value in values]
    if isinstance(columns, V.Number) and columns.value < 0:
        raise V.generic_error("The columns parameter must be null, specify the number of columns, specify a list of "
                              "column names, or specify a table type.")
    if isinstance(columns, V.Number) and _count(columns) == 0:
        raise _unsupported("Table.FromList with zero columns")
    # a text splitter (not SplitByNothing, not null) makes text columns when every part is text; other cells are any
    from .value_fns import SPLIT_BY_NOTHING_VALUE  # local import: value_fns is loaded before this module's use
    parts_all = [part for parts in split for part in parts]
    # an empty or all-null list with a text splitter still makes text columns (CORPA2 fix 1, item 8)
    text_parts = (not isinstance(splitter, V.Null) and splitter is not SPLIT_BY_NOTHING_VALUE
                  and all(isinstance(part, (V.Text, V.Null)) for part in parts_all))
    # the null splitter pads short rows with "" (the default argument is not used there); other splitters pad with
    # the default argument (measured, review 3 rows r3_020..r3_023, r3_050)
    null_splitter = isinstance(splitter, V.Null)
    if isinstance(columns, V.Null):
        # the column count is the first item's cell count (measured: later longer items give error cells)
        width = len(split[0]) if split else 0
        names = [f"Column{k}" for k in range(1, width + 1)]
        kinds = [_TEXT_SPLIT_KIND if text_parts else "any"] * width
    elif isinstance(columns, V.TypeValue):
        typed = _literal_columns(columns)
        names = [name for name, _ in typed]
        kinds = [kind for _, kind in typed]
    else:
        names = [f"Column{k}" for k in range(1, _count(columns) + 1)] if isinstance(columns, V.Number) else _names(columns)
        kinds = [_TEXT_SPLIT_KIND if text_parts else "any"] * len(names)
    for i, name in enumerate(names):
        if name in names[:i]:
            raise _exists(name)
    # ExtraValues.List with columns null: a trailing list column after the data columns (measured, review 3 rows
    # r3_057..r3_071); its surplus values are not measured, so a surplus value there is an engine gap
    trailing_list = mode == 0 and isinstance(columns, V.Null)
    if trailing_list:
        names.append(f"Column{len(names) + 1}")
        kinds.append("list")
    width = len(names) - (1 if trailing_list else 0)
    if mode == 0 and not trailing_list and width:
        kinds[-1] = "list"  # ExtraValues.List: the last column holds the surplus as a list
    rows = []
    for parts in split:
        if mode == 1 and len(parts) > width:
            rows.append(tuple(_surplus_cell() for _ in names))  # surplus under ExtraValues.Error: an error row
            continue
        if trailing_list and len(parts) > width:
            raise _unsupported("surplus values with ExtraValues.List and columns null")
        cells = []
        for i in range(width):
            if mode == 0 and not trailing_list and i == width - 1:
                cells.append(V.List(tuple(parts[i:])))
            elif i < len(parts):
                cells.append(parts[i])
            elif null_splitter:
                cells.append(V.Text(""))
            else:
                cells.append(V.force(default) if not isinstance(default, V.Null) else V.Null())
        if trailing_list:
            cells.append(V.List(()))
        rows.append(tuple(cells))
    B.will_items(len(rows) * len(names))  # LIM1: rows x columns, before the cells are built
    return V.Table(tuple(zip(names, kinds)), tuple(rows))


def _from_value(value: MValue, options: MValue) -> MValue:
    name = "Value"
    if not isinstance(options, V.Null):
        record = _record_arg(options)
        for field in record.names():
            if field != "DefaultColumnName":
                raise _unsupported("option of Table.FromValue")
            name = _text(record.get(field))
    if isinstance(value, V.Table):
        return value
    if isinstance(value, V.Record):
        if name != "Value":
            raise _unsupported("record with a column name")
        rows = tuple((V.Text(field), value.get(field)) for field in value.names())
        return V.Table((("Name", "text"), ("Value", "any")), rows)
    if isinstance(value, V.List):
        return V.Table(((name, "any"),), tuple((item,) for item in value.items))
    if isinstance(value, V.Null):
        return V.Table(((name, _col("Null.Type", True)),), ((value,),))
    kind = V.kind_of(value)
    if kind in ("number", "text"):
        return V.Table(((name, kind),), ((value,),))
    if kind in ("logical", "date", "time", "datetime", "datetimezone", "duration", "binary", "function", "type"):
        return V.Table(((name, _col(_PRIMITIVE_TYPE_NAMES[kind] + ".Type", False)),), ((value,),))
    raise _unsupported("table from this value")


def _ordinal_min_max(values: list) -> tuple:
    ordered = sorted(values, key=cmp_to_key(compare))
    return ordered[0], ordered[-1]


def _profile(table: MValue) -> MValue:
    t = _table(table)
    rows = []
    for i, (name, column_kind) in enumerate(t.columns):
        kind = _base(column_kind)
        cells = [V.force(row[i]) for row in t.rows]
        count = len(cells)
        nulls = sum(1 for cell in cells if isinstance(cell, V.Null))
        values = [cell for cell in cells if not isinstance(cell, V.Null)]
        if kind == "any":
            rows.append((V.Text(name), V.Null(), V.Null(), V.Null(), V.Null(),
                         V.Number(float(count)), V.Number(float(nulls)), V.Null()))
            continue
        if not values or (nulls and kind != "text"):
            raise _unsupported("profile of a typed column with nulls or no values")
        # WIRE2 (saved Power BI answer c2_172, Region with 3 nulls): DistinctCount counts null as one value, and the
        # NullCount is the number of nulls. Only that text case is measured with nulls; other kinds are refused.
        distinct = len({_key((cell,)) for cell in values}) + (1 if nulls else 0)
        if kind == "number":
            # Only the Int64.Type and Number.Type TypeNames are measured; Currency, Percentage and Decimal keep the
            # explicit refusal. The nullable flag is not used: TransformColumnTypes gives every typed column the same
            # kind (flag 1), so `type number` and `type nullable number` cannot be told apart here.
            _base_kind, type_name, _nullable = _parts(column_kind)
            if type_name not in ("Int64.Type", "Number.Type"):
                raise _unsupported("profile of this number type")
            xs = [cell.value for cell in values]
            if len(xs) < 2 or any(math.isnan(x) for x in xs):
                raise _unsupported("profile of this number column")
            # WIRE2 review: the Average is the List.Average rule (first item plus the mean of the differences)
            mean = _average(values).value
            # WIRE2: the same Welford deviation as List.StandardDeviation (last-bit match to the saved answers of c2_172)
            deviation = _standard_deviation(V.List(tuple(values))).value
            rows.append((V.Text(name), V.Number(min(xs)), V.Number(max(xs)), V.Number(mean), V.Number(deviation),
                         V.Number(float(count)), V.Number(0.0), V.Number(float(distinct))))
        elif kind == "text":
            # Ordinal Min and Max are measured for plain ASCII values only; case-only differences and non-ASCII letters
            # would need the collation, which is not measured.
            texts = [cell.value for cell in values]
            if any(ord(ch) > 127 for text in texts for ch in text):
                raise _unsupported("profile of text with non-ASCII characters")
            if len(set(texts)) != len({text.lower() for text in texts}):
                raise _unsupported("profile of text that differs only by case")
            low, high = _ordinal_min_max(values)
            rows.append((V.Text(name), low, high, V.Null(), V.Null(),
                         V.Number(float(count)), V.Number(float(nulls)), V.Number(float(distinct))))
        elif kind == "date":
            # WIRE2 (saved Power BI answer c2_172): Min, Max and Count are measured; the Average is the date of the
            # mean day number. Only "a fraction below 0.5 goes down" is measured (floor); a fraction of 0.5 or more is
            # refused because the rounding rule for it is not measured.
            ordinals = [cell.value.toordinal() for cell in values]
            mean = sum(ordinals) / len(ordinals)
            if mean - math.floor(mean) >= 0.5:
                raise _unsupported("profile of a date column whose average rounds up")
            low = min(values, key=lambda cell: cell.value)
            high = max(values, key=lambda cell: cell.value)
            average = V.Date(_dt.date.fromordinal(math.floor(mean)))
            rows.append((V.Text(name), low, high, average, V.Null(),
                         V.Number(float(count)), V.Number(0.0), V.Number(float(distinct))))
        else:
            raise _unsupported("profile of this column type")
    # WIRE2 (saved Power BI answer c2_172): one row per column in column-name order. Measured on one table with plain
    # ASCII letter names only; any other names (digits, underscores, case ties, non-ASCII) are refused, not guessed.
    # A table made only of untyped (any) columns keeps the input order.
    if not all(_base(kind) == "any" for _, kind in t.columns):
        names = [name for name, _ in t.columns]
        plain = all(name and all(ch in _ASCII_LETTERS for ch in name) for name in names)
        if not plain or len({name.lower() for name in names}) != len(names) or \
                sorted(names) != sorted(names, key=str.lower):
            raise _unsupported("profile row order for these column names")
        rows.sort(key=lambda row: row[0].value)
    columns = (("Column", "text"), ("Min", "any"), ("Max", "any"), ("Average", "any"),
               ("StandardDeviation", _col("Number.Type", True)), ("Count", "number"), ("NullCount", "any"), ("DistinctCount", "any"))
    return V.Table(columns, tuple(rows))


_ASCII_LETTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _columns_of_type(table: MValue, types: MValue) -> MValue:
    t = _table(table)
    items = _items(types)
    if not items:
        return V.List(())
    matched = []
    for col_name, kind in t.columns:
        base, type_name, is_nullable = _parts(kind)
        match = False
        for type_value in items:
            if not isinstance(type_value, V.TypeValue):
                raise _unsupported("column type filter")
            name = type_value.name
            if name in ("list", "record", "table", "function"):
                if type_value.item is not None or type_value.fields is not None or type_value.signature is not None:
                    raise _unsupported("constructed column type filter")
            if name == "any":
                match = True
                break
            if name == "anynonnull":
                if not type_value.nullable:
                    if not is_nullable:
                        match = True
                        break
                    continue
                else:
                    match = True
                    break
            if name not in _PRIMITIVES:
                raise _unsupported("column type filter")
            if name == base:
                if not type_value.nullable and is_nullable:
                    continue
                match = True
                break
        if match:
            matched.append(V.Text(col_name))
    return V.List(tuple(matched))


# ---- cell access used by the evaluator ----------------------------------------

def table_field(table: V.Table, name: str, optional: bool) -> MValue:
    """``table[name]``: the column as a list."""
    if optional:
        raise _unsupported("optional column access on a table")
    i = _index(table, name)
    # LIM1: a column list is built once per table object (a table never changes). The cache is stored on the table,
    # so it is freed with it: the cached cells can point back at the table, which a global map would keep alive.
    columns = table.__dict__.get("_column_lists")
    if columns is None:
        columns = {}
        object.__setattr__(table, "_column_lists", columns)
    column = columns.get(name)
    if column is None:
        # FIX15: the column carries its type (item_kind) as Table.Column does; T[Col] and Table.Column agree (measured)
        column = columns[name] = V.List(tuple(row[i] for row in table.rows), None, False, table.columns[i][1])
    return column


def table_item(table: V.Table, index: MValue, optional: bool) -> MValue:
    """``table{n}``: the row as a record; ``table{n}?`` is null past the last row.
    ``table{[name=value]}``: the one row whose cells equal every field; see ``_table_key_row``."""
    if isinstance(index, V.Record):
        return _table_key_row(table, index, optional)
    if not isinstance(index, V.Number):
        shown = V.type_display(index)
        raise MError("Expression.Error", f"We cannot apply an index of type {shown}.",
                     detail=V.Record((("Value", table), ("Index", index))),
                     fmt="We cannot apply an index of type #{0}.", params=(V.Text(shown),), code="10058")
    k = V.to_int32(index)
    if k < 0:
        raise MError("Expression.Error", "The index cannot be negative.",
                     detail=V.Record((("Value", table), ("Index", index))),
                     fmt="The index cannot be negative.", code="10038")
    if k < len(table.rows):
        return _record(_names_of(table), table.rows[k])
    if optional:
        return V.Null()
    message = "There weren't enough elements in the enumeration to complete the operation."
    raise MError("Expression.Error", message, detail=table, fmt=message, code="10063")


def _table_key_row(table: V.Table, key: V.Record, optional: bool) -> MValue:
    """``table{[a=1,b="x"]}``: every field value is evaluated first, in order. A row matches when every field's
    column equals the field value (M equality, column names case-sensitive). A field that names no column matches
    no row. Short-circuit (Power BI, measured): the fields are compared left to right within a row and the row is
    abandoned at the first field that differs, so a later compared cell that is an error is not evaluated; the scan
    stops at the second match. Exactly one match gives the row as a record; no match is an error (null with ``?``);
    two or more matches are an error, also with ``?``."""
    names = _names_of(table)
    fields = [(name, V.force(item)) for name, item in key.fields]
    columns = [names.index(name) if name in names else None for name, _ in fields]
    found, count = None, 0
    for row in table.rows:
        matched = True
        for col, (_, value) in zip(columns, fields):
            if col is None or not _equals(V.force(row[col]), value):
                matched = False
                break
        if matched:
            count += 1
            if count > 1:
                break
            found = row
    if count == 1:
        return _record(names, found)
    if count > 1:
        message = "The key matched more than one row in the table."
        raise MError("Expression.Error", message, detail=key, fmt=message)
    if optional:
        return V.Null()
    message = "The key didn't match any rows in the table."
    raise MError("Expression.Error", message, detail=key, fmt=message)


# ---- Splitter and Combiner ------------------------------------------------------

_QUOTE_NONE, _QUOTE_CSV = 0, 1


def _combine_by_delimiter(delimiter: MValue, quote: MValue) -> MValue:
    """Combiner.CombineTextByDelimiter: null items count as empty text; with QuoteStyle.Csv (the default) an item
    that holds the delimiter, a double quote or a line break is wrapped in double quotes, its quotes doubled."""
    delim = _text(delimiter)
    if isinstance(quote, V.Null):
        style = _QUOTE_CSV
    elif isinstance(quote, V.Number):
        if quote.value not in (_QUOTE_NONE, _QUOTE_CSV):
            raise MError("Expression.Error", "The specified QuoteStyle is invalid.",
                         fmt="The specified QuoteStyle is invalid.")
        style = int(quote.value)
    else:
        raise _unsupported("quoteStyle argument that is not a number")

    def combine(items: MValue) -> MValue:
        parts, total = [], 0
        for item in _items(items):
            text = "" if isinstance(item, V.Null) else _text(item)
            if style == _QUOTE_CSV and any(c in text for c in '"\r\n'):
                text = '"' + text.replace('"', '""') + '"'
            elif style == _QUOTE_CSV and delim and delim in text:
                text = '"' + text.replace('"', '""') + '"'
            total += len(text) + (len(delim) if parts else 0)
            B.will_chars(total)  # LIM1: before the join
            parts.append(text)
        return V.Text(delim.join(parts))

    return _native((("texts", False),), combine, V.TypeValue("text"))


TABLE_GLOBALS: dict = {
    "#table": _native((("columns", False), ("rows", False)), _table_literal),
    "Table.Type": V.TypeValue("table"),
    "Type.TableSchema": _native((("type", False),), _type_table_schema),
    "ExtraValues.List": V.Number(0.0),
    "ExtraValues.Error": V.Number(1.0),
    "ExtraValues.Ignore": V.Number(2.0),
    "QuoteStyle.None": V.Number(0.0),
    "QuoteStyle.Csv": V.Number(1.0),
    "CsvStyle.QuoteAfterDelimiter": V.Number(0.0),
    "CsvStyle.QuoteAlways": V.Number(1.0),
    "JoinKind.Inner": V.Number(0.0),
    "JoinKind.LeftOuter": V.Number(1.0),
    "JoinKind.RightOuter": V.Number(2.0),
    "JoinKind.FullOuter": V.Number(3.0),
    "JoinKind.LeftAnti": V.Number(4.0),
    "JoinKind.RightAnti": V.Number(5.0),
    "JoinKind.LeftSemi": V.Number(6.0),
    "JoinKind.RightSemi": V.Number(7.0),
    # JOIN1: the numbers of the JoinAlgorithm members other than Dynamic are a guess (only the names are measured)
    "JoinAlgorithm.Dynamic": V.Number(0.0),
    "JoinAlgorithm.PairwiseHash": V.Number(1.0),
    "JoinAlgorithm.SortMerge": V.Number(2.0),
    "JoinAlgorithm.LeftHash": V.Number(3.0),
    "JoinAlgorithm.RightHash": V.Number(4.0),
    "JoinAlgorithm.LeftIndex": V.Number(5.0),
    "JoinAlgorithm.RightIndex": V.Number(6.0),
    "GroupKind.Local": V.Number(0.0),
    "GroupKind.Global": V.Number(1.0),
    "RankKind.Competition": V.Number(0.0),
    "RankKind.Dense": V.Number(1.0),
    "RankKind.Ordinal": V.Number(2.0),
    "Combiner.CombineTextByDelimiter": _native((("delimiter", False), ("quoteStyle", True)),
                                               _combine_by_delimiter),
    "Table.RowCount": _native((("table", False),), _row_count),
    "Table.ColumnCount": _native((("table", False),), _column_count),
    "Table.ColumnNames": _native((("table", False),), _column_names),
    "Table.ToRecords": _native((("table", False),), _to_records),
    "Table.ToRows": _native((("table", False),), _to_rows),
    "Table.ToColumns": _native((("table", False),), _to_columns),
    "Table.ToList": _native((("table", False), ("combiner", True)), _to_list),
    "Table.First": _native((("table", False), ("default", True)), _first),
    "Table.Last": _native((("table", False), ("default", True)), _last),
    "Table.IsEmpty": _native((("table", False),), _is_empty),
    "Table.Column": _native((("table", False), ("column", False)), _column),
    "Table.Keys": _native((("table", False),), _keys),
    "Table.HasColumns": _native((("table", False), ("columns", False)), _has_columns),
    "Table.Contains": _native((("table", False), ("row", False), ("equationCriteria", True)), _contains),
    "Table.ContainsAny": _native((("table", False), ("rows", False), ("equationCriteria", True)), _contains_any),
    "Table.PositionOf": _native((("table", False), ("row", False), ("occurrence", True),
                                 ("equationCriteria", True)), _position_of),
    "Table.MatchesAllRows": _native((("table", False), ("condition", False)), _matches_all_rows),
    "Table.MatchesAnyRows": _native((("table", False), ("condition", False)), _matches_any_rows),
    "Table.FindText": _native((("table", False), ("text", False)), _find_text),
    "Table.Transpose": _native((("table", False), ("columns", True)),
                               V.refuse_given_optionals(_transpose, 1, "Table.Transpose columns argument")),
    "Table.Schema": _native((("table", False),), _schema),
    "Table.Buffer": _native((("table", False), ("bufferSize", True)),
                           V.refuse_given_optionals(_buffer, 1, "Table.Buffer bufferSize argument")),
    "Table.DemoteHeaders": _native((("table", False),), _demote_headers),
    "Table.PromoteHeaders": _native((("table", False), ("options", True)), _promote_headers),
    "Table.ReverseRows": _native((("table", False),), _reverse_rows),
    "Table.FirstN": _native((("table", False), ("countOrCondition", False)), _first_n),
    "Table.LastN": _native((("table", False), ("countOrCondition", True)), _last_n),
    "Table.Skip": _native((("table", False), ("countOrCondition", True)), _remove_first_n),
    "Table.RemoveFirstN": _native((("table", False), ("countOrCondition", True)), _remove_first_n),
    "Table.RemoveLastN": _native((("table", False), ("countOrCondition", True)), _remove_last_n),
    "Table.Range": _native((("table", False), ("offset", False), ("count", True)), _range),
    "Table.Repeat": _native((("table", False), ("count", False)), _repeat),
    "Table.SelectColumns": _native((("table", False), ("columns", False), ("missingField", True)),
                                   _select_columns),
    "Table.RemoveColumns": _native((("table", False), ("columns", False), ("missingField", True)),
                                   _remove_columns),
    "Table.ReorderColumns": _native((("table", False), ("columnOrder", False), ("missingField", True)),
                                    _reorder_columns),
    "Table.RenameColumns": _native((("table", False), ("renames", False), ("missingField", True)),
                                   _rename_columns),
    "Table.PrefixColumns": _native((("table", False), ("prefix", False)), _prefix_columns),
    "Table.TransformColumns": _native((("table", False), ("transforms", False),
                                       ("defaultTransformation", True), ("missingField", True)),
                                      _transform_columns),
    "Table.TransformColumnTypes": _native((("table", False), ("typeTransformations", False),
                                           ("culture", True)), _transform_column_types),
    "Table.ReplaceValue": _native((("table", False), ("oldValue", False), ("newValue", False),
                                   ("replacer", False), ("columns", False)), _replace_value_table),
    "Table.FillDown": _native((("table", False), ("columns", False)), _fill_down),
    "Table.FillUp": _native((("table", False), ("columns", False)), _fill_up),
    "Table.Distinct": _native((("table", False), ("equationCriteria", True)), _pend_distinct),
    "Table.IsDistinct": _native((("table", False), ("equationCriteria", True)), _is_distinct),
    "Table.Sort": _native((("table", False), ("comparisonCriteria", False)), _pend_sort),
    "Table.Max": _native((("table", False), ("column", False), ("default", True)), _max),
    "Table.Min": _native((("table", False), ("column", False), ("default", True)), _min),
    "Table.MaxN": _native((("table", False), ("column", False), ("countOrCondition", False)), _max_n),
    "Table.MinN": _native((("table", False), ("column", False), ("countOrCondition", False)), _min_n),
    "Table.Group": _native((("table", False), ("key", False), ("aggregatedColumns", False),
                            ("groupKind", True), ("comparer", True)), _pend_group),
    "Table.AddKey": _native((("table", False), ("columns", False), ("isPrimary", False)), _add_key),
    "Table.ReplaceKeys": _native((("table", False), ("keys", False)), _replace_keys),
    "Table.AddColumn": _native((("table", False), ("newColumnName", False), ("columnGenerator", False),
                                ("columnType", True)), _add_column),
    "Table.AddIndexColumn": _native((("table", False), ("newColumnName", False), ("initialValue", True),
                                     ("increment", True), ("columnType", True)), _add_index_column),
    "Table.DuplicateColumn": _native((("table", False), ("columnName", False), ("newColumnName", False),
                                      ("columnType", True)), _duplicate_column),
    "Table.SelectRows": _native((("table", False), ("condition", False)), _select_rows),
    "Table.RemoveRows": _native((("table", False), ("offset", False), ("count", True)), _remove_rows),
    "Table.InsertRows": _native((("table", False), ("offset", False), ("rows", False)), _insert_rows),
    "Table.RemoveMatchingRows": _native((("table", False), ("rows", False), ("equationCriteria", True)),
                                        _remove_matching_rows),
    "Table.SelectRowsWithErrors": _native((("table", False), ("columns", True)), _select_rows_with_errors),
    "Table.RemoveRowsWithErrors": _native((("table", False), ("columns", True)), _remove_rows_with_errors),
    "Table.ReplaceErrorValues": _native((("table", False), ("errorReplacement", False)), _replace_error_values),
    "Table.SplitColumn": _native((("table", False), ("sourceColumn", False), ("splitter", False),
                                  ("columnNamesOrNumberOfColumns", True), ("default", True), ("extraColumns", True)),
                                 _split_column),
    "Table.CombineColumns": _native((("table", False), ("sourceColumns", False), ("combiner", False),
                                     ("column", False)), _combine_columns),
    "Table.ExpandRecordColumn": _native((("table", False), ("column", False), ("fieldNames", False),
                                         ("newColumnNames", True)), _expand_record_column),
    "Table.ExpandTableColumn": _native((("table", False), ("column", False), ("columnNames", False),
                                        ("newColumnNames", True)), _expand_table_column),
    "Table.Pivot": _native((("table", False), ("pivotValues", False), ("attributeColumn", False),
                            ("valueColumn", False), ("aggregationFunction", True)), _pend_pivot),
    "Table.Unpivot": _native((("table", False), ("pivotColumns", False), ("attributeColumn", False),
                              ("valueColumn", False)), _unpivot),
    "Table.UnpivotOtherColumns": _native((("table", False), ("pivotColumns", False), ("attributeColumn", False),
                                          ("valueColumn", False)), _unpivot_other_columns),
    "Table.ColumnsOfType": _native((("table", False), ("columnTypes", False)), _columns_of_type),
    "Table.Combine": _native((("tables", False), ("columns", True)), _combine),
    "Table.Join": _native((("table1", False), ("key1", False), ("table2", False), ("key2", False),
                           ("joinKind", True), ("joinAlgorithm", True), ("keyEqualityComparers", True)),
                          _join_algorithm),
    "Table.NestedJoin": _native((("table1", False), ("key1", False), ("table2", False), ("key2", False),
                                 ("newColumnName", False), ("joinKind", True), ("keyEqualityComparers", True)),
                                _nested_join_checked),
    "Table.FromRows": _native((("rows", False), ("columns", True)), _from_rows),
    "Table.FromColumns": _native((("lists", False), ("columns", True)), _from_columns),
    "Table.FromList": _native((("list", False), ("splitter", True), ("columns", True), ("default", True),
                              ("extraValues", True)), _from_list),
    "Table.FromValue": _native((("value", False), ("options", True)), _from_value),
    "Table.Profile": _native((("table", False), ("additionalAggregates", True)),
                             V.refuse_given_optionals(_profile, 1, "Table.Profile additionalAggregates argument")),
    "Table.TransformRows": _native((("table", False), ("transform", False)), _transform_rows),
    "Table.SingleRow": _native((("table", False),), _single_row),
    "Table.AlternateRows": _native((("table", False), ("offset", False), ("skip", False), ("take", False)),
                                  _alternate_rows),
    "Table.ExpandListColumn": _native((("table", False), ("column", False)), _expand_list_column),
    "Table.ReplaceRows": _native((("table", False), ("offset", False), ("count", False), ("rows", False)),
                                 _replace_rows),
    "Table.ReplaceMatchingRows": _native((("table", False), ("replacements", False), ("equationCriteria", True)),
                                         _replace_matching_rows),
    "Table.Split": _native((("table", False), ("pageSize", False)), _split_table),
    "Table.SplitAt": _native((("table", False), ("count", False)), _split_at),
    "Table.Partition": _native((("table", False), ("column", False), ("groups", False), ("hash", False)),
                               _partition),
    "Table.FromPartitions": _native((("partitionColumn", False), ("partitions", False), ("partitionType", True)),
                                    V.refuse_given_optionals(_from_partitions, 2,
                                                             "Table.FromPartitions partitionType argument")),
    "Table.PartitionKey": _native((("table", False),), _table_partition_key),
    "Table.PartitionValues": _native((("table", False),), _table_partition_values),
    "Table.AddRankColumn": _native((("table", False), ("newColumnName", False), ("comparisonCriteria", False),
                                    ("options", True)), _add_rank_column),
    "Table.TransformColumnNames": _native((("table", False), ("nameGenerator", False), ("options", True)),
                                         V.refuse_given_optionals(_transform_column_names, 2,
                                                                  "Table.TransformColumnNames options argument")),
    "Table.FirstValue": _native((("table", False), ("default", True)), _first_value),
    "Table.ContainsAll": _native((("table", False), ("rows", False), ("equationCriteria", True)), _contains_all_rows),
    "Table.PositionOfAny": _native((("table", False), ("rows", False), ("occurrence", True),
                                    ("equationCriteria", True)), _position_of_any_rows),
    "Table.CombineColumnsToRecord": _native((("table", False), ("newColumnName", False), ("columns", False),
                                             ("options", True)),
                                            V.refuse_given_optionals(_combine_columns_to_record, 3,
                                                                     "Table.CombineColumnsToRecord options argument")),
    "Table.AggregateTableColumn": _native((("table", False), ("column", False), ("aggregations", False)),
                                          _aggregate_table_column),
    "Table.AddJoinColumn": _native((("table1", False), ("key1", False), ("table2", False), ("key2", False),
                                    ("newColumnName", False)), _add_join_column),
    "Table.ApproximateRowCount": _native((("table", False),), _approximate_row_count),
    "Table.StopFolding": _native((("table", False),), _stop_folding),
}
