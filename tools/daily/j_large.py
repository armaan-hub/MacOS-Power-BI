"""D83-D93 (UX11.1): eleven jobs on large tables (the store path). Expected values come from user_expect3.py (committed before the
first run); a failing step is an app defect, a missing feature or a driver gap, never a reason to change an expectation.

Time limits (the team's own): load 60 s (100,000 rows) or 120 s (1,000,000 rows); each report change 10 s (100,000 rows) or 15 s
(1,000,000 rows), measured until the visual shows its value. The seconds of every step go to <out>/Dnn_seconds.txt."""

from __future__ import annotations

import functools
import re
import time

from analytics_studio.store.candidate import large_table_message
from daily import user_data3 as u
from daily import user_expect3 as ue
from daily.core import DriverGap, journey
from daily.j_features import card_text_lines
from daily.j_report import table_grid
from daily.j_user import (click_bar, click_slicer, file_save_as, matrix_grid, matrix_headers, names, page_filter,
                          status_line)
from daily.j_user2 import drag_field, focus_table, load, new_visual, relate
from daily.ui import (add_visual, card_texts, centre, chart_back, chart_geometry, chart_table, data_view, ensure_field, goto, pane_table,
                      rect_in)
from journeys import common

LOAD, LOAD_1M = 60, 120
STEP, STEP_1M = 10, 15
WATCHDOG, WATCHDOG_HEAVY = 360, 600
# UX12.1 targets, set before the first run. They do not change PASS / FAIL (the limits above do): a miss is listed by name.
CHANGE, CHANGE_1M, LOAD_TARGET = 2, 5, 5  # seconds of app time (busy_s) per change; wall seconds of the load timer
MILLION = ("D92", "D93")
REFUSAL = re.compile(r'"([^"]*(?:cannot show a large table|not available for large|not available on a large table|'
                     r'of a large table needs|on a large table|which large tables|uses more than one grouping field)[^"]*)"')


# ------------------------------------------------------------------ helpers
SNAPSHOT_CUT = 60  # the driver's snapshot cuts every text after this many characters
# the app's sentences that are longer than that: whole ones, and the fixed ends of those that start with a visual's name
SENTENCES = ("A visual of a large table needs a DAX measure in its value well, not a column.",
             large_table_message("Model relationships"), large_table_message("Report view"),
             large_table_message("Report filters"), large_table_message("Report visual data"))
ENDS = (" uses more than one grouping field, which large tables do not support yet.",
        " needs a DAX measure in its value well on a large table.")


def whole(cut: str) -> str:
    """The app's full sentence behind a text the snapshot cut (an unknown sentence is marked with "...")."""
    if len(cut) < SNAPSHOT_CUT:
        return cut
    for sentence in SENTENCES:
        if sentence.startswith(cut):
            return sentence
    for end in ENDS:
        for size in range(len(end), 3, -1):
            if cut.endswith(end[:size]):
                return cut + end[size:]
    return cut + "..."


def refusal(d) -> str:
    found = REFUSAL.search(common.text_of(d))
    return whole(found.group(1)) if found else ""


def is_change(command: str, args: dict) -> bool:
    """One command that alters the report: field drop, switch, slicer pick, filter Apply, bar click, drill."""
    if command == "drag":
        return True
    if command == "key":  # delete, undo, redo; arrows, Return and Escape only move or confirm
        return str(args.get("keys", "")).lower() in ("delete", "backspace", "ctrl+z", "ctrl+y")
    if command == "call":  # the driver's controller calls all change the report
        return str(args.get("name", "")).startswith(("add_", "set_"))
    if command == "type":  # typing into a slicer filters at once; a filter pane's value waits for Apply (a click)
        return bool(re.match(r"name=slicer\w*_", str(args.get("locator", ""))))
    if command != "click":
        return False
    locator = str(args.get("locator", ""))
    if locator.startswith(("name=visualPropertyToggle_", "name=applyFieldFilterButton", "name=visualHeader_drillUp")):
        return True
    if re.match(r"name=slicer\w*_", locator):
        return True
    # a click at (4, 4) only selects the chart card; any other point inside it is a bar
    return locator.startswith("name=chartCard_") and list(args.get("offset") or [4, 4]) != [4, 4]


def watch_changes(d, ctx) -> None:
    """Note the app time of every change command in ctx.state["changes"] and <out>/Dnn_changes.txt."""
    send = d.request

    def request(command: str, **args):
        result = send(command, **args)
        if isinstance(result, dict) and "busy_s" in result and is_change(command, args):
            what = f"{command} {args.get('locator') or args.get('to') or ''}".strip()
            changes = ctx.state.setdefault("changes", [])
            changes.append((ctx.current or "", what, result["busy_s"]))
            (ctx.out / f"{ctx.jid}_changes.txt").write_text(
                "".join(f"{step}\t{name}\t{busy}\n" for step, name, busy in changes), encoding="utf-8")
        return result

    d.request = request


def targets_of(jid: str, state: dict) -> dict:
    """The journey against the targets: changes (app time) and the load timer (wall)."""
    limit = CHANGE_1M if jid in MILLION else CHANGE
    changes = state.get("changes", [])
    over = [f"{jid} {step}: {name} took {busy:g} s, target {limit} s" for step, name, busy in changes if busy > limit]
    load_seconds = state.get("seconds", {}).get("load")
    if load_seconds is not None and load_seconds > LOAD_TARGET:
        over.append(f"{jid} load: {load_seconds:g} s, target {LOAD_TARGET} s")
    totals: dict[str, float] = {}
    for step, _, busy in changes:
        totals[step] = totals.get(step, 0.0) + busy
    return {"changes": len(changes), "within": sum(1 for c in changes if c[2] <= limit), "over": over,
            "steps": len(totals), "steps_within": sum(1 for total in totals.values() if total <= limit),
            "met": load_seconds is not None and not over}


def record(ctx, label: str, value: float) -> None:
    seconds = ctx.state.setdefault("seconds", {})
    seconds[label] = round(value, 1)
    changes = ctx.state.get("changes", [])
    mine = changes[ctx.state.get("counted", 0):]  # the changes made since the last timer was read
    ctx.state["counted"] = len(changes)
    app = f"{sum(c[2] for c in mine):.2f}" if mine else "-"
    print(f"{ctx.jid} seconds {label} wall {seconds[label]} app {app}", flush=True)
    (ctx.out / f"{ctx.jid}_seconds.txt").write_text("".join(f"{k} {v}\n" for k, v in seconds.items()), encoding="utf-8")


def until(d, ctx, label: str, started: float, limit: float, probe) -> None:
    """Wait until `probe()` returns "" (the visual shows its value). A refusal sentence of the app is a missing feature;
    a value still wrong, empty or late at the limit is an app defect."""
    while True:
        d.wait("idle", timeout=max(30, limit * 2))
        seen = time.monotonic() - started  # the recorded wall seconds: measured before the read, as before
        mark = len(getattr(d, "driver_log", ()))  # replies from here on belong to this probe
        try:
            wrong = probe()
        except DriverGap:
            raise
        except Exception as exc:  # the visual is not there yet, or shows nothing
            wrong = str(exc) if isinstance(exc, AssertionError) else f"{type(exc).__name__}: {exc}"
        # judged on `seen` (the probe's own clicks, waits and parsing are not the app's), less the server's reading time
        # of the EARLIER probes, plus the time the probe's reads waited for a blocked window thread (OI-234). The probe's
        # first request counts too, read or not: nothing the probe did can have caused its wait.
        after = time.monotonic() - started
        log = getattr(d, "driver_log", [])
        earlier = sum(spent or 0.0 for at, spent, _ in log[:mark] if at > started)
        blocked = sum(wait for i, (_, spent, wait) in enumerate(log[mark:]) if i == 0 or spent is not None)
        judged = seen - earlier + blocked

        def note() -> None:  # OI-618: every large step shows its wall time beside the time it is judged on
            print(f"{ctx.jid} judged {label}: wall {after:.1f} s, judged {judged:.1f} s", flush=True)

        if not wrong:
            note()
            record(ctx, label, seen)
            if after > limit >= judged:
                reads = sum(spent or 0.0 for at, spent, _ in log if at > started)  # OI-505: not the clicks and waits
                print(f"{ctx.jid} driver slow: {label} wall {after:.1f} s, driver {reads:.1f} s, "
                      f"app {judged:.1f} s, limit {limit:g} s", flush=True)
            ctx.check(judged <= limit, f"app defect: {label} took {judged:.1f} s, limit {limit:g} s "
                                       f"(wall {after:.1f} s, driver {after - judged:.1f} s)")
            return
        sentence = refusal(d)
        if sentence:
            note()
            record(ctx, label, seen)
            ctx.check(False, f"missing feature: {sentence}")
        if wrong.startswith("missing feature:"):
            note()
            record(ctx, label, seen)
            ctx.check(False, wrong)
        if judged > limit:
            note()
            record(ctx, label, seen)
            ctx.check(False, f"app defect: {label} not shown within {limit:g} s: {wrong}; status {status_line(d)!r}")
        time.sleep(0.5)


def shows(text: str, want: float) -> bool:
    """A shown number equals `want` at the precision it is shown with (1,234.56 or an abbreviated 1.23M)."""
    found = re.fullmatch(r"(-?)\$?(\d+)(?:\.(\d+))?\s?(K|M|B|bn)?%?", str(text).strip().replace(",", ""))
    if not found:
        return False
    sign, whole, part, unit = found.groups()
    scale = {None: 1, "K": 1e3, "M": 1e6, "B": 1e9, "bn": 1e9}[unit]
    value = float(f"{sign}{whole}.{part or 0}") * scale
    tolerance = 0.5 * 10 ** -len(part or "") * scale if unit else 0.005
    return abs(value - want) <= tolerance + 1e-9


def diff(got: dict, want: dict, factor: float = 0.01) -> str:
    """"" when the shown texts `got` are exactly the values `want` (cents by default), else the first differences."""
    if set(got) != set(want):
        return f"labels {sorted(map(str, got))[:6]} ({len(got)}), expected {sorted(map(str, want))[:6]} ({len(want)})"
    wrong = [(k, got[k], round(want[k] * factor, 4)) for k in want if not shows(got[k], want[k] * factor)]
    return f"(label, shown, expected) {wrong[:3]}" if wrong else ""


def texts_by_name(d, prefix: str) -> dict[str, str]:
    return dict(re.findall(rf'#({re.escape(prefix)}[^"@]*?) "([^"]*)" @', common.text_of(d)))


def card_shows(d, *wants: float) -> str:
    """"" when the card values on the page (in page order) show `wants`."""
    tiles = texts_by_name(d, "cardTileValue_")  # a card with several values draws one tile each
    got = [tiles[k] for k in sorted(tiles, key=lambda k: int(k.rsplit("_", 1)[1]))] if tiles else card_texts(d)
    if len(got) < len(wants) or not all(shows(g, w) for g, w in zip(got, wants)):
        return f"cards {got}, expected {list(wants)}"
    return ""


def step_combo(d, name: str, text: str) -> None:
    """Choose an entry of a QML ComboBox by stepping it with the arrow keys (lists longer than qml_combo_pick's 10)."""
    for key in ("down", "up"):
        for _ in range(20):
            if text in re.findall(r'QQuickText\w*(?:#\S+)? "([^"]*)"', common.text_of(d, f"name={name}")):
                return
            d.key(key, on=f"name={name}")
            d.wait("idle")
    raise AssertionError(f"{name}: entry {text!r} not reachable")


def table_of(d, card: str) -> tuple[list[str], list[list[str]]]:
    """(headers, rows) of the visual's "Show as table" view; the chart is a canvas, so this is the driver's readout."""
    d.click(f"name=chartCard_{card}", offset=(4, 4))  # a click in the middle of a chart can select a bar
    d.wait("idle")
    d.click("name=visualHeader_more")
    d.wait("idle")
    disabled = bool(re.search(r'"Show as table" \[?disabled', common.text_of(d, "name=visualHeader_showAsTable")))
    d.key("Escape")
    d.wait("idle")
    if disabled:
        raise AssertionError(f"missing feature: Show as table is greyed out for the {card} (its values are only painted)")
    rows = chart_table(d)
    try:
        lines = common.text_of(d, "name=visualHeader_tableHeader")
        headers = re.findall(r'QQuickText "([^"]*)" @', lines)
    finally:
        chart_back(d)
    return headers, rows


def by_label(d, card: str) -> dict[str, str]:
    return {r[0]: r[1] for r in table_of(d, card)[1] if len(r) > 1}


def pieces(d, card: str) -> dict[tuple[str, str], str]:
    headers, rows = table_of(d, card)
    return {(r[0], headers[i]): r[i] for r in rows for i in range(1, min(len(r), len(headers))) if r[i] != ""}


def add_chart(d, vtype: str, wells: dict[str, str], table: str, new: bool = False) -> str:
    """add_visual and the title of the chart card it made."""
    goto(d, "Report")
    before = set(names(d, "chartCard_"))
    add_visual(d, vtype, wells, table, new=new)
    after = [n for n in names(d, "chartCard_") if n not in before] or names(d, "chartCard_")
    if not after:
        raise AssertionError(f"no {vtype} chart on the page; status {status_line(d)!r}")
    return after[0].removeprefix("chartCard_")


def drop(d, table: str, field: str, well: str) -> None:
    """Drag a field onto a well."""
    ensure_field(d, table, field)
    d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
    d.wait("idle")


def aggregation(d, index: int, label: str) -> None:
    """The well chip's aggregation menu of the index-th value field of the selected visual."""
    sentence = refusal(d)
    if sentence:
        raise AssertionError(f"missing feature: {sentence}")
    d.click(f"name=visualFieldAggregation index={index}")
    d.wait("idle")
    d.click(f"text={label} index=0")
    d.wait("idle")


def toggle(d, key: str) -> None:
    """Flip a Format pane switch."""
    d.click("name=visualTab_format")
    d.wait("idle")
    d.click(f"name=visualPropertyToggle_{key}")
    d.wait("idle")
    d.click("name=visualTab_build")
    d.wait("idle")


def load_large(d, ctx, path, limit: float, rows: int, label: str = "load") -> None:
    """Get data > the CSV > Load, answer the app's question (Yes), close the large-data summary, until the Data view shows the rows."""
    d.click("name=ribbonCommandPrimary_data.openPicker")
    d.files(path)
    d.click("name=getDataSource_Text/CSV")
    d.click("name=getDataConnectButton")
    d.wait("visible", "name=navigatorLoadButton", timeout=240)
    for _ in range(120):  # a large file's preview takes a while before Load is usable
        if "[disabled]" not in common.text_of(d, "name=navigatorLoadButton"):
            break
        time.sleep(1)
    started = time.monotonic()
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=limit * 4)
    if "Adding a large table" in common.text_of(d):
        d.click("class=QPushButton window=Add a large table text=&Yes")
        d.wait("idle", timeout=limit * 4)
    if "Large-data table summary" in common.text_of(d):
        d.click("class=QPushButton window=Large-data table summary text=OK")

    def probe() -> str:
        view = data_view(d)
        return "" if view.total_rows == rows else f"Data view {view.page_range!r}, expected {rows} rows"

    until(d, ctx, label, started, limit, probe)


def sales_file(ctx):
    return ctx.data / "sales.csv", u.write_sales(ctx.data / "sales.csv")


def large(jid: str, title: str, heavy: bool = False):
    register = journey(jid, title, "report", timeout=WATCHDOG_HEAVY if heavy else WATCHDOG, heavy=heavy)

    def wrap(fn):
        @functools.wraps(fn)
        def run(d, ctx):
            watch_changes(d, ctx)
            try:
                fn(d, ctx)
            finally:
                ctx.state["targets"] = targets_of(jid, ctx.state)

        register(run)
        return fn

    return wrap


# ------------------------------------------------------------------ D83
@large("D83", "Large daily report (load 60 s, change 10 s): cards, chart, table with totals, slicer, page filter Amount > 500")
def d83(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d83(rows)

    def table_wrong(view: dict) -> str:
        """The table in Focus mode. It shows at most 50 rows (OI-118), so it is read sorted by Amount both ways: every drawn value
        is checked, and the two reads together must hold EVERY expected row (enough for up to 100 rows)."""
        card = names(d, "tableCard_")[0]
        d.click(f"name={card}", offset=(4, 4))
        d.wait("idle")
        focus_table(d)
        try:
            seen = set()
            footer = card_text_lines(d, "tableTotal_Table")  # the pinned Total row
            total = footer[-1] if footer else None
            for _ in range(2):
                d.click(f"name=tableHeaderSort_{card.removeprefix('tableCard_')}_2")  # Amount
                d.wait("idle")
                for row in table_grid(d, colours=False):
                    text = [c["text"] for c in row]
                    if len(text) > 2 and (text[0], text[1]) in view["table"]:
                        seen.add((text[0], text[1]))
                        if not shows(text[2], view["table"][(text[0], text[1])] / 100):
                            return f"table row {text}, expected {view['table'][(text[0], text[1])] / 100}"
                    elif len(text) > 2 and text[0] in u.REGIONS:
                        return f"table shows the row {text} that the selection excludes"
            if seen != set(view["table"]) or total is None or not shows(total, view["total"] / 100):
                return f"table: {len(seen)} of {len(view['table'])} rows read, Total {total!r}, expected {view['total'] / 100}"
            return ""
        finally:
            d.click("name=visualHeader_back")
            d.wait("idle")

    def report(view: dict) -> str:
        """All four visuals."""
        wrong = card_shows(d, view["total"] / 100, view["avg_price"])
        if wrong:
            return wrong
        wrong = diff(by_label(d, ctx.state["chart"]), view["regions"])
        return f"chart {wrong}" if wrong else table_wrong(view)

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("card_sum_amount"):
        goto(d, "Report")
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Amount"}, "sales")
        until(d, ctx, "card_sum", started, STEP, lambda: card_shows(d, want["all"]["total"] / 100))
    with ctx.step("card_average_price"):
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Price"}, "sales", new=True)
        aggregation(d, 0, "Average")
        until(d, ctx, "card_average", started, STEP, lambda: card_shows(d, want["all"]["total"] / 100, want["all"]["avg_price"]))
    with ctx.step("column_chart_region"):
        started = time.monotonic()
        ctx.state["chart"] = add_chart(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "sales", new=True)
        until(d, ctx, "chart", started, STEP, lambda: diff(by_label(d, ctx.state["chart"]), want["all"]["regions"]))
    with ctx.step("table_with_totals"):
        started = time.monotonic()
        new_visual(d, "table")
        for field in ("Region", "Product", "Amount"):
            drag_field(d, "sales", field, "Fields")
        toggle(d, "table_totals")
        until(d, ctx, "table", started, STEP, lambda: report(want["all"]))
        ctx.shot()
    with ctx.step("slicer_region_all_follow"):
        started = time.monotonic()
        add_visual(d, "slicer", {"Fields": "Region"}, "sales", new=True)
        click_slicer(d, want["region"])
        until(d, ctx, "slicer_pick", started, STEP, lambda: report(want["picked"]))
        ctx.shot()
    with ctx.step("slicer_cleared"):
        started = time.monotonic()
        click_slicer(d, want["region"])
        until(d, ctx, "slicer_clear", started, STEP, lambda: report(want["all"]))
    with ctx.step("page_filter_amount_over_500"):
        started = time.monotonic()
        ensure_field(d, "sales", "Amount")
        page_filter(d, "sales · Amount", "is greater than", "500")
        until(d, ctx, "page_filter", started, STEP, lambda: report(want["filtered"]))
        ctx.shot()


# ------------------------------------------------------------------ D84
@large("D84", "Large several values and a legend (load 60 s, change 10 s): clustered, stacked, 100% stacked")
def d84(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d84(rows)

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("clustered_column_amount_and_qty"):
        goto(d, "Report")
        started = time.monotonic()
        chart = add_chart(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "sales")
        drop(d, "sales", "Qty", "Y_axis")

        def both() -> str:
            got = pieces(d, chart)
            amount = {k[0]: v for k, v in got.items() if "Amount" in k[1]}
            qty = {k[0]: v for k, v in got.items() if "Qty" in k[1]}
            return diff(amount, want["amount"]) or diff(qty, want["qty"], 1)

        until(d, ctx, "clustered", started, STEP, both)
        ctx.shot()
    with ctx.step("stacked_column_legend_channel"):
        started = time.monotonic()
        stacked = add_chart(d, "stackedColumn", {"X_axis": "Region", "Y_axis": "Amount"}, "sales", new=True)
        drop(d, "sales", "Channel", "Legend")
        until(d, ctx, "stacked", started, STEP, lambda: diff(pieces(d, stacked), want["pieces"]))
        ctx.shot()
    with ctx.step("hundred_percent_stacked_bar"):
        started = time.monotonic()
        full = add_chart(d, "bar100", {"X_axis": "Region", "Y_axis": "Amount"}, "sales", new=True)
        drop(d, "sales", "Channel", "Legend")
        until(d, ctx, "bar100", started, STEP, lambda: diff(pieces(d, full), want["pieces"]))
        ctx.shot()


# ------------------------------------------------------------------ D85
@large("D85", "Large small multiples (load 60 s, change 10 s): Date x Amount, one panel per Channel")
def d85(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d85(rows)
    channels = sorted({channel for channel, _ in want["panels"]})

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("line_chart_by_date"):
        goto(d, "Report")
        started = time.monotonic()
        chart = add_chart(d, "line", {"X_axis": "Date", "Y_axis": "Amount"}, "sales")
        years = {}
        for (_, year), value in want["panels"].items():
            years[year] = years.get(year, 0) + value
        until(d, ctx, "line", started, STEP, lambda: diff(by_label(d, chart), years))
    with ctx.step("three_panels_by_channel"):
        started = time.monotonic()
        drop(d, "sales", "Channel", "Small_multiples")

        def panels() -> str:
            found = sorted(set(re.findall(rf"#chartCanvas_{re.escape(chart)}::(\w+) ", common.text_of(d))))
            return "" if found == channels else f"panels {found}, expected {channels}"

        until(d, ctx, "panels", started, STEP, panels)
        ctx.shot()
    with ctx.step("two_year_sums_in_each_panel"):
        started = time.monotonic()

        def sums() -> str:
            headers, grid = table_of(d, chart)
            got = {(r[0], r[1]): r[2] for r in grid if len(r) > 2}
            return diff(got, {(channel, str(year)): value for (channel, year), value in want["panels"].items()})

        until(d, ctx, "panel_sums", started, STEP, sums)
        ctx.shot()


# ------------------------------------------------------------------ D86
def regions_and_pieces(d, chart, want) -> str:
    """One readout for both: the Breakdown pieces (their sums per region are then the region values). Regions only is a
    missing feature (the message keeps its prefix: `until` stops at once on it)."""
    headers, grid = table_of(d, chart)
    split = {(r[0], headers[i]): r[i] for r in grid for i in range(1, min(len(r), len(headers))) if r[i] != ""}
    if not diff(split, want["pieces"]):
        return ""
    regions = {r[0]: r[1] for r in grid if len(r) > 1 and r[0] != "Total"}
    if not diff(regions, want["regions"]):
        return f"missing feature: the waterfall's Show as table lists only {sorted(regions)}, not the Breakdown pieces"
    return diff(split, want["pieces"])


@large("D86", "Large waterfall with Breakdown and treemap with Legend (load 60 s, change 10 s)")
def d86(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d86(rows)

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("waterfall_region_breakdown_channel"):
        goto(d, "Report")
        started = time.monotonic()
        chart = add_chart(d, "waterfall", {"X_axis": "Region", "Y_axis": "Amount"}, "sales")
        drop(d, "sales", "Channel", "Breakdown")

        until(d, ctx, "waterfall_breakdown", started, STEP, lambda: regions_and_pieces(d, chart, want))
        ctx.shot()
    with ctx.step("treemap_region_legend_channel"):
        started = time.monotonic()
        tree = add_chart(d, "treemap", {"X_axis": "Region", "Y_axis": "Amount"}, "sales", new=True)
        drop(d, "sales", "Channel", "Legend")
        until(d, ctx, "treemap", started, STEP, lambda: diff(pieces(d, tree), want["pieces"]))
        ctx.shot()


# ------------------------------------------------------------------ D87
@large("D87", "Large cards and hover (load 60 s, change 10 s): Card (new), multi-row card, default popup, report page tooltip")
def d87(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d87(rows)
    region = want["hover"]
    amount = want["regions"][region][0] / 100

    def hover(chart: str) -> None:
        text = common.text_of(d)
        _, bars = chart_geometry(text, chart)
        ctx.check(region in bars, f"the chart reports bars {sorted(bars)}, none for {region}")
        canvas = rect_in(text, f"chartCanvas_{chart}")
        point = centre(bars[region])
        d.hover(f"name=chartCanvas_{chart}", offset=(point[0] - canvas[0], point[1] - canvas[1]))

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("card_new_three_values"):
        goto(d, "Report")
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Amount"}, "sales")
        drop(d, "sales", "Qty", "Fields")
        drop(d, "sales", "OrderID", "Fields")
        aggregation(d, 2, "Count")
        until(d, ctx, "card", started, STEP, lambda: card_shows(d, want["amount"] / 100, want["qty"], want["orders"]))
        ctx.shot()
    with ctx.step("multi_row_card"):
        started = time.monotonic()
        new_visual(d, "multiRowCard")
        for field in ("Region", "Amount"):
            drag_field(d, "sales", field, "Fields")
        drag_field(d, "sales", "Qty", "Fields")

        def five_rows() -> str:
            titles = texts_by_name(d, "multiRowTitle_")
            values = texts_by_name(d, "multiRowValue_")
            got = {}
            for name, title in titles.items():
                stem = name.replace("multiRowTitle_", "multiRowValue_") + "_"
                got[title] = [v for k, v in values.items() if k.startswith(stem)]
            if set(got) != set(want["regions"]):
                return f"rows {sorted(got)}, expected {sorted(want['regions'])}"
            wrong = [(k, got[k]) for k, (a, q) in want["regions"].items()
                     if len(got[k]) < 2 or not (shows(got[k][-2], a / 100) and shows(got[k][-1], q))]
            return f"rows {wrong[:2]}, expected {list(want['regions'].items())[:2]} (cents, qty)" if wrong else ""

        until(d, ctx, "multi_row_card", started, STEP, five_rows)
        ctx.shot()
    with ctx.step("hover_default_popup"):
        started = time.monotonic()
        chart = add_chart(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "sales", new=True)
        d.wait("idle")
        hover(chart)

        def popup() -> str:
            values = [v for _, v in sorted(texts_by_name(d, "defaultTooltipValue_").items())]
            if len(values) >= 2 and values[0] == region and shows(values[1], amount):
                return ""
            hover(chart)
            return f"popup shows {values}, expected {region} and {amount}"

        until(d, ctx, "hover_popup", started, STEP, popup)
        ctx.shot()
    with ctx.step("report_page_tooltip_card"):
        started = time.monotonic()
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "sales", new=True)
        until(d, ctx, "tooltip_page_card", started, STEP, lambda: card_shows(d, want["amount"] / 100))
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        d.click("name=pageTooltipSwitch")
        d.wait("idle")
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        started = time.monotonic()
        d.click(f"name=chartCard_{chart}", offset=(4, 4))
        d.wait("idle")
        for target in ("visualTab_format", "formatTabVisual", "formatProp_tooltip_type"):
            d.click(f"name={target}")
            d.wait("idle")
        d.click("name=label text=Report page")
        d.wait("idle")
        d.click("name=formatProp_tooltip_page")
        d.wait("idle")
        d.click("name=label text=Page 2")
        d.wait("idle")
        d.click("name=visualTab_build")
        until(d, ctx, "tooltip_settings", started, STEP, lambda: "")
        started = time.monotonic()
        hover(chart)

        def page_popup() -> str:
            d.wait("visible", "name=tooltipCard_Card", timeout=STEP)
            got = card_text_lines(d, "tooltipCard_Card")
            if any(shows(t, amount) for t in got):
                return ""
            return f"the tooltip page shows {got[:4]}, expected {amount} for {region}"

        until(d, ctx, "page_tooltip", started, STEP, page_popup)
        ctx.shot()


# ------------------------------------------------------------------ D88
@large("D88", "Large scatter and map (load 60 s, change 10 s): 12 product points, 20 city bubbles")
def d88(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d88(rows)

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("scatter_product_qty_amount"):
        goto(d, "Report")
        started = time.monotonic()
        chart = add_chart(d, "scatter", {"X_axis": "Qty", "Y_axis": "Amount"}, "sales")
        drop(d, "sales", "Product", "Details")

        def points() -> str:
            _, table = table_of(d, chart)
            got = {r[0]: r[1:] for r in table}
            if set(got) != set(want["points"]):
                return f"points {sorted(got)[:5]} ({len(got)}), expected 12 products"
            wrong = [(k, got[k]) for k, (q, a) in want["points"].items()
                     if len(got[k]) < 2 or not (shows(got[k][0], q) and shows(got[k][1], a / 100))]
            return f"(point, shown) {wrong[:3]}" if wrong else ""

        until(d, ctx, "scatter", started, STEP, points)
        ctx.shot()
    with ctx.step("map_city_bubbles"):
        started = time.monotonic()
        bubbles = add_chart(d, "map", {"Location": "City"}, "sales", new=True)
        drop(d, "sales", "Lat", "Latitude")
        drop(d, "sales", "Long", "Longitude")
        drop(d, "sales", "Amount", "Size")
        until(d, ctx, "map", started, STEP, lambda: diff(by_label(d, bubbles), want["bubbles"]))
        ctx.shot()


# ------------------------------------------------------------------ D89
@large("D89", "Large dates (load 60 s, change 10 s): years, quarters of 2024, up, page filter from 2024-07-01")
def d89(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d89(rows)

    def header(button: str, chart: str) -> None:
        d.click(f"name=chartCard_{chart}", offset=(4, 4))
        d.wait("idle")
        d.click(f"name=visualHeader_{button}")

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("column_chart_two_years"):
        goto(d, "Report")
        started = time.monotonic()
        chart = add_chart(d, "column", {"X_axis": "Date", "Y_axis": "Amount"}, "sales")
        until(d, ctx, "years", started, STEP, lambda: diff(by_label(d, chart), want["years"]))
        ctx.shot()
    with ctx.step("drill_into_2024"):
        started = time.monotonic()
        header("drillMode", chart)
        d.wait("idle")
        click_bar(d, ctx, chart, "2024")
        until(d, ctx, "drill_down", started, STEP, lambda: diff(by_label(d, chart), want["quarters_2024"]))
        ctx.shot()
    with ctx.step("drill_up"):
        started = time.monotonic()
        header("drillUp", chart)
        until(d, ctx, "drill_up", started, STEP, lambda: diff(by_label(d, chart), want["years"]))
    with ctx.step("page_filter_date_from_july"):
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Amount"}, "sales", new=True)
        until(d, ctx, "filter_card", started, STEP, lambda: card_shows(d, sum(want["years"].values()) / 100))
        started = time.monotonic()
        ensure_field(d, "sales", "Date")
        d.click("name=pageFilterFieldCombo")
        d.wait("idle")
        d.click("text=sales · Date index=0")
        d.wait("idle")
        step_combo(d, "pageFilterOperatorCombo", "is greater than or equal to")  # what the pane offers for a date (no "on or after")
        d.type("name=pageFilterValueCombo", want["from"], clear=True)
        d.key("Return")
        d.wait("idle")
        d.click("name=applyFieldFilterButton")
        until(d, ctx, "page_filter", started, STEP, lambda: card_shows(d, want["filtered_total"] / 100))
        ctx.shot()


# ------------------------------------------------------------------ D90
@large("D90", "Large relationship (load 60 s, change 10 s): customers then sales, Segment chart and matrix, slicer Country")
def d90(d, ctx):
    path, rows = sales_file(ctx)
    customers = u.write_customers(ctx.data / "customers.csv")
    want = ue.d90(rows, customers)

    with ctx.step("load_customers_then_sales"):
        started = time.monotonic()
        load(d, ctx.data / "customers.csv")
        until(d, ctx, "load_customers", started, LOAD, lambda: "")
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("relationship_customer_id"):
        started = time.monotonic()
        try:
            relate(d, ("sales", "CustomerID"), ("customers", "CustomerID"))
        except Exception:
            sentence = refusal(d)
            ctx.check(not sentence, f"missing feature: {sentence}")
            raise
        until(d, ctx, "relationship", started, STEP, lambda: "")
    with ctx.step("column_chart_segment"):
        goto(d, "Report")
        pane_table(d, "customers")
        started = time.monotonic()
        chart = add_chart(d, "column", {"X_axis": "Segment"}, "customers")
        pane_table(d, "sales")
        drop(d, "sales", "Amount", "Y_axis")
        until(d, ctx, "chart", started, STEP, lambda: diff(by_label(d, chart), want["all"]["segments"]))
        ctx.shot()
    with ctx.step("matrix_segment_channel_subtotals"):
        started = time.monotonic()
        new_visual(d, "matrix")
        build_matrix(d, ("customers", "Segment"), ("sales", "Channel"), ("sales", "Amount"))
        until(d, ctx, "matrix", started, STEP, lambda: matrix_wrong(d, want["all"]))
        ctx.shot()
    with ctx.step("slicer_country"):
        started = time.monotonic()
        new_visual(d, "slicer")
        drag_field(d, "customers", "Country", "Fields")
        click_slicer(d, want["country"])
        until(d, ctx, "slicer", started, STEP,
              lambda: matrix_wrong(d, want["picked"]) or diff(by_label(d, chart), want["picked"]["segments"]))
        ctx.shot()


# ------------------------------------------------------------------ D94
def matrix_wrong(d, view: dict) -> str:
    """"" when the matrix shows every cell, the row and column subtotals and the grand total of `view` (cents)."""
    headers = matrix_headers(d)
    grid = matrix_grid(d)
    columns = {c: h for c, h in headers.items() if c > 0}
    rows_name, cols_name = ("segments", "channels") if "segments" in view else ("regions", "channels")
    got = {}
    for cells in grid.values():
        label = cells.get(0, "")
        for c, head in columns.items():
            if label and c in cells:
                got[(label, head)] = cells[c]
    want = dict(view["cells"])
    want.update({(k, "Total"): v for k, v in view[rows_name].items()})
    want.update({("Total", k): v for k, v in view[cols_name].items()})
    want[("Total", "Total")] = view["total"]
    return diff(got, want)


class _NoSecondWait:
    """OI-234: the driver answers a click, drag or key only when the app is idle again (its reply says so), so a `wait idle` straight after one
    only adds the driver's own quiet tail to the step's wall time. Every other call, and a wait after a reply that was not idle, goes through."""

    def __init__(self, driver) -> None:
        self._driver, self._idle = driver, False

    def __getattr__(self, name):
        value = getattr(self._driver, name)
        if name not in ("click", "drag", "key"):
            return value

        def act(*args, **kwargs):
            reply = value(*args, **kwargs)
            self._idle = bool(reply.get("idle"))
            return reply

        return act

    def wait(self, what, *args, **kwargs):
        if what == "idle" and self._idle and not args and not kwargs:
            self._idle = False
            return {}
        return self._driver.wait(what, *args, **kwargs)


def build_matrix(d, rows_field: tuple[str, str], column: tuple[str, str], value: tuple[str, str]) -> None:
    """A matrix with both subtotals."""
    d = _NoSecondWait(d)
    drag_field(d, *rows_field, "Rows")
    drag_field(d, *column, "Columns")
    drag_field(d, *value, "Values")
    toggle(d, "matrix_row_subtotals")
    toggle(d, "matrix_column_subtotals")


@large("D94", "Large file first (load 60 s, change 10 s): sales then customers, Segment chart and matrix, slicer Country")
def d94(d, ctx):
    path, rows = sales_file(ctx)
    customers = u.write_customers(ctx.data / "customers.csv")
    want = ue.d94(rows, customers)

    with ctx.step("load_sales_then_customers"):
        load_large(d, ctx, path, LOAD, len(rows))
        started = time.monotonic()
        load(d, ctx.data / "customers.csv")

        def both() -> str:
            sentence = refusal(d)
            ctx.check(not sentence, f"missing feature: {sentence}")
            return "" if "Loaded customers.csv" in common.text_of(d) else "customers.csv is not loaded"

        until(d, ctx, "load_customers", started, LOAD, both)
    with ctx.step("relationship_customer_id"):
        started = time.monotonic()
        try:
            relate(d, ("sales", "CustomerID"), ("customers", "CustomerID"))
        except Exception:
            sentence = refusal(d)
            ctx.check(not sentence, f"missing feature: {sentence}")
            raise
        until(d, ctx, "relationship", started, STEP, lambda: "")
    with ctx.step("column_chart_segment"):
        goto(d, "Report")
        pane_table(d, "customers")
        started = time.monotonic()
        chart = add_chart(d, "column", {"X_axis": "Segment"}, "customers")
        pane_table(d, "sales")
        drop(d, "sales", "Amount", "Y_axis")
        until(d, ctx, "chart", started, STEP, lambda: diff(by_label(d, chart), want["all"]["segments"]))
        ctx.shot()
    with ctx.step("matrix_segment_channel_subtotals"):
        started = time.monotonic()
        new_visual(d, "matrix")
        build_matrix(d, ("customers", "Segment"), ("sales", "Channel"), ("sales", "Amount"))
        until(d, ctx, "matrix", started, STEP, lambda: matrix_wrong(d, want["all"]))
        ctx.shot()
    with ctx.step("slicer_country"):
        started = time.monotonic()
        new_visual(d, "slicer")
        drag_field(d, "customers", "Country", "Fields")
        click_slicer(d, want["country"])
        until(d, ctx, "slicer", started, STEP,
              lambda: matrix_wrong(d, want["picked"]) or diff(by_label(d, chart), want["picked"]["segments"]))
        ctx.shot()


# ------------------------------------------------------------------ D91
@large("D91", "Large duration (load 60 s, change 10 s): Wait as Duration in the Data view, card Sum of Wait in days")
def d91(d, ctx):
    path, rows = sales_file(ctx)
    want = ue.d91(rows)

    def first_cells() -> list[str]:
        view = data_view(d)
        at = view.names.index("Wait")
        return [r[at] for r in view.rows[:5] if len(r) > at]

    def quarters(text: str) -> int:
        if re.fullmatch(r"\d\d:00:00", text):  # the app writes no days part for 0 days (the in-memory engine's text)
            text = "0." + text
        return ue.wait_quarters(text) if re.fullmatch(r"\d+\.\d\d:00:00", text) else -1

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD, len(rows))
    with ctx.step("wait_as_duration"):
        goto(d, "Data")
        started = time.monotonic()
        step_combo(d, "typeColumnCombo", "Wait")
        d.click("name=typeValueCombo")
        d.wait("idle")
        offered = re.findall(r'ItemDelegate\w* "([^"]*)"', common.text_of(d))
        d.key("Escape")
        d.wait("idle")
        ctx.check("Duration" in offered, f"missing feature: the Data view's type list offers no Duration (only {offered})")
        step_combo(d, "typeValueCombo", "Duration")
        d.click("name=typeApplyButton")

        def durations() -> str:
            view = data_view(d)
            kind = view.types().get("Wait", "")
            got = first_cells()
            if "duration" not in kind.lower():
                return f"column type {kind!r}"
            return "" if [quarters(c) for c in got] == [ue.wait_quarters(c) for c in want["first"]] else (
                f"cells {got}, expected the durations {want['first']}")

        until(d, ctx, "data_type", started, STEP, durations)
        ctx.shot()
    with ctx.step("card_sum_of_wait"):
        goto(d, "Report")
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Wait"}, "sales")
        until(d, ctx, "card", started, STEP, lambda: card_shows(d, want["days"]))
        ctx.shot()


# ------------------------------------------------------------------ D92
@large("D92", "1,000,000 rows (load 120 s, change 15 s): card, chart, slicer Product, page filter Qty > 5", heavy=True)
def d92(d, ctx):
    path = u.write_sales_1m(ctx.data / "sales_1m.csv")
    want = ue.d92(u.sales_1m_rows())
    ctx.state["chart"] = ""

    def numbers(view: dict) -> str:
        return card_shows(d, view["total"] / 100) or diff(by_label(d, ctx.state["chart"]), view["regions"])

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD_1M, want["rows"])
    with ctx.step("card_sum_amount"):
        goto(d, "Report")
        started = time.monotonic()
        add_visual(d, "card", {"Fields": "Amount"}, "sales_1m")
        until(d, ctx, "card", started, STEP_1M, lambda: card_shows(d, want["all"]["total"] / 100))
    with ctx.step("column_chart_region"):
        started = time.monotonic()
        ctx.state["chart"] = add_chart(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "sales_1m", new=True)
        until(d, ctx, "chart", started, STEP_1M, lambda: numbers(want["all"]))
        ctx.shot()
    with ctx.step("slicer_product"):
        started = time.monotonic()
        add_visual(d, "slicer", {"Fields": "Product"}, "sales_1m", new=True)
        click_slicer(d, want["product"])
        until(d, ctx, "slicer_pick", started, STEP_1M, lambda: numbers(want["picked"]))
    with ctx.step("page_filter_qty_over_5"):
        started = time.monotonic()
        ensure_field(d, "sales_1m", "Qty")
        page_filter(d, "sales_1m · Qty", "is greater than", "5")
        until(d, ctx, "page_filter", started, STEP_1M, lambda: numbers(want["filtered"]))
        ctx.shot()


# ------------------------------------------------------------------ D93
@large("D93", "1,000,000 rows (load 120 s, change 15 s): matrix with subtotals, bar click, save, New, reopen", heavy=True)
def d93(d, ctx):
    path = u.write_sales_1m(ctx.data / "sales_1m.csv")
    want = ue.d93(u.sales_1m_rows())
    project = ctx.data / "d93_saved.npa"

    def everything(card: float) -> str:
        return (matrix_wrong(d, want) or diff(by_label(d, ctx.state["chart"]), want["regions"]) or card_shows(d, card))

    with ctx.step("load"):
        load_large(d, ctx, path, LOAD_1M, u.SALES_1M_ROWS)
    with ctx.step("matrix_region_channel_subtotals"):
        goto(d, "Report")
        started = time.monotonic()
        new_visual(d, "matrix")
        build_matrix(d, ("sales_1m", "Region"), ("sales_1m", "Channel"), ("sales_1m", "Amount"))
        until(d, ctx, "matrix", started, STEP_1M, lambda: matrix_wrong(d, want))
        ctx.shot()
    with ctx.step("chart_and_card"):
        started = time.monotonic()
        ctx.state["chart"] = add_chart(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "sales_1m", new=True)
        add_visual(d, "card", {"Fields": "Amount"}, "sales_1m", new=True)
        until(d, ctx, "chart_and_card", started, STEP_1M, lambda: everything(want["total"] / 100))
    with ctx.step("click_region_bar_card_follows"):
        started = time.monotonic()
        click_bar(d, ctx, ctx.state["chart"], want["region"])
        until(d, ctx, "bar_click", started, STEP_1M, lambda: card_shows(d, want["picked_total"] / 100))
        ctx.shot()
        started = time.monotonic()
        click_bar(d, ctx, ctx.state["chart"], want["region"])  # clear it, so what is saved has no selection
        until(d, ctx, "bar_click_clear", started, STEP_1M, lambda: card_shows(d, want["total"] / 100))
    with ctx.step("save_new_reopen"):
        started = time.monotonic()
        file_save_as(d, project)
        ctx.check(project.exists(), f"app defect: the project file was not written; status {status_line(d)!r}")
        until(d, ctx, "save", started, STEP_1M, lambda: "")
        started = time.monotonic()
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.click("name=ribbonCommand_project.new")
        d.wait("idle", timeout=60)
        until(d, ctx, "new", started, STEP_1M, lambda: "")
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        started = time.monotonic()
        d.click("name=ribbonCommand_project.open")
        d.wait("idle", timeout=LOAD_1M * 2)
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=LOAD_1M)
        goto(d, "Report")
        until(d, ctx, "reopen", started, LOAD_1M, lambda: everything(want["total"] / 100))
        ctx.shot()

