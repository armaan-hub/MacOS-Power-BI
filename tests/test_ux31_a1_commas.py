"""UX31.A1 (OI-755 / OI-791): a number column whose cells carry thousands commas, on a small and on a large table.
Expected values are plain Decimal on the cells written here."""
from __future__ import annotations

import os
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402

from analytics_studio.controller import _VISUAL_MEASURE_PREFIX  # noqa: E402
from analytics_studio.store import dax_sql  # noqa: E402

DECIMALS = [("x", "1,234.50"), ("y", "2,000.00"), ("x", "15.25"), ("z", "1,234.50")]
WHOLES = [("x", "1,000"), ("x", "8"), ("y", "-2,000"), ("z", "")]


def _csv(rows) -> str:
    return "G,Q,A\n" + "".join(f'{g},1,"{a}"\n' for g, a in rows)


def _numbers(rows) -> list[Decimal]:
    return [Decimal(a.replace(",", "")) for _g, a in rows if a]


def _shown(number: Decimal) -> str:
    if number == number.to_integral_value():
        return f"{int(number):,}"
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}"


def _plain(number: Decimal) -> str:
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _card(app, c, field, agg=None):
    sweep.reset(c)
    sweep.add(c, "card", [("Fields", field)], agg={("Fields", field): agg} if agg else None)
    return str(sweep.settle(app, c, lambda c: c.visualCardData("v")).get("value"))


@pytest.mark.parametrize("rows", [DECIMALS, WHOLES], ids=["decimal", "whole"])
def test_commas_small_and_large(rows):
    numbers = _numbers(rows)
    total = sum(numbers, Decimal(0))
    app, small, large = pair(_csv(rows))
    for c in (small, large):
        kind = "small" if c is small else "large"
        assert _card(app, c, "A", "sum") == _shown(total), kind
        assert _card(app, c, "A", "average") == _shown(total / len(numbers)), kind

        table = c._table_catalog[0]["name"]
        for dax, want in (("SUM", total), ("MIN", min(numbers)), ("MAX", max(numbers))):
            assert c.create_measure(f"{dax} of A", f"{dax}('{table}'[A])"), c.statusMessage
            assert _card(app, c, _VISUAL_MEASURE_PREFIX + f"{dax} of A") == _shown(want), (kind, dax)

        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "A")], title="s")
        sweep.add(c, "card", [("Fields", "A")], title="k")
        labels = [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", ""))]
        assert sorted(x for x in labels if x not in ("", "(Blank)")) == sorted({_plain(n) for n in numbers}), kind
        # every pick keeps the rows of its number, also the pick a project saved with the file's spelling ("1,234.50")
        for spelled in sorted({a for _g, a in rows if a}):
            number = Decimal(spelled.replace(",", ""))
            for label in (_plain(number), spelled):
                c.selectVisual("")
                c.toggle_cross_filter("s", label)
                got = str(sweep.settle(app, c, lambda c: c.visualCardData("k")).get("value"))
                ticked = [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", "")) if i["selected"]]
                assert got == _shown(number * numbers.count(number)), (kind, label)
                assert ticked == [_plain(number)], (kind, label)
                c.selectVisual("")
                c.toggle_cross_filter("s", label)

        for operator, typed, keep in (("equals", "1,000", lambda n: n == 1000),
                                      ("greater_than", "1,000", lambda n: n > 1000)):
            sweep.reset(c)
            sweep.add(c, "card", [("Fields", "A")], title="k", agg={("Fields", "A"): "sum"})
            assert c.addPageFilterRule(c._active_source_id, "A", operator, typed, "", "", "and"), c.statusMessage
            got = str(sweep.settle(app, c, lambda c: c.visualCardData("k")).get("value"))
            kept = [n for n in numbers if keep(n)]
            assert got == (_shown(sum(kept, Decimal(0))) if kept else "—"), (kind, operator)


def test_many_comma_cells_are_not_refused(monkeypatch):
    """Comma cells are read in SQL: they do not count towards the limit of numbers written in unusual ways."""
    amounts = [f"{n},000.5" for n in range(1, 8)]
    app, _small, large = pair(_csv([("x", a) for a in amounts]))
    monkeypatch.setattr(dax_sql, "NUMBER_ODD_CELLS_MAX", 3)
    sweep.reset(large)
    sweep.add(large, "slicer", [("Fields", "A")], title="s")
    labels = [str(i["label"]) for i in sweep.settle(app, large, lambda c: c.slicerItems("s", ""))]
    assert sorted(labels) == sorted(_plain(Decimal(a.replace(",", ""))) for a in amounts), large.statusMessage


def test_a_text_column_keeps_its_commas():
    app, small, large = pair('G,Q,T\nx,1,"1,000"\ny,1,abc\n')
    for c in (small, large):
        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "T")], title="s")
        labels = [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", ""))]
        assert sorted(labels) == ["1,000", "abc"]


@pytest.mark.parametrize("step", ["sort", "filter"])
def test_power_query_steps_read_commas_of_a_number_column(step):
    """Sort rows and Filter rows of a large number column: by number, as on a small table (not by text, not refused)."""
    app, _small, large = pair('G,Q,A\nx,1,"1,234.50"\ny,1,"2,000.00"\nx,1,15.25\nz,1,900\n')
    source = large._active_source_id
    if step == "sort":
        assert large.sortStoreRows(source, "A", "asc"), large.statusMessage
        want = ["15.25", "900", "1,234.50", "2,000.00"]
    else:
        assert large.filterStoreRows(source, "A", "greater_than", "1000"), large.statusMessage
        want = ["1,234.50", "2,000.00"]
    settle(app, large)
    model = large.dataModel
    for _ in range(50):
        app.processEvents()
    assert [str(model.data(model.index(row, 2))) for row in range(model.rowCount())] == want, large.statusMessage
