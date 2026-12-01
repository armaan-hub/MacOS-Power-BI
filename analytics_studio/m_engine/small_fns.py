"""Small Power Query library functions (brief SF1): Diagnostics.Trace and the TraceLevel constants,
Function.InvokeWithErrorContext, Table.WithErrorContext, Variable.Value, Variable.ValueOrDefault and
Table.FilterWithDataTable.

The rules come from Power BI's saved answers (batches g1, g2 and g3 of the Team-Thinker TASK 100 set; the rows are in
tests/pq_small_fns_answers.json). Model notes:
- Diagnostics.Trace is a pass-through. The value is forced only when the result is used, so an unused value error
  never shows. A trace message is checked (text, or a record with a Data field), but nothing is logged.
- Variable.Value and Table.FilterWithDataTable always raise "The variable 'X' could not be found." for a text
  identifier. Variable.ValueOrDefault always returns its default.
"""

from __future__ import annotations

from . import values as V
from .values import MError, Text, TypeValue

TRACE_LEVEL_MAX = 31

# The error text of a variable that cannot be found (Expression.Error, code 10418, Detail null: measured).
_NOT_FOUND_FORMAT = "The variable '#{0}' could not be found."


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)
    return V.Function(specs, fn)


def _identifier(item) -> str:
    """A text argument (Variable.* and Table.FilterWithDataTable identifiers); other kinds are conversion errors."""
    value = V.force(item)
    if not isinstance(value, Text):
        raise V.convert_error(value, TypeValue("text"))
    return value.value


def _context(item) -> None:
    """The error context text of Function.InvokeWithErrorContext and Table.WithErrorContext."""
    _identifier(item)


def _variable_not_found(name: str) -> MError:
    return MError("Expression.Error", f"The variable '{name}' could not be found.", None,
                  fmt=_NOT_FOUND_FORMAT, params=(Text(name),), code="10418")


# ---- Diagnostics.Trace ----------------------------------------------------------------------------------------------

def _trace_level(item) -> None:
    """Trace levels are the integers 0 to 31 (32, 64 and -1 are invalid; 1.5 is out of the 32-bit range)."""
    level = V.to_int32(V.force(item))
    if not 0 <= level <= TRACE_LEVEL_MAX:
        raise V.generic_error(f"Invalid trace level {level}.")


def _trace_message(item) -> None:
    message = V.force(item)
    if isinstance(message, V.Record):
        if not message.has("Data"):
            # Measured: the Detail of this error is the message record itself.
            raise MError("Expression.Error", "The field 'Data' of the record wasn't found.", detail=message,
                         fmt="The field '#{0}' of the record wasn't found.", params=(Text("Data"),), code="10071")
        data = message.get("Data")
        if not isinstance(data, V.Record):
            raise V.convert_error(data, TypeValue("record"))
        # Measured: a record message whose Data is a record fails on its Message field.
        raise V.generic_error("The field 'Message' of the record wasn't expected.")
    if isinstance(message, V.Null):
        raise V.generic_error("We cannot convert the value null to type Any.")
    if not isinstance(message, Text):
        raise V.convert_error(message, TypeValue("text"))


def _trace(bound: list) -> V.MValue:
    from .evaluator import apply_function  # local import: the evaluator imports the stdlib

    level, message, value, delayed = bound
    _trace_level(level)
    _trace_message(message)
    flag = V.force(delayed)
    if isinstance(flag, V.Null) or (isinstance(flag, V.Logical) and not flag.value):
        return V.force(value)  # a function is returned as it is
    if not isinstance(flag, V.Logical):
        raise V.convert_error(flag, TypeValue("logical"))
    return apply_function(V.force(value), [])  # delayed true: the function is called with no arguments


# ---- Function.InvokeWithErrorContext and Table.WithErrorContext -------------------------------------------------------

def _invoke_with_error_context(bound: list) -> V.MValue:
    from .evaluator import apply_function

    function = V.force(bound[0])
    _context(bound[1])
    return apply_function(function, [])


def _table_with_error_context(bound: list) -> V.MValue:
    table = V.force(bound[0])  # no type check on the first argument (measured)
    _context(bound[1])
    return table


# ---- Variable.Value, Variable.ValueOrDefault and Table.FilterWithDataTable -----------------------------------------

def _variable_value(bound: list) -> V.MValue:
    raise _variable_not_found(_identifier(bound[0]))


def _variable_value_or_default(bound: list) -> V.MValue:
    _identifier(bound[0])
    return V.force(bound[1])


def _filter_with_data_table(bound: list) -> V.MValue:
    table = V.force(bound[0])
    if not isinstance(table, V.Table):
        raise V.convert_error(table, TypeValue("table"))
    raise _variable_not_found(_identifier(bound[1]))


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
