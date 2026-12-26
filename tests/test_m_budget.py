"""LIM1: a deterministic work budget for M evaluation, checked at every entry point.

The budget counts evaluation steps, list items and table rows, and text or binary characters for one run. A run past
its limit stops with EvaluationLimit, which each entry point turns into a refusal that changes nothing. Tests here use
small limits (monkeypatched base constants or keyword overrides) and an injected clock, so no test depends on the
machine's speed or on the real default memory. The one test that uses the real default limits is the last one group:
it runs the saved answers and the real-query corpus with the default budget active.
"""

from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import traceback
import weakref
from copy import deepcopy
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import budget as B
from tests import m_budget_plugin as M_BUDGET
from analytics_studio.m_engine import text as TEXT
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate, root_env
from analytics_studio.m_engine.parser import parse
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.m_script_step import output_types, run_m_script
from analytics_studio.m_script_view import preview_step
from analytics_studio.project import validate_project
from analytics_studio.transformations import TransformationError, _add_custom_column

from m_budget_corpus import C as CORPUS, T, cand

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
REPEAT_60M = 'Text.Repeat("a", 60000000)'


@pytest.fixture
def small_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(B, "STEP_BASE", 20_000)
    monkeypatch.setattr(B, "ITEM_BASE", 20_000)
    monkeypatch.setattr(B, "CHAR_BASE", 1_000_000)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["Analytics Studio tests"])


@pytest.fixture
def controller(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from analytics_studio.controller import StudioController

    return StudioController(qapp, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def sales_candidate(count: int = 4) -> ImportCandidate:
    headers = ["a"]
    return ImportCandidate(kind="csv", headers=headers, rows=[{"a": str(i)} for i in range(count)],
                           options={"name": "Sales"}, notices=[], column_types={"a": "text"})


# 1. each measured runaway case is refused with the right limit name, through create_query_from_script
RUNAWAY = [
    ("nested lists", "let x = List.Accumulate({1..1000000}, 0, (s, c) => s + List.Sum({1..1000000})) in x",
     "list size"),
    ("text repeat per row", 'let t = #table({"a"}, List.Transform({1..1000}, each {"x"})), '
     f'r = Table.AddColumn(t, "b", each {REPEAT_60M}) in r', "text size"),
    ("split of many parts", 'let x = Text.Split(Text.Repeat(",", 500000), ",") in x', "list size"),
    ("large table", "let x = #table({\"a\"}, List.Transform({1..1999999}, each {_})) in x", "list size"),
    ("steps", "let x = List.Accumulate({1..3000}, 0, (s, c) => s + c) in x", "steps"),
]


@pytest.mark.parametrize("label, script, limit_name", RUNAWAY, ids=[case[0] for case in RUNAWAY])
def test_runaway_query_is_refused_by_limit_name(small_limits, monkeypatch, controller, label, script, limit_name):
    if limit_name == "steps":
        monkeypatch.setattr(B, "STEP_BASE", 1_000)
    before = deepcopy(controller._project)
    assert controller.create_query_from_script("Runaway", script) is False
    assert controller._project == before
    with pytest.raises(TransformationError) as info:
        evaluate_m_query(script, "src", "Runaway")
    assert f"({limit_name} limit)" in str(info.value)
    assert not B.active()


# 2. the same inside try ... otherwise and inside a lazy record field: still refused
def test_budget_stop_is_not_caught_by_try_otherwise(monkeypatch):
    monkeypatch.setattr(B, "STEP_BASE", 1_000)
    script = "let x = try List.Accumulate({1..1000}, 0, (s, c) => s + c) otherwise 1 in x"
    with pytest.raises(TransformationError) as info:
        evaluate_m_query(script, "src", "Q")
    assert "(steps limit)" in str(info.value)


def test_budget_stop_inside_a_lazy_field_is_refused(small_limits):
    script = f"let r = [a = {REPEAT_60M}], x = try r[a] otherwise \"fallback\" in x"
    with pytest.raises(TransformationError) as info:
        evaluate_m_query(script, "src", "Q")
    assert "(text size limit)" in str(info.value)


# 3. each entry point refuses and changes nothing; the custom column does not fall back to the small evaluator
def test_script_step_entry_points_refuse(small_limits):
    script = f'let Source = #"Sales", Out = Table.FromRows({{{{{REPEAT_60M}}}}}, {{"b"}}) in Out'
    types = {"a": "text"}
    with pytest.raises(TransformationError) as info:
        run_m_script(sales_candidate(), script, "Source", types)
    assert "(text size limit)" in str(info.value)
    with pytest.raises(TransformationError) as info:
        output_types(["a"], types, script, "Source")
    assert "(text size limit)" in str(info.value)
    with pytest.raises(TransformationError) as info:
        preview_step(sales_candidate(), script, "Source", types, "Out")
    assert "(text size limit)" in str(info.value)
    assert not B.active()


def test_custom_column_refuses_and_does_not_fall_back(small_limits):
    # 3,000,000 characters per row: over the 1,000,000 test limit, small enough that a fallback run stays small
    with pytest.raises(TransformationError) as info:
        _add_custom_column(cand(), "Big", 'Text.Repeat("a", 3000000)', column_types=dict(T))
    assert "(text size limit)" in str(info.value)
    assert not B.active()


def test_lazy_output_cells_are_inside_the_script_step_budget(small_limits):
    # the output cells of Table.AddColumn are read after the run (stored_table): that read must be budgeted too
    script = 'let Source = #"Sales", Out = Table.AddColumn(Source, "b", each Text.Repeat("a", 3000000)) in Out'
    with pytest.raises(TransformationError) as info:
        run_m_script(sales_candidate(), script, "Source", {"a": "text"})
    assert "(text size limit)" in str(info.value)
    assert not B.active()


def test_reading_a_big_table_per_row_is_not_charged_as_steps(monkeypatch):
    # Table.RowCount(Source) per row reads the 3,000-row table 3,000 times. A charge of len // 10 per read would be
    # 900,000 steps; the limit here is 100,000 + 200 x 3,000 = 700,000.
    monkeypatch.setattr(B, "STEP_BASE", 100_000)
    script = 'let Source = #"Sales", Out = Table.AddColumn(Source, "n", each Table.RowCount(Source)) in Out'
    result = run_m_script(sales_candidate(3000), script, "Source", {"a": "text"})
    assert len(result.rows) == 3000
    assert {row["n"] for row in result.rows} == {3000}


def test_big_read_checks_the_clock(monkeypatch):
    monkeypatch.setattr(B, "BIG_READ", 50)  # a scaled-down "10,000 items"
    readings = iter([0.0] + [61.0] * 1000)  # the deadline is read at the start; the next read is past 60 s
    node = parse("let L = {1..100}, x = List.Accumulate({1..20}, 0, (s, c) => s + List.Count(L)) in x")
    with pytest.raises(B.EvaluationLimit) as info:
        with B.limit(clock=lambda: next(readings), steps=10**9):
            evaluate(node, root_env())
    assert info.value.limit == "time"
    assert not B.active()


def test_small_reads_do_not_check_the_clock(monkeypatch):
    readings = iter([0.0] + [61.0] * 1000)  # every later reading is past the deadline
    node = parse("let L = {1..20}, x = List.Accumulate({1..20}, 0, (s, c) => s + List.Count(L)) in x")
    with B.limit(clock=lambda: next(readings)):
        value = evaluate(node, root_env())
    assert value.value == 400  # 20 reads of a 20-item list: nothing past BIG_READ, so the clock is never read


def test_column_list_is_built_once_per_table(monkeypatch):
    # 300 rows, each reading the 300-row column: 90,000 items if every read builds the list again.
    # The limit here is 2,000 + 100 x 300 = 32,000 items.
    monkeypatch.setattr(B, "ITEM_BASE", 2_000)
    script = 'let Source = #"Sales", Out = Table.AddColumn(Source, "n", each List.Count(Source[a])) in Out'
    result = run_m_script(sales_candidate(300), script, "Source", {"a": "text"})
    assert {row["n"] for row in result.rows} == {300}


def test_column_list_cache_never_serves_another_table(monkeypatch):
    monkeypatch.setattr(B, "ITEM_BASE", 2_000)
    script = ('let Source = #"Sales", Kept = Table.SelectRows(Source, each [a] <> "0"), '
              'Out = Table.AddColumn(Source, "n", each List.Count(Kept[a])) in Out')
    result = run_m_script(sales_candidate(300), script, "Source", {"a": "text"})
    assert {row["n"] for row in result.rows} == {299}


def test_input_text_does_not_count_against_the_character_limit(monkeypatch):
    # 300 rows of 300 characters: 90,000 characters of input and 90,000 of output. The limit is scaled to 1,000
    # characters with no per-row allowance, so it passes only because the input text size is allowed for.
    monkeypatch.setattr(B, "CHAR_BASE", 1_000)
    monkeypatch.setattr(B, "CHAR_PER_ROW", 0)
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "x" * 300} for _ in range(300)],
                                options={"name": "Sales"}, notices=[], column_types={"a": "text"})
    script = 'let Source = #"Sales", Out = Table.AddColumn(Source, "b", each Text.Upper([a])) in Out'
    result = run_m_script(candidate, script, "Source", {"a": "text"})
    assert {row["b"] for row in result.rows} == {"X" * 300}


def test_custom_column_over_input_text_is_not_refused(monkeypatch):
    monkeypatch.setattr(B, "CHAR_BASE", 1_000)
    monkeypatch.setattr(B, "CHAR_PER_ROW", 0)
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "x" * 300} for _ in range(300)],
                                options={"name": "Sales"}, notices=[], column_types={"a": "text"})
    out = _add_custom_column(candidate, "one", "1", column_types={"a": "text"})
    assert len(out.rows) == 300


@pytest.mark.parametrize("label, expression", [
    ("pad start", 'Text.PadStart("a", 5000)'),  # 5,000 characters
    ("pad end", 'Text.PadEnd("a", 5000)'),
    ("combine", 'Text.Combine({"a", "b", "c"}, "' + "-" * 1200 + '")'),  # 2,403 characters
    ("replace", '"' + "a" * 300 + '", "a", "' + "b" * 100 + '"'),  # 30,000 characters
], ids=["pad start", "pad end", "combine", "replace"])
def test_text_functions_refuse_before_building_the_result(monkeypatch, label, expression):
    monkeypatch.setattr(B, "CHAR_BASE", 2_000)
    monkeypatch.setattr(B, "CHAR_PER_ROW", 0)
    if label == "replace":
        expression = "Text.Replace(" + expression + ")"
    built = []
    real = TEXT._from_units

    def spy(units):
        built.append(len(units))
        return real(units)

    monkeypatch.setattr(TEXT, "_from_units", spy)
    with pytest.raises(TransformationError) as info:
        evaluate_m_query(f"let x = #table({{\"a\"}}, {{{{{expression}}}}}) in x", "src", "Q")
    assert "(text size limit)" in str(info.value)
    assert built == [], f"{label}: a result was built before the refusal"


def test_records_count_their_fields_as_items(monkeypatch):
    # 100 records of 5 fields. Without the fields: 100 + 100 items = 200 and the limit of 400 passes.
    # With them: 700 items, refused. The 10-record version passes with the same limit.
    monkeypatch.setattr(B, "ITEM_BASE", 400)
    # FIX28d: the items are lazy, so the records are built (and charged) when each item is read
    many = 'let L = List.Transform({1..100}, each [a=1,b=2,c=3,d=4,e=5]) in #table({"a"}, {{List.Sum(List.Transform(L, each [a]))}})'
    few = 'let L = List.Transform({1..10}, each [a=1,b=2,c=3,d=4,e=5]) in #table({"a"}, {{List.Sum(List.Transform(L, each [a]))}})'
    with pytest.raises(TransformationError) as info:
        evaluate_m_query(many, "src", "Q")
    assert "(list size limit)" in str(info.value)
    assert len(evaluate_m_query(few, "src", "Q").rows) == 1


# 4. a project holding a runaway query opens; the other table loads; save keeps the script
def test_project_with_runaway_query_opens_and_keeps_its_script(small_limits, controller, qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings

    from analytics_studio.controller import StudioController

    good = "let x = #table({\"a\"}, {{1}}) in x"
    bad = f"let r = Table.FromRows({{{{{REPEAT_60M}}}}}, {{\"b\"}}) in r"
    document = deepcopy(controller._project)
    for source_id, name, script in [("bad1", "Bad", bad), ("ok1", "Good", good)]:
        document["data_sources"].append({"id": source_id, "name": name, "query_name": name, "kind": "m_query",
                                         "m_script": script, "transform_steps": []})
        document["model"]["tables"].append({"id": source_id, "name": name, "source_id": source_id,
                                            "column_types": {}})
    controller._project = validate_project(document)
    path = tmp_path / "budget.aproj"
    assert controller._save_to(path)
    reopened = StudioController(qapp, QSettings(str(tmp_path / "again.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr("analytics_studio.controller.QMessageBox.critical", lambda *a, **k: None)
    monkeypatch.setattr("analytics_studio.controller.QMessageBox.warning", lambda *a, **k: None)
    assert reopened.open_project_path(path)
    assert "bad1" in reopened._source_load_errors
    assert "stopped" in reopened._source_load_errors["bad1"]
    assert "ok1" not in reopened._source_load_errors
    again = tmp_path / "saved-again.aproj"
    assert reopened._save_to(again)
    saved = next(item for item in json.loads(again.read_text(encoding="utf-8"))["data_sources"] if item["id"] == "bad1")
    assert saved["m_script"] == bad


# 5. a refused run leaves no budget active: the next small query succeeds
def test_refused_run_leaves_no_budget_behind(small_limits):
    with pytest.raises(TransformationError):
        evaluate_m_query(f"let r = {REPEAT_60M} in r", "src", "Q")
    assert not B.active()
    parsed = evaluate_m_query('let x = #table({"a"}, {{1}, {2}}) in x', "src", "Q")
    assert len(parsed.rows) == 2


# 6. input size scales the limit: a per-row query over the base limit passes with enough input rows
def test_per_row_work_over_the_base_passes_with_input_rows(monkeypatch):
    monkeypatch.setattr(B, "ITEM_BASE", 1_000)
    per_row = 'let Source = #"Sales", Out = Table.AddColumn(Source, "b", each List.Count({1..30})) in Out'
    with pytest.raises(TransformationError) as info:
        evaluate_m_query('let x = List.Sum(List.Transform({1..50}, each List.Count({1..30}))) in x', "src", "Q")  # FIX28d: read
    assert "(list size limit)" in str(info.value)
    result = run_m_script(sales_candidate(50), per_row, "Source", {"a": "text"})
    assert len(result.rows) == 50


# 7. a nested use keeps the outer budget and its counters
def test_nested_budget_keeps_the_outer_counters():
    with B.limit(items=100) as outer:
        B.items(60)
        with B.limit(items=1) as inner:
            assert inner is outer
            assert outer.items == 60
        assert B.active()
        with pytest.raises(B.EvaluationLimit) as info:
            B.items(50)
    assert info.value.limit == "list size"
    assert not B.active()


# 8. backstop: a clock that is past the limit stops the run at the next check
def test_clock_backstop_stops_the_run():
    readings = iter([0.0] + [61.0] * 10)  # the deadline is read at the start; the first check is past 60 s

    with pytest.raises(B.EvaluationLimit) as info:
        with B.limit(clock=lambda: next(readings), steps=10**9):
            for _ in range(5000):
                B.step()
    assert info.value.limit == "time"
    assert not B.active()


def test_budget_stays_stopped_after_the_first_refusal():
    with B.limit(steps=5) as budget:
        with pytest.raises(B.EvaluationLimit):
            for _ in range(10):
                B.step()
        with pytest.raises(B.EvaluationLimit):
            B.step(0)
        assert budget.stopped == "steps"


# the repo's own text helper is charged before it allocates: Text.Split checks the part count before any part exists
def test_text_split_checks_the_part_count_before_building_parts(small_limits, monkeypatch):
    calls = []
    real = TEXT._from_units

    def counting(units):
        calls.append(len(units))
        return real(units)

    monkeypatch.setattr(TEXT, "_from_units", counting)
    with pytest.raises(TransformationError) as info:
        evaluate_m_query('let x = Text.Split(Text.Repeat(",", 500000), ",") in x', "src", "Q")
    assert "(list size limit)" in str(info.value)
    assert calls == [500000]  # only the Text.Repeat result was converted; no part of the split was built


# 9. SAFETY FOR REAL WORK: the saved answers and the real-query corpus under the DEFAULT budget
def test_real_query_corpus_fits_the_default_budget():
    stopped = []
    for label, script in CORPUS.items():
        try:
            run_m_script(cand(), script, "Source", dict(T))
        except TransformationError as exc:
            if "This query was stopped" in str(exc):
                stopped.append((label, str(exc)))
    assert stopped == []


def test_saved_answer_batteries_fit_the_default_budget(tmp_path):
    """The batteries themselves run once, in the main run, under the fixture of tests/m_budget_plugin.py (UX21.B3).

    Here: the fixture covers every one of these files, and one small file in a child run shows that it is wired in (the
    counters are recorded) and that a query past a limit fails its test."""
    files = M_BUDGET.budget_files()
    assert files and {path.name for path in files} == {p.name for p in TESTS.glob("test_m_*.py")} - {"test_m_budget.py"}
    assert [path.name for path in files if not M_BUDGET.applies(path)] == []
    assert not M_BUDGET.applies(Path(__file__))
    meter = tmp_path / "meter.txt"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LIM1_METER_FILE=str(meter), PYTHONPATH=str(ROOT))
    env.pop("LIM1_STEPS", None)
    command = [sys.executable, "-m", "pytest", "tests/test_m_engine_fixes_212.py", "-q", "-p", "no:cacheprovider"]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, result.stdout[-2000:]
    rows = [tuple(int(v) for v in line.split()) for line in meter.read_text(encoding="utf-8").splitlines()]
    assert rows and max(row[0] for row in rows) > 1, "no test recorded its counters"
    stopped = subprocess.run(command, cwd=ROOT, env=dict(env, LIM1_STEPS="1"), capture_output=True, text=True, timeout=100)
    assert stopped.returncode == 1 and "EvaluationLimit" in stopped.stdout, stopped.stdout[-2000:]


# LIM1 fix: a table and its cached column lists are freed after the run
@pytest.mark.parametrize("script", [
    'let Source = #"Sales", A = Table.AddColumn(Source, "b", each [a]), L = List.Count(A[b]), '
    'Out = Table.AddColumn(A, "n", each L) in Out',
    'let Source = #"Sales", A = Table.AddColumn(Source, "b", each [a] & "x"), '
    'Out = Table.AddColumn(Source, "n", each List.Count(A[b])) in Out',
], ids=["column read twice", "computed column unread"])
def test_tables_are_freed_after_the_run(monkeypatch, script):
    refs = []
    real = V.Table.__post_init__

    def recording(table):
        refs.append(weakref.ref(table))
        real(table)

    monkeypatch.setattr(V.Table, "__post_init__", recording)
    for _ in range(3):
        assert len(run_m_script(sales_candidate(50), script, "Source", {"a": "text"}).rows) == 50
    gc.collect()
    assert refs
    assert [ref for ref in refs if ref() is not None] == []


# LIM1 fix: a result that is the product of two sizes is refused before it is built. The refusal must come from the
# will_items / will_chars call in the named function, not from the charge made when the finished value is created.
# All sizes are small: the limit is below the product and above what the inputs need.
K100 = "K = {1..100}"
T100 = 'T = Table.FromColumns({{1..100}}, {"k"})'
ITEM_PRODUCTS = [
    ("_expand_list_column",
     f'let {K100}, {T100}, A = Table.AddColumn(T, "l", each K) in Table.ExpandListColumn(A, "l")'),
    ("_expand_table_column",
     f'let {T100}, A = Table.AddColumn(T, "t", each T) in Table.ExpandTableColumn(A, "t", {{"k"}}, {{"k2"}})'),
    ("combine_tables", f"let {T100} in Table.Combine(List.Repeat({{T}}, 100))"),
    ("_transform_many", f"let {K100} in List.TransformMany(K, each K, (a, b) => b)"),
    ("_unpivot_table",
     'let N = List.Transform({1..100}, each "c" & Text.From(_)), T = Table.FromRows(List.Repeat({{1..100}}, 100), N) '
     'in Table.Unpivot(T, N, "a", "v")'),
    ("_zip", f"let {K100} in List.Zip(List.Repeat({{K}}, 100))"),
    ("_from_columns",
     f'let {K100}, N = List.Transform(K, each "c" & Text.From(_)) in Table.FromColumns(List.Repeat({{K}}, 100), N)'),
    ("_expand_record_column",
     f'let {T100}, N = List.Transform({{1..100}}, each "f" & Text.From(_)), R = Record.FromList({{1..100}}, N), '
     'A = Table.AddColumn(T, "r", each R) in Table.ExpandRecordColumn(A, "r", N)'),
    ("_split_column",
     f'let {T100}, A = Table.AddColumn(T, "s", each "a,b"), N = List.Transform({{1..100}}, each "n" & Text.From(_)) '
     'in Table.SplitColumn(A, "s", Splitter.SplitTextByDelimiter(","), N)'),
    ("_pivot",
     'let N = List.Transform({1..100}, each "p" & Text.From(_)), '
     'T = #table({"g", "a", "v"}, List.Transform({1..100}, each {_, "p" & Text.From(_), _})) '
     'in Table.Pivot(T, N, "a", "v")'),
    ("_select_columns",
     f'let {T100}, N = List.Transform({{1..100}}, each "c" & Text.From(_)) '
     'in Table.SelectColumns(T, N, MissingField.UseNull)'),
    ("_table_from_records",
     'let N = List.Transform({1..100}, each "f" & Text.From(_)), R = Record.FromList({1..100}, N) '
     'in Table.FromRecords(List.Repeat({R}, 100))'),
    ("_list_random", "List.Random(10000, 1)"),
    ("_text_to_list", 'Text.ToList(Text.Repeat("a", 10000))'),
    ("_text_split_any", 'Text.SplitAny(Text.Repeat(",", 10000), ",;")'),
    ("_binary_to_list", 'Binary.ToList(Text.ToBinary(Text.Repeat("a", 10000)))'),
    ("_lines_from_text", 'Lines.FromText(Text.Repeat("#(lf)", 10000))'),
]
LONG = 'List.Repeat({Text.Repeat("a", 100)}, 200)'
CHAR_PRODUCTS = [
    ("_text_format", 'Text.Format(Text.Repeat("#{0}", 200), {Text.Repeat("b", 100)})'),
    ("_lines_to_text", f"Lines.ToBinary({LONG})"),
    ("_lines_to_text", f"Lines.ToText({LONG})"),
    ("combine", f'Combiner.CombineTextByDelimiter(",")({LONG})'),
    ("_json_join", f"Json.FromValue({LONG})"),
    ("_uri_build_query", 'Uri.BuildQueryString(Record.FromList(List.Repeat({Text.Repeat("a", 100)}, 200), '
     'List.Transform({1..200}, each "q" & Text.From(_))))'),
]


def refusing_frames(expression: str, **limits) -> list:
    node = parse(expression)
    with pytest.raises(B.EvaluationLimit) as info:
        with B.limit(**limits):
            evaluate(node, root_env())
    return [frame.name for frame in traceback.extract_tb(info.value.__traceback__)][-4:]


@pytest.mark.parametrize("function, expression", ITEM_PRODUCTS, ids=[case[0] for case in ITEM_PRODUCTS])
def test_item_products_are_refused_before_they_are_built(function, expression):
    assert refusing_frames(expression, items=5_000) == [function, "will_items", "will_items", "stop"]


@pytest.mark.parametrize("function, expression", CHAR_PRODUCTS,
                         ids=["format", "lines to binary", "lines to text", "combiner", "json", "query string"])
def test_text_products_are_refused_before_they_are_built(function, expression):
    assert refusing_frames(expression, chars=5_000) == [function, "will_chars", "will_chars", "stop"]


@pytest.mark.parametrize("expression, expected", [
    ('Lines.ToText({"a", "b"}, ";")', "a;b;"),
    ('Lines.ToText({}, ";")', ""),
    ('Text.Format("x#{0}y#{1}", {"A", 2})', "xAy2"),
    ('Text.FromBinary(Json.FromValue({1, [a = "b"], {}}))', '[1,{"a":"b"},[]]'),
    ('Combiner.CombineTextByDelimiter(",")({"a", "b,c"})', 'a,"b,c"'),
])
def test_checked_text_functions_give_the_same_result(expression, expected):
    with B.limit():
        assert evaluate(parse(expression), root_env()).value == expected


# LIM1 fix: the limits and their input allowances
def test_default_limits_grow_with_the_input():
    with B.limit() as base:
        assert (base.max_steps, base.max_items, base.max_chars, base.deadline - base.clock() <= 60.0) == \
            (60_000_000, 12_000_000, 100_000_000, True)
    with B.limit(input_rows=1_000, input_cells=5_000, input_chars=3_000) as used:
        assert used.max_steps == 60_000_000 + 200 * 1_000
        assert used.max_items == 12_000_000 + 20 * 5_000
        assert used.max_chars == 100_000_000 + 500 * 1_000 + 8 * 3_000
    assert B.SECONDS == 60.0


@pytest.mark.parametrize("entry", ["run", "preview", "custom column"])
def test_entry_points_pass_the_input_size(monkeypatch, entry):
    seen = []
    real = B._Budget.__init__

    def recording(self, max_steps, max_items, max_chars, seconds, clock):
        seen.append((max_steps, max_items, max_chars))
        real(self, max_steps, max_items, max_chars, seconds, clock)

    monkeypatch.setattr(B._Budget, "__init__", recording)
    rows = [{"a": "xyz", "b": "pq"} for _ in range(10)]
    candidate = ImportCandidate(kind="csv", headers=["a", "b"], rows=rows, options={"name": "Sales"}, notices=[],
                                column_types={"a": "text", "b": "text"})
    types = {"a": "text", "b": "text"}
    script = 'let Source = #"Sales", Out = Table.FirstN(Source, 2) in Out'
    if entry == "run":
        run_m_script(candidate, script, "Source", types)
    elif entry == "preview":
        preview_step(candidate, script, "Source", types, "Out")
    else:
        _add_custom_column(candidate, "one", "1", column_types=types)
    assert seen[-1] == (60_000_000 + 200 * 10, 12_000_000 + 20 * 20, 100_000_000 + 500 * 10 + 8 * 50)


# The review's wide tables, scaled to a tenth of the rows and a tenth of the item base: 10 filter steps each
@pytest.mark.parametrize("columns, count", [(100, 500), (50, 1_000)], ids=["5000x100 scaled", "10000x50 scaled"])
def test_wide_table_with_ten_filter_steps_passes(monkeypatch, columns, count):
    monkeypatch.setattr(B, "ITEM_BASE", B.ITEM_BASE // 10)
    headers = [f"c{i}" for i in range(columns)]
    candidate = ImportCandidate(kind="csv", headers=headers, rows=[{h: 1 for h in headers} for _ in range(count)],
                                options={"name": "Sales"}, notices=[], column_types={})
    steps = ['A0 = Source'] + [f"A{i} = Table.SelectRows(A{i - 1}, each [c0] >= 0)" for i in range(1, 11)]
    script = 'let Source = #"Sales", ' + ", ".join(steps) + " in A10"
    result = run_m_script(candidate, script, "Source", {h: "whole_number" for h in headers})
    assert len(result.rows) == count


def test_upper_joined_to_lower_of_the_input_passes(monkeypatch):
    # Only the allowance per input character is left (no base, no per-row part): 100 rows of 300 characters
    monkeypatch.setattr(B, "CHAR_BASE", 0)
    monkeypatch.setattr(B, "CHAR_PER_ROW", 0)
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "x" * 300} for _ in range(100)],
                                options={"name": "Sales"}, notices=[], column_types={"a": "text"})
    out = _add_custom_column(candidate, "n", "Text.Length(Text.Upper([a]) & Text.Lower([a]))",
                             column_types={"a": "text"})
    assert {row["n"] for row in out.rows} == {"600"}
