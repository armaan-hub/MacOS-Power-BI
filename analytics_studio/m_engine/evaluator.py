"""Evaluator for Power Query M expressions (values in ``values.py``, library in ``stdlib.py``).

Lazy by design: ``let`` bindings, record fields and function arguments are thunks that
run at most once, when read. Errors are ``MError`` exceptions; ``try`` catches them.
Operator rules and messages follow Power BI's answers (see the battery in the tests).
"""

from __future__ import annotations

import math
import sys
from typing import Any, Optional

from . import ast as A
from . import budget as B
from . import clock as C
from . import values as V

_budget_local = B.local  # LIM1: the hot paths test the engaged count, then the budget, before calling the budget
_budget_engaged = B.ENGAGED
from .canonical import to_canonical
from .lexer import MSyntaxError
from .parser import parse
from .live_source_names import gap_message, is_gap_message
from .pbi_library_names import PBI_LIBRARY_NAMES
from .stdlib import GLOBALS
from .table_fns import combine_tables, project_table, table_field, table_item
from .values import MError, MValue, Thunk, engine_gap_count, force, last_engine_gap_message, note_engine_gap, same_gap_refusal


class Env:
    """A scope. ``hidden`` is set on the scope a binding's own initializer runs in: a plain reference to
    the binding's own name skips the enclosing scope (``let x = x in x`` fails), ``@x`` does not."""
    __slots__ = ("vars", "parent", "hidden")

    def __init__(self, variables: dict, parent: Optional["Env"] = None, hidden: Optional[str] = None):
        self.vars = variables
        self.parent = parent
        self.hidden = hidden

    def lookup(self, name: str, inclusive: bool = False) -> MValue:
        env: Optional[Env] = self
        while env is not None:
            if env.hidden == name and not inclusive:
                env = env.parent.parent if env.parent is not None else None
                continue
            if name in env.vars:
                return force(env.vars[name])
            env = env.parent
        if name == "_":
            raise MError("Expression.Error", "There is an unknown identifier. "
                         "Did you use the [field] shorthand for a _[field] outside of an 'each' expression?")
        if name in PBI_LIBRARY_NAMES:
            # a real Power BI library function this engine does not implement: an engine gap, so a guard that counts
            # gaps refuses even when try ... otherwise hides this error (a typo or unbound user name is not a gap)
            note_engine_gap(gap_message(name))
        raise MError("Expression.Error", f"The import {name} matches no exports. Did you miss a module reference?")


from dataclasses import replace as _dc_replace


# ---- type nodes -------------------------------------------------------------

def type_of_node(node: A.Node, env: Optional["Env"] = None) -> V.TypeValue:
    if isinstance(node, A.PrimitiveType):
        return V.TypeValue(node.name)
    if isinstance(node, A.TypeValueExpr):
        # a type value such as Int64.Type is kept as it is (its label is the Table.Schema TypeName)
        if env is None:
            raise MError("Expression.Error", "unknown type expression")
        value = evaluate(node.expr, env)
        if not isinstance(value, V.TypeValue):
            raise V.convert_error(value, V.TypeValue("type"))
        return value
    if isinstance(node, A.NullableType):
        inner = type_of_node(node.inner, env)
        return _dc_replace(inner, nullable=True)
    if isinstance(node, A.ListType):
        return V.TypeValue("list", item=type_of_node(node.item, env))
    if isinstance(node, A.RecordType):
        return V.TypeValue("record", fields=tuple((f.name, type_of_node(f.type_, env), f.optional) for f in node.fields),
                           open_record=node.open_)
    if isinstance(node, A.TableType):
        return V.TypeValue("table", fields=tuple((f.name, type_of_node(f.type_, env), f.optional)
                                                 for f in node.row.fields))
    if isinstance(node, A.FunctionType):
        names = [p.name for p in node.params]
        for name in names:
            if names.count(name) > 1:
                raise MError("Expression.Error", f"Duplicate parameter named '{name}'.")
        params = tuple((p.name, type_of_node(p.type_, env) if p.type_ is not None else V.TypeValue("any"), p.optional)
                       for p in node.params)
        ret = type_of_node(node.return_type, env) if node.return_type is not None else None
        return V.TypeValue("function", signature=(params, ret))
    raise MError("Expression.Error", "unknown type expression")


# ---- records, errors and functions -----------------------------------------

def _not_found_field(name: str, record: V.Record) -> MError:
    return MError("Expression.Error", f"The field '{name}' of the record wasn't found.", detail=record,
                  fmt="The field '#{0}' of the record wasn't found.", params=(V.Text(name),), code="10071")


_CONSTANT_NODES = (A.NumberLiteral, A.TextLiteral, A.LogicalLiteral, A.NullLiteral)  # FIX37: kept eager


def _lazy_list(node: A.ListExpr, env) -> V.List:
    """A list literal whose items are thunks: an item that raises is raised only when it is read (see the
    Table.FromColumns argument in the Invocation branch). Nested list literals are lazy too."""
    items: list = []
    for item in node.items:
        if isinstance(item, A.ListRange):
            items += _range_items(evaluate(item.start, env), evaluate(item.end, env))
        elif isinstance(item, A.ListExpr):
            items.append(Thunk(lambda item=item: _lazy_list(item, env)))
        else:
            items.append(Thunk(lambda item=item: evaluate(item, env)))
    return V.List(tuple(items), None, True)


def _lazy_top_items(node: A.ListExpr, env) -> V.List:
    """FIX30: the top-level items of a list literal are thunks; a nested list literal is evaluated as on main."""
    items: list = []
    for item in node.items:
        if isinstance(item, A.ListRange):
            items += _range_items(evaluate(item.start, env), evaluate(item.end, env))
        else:
            items.append(Thunk(lambda item=item: evaluate(item, env)))
    return V.List(tuple(items), None, True)


def error_record(err: MError) -> V.Record:
    """The record that ``try`` puts in its Error field."""
    message = V.Text(err.message) if err.message is not None else V.Null()
    fmt = V.Text(err.fmt) if err.fmt is not None else V.Null()
    params = V.List(tuple(err.params)) if err.params is not None else V.Null()
    code = V.Text(err.code) if err.code is not None else V.Null()
    detail = err.detail if err.detail is not None else V.Null()
    return V.Record((
        ("Reason", V.Text(err.reason)), ("Message", message), ("Detail", detail),
        ("Message.Format", fmt), ("Message.Parameters", params), ("ErrorCode", code),
    ))


def _optional_text(record: V.Record, name: str) -> Optional[str]:
    item = record.get(name)
    if item is None or isinstance(item, V.Null):
        return None
    if isinstance(item, V.Text):
        return item.value
    raise V.convert_error(item, V.TypeValue("text"))


def error_from_value(value: MValue) -> MError:
    """What ``error <value>`` raises: text is the message; a record gives Reason, Message, Detail."""
    if isinstance(value, V.Text):
        return MError("Expression.Error", value.value, fmt=value.value)
    if isinstance(value, V.Record):
        if value.has("Reason"):
            reason_item = value.get("Reason")
            if not isinstance(reason_item, V.Text):
                raise V.convert_error(reason_item, V.TypeValue("text"))
            reason = reason_item.value
        else:
            reason = "Expression.Error"
        message = _optional_text(value, "Message")
        detail_item = value.get("Detail")
        detail = None if detail_item is None or isinstance(detail_item, V.Null) else detail_item
        fmt = _optional_text(value, "Message.Format")
        params_item = value.get("Message.Parameters")
        params = None
        if isinstance(params_item, V.List):
            params = tuple(force(item) for item in params_item.items)
        code = _optional_text(value, "ErrorCode")
        if fmt is not None:
            message = _format_message(fmt, params or ())
        return MError(reason, message, detail, fmt, params, code)
    raise V.convert_error(value, V.TypeValue("record"))


def _format_message(fmt: str, params: tuple) -> str:
    """Fill ``#{0}``-style placeholders of a Message.Format with the parameters' text."""
    out = fmt
    for index, item in enumerate(params):
        out = out.replace("#{%d}" % index, item.value if isinstance(item, V.Text) else V.describe_value(item))
    return out


def arity_error(fn: V.Function, items: list) -> MError:
    """The error of a call with the wrong number of arguments. Power BI first forces every passed argument, in order
    (an error value in any of them raises first). The error record has Detail [Pattern=null, Arguments={passed
    values}], Message.Format and Message.Parameters {passed, min} or {passed, min, max}, and ErrorCode 10065 (no
    optional parameters) or 10067 (optional parameters)."""
    passed_values = tuple(force(item) for item in items)
    specs = fn.params
    required = sum(1 for spec in specs if not spec.optional)
    total = len(specs)
    passed = len(passed_values)
    if required == total:
        message = f"{passed} arguments were passed to a function which expects {total}."
        fmt = "#{0} arguments were passed to a function which expects #{1}."
        params = (V.Number(float(passed)), V.Number(float(total)))
        code = "10065"
    else:
        message = f"{passed} arguments were passed to a function which expects between {required} and {total}."
        fmt = "#{0} arguments were passed to a function which expects between #{1} and #{2}."
        params = (V.Number(float(passed)), V.Number(float(required)), V.Number(float(total)))
        code = "10067"
    detail = V.Record((("Pattern", V.Null()), ("Arguments", V.List(passed_values))))
    return MError("Expression.Error", message, detail=detail, fmt=fmt, params=params, code=code)


def apply_function(fn: MValue, items: list) -> MValue:
    """Call a function value with lazy argument items (Thunk or MValue)."""
    if not isinstance(fn, V.Function):
        raise V.convert_error(fn, V.TypeValue("function"))
    if fn.variadic:
        return fn.invoke(list(items))
    specs = fn.params
    required = sum(1 for spec in specs if not spec.optional)
    if len(items) < required or len(items) > len(specs):
        raise arity_error(fn, items)
    bound: list = []
    for index, spec in enumerate(specs):
        if index < len(items):
            raw = items[index]
            if spec.type_ is not None:
                bound.append(Thunk(lambda raw=raw, t=spec.type_: V.check_type(force(raw), t)))
            else:
                bound.append(raw)
        else:
            bound.append(V.Null())
    result = fn.invoke(bound)
    if fn.return_type is not None:
        result = V.check_type(result, fn.return_type)
    return result


def _closure(params: tuple, return_type: Optional[V.TypeValue], body: A.Node, env: Env) -> V.Function:
    seen: set = set()
    for p in params:
        if p.name in seen:
            raise MError("Expression.Error", f"Duplicate parameter named '{p.name}'.")
        seen.add(p.name)
    specs = tuple(V.ParamSpec(p.name, type_of_node(p.type_, env) if p.type_ is not None else None, p.optional)
                  for p in params)

    def invoke(bound: list) -> MValue:
        scope = Env({spec.name: item for spec, item in zip(specs, bound)}, env)
        return evaluate(body, scope)

    origin = "closure"
    if (return_type is None and len(params) == 1 and isinstance(body, A.Identifier)
            and body.name == params[0].name and not body.inclusive):
        origin = "identity"
    return V.Function(specs, invoke, return_type, None, origin, False, body)


# ---- logical -----------------------------------------------------------------

def _truth(value: MValue, op: str, left: MValue, right: MValue) -> Optional[bool]:
    if isinstance(value, V.Logical):
        return value.value
    if isinstance(value, V.Null):
        return None
    raise V.convert_error(value, V.TypeValue("logical"))


def _or_value(left: MValue, right_node: A.Node, env: Env) -> MValue:
    if isinstance(left, V.Logical) and left.value:
        return V.Logical(True)
    right = evaluate(right_node, env)
    l, r = _truth(left, "or", left, right), _truth(right, "or", left, right)
    if l is False:
        return right if isinstance(right, V.Logical) else V.Null()
    return V.Logical(True) if r is True else V.Null()


def _and_value(left: MValue, right_node: A.Node, env: Env) -> MValue:
    if isinstance(left, V.Logical) and not left.value:
        return V.Logical(False)
    right = evaluate(right_node, env)
    l, r = _truth(left, "and", left, right), _truth(right, "and", left, right)
    if r is False:
        return V.Logical(False)
    if l is True:
        return right if isinstance(right, V.Logical) else V.Null()
    return V.Null()


# ---- equality and comparison ------------------------------------------------

def equals(a: MValue, b: MValue) -> bool:
    if isinstance(a, V.Null) or isinstance(b, V.Null):
        return isinstance(a, V.Null) and isinstance(b, V.Null)
    kind = V.kind_of(a)
    if kind != V.kind_of(b):
        return False
    if kind in ("logical", "number", "text", "date", "binary"):
        return a.value == b.value
    if kind in ("time", "datetime", "duration"):
        return a.ticks == b.ticks
    if kind == "datetimezone":
        return V.utc_ticks(a) == V.utc_ticks(b)
    if kind == "list":
        # FIX37c (measured): items are compared in order over the shorter length, stopping at the first unequal pair;
        # only then are the lengths compared (an error item after a difference is never read)
        for x, y in zip(a.items, b.items):
            if not equals(force(x), force(y)):
                return False
        return len(a.items) == len(b.items)
    if kind == "record":
        if sorted(a.names()) != sorted(b.names()):
            return False
        return all(equals(a.get(name), b.get(name)) for name in a.names())
    if kind == "table":
        return a.columns == b.columns and len(a.rows) == len(b.rows) and all(
            all(equals(force(x), force(y)) for x, y in zip(ra, rb)) for ra, rb in zip(a.rows, b.rows))
    if kind == "type":
        # Power BI answer check 2026-11-18: a constructed type (type table [a = number], type {number},
        # type [a = number], a function type) is equal only to the same value; a primitive type (with its
        # nullability and facet label) compares by value
        if _is_constructed_type(a) or _is_constructed_type(b) or a.__dict__.get("_identity") \
                or b.__dict__.get("_identity"):
            return a is b
        return a.name == b.name and a.nullable == b.nullable and a.label == b.label
    return a is b


def _is_constructed_type(t: V.TypeValue) -> bool:
    return (t.fields is not None or t.item is not None or t.signature is not None or t.open_record
            or t.raw_fields is not None)


_COMPARABLE = frozenset({"logical", "number", "text", "date", "time", "datetime", "datetimezone",
                         "duration", "binary"})


def _sort_key(value: MValue) -> Any:
    kind = V.kind_of(value)
    if kind == "logical":
        return int(value.value)
    if kind in ("number", "text", "date", "binary"):
        return value.value
    if kind == "datetimezone":
        return V.utc_ticks(value)
    return value.ticks  # time, datetime, duration


def _less(x: Any, y: Any) -> bool:
    """x < y; a NaN sorts below every number (and ``#nan < #nan`` is false), as in .NET's CompareTo."""
    if isinstance(x, float) and math.isnan(x):
        return not (isinstance(y, float) and math.isnan(y))
    if isinstance(y, float) and math.isnan(y):
        return False
    return x < y


# What null may be combined with (measured against Power BI): the other operand's kinds for which the result
# is null. Any other kind is an operator error that names the other operand first and null second.
_NULL_ARITHMETIC = {
    "+": frozenset({"number", "date", "time", "datetime", "datetimezone", "duration"}),
    "-": frozenset({"number", "date", "time", "datetime", "datetimezone", "duration"}),
    "*": frozenset({"number", "duration"}),
    "/": frozenset({"number", "duration"}),
    "&": frozenset({"text", "date", "time"}),
}
_SWAPPED_RELATION = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}


def _null_operand(op: str, a: MValue, b: MValue, allowed: frozenset) -> MValue:
    """The result of ``a op b`` when at least one operand is null."""
    a_null, b_null = isinstance(a, V.Null), isinstance(b, V.Null)
    if a_null and b_null:
        return V.Null()
    other = b if a_null else a
    if V.kind_of(other) in allowed:
        return V.Null()
    if op in _SWAPPED_RELATION and a_null:
        op = _SWAPPED_RELATION[op]
    raise V.operator_error(op, other, V.Null())


def relational(op: str, a: MValue, b: MValue) -> MValue:
    """< <= > >=. Power BI names the types right to left for mixed kinds; copied from the battery."""
    if isinstance(a, V.Null) or isinstance(b, V.Null):
        return _null_operand(op, a, b, _COMPARABLE)
    ka, kb = V.kind_of(a), V.kind_of(b)
    if ka in _COMPARABLE and ka == kb:
        x, y = _sort_key(a), _sort_key(b)
        if op == "<":
            return V.Logical(_less(x, y))
        if op == ">":
            return V.Logical(_less(y, x))
        if op == ">=":
            return V.Logical(not _less(x, y))
        return V.Logical(not _less(y, x))  # <=
    if ka in _COMPARABLE:  # measured: a comparable left operand with any other kind reports ``<`` (b, a)
        raise V.operator_error("<", b, a)
    raise V.operator_error(op, a, b)


# ---- arithmetic -------------------------------------------------------------

def _num_op(op: str, x: float, y: float) -> float:
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if y == 0:
        if math.isnan(x) or x == 0:
            return math.nan
        return math.copysign(math.inf, x) * math.copysign(1.0, y)
    return x / y


def _scale_duration(ticks: int, factor: float) -> MValue:
    """Duration times a number (truncated to whole ticks); NaN, infinity or an overflow is a range error."""
    if math.isnan(factor) or math.isinf(factor):
        raise V.duration_range_error()
    return V.make_duration(int(ticks * factor))


def _divide_duration(ticks: int, divisor: float) -> MValue:
    if math.isnan(divisor) or divisor == 0:
        raise V.duration_range_error()
    return V.make_duration(int(ticks / divisor))


def arithmetic(op: str, a: MValue, b: MValue) -> MValue:
    if isinstance(a, V.Null) or isinstance(b, V.Null):
        return _null_operand(op, a, b, _NULL_ARITHMETIC[op])
    ka, kb = V.kind_of(a), V.kind_of(b)
    if ka == "number" and kb == "number":
        return V.Number(_num_op(op, a.value, b.value))
    sign = 1 if op == "+" else -1
    if ka == "duration" and kb == "duration":
        if op in "+-":
            return V.make_duration(a.ticks + sign * b.ticks)
        if op == "/":
            return V.Number(_num_op("/", float(a.ticks), float(b.ticks)))
    if ka == "duration" and kb == "number" and op == "*":
        return _scale_duration(a.ticks, b.value)
    if ka == "number" and kb == "duration" and op == "*":
        return _scale_duration(b.ticks, a.value)
    if ka == "duration" and kb == "number" and op == "/":
        return _divide_duration(a.ticks, b.value)
    if ka == "date" and kb == "duration" and op in "+-":
        return V.make_date_from_ticks(_floor_to_day(V.date_ticks(a.value) + sign * b.ticks))
    if ka == "duration" and kb == "date" and op == "+":
        return V.make_date_from_ticks(_floor_to_day(V.date_ticks(b.value) + a.ticks))
    if ka == "date" and kb == "date" and op == "-":
        return V.Duration(V.date_ticks(a.value) - V.date_ticks(b.value))
    if ka == "time" and kb == "duration" and op in "+-":
        return V.make_time(a.ticks + sign * b.ticks)
    if ka == "duration" and kb == "time" and op == "+":
        return V.make_time(b.ticks + a.ticks)
    if ka == "time" and kb == "time" and op == "-":
        return V.Duration(a.ticks - b.ticks)
    if ka == "datetime" and kb == "duration" and op in "+-":
        return V.make_datetime(a.ticks + sign * b.ticks)
    if ka == "duration" and kb == "datetime" and op == "+":
        return V.make_datetime(b.ticks + a.ticks)
    if ka == "datetime" and kb == "datetime" and op == "-":
        return V.Duration(a.ticks - b.ticks)
    if ka == "datetimezone" and kb == "duration" and op in "+-":
        return V.make_datetimezone(a.ticks + sign * b.ticks, a.offset_minutes)
    if ka == "duration" and kb == "datetimezone" and op == "+":
        return V.make_datetimezone(b.ticks + a.ticks, b.offset_minutes)
    if ka == "datetimezone" and kb == "datetimezone" and op == "-":
        return V.Duration(V.utc_ticks(a) - V.utc_ticks(b))
    raise V.operator_error(op, a, b)


def _floor_to_day(ticks: int) -> int:
    return ticks - ticks % V.TICKS_PER_DAY


def _joined_kind(a: V.List, b: V.List) -> tuple:
    """(literal, item_kind) of a & b for two lists (FIX15, measured in Power BI with Table.FromColumns):
    a literal operand with a literal or typed one gives any (literal); two typed operands of the same type keep that
    type; two typed operands of different types, or any unproven operand, stay unproven (the caller refuses)."""
    if a.literal and b.literal:
        return True, None
    if a.literal and b.item_kind is not None:
        return True, None
    if b.literal and a.item_kind is not None:
        return True, None
    if a.item_kind is not None and a.item_kind == b.item_kind:
        return False, a.item_kind
    return False, None


def concat(a: MValue, b: MValue) -> MValue:
    if isinstance(a, V.Null) or isinstance(b, V.Null):
        return _null_operand("&", a, b, _NULL_ARITHMETIC["&"])
    if isinstance(a, V.Text) and (isinstance(b, V.Text) or isinstance(b, V.Null)):
        if isinstance(b, V.Null):
            return V.Null()
        B.will_chars(len(a.value) + len(b.value))
        return V.Text(a.value + b.value)
    if isinstance(a, V.Null) and isinstance(b, V.Text):
        return V.Null()
    if isinstance(a, V.List) and isinstance(b, V.List):
        B.will_items(len(a.items) + len(b.items))
        from .list_fns import joined_items  # local import: list_fns imports the evaluator
        return V.List(joined_items(a.items, b.items), None, *_joined_kind(a, b))
    if isinstance(a, V.Table) and isinstance(b, V.Table):
        B.will_items(len(a.rows) + len(b.rows))
        return combine_tables([a, b])
    if isinstance(a, V.Record) and isinstance(b, V.Record):
        merged = list(a.fields)
        for name, item in b.fields:
            for k, (existing, _) in enumerate(merged):
                if existing == name:
                    merged[k] = (name, item)
                    break
            else:
                merged.append((name, item))
        return V.Record(tuple(merged))
    if isinstance(a, V.Date) and isinstance(b, V.Time):
        return V.DateTime(V.date_ticks(a.value) + b.ticks)
    if isinstance(a, V.Time) and isinstance(b, V.Date):
        return V.DateTime(V.date_ticks(b.value) + a.ticks)
    raise V.operator_error("&", a, b)


def _unary(op: str, value: MValue) -> MValue:
    if isinstance(value, V.Null):
        return V.Null()
    if op == "not":
        if isinstance(value, V.Logical):
            return V.Logical(not value.value)
        raise V.unary_error("not", value)
    kind = V.kind_of(value)
    if op == "+" and kind in ("number", "duration"):
        return value
    if op == "-" and kind == "number":
        if value.exact is not None:
            return V.Number(-value.value, exact=value.exact[1:] if value.exact[0] == "-" else "-" + value.exact)
        return V.Number(-value.value)
    if op == "-" and kind == "duration":
        return V.make_duration(-value.ticks)
    raise V.unary_error(op, value)


# ---- index, field and projection ------------------------------------------

def _as_number(value: MValue) -> float:
    if isinstance(value, V.Number):
        return value.value
    raise V.convert_error(value, V.TypeValue("number"))


def _field_access(target: MValue, name: str, optional: bool) -> MValue:
    if isinstance(target, V.Table):
        return table_field(target, name, optional)
    if isinstance(target, V.Null):
        if optional:
            return V.Null()
        raise V.field_access_error(target, name)
    if not isinstance(target, V.Record):
        if optional:  # measured: Power BI reports a list conversion for ``5[a]?``
            raise V.convert_error(target, V.TypeValue("list"))
        raise V.field_access_error(target, name)
    if target.has(name):
        return target.get(name)
    if optional:
        return V.Null()
    raise _not_found_field(name, target)


def _item_access(node: A.ItemAccess, env: Env) -> MValue:
    target = evaluate(node.target, env)
    index = evaluate(node.index, env)
    if not isinstance(target, (V.Table, V.List)) and not isinstance(index, (V.Record, V.Number)):
        # the index type is checked before the receiver conversion (measured: null{true} is an index error)
        shown = V.type_display(index)
        raise MError("Expression.Error", f"We cannot apply an index of type {shown}.",
                     detail=V.Record((("Value", target), ("Index", index))),
                     fmt="We cannot apply an index of type #{0}.", params=(V.Text(shown),), code="10058")
    if isinstance(target, V.Null):
        if node.optional:
            return V.Null()
        raise V.convert_error(target, V.TypeValue("list"))
    if isinstance(target, V.Table):
        return table_item(target, index, node.optional)
    if not isinstance(target, V.List):
        raise V.convert_error(target, V.TypeValue("list"))
    if isinstance(index, V.Record):
        raise V.convert_error(index, V.TypeValue("number"))
    if not isinstance(index, V.Number):
        shown = V.type_display(index)
        raise MError("Expression.Error", f"We cannot apply an index of type {shown}.",
                     detail=V.Record((("Value", target), ("Index", index))),
                     fmt="We cannot apply an index of type #{0}.", params=(V.Text(shown),), code="10058")
    k = V.to_int32(index)
    if k < 0:
        raise MError("Expression.Error", "The index cannot be negative.",
                     detail=V.Record((("Value", target), ("Index", index))),
                     fmt="The index cannot be negative.", code="10038")
    if k >= len(target.items):
        failed = getattr(target.items, "err", None)  # FIX37b-2: a deferred list reads past its prefix into its error
        if failed is not None:
            raise failed
        if node.optional:
            return V.Null()
        raise MError("Expression.Error",
                     "There weren't enough elements in the enumeration to complete the operation.",
                     detail=target, fmt="There weren't enough elements in the enumeration to complete the operation.",
                     code="10063")
    return force(target.items[k])


def _projection(node: A.Projection, env: Env) -> MValue:
    target = evaluate(node.target, env)
    if isinstance(target, V.Null) and node.optional:
        return V.Null()
    if isinstance(target, V.Table):
        return project_table(target, node.names)  # Power BI answer check 2026-11-17, items 16-17
    if not isinstance(target, V.Record):
        raise V.convert_error(target, V.TypeValue("record"))
    fields = []
    for name in node.names:
        if not target.has(name):
            if node.optional:
                fields.append((name, V.Null()))
                continue
            raise _not_found_field(name, target)
        fields.append((name, target.get(name)))
    return V.Record(tuple(fields))


def _raise(err: MError) -> MValue:
    raise err


# ---- ranges ---------------------------------------------------------------

_MAX_RANGE_ITEMS = 2_000_000  # this engine builds lists eagerly; refuse absurd ranges instead of exhausting memory


def _single_unit(text: str) -> int:
    """The UTF-16 code unit of a one-character text (the ends of a text range)."""
    if len(text) != 1 or ord(text) > 0xFFFF:
        raise MError("Expression.Error", "The value isn't a single-character string.")
    return ord(text)


def _range_items(start: MValue, end: MValue) -> list:
    if isinstance(start, V.Number) and isinstance(end, V.Number):
        low, high = V.to_int32(start), V.to_int32(end)
        make = lambda k: V.Number(float(k))
    elif isinstance(start, V.Text) and isinstance(end, V.Text):
        low, high = _single_unit(start.value), _single_unit(end.value)
        make = lambda k: V.Text(chr(k))
    else:
        raise V.operator_error("..", start, end)
    if high - low >= _MAX_RANGE_ITEMS:
        message = "The list range is too large for this engine."
        note_engine_gap(message)  # FIX12: an engine limit, not a Power BI error
        raise MError("Expression.Error", message)
    B.will_items(max(0, high - low + 1))
    return [make(k) for k in range(low, high + 1)]


# ---- the evaluator ----------------------------------------------------------

# #shared may be used without an engine gap only as the first argument of these library functions and as the
# target of field access; every other use of the whole record notes a gap (see _SharedRecord.escape)
_SHARED_ALLOWED_FIRST = frozenset({"Record.HasFields", "Record.Field", "Record.FieldOrDefault", "Record.SelectFields"})


def _is_shared_name(node: A.Node) -> bool:
    return isinstance(node, A.Identifier) and node.name == "#shared" and not node.inclusive and not node.quoted


# MA7d: #"#shared" (quoted) and a let or parameter binding named #shared are not measured in Power BI; refuse them.
_SHARED_QUOTED_GAP = 'The name #"#shared" is not supported by this engine yet (its meaning in Power BI is not measured).'
_SHARED_BINDING_GAP = "The name #shared as a let or parameter binding is not supported by this engine yet " \
                      "(its meaning in Power BI is not measured)."


def _shared_or_value(node: A.Node, env: Env) -> MValue:
    """Evaluate ``node`` in an allowed position: a bare #shared is read without the whole-value gap."""
    if _is_shared_name(node):
        return env.lookup(node.name)
    return evaluate(node, env)


def evaluate(node: A.Node, env: Env) -> MValue:
    if _budget_engaged[0]:  # LIM1: one step per evaluation; the checks inline keep the hot path cheap
        budget = _budget_local.budget
        if budget is not None:
            budget.steps += 1
            if budget.steps >= budget.trip:
                budget.trip_hit(budget.steps)
    if isinstance(node, A.NumberLiteral):
        return V.number_from_literal(node.text)
    if isinstance(node, A.TextLiteral):
        return V.Text(node.value)
    if isinstance(node, A.LogicalLiteral):
        return V.Logical(node.value)
    if isinstance(node, A.NullLiteral):
        return V.Null()
    if isinstance(node, A.SpecialLiteral):
        return V.Number(math.inf if node.name == "infinity" else math.nan)
    if isinstance(node, A.Identifier):
        if node.quoted and node.name == "#shared":
            note_engine_gap(_SHARED_QUOTED_GAP)
            raise MError("Expression.Error", _SHARED_QUOTED_GAP)
        value = env.lookup(node.name, node.inclusive)
        if _budget_engaged[0] and _budget_local.budget is not None and isinstance(value, (V.List, V.Table)):
            # a read of a big list or table checks the clock (a loop that only re-reads one big list is stopped)
            B.read(len(value.items) if isinstance(value, V.List) else len(value.rows))
        if isinstance(value, V.Record):
            value.escape("A whole-value use")  # #shared as a whole value: a gap unless the caller allows it
        return value
    if isinstance(node, A.FieldSelector):
        return _field_access(env.lookup("_"), node.name, node.optional)
    if isinstance(node, A.RecordExpr):
        scope = Env({}, env)
        for field in node.fields:
            if field.name in scope.vars:
                raise MError("Expression.Error", f"Duplicate field named '{field.name}'.")
            scope.vars[field.name] = Thunk(
                lambda field=field: evaluate(field.value, Env({}, scope, field.name)))
        return V.Record(tuple((field.name, scope.vars[field.name]) for field in node.fields))
    if isinstance(node, A.ListExpr):
        items: list = []
        gaps_before = engine_gap_count()
        for item in node.items:
            if isinstance(item, A.ListRange):
                items += _range_items(evaluate(item.start, env), evaluate(item.end, env))
            elif isinstance(item, _CONSTANT_NODES):
                items.append(evaluate(item, env))
            else:
                # FIX37 (measured): Power BI builds list literals lazily; an item is raised only when it is read.
                items.append(Thunk(lambda item=item: evaluate(item, env)))
        return V.List(tuple(items), None, True)
    if isinstance(node, A.UnaryOp):
        return _unary(node.op, evaluate(node.operand, env))
    if isinstance(node, A.BinaryOp):
        return _binary(node, env)
    if isinstance(node, A.TypeOp):
        value = evaluate(node.operand, env)
        t = type_of_node(node.type_, env)
        if node.op == "is":
            return V.Logical(V.is_type(value, t))
        return V.check_type(value, t)
    if isinstance(node, A.TypeLiteral):
        return type_of_node(node.type_, env)
    if isinstance(node, A.FieldAccess):
        return _field_access(_shared_or_value(node.target, env), node.name, node.optional)
    if isinstance(node, A.ItemAccess):
        return _item_access(node, env)
    if isinstance(node, A.Projection):
        return _projection(node, env)
    if isinstance(node, A.Invocation):
        fn = evaluate(node.target, env)
        quiet_first = (bool(node.args) and _is_shared_name(node.args[0]) and isinstance(node.target, A.Identifier)
                       and node.target.name in _SHARED_ALLOWED_FIRST and fn is GLOBALS.get(node.target.name))
        # Table.FromColumns: the lists written as its first argument keep their items lazy (measured: an error item
        # is raised only when that cell is read), so the table function can see the count before any cell is read.
        lazy_lists = (bool(node.args) and isinstance(node.args[0], A.ListExpr)
                      and isinstance(node.target, A.Identifier) and node.target.name == "Table.FromColumns"
                      and fn is GLOBALS.get("Table.FromColumns"))
        # FIX30: Record.FromList's values: only the top-level items are lazy (an error item is raised when read);
        # a nested list literal is built as on main (eagerly).
        # FIX31: Text.Format's values list is lazy at the top level too (only the referenced items are evaluated).
        lazy_index = (1 if isinstance(node.target, A.Identifier) and node.target.name == "Text.Format"
                      and fn is GLOBALS.get("Text.Format") else
                      0 if isinstance(node.target, A.Identifier) and node.target.name == "Record.FromList"
                      and fn is GLOBALS.get("Record.FromList") else None)
        lazy_values = lazy_index is not None and len(node.args) > lazy_index \
            and isinstance(node.args[lazy_index], A.ListExpr)
        items = [Thunk(lambda arg=arg, i=i: (_shared_or_value(arg, env) if quiet_first and i == 0
                                             else _lazy_list(arg, env) if lazy_lists and i == 0
                                             else _lazy_top_items(arg, env) if lazy_values and i == lazy_index
                                             else evaluate(arg, env)))
                 for i, arg in enumerate(node.args)]
        return apply_function(fn, items)
    if isinstance(node, A.EachExpr):
        origin = ("identity" if isinstance(node.body, A.Identifier) and node.body.name == "_"
                  and not node.body.inclusive else "closure")
        return V.Function((V.ParamSpec("_"),), lambda bound: evaluate(node.body, Env({"_": bound[0]}, env)),
                          None, None, origin, False, node.body)
    if isinstance(node, A.FunctionLiteral):
        if any(param.name == "#shared" for param in node.params):
            note_engine_gap(_SHARED_BINDING_GAP)
            raise MError("Expression.Error", _SHARED_BINDING_GAP)
        return _closure(node.params, type_of_node(node.return_type, env) if node.return_type else None,
                        node.body, env)
    if isinstance(node, A.LetExpr):
        if any(binding.name == "#shared" for binding in node.bindings):
            note_engine_gap(_SHARED_BINDING_GAP)
            raise MError("Expression.Error", _SHARED_BINDING_GAP)
        scope = Env({}, env)
        for binding in node.bindings:
            if binding.name in scope.vars:
                scope.vars[binding.name] = Thunk(lambda binding=binding: _raise(MError(
                    "Expression.Error", f"Duplicate initializer named '{binding.name}'.")))
                continue
            scope.vars[binding.name] = Thunk(
                lambda binding=binding: evaluate(binding.value, Env({}, scope, binding.name)))
        return evaluate(node.body, scope)
    if isinstance(node, A.IfExpr):
        condition = evaluate(node.condition, env)
        if not isinstance(condition, V.Logical):
            raise V.convert_error(condition, V.TypeValue("logical"))
        return evaluate(node.then_branch if condition.value else node.else_branch, env)
    if isinstance(node, A.ErrorExpr):
        raise error_from_value(evaluate(node.operand, env))
    if isinstance(node, A.TryExpr):
        return _try(node, env)
    message = "unsupported expression: this form cannot be evaluated by this engine"
    note_engine_gap(message)  # FIX12: an engine refusal, so try and the other catch sites cannot hide it
    raise MError("Expression.Error", message)


def _binary(node: A.BinaryOp, env: Env) -> MValue:
    op = node.op
    if op == "or":
        return _or_value(evaluate(node.left, env), node.right, env)
    if op == "and":
        return _and_value(evaluate(node.left, env), node.right, env)
    if op == "??":
        # right side is evaluated only when the left side is null; an error on the left is raised
        first = evaluate(node.left, env)
        return evaluate(node.right, env) if isinstance(first, V.Null) else first
    left = evaluate(node.left, env)
    right = evaluate(node.right, env)
    if op == "meta":
        base = left.meta if left.meta is not None else V.Record(())
        if not isinstance(right, V.Record):
            raise V.operator_error("&", base, right)
        return V.with_meta(left, concat(base, right))
    if op in ("=", "<>"):
        same = equals(left, right)
        return V.Logical(same if op == "=" else not same)
    if op in ("<", "<=", ">", ">="):
        return relational(op, left, right)
    if op == "&":
        return concat(left, right)
    return arithmetic(op, left, right)


def _unforced_select(node, env: Env, lets: Optional[dict] = None, depth: int = 0) -> bool:
    """True when the value of a try body is itself a Table.SelectRows table that Power BI would not force: the call,
    a let whose body returns it, Value.Is's first argument, or a call of a function written in M whose body does so.
    Power BI's SelectRows is lazy, so a failing predicate there does not fail the try (c7_121, c7_174)."""
    if depth > 30:
        return False
    if isinstance(node, A.LetExpr):
        scope = dict(lets or {})
        scope.update({b.name: b.value for b in node.bindings})
        return _unforced_select(node.body, env, scope, depth + 1)
    if isinstance(node, A.Identifier) and lets and node.name in lets:
        return _unforced_select(lets[node.name], env, lets, depth + 1)
    if not isinstance(node, A.Invocation) or not isinstance(node.target, A.Identifier):
        return False
    name = node.target.name
    if name == "Table.SelectRows":
        return True
    if name == "Value.Is":
        return bool(node.args) and _unforced_select(node.args[0], env, lets, depth + 1)
    try:
        fn = force(env.lookup(name))
    except MError:
        return False
    return isinstance(fn, V.Function) and isinstance(fn.ast, A.Node) and _unforced_select(fn.ast, env, None, depth + 1)


def _try(node: A.TryExpr, env: Env) -> MValue:
    gaps_before = engine_gap_count()
    try:
        value = evaluate(node.operand, env)
    except MError as err:
        if is_gap_message(err.message):  # FIX8: an engine refusal is never a Power BI error; try cannot hide it
            raise
        if getattr(err, "unforced_select", False) and _unforced_select(node.operand, env):
            # a predicate error that Power BI keeps as an error cell of a lazy table: refuse, never a fallback value
            raise V.generic_error("The Table.SelectRows predicate error (Power BI evaluates it lazily and keeps "
                                  "error cells) is not supported by this engine yet.")
        gap_text = last_engine_gap_message()
        if engine_gap_count() != gaps_before and gap_text:  # FIX8b: a refusal noted in the body was hidden: refuse
            raise same_gap_refusal(gap_text)  # the refusal was counted once already; it is not counted again
        if node.otherwise is not None:
            return evaluate(node.otherwise, env)
        if node.catch is not None:
            return apply_function(evaluate(node.catch, env), [error_record(err)])
        return V.Record((("HasError", V.Logical(True)), ("Error", error_record(err))))
    if node.otherwise is not None or node.catch is not None:
        return value
    return V.Record((("HasError", V.Logical(False)), ("Value", value)))


# ---- the entry point used by callers ---------------------------------------

def root_env() -> Env:
    return Env(dict(GLOBALS))


def evaluate_to_text(source: str) -> str:
    """Power BI's answer text for an M expression: V:<canonical>, ERR:<Reason>: <Message>, or ERR:SYNTAX.

    No Python exception escapes: an M error becomes ``ERR:<Reason>: <Message>``; runaway recursion becomes
    ``ERR:Expression.Error: Evaluation stack overflow.`` and any other unexpected exception (an engine bug)
    becomes ``ERR:Expression.Error: Internal evaluation error (<ExceptionType>).``
    """
    previous_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(previous_limit, _RECURSION_LIMIT))
    try:
        with C.begin_evaluation():  # CLK1: one clock sample for the whole evaluation
            return _evaluate_to_text(source)
    finally:
        sys.setrecursionlimit(previous_limit)


_RECURSION_LIMIT = 30000  # about 3000 nested M calls (FIX28e-5: a lazy List.Transform chain takes about 8 frames a level,
# and the eager base passed 2000 levels); deeper recursion is reported as a stack overflow


def _evaluate_to_text(source: str) -> str:
    try:
        node = parse(source)
    except MSyntaxError as err:
        return f"ERR:SYNTAX: {err.message}"
    except RecursionError:
        return "ERR:SYNTAX: The expression is nested too deeply."
    try:
        try:
            value = evaluate(node, root_env())
        except MError as err:
            return f"ERR:{err.reason}: {err.message or ''}"
        try:
            return "V:" + to_canonical(value)
        except MError as err:  # FIX28d: a refusal read while printing is still a refusal (not a Power BI answer)
            if is_gap_message(err.message):
                return f"ERR:{err.reason}: {err.message or ''}"
            return "UNREPRESENTABLE"
    except RecursionError:
        return "ERR:Expression.Error: Evaluation stack overflow."
    except Exception as err:  # noqa: BLE001 - the contract is that nothing escapes; the type is reported
        return f"ERR:Expression.Error: Internal evaluation error ({type(err).__name__})."
