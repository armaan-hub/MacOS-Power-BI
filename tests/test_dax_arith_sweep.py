"""The arithmetic families of the rules tool (tools/store_engine_diff.py, Stage C4b).

The sweep compares every arithmetic row (the plan of dax_sql) with the in-memory engine by EXACT identity: the same
Python class, the same value (tolerance 0), the same sign of a zero and of a NaN, the same report text. These tests
run slices of the families at several seeds, show that the tool itself catches a wrong combiner (mutants through
monkeypatch), and pin the committed baseline. Nothing here asserts on elapsed time.
"""

from __future__ import annotations

import json
import zlib
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.store import dax_arith
from tools import store_engine_diff as tool
from tools.store_engine_diff import (
    arith_family_counts, build_sweep_catalog, evaluate_sweep_policy, run_sweep, values_identical, with_filter_context,
)

BASELINE = json.loads((Path(tool.__file__).resolve().parent / "store_engine_diff_baseline.json").read_text("utf-8"))
D = Decimal
FAMILIES = (
    "arith_pairs", "arith_literal", "arith_divide", "arith_divide_alt", "arith_unary", "arith_precedence",
    "arith_reference", "arith_context", "arith_group", "arith_group_own_column", "arith_group_context",
    "arith_int_beyond_53", "arith_blank_int", "arith_refused", "arith_min_max", "arith_subnormal",
)


def static_refused(results: list[dict[str, Any]]) -> set[str]:
    """The refused rows that the baseline pins: every refusal except the zero MIN or MAX divisor guard (data dependent)."""
    zero = dax_arith.REASON_ARITH_SIGNED_ZERO_DIVISOR
    return {
        r["id"] for r in results
        if r["status"].startswith("refused") and not (r["status"] == "refused-guard" and zero in str(r["reason"] or ""))
    }


def arith_only(row: dict[str, Any]) -> bool:
    return row["shape"].startswith("arith_")


def slice_of(index: int, parts: int) -> Any:
    return lambda row: arith_only(row) and zlib.crc32(row["id"].encode("utf-8")) % parts == index


# ---------------------------------------------------------------------------------------------------
# the catalog
# ---------------------------------------------------------------------------------------------------
def test_arithmetic_rows_are_opt_in_and_the_default_catalog_is_unchanged() -> None:
    plain = build_sweep_catalog()
    assert not any(arith_only(r) for r in plain)
    with_arith = build_sweep_catalog(arithmetic=True)
    assert [r["id"] for r in with_arith[: len(plain)]] == [r["id"] for r in plain]
    assert len(with_arith) - len(plain) == sum(arith_family_counts(with_arith).values())


def test_arithmetic_ids_are_unique_stable_and_built_from_the_content() -> None:
    first, second = build_sweep_catalog(arithmetic=True), build_sweep_catalog(arithmetic=True)
    assert [r["id"] for r in first] == [r["id"] for r in second]
    assert len({r["id"] for r in first}) == len(first)
    arith = [r for r in first if arith_only(r)]
    assert all("seed" not in r["id"] and r["id"].startswith(r["shape"] + ": ") for r in arith)
    assert set(arith_family_counts(first)) == set(FAMILIES)


def test_family_counts_are_the_committed_ones() -> None:
    counts = arith_family_counts()
    assert counts == BASELINE["arith_family_counts"]
    assert counts["arith_pairs"] == 12 * 12 * 4
    assert counts["arith_literal"] == 12 * 10 * 4 * 2
    assert counts["arith_divide"] == 12 * 12
    assert sum(counts.values()) >= 3000


def test_a_measure_reference_row_names_its_measures_in_its_id() -> None:
    rows = [r for r in build_sweep_catalog(arithmetic=True) if r["shape"] == "arith_reference"]
    assert rows and all(" | measures " in r["id"] and r["measures"] for r in rows)
    assert len({r["id"] for r in rows}) == len(rows)


def test_the_leaf_pool_has_the_twelve_leaves_of_the_brief() -> None:
    assert len(tool.ARITH_LEAVES) == 12
    for needed in ("SUM(t[sw])", "SUM(t[sd])", "AVERAGE(t[sw])", "AVERAGE(t[sd])", "MIN(t[sw])", "MAX(t[sd])", "COUNTROWS(t)",
                   "COUNT(t[sd])", "COUNTA(t[st])", "DISTINCTCOUNT(t[st])", "CALCULATE(SUM(t[sd]), t[sw] > 5)"):
        assert needed in tool.ARITH_LEAVES
    assert tool.ARITH_BLANK_LEAF in tool.ARITH_LEAVES


# ---------------------------------------------------------------------------------------------------
# the exact comparison
# ---------------------------------------------------------------------------------------------------
def test_values_identical_is_exact_with_signs() -> None:
    assert values_identical(D("1.5"), D("1.5"))
    assert not values_identical(D("1.5"), D("1.5000000000000002"))
    assert not values_identical(D(0), D("-0"))  # a zero of the other sign
    assert values_identical(D("-0"), D("-0"))
    nan, neg_nan = D("NaN"), D("-NaN")
    assert values_identical(nan, D("NaN")) and values_identical(neg_nan, D("-NaN"))
    assert not values_identical(nan, neg_nan)
    assert not values_identical(nan, D(0))
    assert values_identical(D("Infinity"), D("Infinity")) and not values_identical(D("Infinity"), D("-Infinity"))
    assert values_identical(None, None) and not values_identical(None, D(0))
    assert not values_identical(D(1), 1)  # the same value of another class
    assert not values_identical(D("0.1"), D("0.10000000000000000555111512312578270211815834045410156250"))


def test_the_old_tolerance_is_not_used_by_the_identity() -> None:
    a = D("1.000000000000001")
    assert tool.exact_values_agree(1.0, a)  # the old catalog tolerance (float engine value) still accepts it
    assert not values_identical(D(1), a)


@pytest.mark.parametrize("text,wrapped", [
    ("CALCULATE(SUM(t[a]), t[b] = 1)", True),
    ("CALCULATE(SUM(t[a]), t[b] = \")\")", True),
    ("CALCULATE(SUM(t[a]), t[b] = 1) / CALCULATE(SUM(t[a]), t[c] = 2)", False),
    ("CALCULATE(SUM(t[a]), t[b] = 1) + 1", False),
    ("CALCULATE(SUM(t[a]), t[b] = 1) * (2)", False),
    ("CALCULATE(SUM(t[a]), t[b] = \"(\") / SUM(t[a])", False),
    ("CALCULATE(SUM(t[a]), t[b)] = 1)", True),
    ("SUM(t[a])", False),
])
def test_with_filter_context_adds_the_filter_to_a_single_calculate_only(text: str, wrapped: bool) -> None:
    out = with_filter_context(text, ("t[k] = 5",))
    if wrapped:
        assert out == text[:-1] + ", t[k] = 5)"
    else:
        assert out == f"CALCULATE({text}, t[k] = 5)"


# ---------------------------------------------------------------------------------------------------
# the sweep itself: every arithmetic row, in slices (any order, any worker)
# ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("seed", [1, 7, 42])
def test_every_arithmetic_row_is_same_or_a_baselined_refusal(seed: int) -> None:
    parts = 12
    index = (seed * 5) % parts
    data = run_sweep(rows=300, seed=seed, arithmetic=True, row_filter=slice_of(index, parts))
    results = data["sweep_results"]
    assert len(results) >= 200, len(results)
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    refused = static_refused(results)
    assert refused <= set(BASELINE["sweep_refused"]), sorted(refused - set(BASELINE["sweep_refused"]))
    assert sum(1 for r in results if r["status"] == "same") >= 100


@pytest.mark.parametrize("family", FAMILIES)
def test_each_family_has_no_difference_at_seed_one(family: str) -> None:
    data = run_sweep(rows=300, seed=1, arithmetic=True, row_filter=lambda r: r["shape"] == family)
    results = data["sweep_results"]
    assert len(results) == BASELINE["arith_family_counts"][family]
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    assert data["arith_families"][family]["differs"] == 0
    refused = static_refused(results)
    assert refused <= set(BASELINE["sweep_refused"])
    # exact: at seed 1 and 300 rows a row is "same", or a zero MIN or MAX divisor refusal (named, not pinned), or one of the
    # pinned static refusals of its own family (no row may be refused that the pin does not list, none may go missing)
    pinned = {i for i in BASELINE["sweep_refused_by_rows"]["300"] if i.startswith(family + ": ")}
    assert refused == pinned, sorted(refused ^ pinned)[:3]
    odd = [
        (r["id"], r["status"]) for r in results
        if r["status"] != "same" and r["id"] not in pinned
        and not (r["status"] == "refused-guard" and dax_arith.REASON_ARITH_SIGNED_ZERO_DIVISOR in str(r["reason"] or ""))
    ]
    assert not odd, odd[:3]
    if family == "arith_refused":
        assert all(r["status"] == "refused-whitelist" and r["reason"] for r in results)


def test_the_refused_set_is_the_same_at_other_sizes_and_seeds() -> None:
    wanted = lambda r: r["shape"] in ("arith_refused", "arith_group_own_column", "arith_group_context", "arith_reference")  # noqa: E731
    one = run_sweep(rows=300, seed=1, arithmetic=True, row_filter=wanted)["sweep_results"]
    other = run_sweep(rows=700, seed=19, arithmetic=True, row_filter=wanted)["sweep_results"]
    refused = lambda rows: {r["id"] for r in rows if r["status"].startswith("refused")}  # noqa: E731
    assert refused(one) == refused(other) and refused(one)


# ---------------------------------------------------------------------------------------------------
# the tool catches a wrong combiner (mutants through monkeypatch)
# ---------------------------------------------------------------------------------------------------
def count_differs(rows_filter: Any, seed: int = 1) -> int:
    data = run_sweep(rows=300, seed=seed, arithmetic=True, row_filter=rows_filter)
    assert data["sweep_results"]
    return sum(1 for r in data["sweep_results"] if r["status"] == "differs")


def test_a_combiner_that_does_not_wrap_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    assert count_differs(lambda r: r["shape"] == "arith_int_beyond_53") == 0
    monkeypatch.setattr(dax_arith, "_int64_wrap", lambda op, left, right: dax_arith._binary_value(op, left, right))
    assert count_differs(lambda r: r["shape"] == "arith_int_beyond_53") > 0


def test_a_combiner_that_never_converts_to_double_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dax_arith, "_double_operation", lambda op, left, right: None)
    assert count_differs(lambda r: r["shape"] == "arith_pairs" and " / " in r["id"]) > 0


def test_a_combiner_that_keeps_the_sign_of_a_zero_in_the_result_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dax_arith, "bare_result", lambda value: value)
    assert count_differs(lambda r: r["shape"] == "arith_unary" or r["shape"] == "arith_precedence") > 0


def test_a_reference_typed_as_a_known_number_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    real = dax_arith.evaluate

    def typed(tree: Any, values: Any) -> Any:
        if tree[0] == "ref":
            inner = real(tree[1], values)
            return dax_arith.Num("double", inner.value)
        return real(tree, values)

    monkeypatch.setattr(dax_arith, "evaluate", typed)
    assert count_differs(lambda r: r["shape"] == "arith_reference") > 0


def test_a_wrong_blank_rule_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    real = dax_arith.combine

    def blank_plus_is_zero_plus(op: str, left: Any, right: Any) -> Any:
        if op == "+" and left.value is None and right.value is not None:
            return real(op, dax_arith.Num(left.kind, D(0)), right)  # 0 + x as a double loses the exact digits
        return real(op, left, right)

    monkeypatch.setattr(dax_arith, "combine", blank_plus_is_zero_plus)
    assert count_differs(lambda r: r["shape"] == "arith_pairs" and r["id"].startswith("arith_pairs: CALCULATE(SUM(t[sd]), t[scat]")) > 0


# ---------------------------------------------------------------------------------------------------
# the exit policy: row counts and refused ids of the arithmetic families are pinned
# ---------------------------------------------------------------------------------------------------
def test_policy_fails_when_an_arithmetic_family_loses_a_row() -> None:
    results = [{"id": f"arith_pairs: {n}", "shape": "arith_pairs", "status": "same"} for n in range(3)]
    ok = evaluate_sweep_policy(results, {"sweep_refused": [], "arith_family_counts": {"arith_pairs": 3}})
    assert ok == (0, [])
    code, messages = evaluate_sweep_policy(results[:2], {"sweep_refused": [], "arith_family_counts": {"arith_pairs": 3}})
    assert code == 1 and "family row counts" in messages[0]
    code, _ = evaluate_sweep_policy(results, {"sweep_refused": [], "arith_family_counts": {"arith_pairs": 3, "arith_x": 1}})
    assert code == 1


def test_policy_fails_on_a_new_arithmetic_refusal_and_on_a_difference() -> None:
    base = {"sweep_refused": ["arith_refused: a"], "arith_family_counts": {"arith_refused": 2}}
    good = [
        {"id": "arith_refused: a", "shape": "arith_refused", "status": "refused-whitelist"},
        {"id": "arith_refused: b", "shape": "arith_refused", "status": "same"},
    ]
    assert evaluate_sweep_policy(good, base) == (0, [])
    new_refusal = [good[0], {**good[1], "status": "refused-planner"}]
    assert evaluate_sweep_policy(new_refusal, base)[0] == 1
    differs = [good[0], {**good[1], "status": "differs", "error": "engine 1 vs plan 2"}]
    code, messages = evaluate_sweep_policy(differs, base)
    assert code == 1 and "sweep failures" in messages[0]


def test_forced_wrong_arithmetic_row_exits_1() -> None:
    row_id = "arith_pairs: SUM(t[sw]) + COUNTROWS(t)"
    clean = run_sweep(rows=300, seed=1, arithmetic=True, row_filter=lambda r: r["id"] == row_id)
    assert [r["status"] for r in clean["sweep_results"]] == ["same"]
    wrong = run_sweep(
        rows=300, seed=1, arithmetic=True, overrides={"forced_wrong_sweep_row": row_id},
        row_filter=lambda r: r["id"] == row_id,
    )
    assert [r["status"] for r in wrong["sweep_results"]] == ["differs"]
    assert evaluate_sweep_policy(wrong["sweep_results"], {"sweep_refused": []})[0] == 1


def test_the_baseline_lists_every_arithmetic_refusal_of_the_catalog_rules() -> None:
    refused = set(BASELINE["sweep_refused"])
    names = [i for i in refused if i.startswith("arith_refused: ")]
    assert len(names) == len(tool.ARITH_REFUSED_SHAPES)  # one id per shape that must stay refused
    assert any(i.startswith("arith_group_own_column: ") for i in refused)


# ---------------------------------------------------------------------------------------------------
# C4b fix 2: the policy of small tables, and the divisors that read MIN or MAX
# ---------------------------------------------------------------------------------------------------
ZERO_TEXT = "REFUSED: " + dax_arith.REASON_ARITH_SIGNED_ZERO_DIVISOR
SMALL_BASE = {"sweep_refused": ["arith_pairs: pinned"], "sweep_refused_by_rows": {"300": ["arith_pairs: pinned"]}}


def small(rows_: list[dict[str, Any]], size: int) -> tuple[int, list[str]]:
    return evaluate_sweep_policy(rows_, SMALL_BASE, size)


def row(row_id: str, status: str, reason: str | None = None) -> dict[str, Any]:
    return {"id": row_id, "shape": "arith_pairs", "status": status, "reason": reason, "error": None}


@pytest.mark.parametrize("size", [1, 5, 12, 20, 39, 40, 41, 149])
def test_below_150_rows_a_refusal_is_in_the_300_row_set_or_a_zero_divisor_guard(size: int) -> None:
    assert small([row("arith_pairs: pinned", "refused-whitelist", "r"), row("arith_pairs: a", "same")], size) == (0, [])
    assert small([row("arith_pairs: pinned", "same")], size) == (0, [])  # fewer refusals than the 300-row set is fine
    guard = row("arith_pairs: z", "refused-guard", ZERO_TEXT)
    assert small([guard, row("arith_pairs: a", "same")], size) == (0, [])
    code, messages = small([row("arith_pairs: new", "refused-guard", "REFUSED: the group-by column holds a non-ASCII whitespace cell")], size)
    assert code == 1 and "outside the 300-row baseline set" in messages[0]
    code, _ = small([row("arith_pairs: new", "refused-planner", ZERO_TEXT)], size)  # the zero reason counts only as a guard refusal
    assert code == 1
    code, messages = small([row("arith_pairs: odd", "weird")], size)
    assert code == 1 and "neither same nor refused" in messages[0]


def test_from_150_rows_the_static_refused_set_is_exact_and_zero_guards_are_free() -> None:
    exact = {**SMALL_BASE, "sweep_refused_by_rows": {"300": ["arith_pairs: pinned"], "150": ["arith_pairs: pinned", "arith_pairs: q"]}}
    pinned_row, other_pin = row("arith_pairs: pinned", "refused-whitelist", "r"), row("arith_pairs: q", "refused-planner", "r")
    zero = row("arith_pairs: z", "refused-guard", ZERO_TEXT)
    assert evaluate_sweep_policy([pinned_row, other_pin], exact, 150) == (0, [])
    assert evaluate_sweep_policy([pinned_row, other_pin, zero], exact, 150) == (0, [])  # a zero guard is allowed, any number
    assert evaluate_sweep_policy([pinned_row, other_pin, zero, row("arith_pairs: z2", "refused-guard", ZERO_TEXT)], exact, 150) == (0, [])
    assert evaluate_sweep_policy([pinned_row, zero], exact, 150)[0] == 1  # a pinned static refusal went missing
    new_static = row("arith_pairs: w", "refused-guard", "REFUSED: the group-by column holds a non-ASCII whitespace cell")
    code, messages = evaluate_sweep_policy([pinned_row, other_pin, new_static], exact, 150)
    assert code == 1 and "refused set changed" in messages[0]  # another reason, not pinned: fails
    assert evaluate_sweep_policy([pinned_row, other_pin], exact, 300)[0] == 1  # another size: its own set (here the 300-row one)
    assert evaluate_sweep_policy([pinned_row], exact, 149) == (0, [])  # below 150 a pinned refusal that did not fire is fine (row is same)


@pytest.mark.parametrize("size", [40, 41, 60, 149, 300])
def test_a_differs_exits_1_at_every_size(size: int) -> None:
    results = [row("arith_pairs: a", "same"), {**row("arith_pairs: b", "differs"), "error": "engine 1 vs plan 2"}]
    code, messages = evaluate_sweep_policy(results, SMALL_BASE, size)
    assert code == 1 and "sweep failures" in messages[0]


@pytest.mark.parametrize("size", [5, 39, 40, 41, 150])
def test_an_unexpected_refusal_with_another_reason_exits_1_at_every_size(size: int) -> None:
    base = {**SMALL_BASE, "sweep_refused_by_rows": {"300": ["arith_pairs: pinned"], "150": ["arith_pairs: pinned"]}}
    results = [row("arith_pairs: pinned", "refused-whitelist", "r"), row("arith_pairs: new", "refused-guard", "REFUSED: some other guard")]
    assert evaluate_sweep_policy(results, base, size)[0] == 1
    results[1] = row("arith_pairs: new", "refused-guard", ZERO_TEXT)  # the same row refused by the zero-divisor guard: allowed
    assert evaluate_sweep_policy(results, base, size) == (0, [])


@pytest.mark.parametrize("size,seed", [(40, 3), (41, 5), (60, 1)])
def test_the_sweep_has_no_difference_and_the_policy_passes_where_the_zero_guard_moves(size: int, seed: int) -> None:
    # these sizes and seeds broke the old exact pin (data dependent zero MIN or MAX refusals in grouped rows)
    data = run_sweep(rows=size, seed=seed, arithmetic=True)
    assert data["sweep_counts"]["differs"] == 0 and data["sweep_counts"]["sql-error"] == 0 and data["sweep_counts"]["crash"] == 0
    assert tool.evaluate_exit_policy(data, BASELINE) == (0, [])


def test_the_policy_has_no_seed_input() -> None:
    import inspect
    assert "seed" not in inspect.signature(evaluate_sweep_policy).parameters


@pytest.mark.parametrize("size,seed", [(5, 2), (5, 5), (12, 1), (12, 2), (12, 7), (20, 3)])
def test_the_min_max_rows_pass_the_small_table_policy(size: int, seed: int) -> None:
    wanted = lambda r: r["shape"] in ("arith_min_max", "arith_subnormal")  # noqa: E731
    results = run_sweep(rows=size, seed=seed, arithmetic=True, row_filter=wanted)["sweep_results"]
    assert len(results) == BASELINE["arith_family_counts"]["arith_min_max"] + BASELINE["arith_family_counts"]["arith_subnormal"]
    policy = {k: v for k, v in BASELINE.items() if k != "arith_family_counts"}
    assert evaluate_sweep_policy(results, policy, size) == (0, [])
    assert all(r["status"] != "differs" for r in results)


def test_a_zero_min_divisor_is_refused_not_counted_as_same_and_a_non_zero_one_is_same() -> None:
    zero = run_sweep(rows=300, seed=1, arithmetic=True, row_filter=lambda r: r["id"] == "arith_min_max: COUNTROWS(t) / CALCULATE(MIN(t[sw]), t[sw] = 0)")
    assert [r["status"] for r in zero["sweep_results"]] == ["refused-guard"]
    assert dax_arith.REASON_ARITH_SIGNED_ZERO_DIVISOR in zero["sweep_results"][0]["reason"]
    plain = run_sweep(rows=300, seed=1, arithmetic=True, row_filter=lambda r: r["id"] == "arith_min_max: COUNTROWS(t) / MIN(t[sw])")
    assert [r["status"] for r in plain["sweep_results"]] == ["same"]  # the over-blocking text rule refused this row


# ---------------------------------------------------------------------------------------------------
# S3.2 T1a: IF and VAR/RETURN combiner families + seeded random slicers
# ---------------------------------------------------------------------------------------------------
def test_if_var_catalog_and_seeded_slicer_contexts() -> None:
    plain = build_sweep_catalog()
    with_if_var = build_sweep_catalog(if_var=True)
    added = [r for r in with_if_var if r["shape"] in tool.IF_VAR_FAMILIES]
    assert len(with_if_var) - len(plain) == len(added)
    assert {r["shape"] for r in added} == set(tool.IF_VAR_FAMILIES)
    assert len({r["id"] for r in with_if_var}) == len(with_if_var)
    assert all("seed" not in r["id"] for r in added)

    contexts = tool.seeded_slicer_contexts()
    assert () in contexts
    assert ('t[scat] = "ZZZ"',) in contexts  # empties table
    assert ("t[sw] = 99",) in contexts  # empty-group slicer
    assert ('t[scat] = ""',) in contexts and ('t[sb] = ""',) in contexts  # blank-only-group slicers
    assert any(len(c) >= 2 for c in contexts) and all(len(c) <= 3 for c in contexts)
    assert contexts == tool.seeded_slicer_contexts()  # deterministic


@pytest.mark.parametrize("size,seed", [(300, 1), (300, 7), (40, 42)])
def test_if_var_sweep_matches_engine_identically(size: int, seed: int) -> None:
    wanted = lambda r: r["shape"] in tool.IF_VAR_FAMILIES  # noqa: E731
    data = run_sweep(rows=size, seed=seed, arithmetic=False, if_var=True, row_filter=wanted)
    results = data["sweep_results"]
    assert results
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    refused_rows = [r for r in results if r["shape"] == "if_var_refused"]
    assert len(refused_rows) == len(BASELINE["if_var_refused"])
    assert all(r["status"] == "refused-whitelist" and r["reason"] for r in refused_rows)
    assert {r["id"] for r in refused_rows} == set(BASELINE["if_var_refused"])
    answered_rows = [r for r in results if r["shape"] != "if_var_refused"]
    # a text IN with a text group key refuses at execute time when a key holds special letters (data dependent, not pinned)
    assert all(r["status"] == "same" or (r["status"] == "refused-guard" and r["reason"]) for r in answered_rows), [
        (r["id"], r["status"], r["reason"]) for r in answered_rows if r["status"] not in ("same", "refused-guard")
    ][:5]


@pytest.mark.parametrize("seed", [1, 7])
def test_all_clear_sweep_matches_engine_identically(seed: int) -> None:
    """S3.2 T1b: ALL / REMOVEFILTERS families, the engine reference under a REAL outer filter context."""
    wanted = lambda r: r["shape"] in tool.ALL_FAMILIES  # noqa: E731
    data = run_sweep(rows=300, seed=seed, arithmetic=False, all_clear=True, row_filter=wanted)
    results = data["sweep_results"]
    assert len(results) > 300
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    refused = [r for r in results if r["status"].startswith("refused")]
    assert all(r["reason"] for r in refused)
    static = {r["id"] for r in results if r["status"] in tool._STATIC_REFUSAL_STATUSES}
    assert static == set(BASELINE["all_refused"])
    assert not any(r["status"] == "differs" for r in results)


def test_if_var_sweep_catches_wrong_branch_type_unification_and_blank_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mutant 1: unifying IF(c, int, double) as int instead of double causes int64 wrap difference
    orig_unify = dax_arith._unify_if_kind
    monkeypatch.setattr(dax_arith, "_unify_if_kind", lambda t, e: "int" if t == "int" and e == "double" else orig_unify(t, e))
    data = run_sweep(
        rows=300, seed=1, if_var=True,
        row_filter=lambda r: r["id"] == "if_3arg: IF(SUM(t[sw]) > 0, 2, 1.5) * 4611686018427387904",
    )
    assert data["sweep_counts"]["differs"] == 1
    monkeypatch.undo()

    # Mutant 2: treating BLANK() as unequal to 0 breaks if_blank
    real_eval_cond = dax_arith._eval_cond

    def bad_blank_cmp(cond: Any, leaf_values: Any) -> bool:
        if cond[0] == "cmp":
            l_val = dax_arith.evaluate(cond[2], leaf_values).value
            r_val = dax_arith.evaluate(cond[3], leaf_values).value
            if l_val is None or r_val is None:
                return False
        return real_eval_cond(cond, leaf_values)

    monkeypatch.setattr(dax_arith, "_eval_cond", bad_blank_cmp)
    blank_data = run_sweep(rows=300, seed=1, if_var=True, row_filter=lambda r: r["shape"] == "if_blank")
    assert blank_data["sweep_counts"]["differs"] > 0


# ---------------------------------------------------------------------------------------------------
# S3.2 T2: SUMX / AVERAGEX row-expression sweep + pinned refused-guard reasons
# ---------------------------------------------------------------------------------------------------
def test_iter_agg_catalog_and_guard_reasons_are_pinned() -> None:
    plain = build_sweep_catalog()
    with_iter = build_sweep_catalog(iter_agg=True)
    added = [r for r in with_iter if r["shape"] in tool.ITER_FAMILIES]
    assert len(with_iter) - len(plain) == len(added)
    assert {r["shape"] for r in added} == set(tool.ITER_FAMILIES)
    assert len({r["id"] for r in with_iter}) == len(with_iter)
    assert all("seed" not in r["id"] for r in added)
    assert set(BASELINE["allowed_guard_reasons"]) == set(tool.ALLOWED_GUARD_REASONS)


@pytest.mark.parametrize("size,seed", [(300, 1), (300, 7), (40, 42)])
def test_iter_agg_sweep_matches_engine_identically(size: int, seed: int) -> None:
    wanted = lambda r: r["shape"] in tool.ITER_FAMILIES  # noqa: E731
    data = run_sweep(rows=size, seed=seed, iter_agg=True, row_filter=wanted)
    results = data["sweep_results"]
    assert len(results) >= 400
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    policy_base: dict[str, Any] = {
        "sweep_refused": [],
        "allowed_guard_reasons": BASELINE["allowed_guard_reasons"],
        "iter_refused": BASELINE["iter_refused"],
    }
    assert evaluate_sweep_policy(results, policy_base, size) == (0, [])
    if size >= tool.SWEEP_EXACT_MIN_ROWS:
        static = {r["id"] for r in results if r["status"] in tool._STATIC_REFUSAL_STATUSES}
        assert static == set(BASELINE["iter_refused"])


def test_policy_rejects_unpinned_refused_guard_reason() -> None:
    good = [
        {"id": "iter_combiner: a", "shape": "iter_combiner", "status": "refused-guard",
         "reason": "REFUSED: " + dax_arith.REASON_ARITH_SIGNED_ZERO_DIVISOR, "error": None},
    ]
    assert evaluate_sweep_policy(good, {"sweep_refused": [], "allowed_guard_reasons": list(tool.ALLOWED_GUARD_REASONS)}, 40) == (0, [])
    bad = [
        {"id": "iter_combiner: b", "shape": "iter_combiner", "status": "refused-guard",
         "reason": "REFUSED: brand new unpinned guard reason", "error": None},
    ]
    code, messages = evaluate_sweep_policy(bad, {"sweep_refused": [], "allowed_guard_reasons": list(tool.ALLOWED_GUARD_REASONS)}, 300)
    assert code == 1 and "refused-guard reasons" in messages[0]


def test_iter_agg_sweep_catches_wrong_row_blank_and_wrap_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import dax_sql

    # Mutant 1: skipping int64 wrap causes iter_overflow to differ
    monkeypatch.setattr(dax_sql, "_wrap_int64", lambda value: value)
    data = run_sweep(
        rows=300, seed=1, iter_agg=True,
        row_filter=lambda r: r["id"] == "iter_overflow: SUMX(t, t[sw] * t[sw])",
    )
    assert data["sweep_counts"]["differs"] == 1
    monkeypatch.undo()

    # Mutant 2: treating blank numerator in DIVIDE as 0 instead of blank breaks AVERAGEX count
    orig_eval_row = dax_sql._eval_row_expr

    def bad_divide_blank_num(node: Any, col_vals: Any, col_kinds: Any) -> Any:
        if node[0] == "call" and node[1] == "DIVIDE":
            nv, _ = orig_eval_row(node[2][0], col_vals, col_kinds)
            if nv is None:
                return D(0), "double"
        return orig_eval_row(node, col_vals, col_kinds)

    monkeypatch.setattr(dax_sql, "_eval_row_expr", bad_divide_blank_num)
    data2 = run_sweep(
        rows=300, seed=1, iter_agg=True,
        row_filter=lambda r: r["id"] == "iter_divide: AVERAGEX(t, DIVIDE(t[sw], t[sd], -1))",
    )
    assert data2["sweep_counts"]["differs"] == 1




def test_median_and_countrows_filter_catalog_is_pinned() -> None:
    plain = build_sweep_catalog()
    with_median = build_sweep_catalog(median_filter=True)
    added = [r for r in with_median if r["shape"] in tool.MEDIAN_FILTER_FAMILIES]
    assert len(with_median) - len(plain) == len(added)
    assert {r["shape"] for r in added} == set(tool.MEDIAN_FILTER_FAMILIES)
    assert len({r["id"] for r in with_median}) == len(with_median)
    assert set(BASELINE["allowed_guard_reasons"]) == set(tool.ALLOWED_GUARD_REASONS)


@pytest.mark.parametrize("size,seed", [(300, 1), (300, 7)])
def test_median_and_countrows_filter_sweep_matches_engine(size: int, seed: int) -> None:
    wanted = lambda r: r["shape"] in tool.MEDIAN_FILTER_FAMILIES  # noqa: E731
    data = run_sweep(rows=size, seed=seed, median_filter=True, row_filter=wanted)
    results = data["sweep_results"]
    assert len(results) >= 150
    failures = [(r["id"], r["status"], r["error"]) for r in results if r["status"] in tool.SWEEP_FAILURE_STATUSES]
    assert not failures, failures
    guards = [r for r in results if r["status"] == "refused-guard"]
    unpinned = [r["id"] for r in guards if str(r.get("reason") or "").removeprefix("REFUSED: ") not in tool.ALLOWED_GUARD_REASONS]
    assert not unpinned, unpinned
    static = {r["id"] for r in results if r["status"] in tool._STATIC_REFUSAL_STATUSES}
    assert static == set(BASELINE["median_filter_refused"])
