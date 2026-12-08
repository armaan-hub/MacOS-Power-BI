"""PARQ1: Parquet.Document and Parquet.Metadata replayed against the saved Power BI answers.

tests/pq_parq1_answers.json holds 286 saved Power BI answers (id, M expression, answer text). Their file paths are
reduced to the fixture folder ``\\\\Mac\\Home\\fixtures\\<name>``. The 162 parquet files are written at test time by
tests/parq1_gen.py (the measured generator, byte-identical to the probe files) into a temporary folder that the
file provider serves.

Every row must be equal to Power BI's answer or an explicit engine gap ("not supported by this engine yet"); a row
that gives a different value is a failure. Rows whose Power BI answer is UNREPRESENTABLE have no text to compare and
are counted apart.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from analytics_studio.m_engine import files as F
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.parquet_document import _check_options, _parquet_document  # noqa: F401
from tests import parq1_gen

HERE = Path(__file__).resolve().parent
ROWS = json.loads((HERE / "pq_parq1_answers.json").read_text(encoding="utf-8"))
GAP = "not supported by this engine yet"
TRUNCATED_AT = 16383

# Pinned counts of the replay of the saved answers (see test_replay_totals).
EXPECTED_COUNTS = {"equal": 253, "gap": 16, "different": 1}
# Gap rows must be Parquet.Metadata of a valid file (its field values are not verified yet; see parquet_document.py).


@pytest.fixture(scope="session")
def fixture_dir(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("parq1") / "fixtures"
    folder.mkdir()
    parq1_gen.generate(folder)
    return folder


class FixtureProvider(F.FileProvider):
    """Serves the generated files; the path tail after ``\\fixtures\\`` names a file in the fixture folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _local(self, path: str):
        text = path.replace("/", "\\")
        at = text.lower().find("\\fixtures")
        if at < 0:
            return None
        rest = text[at + len("\\fixtures"):]
        if rest not in ("", "\\") and not rest.startswith("\\"):
            return None
        return self.root / rest.strip("\\").replace("\\", "/")

    def kind(self, path: str):
        local = self._local(path)
        if local is None:
            return None
        if local.is_dir():
            return "dir"
        if local.is_file():
            return "file"
        return None

    def read_file(self, path: str) -> bytes:
        return self._local(path).read_bytes()

    def list_dir(self, path: str) -> list:
        out = []
        # the guest's enumeration order for this fixture folder (p2 before p1), as the saved answers show it
        for item in sorted(self._local(path).iterdir(), key=lambda p: p.name, reverse=True):
            stat = item.stat()
            out.append(dict(name=item.name, is_dir=item.is_dir(), size=0 if item.is_dir() else stat.st_size,
                            hidden=False, readonly=False, mtime=None, btime=None, atime=None))
        return out


@pytest.fixture
def provider(fixture_dir):
    with F.use_provider(FixtureProvider(fixture_dir)):
        yield


def _outcome(row: dict) -> str:
    """'equal', 'gap' (an explicit engine gap) or 'different'.

    evaluate_to_text answers UNREPRESENTABLE when the canonical writer raises an error (a lazy field of a record). The
    error is read here from the writer itself, so a failure names the real message (see LAST_ERROR), not only the
    word UNREPRESENTABLE.
    """
    if row["answer"].startswith("UNREP"):
        return "unrep"
    got = evaluate_to_text(row["m"])
    if got == row["answer"]:
        return "equal"
    # the saved answer text is cut at 16383 characters by the capture (the probe's own truncation): compare the prefix
    if len(row["answer"]) == TRUNCATED_AT and got.startswith(row["answer"]):
        return "equal"
    if got == "UNREPRESENTABLE" and row["answer"].startswith("V:"):
        message = _writer_error(row["m"])
        LAST_ERROR[row["id"]] = message
        if GAP in message:
            return "gap"
        return "different"
    if GAP in got and GAP not in row["answer"]:
        return "gap"
    return "different"


LAST_ERROR: dict = {}


def _writer_error(source: str) -> str:
    """The message of the error the canonical writer raises for this expression ('' when it writes)."""
    from analytics_studio.m_engine.evaluator import evaluate, parse, root_env
    from analytics_studio.m_engine.canonical import to_canonical
    try:
        to_canonical(evaluate(parse(source), root_env()))
    except V.MError as err:
        return f"{err.reason}: {err.message or ''}"
    return ""


SAVED = [r for r in ROWS if not r["answer"].startswith("UNREP")]
UNREP = [r for r in ROWS if r["answer"].startswith("UNREP")]

# A saved answer that differs for a reason outside Parquet.Document: Character.ToNumber answers for the UTF-16 halves of
# an emoji, while Power BI raises "We couldn't convert to Number." (text functions, not PARQ1). Pinned strict xfail.
OUTSIDE_PARQUET = {"s_string_2c"}


def test_saved_rows_count():
    assert len(ROWS) == 286
    assert len(UNREP) == 16


@pytest.mark.parametrize("row", [r for r in SAVED if r["id"] not in OUTSIDE_PARQUET], ids=lambda r: r["id"])
def test_saved_power_bi_answer_is_equal_or_gap(row: dict, provider) -> None:
    outcome = _outcome(row)
    if outcome == "gap":
        assert "Parquet.Metadata" in row["m"], f"a non-Metadata gap: {LAST_ERROR.get(row['id'], '')}"
        pytest.skip("explicit engine gap: Parquet.Metadata of a valid file")
    assert outcome == "equal", LAST_ERROR.get(row["id"]) or evaluate_to_text(row["m"])


@pytest.mark.xfail(strict=True, reason="Character.ToNumber on a UTF-16 half of an emoji (text functions, not PARQ1)")
def test_outside_parquet_difference_is_pinned(provider) -> None:
    row = [r for r in SAVED if r["id"] == "s_string_2c"][0]
    assert _outcome(row) == "equal"


def test_replay_totals(provider) -> None:
    """The honest counts of this replay, pinned: equal, explicit gap and different (zero besides the pinned one)."""
    counts = {"equal": 0, "gap": 0, "different": 0}
    for row in SAVED:
        counts[_outcome(row)] += 1
    print("PARQ1 replay", counts, "unrepresentable", len(UNREP))
    assert counts == EXPECTED_COUNTS


# ---- focused tests on measured rules (direct calls, no saved answer needed) ------------------------------------------

import datetime as dt  # noqa: E402
import io  # noqa: E402
from decimal import Decimal  # noqa: E402

import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from analytics_studio.m_engine import parquet_document as PD  # noqa: E402


def _pq_bytes(table: pa.Table) -> V.Binary:
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return V.Binary(buffer.getvalue())


def _cells(table: V.Table, column: int) -> list:
    return [V.force(row[column]) for row in table.rows]


def test_integer_maps_to_m_types() -> None:
    t = PD._parquet_document(_pq_bytes(pa.table({"a": pa.array([1], pa.int8()), "b": pa.array([2], pa.uint16()),
                                                  "c": pa.array([3], pa.uint32()), "d": pa.array([4], pa.uint64())})))
    assert [kind for _name, kind in t.columns] == ["number", "number", "number", "number"]
    assert [v.exact for v in _cells(t, 3)] == ["4"]


@pytest.mark.parametrize("precision", [28, 29])
def test_decimal_boundary_keeps_scale(precision) -> None:
    """p<=28 is Decimal, p>=29 is Number; both keep the scale of 1.10 (measured)."""
    t = PD._parquet_document(_pq_bytes(pa.table({"d": pa.array([Decimal("1.10")], pa.decimal128(precision, 2))})))
    cell = _cells(t, 0)[0]
    assert cell.exact == "1.10"
    assert t.columns == (("d", "number"),)


def test_decimal_above_28_digits_is_double() -> None:
    big = Decimal("79228162514264337593543950336")  # one above the measured limit
    t = PD._parquet_document(_pq_bytes(pa.table({"d": pa.array([big], pa.decimal128(29, 0))})))
    cell = _cells(t, 0)[0]
    assert cell.exact is None and isinstance(cell, V.Number)


def test_timestamp_with_zone_is_datetimezone_utc() -> None:
    stamp = pa.array([dt.datetime(2020, 1, 2, 3, 4, 5, 123456)], pa.timestamp("us", tz="America/New_York"))
    t = PD._parquet_document(_pq_bytes(pa.table({"ts": stamp})))
    assert t.columns == (("ts", "datetimezone"),)
    assert _cells(t, 0)[0].offset_minutes == 0


def test_timestamp_naive_is_datetime() -> None:
    stamp = pa.array([dt.datetime(2020, 1, 2, 3, 4, 5)], pa.timestamp("s"))
    t = PD._parquet_document(_pq_bytes(pa.table({"ts": stamp})))
    assert t.columns == (("ts", "datetime"),)


def test_duplicate_names_are_renamed() -> None:
    table = pa.Table.from_arrays([pa.array([1]), pa.array([2]), pa.array([3])], names=["a", "a", "A"])
    t = PD._parquet_document(_pq_bytes(table))
    assert [name for name, _ in t.columns] == ["a", "a2", "A"]


def test_third_duplicate_is_gap() -> None:
    table = pa.Table.from_arrays([pa.array([1]), pa.array([2]), pa.array([3])], names=["a", "a", "a"])
    with pytest.raises(V.MError) as info:
        PD._parquet_document(_pq_bytes(table))
    assert GAP in info.value.message


def test_float16_fails_the_read() -> None:
    table = pa.table({"h": pa.array([1.0], pa.float16())})
    with pytest.raises(V.MError) as info:
        PD._parquet_document(_pq_bytes(table))
    assert info.value.reason == "DataFormat.Error"
    assert "Metadata contains Thrift LogicalType that is not recognized" in info.value.message


def test_non_parquet_bytes_error() -> None:
    with pytest.raises(V.MError) as info:
        PD._parquet_document(V.Binary(b"hello,world\n"))
    assert info.value.message.startswith("Parquet.Document: class parquet::ParquetInvalidOrCorruptedFileException")
    assert "magic bytes not found in footer" in info.value.message


def test_zero_byte_file_error() -> None:
    with pytest.raises(V.MError) as info:
        PD._parquet_document(V.Binary(b""))
    assert info.value.message.endswith("Parquet file size is 0 bytes')")


@pytest.mark.parametrize("options, message", [
    (V.Record((("Compression", V.Text("snappy")),)),
     "This function doesn't support the query option 'Compression' with value '\"snappy\"'."),
    (V.Record((("LegacyColumnNameEncoding", V.Logical(True)),)),
     "The option 'LegacyColumnNameEncoding' with value 'true' is no longer supported."),
    (V.Text("x"), "We cannot convert the value \"x\" to type Record."),
])
def test_option_errors(options, message) -> None:
    with pytest.raises(V.MError) as info:
        PD._parquet_document(_pq_bytes(pa.table({"c": [1]})), options)
    assert info.value.message == message


def test_accepted_options_have_no_effect() -> None:
    table = pa.table({"c": [1]})
    for options in (None, V.Null(), V.Record((("MaxDepth", V.Number(3.0)),))):
        result = PD._parquet_document(_pq_bytes(table), options)
        assert [v.exact for v in _cells(result, 0)] == ["1"]


def test_pyarrow_missing_is_explicit_gap(monkeypatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "pyarrow", None)
    with pytest.raises(V.MError) as info:
        PD._parquet_document(V.Binary(b"PAR1PAR1"))
    assert GAP in info.value.message and "pyarrow" in info.value.message


def test_metadata_non_parquet_error() -> None:
    with pytest.raises(V.MError) as info:
        PD._parquet_metadata(V.Binary(b"hello"))
    assert info.value.reason == "DataSource.Error"
    assert info.value.message == "This does not appear to be a valid Parquet file."


# ---- review refusals (PARQ1 review B1-B3, S1, S3): each shape is an explicit gap, never a guessed value -------------

def _gap_text(binary: V.Binary) -> str:
    with pytest.raises(V.MError) as info:
        PD._parquet_document(binary)
    return info.value.message


def test_time_beyond_24_hours_is_gap() -> None:
    message = _gap_text(_pq_bytes(pa.table({"t": pa.array([86400 * 10 ** 6 + 1], pa.time64("us"))})))
    assert message == "Parquet.Document with a time beyond 24 hours is not supported by this engine yet."


def test_negative_time_is_gap() -> None:
    message = _gap_text(_pq_bytes(pa.table({"t": pa.array([-1], pa.time64("us"))})))
    assert message == "Parquet.Document with a time beyond 24 hours is not supported by this engine yet."


def test_exact_24_hours_wraps_to_midnight() -> None:
    t = PD._parquet_document(_pq_bytes(pa.table({"t": pa.array([86400], pa.time32("s"))})))
    assert _cells(t, 0)[0].ticks == 0


@pytest.mark.parametrize("names", [["a", "a2", "a"], ["a", "a", "a2"]])
def test_colliding_duplicate_names_are_gap(names) -> None:
    table = pa.Table.from_arrays([pa.array([1]), pa.array([2]), pa.array([3])], names=names)
    assert _gap_text(_pq_bytes(table)) == \
        "Parquet.Document with colliding duplicate column names is not supported by this engine yet."


def test_measured_duplicate_shape_still_answers() -> None:
    table = pa.Table.from_arrays([pa.array([1]), pa.array([2]), pa.array([3])], names=["a", "a", "A"])
    assert [name for name, _ in PD._parquet_document(_pq_bytes(table)).columns] == ["a", "a2", "A"]


def test_nested_float16_fails_the_read() -> None:
    table = pa.table({"l": pa.array([[1.0]], pa.list_(pa.float16()))})
    with pytest.raises(V.MError) as info:
        PD._parquet_document(_pq_bytes(table))
    assert info.value.reason == "DataFormat.Error"
    assert "Metadata contains Thrift LogicalType that is not recognized" in info.value.message


def test_nested_duration_is_gap() -> None:
    table = pa.table({"l": pa.array([[1]], pa.list_(pa.duration("s")))})
    assert _gap_text(_pq_bytes(table)) == \
        "Parquet.Document with a duration nested in a list, record or table is not supported by this engine yet."


def test_top_level_duration_stays_raw_count() -> None:
    t = PD._parquet_document(_pq_bytes(pa.table({"d": pa.array([5], pa.duration("s"))})))
    assert t.columns == (("d", "number"),) and _cells(t, 0)[0].exact == "5"


def test_size_guard_cells_is_gap(monkeypatch) -> None:
    monkeypatch.setattr(PD, "MAX_CELLS", 1)
    message = _gap_text(_pq_bytes(pa.table({"a": [1, 2], "b": [3, 4]})))
    assert message == "Parquet.Document of a table this large is not supported by this engine yet."


def test_size_guard_bytes_is_gap(monkeypatch) -> None:
    monkeypatch.setattr(PD, "MAX_BYTES", 8)
    message = _gap_text(_pq_bytes(pa.table({"a": [1]})))
    assert message == "Parquet.Document of a file this large is not supported by this engine yet."
