"""Small Power Query library functions (brief SF1): Diagnostics.Trace and the TraceLevel constants,
Function.InvokeWithErrorContext, Table.WithErrorContext, Variable.Value, Variable.ValueOrDefault and
Table.FilterWithDataTable.

The rules come from Power BI's saved answers (batches g1, g2 and g3 of the Team-Thinker TASK 100 set, and the
TASK 102 batches t, u, v and w; the rows are in tests/pq_small_fns_answers.json). Model notes:
- Diagnostics.Trace is a pass-through. The value is forced only when the result is used, so an unused value error
  never shows. A trace message is checked (text, or a record with Name and Data fields), but nothing is logged.
- Power BI forces every argument of these functions first, in argument order; then it checks types and values.
- Variable.Value and Table.FilterWithDataTable always raise "The variable 'X' could not be found." for a text
  identifier. Variable.ValueOrDefault always returns its default.
"""

from __future__ import annotations

from . import values as V
from .values import MError, Text, TypeValue

TRACE_LEVEL_MAX = 31

# The error text of a variable that cannot be found (Expression.Error, code 10418, Detail null: measured).
_NOT_FOUND_FORMAT = "The variable '#{0}' could not be found."

# The only fields a trace message record may have (measured).
_TRACE_MESSAGE_FIELDS = ("Name", "Data")


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)
    return V.Function(specs, fn)


def _identifier(item) -> str:
    """A text argument (Variable.* and Table.FilterWithDataTable identifiers); other kinds are conversion errors."""
    return _identifier_value(V.force(item))


def _identifier_value(value: V.MValue) -> str:
    if not isinstance(value, Text):
        raise V.convert_error(value, TypeValue("text"))
    return value.value


def _context(item) -> None:
    """The error context text of Function.InvokeWithErrorContext and Table.WithErrorContext."""
    _identifier(item)


def _variable_not_found(name: str) -> MError:
    return MError("Expression.Error", f"The variable '{name}' could not be found.", None,
                  fmt=_NOT_FOUND_FORMAT, params=(Text(name),), code="10418")


def _call_no_args(function: V.MValue) -> V.MValue:
    """Calls a function with no arguments. A function that needs arguments gives the arity error (code 10065)."""
    from .evaluator import apply_function

    if isinstance(function, V.Function) and not function.variadic:
        required = sum(1 for spec in function.params if not spec.optional)
        if required > 0:
            expects = str(len(function.params)) if required == len(function.params) \
                else f"between {required} and {len(function.params)}"
            raise MError("Expression.Error",
                         f"0 arguments were passed to a function which expects {expects}.", code="10065")
    return apply_function(function, [])


# ---- Diagnostics.Trace ----------------------------------------------------------------------------------------------

def _trace_level_range(level: V.Number) -> None:
    """Trace levels are the integers 0 to 31. A non-integer or 32-bit out-of-range level gives the to_int32 text."""
    number = V.to_int32(level)
    if not 0 <= number <= TRACE_LEVEL_MAX:
        raise MError("Expression.Error", f"Invalid trace level {number}.", fmt="Invalid trace level #{0}.",
                     params=(V.Number(float(number)),), code="10524")


def _trace_message_record(message: V.Record) -> None:
    """A record message: only the fields Name (text, optional) and Data (a record, required). Measured checks, in
    this order: Name is text; Data is present; Data is a record; no other field; the field values of Data are forced
    one level (not deeper)."""
    if message.has("Name"):
        name = message.get("Name")  # an error value in Name raises here
        if not isinstance(name, Text):
            raise V.convert_error(name, TypeValue("text"))
    if not message.has("Data"):
        # Measured: the Detail of this error is the message record itself.
        raise MError("Expression.Error", "The field 'Data' of the record wasn't found.", detail=message,
                     fmt="The field '#{0}' of the record wasn't found.", params=(Text("Data"),), code="10071")
    data = message.get("Data")
    if not isinstance(data, V.Record):
        raise V.convert_error(data, TypeValue("record"))
    for field in message.names():
        if field not in _TRACE_MESSAGE_FIELDS:
            raise MError("Expression.Error", f"The field '{field}' of the record wasn't expected.", detail=message,
                         fmt="The field '#{0}' of the record wasn't expected.", params=(Text(field),), code="10072")
    for _, item in data.fields:
        V.force(item)


def _trace(bound: list) -> V.MValue:
    level_item, message_item, value_item, delayed_item = bound
    # Power BI forces all four arguments first, in argument order (an error value in any of them raises first).
    level = V.force(level_item)
    message = V.force(message_item)
    value = V.force(value_item)
    flag = V.force(delayed_item)
    if not isinstance(level, V.Number):
        raise V.convert_error(level, TypeValue("number"))
    # Measured: a null message fails before the delayed type check (saved answers v127, v128, v137).
    if isinstance(message, V.Null):
        raise V.generic_error("We cannot convert the value null to type Any.")
    if not isinstance(flag, (V.Null, V.Logical)):
        raise V.convert_error(flag, TypeValue("logical"))
    if isinstance(message, V.Record):
        _trace_message_record(message)
    elif not isinstance(message, Text):
        raise V.convert_error(message, TypeValue("text"))
    _trace_level_range(level)
    if isinstance(flag, V.Logical) and flag.value:
        return _call_no_args(value)  # delayed true: the value is called; a non-function is a type error
    return value  # delayed false or null: a function is returned as it is


# ---- Function.InvokeWithErrorContext and Table.WithErrorContext -------------------------------------------------------

def _invoke_with_error_context(bound: list) -> V.MValue:
    function = V.force(bound[0])
    context = V.force(bound[1])
    if not isinstance(function, V.Function):
        raise V.convert_error(function, TypeValue("function"))
    _context(context)
    try:
        return _call_no_args(function)
    except MError:
        # The error metadata (Microsoft.Data.Mashup.Error.Context) is not kept by this engine: a caller must not
        # hide that gap with try/otherwise, so the gap is counted before the same error goes on.
        V.note_engine_gap()
        raise


def _table_with_error_context(bound: list) -> V.MValue:
    table = V.force(bound[0])  # no type check on the first argument (measured)
    _context(bound[1])
    return table


# ---- Variable.Value, Variable.ValueOrDefault and Table.FilterWithDataTable -----------------------------------------

def _variable_value(bound: list) -> V.MValue:
    raise _variable_not_found(_identifier(bound[0]))


def _variable_value_or_default(bound: list) -> V.MValue:
    identifier = V.force(bound[0])  # both arguments are forced, in order, before the identifier is checked
    default = V.force(bound[1])
    _identifier_value(identifier)
    return default


def _filter_with_data_table(bound: list) -> V.MValue:
    table = V.force(bound[0])
    identifier = V.force(bound[1])  # both arguments are forced before either type is checked (measured)
    if not isinstance(table, V.Table):
        raise V.convert_error(table, TypeValue("table"))
    raise _variable_not_found(_identifier(identifier))


SMALL_GLOBALS: dict = {
    "TraceLevel.Critical": V.Number(1.0),
    "TraceLevel.Error": V.Number(2.0),
    "TraceLevel.Warning": V.Number(4.0),
    "TraceLevel.Information": V.Number(8.0),
    "TraceLevel.Verbose": V.Number(16.0),
    "Diagnostics.Trace": _native((("traceLevel", False), ("message", False), ("value", False),
                                  ("delayed", True)), _trace),
    "Function.InvokeWithErrorContext": _native((("function", False), ("context", False)),
                                               _invoke_with_error_context),
    "Table.WithErrorContext": _native((("table", False), ("context", False)), _table_with_error_context),
    "Variable.Value": _native((("identifier", False),), _variable_value),
    "Variable.ValueOrDefault": _native((("identifier", False), ("default", True)), _variable_value_or_default),
    "Table.FilterWithDataTable": _native((("table", False), ("identifier", False)), _filter_with_data_table),
}
