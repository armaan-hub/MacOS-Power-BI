"""Power Query library functions this engine refuses on purpose, or leaves out of scope.

Each name gets an explicit ERR that says why (``<Name> (<reason>) is not supported by this engine``), instead of the
"matches no exports" error an unbound name gives. The lists come from the Power BI answer check of 92 core names
(classified as REFUSE or OUT OF SCOPE); names still to be implemented are NOT in this module and stay unbound.

The clock-dependent names are not here: they are refused in ``date_fns`` (``_CLOCK_NAMES``).
"""

from __future__ import annotations

from . import values as V
from .date_fns import _CLOCK_NAMES

REFUSAL_REASONS: dict[str, str] = {
    "identity": "identity expressions are not supported at runtime",
    "internals": "it reads engine internals and its answer is not repeatable",
    "connection": "it needs a live data source connection",
    "metric": "Power BI's similarity score is not a published formula",
    "cube": "it needs an Analysis Services cube source",
    "plumbing": "it is a hook for connector authors, not for report queries",
}

_IDENTITY = (
    "AccessControlEntry.ConditionToIdentities",
    "Identity.From",
    "Identity.IsMemberOf",
    "IdentityProvider.Default",
)
_INTERNALS = (
    "Diagnostics.ActivityId",
    "Diagnostics.CorrelationId",
    "Embedded.Value",
    "Module.Versions",
    "Value.Expression",
    "Value.Firewall",
    "Value.Lineage",
    "Value.Optimize",
    "Value.ResourceExpression",
    "Value.Traits",
    "Value.VersionIdentity",
    "Value.Versions",
)
_CONNECTION = (
    "Resource.Access",
    "Value.NativeQuery",
)
_METRIC = (
    "Table.AddFuzzyClusterColumn",
    "Table.FuzzyGroup",
    "Table.FuzzyJoin",
    "Table.FuzzyNestedJoin",
)
_CUBE = (
    "Cube.AddAndExpandDimensionColumn",
    "Cube.AddMeasureColumn",
    "Cube.ApplyParameter",
    "Cube.AttributeMemberId",
    "Cube.AttributeMemberProperty",
    "Cube.CollapseAndRemoveColumns",
    "Cube.Dimensions",
    "Cube.DisplayFolders",
    "Cube.MeasureProperties",
    "Cube.MeasureProperty",
    "Cube.Measures",
    "Cube.Parameters",
    "Cube.Properties",
    "Cube.PropertyKey",
    "Cube.ReplaceDimensions",
    "Cube.Transform",
)
_PLUMBING = (
    "Action.WithErrorContext",
    "Binary.View",
    "Binary.ViewError",
    "Binary.ViewFunction",
    "DirectQueryCapabilities.From",
    "Function.ScalarVector",
    "ItemExpression.From",
    "List.ConformToPageReader",
    "RowExpression.Column",
    "RowExpression.From",
    "SqlExpression.SchemaFrom",
    "SqlExpression.ToExpression",
    "Table.ClearDown",
    "Table.ConformToPageReader",
    "Table.ReplacePartitionKey",
    "Table.ReplaceRelationshipIdentity",
    "Table.View",
    "Table.ViewError",
    "Table.ViewFunction",
    "Type.ReplaceTablePartitionKey",
    "Value.Alternates",
    "Value.ViewError",
    "Value.ViewFunction",
)

_BY_CATEGORY: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("identity", _IDENTITY),
    ("internals", _INTERNALS),
    ("connection", _CONNECTION),
    ("metric", _METRIC),
    ("cube", _CUBE),
    ("plumbing", _PLUMBING),
)

REFUSED_NAMES: dict[str, str] = {name: category for category, names in _BY_CATEGORY for name in names}

_CLOCK_SET: frozenset[str] = frozenset(_CLOCK_NAMES)


def is_refused(name: str) -> bool:
    """True when this engine refuses ``name`` on purpose (REFUSED_NAMES) or because it reads the clock (date_fns)."""
    return name in REFUSED_NAMES or name in _CLOCK_SET


def _refusal(name: str, reason: str):
    """A function that refuses every argument with an explicit ERR naming the reason (same wording as the clock refusals)."""

    def invoke(_items: list) -> V.MValue:
        raise V.generic_error(f"The {name} ({reason}) is not supported by this engine yet.")

    # variadic: any number of arguments reaches the refusal (a 2+ argument call used to fail the arity check first)
    return V.Function((V.ParamSpec("value", None, True),), invoke, variadic=True)


REFUSED_GLOBALS: dict = {name: _refusal(name, REFUSAL_REASONS[category])
                         for name, category in REFUSED_NAMES.items()}
