"""Power BI row order for Table.Join, Table.NestedJoin and the expanded join (JOIN1).

Port of the measured model in pbi_scratch/corpus1/join/model.py. Input: key lists, one hashable key per row
(equal keys compare equal; a NaN key is a unique token so it never matches). Output: 1-based row positions,
None for the missing side.

Order: lockstep read of both tables until the shorter one ends (the longer, "major" table is read one row
further); hash entries are created in read order. Each entry emits one group: the matched pairs of the read
prefix, or the unmatched rows of the major side when that side is kept. Then the rest of the major table in
table order, then the unmatched rows of the minor side grouped by key in entry order. Anti joins: table order.
"""

import math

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


def intro_sort(items: list, cmp) -> list:
    """Power BI's Table.Sort order: the .NET introsort over the items with comparer cmp(a, b) -> int. Up to 16 items
    it is an insertion sort (stable); above that, tied items come out in the introsort's order (JOIN1). Port of
    pbi_scratch/corpus1/join/netsort.py, checked against Power BI's answers for 10, 60 and 288 rows."""
    keys = list(items)
    n = len(keys)
    if n < 2:
        return keys

    def swap_if_greater(i, j):
        if i != j and cmp(keys[i], keys[j]) > 0:
            keys[i], keys[j] = keys[j], keys[i]

    def insertion(lo, hi):
        for i in range(lo, hi):
            t = keys[i + 1]
            j = i
            while j >= lo and cmp(t, keys[j]) < 0:
                keys[j + 1] = keys[j]
                j -= 1
            keys[j + 1] = t

    def heapsort(lo, hi):
        nn = hi - lo + 1

        def down(i, nn, lo):
            d = keys[lo + i - 1]
            while i <= nn // 2:
                child = 2 * i
                if child < nn and cmp(keys[lo + child - 1], keys[lo + child]) < 0:
                    child += 1
                if not (cmp(d, keys[lo + child - 1]) < 0):
                    break
                keys[lo + i - 1] = keys[lo + child - 1]
                i = child
            keys[lo + i - 1] = d

        for i in range(nn // 2, 0, -1):
            down(i, nn, lo)
        for i in range(nn, 1, -1):
            keys[lo], keys[lo + i - 1] = keys[lo + i - 1], keys[lo]
            down(1, i - 1, lo)

    def pick_pivot_and_partition(lo, hi):
        middle = lo + ((hi - lo) // 2)
        swap_if_greater(lo, middle)
        swap_if_greater(lo, hi)
        swap_if_greater(middle, hi)
        pivot = keys[middle]
        keys[middle], keys[hi - 1] = keys[hi - 1], keys[middle]
        left, right = lo, hi - 1
        while left < right:
            left += 1
            while cmp(keys[left], pivot) < 0:
                left += 1
            right -= 1
            while cmp(pivot, keys[right]) < 0:
                right -= 1
            if left >= right:
                break
            keys[left], keys[right] = keys[right], keys[left]
        if left != hi - 1:
            keys[left], keys[hi - 1] = keys[hi - 1], keys[left]
        return left

    def intro(lo, hi, depth):
        while hi > lo:
            size = hi - lo + 1
            if size <= 16:
                if size == 2:
                    swap_if_greater(lo, hi)
                    return
                if size == 3:
                    swap_if_greater(lo, hi - 1)
                    swap_if_greater(lo, hi)
                    swap_if_greater(hi - 1, hi)
                    return
                insertion(lo, hi)
                return
            if depth == 0:
                heapsort(lo, hi)
                return
            depth -= 1
            p = pick_pivot_and_partition(lo, hi)
            intro(p + 1, hi, depth)
            hi = p - 1

    intro(0, n - 1, 2 * (int(math.log2(n)) + 1))
    return keys


def top_n(items: list, count: int, cmp) -> list:
    """SORT1 (R2): Power BI's fused Table.FirstN(Table.Sort(...), n) / Table.Range(sorted, 0, n) / Table.MaxN: a binary
    heap whose root is the worst kept item. Items come in table order; cmp(a, b) < 0 means a sorts before b. Each item
    is pushed (sift-up only while strictly worse than the parent); above count the root is popped (the last item moves
    to the root, sift-down picks the left child, the right one only when strictly worse, and swaps with a child that
    is worse or equal). At the end everything is popped and the list reversed. Port of pbi_scratch/corpus1/sort/model.py
    top_n, measured on Power BI answers (ties come out in this order, not in the first-rows order of the full sort)."""
    if count <= 0:
        return []
    heap: list = []

    def down(i: int) -> None:
        size = len(heap)
        while True:
            left = 2 * i + 1
            if left >= size:
                break
            child = left
            if left + 1 < size and cmp(heap[left + 1], heap[left]) > 0:
                child = left + 1
            if cmp(heap[child], heap[i]) >= 0:
                heap[child], heap[i] = heap[i], heap[child]
                i = child
            else:
                break

    def up(i: int) -> None:
        while i > 0:
            parent = (i - 1) // 2
            if cmp(heap[i], heap[parent]) > 0:
                heap[i], heap[parent] = heap[parent], heap[i]
                i = parent
            else:
                break

    def pop():
        top = heap[0]
        last = heap.pop()
        if heap:
            heap[0] = last
            down(0)
        return top

    for item in items:
        heap.append(item)
        up(len(heap) - 1)
        if len(heap) > count:
            pop()
    out: list = []
    while heap:
        out.append(pop())
    return out[::-1]
