"""FIX11: Table.SelectRows is lazy in Power BI. A predicate error stays an error cell, so a try whose own result is the
SelectRows table succeeds in Power BI (c7_121 "key", c7_174 selrows_missing_col / selrows_div_zero, corpus7 REPORT item 1).
The engine used to return the otherwise fallback there. Rule: when the try body's value is that unforced SelectRows
table, the predicate error is raised as an engine refusal that try / otherwise / catch / [HasError] cannot hide.
Everywhere else the behaviour is unchanged: forced results (RowCount, cell reads) are caught as before, and an error
outside try still propagates as an error. Never a different value.
"""
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP = "is not supported by this engine yet"
LAZY = "The Table.SelectRows predicate error (Power BI evaluates it lazily and keeps error cells)"
T1 = 'let T = #table(type table [A = number], {{1},{2}}) in '
T3 = 'let T = #table(type table [A = number, B = text], {{1, "x"}, {2, "y"}, {0, "z"}}) in '


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def _refused(expr: str) -> bool:
    got = _run(expr)
    return got.startswith("ERR:") and LAZY in got and GAP in got


# c7_121 and c7_174 -------------------------------------------------------------------------------------------------

def test_c7_121_key_case_refuses_instead_of_ok():
    # Power BI: R(...) gives "ok" (the try succeeds). The engine used to give "Expression.Error".
    expr = ('let R = (f) => let t = try f() in if t[HasError] then t[Error][Reason] else "ok" in '
            'R(() => Table.SelectRows(#table({"A"}, {{1}}), each [B] = 1))')
    assert _refused(expr), _run(expr)


def test_c7_174_selrows_missing_col_refuses_not_fallback():
    # Power BI: Value.Is(...) is true. The engine used to return "fb".
    expr = (T3 + 'try Value.Is(Table.SelectRows(T, each [Nope] = 1), type table) otherwise "fb"')
    assert _refused(expr), _run(expr)


def test_c7_174_selrows_div_zero_is_true_no_error():
    # 1 / 0 is Infinity in Power BI (no error), so the predicate does not fail: true, as saved (c7_174).
    expr = (T3 + 'try Value.Is(Table.SelectRows(T, each 1 / [A] > 0), type table) otherwise "fb"')
    assert _run(expr) == "V:true", _run(expr)


def test_c7_174_addcolumn_under_try_unchanged():
    # Table.AddColumn inside try is measured equal to Power BI (true): this rule must not touch it.
    expr = (T3 + 'try Value.Is(Table.AddColumn(T, "C", each [Nope]), type table) otherwise "fb"')
    assert _run(expr) == "V:true", _run(expr)


# Variations ---------------------------------------------------------------------------------------------------------

def test_spec_example_try_otherwise_refuses():
    expr = ('let T = #table(type table [A = number], {{1},{2}}), R = try Table.SelectRows(T, each [Nope] = 1) '
            'otherwise #table(type table [A = number], {{99}}) in R')
    assert _refused(expr), _run(expr)


def test_try_catch_refuses():
    expr = (T1 + 'try Table.SelectRows(T, each [Nope] = 1) catch (e) => 99')
    assert _refused(expr), _run(expr)


def test_has_error_refuses():
    expr = (T1 + 'let r = try Table.SelectRows(T, each [Nope] = 1) in r[HasError]')
    assert _refused(expr), _run(expr)


def test_nested_try_refuses():
    expr = (T1 + 'try (try Table.SelectRows(T, each [Nope] = 1) otherwise 0) otherwise 5')
    assert _refused(expr), _run(expr)


def test_let_bound_selrows_under_try_refuses():
    expr = (T1 + 'try (let S = Table.SelectRows(T, each [Nope] = 1) in S) otherwise 99')
    assert _refused(expr), _run(expr)


def test_rowcount_forcing_inside_try_still_caught():
    # The try body's value is a number (forced): caught as before, same as Power BI (c7_175).
    assert _run(T1 + 'try Table.RowCount(Table.SelectRows(T, each [Nope] = 1)) otherwise 7') == "V:number:7"


def test_let_bound_rowcount_inside_try_still_caught():
    expr = (T1 + 'try (let S = Table.SelectRows(T, each [Nope] = 1) in Table.RowCount(S)) otherwise 7')
    assert _run(expr) == "V:number:7", _run(expr)


def test_outside_try_error_propagates_unchanged():
    got = _run(T1 + 'Table.SelectRows(T, each [Nope] = 1)')
    assert got.startswith("ERR:") and LAZY not in got and "wasn't found" in got, got


def test_user_function_returning_selrows_under_try_refuses():
    expr = (T1 + 'let f = () => Table.SelectRows(T, each [Nope] = 1) in try f() otherwise 99')
    assert _refused(expr), _run(expr)


def test_valid_predicate_under_try_is_the_table():
    # No predicate error: the try succeeds and the rule does not apply.
    got = _run(T1 + 'try Value.Is(Table.SelectRows(T, each [A] = 1), type table) otherwise "fb"')
    assert got == "V:true", got


def test_inner_unforced_selrows_inside_outer_rowcount_refuses():
    # The inner try's value is the unforced SelectRows table: refusal, and the outer try cannot hide it.
    expr = (T1 + 'try Table.RowCount(try Table.SelectRows(T, each [Nope] = 1)) otherwise 3')
    assert _refused(expr), _run(expr)  # the inner try refuses; the outer try must not hide it
