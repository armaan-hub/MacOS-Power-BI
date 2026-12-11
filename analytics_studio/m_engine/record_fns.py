"""Power Query ``Record.*`` functions, the MissingField enumeration, ``#table``, ``Record.Type`` and ``Type.RecordFields``
(Task 105, m-record-95). ``#table`` is not defined here yet (see the report: a table literal would make an
existing text test answer a value where it asserts ERR).

Every answer is computed from the arguments. Measured messages are copied from the spec; a message pattern is
generalised only where the spec shows the pattern (a missing field, an existing field, a conversion to Record, a
count mismatch). A case whose answer is not measured raises ``_unsupported``: an explicit ERR, never a guessed value.

Fields keep their order. Field values stay lazy (a Thunk) except where the answer is a list of values or a table of
values: there a field that fails is refused, since its Power BI answer is not measured.
"""

from __future__ import annotations

from typing import Optional

from . import values as V
from .values import MError, MValue

MISSING_ERROR, MISSING_IGNORE, MISSING_USE_NULL = 0, 1, 2  # MissingField.Error, MissingField.Ignore, MissingField.UseNull


# ---- helpers ----------------------------------------------------------------

def _native(params: tuple, fn) -> V.Function:
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


def _unsupported(what: str) -> MError:
    """Not a Power BI answer this engine has measured: an explicit ERR, never a guessed value."""
    return V.generic_error(f"The {what} is not supported by this engine yet.")


def _record(value: MValue) -> V.Record:
    if isinstance(value, V.Record):
        return value
    raise V.convert_error(value, V.TypeValue("record"))


def _whole(value: MValue, what: str) -> V.Record:
    """A record read as a whole (every field). #shared lacks the Power BI library names, so a Record function that reads
    all of it notes an engine gap here (the whole-record answer would differ); a plain record notes nothing."""
    rec = _record(value)
    rec.read_all(what)
    return rec


def _text(value: MValue) -> str:
    if isinstance(value, V.Text):
        return value.value
    raise V.convert_error(value, V.TypeValue("text"))


def _list(value: MValue) -> tuple:
    if isinstance(value, V.List):
        return tuple(V.force(item) for item in value.items)
    raise V.convert_error(value, V.TypeValue("list"))


def _missing(name: str, record: Optional[V.Record] = None) -> MError:
    return MError("Expression.Error", f"The field '{name}' of the record wasn't found.", detail=record,
                  fmt="The field '#{0}' of the record wasn't found.", params=(V.Text(name),), code="10071")


def _exists(name: str) -> MError:
    return MError("Expression.Error", f"The field '{name}' already exists in the record.",
                  fmt="The field '#{0}' already exists in the record.", params=(V.Text(name),))


def _names(selector: MValue) -> list:
    """A FieldsSelector: one field name, or a list of field names (FIX30: any other item is the FieldsSelector error)."""
    if isinstance(selector, V.Text):
        return [selector.value]
    if isinstance(selector, V.List):
        names = []
        for item in _list(selector):
            if not isinstance(item, V.Text):
                raise MError("Expression.Error", "We expected a FieldsSelector value.")
            names.append(item.value)
        return names
    raise MError("Expression.Error", "We expected a FieldsSelector value.")


def _no_repeats(names: list, what: str = "") -> None:
    """FIX30 (measured): a name given twice is "already exists", in every MissingField mode, before any missing check."""
    seen = set()
    for name in names:
        if name in seen:
            raise _exists(name)
        seen.add(name)


def _missing_option(value: MValue) -> int:
    """A MissingField value; the default (an omitted argument arrives as null) is MissingField.Error. FIX30: the numbers
    0, 1 and 2 (also 2.0, 1e0) are the three modes; any other number is Power BI's enumeration error."""
    if isinstance(value, V.Null):
        return MISSING_ERROR
    if isinstance(value, V.Number):
        if value.value in (0.0, 1.0, 2.0):
            return int(value.value)
        message = ("The value for a 'MissingField.Type' enumeration was not one of the allowed values: "
                   "'MissingField.Error, MissingField.Ignore, MissingField.UseNull'.")
        raise MError("Expression.Error", message, fmt=message)
    raise V.convert_error(value, V.TypeValue("number"))


def _raw(record: V.Record, name: str):
    """The field's stored item (value or Thunk), not forced."""
    for field_name, item in record.fields:
        if field_name == name:
            return item
    raise KeyError(name)


def _forced_values(record: V.Record) -> tuple:
    """Every field value forced. A field that fails has no measured list answer, so it is refused."""
    out = []
    for name, item in record.fields:
        try:
            out.append(V.force(item))
        except MError:
            raise _unsupported(f"list of the values of a record with a failing field ('{name}')")
    return tuple(out)


# ---- inspection -------------------------------------------------------------

def _has_fields(record: MValue, selector: MValue) -> MValue:
    rec = _record(record)
    names = _names(selector)
    seen = set()
    for name in names:
        if name in seen:
            raise _exists(name)
        seen.add(name)
    return V.Logical(all(rec.has(name) for name in names))


def _field(record: MValue, name: MValue) -> MValue:
    rec = _record(record)
    key = _text(name)
    if not rec.has(key):
        raise _missing(key, rec)
    return rec.get(key)


def _field_or_default(record: MValue, name: MValue, default: MValue) -> MValue:
    if isinstance(record, V.Null):  # FIX5 measured: a null record gives the default (Power BI answer c4_096)
        _text(name)
        return default
    rec = _record(record)
    key = _text(name)
    if rec.has(key):
        return rec.get(key)
    return default


def _field_names(record: MValue) -> MValue:
    rec = _whole(record, "Record.FieldNames")
    return V.List(tuple(V.Text(name) for name in rec.names()))


def _field_values(record: MValue, what: str = "Record.FieldValues") -> MValue:
    rec = _whole(record, what)
    # FIX37 (measured): the items stay lazy; a failing field is raised only when its item is read
    return V.List(tuple(item for _, item in rec.fields))


def _field_count(record: MValue) -> MValue:
    return V.Number(float(len(_whole(record, "Record.FieldCount").fields)))


def _to_table(record: MValue) -> MValue:
    rec = _whole(record, "Record.ToTable")
    values = _forced_values(rec)
    rows = tuple((V.Text(name), value) for name, value in zip(rec.names(), values))
    return V.Table((("Name", "text"), ("Value", "any")), rows)


# ---- construction -----------------------------------------------------------

def _add_field(record: MValue, name: MValue, value: MValue, delayed: MValue) -> MValue:
    """FIX30: the delayed argument is checked first (a logical, or null for false), then with delayed true the value
    must be a function; only then the name is checked against the record."""
    rec = _whole(record, "Record.AddField")
    key = _text(name)
    if isinstance(delayed, V.Null):
        is_delayed = False
    elif isinstance(delayed, V.Logical):
        is_delayed = delayed.value
    else:
        raise V.convert_error(delayed, V.TypeValue("logical"))
    if is_delayed and not isinstance(value, V.Function):
        raise V.convert_error(value, V.TypeValue("function"))
    if rec.has(key):
        raise _exists(key)
    if not is_delayed:
        item = value
    else:
        from .evaluator import apply_function  # local import: the evaluator imports this module

        item = V.Thunk(lambda: apply_function(value, []))
    return V.Record(rec.fields + ((key, item),))


def _combine(records: MValue) -> MValue:
    order: list = []
    items: dict = {}
    for item in _list(records):
        rec = _whole(item, "Record.Combine")
        for name, field_item in rec.fields:
            if name not in items:
                order.append(name)
            items[name] = field_item
    return V.Record(tuple((name, items[name]) for name in order))


def _from_list_typed(values: MValue, keys: MValue) -> MValue:
    """FIX6 item 8 (saved answer c4_099 type_conv): Record.FromList({"1"}, type [n = number])[n] is the text "1":
    the value is not converted. Only that one-field, number-typed, text-valued shape is measured; others are refused."""
    items = _list(values)
    fields = keys.fields or ()
    # FIX6b S2: only a plain `type [n = number]` (not Int64.Type, Currency.Type, Percentage.Type, nullable, optional
    # or open) is measured; every other record type refuses.
    if len(items) == 1 and len(fields) == 1 and not keys.nullable and not keys.open_record and keys.label is None:
        name, field_type = fields[0][0], fields[0][1]
        optional = fields[0][2] if len(fields[0]) > 2 else False
        plain_number = (field_type.name == "number" and not field_type.nullable and field_type.label is None
                        and not field_type.open_record and not optional)
        value = V.force(items[0])
        if plain_number and isinstance(value, V.Text):
            return V.Record(((name, value),))
    raise _unsupported("Record.FromList with a record type")


def _from_list(values: MValue, keys: MValue, converter: MValue) -> MValue:
    """FIX30 (measured): the field names are checked first (text, no repeats); then a list of names forces the values
    (an error item is raised) and compares the count. A record type gives its declared field names; its count is
    compared first and its values stay lazy and unconverted. An empty name list gives the empty record."""
    if not isinstance(converter, V.Null):
        raise _unsupported("FromList with a field converter")
    if isinstance(keys, V.TypeValue):
        if keys.name != "record":
            raise MError("Expression.Error", "We cannot convert Type to Record type.")
        names = [name for name, *_ in keys.fields] if keys.fields is not None else []
        raw = _list_items(values)
        _count_check(names, raw)
        return V.Record(tuple(zip(names, raw)))  # the values are not converted and not forced
    names = [_text(key) for key in _list(keys)]
    _no_repeats(names)
    if not names:
        _forced_items(values)
        return V.Record(())
    value_items = _forced_items(values)  # measured: an error item is raised before the count is compared
    _count_check(names, value_items)
    return V.Record(tuple(zip(names, value_items)))


def _list_items(values: MValue) -> tuple:
    if isinstance(values, V.List):
        return tuple(values.items)
    raise V.convert_error(values, V.TypeValue("list"))


def _forced_items(values: MValue) -> tuple:
    return tuple(V.force(item) for item in _list_items(values))


def _count_check(names: list, values: list) -> None:
    if len(names) != len(values):
        raise MError("Expression.Error",
                     f"{len(names)} keys were specified, but {len(values)} values were provided.")


def _from_table(table: MValue, default: MValue) -> MValue:
    if not isinstance(default, V.Null):
        raise _unsupported("FromTable with a default value")
    if not isinstance(table, V.Table):
        raise V.convert_error(table, V.TypeValue("table"))
    columns = [name for name, _ in table.columns]
    for needed in ("Name", "Value"):
        if needed not in columns:
            if table.rows:
                raise _missing(needed)
            raise _unsupported("FromTable of a table without a Name or Value column")
    name_at, value_at = columns.index("Name"), columns.index("Value")
    seen = set()
    fields = []
    for row in table.rows:
        name = _text(V.force(row[name_at]))
        if name in seen:
            raise _exists(name)
        seen.add(name)
        fields.append((name, row[value_at]))
    return V.Record(tuple(fields))


# ---- selection and reshaping -------------------------------------------------

def _select_fields(record: MValue, selector: MValue, missing: MValue) -> MValue:
    rec = _record(record)
    names = _names(selector)
    _no_repeats(names)
    mode = _missing_option(missing)
    fields = []
    for name in names:
        if rec.has(name):
            fields.append((name, _raw(rec, name)))
        elif mode == MISSING_ERROR:
            raise _missing(name, rec)
        elif mode == MISSING_USE_NULL:
            fields.append((name, V.Null()))
    return V.Record(tuple(fields))


def _remove_fields(record: MValue, selector: MValue, missing: MValue) -> MValue:
    """UseNull is Ignore here (measured): a missing name is simply not removed, and nothing is added."""
    rec = _whole(record, "Record.RemoveFields")
    names = _names(selector)
    _no_repeats(names)
    mode = _missing_option(missing)
    for name in names:
        if not rec.has(name) and mode == MISSING_ERROR:
            raise _missing(name, rec)
    removed = set(names)
    return V.Record(tuple((name, item) for name, item in rec.fields if name not in removed))


def _reorder_fields(record: MValue, selector: MValue, missing: MValue) -> MValue:
    """FIX30 (measured, position-slot model): the record's fields, then the missing listed names appended in the listed
    order, are the slots. The listed names take, in the listed order, the slots they occupy sorted by slot position;
    every other slot keeps its field. Ignore drops the appended (missing) slots; UseNull keeps them as null fields;
    Error raises the missing error (the first missing name in the listed order)."""
    rec = _whole(record, "Record.ReorderFields")
    names = [_text(item) for item in _list(selector)]
    _no_repeats(names)
    mode = _missing_option(missing)
    listed_missing = [name for name in names if not rec.has(name)]
    if mode == MISSING_ERROR and listed_missing:
        raise _missing(listed_missing[0], rec)
    slots = [(name, _raw(rec, name), False) for name, _ in rec.fields]
    slots += [(name, V.Null(), True) for name in listed_missing]
    index_of = {name: index for index, (name, _, _) in enumerate(slots)}
    occupied = sorted(index_of[name] for name in names)
    placed = list(slots)
    for position, name in zip(occupied, names):
        index = index_of[name]
        placed[position] = slots[index]
    if mode == MISSING_IGNORE:
        return V.Record(tuple((name, item) for name, item, phantom in placed if not phantom))
    return V.Record(tuple((name, item) for name, item, _ in placed))


def _rename_pairs(renames: MValue) -> list:
    """A list of pairs {old, new} of text, or one pair {old, new} given flat. Any other shape is the RenameOperations
    error (FIX30); a value that is not a list is the convert-to-List error."""
    items = _list(renames)
    if items and all(isinstance(item, V.Text) for item in items):
        if len(items) != 2:
            raise MError("Expression.Error", "We expected a RenameOperations value.")
        return [(items[0].value, items[1].value)]
    pairs = []
    for item in items:
        if not (isinstance(item, V.List) and len(item.items) == 2):
            raise MError("Expression.Error", "We expected a RenameOperations value.")
        old, new = (V.force(part) for part in item.items)
        if not (isinstance(old, V.Text) and isinstance(new, V.Text)):
            raise MError("Expression.Error", "We expected a RenameOperations value.")
        pairs.append((old.value, new.value))
    return pairs


def _rename_fields(record: MValue, renames: MValue, missing: MValue) -> MValue:
    """FIX30 (measured): every pair is judged against the ORIGINAL record. A missing old name: Error raises, Ignore skips
    the pair, UseNull appends a field with the new name and null (in pair order). A new name that collides with an
    untouched field or with another new name (of a pair that takes part) is "already exists"."""
    rec = _whole(record, "Record.RenameFields")
    pairs = _rename_pairs(renames)
    _no_repeats([old for old, _ in pairs])
    mode = _missing_option(missing)
    present = [(old, new) for old, new in pairs if rec.has(old)]
    absent = [(old, new) for old, new in pairs if not rec.has(old)]
    taking_part = list(present)
    if mode == MISSING_USE_NULL:
        taking_part += absent
    renamed_olds = {old for old, _ in present}
    untouched = {name for name in rec.names() if name not in renamed_olds}
    seen_news = set()
    for _, new in taking_part:
        if new in untouched or new in seen_news:
            raise _exists(new)
        seen_news.add(new)
    if mode == MISSING_ERROR and absent:  # FIX31: the collisions of the present pairs are reported before a missing name
        raise _missing(absent[0][0], rec)
    renamed = dict(present)
    out = [(renamed.get(name, name), item) for name, item in rec.fields]
    if mode == MISSING_USE_NULL:
        out += [(new, V.Null()) for _, new in absent]
    return V.Record(tuple(out))


def _transform_pairs(transforms: MValue) -> list:
    """A list of pairs {name, function}, or one pair {name, function} given flat (any function). Any other shape is the
    TransformOperations error (FIX30); a value that is not a list is the convert-to-List error."""
    items = _list(transforms)
    if len(items) == 2 and isinstance(items[0], V.Text) and isinstance(items[1], V.Function):
        return [(items[0].value, items[1])]
    pairs = []
    for item in items:
        if not (isinstance(item, V.List) and len(item.items) == 2):
            raise MError("Expression.Error", "Expected a TransformOperations value.")
        name, fn = (V.force(part) for part in item.items)
        if not (isinstance(name, V.Text) and isinstance(fn, V.Function)):
            raise MError("Expression.Error", "Expected a TransformOperations value.")
        pairs.append((name.value, fn))
    return pairs


def _transform_fields(record: MValue, transforms: MValue, missing: MValue) -> MValue:
    """The transforms run lazily: a field whose transform fails shows only when it is read. FIX30: UseNull appends, for
    each missing name in the order of the operations, a field whose value is the function applied to null."""
    from .evaluator import apply_function  # local import: the evaluator imports this module

    rec = _whole(record, "Record.TransformFields")
    pairs = _transform_pairs(transforms)
    _no_repeats([name for name, _ in pairs])
    mode = _missing_option(missing)
    chosen = {}
    absent = []
    for name, fn in pairs:
        if rec.has(name):
            chosen[name] = fn
        elif mode == MISSING_ERROR:
            raise _missing(name, rec)
        elif mode == MISSING_USE_NULL:
            absent.append((name, fn))
    fields = []
    for name, item in rec.fields:
        if name in chosen:
            fn = chosen[name]
            fields.append((name, V.Thunk(lambda item=item, fn=fn: apply_function(fn, [item]))))
        else:
            fields.append((name, item))
    for name, fn in absent:
        fields.append((name, V.Thunk(lambda fn=fn: apply_function(fn, [V.Null()]))))
    return V.Record(tuple(fields))


# ---- types ------------------------------------------------------------------

def _type_record_fields(type_value: MValue) -> MValue:
    if not isinstance(type_value, V.TypeValue):
        raise V.convert_error(type_value, V.TypeValue("type"))
    if type_value.raw_fields is not None:
        return type_value.raw_fields  # Type.ForRecord: the field record as it was given
    if type_value.fields is None:
        if type_value.name == "record":
            return V.Record(())
        if type_value.name == "table":
            raise _unsupported("Type.RecordFields of a table type")
        raise V.generic_error("We cannot convert Type to Record type.")
    return V.Record(tuple(
        (name, V.Record((("Type", field_type), ("Optional", V.Logical(optional)))))
        for name, field_type, optional in type_value.fields))


RECORD_GLOBALS: dict = {
    "Record.AddField": _native((("record", False), ("fieldName", False), ("value", False), ("delayed", True)),
                               _add_field),
    "Record.Combine": _native((("records", False),), _combine),
    "Record.Field": _native((("record", False), ("field", False)), _field),
    "Record.FieldCount": _native((("record", False),), _field_count),
    "Record.FieldNames": _native((("record", False),), _field_names),
    "Record.FieldOrDefault": _native((("record", False), ("field", False), ("defaultValue", True)),
                                     _field_or_default),
    "Record.FieldValues": _native((("record", False),), _field_values),
    "Record.FromList": _native((("list", False), ("fields", False)),
                               lambda values, keys: _from_list(values, keys, V.Null())),
    "Record.FromTable": _native((("table", False),), lambda table: _from_table(table, V.Null())),
    "Record.HasFields": _native((("record", False), ("fields", False)), _has_fields),
    "Record.RemoveFields": _native((("record", False), ("fields", False), ("missingField", True)), _remove_fields),
    "Record.RenameFields": _native((("record", False), ("renames", False), ("missingField", True)), _rename_fields),
    "Record.ReorderFields": _native((("record", False), ("fieldOrder", False), ("missingField", True)),
                                    _reorder_fields),
    "Record.SelectFields": _native((("record", False), ("fields", False), ("missingField", True)), _select_fields),
    "Record.ToList": _native((("record", False),), lambda record: _field_values(record, "Record.ToList")),
    "Record.ToTable": _native((("record", False),), _to_table),
    "Record.TransformFields": _native((("record", False), ("transformOperations", False), ("missingField", True)),
                                      _transform_fields),
    "Record.Type": V.TypeValue("record"),
    "Type.RecordFields": _native((("type", False),), _type_record_fields),
    "MissingField.Error": V.Number(0.0),
    "MissingField.Ignore": V.Number(1.0),
    "MissingField.UseNull": V.Number(2.0),
}
