"""Power BI row order for Table.Join, Table.NestedJoin and the expanded join (JOIN1).

Port of the measured model in pbi_scratch/corpus1/join/model.py. Input: key lists, one hashable key per row
(equal keys compare equal; a NaN key is a unique token so it never matches). Output: 1-based row positions,
None for the missing side.

Order: lockstep read of both tables until the shorter one ends (the longer, "major" table is read one row
further); hash entries are created in read order. Each entry emits one group: the matched pairs of the read
prefix, or the unmatched rows of the major side when that side is kept. Then the rest of the major table in
table order, then the unmatched rows of the minor side grouped by key in entry order. Anti joins: table order.
"""

JOIN_KINDS = ("Inner", "LeftOuter", "RightOuter", "FullOuter", "LeftAnti", "RightAnti")


def _positions(keys) -> dict:
    index: dict = {}
    for pos, key in enumerate(keys, start=1):
        index.setdefault(key, []).append(pos)
    return index


def join_pairs(left: list, right: list, kind: str = "Inner") -> list:
    """(left_row, right_row) pairs in Power BI's order for one of JOIN_KINDS."""
    if kind == "LeftAnti":
        right_index = _positions(right)
        return [(i, None) for i, k in enumerate(left, start=1) if k not in right_index]
    if kind == "RightAnti":
        left_index = _positions(left)
        return [(None, j) for j, k in enumerate(right, start=1) if k not in left_index]
    keep_left = kind in ("LeftOuter", "FullOuter")
    keep_right = kind in ("RightOuter", "FullOuter")
    n, m = len(left), len(right)
    prefix = min(n, m) + 1
    pl, pr = min(n, prefix), min(m, prefix)
    major_left = n > m
    index_l, index_r = _positions(left), _positions(right)
    pre_l, pre_r = _positions(left[:pl]), _positions(right[:pr])
    order: list = []
    seen: set = set()
    for t in range(max(pl, pr)):
        for seq, p in ((left, pl), (right, pr)):
            if t < p and seq[t] not in seen:
                seen.add(seq[t])
                order.append(seq[t])
    out: list = []
    for k in order:
        ls = pre_l.get(k, [])
        rs = pre_r.get(k, [])
        if k in index_l and k in index_r:
            out += [(i, j) for i in ls for j in rs]
        elif major_left and keep_left and k not in index_r:
            out += [(i, None) for i in ls]
        elif (not major_left) and keep_right and k not in index_l:
            out += [(None, j) for j in rs]
    if major_left:
        for i in range(pl + 1, n + 1):
            js = index_r.get(left[i - 1], [])
            if js:
                out += [(i, j) for j in js]
            elif keep_left:
                out.append((i, None))
        if keep_right:
            out += [(None, j) for k in order if k not in index_l for j in index_r[k]]
    else:
        for j in range(pr + 1, m + 1):
            is_ = index_l.get(right[j - 1], [])
            if is_:
                out += [(i, j) for i in is_]
            elif keep_right:
                out.append((None, j))
        if keep_left:
            out += [(i, None) for k in order if k not in index_r for i in index_l[k]]
    return out


def nested_rows(left: list, right: list, kind: str = "LeftOuter") -> list:
    """Table.NestedJoin without the expand step: [(left_row or None, [right rows])]. Right row 0 stands for one
    all-null nested row (FullOuter and LeftAnti keep an unmatched left row with that row)."""
    if kind == "LeftOuter":
        index_r = _positions(right)
        return [(i, list(index_r.get(k, []))) for i, k in enumerate(left, start=1)]
    if kind == "LeftAnti":
        index_r = _positions(right)
        return [(i, [0]) for i, k in enumerate(left, start=1) if k not in index_r]
    rows: list = []
    idx: dict = {}
    null_row = None
    for i, j in join_pairs(left, right, kind):
        if i is None:
            if null_row is None:
                null_row = len(rows)
                rows.append([None, []])
            rows[null_row][1].append(j)
            continue
        if i not in idx:
            idx[i] = len(rows)
            rows.append([i, []])
        if j is not None:
            rows[idx[i]][1].append(j)
        elif kind == "FullOuter":
            rows[idx[i]][1].append(0)
    return [(r[0], r[1]) for r in rows]
