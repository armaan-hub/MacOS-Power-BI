"""PARQ1: Parquet.Document and Parquet.Metadata over the file bytes.

Ported from the measured model (corpus2 model_parquet.py, verified against the saved Power BI answers in
tests/pq_parq1_answers.json). The engine never reads the disk: File.Contents hands over the bytes, and pyarrow reads
them from memory. pyarrow is imported lazily; without it the function is an explicit engine gap.

Measured rules implemented here (see the test module for the replayed answers):
  * physical/logical types map to M types (int8 Int8, uint16 Int32, uint32 Int64, uint64 Decimal, float32 Single
    widened to double, float16 fails the read, decimal p<=28 Decimal, p>=29 Number truncated to 28 fractional digits
    while it fits, timestamp naive DateTime, timestamp with zone DateTimeZone at +00:00, time Time, duration Int64,
    list List, struct Record, map Table of Key and Value, null Null).
  * column names kept; the measured duplicate shape 'a','a','A' -> 'a','a2','A' is answered; any other collision
    (a,a2,a -> a,a2,a2; a,a,a2) and a third duplicate are explicit gaps.
  * non-parquet bytes, zero bytes and a footer longer than the file are DataFormat.Error with the measured texts.
  * options: [] / null / MaxDepth / LegacyColumnNameEncoding=false are accepted; the rest is refused with the
    measured texts.

  * time values: 00:00:00 to 24:00:00 inclusive; exactly 24:00:00 wraps to 00:00:00; any value below 0 or above
    24:00:00 is an explicit gap (the wrap beyond 24 hours is a guess).
  * float16 anywhere in the schema (also nested) fails the whole read with the measured error.
  * duration nested in list/struct/map is an explicit gap (the nested Int64 storage is not measured).
  * a read whose cells (rows x columns) exceed MAX_CELLS, or whose bytes exceed MAX_BYTES, is an explicit gap.

Explicit gaps (never a guessed value): the shapes above, Parquet.Metadata of a valid file (its field values are not
verified). Table.Schema of a Parquet.Document table gives the native schema rows (ParquetTable.schema_rows).
"""

from __future__ import annotations

import base64
import datetime as _dt
import io
import math
import struct
from decimal import Decimal, ROUND_DOWN, localcontext

from . import values as V
from .values import MError

DEC_MAX = 79228162514264337593543950335
_PREFIX = "Parquet.Document: class parquet::ParquetInvalidOrCorruptedFileException (message: 'Invalid: "
_UNIT_NS = {"s": 10 ** 9, "ms": 10 ** 6, "us": 10 ** 3, "ns": 1}
_DATE_EPOCH = _dt.date(1970, 1, 1).toordinal()
_EPOCH_TICKS = V.date_ticks(_dt.date(1970, 1, 1))
_MAX_DAY = 3652058  # 9999-12-31 counted from 0001-01-01
MAX_CELLS = 20_000_000  # rows x columns above this is an explicit gap (checked from the metadata before reading)
MAX_BYTES = 256 * 1024 * 1024


class ParquetTable(V.Table):
    """A table read by Parquet.Document. Its column types are the Power BI native types, which V.Table kinds do not
    carry; the Table.Schema rows are kept on the table (``schema_rows``, set by _parquet_document). A table derived from
    it by any other function is an ordinary V.Table, whose Table.Schema is the generic one."""


def is_parquet_table(table: V.MValue) -> bool:
    return isinstance(table, ParquetTable)


SCHEMA_COLUMNS = (
    ("Name", "text"), ("Position", "number"), ("TypeName", "text"), ("Kind", "text"), ("IsNullable", "logical"),
    ("NumericPrecisionBase", "number"), ("NumericPrecision", "number"), ("NumericScale", "number"),
    ("IsSigned", "logical"), ("DateTimePrecision", "number"), ("MaxLength", "number"),
    ("IsVariableLength", "logical"), ("NativeTypeName", "text"), ("NativeDefaultExpression", "text"),
    ("NativeExpression", "text"), ("Description", "text"), ("IsWritable", "logical"), ("FieldCaption", "text"),
)


def _gap(what: str) -> MError:
    return MError("Expression.Error", f"The {what} function is not supported by this engine yet.")


def _refuse(what: str) -> MError:
    """An explicit engine gap whose text names the shape (the measured wording of the other gaps is unchanged)."""
    return MError("Expression.Error", f"{what} is not supported by this engine yet.")


def _trunc_div(a: int, b: int) -> int:
    q = abs(a) // b
    return q if a >= 0 else -q


def _pyarrow():
    try:
        import pyarrow as pa  # noqa: F401
        import pyarrow.parquet as pq  # noqa: F401
    except ImportError:
        raise MError("Expression.Error",
                     "The Parquet.Document function is not supported by this engine yet: it needs pyarrow.")
    return pa, pq


def _lit(value: V.MValue) -> str:
    if isinstance(value, V.Text):
        return '"%s"' % value.value
    if isinstance(value, V.Logical):
        return "true" if value.value else "false"
    if isinstance(value, V.Number):
        number = value.value
        return str(int(number)) if float(number).is_integer() else str(number)
    return str(getattr(value, "value", ""))


def _convert_detail() -> V.List:
    return V.List((V.Text("Value"), V.Text("Type")))


def _check_options(options: V.MValue | None) -> None:
    """The 2nd argument. Accepted: omitted, null, an empty or known record. Refused: the measured texts."""
    if options is None:
        return
    options = V.force(options)
    if isinstance(options, V.Null):
        return
    if isinstance(options, V.List):
        raise MError("Expression.Error", "We cannot convert a value of type List to type Record.",
                     detail=V.Record((("Value", options), ("Type", V.TypeValue("record")))))
    if not isinstance(options, V.Record):
        raise MError("Expression.Error", f"We cannot convert the value {_lit(options)} to type Record.",
                     detail=_convert_detail())
    for name, item in options.fields:
        value = V.force(item)
        if name == "MaxDepth" and isinstance(value, V.Number):
            continue
        if name == "LegacyColumnNameEncoding" and isinstance(value, V.Logical) and not value.value:
            continue
        if name == "LegacyColumnNameEncoding" and isinstance(value, V.Logical):
            raise MError("Expression.Error",
                         "The option 'LegacyColumnNameEncoding' with value 'true' is no longer supported.")
        raise MError("Expression.Error",
                     f"This function doesn't support the query option '{name}' with value '{_lit(value)}'.")


def _byte_checks(data: bytes) -> None:
    """Measured reads of bytes that are not a parquet file (the texts Power BI gives, from the file's size and magic)."""
    if len(data) == 0:
        raise MError("DataFormat.Error", _PREFIX + "Parquet file size is 0 bytes')")
    if data[-4:] != b"PAR1":
        raise MError("DataFormat.Error", _PREFIX + "Parquet magic bytes not found in footer. "
                     "Either the file is corrupted or this is not a parquet file.')")
    if len(data) >= 8:
        footer = struct.unpack("<I", data[-8:-4])[0]
        if len(data) < footer + 8:
            raise MError("DataFormat.Error", _PREFIX + f"Parquet file size is {len(data)} bytes, smaller than the "
                         f"size reported by footer's ({footer}bytes)')")


def _any_type(pa, t, test) -> bool:
    """True when ``t`` or a type nested in it (list item, struct field, map key or item) passes ``test``."""
    if pa.types.is_dictionary(t):
        t = t.value_type
    if test(t):
        return True
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return _any_type(pa, t.value_type, test)
    if pa.types.is_struct(t):
        return any(_any_type(pa, t[i].type, test) for i in range(t.num_fields))
    if pa.types.is_map(t):
        return _any_type(pa, t.key_type, test) or _any_type(pa, t.item_type, test)
    return False


def _read_table(data: bytes):
    pa, pq = _pyarrow()
    _byte_checks(data)
    if len(data) > MAX_BYTES:
        raise _refuse("Parquet.Document of a file this large")
    try:
        table = pq.ParquetFile(io.BytesIO(data))
        schema = table.schema_arrow
        rows = table.metadata.num_rows
    except Exception:
        raise _gap("Parquet.Document of this file")
    if rows * len(schema) > MAX_CELLS:
        raise _refuse("Parquet.Document of a table this large")
    if any(_any_type(pa, field.type, pa.types.is_float16) for field in schema):
        raise MError("DataFormat.Error", "Parquet.Document: class parquet::ParquetException (message: "
                     "'Metadata contains Thrift LogicalType that is not recognized')")
    counts: dict = {}
    for field in schema:
        counts[field.name] = counts.get(field.name, 0) + 1
    if any(count >= 3 for count in counts.values()):
        raise _refuse("Parquet.Document with a third duplicate column name")
    try:
        full = table.read()
    except Exception:
        raise _gap("Parquet.Document of this file")
    return pa, schema, full


def _unique_names(names: list) -> list:
    seen: dict = {}
    out = []
    for name in names:
        if name in seen:
            seen[name] += 1
            out.append(f"{name}{seen[name]}")
        else:
            seen[name] = 1
            out.append(name)
    return out


def _mkind(pa, t) -> str:
    if pa.types.is_dictionary(t):
        t = t.value_type
    if pa.types.is_boolean(t):
        return "logical"
    if pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_decimal(t) or pa.types.is_duration(t):
        return "number"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "text"
    if pa.types.is_binary(t) or pa.types.is_large_binary(t) or pa.types.is_fixed_size_binary(t):
        return "binary"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_time(t):
        return "time"
    if pa.types.is_timestamp(t):
        return "datetimezone" if t.tz else "datetime"
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return "list"
    if pa.types.is_struct(t):
        return "record"
    if pa.types.is_map(t):
        return "table"
    if pa.types.is_null(t):
        return "null"
    raise _gap("Parquet.Document of this column type")


def _number(value) -> V.Number:
    if isinstance(value, int):
        return V.Number(float(value), exact=str(value))
    return V.Number(float(value))


def _float_cell(value: float) -> V.Number:
    return V.Number(0.0) if value == 0 else V.Number(float(value))


def _decimal_cell(pa, t, value: Decimal) -> V.MValue:
    if t.precision <= 28:
        return V.Number(float(value), exact=format(value, "f"))
    with localcontext() as ctx:
        ctx.prec = 80
        q = value
        if t.scale > 28:
            q = value.quantize(Decimal(1).scaleb(-28), rounding=ROUND_DOWN)
        shown_scale = min(t.scale, 28)
        if abs(q) * 10 ** shown_scale <= DEC_MAX:
            return V.Number(float(q), exact=format(q, "f"))
    return V.Number(float(value))


def _timestamp_ticks(unit: str, raw: int) -> int:
    return _trunc_div(raw * _UNIT_NS[unit], 100) + _EPOCH_TICKS


_CELL_TICKS = "Ticks must be between DateTime.MinValue.Ticks and DateTime.MaxValue.Ticks."
_CELL_DATETIME = "The added or subtracted value results in an un-representable DateTime."


def _cell_error(reason_text: str, parameter: str) -> V.Thunk:
    """A cell that raises when it is read: the measured text of a value outside the DateTime range."""
    message = ("An error occured while processing the data in this cell: " + reason_text +
               "\r\nParameter name: " + parameter)
    error = MError("DataFormat.Error", message)

    def raise_error(error=error):
        raise error
    return V.Thunk(raise_error)


def _value(pa, t, v) -> V.MValue:
    """One cell. Top-level columns pass storage integers for temporal types; nested values pass Python values."""
    if v is None:
        return V.Null()
    if pa.types.is_dictionary(t):
        t = t.value_type
    if pa.types.is_boolean(t):
        return V.Logical(bool(v))
    if pa.types.is_integer(t) or pa.types.is_duration(t):
        return _number(int(v))
    if pa.types.is_floating(t):
        return _float_cell(float(v))
    if pa.types.is_decimal(t):
        return _decimal_cell(pa, t, v)
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return V.Text(v)
    if pa.types.is_binary(t) or pa.types.is_large_binary(t) or pa.types.is_fixed_size_binary(t):
        return V.Binary(bytes(v))
    if pa.types.is_date(t):
        if isinstance(v, _dt.date):
            return V.Date(v)
        ordinal = int(v) + _DATE_EPOCH
        if ordinal < 1 or ordinal > _MAX_DAY + 1:
            return _cell_error(_CELL_TICKS, "ticks")
        return V.Date(_dt.date.fromordinal(ordinal))
    if pa.types.is_time(t):
        if isinstance(v, _dt.time):
            v = ((v.hour * 3600 + v.minute * 60 + v.second) * 10 ** 6 + v.microsecond) * 10 ** 3 // _UNIT_NS[t.unit]
        ticks = _trunc_div(int(v) * _UNIT_NS[t.unit], 100)
        if ticks < 0 or ticks > V.TICKS_PER_DAY:
            raise _refuse("Parquet.Document with a time beyond 24 hours")
        return V.Time(0 if ticks == V.TICKS_PER_DAY else ticks)
    if pa.types.is_timestamp(t):
        if isinstance(v, _dt.datetime):
            epoch = _dt.datetime(1970, 1, 1, tzinfo=v.tzinfo)
            v = ((v - epoch) // _dt.timedelta(microseconds=1)) * 1000 // _UNIT_NS[t.unit]
        ticks = _timestamp_ticks(t.unit, int(v))
        days = ticks // V.TICKS_PER_DAY
        if days < 0 or days > _MAX_DAY:
            return _cell_error(_CELL_DATETIME, "value")
        if t.tz:
            return V.DateTimeZone(ticks, 0)
        return V.DateTime(ticks)
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return V.List(tuple(_value(pa, t.value_type, x) for x in v))
    if pa.types.is_struct(t):
        return V.Record(tuple((f.name, _value(pa, f.type, v.get(f.name))) for f in t))
    if pa.types.is_map(t):
        rows = tuple((_value(pa, t.key_type, k), _value(pa, t.item_type, x)) for k, x in v)
        columns = (("Key", _mkind(pa, t.key_type)), ("Value", _mkind(pa, t.item_type)))
        return V.Table(columns, rows)
    if pa.types.is_null(t):
        return V.Null()
    raise _gap("Parquet.Document of this column type")


def _raw_values(pa, array):
    """Storage values of a top-level column (temporal and duration types as integers, as Power BI stores them)."""
    t = array.type
    if pa.types.is_dictionary(t):
        array = array.dictionary_decode()
        t = array.type
    if pa.types.is_timestamp(t) or pa.types.is_duration(t) or pa.types.is_time(t):
        return array.cast(pa.int32() if pa.types.is_time32(t) else pa.int64()).to_pylist()
    if pa.types.is_date32(t):
        return array.cast(pa.int32()).to_pylist()
    if pa.types.is_date64(t):
        return [None if x is None else x // 86400000 for x in array.cast(pa.int64()).to_pylist()]
    return array.to_pylist()


def _schema_cells(pa, field, name: str, position: int, int96: bool) -> tuple:
    """One Table.Schema row (measured rules of corpus2 model_parquet.schema_row)."""
    t = field.type
    if pa.types.is_dictionary(t):
        t = t.value_type
    type_name = native = None
    base = prec = scale = maxlen = var = dtp = None
    kind = _mkind(pa, t)
    if pa.types.is_boolean(t):
        type_name, native = "Logical.Type", "BOOLEAN"
    elif pa.types.is_int8(t):
        type_name, native = "Int8.Type", "IntType"
    elif pa.types.is_int16(t):
        type_name, native = "Int16.Type", "IntType"
    elif pa.types.is_int32(t):
        type_name, native = "Int32.Type", "INT32"
    elif pa.types.is_int64(t) or pa.types.is_duration(t):
        type_name, native = "Int64.Type", "INT64"
    elif pa.types.is_uint8(t):
        type_name, native = "Byte.Type", "IntType"
    elif pa.types.is_uint16(t):
        type_name, native = "Int32.Type", "IntType"
    elif pa.types.is_uint32(t):
        type_name, native = "Int64.Type", "IntType"
    elif pa.types.is_uint64(t):
        type_name, native = "Decimal.Type", "IntType"
    elif pa.types.is_float32(t):
        type_name, native = "Single.Type", "FLOAT"
    elif pa.types.is_float64(t):
        type_name, native = "Double.Type", "DOUBLE"
    elif pa.types.is_string(t) or pa.types.is_large_string(t):
        type_name, native, var = "Text.Type", "StringType", True
    elif pa.types.is_fixed_size_binary(t):
        type_name, native, maxlen, var = "Binary.Type", "FIXED_LEN_BYTE_ARRAY", t.byte_width, False
    elif pa.types.is_binary(t) or pa.types.is_large_binary(t):
        type_name, native, var = "Binary.Type", "BYTE_ARRAY", True
    elif pa.types.is_date(t):
        type_name, native = "Date.Type", "DateType"
    elif pa.types.is_timestamp(t):
        type_name = "DateTimeZone.Type" if t.tz else "DateTime.Type"
        native, dtp = "TimestampType", {"s": 3, "ms": 3, "us": 6, "ns": 9}[t.unit]
    elif pa.types.is_time(t):
        type_name, native, dtp = "Time.Type", "TimeType", {"s": 3, "ms": 3, "us": 6, "ns": 9}[t.unit]
    elif pa.types.is_decimal(t):
        type_name = "Decimal.Type" if t.precision <= 28 else "Number.Type"
        native, base, prec, scale = "DecimalType", 10, t.precision, t.scale
        maxlen, var = math.ceil((t.precision * math.log2(10) + 1) / 8), True
    elif pa.types.is_list(t) or pa.types.is_large_list(t):
        type_name = "List.Type"
    elif pa.types.is_struct(t):
        type_name = "Record.Type"
    elif pa.types.is_map(t):
        type_name = "Table.Type"
    elif pa.types.is_null(t):
        type_name, native = "Null.Type", "NullType"
    if int96:
        dtp, native = None, "INT96"
    return (V.Text(name), V.Number(float(position)), V.Text(type_name) if type_name else V.Null(), V.Text(kind),
            V.Logical(bool(field.nullable)), _num_or_null(base), _num_or_null(prec), _num_or_null(scale), V.Null(),
            _num_or_null(dtp), _num_or_null(maxlen), V.Null() if var is None else V.Logical(var),
            V.Text(native) if native else V.Null(), V.Null(), V.Null(), V.Null(), V.Null(), V.Null())


def _num_or_null(value) -> V.MValue:
    return V.Null() if value is None else V.Number(float(value))


def _int96_columns(data: bytes) -> set:
    """Names of the columns stored as INT96 (the physical type, which pyarrow hides)."""
    _pa, pq = _pyarrow()
    meta = pq.ParquetFile(io.BytesIO(data)).metadata
    out = set()
    for index in range(meta.num_columns):
        column = meta.schema.column(index)
        if column.physical_type == "INT96":
            out.add(column.path)
    return out


def _is_ns_temporal(pa, t) -> bool:
    return (
        (pa.types.is_timestamp(t) or pa.types.is_time(t) or pa.types.is_duration(t))
        and t.unit == "ns"
    )


def _floor_ns_to_us(pa, pc, array):
    """Floor nanosecond integer storage to microseconds (matches pandas floor division on negative epochs)."""
    int_arr = array.cast(pa.int64())
    quotient = pc.divide(int_arr, 1000)
    remainder = pc.subtract(int_arr, pc.multiply(quotient, 1000))
    return pc.if_else(pc.less(remainder, 0), pc.subtract(quotient, 1), quotient)


def arrow_to_pylist(pa, array) -> list:
    """Convert an Arrow array to Python objects without invoking pandas for nanosecond temporal types."""
    t = array.type
    if not _any_type(pa, t, lambda leaf: _is_ns_temporal(pa, leaf)):
        return array.to_pylist()
    if pa.types.is_dictionary(t):
        return arrow_to_pylist(pa, array.dictionary_decode())
    if pa.types.is_timestamp(t) and t.unit == "ns":
        import pyarrow.compute as pc

        return _floor_ns_to_us(pa, pc, array).cast(pa.timestamp("us", tz=t.tz)).to_pylist()
    if pa.types.is_time(t) and t.unit == "ns":
        import pyarrow.compute as pc

        return _floor_ns_to_us(pa, pc, array).cast(pa.time64("us")).to_pylist()
    if pa.types.is_duration(t) and t.unit == "ns":
        import pyarrow.compute as pc

        return _floor_ns_to_us(pa, pc, array).cast(pa.duration("us")).to_pylist()
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        offsets = array.offsets.to_pylist()
        values = arrow_to_pylist(pa, array.values)
        nulls = array.is_null().to_pylist()
        return [None if is_null else values[offsets[i]:offsets[i + 1]] for i, is_null in enumerate(nulls)]
    if pa.types.is_struct(t):
        nulls = array.is_null()
        fields = []
        for i in range(t.num_fields):
            child = array.field(i)
            if array.null_count and _is_ns_temporal(pa, child.type):
                import pyarrow.compute as pc

                child = pc.if_else(nulls, pa.scalar(None, type=child.type), child)
            fields.append(arrow_to_pylist(pa, child))
        names = [t[i].name for i in range(t.num_fields)]
        return [None if is_null else {name: col[i] for name, col in zip(names, fields)} for i, is_null in enumerate(nulls.to_pylist())]
    if pa.types.is_map(t):
        offsets = array.offsets.to_pylist()
        keys = arrow_to_pylist(pa, array.keys)
        items = arrow_to_pylist(pa, array.items)
        nulls = array.is_null().to_pylist()
        return [None if is_null else [(keys[j], items[j]) for j in range(offsets[i], offsets[i + 1])] for i, is_null in enumerate(nulls)]
    return array.to_pylist()


def _parquet_document(binary: V.MValue, options: V.MValue | None = None) -> V.MValue:
    if not isinstance(binary, V.Binary):
        raise V.convert_error(binary, V.TypeValue("binary"))
    _check_options(options)
    pa, schema, full = _read_table(binary.value)
    names = _unique_names([field.name for field in schema])
    if len(set(names)) != len(names):
        raise _refuse("Parquet.Document with colliding duplicate column names")
    if len(schema) == 0:
        return _with_schema(ParquetTable((), ()), ())
    if any(_any_type(pa, field.type, pa.types.is_duration) for field in schema if pa.types.is_nested(field.type)):
        raise _refuse("Parquet.Document with a duration nested in a list, record or table")
    columns = tuple((name, _mkind(pa, field.type)) for name, field in zip(names, schema))
    int96 = _int96_columns(binary.value)
    schema_rows = tuple(_schema_cells(pa, field, name, index, field.name in int96)
                        for index, (name, field) in enumerate(zip(names, schema)))
    cells = []
    for index, field in enumerate(schema):
        array = full.column(index)
        array = array.combine_chunks() if full.num_rows else pa.array([], field.type)
        if pa.types.is_nested(field.type):
            raw = arrow_to_pylist(pa, array)
        else:
            raw = _raw_values(pa, array)
        cells.append([_value(pa, field.type, x) for x in raw])
    rows = tuple(tuple(column[r] for column in cells) for r in range(full.num_rows))
    columns = tuple((name, _whole_kind(kind, row)) for (name, kind), row in zip(columns, schema_rows))
    return _with_schema(ParquetTable(columns, rows), schema_rows)


# APP2 kind fidelity: the integer TypeNames of the Table.Schema row (Int8.Type from an int8 column, Byte.Type from uint8,
# Int64.Type from int64 and from a duration column) are kept on the column, so the app stores a whole number.
_WHOLE_TYPE_NAMES = ("Int8.Type", "Int16.Type", "Int32.Type", "Int64.Type", "Byte.Type")


def _whole_kind(kind: str, schema_row: tuple) -> str:
    """The column kind with its TypeName when the schema row names an integer type; any other kind is unchanged."""
    type_name = schema_row[2]
    if kind == "number" and isinstance(type_name, V.Text) and type_name.value in _WHOLE_TYPE_NAMES:
        return f"number~{type_name.value}~1"
    return kind


def _with_schema(table: ParquetTable, schema_rows: tuple) -> ParquetTable:
    object.__setattr__(table, "schema_rows", schema_rows)
    return table


def parquet_schema(table: V.MValue):
    """The Table.Schema rows of a Parquet.Document table (V.Table of the 18 Power BI columns), else None."""
    if not isinstance(table, ParquetTable):
        return None
    return V.Table(SCHEMA_COLUMNS, table.schema_rows)


def _parquet_metadata(binary: V.MValue) -> V.MValue:
    """Parquet.Metadata. A non-parquet input is the measured DataSource.Error. Metadata fields of a valid file are not
    verified against Power BI yet, so they are an explicit gap rather than a guessed value."""
    if not isinstance(binary, V.Binary):
        raise V.convert_error(binary, V.TypeValue("binary"))
    data = binary.value
    if len(data) < 12 or data[:4] != b"PAR1" or data[-4:] != b"PAR1":
        raise MError("DataSource.Error", "This does not appear to be a valid Parquet file.",
                     detail=V.Binary(data))
    raise _gap("Parquet.Metadata")


def _binary_arg(bound: list) -> V.MValue:
    return V.force(bound[0])


def _option_arg(bound: list):
    return bound[1] if len(bound) > 1 else None


PARQUET_GLOBALS = {
    "Parquet.Document": V.Function((V.ParamSpec("binary"), V.ParamSpec("options", None, True)),
                                   lambda bound: _parquet_document(_binary_arg(bound), _option_arg(bound))),
    "Parquet.Metadata": V.Function((V.ParamSpec("binary"),),
                                   lambda bound: _parquet_metadata(_binary_arg(bound))),
}
