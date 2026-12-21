"""F01...: feature journeys (new features of the UX7 tasks). They are counted apart from the 43 core journeys D01..D43."""

from __future__ import annotations

import re

from daily import data
from daily.core import journey
from daily.ui import add_visual, card_texts, centre, chart_geometry, ensure_field, goto, load_file, parse_number, rect_in
from journeys import common


def card_text_lines(d, card: str) -> list[str]:
    """Every QQuickText line inside one card visual, in snapshot order."""
    lines = common.text_of(d).splitlines()
    out: list[str] = []
    for i, line in enumerate(lines):
        if f"#{card} " in line:
            indent = len(line) - len(line.lstrip())
            for follow in lines[i + 1:]:
                if len(follow) - len(follow.lstrip()) <= indent:
                    break
                match = re.search(r'QQuickText[^"]*"([^"]*)" @', follow)
                if match:
                    out.append(match.group(1))
            break
    return out


@journey("F01", "Multi-row card by Region: one row per Region with the Amount sum", "feature")
def f01(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_multi_row_card"):
        load_file(d, path)
        add_visual(d, "multiRowCard", {"Fields": "Region"}, "orders", new=True)
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        ctx.shot()
    with ctx.step("rows_are_the_region_sums"):
        texts = card_text_lines(d, "cardVisual_Multi-row card")
        for region, total in sorted(sums.items()):
            ctx.check(region in texts, f"no row titled {region!r}; the card shows {texts[:12]}")
            at = texts.index(region)
            ctx.check(at + 1 < len(texts) and abs(parse_number(texts[at + 1]) - total) < 0.5,
                      f"{region}: the card shows {texts[at + 1:at + 3]}, plain-Python sum of Amount {total}")
            ctx.check(at + 2 < len(texts) and texts[at + 2] == "Amount", f"{region}: label under the value is {texts[at + 2:at + 3]}, expected 'Amount'")
        titles = [t for t in texts if t in sums]
        ctx.check(titles == sorted(sums), f"rows in the order {titles}, expected A to Z {sorted(sums)}")


def _after(texts: list[str], marker: str) -> list[str]:
    return texts[texts.index(marker) + 1:] if marker in texts else []


@journey("F02", "Drill through from a Region bar to a detail page", "feature")
def f02(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_region_bars"):
        load_file(d, path)
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders", new=True)
        found = re.findall(r"#chartCard_([^\s\"]+(?: [^\s\"#]+)*) ", common.text_of(d))
        ctx.check(bool(found), "no chart card on the page after adding the column chart")
        ctx.state["chart"] = found[0]
        ctx.shot()
    with ctx.step("detail_page_takes_region"):
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        add_visual(d, "table", {"Fields": "Product"}, "orders", new=True)  # UX8.5 r2: a table of Product x Sum of Amount in the popup
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        d.click("name=reportPageTab_Overview")  # a page tab leaves no visual selected: the page's Drill through well shows
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        ensure_field(d, "orders", "Region")
        d.drag("name=reportFieldName_Region", "name=drillThroughWell")
        d.wait("idle")
        ctx.check("drillThroughField" in common.text_of(d), "the Region field did not land in the Drill through well")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("right_click_a_bar_and_drill_through"):
        d.click(f"name=chartCard_{ctx.state['chart']}", button="right")
        d.wait("idle")
        d.click("text=Drill through index=0")  # the menu item (its label and mnemonic text match too)
        d.wait("idle")
        ctx.shot()
        d.click("name=drillThroughTarget_Page 2")
        d.wait("idle")
        ctx.shot()
    with ctx.step("detail_shows_the_clicked_region"):
        text = common.text_of(d)
        match = re.search(r'drillThroughFilterText[^"]*"([^"]*) is ([^"]*)"', text)
        ctx.check(match is not None, "the Filters pane shows no drill-through filter on the detail page")
        region = match.group(2)
        ctx.check(match.group(1) == "Region" and region in sums, f"the drill-through filter is {match.group(0)[:80]!r}; Regions are {sorted(sums)}")
        lines = card_text_lines(d, "cardVisual_Card")
        ctx.check(any(abs(parse_number(line) - sums[region]) < 0.5 for line in lines if re.search(r"\d", line)),
                  f"the detail card shows {lines[:4]}, plain-Python Amount sum of {region} is {sums[region]}")
        ctx.check("drillThroughBackButton" in text, "no Back button on the detail page")
    with ctx.step("back_returns_to_the_source_page"):
        d.click("name=drillThroughBackButton")
        d.wait("idle")
        text = common.text_of(d)
        ctx.check("drillThroughBackButton" not in text, "the Back button is still shown on the source page")
        ctx.check(f"chartCard_{ctx.state['chart']}" in text, "the source chart is not shown after Back")
        ctx.shot()


# ---- UX8.1: the UX7 card, drill-through and slicer features as daily core journeys (D55-D58). D56 and D57 run the code of F01 and F02.
@journey("D55", "Card (new) with three fields: one tile per field with its plain sum", "report")
def d55(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    fields = ["Amount", "Qty", "Price"]
    want = [sum(int(v) for v in data.col(rows, f)) for f in fields]
    with ctx.step("build_card_with_three_fields"):
        load_file(d, path)
        add_visual(d, "card", {"Fields": fields[0]}, "orders", new=True)
        for field in fields[1:]:
            ensure_field(d, "orders", field)
            d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
            d.wait("idle")
        ctx.shot()
    with ctx.step("one_tile_per_field"):
        texts = card_text_lines(d, "cardVisual_Card")
        shown = [parse_number(t) for t in texts if re.search(r"\d", t)]
        ctx.check(len(shown) == 3, f"the card shows {texts}, expected three tiles")
        ctx.check(shown == [float(w) for w in want], f"tile values {shown} ({texts}), plain sums of {fields} are {want}")
        for field in fields:
            ctx.check(f"Sum of {field}" in texts, f"no tile label 'Sum of {field}' in {texts}")  # UX8.4 OI-079: was the bare field name


journey("D56", "Multi-row card by Region: one row per Region with the Amount sum (as F01)", "report")(f01)
journey("D57", "Drill through from a Region bar to a detail page and Back (as F02)", "report")(f02)


@journey("D58", "Slicer Format pane Single select: choosing a second value replaces the first", "report")
def d58(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    with ctx.step("build_card_and_slicer"):
        load_file(d, path)
        add_visual(d, "card", {"Fields": "Amount"}, "orders")
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        ctx.shot()
    with ctx.step("format_pane_single_select"):
        d.click("name=visualTab_format")
        d.wait("idle")
        ctx.check("Single select" not in common.text_of(d, "name=formatProp_slicerSelection"), "the slicer is already on Single select before the choice, so the journey would prove nothing")
        d.click("name=formatProp_slicerSelection")
        d.wait("idle")
        d.click("name=label text=Single select")
        d.wait("idle")
        ctx.check("Single select" in common.text_of(d, "name=formatProp_slicerSelection"), "the Selection combo does not show Single select after the choice")
        d.click("name=visualTab_build")
        d.wait("idle")
        ctx.shot()
    with ctx.step("second_value_replaces_the_first"):
        d.click("name=slicerItem_Region A")
        d.wait("idle")
        first = [parse_number(t) for t in card_texts(d)]
        ctx.check(first and abs(first[0] - sums["Region A"]) < 1, f"card after Region A {card_texts(d)}, plain sum {sums['Region A']}")
        d.click("name=slicerItem_Region B")
        d.wait("idle")
        ctx.shot()
        second = [parse_number(t) for t in card_texts(d)]
        ctx.check(second and abs(second[0] - sums["Region B"]) < 1,
                  f"card after Region B {card_texts(d)}, plain sum of Region B {sums['Region B']} (A and B together would be {sums['Region A'] + sums['Region B']})")


def want_products(rows: list[list[str]], region: str) -> dict[str, int]:
    """Plain Python: Product -> sum of Amount over the orders of one Region."""
    out: dict[str, int] = {}
    for row in rows:
        if row[data.ORDER_HEADER.index("Region")] == region:
            key = row[data.ORDER_HEADER.index("Product")]
            out[key] = out.get(key, 0) + int(row[data.ORDER_HEADER.index("Amount")])
    return out


def popup_table_pairs(d, table: str) -> dict[str, float]:
    """The Product -> amount pairs of the table in the hover popup, read from its text lines (header cells skipped)."""
    lines = card_text_lines(d, table)
    pairs: dict[str, float] = {}
    for i, line in enumerate(lines):
        if re.fullmatch(r"P\d", line.strip()) and i + 1 < len(lines):
            pairs[line.strip()] = parse_number(lines[i + 1])
    return pairs


@journey("F03", "Report page tooltip: hover a Region bar, the tooltip page card shows that Region's sum", "feature")
def f03(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")
    regions = sorted(sums, key=lambda region: (-sums[region], region))  # a column chart's bars run largest first
    target = regions[1]
    canvas_name = "chartCanvas_Column chart"
    with ctx.step("build_chart_and_tooltip_page"):
        load_file(d, path)
        add_visual(d, "column", {"Y_axis": "Amount", "X_axis": "Region"}, "orders", new=True)
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        add_visual(d, "table", {"Fields": "Product"}, "orders", new=True)  # UX8.5 r2: a table of Product x Sum of Amount in the popup
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        d.click("name=reportPageTab_Overview")  # a page tab leaves no visual selected: the page setup shows
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        d.click("name=pageTooltipSwitch")
        d.wait("idle")
        ctx.check("Page 2 (tooltip)" in common.text_of(d), "the page tab does not say Page 2 is a tooltip page")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("chart_tooltip_is_the_report_page"):
        d.click(f"name=chartCard_Column chart")
        d.wait("idle")
        d.click("name=visualTab_format")
        d.wait("idle")
        d.click("name=formatTabVisual")
        d.wait("idle")
        d.click("name=formatProp_tooltip_type")
        d.wait("idle")
        d.click("name=label text=Report page")
        d.wait("idle")
        d.click("name=formatProp_tooltip_page")
        d.wait("idle")
        d.click("name=label text=Page 2")
        d.wait("idle")
        ctx.check("Page 2" in common.text_of(d, "name=formatProp_tooltip_page"), "the Tooltips Page combo does not show Page 2")
        d.click("name=visualTab_build")
        d.wait("idle")
        ctx.shot()
    with ctx.step("hover_a_bar_reads_the_popup_card"):
        text = common.text_of(d)
        plot, bars = chart_geometry(text, "Column chart")
        ctx.check(sorted(bars) == sorted(regions), f"the chart reports bars {sorted(bars)}, expected {sorted(regions)}")
        canvas = rect_in(text, canvas_name)
        point = centre(bars[target])
        d.hover(f"name={canvas_name}", offset=(point[0] - canvas[0], point[1] - canvas[1]))
        d.wait("visible", "name=tooltipCard_Card", timeout=20)
        d.wait("idle")
        ctx.shot()
        lines = card_text_lines(d, "tooltipCard_Card")
        ctx.check(any(abs(parse_number(line) - sums[target]) < 0.5 for line in lines if re.search(r"\d", line)),
                  f"the popup card shows {lines[:4]}, plain-Python Amount sum of {target} is {sums[target]}")
        ctx.check(
            popup_table_pairs(d, "tooltipTable_Table") == {k: float(v) for k, v in want_products(rows, target).items()},
            f"the popup table shows {popup_table_pairs(d, 'tooltipTable_Table')}, plain-Python Product sums of {target} are {want_products(rows, target)}")
    with ctx.step("another_bar_re_renders_the_popup"):
        other = regions[0]
        point = centre(bars[other])
        d.hover(f"name={canvas_name}", offset=(point[0] - canvas[0], point[1] - canvas[1]))
        d.wait("idle")
        d.wait("visible", "name=tooltipCard_Card", timeout=20)
        d.wait("idle")
        ctx.shot()
        lines = card_text_lines(d, "tooltipCard_Card")
        ctx.check(any(abs(parse_number(line) - sums[other]) < 0.5 for line in lines if re.search(r"\d", line)),
                  f"the popup card shows {lines[:4]}, plain-Python Amount sum of {other} is {sums[other]}")
        ctx.check(
            popup_table_pairs(d, "tooltipTable_Table") == {k: float(v) for k, v in want_products(rows, other).items()},
            f"the popup table shows {popup_table_pairs(d, 'tooltipTable_Table')}, plain-Python Product sums of {other} are {want_products(rows, other)}")


def _named(d, prefix: str) -> list[str]:
    """The object names that start with `prefix` in the visible snapshot, in snapshot order (no repeats)."""
    out: list[str] = []
    for name in re.findall(rf"#({re.escape(prefix)}\S*)", common.text_of(d)):
        if name not in out:
            out.append(name)
    return out


@journey("F04", "Bookmarks: save East, change the slicer and hide the table, click the bookmark: slicer, table and card are back", "feature")
def f04(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")  # plain Python; "Region A" plays the part of "East"
    east, west = "Region A", "Region B"
    with ctx.step("build_slicer_card_table"):
        load_file(d, path)
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        add_visual(d, "table", {"Fields": "Product"}, "orders", new=True)
        ensure_field(d, "orders", "Amount")
        d.drag("name=reportFieldName_Amount", "name=visualFieldDrop_Fields")
        d.wait("idle")
        ctx.check("#tableCard_" in common.text_of(d), "the table visual is not on the page before the bookmark")
        common.click_named(d, "ribbonTab_View")
        d.click("name=ribbonCommand_view.bookmarks")
        d.wait("idle")
        d.click("name=ribbonCommand_view.selection")
        d.wait("idle")
        text = common.text_of(d)
        # UX9.2 B3: both panes share one pane column with two tabs (Bookmarks | Selection); the tab opened last is shown
        ctx.check("#sidePaneTab_bookmarks" in text and "#sidePaneTab_selection" in text and ("#bookmarksPane" in text or "#selectionPane" in text),
                  "View > Bookmarks / Selection did not open the pane column with its two tabs")
        d.click("name=sidePaneTab_bookmarks")
        d.wait("idle")
        ctx.check("#bookmarksPane" in common.text_of(d), "the Bookmarks tab does not show the Bookmarks pane")
        ctx.shot()
    with ctx.step("add_bookmark_with_east"):
        d.click(f"name=slicerItem_{east}")
        d.wait("idle")
        ctx.check(abs(parse_number(card_texts(d)[0]) - sums[east]) < 1, f"card after {east}: {card_texts(d)}, plain sum {sums[east]}")
        d.click("name=bookmarkAddButton")
        d.wait("idle")
        rows_now = _named(d, "bookmarkRow_")
        ctx.check(len(rows_now) == 1, f"after Add the pane lists {rows_now}")
        ctx.check("Bookmark 1" in common.text_of(d), "the first bookmark is not named Bookmark 1")
        ctx.shot()
    first = _named(d, "bookmarkRow_")[0].removeprefix("bookmarkRow_")
    with ctx.step("change_slicer_and_hide_the_table"):
        d.click(f"name=slicerItem_{east}")  # East off
        d.wait("idle")
        d.click(f"name=slicerItem_{west}")
        d.wait("idle")
        d.click("name=sidePaneTab_selection")
        d.wait("idle")
        eyes = _named(d, "selectionEye_")
        ctx.check(len(eyes) == 3, f"the Selection pane lists eyes {eyes}, expected one per visual (3)")
        d.click(f"name={eyes[0]}")  # topmost layer = the table added last
        d.wait("idle")
        ctx.check("#tableCard_" not in common.text_of(d), "the table is still drawn after its eye was clicked")
        d.click("name=sidePaneTab_bookmarks")
        d.wait("idle")
        ctx.check(abs(parse_number(card_texts(d)[0]) - sums[west]) < 1, f"card after {west}: {card_texts(d)}, plain sum {sums[west]}")
        ctx.shot()
    with ctx.step("click_bookmark_restores_everything"):
        d.click(f"name=bookmarkRow_{first}", offset=(170, 6))
        d.wait("idle")
        ctx.check("#tableCard_" in common.text_of(d), "the table is not back after clicking the bookmark")
        ctx.check(abs(parse_number(card_texts(d)[0]) - sums[east]) < 1,
                  f"card after the bookmark: {card_texts(d)}, plain-Python sum of {east} is {sums[east]}")
        ctx.shot()
    with ctx.step("rename_then_delete"):
        d.click(f"name=bookmarkRename_{first}")
        d.wait("visible", f"name=bookmarkRenameField_{first}", timeout=10)
        d.type(f"name=bookmarkRenameField_{first}", "East view", clear=True)
        d.key("Return")
        d.wait("idle")
        ctx.check("East view" in common.text_of(d), "the bookmark is not named East view after Rename")
        ctx.shot()
        d.click(f"name=bookmarkDelete_{first}")
        d.wait("idle")
        ctx.check(not _named(d, "bookmarkRow_"), f"the bookmark is still listed after Delete: {_named(d, 'bookmarkRow_')}")
        ctx.shot()


def _insert_button_menu(d, item: str, sub: str | None = None) -> None:
    """Insert > Buttons > <item> (and, for the Navigator entry, its sub-entry <sub>), driven through the real ribbon and popup."""
    common.click_named(d, "ribbonTab_Insert")
    d.click("name=ribbonCommand_insert.buttons")
    d.wait("idle")
    d.click(f"name=ribbonPopupItem_{item}")
    d.wait("idle")
    if sub:
        d.click(f"name=ribbonNavigatorItem_{sub}")
        d.wait("idle")


@journey("F05", "Buttons and navigators: Ctrl+click West in a Bookmark navigator, page 2 in a Page navigator, Back on a drill-through page; save, reopen", "feature")
def f05(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")  # plain Python; "Region A" plays the part of "East", "Region B" of "West"
    east, west = "Region A", "Region B"
    everything = sum(sums.values())
    project = ctx.out / f"F05_saved_{ctx.palette}.npa"

    def card_is(want: float, label: str) -> None:
        ctx.check(abs(parse_number(card_texts(d)[0]) - want) < 1, f"{label}: the card shows {card_texts(d)}, plain-Python sum {want}")

    with ctx.step("build_overview_slicer_card_bars"):
        load_file(d, path)
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        add_visual(d, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "orders", new=True)
        found = re.findall(r"#chartCard_([^\s\"]+(?: [^\s\"#]+)*) ", common.text_of(d))
        ctx.check("Column chart" in found, f"no 'Column chart' card on the page after adding the column chart (cards: {found})")
        ctx.state["chart"] = "Column chart"
        card_is(everything, "all regions")
    with ctx.step("two_bookmarks_east_and_west"):
        common.click_named(d, "ribbonTab_View")
        d.click("name=ribbonCommand_view.bookmarks")
        d.wait("idle")
        ctx.check("#bookmarksPane" in common.text_of(d), "View > Bookmarks did not open the Bookmarks pane")
        for region, name in ((east, "East"), (west, "West")):
            d.click(f"name=slicerItem_{region}")
            d.wait("idle")
            card_is(sums[region], region)
            before = set(_named(d, "bookmarkRow_"))
            d.click("name=bookmarkAddButton")
            d.wait("idle")
            new = [row for row in _named(d, "bookmarkRow_") if row not in before]
            ctx.check(len(new) == 1, f"Add did not list one new bookmark: {_named(d, 'bookmarkRow_')}")
            bookmark_id = new[0].removeprefix("bookmarkRow_")
            d.click(f"name=bookmarkRename_{bookmark_id}")
            d.wait("visible", f"name=bookmarkRenameField_{bookmark_id}", timeout=10)
            d.type(f"name=bookmarkRenameField_{bookmark_id}", name, clear=True)
            d.key("Return")
            d.wait("idle")
            d.click(f"name=slicerItem_{region}")  # off again
            d.wait("idle")
        card_is(everything, "slicer cleared")
        ctx.shot()
    with ctx.step("page_2_is_a_drill_through_page_with_a_back_button"):
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        ensure_field(d, "orders", "Region")
        d.drag("name=reportFieldName_Region", "name=drillThroughWell")
        d.wait("idle")
        ctx.check("drillThroughField" in common.text_of(d), "the Region field did not land in the Drill through well")
        _insert_button_menu(d, "button.back")
        ctx.check("#reportButton_" in common.text_of(d), "Insert > Buttons > Back put no button on page 2")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("back_button_returns_from_the_drill_through_page"):
        text = common.text_of(d)
        plot, bars = chart_geometry(text, ctx.state["chart"])  # the bars' own rectangles from the snapshot: a right click must land on a bar
        box, spot = rect_in(text, f"chartCard_{ctx.state['chart']}"), centre(bars[east])
        d.click(f"name=chartCard_{ctx.state['chart']}", button="right", offset=(spot[0] - box[0], spot[1] - box[1]))
        d.wait("idle")
        d.click("text=Drill through index=0")
        d.wait("idle")
        d.click("name=drillThroughTarget_Page 2")
        d.wait("idle")
        ctx.check("drillThroughBackButton" in common.text_of(d), "not on the drill-through page (no Back banner)")
        back = _named(d, "reportButtonArea_")
        ctx.check(len(back) == 1, f"page 2 shows the Back buttons {back}")
        d.click(f"name={back[0]}", modifiers=["ctrl"])
        d.wait("idle")
        text = common.text_of(d)
        ctx.check("drillThroughBackButton" not in text and f"chartCard_{ctx.state['chart']}" in text,
                  "Ctrl+click on the Back button did not return to the source page")
        ctx.shot()
    with ctx.step("bookmark_navigator_ctrl_click_west"):
        _insert_button_menu(d, "Navigator", "button.bookmarkNavigator")
        text = common.text_of(d)
        ctx.check("#reportNavigatorItem_bookmark_0" in text and "#reportNavigatorItem_bookmark_1" in text
                  and "#reportNavigatorItem_bookmark_2" not in text, "the Bookmark navigator does not show one button per bookmark (2)")
        d.click("name=reportNavigatorItemArea_bookmark_1", modifiers=["ctrl"])
        d.wait("idle")
        card_is(sums[west], "after Ctrl+click West")
        d.click("name=reportNavigatorItemArea_bookmark_0", modifiers=["ctrl"])
        d.wait("idle")
        card_is(sums[east], "after Ctrl+click East")
        d.click("name=reportNavigatorItemArea_bookmark_1", modifiers=["ctrl"])
        d.wait("idle")
        card_is(sums[west], "after Ctrl+click West again")
        ctx.shot()
    with ctx.step("page_navigator_ctrl_click_page_2"):
        _insert_button_menu(d, "Navigator", "button.pageNavigator")
        text = common.text_of(d)
        ctx.check("#reportNavigatorItem_page_0" in text and "#reportNavigatorItem_page_1" in text
                  and "#reportNavigatorItem_page_2" not in text, "the Page navigator does not show one button per page (2)")
        d.click("name=reportNavigatorItemArea_page_1", modifiers=["ctrl"])
        d.wait("idle")
        ctx.check("#reportButton_" in common.text_of(d) and "#reportNavigator_" not in common.text_of(d),
                  "Ctrl+click on page 2 in the Page navigator did not show page 2 (Back button there, navigators on page 1)")
        ctx.shot()
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
    with ctx.step("saved"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.saveAs")
        d.wait("idle", timeout=30)
        ctx.check(project.exists(), "the project file was not written")
    d.stop()
    d.project = str(project)
    d.start()
    with ctx.step("reopened_navigators_and_back_button_still_work"):
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        text = common.text_of(d)
        ctx.check("#reportNavigatorItem_bookmark_1" in text and "#reportNavigatorItem_page_1" in text, "the navigators are not on page 1 after reopening")
        d.click("name=reportNavigatorItemArea_bookmark_1", modifiers=["ctrl"])
        d.wait("idle")
        card_is(sums[west], "after reopening, Ctrl+click West")
        d.click("name=reportNavigatorItemArea_page_1", modifiers=["ctrl"])
        d.wait("idle")
        back = _named(d, "reportButtonArea_")
        ctx.check(len(back) == 1 and "#reportNavigator_" not in common.text_of(d), f"after reopening, page 2 shows the buttons {back}")
        d.click(f"name={back[0]}", modifiers=["ctrl"])
        d.wait("idle")
        ctx.check("#reportNavigator_" in common.text_of(d), "after reopening, Ctrl+click on the Back button did not return to page 1")
        ctx.shot()


@journey("F06", "Sync slicers: Region slicer on page 1 synced to page 2; East on page 1 filters page 2; a copy on page 2 shows East; West there reaches page 1; save, reopen", "feature")
def f06(d, ctx):
    path = ctx.data / "orders.csv"
    rows = data.write_orders_csv(path, 200)
    sums = data.sum_by(rows, "Region", "Amount")  # plain Python; "Region A" plays the part of "East", "Region B" of "West"
    east, west = "Region A", "Region B"
    everything = sum(sums.values())
    project = ctx.out / f"F06_saved_{ctx.palette}.npa"

    def card_is(want: float, label: str) -> None:
        ctx.check(abs(parse_number(card_texts(d)[0]) - want) < 1, f"{label}: the card shows {card_texts(d)}, plain-Python sum {want}")

    def select_slicer() -> None:
        """Click a value twice (on, off): the click selects the slicer and leaves its pick as it was."""
        d.click(f"name=slicerItem_{east}")
        d.wait("idle")
        d.click(f"name=slicerItem_{east}")
        d.wait("idle")

    with ctx.step("build_two_pages_with_a_card_each_and_a_slicer_on_page_1"):
        load_file(d, path)
        add_visual(d, "slicer", {"Fields": "Region"}, "orders", new=True)
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        d.click("name=addReportPageButton")
        d.wait("idle")
        add_visual(d, "card", {"Fields": "Amount"}, "orders", new=True)
        card_is(everything, "page 2 before any sync")
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        card_is(everything, "page 1 before any pick")
    with ctx.step("sync_page_2_with_the_pane_visible_off"):
        common.click_named(d, "ribbonTab_View")
        d.click("name=ribbonCommand_view.syncSlicers")
        d.wait("idle")
        select_slicer()
        text = common.text_of(d)
        ctx.check("#syncSlicersPane" in text and "#syncSlicerTitle" in text, "View > Sync slicers did not open the Sync slicers pane")
        ticks = _named(d, "syncTick_")
        ctx.check(len(ticks) == 2, f"the pane lists the Sync ticks {ticks}, expected one per page (2)")
        d.click(f"name={ticks[1]}")  # page 2 (the first row is this page, fixed)
        d.wait("idle")
        ctx.shot()
        d.click(f"name=slicerItem_{east}")
        d.wait("idle")
        card_is(sums[east], "page 1 after East")
    with ctx.step("page_2_card_is_the_east_sum_without_a_slicer"):
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        card_is(sums[east], "page 2 (synced, Visible off)")
        ctx.check("#slicerBody_" not in common.text_of(d), "page 2 shows a slicer although Visible is off")
        ctx.shot()
    with ctx.step("tick_visible_on_page_2_the_copy_shows_east"):
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        select_slicer()  # leaves the pick as it was: East on
        card_is(sums[east], "page 1 still East")
        visible = _named(d, "syncVisibleTick_")
        ctx.check(len(visible) == 2, f"the pane lists the Visible ticks {visible}, expected 2")
        d.click(f"name={visible[1]}")
        d.wait("idle")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        ctx.check("#slicerBody_" in common.text_of(d), "page 2 shows no slicer copy after Visible was ticked")
        card_is(sums[east], "page 2 with the copy")
        d.click(f"name=slicerItem_{east}")  # the copy shows East ticked: this click takes it off
        d.wait("idle")
        card_is(everything, "page 2 after the copy's East was clicked off (it was ticked)")
        d.click(f"name=slicerItem_{west}")
        d.wait("idle")
        card_is(sums[west], "page 2 after West on the copy")
        ctx.shot()
    with ctx.step("back_on_page_1_the_slicer_shows_west"):
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        card_is(sums[west], "page 1 after West on page 2")
        d.click(f"name=slicerItem_{west}")  # ticked: this click takes it off
        d.wait("idle")
        card_is(everything, "page 1 after its West was clicked off (it was ticked)")
        d.click(f"name=slicerItem_{west}")
        d.wait("idle")
        card_is(sums[west], "page 1 West again")
        ctx.shot()
    with ctx.step("saved"):
        d.click("name=ribbonTab_File")
        d.wait("idle")
        d.files(project)
        d.click("name=ribbonCommand_project.saveAs")
        d.wait("idle", timeout=30)
        ctx.check(project.exists(), "the project file was not written")
    d.stop()
    d.project = str(project)
    d.start()
    with ctx.step("reopened_the_sync_and_the_pick_are_back"):
        d.wait("visible", "name=workspaceNavigationButton_Report", timeout=common.wait_cap(60))
        goto(d, "Report")
        card_is(sums[west], "after reopening, page 1")
        d.click("name=reportPageTab_Page 2")
        d.wait("idle")
        ctx.check("#slicerBody_" in common.text_of(d), "after reopening, page 2 has no slicer copy")
        card_is(sums[west], "after reopening, page 2")
        d.click(f"name=slicerItem_{west}")  # the copy shows West ticked: off
        d.wait("idle")
        card_is(everything, "after reopening, page 2 after West off")
        d.click("name=reportPageTab_Overview")
        d.wait("idle")
        card_is(everything, "after reopening, page 1 follows the copy")
        ctx.shot()
