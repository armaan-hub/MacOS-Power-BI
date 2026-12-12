"""Deterministic generator for tests/s31_corpus.json (S3.1 T4).

Generates 163 cases: 153 positive cases spread evenly across 9 query-reference
shapes (17 per shape) and 10 refusal cases (unknown name, self-read, 2-query
cycle, duration column). No randomness at test time.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

SEED = 3104
CASES_PER_SHAPE = 17
MAX_ROWS = 8
CORPUS_PATH = Path(__file__).resolve().parent.parent / "tests" / "s31_corpus.json"

PLAIN_NAMES = [
    "Orders",
    "Items",
    "Customers",
    "Sales",
    "Regions",
    "Ledger",
    "Catalog",
    "Targets",
    "Events",
    "Users",
]
SPACED_NAMES = [
    "My Orders",
    "Lookup Table",
    "Sales Data",
    "Region Map",
    "Price List",
    "Base Query",
    "Target Rows",
    "Extra Items",
]

JOIN_KINDS_NESTED = [
    "JoinKind.Inner",
    "JoinKind.LeftOuter",
    "JoinKind.RightOuter",
    "JoinKind.FullOuter",
    "JoinKind.LeftAnti",
    "JoinKind.RightAnti",
]
JOIN_KINDS_FLAT = [
    "JoinKind.Inner",
    "JoinKind.LeftOuter",
    "JoinKind.RightOuter",
    "JoinKind.FullOuter",
    "JoinKind.LeftAnti",
    "JoinKind.RightAnti",
    "JoinKind.LeftSemi",
    "JoinKind.RightSemi",
]

TEXT_POOL = ["alpha", "beta", "gamma", "delta", "east", "west", "north", "south", "tag one", ""]
DATE_POOL = [
    "#date(2024, 1, 15)",
    "#date(2024, 3, 20)",
    "#date(2024, 6, 1)",
    "#date(2024, 9, 10)",
    "#date(2025, 2, 5)",
    "#date(2025, 11, 28)",
]
NUM_POOL = ["1", "2", "3", "4.5", "10", "12.25", "-3", "0", "7.5", "15"]
INT_POOL = ["1", "2", "3", "4", "5", "10", "20", "-2", "0", "7"]
BOOL_POOL = ["true", "false"]


def m_ident(name: str) -> str:
    """Return an M identifier, quoting with #\"...\" when needed."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    escaped = name.replace('"', '""')
    return f'#"{escaped}"'


def m_text(value: str) -> str:
    escaped = value.replace('"', '""')
    return f'"{escaped}"'


def pick_names(rng: random.Random, count: int, force_spaced: bool = False) -> list[str]:
    """Pick ``count`` distinct query names, mixing plain and spaced names."""
    assert count <= 4
    chosen: list[str] = []
    if force_spaced or rng.random() < 0.5:
        chosen.append(rng.choice(SPACED_NAMES))
    pool = PLAIN_NAMES + SPACED_NAMES
    for _ in range(64):
        if len(chosen) == count:
            break
        candidate = rng.choice(pool)
        if candidate not in chosen:
            chosen.append(candidate)
    return chosen


def literal_cell(
    rng: random.Random,
    m_type: str,
    *,
    allow_null: bool = True,
    null_prob: float = 0.18,
    key_pool: list[str] | None = None,
) -> str:
    if allow_null and rng.random() < null_prob:
        return "null"
    if key_pool is not None:
        return rng.choice(key_pool)
    if m_type == "number":
        return rng.choice(NUM_POOL)
    if m_type == "Int64.Type":
        return rng.choice(INT_POOL)
    if m_type == "text":
        return m_text(rng.choice(TEXT_POOL))
    if m_type == "date":
        return rng.choice(DATE_POOL)
    if m_type == "logical":
        return rng.choice(BOOL_POOL)
    raise ValueError(f"Unsupported type: {m_type}")


def key_values_for_type(m_type: str, count: int = 4) -> list[str]:
    if m_type == "number":
        return ["1", "2", "3", "4.5", "5"][:count]
    if m_type == "Int64.Type":
        return ["1", "2", "3", "4", "5"][:count]
    if m_type == "text":
        return [m_text(x) for x in ("k1", "k2", "k3", "k4", "k5")[:count]]
    if m_type == "date":
        return DATE_POOL[:count]
    if m_type == "logical":
        return ["true", "false"]
    raise ValueError(f"Unsupported key type: {m_type}")


def make_table_expr(
    rng: random.Random,
    cols: list[tuple[str, str]],
    row_count: int,
    *,
    key_col_pools: dict[str, list[str]] | None = None,
    unique_key_col: str | None = None,
    allow_null_keys: bool = True,
) -> str:
    """Build a literal ``#table(type table [...], {...})`` expression."""
    assert 0 <= row_count <= MAX_ROWS
    type_parts = ", ".join(f"{m_ident(cname)} = {ctype}" for cname, ctype in cols)
    key_pools = key_col_pools or {}
    rows_m: list[str] = []
    for r_idx in range(row_count):
        cells: list[str] = []
        for cname, ctype in cols:
            if cname == unique_key_col:
                pool = key_pools.get(cname) or key_values_for_type(ctype, max(row_count, 4))
                cells.append(pool[r_idx % len(pool)])
            elif cname in key_pools:
                cells.append(
                    literal_cell(
                        rng,
                        ctype,
                        allow_null=allow_null_keys,
                        null_prob=0.12 if allow_null_keys else 0.0,
                        key_pool=key_pools[cname],
                    )
                )
            else:
                cells.append(literal_cell(rng, ctype, allow_null=True, null_prob=0.2))
        rows_m.append("{" + ", ".join(cells) + "}")
    rows_text = "{" + ", ".join(rows_m) + "}"
    return f"#table(type table [{type_parts}], {rows_text})"


def make_base_script(
    rng: random.Random,
    cols: list[tuple[str, str]],
    row_count: int,
    **kwargs: Any,
) -> str:
    expr = make_table_expr(rng, cols, row_count, **kwargs)
    return f"let S = {expr} in S"


def gen_nested_join(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    key_types = ["Int64.Type", "number", "text", "date", "logical"]
    for idx in range(CASES_PER_SHAPE):
        kind = JOIN_KINDS_NESTED[idx % len(JOIN_KINDS_NESTED)]
        ktype = key_types[idx % len(key_types)]
        composite = idx % 4 == 3 and ktype != "logical"
        n_left, n_right = pick_names(rng, 2, force_spaced=(idx % 3 == 0))
        l_rows = 0 if idx == 0 else rng.randint(1, MAX_ROWS)
        r_rows = 0 if idx == 1 else rng.randint(1, MAX_ROWS)
        pool1 = key_values_for_type(ktype, 4)
        l_cols: list[tuple[str, str]] = [("Id", "Int64.Type"), ("K1", ktype)]
        r_cols: list[tuple[str, str]] = [("RK1", ktype), ("RVal", "text"), ("RAmt", "number")]
        kpools_l: dict[str, list[str]] = {"K1": pool1}
        kpools_r: dict[str, list[str]] = {"RK1": pool1}
        l_key_list = '{"K1"}'
        r_key_list = '{"RK1"}'
        if composite:
            l_cols.append(("K2", "text"))
            r_cols.append(("RK2", "text"))
            pool2 = key_values_for_type("text", 3)
            kpools_l["K2"] = pool2
            kpools_r["RK2"] = pool2
            l_key_list = '{"K1", "K2"}'
            r_key_list = '{"RK1", "RK2"}'
        if idx % 2 == 0:
            l_cols.append(("LDate", "date"))
        else:
            l_cols.append(("LFlag", "logical"))

        s_left = make_base_script(rng, l_cols, l_rows, key_col_pools=kpools_l, allow_null_keys=(idx % 2 == 0))
        s_right = make_base_script(rng, r_cols, r_rows, key_col_pools=kpools_r, allow_null_keys=(idx % 2 == 0))

        reader_name = f"MergedNJ_{idx + 1}"
        expand_cols = '{"RVal", "RAmt"}' if idx % 2 == 0 else '{"RVal"}'
        if idx % 5 == 0:
            r_script = (
                "let\n"
                f'    J = Table.NestedJoin({m_ident(n_left)}, {l_key_list}, {m_ident(n_right)}, {r_key_list}, "Nested", {kind}),\n'
                f'    E = Table.ExpandTableColumn(J, "Nested", {expand_cols}),\n'
                '    F = Table.SelectRows(E, each [Id] <> null or [RVal] <> null)\n'
                "in\n"
                "    F"
            )
        else:
            r_script = (
                "let\n"
                f'    J = Table.NestedJoin({m_ident(n_left)}, {l_key_list}, {m_ident(n_right)}, {r_key_list}, "Nested", {kind}),\n'
                f'    E = Table.ExpandTableColumn(J, "Nested", {expand_cols})\n'
                "in\n"
                "    E"
            )
        cases.append({
            "id": f"nested_join_{idx + 1:03d}",
            "shape": "nested_join",
            "kind": "positive",
            "queries": [
                {"name": n_left, "script": s_left},
                {"name": n_right, "script": s_right},
                {"name": reader_name, "script": r_script},
            ],
        })
    return cases


def gen_table_join(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    key_types = ["Int64.Type", "number", "text", "date", "logical"]
    for idx in range(CASES_PER_SHAPE):
        kind = JOIN_KINDS_FLAT[idx % len(JOIN_KINDS_FLAT)]
        ktype = key_types[idx % len(key_types)]
        n_left, n_right = pick_names(rng, 2, force_spaced=(idx % 4 == 1))
        l_rows = 0 if idx == 2 else rng.randint(1, MAX_ROWS)
        r_rows = 0 if idx == 3 else rng.randint(1, MAX_ROWS)
        pool = key_values_for_type(ktype, 4)

        # Table.Join deduplicates matching key names only for Inner; use distinct key names otherwise.
        same_key_name = kind == "JoinKind.Inner" and idx % 2 == 0
        rk_name = "K" if same_key_name else "RK"
        l_cols = [("LId", "Int64.Type"), ("K", ktype), ("LNote", "text")]
        r_cols = [(rk_name, ktype), ("RScore", "number"), ("RDate", "date")]
        if idx % 3 == 0:
            l_cols.append(("LFlag", "logical"))

        s_left = make_base_script(rng, l_cols, l_rows, key_col_pools={"K": pool}, allow_null_keys=(idx % 2 == 1))
        s_right = make_base_script(rng, r_cols, r_rows, key_col_pools={rk_name: pool}, allow_null_keys=(idx % 2 == 1))

        reader_name = f"Joined_{idx + 1}"
        r_script = (
            "let\n"
            f'    J = Table.Join({m_ident(n_left)}, {{"K"}}, {m_ident(n_right)}, {{"{rk_name}"}}, {kind})\n'
            "in\n"
            "    J"
        )
        cases.append({
            "id": f"table_join_{idx + 1:03d}",
            "shape": "table_join",
            "kind": "positive",
            "queries": [
                {"name": n_left, "script": s_left},
                {"name": n_right, "script": s_right},
                {"name": reader_name, "script": r_script},
            ],
        })
    return cases


def gen_table_combine(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx in range(CASES_PER_SHAPE):
        arity = 2 if idx < 6 else (3 if idx < 12 else 4)
        base_count = min(arity, 3)
        names = pick_names(rng, base_count, force_spaced=(idx % 3 == 0))
        cols_base = [("K", "Int64.Type"), ("Amt", "number"), ("Tag", "text"), ("Day", "date"), ("Ok", "logical")]
        queries: list[dict[str, str]] = []
        for q_i, q_name in enumerate(names):
            rows_n = 0 if (idx % 5 == 0 and q_i == 0) else rng.randint(1, MAX_ROWS)
            cols = list(cols_base)
            # Some cases mix Int64.Type / number or add an extra column on one table
            if idx % 4 == 2 and q_i == 1:
                cols = [("K", "number"), ("Amt", "number"), ("Tag", "text"), ("Day", "date"), ("Ok", "logical")]
            if idx % 6 == 4 and q_i == 1:
                cols = cols + [("Extra", "text")]
            queries.append({"name": q_name, "script": make_base_script(rng, cols, rows_n)})

        refs = [m_ident(n) for n in names]
        if arity == 4:
            if idx % 2 == 0:
                refs.append(m_ident(names[0]))
            else:
                refs.append(f"Table.SelectRows({m_ident(names[0])}, each [K] <> null)")

        combine_list = ", ".join(refs)
        reader_name = f"Combined_{idx + 1}"
        if idx % 3 == 1:
            r_script = (
                "let\n"
                f"    All = Table.Combine({{{combine_list}}}),\n"
                '    Out = Table.AddColumn(All, "HasTag", each [Tag] <> null, type logical)\n'
                "in\n"
                "    Out"
            )
        else:
            r_script = f"let Out = Table.Combine({{{combine_list}}}) in Out"

        queries.append({"name": reader_name, "script": r_script})
        cases.append({
            "id": f"table_combine_{idx + 1:03d}",
            "shape": "table_combine",
            "kind": "positive",
            "queries": queries,
        })
    return cases


def gen_each_lookup(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    key_types = ["Int64.Type", "number", "text", "date"]
    for idx in range(CASES_PER_SHAPE):
        ktype = key_types[idx % len(key_types)]
        n_main, n_ref = pick_names(rng, 2, force_spaced=(idx % 3 == 1))
        pool = key_values_for_type(ktype, 5)
        main_rows = 0 if idx == 0 else rng.randint(2, MAX_ROWS)
        ref_rows = rng.randint(2, 5)

        if idx < 9:
            # Table.SelectRows(B, (r) => r[k] = [k]){0}[v]
            # For idx in {1, 2, 3}, allow unmatched keys so cell errors occur and are compared by message;
            # for idx in {4, 5}, wrap in try ... otherwise; for others, ensure all keys match.
            allow_unmatched = idx in (1, 2, 3, 4, 5)
            main_pool = pool if allow_unmatched else pool[:ref_rows]
            ref_pool = pool[:ref_rows]
            s_main = make_base_script(
                rng,
                [("RowId", "Int64.Type"), ("K", ktype), ("Qty", "number")],
                main_rows,
                key_col_pools={"K": main_pool},
                allow_null_keys=False,
            )
            s_ref = make_base_script(
                rng,
                [("K", ktype), ("Label", "text"), ("Active", "logical")],
                ref_rows,
                key_col_pools={"K": ref_pool},
                unique_key_col="K",
                allow_null_keys=False,
            )
            lookup_expr = f"Table.SelectRows({m_ident(n_ref)}, (r) => r[K] = [K]){{0}}[Label]"
            if idx in (4, 5):
                lookup_expr = f'try {lookup_expr} otherwise "missing"'
            r_script = (
                "let\n"
                f'    Out = Table.AddColumn({m_ident(n_main)}, "RefLabel", each {lookup_expr}, type text)\n'
                "in\n"
                "    Out"
            )
        else:
            # List.Contains(B[k], [k])
            s_main = make_base_script(
                rng,
                [("RowId", "Int64.Type"), ("K", ktype), ("Day", "date")],
                main_rows,
                key_col_pools={"K": pool},
                allow_null_keys=(idx % 2 == 0),
            )
            s_ref = make_base_script(
                rng,
                [("K", ktype), ("Note", "text")],
                ref_rows,
                key_col_pools={"K": pool[:3]},
                allow_null_keys=False,
            )
            if idx % 2 == 0:
                r_script = (
                    "let\n"
                    f'    Out = Table.AddColumn({m_ident(n_main)}, "InRef", each List.Contains({m_ident(n_ref)}[K], [K]), type logical)\n'
                    "in\n"
                    "    Out"
                )
            else:
                r_script = (
                    "let\n"
                    f"    Out = Table.SelectRows({m_ident(n_main)}, each List.Contains({m_ident(n_ref)}[K], [K]))\n"
                    "in\n"
                    "    Out"
                )

        cases.append({
            "id": f"each_lookup_{idx + 1:03d}",
            "shape": "each_lookup",
            "kind": "positive",
            "queries": [
                {"name": n_main, "script": s_main},
                {"name": n_ref, "script": s_ref},
                {"name": f"EachLookup_{idx + 1}", "script": r_script},
            ],
        })
    return cases


def gen_group_over_merge(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    agg_specs = [
        ('{"TotalAmt", each List.Sum([Amt]), type number}', "Sum"),
        ('{"RowCnt", each Table.RowCount(_), Int64.Type}', "Count"),
        ('{"MaxAmt", each List.Max([Amt]), type number}', "Max"),
        ('{"MinAmt", each List.Min([Amt]), type number}', "Min"),
        ('{"AvgAmt", each List.Average([Amt]), type number}', "Avg"),
    ]
    for idx in range(CASES_PER_SHAPE):
        n_left, n_right = pick_names(rng, 2, force_spaced=(idx % 3 == 0))
        l_rows = 0 if idx == 0 else rng.randint(2, MAX_ROWS)
        r_rows = rng.randint(2, 5)
        pool = key_values_for_type("Int64.Type", 4)
        grp_pool = [m_text("North"), m_text("South"), m_text("East")]

        s_left = make_base_script(
            rng,
            [("CustId", "Int64.Type"), ("Amt", "number"), ("Flag", "logical"), ("OrderDate", "date")],
            l_rows,
            key_col_pools={"CustId": pool},
            allow_null_keys=(idx % 4 == 1),
        )
        s_right = make_base_script(
            rng,
            [("CustId", "Int64.Type"), ("Region", "text"), ("Tier", "text")],
            r_rows,
            key_col_pools={"CustId": pool[:3], "Region": grp_pool},
            unique_key_col="CustId",
            allow_null_keys=False,
        )

        join_kind = ["JoinKind.Inner", "JoinKind.LeftOuter", "JoinKind.RightOuter", "JoinKind.FullOuter"][idx % 4]
        group_keys = '{"Region"}' if idx % 2 == 0 else '{"Region", "Flag"}'
        agg1 = agg_specs[idx % len(agg_specs)][0]
        agg2 = agg_specs[(idx + 1) % len(agg_specs)][0]

        if idx % 3 == 0:
            # Table.Join then Table.Group
            r_script = (
                "let\n"
                f'    R2 = Table.RenameColumns({m_ident(n_right)}, {{"CustId", "RCustId"}}),\n'
                f'    J = Table.Join({m_ident(n_left)}, {{"CustId"}}, R2, {{"RCustId"}}, {join_kind}),\n'
                f"    G = Table.Group(J, {group_keys}, {{{agg1}, {agg2}}})\n"
                "in\n"
                "    G"
            )
        else:
            r_script = (
                "let\n"
                f'    J = Table.NestedJoin({m_ident(n_left)}, {{"CustId"}}, {m_ident(n_right)}, {{"CustId"}}, "C", {join_kind}),\n'
                '    E = Table.ExpandTableColumn(J, "C", {"Region", "Tier"}),\n'
                f"    G = Table.Group(E, {group_keys}, {{{agg1}, {agg2}}})\n"
                "in\n"
                "    G"
            )
        cases.append({
            "id": f"group_over_merge_{idx + 1:03d}",
            "shape": "group_over_merge",
            "kind": "positive",
            "queries": [
                {"name": n_left, "script": s_left},
                {"name": n_right, "script": s_right},
                {"name": f"GroupedMerge_{idx + 1}", "script": r_script},
            ],
        })
    return cases


def gen_chain(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx in range(CASES_PER_SHAPE):
        four_step = idx >= 12
        names = pick_names(rng, 4 if four_step else 3, force_spaced=(idx % 3 == 2))
        a_rows = 0 if idx == 0 else rng.randint(2, MAX_ROWS)
        s_a = make_base_script(
            rng,
            [("Id", "Int64.Type"), ("Val", "number"), ("Grp", "text"), ("Day", "date"), ("Ok", "logical")],
            a_rows,
        )
        a_id = m_ident(names[0])
        b_id = m_ident(names[1])

        if idx % 3 == 0:
            s_b = f'let Step1 = Table.AddColumn({a_id}, "Doubled", each if [Val] = null then 0 else [Val] * 2, type number) in Step1'
            s_c = f'let Step1 = Table.SelectRows({b_id}, each [Doubled] >= 4) in Step1'
        elif idx % 3 == 1:
            s_b = f'let Filtered = Table.SelectRows({a_id}, each [Ok] = true or [Ok] = null) in Filtered'
            s_c = (
                "let\n"
                f'    Grouped = Table.Group({b_id}, {{"Grp"}}, {{{{"SumVal", each List.Sum([Val]), type number}}, {{"Rows", each Table.RowCount(_), Int64.Type}}}})\n'
                "in\n"
                "    Grouped"
            )
        else:
            s_b = f'let Tagged = Table.AddColumn({a_id}, "Tag", each if [Val] = null then "nil" else "num", type text) in Tagged'
            # C reads both B and A
            s_c = (
                "let\n"
                f'    Out = Table.AddColumn({b_id}, "BaseCount", each Table.RowCount({a_id}), Int64.Type)\n'
                "in\n"
                "    Out"
            )

        queries = [
            {"name": names[0], "script": s_a},
            {"name": names[1], "script": s_b},
            {"name": names[2], "script": s_c},
        ]
        if four_step:
            c_id = m_ident(names[2])
            s_d = f'let Final = Table.AddColumn({c_id}, "IsFourStep", each true, type logical) in Final'
            queries.append({"name": names[3], "script": s_d})

        cases.append({
            "id": f"chain_{idx + 1:03d}",
            "shape": "chain",
            "kind": "positive",
            "queries": queries,
        })
    return cases


def gen_read_twice(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx in range(CASES_PER_SHAPE):
        two_bases = idx % 3 == 2
        names = pick_names(rng, 2 if two_bases else 1, force_spaced=(idx % 2 == 1))
        a_name = names[0]
        a_id = m_ident(a_name)
        a_rows = 0 if idx == 0 else rng.randint(2, MAX_ROWS)

        s_a = make_base_script(
            rng,
            [("Id", "Int64.Type"), ("ParentId", "Int64.Type"), ("Score", "number"), ("Name", "text"), ("Day", "date"), ("Ok", "logical")],
            a_rows,
            key_col_pools={"Id": ["1", "2", "3", "4"], "ParentId": ["1", "2", "5"]},
            allow_null_keys=(idx % 2 == 0),
        )
        queries = [{"name": a_name, "script": s_a}]

        variant = idx % 5
        if two_bases:
            b_name = names[1]
            b_id = m_ident(b_name)
            s_b = make_base_script(rng, [("Id", "Int64.Type"), ("Extra", "text")], rng.randint(1, 5))
            queries.append({"name": b_name, "script": s_b})
            r_script = (
                "let\n"
                f"    LeftHalf = Table.SelectRows({a_id}, each [Ok] = true),\n"
                f"    RightHalf = Table.SelectRows({a_id}, each [Ok] = false),\n"
                "    Both = Table.Combine({LeftHalf, RightHalf}),\n"
                f'    J = Table.NestedJoin(Both, {{"Id"}}, {b_id}, {{"Id"}}, "B", JoinKind.LeftOuter),\n'
                '    Out = Table.ExpandTableColumn(J, "B", {"Extra"})\n'
                "in\n"
                "    Out"
            )
        elif variant == 0:
            r_script = f"let Out = Table.Combine({{{a_id}, {a_id}}}) in Out"
        elif variant == 1:
            r_script = (
                "let\n"
                f'    J = Table.NestedJoin({a_id}, {{"ParentId"}}, {a_id}, {{"Id"}}, "Parent", JoinKind.LeftOuter),\n'
                '    Out = Table.ExpandTableColumn(J, "Parent", {"Name"}, {"ParentName"})\n'
                "in\n"
                "    Out"
            )
        elif variant == 2:
            r_script = (
                "let\n"
                f'    RightRenamed = Table.RenameColumns({a_id}, {{{{"Id", "RId"}}, {{"Name", "RName"}}}}),\n'
                f'    RightSlim = Table.SelectColumns(RightRenamed, {{"RId", "RName"}}),\n'
                f'    Out = Table.Join({a_id}, {{"ParentId"}}, RightSlim, {{"RId"}}, JoinKind.Inner)\n'
                "in\n"
                "    Out"
            )
        elif variant == 3:
            r_script = (
                "let\n"
                f'    Out = Table.AddColumn({a_id}, "HasChild", each List.Contains({a_id}[ParentId], [Id]), type logical)\n'
                "in\n"
                "    Out"
            )
        else:
            r_script = (
                "let\n"
                f"    Cnt = Table.RowCount({a_id}),\n"
                f'    Out = Table.AddColumn({a_id}, "TotalRows", each Cnt, Int64.Type)\n'
                "in\n"
                "    Out"
            )

        queries.append({"name": f"ReadTwice_{idx + 1}", "script": r_script})
        cases.append({
            "id": f"read_twice_{idx + 1:03d}",
            "shape": "read_twice",
            "kind": "positive",
            "queries": queries,
        })
    return cases


def gen_let_bound_fn(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx in range(CASES_PER_SHAPE):
        names = pick_names(rng, 2, force_spaced=(idx % 3 == 0))
        a_name, b_name = names
        a_id, b_id = m_ident(a_name), m_ident(b_name)
        a_rows = 0 if idx == 0 else rng.randint(2, MAX_ROWS)
        b_rows = rng.randint(2, 6)
        pool = ["1", "2", "3", "4"]

        s_a = make_base_script(
            rng,
            [("Id", "Int64.Type"), ("K", "Int64.Type"), ("Val", "number"), ("Day", "date")],
            a_rows,
            key_col_pools={"K": pool},
            allow_null_keys=False,
        )
        s_b = make_base_script(
            rng,
            [("K", "Int64.Type"), ("Tag", "text"), ("Score", "number"), ("Ok", "logical")],
            b_rows,
            key_col_pools={"K": pool[:3]},
            unique_key_col="K",
            allow_null_keys=False,
        )

        variant = idx % 5
        if variant == 0:
            r_script = (
                "let\n"
                f'    Lookup = (key as number) => try Table.SelectRows({b_id}, each [K] = key){{0}}[Tag] otherwise "none",\n'
                f'    Out = Table.AddColumn({a_id}, "Tag", each Lookup([K]), type text)\n'
                "in\n"
                "    Out"
            )
        elif variant == 1:
            r_script = (
                "let\n"
                f"    CountMatches = (key as number) => Table.RowCount(Table.SelectRows({b_id}, each [K] = key)),\n"
                f'    Out = Table.AddColumn({a_id}, "Matches", each CountMatches([K]), Int64.Type)\n'
                "in\n"
                "    Out"
            )
        elif variant == 2:
            r_script = (
                "let\n"
                f'    JoinWith = (leftTbl as table, kind as number) => Table.ExpandTableColumn(Table.NestedJoin(leftTbl, {{"K"}}, {b_id}, {{"K"}}, "R", kind), "R", {{"Tag"}}),\n'
                f"    Out = JoinWith({a_id}, JoinKind.LeftOuter)\n"
                "in\n"
                "    Out"
            )
        elif variant == 3:
            r_script = (
                "let\n"
                f"    ActiveB = () => Table.SelectColumns(Table.SelectRows({b_id}, each [Ok] = true), {{\"K\", \"Score\"}}),\n"
                f"    SubA = Table.SelectColumns({a_id}, {{\"K\", \"Val\"}}),\n"
                f'    Renamed = Table.RenameColumns(ActiveB(), {{"Score", "Val"}}),\n'
                "    Out = Table.Combine({SubA, Renamed})\n"
                "in\n"
                "    Out"
            )
        else:
            r_script = (
                "let\n"
                f"    Unused = (x as number) => Table.RowCount({b_id}) + x,\n"
                f"    FilterMin = (tbl as table, minV as number) => Table.SelectRows(tbl, each [Val] <> null and [Val] >= minV),\n"
                f"    Out = FilterMin({a_id}, 2)\n"
                "in\n"
                "    Out"
            )

        cases.append({
            "id": f"let_bound_fn_{idx + 1:03d}",
            "shape": "let_bound_fn",
            "kind": "positive",
            "queries": [
                {"name": a_name, "script": s_a},
                {"name": b_name, "script": s_b},
                {"name": f"FnReader_{idx + 1}", "script": r_script},
            ],
        })
    return cases


def gen_reader_with_literal(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx in range(CASES_PER_SHAPE):
        two_bases = idx % 2 == 1
        names = pick_names(rng, 2 if two_bases else 1, force_spaced=(idx % 3 == 1))
        a_name = names[0]
        a_id = m_ident(a_name)
        a_rows = 0 if idx == 0 else rng.randint(1, MAX_ROWS)

        s_a = make_base_script(
            rng,
            [("Id", "Int64.Type"), ("Code", "text"), ("Val", "number"), ("Day", "date"), ("Ok", "logical")],
            a_rows,
            key_col_pools={"Code": [m_text("A"), m_text("B"), m_text("C")]},
        )
        queries = [{"name": a_name, "script": s_a}]

        if two_bases:
            b_name = names[1]
            b_id = m_ident(b_name)
            s_b = make_base_script(rng, [("Id", "Int64.Type"), ("Extra", "number")], rng.randint(1, 5))
            queries.append({"name": b_name, "script": s_b})
            local_tbl = '#table(type table [Code = text, Mult = number], {{"A", 10}, {"B", 20}})'
            r_script = (
                "let\n"
                f"    LocalMap = {local_tbl},\n"
                f'    J1 = Table.NestedJoin({a_id}, {{"Id"}}, {b_id}, {{"Id"}}, "B", JoinKind.LeftOuter),\n'
                '    E1 = Table.ExpandTableColumn(J1, "B", {"Extra"}),\n'
                '    J2 = Table.NestedJoin(E1, {"Code"}, LocalMap, {"Code"}, "M", JoinKind.LeftOuter),\n'
                '    Out = Table.ExpandTableColumn(J2, "M", {"Mult"})\n'
                "in\n"
                "    Out"
            )
        elif idx % 4 == 0:
            local_tbl = make_table_expr(
                rng,
                [("Id", "Int64.Type"), ("Code", "text"), ("Val", "number"), ("Day", "date"), ("Ok", "logical")],
                2,
            )
            r_script = (
                "let\n"
                f"    LocalRows = {local_tbl},\n"
                f"    Out = Table.Combine({{{a_id}, LocalRows}})\n"
                "in\n"
                "    Out"
            )
        else:
            r_script = (
                "let\n"
                '    AllowedCodes = {"A", "C"},\n'
                "    Cutoff = #date(2024, 6, 1),\n"
                "    Bonus = 100,\n"
                f"    F = Table.SelectRows({a_id}, each List.Contains(AllowedCodes, [Code]) and ([Day] = null or [Day] >= Cutoff)),\n"
                '    Out = Table.AddColumn(F, "Adjusted", each if [Val] = null then Bonus else [Val] + Bonus, type number)\n'
                "in\n"
                "    Out"
            )

        queries.append({"name": f"WithLiteral_{idx + 1}", "script": r_script})
        cases.append({
            "id": f"reader_with_literal_{idx + 1:03d}",
            "shape": "reader_with_literal",
            "kind": "positive",
            "queries": queries,
        })
    return cases


def gen_refusals(rng: random.Random) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 3 unknown-name refusals
    unknown_scripts = [
        ("RefuseUnknown_001", [], "MissingQuery", "let Out = MissingQuery in Out"),
        (
            "RefuseUnknown_002",
            [{"name": "Base A", "script": "let S = #table(type table [K = number], {{1}}) in S"}],
            "Unknown Table",
            'let Out = Table.Combine({#"Base A", #"Unknown Table"}) in Out',
        ),
        (
            "RefuseUnknown_003",
            [{"name": "Orders", "script": "let S = #table(type table [K = number], {{1}}) in S"}],
            "NoSuchRef",
            'let Fn = (k as number) => Table.SelectRows(NoSuchRef, each [K] = k), Out = Table.AddColumn(Orders, "C", each Table.RowCount(Fn([K])), Int64.Type) in Out',
        ),
    ]
    for i, (rname, base_qs, _missing, rscript) in enumerate(unknown_scripts, 1):
        cases.append({
            "id": f"refuse_unknown_{i:03d}",
            "shape": "refuse_unknown",
            "kind": "refusal",
            "queries": [*base_qs, {"name": rname, "script": rscript}],
            "expected_refusal": "cannot read other queries or parameters yet",
        })

    # 2 self-read refusals
    cases.append({
        "id": "refuse_self_001",
        "shape": "refuse_self",
        "kind": "refusal",
        "queries": [{"name": "SelfQ", "script": "let Out = SelfQ in Out"}],
        "expected_refusal": "cannot read itself",
    })
    cases.append({
        "id": "refuse_self_002",
        "shape": "refuse_self",
        "kind": "refusal",
        "queries": [
            {"name": "BaseQ", "script": "let S = #table(type table [X = number], {{1}}) in S"},
            {"name": "My Self Query", "script": 'let Out = Table.Combine({BaseQ, #"My Self Query"}) in Out'},
        ],
        "expected_refusal": "cannot read itself",
    })

    # 3 two-query cycle refusals (create A, create B reading A, edit A to read B)
    cycle_specs = [
        ("A", "let S = #table(type table [X = number], {{1}}) in S", "B", "let Out = A in Out", "let Out = B in Out"),
        (
            "First Query",
            "let S = #table(type table [Id = Int64.Type], {{1}, {2}}) in S",
            "Second Query",
            'let Out = Table.SelectRows(#"First Query", each [Id] > 0) in Out',
            'let Out = Table.Combine({#"Second Query", #"Second Query"}) in Out',
        ),
        (
            "Alpha",
            "let S = #table(type table [K = text], {{\"a\"}}) in S",
            "Beta",
            'let Out = Table.AddColumn(Alpha, "Y", each 1, Int64.Type) in Out',
            "let Fn = () => Beta, S = #table(type table [K = text], {{\"x\"}}) in S",
        ),
    ]
    for i, (qa, sa, qb, sb, edit_a) in enumerate(cycle_specs, 1):
        cases.append({
            "id": f"refuse_cycle_{i:03d}",
            "shape": "refuse_cycle",
            "kind": "refusal",
            "queries": [
                {"name": qa, "script": sa},
                {"name": qb, "script": sb},
            ],
            "edit": {"name": qa, "script": edit_a},
            "expected_refusal": "cannot depend on itself",
        })

    # 2 duration-column refusals
    cases.append({
        "id": "refuse_duration_001",
        "shape": "refuse_duration",
        "kind": "refusal",
        "queries": [
            {"name": "DurSource", "script": "let S = #table(type table [Id = Int64.Type, Span = duration], {{1, #duration(1, 2, 0, 0)}}) in S"},
            {"name": "ReadDur1", "script": "let Out = DurSource in Out"},
        ],
        "expected_refusal": "duration column of the query",
    })
    cases.append({
        "id": "refuse_duration_002",
        "shape": "refuse_duration",
        "kind": "refusal",
        "queries": [
            {"name": "My Dur Table", "script": "let S = #table(type table [Id = Int64.Type, Elapsed = duration], {{1, #duration(0, 5, 30, 0)}, {2, null}}) in S"},
            {"name": "ReadDur2", "script": 'let Out = Table.SelectRows(#"My Dur Table", each [Id] = 1) in Out'},
        ],
        "expected_refusal": "duration column of the query",
    })

    return cases


def build_corpus() -> dict[str, Any]:
    rng = random.Random(SEED)
    cases: list[dict[str, Any]] = []
    cases.extend(gen_nested_join(rng))
    cases.extend(gen_table_join(rng))
    cases.extend(gen_table_combine(rng))
    cases.extend(gen_each_lookup(rng))
    cases.extend(gen_group_over_merge(rng))
    cases.extend(gen_chain(rng))
    cases.extend(gen_read_twice(rng))
    cases.extend(gen_let_bound_fn(rng))
    cases.extend(gen_reader_with_literal(rng))
    cases.extend(gen_refusals(rng))
    return {
        "version": 1,
        "seed": SEED,
        "cases": cases,
    }


def main() -> None:
    corpus = build_corpus()
    CORPUS_PATH.write_text(json.dumps(corpus, indent=2) + "\n", encoding="utf-8")
    counts: dict[str, int] = {}
    for case in corpus["cases"]:
        counts[case["shape"]] = counts.get(case["shape"], 0) + 1
    print(f"Wrote {len(corpus['cases'])} cases to {CORPUS_PATH}: {counts}")


if __name__ == "__main__":
    main()
