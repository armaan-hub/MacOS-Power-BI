"""Render every chart type and field-well combination to PNG, with a legend and value report (UX1.2).

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/ui_screenshots.py --charts --out <folder> [--only-types t1,t2]

Synthetic data only. Writes <folder>/charts/<type>__<combo>.png, contact_<nn>.png and charts/report.json.
Findings are reported, not failed. Exit 0 when the run completes, 1 when Main.qml cannot be loaded.
"""

from __future__ import annotations

import csv
import json
import random
import sys
import tempfile
import time
import traceback
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# friendly key, controller type id, kind (which combination set applies)
CHART_TYPES = [
    ("clustered_column", "column", "chart"),
    ("stacked_column", "stackedColumn", "chart"),
    ("column_100", "column100", "chart"),
    ("clustered_bar", "bar", "chart"),
    ("stacked_bar", "stackedBar", "chart"),
    ("bar_100", "bar100", "chart"),
    ("line", "line", "chart"),
    ("area", "area", "chart"),
    ("stacked_area", "stackedArea", "chart"),
    ("line_clustered_column", "lineClusteredColumn", "combo"),
    ("pie", "pie", "pie"),
    ("donut", "donut", "pie"),
    ("funnel", "funnel", "chart"),
    ("scatter", "scatter", "scatter"),
    ("table", "table", "table"),
    ("matrix", "matrix", "matrix"),
    ("card", "card", "card"),
]

_BASE_COMBOS = [
    ("A", [("category", "Region"), ("value", "Sales")]),
    ("B", [("category", "Region"), ("value", "Sales"), ("legend", "Channel")]),
    ("C", [("category", "OrderDate"), ("value", "Sales"), ("legend", "Product")]),
    ("D", [("value", "Sales"), ("value2", "Cost")]),
    ("E", [("category", "Region"), ("value", "Sales"), ("tooltip", "Units")]),
    ("F", [("category", "Region"), ("value", "Sales"), ("small", "Channel")]),
]
COMBOS = {
    "chart": _BASE_COMBOS,
    "combo": _BASE_COMBOS,
    "pie": _BASE_COMBOS + [
        ("L", [("legend", "Region"), ("value", "Sales")]),
        ("P2", [("legend", "Region"), ("value", "Sales"), ("details", "Channel")]),
    ],
    "scatter": [
        ("S1", [("category", "Sales"), ("value", "Cost"), ("legend", "Region")]),
        ("S2", [("category", "Sales"), ("value", "Cost"), ("size", "Units")]),
        ("S3", [("category", "Sales"), ("value", "Cost"), ("tooltip", "Units")]),
        ("S4", [("category", "Sales"), ("value", "Cost"), ("details", "Channel")]),
    ],
    "table": [("T1", [("category", "Region"), ("value", "Sales")])],
    "matrix": [("M1", [("category", "Region"), ("columns", "Channel"), ("value", "Sales")])],
    "card": [("K1", [("value", "Sales")])],
}
STACKED_TYPES = {"stackedColumn", "column100", "stackedBar", "bar100", "stackedArea", "area100"}
PERCENT_TYPES = {"column100", "bar100", "area100"}
CARD_PREFIXES = ("chartCard_", "tableCard_", "matrixCard_", "cardVisual_")
REPORT_KEYS = ("type", "type_id", "combo", "wells", "adds", "rendered", "findings", "finding_detail", "png")
FLAGS = (
    "legend_ignored", "legend_not_split", "well_refused", "qml_warning", "empty_plot", "one_colour_for_many_series",
    "values_not_matching", "clipped_text", "card_missing",
)
CELL = (640, 400)
MESSAGES: list[str] = []


def _on_message(mode, context, message) -> None:
    from PySide6.QtCore import QtMsgType

    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        MESSAGES.append(str(message))


def _settle(app, seconds: float = 0.35) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def make_rows(seed: int = 20260) -> list[dict[str, str]]:
    """Synthetic only: Region A..D, Product P1..P6, Channel C1..C3, 240 rows over 24 months."""
    rng = random.Random(seed)
    start = date(2024, 1, 1)
    rows = []
    for _ in range(240):
        rows.append({
            "Region": f"Region {rng.choice('ABCD')}",
            "Product": f"P{rng.randint(1, 6)}",
            "Channel": f"C{rng.randint(1, 3)}",
            "OrderDate": (start + timedelta(days=rng.randrange(730))).isoformat(),
            "Units": str(rng.randint(1, 60)),
            "Sales": f"{rng.uniform(-150, 1500):.2f}",
            "Cost": f"{rng.uniform(40, 900):.2f}",
        })
    return rows


def expected_facts(rows: list[dict[str, str]]) -> dict:
    totals = {name: round(sum(float(row[name]) for row in rows), 2) for name in ("Sales", "Cost", "Units")}
    values = {name: sorted({row[name] for row in rows}) for name in ("Region", "Product", "Channel", "OrderDate")}
    distinct = {name: len(items) for name, items in values.items()}
    return {"totals": totals, "distinct": distinct, "values": values}


def well_for(v_type: str, role: str) -> str | None:
    if v_type == "matrix":
        return {"category": "Rows", "columns": "Columns", "value": "Values", "tooltip": "Tooltips"}.get(role)
    if v_type == "table":
        return {"category": "Fields", "value": "Fields", "tooltip": "Tooltips"}.get(role)
    if v_type == "card":
        return {"value": "Fields", "tooltip": "Tooltips"}.get(role)
    if v_type == "lineClusteredColumn":
        return {"category": "X-axis", "value": "Column Y-axis", "value2": "Line Y-axis", "tooltip": "Tooltips"}.get(role)
    return {
        "category": "X-axis", "value": "Y-axis", "value2": "Y-axis", "legend": "Legend", "tooltip": "Tooltips",
        "details": "Details", "size": "Size", "small": "Small multiples",
    }.get(role)


def _field_name(item) -> str:
    if isinstance(item, dict):
        return str(item.get("column", item.get("name", "")))
    if isinstance(item, (list, tuple)):
        return str(item[1] if len(item) > 1 else (item[0] if item else ""))
    return str(item)


def well_map(controller) -> dict[str, list[str]]:
    return {
        str(well["name"]): [_field_name(item) for item in (well.get("fields") or [])]
        for well in controller.activeVisualWells
    }


def _items(item):
    yield item
    for child in item.childItems():
        yield from _items(child)


def _find_card(root, title: str):
    names = {prefix + title for prefix in CARD_PREFIXES}
    for item in _items(root.contentItem()):
        if item.objectName() in names and item.isVisible():
            return item
    return None


def _numbers(items) -> tuple[float, int, list[str]]:
    total, count, labels = 0.0, 0, []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if "segments" in item:
            sub_total, sub_count, sub_labels = _numbers(item.get("segments"))
            total += sub_total
            count += sub_count
            labels.extend(sub_labels)
            if item.get("label") is not None:
                labels.append(str(item.get("label")))
            continue
        value = item.get("value")
        if isinstance(value, (int, float)):
            total += float(value)
            count += 1
        if item.get("label") is not None:
            labels.append(str(item.get("label")))
    return total, count, labels


def _parse_card_value(text) -> float | None:
    cleaned = str(text).replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _colour_stats(image) -> dict:
    import numpy as np

    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]].astype(np.int32)
    inner = rgb[6:-6, 6:-6] if rgb.shape[0] > 12 and rgb.shape[1] > 12 else rgb
    quant = inner // 8
    keys = quant[..., 0] * 1024 + quant[..., 1] * 32 + quant[..., 2]
    values, counts = np.unique(keys, return_counts=True)
    background = values[int(np.argmax(counts))]
    ink = float(np.mean(keys != background))
    coloured = 0
    for key, count in zip(values, counts):
        if key == background or count < 120:
            continue
        parts = (int(key) // 1024, (int(key) // 32) % 32, int(key) % 32)
        if max(parts) - min(parts) >= 4:
            coloured += 1
    return {"distinct_series_colours": coloured, "ink_fraction": round(ink, 4)}


def _hidden_by_clip(item, rect, card) -> bool:
    """True when an ancestor between the item and the card clips it out of view (a scrolled-away row)."""
    from PySide6.QtCore import QRectF

    parent = item.parentItem()
    while parent is not None and parent is not card:
        if parent.clip():
            area = parent.mapRectToScene(QRectF(0, 0, parent.width(), parent.height()))
            if not area.intersects(rect):
                return True
        parent = parent.parentItem()
    return False


def _clipped_text(card) -> list[str]:
    from PySide6.QtCore import QRectF

    bounds = card.mapRectToScene(QRectF(0, 0, card.width(), card.height()))
    clipped = []
    for item in _items(card):
        if item is card or not item.isVisible():
            continue
        text = item.property("text")
        if not isinstance(text, str) or not text.strip():
            continue
        rect = item.mapRectToScene(QRectF(0, 0, item.width(), item.height()))
        if _hidden_by_clip(item, rect, card):
            continue
        if (rect.right() > bounds.right() + 0.5 or rect.bottom() > bounds.bottom() + 0.5
                or rect.left() < bounds.left() - 0.5 or rect.top() < bounds.top() - 0.5):
            clipped.append(text[:40])
    return clipped


class _Run:
    def __init__(self, app, window, controller, out: Path, facts: dict, rows: list[dict[str, str]]) -> None:
        self.app = app
        self.window = window
        self.controller = controller
        self.out = out
        self.facts = facts
        self.rows = rows
        self.status: list[str] = []
        self.renders: list[dict] = []
        self.not_rendered: list[dict] = []
        self.missing: list[str] = []

    def clear(self) -> None:
        for visual in list(self.controller.activeVisualObjects):
            self.controller.remove_visual(str(visual.get("id", "")))
        _settle(self.app, 0.2)

    def add_checked(self, well: str, field: str) -> dict:
        self.status.clear()
        try:
            self.controller.add_field_to_well(well, field)
        except Exception:
            return {"well": well, "field": field, "outcome": "raised", "message": traceback.format_exc(limit=2)}
        return {"well": well, "field": field, "outcome": "pending", "message": " | ".join(self.status)}

    def render(self, key: str, v_type: str, kind: str, label: str, combo: str, roles, charts_dir: Path) -> None:
        self.clear()
        MESSAGES.clear()
        title = f"{label} {combo}"
        self.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
        _settle(self.app, 0.2)
        names = [str(well["name"]) for well in self.controller.activeVisualWells]
        plan = [(role, field, well_for(v_type, role)) for role, field in roles]
        offered = [(role, field, well) for role, field, well in plan if well in names]
        missing = [{"well": well or role, "field": field, "outcome": "not_offered", "message": "well not offered by this type"}
                   for role, field, well in plan if well not in names]
        if missing:
            self.not_rendered.append({"type": key, "type_id": v_type, "combo": combo, "adds": missing})
            self.clear()
            return

        adds = []
        for role, field, well in offered:
            entry = self.add_checked(well, field)
            held = well_map(self.controller).get(well, [])
            if entry["outcome"] == "pending":
                entry["outcome"] = "added" if field in held else "refused"
            entry["role"] = role
            adds.append(entry)
        _settle(self.app, 0.4)
        card = _find_card(self.window, title)
        if card is None:
            _settle(self.app, 0.5)
            card = _find_card(self.window, title)

        findings: list[str] = []
        detail: dict[str, str] = {}
        record = {
            "type": key, "type_id": v_type, "combo": combo, "title": title, "rendered": card is not None,
            "wells": well_map(self.controller), "adds": adds, "png": None,
        }
        if card is None:
            findings.append("card_missing")
            detail["card_missing"] = "no visible card object for this visual"
        else:
            _settle(self.app, 0.15)
            self._measure(card, record, findings, detail, key, v_type, combo, roles, charts_dir)
        for entry in adds:
            if entry["outcome"] in ("refused", "raised"):
                findings.append("well_refused")
                detail["well_refused"] = f"{entry['well']} <- {entry['field']}: {entry['message'][:160]}"
                break
        if MESSAGES:
            findings.append("qml_warning")
            detail["qml_warning"] = MESSAGES[0][:200] + (f" (+{len(MESSAGES) - 1} more)" if len(MESSAGES) > 1 else "")
        record["findings"] = sorted(set(findings), key=findings.index)
        record["finding_detail"] = detail
        self.renders.append(record)
        self.clear()

    def _measure(self, card, record, findings, detail, key, v_type, combo, roles, charts_dir) -> None:
        from PySide6.QtCore import QPointF, QRect

        title = record["title"]
        origin = card.mapToScene(QPointF(0, 0))
        window_image = self.window.grabWindow()
        scale = window_image.width() / max(1, self.window.width())
        rect = QRect(round(origin.x() * scale), round(origin.y() * scale),
                     round(card.width() * scale), round(card.height() * scale))
        crop = window_image.copy(rect)
        png = charts_dir / f"{key}__{combo}.png"
        crop.save(str(png))
        record["png"] = f"charts/{png.name}"

        legend_items = [item for item in _items(card)
                        if item.objectName() in ("chartLegendTop", "chartLegendBottom") and item.isVisible()]
        show_legend = bool(card.property("showLegend")) if card.property("showLegend") is not None else False
        position = card.property("legendPosition")
        multi = v_type in STACKED_TYPES or v_type == "ribbon"
        legend_drawn = bool(show_legend and (legend_items or multi))

        plotted_total = 0.0
        plotted_count = 0
        labels: list[str] = []
        if v_type in ("card",):
            value = _parse_card_value(self.controller.visualCardData(title).get("value", ""))
            plotted_total, plotted_count = (value or 0.0), (1 if value is not None else 0)
            labels = []
        elif v_type not in ("table", "matrix"):
            s_total, s_count, s_labels = _numbers(self.controller.visualSeries(title))
            line_items = self.controller.visualLineSeries(title) if v_type == "lineClusteredColumn" else []
            l_total, l_count, l_labels = _numbers(line_items)
            plotted_total, plotted_count = s_total + l_total, s_count + l_count
            labels = sorted(set(s_labels + l_labels))
        series_n = len(labels)

        legend_filled = any(entry["outcome"] == "added" and entry.get("role") == "legend"
                            for entry in record["adds"])
        legend_field = next((field for role, field in roles if role == "legend"), None)
        expected_legend = self.facts["distinct"].get(legend_field, 0) if legend_field else 0
        colour = _colour_stats(crop)
        record["legend"] = {
            "show_legend": show_legend, "legend_position": position, "legend_drawn": legend_drawn,
            "series_labels": labels[:12], "series_exposed": series_n, "expected_legend_values": expected_legend,
        }
        record["plotted"] = {"items": plotted_count, "total": round(plotted_total, 2)}
        record["series_sample"] = [str(item)[:160] for item in (self.controller.visualSeries(title) or [])[:3]]
        record["colours"] = colour

        if legend_filled and (not legend_drawn or series_n < 2):
            findings.append("legend_ignored")
            detail["legend_ignored"] = (f"legend well = {legend_field}; show_legend={show_legend}; "
                                        f"legend drawn={legend_drawn}; series exposed={series_n}")
        legend_values = self.facts["values"].get(legend_field, []) if legend_field else []
        if legend_filled and labels and not any(value in labels for value in legend_values):
            findings.append("legend_not_split")
            detail["legend_not_split"] = (f"no {legend_field} value appears in the plotted labels "
                                          f"(first: {', '.join(labels[:3])})")
        if legend_filled and expected_legend >= 2 and colour["distinct_series_colours"] <= 1:
            findings.append("one_colour_for_many_series")
            detail["one_colour_for_many_series"] = (
                f"{legend_field} has {expected_legend} values, plot shows {colour['distinct_series_colours']} colour(s)")
        if v_type not in ("table", "matrix") and (plotted_count == 0 or colour["ink_fraction"] < 0.003):
            findings.append("empty_plot")
            detail["empty_plot"] = f"plotted items {plotted_count}, ink fraction {colour['ink_fraction']}"

        clipped = _clipped_text(card)
        if clipped:
            findings.append("clipped_text")
            detail["clipped_text"] = "; ".join(clipped[:3])

        value_adds = [entry for entry in record["adds"]
                      if entry["outcome"] == "added" and entry.get("role") in ("value", "value2")]
        if v_type == "card":
            expected = self.facts["totals"]["Sales"]
            tolerance = 0.01
        elif v_type in ("table", "matrix", "scatter") or not value_adds:
            expected = None
        elif v_type in PERCENT_TYPES:
            expected = None
            record["plotted"]["note"] = "100% chart: values are shares, total not compared"
        else:
            expected = sum(self.facts["totals"].get(entry["field"], 0.0) for entry in value_adds)
            tolerance = 0.01 * max(1, plotted_count)
        if expected is not None:
            record["plotted"]["expected_total"] = round(expected, 2)
            if abs(plotted_total - expected) > tolerance:
                findings.append("values_not_matching")
                detail["values_not_matching"] = f"plotted total {plotted_total:.2f} vs group-by total {expected:.2f}"


def _contact_sheets(charts_dir: Path, renders: list[dict]) -> list[str]:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    tile_w, label_h, gap = 480, 22, 10
    tile_h = round(tile_w * CELL[1] / CELL[0])
    written = []
    for sheet_index in range(0, len(renders), 6):
        batch = renders[sheet_index:sheet_index + 6]
        if not batch:
            continue
        rows_n = (len(batch) + 1) // 2
        width = 2 * tile_w + 3 * gap
        height = rows_n * (label_h + tile_h + gap) + gap
        sheet = QImage(width, height, QImage.Format.Format_RGB32)
        sheet.fill(QColor("#f4f4f4"))
        painter = QPainter(sheet)
        painter.setFont(QFont("Arial", 10))
        for index, record in enumerate(batch):
            column, row = index % 2, index // 2
            x = gap + column * (tile_w + gap)
            y = gap + row * (label_h + tile_h + gap)
            painter.setPen(QColor("#202020"))
            painter.drawText(x, y + label_h - 6, f"{record['type']} {record['combo']}  findings: "
                             + (", ".join(record["findings"]) or "none"))
            tile_path = charts_dir / Path(record["png"]).name
            if tile_path.exists():
                tile = QImage(str(tile_path)).scaledToWidth(tile_w, Qt.TransformationMode.SmoothTransformation)
                painter.drawImage(x, y + label_h, tile)
        painter.end()
        name = f"contact_{sheet_index // 6 + 1:02d}.png"
        sheet.save(str(charts_dir / name))
        written.append(f"charts/{name}")
    return written


def run(out: Path, only_types: str = "") -> int:
    from PySide6.QtCore import QSettings, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file
    from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

    wanted = [item for item in (only_types.split(",") if only_types else []) if item]
    known = {key for key, _, _ in CHART_TYPES}
    unknown = [item for item in wanted if item not in known]
    if unknown:
        print(f"unknown type keys: {', '.join(unknown)}", file=sys.stderr)
        return 2
    selected = [item for item in CHART_TYPES if not wanted or item[0] in wanted]

    charts_dir = out / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    QQuickStyle.setStyle("Basic")
    prepare_fontconfig()
    app = QApplication.instance() or QApplication(["Analytics Studio chart renders"])
    install_bundled_fonts()
    available = {name.casefold(): name for name in QFontDatabase.families()}
    ui_font = next((available[name.casefold()] for name in ("Segoe UI", "Arial", "Helvetica Neue")
                    if name.casefold() in available), "Arial")
    app.setFont(QFont(ui_font))
    app.setCursorFlashTime(0)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:
        pass
    qInstallMessageHandler(_on_message)

    with tempfile.TemporaryDirectory(prefix="ui_charts_") as tmp:
        tmp_path = Path(tmp)
        rows = make_rows()
        source = tmp_path / "synthetic-sales.csv"
        with source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        controller = StudioController(app, QSettings(str(tmp_path / "qml-settings.ini"), QSettings.Format.IniFormat))
        if not controller._commit_import(source, parse_file(source)):
            print("synthetic table could not be committed", file=sys.stderr)
            return 1
        engine = QQmlApplicationEngine(app)
        component = QQmlComponent(engine)
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        if component.isError():
            print("; ".join(error.toString() for error in component.errors()), file=sys.stderr)
            return 1
        window = component.createWithInitialProperties({"studioController": controller})
        if window is None:
            print("Main.qml did not create a window", file=sys.stderr)
            return 1
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        _settle(app, 0.4)

        run_state = _Run(app, window, controller, out, expected_facts(rows), rows)
        controller.statusChanged.connect(run_state.status.append)
        for key, v_type, kind in selected:
            controller.add_blank_visual(v_type)
            created = [item for item in controller.activeVisualObjects if item.get("type") == v_type]
            run_state.clear()
            if not created:
                run_state.missing.append(key)
                continue
            label = str(created[-1].get("title", ""))
            run_state.clear()
            for combo, roles in COMBOS[kind]:
                run_state.render(key, v_type, kind, label, combo, roles, charts_dir)
        window.hide()

    renders = run_state.renders
    sheets = _contact_sheets(charts_dir, renders)
    counts = {flag: sum(1 for record in renders if flag in record["findings"]) for flag in FLAGS}
    report = {
        "types_rendered": sorted({record["type"] for record in renders}, key=lambda k: [t[0] for t in CHART_TYPES].index(k)),
        "types_missing": run_state.missing,
        "renders_total": len(renders),
        "not_rendered": run_state.not_rendered,
        "finding_counts": counts,
        "notes": [
            "clipped_text checks text items only: labels drawn on chart canvases cannot be measured from outside",
            "renders use the app's defaults: add_visual sets show_legend False, so a Legend well is drawn only after the Legend toggle is on",
            "Small multiples, Size and Details are not offered by every type; those combinations are listed under not_rendered",
        ],
        "contact_sheets": sheets,
        "renders": renders,
    }
    (charts_dir / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(f"renders: {len(renders)}  missing types: {run_state.missing or 'none'}  not rendered: {len(run_state.not_rendered)}")
    print("findings: " + ", ".join(f"{flag}={count}" for flag, count in counts.items()))
    print(f"report: {charts_dir / 'report.json'}")
    sys.stdout.flush()
    return 0
