"""APP2: a pasted query may read one Parquet file or one JSON file that the user picks.

Accepted shapes: Parquet.Document(File.Contents("path") [, options record]) and Json.Document(File.Contents("path") [, 65001]).
Every other use of File.Contents stays refused with the existing shape text. The files are written into tmp_path with
pyarrow and json; no test touches a Mac path or the Windows VM.
"""

from __future__ import annotations

import datetime as dt
import io
import json
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from analytics_studio import m_query_source as query_source
from analytics_studio.m_engine import parquet_document as PQ
from analytics_studio.m_query_source import (
    FILE_SHAPE_REFUSAL,
    JSON_SHAPE_REFUSAL,
    KIND_JSON,
    KIND_PARQUET,
    PARQUET_SHAPE_REFUSAL,
    evaluate_m_query,
    read_query_file,
    script_file_reads,
)
from analytics_studio.transformations import TransformationError


def _parquet_bytes(table: pa.Table) -> bytes:
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return buffer.getvalue()


@pytest.fixture
def people(tmp_path: Path) -> tuple[str, bytes]:
    table = pa.table({
        "Id": pa.array([1, 2, 3], pa.int64()),
        "Name": pa.array(["a", "b", "b"]),
        "Score": pa.array([1.5, None, 2.25]),
    })
    data = _parquet_bytes(table)
    path = tmp_path / "people.parquet"
    path.write_bytes(data)
    return str(path), data


@pytest.fixture
def records(tmp_path: Path) -> tuple[str, bytes]:
    data = json.dumps([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]).encode("utf-8")
    path = tmp_path / "rows.json"
    path.write_bytes(data)
    return str(path), data


PARQUET_GROUP = (
    "let\n    Source = Parquet.Document(File.Contents(\"{path}\")),\n"
    "    #\"Filtered\" = Table.SelectRows(Source, each [Id] > 1),\n"
    "    #\"Added\" = Table.AddColumn(#\"Filtered\", \"Double\", each [Id] * 2, Int64.Type),\n"
    "    #\"Grouped\" = Table.Group(#\"Added\", {{\"Name\"}}, {{{{\"Sum\", each List.Sum([Double]), Int64.Type}}}})\n"
    "in\n    #\"Grouped\"\n"
)


# ---- shapes and kinds ---------------------------------------------------------------------------------------------

def test_accepted_shapes_report_their_kinds() -> None:
    assert script_file_reads('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet")) in S') == {
        "C:\\x\\t.parquet": KIND_PARQUET}
    assert script_file_reads('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), [MaxDepth=2]) in S') == {
        "C:\\x\\t.parquet": KIND_PARQUET}
    assert script_file_reads('let S = Json.Document(File.Contents("C:\\x\\d.json")) in S') == {
        "C:\\x\\d.json": KIND_JSON}
    assert script_file_reads('let S = Json.Document(File.Contents("C:\\x\\d.json"), 65001) in S') == {
        "C:\\x\\d.json": KIND_JSON}


@pytest.mark.parametrize("options", ["Foo=1", "MaxDepth=1, MaxDepth=2", "Compression=null, Other=1"])
def test_parquet_option_names_outside_the_measured_set_are_refused(options: str) -> None:
    script = f'let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), [{options}]) in S'
    with pytest.raises(TransformationError) as caught:
        script_file_reads(script)
    assert str(caught.value) == PARQUET_SHAPE_REFUSAL


@pytest.mark.parametrize("script, expected", [
    ('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), null) in S', PARQUET_SHAPE_REFUSAL),
    ('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), 1) in S', PARQUET_SHAPE_REFUSAL),
    ('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), [MaxDepth=1], 2) in S', PARQUET_SHAPE_REFUSAL),
    ('let p = "C:\\x\\" & "t.parquet", S = Parquet.Document(File.Contents(p)) in S',
     f"{PARQUET_SHAPE_REFUSAL} {query_source.EXCEL_PATH_TEXT_NOTE}"),  # FIX17: a name bound to a literal is now accepted
    ('let S = Json.Document(File.Contents("C:\\x\\d.json"), 1252) in S', JSON_SHAPE_REFUSAL),
    ('let S = Json.Document(File.Contents("C:\\x\\d.json"), null) in S', JSON_SHAPE_REFUSAL),
    ('let S = Json.Document(File.Contents("C:\\x\\d.json"), 65001, 1) in S', JSON_SHAPE_REFUSAL),
    # File.Contents inside another consumer, or bound to a name: the existing shape text
    ('let S = Parquet.Document(Binary.Buffer(File.Contents("C:\\x\\t.parquet"))) in S', FILE_SHAPE_REFUSAL),
    ('let S = Json.Document(Binary.Buffer(File.Contents("C:\\x\\d.json"))) in S', FILE_SHAPE_REFUSAL),  # FIX17: Text.FromBinary is accepted, Binary.Buffer is not
    ('let B = File.Contents("C:\\x\\d.json"), S = Json.Document(B) in S', FILE_SHAPE_REFUSAL),
    ('let S = Parquet.Document(Lines.FromBinary(File.Contents("C:\\x\\d.txt"))) in S', FILE_SHAPE_REFUSAL),  # FIX17: a text reader inside Parquet.Document stays refused
    ('let P = Parquet.Document, S = P(File.Contents("C:\\x\\t.parquet")) in S', FILE_SHAPE_REFUSAL),
])
def test_other_shapes_are_refused_with_the_existing_text(script: str, expected: str) -> None:
    with pytest.raises(TransformationError) as caught:
        script_file_reads(script)
    assert str(caught.value) == expected


def test_same_path_read_as_two_kinds_is_refused(tmp_path: Path) -> None:
    path = str(tmp_path / "x.dat")
    cases = {
        "csv and parquet": f'let A = Csv.Document(File.Contents("{path}"), [Delimiter=","]), B = Parquet.Document(File.Contents("{path}")) in B',
        "parquet and json": f'let A = Parquet.Document(File.Contents("{path}")), B = Json.Document(File.Contents("{path}")) in B',
        "json and excel": f'let A = Json.Document(File.Contents("{path}")), B = Excel.Workbook(File.Contents("{path}")) in B',
    }
    for label, script in cases.items():
        with pytest.raises(TransformationError) as caught:
            script_file_reads(script)
        assert "Read it one way" in str(caught.value), label


def test_two_different_paths_of_two_kinds_are_accepted() -> None:
    script = ('let A = Parquet.Document(File.Contents("C:\\x\\a.parquet")), B = Json.Document(File.Contents("C:\\x\\b.json")) '
              "in A")
    assert script_file_reads(script) == {"C:\\x\\a.parquet": KIND_PARQUET, "C:\\x\\b.json": KIND_JSON}


# ---- reading the bytes --------------------------------------------------------------------------------------------

def test_read_query_file_reads_parquet_and_json_bytes(people, records) -> None:
    parquet_path, parquet_data = people
    json_path, json_data = records
    assert read_query_file(parquet_path, KIND_PARQUET) == parquet_data
    assert read_query_file(json_path, KIND_JSON) == json_data


def test_read_query_file_refuses_wrong_suffix_and_missing(tmp_path: Path, people) -> None:
    parquet_path, _ = people
    with pytest.raises(TransformationError, match="only read a .json file"):
        read_query_file(parquet_path, KIND_JSON)  # a .parquet file is not JSON
    json_path = tmp_path / "x.json"
    json_path.write_bytes(b"[]")
    with pytest.raises(TransformationError, match="only read a .parquet file"):
        read_query_file(str(json_path), KIND_PARQUET)
    csv_path = tmp_path / "x.csv"
    csv_path.write_bytes(b"a")
    with pytest.raises(TransformationError, match="only read a .json file"):
        read_query_file(str(csv_path), KIND_JSON)
    with pytest.raises(TransformationError, match="The file for this query is missing"):
        read_query_file(str(tmp_path / "gone.parquet"), KIND_PARQUET)


def test_parquet_size_is_refused_from_the_stat_before_reading(people, monkeypatch) -> None:
    parquet_path, _ = people
    monkeypatch.setattr(PQ, "MAX_BYTES", 8)

    def no_read(self, *args, **kwargs):
        raise AssertionError("an oversized Parquet file must not be read")

    monkeypatch.setattr(Path, "open", no_read)
    with pytest.raises(TransformationError, match="larger than the 0 MiB import limit"):
        read_query_file(parquet_path, KIND_PARQUET)


def test_json_size_uses_the_csv_excel_limit(people, records, monkeypatch) -> None:
    json_path, _ = records
    monkeypatch.setattr(query_source, "MAX_SOURCE_BYTES", 8)
    with pytest.raises(TransformationError, match="larger than"):
        read_query_file(json_path, KIND_JSON)


# ---- evaluation ---------------------------------------------------------------------------------------------------

def test_parquet_pipeline_matches_the_engine_values(people) -> None:
    path, data = people
    candidate = evaluate_m_query(PARQUET_GROUP.format(path=path.replace("\\", "\\\\")), "src", "Grouped",
                                 files={path: data})
    # expected from the file itself: Id > 1 keeps rows 2 and 3 (both "b"); Double = 2 * Id; Sum per Name
    assert candidate.headers == ["Name", "Sum"]
    assert candidate.rows == [{"Name": "b", "Sum": 4 + 6}]


def test_parquet_plain_document_keeps_the_columns_and_values(people) -> None:
    path, data = people
    candidate = evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q",
                                 files={path: data})
    assert candidate.headers == ["Id", "Name", "Score"]
    assert candidate.rows == [
        {"Id": Decimal(1), "Name": "a", "Score": Decimal("1.5")},
        {"Id": Decimal(2), "Name": "b", "Score": None},
        {"Id": Decimal(3), "Name": "b", "Score": Decimal("2.25")},
    ]


def test_parquet_option_record_with_measured_names_runs(people) -> None:
    path, data = people
    candidate = evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}"), [MaxDepth=2]) in S', "src", "Q",
                                 files={path: data})
    assert candidate.headers == ["Id", "Name", "Score"]


def test_parquet_date_and_boolean_columns_reach_the_app(tmp_path: Path) -> None:
    table = pa.table({
        "D": pa.array([dt.date(2020, 1, 2), None], pa.date32()),
        "B": pa.array([True, False]),
        "T": pa.array(["x", None]),
    })
    data = _parquet_bytes(table)
    path = str(tmp_path / "mixed.parquet")
    candidate = evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q",
                                 files={path: data})
    assert candidate.headers == ["D", "B", "T"]
    assert candidate.rows[0]["D"] == dt.date(2020, 1, 2)
    assert candidate.rows[0]["B"] is True
    assert candidate.rows[1]["T"] is None


def test_json_array_of_records_then_table_fromrecords(records) -> None:
    path, data = records
    script = f'let S = Json.Document(File.Contents("{path}")), T = Table.FromRecords(S) in T'
    candidate = evaluate_m_query(script, "src", "Q", files={path: data})
    assert candidate.headers == ["a", "b"]
    assert candidate.rows == [{"a": Decimal(1), "b": "x"}, {"a": Decimal(2), "b": "y"}]


def test_json_with_utf8_code_page_runs(records) -> None:
    path, data = records
    script = f'let S = Json.Document(File.Contents("{path}"), 65001), T = Table.FromRecords(S) in T'
    assert evaluate_m_query(script, "src", "Q", files={path: data}).headers == ["a", "b"]


def test_wrong_kind_bytes_are_refused_by_the_engine(people) -> None:
    path, _ = people
    with pytest.raises(TransformationError):
        evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q",
                         files={path: b"not a parquet file at all"})


def test_engine_row_or_cell_limit_refuses_the_table(people, monkeypatch) -> None:
    path, data = people
    monkeypatch.setattr(PQ, "MAX_CELLS", 2)
    with pytest.raises(TransformationError, match="this large"):
        evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})


def test_missing_pyarrow_is_an_explicit_refusal_not_a_crash(people, monkeypatch) -> None:
    path, data = people
    monkeypatch.setitem(__import__("sys").modules, "pyarrow", None)
    with pytest.raises(TransformationError) as caught:
        evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})
    assert "pyarrow" in str(caught.value) or "not supported" in str(caught.value)


# ---- kind fidelity (review of APP2): integer columns are whole numbers --------------------------------------------

def _int_file(tmp_path: Path, name: str = "ints.parquet") -> tuple[str, bytes]:
    table = pa.table({
        "i8": pa.array([1, -128, None], pa.int8()),
        "u8": pa.array([0, 255, None], pa.uint8()),
        "i64": pa.array([2 ** 53 + 1, -(2 ** 63), None], pa.int64()),
        "dur": pa.array([5, None, 7], pa.duration("s")),
        "u64": pa.array([1, 2, None], pa.uint64()),
        "f": pa.array([1.5, None, 2.0], pa.float64()),
        "dec": pa.array([Decimal("1.25"), None, Decimal("2.50")], pa.decimal128(10, 2)),
    })
    data = _parquet_bytes(table)
    path = tmp_path / name
    path.write_bytes(data)
    return str(path), data


def test_integer_columns_reach_the_app_as_whole_numbers(tmp_path: Path) -> None:
    path, data = _int_file(tmp_path)
    candidate = evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})
    assert candidate.column_types == {"i8": "whole_number", "u8": "whole_number", "i64": "whole_number",
                                      "dur": "whole_number", "u64": "decimal_number", "f": "decimal_number",
                                      "dec": "decimal_number"}
    assert candidate.rows[0]["i64"] == 2 ** 53 + 1  # exact, not a float
    assert isinstance(candidate.rows[0]["i64"], int)
    assert candidate.rows[0]["i8"] == 1 and candidate.rows[1]["u8"] == 255
    assert candidate.rows[2]["i64"] is None


def test_integer_arithmetic_group_and_typed_steps_work_on_parquet_integers(tmp_path: Path) -> None:
    path, data = _int_file(tmp_path)
    script = (
        f'let S = Parquet.Document(File.Contents("{path}")),\n'
        '    A = Table.AddColumn(S, "x", each [i8] + [u8] * 2, Int64.Type),\n'
        '    T = Table.TransformColumnTypes(A, {{"i64", Int64.Type}}),\n'
        '    G = Table.Group(T, {"f"}, {{"m", each List.Max([x]), Int64.Type}})\n'
        "in G"
    )
    candidate = evaluate_m_query(script, "src", "Q", files={path: data})
    assert candidate.headers == ["f", "m"]
    assert candidate.column_types["m"] == "whole_number"
    assert sorted(row["m"] for row in candidate.rows if row["m"] is not None) == [1, 382]


def test_table_schema_of_integer_columns_gives_the_type_names(tmp_path: Path) -> None:
    path, data = _int_file(tmp_path)
    script = (f'let S = Table.SelectColumns(Table.Schema(Parquet.Document(File.Contents("{path}"))), {{"Name", "TypeName"}}) in S')
    candidate = evaluate_m_query(script, "src", "Q", files={path: data})
    assert [(row["Name"], row["TypeName"]) for row in candidate.rows][:4] == [
        ("i8", "Int8.Type"), ("u8", "Byte.Type"), ("i64", "Int64.Type"), ("dur", "Int64.Type")]


def test_table_profile_of_int64_runs_and_of_int8_is_refused(tmp_path: Path) -> None:
    path, data = _int_file(tmp_path)
    int64_only = str(tmp_path / "i64.parquet")
    Path(int64_only).write_bytes(_parquet_bytes(pa.table({"Value": pa.array([1, 2, 3], pa.int64())})))
    ok = evaluate_m_query(f'let S = Table.Profile(Parquet.Document(File.Contents("{int64_only}"))) in S', "src", "Q",
                          files={int64_only: Path(int64_only).read_bytes()})
    assert ok.headers[0] == "Column"
    with pytest.raises(TransformationError, match="not supported by this engine yet"):
        evaluate_m_query(f'let S = Table.Profile(Parquet.Document(File.Contents("{path}"))) in S', "src", "Q",
                         files={path: data})  # the Int8 column is not a measured Profile type: refused, not guessed


# ---- friendly texts (review of APP2) ----------------------------------------------------------------------------

def test_corrupt_parquet_bytes_get_the_friendly_text(tmp_path: Path) -> None:
    path = str(tmp_path / "bad.parquet")
    for label, data in {"text": b"not a parquet file at all", "empty": b""}.items():
        with pytest.raises(TransformationError) as caught:
            evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})
        assert str(caught.value) == "This file is not a valid Parquet file.", label


def test_engine_parquet_error_text_is_kept_on_the_engine_path() -> None:
    from analytics_studio.m_engine import parquet_document as PD_
    from analytics_studio.m_engine import values as V

    with pytest.raises(V.MError) as caught:
        PD_._parquet_document(V.Binary(b"not a parquet file at all", solid=True))
    assert "Parquet.Document: class parquet::ParquetInvalidOrCorruptedFileException" in caught.value.message


def test_utf8_bom_json_gets_a_friendly_refusal(tmp_path: Path) -> None:
    path = str(tmp_path / "bom.json")
    data = b"\xef\xbb\xbf" + b'[{"a": 1}]'
    Path(path).write_bytes(data)
    with pytest.raises(TransformationError) as caught:
        evaluate_m_query(f'let S = Json.Document(File.Contents("{path}")), T = Table.FromRecords(S) in T', "src", "Q",
                         files={path: data})
    assert str(caught.value) == query_source.JSON_BOM_REFUSAL


def test_file_shape_text_lists_all_six_functions() -> None:
    for name in ("Csv.Document", "Excel.Workbook", "Parquet.Document", "Json.Document", "Folder.Files", "Folder.Contents"):
        assert name in FILE_SHAPE_REFUSAL


def test_bad_parquet_option_name_lists_the_allowed_names() -> None:
    with pytest.raises(TransformationError) as caught:
        script_file_reads('let S = Parquet.Document(File.Contents("C:\\x\\t.parquet"), [Foo=1]) in S')
    for name in ("MaxDepth", "LegacyColumnNameEncoding", "Compression"):
        assert name in str(caught.value)


def test_same_path_with_other_slashes_and_case_is_read_as_one_file(tmp_path: Path) -> None:
    script = ('let A = Parquet.Document(File.Contents("C:/Data/x.dat")), B = Json.Document(File.Contents("c:\\data\\X.dat")) '
              "in B")
    with pytest.raises(TransformationError, match="Read it one way"):
        script_file_reads(script)


def test_row_limit_is_checked_from_the_footer_before_any_row_is_read(tmp_path: Path, monkeypatch) -> None:
    table = pa.table({"c": pa.array(range(50), pa.int64())})
    path = str(tmp_path / "rows.parquet")
    data = _parquet_bytes(table)
    Path(path).write_bytes(data)
    monkeypatch.setattr(query_source, "MAX_DATA_ROWS", 10)
    with pytest.raises(TransformationError, match="row import limit"):
        evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})


def test_whole_query_storage_refusal_says_column_in_this_query(tmp_path: Path) -> None:
    table = pa.table({"t": pa.array([dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)], pa.timestamp("us", tz="UTC"))})
    path = str(tmp_path / "tz.parquet")
    data = _parquet_bytes(table)
    Path(path).write_bytes(data)
    with pytest.raises(TransformationError) as caught:
        evaluate_m_query(f'let S = Parquet.Document(File.Contents("{path}")) in S', "src", "Q", files={path: data})
    assert str(caught.value) == "A datetimezone column cannot be stored in this query."
