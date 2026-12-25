"""Validated user-defined scalar functions for the bounded local M subset."""

from __future__ import annotations

from analytics_studio.power_query_values import is_nonfinite_cell

from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from typing import Any


MAX_QUERY_FUNCTIONS = 128
MAX_FUNCTION_EXPRESSION_LENGTH = 2_000
MAX_FUNCTION_PARAMETERS = 5
QUERY_FUNCTION_TYPES = (
    "text", "whole_number", "decimal_number", "boolean", "date", "datetime",
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,119}\Z")
_RESERVED_NAMES = {
    "source", "let", "in", "true", "false", "null", "and", "or",
    "not", "if", "then", "else",
}
# M keywords are lowercase only (M lexical structure), so "Type" and "Error" stay valid names.
_M_KEYWORDS = frozenset({
    "and", "as", "each", "else", "error", "false", "if", "in", "is", "let",
    "meta", "not", "null", "or", "otherwise", "section", "shared", "then",
    "true", "try", "type",
})
_M_NAMESPACE_ROOTS = {
    "binary", "combiner", "comparer", "date", "datetime", "datetimezone",
    "diagnostics", "duration", "error", "function", "guid", "hash", "list",
    "logical", "number", "record", "replacer", "splitter", "table", "text", "time",
    "type", "uri",
}
_INT64_MIN = -(1 << 63)
_INT64_MAX = (1 << 63) - 1


class QueryFunctionError(ValueError):
    """A Power Query scalar function definition or invocation is invalid."""


class QueryEvaluationContext(dict):
    """Parameter values plus the project functions used by formula evaluation."""

    def __init__(self, values: dict[str, Any], functions: Any = None) -> None:
        super().__init__(values)
        self.query_functions = validate_query_functions(functions or [])


def function_parameters(function: dict[str, Any]) -> list[tuple[str, str]]:
    """The (name, type) pairs of a function, in order.

    A one-parameter function keeps the two keys ``parameter`` / ``parameter_type`` it was always saved with;
    two or more parameters are stored as ``parameters``: ``[{"name": ..., "type": ...}, ...]``."""
    if "parameters" in function:
        return [(item["name"], item["type"]) for item in function["parameters"]]
    return [(function["parameter"], function["parameter_type"])]


def function_signature_error(function: dict[str, Any], given: int) -> str:
    """The words for a call with the wrong number of arguments ('' when the number is right)."""
    parameters = function_parameters(function)
    wanted = len(parameters)
    if given == wanted:
        return ""
    names = ", ".join(name for name, _type in parameters)
    return (
        f"The function {function['name']} takes {wanted} argument{'' if wanted == 1 else 's'} ({names}), "
        f"but {given} {'was' if given == 1 else 'were'} given."
    )


def _sample_value(type_name: str) -> Any:
    return {
        "text": "Sample",
        "whole_number": Decimal(7),
        "decimal_number": Decimal("7.5"),
        "boolean": True,
        "date": date(2026, 1, 15),
        "datetime": datetime(2026, 1, 15, 12, 30),
    }[type_name]


def normalize_query_function(value: Any) -> dict[str, Any]:
    common = {"name", "return_type", "expression"}
    optional = {"description"}
    shape = {"parameters"} if isinstance(value, dict) and "parameters" in value else {"parameter", "parameter_type"}
    required = common | shape
    if (
        not isinstance(value, dict)
        or set(value) - required - optional
        or not required.issubset(value)
    ):
        raise QueryFunctionError(
            "A function needs a name, its parameters, input and result types, and an expression."
        )
    name = value["name"]
    if "parameters" in value:
        items = value["parameters"]
        if (
            not isinstance(items, list)
            or not 1 <= len(items) <= MAX_FUNCTION_PARAMETERS
            or not all(isinstance(item, dict) and set(item) == {"name", "type"} for item in items)
        ):
            raise QueryFunctionError(
                f"A function takes 1 to {MAX_FUNCTION_PARAMETERS} parameters, each with a name and a type."
            )
        parameters = [(item["name"], item["type"]) for item in items]
    else:
        parameters = [(value["parameter"], value["parameter_type"])]
    return_type = value["return_type"]
    expression = value["expression"]
    description = value.get("description", "")
    identifiers = [("function", name), *(("parameter", parameter) for parameter, _type in parameters)]
    for role, identifier in identifiers:
        if (
            not isinstance(identifier, str)
            or not _NAME.fullmatch(identifier)
            or identifier.casefold() in _RESERVED_NAMES
            or identifier in _M_KEYWORDS
        ):
            raise QueryFunctionError(
                f"The {role} name must be a valid non-reserved M identifier."
            )
        if identifier.casefold() in _M_NAMESPACE_ROOTS:
            raise QueryFunctionError(
                f"The {role} name cannot shadow an M library namespace."
            )
    seen: set[str] = set()
    for parameter, _type in parameters:
        if parameter.casefold() == name.casefold():
            raise QueryFunctionError("The function and its parameter must have different names.")
        if parameter.casefold() in seen:
            raise QueryFunctionError(f"Two parameters are named {parameter}. Give each parameter its own name.")
        seen.add(parameter.casefold())
    type_roles = [*(("input", type_name) for _name, type_name in parameters), ("result", return_type)]
    for role, type_name in type_roles:
        if not isinstance(type_name, str) or type_name not in QUERY_FUNCTION_TYPES:
            raise QueryFunctionError(
                f"The function {role} type must be Text, Whole number, Decimal number, "
                "True/False, Date, or DateTime."
            )
    if (
        not isinstance(expression, str)
        or not expression.strip()
        or len(expression) > MAX_FUNCTION_EXPRESSION_LENGTH
        or "\x00" in expression
    ):
        raise QueryFunctionError(
            f"A function expression must contain 1–{MAX_FUNCTION_EXPRESSION_LENGTH:,} characters."
        )
    if not isinstance(description, str) or len(description) > 1000 or "\x00" in description:
        raise QueryFunctionError("A function description must be at most 1,000 characters.")

    from analytics_studio.power_query_expression import (
        ExpressionError,
        compile_expression,
        referenced_columns,
    )

    try:
        body = compile_expression(expression, allowed_symbols={parameter for parameter, _type in parameters})
    except ExpressionError as exc:
        raise QueryFunctionError(f"Function expression: {exc}") from exc
    if referenced_columns(body):
        raise QueryFunctionError(
            "A reusable scalar function body can reference its parameter, not table columns."
        )
    try:
        from analytics_studio.power_query_expression import evaluate_expression

        sample_result = evaluate_expression(
            body, {}, {parameter: _sample_value(type_name) for parameter, type_name in parameters}
        )
        validate_function_result(return_type, sample_result)
    except (ExpressionError, QueryFunctionError) as exc:
        raise QueryFunctionError(
            f"The function expression does not produce its declared {return_type.replace('_', ' ')} result: {exc}"
        ) from exc
    result: dict[str, Any] = {"name": name}
    if len(parameters) == 1:
        result["parameter"], result["parameter_type"] = parameters[0]
    else:
        result["parameters"] = [{"name": parameter, "type": type_name} for parameter, type_name in parameters]
    result["return_type"] = return_type
    result["expression"] = expression.strip()
    if description.strip():
        result["description"] = description.strip()
    return result


def validate_query_functions(values: Any) -> list[dict[str, str]]:
    if not isinstance(values, list) or len(values) > MAX_QUERY_FUNCTIONS:
        raise QueryFunctionError(
            f"A project may contain at most {MAX_QUERY_FUNCTIONS} Power Query functions."
        )
    result: list[dict[str, str]] = []
    names: set[str] = set()
    for value in values:
        function = normalize_query_function(value)
        key = function["name"].casefold()
        if key in names:
            raise QueryFunctionError(
                f"A Power Query function named {function['name']!r} already exists."
            )
        names.add(key)
        result.append(function)
    return result


def function_references(steps: Any, functions: Any = None) -> set[str]:
    """Return names of registered functions called by custom-column formulas."""
    from analytics_studio.power_query_expression import (
        ExpressionError,
        compile_expression,
        referenced_functions,
    )

    references: set[str] = set()
    known_names = {
        item["name"] for item in validate_query_functions(functions or [])
    }
    if not isinstance(steps, list):
        return references
    for step in steps:
        if not isinstance(step, dict) or step.get("op") != "add_custom_column":
            continue
        expression = step.get("expression")
        if not isinstance(expression, str) or not expression.strip():
            continue
        try:
            tree = compile_expression(
                expression,
                allow_unknown_symbols=True,
                function_names=known_names,
            )
        except ExpressionError:
            continue
        references.update(referenced_functions(tree))
    return references


def wrong_argument_count(tree: tuple[Any, ...], functions: dict[str, dict[str, Any]]) -> str:
    """The words for the first project-function call in a parsed formula with the wrong number of arguments."""
    if not isinstance(tree, (tuple, list)):
        return ""
    if len(tree) == 3 and tree[0] == "user_call" and tree[1] in functions:
        mismatch = function_signature_error(functions[tree[1]], len(tree[2]))
        if mismatch:
            return mismatch
    for child in tree:
        if isinstance(child, (tuple, list)):
            mismatch = wrong_argument_count(child, functions)
            if mismatch:
                return mismatch
    return ""


def compile_query_functions(values: Any) -> dict[str, tuple[dict[str, str], tuple[Any, ...]]]:
    """Validate and compile every function body once for a transformation replay."""
    from analytics_studio.power_query_expression import compile_expression

    compiled: dict[str, tuple[dict[str, str], tuple[Any, ...]]] = {}
    for function in validate_query_functions(values):
        body = compile_expression(
            function["expression"], allowed_symbols={name for name, _type in function_parameters(function)}
        )
        compiled[function["name"]] = (function, body)
    return compiled


def coerce_function_argument(type_name: str, value: Any) -> Any:
    if value is None:
        return None
    if type_name == "text":
        if isinstance(value, str):
            return value
    elif type_name in {"whole_number", "decimal_number"}:
        try:
            number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        except Exception:
            number = None
        if isinstance(number, Decimal) and number.is_finite():
            if type_name != "whole_number" or (
                number == number.to_integral_value()
                and _INT64_MIN <= number <= _INT64_MAX
            ):
                return number
    elif type_name == "boolean" and isinstance(value, bool):
        return value
    elif type_name == "boolean" and isinstance(value, str):
        if value.casefold() in {"true", "false"}:
            return value.casefold() == "true"
    elif type_name == "date":
        if type(value) is date:
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip())
            except ValueError:
                pass
    elif type_name == "datetime":
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError:
                pass
    raise QueryFunctionError(
        f"The function expects a {type_name.replace('_', ' ')} argument; "
        f"the expression returned {type(value).__name__}."
    )


def validate_function_result(type_name: str, value: Any) -> Any:
    if value is None:
        return None
    valid = False
    if type_name == "decimal_number" and is_nonfinite_cell(value):
        return value  # UX18.2 OI-333: only the M result of a Scientific command can be one of these cells
    if type_name == "text":
        valid = isinstance(value, str)
    elif type_name in {"whole_number", "decimal_number"}:
        valid = isinstance(value, (Decimal, int)) and not isinstance(value, bool)
        if valid:
            number = value if isinstance(value, Decimal) else Decimal(value)
            valid = number.is_finite()
            if type_name == "whole_number":
                valid = (
                    valid
                    and number == number.to_integral_value()
                    and _INT64_MIN <= number <= _INT64_MAX
                )
            if valid:
                return number
    elif type_name == "boolean":
        valid = isinstance(value, bool)
    elif type_name == "date":
        valid = type(value) is date
    elif type_name == "datetime":
        valid = isinstance(value, datetime)
    elif type_name == "duration":  # UX8.3 B
        valid = isinstance(value, timedelta)
    if valid:
        return value
    raise QueryFunctionError(
        f"The function result must be {type_name.replace('_', ' ')}; "
        f"the expression returned {type(value).__name__}."
    )


def validate_typed_scalar(type_name: str, value: Any) -> Any:
    """Check that a formula result matches an output column's declared type."""
    if value is None:
        return None
    if type_name == "whole_number":
        try:
            number = value if isinstance(value, Decimal) else Decimal(str(value))
        except Exception as exc:
            raise QueryFunctionError("The result is not a whole number.") from exc
        if (
            not number.is_finite()
            or number != number.to_integral_value()
            or not _INT64_MIN <= number <= _INT64_MAX
        ):
            raise QueryFunctionError("The result is not a whole number.")
        return number
    return validate_function_result(type_name, value)


def query_function_to_m(function: dict[str, Any]) -> str:
    """Render one validated scalar function definition as a typed M binding."""
    item = normalize_query_function(function)
    m_types = {
        "text": "text",
        "whole_number": "Int64.Type",
        "decimal_number": "number",
        "boolean": "logical",
        "date": "date",
        "datetime": "datetime",
    }
    signature = ", ".join(
        f"{name} as nullable {m_types[type_name]}" for name, type_name in function_parameters(item)
    )
    return (
        f"{item['name']} = ({signature}) "
        f"as nullable {m_types[item['return_type']]} => {item['expression']}"
    )


__all__ = [
    "MAX_FUNCTION_PARAMETERS",
    "MAX_QUERY_FUNCTIONS",
    "QUERY_FUNCTION_TYPES",
    "QueryEvaluationContext",
    "QueryFunctionError",
    "compile_query_functions",
    "function_parameters",
    "function_signature_error",
    "function_references",
    "normalize_query_function",
    "query_function_to_m",
    "validate_function_result",
    "validate_typed_scalar",
    "validate_query_functions",
]
