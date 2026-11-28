from __future__ import annotations

import argparse
import csv
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time
from typing import Any

from analytics_studio.file_import import parse_file
from analytics_studio.store import DuckStore, import_csv_to_store
from analytics_studio.store import pq_plan
from analytics_studio.transformations import apply_transformations

OPS = [
    "rename_column",
    "remove_column",
    "keep_columns",
    "reorder_columns",
    "duplicate_column",
    "keep_top_rows",
    "remove_top_rows",
]


def make_random_csv(csv_path: Path, rows: int, seed: int) -> list[str]:
    """Generate a random CSV file with diverse cell contents and return its headers."""
    rnd = random.Random(seed)
    headers = ["id", "name", "category", "notes", "amount", "code"]
    words = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta"]
    special_chars = ["", " ", "  ", "padded ", " quoted \"value\" ", "unicode \u00e9\u00e0\u00fc", "123", "0"]

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for i in range(rows):
            row = [
                str(i),
                rnd.choice(words) + " " + rnd.choice(special_chars),
                rnd.choice(words),
                rnd.choice(special_chars),
                str(rnd.randint(0, 100000)),
                f"code_{rnd.randint(10, 99)}",
            ]
            writer.writerow(row)
    return headers


def generate_step_variants(headers: list[str], row_count: int, seed: int) -> list[tuple[str, dict[str, Any]]]:
    """Generate step variants for testing all 7 ops covering happy paths, engine errors, and header traps."""
    variants: list[tuple[str, dict[str, Any]]] = []

    # 1. rename_column
    h0 = headers[0] if headers else "id"
    h1 = headers[1] if len(headers) > 1 else "name"
    # Happy paths
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "renamed_id"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h1, "new_name": " padded_name "}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": h0}))  # rename to self
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": 'q"q'}))  # double quote in name
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "\u00e9_unicode"}))
    # Engine errors
    variants.append(("rename_column", {"op": "rename_column", "column": "missing_col", "new_name": "x"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": h1}))  # duplicate exact name
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": ""}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "   "}))
    # Header traps (store refusals)
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": h1.upper()}))  # case-variant of other
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "__rn"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "__internal"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "newline\ncol"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "tab\tcol"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "ctrl\x01col"}))
    variants.append(("rename_column", {"op": "rename_column", "column": h0, "new_name": "nul\x00col"}))

    # 2. remove_column
    variants.append(("remove_column", {"op": "remove_column", "column": h0}))
    variants.append(("remove_column", {"op": "remove_column", "column": "non_existent_column"}))

    # 3. duplicate_column
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": "dup_h0"}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h1, "new_name": " padded_dup "}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": "non_existent_column", "new_name": "dup"}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": h1}))  # duplicate exact exists
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": h0}))  # duplicate to self exists
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": ""}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": "  "}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": h0.upper()}))  # case variant of self
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": h1.upper()}))  # case variant of other
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": "__rn"}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": "__dup"}))
    variants.append(("duplicate_column", {"op": "duplicate_column", "column": h0, "new_name": "ctrl\x01dup"}))

    # 4. keep_columns
    if len(headers) >= 3:
        variants.append(("keep_columns", {"op": "keep_columns", "columns": [headers[2], headers[0]]}))  # reverse source order
        variants.append(("keep_columns", {"op": "keep_columns", "columns": [headers[1]]}))
    variants.append(("keep_columns", {"op": "keep_columns", "columns": [h0, "non_existent_col"]}))
    variants.append(("keep_columns", {"op": "keep_columns", "columns": [h0, h0]}))  # duplicate in list
    variants.append(("keep_columns", {"op": "keep_columns", "columns": []}))

    # 5. reorder_columns
    if len(headers) >= 3:
        variants.append(("reorder_columns", {"op": "reorder_columns", "columns": [headers[2], headers[0]]}))
        variants.append(("reorder_columns", {"op": "reorder_columns", "columns": [headers[1]]}))  # single / partial
    variants.append(("reorder_columns", {"op": "reorder_columns", "columns": [h0, "non_existent_col"]}))
    variants.append(("reorder_columns", {"op": "reorder_columns", "columns": [h0, h0]}))  # duplicate in list
    variants.append(("reorder_columns", {"op": "reorder_columns", "columns": []}))

    # 6. keep_top_rows
    variants.append(("keep_top_rows", {"op": "keep_top_rows", "count": min(5, row_count)}))
    variants.append(("keep_top_rows", {"op": "keep_top_rows", "count": 0}))
    variants.append(("keep_top_rows", {"op": "keep_top_rows", "count": row_count + 100}))
    variants.append(("keep_top_rows", {"op": "keep_top_rows", "count": -1}))
    variants.append(("keep_top_rows", {"op": "keep_top_rows", "count": 100_001}))

    # 7. remove_top_rows
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": min(2, row_count)}))
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": 0}))
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": row_count}))
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": row_count + 50}))
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": -5}))
    variants.append(("remove_top_rows", {"op": "remove_top_rows", "count": 100_001}))

    return variants


def test_single_step(
    cand: Any,
    store: DuckStore,
    source_table: str,
    target_table: str,
    headers: list[str],
    step: dict[str, Any],
) -> tuple[str, str]:
    """Test a single step against engine and store.

    Returns (status, detail) where status is one of:
    - 'same'
    - 'refused' (named store refusal)
    - 'engine-error-same'
    - 'differs'
    - 'crash'
    """
    engine_err: str | None = None
    engine_headers: list[str] = []
    engine_rows: list[list[str]] = []

    try:
        r = apply_transformations(cand, [step])
        engine_headers = list(r.headers)
        engine_rows = [
            [("" if x is None else str(x)) for x in (row[h] for h in engine_headers)]
            for row in r.rows
        ]
    except Exception as exc:
        engine_err = str(exc)

    plan_res = pq_plan.plan_step(source_table, headers, step)

    if isinstance(plan_res, pq_plan.PlanRefusal):
        if plan_res.expected_error is not None:
            # Expected engine error
            if engine_err is not None and engine_err == plan_res.expected_error:
                return "engine-error-same", f"engine err matched: {engine_err!r}"
            return "differs", (
                f"engine error mismatch: expected {plan_res.expected_error!r}, got engine {engine_err!r}"
            )
        else:
            # Store-only refusal
            return "refused", f"named refusal: {plan_res.reason}"

    # plan_res is PlanSql
    if engine_err is not None:
        return "differs", f"engine raised error {engine_err!r} but plan generated SQL"

    try:
        store.create_table_as_select(
            target_table,
            plan_res.select_sql,
            expected_headers=plan_res.out_headers,
        )
    except Exception as exc:
        return "differs", f"CTAS failed: {exc}"

    try:
        stored_cols = [c for c, _ in store.columns(target_table)]
        if stored_cols != engine_headers:
            return "differs", f"headers differ: engine={engine_headers} stored={stored_cols}"

        q_cols = ", ".join(pq_plan.quote_identifier(h) for h in stored_cols)
        q_target = pq_plan.quote_identifier(target_table)
        sql_fetch = f'SELECT {q_cols}, "__rn" FROM {q_target} ORDER BY "__rn"' if q_cols else f'SELECT "__rn" FROM {q_target} ORDER BY "__rn"'
        raw_rows = store.execute(sql_fetch)

        stored_rows = [[("" if cell is None else str(cell)) for cell in row[:-1]] for row in raw_rows] if q_cols else [[] for _ in raw_rows]
        rn_values = [row[-1] for row in raw_rows]

        if len(stored_rows) != len(engine_rows):
            return "differs", f"row count differ: engine={len(engine_rows)} stored={len(stored_rows)}"

        # Check __rn density
        expected_rn = list(range(len(rn_values)))
        if rn_values != expected_rn:
            return "differs", f"__rn not dense: {rn_values[:10]}..."

        if stored_rows != engine_rows:
            # Report first diff
            for idx, (er, sr) in enumerate(zip(engine_rows, stored_rows)):
                if er != sr:
                    return "differs", f"row data differs at row {idx}: engine={er} stored={sr}"

        return "same", "match"
    finally:
        try:
            store.drop_table(target_table)
        except Exception:
            pass


def run_sweeps(rows_list: list[int], seeds_by_rows: dict[int, list[int]]) -> int:
    counts: dict[str, dict[str, int]] = {
        op: {"same": 0, "refused": 0, "engine-error-same": 0, "differs": 0, "crash": 0}
        for op in OPS
    }
    chain_counts = {"same": 0, "refused": 0, "engine-error-same": 0, "differs": 0, "crash": 0}
    total_start = time.time()
    any_diff_or_crash = False

    temp_dir = Path(tempfile.mkdtemp())
    try:
        db_path = temp_dir / "store.db"
        store = DuckStore(str(db_path))

        for rows in rows_list:
            seeds = seeds_by_rows.get(rows, [1])
            for seed in seeds:
                t0 = time.time()
                csv_path = temp_dir / f"data_{rows}_{seed}.csv"
                headers = make_random_csv(csv_path, rows=rows, seed=seed)
                src_tbl = f"src_{rows}_{seed}"
                import_csv_to_store(store, src_tbl, csv_path, {})
                cand = parse_file(csv_path)

                variants = generate_step_variants(headers, rows, seed)
                for op, step in variants:
                    target_tbl = f"tgt_{op}"
                    try:
                        status, detail = test_single_step(
                            cand, store, src_tbl, target_tbl, headers, step
                        )
                    except Exception as exc:
                        status = "crash"
                        detail = f"unexpected exception: {exc}"

                    counts[op][status] += 1
                    if status in ("differs", "crash"):
                        print(f"FAILED variant {op} rows={rows} seed={seed}: {detail}")
                        any_diff_or_crash = True

                # Run a chain of two derived tables on this dataset:
                # Step 1: rename_column, Step 2: remove_top_rows
                try:
                    step1 = {"op": "rename_column", "column": headers[1], "new_name": "renamed_second"}
                    plan1 = pq_plan.plan_step(src_tbl, headers, step1)
                    assert isinstance(plan1, pq_plan.PlanSql)
                    store.create_table_as_select("chain_d1", plan1.select_sql, expected_headers=plan1.out_headers)
                    cand1 = apply_transformations(cand, [step1])

                    step2 = {"op": "remove_top_rows", "count": min(3, rows)}
                    chain_status, chain_detail = test_single_step(
                        cand1, store, "chain_d1", "chain_d2", plan1.out_headers, step2
                    )
                    chain_counts[chain_status] += 1
                    if chain_status in ("differs", "crash"):
                        print(f"FAILED chain rows={rows} seed={seed}: {chain_detail}")
                        any_diff_or_crash = True
                except Exception as exc:
                    chain_counts["crash"] += 1
                    print(f"FAILED chain crash rows={rows} seed={seed}: {exc}")
                    any_diff_or_crash = True
                finally:
                    try:
                        store.drop_table("chain_d1")
                    except Exception:
                        pass
                    try:
                        store.drop_table("chain_d2")
                    except Exception:
                        pass

                store.drop_table(src_tbl)
                csv_path.unlink(missing_ok=True)
                elapsed = time.time() - t0
                print(f"Rows {rows:5d} seed {seed:2d}: completed in {elapsed:.2f} s")

        # 513-column table test
        print("Testing 513-column table...")
        wide_headers = [f"c{i}" for i in range(513)]
        wide_step = {"op": "rename_column", "column": "c0", "new_name": "x"}
        plan_513 = pq_plan.plan_step("wide_tbl", wide_headers, wide_step)
        if isinstance(plan_513, pq_plan.PlanRefusal) and plan_513.expected_error:
            counts["rename_column"]["engine-error-same"] += 1
            print("513-column table: engine-error-same (OK)")
        else:
            counts["rename_column"]["differs"] += 1
            print(f"513-column table: differs ({plan_513})")
            any_diff_or_crash = True

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    total_time = time.time() - total_start
    print("\n" + "=" * 65)
    print(f"SWEEPS SUMMARY (Total time: {total_time:.2f} s)")
    print("=" * 65)
    print(f"{'Operation':20s} {'Same':>8s} {'Refused':>8s} {'EngErrSame':>12s} {'Differs':>8s} {'Crash':>8s}")
    print("-" * 65)
    for op in OPS:
        c = counts[op]
        print(f"{op:20s} {c['same']:8d} {c['refused']:8d} {c['engine-error-same']:12d} {c['differs']:8d} {c['crash']:8d}")
    print("-" * 65)
    cc = chain_counts
    print(f"{'chains (2-derived)':20s} {cc['same']:8d} {cc['refused']:8d} {cc['engine-error-same']:12d} {cc['differs']:8d} {cc['crash']:8d}")
    print("=" * 65)

    return 1 if any_diff_or_crash else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Power Query Store Plan Proof Tool")
    parser.add_argument("--rows", type=int, default=None, help="Specific row count to test")
    parser.add_argument("--seed", type=int, default=None, help="Specific seed to test")
    parser.add_argument("--full-sweep", action="store_true", help="Run the full brief E0 sweep")
    args = parser.parse_args()

    if args.full_sweep:
        rows_list = [30, 400, 2000, 20000]
        seeds_by_rows = {
            30: list(range(1, 11)),
            400: list(range(1, 11)),
            2000: list(range(1, 6)),
            20000: list(range(1, 3)),
        }
    elif args.rows is not None and args.seed is not None:
        rows_list = [args.rows]
        seeds_by_rows = {args.rows: [args.seed]}
    elif args.rows is not None:
        rows_list = [args.rows]
        seeds_by_rows = {args.rows: [1]}
    else:
        # Default quick run
        rows_list = [30]
        seeds_by_rows = {30: [1]}

    code = run_sweeps(rows_list, seeds_by_rows)
    sys.exit(code)


if __name__ == "__main__":
    main()
