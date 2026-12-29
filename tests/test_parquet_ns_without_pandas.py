"""Verify Parquet nanosecond temporal handling does not depend on pandas."""

from __future__ import annotations

import datetime as dt
import io
import json
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from analytics_studio.file_import import (
    FileImportError,
    _parse_parquet,
    _parse_parquet_head,
    default_options,
)
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.canonical import to_canonical
from analytics_studio.m_engine.parquet_document import _parquet_document

# Ensure pyarrow's pandas shim checks availability before monkeypatch sets sys.modules["pandas"] = None.
_ = pa.lib._pandas_api.have_pandas

TS_NS_VALUES = [
    1700000000123456789,
    1689424496123456789,
    123456789,
    999,
    0,
    -1,
    -999,
    -1000,
    -1001,
    -123456789,
    -1700000000123456789,
    None,
]
TIME_NS_VALUES = [
    0,
    999,
    1000,
    123456789,
    3723123456789,
    86399999999999,
    0,
    1,
    2,
    3,
    4,
    None,
]
DUR_NS_VALUES = [
    0,
    999,
    1000,
    123456789,
    -1,
    -999,
    -1000,
    -1001,
    -123456789,
    5,
    42,
    None,
]

# Measured expected values (pandas floor truncation to microseconds for Python datetime / nested M values).
EXPECTED_OLD_TS_NAIVE = [
    dt.datetime(2023, 11, 14, 22, 13, 20, 123456),
    dt.datetime(2023, 7, 15, 12, 34, 56, 123456),
    dt.datetime(1970, 1, 1, 0, 0, 0, 123456),
    dt.datetime(1970, 1, 1, 0, 0),
    dt.datetime(1970, 1, 1, 0, 0),
    dt.datetime(1969, 12, 31, 23, 59, 59, 999999),
    dt.datetime(1969, 12, 31, 23, 59, 59, 999999),
    dt.datetime(1969, 12, 31, 23, 59, 59, 999999),
    dt.datetime(1969, 12, 31, 23, 59, 59, 999998),
    dt.datetime(1969, 12, 31, 23, 59, 59, 876543),
    dt.datetime(1916, 2, 18, 1, 46, 39, 876543),
    None,
]
EXPECTED_OLD_TS_UTC = [
    None if v is None else v.replace(tzinfo=dt.timezone.utc) for v in EXPECTED_OLD_TS_NAIVE
]
_NY = ZoneInfo("America/New_York")
EXPECTED_OLD_TS_NY = [
    None if v is None else v.replace(tzinfo=dt.timezone.utc).astimezone(_NY)
    for v in EXPECTED_OLD_TS_NAIVE
]
_PLUS_0530 = dt.timezone(dt.timedelta(hours=5, minutes=30))
EXPECTED_OLD_TS_PLUS_0530 = [
    None if v is None else v.replace(tzinfo=dt.timezone.utc).astimezone(_PLUS_0530)
    for v in EXPECTED_OLD_TS_NAIVE
]
EXPECTED_OLD_TIME_NS = [
    dt.time(0, 0),
    dt.time(0, 0),
    dt.time(0, 0, 0, 1),
    dt.time(0, 0, 0, 123456),
    dt.time(1, 2, 3, 123456),
    dt.time(23, 59, 59, 999999),
    dt.time(0, 0),
    dt.time(0, 0),
    dt.time(0, 0),
    dt.time(0, 0),
    dt.time(0, 0),
    None,
]

# Measured Parquet.Document ticks (top-level uses 100ns truncation; nested uses us floor truncation).
EXPECTED_DOC_TOP_TS_TICKS = [
    638355968001234567,
    638250212961234567,
    621355968001234567,
    621355968000000009,
    621355968000000000,
    621355968000000000,
    621355967999999991,
    621355967999999990,
    621355967999999990,
    621355967998765433,
    604355967998765433,
    None,
]
EXPECTED_DOC_TOP_TIME_TICKS = [
    0,
    9,
    10,
    1234567,
    37231234567,
    863999999999,
    0,
    0,
    0,
    0,
    0,
    None,
]
EXPECTED_DOC_NESTED_TS_NAIVE_TICKS = [
    638355968001234560,
    638250212961234560,
    621355968001234560,
    621355968000000000,
    621355968000000000,
    621355967999999990,
    621355967999999990,
    621355967999999990,
    621355967999999980,
    621355967998765430,
    604355967998765430,
    None,
]
EXPECTED_DOC_NESTED_TS_NY_TICKS = [
    638355788001234560,
    638250068961234560,
    621355788001234560,
    621355788000000000,
    621355788000000000,
    621355787999999990,
    621355787999999990,
    621355787999999990,
    621355787999999980,
    621355787998765430,
    604355787998765430,
    None,
]
EXPECTED_DOC_NESTED_TIME_TICKS = [
    0,
    0,
    10,
    1234560,
    37231234560,
    863999999990,
    0,
    0,
    0,
    0,
    0,
    None,
]


def _write_old_parser_table(path: Path) -> Path:
    table = pa.table(
        {
            "ts_naive": pa.array(TS_NS_VALUES, type=pa.timestamp("ns")),
            "ts_utc": pa.array(TS_NS_VALUES, type=pa.timestamp("ns", tz="UTC")),
            "ts_ny": pa.array(TS_NS_VALUES, type=pa.timestamp("ns", tz="America/New_York")),
            "ts_p0530": pa.array(TS_NS_VALUES, type=pa.timestamp("ns", tz="+05:30")),
            "ts_dict": pa.array(TS_NS_VALUES, type=pa.timestamp("ns")).dictionary_encode(),
            "time_ns": pa.array(TIME_NS_VALUES, type=pa.time64("ns")),
        }
    )
    pq.write_table(table, path)
    return path


def _document_bytes() -> bytes:
    table = pa.table(
        {
            "ts_naive": pa.array(TS_NS_VALUES, type=pa.timestamp("ns")),
            "ts_utc": pa.array(TS_NS_VALUES, type=pa.timestamp("ns", tz="UTC")),
            "ts_ny": pa.array(TS_NS_VALUES, type=pa.timestamp("ns", tz="America/New_York")),
            "time_ns": pa.array(TIME_NS_VALUES, type=pa.time64("ns")),
            "dur_ns": pa.array(DUR_NS_VALUES, type=pa.duration("ns")),
            "s_ts_naive": pa.array(
                [{"x": v} if v is not None else None for v in TS_NS_VALUES],
                type=pa.struct([("x", pa.timestamp("ns"))]),
            ),
            "s_ts_utc": pa.array(
                [{"x": v} if v is not None else None for v in TS_NS_VALUES],
                type=pa.struct([("x", pa.timestamp("ns", tz="UTC"))]),
            ),
            "s_ts_ny": pa.array(
                [{"x": v} if v is not None else None for v in TS_NS_VALUES],
                type=pa.struct([("x", pa.timestamp("ns", tz="America/New_York"))]),
            ),
            "s_time_ns": pa.array(
                [{"x": v} if v is not None else None for v in TIME_NS_VALUES],
                type=pa.struct([("x", pa.time64("ns"))]),
            ),
            "l_ts_naive": pa.array(
                [[v, None] if v is not None else None for v in TS_NS_VALUES],
                type=pa.list_(pa.timestamp("ns")),
            ),
            "l_ts_utc": pa.array(
                [[v, None] if v is not None else None for v in TS_NS_VALUES],
                type=pa.list_(pa.timestamp("ns", tz="UTC")),
            ),
            "l_ts_ny": pa.array(
                [[v, None] if v is not None else None for v in TS_NS_VALUES],
                type=pa.list_(pa.timestamp("ns", tz="America/New_York")),
            ),
            "l_time_ns": pa.array(
                [[v, None] if v is not None else None for v in TIME_NS_VALUES],
                type=pa.list_(pa.time64("ns")),
            ),
            "ll_ts_naive": pa.array(
                [[v] if v is not None else None for v in TS_NS_VALUES],
                type=pa.large_list(pa.timestamp("ns")),
            ),
        }
    )
    buf = io.BytesIO()
    pq.write_table(table, buf)
    return buf.getvalue()


def _assert_old_parser_matches(path: Path) -> None:
    expected_rows = [
        {
            "ts_naive": EXPECTED_OLD_TS_NAIVE[i],
            "ts_utc": EXPECTED_OLD_TS_UTC[i],
            "ts_ny": EXPECTED_OLD_TS_NY[i],
            "ts_p0530": EXPECTED_OLD_TS_PLUS_0530[i],
            "ts_dict": EXPECTED_OLD_TS_NAIVE[i],
            "time_ns": EXPECTED_OLD_TIME_NS[i],
        }
        for i in range(len(TS_NS_VALUES))
    ]
    full = _parse_parquet(path, default_options("parquet"))
    assert full.rows == expected_rows
    head = _parse_parquet_head(path, default_options("parquet"), 5)
    assert head.rows == expected_rows[:5]


def _mval_repr(val: V.MValue):
    if isinstance(val, V.Null):
        return ("null",)
    if isinstance(val, V.DateTime):
        return ("datetime", val.ticks)
    if isinstance(val, V.DateTimeZone):
        return ("datetimezone", val.ticks, val.offset_minutes)
    if isinstance(val, V.Time):
        return ("time", val.ticks)
    if isinstance(val, V.Number):
        return ("number", val.value, val.exact)
    if isinstance(val, V.Text):
        return ("text", val.value)
    if isinstance(val, V.Record):
        return ("record", tuple((k, _mval_repr(v)) for k, v in val.fields))
    if isinstance(val, V.List):
        return ("list", tuple(_mval_repr(v) for v in val.items))
    if isinstance(val, V.Table):
        return ("table", val.columns, tuple(tuple(_mval_repr(c) for c in r) for r in val.rows))
    raise TypeError(f"Unexpected MValue: {type(val).__name__}")


def _assert_document_matches(raw_bytes: bytes) -> None:
    doc = _parquet_document(V.Binary(raw_bytes))
    assert len(doc.rows) == len(TS_NS_VALUES)
    for i, row in enumerate(doc.rows):
        ts_top = EXPECTED_DOC_TOP_TS_TICKS[i]
        time_top = EXPECTED_DOC_TOP_TIME_TICKS[i]
        dur_raw = DUR_NS_VALUES[i]
        ts_nested = EXPECTED_DOC_NESTED_TS_NAIVE_TICKS[i]
        ts_ny_nested = EXPECTED_DOC_NESTED_TS_NY_TICKS[i]
        time_nested = EXPECTED_DOC_NESTED_TIME_TICKS[i]

        assert _mval_repr(row[0]) == _mval_repr(V.Null() if ts_top is None else V.DateTime(ts_top))
        assert _mval_repr(row[1]) == _mval_repr(V.Null() if ts_top is None else V.DateTimeZone(ts_top, 0))
        assert _mval_repr(row[2]) == _mval_repr(V.Null() if ts_top is None else V.DateTimeZone(ts_top, 0))
        assert _mval_repr(row[3]) == _mval_repr(V.Null() if time_top is None else V.Time(time_top))
        assert _mval_repr(row[4]) == _mval_repr(
            V.Null() if dur_raw is None else V.Number(float(dur_raw), exact=str(dur_raw))
        )

        assert _mval_repr(row[5]) == _mval_repr(
            V.Null() if ts_nested is None else V.Record((("x", V.DateTime(ts_nested)),))
        )
        assert _mval_repr(row[6]) == _mval_repr(
            V.Null() if ts_nested is None else V.Record((("x", V.DateTimeZone(ts_nested, 0)),))
        )
        assert _mval_repr(row[7]) == _mval_repr(
            V.Null() if ts_ny_nested is None else V.Record((("x", V.DateTimeZone(ts_ny_nested, 0)),))
        )
        assert _mval_repr(row[8]) == _mval_repr(
            V.Null() if time_nested is None else V.Record((("x", V.Time(time_nested)),))
        )

        assert _mval_repr(row[9]) == _mval_repr(
            V.Null() if ts_nested is None else V.List((V.DateTime(ts_nested), V.Null()))
        )
        assert _mval_repr(row[10]) == _mval_repr(
            V.Null() if ts_nested is None else V.List((V.DateTimeZone(ts_nested, 0), V.Null()))
        )
        assert _mval_repr(row[11]) == _mval_repr(
            V.Null() if ts_ny_nested is None else V.List((V.DateTimeZone(ts_ny_nested, 0), V.Null()))
        )
        assert _mval_repr(row[12]) == _mval_repr(
            V.Null() if time_nested is None else V.List((V.Time(time_nested), V.Null()))
        )
        assert _mval_repr(row[13]) == _mval_repr(
            V.Null() if ts_nested is None else V.List((V.DateTime(ts_nested),))
        )
    assert to_canonical(doc).startswith("table:cols=")


@pytest.mark.parametrize("hide_pandas", [False, True])
def test_old_parser_ns_temporal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hide_pandas: bool) -> None:
    path = _write_old_parser_table(tmp_path / "ns_old.parquet")
    if hide_pandas:
        monkeypatch.setitem(sys.modules, "pandas", None)
    _assert_old_parser_matches(path)


@pytest.mark.parametrize("hide_pandas", [False, True])
def test_parquet_document_ns_temporal(monkeypatch: pytest.MonkeyPatch, hide_pandas: bool) -> None:
    raw_bytes = _document_bytes()
    if hide_pandas:
        monkeypatch.setitem(sys.modules, "pandas", None)
    _assert_document_matches(raw_bytes)


@pytest.mark.parametrize("hide_pandas", [False, True])
def test_old_parser_refuses_duration_and_nested_ns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hide_pandas: bool
) -> None:
    dur_path = tmp_path / "dur.parquet"
    pq.write_table(pa.table({"d": pa.array([1, None], type=pa.duration("ns"))}), dur_path)
    struct_path = tmp_path / "struct.parquet"
    pq.write_table(
        pa.table({"s": pa.array([{"x": 1}], type=pa.struct([("x", pa.timestamp("ns"))]))}),
        struct_path,
    )
    list_path = tmp_path / "list.parquet"
    pq.write_table(
        pa.table({"l": pa.array([[1]], type=pa.list_(pa.time64("ns")))}),
        list_path,
    )
    if hide_pandas:
        monkeypatch.setitem(sys.modules, "pandas", None)
    for bad in (dur_path, struct_path, list_path):
        with pytest.raises(FileImportError, match="unsupported type"):
            _parse_parquet(bad, default_options("parquet"))


@pytest.mark.parametrize("hide_pandas", [False, True])
def test_parquet_document_refuses_nested_duration_ns(
    monkeypatch: pytest.MonkeyPatch, hide_pandas: bool
) -> None:
    for arr in (
        pa.array([{"d": 1}], type=pa.struct([("d", pa.duration("ns"))])),
        pa.array([[1]], type=pa.list_(pa.duration("ns"))),
    ):
        buf = io.BytesIO()
        pq.write_table(pa.table({"c": arr}), buf)
        if hide_pandas:
            monkeypatch.setitem(sys.modules, "pandas", None)
        with pytest.raises(V.MError) as info:
            _parquet_document(V.Binary(buf.getvalue()))
        assert "duration nested in a list, record or table" in info.value.message


@pytest.mark.parametrize("hide_pandas", [False, True])
def test_parquet_document_nested_map_and_dict_struct_ns(
    monkeypatch: pytest.MonkeyPatch, hide_pandas: bool
) -> None:
    dict_struct = pa.StructArray.from_arrays(
        [pa.array([1700000000123456789, 0, -1], type=pa.timestamp("ns")).dictionary_encode()],
        names=["x"],
        mask=pa.array([False, True, False]),
    )
    map_arr = pa.array(
        [[("a", 123456789), ("b", 999)], None, []],
        type=pa.map_(pa.string(), pa.time64("ns")),
    )
    buf = io.BytesIO()
    pq.write_table(pa.table({"ds": dict_struct, "m": map_arr}), buf)
    if hide_pandas:
        monkeypatch.setitem(sys.modules, "pandas", None)
    doc = _parquet_document(V.Binary(buf.getvalue()))
    assert _mval_repr(doc.rows[0][0]) == _mval_repr(V.Record((("x", V.DateTime(638355968001234560)),)))
    assert _mval_repr(doc.rows[1][0]) == _mval_repr(V.Null())
    assert _mval_repr(doc.rows[2][0]) == _mval_repr(V.Record((("x", V.DateTime(621355967999999990)),)))
    assert _mval_repr(doc.rows[0][1]) == _mval_repr(
        V.Table(
            (("Key", "text"), ("Value", "time")),
            ((V.Text("a"), V.Time(1234560)), (V.Text("b"), V.Time(0))),
        )
    )
    assert _mval_repr(doc.rows[1][1]) == _mval_repr(V.Null())
    assert _mval_repr(doc.rows[2][1]) == _mval_repr(V.Table((("Key", "text"), ("Value", "time")), ()))


def test_fresh_process_without_pandas_or_pytz(tmp_path: Path) -> None:
    """Block pandas and pytz before pyarrow imports so pyarrow.lib._pandas_api.have_pandas is False."""
    old_path = _write_old_parser_table(tmp_path / "ns_old.parquet")
    doc_path = tmp_path / "ns_doc.parquet"
    doc_path.write_bytes(_document_bytes())

    script = f"""
import builtins, json
orig_import = builtins.__import__
def block_pandas(name, *args, **kwargs):
    if name in ("pandas", "pytz") or name.startswith(("pandas.", "pytz.")):
        raise ModuleNotFoundError(f"Blocked {{name}}", name=name)
    return orig_import(name, *args, **kwargs)
builtins.__import__ = block_pandas

import pyarrow as pa
assert pa.lib._pandas_api.have_pandas is False

from pathlib import Path
from analytics_studio.file_import import _parse_parquet, _parse_parquet_head, default_options
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.canonical import to_canonical
from analytics_studio.m_engine.parquet_document import _parquet_document

old_res = _parse_parquet(Path({str(old_path)!r}), default_options("parquet"))
head_res = _parse_parquet_head(Path({str(old_path)!r}), default_options("parquet"), 5)
doc_res = _parquet_document(V.Binary(Path({str(doc_path)!r}).read_bytes()))

out = {{
    "old_iso": [[None if r[c] is None else r[c].isoformat() for c in old_res.headers] for r in old_res.rows],
    "head_iso": [[None if r[c] is None else r[c].isoformat() for c in head_res.headers] for r in head_res.rows],
    "doc_top_ts": [None if isinstance(r[0], V.Null) else r[0].ticks for r in doc_res.rows],
    "doc_top_time": [None if isinstance(r[3], V.Null) else r[3].ticks for r in doc_res.rows],
    "doc_top_dur": [None if isinstance(r[4], V.Null) else r[4].exact for r in doc_res.rows],
    "doc_struct_ts": [None if isinstance(r[5], V.Null) else r[5].fields[0][1].ticks for r in doc_res.rows],
    "doc_struct_ny": [None if isinstance(r[7], V.Null) else r[7].fields[0][1].ticks for r in doc_res.rows],
    "doc_list_time": [None if isinstance(r[12], V.Null) else r[12].items[0].ticks for r in doc_res.rows],
}}
print(json.dumps(out))
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    expected_old_iso = [
        [
            None if EXPECTED_OLD_TS_NAIVE[i] is None else EXPECTED_OLD_TS_NAIVE[i].isoformat(),
            None if EXPECTED_OLD_TS_UTC[i] is None else EXPECTED_OLD_TS_UTC[i].isoformat(),
            None if EXPECTED_OLD_TS_NY[i] is None else EXPECTED_OLD_TS_NY[i].isoformat(),
            None if EXPECTED_OLD_TS_PLUS_0530[i] is None else EXPECTED_OLD_TS_PLUS_0530[i].isoformat(),
            None if EXPECTED_OLD_TS_NAIVE[i] is None else EXPECTED_OLD_TS_NAIVE[i].isoformat(),
            None if EXPECTED_OLD_TIME_NS[i] is None else EXPECTED_OLD_TIME_NS[i].isoformat(),
        ]
        for i in range(len(TS_NS_VALUES))
    ]
    assert payload["old_iso"] == expected_old_iso
    assert payload["head_iso"] == expected_old_iso[:5]
    assert payload["doc_top_ts"] == EXPECTED_DOC_TOP_TS_TICKS
    assert payload["doc_top_time"] == EXPECTED_DOC_TOP_TIME_TICKS
    assert payload["doc_top_dur"] == [None if v is None else str(v) for v in DUR_NS_VALUES]
    assert payload["doc_struct_ts"] == EXPECTED_DOC_NESTED_TS_NAIVE_TICKS
    assert payload["doc_struct_ny"] == EXPECTED_DOC_NESTED_TS_NY_TICKS
    assert payload["doc_list_time"] == EXPECTED_DOC_NESTED_TIME_TICKS


def test_no_pandas_import_in_analytics_studio() -> None:
    import ast

    app_dir = Path(__file__).resolve().parent.parent / "analytics_studio"
    offenders: list[str] = []
    for py_file in sorted(app_dir.rglob("*.py")):
        if py_file.name.startswith("._"):  # macOS metadata files (OI-801)
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "pandas" or alias.name.startswith("pandas."):
                        offenders.append(f"{py_file}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "pandas" or mod.startswith("pandas."):
                    offenders.append(f"{py_file}:{node.lineno}")
    assert offenders == []
