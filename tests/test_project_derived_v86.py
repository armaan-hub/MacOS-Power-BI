"""Format v86: the optional store.derived record on CSV store sources.

Every rule below is checked by calling the real validate_project. A broken rule shows as an
AssertionError (a project that should be refused was accepted, or the wrong reason was given).
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

from analytics_studio.project import (
    FORMAT_VERSION,
    ProjectFileError,
    UnsupportedProjectVersion,
    new_project,
    validate_project,
)
from analytics_studio.store import pq_plan

HASH = "a" * 64
# Format v88: the six value steps join the seven of v86 (remove_duplicates lists "columns" only as an optional field).
VALUE_STEP_FIELDS = {
    "filter_rows": {"op", "column", "operator", "value"},
    "remove_duplicates": {"op"},
    "remove_blank_rows": {"op"},
    "trim_text": {"op", "column"},
    "clean_text": {"op", "column"},
    "replace_value": {"op", "column", "value", "replacement"},
    "sort_rows": {"op", "column", "direction"},  # format v90
    "convert_type": {"op", "column", "type"},  # format v92
}


def _store(derived: Any = None) -> dict[str, Any]:
    store: dict[str, Any] = {
        "table": "src_s1_g1_d1",
        "row_count": 8,
        "headers": ["Region", "Sales"],
        "physical_types": ["text", "decimal"],
        "column_types": {"Region": "Text", "Sales": "Decimal"},
        "source_id": "s1",
        "data_file": "sales.npa.data",
        "fingerprint": {"size": 10, "mtime_ns": 20, "head_tail_sha256": HASH},
        "generation": 1,
        "duckdb_version": "1.4.0",
    }
    if derived is not None:
        store["derived"] = derived
    return store


def _derived() -> dict[str, Any]:
    return {
        "raw_table": "src_s1_g1",
        "raw_headers": ["Region", "Sales", "Qty"],
        "raw_physical_types": ["text", "decimal", "whole"],
        "raw_row_count": 10,
        "steps": [{"op": "remove_column", "column": "Qty"}],
    }


def _document(store: Any, kind: str = "csv", version: int | None = None) -> dict[str, Any]:
    document = new_project("derived")
    document["data_sources"] = [
        {"id": "s1", "name": "Sales", "kind": kind, "path": "sales.csv", "store": store}
    ]
    if version is not None:
        document["format_version"] = version
    return document


def _accepted(document: dict[str, Any]) -> dict[str, Any]:
    """Run the real validator on a document that must be accepted; a refusal is an AssertionError."""
    try:
        return validate_project(document)
    except ProjectFileError as exc:
        raise AssertionError(f"the project was refused but should be accepted: {exc}")


def _valid_document() -> dict[str, Any]:
    return _document(_store(_derived()))


def _refused(document: dict[str, Any], fragment: str) -> None:
    """Assert the real validator refuses the document and the reason contains the fragment."""
    try:
        validate_project(document)
    except ProjectFileError as exc:
        assert fragment in str(exc), f"refused for another reason: {exc}"
        return
    except Exception as exc:
        raise AssertionError(f"the validator crashed instead of refusing: {type(exc).__name__}: {exc}")
    raise AssertionError(f"the project was accepted but should be refused ({fragment!r})")


def _edit(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    document = _valid_document()
    change(document["data_sources"][0]["store"]["derived"])
    return document


# ------------------------------------------------------------------ accept cases

def test_format_version_is_87() -> None:
    assert FORMAT_VERSION == 95


def test_valid_derived_record_is_accepted_and_kept_verbatim() -> None:
    validated = _accepted(_valid_document())
    assert validated["format_version"] == 95
    assert validated["data_sources"][0]["store"]["derived"] == _derived()


def test_every_whitelisted_step_shape_is_accepted() -> None:
    steps = [
        {"op": "rename_column", "column": "Qty", "new_name": "Count"},
        {"op": "remove_column", "column": "Qty"},
        {"op": "keep_columns", "columns": ["Region", "Sales"]},
        {"op": "reorder_columns", "columns": ["Sales", "Region"]},
        {"op": "duplicate_column", "column": "Sales", "new_name": "Sales2"},
        {"op": "keep_top_rows", "count": 5},
        {"op": "remove_top_rows", "count": 0},
    ]
    document = _edit(lambda derived: derived.update(steps=steps))
    assert _accepted(document)["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_validator_step_table_matches_the_engine_table() -> None:
    from analytics_studio.project import STORE_DERIVED_STEP_FIELDS

    assert {op: set(fields) for op, fields in STORE_DERIVED_STEP_FIELDS.items()} == {**pq_plan._STEP_FIELDS, **VALUE_STEP_FIELDS}


def test_v86_project_without_derived_validates_like_v85() -> None:
    plain = _document(_store())
    as_v85 = copy.deepcopy(plain)
    as_v85["format_version"] = 85
    assert _accepted(as_v85) == _accepted(plain)
    assert "derived" not in _accepted(plain)["data_sources"][0]["store"]


# ------------------------------------------------------------------ one test per rule

def test_rule_only_csv_sources_may_have_derived() -> None:
    parquet_store = _store()
    parquet_store["source_arrow_types"] = ["string", "decimal128(18, 2)"]
    _accepted(_document(parquet_store, kind="parquet"))  # valid without derived
    parquet_store["derived"] = _derived()
    _refused(_document(parquet_store, kind="parquet"), "CSV source")


def test_rule_derived_must_be_an_object() -> None:
    _refused(_document(_store(["not", "an", "object"])), "JSON object")


def test_rule_derived_has_no_unknown_key() -> None:
    _refused(_edit(lambda d: d.update(extra=1)), "unknown derived key 'extra'")


def test_rule_derived_has_every_key() -> None:
    for key in ("raw_table", "raw_headers", "raw_physical_types", "raw_row_count", "steps"):
        document = _edit(lambda d, key=key: d.pop(key))
        _refused(document, f"derived {key!r} field")


def test_store_refuses_any_other_new_key() -> None:
    store = _store(_derived())
    store["derived_steps"] = []
    _refused(_document(store), "unknown key 'derived_steps'")


def test_rule_raw_table_is_a_valid_store_table_name() -> None:
    for bad in ("", "   ", "__internal", "src_s1\x00g1", "src\ns1", 7, None):
        _refused(_edit(lambda d, bad=bad: d.update(raw_table=bad)), "raw_table")


def test_rule_raw_table_starts_with_src_and_has_no_padding() -> None:
    for bad in ("tmp_s1_g1", "sales_table", " src_s1_g1", "src_s1_g1 ", "xsrc_s1_g1"):
        _refused(_edit(lambda d, bad=bad: d.update(raw_table=bad)), "valid store table name")
    # The store compares names without ASCII case (drop_unreferenced does), so upper case is fine.
    _accepted(_edit(lambda d: d.update(raw_table="SRC_S1_G1")))


def test_rule_raw_table_differs_from_the_table() -> None:
    _refused(_edit(lambda d: d.update(raw_table="src_s1_g1_d1")), "differ from the table")
    # The store compares names without ASCII case, so a case-only difference is the same table.
    _refused(_edit(lambda d: d.update(raw_table="SRC_S1_G1_D1")), "differ from the table")


def test_rule_raw_headers_are_unique_under_ascii_folding() -> None:
    document = _edit(lambda d: d.update(
        raw_headers=["Region", "Sales", "SALES"], raw_physical_types=["text", "decimal", "whole"]))
    _refused(document, "unique derived raw header names")
    # A non-ASCII case difference is not folded, so these two names are different.
    accepted = _edit(lambda d: d.update(
        raw_headers=["Region", "é", "É"], raw_physical_types=["text", "text", "text"]))
    _accepted(accepted)


def test_rule_at_most_512_raw_headers() -> None:
    names = [f"c{number}" for number in range(513)]
    _refused(_edit(lambda d: d.update(raw_headers=names, raw_physical_types=["text"] * 513)), "at most 512")
    _accepted(_edit(lambda d: d.update(raw_headers=names[:512], raw_physical_types=["text"] * 512)))


def test_rule_raw_headers_are_non_empty_text() -> None:
    for bad in (["Region", ""], ["Region", 3]):
        document = _edit(lambda d, bad=bad: d.update(
            raw_headers=bad, raw_physical_types=["text", "text"]))
        _refused(document, "every derived raw header to be a non-empty text name")
    document = _edit(lambda d: d.update(raw_headers="Region", raw_physical_types=["text"] * 6))
    _refused(document, "raw_headers to be a list")


def test_rule_raw_physical_types_match_the_raw_headers() -> None:
    _refused(_edit(lambda d: d.update(raw_physical_types=["text", "decimal"])), "one entry per raw header")
    _refused(_edit(lambda d: d.update(raw_physical_types=["text", "decimal", "blob"])), "raw_physical_types from")


def test_rule_raw_row_count_is_a_non_negative_whole_number() -> None:
    for bad in (-1, 1.5, "10", True, None):
        _refused(_edit(lambda d, bad=bad: d.update(raw_row_count=bad)), "raw_row_count")
    _accepted(_edit(lambda d: d.update(raw_row_count=0)))


def test_rule_steps_is_a_non_empty_list() -> None:
    for bad in ([], None, "remove_column", {"op": "remove_column", "column": "Qty"}):
        _refused(_edit(lambda d, bad=bad: d.update(steps=bad)), "non-empty list")


def test_rule_each_step_is_an_object() -> None:
    _refused(_edit(lambda d: d.update(steps=["remove_column"])), "step 1 to be a JSON object")


def test_rule_step_op_is_on_the_whitelist() -> None:
    for op in ("filter_rows_advanced", "change_type", "sort_rows_by_columns", 5, None):
        _refused(_edit(lambda d, op=op: d.update(steps=[{"op": op, "column": "Qty"}])), "unsupported operation")


def test_rule_step_has_exactly_the_engine_fields() -> None:
    cases = [
        {"op": "remove_column"},
        {"op": "remove_column", "column": "Qty", "extra": 1},
        {"op": "rename_column", "column": "Qty"},
        {"op": "keep_top_rows", "columns": ["a"]},
        {"op": "keep_columns", "column": "a"},
    ]
    for step in cases:
        _refused(_edit(lambda d, step=step: d.update(steps=[step])), "missing or unsupported fields")


def test_rule_step_values_have_the_right_type() -> None:
    cases = [
        ({"op": "remove_column", "column": ""}, "column to be a non-empty text name"),
        ({"op": "remove_column", "column": 4}, "column to be a non-empty text name"),
        ({"op": "rename_column", "column": "Qty", "new_name": "  "}, "new_name to be a non-empty text name"),
        ({"op": "keep_columns", "columns": "Qty"}, "columns to be a list"),
        ({"op": "keep_columns", "columns": ["Qty", ""]}, "columns to be a list"),
        ({"op": "keep_top_rows", "count": -1}, "count to be a whole number"),
        ({"op": "keep_top_rows", "count": 1_000_001}, "count to be a whole number"),
        ({"op": "keep_top_rows", "count": True}, "count to be a whole number"),
        ({"op": "remove_top_rows", "count": 2.5}, "count to be a whole number"),
    ]
    for step, fragment in cases:
        _refused(_edit(lambda d, step=step: d.update(steps=[step])), fragment)
    for count in (100_000, 100_001, 1_000_000):  # E1a-4: up to the store's row limit
        _accepted(_edit(lambda d, count=count: d.update(steps=[{"op": "remove_top_rows", "count": count}])))


def test_rule_a_step_list_is_capped() -> None:
    from analytics_studio.project import STORE_DERIVED_MAX_STEPS

    assert STORE_DERIVED_MAX_STEPS == 256
    step = {"op": "keep_top_rows", "count": 1}
    _accepted(_edit(lambda d: d.update(steps=[dict(step) for _ in range(STORE_DERIVED_MAX_STEPS)])))
    _refused(_edit(lambda d: d.update(steps=[dict(step) for _ in range(STORE_DERIVED_MAX_STEPS + 1)])),
             "at most 256 derived steps")


def test_rule_column_lists_in_a_step_are_not_empty_or_repeated() -> None:
    for op in ("keep_columns", "reorder_columns"):
        _refused(_edit(lambda d, op=op: d.update(steps=[{"op": op, "columns": []}])), "one or more different names")
        _refused(_edit(lambda d, op=op: d.update(steps=[{"op": op, "columns": ["Sales", "Sales"]}])),
                 "one or more different names")
        _refused(_edit(lambda d, op=op: d.update(steps=[{"op": op, "columns": ["Sales", " Sales"]}])),
                 "one or more different names")
        _accepted(_edit(lambda d, op=op: d.update(steps=[{"op": op, "columns": ["Sales", "Region"]}])))


def test_rule_derived_cannot_sit_beside_source_arrow_types() -> None:
    store = _store(_derived())
    store["source_arrow_types"] = ["string", "decimal128(18, 2)"]
    _refused(_document(store), "source_arrow_types")
    del store["derived"]
    _accepted(_document(store))  # the arrow types alone are valid, so the derived record is the cause


def test_rule_second_step_is_checked_too() -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, {"op": "sort_rows_by_columns"}]
    _refused(_edit(lambda d: d.update(steps=steps)), "step 2 with an unsupported operation")


def test_rule_derived_headers_stay_unique_under_ascii_folding() -> None:
    store = _store(_derived())
    store["headers"] = ["Region", "REGION"]
    _refused(_document(store), "need unique header names")


def test_rule_transform_steps_stay_empty_for_store_sources() -> None:
    document = _valid_document()
    document["data_sources"][0]["transform_steps"] = [{"op": "remove_column", "column": "Qty"}]
    _refused(document, "must not have transform steps")
    document["data_sources"][0]["transform_steps"] = []
    _accepted(document)


# ------------------------------------------------------------------ versions and round trip

def test_v85_project_migrates_to_v87_with_only_the_version_changed() -> None:
    document = _document(_store(), version=85)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert document == before, "the input document was changed"
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 87
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"] == _store()


def test_rule_a_file_marked_v85_or_older_cannot_carry_derived() -> None:
    # No build before v86 writes the record, so a file that claims an older version and has one is
    # refused by the migration (the same record is accepted at v86).
    for version in (85, 84, 50):
        _refused(_document(_store(_derived()), version=version), "before format version 86")
    _accepted(_document(_store(_derived()), version=86))


def test_v84_project_walks_the_whole_chain_to_v87() -> None:
    document = _document(_store(), version=84)
    assert _accepted(document)["format_version"] == 95


def test_version_88_is_refused_with_the_supports_up_to_87_text() -> None:
    document = _valid_document()
    document["format_version"] = 101  # UX4.7: 100 is now the newest version this build reads (a file above it is refused)
    try:
        validate_project(document)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 100" in str(exc), str(exc)
        return
    raise AssertionError("format version 88 was accepted")


def test_round_trip_through_json_keeps_derived() -> None:
    first = _accepted(_valid_document())
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"] == _derived()
    assert json.dumps(second, sort_keys=True) == text


def test_new_project_is_written_as_v87() -> None:
    assert new_project()["format_version"] == 95


# ------------------------------------------------------------------ v87: the raised count limit needs a newer build

def _derived_with_steps() -> dict[str, Any]:
    derived = _derived()
    derived["steps"] = [
        {"op": "remove_column", "column": "Qty"},
        {"op": "keep_top_rows", "count": 100_000},
        {"op": "remove_top_rows", "count": 3},
    ]
    return derived


def test_a_v86_file_on_disk_loads_and_migrates_to_v87_keeping_its_derived_steps(tmp_path) -> None:
    from analytics_studio.project import load_project

    document = _document(_store(_derived_with_steps()), version=86)
    path = tmp_path / "old.aproj"
    path.write_text(json.dumps(document), encoding="utf-8")
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["format_version"] == 95
    assert loaded["data_sources"][0]["store"]["derived"] == _derived_with_steps()
    expected = copy.deepcopy(document)
    expected["format_version"] = 87
    assert loaded == _accepted(expected)


def test_a_project_saved_by_this_build_reports_v87_with_a_large_count(tmp_path) -> None:
    from analytics_studio.project import save_project

    derived = _derived_with_steps()
    derived["steps"].append({"op": "keep_top_rows", "count": 1_000_000})
    path = tmp_path / "new.aproj"
    save_project(path, _document(_store(derived), version=86))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    assert on_disk["data_sources"][0]["store"]["derived"]["steps"][-1] == {"op": "keep_top_rows", "count": 1_000_000}


def test_a_file_with_format_88_raises_unsupported_and_never_falls_back_to_the_backup(tmp_path) -> None:
    from analytics_studio.project import UnsupportedProjectVersion, load_project, save_project

    path = tmp_path / "newer.aproj"
    save_project(path, _document(_store(_derived())))
    save_project(path, _document(_store(_derived())))  # the second save leaves a good .bak copy
    assert (tmp_path / "newer.aproj.bak").is_file()
    newer = json.loads(path.read_text(encoding="utf-8"))
    newer["format_version"] = 101  # UX4.7: 100 is now the newest version this build reads
    path.write_text(json.dumps(newer), encoding="utf-8")
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 100" in str(exc), str(exc)
        return
    raise AssertionError("a format 88 file was opened (or fell back to the backup copy)")


def test_a_saved_count_of_1000000_is_accepted_and_1000001_is_refused_for_both_row_ops() -> None:
    from analytics_studio.project import STORE_DERIVED_MAX_STEP_COUNT

    assert STORE_DERIVED_MAX_STEP_COUNT == 1_000_000
    for op in ("keep_top_rows", "remove_top_rows"):
        _accepted(_edit(lambda d, op=op: d.update(steps=[{"op": op, "count": 1_000_000}])))
        _refused(_edit(lambda d, op=op: d.update(steps=[{"op": op, "count": 1_000_001}])), "count to be a whole number")


def test_the_v86_to_v87_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v86_to_v87

    document = _document(_store(_derived_with_steps()), version=86)
    before = copy.deepcopy(document)
    migrated = _migrate_v86_to_v87(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 87
    assert migrated == expected
