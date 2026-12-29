"""UX30.A1 form table: one number, many spellings, on a small and on a large table (OI-755).

Every case is one column. The expected values are plain `decimal.Decimal` on the cells written here; nothing is taken
from the app or from analytics_studio/number_rule.py. `python3 tests/test_ux30_a1_number_forms.py` prints the counts of
SAME / DIFFERS / REFUSED for each question.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from collections import Counter, defaultdict
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402

# forms of ONE number stand in one group
GROUPS = [
    ["7", "007", "7.0", "7."], [".5", "0.5", "0.50"], ["2.5", "2.50"], ["+5", "5", " 5"], ["-7.1", "-07.10"],
    ["0", "0.0", "-0", "-0.0", "0E+5"], ["1e3", "1E+3", "1000", "1,000"], ["1.5e1", "15.0", "15"],
    ["1e-3", "0.001", "0.0010"], ["1e-7", "0.0000001", "0.00000010"], ["-2.5e-9"], ["1e15", "1000000000000000"],
    ["1e16"], ["1e30", "1E+30"], ["0.1234567890123456", "0.12345678901234560"], ["12345678901234567"],
    ["12345678901234567.5"], ["1,234.50"],
]
NO_NUMBER = ["abc", "(3)", "5%"]
BLANKS = ["", "null", "  "]

CASES: dict[str, list[str]] = {}
for group in GROUPS:
    for form in group:
        CASES[f"one {form}"] = [form, "8"]
    for a, b in combinations(group, 2):
        CASES[f"pair {a}|{b}"] = [a, b]
for form in NO_NUMBER + BLANKS:
    CASES[f"odd {form!r}"] = [form, "8"]
CASES["no value at all"] = ["", ""]

MODES = ("import", "decimal", "whole")
QUESTIONS = ("slicer", "column", "legend", "table", "matrix", "filter list", "filter search", "pick",
             "saved pick", "top n", "distinct count", "sum")
NAMES = list(CASES)
ROWS = 3  # row 0, row 1, and row 2 that is "abc" in the second copy of a column

# (mode, question, case, with_abc) -> why. A case listed here may DIFFER; it must be taken out when it no longer does.
OPEN: dict[tuple[str, str, str, bool], str] = {
    # OI-755: Top N 1 of a converted column of zeros keeps the blank row on a small table, not on a large one
    ("decimal", "top n", "pair 0|-0", False): "blank beside zero in Top N",
    ("decimal", "top n", "pair 0|-0", True): "blank beside zero in Top N",
    # OI-755 named cases left by UX31.A1
    ("whole", "column", "one  5", False): "order of equal values beside a blank",
    ("whole", "legend", "one  5", False): "order of equal values beside a blank",
    ("whole", "matrix", "one  5", False): "order of equal values beside a blank",
    ("import", "pick", "odd '  '", False): "text column: a large (Blank) pick leaves out a cell of spaces",
    ("import", "pick", "odd '  '", True): "text column: a large (Blank) pick leaves out a cell of spaces",
    ("decimal", "saved pick", "odd ''", False): "column of blanks: no tick on the small table",
    ("decimal", "saved pick", "odd ''", True): "column of blanks: no tick on the small table",
    ("whole", "saved pick", "odd ''", True): "column of blanks: no tick on the small table",
}

_WIDE = Context(prec=80)


def _number(cell) -> Decimal | None:
    text = str(cell).strip().replace(",", "")
    if not text or text.lower() in ("nan", "inf", "infinity") or "_" in text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _text(number: Decimal) -> str:
    """The expected text of a number, by the rule of the brief, written here on purpose."""
    if number == 0:
        return "0"
    plain = format(number, "f")
    if "." in plain:
        plain = plain.rstrip("0").rstrip(".")
    digits = plain.lstrip("-").replace(".", "").strip("0")
    size = abs(number)
    if len(digits) <= 15:
        if size < Decimal("0.0001"):
            mantissa, exponent = format(float(number), ".14E").split("E")
            return f"{mantissa.rstrip('0').rstrip('.')}E{exponent}"
        if size >= Decimal("1E+16"):
            mantissa, exponent = format(float(number), ".14E").split("E")
            return f"{mantissa.rstrip('0').rstrip('.')}E{exponent}"
    return plain


def _needs_rule(cells: list[str], commas: bool = True) -> bool:
    written: dict[Decimal, str] = {}
    for cell in cells:
        number = _number(cell)
        if number is None:
            continue
        if "e" in cell.lower() or (commas and "," in cell) or (number == 0 and cell.strip().startswith("-")):
            return True
        if written.setdefault(number, cell) != cell:
            return True
    return False


def _as_label(label) -> str:
    """A label as compared: every way of showing "no value" is one word."""
    return "<blank>" if str(label) in ("", "(Blank)", "(null)", "(Null)", "(Empty text)", "None", "Error") else str(label)


def _numbers(labels) -> Counter:
    out: Counter = Counter()
    for label in labels:
        number = _number(label)
        if number is not None:
            out[number] += 1
    return out


class Side:
    def __init__(self, app, controller, kind):
        self.app, self.c, self.kind = app, controller, kind

    def table(self):
        return self.c._active_source_id

    def read(self, getter):
        return sweep.settle(self.app, self.c, getter)

    def draw(self, vtype, wells, getter, title="v", agg=None):
        sweep.reset(self.c)
        sweep.add(self.c, vtype, wells, title=title, agg=agg)
        return self.read(getter)


def _ask(side: Side, column: str, question: str):
    """The answer of one question, or ("REFUSED", words)."""
    c = side.c
    if question == "slicer":
        got = side.draw("slicer", [("Fields", column)], lambda c: c.slicerItems("v", ""))
        out = [_as_label(i["label"]) for i in got]
    elif question == "column":
        got = side.draw("column", [("X-axis", column), ("Y-axis", "Q")], lambda c: c.visualSeries("v"))
        out = [(_as_label(r["label"]), float(r["value"])) for r in got]
    elif question == "legend":
        got = side.draw("column", [("X-axis", "G"), ("Y-axis", "Q"), ("Legend", column)], lambda c: c.visualSeries("v"))
        out = [(_as_label(part["label"]), float(part["value"])) for r in got for part in r.get("segments", [])]
    elif question == "table":  # a number column is summed in a table: the sum per group
        got = side.draw("table", [("Fields", "G"), ("Fields", column)], lambda c: c.visualTableData("v"))
        out = [str(r["values"][1]) for r in got.get("rows", [])]
    elif question == "matrix":
        got = side.draw("matrix", [("Rows", column), ("Values", "Q")], lambda c: c.visualMatrixData("v"))
        out = [(_as_label(r.get("category")), str(r.get("values", [""])[-1])) for r in got.get("rows", [])]
    elif question == "filter list":
        out = [_as_label(i["label"]) for i in side.read(lambda c: c.pageFilterValues(side.table(), column))]
    elif question == "filter search":
        out = [_as_label(i["label"]) for i in side.read(lambda c: c.searchPageFilterValues(side.table(), column, "5"))]
    elif question == "pick":
        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", column)], title="s")
        sweep.add(c, "card", [("Fields", "Q")], title="k")
        labels = [str(i["label"]) for i in side.read(lambda c: c.slicerItems("s", ""))]
        out = []
        for label in labels:
            c.selectVisual("")
            c.toggle_cross_filter("s", label)
            out.append((_as_label(label), str(side.read(lambda c: c.visualCardData("k")).get("value"))))
            c.selectVisual("")
            c.toggle_cross_filter("s", label)
    elif question == "top n":
        sweep.reset(c)
        sweep.add(c, "column", [("X-axis", column), ("Y-axis", "Q")])
        ok = c.addVisualTopNFilter("v", side.table(), column, "top", 1, "Q")
        if not ok:
            return ("REFUSED", c.statusMessage)
        out = sorted(_as_label(r["label"]) for r in side.read(lambda c: c.visualSeries("v")))
    elif question == "distinct count":
        got = side.draw("matrix", [("Rows", "G"), ("Values", column)], lambda c: c.visualMatrixData("v"),
                        agg={("Values", column): "distinctcount"})
        out = [str(r.get("values", [""])[-1]) for r in got.get("rows", [])]
    else:
        got = side.draw("card", [("Fields", column)], lambda c: c.visualCardData("v"),
                        agg={("Fields", column): "sum"})
        out = [str(got.get("value"))]
    if not out or out == ["None"] or out == [""]:
        said = str(c.statusMessage)
        if side.kind == "large" and said and not said.startswith(("Added", "Loaded", "Ready")):
            return ("REFUSED", said)
    return out


def _cells_of(mode: str, case: str, bad: bool) -> list[str]:
    cells = list(CASES[case]) + (["abc"] if bad else [""])
    return cells


def _column_type(side: Side, column: str) -> str:
    for table in side.c._table_catalog:
        types = table.get("columnTypes", {})
        if column in types:
            return types[column]
    return ""


def _number_column(side: Side, column: str) -> bool:
    return _column_type(side, column) in ("whole_number", "decimal_number")


_WHOLE_TOP = Decimal(9223372036854775807)  # beyond it a Change Type to Whole number gives an error cell: no value


def _judge(question: str, mode: str, cells: list[str], small, large, typed: bool, whole: bool = False) -> str:
    if isinstance(large, tuple) and large[0] == "REFUSED":
        return "REFUSED"
    if not typed:
        return "SAME" if small == large else "DIFFERS"
    numbers = [n for n in (_number(cell) for cell in cells) if n is not None]
    if mode == "whole":
        numbers = [n.quantize(Decimal(1), rounding=ROUND_HALF_EVEN, context=_WIDE) for n in numbers
                   if abs(n) <= _WHOLE_TOP]
    text_of = (lambda n: format(n, "f") if n else "0") if whole else _text  # a whole number is written with all its digits
    rule = _needs_rule(cells, commas=mode == "import")  # a Change Type writes the cells without their commas
    want = Counter(set(numbers))
    if question in ("sum", "table"):
        def as_number(out):
            return _number(out[0]) if out else None
        total = sum(numbers, Decimal(0))
        ok = small == large and (not numbers or (as_number(small) is not None and
                                                 abs(float(as_number(small)) - float(total)) <= abs(float(total)) * 1e-9 + 0.006))
        return "SAME" if ok else "DIFFERS"
    if question == "distinct count":
        if not numbers:  # a column without any value: what both sizes count is what counts
            return "SAME" if small == large else "DIFFERS"
        blank = len(numbers) < len(cells)
        ok = small == large and small and small[0] in (str(len(want) + blank), str(len(want)))
        return "SAME" if ok else "DIFFERS"
    if small != large:
        return "DIFFERS"
    labels = [row[0] if isinstance(row, tuple) else row for row in small]
    if question == "top n":
        return "SAME" if labels else "DIFFERS"
    if question == "filter search":
        expected = Counter(n for n in want if "5" in text_of(n))
        return "SAME" if not rule or _numbers(labels) == expected else "DIFFERS"
    if _numbers(labels) != want:
        return "DIFFERS"
    if rule and sorted(x for x in labels if _number(x) is not None) != sorted(text_of(n) for n in want):
        return "DIFFERS"
    if question in ("column", "table", "matrix", "legend", "pick"):
        count = Counter(numbers)
        for label, value in small:
            number = _number(label)
            if number is not None and _number(value) != count[number]:
                return "DIFFERS"
    return "SAME"


def _build(mode: str, bad: bool, cases: list[str]):
    names = [f"c{i}" for i in range(len(cases))]
    lines = [",".join(["G", "Q"] + names)]
    for row in range(ROWS):
        cells = [_cells_of(mode, case, bad)[row] for case in cases]
        lines.append(",".join(["x", "1"] + [f'"{cell}"' if "," in cell or cell != cell.strip() else cell for cell in cells]))
    app, small, large = pair("\n".join(lines) + "\n")
    return app, Side(app, small, "small"), Side(app, large, "large"), names


def _run_mode(mode: str, bad: bool, questions=QUESTIONS, only=None, deadline=None):
    cases = [case for case in NAMES if only is None or case in only]
    app, small, large, names = _build(mode, bad, cases)
    refused: set[str] = set()
    if mode != "import":
        for column in names:
            for side in (small, large):
                ok = side.c.setColumnType(column, f"{mode}_number")
                settle(app, side.c)
                # a large table that refuses in words keeps the old type: ask for the new type itself
                if side.kind == "large" and (not ok or _column_type(side, column) != f"{mode}_number"):
                    refused.add(column)
    results = {}
    if "saved pick" in questions:  # first, on controllers no other question has touched
        results.update(_saved_picks(app, small, large, mode, bad, names, cases, refused))
    for column, case in zip(names, cases):
        cells = _cells_of(mode, case, bad)
        typed = _number_column(small, column)
        for question in questions:
            if question == "saved pick":
                continue
            if column in refused:
                results[(mode, question, case, bad)] = ("REFUSED", None, "change type refused")
                continue
            got = [_ask(side, column, question) for side in (small, large)]
            whole = _column_type(small, column) == "whole_number"
            results[(mode, question, case, bad)] = (_judge(question, mode, cells, *got, typed, whole), got[0], got[1])
    return results


SLICERS_PER_PAGE = 12  # all picks of one page filter each other: one bad column must not hide every other one


def _saved_picks(app, small, large, mode, bad, names, cases, refused):
    """One slicer per column with its first item picked, saved, opened again: what is ticked and how many rows stay."""
    answers = []
    for side in (small, large):
        c = side.c
        sweep.reset(c)
        picked, page_of = {}, {}
        for column in names:
            if column in refused:
                continue
            if page_of and len(page_of) % SLICERS_PER_PAGE == 0:
                c.add_page()
                c.setActivePage(len(c._project["report"]["pages"]) - 1)
            page_of[column] = len(c._project["report"]["pages"]) - 1
            title = f"s_{column}"
            sweep.add(c, "slicer", [("Fields", column)], title=title)
            labels = [str(i["label"]) for i in side.read(lambda c: c.slicerItems(title, ""))]
            # every slicer picks the value of the first row, so the picks of all slicers keep that row
            first = CASES[cases[names.index(column)]][0]
            wanted = [l for l in labels if l == first] or [
                l for l in labels if _number(first) is not None and _number(l) == _number(first)]
            if wanted:
                picked[column] = wanted[0]
        for column, label in picked.items():
            c.setActivePage(page_of[column])
            c.selectVisual("")
            c.toggle_cross_filter(f"s_{column}", label)
        path = Path(tempfile.mkdtemp()) / "p.npa"
        assert c._save_to(path), c.statusMessage
        assert c.open_project_path(path), c.statusMessage
        settle(app, c)
        ticked = {}
        for column in picked:
            c.setActivePage(page_of[column])
            ticked[column] = [_as_label(i["label"]) for i in
                              side.read(lambda c: c.slicerItems(f"s_{column}", "")) if i["selected"]]
        answers.append(ticked)
    out = {}
    for column in sorted(set(answers[0]) | set(answers[1])):
        a, b = answers[0].get(column), answers[1].get(column)
        out[(mode, "saved pick", cases[names.index(column)], bad)] = (
            "SAME" if a == b and a is not None and len(a) == 1 else "DIFFERS", a, b)
    return out


def run(modes=MODES, questions=QUESTIONS, only=None):
    results = {}
    for mode in modes:
        for bad in (False, True):
            start = time.monotonic()
            results.update(_run_mode(mode, bad, questions, only))
            print(f"# {mode} abc={bad}: {time.monotonic() - start:.1f} s", flush=True)
    return results


def report(results):
    counts = defaultdict(Counter)
    for (_mode, question, _case, _bad), (verdict, _s, _l) in results.items():
        counts[question][verdict] += 1
    total = Counter()
    for question in QUESTIONS:
        if question in counts:
            total.update(counts[question])
            print(f"{question:15} SAME {counts[question]['SAME']:4}  DIFFERS {counts[question]['DIFFERS']:4}"
                  f"  REFUSED {counts[question]['REFUSED']:4}")
    print(f"{'TOTAL':15} SAME {total['SAME']:4}  DIFFERS {total['DIFFERS']:4}  REFUSED {total['REFUSED']:4}")


# The pytest run: a slice that stays under three minutes. The whole table is `python3 tests/test_ux30_a1_number_forms.py`.
SLICE = [
    "pair 7|7.0", "pair 0|-0", "pair 2.5|2.50", "pair 1e3|1000", "pair 1.5e1|15", "pair 0.0000001|0.00000010",
    "one 1e-7", "one 1e30", "one 007", "pair 0.5|0.50", "pair 1000|1,000",
]


def test_number_forms_small_and_large():
    results = run(modes=("import", "decimal"), only=set(SLICE))
    differs = {key: (small, large) for key, (verdict, small, large) in results.items() if verdict == "DIFFERS"}
    new = {key: value for key, value in differs.items() if key not in OPEN}
    fixed = [key for key in OPEN if key in results and results[key][0] != "DIFFERS"]
    assert not new, f"{len(new)} cases differ: {dict(list(new.items())[:8])}"
    assert not fixed, f"take these out of OPEN: {fixed}"


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--modes", nargs="*", default=list(MODES))
    parser.add_argument("--slice", action="store_true")
    parser.add_argument("--questions", nargs="*", default=list(QUESTIONS))
    parser.add_argument("--show", type=int, default=0)
    args = parser.parse_args()
    found = run(args.modes, args.questions, set(SLICE) if args.slice else None)
    report(found)
    for key, (verdict, small, large) in [item for item in found.items() if item[1][0] == "DIFFERS"][: args.show]:
        print(key, "small", small, "large", large)
