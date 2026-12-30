"""UX30.A2 step table: the same steps on a small and on a large table (OI-762, OI-485, OI-769).

The small table decides which cells convert, which are blank or errors, and the order of rows. Cells are compared as
text, numbers as `decimal.Decimal` (THE NUMBER RULE). `python3 tests/test_ux30_a2_step_forms.py` prints the counts."""
from __future__ import annotations

import os
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

from test_ux30_a1_number_forms import BLANKS, GROUPS, NO_NUMBER  # noqa: E402
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

from analytics_studio.power_query_values import model_text_normalizer  # noqa: E402
from analytics_studio import transformations as engine  # noqa: E402

MOMENTS = [f"2026-01-05{sep}08:30:00{part}" for sep in " T" for part in ("", ".5", ".025", ".25")] + [
    "2026-01-05 09:00:00", "1/5/2026 8:30 AM"]
CELLS = list(dict.fromkeys([form for group in GROUPS for form in group] + NO_NUMBER + BLANKS)) + MOMENTS
# a second step needs a column a large table takes: one spelling per number (two texts of one number: OI-760), and
# date/times alone (a large table does not sort or convert again a column with failed cells)
NUMBERS = ["007", "0.50", "2.5", "+5", "-07.10", "-0", "1e3", "1.5e1", "1e-3", "1e-7", "-2.5e-9", "1e15", "1e16",
           "1,234.50", "abc", "", "null"]
DATED = MOMENTS + [""]
WORDS = ["abc", "xyz", "def", "ghi"]
TYPES = sorted(engine.SUPPORTED_COLUMN_TYPES)
RANGES = ("greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal")

SEQUENCES: dict[str, tuple[list[str], list[tuple]]] = {}
for kind in TYPES:
    SEQUENCES[kind] = (CELLS, [("type", kind)])
    used = DATED if kind in ("date", "datetime", "time") else NUMBERS
    for again in ("text", "whole_number", "date"):
        if again != kind:
            SEQUENCES[f"{kind} > {again}"] = (used, [("type", kind), ("type", again)])
for kind, value, used in (("decimal_number", "7", NUMBERS), ("datetime", "2026-01-05 08:30:00.25", DATED)):
    SEQUENCES[f"{kind} > rename > text"] = (used, [("type", kind), ("rename",), ("type", "text")])
    for direction in ("asc", "desc"):
        SEQUENCES[f"{kind} > sort {direction}"] = (used, [("type", kind), ("sort", direction)])
    for operator in RANGES:
        SEQUENCES[f"{kind} > {operator}"] = (used, [("type", kind), ("filter", operator, value)])
    SEQUENCES[f"{kind} > remove duplicates"] = (used, [("type", kind), ("dedupe",)])
for kind in ("whole_number", "decimal_number", "date", "datetime", "time"):
    SEQUENCES[f"none converts: {kind}"] = (WORDS, [("type", kind)])

# sequence -> why. A sequence listed here may differ or be refused; it must be taken out when it no longer is.
OPEN: dict[str, str] = {}
_UNAVAILABLE = "a large table does not offer this type"
_NONE = "a large table refuses a Change Type in which no cell converts (OI-752)"
_FAILED = "a large table refuses this step on a column with failed cells"
for kind in ("fixed_decimal", "time"):
    for name in (kind, f"{kind} > text", f"{kind} > whole_number", f"{kind} > date"):
        OPEN[name] = _UNAVAILABLE
OPEN["none converts: time"] = _UNAVAILABLE
for name in ("boolean", "boolean > text", "boolean > whole_number", "boolean > date", "date > text",
             "date > whole_number", "datetime > whole_number", "datetime > date", "decimal_number > date",
             "text > date", "whole_number > date", "none converts: whole_number", "none converts: decimal_number",
             "none converts: date", "none converts: datetime"):
    OPEN[name] = _NONE
for name in ("decimal_number > rename > text", "decimal_number > sort asc", "decimal_number > sort desc"):
    OPEN[name] = _FAILED
OPEN["decimal_number > remove duplicates"] = "a large table refuses Remove duplicates on a converted decimal column"


def _small_step(c, step: dict) -> bool:
    source = next(s for s in c._project["data_sources"] if s["id"] == c._active_source_id)
    raw = c._raw_candidate_for_edit(source)
    initial = c._source_initial_column_types(source, c._project, raw)
    steps = engine.validate_steps(list(source.get("transform_steps", [])) + [step])
    done = engine.apply_transformations(raw, steps, initial_types=initial)
    return c._commit_transform_steps(c._active_source_id, steps, done)


def _apply(app, small, large, step: tuple) -> bool:
    """Run one step on both; False when the large table did not take it."""
    sid = lambda: large._active_source_id
    store = lambda: next(s for s in large._project["data_sources"] if s["id"] == sid())["store"]["table"]
    before, was = store(), dict(large._active_column_type_map())
    if step[0] == "type":
        assert small.setColumnType("c", step[1]), small.statusMessage
        if was.get("c", "text") == step[1]:
            return True
        large.setColumnType("c", step[1])
    elif step[0] == "rename":
        assert small.rename_column("q", "id") if hasattr(small, "rename_column") else _small_step(
            small, {"op": "rename_column", "column": "q", "new_name": "id"}), small.statusMessage
        large.renameStoreColumn(sid(), "q", "id")
    elif step[0] == "sort":
        assert _small_step(small, {"op": "sort_rows", "column": "c", "direction": step[1]}), small.statusMessage
        large.sortStoreRows(sid(), "c", step[1])
    elif step[0] == "filter":
        assert _small_step(small, {"op": "filter_rows", "column": "c", "operator": step[1], "value": step[2]})
        large.filterStoreRows(sid(), "c", step[1], step[2])
    else:
        assert _small_step(small, {"op": "remove_duplicates", "columns": ["c"]}), small.statusMessage
        large.removeStoreDuplicates(sid(), ["c"])
    settle(app, large)
    return store() != before


def _same(a, b) -> bool:
    a, b = ("" if x is None else str(x) for x in (a, b))
    if a == b:
        return True
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return False


def results(names=None) -> dict[tuple[str, str], tuple]:
    """{(sequence, cell or "rows"): (SAME | DIFFERS | REFUSED, small, large)}"""
    out: dict[tuple[str, str], tuple] = {}
    for name in names or SEQUENCES:
        cells, steps = SEQUENCES[name]
        app, small, large = pair("q,c\n" + "".join(f'{i},"{cell}"\n' for i, cell in enumerate(cells)))
        refused = None
        for step in steps:
            try:
                taken = _apply(app, small, large, step)
            except Exception as exc:  # the small table refuses the step: nothing to compare with
                refused = ("SMALL REFUSED", str(exc)[:200], "")
                break
            if not taken:
                refused = ("REFUSED", "", large.statusMessage)
                break
        if refused:
            out[(name, "rows")] = refused
            continue
        ids = "id" if any(s[0] == "rename" for s in steps) else "q"
        a, b = column(app, small, ids), column(app, large, ids)
        x, y = column(app, small, "c"), column(app, large, "c")
        if steps[-1] == ("type", "datetime"):  # OI-786: a date/time is compared as the Data view shows it
            view = large.dataModel
            y = [view.data(view.index(i, 1)) for i in range(view.rowCount())]
        if steps[-1][0] != "type":
            order = [int(v) for v in a], [int(v) for v in b]
            out[(name, "rows")] = ("SAME" if order[0] == order[1] else "DIFFERS", *order)
            continue
        if steps[-1] != ("type", "datetime"):
            # OI-820: a large table keeps the raw cells and reads them by the loaded rule; the small side is loaded already
            y = list(map(model_text_normalizer(), y))
        for cell, one, two in zip(cells, x, y):
            out[(name, cell)] = ("SAME" if _same(one, two) else "DIFFERS", one, two)
    return out


def test_steps_small_and_large():
    bad: dict[str, list] = {}
    for (name, cell), (verdict, one, two) in results().items():
        if verdict in ("DIFFERS", "REFUSED"):
            bad.setdefault(name, []).append((cell, one, two))
    assert not {n: v[:3] for n, v in bad.items() if n not in OPEN}
    assert not sorted(set(OPEN) - set(bad)), "no longer differs: take it out of OPEN"


if __name__ == "__main__":
    found = results(sys.argv[1:] or None)
    counts = Counter(verdict for verdict, _a, _b in found.values())
    print("RESULT", dict(counts))
    shown: Counter = Counter()
    for (name, cell), (verdict, one, two) in found.items():
        if verdict != "SAME":
            shown[name, verdict] += 1
            if shown[name, verdict] == 1:
                print(verdict, "|", name, "|", cell, "| small", str(one)[:120], "| large", str(two)[:160])
    print("BY SEQUENCE", {f"{n} [{v}]": k for (n, v), k in shown.items()})
