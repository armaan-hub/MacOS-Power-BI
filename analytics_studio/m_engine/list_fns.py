"""Power Query ``List.*`` functions and the list-related constants (Task 104, m-list-94).

Every answer is computed from the arguments with the evaluator's own equality, ordering and arithmetic. Nothing is
looked up.

Lists are lazy in Power BI: an error inside an item surfaces only when the item is read, and a list that holds such an
error answers UNREPRESENTABLE. That deferred form is produced only where the measured answers show it (predicates in
FirstN, Skip, RemoveFirstN, RemoveLastN, MaxN and MinN; a non-list item in Combine; an index outside the list in the
Insert, Remove and Replace range functions). Everywhere else an error is raised at once, which is an ERR answer.

Measured messages are copied from the spec. A case whose answer is not measured raises ``_unsupported``: an explicit
ERR, never a guessed value.

Sorting and the extreme functions order values with ``compare``: null lowest; numbers before logicals before texts
across kinds; texts by UTF-16 code unit (ordinal); other kinds only with their own kind; anything else is the ``<``
operator error.
"""

from __future__ import annotations

import math
import re
from functools import cmp_to_key
from typing import Callable

from . import ast as A
from . import budget as B
from . import values as V
from .live_source_names import is_gap_message
from .text import _ALL, _FIRST, _occurrence, _text, _text_replace, _units
from .values import MError, MValue

_MAX_ITEMS = 100_000  # longer results are not computed: no measured answer that large

COUNT_MESSAGE = "The 'count' argument is out of range."
COUNT_OR_CONDITION_MESSAGE = "The 'countOrCondition' argument is out of range."
COUNT_OR_CONDITION_EXPECTED = "We expected a CountOrCondition value."
INT64_MESSAGE = "The number is out of range of a 64 bit integer value."
PAGE_SIZE_MESSAGE = "The 'pageSize' argument is out of range."
NOT_ENOUGH_MESSAGE = "There weren't enough elements in the enumeration to complete the operation."
TOO_MANY_MESSAGE = "There were too many elements in the enumeration to complete the operation."
PERCENTILE_MESSAGE = ("List.Percentile requires a list of dates, datetimes, datetimezones, durations, numbers "
                      "or times.")

# FIX34 (measured): the kinds rank as null < time < date < datetime < datetimezone < duration < number < logical <
# text < binary; values of different kinds compare by rank, values of one kind by their own order.
_ORDER_RANK = {"time": 1, "date": 2, "datetime": 3, "datetimezone": 4, "duration": 5, "number": 6, "logical": 7,
               "text": 8, "binary": 9}
_CONTAINER_KINDS = frozenset({"list", "record"})  # FIX34: not modelled; see _refuse_mixed_containers
_ORDERED_KINDS = frozenset({"number", "text", "logical", "date", "time", "datetime", "datetimezone", "duration",
                            "binary"})
_TIME_KINDS = frozenset({"date", "datetime", "datetimezone", "duration", "time"})


# ---- helpers ----------------------------------------------------------------

def _native(params: tuple, fn: Callable[..., MValue]) -> V.Function:
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


def _unsupported(what: str) -> MError:
    """Not a Power BI answer this engine has measured: an explicit ERR, never a guessed value."""
    return V.generic_error(f"The {what} is not supported by this engine yet.")


def _raise(err: MError):
    raise err


def _deferred(err: MError) -> V.Thunk:
    """An item that raises when it is read: the list holding it answers UNREPRESENTABLE."""
    return V.Thunk(lambda: _raise(err))


_APPLY: list = []  # FIX28e-5: the evaluator's apply_function, looked up once (a local import per call cost CPU)


def _apply(fn: MValue, *args) -> MValue:
    """Call a function with list items. FIX37b (measured): Power BI reads an item before the function is called, so a
    function that ignores its argument still raises the item's error; the items are forced here, once, centrally."""
    if not _APPLY:
        from .evaluator import apply_function  # local import: the evaluator imports the stdlib

        _APPLY.append(apply_function)
    if len(args) == 1:  # FIX37c: the common case (one item) with no list built and no call to V.force
        arg = args[0]
        return _APPLY[0](fn, [arg.force() if isinstance(arg, V.Thunk) else arg])
    return _APPLY[0](fn, [arg.force() if isinstance(arg, V.Thunk) else arg for arg in args])


def _list(value: MValue) -> V.List:
    if not isinstance(value, V.List):
        raise V.convert_error(value, V.TypeValue("list"))
    return value


def _items(value: MValue) -> list:
    """The raw (possibly lazy) items of a list."""
    return list(_list(value).items)


def _values(value: MValue) -> list:
    return [V.force(item) for item in _list(value).items]


def _values_in_order(value: MValue):
    """FIX37c: the items, forced one at a time (a generator), so a check on an earlier item raises before a later
    item's error is read."""
    for item in _list(value).items:
        yield V.force(item)


def _whole(value: MValue) -> int:
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    x = value.value
    if math.isnan(x) or math.isinf(x) or x != math.floor(x):
        raise _unsupported("List argument that is not a whole number")
    return int(x)


def _bounded(count: int) -> int:
    if count > _MAX_ITEMS:
        raise _unsupported("List result of this size")
    return count


def _logical(value: MValue) -> bool:
    if not isinstance(value, V.Logical):
        raise V.convert_error(value, V.TypeValue("logical"))
    return value.value


def _number(value: MValue) -> float:
    if not isinstance(value, V.Number):
        raise V.convert_error(value, V.TypeValue("number"))
    return value.value


def _order(value: MValue) -> bool:
    """Order.Ascending (0) or Order.Descending (1); null means ascending."""
    if isinstance(value, V.Null):
        return False
    if isinstance(value, V.Number) and value.value in (0.0, 1.0):
        return value.value == 1.0
    raise _unsupported("sort order")


def _key(value: V.MValue):
    kind = V.kind_of(value)
    if kind == "text":
        return _units(value.value)
    if kind == "logical":
        return int(value.value)
    if kind in ("number", "date"):
        return value.value
    if kind == "binary":
        return value.value
    if kind == "datetimezone":
        return V.utc_ticks(value)
    return value.ticks  # time, datetime, duration


def compare(a: MValue, b: MValue) -> int:
    """Ordering of values for sorting and the extreme functions (see the module docstring)."""
    if isinstance(a, V.Null) or isinstance(b, V.Null):
        if isinstance(a, V.Null) and isinstance(b, V.Null):
            return 0
        return -1 if isinstance(a, V.Null) else 1
    ka, kb = V.kind_of(a), V.kind_of(b)
    if ka == kb and ka in _ORDERED_KINDS:
        x, y = _key(a), _key(b)
        if ka == "number" and (math.isnan(x) or math.isnan(y)):  # NaN sorts below every number
            if math.isnan(x) and math.isnan(y):
                return 0
            return -1 if math.isnan(x) else 1
        return (x > y) - (x < y)
    if ka != kb and ka in _ORDER_RANK and kb in _ORDER_RANK:
        ra, rb = _ORDER_RANK[ka], _ORDER_RANK[kb]
        return (ra > rb) - (ra < rb)
    raise V.operator_error("<", a, b)


def _hash_key(value: MValue):
    """A hashable key for the kinds whose equality is value equality; None for the rest (lists, records...)."""
    if isinstance(value, V.Null):
        return ("null",)
    if isinstance(value, V.Logical):
        return ("logical", value.value)
    if isinstance(value, V.Number):
        return None if math.isnan(value.value) else ("number", value.value)
    if isinstance(value, V.Text):
        return ("text", value.value)
    if isinstance(value, V.Date):
        return ("date", value.value)
    if isinstance(value, (V.Time, V.DateTime, V.Duration)):
        return (V.kind_of(value), value.ticks)
    if isinstance(value, V.DateTimeZone):
        return ("datetimezone", V.utc_ticks(value))
    return None


def _equal_fn(criteria: MValue):
    """(same, is_default) for an equationCriteria argument: null is value equality, a two-argument function is a
    comparer whose answer 0 means equal, or a one-argument function is a key selector."""
    from .evaluator import equals

    if isinstance(criteria, V.Null):
        return equals, True
    if not isinstance(criteria, V.Function):
        raise V.convert_error(criteria, V.TypeValue("function"))
    from .value_fns import case_fold_mode, is_culture_comparer  # local import: value_fns imports this module
    fold = case_fold_mode(criteria)
    if fold is not None:  # FIX28b: a built-in comparer tests EQUALITY (kinds, null, case); it never orders
        return _builtin_same(fold, is_culture_comparer(criteria)), False
    if len(criteria.params) == 1:
        def same(a: MValue, b: MValue) -> bool:
            return equals(_apply(criteria, a), _apply(criteria, b))

        return same, False
    if len(criteria.params) != 2:
        raise _unsupported("equation criteria that is not a comparer")

    def same(a: MValue, b: MValue) -> bool:
        result = _apply(criteria, a, b)
        if not isinstance(result, V.Number) or math.isnan(result.value):
            raise _unsupported("comparer result")
        return result.value == 0.0

    return same, False


def _has_text(value: MValue) -> bool:
    if isinstance(value, V.Text):
        return True
    if isinstance(value, V.List):
        return any(_has_text(V.force(item)) for item in value.items)
    if isinstance(value, V.Record):
        return any(_has_text(V.force(item)) for _name, item in value.fields)
    return False


_PLAIN_TEXT = re.compile(r"[A-Za-z0-9]*")


def _builtin_same(fold: bool, culture: bool = False):
    """FIX28b: equality of a built-in comparer. Null equals only null; different kinds are never equal; text is compared
    with the comparer's case rule; numbers, dates and logicals by value. Lists and records under a culture comparer, or
    under the case-folding comparer, with text inside are not measured: refused rather than guessed (FIX28e-2: the
    culture comparer is refused for this too, in both forms). Under a culture comparer, two different texts with a
    character other than an ASCII letter or digit are not measured either: refused (FIX28e-2)."""
    from .value_fns import _equal

    def same(a: MValue, b: MValue) -> bool:
        if (fold or culture) and any(isinstance(v, (V.List, V.Record)) and _has_text(v) for v in (a, b)):
            raise _unsupported("text inside a list or record under a culture or case-insensitive comparer")
        if culture and isinstance(a, V.Text) and isinstance(b, V.Text) and a.value != b.value:
            if not (_PLAIN_TEXT.fullmatch(a.value) and _PLAIN_TEXT.fullmatch(b.value)):
                raise _unsupported("culture comparison of characters other than ASCII letters and digits")
        return _equal(a, b, fold)

    return same


class _Index:
    """Values seen so far, found by equality: a hash for the hashable kinds, a scan for the rest."""

    def __init__(self, criteria: MValue = V.Null()):
        self.same, self.default = _equal_fn(criteria)
        self.entries: list = []  # (value, payload)
        self._hashed: dict = {}

    def find(self, value: MValue) -> int:
        """Position of the first entry equal to ``value``, or -1."""
        key = _hash_key(value) if self.default else None
        if key is not None:
            return self._hashed.get(key, -1)
        for position, (other, _) in enumerate(self.entries):
            if self.same(value, other):
                return position
        return -1

    def add(self, value: MValue, payload=None) -> int:
        position = len(self.entries)
        self.entries.append((value, payload))
        key = _hash_key(value) if self.default else None
        if key is not None:
            self._hashed.setdefault(key, position)
        return position


def _index_of(values: list, criteria: MValue = V.Null()) -> _Index:
    index = _Index(criteria)
    for value in values:
        if index.find(value) < 0:
            index.add(value)
    return index


def _sort_specs(criteria: MValue) -> list:
    """[(key selector or None, descending)] for the key-style comparisonCriteria forms."""
    if isinstance(criteria, V.Null):
        return [(None, False)]
    if isinstance(criteria, V.Number):
        return [(None, _order(criteria))]
    if isinstance(criteria, V.Function):
        if len(criteria.params) != 1:
            raise _unsupported("sort comparer")
        return [(criteria, False)]
    if isinstance(criteria, V.List):
        specs = []
        for item in criteria.items:
            pair = V.force(item)
            if not isinstance(pair, V.List) or len(pair.items) != 2:
                raise _unsupported("sort criteria")
            key = V.force(pair.items[0])
            if not isinstance(key, V.Function) or len(key.params) != 1:
                raise _unsupported("sort criteria")
            specs.append((key, _order(V.force(pair.items[1]))))
        return specs
    raise V.convert_error(criteria, V.TypeValue("function"))


def _sort(items: list, criteria: MValue) -> list:
    """The items in order; a stable sort, descending runs keep equal items in their original order."""
    if isinstance(criteria, V.Function) and len(criteria.params) == 2:
        def by_comparer(a, b) -> int:
            result = _apply(criteria, a, b)
            if not isinstance(result, V.Number) or math.isnan(result.value):
                raise _unsupported("sort comparer result")
            return (result.value > 0) - (result.value < 0)

        return sorted(items, key=cmp_to_key(by_comparer))
    specs = _sort_specs(criteria)
    order = list(range(len(items)))
    for key_fn, descending in reversed(specs):
        if key_fn is None:
            keys = [V.force(item) for item in items]
        else:
            keys = [V.force(_apply(key_fn, item)) for item in items]
        # FIX34: Python's sort calls the comparison with the later item first; Power BI compares the earlier item first
        _refuse_mixed_containers(keys)
        order.sort(key=cmp_to_key(lambda i, j, keys=keys: compare(keys[i], keys[j])), reverse=descending)
    return [items[i] for i in order]


def _extremes(items: list, count_or_condition: MValue, descending: bool) -> MValue:
    """MaxN / MinN: the non-null items sorted, then a count or the items while a condition holds."""
    values = [(raw, V.force(raw)) for raw in items]
    _refuse_mixed_containers([value for _, value in values])
    values = [pair for pair in values if not isinstance(pair[1], V.Null)]
    ordered = [raw for raw, _ in sorted(values, key=cmp_to_key(lambda p, q: compare(p[1], q[1])),
                                         reverse=descending)]
    if isinstance(count_or_condition, V.Function):
        return V.List(tuple(_take_while(ordered, count_or_condition)))
    if isinstance(count_or_condition, V.Number):
        count = _whole(count_or_condition)
        if count < 0:
            raise MError("Expression.Error", COUNT_OR_CONDITION_MESSAGE)
        return V.List(tuple(ordered[:count]))
    raise V.convert_error(count_or_condition, V.TypeValue("function"))


def _take_while(items: list, predicate: MValue) -> list:
    """The items up to the first one the predicate rejects. A predicate error is deferred into the list."""
    out: list = []
    for raw in items:
        try:
            keep = _logical(_apply(predicate, V.force(raw)))  # FIX37 (measured): the predicate reads each item
        except MError as err:
            out.append(_deferred(err))
            break
        if not keep:
            break
        out.append(raw)
    return out


def _take_while_prefix(items: list, predicate: MValue) -> MValue:
    """FIX37: the items up to the first rejected or unreadable one; an error stops the list there (a readable prefix),
    so the items before it are answered and a read past them raises (List.FirstN with a condition)."""
    out: list = []
    for raw in items:
        try:
            keep = _logical(_apply(predicate, V.force(raw)))
        except MError as err:
            return _deferred_value(tuple(out), err)
        if not keep:
            break
        out.append(raw)
    return V.List(tuple(out))


def _drop_while(items: list, predicate: MValue):
    position = 0
    while position < len(items):
        try:
            drop = _logical(_apply(predicate, items[position]))  # the item is read first (FIX37b)
        except MError as err:
            return _deferred_value((), err)  # FIX37b (measured): the failing read ends the list, Count raises
        if not drop:
            break
        position += 1
    return items[position:]


def _trunc_div(total: int, count: int) -> int:
    """Integer division that truncates toward zero."""
    return abs(total) // count * (1 if total >= 0 else -1)


def _double_mean(total: int, count: int) -> int:
    """FIX36b (measured): Power BI divides in double, so the quotient is rounded to a double before it truncates."""
    return int(float(total) / count)


def _temporal_average(values: list):
    """FIX3a (Power BI answer check 2026-12-08, pivot cells): the mean of durations (truncated ticks), of dates (the
    mean of the day numbers, truncated to a day) and of datetimes (the first value plus the truncated mean of the
    differences from it). None for any other list, so the caller keeps its rule."""
    if all(isinstance(v, V.Duration) for v in values):  # FIX36 (measured): first item + truncated mean of the differences
        base = values[0].ticks
        return V.make_duration(base + _double_mean(sum(v.ticks - base for v in values), len(values)))
    if all(isinstance(v, V.Date) for v in values):
        return V.make_date_from_ticks(sum(V.date_ticks(v.value) for v in values) // len(values))
    if all(isinstance(v, V.DateTime) for v in values):
        base = values[0].ticks
        return V.make_datetime(base + _double_mean(sum(v.ticks - base for v in values), len(values)))
    if all(isinstance(v, V.Time) for v in values):  # FIX34b/FIX36 (measured): first item + truncated mean of differences
        base = values[0].ticks
        return V.make_time(base + _double_mean(sum(v.ticks - base for v in values), len(values)))
    if all(isinstance(v, V.DateTimeZone) for v in values):  # FIX36b (measured): the mean of the UTC instants, first offset
        base = V.utc_ticks(values[0])
        instant = base + _double_mean(sum(V.utc_ticks(v) - base for v in values), len(values))
        offset = values[0].offset_minutes
        return V.make_datetimezone(instant + offset * V.TICKS_PER_MINUTE, offset)
    return None


def _average(values: list) -> MValue:
    """Average as Power BI computes it: the first item plus the mean of the differences from it. Each difference is
    an operator subtraction, so the first kind that cannot be subtracted gives the operator error."""
    temporal = _temporal_average(values)
    if temporal is not None:
        return temporal
    first = values[0]
    total = 0.0
    for value in values:
        difference = _arithmetic("-", value, first)
        if not isinstance(difference, V.Number):
            raise _unsupported("List.Average of this kind")
        total += difference.value
    if not isinstance(first, V.Number):
        raise _unsupported("List.Average of this kind")
    return V.Number(first.value + total / len(values))


def _arithmetic(op: str, a: MValue, b: MValue) -> MValue:
    from .evaluator import arithmetic  # local import: the evaluator imports the stdlib

    return arithmetic(op, a, b)


def _replace_text(value: MValue, old: MValue, new: MValue) -> MValue:
    if not isinstance(value, V.Null):
        _text(value)  # measured: a value that is not text is reported before the search and replacement texts
    return _text_replace(value, old, new)


def _replace_value(value: MValue, old: MValue, new: MValue) -> MValue:
    from .evaluator import equals

    return new if equals(value, old) else value


# ---- counting and access ----------------------------------------------------------

def _count(lst: MValue) -> MValue:
    items = _list(lst).items
    if isinstance(items, _DeferredItems):  # FIX28c: counting reads every item, so a failing tail raises here
        items.exhaust()
    return V.Number(float(len(items)))


def _non_null_count(lst: MValue) -> MValue:
    return V.Number(float(sum(1 for value in _values(lst) if not isinstance(value, V.Null))))


def _is_empty(lst: MValue) -> MValue:
    return V.Logical(len(_list(lst).items) == 0)


def _readable(value: MValue) -> tuple:
    """FIX28f-2: (readable prefix, deferred error or None). A plain list has no error; a deferred list has its prefix
    (the items before the failure) and the error that a read past the prefix raises."""
    items = _list(value).items
    if isinstance(items, _DeferredItems):
        return tuple(items.prefix), items.err
    return tuple(items), None


def _first(lst: MValue, default: MValue) -> MValue:
    prefix, err = _readable(lst)
    if prefix:
        return V.force(prefix[0])
    if err is not None:
        raise err
    return default


def _last(lst: MValue, default: MValue) -> MValue:
    items = _items(lst)
    return V.force(items[-1]) if items else default


def _single(lst: MValue) -> MValue:
    items = _items(lst)
    if not items:
        raise MError("Expression.Error", NOT_ENOUGH_MESSAGE)
    if len(items) > 1:
        raise MError("Expression.Error", TOO_MANY_MESSAGE)
    return V.force(items[0])


def _single_or_default(lst: MValue, default: MValue) -> MValue:
    items = _items(lst)
    if not items:
        return default
    if len(items) > 1:
        raise MError("Expression.Error", TOO_MANY_MESSAGE)
    return V.force(items[0])


def _reverse(lst: MValue) -> MValue:
    return V.List(tuple(reversed(_items(lst))))


def _positions(lst: MValue) -> MValue:
    return V.List(tuple(V.Number(float(i)) for i in range(len(_items(lst)))))


def _buffer(lst: MValue) -> MValue:
    return _list(lst)


def _remove_nulls(lst: MValue) -> MValue:
    return V.List(tuple(raw for raw in _items(lst) if not isinstance(V.force(raw), V.Null)))


def _numbers(start: MValue, count: MValue, increment: MValue) -> MValue:
    first = _number(start)
    total = _whole(count)
    if total < 0:
        raise MError("Expression.Error", COUNT_MESSAGE)
    _bounded(total)
    B.will_items(total)
    step = 1.0 if isinstance(increment, V.Null) else _number(increment)
    return V.List(tuple(V.Number(first + i * step) for i in range(total)))


# ---- equality and membership ------------------------------------------------------

def _deep_force(value: MValue) -> MValue:
    """FIX37c (measured): hashing a list or record reads every nested item and field, so an error anywhere inside
    the item is raised by Distinct and IsDistinct."""
    if isinstance(value, V.List):
        for item in value.items:
            _deep_force(V.force(item))
    elif isinstance(value, V.Record):
        for name in value.names():
            _deep_force(V.force(value.get(name)))
    return value


def _distinct(lst: MValue, criteria: MValue) -> MValue:
    index = _Index(criteria)
    kept = []
    for raw in _items(lst):
        try:
            value = _deep_force(V.force(raw))  # FIX37b (measured): Distinct reads each item; a readable prefix before an error item
        except MError as err:
            if is_gap_message(err.message):
                raise
            # FIX37b-2 (measured): the list is returned and the error is raised only when that item is read
            # (List.Distinct({error "y", ...}){0} = error y), so an empty readable prefix is kept too.
            return _deferred_value(tuple(kept), err)
        if index.find(value) < 0:
            index.add(value)
            kept.append(raw)
    return V.List(tuple(kept))


def _is_distinct(lst: MValue, criteria: MValue) -> MValue:
    index = _Index(criteria)
    for raw in _items(lst):  # FIX37c: items are read in order and the first duplicate ends the scan
        value = _deep_force(V.force(raw))
        if index.find(value) >= 0:
            return V.Logical(False)
        index.add(value)
    return V.Logical(True)


def _contains(lst: MValue, value: MValue, criteria: MValue) -> MValue:
    same, _ = _equal_fn(criteria)  # FIX37: items are read left to right and the search stops at the first hit
    return V.Logical(any(same(V.force(raw), value) for raw in _items(lst)))


def _contains_all(lst: MValue, values: MValue, criteria: MValue) -> MValue:
    # FIX38 (measured, saved answer L-z081): the items of the list are read left to right and the scan stops once every
    # wanted value has been found (Power BI stops at the first hit; an error item after the hits is not read)
    wanted = _Index(criteria)
    for value in _values(values):
        if wanted.find(value) < 0:
            wanted.add(value)
    missing = len(wanted.entries)
    if missing == 0:
        _values(lst)  # nothing to find: the list is read as before
        return V.Logical(True)
    hit: set = set()
    for raw in _items(lst):
        position = wanted.find(V.force(raw))
        if position >= 0 and position not in hit:
            hit.add(position)
            if len(hit) == missing:
                return V.Logical(True)
    return V.Logical(False)


def _contains_any(lst: MValue, values: MValue, criteria: MValue) -> MValue:
    index = _index_of(_values(values), criteria)  # FIX37: the search stops at the first hit
    return V.Logical(any(index.find(V.force(raw)) >= 0 for raw in _items(lst)))


def _hits_result(hits: list, occurrence: MValue) -> MValue:
    mode = _occurrence(occurrence)
    if mode == _ALL:
        return V.List(tuple(V.Number(float(i)) for i in hits))
    if not hits:
        return V.Number(-1.0)
    return V.Number(float(hits[0] if mode == _FIRST else hits[-1]))


def _position_of(lst: MValue, value: MValue, occurrence: MValue, criteria: MValue) -> MValue:
    same, _ = _equal_fn(criteria)
    if _occurrence(occurrence) == _FIRST:  # FIX37: the first hit ends the search; later items are not read
        for position, raw in enumerate(_items(lst)):
            if same(V.force(raw), value):
                return _hits_result([position], occurrence)
        return _hits_result([], occurrence)
    hits = [i for i, item in enumerate(_values(lst)) if same(item, value)]
    return _hits_result(hits, occurrence)


def _position_of_any(lst: MValue, values: MValue, occurrence: MValue, criteria: MValue) -> MValue:
    index = _index_of(_values(values), criteria)
    if _occurrence(occurrence) == _FIRST:  # FIX37b (measured): the first hit ends the search, as PositionOf does
        for position, raw in enumerate(_items(lst)):
            if index.find(V.force(raw)) >= 0:
                return _hits_result([position], occurrence)
        return _hits_result([], occurrence)
    hits = [i for i, item in enumerate(_values(lst)) if index.find(item) >= 0]
    return _hits_result(hits, occurrence)


def _find_text(lst: MValue, text: MValue) -> MValue:
    if not isinstance(text, V.Text):
        raise V.convert_error(text, V.TypeValue("text"))
    needle = _units(text.value)
    hits = []
    for raw in _items(lst):
        value = V.force(raw)
        if isinstance(value, (V.Null, V.Number)):
            continue  # FIX5 measured: null and number items never match (Power BI answer c4_053)
        if isinstance(value, V.Text):
            haystack = value.value
        else:
            raise _unsupported("List.FindText over this kind of item")
        if needle in _units(haystack):
            hits.append(raw)
    return V.List(tuple(hits))


def _intersect(lists: MValue, criteria: MValue) -> MValue:
    if isinstance(criteria, V.List):  # checked first: the measured error names the first text item
        for item in criteria.items:
            value = V.force(item)
            if not isinstance(value, V.Number):
                raise V.convert_error(value, V.TypeValue("function"))
        raise _unsupported("List.Intersect with a list of criteria")
    if not isinstance(criteria, (V.Null, V.Function)):
        raise V.convert_error(criteria, V.TypeValue("function"))
    groups = [_items(group) for group in _values(lists)]
    if not groups:
        return V.List(())
    first, others = groups[0], groups[1:]
    counts = []  # per other list: how often each value occurs
    for group in others:
        index = _Index(criteria)
        for raw in group:
            value = V.force(raw)
            position = index.find(value)
            if position < 0:
                index.add(value, [1])
            else:
                index.entries[position][1][0] += 1
        counts.append(index)
    # Multiset intersection, measured: the first list's items stay in their order, and a value keeps its first k
    # occurrences where k is its smallest count over the other lists.
    seen = _Index(criteria)
    kept = []
    for raw in first:
        value = V.force(raw)
        position = seen.find(value)
        if position < 0:
            position = seen.add(value, [0])
        seen.entries[position][1][0] += 1
        number = seen.entries[position][1][0]
        keep = True
        for index in counts:
            other = index.find(value)
            if other < 0 or index.entries[other][1][0] < number:
                keep = False
                break
        if keep:
            kept.append(raw)
    return V.List(tuple(kept))


def _difference(first: MValue, second: MValue, criteria: MValue) -> MValue:
    """Each item of the second list removes the first equal item of the first list."""
    same, _ = _equal_fn(criteria)
    items = _items(first)
    for raw in items:  # FIX37 (measured): Difference reads every item of the first list
        V.force(raw)
    for removal in _values(second):
        for position, raw in enumerate(items):
            if same(V.force(raw), removal):
                del items[position]
                break
    return V.List(tuple(items))


def _remove_items(first: MValue, second: MValue, criteria: MValue) -> MValue:
    index = _index_of(_values(second), criteria)
    return V.List(tuple(raw for raw in _items(first) if index.find(V.force(raw)) < 0))


def _replace_matching(lst: MValue, replacements: MValue, criteria: MValue) -> MValue:
    pairs = []
    for item in _values(replacements):
        if not isinstance(item, V.List) or len(item.items) != 2:
            raise _unsupported("List.ReplaceMatchingItems replacement")
        pairs.append((V.force(item.items[0]), item.items[1]))
    same, _ = _equal_fn(criteria)
    for position, (old, _) in enumerate(pairs):
        for other, _ in pairs[position + 1:]:
            if same(old, other):
                raise _unsupported("List.ReplaceMatchingItems with repeated replacements")
    out = []
    for raw in _items(lst):
        value = V.force(raw)
        replacement = raw
        for old, new in pairs:
            if same(value, old):
                replacement = new
                break
        out.append(replacement)
    return V.List(tuple(out))


def _replace_with_replacer(lst: MValue, old: MValue, new: MValue, replacer: MValue) -> MValue:
    if not isinstance(replacer, V.Function):
        raise V.convert_error(replacer, V.TypeValue("function"))

    def replaced(raw):
        item = V.force(raw)
        try:
            return _apply(replacer, item, old, new)
        except MError:
            return item  # measured: a replacer call that fails (wrong kind, wrong arity, error) keeps the item

    # FIX37 (measured): the replaced items are lazy; Count and the like do not read them
    return V.List(tuple(V.Thunk(lambda raw=raw: replaced(raw)) for raw in _items(lst)))


# ---- predicates and transforms -----------------------------------------------------

def _select(lst: MValue, predicate: MValue) -> MValue:
    # Power BI answer (Task 214b): a null condition drops the item; a non-logical, non-null condition still raises.
    # FIX37 (measured): the predicate reads each item; the kept items before an unreadable one are a readable prefix.
    kept = []
    for raw in _items(lst):
        try:
            verdict = _apply(predicate, V.force(raw))
        except MError as err:
            return _deferred_value(tuple(kept), err)
        if isinstance(verdict, V.Null):
            continue
        if _logical(verdict):
            kept.append(raw)
    return V.List(tuple(kept))


class _TransformItem(V.Thunk):
    """FIX28e-5: one lazy item of List.Transform, a slim Thunk: the function and the raw item are slots, not a lambda and
    a closure per item (memory). Same caching and error rules as Thunk; an overridden _fn (see _force_record_state) is
    still run."""

    __slots__ = ("transform", "raw")

    def __init__(self, transform: MValue, raw):
        super().__init__(None)
        self.transform = transform
        self.raw = raw

    def force(self) -> MValue:
        if self._value is None:
            if self._error is not None:
                raise self._error
            if self._busy:
                raise MError("Expression.Error", "A cyclic reference was encountered during evaluation.")
            self._busy = True
            try:
                fn = self._fn
                self._value = fn() if fn is not None else _apply(self.transform, V.force(self.raw))  # FIX37: read first
                V.note_cache_write()
            except MError as err:
                self._error = err
                raise
            finally:
                self._busy = False
        return self._value


def _transform(lst: MValue, transform: MValue) -> MValue:
    prefix, err = _readable(lst)  # FIX28f-2: the items of the readable prefix; the rest keeps the deferred error
    if err is not None:
        return _deferred_value(tuple(_TransformItem(transform, raw) for raw in prefix), err)
    return V.List(tuple(_TransformItem(transform, raw) for raw in prefix))


def _transform_many(lst: MValue, selector: MValue, combiner: MValue) -> MValue:
    if not isinstance(combiner, V.Function):
        raise _unsupported("List.TransformMany without a result selector")
    out = []
    for raw in _items(lst):
        inners = _items(_apply(selector, raw))
        B.will_items(len(out) + len(inners))  # LIM1: before the results are built
        for inner in inners:
            out.append(_apply(combiner, raw, inner))
    return V.List(tuple(out))


_FORCE_RECORD_STATE_FROM = 30  # FIX14: steps with an index below this are left exactly as before


def _state_names(fn: MValue) -> frozenset:
    """FIX14: the names that carry the state into an accumulator or a List.Generate ``next`` (its first parameter,
    and ``_`` for an ``each`` body)."""
    if isinstance(fn, V.Function) and fn.params:
        return frozenset({fn.params[0].name, "_"})
    return frozenset({"_"})


def _mentions_state(node, names: frozenset) -> bool:
    """FIX14: True when the expression refers to the state (an identifier of ``names``, or an implicit ``[field]``
    selector). Over-approximates: a True only means the field is forced, which is always safe."""
    if isinstance(node, (list, tuple)):
        return any(_mentions_state(item, names) for item in node)
    if isinstance(node, A.FieldSelector):
        return True
    if isinstance(node, A.Identifier):
        return node.name in names
    if isinstance(node, A.EachExpr):
        names = names - {"_"}  # the ``_`` inside a nested ``each`` is that function's own parameter
    if isinstance(node, A.Node) or hasattr(node, "value"):
        return any(_mentions_state(item, names) for item in vars(node).values())
    return False


def _raise_again(err: MError):
    """FIX14: a field that failed keeps the same error object, so reading it later raises that error without
    evaluating the chain of earlier states again."""
    def _again():
        raise err
    return _again


def _force_record_state(state: MValue, body, names: frozenset) -> MValue:
    """FIX14: force the top-level fields of a record state now, in order, so a running balance built by
    List.Accumulate or List.Generate never becomes a chain of unevaluated field expressions (reading the last field
    would recurse once per step). Only fields whose expression refers to the state are forced (when the body is a
    record literal). A field that raises an M error keeps that error for every later read. A field that notes an
    engine gap is left lazy with the gap counter restored, so a later read refuses or answers exactly as before.
    Only the top level of the state is forced."""
    if not isinstance(state, V.Record):
        return state
    wanted = None
    if isinstance(body, A.RecordExpr):
        wanted = {f.name for f in body.fields if _mentions_state(f.value, names)}
    for name, item in state.fields:
        if not isinstance(item, V.Thunk) or (wanted is not None and name not in wanted):
            continue
        was_cached = item._value is not None
        gaps_before, message_before = V.engine_gap_count(), V.last_engine_gap_message()
        writes_before = V.cache_write_count()
        failure = None
        try:
            item.force()
        except MError as err:
            failure = err
        gap_moved = V.engine_gap_count() != gaps_before
        own_write = 1 if failure is None and not was_cached else 0
        other_writes = V.cache_write_count() - writes_before - own_write
        if gap_moved and other_writes > 0:
            # FIX14b: another thunk was cached with a value the gap made up: restoring would hide the gap
            message = V.last_engine_gap_message()
            if message:
                raise V.same_gap_refusal(message)
            continue  # no message: the gap stays counted, so the final check refuses
        if failure is not None:
            if is_gap_message(failure.message) or gap_moved:
                V.restore_engine_gaps(gaps_before, message_before)
                continue
            item._fn = _raise_again(failure)
            continue
        if gap_moved:
            V.restore_engine_gaps(gaps_before, message_before)
            item.unforce()
    return state


def _accumulate(lst: MValue, seed: MValue, accumulator: MValue) -> MValue:
    state = seed
    body, names = _fn_body(accumulator), _state_names(accumulator)
    for index, raw in enumerate(_items(lst)):
        state = _apply(accumulator, state, V.force(raw))  # FIX37 (measured): the accumulator reads each item
        if index >= _FORCE_RECORD_STATE_FROM:
            state = _force_record_state(state, body, names)
    return state


def _fn_body(fn: MValue):
    return fn.ast if isinstance(fn, V.Function) else None


def _generate(initial: MValue, condition: MValue, step: MValue, selector: MValue) -> MValue:
    state = _apply(initial)
    out: list = []
    body, names = _fn_body(step), _state_names(step)
    step_index = 0
    while _logical(_apply(condition, state)):
        # FIX38 (measured, saved answers N-n11, N-n12): each selected item is lazy, so an error in a later item does not
        # stop the count, and only the item that is read is evaluated
        out.append(state if isinstance(selector, V.Null) else V.Thunk(lambda s=state: _apply(selector, s)))
        if len(out) > _MAX_ITEMS:
            raise _unsupported("List.Generate that does not stop")
        state = _apply(step, state)
        if step_index >= _FORCE_RECORD_STATE_FROM:
            state = _force_record_state(state, body, names)
        step_index += 1
    return V.List(tuple(out))


def _all_true(lst: MValue) -> MValue:
    result = True
    for value in _values_in_order(lst):  # FIX37c (measured): each item is read and checked before the next is read
        if isinstance(value, V.Null):
            continue
        if not _logical(value):
            result = False
    return V.Logical(result)


def _any_true(lst: MValue) -> MValue:
    result = False
    for value in _values_in_order(lst):
        if isinstance(value, V.Null):
            continue
        if _logical(value):
            result = True
    return V.Logical(result)


def _matches_all(lst: MValue, predicate: MValue) -> MValue:  # FIX37 (measured): stops at the first item that fails
    return V.Logical(all(_logical(_apply(predicate, raw)) for raw in _items(lst)))


def _matches_any(lst: MValue, predicate: MValue) -> MValue:  # FIX37: stops at the first item that matches
    return V.Logical(any(_logical(_apply(predicate, raw)) for raw in _items(lst)))


# ---- combining and splitting ------------------------------------------------------

def _zip(lists: MValue) -> MValue:
    sequences = [_items(group) for group in _values(lists)]
    length = max((len(sequence) for sequence in sequences), default=0)
    B.will_items(length * (len(sequences) + 1))  # LIM1: the outer list and its inner lists, before they are built
    rows = []
    for position in range(length):
        rows.append(V.List(tuple(seq[position] if position < len(seq) else V.Null() for seq in sequences)))
    return V.List(tuple(rows))


def _combine(lists: MValue) -> MValue:
    out: list = []
    for raw in _items(lists):
        value = V.force(raw)
        if isinstance(value, V.List):
            B.will_items(len(out) + len(value.items))
            out.extend(value.items)
        else:
            out.append(_deferred(V.convert_error(value, V.TypeValue("list"))))
    return V.List(tuple(out))


def _split(lst: MValue, page_size: MValue) -> MValue:
    size = _whole(page_size)
    if size <= 0:
        raise MError("Expression.Error", PAGE_SIZE_MESSAGE)
    items = _items(lst)
    return V.List(tuple(V.List(tuple(items[i:i + size])) for i in range(0, len(items), size)))


def _repeat(lst: MValue, count: MValue) -> MValue:
    times = _whole(count)
    if times < 0:
        raise _unsupported("List.Repeat with a negative count")
    items = _items(lst)
    _bounded(len(items) * times)
    B.will_items(len(items) * times)
    return V.List(tuple(items * times))


def _range(lst: MValue, offset: MValue, count: MValue) -> MValue:
    items, err = _readable(lst)
    start = _whole(offset)
    if start < 0:
        raise MError("Expression.Error", COUNT_OR_CONDITION_MESSAGE)
    if isinstance(count, V.Null):
        if err is not None:
            return _deferred_value(items[start:], err)
        return V.List(tuple(items[start:]))
    length = _whole(count)
    if length < 0:
        raise MError("Expression.Error", COUNT_OR_CONDITION_MESSAGE)
    end = start + length
    if err is not None and end > len(items):  # FIX28f-2: the read reaches past the prefix
        return _deferred_value(items[start:end], err)
    return V.List(tuple(items[start:end]))


def _alternate(lst: MValue, count: MValue, skip: MValue, offset: MValue) -> MValue:
    """The first ``offset`` items are kept; then ``count`` items are passed over and ``skip`` items are kept,
    repeatedly; a null ``skip`` keeps everything after the first passed-over run."""
    items = _items(lst)
    passed = _whole(count)
    kept_per_run = None if isinstance(skip, V.Null) else _whole(skip)
    start = 0 if isinstance(offset, V.Null) else _whole(offset)
    if passed < 0 or (kept_per_run is not None and kept_per_run < 0) or start < 0:
        raise _unsupported("List.Alternate with a negative argument")
    if passed == 0 and kept_per_run == 0:
        raise _unsupported("List.Alternate that keeps nothing")
    out = items[:start]
    position = start
    while position < len(items):
        position += passed
        if position >= len(items):
            break
        if kept_per_run is None:
            out.extend(items[position:])
            break
        out.extend(items[position:position + kept_per_run])
        position += kept_per_run
    return V.List(tuple(out))


def _drop_front(lst: MValue, count_or_condition: MValue) -> MValue:
    """Skip and RemoveFirstN: a null count is one item."""
    if isinstance(count_or_condition, V.Function):
        dropped = _drop_while(_items(lst), count_or_condition)
        if isinstance(dropped, V.MValue):  # FIX37b: a failing read leaves a deferred list
            return dropped
        return V.List(tuple(dropped))
    count = 1 if isinstance(count_or_condition, V.Null) else _whole(count_or_condition)
    if count < 0:
        raise MError("Expression.Error", COUNT_OR_CONDITION_MESSAGE)
    items, err = _readable(lst)  # FIX28f-2: the rest keeps the deferred error
    if err is not None:
        return _deferred_value(items[count:], err)
    # FIX15: Skip(count) of a typed list keeps its item type (measured Number.Type); other functions are unchanged
    return V.List(tuple(items[count:]), None, False, _list(lst).item_kind)


def _first_n(lst: MValue, count_or_condition: MValue) -> MValue:
    if isinstance(count_or_condition, V.Function):
        return _take_while_prefix(_items(lst), count_or_condition)
    if not isinstance(count_or_condition, V.Number):
        raise MError("Expression.Error", COUNT_OR_CONDITION_EXPECTED)
    count = _whole(count_or_condition)
    if count < 0:
        raise MError("Expression.Error", COUNT_MESSAGE)
    items, err = _readable(lst)  # FIX28f-2: a count past the prefix reads past it: the error is raised on that read
    if err is not None and count > len(items):
        return _deferred_value(items[:count], err)
    return V.List(tuple(items[:count]))


def last_n_count(count_or_condition: MValue, source: MValue) -> int:
    """The count of List.LastN and Table.LastN (a number, not a condition). The error fields are Power BI's saved
    answers: a non-number is CountOrCondition (10013, Detail = the source); a fraction, NaN or infinity is the 64 bit
    range error (10109, Detail = the number); a negative count is out of range (10088, Detail = the count)."""
    if not isinstance(count_or_condition, V.Number):
        raise MError("Expression.Error", COUNT_OR_CONDITION_EXPECTED, detail=source,
                     fmt=COUNT_OR_CONDITION_EXPECTED, code="10013")
    x = count_or_condition.value
    if math.isnan(x) or math.isinf(x) or x != math.floor(x):
        raise MError("Expression.Error", INT64_MESSAGE, detail=count_or_condition, fmt=INT64_MESSAGE, code="10109")
    if x < 0:
        raise MError("Expression.Error", COUNT_MESSAGE, detail=count_or_condition,
                     fmt="The '#{0}' argument is out of range.", params=(V.Text("count"),), code="10088")
    if x >= 2 ** 63:
        raise _unsupported("count outside the 64 bit integer range")
    return int(x)


def _last_n(lst: MValue, count_or_condition: MValue) -> MValue:
    items = _items(lst)
    if isinstance(count_or_condition, V.Function):
        taken: list = []
        for raw in reversed(items):  # read from the end; a predicate error is raised at once
            if not _logical(_apply(count_or_condition, raw)):
                break
            taken.append(raw)
        return V.List(tuple(reversed(taken)))
    count = last_n_count(count_or_condition, lst)
    return V.List(tuple(items[max(0, len(items) - count):]))


def _remove_last_n(lst: MValue, count_or_condition: MValue) -> MValue:
    items = _items(lst)
    if isinstance(count_or_condition, V.Function):
        end = len(items)
        while end > 0:
            try:
                drop = _logical(_apply(count_or_condition, items[end - 1]))
            except MError as err:
                return V.List(tuple(items[:end] + [_deferred(err)]))
            if not drop:
                break
            end -= 1
        return V.List(tuple(items[:end]))
    count = 1 if isinstance(count_or_condition, V.Null) else _whole(count_or_condition)
    if count < 0:
        raise MError("Expression.Error", COUNT_OR_CONDITION_MESSAGE)
    return V.List(tuple(items[:max(0, len(items) - count)]))


def _max_n(lst: MValue, count_or_condition: MValue) -> MValue:
    return _extremes(_items(lst), count_or_condition, descending=True)


def _min_n(lst: MValue, count_or_condition: MValue) -> MValue:
    return _extremes(_items(lst), count_or_condition, descending=False)


def _range_position_error() -> MError:
    return _unsupported("list range function with an index outside the list")


def _not_enough_elements() -> MError:
    """FIX28c (measured): List.RemoveRange / InsertRange outside the list is this Expression.Error."""
    message = "There weren't enough elements in the enumeration to complete the operation."
    return MError("Expression.Error", message, fmt=message)


class _DeferredItems:
    """FIX28c (measured): the items of a list that fails after its first ``len(prefix)`` items. Reading an item inside
    the prefix works; enumerating past it (List.Count, Json, a whole-list read) raises the error."""

    __slots__ = ("prefix", "err")

    def __init__(self, prefix: tuple, err: MError):
        self.prefix = prefix
        self.err = err

    def __len__(self) -> int:
        return len(self.prefix)

    def __iter__(self):
        yield from self.prefix
        raise self.err

    def exhaust(self) -> None:
        for _ in self:
            pass

    def __getitem__(self, key):
        if isinstance(key, slice):
            if key.stop is not None and 0 <= key.stop <= len(self.prefix) and (key.start or 0) >= 0:
                return self.prefix[key]
            raise self.err
        if 0 <= key < len(self.prefix):
            return self.prefix[key]
        raise self.err


class _DeferredErrorList(V.List):
    """FIX28c (measured): a list that is an error only when it is read. try does not catch it at the call; a read of
    its items past the prefix raises the error."""

    def __init__(self, items: _DeferredItems):
        object.__setattr__(self, "items", items)
        object.__setattr__(self, "meta", None)
        object.__setattr__(self, "literal", False)
        object.__setattr__(self, "item_kind", None)


def joined_items(a, b):
    """FIX28e: the items of ``a & b``. A deferred side keeps its readable prefix and its error: the joined list fails
    when its enumeration reaches the failing tail (the first failing side wins)."""
    if isinstance(a, _DeferredItems):
        return _DeferredItems(a.prefix, a.err)
    if isinstance(b, _DeferredItems):
        return _DeferredItems(tuple(a) + b.prefix, b.err)
    return a + b


def _deferred_value(prefix: tuple, err: MError) -> MValue:
    return _DeferredErrorList(_DeferredItems(tuple(prefix), err))


def _remove_range(lst: MValue, index: MValue, count: MValue) -> MValue:
    """FIX28c: index < 0 is the index message; count < 0 the count message (index first); a range past the end is
    the 'not enough elements' Expression.Error (raised at the call, as Power BI raises it when the list is read)."""
    items = _items(lst)
    start = _whole(index)
    length = 1 if isinstance(count, V.Null) else _whole(count)
    if start < 0:
        raise MError("Expression.Error", "The index cannot be negative.", fmt="The index cannot be negative.")
    if length < 0:
        raise MError("Expression.Error", "The 'count' argument is out of range.",
                     fmt="The 'count' argument is out of range.")
    if start > len(items) or start + length > len(items):
        return _deferred_value(tuple(items[:start]), _not_enough_elements())
    return V.List(tuple(items[:start] + items[start + length:]))


def _insert_range(lst: MValue, index: MValue, values: MValue) -> MValue:
    items = _items(lst)
    start = _whole(index)
    if start < 0:
        raise MError("Expression.Error", "The index cannot be negative.", fmt="The index cannot be negative.")
    if start > len(items):
        return _deferred_value(tuple(items), _not_enough_elements())
    return V.List(tuple(items[:start] + _items(values) + items[start:]))


def _replace_range(lst: MValue, index: MValue, count: MValue, replacement: MValue) -> MValue:
    items = _items(lst)
    start = _whole(index)
    length = _whole(count)
    if start < 0 or length < 0:
        raise _unsupported("List.ReplaceRange with a negative argument")
    if start > len(items) or start + length > len(items):
        return V.List((_deferred(_range_position_error()),))
    return V.List(tuple(items[:start] + _items(replacement) + items[start + length:]))


# ---- sorting and extremes ---------------------------------------------------------

def _sort_list(lst: MValue, criteria: MValue) -> MValue:
    # FIX38 (measured, saved answers L-z052, L-z131): the sorted list has its count without reading any item (Count
    # of Sort({1, error, 3}) is 3); the items are sorted once, when the first one is read
    raws = _items(lst)
    sorted_once: list = []
    try:
        sorted_once.append(_sort(raws, criteria))  # sorted now when it can be; the items read later are the same
    except MError:
        # FIX34 refusal (a list or record beside another item) stays eager, as before round 1: it raises at the sort,
        # so V[HasError] and any try around the sort see it. Any other failure (an error item) waits for the first read.
        if _mixed_containers(raws):
            raise

    def item_at(position: int) -> MValue:
        if not sorted_once:
            sorted_once.append(_sort(raws, criteria))
        return V.force(sorted_once[0][position])

    return V.List(tuple(V.Thunk(lambda p=position: item_at(p)) for position in range(len(raws))))


def _mixed_containers(raws: list) -> bool:
    """True when every item can be read and a list or record sits beside an item of another kind."""
    try:
        kinds = [V.kind_of(V.force(raw)) for raw in raws]
    except MError:
        return False
    containers = [kind in _CONTAINER_KINDS for kind in kinds]
    return any(containers) and not all(containers)


def _refuse_container_item(values: list) -> None:
    """FIX34b (measured), used by Median: a list or record among the non-null items raises the operator error, naming
    the first container item and the first non-null item."""
    present = [value for value in values if not isinstance(value, V.Null)]
    containers = [value for value in present if V.kind_of(value) in _CONTAINER_KINDS]
    if containers:
        raise V.operator_error("<", containers[0], present[0])


def _refuse_container_for_extreme(values: list, smallest: bool) -> None:
    """FIX35b (measured on 196 Max/Min error rows): a list or record among the non-null items raises the operator error
    naming that first container item and the running best of the non-null items before it (ordered by the sort's kind
    rank, then value). With no earlier non-null item the container's type is named twice."""
    best = None
    for value in values:
        if isinstance(value, V.Null):
            continue
        if V.kind_of(value) in _CONTAINER_KINDS:
            raise V.operator_error("<", value, best if best is not None else value)
        if best is None or ((compare(value, best) < 0) if smallest else (compare(value, best) > 0)):
            best = value


def _min_max(lst: MValue, default: MValue, smallest: bool) -> MValue:
    # FIX37b (measured): items are read in order, so a container before an error item raises the container's error
    best = None
    for raw in _items(lst):
        value = V.force(raw)
        if isinstance(value, V.Null):
            continue
        if V.kind_of(value) in _CONTAINER_KINDS:
            raise V.operator_error("<", value, best if best is not None else value)
        if best is None:
            best = value
        else:
            order = compare(value, best)
            if (order < 0) if smallest else (order > 0):
                best = value
    return default if best is None else best


def _min_of(lst: MValue, default: MValue) -> MValue:
    return _min_max(lst, default, True)


def _max_of(lst: MValue, default: MValue) -> MValue:
    return _min_max(lst, default, False)


def _refuse_mixed_containers(values: list) -> None:
    """FIX34 safety rule: a list or record item beside any other item is never ordered. Power BI errors on most of
    these rows; the engine raises the operator error rather than return a value. Container-only lists keep the old
    behaviour."""
    containers = [value for value in values if V.kind_of(value) in _CONTAINER_KINDS]
    others = [value for value in values if V.kind_of(value) not in _CONTAINER_KINDS]
    if containers and others:  # null counts as an other item: every such list errors, never a value
        first = values[0]
        second = next(value for value in values if (V.kind_of(value) in _CONTAINER_KINDS)
                      != (V.kind_of(first) in _CONTAINER_KINDS))
        raise V.operator_error("<", first, second)


def _median(lst: MValue) -> MValue:
    everything = _values(lst)
    _refuse_container_item(everything)
    values = [value for value in everything if not isinstance(value, V.Null)]
    if not values:
        return V.Null()
    ordered = sorted(values, key=cmp_to_key(compare))
    middle = len(ordered) // 2
    kinds = {V.kind_of(value) for value in values}
    # FIX34/FIX34b (measured): numbers, times, datetimes and durations average; dates, time zones and mixed lists take
    # the lower middle item
    if not (kinds == {"number"} or kinds in ({"time"}, {"datetime"}, {"duration"})):
        return ordered[(len(ordered) - 1) // 2]
    if len(ordered) % 2:
        return ordered[middle]
    return _average([ordered[middle - 1], ordered[middle]])


def _modes_with(lst: MValue, criteria: MValue) -> list:
    index = _Index(criteria)
    for value in _values(lst):
        position = index.find(value)
        if position < 0:
            index.add(value, [value, 1])
        else:
            index.entries[position][1][1] += 1
    groups = [payload for _, payload in index.entries]
    if not groups:
        return []
    best = max(group[1] for group in groups)
    return [group[0] for group in groups if group[1] == best]


def _modes_of(lst: MValue, criteria: MValue) -> MValue:
    return V.List(tuple(_modes_with(lst, criteria)))


def _mode(lst: MValue, criteria: MValue) -> MValue:
    found = _modes_with(lst, criteria)
    return found[-1] if found else V.Null()


def _product(lst: MValue) -> MValue:
    values = [value for value in _values(lst) if not isinstance(value, V.Null)]
    if not values:
        return V.Null()
    _arithmetic("*", values[0], values[0])  # the operator error for a kind that cannot be multiplied
    total = values[0]
    for value in values[1:]:
        total = _arithmetic("*", total, value)
    if not isinstance(total, V.Number):
        raise _unsupported("List.Product of this kind")
    return total


def _average_of(lst: MValue, precision: MValue) -> MValue:
    if not isinstance(precision, V.Null):
        raise _unsupported("List.Average with a precision")
    values = [value for value in _values(lst) if not isinstance(value, V.Null)]
    if not values:
        return V.Null()
    return _average(values)


def _standard_deviation(lst: MValue) -> MValue:
    values = [value for value in _values(lst) if not isinstance(value, V.Null)]
    if not values:
        return V.Null()
    if any(isinstance(value, (V.Date, V.DateTime, V.DateTimeZone, V.Time, V.Duration)) for value in values):
        raise _unsupported("List.StandardDeviation of this kind")  # FIX3a: temporal kinds are not measured
    _average(values)  # the operator error for a kind that cannot be subtracted
    if len(values) == 1:
        return V.Number(0.0)
    if any(not isinstance(value, V.Number) for value in values):
        raise _unsupported("List.StandardDeviation of this kind")
    # Welford's running mean and sum of squares, the order Power BI adds in (measured on 20 fresh lists)
    count = 0
    mean = 0.0
    squares = 0.0
    for value in values:
        count += 1
        step = value.value - mean
        mean += step / count
        squares += step * (value.value - mean)
    return V.Number(math.sqrt(squares / (count - 1)))


def _percentile_mode(options: MValue) -> str:
    if isinstance(options, V.Null):
        return "SqlCont"
    if not isinstance(options, V.Record) or any(name != "PercentileMode" for name in options.names()):
        raise _unsupported("List.Percentile options")
    mode = options.get("PercentileMode")
    if mode == PERCENTILE_MODES["PercentileMode.SqlCont"]:
        return "SqlCont"
    if mode == PERCENTILE_MODES["PercentileMode.ExcelExc"]:
        return "ExcelExc"
    # FIX7 item 3: SqlDisc and ExcelInc are measured by c4_065 (p25_disc = 1, p75_inc = 4.75)
    if mode == PERCENTILE_MODES["PercentileMode.SqlDisc"]:
        return "SqlDisc"
    if mode == PERCENTILE_MODES["PercentileMode.ExcelInc"]:
        return "ExcelInc"
    raise _unsupported("List.Percentile mode")


def _percentile_dates(items: list, percentile: MValue) -> MValue:
    """FIX7 item 3 (c4_065 dates): the default mode interpolates between whole days. FIX7b item 4 (probe P2.5, P2.6):
    a .5-day step between two days gives the day it falls on (Power BI measured Jan 2 for Jan 1.5); other fractions
    of a day are refused."""
    import datetime as _dt
    days = sorted(item.value.toordinal() for item in items)
    count = len(days)

    def at(p: float) -> MValue:
        if not 0.0 <= p <= 1.0:
            raise _unsupported("List.Percentile outside 0 to 1")
        rank = 1 + p * (count - 1)
        low = math.floor(rank) - 1
        high = min(low + 1, count - 1)
        frac = rank - math.floor(rank)
        step = frac * (days[high] - days[low])
        # FIX7c item 2 (probes 7.5, 7.6): Power BI floors the interpolated day offset for every fraction
        return V.Date(_dt.date.fromordinal(days[low] + math.floor(step)))

    if isinstance(percentile, V.List):
        return V.List(tuple(at(_number(V.force(item))) for item in percentile.items))
    return at(_number(percentile))


def _percentile(lst: MValue, percentile: MValue, options: MValue) -> MValue:
    mode = _percentile_mode(options)
    items = []
    for value in _values(lst):
        if isinstance(value, V.Null):
            if mode != "SqlCont":
                raise _unsupported("List.Percentile over this kind of item")
            continue  # FIX7 item 3 (c4_065 nulls, c4_283): the default mode drops nulls
        items.append(value)
    if items and all(isinstance(item, V.Date) for item in items):
        if mode != "SqlCont":
            raise _unsupported("List.Percentile over this kind of item")
        return _percentile_dates(items, percentile)
    values = []
    for value in items:
        if isinstance(value, V.Number):
            values.append(value.value)
        elif V.kind_of(value) in _TIME_KINDS:
            raise _unsupported("List.Percentile over this kind of item")
        else:
            raise MError("Expression.Error", PERCENTILE_MESSAGE)
    if not values:
        if isinstance(percentile, V.List):
            raise _unsupported("List.Percentile of an empty list with a list of percentiles")
        return V.Null()
    ordered = sorted(values)
    count = len(ordered)

    def at(p: float) -> float:
        if not 0.0 <= p <= 1.0:
            raise _unsupported("List.Percentile outside 0 to 1")
        if mode == "SqlDisc":
            index = 0 if p == 0.0 else math.ceil(p * count) - 1
            return ordered[min(max(index, 0), count - 1)]
        if mode in ("SqlCont", "ExcelInc"):
            # FIX7b item 4 (probes P1.9, P1.10, P6.8, P6.9): the rank 1 + p*(n-1) and its fraction, bit for bit
            rank = 1 + p * (count - 1)
            low = math.floor(rank) - 1
            high = min(low + 1, count - 1)
            fraction = rank - math.floor(rank)
            return ordered[low] + fraction * (ordered[high] - ordered[low])
        position = p * (count + 1) - 1
        if position < 0 or position > count - 1:
            raise _unsupported("List.Percentile outside the ExcelExc range")
        low = math.floor(position)
        high = min(low + 1, count - 1)
        fraction = position - low
        return ordered[low] + fraction * (ordered[high] - ordered[low])

    if isinstance(percentile, V.List):
        return V.List(tuple(V.Number(at(_number(V.force(item)))) for item in percentile.items))
    return V.Number(at(_number(percentile)))


def _covariance(first: MValue, second: MValue) -> MValue:
    """Population covariance as Power BI adds it: running means (mean += (v - mean) / i) of the products and of
    each list, then mean(x*y) - mean(x) * mean(y). Nulls are dropped; the two lists are walked in step."""
    xs = _non_null_values(_list(first).items)  # FIX37c (measured): read in step, one item at a time
    ys = _non_null_values(_list(second).items)
    count = 0
    mean_x = mean_y = mean_xy = 0.0
    while True:
        x = next(xs, _END)
        y = next(ys, _END)
        if x is _END and y is _END:
            break
        if x is _END or y is _END:
            raise MError("Expression.Error", NOT_ENOUGH_MESSAGE)
        for value in (x, y):
            if not isinstance(value, V.Number):
                raise V.convert_error(value, V.TypeValue("number"))
        count += 1
        mean_x += (x.value - mean_x) / count
        mean_y += (y.value - mean_y) / count
        mean_xy += (x.value * y.value - mean_xy) / count
    if count == 0:
        return V.Null()
    return V.Number(mean_xy - mean_x * mean_y)


_END = object()


def _non_null_values(items):
    for raw in items:
        value = V.force(raw)
        if not isinstance(value, V.Null):
            yield value


# ---- sequences of dates, times, durations ------------------------------------------

def _series(start: MValue, count: MValue, step: MValue, kind: str) -> MValue:
    total = _whole(count)
    if total < 0:
        raise MError("Expression.Error", COUNT_MESSAGE)
    _bounded(total)
    B.will_items(total)  # LIM1: before the loop builds the dates
    if V.kind_of(start) != kind:
        raise V.convert_error(start, V.TypeValue(kind))
    if V.kind_of(step) != "duration":
        raise V.convert_error(step, V.TypeValue("duration"))
    if kind == "date" and step.ticks % V.TICKS_PER_DAY:
        raise _unsupported("List.Dates with a step that is not whole days")
    out = []
    for i in range(total):
        if kind == "date":
            out.append(V.make_date_from_ticks(V.date_ticks(start.value) + i * step.ticks))
        elif kind == "time":
            out.append(V.Time((start.ticks + i * step.ticks) % V.TICKS_PER_DAY))
        elif kind == "duration":
            out.append(V.make_duration(start.ticks + i * step.ticks))
        else:
            out.append(V.make_datetime(start.ticks + i * step.ticks))
    return V.List(tuple(out))


def _dates(start: MValue, count: MValue, step: MValue) -> MValue:
    return _series(start, count, step, "date")


def _times(start: MValue, count: MValue, step: MValue) -> MValue:
    return _series(start, count, step, "time")


def _durations(start: MValue, count: MValue, step: MValue) -> MValue:
    return _series(start, count, step, "duration")


def _date_times(start: MValue, count: MValue, step: MValue) -> MValue:
    return _series(start, count, step, "datetime")


def _datetime_zones(start: MValue, count: MValue, step: MValue) -> MValue:
    if not isinstance(count, V.Number):
        raise V.convert_error(count, V.TypeValue("number"))
    x = count.value
    if math.isnan(x) or math.isinf(x):
        raise _unsupported("List argument that is not finite")
    if -1 < x < 0:
        raise _unsupported("List.DateTimeZones count in (-1, 0)")
    if x <= -1:
        raise MError("Expression.Error", COUNT_MESSAGE)
    total = int(math.ceil(x))
    _bounded(total)
    B.will_items(total)  # LIM1: before the loop builds the values
    if not isinstance(start, V.DateTimeZone):
        raise V.convert_error(start, V.TypeValue("datetimezone"))
    if not isinstance(step, V.Duration):
        raise V.convert_error(step, V.TypeValue("duration"))
    out = []
    for i in range(total):
        out.append(V.make_datetimezone(start.ticks + i * step.ticks, start.offset_minutes))
    return V.List(tuple(out))


def _value_is(value: MValue, type_value: MValue) -> MValue:
    if not isinstance(type_value, V.TypeValue):
        raise V.convert_error(type_value, V.TypeValue("type"))
    return V.Logical(V.is_type(value, type_value))


PERCENTILE_MODES = {
    "PercentileMode.SqlCont": V.Number(0.0),
    "PercentileMode.SqlDisc": V.Number(1.0),
    "PercentileMode.ExcelInc": V.Number(2.0),
    "PercentileMode.ExcelExc": V.Number(3.0),
}


def _is_nan(value: MValue) -> bool:
    return isinstance(value, V.Number) and value.value != value.value


def _union(lists: MValue, criteria: MValue) -> MValue:
    """List.Union (FIX28, Power BI order, 11 measured cases): the first list is kept item by item. For each following
    list, an item is kept when its 0-based occurrence index among the equal items of THAT list is below the surplus
    (the count in that list minus the count the result already holds); so the kept items are the first occurrences in
    that list, at their own positions. Each value's count in the result becomes the largest of its counts."""
    result_index = _Index(criteria)  # value -> [count in the result so far]
    out: list = []
    for group in _values(lists):
        raws = list(_list(group).items)
        values = [V.force(raw) for raw in raws]
        local = _Index(criteria)  # the equal-value classes of this list: payload [count in this list]
        classes = []
        for value in values:
            position = local.find(value)
            if position < 0:
                position = local.add(value, [0])
            local.entries[position][1][0] += 1
            classes.append(position)
        have = []  # the count each class already has in the result
        for value, _payload in local.entries:
            q = result_index.find(value)
            have.append(result_index.entries[q][1][0] if q >= 0 else 0)
        seen = [0] * len(local.entries)
        for raw, value, position in zip(raws, values, classes):
            occurrence = seen[position]
            seen[position] += 1
            total = local.entries[position][1][0]
            if _is_nan(value):  # FIX28e-3: a NaN item is in no List.Union result (measured: {{NaN},{NaN}} gives 0)
                continue
            if occurrence < total - have[position]:
                out.append(raw)
        for position, (value, payload) in enumerate(local.entries):
            total = payload[0]
            if total > have[position]:
                q = result_index.find(value)
                if q >= 0:
                    result_index.entries[q][1][0] = total
                else:
                    result_index.add(value, [total])
    return V.List(tuple(out))


class _NetRandom:
    MBIG = 2147483647
    MSEED = 161803398
    MZ = 0

    def __init__(self, seed: int):
        self.SeedArray = [0] * 56
        subtraction = abs(self.MBIG if seed == -2147483648 else seed)
        mj = self.MSEED - subtraction
        self.SeedArray[55] = mj
        mk = 1
        for i in range(1, 55):
            ii = (21 * i) % 55
            self.SeedArray[ii] = mk
            mk = mj - mk
            if mk < 0:
                mk += self.MBIG
            mj = self.SeedArray[ii]
        for k in range(1, 5):
            for i in range(1, 56):
                self.SeedArray[i] -= self.SeedArray[1 + (i + 30) % 55]
                if self.SeedArray[i] < 0:
                    self.SeedArray[i] += self.MBIG
        self.inext = 0
        self.inextp = 21

    def InternalSample(self) -> int:
        locINext = self.inext + 1
        locINextp = self.inextp + 1
        if locINext >= 56:
            locINext = 1
        if locINextp >= 56:
            locINextp = 1
        retVal = self.SeedArray[locINext] - self.SeedArray[locINextp]
        if retVal == self.MBIG:
            retVal -= 1
        if retVal < 0:
            retVal += self.MBIG
        self.SeedArray[locINext] = retVal
        self.inext = locINext
        self.inextp = locINextp
        return retVal

    def Sample(self) -> float:
        return self.InternalSample() * (1.0 / self.MBIG)


def _list_random(count: MValue, seed: MValue = V.Null()) -> MValue:
    if not isinstance(count, V.Number):
        raise V.convert_error(count, V.TypeValue("number"))
    cx = count.value
    if math.isnan(cx) or math.isinf(cx) or cx != math.floor(cx):
        raise V.generic_error("The number is out of range of a 32 bit integer value.")
    c = int(cx)
    if c < 0:
        raise V.generic_error("The 'count' argument is out of range.")
    if not isinstance(seed, V.Null):
        if not isinstance(seed, V.Number):
            raise V.convert_error(seed, V.TypeValue("number"))
        sx = seed.value
        if math.isnan(sx) or math.isinf(sx) or sx != math.floor(sx):
            raise _unsupported("List.Random seed that is not a whole number")
        if sx < -2147483648 or sx > 2147483647:
            raise _unsupported("List.Random seed outside 32-bit integer range")
    if c == 0:
        return V.List(())
    c = _bounded(c)
    B.will_items(c)  # LIM1: before the numbers are built
    if not isinstance(seed, V.Null):
        gen = _NetRandom(int(seed.value))
        return V.List(tuple(V.Number(gen.Sample()) for _ in range(c)))
    import random
    V.note_volatile_call()  # FB3: an unseeded draw differs between runs (a seeded one is repeatable)
    return V.List(tuple(V.Number(random.random()) for _ in range(c)))


# ---- registration -----------------------------------------------------------------

LIST_GLOBALS: dict = {
    "Order.Ascending": V.Number(0.0),
    "Order.Descending": V.Number(1.0),
    **PERCENTILE_MODES,
    "Replacer.ReplaceValue": _native((("value", False), ("old", False), ("new", False)), _replace_value),
    "Replacer.ReplaceText": _native((("value", False), ("old", False), ("new", False)), _replace_text),
    "List.Type": V.TypeValue("list"),
    "Value.Is": _native((("value", False), ("type", False)), _value_is),
    "List.Count": _native((("list", False),), _count),
    "List.NonNullCount": _native((("list", False),), _non_null_count),
    "List.IsEmpty": _native((("list", False),), _is_empty),
    "List.First": _native((("list", False), ("default", True)), _first),
    "List.Last": _native((("list", False), ("default", True)), _last),
    "List.Single": _native((("list", False),), _single),
    "List.SingleOrDefault": _native((("list", False), ("default", True)), _single_or_default),
    "List.Reverse": _native((("list", False),), _reverse),
    "List.Positions": _native((("list", False),), _positions),
    "List.Buffer": _native((("list", False),), _buffer),
    "List.Random": _native((("count", False), ("seed", True)), _list_random),
    "List.RemoveNulls": _native((("list", False),), _remove_nulls),
    "List.Numbers": _native((("start", False), ("count", False), ("increment", True)), _numbers),
    "List.Union": _native((("lists", False), ("equationCriteria", True)), _union),
    "List.Distinct": _native((("list", False), ("equationCriteria", True)), _distinct),
    "List.IsDistinct": _native((("list", False), ("equationCriteria", True)), _is_distinct),
    "List.Contains": _native((("list", False), ("value", False), ("equationCriteria", True)), _contains),
    "List.ContainsAll": _native((("list", False), ("values", False), ("equationCriteria", True)), _contains_all),
    "List.ContainsAny": _native((("list", False), ("values", False), ("equationCriteria", True)), _contains_any),
    "List.PositionOf": _native((("list", False), ("value", False), ("occurrence", True),
                                ("equationCriteria", True)), _position_of),
    "List.PositionOfAny": _native((("list", False), ("values", False), ("occurrence", True),
                                   ("equationCriteria", True)), _position_of_any),
    "List.FindText": _native((("list", False), ("text", False)), _find_text),
    "List.Intersect": _native((("lists", False), ("equationCriteria", True)), _intersect),
    "List.Difference": _native((("list1", False), ("list2", False), ("equationCriteria", True)), _difference),
    "List.RemoveItems": _native((("list1", False), ("list2", False)),
                                lambda first, second: _remove_items(first, second, V.Null())),
    "List.RemoveMatchingItems": _native((("list1", False), ("list2", False), ("equationCriteria", True)),
                                        _remove_items),
    "List.ReplaceMatchingItems": _native((("list", False), ("replacements", False),
                                          ("equationCriteria", True)), _replace_matching),
    "List.ReplaceValue": _native((("list", False), ("oldValue", False), ("newValue", False),
                                  ("replacer", False)), _replace_with_replacer),
    "List.Select": _native((("list", False), ("selection", False)), _select),
    "List.Transform": _native((("list", False), ("transform", False)), _transform),
    "List.TransformMany": _native((("list", False), ("collectionTransform", False),
                                   ("resultSelector", False)), _transform_many),
    "List.Accumulate": _native((("list", False), ("seed", False), ("accumulator", False)), _accumulate),
    "List.Generate": _native((("initial", False), ("condition", False), ("next", False),
                              ("selector", True)), _generate),
    "List.AllTrue": _native((("list", False),), _all_true),
    "List.AnyTrue": _native((("list", False),), _any_true),
    "List.MatchesAll": _native((("list", False), ("condition", False)), _matches_all),
    "List.MatchesAny": _native((("list", False), ("condition", False)), _matches_any),
    "List.Zip": _native((("lists", False),), _zip),
    "List.Combine": _native((("lists", False),), _combine),
    "List.Split": _native((("list", False), ("pageSize", False)), _split),
    "List.Repeat": _native((("list", False), ("count", False)), _repeat),
    "List.Range": _native((("list", False), ("offset", False), ("count", True)), _range),
    "List.Alternate": _native((("list", False), ("count", False), ("skip", True), ("offset", True)), _alternate),
    "List.Skip": _native((("list", False), ("countOrCondition", True)), _drop_front),
    "List.RemoveFirstN": _native((("list", False), ("countOrCondition", True)), _drop_front),
    "List.FirstN": _native((("list", False), ("countOrCondition", False)), _first_n),
    "List.LastN": _native((("list", False), ("countOrCondition", True)), _last_n),
    "List.RemoveLastN": _native((("list", False), ("countOrCondition", True)), _remove_last_n),
    "List.MaxN": _native((("list", False), ("countOrCondition", False), ("comparisonCriteria", True),
                          ("culture", True)),
                         V.refuse_given_optionals(_max_n, 2, "List.MaxN comparisonCriteria or culture argument")),
    "List.MinN": _native((("list", False), ("countOrCondition", False), ("comparisonCriteria", True),
                          ("culture", True)),
                         V.refuse_given_optionals(_min_n, 2, "List.MinN comparisonCriteria or culture argument")),
    "List.RemoveRange": _native((("list", False), ("index", False), ("count", True)), _remove_range),
    "List.InsertRange": _native((("list", False), ("index", False), ("values", False)), _insert_range),
    "List.ReplaceRange": _native((("list", False), ("index", False), ("count", False),
                                  ("replaceWith", False)), _replace_range),
    "List.Sort": _native((("list", False), ("comparisonCriteria", True)), _sort_list),
    "List.Min": _native((("list", False), ("default", True), ("comparisonCriteria", True), ("culture", True)),
                        V.refuse_given_optionals(_min_of, 2, "List.Min comparisonCriteria or culture argument")),
    "List.Max": _native((("list", False), ("default", True), ("comparisonCriteria", True), ("culture", True)),
                        V.refuse_given_optionals(_max_of, 2, "List.Max comparisonCriteria or culture argument")),
    "List.Median": _native((("list", False), ("comparisonCriteria", True)),
                           V.refuse_given_optionals(_median, 1, "List.Median comparisonCriteria argument")),
    "List.Mode": _native((("list", False), ("equationCriteria", True)), _mode),
    "List.Modes": _native((("list", False), ("equationCriteria", True)), _modes_of),
    "List.Average": _native((("list", False), ("precision", True)), _average_of),
    "List.Product": _native((("list", False), ("precision", True)),
                            V.refuse_given_optionals(_product, 1, "List.Product precision argument")),
    "List.StandardDeviation": _native((("list", False),), _standard_deviation),
    "List.Percentile": _native((("list", False), ("percentile", False), ("options", True)), _percentile),
    "List.Covariance": _native((("list1", False), ("list2", False)), _covariance),
    "List.Dates": _native((("start", False), ("count", False), ("step", False)), _dates),
    "List.Times": _native((("start", False), ("count", False), ("step", False)), _times),
    "List.Durations": _native((("start", False), ("count", False), ("step", False)), _durations),
    "List.DateTimes": _native((("start", False), ("count", False), ("step", False)), _date_times),
    "List.DateTimeZones": _native((("start", False), ("count", False), ("step", False)), _datetime_zones),
}
