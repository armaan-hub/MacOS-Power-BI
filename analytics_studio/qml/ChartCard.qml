import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

Rectangle {
    id: root
    property string title: "Chart"
    property string visualName: title
    property string chartType: "column"
    property string emptyMessage: "No data is available yet."
    property string notice: ""  // UX7.2 B: one line under the chart, e.g. a large table draws only the first value field
    property var series: []
    // UX4.3 Small multiples: {label, series} per panel (a grid of small charts of the same type), the count of panels
    // left out, and the values every panel's value axis must span (one shared axis)
    property var panels: []
    property int panelsMore: 0
    property var sharedAxisValues: []
    readonly property bool hasPanels: (panels || []).length > 0
    // OI-018: the legend of Small multiples stands above all panels, so every plot has the same height
    property var groupOrder: []  // a scatter panel colours its groups by their place among all panels' groups
    readonly property var panelSegmentNames: {
        const names = []
        const list = root.panels || []
        for (let i = 0; i < list.length; ++i) {
            const rows = list[i].series || []
            for (let j = 0; j < rows.length; ++j) {
                const pieces = rows[j].segments || []
                for (let k = 0; k < pieces.length; ++k) {
                    const name = String(pieces[k].label || "")
                    if (name !== "" && names.indexOf(name) < 0)
                        names.push(name)
                }
            }
        }
        return names
    }
    readonly property var panelGroupNames: {
        const names = []
        const list = root.panels || []
        for (let i = 0; i < list.length; ++i) {
            const points = list[i].scatterPoints || []
            for (let j = 0; j < points.length; ++j) {
                const name = root.scatterGroup(points[j])
                if (names.indexOf(name) < 0)
                    names.push(name)
            }
        }
        names.sort(function(left, right) { return left.localeCompare(right) })
        return names.length === 1 && names[0] === "Series" ? [] : names
    }
    readonly property var panelLegend: {
        if (!root.hasPanels || !root.showLegend)
            return []
        const names = root.chartType === "scatter" ? root.panelGroupNames : root.panelSegmentNames
        const out = names.map(function(name, i) { return { text: root.blankName(name), colour: String(root.pieColor(i)) } })
        const combo = root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn"
        if (out.length && combo && ((root.panels[0] || {}).lineSeries || []).length)
            out.push({ text: root.lineSeriesLabel || "Line", colour: "#C65911" })
        return out
    }
    function paddedSeries(rows) {  // every panel holds every legend value, in one order, so one colour means one value
        const names = root.panelSegmentNames
        if (!names.length)
            return rows
        return (rows || []).map(function(row) {
            if (!(row.segments || []).length)
                return row
            const copy = Object.assign({}, row)
            copy.segments = names.map(function(name) {
                const found = row.segments.find(function(piece) { return String(piece.label) === name })
                return found || { label: name, value: 0, empty: true }
            })
            return copy
        })
    }
    readonly property var panelAxisValues: {
        const out = []
        const list = root.panels || []
        for (let i = 0; i < list.length; ++i) {
            const rows = list[i].series || []
            for (let j = 0; j < rows.length; ++j) {
                const pieces = (rows[j].segments || []).length ? rows[j].segments : [rows[j]]
                for (let k = 0; k < pieces.length; ++k)
                    out.push(Number(pieces[k].value))
            }
            const lines = list[i].lineSeries || []  // UX6.2: a combo's line shares the value axis with its columns
            for (let j = 0; j < lines.length; ++j)
                out.push(Number(lines[j].value))
        }
        return out
    }
    property var lineSeries: []
    // UX6.7: the Analytics pane lines to draw, worked out by the controller from the plotted points
    property var analyticsLines: []
    // UX6.7: the plot rectangle of the last paint of a value-axis chart that has lines (the lines layers read it)
    property var lastPlotGeom: null
    // UX6.7: the lines as drawn (pixel ends, colour, label): tests and the paint read the same list
    readonly property var analyticsDrawn: root.analyticsSegments(root.lastPlotGeom)
    property var highlightSeries: []
    property var highlightLineSeries: []
    property var gaugeData: ({})
    property var kpiData: ({})
    property var mapPoints: []
    property var highlightMapPoints: []
    property var shapeRegions: []
    property var highlightShapeRegions: []
    property var scatterPoints: []
    property var highlightScatterPoints: []
    property color seriesColor: "#0078D4"
    property bool showDataLabels: false
    property bool showLegend: false
    property string legendPosition: "top"
    property bool showTitle: true
    property real titleFontSize: 14
    property color titleColor: "#283746"
    property string titleAlign: "left"
    property bool showXAxis: true
    property bool showXTitle: false
    property bool showYAxis: true
    property bool showYTitle: false
    // UX7.4: the combo's line on its own scale, tick numbers on the right (off by default: the Power BI default is not measured)
    property bool showSecondaryAxis: false
    property var lastSecondaryTicks: []   // [{text, y}] of the right axis as drawn (tests read it)
    property var lastComboLinePoints: []  // [{label, value, x, y}] of the combo line as drawn
    property var clickMarks: []           // OI-130: [{label, x, y}] a spot inside each mark of the last paint, canvas px
    property var lastPieLabels: []        // UX8.4 (CG-015): the percent text drawn on each labelled pie / donut slice
    property var lastTreemapLabels: []    // UX8.4: the label text drawn in each treemap tile (after eliding) and that tile's width
    property var lastTreemapGroups: []    // UX7.4: the category group rectangles drawn on a treemap with a Legend field
    property var lastWaterfallPieces: []  // UX7.4: [{category, breakdown, value, x, y, w, h}] of a waterfall with a Breakdown field
    property bool showGridlines: true
    property color dataLabelColor: "#425466"
    property bool showBackground: true
    property color backgroundColor: "#FFFFFF"
    property real backgroundTransparency: 0
    property bool showBorder: true
    property real frameZoom: 1  // OI-303: the page scale; a 1 px side is lost on a scaled page
    readonly property int framePx: Math.ceil(1 / Math.max(0.15, frameZoom))
    property color visualBorderColor: "#d9e0e6"
    property real visualBorderRadius: 7
    property string seriesLabel: ""
    property string categoryLabel: ""
    property var lastDrawnAxisLabels: []
    property var lastDrawnAxisLabelXs: []  // AXIS2 KPI: centre x of each trend label drawn, same order as lastDrawnAxisLabels
    property var lastCategoryLabels: []  // VIEW2: {index, text, x} of each category label drawn by layoutCategoryAxisLabels
    property int paintCount: 0  // FLAKY1: read-only for tests; increments at the start of every chart onPaint
    property int lastCategoryBaseCount: 0  // VIEW2: labels base's layout would draw for the same data and width
    property var lastCategoryBaseLabels: []  // VIEW2: {index, text} of each label base's layout would draw
    property bool lastCategoryBaseDistinct: true  // VIEW2: false when base's own cut texts would repeat for different names
    property var lastDrawnAxisLabelWidths: []  // AXIS2 KPI: canvas width of each trend label drawn (same order)
    property var lastDrawnTickRects: []  // UX5.6: {text, left, right} of each bottom value tick drawn, in canvas px (read by tests)
    property var lastDrawnTickLabels: []  // AXIS2: bottom value tick labels drawn (ticks skipped for overlap are absent)
    property var legendEntries: []  // UX3.4: {text, colour} of each legend item the last paint drew (read-only, read by tools/ui_charts.py)
    property var valueTickTexts: []  // UX3.3: value-axis tick texts drawn in the last paint (read by tools/ui_charts.py)
    property var lastDrawnTickCentres: []  // VALUE1 fix: scatter X tick centres drawn, in the order of lastDrawnTickLabels
    property int sideFitCalls: 0  // AXIS2: side label fits in the last paint (one per drawn row only)
    property int barPadRightCalls: 0  // VALUE1 fix: barPadRight calls in the last paint (one per paint)
    property var lastAxisTextBaselines: []
    property var lastDrawnFunnelLabels: []
    property var lastDrawnValueLabels: []  // FMT2: each value label number as drawn (axis ticks excluded)
    property var lastShareSegments: []  // SHARE1: each 100% segment checked for its share label {text, width, full}
    property var lastDrawnPlainLabels: []  // CLICK2 fix: plain lineStackedColumn bar labels as drawn {text, x, y, baseline, color}
    readonly property bool axisTitleFamily: chartType === "column" || chartType === "lineClusteredColumn"
            || chartType === "bar" || chartType === "line" || chartType === "area"
    readonly property int axisTitleLeftPad: axisTitleFamily && showYTitle ? 16 : 0
    readonly property int axisTitleBottomPad: axisTitleFamily && showXTitle ? 16 : 0
    property string lineSeriesLabel: ""
    property bool selected: false
    property bool filterOnCategory: false
    signal requestedSelection(string visualName)
    signal multipleSelectionRequested(string visualName)
    signal categoryRequested(string label)
    // UX10.2 OI-145: the categories picked on this chart (they filter the other visuals) get an outline in the text colour
    property var pickedLabels: []
    property var lastPickMarks: []  // the labels outlined in the last paint (read by tests)
    onPickedLabelsChanged: chart.requestPaint()
    function isPicked(label) {
        return (root.pickedLabels || []).indexOf(String(label || "")) >= 0
    }
    function beginPickStroke(ctx, label) {
        ctx.save()
        ctx.globalAlpha = 1
        ctx.strokeStyle = root.titleColor
        ctx.lineWidth = 2
        root.lastPickMarks = root.lastPickMarks.concat([String(label || "")])
    }
    function markPickedRect(ctx, label, x, y, w, h) {
        if (w && h) root.noteClickMark(label, x + w / 2, y + h / 2)
        if (!root.isPicked(label))
            return
        root.beginPickStroke(ctx, label)
        ctx.strokeRect(Math.min(x, x + w), Math.min(y, y + h), Math.abs(w), Math.abs(h))
        ctx.restore()
    }
    function noteClickMark(label, x, y) { root.clickMarks.push({ label: String(label), x: x, y: y }) }  // OI-130: read by the driver
    function markPickedPoint(ctx, label, x, y) {
        root.noteClickMark(label, x, y)
        if (!root.isPicked(label))
            return
        root.beginPickStroke(ctx, label)
        ctx.beginPath(); ctx.arc(x, y, 6, 0, Math.PI * 2); ctx.stroke()
        ctx.restore()
    }
    function markPickedSlice(ctx, label, geometry, startAngle, endAngle, inner) {
        if (!root.isPicked(label))
            return
        root.beginPickStroke(ctx, label)
        ctx.beginPath()
        if (inner > 0) {
            ctx.arc(geometry.centerX, geometry.centerY, geometry.radius, startAngle, endAngle, false)
            ctx.arc(geometry.centerX, geometry.centerY, inner, endAngle, startAngle, true)
        } else {
            ctx.moveTo(geometry.centerX, geometry.centerY)
            ctx.arc(geometry.centerX, geometry.centerY, geometry.radius, startAngle, endAngle, false)
        }
        ctx.closePath()
        ctx.stroke()
        ctx.restore()
    }
    signal contextRequested(string label, real sceneX, real sceneY)  // UX7.7: right click on a data point
    property bool clickIsRight: false
    property point clickScenePoint: Qt.point(0, 0)
    // UX8.5: a chart with a Report page tooltip: hovering finds the same data point as a click; no selection, no menu
    property string tooltipPageId: ""
    property bool defaultTooltip: false  // UX9.4 B1: the Default hover popup (category and value fields of the hovered point)
    property bool hoverProbe: false
    property string hoverLabel: ""
    signal tooltipHover(string label, real sceneX, real sceneY)
    signal tooltipLeave()
    function hoverMove(mx, my) {
        hoverProbe = true
        hoverFound = false
        hitTest(mx, my)
        hoverProbe = false
        if (hoverFound) {
            const scene = root.mapToItem(null, mx, my)
            hoverLabel = hoverFoundLabel
            root.tooltipHover(hoverFoundLabel, scene.x, scene.y)
        } else if (hoverLabel !== "") {
            hoverLeft()
        }
    }
    function hoverLeft() {
        if (hoverLabel === "" && !hoverProbe)
            return
        hoverLabel = ""
        root.tooltipLeave()
    }
    property bool hoverFound: false
    property string hoverFoundLabel: ""

    function pointHit(label) {
        if (hoverProbe) {
            hoverFound = true
            hoverFoundLabel = String(label)
            return
        }
        if (clickIsRight)
            root.contextRequested(String(label), clickScenePoint.x, clickScenePoint.y)
        else
            root.categoryRequested(label)
    }

    function requestSelection(modifiers) {
        if ((modifiers & Qt.ShiftModifier) !== 0) {
            root.multipleSelectionRequested(root.visualName)
            return false
        }
        root.requestedSelection(root.visualName)
        return true
    }

    readonly property bool hasLeftValueAxis: (chartType === "column" || chartType === "line" || chartType === "area" || chartType === "lineClusteredColumn" || chartType === "lineStackedColumn") && showYAxis  // UX5.5 CG-004
    readonly property bool hasBottomValueAxis: chartType === "bar" && showXAxis

    function niceTicks(minValue, maxValue, targetCount) {
        let tc = targetCount !== undefined && targetCount !== null ? Number(targetCount) : 5
        if (tc < 1 || !isFinite(tc)) tc = 5
        let minV = Number(minValue)
        let maxV = Number(maxValue)
        if (!isFinite(minV)) minV = 0
        if (!isFinite(maxV)) maxV = 1
        if (minV > maxV) { const tmp = minV; minV = maxV; maxV = tmp }
        let span = maxV - minV
        if (span <= 0) {
            span = 1
            minV = 0
            maxV = 1
        }
        const rawStep = span / tc
        const power = Math.pow(10, Math.floor(Math.log10(rawStep)))
        const fraction = rawStep / power
        let niceFraction = 1
        if (fraction <= 1) niceFraction = 1
        else if (fraction <= 2) niceFraction = 2
        else if (fraction <= 2.5) niceFraction = 2.5
        else if (fraction <= 5) niceFraction = 5
        else niceFraction = 10
        const step = niceFraction * power
        const start = Math.floor(minV / step) * step
        const end = Math.ceil(maxV / step) * step
        const ticks = []
        let current = start
        let safety = 0
        while (current <= end + 0.0001 * step && safety < 100) {
            let rounded = Number(current.toFixed(8))
            if (Math.abs(rounded) < 1e-12) rounded = 0
            ticks.push(rounded)
            current += step
            safety++
        }
        return ticks
    }

    function chooseAxisUnit(ticks) {
        let maxAbs = 0
        if (typeof ticks === "number") {
            maxAbs = Math.abs(ticks)
        } else if (ticks && ticks.length !== undefined) {
            for (let i = 0; i < ticks.length; ++i) {
                const val = Math.abs(Number(ticks[i]) || 0)
                if (val > maxAbs) maxAbs = val
            }
        }
        if (maxAbs >= 1e12) return { scale: 1e12, suffix: "T" }
        if (maxAbs >= 1e9) return { scale: 1e9, suffix: "bn" }
        if (maxAbs >= 1e6) return { scale: 1e6, suffix: "M" }
        if (maxAbs >= 1e3) return { scale: 1e3, suffix: "K" }
        return { scale: 1, suffix: "" }
    }

    function axisValueLabel(value, unit, step) {
        const num = Number(value) || 0
        if (num === 0) return "0"
        let u = null
        if (typeof unit === "string") {
            const map = { "T": 1e12, "bn": 1e9, "M": 1e6, "K": 1e3, "": 1 }
            u = { scale: (map[unit] !== undefined ? map[unit] : 1), suffix: unit }
        } else if (unit && typeof unit === "object" && unit.scale) {
            u = unit
        } else if (typeof unit === "number") {
            u = { scale: unit, suffix: "" }
        } else {
            u = chooseAxisUnit(num)
        }
        const scaled = num / u.scale
        // OI-020: the fewest decimals that state this tick exactly in the chosen unit (250 with K reads 0.25K, not 0.3K)
        let formatted = String(Number(scaled.toFixed(6)))
        for (let decimals = 0; decimals <= 6; ++decimals) {
            if (Math.abs(scaled - Number(scaled.toFixed(decimals))) < 1e-9 * Math.max(1, Math.abs(scaled))) {
                formatted = scaled.toFixed(decimals)
                break
            }
        }
        return formatted + u.suffix
    }

    // UX6.7: pixel ends of every drawn Analytics line; the plot rectangle comes from the chart's own paint (value-axis
    // charts) or from scatterLayout (scatter). A line outside the plot is clipped by the layer.
    function analyticsSegments(geom) {
        const lines = root.analyticsLines || []
        const out = []
        if (!lines.length || root.hasPanels)
            return out
        const type = root.chartType
        let plot = null
        let toY = null
        let toX = null
        let toCat = null
        if (type === "scatter" ? !(root.scatterPoints || []).length : !(root.series || []).length)
            return out  // an empty chart shows its message, no lines
        if (type === "scatter") {
            const layout = root.scatterLayout(root.scatterPoints || [], chart.width, chart.height)  // the canvas size the points are painted with
            plot = { left: layout.plotLeft, top: layout.plotTop, width: layout.plotWidth, height: layout.plotHeight }
            toY = function(v) { return layout.plotTop + layout.plotHeight - layout.plotHeight * (v - layout.minY) / (layout.maxY - layout.minY) }
            toX = function(v) { return layout.plotLeft + layout.plotWidth * (v - layout.minX) / (layout.maxX - layout.minX) }
        } else if ((type === "column" || type === "bar" || type === "line") && geom) {
            const values = root.series || []
            const ticks = root.computeValueTicks(type, values, root.lineSeries || [])
            if (!ticks || !ticks.length)
                return out
            const tickMin = ticks[0]
            const span = ticks[ticks.length - 1] - tickMin > 0 ? ticks[ticks.length - 1] - tickMin : 1
            const count = Math.max(1, values.length)
            plot = { left: geom.padLeft, top: geom.padTop, width: geom.plotW, height: geom.plotH }
            if (type === "bar") {
                toX = function(v) { return geom.padLeft + geom.plotW * (v - tickMin) / span }
                toCat = function(v) { return geom.padTop + geom.plotH * (v + 0.5) / count }  // UX7.4: a bar's category rows run down the plot
            } else {
                toY = function(v) { return geom.padTop + geom.plotH - geom.plotH * (v - tickMin) / span }
                toX = function(v) { return geom.padLeft + geom.plotW * (v + 0.5) / count }
            }
        }
        if (!plot)
            return out
        for (let i = 0; i < lines.length; ++i) {
            const line = lines[i]
            if (!line.ok)
                continue
            const item = {
                index: Number(line.index), kind: String(line.kind), name: String(line.name), color: String(line.color),
                style: String(line.style), alpha: 1 - Number(line.transparency) / 100, position: String(line.position),
                showLabel: Boolean(line.showLabel), plot: plot
            }
            if (line.kind === "trend") {
                if (type === "bar") {
                    // UX7.4: on a bar chart the value runs along x and the category index down y
                    if (toX === null || toCat === null)
                        continue
                    item.x1 = toX(Number(line.y0)); item.y1 = toCat(Number(line.x0))
                    item.x2 = toX(Number(line.y1)); item.y2 = toCat(Number(line.x1))
                } else {
                    if (toX === null || toY === null)
                        continue
                    item.x1 = toX(Number(line.x0)); item.y1 = toY(Number(line.y0))
                    item.x2 = toX(Number(line.x1)); item.y2 = toY(Number(line.y1))
                }
                item.labelValue = Number(line.y1)
                item.fit = [Number(line.x0), Number(line.y0), Number(line.x1), Number(line.y1)]  // J-D48: read by the driver
            } else if (type === "bar") {
                item.x1 = toX(Number(line.value)); item.x2 = item.x1
                item.y1 = plot.top; item.y2 = plot.top + plot.height
                item.labelValue = Number(line.value)
            } else if (toY !== null) {
                item.y1 = toY(Number(line.value)); item.y2 = item.y1
                item.x1 = plot.left; item.x2 = plot.left + plot.width
                item.labelValue = Number(line.value)
            } else {
                continue
            }
            item.labelText = item.name + ": " + root.valueLabel(item.labelValue)
            out.push(item)
        }
        return out
    }
    function drawAnalyticsLines(ctx, position) {
        const segments = root.analyticsDrawn || []
        for (let i = 0; i < segments.length; ++i) {
            const seg = segments[i]
            if (seg.position !== position)
                continue
            ctx.save()
            ctx.beginPath()
            ctx.rect(seg.plot.left, seg.plot.top - 1, seg.plot.width, seg.plot.height + 2)
            ctx.clip()
            ctx.globalAlpha = Math.max(0, Math.min(1, seg.alpha))
            ctx.strokeStyle = seg.color
            ctx.lineWidth = 2
            ctx.setLineDash(seg.style === "dashed" ? [7, 4] : (seg.style === "dotted" ? [2, 3] : []))
            ctx.beginPath()
            ctx.moveTo(seg.x1, seg.y1)
            ctx.lineTo(seg.x2, seg.y2)
            ctx.stroke()
            ctx.restore()
            if (seg.showLabel) {
                ctx.save()
                ctx.globalAlpha = Math.max(0.3, Math.min(1, seg.alpha))
                ctx.fillStyle = seg.color
                ctx.font = "10px sans-serif"
                ctx.strokeStyle = "#ffffff"  // a white halo keeps the text readable over the series
                ctx.lineWidth = 3
                ctx.lineJoin = "round"
                if (root.chartType === "bar") {
                    ctx.textAlign = "left"
                    ctx.textBaseline = "top"
                    const labelX = Math.min(seg.x2 + 3, chart.width - 4 - root.tickTextWidth(seg.labelText))
                    ctx.strokeText(seg.labelText, labelX, seg.plot.top + 2)
                    ctx.fillText(seg.labelText, labelX, seg.plot.top + 2)
                } else {
                    ctx.textAlign = "right"
                    ctx.textBaseline = "bottom"
                    const labelX = seg.plot.left + seg.plot.width - 3
                    let labelY = Math.max(seg.plot.top + 11, Math.min(seg.y2, seg.plot.top + seg.plot.height) - 3)
                    if (seg.kind === "trend") {
                        // the trend label clears the line end and the last data point: 12 px above the end, or below it near the top
                        labelY = seg.y2 - 12 >= seg.plot.top + 11 ? seg.y2 - 12 : Math.min(seg.y2 + 22, seg.plot.top + seg.plot.height - 2)
                    }
                    ctx.strokeText(seg.labelText, labelX, labelY)
                    ctx.fillText(seg.labelText, labelX, labelY)
                }
                ctx.restore()
            }
        }
    }
    // UX6.7: values the drawn Analytics lines need on the value axis
    function analyticsAxisValues() {
        const out = []
        const lines = root.analyticsLines || []
        for (let i = 0; i < lines.length; ++i) {
            if (!lines[i].ok)
                continue
            if (lines[i].kind === "trend") {
                out.push(Number(lines[i].y0))
                out.push(Number(lines[i].y1))
            } else if (lines[i].value !== undefined && lines[i].value !== null) {
                out.push(Number(lines[i].value))
            }
        }
        return out
    }
    // UX7.4: is the right-hand scale drawn? Only on a clustered-column combo that has line values
    function secondaryActive() {
        return root.showSecondaryAxis && !root.hasPanels && root.chartType === "lineClusteredColumn"
            && (root.lineSeries || []).length > 0 && (root.series || []).length > 0
    }
    // UX7.4: nice ticks over the line values alone (zero included, as the left axis does)
    function secondaryScale() {
        const lines = root.lineSeries || []
        let lo = 0
        let hi = 0
        for (let i = 0; i < lines.length; ++i) {
            const v = Number(lines[i].value)
            if (isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v) }
        }
        const ticks = niceTicks(lo, hi, 5)
        const span = ticks[ticks.length - 1] - ticks[0] > 0 ? ticks[ticks.length - 1] - ticks[0] : 1
        return { ticks: ticks, min: ticks[0], span: span }
    }
    // UX7.4: right padding of the plot: 8, plus room for the right axis numbers when they are drawn
    function comboPadRight() {
        if (!root.secondaryActive())
            return 8
        const scale = root.secondaryScale()
        const unit = root.chooseAxisUnit(scale.ticks)
        const step = scale.ticks.length > 1 ? scale.ticks[1] - scale.ticks[0] : 1
        let widest = 0
        for (let i = 0; i < scale.ticks.length; ++i)
            widest = Math.max(widest, root.tickTextWidth(root.axisValueLabel(scale.ticks[i], unit, step)))
        return 8 + Math.ceil(widest) + 6
    }
    function computeValueTicks(type, seriesData, lineSeriesData) {
        const vals = []
        const lineVals = lineSeriesData || []
        for (let i = 0; i < (seriesData || []).length; ++i) {
            // UX2.1: a clustered chart is scaled by its own legend values, not by the category totals
            const pieces = (root.isClusteredLegend() || root.isClusteredColumnLine()) ? (seriesData[i].segments || []) : [seriesData[i]]
            for (let j = 0; j < pieces.length; ++j)
                vals.push(pieces[j])
            if (type === "lineStackedColumn" && (seriesData[i].segments || []).length) {
                // UX6.2: a stacked combo's axis spans the stack of its positive parts and the stack of its negative parts,
                // not the net total (a +100 and a -100 part net to 0 but draw a 100-high stack up and down)
                const parts = root.signedParts(seriesData[i], false)
                vals.push({ value: parts.pos })
                vals.push({ value: parts.neg })
            }
        }
        const shared = root.sharedAxisValues || []
        for (let i = 0; i < shared.length; ++i)
            vals.push({ value: shared[i] })
        const extra = root.analyticsAxisValues()  // UX6.7: the value axis reaches every drawn line (a guess for Power BI, not measured)
        for (let i = 0; i < extra.length; ++i)
            vals.push({ value: extra[i] })
        let minV = 0
        let maxV = 0
        let count = 0
        for (let i = 0; i < vals.length; ++i) {
            const v = Number(vals[i].value)
            if (isFinite(v)) {
                if (count === 0) { minV = Math.min(0, v); maxV = Math.max(0, v) }
                else { minV = Math.min(minV, v); maxV = Math.max(maxV, v) }
                count++
            }
        }
        if ((type === "lineClusteredColumn" || type === "lineStackedColumn") && !root.secondaryActive()) {  // UX7.4: a secondary axis scales the line alone
            for (let i = 0; i < lineVals.length; ++i) {
                const v = Number(lineVals[i].value)
                if (isFinite(v)) {
                    if (count === 0) { minV = Math.min(0, v); maxV = Math.max(0, v) }
                    else { minV = Math.min(minV, v); maxV = Math.max(maxV, v) }
                    count++
                }
            }
        }
        if (count === 0) return [0, 1]
        return niceTicks(minV, maxV, 5)
    }

    readonly property var valueAxisLabels: {
        const type = root.chartType
        const isLeft = (type === "column" || type === "line" || type === "area" || type === "lineClusteredColumn")
        const isBottom = (type === "bar")
        if (!isLeft && !isBottom) return []
        if (isLeft && !root.showYAxis) return []
        if (isBottom && !root.showXAxis) return []
        const ticks = root.computeValueTicks(type, root.series, root.lineSeries)
        if (!ticks || !ticks.length) return []
        const unit = root.chooseAxisUnit(ticks)
        const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1
        const result = []
        for (let i = 0; i < ticks.length; ++i) {
            result.push(root.axisValueLabel(ticks[i], unit, step))
        }
        return result
    }

    // OI-381: the category axis names the blank category as the other visuals do
    function categoryText(value) {
        return root.blankText(root.axisLabel(value))
    }
    // OI-411: the one text of an empty category, for the column axis and the side labels
    function blankText(value) {
        const text = String(value === undefined || value === null ? "" : value)
        return text.trim() === "" ? "(Blank)" : text
    }
    function axisLabel(value) {
        const label = String(value || "")
        const monthly = label.match(/^(\d{4})-(\d{2})$/)
        if (root.visualName === "Monthly revenue" && monthly) {
            const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
            const month = Number(monthly[2])
            if (month >= 1 && month <= 12)
                return months[month - 1] + " " + monthly[1].slice(-2)
        }
        return label
    }
    // Shortens text with a trailing ellipsis only when measure(text) is wider than maxWidth.
    function fitText(text, maxWidth, measure) {
        const full = String(text === undefined || text === null ? "" : text)
        if (measure(full) <= maxWidth)
            return full
        const ellipsis = "…"
        if (measure(ellipsis) > maxWidth)
            return ""
        // Binary search for the longest prefix whose prefix + ellipsis fits: about log2(length) measure calls.
        let fits = 0
        let fails = full.length
        while (fails - fits > 1) {
            const middle = (fits + fails) >> 1
            if (measure(full.slice(0, middle) + ellipsis) <= maxWidth)
                fits = middle
            else
                fails = middle
        }
        let keep = fits
        // Never split a surrogate pair: drop a trailing high surrogate.
        if (keep > 0 && full.charCodeAt(keep - 1) >= 0xD800 && full.charCodeAt(keep - 1) <= 0xDBFF)
            keep -= 1
        return full.slice(0, keep) + ellipsis
    }
    // UX5.6: a line marker (3 px radius) is drawn only when the categories are at least 6 px apart; with hundreds of categories
    // the markers would merge into a thick band over the line (Power BI draws a plain line for a crowded axis; from docs, not measured).
    readonly property real lineMarkerMinStep: 6
    property var lastPieLegendRects: []  // UX5.6: {text, right, canvas} of each pie legend name drawn (read by tests)
    property var lastLineMarkerCount: -1  // UX5.6: markers drawn in the last line paint (read by tests)
    property int lastMarkCount: 0  // UX12.1: data marks (bar, band, slice, tile, point, line piece) of the last paint (tests)
    property var lineSizes: []
    function noteMark(w, h) { if (Math.abs(w) > 0 && Math.abs(h) > 0) root.lastMarkCount += 1 }
    // OI-214: a marker or a line piece is a mark at the size it is drawn; nothing is drawn at a point that is not a number
    function noteDot(x, y, radius) { if (isFinite(x) && isFinite(y)) root.noteMark(2 * radius, 2 * radius) }
    function noteLine(x0, y0, x1, y1, width) {
        const dx = x1 - x0, dy = y1 - y0
        if (!isFinite(dx) || !isFinite(dy) || (dx === 0 && dy === 0)) return
        const w = Math.max(Math.abs(dx), width), h = Math.max(Math.abs(dy), width)
        root.lineSizes.push([w, h])  // OI-214: the drawn size of each line piece of the last paint (tests)
        root.noteMark(w, h)
    }
    function noteBand(top, bottom, baseY) {  // an area: one mark when it has width and some height
        let height = 0
        for (let i = 0; i < top.length; ++i)
            height = Math.max(height, Math.abs(top[i].y - (bottom ? bottom[i].y : baseY)))
        if (top.length)
            root.noteMark(top[top.length - 1].x - top[0].x, height)
    }
    // One axis label fill: sets the state it needs (a data label may have left textBaseline "bottom").
    function drawAxisText(ctx, text, x, y) {
        ctx.textAlign = "center"
        ctx.textBaseline = "top"
        root.lastAxisTextBaselines = root.lastAxisTextBaselines.concat([ctx.textBaseline])
        ctx.fillText(text, x, y)
    }
    // Picks the axis labels to draw. A label is kept when it starts at least 6 px after the previous kept label ends.
    // The first label is always kept; the last label is kept too, removing earlier kept labels it overlaps.
    function layoutAxisLabels(labels, widths, centres, canvasWidth) {
        const gap = 6
        const spans = []
        for (let i = 0; i < labels.length; ++i) {
            const half = Math.max(0, Number(widths[i]) || 0) / 2
            const centre = Number(centres[i]) || 0
            const x = half * 2 >= canvasWidth
                    ? canvasWidth / 2
                    : Math.min(Math.max(centre, half), canvasWidth - half)
            spans.push({ index: i, text: String(labels[i]), x: x, left: x - half, right: x + half })
        }
        if (spans.length === 0)
            return []
        const clashes = function(before, after) { return before.right + gap > after.left }
        const first = spans[0]
        const accepted = [first]
        for (let i = 1; i < spans.length; ++i) {
            if (!clashes(accepted[accepted.length - 1], spans[i]))
                accepted.push(spans[i])
        }
        const last = spans[spans.length - 1]
        if (spans.length > 1 && accepted[accepted.length - 1] !== last && !clashes(first, last)) {
            while (accepted.length > 1 && clashes(accepted[accepted.length - 1], last))
                accepted.pop()
            accepted.push(last)
        }
        return accepted.map(function(span) { return { index: span.index, text: span.text, x: span.x } })
    }
    // Bottom category axis: one width cap per axis, then layout. Records what was drawn in lastDrawnAxisLabels.
    function layoutBottomAxisLabels(ctx, values, centres, plotW, canvasWidth) {
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "top"
        const cap = Math.max(60, Math.min(120, plotW / 3))
        const measure = function(text) { return ctx.measureText(text).width }
        const texts = []
        const widths = []
        for (let i = 0; i < values.length; ++i) {
            const text = root.fitText(root.categoryText(values[i].label), cap, measure)
            texts.push(text)
            widths.push(measure(text))
        }
        const layout = root.layoutAxisLabels(texts, widths, centres, canvasWidth)
        root.lastAxisTextBaselines = []
        root.lastDrawnAxisLabels = root.showXAxis ? layout.map(function(item) { return item.text }) : []
        return layout
    }
    // VIEW2: category axis of column, stacked, 100% and combo charts. Candidates are tried and the one showing the most
    // labels wins (base's layout is the floor, and is kept when its own texts tell the names apart).
    // (A) Stride 1 first: every category keeps its own label, cut with an ellipsis to its slot (slot step less a 6 px
    // gap). When that fails, the stride increases by 1: every stride-th category is kept, plus the last, as base does.
    // (B) Base's count, spread evenly over the categories, each cut to the room between its neighbours.
    // When base's texts tell the names apart, (A) replaces base only if every label base shows keeps its category with at
    // least as much text, or if (A) labels every category and more than base.
    // A candidate is valid when each cut label keeps at least one character, two different names never share one text,
    // and no label clashes. Returns {index, text, x} per label; lastCategoryLabels holds the same items for tests,
    // and lastCategoryBaseCount the count base would draw.
    function layoutCategoryAxisLabels(ctx, values, centres, plotW, canvasWidth) {
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "top"
        const count = values.length
        const measure = function(text) { return ctx.measureText(text).width }
        const gap = 6
        const step = count > 0 ? plotW / count : plotW
        const names = values.map(function(value) { return root.categoryText(value.label) })
        // Layout of the labels in kept (ascending category indexes) with a cap per label; null when not valid.
        const tryKept = function(kept, capOf) {  // capOf(k, prevRight): width cap of kept[k]
            const texts = []
            const widths = []
            const keptCentres = []
            const ownerOfText = {}
            let prevRight = null
            for (let k = 0; k < kept.length; ++k) {
                const name = names[kept[k]]
                const text = root.fitText(name, capOf(k, prevRight), measure)
                if (text !== name && text.length < 2)
                    return null  // nothing but an ellipsis
                if (Object.prototype.hasOwnProperty.call(ownerOfText, text) && ownerOfText[text] !== name)
                    return null  // two different names cut to the same text
                ownerOfText[text] = name
                const w = measure(text)
                const x = Math.min(Math.max(centres[kept[k]], w / 2), Math.max(w / 2, canvasWidth - w / 2))
                prevRight = x + w / 2  // where the next label may start, plus the gap
                texts.push(text)
                widths.push(w)
                keptCentres.push(centres[kept[k]])
            }
            // layoutAxisLabels drops a label that clashes with the last category's label (base keeps the last one).
            const layout = root.layoutAxisLabels(texts, widths, keptCentres, canvasWidth)
            return layout.map(function(item) { return { index: kept[item.index], text: item.text, x: item.x } })
        }
        let fitted = null
        for (let stride = 1; stride <= count && fitted === null; ++stride) {
            const kept = []
            for (let i = 0; i < count; i += stride)
                kept.push(i)
            if (stride > 1 && kept[kept.length - 1] !== count - 1)
                kept.push(count - 1)  // the last category keeps its label, as in base
            fitted = tryKept(kept, function() { return Math.max(0, stride * step - gap) })
        }
        const base = root.layoutBottomAxisLabels(ctx, values, centres, plotW, canvasWidth)
        // (B) as many labels as base, spread evenly over the categories, each cut to the room between its neighbours.
        const spreadKept = []
        for (let j = 0; j < base.length; ++j)
            spreadKept.push(base.length === 1 ? Math.floor((count - 1) / 2) : Math.round(j * (count - 1) / (base.length - 1)))
        const spread = base.length > 0 ? tryKept(spreadKept, function(k, prevRight) {
            // Room to the next label's centre, and to the right of the previous label's actual right edge.
            let cap = canvasWidth
            if (k < spreadKept.length - 1)
                cap = Math.min(cap, centres[spreadKept[k + 1]] - centres[spreadKept[k]] - gap)
            if (prevRight !== null) {
                // The label's left edge (centre or canvas clamp) must clear the previous label's right edge plus the gap.
                const clear = prevRight + gap
                cap = Math.min(cap, 2 * (centres[spreadKept[k]] - clear), canvasWidth - clear)
            }
            return Math.max(0, cap)
        }) : null
        // Base's own layout is kept when its texts still tell the names apart (it does not clash by construction).
        const baseTexts = {}
        let baseDistinct = true
        for (let k = 0; k < base.length; ++k) {
            const name = names[base[k].index]
            if (Object.prototype.hasOwnProperty.call(baseTexts, base[k].text) && baseTexts[base[k].text] !== name)
                baseDistinct = false
            baseTexts[base[k].text] = name
        }
        root.lastCategoryBaseDistinct = baseDistinct
        const keepsBaseText = function(items) {  // every base label keeps its category with at least as much text
            return base.every(function(old) {
                return items.some(function(item) { return item.index === old.index && item.text.length >= old.text.length })
            })
        }
        let result = base
        if (fitted !== null && fitted.length >= base.length
                && (!baseDistinct || keepsBaseText(fitted) || (fitted.length === count && fitted.length > base.length)))
            result = fitted
        else if (baseDistinct)
            result = base
        else if (spread !== null)
            result = spread
        else if (fitted !== null)
            result = fitted
        root.lastCategoryBaseCount = base.length
        root.lastCategoryBaseLabels = base.map(function(item) { return { index: item.index, text: item.text } })
        root.lastAxisTextBaselines = []
        root.lastDrawnAxisLabels = root.showXAxis ? result.map(function(item) { return item.text }) : []
        root.lastCategoryLabels = result.map(function(item) { return { index: item.index, text: item.text, x: item.x, w: measure(item.text) } })
        return result
    }
    function highlightedValue(label) {
        const values = root.stackRows(root.highlightSeries || [])
        for (let i = 0; i < values.length; ++i) {
            if (String(values[i].label) === String(label))
                return Number(values[i].value) || 0
        }
        return null
    }
    function highlightedLineValue(label) {
        const values = root.highlightLineSeries || []
        for (let i = 0; i < values.length; ++i) {
            if (String(values[i].label) === String(label))
                return Number(values[i].value) || 0
        }
        return null
    }
    function mapLayout(points, canvasWidth, canvasHeight) {
        const plotLeft = 16
        const plotTop = 9
        const plotWidth = Math.max(1, canvasWidth - 32)
        const plotHeight = Math.max(1, canvasHeight - 35)
        let minLatitude = 90
        let maxLatitude = -90
        let minLongitude = 180
        let maxLongitude = -180
        let maxSize = 0
        for (let i = 0; i < (points || []).length; ++i) {
            const point = points[i]
            const latitude = Number(point.latitude)
            const longitude = Number(point.longitude)
            if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) continue
            minLatitude = Math.min(minLatitude, latitude)
            maxLatitude = Math.max(maxLatitude, latitude)
            minLongitude = Math.min(minLongitude, longitude)
            maxLongitude = Math.max(maxLongitude, longitude)
            maxSize = Math.max(maxSize, Number(point.size) || 0)
        }
        if (maxLatitude < minLatitude || maxLongitude < minLongitude)
            return { points: [], plotLeft: plotLeft, plotTop: plotTop, plotWidth: plotWidth, plotHeight: plotHeight }
        const latitudePadding = Math.max(0.8, (maxLatitude - minLatitude) * 0.12)
        const longitudePadding = Math.max(0.8, (maxLongitude - minLongitude) * 0.12)
        minLatitude = Math.max(-90, minLatitude - latitudePadding)
        maxLatitude = Math.min(90, maxLatitude + latitudePadding)
        minLongitude = Math.max(-180, minLongitude - longitudePadding)
        maxLongitude = Math.min(180, maxLongitude + longitudePadding)
        if (maxLatitude <= minLatitude) { minLatitude = Math.max(-90, minLatitude - 0.5); maxLatitude = Math.min(90, maxLatitude + 0.5) }
        if (maxLongitude <= minLongitude) { minLongitude = Math.max(-180, minLongitude - 0.5); maxLongitude = Math.min(180, maxLongitude + 0.5) }
        const positioned = []
        for (let i = 0; i < (points || []).length; ++i) {
            const point = points[i]
            const latitude = Number(point.latitude)
            const longitude = Number(point.longitude)
            if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) continue
            positioned.push({
                id: String(point.id || ""),
                label: String(point.label || ""),
                group: String(point.group || ""),
                size: Number(point.size) || 0,
                x: plotLeft + (longitude - minLongitude) / Math.max(0.000001, maxLongitude - minLongitude) * plotWidth,
                y: plotTop + (maxLatitude - latitude) / Math.max(0.000001, maxLatitude - minLatitude) * plotHeight,
                radius: 4 + 8 * Math.sqrt(Math.max(0, Number(point.size) || 0) / (maxSize || 1)),
            })
        }
        return { points: positioned, plotLeft: plotLeft, plotTop: plotTop, plotWidth: plotWidth, plotHeight: plotHeight }
    }
    function shapeMapLayout(regions, canvasWidth, canvasHeight) {
        const plotLeft = 8
        const plotTop = 8
        const plotWidth = Math.max(1, canvasWidth - 16)
        const plotHeight = Math.max(1, canvasHeight - 16)
        let minX = Infinity
        let maxX = -Infinity
        let minY = Infinity
        let maxY = -Infinity
        for (let i = 0; i < (regions || []).length; ++i) {
            const polygons = regions[i].polygons || []
            for (let p = 0; p < polygons.length; ++p) {
                const rings = polygons[p] || []
                for (let r = 0; r < rings.length; ++r) {
                    const ring = rings[r] || []
                    for (let j = 0; j < ring.length; ++j) {
                        const x = Number(ring[j][0])
                        const y = Number(ring[j][1])
                        if (!Number.isFinite(x) || !Number.isFinite(y)) continue
                        minX = Math.min(minX, x); maxX = Math.max(maxX, x)
                        minY = Math.min(minY, y); maxY = Math.max(maxY, y)
                    }
                }
            }
        }
        if (!Number.isFinite(minX) || !Number.isFinite(minY))
            return { regions: [], plotLeft: plotLeft, plotTop: plotTop, plotWidth: plotWidth, plotHeight: plotHeight }
        const spanX = Math.max(0.000001, maxX - minX)
        const spanY = Math.max(0.000001, maxY - minY)
        const scale = Math.min(plotWidth / spanX, plotHeight / spanY)
        const drawnWidth = spanX * scale
        const drawnHeight = spanY * scale
        const offsetX = plotLeft + (plotWidth - drawnWidth) / 2
        const offsetY = plotTop + (plotHeight - drawnHeight) / 2
        const positioned = []
        for (let i = 0; i < (regions || []).length; ++i) {
            const region = regions[i]
            const polygons = []
            for (let p = 0; p < (region.polygons || []).length; ++p) {
                const rings = []
                for (let r = 0; r < region.polygons[p].length; ++r) {
                    const ring = []
                    for (let j = 0; j < region.polygons[p][r].length; ++j) {
                        const point = region.polygons[p][r][j]
                        ring.push([
                            offsetX + (Number(point[0]) - minX) * scale,
                            offsetY + (maxY - Number(point[1])) * scale,
                        ])
                    }
                    rings.push(ring)
                }
                polygons.push(rings)
            }
            positioned.push({
                id: String(region.id || ""), label: String(region.label || ""),
                filterValue: String(region.filter_value || ""), group: String(region.group || ""),
                value: Number(region.value), matched: Boolean(region.matched), polygons: polygons,
            })
        }
        return { regions: positioned, plotLeft: plotLeft, plotTop: plotTop, plotWidth: plotWidth, plotHeight: plotHeight }
    }
    function pointInRing(x, y, ring) {
        let inside = false
        for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
            const xi = Number(ring[i][0]), yi = Number(ring[i][1])
            const xj = Number(ring[j][0]), yj = Number(ring[j][1])
            const crosses = ((yi > y) !== (yj > y))
                    && (x < (xj - xi) * (y - yi) / ((yj - yi) || 0.000001) + xi)
            if (crosses) inside = !inside
        }
        return inside
    }
    function pointInRegion(x, y, region) {
        const polygons = region.polygons || []
        for (let p = 0; p < polygons.length; ++p) {
            let inside = false
            const rings = polygons[p] || []
            for (let r = 0; r < rings.length; ++r) {
                if (root.pointInRing(x, y, rings[r])) inside = !inside
            }
            if (inside) return true
        }
        return false
    }
    function shapeColor(value, minimum, maximum) {
        const ratio = maximum <= minimum ? 0.55 : Math.max(0, Math.min(1, (value - minimum) / (maximum - minimum)))
        const from = [218, 238, 234]
        const to = [16, 124, 113]
        const color = from.map(function(start, index) { return Math.round(start + (to[index] - start) * ratio) })
        return "rgb(" + color[0] + "," + color[1] + "," + color[2] + ")"
    }
    function isStacked() {
        return root.chartType === "stackedBar" || root.chartType === "stackedColumn"
                || root.chartType === "bar100" || root.chartType === "column100"
                || root.chartType === "stackedArea" || root.chartType === "area100"
                || (root.chartType === "lineStackedColumn" && (root.series || []).length > 0 && Boolean((root.series[0] || {}).segments))
    }
    function isHundredPercent() {
        return root.chartType === "bar100" || root.chartType === "column100"
                || root.chartType === "area100"
    }
    function isStackedArea() {
        return root.chartType === "stackedArea" || root.chartType === "area100"
    }
    function hasMultiSeriesLegend() {
        return root.isStacked() || root.chartType === "ribbon" || root.isClusteredLegend() || root.isSegmentedFunnel()
            || root.isClusteredColumnLine() || root.isSegmentedWaterfallOrTreemap() || root.isMeasureTiles()
    }
    // OI-248: a funnel or treemap of several measures and no axis: one tier / tile per measure, the legend names them
    function isMeasureTiles() {
        return (root.chartType === "funnel" || root.chartType === "treemap") && (root.series || []).length > 0
                && Boolean((root.series[0] || {}).measure)
    }
    // UX7.4: a waterfall with a Breakdown field and a treemap with a Legend field carry one segment per breakdown / legend value
    function isSegmentedWaterfallOrTreemap() {
        return (root.chartType === "waterfall" || root.chartType === "treemap") && (root.series || []).length > 0
                && Boolean((root.series[0] || {}).segments)
    }
    // UX2.1: column, bar, line and area charts split by the Legend well: one series per legend value
    function isClusteredLegend() {
        return (root.chartType === "column" || root.chartType === "bar" || root.chartType === "line"
                || root.chartType === "area") && (root.series || []).length > 0
                && Boolean((root.series[0] || {}).segments)
    }
    // UX3.4: a line and clustered column chart with a Column legend: one column per legend value in each category
    function isClusteredColumnLine() {
        return root.chartType === "lineClusteredColumn" && (root.series || []).length > 0
                && Boolean((root.series[0] || {}).segments)
    }
    // UX2.1: a funnel tier is split left to right into one band per legend value, by the value's share of the tier
    function isSegmentedFunnel() {
        return root.chartType === "funnel" && (root.series || []).length > 0
                && Boolean((root.series[0] || {}).segments)
    }
    // OI-449: a tier's name and total cross the bands of a split tier, so each part takes the ink of the band under it:
    // the text is drawn once per band, clipped to that band's slanted edges. One band (or none) draws it once, unclipped.
    function fillTierText(ctx, text, x, y, tier, pieces, total, alpha) {
        const bands = []
        let cumulative = 0
        for (let j = 0; j < pieces.length; ++j) {
            const from = cumulative
            cumulative += Math.max(0, Number(pieces[j].value) || 0)
            if (total > 0 && cumulative > from)
                bands.push({ colour: root.pieColor(j), from: from / total, to: cumulative / total })
        }
        if (bands.length < 2) {
            ctx.fillStyle = root.inkOn(bands.length ? bands[0].colour : root.pieColor(0), alpha)
            ctx.fillText(text, x, y)
            return
        }
        const over = 8  // the edges run on above and below a tier lower than its text
        const slope = (tier.bottomWidth - tier.topWidth) / tier.height
        const upper = tier.topWidth - slope * over
        const lower = tier.bottomWidth + slope * over
        const edge = function(width, share) { return tier.centre + width * (share - 0.5) }
        // OI-510: the white line between two bands stops where the text crosses it (white letters would vanish in it)
        const half = ctx.measureText(text).width / 2 + 1
        const from = Math.round(Math.max(tier.top, y - 6))
        const to = Math.round(Math.min(tier.top + tier.height, y + 6))
        for (let k = 1; k < bands.length; ++k) {
            const lineAt = function(at) { return edge(tier.topWidth + slope * (at - tier.top), bands[k].from) }
            if (Math.abs(lineAt(y) - x) >= half)
                continue
            // the patch follows the line's slant: a strip on each side of it in that side's band colour
            for (const side of [{ colour: bands[k - 1].colour, at: -1 }, { colour: bands[k].colour, at: 0 }]) {
                ctx.save()
                ctx.beginPath()
                ctx.moveTo(lineAt(from) + side.at, from)
                ctx.lineTo(lineAt(from) + side.at + 1, from)
                ctx.lineTo(lineAt(to) + side.at + 1, to)
                ctx.lineTo(lineAt(to) + side.at, to)
                ctx.closePath()
                if (ctx.globalAlpha < 1) {  // a greyed tier: keep the same colour as its band
                    const alphaNow = ctx.globalAlpha
                    ctx.globalAlpha = 1
                    ctx.fillStyle = "#ffffff"
                    ctx.fill()
                    ctx.globalAlpha = alphaNow
                }
                ctx.fillStyle = side.colour
                ctx.fill()
                ctx.restore()
            }
        }
        for (let k = 0; k < bands.length; ++k) {
            const first = k === 0
            const last = k === bands.length - 1
            ctx.save()
            ctx.beginPath()
            ctx.moveTo(first ? 0 : edge(upper, bands[k].from), tier.top - over)
            ctx.lineTo(last ? tier.centre * 2 + tier.topWidth : edge(upper, bands[k].to), tier.top - over)
            ctx.lineTo(last ? tier.centre * 2 + tier.topWidth : edge(lower, bands[k].to), tier.top + tier.height + over)
            ctx.lineTo(first ? 0 : edge(lower, bands[k].from), tier.top + tier.height + over)
            ctx.closePath()
            ctx.clip()
            ctx.fillStyle = root.inkOn(bands[k].colour, alpha)
            ctx.fillText(text, x, y)
            ctx.restore()
        }
    }
    function drawFunnelBands(ctx, pieces, total, padLeft, plotW, topWidth, bottomWidth, top, segmentHeight) {
        const leftTop = padLeft + (plotW - topWidth) / 2
        const leftBottom = padLeft + (plotW - bottomWidth) / 2
        let cumulative = 0
        for (let j = 0; j < pieces.length; ++j) {
            const from = total > 0 ? cumulative / total : 0
            cumulative += Math.max(0, Number(pieces[j].value) || 0)
            const to = total > 0 ? cumulative / total : 0
            if (to <= from)
                continue
            ctx.beginPath()
            ctx.moveTo(leftTop + topWidth * from, top)
            ctx.lineTo(leftTop + topWidth * to, top)
            ctx.lineTo(leftBottom + bottomWidth * to, top + segmentHeight)
            ctx.lineTo(leftBottom + bottomWidth * from, top + segmentHeight)
            ctx.closePath()
            ctx.fillStyle = root.pieColor(j)
            ctx.fill()
            root.noteMark(topWidth * (to - from), segmentHeight)
            ctx.strokeStyle = "#ffffff"
            ctx.lineWidth = 1.5
            ctx.stroke()
            if (root.showDataLabels) {
                // UX3.4: the band's own number in its band (lower half), when it fits; the tier name stays in the upper half
                const bandText = root.noteLabel(root.labelFor(Number(pieces[j].value) || 0, pieces[j]))
                const bandWidth = ((topWidth + bottomWidth) / 2) * (to - from)
                ctx.font = "10px sans-serif"
                if (segmentHeight >= 28 && ctx.measureText(bandText).width + 6 <= bandWidth) {
                    const centreX = (leftTop + leftBottom) / 2 + ((topWidth + bottomWidth) / 2) * (from + to) / 2
                    ctx.fillStyle = root.inkOn(root.pieColor(j))
                    ctx.textAlign = "center"
                    ctx.textBaseline = "middle"
                    ctx.fillText(bandText, centreX, top + segmentHeight * 0.74)
                }
            }
        }
    }
    // UX2.1: bars side by side in each category (column, bar), a line per legend value, an area per legend value drawn
    // over each other. An empty slot (no rows for that category and legend value) is no bar and breaks a line.
    function drawClustered(ctx, width, height, padLeft, padTop, plotW, plotH, zeroFrac, maxValue, hasHighlights) {
        const values = root.series || []
        const count = (values[0].segments || []).length
        const isBar = root.chartType === "bar"
        const xs = values.map(function(value, i) { return padLeft + plotW * (i + 0.5) / values.length })
        root.drawStackLegend(ctx, width, values, isBar ? 38 + root.axisTitleLeftPad : padLeft)
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "top"
        if (root.chartType === "column") {
            const step = plotW / values.length
            const groupW = Math.max(5, step * 0.7)
            const subW = groupW / count
            const barBaseY = padTop + plotH - plotH * zeroFrac
            const showLabel = []
            const columnLabels = root.layoutCategoryAxisLabels(ctx, values, xs, plotW, width)
            for (let k = 0; k < columnLabels.length; ++k)
                showLabel[columnLabels[k].index] = columnLabels[k]
            for (let i = 0; i < values.length; ++i) {
                const segments = values[i].segments || []
                const barW = Math.max(2, subW - 2)
                for (let j = 0; j < segments.length; ++j) {
                    const v = Number(segments[j].value) || 0
                    const barH = plotH * v / maxValue
                    const x = padLeft + i * step + (step - groupW) / 2 + j * subW + (subW - barW) / 2
                    const top = Math.min(barBaseY, barBaseY - barH)
                    if (!segments[j].empty) {
                        ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                        ctx.fillRect(x, top, barW, Math.abs(barH))
                        root.noteMark(barW, barH)
                        const selectedValue = root.highlightedSegmentValue(values[i].label, segments[j].label)
                        if (selectedValue !== null) {
                            const highlightH = plotH * Math.min(Math.max(0, selectedValue), v) / maxValue
                            ctx.fillStyle = root.pieColor(j)
                            ctx.fillRect(x, Math.min(barBaseY, barBaseY - highlightH), barW, Math.abs(highlightH))
                        }
                        root.markPickedRect(ctx, values[i].label, x, top, barW, Math.abs(barH))
                    }
                    if (root.showDataLabels && !segments[j].empty) {
                        ctx.fillStyle = root.dataLabelColor
                        ctx.textBaseline = "bottom"
                        root.drawValueLabel(ctx, root.labelFor(v, segments[j]), x + barW / 2, Math.max(10, top - 3))
                        ctx.textBaseline = "top"
                    }
                }
                if (root.showXAxis && showLabel[i]) {
                    ctx.fillStyle = "#647382"
                    root.drawAxisText(ctx, showLabel[i].text, showLabel[i].x, padTop + plotH + 5)
                }
            }
        } else if (isBar) {
            const step = plotH / values.length
            const groupH = Math.max(5, step * 0.7)
            const subH = groupH / count
            const barBaseX = padLeft + plotW * zeroFrac
            const labelStride = Math.max(1, Math.ceil(12 / step))
            const sideDrawn = []
            for (let i = 0; i < values.length; ++i) {
                const segments = values[i].segments || []
                const barH = Math.max(2, subH - 2)
                for (let j = 0; j < segments.length; ++j) {
                    const v = Number(segments[j].value) || 0
                    const barW = plotW * v / maxValue
                    const y = padTop + i * step + (step - groupH) / 2 + j * subH + (subH - barH) / 2
                    if (!segments[j].empty) {
                        ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                        ctx.fillRect(Math.min(barBaseX, barBaseX + barW), y, Math.abs(barW), barH)
                        root.noteMark(barW, barH)
                        const selectedValue = root.highlightedSegmentValue(values[i].label, segments[j].label)
                        if (selectedValue !== null) {
                            const highlightW = plotW * Math.min(Math.max(0, selectedValue), v) / maxValue
                            ctx.fillStyle = root.pieColor(j)
                            ctx.fillRect(Math.min(barBaseX, barBaseX + highlightW), y, Math.abs(highlightW), barH)
                        }
                        root.markPickedRect(ctx, values[i].label, barBaseX, y, barW, barH)
                    }
                    if (root.showDataLabels && !segments[j].empty) {
                        const labelText = root.noteLabel(root.labelFor(v, segments[j]))
                        const labelX = barBaseX + Math.max(0, barW) + 4
                        if (labelX + root.barLabelWidth(labelText) <= width - 2) {
                            ctx.fillStyle = root.dataLabelColor
                            ctx.textAlign = "left"
                            ctx.textBaseline = "middle"
                            ctx.fillText(labelText, labelX, y + barH / 2)
                            ctx.textAlign = "center"
                        }
                    }
                }
                if (root.showYAxis && i % labelStride === 0) {
                    const sideText = root.sideLabelText(values[i].label, padLeft)
                    ctx.textAlign = "right"
                    ctx.textBaseline = "middle"
                    ctx.fillStyle = "#647382"
                    ctx.fillText(sideText, padLeft - 5, padTop + i * step + step / 2, padLeft - 8 - root.axisTitleLeftPad)
                    if (sideText !== "")
                        sideDrawn.push(sideText)
                    ctx.textAlign = "center"
                }
            }
            root.lastDrawnAxisLabels = sideDrawn
        } else if (root.chartType === "line") {
            for (let j = 0; j < count; ++j) {
                ctx.strokeStyle = hasHighlights ? "#b8c2cc" : root.pieColor(j)
                ctx.lineWidth = 2
                ctx.beginPath()
                let open = false
                let previousY = 0
                for (let i = 0; i < values.length; ++i) {
                    const segment = (values[i].segments || [])[j]
                    if (segment.empty) {
                        open = false
                        continue
                    }
                    const y = padTop + plotH - plotH * (zeroFrac + (Number(segment.value) || 0) / maxValue)
                    if (open) ctx.lineTo(xs[i], y); else ctx.moveTo(xs[i], y)
                    if (open) root.noteLine(xs[i - 1], previousY, xs[i], y, ctx.lineWidth)
                    previousY = y
                    open = true
                }
                ctx.stroke()
                for (let i = 0; i < values.length; ++i) {
                    const segment = (values[i].segments || [])[j]
                    if (segment.empty)
                        continue
                    const v = Number(segment.value) || 0
                    const y = padTop + plotH - plotH * (zeroFrac + v / maxValue)
                    ctx.fillStyle = hasHighlights ? "#b8c2cc" : root.pieColor(j)
                    if (plotW / Math.max(1, values.length) >= root.lineMarkerMinStep) {
                        ctx.beginPath(); ctx.arc(xs[i], y, 3, 0, Math.PI * 2); ctx.fill()
                        root.lastLineMarkerCount += 1
                        root.noteDot(xs[i], y, 3)
                    }
                    root.markPickedPoint(ctx, values[i].label, xs[i], y)
                    if (root.showDataLabels) {
                        ctx.fillStyle = root.dataLabelColor
                        ctx.textBaseline = "bottom"
                        root.drawValueLabel(ctx, root.labelFor(v, segment), xs[i], Math.max(10, y - 5))
                        ctx.textBaseline = "top"
                    }
                }
            }
            root.drawClusteredXAxis(ctx, values, xs, plotW, width, padTop + plotH + 5)
        } else {
            const baseY = padTop + plotH - plotH * zeroFrac
            const areas = []
            for (let j = 0; j < count; ++j) {
                const points = []
                let peak = 0
                for (let i = 0; i < values.length; ++i) {
                    const segment = (values[i].segments || [])[j]
                    peak = Math.max(peak, Number(segment.value) || 0)
                    points.push({ x: xs[i], y: padTop + plotH - plotH * (zeroFrac + (Number(segment.value) || 0) / maxValue) })
                }
                areas.push({ j: j, points: points, peak: peak })
            }
            // UX2.1: opaque fills in the legend colours (translucent overlaps made colours with no legend swatch),
            // the largest area first so smaller ones stay visible; every outline is drawn last, on top of all fills
            areas.sort(function(left, right) { return right.peak - left.peak || left.j - right.j })
            for (let k = 0; k < areas.length; ++k) {
                const points = areas[k].points
                ctx.beginPath()
                ctx.moveTo(points[0].x, baseY)
                for (let i = 0; i < points.length; ++i)
                    ctx.lineTo(points[i].x, points[i].y)
                ctx.lineTo(points[points.length - 1].x, baseY)
                ctx.closePath()
                ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(areas[k].j)
                ctx.globalAlpha = hasHighlights ? 0.8 : 1
                ctx.fill()
                root.noteBand(areas[k].points, null, baseY)
                ctx.globalAlpha = 1
            }
            for (let k = 0; k < areas.length; ++k) {
                const points = areas[k].points
                ctx.beginPath()
                ctx.moveTo(points[0].x, points[0].y)
                for (let i = 1; i < points.length; ++i)
                    ctx.lineTo(points[i].x, points[i].y)
                ctx.strokeStyle = hasHighlights ? "#b8c2cc" : root.pieColor(areas[k].j)
                ctx.lineWidth = 2
                ctx.stroke()
            }
            for (let k = 0; k < areas.length; ++k)
                for (let i = 0; i < values.length; ++i)
                    root.markPickedPoint(ctx, values[i].label, areas[k].points[i].x, areas[k].points[i].y)
            root.drawClusteredXAxis(ctx, values, xs, plotW, width, padTop + plotH + 5)
        }
    }
    function drawClusteredXAxis(ctx, values, xs, plotW, width, y) {
        if (!root.showXAxis)
            return
        const bottomLabels = root.layoutCategoryAxisLabels(ctx, values, xs, plotW, width)
        ctx.fillStyle = "#647382"
        for (let k = 0; k < bottomLabels.length; ++k)
            root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, y)
    }
    function noteLegend(text, colour) {  // UX3.4: records one drawn legend item
        root.legendEntries = root.legendEntries.concat([{ text: String(text), colour: String(colour) }])
    }
    // OI-166: a ribbon or stacked area of one series (a measure, or a value without Legend) has no segments: each row is its
    // own one segment, so it draws as a stack of one.
    function stackRows(rows) {
        if (["ribbon", "stackedArea", "area100"].indexOf(root.chartType) < 0 || !rows.length || rows[0].segments)
            return rows
        return rows.map(function(row) {
            return Object.assign({}, row, { segments: [Object.assign({}, row, { label: "" })] })
        })
    }

    function drawStackLegend(ctx, canvasWidth, values, padLeft) {
        const segments = root.isMeasureTiles() ? values : values.length ? (values[0].segments || []) : []
        if (!root.showLegend || !segments.length || (segments.length === 1 && segments[0].label === ""))
            return
        ctx.font = "10px sans-serif"
        ctx.textAlign = "left"
        ctx.textBaseline = "middle"
        let legendX = padLeft
        let legendY = 11
        for (let i = 0; i < segments.length; ++i) {
            const label = root.categoryText(segments[i].label)
            const available = Math.max(12, canvasWidth - legendX - 18)
            let textWidth = Math.min(ctx.measureText(label).width, 74)
            if (textWidth + 19 > available) {
                if (legendY < 23) {
                    legendY = 23
                    legendX = padLeft
                } else {
                    ctx.fillStyle = "#647382"
                    ctx.fillText("…", legendX, legendY, Math.max(8, canvasWidth - legendX - 3))
                    break
                }
            }
            const maxWidth = Math.max(1, Math.min(74, canvasWidth - legendX - 19))
            textWidth = Math.min(textWidth, maxWidth)
            ctx.fillStyle = root.pieColor(i)
            ctx.fillRect(legendX, legendY - 4, 8, 8)
            root.lastLegendBottom = legendY + 5
            root.noteLegend(label, root.pieColor(i))
            ctx.fillStyle = "#647382"
            ctx.fillText(label, legendX + 12, legendY, maxWidth)
            legendX += textWidth + 25
        }
        if ((root.chartType === "lineStackedColumn" || root.chartType === "lineClusteredColumn")
                && (root.lineSeries || []).length > 0) {
            const lineLabel = root.lineSeriesLabel || "Line"
            const available = Math.max(12, canvasWidth - legendX - 18)
            let textWidth = Math.min(ctx.measureText(lineLabel).width, 74)
            if (textWidth + 19 > available) {
                if (legendY < 23) {
                    legendY = 23
                    legendX = padLeft
                } else {
                    ctx.fillStyle = "#647382"
                    ctx.fillText("…", legendX, legendY, Math.max(8, canvasWidth - legendX - 3))
                    return
                }
            }
            const maxWidth = Math.max(1, Math.min(74, canvasWidth - legendX - 19))
            textWidth = Math.min(textWidth, maxWidth)
            ctx.fillStyle = "#C65911"
            ctx.fillRect(legendX, legendY - 1, 9, 2)
            root.noteLegend(lineLabel, "#C65911")
            ctx.fillStyle = "#647382"
            ctx.fillText(lineLabel, legendX + 13, legendY, maxWidth)
        }
    }
    // UX8.4 (OI-062): `text` cut with "…" so it fits `maxWidth` in the context's current font; "" when not even
    // three characters (and the "…") fit.
    function elideCanvasText(ctx, text, maxWidth) {
        if (ctx.measureText(text).width <= maxWidth)
            return text
        for (let count = text.length - 1; count >= 3; --count) {
            const cut = text.slice(0, count) + "\u2026"
            if (ctx.measureText(cut).width <= maxWidth)
                return cut
        }
        return ""
    }

    function treemapLayout(values, x, y, width, height) {
        const items = []
        const segmented = (values || []).length > 0 && Boolean((values[0] || {}).segments)
        for (let i = 0; i < (values || []).length; ++i) {
            const value = Math.max(0, Number(values[i].value) || 0)
            if (value > 0)
                items.push({ label: String(values[i].label || ""), value: value, text: values[i].text, row: values[i],
                             colourIndex: values[i].measure ? i : undefined })  // OI-248: a measure keeps its legend colour
        }
        items.sort(function(left, right) {
            return right.value - left.value || left.label.localeCompare(right.label)
        })
        const tiles = []
        let sink = null  // UX7.4: set while one category group's legend pieces are laid out inside the group's rectangle
        function layout(group, left, top, groupWidth, groupHeight) {
            if (!group.length || groupWidth <= 0 || groupHeight <= 0)
                return
            if (group.length === 1 && segmented && sink === null) {
                // UX7.4: with a Legend field the category is a group: one tile per legend value, coloured by the legend value
                const pieces = group[0].row.segments || []
                const inner = []
                for (let j = 0; j < pieces.length; ++j) {
                    const pieceValue = Math.max(0, Number(pieces[j].value) || 0)
                    if (pieceValue > 0)
                        inner.push({ label: group[0].label, legend: String(pieces[j].label || ""), colourIndex: j,
                                     value: pieceValue, text: pieces[j].text })
                }
                inner.sort(function(left, right) { return right.value - left.value || left.colourIndex - right.colourIndex })
                sink = { left: left, top: top, width: groupWidth, height: groupHeight }
                layout(inner, left, top, groupWidth, groupHeight)
                sink = null
                return
            }
            if (group.length === 1) {
                tiles.push({
                    label: group[0].label,
                    legend: group[0].legend,
                    colourIndex: group[0].colourIndex,
                    group: sink,
                    value: group[0].value,
                    text: group[0].text,
                    x: left,
                    y: top,
                    width: groupWidth,
                    height: groupHeight,
                })
                return
            }
            const total = group.reduce(function(sum, item) { return sum + item.value }, 0)
            let splitIndex = 1
            let leading = group[0].value
            let bestDistance = Math.abs(total / 2 - leading)
            let candidateTotal = leading
            for (let i = 2; i < group.length; ++i) {
                candidateTotal += group[i - 1].value
                const distance = Math.abs(total / 2 - candidateTotal)
                if (distance < bestDistance) {
                    bestDistance = distance
                    leading = candidateTotal
                    splitIndex = i
                }
            }
            const first = group.slice(0, splitIndex)
            const second = group.slice(splitIndex)
            const fraction = leading / total
            if (groupWidth >= groupHeight) {
                const firstWidth = groupWidth * fraction
                layout(first, left, top, firstWidth, groupHeight)
                layout(second, left + firstWidth, top, groupWidth - firstWidth, groupHeight)
            } else {
                const firstHeight = groupHeight * fraction
                layout(first, left, top, groupWidth, firstHeight)
                layout(second, left, top + firstHeight, groupWidth, groupHeight - firstHeight)
            }
        }
        layout(items, x, y, width, height)
        return tiles
    }
    function highlightedSegmentValue(category, segmentLabel) {
        const values = root.stackRows(root.highlightSeries || [])
        for (let i = 0; i < values.length; ++i) {
            if (String(values[i].label) !== String(category))
                continue
            const segments = values[i].segments || []
            for (let j = 0; j < segments.length; ++j) {
                if (String(segments[j].label) === String(segmentLabel))
                    return Number(segments[j].value) || 0
            }
        }
        return null
    }
    // VALUE1: a plain chart value label as the table and card show it (controller _format_report_number): integers
    // with no decimals, other numbers with exactly 2 decimals (half-even on the decimal digits), en-US separators.
    // n is rounded to 15 significant digits first, so a sum such as 0.30000000000000004 reads 0.30. Never "-0".
    // Non-finite values and abs >= 1e21 keep String(value). QML ignores toLocaleString options, so the text is built here.
    function valueLabel(value) {
        return root.valueLabelAt(value, 2)
    }
    // VALUE1 fix: the same label with a given number of decimals (2 for data labels; scatter ticks may need more).
    function valueLabelAt(value, decimals) {
        const number = Number(value)
        if (!isFinite(number) || Math.abs(number) >= 1e21)
            return String(value)
        const n = Number(number.toPrecision(15))
        if (n === 0)
            return "0"
        const digits = String(Math.abs(n))  // plain digits: an exponent appears only below 1e-6 (tiny values)
        let text
        if (Number.isInteger(n)) {
            text = root.groupThousands(digits)
        } else {
            const fixed = root.roundHalfEvenDecimals(digits, decimals)
            const dot = fixed.indexOf(".")
            text = dot < 0 ? root.groupThousands(fixed) : root.groupThousands(fixed.slice(0, dot)) + fixed.slice(dot)
        }
        const isZero = !/[1-9]/.test(text)
        return n < 0 && !isZero ? "-" + text : text
    }
    // VALUE1 fix: positive text of a tiny value in exponent form (1.5e-7) as plain decimal digits ("0.00000015").
    function plainDigits(digits) {
        const match = /^(\d+)(?:\.(\d+))?e-(\d+)$/.exec(digits)
        if (!match)
            return digits
        const significand = match[1] + (match[2] || "")  // one non-zero digit before the point: k - 1 zeros, then the digits
        return "0." + "0".repeat(Number(match[3]) - 1) + significand
    }
    // VALUE1 fix: positive plain decimal text rounded to the given decimals, half-even on its digits.
    function roundHalfEvenDecimals(digits, decimals) {
        const plain = root.plainDigits(digits)
        const dot = plain.indexOf(".")
        const whole = dot < 0 ? plain : plain.slice(0, dot)
        const fraction = dot < 0 ? "" : plain.slice(dot + 1)
        let kept = whole + (fraction + "0".repeat(decimals)).slice(0, decimals)
        const rest = fraction.slice(decimals)
        let up = false
        if (rest.length > 0) {
            const first = rest.charAt(0)
            if (first > "5")
                up = true
            else if (first === "5")
                up = /[1-9]/.test(rest.slice(1)) || Number(kept.charAt(kept.length - 1)) % 2 === 1
        }
        if (up)
            kept = root.incrementDigits(kept)
        if (decimals === 0)
            return kept
        return kept.slice(0, kept.length - decimals) + "." + kept.slice(kept.length - decimals)
    }
    // VALUE1: decimal digit text plus one ("099" becomes "100", "999" becomes "1000").
    function incrementDigits(text) {
        const chars = text.split("")
        for (let i = chars.length - 1; i >= 0; --i) {
            if (chars[i] !== "9") {
                chars[i] = String(Number(chars[i]) + 1)
                return chars.join("")
            }
            chars[i] = "0"
        }
        return "1" + chars.join("")
    }
    // VALUE1: en-US thousands separators for plain whole digits.
    function groupThousands(whole) {
        let out = ""
        for (let i = whole.length; i > 0; i -= 3)
            out = whole.slice(Math.max(0, i - 3), i) + (out === "" ? "" : "," + out)
        return out
    }
    // SHARE1: a 100% share label rounded to the given decimals, trailing zeros removed, then "%". Never "-0%".
    // The text is built from the rounded number: QML ignores the options of toLocaleString.
    function shareLabelAt(share, decimals) {
        const number = Number(share)
        if (!isFinite(number))
            return String(share) + "%"
        const factor = Math.pow(10, decimals)
        let rounded = Math.sign(number) * Math.round(Math.abs(number) * factor) / factor
        if (rounded === 0)
            rounded = 0
        return String(rounded) + "%"
    }
    // SHARE1: a 100% share label with at most two decimals.
    function shareLabel(share) {
        return root.shareLabelAt(share, 2)
    }
    // SHARE1 fit: the share text with the most decimals (2, then 1, then 0) whose width is within maxWidth in the
    // font set on ctx. When none fits, the 0-decimal text, which the caller squeezes with fillText maxWidth as 875e91c did.
    function shareLabelFitting(ctx, share, maxWidth) {
        for (let decimals = 2; decimals >= 1; --decimals) {
            const text = root.shareLabelAt(share, decimals)
            if (ctx.measureText(text).width <= maxWidth)
                return text
        }
        return root.shareLabelAt(share, 0)
    }
    // SHARE1 full-width rule: the 0-decimal share is drawn only when it is no wider than the full segment plus 2 px
    // (1 px overhang per side; a digit is about 6 px). This Qt build ignores fillText maxWidth (no squeeze, no clip).
    function shareLabelFits(ctx, share, fullWidth) {
        const text = root.shareLabelAt(share, 0)
        const width = ctx.measureText(text).width
        root.lastShareSegments.push({ text: text, width: width, full: fullWidth })
        return width <= fullWidth + 2
    }
    // FMT2: the measure's number format (item.text) only when the number is that item's own value;
    // clamped or computed numbers keep the raw label.
    function labelFor(number, item) {
        if (item && item.text !== undefined && item.text !== null && Number(item.value) === number)
            return String(item.text)
        return valueLabel(number)
    }
    // OI-396 / OI-391: a label wider than its place is shortened to the axis's display units, the most decimals that fit;
    // "" = leave it out (also a formatted number, or a value the unit would write as zero). App's own look, Power BI not measured.
    function fittingLabel(ctx, text, number, item, unit, maxWidth) {
        if (ctx.measureText(text).width <= maxWidth)
            return text
        if (root.isFormattedItem(item) || unit.scale === 1)
            return ""
        for (let decimals = 2; decimals >= 0; --decimals) {
            const scaled = (Number(number) / unit.scale).toFixed(decimals)
            if (Number(scaled) === 0)
                return ""
            if (ctx.measureText(scaled + unit.suffix).width <= maxWidth)
                return scaled + unit.suffix
        }
        return ""
    }
    // one series only (no Legend): the chart reads as a plain column chart, so a label may stand past the column's end
    function isOneSeries(rows) {
        let name = null  // no Legend: the one segment of every category carries the same name (empty, or the measure's)
        return (rows || []).every(function(row) {
            const segments = row.segments || []
            if (!segments.length)
                return true
            if (segments.length > 1 || (name !== null && String(segments[0].label) !== name))
                return false
            name = String(segments[0].label)
            return true
        })
    }
    // a one-series label that does not fit inside its column is drawn past the end, side by side like a column chart's
    function drawEndLabel(ctx, text, x, top, bottom, negative) {
        ctx.fillStyle = root.dataLabelColor
        ctx.textBaseline = negative ? "top" : "bottom"
        root.drawValueLabel(ctx, text, x, negative ? bottom + 2 : Math.max(10, top - 2))
    }
    // OI-396: the label of one part of a stacked or 100 % column: inside when it fits (shortened if need be), past the end
    // for a one-series chart, else left out. value is the share of a 100 % chart, else the number.
    function stackColumnLabel(ctx, hundred, value, item, unit, x, y, w, h, step, oneSeries, canvasWidth, mark) {
        const cx = x + w / 2
        const text = hundred ? "" : root.labelFor(value, item)
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "middle"
        if (h >= 18) {
            if (hundred) {  // SHARE1: none when wider than the column
                if (root.shareLabelFits(ctx, value, w)) {
                    ctx.fillStyle = root.inkOn(mark)
                    ctx.fillText(root.noteLabel(root.shareLabelFitting(ctx, value, w - 3)), cx, y + h / 2, w - 3)
                    return
                }
            } else {
                const inside = root.fittingLabel(ctx, text, value, item, unit, w - (root.isFormattedItem(item) ? 3 : 0))
                if (inside !== "" && root.wholeLabelFits(ctx, inside, cx, w, canvasWidth)) {
                    ctx.fillStyle = root.inkOn(mark)
                    ctx.fillText(root.noteLabel(inside), cx, y + h / 2)
                    return
                }
            }
        }
        if (!oneSeries)
            return
        const end = hundred ? root.shareLabelFitting(ctx, value, step - 4) : root.fittingLabel(ctx, text, value, item, unit, step - 4)
        if (end !== "")
            root.drawEndLabel(ctx, end, cx, y, y + h, value < 0)
    }
    // one part of a stacked or 100 % bar: inside only, never shortened (OI-396 names column and ribbon charts, not bars)
    // OI-280: in a numbered bar panel the bars can be closer than a line of text; a label that would lie on
    // another one is left out
    function panelBarLabelClear(ctx, text, x, y) {
        return !root.panelKeys.length || root.claimText(ctx, text, x, y)
    }
    // OI-280: a numbered panel's bar lower than the 10 px text: its label takes a plate (OI-351), which also thins them
    function thinPanelBar(h) {
        return root.panelKeys.length > 0 && h < 10 && (root.chartType === "stackedBar" || root.chartType === "bar100")
    }
    property var pendingPlates: []  // drawn after every bar, so no later bar paints over a plate
    function drawPendingPlates(ctx) {
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "middle"
        for (const plate of root.pendingPlates)
            root.drawPlatedLabel(ctx, plate.text, plate.x, plate.y)
        root.pendingPlates = []
    }
    function stackBarLabel(ctx, hundred, value, item, x, y, w, h, canvasWidth, mark) {
        if (w < 26)
            return
        const cx = x + w / 2
        ctx.font = "10px sans-serif"
        ctx.textAlign = "center"
        ctx.textBaseline = "middle"
        if (hundred) {  // SHARE1: the most decimals that fit the bar, none when wider than it
            if (root.shareLabelFits(ctx, value, w)) {
                const share = root.shareLabelFitting(ctx, value, w - 4)
                if (root.thinPanelBar(h)) {
                    root.pendingPlates.push({ text: share, x: cx, y: y + h / 2 })
                    return
                }
                ctx.fillStyle = root.inkOn(mark)
                ctx.fillText(root.noteLabel(share), cx, y + h / 2, w - 4)
            }
            return
        }
        const text = root.labelFor(value, item)  // FMT2 whole-number rule: only when it fits the bar and the canvas
        if (root.wholeLabelFits(ctx, text, cx, w - (root.isFormattedItem(item) ? 4 : 0), canvasWidth)) {
            if (root.thinPanelBar(h)) {
                root.pendingPlates.push({ text: text, x: cx, y: y + h / 2 })
                return
            }
            ctx.fillStyle = root.inkOn(mark)
            ctx.fillText(root.noteLabel(text), cx, y + h / 2)
        }
    }
    // OI-412: a label inside a coloured mark takes white or the dark label colour, whichever reads better on that mark.
    // The dark colour is the label colour where it reaches 4.5:1 on the mark, else the app's near-black. alpha is the
    // mark's opacity over the white card (a greyed treemap tile).
    property var lastStackInks: []  // [{mark, ink}] of the last paint
    function inkOn(mark, alpha) {
        const full = Qt.darker(mark, 1.0)  // a colour from a string or a colour
        const a = alpha === undefined ? 1 : alpha
        const under = Qt.rgba(full.r * a + 1 - a, full.g * a + 1 - a, full.b * a + 1 - a, 1)
        const white = Qt.rgba(1, 1, 1, 1)
        const dark = root.contrastRatio(root.dataLabelColor, under) >= 4.5
                ? root.dataLabelColor : Qt.darker("#1b1a19", 1.0)
        const ink = root.contrastRatio(white, under) >= root.contrastRatio(dark, under) ? "#ffffff" : String(dark)
        root.lastStackInks.push({ mark: String(under), ink: ink })
        return ink
    }
    // the colour under a label's centre: the series colour, or the grey of a highlighted chart outside the highlight
    function colourUnder(colour, hasHighlights, hl, x, y) {
        if (!hasHighlights)
            return colour
        return hl && x >= hl.x && x <= hl.x + hl.w && y >= hl.y && y <= hl.y + hl.h ? colour : "#d4dce3"
    }
    // FMT2: records a value label as drawn; returns it so it can wrap the fillText argument.
    function noteLabel(text) {
        root.lastDrawnValueLabels.push(text)
        return text
    }
    // OI-325: the boxes of the value ticks and value labels already on this canvas; a label without room is left out
    property var labelBoxes: []
    property int lastGridLines: 0  // OI-348: value gridlines of the last paint
    property var lastMapLabels: []  // OI-345: [{text, left, right}] of the last paint
    property real lastPlotTop: -1  // OI-326: read by the drive snapshot
    property real lastLegendBottom: -1
    function claimText(ctx, text, x, y, fontPx) {
        const w = ctx.measureText(text).width
        const h = fontPx || 10
        const left = ctx.textAlign === "center" ? x - w / 2 : ctx.textAlign === "right" ? x - w : x
        const top = ctx.textBaseline === "bottom" ? y - h : ctx.textBaseline === "top" ? y : y - h / 2
        const box = { left: left, right: left + w, top: top, bottom: top + h }
        if (box.left < 0 || (ctx.canvas && box.right > ctx.canvas.width))
            return false
        for (let i = 0; i < root.labelBoxes.length; ++i) {
            const other = root.labelBoxes[i]
            if (box.left < other.right + 2 && other.left < box.right + 2 && box.top < other.bottom && other.top < box.bottom)
                return false
        }
        root.labelBoxes.push(box)
        return true
    }
    // a centred label near a side of the canvas is moved inward, not dropped
    function insideX(ctx, text, x) {
        const half = ctx.measureText(text).width / 2
        return ctx.textAlign === "center" && ctx.canvas ? Math.max(half, Math.min(x, ctx.canvas.width - half)) : x
    }
    function drawValueLabel(ctx, text, x, y, fontPx) {
        const at = root.insideX(ctx, text, x)
        if (!root.claimText(ctx, text, at, y, fontPx))
            return false
        ctx.fillText(root.noteLabel(text), at, y)
        return true
    }
    // OI-351: a label on a coloured area stands on its own plate, so it reads at 4.5:1 or more on every series colour
    property var lastLabelPlates: []  // [{text, ink, plate, x, y, w, h}] of the last paint
    function drawPlatedLabel(ctx, text, x, y) {
        const at = root.insideX(ctx, text, x)
        if (!root.claimText(ctx, text, at, y, 13))
            return
        const ink = String(root.dataLabelColor)
        const plate = root.contrastRatio(root.dataLabelColor, Qt.rgba(1, 1, 1, 1)) >= 4.5 ? "#ffffff" : "#1b1a19"
        const w = ctx.measureText(text).width + 2  // claimText keeps texts 2 px apart, so plates never overlap
        ctx.fillStyle = plate
        ctx.fillRect(at - w / 2, y - 6, w, 12)
        ctx.fillStyle = ink
        ctx.fillText(root.noteLabel(text), at, y)
        root.lastLabelPlates = root.lastLabelPlates.concat([{ text: text, ink: ink, plate: plate, x: at - w / 2, y: y - 6, w: w, h: 12 }])
    }
    // a combo's line label goes under its point when a column label holds the place above it
    function drawPointLabel(ctx, text, x, y) {
        if (!root.drawValueLabel(ctx, text, x, Math.max(10, y - 5)) && ctx.canvas && y + 15 < ctx.canvas.height - 20)
            root.drawValueLabel(ctx, text, x, y + 15)
    }
    // FMT2 clip fix: bar data labels are measured with the paint font; one padding function serves paint and click tests.
    TextMetrics { id: barLabelMetrics; font.family: "sans-serif"; font.pixelSize: 10 }
    function barLabelWidth(text) {
        barLabelMetrics.text = String(text)
        return barLabelMetrics.width
    }
    // VALUE1: scatter axis ticks are 9px text (paint font of the ticks).
    TextMetrics { id: tickLabelMetrics; font.family: "sans-serif"; font.pixelSize: 9 }
    function tickTextWidth(text) {
        tickLabelMetrics.text = String(text)
        return tickLabelMetrics.width
    }
    // VALUE1 fix: the five tick values of a scatter axis, the same formulas as the base layout.
    // Descending runs from the maximum down (the Y axis); otherwise from the minimum up (the X axis).
    function scatterTickValues(minimum, maximum, descending) {
        const values = []
        for (let tick = 0; tick <= 4; ++tick)
            values.push(descending ? maximum - (maximum - minimum) * tick / 4 : minimum + (maximum - minimum) * tick / 4)
        return values
    }
    // UX6.2 NEW-11: a scatter axis has five ticks (four equal parts) at round numbers: the part is 1, 2, 2.5, 5 or 10 times a power of ten
    // (Power BI's axis uses round steps; from docs, not measured), and the axis starts at 0 when no value is below 0. It begins at a
    // multiple of the part and is the smallest such range that holds every value.
    function scatterNiceRange(minimum, maximum) {
        const low = minimum >= 0 ? 0 : minimum
        const span = Math.max(maximum - low, 1e-12)
        let power = Math.pow(10, Math.floor(Math.log10(span / 4)) - 1)
        const fractions = [1, 2, 2.5, 5, 10]
        for (let guard = 0; guard < 40; ++guard) {
            for (let f = 0; f < fractions.length; ++f) {
                const part = fractions[f] * power
                const start = Math.floor(low / part + 1e-9) * part
                if (start + 4 * part >= maximum - 1e-9 * part)
                    return { min: Number(start.toPrecision(12)), max: Number((start + 4 * part).toPrecision(12)) }
            }
            power *= 10
        }
        return { min: minimum, max: maximum }
    }
    // VALUE1 fix: an axis whose ticks are all integers below 1000 keeps the base layout and drawing (base pixels).
    function isBaseTickAxis(values) {
        for (let i = 0; i < values.length; ++i) {
            if (!Number.isInteger(values[i]) || Math.abs(values[i]) >= 1000)
                return false
        }
        return true
    }
    // VALUE1 fix: texts of one axis's ticks. A base axis keeps valueLabel. Otherwise decimals grow from 2 up to 15
    // until two different tick values read differently (0.001 to 0.004 read 0.0010 to 0.0040, not 0.00 four times).
    function scatterTickTexts(values) {
        if (root.isBaseTickAxis(values)) {
            const base = []
            for (let i = 0; i < values.length; ++i)
                base.push(root.valueLabel(values[i]))
            return base
        }
        let texts = []
        for (let decimals = 2; decimals <= 15; ++decimals) {
            texts = []
            for (let i = 0; i < values.length; ++i)
                texts.push(root.valueLabelAt(values[i], decimals))
            if (root.tickTextsDistinct(values, texts))
                break
        }
        return texts
    }
    function tickTextsDistinct(values, texts) {
        for (let i = 0; i < texts.length; ++i) {
            for (let j = i + 1; j < texts.length; ++j) {
                if (values[i] !== values[j] && texts[i] === texts[j])
                    return false
            }
        }
        return true
    }
    // VALUE1 fix: a tick centre moved inside the canvas by the half text width (a tick at the edge is shifted, not dropped).
    function tickCentreInside(centre, text, canvasWidth) {
        const half = Math.min(root.tickTextWidth(text) / 2, canvasWidth / 2)
        return Math.min(Math.max(centre, half), canvasWidth - half)
    }
    // VALUE1 fix: the scatter X ticks drawn. Every tick is placed inside the canvas. The first and last ticks are always
    // kept; a middle tick is kept only when it clears the last kept tick before it by 4 px and the last tick by 4 px.
    function fittingTickIndexes(texts, centres, canvasWidth) {
        const count = texts.length
        if (count === 0)
            return []
        const lefts = []
        const rights = []
        for (let i = 0; i < count; ++i) {
            const centre = root.tickCentreInside(centres[i], texts[i], canvasWidth)
            const half = root.tickTextWidth(texts[i]) / 2
            lefts.push(centre - half)
            rights.push(centre + half)
        }
        const kept = [0]
        if (count === 1)
            return kept
        let lastRight = rights[0]
        for (let i = 1; i < count - 1; ++i) {
            if (lefts[i] >= lastRight + 4 && rights[i] + 4 <= lefts[count - 1]) {
                kept.push(i)
                lastRight = rights[i]
            }
        }
        kept.push(count - 1)
        return kept
    }
    function barPadLeft() {
        return (root.showYAxis ? 38 : 8) + root.axisTitleLeftPad
    }
    // AXIS2: side category labels (bar, stacked bar, 100% bar). Need = widest raw category label in the paint font,
    // rounded up, + 8 px gap + the axis title pad (the label draws in left - axis title pad - 8, so it can be whole).
    function sideLabelNeed() {
        const values = root.series || []
        let widest = 0
        for (let i = 0; i < values.length; ++i)
            widest = Math.max(widest, root.barLabelWidth(root.blankText(values[i].label)))
        return Math.ceil(widest) + 8 + root.axisTitleLeftPad
    }
    function isSideLabelType() {
        return root.chartType === "bar" || root.chartType === "stackedBar" || root.chartType === "bar100"
    }
    // AXIS2: label column left pad. Base first (38 / 8 plus axis title pad; stacked keeps 38), then the right pad
    // from that base (barPadRight is unchanged), then widen to the labels: never below base, never over 35% of the
    // width, and the plot keeps at least 40% of the width. A bar with the Y axis hidden draws no labels: base only.
    function sideBarPadLeft(canvasWidth) {
        return root.sideBarPadLeftWith(canvasWidth, root.barPadRight(root.series || [], canvasWidth))
    }
    // VALUE1 fix: the same left pad from a right pad the caller already computed (the paint asks barPadRight once).
    function sideBarPadLeftWith(canvasWidth, barRight) {
        const stacked = root.chartType !== "bar"
        const base = stacked ? 38 + root.axisTitleLeftPad : root.barPadLeft()
        if (!stacked && !root.showYAxis)
            return base
        const right = stacked ? 8 : barRight
        return Math.max(base, Math.min(root.sideLabelNeed(), 0.35 * canvasWidth, 0.6 * canvasWidth - right))
    }
    // AXIS2: the side label text as drawn: raw category text, fitted with a trailing ellipsis into the label width.
    // Called only for rows that are drawn (label stride), so sideFitCalls counts the drawn rows.
    function sideLabelText(text, left) {
        if (root.panelKeys.length)
            return ""  // OI-395: the numbered panel's key names the marks; a cut name would butt against the number
        root.sideFitCalls = root.sideFitCalls + 1
        const drawWidth = left - root.axisTitleLeftPad - 8
        const measure = function(text) { return root.barLabelWidth(text) }
        return root.fitText(root.blankText(text), drawWidth, measure)
    }
    // FMT2 whole-number rule: a formatted label is shown whole or not at all (Canvas maxWidth would squeeze it).
    function isFormattedItem(item) {
        return item !== undefined && item !== null && item.text !== undefined && item.text !== null
    }
    function wholeLabelFits(ctx, text, centreX, maxWidth, canvasWidth) {
        const labelWidth = ctx.measureText(text).width
        return labelWidth <= maxWidth && centreX - labelWidth / 2 >= 0 && centreX + labelWidth / 2 <= canvasWidth
    }
    // Width a centred funnel line may use: the trapezoid's narrower width at the top and bottom of 10px text,
    // less 2px each side. 0 when the segment is lower than the text.
    function funnelInnerWidth(topWidth, bottomWidth, segmentHeight) {
        const textHalf = 5
        if (segmentHeight < textHalf * 2)
            return 0
        const slope = (bottomWidth - topWidth) / segmentHeight
        const middle = (topWidth + bottomWidth) / 2
        return Math.max(0, middle - Math.abs(slope) * textHalf - 4)
    }
    function barPadBottom() {
        return (root.showXAxis ? 25 : 8) + root.axisTitleBottomPad
    }
    // CLICK1: the value-axis family (column, line, area, combo, bar) paints and hit-tests with these same paddings.
    function isValueAxisFamily() {
        return root.chartType === "column" || root.chartType === "line"
            || root.chartType === "area" || root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn"
            || root.chartType === "bar"
    }
    function paintPadLeft(canvasWidth) {
        return root.paintPadLeftWith(canvasWidth, root.barPadRight(root.series || [], canvasWidth))
    }
    // VALUE1 fix: paintPadLeft from a right pad the paint already computed (barPadRight runs once per paint).
    function paintPadLeftWith(canvasWidth, barRight) {
        if (root.isSideLabelType())  // OI-280: a keyed panel keeps a column left of the plot for its mark numbers
            return root.panelKeys.length && root.chartType !== "bar" ? 14 + root.axisTitleLeftPad
                : Math.max(root.panelKeys.length ? 14 + root.axisTitleLeftPad : 0, root.sideBarPadLeftWith(canvasWidth, barRight))  // AXIS2: bar and stacked bars share the click test's left
        return (root.chartType === "bar" ? (root.showYAxis ? 38 : 8)
            : (root.isValueAxisFamily() ? (root.hasLeftValueAxis ? 38 : 8) : 38)) + root.axisTitleLeftPad
    }
    // OI-280: a small-multiples panel too small for axis labels numbers its marks; the card writes the key under the panels
    property var panelKeys: []  // category labels in key order; [] on every other card
    property var panelKeyMarks: []  // [{number, x, y}] of the last paint
    function keyMarksOfPaint(plot) {
        const horizontal = ["bar", "stackedBar", "bar100"].indexOf(root.chartType) >= 0
        const found = []
        const seen = {}
        for (let i = 0; plot && i < root.clickMarks.length; ++i) {
            const mark = root.clickMarks[i]
            const at = root.panelKeys.indexOf(mark.label)
            if (at < 0 || seen[at])
                continue
            seen[at] = true
            found.push({ number: at + 1, x: horizontal ? plot.x - 7 : mark.x,
                         y: horizontal ? mark.y : plot.y + plot.h + 6 })
        }
        return root.thinnedKeyMarks(found, horizontal)
    }
    // OI-438: a number that would be drawn over the one before it is left out (9 px digits: 11 px high, 6 px a digit)
    function thinnedKeyMarks(marks, horizontal) {
        const kept = []
        let end = -Infinity
        for (const mark of marks.slice().sort(function(a, b) { return horizontal ? a.y - b.y : a.x - b.x })) {
            const at = horizontal ? mark.y : mark.x
            const size = horizontal ? 11 : 6 * String(mark.number).length + 1
            if (at - size / 2 >= end) {
                kept.push(mark)
                end = at + size / 2
            }
        }
        return kept
    }
    function paintPadBottom() {
        // OI-433: a numbered area panel writes numbers, not names, under its plot; the plot keeps the room for its labels
        if (root.panelKeys.length && root.isStackedArea())
            return 13 + root.axisTitleBottomPad
        return (root.isValueAxisFamily() && !root.showXAxis ? (root.panelKeys.length ? 13 : 8) : 25) + root.axisTitleBottomPad
    }
    // CLICK1: zero fraction and span of the value scale from its ticks; the bar paint and the bar click test share it.
    function zeroAndSpan(ticks) {
        const tickMin = ticks[0]
        const tickMax = ticks[ticks.length - 1]
        const span = tickMax - tickMin > 0 ? (tickMax - tickMin) : 1
        return { zeroFrac: -tickMin / span, span: span }
    }
    // CLICK1: a bar's painted rectangle along the value axis (x from the zero line, width); the bar click test uses it.
    function barRect(value, plotLeft, plotW, zeroFrac, maxValue) {
        const barW = plotW * value / maxValue
        const barBaseX = plotLeft + plotW * zeroFrac
        return { x: Math.min(barBaseX, barBaseX + barW), w: Math.abs(barW) }
    }
    // CLICK2: stacked and 100% charts with a negative number anywhere (segment, total or line value) use the signed
    // layout below for paint and click. With no negative number the old paint and click code runs unchanged.
    function signedStackTypes() {
        const type = root.chartType
        return type === "stackedBar" || type === "bar100" || type === "stackedColumn" || type === "column100"
                || type === "lineStackedColumn"
    }
    // UX3.3: the four stacked and 100% types that draw a value axis (stacked area has none)
    function stackedAxisType() {
        const type = root.chartType
        return type === "stackedBar" || type === "bar100" || type === "stackedColumn" || type === "column100"
    }
    // UX3.3: the largest stack of positive parts (top) and of negative parts (bottom) over all categories; a 100% part
    // is a share, so a 100% stack reaches 100.
    function stackedExtent(values) {
        const hundred = root.isHundredPercent()
        let top = 0
        let bottom = 0
        for (let i = 0; i < (values || []).length; ++i) {
            const category = root.signedParts(values[i], hundred)
            top = Math.max(top, category.pos)
            bottom = Math.min(bottom, category.neg)
        }
        return { top: top, bottom: bottom }
    }
    // UX3.3: nice value-axis ticks around [bottom, top]; a 100% chart labels them as percentages.
    function stackedAxis(top, bottom, hundred) {
        if (hundred) {  // shares add up to 100 up to rounding noise (100.00000000000001 would give a 125% tick)
            top = Math.min(100, Math.round(top * 1e6) / 1e6)
            bottom = Math.max(-100, Math.round(bottom * 1e6) / 1e6)
        }
        const ticks = root.niceTicks(Math.min(0, bottom), Math.max(0, top), 5)
        const unit = root.chooseAxisUnit(ticks)
        const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1
        const texts = ticks.map(function(tick) { return root.axisValueLabel(tick, unit, step) + (hundred ? "%" : "") })
        return { ticks: ticks, min: ticks[0], max: ticks[ticks.length - 1], texts: texts }
    }
    // UX3.4: the waterfall's bars (start and end of each delta, then one Total bar from zero) and its nice value axis;
    // the paint and the click test share it.
    function waterfallModel(values) {
        let running = 0
        let low = 0
        let high = 0
        const starts = []
        const ends = []
        for (let i = 0; i < (values || []).length; ++i) {
            starts.push(running)
            // UX7.4: a Breakdown step is drawn as one piece per breakdown value (positive pieces up from the step start, negative ones down); the axis reaches every piece end
            const pieces = values[i].segments || []
            let up = running
            let down = running
            for (let j = 0; j < pieces.length; ++j) {
                const pieceValue = Number(pieces[j].value) || 0
                if (pieceValue > 0) up += pieceValue; else down += pieceValue
            }
            low = Math.min(low, down)
            high = Math.max(high, up)
            running += Number(values[i].value) || 0
            ends.push(running)
            low = Math.min(low, running)
            high = Math.max(high, running)
        }
        starts.push(0)
        ends.push(running)
        return { starts: starts, ends: ends, total: running, axis: root.stackedAxis(high, low, false) }
    }
    // UX3.4: increase green, decrease red, total blue-grey (Power BI defaults, from docs)
    function waterfallColour(delta, isTotal) {
        return isTotal ? "#5B7C99" : (delta >= 0 ? "#3FA34D" : "#D64550")
    }
    function stackedScaleMax(values) {
        const extent = root.stackedExtent(values)
        return root.stackedAxis(extent.top, extent.bottom, root.isHundredPercent()).max
    }
    // UX3.3: gridlines at the ticks and the tick texts of a stacked column (left) or bar (bottom) chart.
    function drawStackedAxis(ctx, geom, axis, horizontal) {
        const span = axis.max - axis.min > 0 ? axis.max - axis.min : 1
        const posOf = function(tick) {
            return horizontal ? geom.padLeft + geom.plotW * (tick - axis.min) / span
                : geom.padTop + geom.plotH * (axis.max - tick) / span
        }
        if (root.showGridlines) {
            ctx.strokeStyle = "#e7ebef"
            ctx.lineWidth = 1
            for (let g = 0; g < axis.ticks.length; ++g) {
                const at = posOf(axis.ticks[g])
                ctx.beginPath()
                if (horizontal) { ctx.moveTo(at, geom.padTop); ctx.lineTo(at, geom.padTop + geom.plotH) }
                else { ctx.moveTo(geom.padLeft, at); ctx.lineTo(geom.padLeft + geom.plotW, at) }
                ctx.stroke()
                root.lastGridLines += 1
            }
        }
        if (horizontal ? !root.showXAxis : !root.showYAxis)
            return
        ctx.fillStyle = "#647382"
        ctx.font = "10px sans-serif"
        ctx.textAlign = horizontal ? "center" : "right"
        ctx.textBaseline = horizontal ? "top" : "middle"
        let lastRight = -Infinity
        for (let g = 0; g < axis.ticks.length; ++g) {
            const at = posOf(axis.ticks[g])
            const text = axis.texts[g]
            if (horizontal) {
                const half = ctx.measureText(text).width / 2
                // the last tick sits on the plot's right end: keep its text inside the card
                const centre = Math.min(at, geom.padLeft + geom.plotW + 8 - half - 2)
                if (centre - half < lastRight)
                    continue
                ctx.fillText(text, centre, geom.padTop + geom.plotH + 5)
                lastRight = centre + half
            } else {
                ctx.fillText(text, geom.padLeft - 6, at)
            }
            root.valueTickTexts = root.valueTickTexts.concat([text])
        }
    }
    function signedStackPath() {
        if (!root.signedStackTypes())
            return false
        const rows = root.series || []
        // UX3.3: rows without segments (a measure by category with no Legend) only the signed layout can draw
        if (root.stackedAxisType()) {
            for (let f = 0; f < rows.length; ++f) {
                if (!(rows[f].segments || []).length)
                    return true
            }
        }
        for (let i = 0; i < rows.length; ++i) {
            if (Number(rows[i].value) < 0)
                return true
            const segments = rows[i].segments || []
            for (let j = 0; j < segments.length; ++j) {
                if (Number(segments[j].value) < 0)
                    return true
            }
        }
        const lines = root.chartType === "lineStackedColumn" ? (root.lineSeries || []) : []
        for (let k = 0; k < lines.length; ++k) {
            if (Number(lines[k].value) < 0)
                return true
        }
        return false
    }
    // CLICK2: padding of the signed layout; the paint and the click test both call this.
    function signedStackGeom(canvasWidth, canvasHeight) {
        const padLeft = root.paintPadLeft(canvasWidth)
        const padTop = root.chartPadTop()
        const padBottom = root.paintPadBottom()
        return {
            horizontal: root.chartType === "stackedBar" || root.chartType === "bar100",
            padLeft: padLeft,
            padTop: padTop,
            plotW: Math.max(12, canvasWidth - padLeft - 8),
            plotH: Math.max(12, canvasHeight - padTop - padBottom)
        }
    }
    // CLICK2 / decision 8: a highlight covers its part from the zero side, as far as the part (at most its raw size),
    // and only when its sign matches the part. Returns {lo, hi} in scale units, or null.
    function signedHighlight(part, highlighted, unit) {
        if (highlighted === null || highlighted === undefined || !(highlighted * part.value > 0))
            return null
        const length = Math.min(Math.abs(highlighted) * unit, Math.abs(part.value))
        return part.value > 0 ? { lo: part.lo, hi: part.lo + length } : { lo: part.hi - length, hi: part.hi }
    }
    // CLICK2: the signed parts of one category. Positive parts stack up (right for bars) from zero and negative parts
    // down (left) from zero, each in series order. A 100% part is value / sum of absolute values of the category.
    function signedParts(row, hundred) {
        const segments = row.segments || []
        if (!segments.length) {
            const v = Number(row.value) || 0
            const parts = []
            if (v !== 0) {
                const part = { series: -1, raw: v, value: v, lo: Math.min(0, v), hi: Math.max(0, v), item: row }
                part.hl = root.signedHighlight(part, root.highlightedValue(row.label), 1)
                parts.push(part)
            }
            return { parts: parts, pos: Math.max(0, v), neg: Math.min(0, v) }
        }
        let absSum = 0
        for (let j = 0; j < segments.length; ++j)
            absSum += Math.abs(Number(segments[j].value) || 0)
        const unit = hundred ? 100 / (absSum || 1) : 1
        const parts = []
        let pos = 0
        let neg = 0
        for (let j = 0; j < segments.length; ++j) {
            const raw = Number(segments[j].value) || 0
            const v = raw * unit
            let part = null
            if (v > 0) {
                part = { series: j, raw: raw, value: v, lo: pos, hi: pos + v, item: segments[j] }
                pos += v
            } else if (v < 0) {
                part = { series: j, raw: raw, value: v, lo: neg + v, hi: neg, item: segments[j] }
                neg += v
            }
            if (part) {
                part.hl = root.signedHighlight(part, root.highlightedSegmentValue(row.label, segments[j].label), unit)
                parts.push(part)
            }
        }
        return { parts: parts, pos: pos, neg: neg }
    }
    // CLICK2: the signed layout, shared by the paint and the click test. slots[i].rects are the painted rectangles of
    // category i: {series, raw, value, item, x, y, w, h, hl} (hl = highlight box or null; series -1 = plain bar).
    // zeroPx is the zero line; toPx maps a scale value to its pixel position along the value axis; step is the slot size.
    function signedStackLayout(geom) {
        const hundred = root.isHundredPercent()
        const rows = root.series || []
        const lineRows = root.chartType === "lineStackedColumn" ? (root.lineSeries || []) : []
        const cats = []
        let top = 0
        let bottom = 0
        for (let i = 0; i < rows.length; ++i) {
            const category = root.signedParts(rows[i], hundred)
            cats.push(category)
            top = Math.max(top, category.pos)
            bottom = Math.min(bottom, category.neg)
        }
        for (let k = 0; k < lineRows.length; ++k) {
            const v = Number(lineRows[k].value) || 0
            top = Math.max(top, v)
            bottom = Math.min(bottom, v)
            // CLICK2 fix: the highlighted line value is drawn on this scale, so it must fit inside it too
            const selected = root.highlightedLineValue(lineRows[k].label)
            if (selected !== null) {
                top = Math.max(top, selected)
                bottom = Math.min(bottom, selected)
            }
        }
        if (root.chartType === "lineStackedColumn" && rows.length) {
            // UX6.2: the columns, the line and the axis labels share one scale: the nice tick range of computeValueTicks
            const comboTicks = root.computeValueTicks(root.chartType, rows, root.lineSeries || [])
            if (comboTicks.length) {
                top = Math.max(top, comboTicks[comboTicks.length - 1])
                bottom = Math.min(bottom, comboTicks[0])
            }
        }
        let axis = null
        if (root.stackedAxisType()) {
            // UX3.3: with no negative number the scale is the nice tick range, so the longest stack ends inside the
            // plot. A chart with a negative number keeps the CLICK2 scale (its own extent) and shows the ticks inside it.
            const nice = root.stackedAxis(top, bottom, hundred)
            if (bottom >= 0) {
                axis = nice
                top = axis.max
                bottom = axis.min
            } else {
                const keep = []
                for (let t = 0; t < nice.ticks.length; ++t) {
                    if (nice.ticks[t] >= bottom - 1e-9 && nice.ticks[t] <= top + 1e-9)
                        keep.push(t)
                }
                axis = { ticks: keep.map(function(t) { return nice.ticks[t] }),
                         texts: keep.map(function(t) { return nice.texts[t] }), min: bottom, max: top }
            }
        }
        const span = top - bottom > 0 ? top - bottom : 1
        const horizontal = geom.horizontal
        const step = (horizontal ? geom.plotH : geom.plotW) / Math.max(1, rows.length)
        const thick = horizontal ? Math.max(3, step * 0.64) : Math.max(5, step * 0.56)
        const toPx = function(v) {
            return horizontal ? geom.padLeft + geom.plotW * (v - bottom) / span
                : geom.padTop + geom.plotH * (top - v) / span
        }
        const slots = []
        for (let i = 0; i < cats.length; ++i) {
            // slot start: the y of a bar row, or the x of a column
            const start = horizontal ? geom.padTop + i * step + step * 0.18
                : geom.padLeft + i * step + (step - thick) / 2
            const box = function(lo, hi) {
                const a = toPx(lo)
                const b = toPx(hi)
                return horizontal ? { x: Math.min(a, b), y: start, w: Math.abs(b - a), h: thick }
                    : { x: start, y: Math.min(a, b), w: thick, h: Math.abs(b - a) }
            }
            const rects = []
            const parts = cats[i].parts
            for (let p = 0; p < parts.length; ++p) {
                const part = parts[p]
                const b = box(part.lo, part.hi)
                rects.push({
                    series: part.series, raw: part.raw, value: part.value, item: part.item,
                    x: b.x, y: b.y, w: b.w, h: b.h,
                    hl: part.hl ? box(part.hl.lo, part.hl.hi) : null
                })
            }
            slots.push({ start: start, rects: rects })
        }
        return { horizontal: horizontal, step: step, thick: thick, slots: slots, zeroPx: toPx(0), toPx: toPx,
                 lineRows: lineRows, axis: axis }
    }
    // CLICK2 fix: WCAG contrast ratio of two colours (1 = same, 21 = black on white).
    function contrastRatio(a, b) {
        const lum = function(c) {
            const lin = function(v) { return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4) }
            return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b)
        }
        const la = lum(a)
        const lb = lum(b)
        return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
    }
    // CLICK2: paints the signed layout (stacked and 100% charts with a negative number; see signedStackPath).
    function drawSignedStack(ctx, width, height, hasHighlights) {
        const geom = root.signedStackGeom(width, height)
        const lay = root.signedStackLayout(geom)
        const values = root.series || []
        const color = root.seriesColor
        const hundred = root.isHundredPercent()
        const horizontal = geom.horizontal
        const plain = root.chartType === "lineStackedColumn" && !Boolean((values[0] || {}).segments)
        const plotBottom = geom.padTop + geom.plotH
        const plotRight = geom.padLeft + geom.plotW
        root.lastDrawnPlainLabels = []  // CLICK2 fix: reset per paint
        const oneSeries = !plain && !horizontal && root.isOneSeries(values)
        const unit = root.chooseAxisUnit(lay.axis ? lay.axis.ticks : values.map(function(v) { return Number(v.value) || 0 }))
        root.drawStackLegend(ctx, width, values, horizontal ? 38 + root.axisTitleLeftPad : geom.padLeft)
        if (lay.axis)
            root.drawStackedAxis(ctx, geom, lay.axis, horizontal)  // UX3.3
        ctx.font = "10px sans-serif"
        const labelStride = horizontal ? Math.max(1, Math.ceil(12 / lay.step)) : 1
        const showLabel = []
        if (!horizontal) {
            const centres = values.map(function(value, i) { return geom.padLeft + lay.step * (i + 0.5) })
            const bottomLabels = root.layoutCategoryAxisLabels(ctx, values, centres, geom.plotW, width)
            for (let k = 0; k < bottomLabels.length; ++k)
                showLabel[bottomLabels[k].index] = bottomLabels[k]
        }
        const sideDrawn = []
        for (let i = 0; i < lay.slots.length; ++i) {
            const slot = lay.slots[i]
            for (let r = 0; r < slot.rects.length; ++r) {
                const rc = slot.rects[r]
                const fill = rc.series < 0 ? color : root.pieColor(rc.series)
                ctx.fillStyle = hasHighlights ? "#d4dce3" : fill
                ctx.fillRect(rc.x, rc.y, rc.w, rc.h)
                root.noteMark(rc.w, rc.h)
                if (rc.hl) {
                    ctx.fillStyle = fill
                    ctx.fillRect(rc.hl.x, rc.hl.y, rc.hl.w, rc.hl.h)
                }
                root.markPickedRect(ctx, (values[i] || {}).label, rc.x, rc.y, rc.w, rc.h)
                if (root.showDataLabels && !plain && (rc.series >= 0 || oneSeries)) {
                    const mark = root.colourUnder(fill, hasHighlights, rc.hl, rc.x + rc.w / 2, rc.y + rc.h / 2)
                    if (horizontal)
                        root.stackBarLabel(ctx, hundred, hundred ? rc.value : rc.raw, rc.item,
                            rc.x, rc.y, Math.abs(rc.w), rc.h, width, mark)
                    else
                        root.stackColumnLabel(ctx, hundred, hundred ? rc.value : rc.raw, rc.item, unit,
                            rc.x, rc.y, rc.w, Math.abs(rc.h), lay.step, oneSeries, width, mark)
                }
            }
            if (horizontal && i % labelStride === 0) {
                const sideText = root.sideLabelText(values[i].label, geom.padLeft)  // drawn rows only
                ctx.font = "10px sans-serif"
                ctx.textAlign = "right"
                ctx.textBaseline = "middle"
                ctx.fillStyle = "#647382"
                ctx.fillText(sideText, geom.padLeft - 5, slot.start + lay.thick / 2,
                    geom.padLeft - 8 - root.axisTitleLeftPad)
                if (sideText !== "")
                    sideDrawn.push(sideText)
            }
            if (plain && root.showDataLabels) {
                // a plain bar's label sits past its end: above a positive bar, below a negative one
                const v = Number(values[i].value) || 0
                const end = lay.toPx(v)
                const cx = slot.start + lay.thick / 2
                ctx.font = "10px sans-serif"
                ctx.textAlign = "center"
                const text = root.labelFor(values[i].value, values[i])
                // CLICK2 fix: a negative bar ending near the plot bottom would overprint the category name, so its
                // label moves inside the bar end
                const inside = v < 0 && end + 13 > plotBottom
                const labelY = v >= 0 ? Math.max(10, end - 3) : (inside ? end - 3 : Math.min(height - 12, end + 3))
                ctx.textBaseline = (v >= 0 || inside) ? "bottom" : "top"
                // CLICK2 fix: white only when the whole label sits on the coloured bar (long and wide enough, not
                // greyed by highlights) and white reads better there than the label colour (light series colours)
                const onBar = inside && !hasHighlights && Math.abs(end - lay.zeroPx) >= 13
                        && ctx.measureText(text).width <= lay.thick
                const white = onBar && root.contrastRatio(Qt.rgba(1, 1, 1, 1), root.seriesColor)
                        > root.contrastRatio(root.dataLabelColor, root.seriesColor)
                const labelColor = white ? "#ffffff" : String(root.dataLabelColor)
                ctx.fillStyle = labelColor
                if (root.drawValueLabel(ctx, text, cx, labelY))
                    root.lastDrawnPlainLabels.push(
                        { text: text, x: root.insideX(ctx, text, cx), y: labelY, baseline: ctx.textBaseline, color: labelColor })
            }
            if (!horizontal && showLabel[i] && (!plain || root.showXAxis)) {
                ctx.fillStyle = "#647382"
                ctx.font = "10px sans-serif"
                ctx.textAlign = "center"
                ctx.textBaseline = "top"
                root.drawAxisText(ctx, showLabel[i].text, showLabel[i].x, geom.padTop + geom.plotH + 5)
            }
        }
        if (horizontal)
            root.lastDrawnAxisLabels = sideDrawn
        // zero line: drawn only on the signed path
        ctx.strokeStyle = "#647382"
        ctx.lineWidth = 1
        ctx.beginPath()
        if (horizontal) {
            ctx.moveTo(lay.zeroPx, geom.padTop)
            ctx.lineTo(lay.zeroPx, plotBottom)
        } else {
            ctx.moveTo(geom.padLeft, lay.zeroPx)
            ctx.lineTo(plotRight, lay.zeroPx)
        }
        ctx.stroke()
        if (root.chartType === "lineStackedColumn" && values.length && lay.lineRows.length) {
            // line overlay on the same scale as the columns
            const linePoints = []
            for (let i = 0; i < values.length; ++i) {
                let matched = null
                for (let j = 0; j < lay.lineRows.length; ++j) {
                    if (String(lay.lineRows[j].label) === String(values[i].label)) {
                        matched = lay.lineRows[j]
                        break
                    }
                }
                if (matched) {
                    linePoints.push({
                        label: values[i].label,
                        value: Number(matched.value) || 0,
                        text: matched.text,
                        x: geom.padLeft + lay.step * (i + 0.5),
                    })
                }
            }
            ctx.strokeStyle = hasHighlights ? "#b8c2cc" : "#C65911"
            ctx.lineWidth = 2.5
            ctx.beginPath()
            for (let i = 0; i < linePoints.length; ++i) {
                const y = lay.toPx(linePoints[i].value)
                if (i === 0) ctx.moveTo(linePoints[i].x, y); else ctx.lineTo(linePoints[i].x, y)
                if (i > 0) root.noteLine(linePoints[i - 1].x, lay.toPx(linePoints[i - 1].value), linePoints[i].x, y, ctx.lineWidth)
            }
            ctx.stroke()
            for (let i = 0; i < linePoints.length; ++i) {
                const point = linePoints[i]
                const y = lay.toPx(point.value)
                ctx.fillStyle = hasHighlights ? "#b8c2cc" : "#C65911"
                ctx.beginPath(); ctx.arc(point.x, y, 3.5, 0, Math.PI * 2); ctx.fill()
                root.noteDot(point.x, y, 3.5)
                root.markPickedPoint(ctx, point.label, point.x, y)
                const selectedValue = root.highlightedLineValue(point.label)
                if (selectedValue !== null) {
                    ctx.fillStyle = "#C65911"
                    ctx.beginPath(); ctx.arc(point.x, lay.toPx(selectedValue), 4.5, 0, Math.PI * 2); ctx.fill()
                }
                if (root.showDataLabels) {
                    ctx.fillStyle = "#425466"
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "bottom"
                    root.drawPointLabel(ctx, root.labelFor(point.value, point), point.x, y)
                }
            }
        }
    }
    // CLICK2: the category under a click on a painted rectangle of the signed layout, or -1. The slot under the point
    // and its two neighbours are tested, since a minimum-size bar can run into the next slot. Blank area selects nothing.
    function signedStackIndex(x, y, width, height) {
        const geom = root.signedStackGeom(width, height)
        const lay = root.signedStackLayout(geom)
        const count = lay.slots.length
        if (!count)
            return -1
        const along = geom.horizontal ? y - geom.padTop : x - geom.padLeft
        const slot = Math.floor(along / lay.step)
        // CLICK2 fix: a painted bar can be thicker than its slot (dense charts), so search as many slots as it reaches
        const reach = Math.max(1, Math.ceil(lay.thick / lay.step))
        let found = -1
        for (let c = Math.max(0, slot - reach); c <= Math.min(count - 1, slot + reach); ++c) {
            const rects = lay.slots[c].rects
            for (let r = 0; r < rects.length; ++r) {
                const rc = rects[r]
                if (x >= rc.x && x <= rc.x + rc.w && y >= rc.y && y <= rc.y + rc.h)
                    found = c
            }
        }
        return found
    }
    // OI-326: true when drawStackLegend needs its second row (the same widths and breaks as it draws)
    function legendWraps(canvasWidth, padLeft) {
        const values = root.series || []
        const segments = root.isMeasureTiles() ? values : values.length ? (values[0].segments || []) : []
        const labels = segments.map(function(segment) { return root.categoryText(segment.label) })
        if ((root.chartType === "lineStackedColumn" || root.chartType === "lineClusteredColumn")
                && (root.lineSeries || []).length > 0)
            labels.push(root.lineSeriesLabel || "Line")
        let legendX = padLeft
        for (let i = 0; i < labels.length; ++i) {
            const textWidth = Math.min(root.barLabelWidth(labels[i]), 74)
            if (textWidth + 19 > Math.max(12, canvasWidth - legendX - 18))
                return true
            legendX += textWidth + 25
        }
        return false
    }
    function chartPadTop() {
        return root.hasMultiSeriesLegend() && root.showLegend
            ? (root.legendWraps(chart.width, root.paintPadLeft(chart.width)) ? 39 : 27)
            : (root.showDataLabels ? 20 : 9)
    }
    function barLabelsFormatted(series) {
        for (let i = 0; i < (series || []).length; ++i) {
            if (series[i].text !== undefined && series[i].text !== null)
                return true
        }
        return false
    }
    // Charts keep 48 (8 without labels) unless a label is wider. Labels (plain or formatted) grow the right padding to the widest
    // label, never past the 40% plot floor (plot stays >= 40% of the width); labels that still do not fit are not drawn.
    // VALUE1: plain labels widen the pad too (their text is the table-rule text from valueLabel).
    function barPadRight(series, canvasWidth) {
        root.barPadRightCalls = root.barPadRightCalls + 1  // VALUE1 fix: the paint asks once
        const base = root.showDataLabels ? 48 : 8
        if (!root.showDataLabels)
            return base
        let needed = 0
        for (let i = 0; i < series.length; ++i)
            needed = Math.max(needed, root.barLabelWidth(root.labelFor(series[i].value, series[i])) + 6)
        const floorPad = canvasWidth * 0.6 - root.barPadLeft()
        return Math.max(base, Math.min(needed, floorPad))
    }
    function pieColor(index) {
        const colors = [String(root.seriesColor), "#70AD47", "#ED7D31", "#8064A2", "#5B9BD5", "#FFC000", "#4472C4", "#A5A5A5"]
        return colors[index % colors.length]
    }
    // OI-437: the legend group of a scatter point, by its raw value (OI-508: '' and the text "(Blank)" are two series);
    // without a Legend the app sends "Series"
    function scatterGroup(point) {
        return point.group === "" ? "" : String(point.group || "Series")
    }
    function blankName(value) {  // the name a chart writes for a value: a blank one is (Blank)
        return String(value) === "" ? "(Blank)" : String(value)
    }
    function scatterLayout(points, canvasWidth, canvasHeight) {
        let padRight = 12
        const padTop = root.showLegend ? 29 : 9
        const padBottom = 34
        const plotHeight = Math.max(12, canvasHeight - padTop - padBottom)
        let minX = Infinity
        let maxX = -Infinity
        let minY = Infinity
        let maxY = -Infinity
        const groups = []
        let minSize = Infinity
        let maxSize = -Infinity
        for (let i = 0; i < points.length; ++i) {
            const x = Number(points[i].x)
            const y = Number(points[i].y)
            if (!isFinite(x) || !isFinite(y))
                continue
            if (points[i].size !== undefined && isFinite(Number(points[i].size))) {
                minSize = Math.min(minSize, Number(points[i].size))
                maxSize = Math.max(maxSize, Number(points[i].size))
            }
            minX = Math.min(minX, x)
            maxX = Math.max(maxX, x)
            minY = Math.min(minY, y)
            maxY = Math.max(maxY, y)
            const group = root.scatterGroup(points[i])
            if (groups.indexOf(group) === -1)
                groups.push(group)
        }
        // UX3.4: the legend and the colours follow the sorted group names (A, B, C, D), not the order the points arrive in
        groups.sort(function(left, right) { return left.localeCompare(right) })
        if ((root.groupOrder || []).length)
            groups.splice.apply(groups, [0, groups.length].concat(root.groupOrder))
        if (!isFinite(minX)) {
            minX = 0; maxX = 1; minY = 0; maxY = 1
        }
        if (minX === maxX) { minX -= 0.5; maxX += 0.5 }
        if (minY === maxY) { minY -= 0.5; maxY += 0.5 }
        const niceX = root.scatterNiceRange(minX, maxX)  // UX6.2 NEW-11: round ticks
        const niceY = root.scatterNiceRange(minY, maxY)
        minX = niceX.min; maxX = niceX.max; minY = niceY.min; maxY = niceY.max
        // VALUE1 fix: the left room holds the widest Y tick (drawn 5 px left of the plot) with 3 px to spare; at least 48 px,
        // at most 40% of the width. A base axis (integers below 1000) keeps the base 48 px.
        const yValues = root.scatterTickValues(minY, maxY, true)
        const yTexts = root.scatterTickTexts(yValues)
        let widestTick = 0
        for (let tick = 0; tick < yTexts.length; ++tick)
            widestTick = Math.max(widestTick, root.tickTextWidth(yTexts[tick]))
        const padLeft = root.isBaseTickAxis(yValues) ? 48
            : Math.min(Math.max(48, Math.ceil(widestTick) + 8), 0.4 * canvasWidth)
        // VALUE1 fix: room on the right for the largest X tick, which is centred under its value: half its text width
        // plus 1 px, at least 12, at most 40% of the width. A base axis keeps 12. Only when the 40% cap is reached is the
        // tick shifted inside the canvas instead (fittingTickIndexes / tickCentreInside); the largest value is still drawn.
        const xValues = root.scatterTickValues(minX, maxX, false)
        if (!root.isBaseTickAxis(xValues)) {
            const xTexts = root.scatterTickTexts(xValues)
            let widestX = 0
            for (let tick = 0; tick < xTexts.length; ++tick)
                widestX = Math.max(widestX, root.tickTextWidth(xTexts[tick]))
            padRight = Math.min(Math.max(12, Math.ceil(widestX / 2) + 1), 0.4 * canvasWidth)
        }
        const plotWidth = Math.max(12, canvasWidth - padLeft - padRight)
        const positioned = []
        for (let i = 0; i < points.length; ++i) {
            const point = points[i]
            const x = Number(point.x)
            const y = Number(point.y)
            if (!isFinite(x) || !isFinite(y))
                continue
            const group = root.scatterGroup(point)
            positioned.push({
                id: String(point.id || ""),
                label: String(point.label || ""),
                group: group,
                valueX: x,
                valueY: y,
                x: padLeft + plotWidth * (x - minX) / (maxX - minX),
                y: padTop + plotHeight - plotHeight * (y - minY) / (maxY - minY),
                colorIndex: groups.indexOf(group),
                // UX3.4: the Size well sets the radius, 3 to 12 px by the square root of the value's place between the
                // smallest and the largest size (area follows the value); no Size value is the plain 4.5 px marker
                radius: (point.size !== undefined && isFinite(Number(point.size)))
                        ? 3 + 9 * (maxSize > minSize ? Math.sqrt((Number(point.size) - minSize) / (maxSize - minSize)) : 0.5)
                        : 4.5,
            })
        }
        return {
            plotLeft: padLeft, plotTop: padTop, plotWidth: plotWidth, plotHeight: plotHeight,
            minX: minX, maxX: maxX, minY: minY, maxY: maxY,
            points: positioned, groups: groups,
        }
    }
    function pieGeometry(canvasWidth, canvasHeight) {
        const withLegend = root.showLegend
        const centerX = withLegend ? canvasWidth * 0.30 : canvasWidth / 2
        const availableWidth = withLegend ? canvasWidth * 0.60 : canvasWidth
        return {
            centerX: centerX,
            centerY: canvasHeight / 2,
            radius: Math.max(8, Math.min(availableWidth, canvasHeight) * 0.40),
            legendX: canvasWidth * 0.60
        }
    }
    function pieCategoryAt(x, y, canvasWidth, canvasHeight) {
        const values = root.series || []
        const slices = []
        let total = 0
        for (let i = 0; i < values.length; ++i) {
            const value = Math.max(0, Number(values[i].value) || 0)
            if (value > 0) {
                slices.push({ label: String(values[i].label || ""), value: value })
                total += value
            }
        }
        if (!total)
            return ""
        const geometry = root.pieGeometry(canvasWidth, canvasHeight)
        const dx = x - geometry.centerX
        const dy = y - geometry.centerY
        const distance = Math.sqrt(dx * dx + dy * dy)
        if (distance > geometry.radius || (root.chartType === "donut" && distance < geometry.radius * 0.48))
            return ""
        const angle = Math.atan2(dy, dx)
        const relativeAngle = (angle + Math.PI * 2 + Math.PI / 2) % (Math.PI * 2)
        let accumulated = 0
        for (let i = 0; i < slices.length; ++i) {
            accumulated += slices[i].value / total * Math.PI * 2
            if (relativeAngle < accumulated)
                return slices[i].label
        }
        return slices[slices.length - 1].label
    }
    implicitWidth: 330
    implicitHeight: 248
    radius: root.showBorder ? root.visualBorderRadius : 0
    color: root.showBackground ? Qt.rgba(root.backgroundColor.r, root.backgroundColor.g, root.backgroundColor.b, 1 - root.backgroundTransparency / 100) : "transparent"
    border.width: selected || activeFocus ? Math.max(2, root.framePx) : (root.showBorder ? Math.max(1, root.framePx) : 0)
    border.color: selected ? "#0078D4" : (activeFocus ? "#718b9e" : (root.showBorder ? root.visualBorderColor : "transparent"))
    Accessible.name: title + " chart"
    Accessible.description: "Activate to select this chart. " + (chartType === "map"
        ? ((mapPoints || []).length + " mapped locations.")
        : chartType === "filledMap" || chartType === "shapeMap"
            ? ((shapeRegions || []).length + " boundary regions.")
        : chartType === "kpi"
            ? ((kpiData || {}).has_value ? "Current " + labelFor(kpiData.value, { value: kpiData.value, text: kpiData.value_text }) + "." : "No data is available yet.")
            : chartType === "scatter"
                ? (scatterPoints.length ? scatterPoints.length + " data points." : "No data is available yet.")
                : (series.length ? series.length + " categories." : "No data is available yet."))
    Accessible.role: Accessible.Button

    Keys.onReturnPressed: requestedSelection(visualName)
    Keys.onSpacePressed: requestedSelection(visualName)
    activeFocusOnTab: true

    property int contentMargin: 14  // UX9.2 B5: the Report page tooltip popup draws its charts with a smaller margin
    // OI-349: how far the visual header (Focus mode, More options, drill buttons) reaches in from the card's right edge
    property real headerInset: 0
    readonly property bool titleCovered: headerInset > 0 && showTitle
            && contentMargin + chartTitleText.implicitWidth > width - headerInset
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: root.contentMargin
        spacing: root.contentMargin < 6 ? 2 : 8

        RowLayout {
            id: chartTitleRow
            objectName: "chartTitleRow"
            visible: root.showTitle
            Layout.fillWidth: true
            Layout.preferredHeight: visible ? implicitHeight : 0
            Layout.rightMargin: root.titleCovered ? Math.max(0, root.headerInset - root.contentMargin) : 0
            Text {
                id: chartTitleText
                objectName: "chartTitleText"
                visible: root.showTitle
                Layout.fillWidth: true
                text: root.title
                color: root.titleColor
                font.pixelSize: root.titleFontSize
                font.weight: Font.DemiBold
                horizontalAlignment: root.titleAlign === "center" ? Text.AlignHCenter : (root.titleAlign === "right" ? Text.AlignRight : Text.AlignLeft)
                elide: Text.ElideRight
                wrapMode: root.titleCovered ? Text.WordWrap : Text.NoWrap
                maximumLineCount: root.titleCovered ? 2 : 1
            }
            Text {
                visible: !root.titleCovered
                text: root.selected ? "Selected" : ""
                color: "#33536b"
                font.pixelSize: 10
            }
        }

        RowLayout {
            id: topLegendRow
            objectName: "chartLegendTop"
            visible: root.showLegend && root.legendPosition === "top" && !root.hasMultiSeriesLegend()
                    && root.chartType !== "pie" && root.chartType !== "donut" && root.chartType !== "treemap"
                    && root.chartType !== "scatter" && root.chartType !== "gauge"
                    && root.chartType !== "kpi" && root.chartType !== "map"
                    && ((root.series || []).length > 0 || root.hasPanels) && !root.panelLegend.length
            Layout.fillWidth: true
            Layout.preferredHeight: visible ? 14 : 0
            spacing: 5
            Rectangle {
                width: 9
                height: 9
                radius: 2
                color: root.seriesColor
            }
            Text {
                Layout.fillWidth: true
                text: root.seriesLabel || "Series"
                color: "#46515b"
                font.pixelSize: 10
                elide: Text.ElideRight
            }
            Rectangle {
                visible: root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn"
                width: visible ? 9 : 0
                height: 2
                color: "#C65911"
            }
            Text {
                visible: root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn"
                text: root.lineSeriesLabel || "Line"
                color: "#46515b"
                font.pixelSize: 10
                elide: Text.ElideRight
            }
        }

        Flow {
            objectName: "panelLegend_" + root.visualName
            visible: root.panelLegend.length > 0
            Layout.fillWidth: true
            spacing: 10
            Repeater {
                model: root.panelLegend
                delegate: Row {
                    required property var modelData
                    spacing: 4
                    Rectangle { width: 8; height: 8; radius: 2; y: 3; color: modelData.colour }
                    Text { text: modelData.text; color: "#647382"; font.pixelSize: 10 }
                }
            }
        }

        Item {
            id: panelArea
            objectName: "smallMultiplesArea_" + root.visualName
            visible: root.hasPanels
            Layout.fillWidth: true
            Layout.fillHeight: true
            readonly property int panelCount: (root.panels || []).length
            // UX4.3 r2: a panel is at least minPanelWidth wide, so a small card gets as many columns as fit; a panel that is
            // smaller than compactPanelWidth x compactPanelHeight drops its axis labels and keeps its title and bars
            readonly property real minPanelWidth: 110
            readonly property real compactPanelWidth: 150
            readonly property real compactPanelHeight: 130
            readonly property int panelColumns: Math.max(1, Math.min(
                panelCount <= 1 ? 1 : (panelCount <= 4 ? 2 : 3),
                Math.floor((width + panelGrid.spacing) / (minPanelWidth + panelGrid.spacing))))
            // a panel lower than this has no plot left under its title, so fewer panels are drawn and "+N more" counts the rest
            readonly property real minPanelHeight: root.chartType === "scatter" ? 100 : keyed ? 70 : 80  // OI-280: the key must not cost a row
            function panelsFitting(room) {
                const rows = Math.max(1, Math.floor((room + panelGrid.spacing) / (minPanelHeight + panelGrid.spacing)))
                return Math.min(panelCount, rows * panelColumns)
            }
            // OI-280: the categories in order, and whether the panels are too small to write them under their marks
            readonly property var keyLabels: {
                const seen = []
                for (const panel of (root.panels || []))
                    for (const row of (panel.series || []))
                        if (seen.indexOf(String(row.label)) < 0)
                            seen.push(String(row.label))
                return seen
            }
            readonly property bool wantsKey: root.chartType !== "scatter" && keyLabels.length > 1 && keyLabels.length <= 12
                && (width / Math.max(1, panelColumns) < compactPanelWidth
                    || height / Math.max(1, Math.ceil(panelCount / panelColumns)) < compactPanelHeight)
            readonly property bool keyed: wantsKey && !keyText.truncated
            readonly property real keyHeight: keyed ? keyText.implicitHeight + 2 : 0
            readonly property bool allFit: root.panelsMore === 0 && panelsFitting(height - keyHeight) === panelCount
            readonly property int shownCount: allFit ? panelCount : panelsFitting(height - keyHeight - 16)
            readonly property var shownPanels: (root.panels || []).slice(0, shownCount)
            readonly property int hiddenCount: root.panelsMore + panelCount - shownCount
            readonly property int panelRows: Math.max(1, Math.ceil(shownCount / panelColumns))
            readonly property real noteHeight: allFit ? 0 : 16
            Grid {
                id: panelGrid
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                height: parent.height - panelArea.noteHeight - panelArea.keyHeight
                columns: panelArea.panelColumns
                spacing: 8
                Repeater {
                    id: panelRepeater
                    model: panelArea.shownPanels
                    delegate: Loader {
                        id: panelLoader
                        objectName: "smallMultiplePanel_" + root.visualName + "_" + index
                        readonly property var panel: modelData
                        readonly property bool compact: width < panelArea.compactPanelWidth || height < panelArea.compactPanelHeight
                        width: (panelGrid.width - panelGrid.spacing * (panelArea.panelColumns - 1)) / panelArea.panelColumns
                        height: (panelGrid.height - panelGrid.spacing * (panelArea.panelRows - 1)) / panelArea.panelRows
                        source: "ChartCard.qml"
                        Binding { target: panelLoader.item; property: "title"; value: String(panelLoader.panel.label); when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "visualName"; value: root.visualName + "::" + String(panelLoader.panel.label); when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "chartType"; value: root.chartType; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "series"; value: root.paddedSeries(panelLoader.panel.series); when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "lineSeries"; value: panelLoader.panel.lineSeries || []; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "lineSeriesLabel"; value: root.lineSeriesLabel; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "scatterPoints"; value: panelLoader.panel.scatterPoints || []; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "sharedAxisValues"; value: root.panelAxisValues; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "groupOrder"; value: root.panelGroupNames; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "pickedLabels"; value: root.pickedLabels; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "seriesColor"; value: root.seriesColor; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showLegend"; value: false; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "legendPosition"; value: root.legendPosition; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showDataLabels"; value: root.showDataLabels; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showXAxis"; value: root.showXAxis && !panelLoader.compact; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showYAxis"; value: root.showYAxis && !panelLoader.compact; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showGridlines"; value: root.showGridlines; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "panelKeys"; value: panelArea.keyed && panelLoader.compact ? panelArea.keyLabels : []; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "titleColor"; value: root.titleColor; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "dataLabelColor"; value: root.dataLabelColor; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "titleFontSize"; value: 11; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showBackground"; value: false; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "showBorder"; value: false; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "contentMargin"; value: panelLoader.compact ? 4 : 14; when: panelLoader.item !== null }
                        Binding { target: panelLoader.item; property: "enabled"; value: false; when: panelLoader.item !== null }
                        // OI-247: the card's click is handed to the panel under it (panelHit); the panel's pick is the card's pick
                        Binding { target: panelLoader.item; property: "filterOnCategory"; value: root.filterOnCategory; when: panelLoader.item !== null }
                        Connections {
                            target: panelLoader.item
                            enabled: panelLoader.item !== null
                            function onCategoryRequested(label) { root.categoryRequested(label) }
                        }
                        // the panels share one value axis: the card reports the first panel's tick texts (read by tools/ui_charts.py)
                        Connections {
                            target: panelLoader.item
                            enabled: index === 0 && panelLoader.item !== null
                            function onValueTickTextsChanged() { root.valueTickTexts = panelLoader.item.valueTickTexts }
                        }
                    }
                }
            }
            Text {
                id: keyText
                objectName: "smallMultiplesKey"
                visible: panelArea.keyed && panelArea.shownCount > 0
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.bottomMargin: panelArea.noteHeight
                text: panelArea.wantsKey ? panelArea.keyLabels.map(function(label, i) { return (i + 1) + " " + (label.trim() === "" ? "(Blank)" : label) }).join("   ") : ""
                wrapMode: Text.Wrap
                maximumLineCount: 3
                elide: Text.ElideRight
                color: "#46515b"  // 4.5:1 and above
                font.pixelSize: 9
            }
            Text {
                objectName: "smallMultiplesMore"
                visible: panelArea.hiddenCount > 0
                anchors.left: parent.left
                anchors.bottom: parent.bottom
                text: "+" + panelArea.hiddenCount + " more"
                color: "#647382"
                font.pixelSize: 11
            }
        }

        Canvas {
            id: chart
            objectName: "chartCanvas_" + root.visualName
            // UX8.2 r2: the plot rectangle and the bars of the last paint, in canvas px, from the paint's own numbers (the driver snapshot reports them)
            property var plotRect: null  // {x, y, w, h}
            property var barRects: []  // [{label, x, y, w, h}] of a plain column chart
            onPainted: {
                if (root.panelKeys.length || root.panelKeyMarks.length)
                    root.panelKeyMarks = root.keyMarksOfPaint(chart.plotRect)
            }
            Repeater {
                model: root.panelKeyMarks
                delegate: Text {
                    objectName: "smallMultipleMark_" + root.visualName + "_" + modelData.number
                    text: String(modelData.number)
                    x: modelData.x - width / 2
                    y: modelData.y - height / 2
                    color: "#46515b"  // beside the bar or under the column, never on the mark colour
                    font.pixelSize: 9
                }
            }
            visible: !root.hasPanels
            Layout.fillWidth: true
            Layout.fillHeight: true
            Accessible.ignored: true

            // UX6.7: Analytics lines. "behind" lines sit under the series (negative z draws below the parent), "front" above.
            Canvas {
                id: analyticsBehindLayer
                objectName: "analyticsLayerBehind_" + root.visualName
                anchors.fill: parent
                z: -1
                visible: !root.hasPanels
                Accessible.ignored: true
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    root.drawAnalyticsLines(ctx, "behind")
                }
            }
            Canvas {
                id: analyticsFrontLayer
                objectName: "analyticsLayerFront_" + root.visualName
                anchors.fill: parent
                visible: !root.hasPanels
                Accessible.ignored: true
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    root.drawAnalyticsLines(ctx, "front")
                }
            }
            Connections {
                target: root
                function onAnalyticsDrawnChanged() {
                    analyticsBehindLayer.requestPaint()
                    analyticsFrontLayer.requestPaint()
                }
            }

            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                root.paintCount += 1  // FLAKY1
                root.lastDrawnValueLabels = []  // FMT2: before every early return below
                root.lastLabelPlates = []
                root.lastStackInks = []
                root.labelBoxes = []  // OI-325
                root.lastGridLines = 0
                root.lastMapLabels = []
                root.lastLegendBottom = -1
                root.lastPickMarks = []  // UX10.2
                root.lastShareSegments = []  // SHARE1: before every early return below
                root.lastDrawnAxisLabels = []  // AXIS2: side labels record what they draw below
                root.lastDrawnAxisLabelXs = []  // AXIS2: KPI trend label centres
                root.lastDrawnAxisLabelWidths = []  // AXIS2: KPI trend label widths as laid out
                root.lastDrawnTickLabels = []  // AXIS2: bottom value ticks drawn
                root.lastDrawnTickRects = []
                root.lastLineMarkerCount = 0
                root.lastMarkCount = 0
                root.lineSizes = []
                root.lastSecondaryTicks = []  // UX7.4
                root.lastTreemapGroups = []
                root.lastTreemapLabels = []
                root.lastPieLabels = []
                root.lastWaterfallPieces = []
                root.lastComboLinePoints = []
                root.clickMarks = []
                root.lastPieLegendRects = []
                root.valueTickTexts = []  // UX3.3: value-axis tick texts drawn (left or bottom)
                root.legendEntries = []  // UX3.4: legend items drawn in this paint
                root.lastDrawnTickCentres = []  // VALUE1 fix: scatter X tick centres drawn
                root.sideFitCalls = 0  // AXIS2: side label fits in this paint
                root.barPadRightCalls = 0  // VALUE1 fix: counts the barPadRight calls of this paint
                // Task 193 fix: only the value-axis chart family changes padding; other types keep 38 / 25
                const padRight = root.chartType === "bar" ? root.barPadRight(root.series || [], width) : root.comboPadRight()  // VALUE1 fix: the one call per paint; UX7.4: room for the secondary axis
                const padLeft = root.paintPadLeftWith(width, padRight)  // CLICK1: shared with the click test
                const padTop = root.chartPadTop()
                root.lastPlotTop = padTop
                const padBottom = root.paintPadBottom()  // CLICK1: shared with the click test
                const plotW = Math.max(12, width - padLeft - padRight)
                const plotH = Math.max(12, height - padTop - padBottom)
                chart.plotRect = { x: padLeft, y: padTop, w: plotW, h: plotH }  // UX8.2 r2: read by the driver snapshot
                chart.barRects = []
                const barRects = []  // UX10.2 OI-128: collected here, assigned once (below the column loop)
                if ((root.analyticsLines || []).length)  // UX6.7: the lines layers draw into this plot rectangle
                    root.lastPlotGeom = { padLeft: padLeft, padRight: padRight, padTop: padTop, plotW: plotW, plotH: plotH }
                if (root.axisTitleFamily && (root.showXTitle || root.showYTitle)) {
                    ctx.save()
                    ctx.fillStyle = "#647382"
                    ctx.font = "11px sans-serif"
                    const isBar = root.chartType === "bar"
                    const xTitleText = isBar ? root.seriesLabel : root.categoryLabel
                    const yTitleText = isBar ? root.categoryLabel : root.seriesLabel
                    if (root.showXTitle && xTitleText) {
                        ctx.textAlign = "center"
                        ctx.textBaseline = "bottom"
                        ctx.fillText(xTitleText, padLeft + plotW / 2, height - 2, plotW)
                    }
                    if (root.showYTitle && yTitleText) {
                        ctx.translate(9, padTop + plotH / 2)
                        ctx.rotate(-Math.PI / 2)
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        ctx.fillText(yTitleText, 0, 0, plotH)
                    }
                    ctx.restore()
                }
                const values = root.stackRows(root.series || [])
                const lineValues = root.lineSeries || []
                const highlightScatterPoints = root.highlightScatterPoints || []
                const hasScatterHighlights = root.chartType === "scatter" && highlightScatterPoints.length > 0
                const hasHighlights = (root.highlightSeries || []).length > 0 || hasScatterHighlights
                let maxValue = 0
                for (let i = 0; i < values.length; ++i)
                    maxValue = Math.max(maxValue, Number(values[i].value) || 0)
                if (root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn") {
                    for (let i = 0; i < lineValues.length; ++i)
                        maxValue = Math.max(maxValue, Number(lineValues[i].value) || 0)
                }

                const isValueAxisFamily = (root.chartType === "column" || root.chartType === "line"
                    || root.chartType === "area" || root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn"
                    || root.chartType === "bar")
                const valueTicks = isValueAxisFamily ? root.computeValueTicks(root.chartType, values, lineValues) : []
                const valueAxisUnit = isValueAxisFamily ? root.chooseAxisUnit(valueTicks) : { scale: 1, suffix: "" }
                const valueAxisStep = valueTicks.length > 1 ? valueTicks[1] - valueTicks[0] : 1
                const tickMin = valueTicks.length ? valueTicks[0] : 0
                const tickMax = valueTicks.length ? valueTicks[valueTicks.length - 1] : 1
                const tickSpan = tickMax - tickMin > 0 ? (tickMax - tickMin) : 1

                // Task 193 fix: plot span = tick span; zeroFrac is where value 0 sits (0 unless ticks go negative)
                let zeroFrac = 0
                if (isValueAxisFamily && valueTicks.length > 0) {
                    const scale = root.zeroAndSpan(valueTicks)  // CLICK1: same numbers as before, shared with the click test
                    maxValue = scale.span
                    zeroFrac = scale.zeroFrac
                }

                if (root.showGridlines && root.chartType !== "pie" && root.chartType !== "donut"
                        && root.chartType !== "gauge"
                        && root.chartType !== "kpi"
                        && root.chartType !== "map"
                        && root.chartType !== "funnel" && root.chartType !== "treemap"
                        && root.chartType !== "scatter"  // OI-255: a scatter draws its gridlines at its own ticks
                        && !root.stackedAxisType()  // UX3.3: stacked column and bar draw their gridlines at the ticks
                        && ["stackedArea", "area100", "ribbon", "waterfall"].indexOf(root.chartType) < 0) {  // OI-348: and these too
                    ctx.strokeStyle = "#e7ebef"
                    ctx.lineWidth = 1
                    if (isValueAxisFamily && valueTicks.length > 0) {
                        if (root.chartType === "bar") {
                            // Vertical gridlines on X ticks
                            for (let g = 0; g < valueTicks.length; ++g) {
                                const frac = (valueTicks[g] - tickMin) / tickSpan
                                const gx = padLeft + plotW * frac
                                ctx.beginPath(); ctx.moveTo(gx, padTop); ctx.lineTo(gx, padTop + plotH); ctx.stroke()
                            }
                        } else {
                            // Horizontal gridlines on Y ticks
                            for (let g = 0; g < valueTicks.length; ++g) {
                                const frac = (valueTicks[g] - tickMin) / tickSpan
                                const gy = padTop + plotH - plotH * frac
                                ctx.beginPath(); ctx.moveTo(padLeft, gy); ctx.lineTo(width - padRight, gy); ctx.stroke()
                            }
                        }
                    } else {
                        for (let g = 0; g < 4; ++g) {
                            const y = padTop + plotH * g / 3
                            ctx.beginPath(); ctx.moveTo(padLeft, y); ctx.lineTo(width - padRight, y); ctx.stroke()
                            root.lastGridLines += 1
                        }
                    }
                }

                // Value axis ticks and labels
                if (root.hasLeftValueAxis && valueTicks.length > 0) {
                    ctx.fillStyle = "#647382"
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "right"
                    ctx.textBaseline = "middle"
                    for (let g = 0; g < valueTicks.length; ++g) {
                        const frac = (valueTicks[g] - tickMin) / tickSpan
                        const gy = padTop + plotH - plotH * frac
                        const lbl = root.axisValueLabel(valueTicks[g], valueAxisUnit, valueAxisStep)
                        root.claimText(ctx, lbl, padLeft - 6, gy)
                        ctx.fillText(lbl, padLeft - 6, gy)
                        root.valueTickTexts = root.valueTickTexts.concat([lbl])
                    }
                } else if (root.hasBottomValueAxis && valueTicks.length > 0) {
                    ctx.fillStyle = "#647382"
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "top"
                    // AXIS2: a tick is skipped only when its text would touch the last drawn tick (measured with the paint font)
                    let lastTickRight = -Infinity
                    for (let g = 0; g < valueTicks.length; ++g) {
                        const frac = (valueTicks[g] - tickMin) / tickSpan
                        const gx = padLeft + plotW * frac
                        const lbl = root.axisValueLabel(valueTicks[g], valueAxisUnit, valueAxisStep)
                        const halfTick = ctx.measureText(lbl).width / 2
                        // UX5.6: the last tick sits on the plot's right end; keep its text inside the card (it was cut at the edge)
                        const tickX = Math.min(gx, width - halfTick - 2)
                        if (tickX - halfTick < lastTickRight)
                            continue
                        ctx.fillText(lbl, tickX, padTop + plotH + 5)
                        root.lastDrawnTickLabels = root.lastDrawnTickLabels.concat([lbl])
                        root.valueTickTexts = root.valueTickTexts.concat([lbl])
                        root.lastDrawnTickRects = root.lastDrawnTickRects.concat([{ text: lbl, left: tickX - halfTick, right: tickX + halfTick, canvas: width }])
                        lastTickRight = tickX + halfTick
                    }
                }

                if (root.chartType === "gauge" ? !(root.gaugeData || {}).has_value
                        : root.chartType === "kpi" ? !(root.kpiData || {}).has_value
                    : root.chartType === "map" ? !(root.mapPoints || []).length
                    : root.chartType === "filledMap" || root.chartType === "shapeMap"
                        ? !(root.shapeRegions || []).length
                        : root.chartType === "scatter" ? !(root.scatterPoints || []).length
                        : !values.length) {  // OI-215: a combo without a line value draws its columns
                    ctx.fillStyle = "#5d6975"
                    ctx.font = "12px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "middle"
                    const words = root.emptyMessage.split(" ")
                    const lines = []
                    let line = ""
                    for (let i = 0; i < words.length; ++i) {
                        const nextLine = line.length ? line + " " + words[i] : words[i]
                        if (line.length && ctx.measureText(nextLine).width > width - 24) {
                            lines.push(line)
                            line = words[i]
                        } else {
                            line = nextLine
                        }
                    }
                    if (line.length) lines.push(line)
                    const lineHeight = 16
                    const firstY = height / 2 - (lines.length - 1) * lineHeight / 2
                    for (let i = 0; i < lines.length; ++i)
                        ctx.fillText(lines[i], width / 2, firstY + i * lineHeight)
                    return
                }
                maxValue = maxValue || 1
                const color = root.seriesColor
                if (root.chartType === "gauge") {
                    const data = root.gaugeData || {}
                    const minimum = Number(data.minimum) || 0
                    let maximum = Number(data.maximum)
                    if (!Number.isFinite(maximum) || maximum <= minimum)
                        maximum = minimum + 1
                    const range = maximum - minimum
                    const rawValue = Number(data.value) || 0
                    const ratio = Math.max(0, Math.min(1, (rawValue - minimum) / range))
                    const centerX = width / 2
                    const centerY = height * 0.80
                    const radius = Math.max(12, Math.min(width * 0.40, height * 0.65))
                    const startAngle = Math.PI
                    const endAngle = Math.PI * 2
                    ctx.lineWidth = 14
                    ctx.lineCap = "round"
                    ctx.strokeStyle = "#e7ebef"
                    ctx.beginPath()
                    ctx.arc(centerX, centerY, radius, startAngle, endAngle)
                    ctx.stroke()
                    ctx.strokeStyle = color
                    ctx.beginPath()
                    ctx.arc(centerX, centerY, radius, startAngle, startAngle + Math.PI * ratio)
                    ctx.stroke()
                    root.noteMark(ratio * radius, ctx.lineWidth)

                    const target = data.target === null || data.target === undefined
                            ? null : Number(data.target)
                    if (target !== null && Number.isFinite(target)) {
                        const targetRatio = Math.max(0, Math.min(1, (target - minimum) / range))
                        const angle = startAngle + Math.PI * targetRatio
                        const markerX = centerX + radius * Math.cos(angle)
                        const markerY = centerY + radius * Math.sin(angle)
                        ctx.strokeStyle = "#425466"
                        ctx.lineWidth = 2
                        ctx.beginPath()
                        ctx.moveTo(centerX + (radius - 10) * Math.cos(angle), centerY + (radius - 10) * Math.sin(angle))
                        ctx.lineTo(centerX + (radius + 10) * Math.cos(angle), centerY + (radius + 10) * Math.sin(angle))
                        ctx.stroke()
                        ctx.fillStyle = "#425466"
                        ctx.beginPath(); ctx.arc(markerX, markerY, 3, 0, Math.PI * 2); ctx.fill()
                    }

                    if (data.highlight_value !== null && data.highlight_value !== undefined) {
                        const selected = Number(data.highlight_value) || 0
                        const selectedRatio = Math.max(0, Math.min(1, (selected - minimum) / range))
                        const angle = startAngle + Math.PI * selectedRatio
                        const markerX = centerX + (radius + 12) * Math.cos(angle)
                        const markerY = centerY + (radius + 12) * Math.sin(angle)
                        ctx.fillStyle = "#C65911"
                        ctx.beginPath(); ctx.arc(markerX, markerY, 5, 0, Math.PI * 2); ctx.fill()
                    }

                    ctx.fillStyle = "#283746"
                    ctx.font = "bold 21px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "middle"
                    ctx.fillText(root.noteLabel(root.labelFor(rawValue, { value: data.value, text: data.value_text })), centerX, centerY - radius * 0.28)
                    ctx.fillStyle = "#647382"
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "left"
                    ctx.textBaseline = "top"
                    ctx.fillText(root.noteLabel(root.labelFor(minimum, { value: data.minimum, text: data.minimum_text })), centerX - radius, centerY + 8)
                    ctx.textAlign = "right"
                    ctx.fillText(root.noteLabel(root.labelFor(maximum, { value: data.maximum, text: data.maximum_text })), centerX + radius, centerY + 8)
                    if (target !== null && Number.isFinite(target)) {
                        ctx.textAlign = "center"
                        ctx.textBaseline = "bottom"  // OI-010: from the top it ran out of the canvas
                        ctx.fillText("Target " + root.noteLabel(root.labelFor(target, { value: data.target, text: data.target_text })), centerX, height - 4)
                    }
                } else if (root.chartType === "kpi") {
                    const data = root.kpiData || {}
                    const trend = data.trend || []
                    const plotLeft = 14
                    const plotRight = width - 14
                    const plotTop = 78
                    const plotBottom = height - 20
                    let minimum = Infinity
                    let maximum = -Infinity
                    for (let i = 0; i < trend.length; ++i) {
                        const value = Number(trend[i].value)
                        if (Number.isFinite(value)) {
                            minimum = Math.min(minimum, value)
                            maximum = Math.max(maximum, value)
                        }
                        const targetValue = trend[i].target === null || trend[i].target === undefined
                                ? NaN : Number(trend[i].target)
                        if (Number.isFinite(targetValue)) {
                            minimum = Math.min(minimum, targetValue)
                            maximum = Math.max(maximum, targetValue)
                        }
                    }
                    const selectedValue = Number(data.highlight_value)
                    if (Number.isFinite(selectedValue)) {
                        minimum = Math.min(minimum, selectedValue)
                        maximum = Math.max(maximum, selectedValue)
                    }
                    if (!Number.isFinite(minimum) || !Number.isFinite(maximum)) {
                        minimum = 0
                        maximum = 1
                    }
                    if (maximum <= minimum) {
                        const padding = Math.max(1, Math.abs(maximum) * 0.08)
                        minimum -= padding
                        maximum += padding
                    }
                    const yFor = function(value) {
                        return plotBottom - (Number(value) - minimum) / (maximum - minimum) * (plotBottom - plotTop)
                    }
                    ctx.fillStyle = "#283746"
                    ctx.font = "bold 24px sans-serif"
                    ctx.textAlign = "left"
                    ctx.textBaseline = "top"
                    ctx.fillText(root.noteLabel(root.labelFor(data.value, { value: data.value, text: data.value_text })), plotLeft, 6)
                    ctx.fillStyle = "#647382"
                    ctx.font = "10px sans-serif"
                    ctx.fillText(String(data.field || "Indicator") + " · " + (data.label === "" && (data.trend || []).length ? "(Blank)" : String(data.label || "")), plotLeft, 39)
                    if (data.target !== null && data.target !== undefined) {
                        ctx.fillStyle = Number(data.value) >= Number(data.target) ? "#21835b" : "#a33b3b"
                        ctx.fillText("Target " + root.noteLabel(root.labelFor(data.target, { value: data.target, text: data.target_text })), plotLeft, 55)
                    }
                    if (data.highlight_value !== null && data.highlight_value !== undefined) {
                        ctx.fillStyle = "#C65911"
                        ctx.textAlign = "right"
                        ctx.fillText("Selected " + root.noteLabel(root.labelFor(data.highlight_value, { value: data.highlight_value, text: data.highlight_text })), plotRight, 16)
                    }
                    ctx.strokeStyle = "#e7ebef"
                    ctx.lineWidth = 1
                    ctx.beginPath(); ctx.moveTo(plotLeft, plotBottom); ctx.lineTo(plotRight, plotBottom); ctx.stroke()
                    if (trend.length) {
                        const step = trend.length > 1 ? (plotRight - plotLeft) / (trend.length - 1) : 0
                        const xFor = function(index) { return trend.length > 1 ? plotLeft + step * index : (plotLeft + plotRight) / 2 }
                        let hasTarget = false
                        ctx.strokeStyle = "#647382"
                        ctx.lineWidth = 1
                        ctx.beginPath()
                        for (let i = 0; i < trend.length; ++i) {
                            const targetValue = trend[i].target === null || trend[i].target === undefined
                                    ? NaN : Number(trend[i].target)
                            if (!Number.isFinite(targetValue)) continue
                            if (!hasTarget) ctx.moveTo(xFor(i), yFor(targetValue)); else ctx.lineTo(xFor(i), yFor(targetValue))
                            hasTarget = true
                        }
                        if (hasTarget) ctx.stroke()
                        const hasHighlights = (root.highlightSeries || []).length > 0
                        ctx.strokeStyle = hasHighlights ? "#b8c2cc" : root.seriesColor
                        ctx.lineWidth = 2.5
                        ctx.beginPath()
                        for (let i = 0; i < trend.length; ++i) {
                            const y = yFor(trend[i].value)
                            if (i === 0) ctx.moveTo(xFor(i), y); else ctx.lineTo(xFor(i), y)
                            if (i > 0) root.noteLine(xFor(i - 1), yFor(trend[i - 1].value), xFor(i), y, ctx.lineWidth)
                        }
                        ctx.stroke()
                        for (let i = 0; i < trend.length; ++i) {
                            const value = Number(trend[i].value) || 0
                            const selected = root.highlightedValue(trend[i].label)
                            ctx.fillStyle = selected !== null ? "#b8c2cc" : root.seriesColor
                            ctx.beginPath(); ctx.arc(xFor(i), yFor(value), 3, 0, Math.PI * 2); ctx.fill()
                            root.noteDot(xFor(i), yFor(value), 3)
                            if (selected !== null) {
                                ctx.fillStyle = "#C65911"
                                ctx.beginPath(); ctx.arc(xFor(i), yFor(selected), 4, 0, Math.PI * 2); ctx.fill()
                            }
                        }
                        ctx.fillStyle = "#647382"
                        ctx.font = "9px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "top"
                        const count = Math.min(trend.length, Math.max(1, Math.floor((plotRight - plotLeft) / 48)))
                        // AXIS2: fitText at the label slot spacing (52 px at most); short labels draw as before
                        const slotSpacing = count > 1 ? (plotRight - plotLeft) / (count - 1) : 52
                        const trendMaxWidth = Math.min(52, slotSpacing - 4)
                        const trendMeasure = function(text) { return ctx.measureText(text).width }
                        const slotTexts = []
                        const slotWidths = []
                        const slotCentres = []
                        for (let slot = 0; slot < count; ++slot) {
                            const index = count === 1 ? trend.length - 1 : Math.round(slot * (trend.length - 1) / (count - 1))
                            const trendText = root.fitText(root.categoryText(trend[index].label), trendMaxWidth, trendMeasure)
                            slotTexts.push(trendText)
                            slotWidths.push(trendMeasure(trendText))
                            slotCentres.push(xFor(index))
                        }
                        // AXIS2: the shared axis layout keeps every label inside the canvas and drops clashing labels
                        const trendLayout = root.layoutAxisLabels(slotTexts, slotWidths, slotCentres, width)
                        root.lastDrawnAxisLabels = trendLayout.map(function(item) { return item.text })
                        root.lastDrawnAxisLabelXs = trendLayout.map(function(item) { return item.x })
                        root.lastDrawnAxisLabelWidths = trendLayout.map(function(item) { return trendMeasure(item.text) })
                        for (let k = 0; k < trendLayout.length; ++k)
                            ctx.fillText(trendLayout[k].text, trendLayout[k].x, plotBottom + 4)
                    }
                } else if (root.chartType === "filledMap" || root.chartType === "shapeMap") {
                    const layout = root.shapeMapLayout(root.shapeRegions || [], width, height)
                    const regions = layout.regions || []
                    const highlights = root.shapeMapLayout(root.highlightShapeRegions || [], width, height).regions || []
                    const highlightsById = ({})
                    let hasHighlights = false
                    let minimum = Infinity
                    let maximum = -Infinity
                    const groupNames = []
                    for (let i = 0; i < highlights.length; ++i) {
                        if (highlights[i].matched) {
                            highlightsById[highlights[i].id] = highlights[i]
                            hasHighlights = true
                        }
                    }
                    const grouped = regions.some(function(item) { return Boolean(item.group) })
                    for (let i = 0; i < regions.length; ++i) {
                        const region = regions[i]
                        if (!region.matched) continue
                        if (Number.isFinite(region.value)) {
                            minimum = Math.min(minimum, region.value)
                            maximum = Math.max(maximum, region.value)
                        }
                        if (grouped && groupNames.indexOf(region.group) < 0)
                            groupNames.push(region.group)
                    }
                    groupNames.sort()
                    ctx.fillStyle = "#f4f7f7"
                    ctx.fillRect(layout.plotLeft, layout.plotTop, layout.plotWidth, layout.plotHeight)
                    for (let i = 0; i < regions.length; ++i) {
                        const region = regions[i]
                        if (!region.polygons.length) continue
                        const highlighted = Boolean(highlightsById[region.id])
                        ctx.globalAlpha = hasHighlights && !highlighted ? 0.28 : 1
                        if (highlighted)
                            ctx.fillStyle = "#C65911"
                        else if (!region.matched)
                            ctx.fillStyle = "#e2e8e7"
                        else if (groupNames.length > 1)
                            ctx.fillStyle = root.pieColor(groupNames.indexOf(region.group))
                        else
                            ctx.fillStyle = root.shapeColor(Number(region.value) || 0, minimum, maximum)
                        ctx.strokeStyle = "#ffffff"
                        ctx.lineWidth = 0.75
                        for (let p = 0; p < region.polygons.length; ++p) {
                            ctx.beginPath()
                            const rings = region.polygons[p] || []
                            for (let r = 0; r < rings.length; ++r) {
                                const ring = rings[r] || []
                                if (ring.length < 3) continue
                                ctx.moveTo(ring[0][0], ring[0][1])
                                for (let j = 1; j < ring.length; ++j)
                                    ctx.lineTo(ring[j][0], ring[j][1])
                                ctx.closePath()
                            }
                            ctx.fillRule = Qt.OddEvenFill
                            ctx.fill()
                            if (region.matched) root.noteMark(1, 1)
                            ctx.fillRule = Qt.WindingFill
                            ctx.stroke()
                        }
                        ctx.globalAlpha = 1
                    }
                    if (root.showLegend && groupNames.length > 0) {
                        ctx.font = "9px sans-serif"
                        ctx.textAlign = "left"
                        ctx.textBaseline = "middle"
                        let legendY = layout.plotTop + 5
                        for (let i = 0; i < Math.min(groupNames.length, 6); ++i) {
                            ctx.fillStyle = root.pieColor(i)
                            ctx.fillRect(layout.plotLeft + 5, legendY, 8, 8)
                            root.noteLegend(root.blankName(groupNames[i]), root.pieColor(i))
                            ctx.fillStyle = "#354452"
                            ctx.fillText(root.blankName(groupNames[i]), layout.plotLeft + 17, legendY + 4, Math.max(24, layout.plotWidth * 0.35))
                            legendY += 13
                        }
                    }
                } else if (root.chartType === "map") {
                    const points = root.mapPoints || []
                    const highlights = root.highlightMapPoints || []
                    const layout = root.mapLayout(points, width, height)
                    const plotted = layout.points || []
                    const hasHighlights = highlights.length > 0
                    const highlightIds = []
                    const groupNames = []
                    let maxSize = 0
                    for (let i = 0; i < highlights.length; ++i)
                        highlightIds.push(String(highlights[i].id || ""))
                    const grouped = plotted.some(function(item) { return Boolean(item.group) })
                    for (let i = 0; i < plotted.length; ++i) {
                        const group = String(plotted[i].group || "")
                        if (grouped && groupNames.indexOf(group) < 0)
                            groupNames.push(group)
                        maxSize = Math.max(maxSize, Number(plotted[i].size) || 0)
                    }
                    groupNames.sort()
                    ctx.fillStyle = "#edf4f7"
                    ctx.fillRect(layout.plotLeft, layout.plotTop, layout.plotWidth, layout.plotHeight)
                    ctx.strokeStyle = "#d5e1e8"
                    ctx.lineWidth = 1
                    for (let i = 0; i <= 4; ++i) {
                        const x = layout.plotLeft + layout.plotWidth * i / 4
                        const y = layout.plotTop + layout.plotHeight * i / 4
                        ctx.beginPath(); ctx.moveTo(x, layout.plotTop); ctx.lineTo(x, layout.plotTop + layout.plotHeight); ctx.stroke()
                        ctx.beginPath(); ctx.moveTo(layout.plotLeft, y); ctx.lineTo(layout.plotLeft + layout.plotWidth, y); ctx.stroke()
                    }
                    for (let i = 0; i < plotted.length; ++i) {
                        const point = plotted[i]
                        const selected = highlightIds.indexOf(point.id) >= 0
                        const groupIndex = groupNames.indexOf(point.group)
                        const markerColor = groupIndex >= 0 ? root.pieColor(groupIndex) : root.seriesColor
                        ctx.globalAlpha = hasHighlights && !selected ? 0.24 : 0.86
                        ctx.fillStyle = selected ? "#C65911" : markerColor
                        ctx.beginPath(); ctx.arc(point.x, point.y, point.radius, 0, Math.PI * 2); ctx.fill()
                        root.noteMark(point.radius, point.radius)
                        root.noteClickMark(point.label, point.x, point.y)
                        ctx.globalAlpha = 1
                        if (selected) {
                            ctx.strokeStyle = "#8f3f0b"
                            ctx.lineWidth = 1.5
                            ctx.beginPath(); ctx.arc(point.x, point.y, point.radius + 2, 0, Math.PI * 2); ctx.stroke()
                        }
                        if (root.showDataLabels) {
                            ctx.fillStyle = "#354452"
                            ctx.font = "9px sans-serif"
                            ctx.textAlign = "left"
                            ctx.textBaseline = "middle"
                            const pointName = root.blankName(point.label)  // OI-509
                            const nameWidth = ctx.measureText(pointName).width
                            let nameLeft = point.x + point.radius + 2
                            // OI-345: a name without room on the right is written left of its point; without room on either side it is left out
                            if (nameLeft + nameWidth > width - 2)
                                nameLeft = point.x - point.radius - 2 - nameWidth
                            if (nameLeft >= 0) {
                                ctx.fillText(pointName, nameLeft, point.y)
                                root.lastMapLabels.push({ text: pointName, left: nameLeft, right: nameLeft + nameWidth, canvas: width })
                            }
                        }
                    }
                    if (root.showLegend && groupNames.length) {
                        ctx.font = "9px sans-serif"
                        ctx.textAlign = "left"
                        ctx.textBaseline = "top"
                        let legendX = layout.plotLeft + 4
                        for (let i = 0; i < groupNames.length; ++i) {
                            if (legendX > width - 60) break
                            ctx.fillStyle = root.pieColor(i)
                            ctx.beginPath(); ctx.arc(legendX + 4, 16, 4, 0, Math.PI * 2); ctx.fill()
                            const groupName = root.blankName(groupNames[i])  // OI-509
                            root.noteLegend(groupName, root.pieColor(i))
                            ctx.fillStyle = "#647382"
                            ctx.fillText(groupName, legendX + 11, 11, 58)
                            legendX += Math.min(82, ctx.measureText(groupName).width + 21)
                        }
                    }
                    ctx.fillStyle = "#647382"
                    ctx.font = "8px sans-serif"
                    ctx.textAlign = "left"
                    ctx.textBaseline = "bottom"
                    ctx.fillText("Longitude", layout.plotLeft, height - 1)
                    ctx.textAlign = "right"
                    ctx.fillText("Latitude", width - 2, layout.plotTop - 1)
                } else if (root.chartType === "scatter") {
                    const layout = root.scatterLayout(root.scatterPoints || [], width, height)
                    const highlightedIds = []
                    for (let i = 0; i < highlightScatterPoints.length; ++i)
                        highlightedIds.push(String(highlightScatterPoints[i].id || ""))

                    ctx.font = "9px sans-serif"
                    ctx.strokeStyle = "#e7ebef"
                    ctx.lineWidth = 1
                    // VALUE1 fix: X tick texts and centres. A base axis draws all five at the base centres (base pixels).
                    // Otherwise the drawn ticks are fittingTickIndexes: shifted inside the canvas, middle ticks dropped on overlap.
                    const xValues = root.scatterTickValues(layout.minX, layout.maxX, false)
                    const xTickTexts = root.scatterTickTexts(xValues)
                    const xBase = root.isBaseTickAxis(xValues)
                    const xRawCentres = []
                    for (let tick = 0; tick <= 4; ++tick)
                        xRawCentres.push(layout.plotLeft + layout.plotWidth * tick / 4)
                    // OI-018: a narrow Small multiples panel draws fewer ticks, also on a base axis; a plain scatter keeps them
                    const xAll = xBase && (String(root.visualName).indexOf("::") < 0
                                           || root.fittingTickIndexes(xTickTexts, xRawCentres, width).length === 5)
                    const keptXTicks = xAll ? [0, 1, 2, 3, 4] : root.fittingTickIndexes(xTickTexts, xRawCentres, width)
                    const yValues = root.scatterTickValues(layout.minY, layout.maxY, true)
                    const yTickTexts = root.scatterTickTexts(yValues)
                    const yBase = root.isBaseTickAxis(yValues)
                    for (let tick = 0; tick <= 4; ++tick) {
                        const x = layout.plotLeft + layout.plotWidth * tick / 4
                        const y = layout.plotTop + layout.plotHeight * tick / 4
                        const yLabelled = yBase || layout.plotLeft - 5 - root.tickTextWidth(yTickTexts[tick]) >= 0
                        if (root.showGridlines && keptXTicks.indexOf(tick) >= 0) {  // OI-255: a gridline only where its label is
                            ctx.beginPath(); ctx.moveTo(x, layout.plotTop); ctx.lineTo(x, layout.plotTop + layout.plotHeight); ctx.stroke()
                        }
                        if (root.showGridlines && yLabelled) {
                            ctx.beginPath(); ctx.moveTo(layout.plotLeft, y); ctx.lineTo(layout.plotLeft + layout.plotWidth, y); ctx.stroke()
                        }
                        ctx.fillStyle = "#647382"
                        if (keptXTicks.indexOf(tick) >= 0) {
                            const labelX = xAll ? x : root.tickCentreInside(x, xTickTexts[tick], width)
                            ctx.textAlign = "center"
                            ctx.textBaseline = "top"
                            ctx.fillText(xTickTexts[tick], labelX, layout.plotTop + layout.plotHeight + 4, 55)
                            root.lastDrawnTickLabels = root.lastDrawnTickLabels.concat([xTickTexts[tick]])  // VALUE1
                            root.lastDrawnTickCentres = root.lastDrawnTickCentres.concat([labelX])  // VALUE1 fix: scatter X tick centre
                        }
                        // VALUE1: a Y tick is drawn only when it fits left of the canvas edge (a base axis always fits its 48 px)
                        const yTickText = yTickTexts[tick]
                        if (yLabelled) {
                            ctx.textAlign = "right"
                            ctx.textBaseline = "middle"
                            ctx.fillText(yTickText, layout.plotLeft - 5, y, Math.max(25, layout.plotLeft - 8))
                        }
                    }

                    if (root.showLegend && layout.groups.length) {
                        ctx.font = "9px sans-serif"
                        ctx.textAlign = "left"
                        ctx.textBaseline = "middle"
                        let legendX = layout.plotLeft
                        for (let i = 0; i < layout.groups.length; ++i) {
                            const label = root.blankName(layout.groups[i])
                            const itemWidth = Math.min(92, ctx.measureText(label).width) + 20
                            if (legendX + itemWidth > width - 4)
                                break
                            ctx.fillStyle = root.pieColor(i)
                            ctx.beginPath(); ctx.arc(legendX + 4, 14, 3.5, 0, Math.PI * 2); ctx.fill()
                            root.noteLegend(label, root.pieColor(i))
                            ctx.fillStyle = "#647382"
                            ctx.fillText(label, legendX + 11, 14, 78)
                            legendX += itemWidth
                        }
                    }

                    for (let i = 0; i < layout.points.length; ++i) {
                        const point = layout.points[i]
                        const highlighted = highlightedIds.indexOf(point.id) !== -1
                        ctx.globalAlpha = hasScatterHighlights && !highlighted ? 0.28 : 1
                        // UX3.4: one filled circle with a thin border in a darker tone of its own colour (no white halo ring)
                        ctx.fillStyle = root.pieColor(point.colorIndex)
                        ctx.beginPath(); ctx.arc(point.x, point.y, point.radius, 0, Math.PI * 2); ctx.fill()
                        root.noteMark(point.radius, point.radius)
                        ctx.strokeStyle = String(Qt.darker(root.pieColor(point.colorIndex), 1.35))
                        ctx.lineWidth = 0.75
                        ctx.stroke()
                        ctx.globalAlpha = 1
                        if (highlighted) {
                            ctx.strokeStyle = root.pieColor(point.colorIndex)
                            ctx.lineWidth = 2
                            ctx.beginPath(); ctx.arc(point.x, point.y, point.radius + 1.7, 0, Math.PI * 2); ctx.stroke()
                        }
                        if (root.showDataLabels) {
                            ctx.fillStyle = "#425466"
                            ctx.font = "9px sans-serif"
                            ctx.textAlign = "left"
                            ctx.textBaseline = "bottom"
                            const pointName = root.blankName(point.label)  // OI-509
                            if (root.claimText(ctx, pointName, point.x + 5, point.y - 4, 9))
                                ctx.fillText(pointName, point.x + 5, point.y - 4, 68)
                        }
                    }
                } else if (root.chartType === "treemap") {
                    const tiles = root.treemapLayout(values, padLeft, padTop, plotW, plotH)
                    if (!tiles.length) {
                        ctx.fillStyle = "#647382"
                        ctx.font = "11px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        ctx.fillText("No positive values to display.", width / 2, height / 2)
                        return
                    }
                    if (root.isSegmentedWaterfallOrTreemap() || root.isMeasureTiles())
                        root.drawStackLegend(ctx, width, values, padLeft)  // UX7.4: the Legend field's values; OI-248
                    const treemapLabels = []
                    for (let i = 0; i < tiles.length; ++i) {
                        const tile = tiles[i]
                        const highlighted = root.highlightedValue(tile.label) !== null
                        ctx.globalAlpha = hasHighlights && !highlighted ? 0.32 : 1
                        ctx.fillStyle = root.pieColor(tile.colourIndex !== undefined ? tile.colourIndex : i)  // UX7.4: a Legend field colours by legend value
                        ctx.fillRect(tile.x + 0.5, tile.y + 0.5,
                            Math.max(0, tile.width - 1), Math.max(0, tile.height - 1))
                            root.noteMark(Math.max(0, tile.width - 1), Math.max(0, tile.height - 1))
                        ctx.globalAlpha = 1
                        ctx.strokeStyle = "#ffffff"
                        ctx.lineWidth = 1.5
                        ctx.strokeRect(tile.x + 0.5, tile.y + 0.5,
                            Math.max(0, tile.width - 1), Math.max(0, tile.height - 1))
                        if (tile.width >= 36 && tile.height >= 24) {
                            const tileName = tile.legend !== undefined
                                    ? root.categoryText(tile.label) + " / " + root.categoryText(tile.legend)
                                    : root.categoryText(tile.label)
                            const label = root.showDataLabels
                                    ? tileName + " " + root.noteLabel(root.labelFor(tile.value, tile))
                                    : tileName
                            ctx.fillStyle = root.inkOn(
                                root.pieColor(tile.colourIndex !== undefined ? tile.colourIndex : i),
                                hasHighlights && !highlighted ? 0.32 : 1)
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = "middle"
                            // OI-062: the label is cut with "…" to fit inside the tile; a tile too small for three characters has none
                            const fitted = root.elideCanvasText(ctx, label, Math.max(1, tile.width - 8))
                            if (fitted.length) {
                                ctx.fillText(fitted, tile.x + tile.width / 2, tile.y + tile.height / 2)
                                treemapLabels.push({ text: fitted, full: label, tileWidth: tile.width })
                            }
                        }
                    }
                    root.lastTreemapLabels = treemapLabels
                    for (let i = 0; i < tiles.length; ++i)
                        root.markPickedRect(ctx, tiles[i].label, tiles[i].x, tiles[i].y, tiles[i].width, tiles[i].height)
                    // UX7.4: each category group (a Legend field splits it into pieces) is set apart by a wide white gutter
                    const groupsDrawn = []
                    for (let i = 0; i < tiles.length; ++i) {
                        const group = tiles[i].group
                        if (!group || groupsDrawn.indexOf(group) !== -1)
                            continue
                        groupsDrawn.push(group)
                        ctx.strokeStyle = "#ffffff"  // a wide white gutter: no dark colour that would count as a legend-less plot colour
                        ctx.lineWidth = 3.5
                        ctx.strokeRect(group.left + 1, group.top + 1, Math.max(0, group.width - 2), Math.max(0, group.height - 2))
                    }
                    root.lastTreemapGroups = groupsDrawn
                } else if (root.isClusteredLegend()) {
                    root.drawClustered(ctx, width, height, padLeft, padTop, plotW, plotH, zeroFrac, maxValue, hasHighlights)
                } else if (root.chartType === "pie" || root.chartType === "donut") {
                    const slices = []
                    let total = 0
                    for (let i = 0; i < values.length; ++i) {
                        const value = Math.max(0, Number(values[i].value) || 0)
                        if (value > 0) {
                            // UX2.2: a slice of a Legend and Details pie takes its colour from the Legend value
                            const colour = values[i].colorIndex !== undefined ? Number(values[i].colorIndex) : slices.length
                            slices.push({ label: String(values[i].label || ""), value: value, colour: colour })
                            total += value
                        }
                    }
                    if (!total) {
                        ctx.fillStyle = "#647382"
                        ctx.font = "11px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        ctx.fillText("No positive values to display.", width / 2, height / 2)
                        return
                    }
                    const geometry = root.pieGeometry(width, height)
                    let startAngle = -Math.PI / 2
                    const picked = []  // UX10.2
                    for (let i = 0; i < slices.length; ++i) {
                        const fraction = slices[i].value / total
                        const endAngle = startAngle + fraction * Math.PI * 2
                        if (root.isPicked(slices[i].label))
                            picked.push({ label: slices[i].label, from: startAngle, to: endAngle })
                        const markRadius = geometry.radius * (root.chartType === "donut" ? 0.74 : 0.65)
                        root.noteClickMark(slices[i].label, geometry.centerX + Math.cos((startAngle + endAngle) / 2) * markRadius,
                                           geometry.centerY + Math.sin((startAngle + endAngle) / 2) * markRadius)
                        const highlighted = root.highlightedValue(slices[i].label) !== null
                        ctx.beginPath()
                        ctx.moveTo(geometry.centerX, geometry.centerY)
                        ctx.arc(geometry.centerX, geometry.centerY, geometry.radius, startAngle, endAngle, false)
                        ctx.closePath()
                        ctx.globalAlpha = hasHighlights && !highlighted ? 0.28 : 1
                        ctx.fillStyle = root.pieColor(slices[i].colour)
                        ctx.fill()
                        root.noteMark(fraction * geometry.radius, geometry.radius)
                        ctx.globalAlpha = 1
                        // UX5.6: the white 1.5 px edge is drawn only on a slice whose rim is at least 4 px long; with hundreds of
                        // slices the edges covered the fills and the pie drew white
                        if (fraction * Math.PI * 2 * geometry.radius >= 4) {
                            ctx.strokeStyle = "#ffffff"
                            ctx.lineWidth = 1.5
                            ctx.stroke()
                        }

                        if (root.showDataLabels && fraction >= 0.06) {
                            const middleAngle = startAngle + (endAngle - startAngle) / 2
                            const labelRadius = geometry.radius * (root.chartType === "donut" ? 0.72 : 0.64)
                            const labelX = geometry.centerX + Math.cos(middleAngle) * labelRadius
                            const labelY = geometry.centerY + Math.sin(middleAngle) * labelRadius
                            ctx.fillStyle = root.inkOn(root.pieColor(slices[i].colour), hasHighlights && !highlighted ? 0.28 : 1)
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = "middle"
                            ctx.fillText(Math.round(fraction * 100) + "%", labelX, labelY)
                            root.lastPieLabels = root.lastPieLabels.concat([Math.round(fraction * 100) + "%"])
                        }
                        startAngle = endAngle
                    }
                    if (root.chartType === "donut") {
                        ctx.beginPath()
                        ctx.arc(geometry.centerX, geometry.centerY, geometry.radius * 0.48, 0, Math.PI * 2)
                        ctx.fillStyle = "#ffffff"
                        ctx.fill()
                        ctx.fillStyle = "#425466"
                        ctx.font = "11px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        ctx.fillText(root.noteLabel(root.valueLabel(total)), geometry.centerX, geometry.centerY)
                    }
                    for (let i = 0; i < picked.length; ++i)
                        root.markPickedSlice(ctx, picked[i].label, geometry, picked[i].from, picked[i].to,
                                             root.chartType === "donut" ? geometry.radius * 0.48 : 0)
                    if (root.showLegend) {
                        const rowHeight = 18
                        const fitRows = Math.max(1, Math.floor((height - 8) / rowHeight))
                        // OI-302: the "…" that says more slices exist takes the last row that fits (it was drawn one row below the last entry
                        // and, in a card whose height left under 10 px there, fell outside the canvas: 11 entries for 12 slices, no sign)
                        const maxRows = slices.length > fitRows ? Math.max(1, fitRows - 1) : fitRows
                        ctx.font = "10px sans-serif"
                        ctx.textAlign = "left"
                        ctx.textBaseline = "middle"
                        for (let i = 0; i < Math.min(slices.length, maxRows); ++i) {
                            const y = 9 + i * rowHeight
                            ctx.fillStyle = root.pieColor(slices[i].colour)
                            ctx.fillRect(geometry.legendX, y + 2, 8, 8)
                            // OI-346: the blank category is named, as on the multi-row card
                            const sliceName = root.categoryText(slices[i].label)
                            root.noteLegend(sliceName, root.pieColor(slices[i].colour))
                            ctx.fillStyle = "#647382"
                            // UX5.6: this Qt build ignores fillText maxWidth, so a long name is cut with an ellipsis to the room left
                            const legendMeasure = function(text) { return ctx.measureText(text).width }
                            const legendText = root.fitText(sliceName, Math.max(1, width - geometry.legendX - 15), legendMeasure)
                            ctx.fillText(legendText, geometry.legendX + 13, y + 6)
                            root.lastPieLegendRects = root.lastPieLegendRects.concat([{ text: legendText, right: geometry.legendX + 13 + legendMeasure(legendText), canvas: width }])
                        }
                        if (slices.length > maxRows) {
                            ctx.fillStyle = "#647382"
                            ctx.fillText("…", geometry.legendX + 13, 9 + maxRows * rowHeight + 6)
                        }
                    }
                } else if (root.chartType === "funnel") {
                    const step = plotH / values.length
                    // UX5.6 (funnel_S07): 600 tiers in a 250 px card gave 5 px tiers 0.4 px apart, each hidden by the next one's white edge (a white card).
                    // A tier under 4 px apart is dense: tiers touch (at least 1 px tall), no white edge, and only every k-th tier is labelled (k = 12 px / step).
                    const dense = step < 4
                    const segmentHeight = dense ? Math.max(1, step) : Math.max(5, step * 0.76)
                    root.lastDrawnFunnelLabels = []
                    root.drawStackLegend(ctx, width, values, padLeft)
                    for (let i = 0; i < values.length; ++i) {
                        const value = Math.max(0, Number(values[i].value) || 0)
                        const previousValue = i === 0
                                ? value
                                : Math.max(0, Number(values[i - 1].value) || 0)
                        const topWidth = plotW * previousValue / maxValue
                        const bottomWidth = plotW * value / maxValue
                        const top = dense ? padTop + i * step : padTop + i * step + (step - segmentHeight) / 2
                        const highlighted = root.highlightedValue(values[i].label) !== null
                        ctx.globalAlpha = hasHighlights && !highlighted ? 0.3 : 1
                        if (root.isSegmentedFunnel()) {
                            root.drawFunnelBands(ctx, values[i].segments || [], value, padLeft, plotW,
                                topWidth, bottomWidth, top, segmentHeight)
                        } else {
                            ctx.beginPath()
                            ctx.moveTo(padLeft + (plotW - topWidth) / 2, top)
                            ctx.lineTo(padLeft + (plotW + topWidth) / 2, top)
                            ctx.lineTo(padLeft + (plotW + bottomWidth) / 2, top + segmentHeight)
                            ctx.lineTo(padLeft + (plotW - bottomWidth) / 2, top + segmentHeight)
                            ctx.closePath()
                            ctx.fillStyle = root.pieColor(i)
                            ctx.fill()
                            root.noteMark(topWidth + bottomWidth, segmentHeight)
                            if (!dense) {
                                ctx.strokeStyle = "#ffffff"
                                ctx.lineWidth = 1.5
                                ctx.stroke()
                            }
                        }
                        root.markPickedRect(ctx, values[i].label, padLeft + (plotW - topWidth) / 2, top, topWidth, segmentHeight)
                        ctx.globalAlpha = 1
                        // dense: one label per 12 px of height (a name every k-th tier), not one on top of another
                        if (dense && i % Math.max(1, Math.ceil(12 / step)) !== 0)
                            continue

                        // OI-449: the ink of the tier's colour; a split tier inks each part of the text by its band
                        const inkAlpha = hasHighlights && !highlighted ? 0.3 : 1
                        if (!root.isSegmentedFunnel())
                            ctx.fillStyle = root.inkOn(root.pieColor(i), inkAlpha)
                        ctx.font = "10px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        const measureSegment = function(text) { return ctx.measureText(text).width }
                        const midWidth = (topWidth + bottomWidth) / 2
                        const centreX = padLeft + plotW / 2
                        const putText = function(text, y) {
                            if (root.isSegmentedFunnel())
                                root.fillTierText(ctx, text, centreX, y, { centre: centreX, top: top, height: segmentHeight,
                                    topWidth: topWidth, bottomWidth: bottomWidth }, values[i].segments || [], value, inkAlpha)
                            else
                                ctx.fillText(text, centreX, y)
                        }
                        // UX3.4: a tall split tier keeps its name in the upper part and the band numbers in the lower part
                        const labelY = root.isSegmentedFunnel() && root.showDataLabels && segmentHeight >= 28
                                ? top + segmentHeight * 0.3 : top + segmentHeight / 2
                        const numberText = root.showDataLabels ? root.labelFor(value, values[i]) : ""
                        if (root.showDataLabels && root.isFormattedItem(values[i])) {
                            // FMT2 whole-number rule: a formatted number is drawn only when all of it is inside the
                            // segment: beside the (shortened) name, else centred alone, else the name alone.
                            const inner = root.funnelInnerWidth(topWidth, bottomWidth, segmentHeight)
                            const numberShown = measureSegment(numberText) <= inner
                            let line = ""
                            if (numberShown) {
                                const tail = "  " + root.noteLabel(numberText)
                                const name = root.fitText(root.categoryText(values[i].label),
                                    Math.max(0, inner - measureSegment(tail)), measureSegment)
                                line = name !== "" && measureSegment(name + tail) <= inner ? name + tail : numberText
                            } else {
                                line = root.fitText(root.categoryText(values[i].label), midWidth, measureSegment)
                            }
                            putText(line, labelY)
                            root.lastDrawnFunnelLabels = root.lastDrawnFunnelLabels.concat([line])
                        } else {
                            const tail = root.showDataLabels ? "  " + root.noteLabel(numberText) : ""
                            const name = root.fitText(root.categoryText(values[i].label),
                                Math.max(0, midWidth - measureSegment(tail)), measureSegment)
                            putText(name + tail, labelY)
                            root.lastDrawnFunnelLabels = root.lastDrawnFunnelLabels.concat([name + tail])
                        }
                    }
                } else if (root.chartType === "ribbon") {
                    const step = plotW / values.length
                    const segmentLabels = (values[0].segments || []).map(function(segment) {
                        return String(segment.label || "")
                    })
                    const topBySegment = []
                    const bottomBySegment = []
                    const highlightTopBySegment = []
                    const highlightBottomBySegment = []
                    const labelBySegment = []
                    root.drawStackLegend(ctx, width, values, padLeft)
                    // UX6.1 CG-004: a value axis with tick numbers over the tallest column (a ribbon's columns are absolute stacks, as in
                    // Power BI; from docs, not measured), drawn like the stacked area's axis
                    let tallest = 0
                    for (let t = 0; t < values.length; ++t) {
                        tallest = Math.max(tallest, (values[t].segments || []).reduce(function(total, segment) {
                            return total + Math.max(0, Number(segment.value) || 0)
                        }, 0))
                    }
                    const ribbonAxis = root.stackedAxis(tallest, 0, false)
                    const ribbonScale = ribbonAxis.max > 0 ? ribbonAxis.max : 1
                    const ribbonUnit = root.chooseAxisUnit(ribbonAxis.ticks)
                    root.drawStackedAxis(ctx, { padLeft: padLeft, padTop: padTop, plotW: plotW, plotH: plotH }, ribbonAxis, false)
                    for (let j = 0; j < segmentLabels.length; ++j) {
                        topBySegment.push([])
                        bottomBySegment.push([])
                        highlightTopBySegment.push([])
                        highlightBottomBySegment.push([])
                        labelBySegment.push([])
                    }
                    for (let i = 0; i < values.length; ++i) {
                        const ordered = (values[i].segments || []).slice().sort(function(left, right) {
                            const difference = (Number(right.value) || 0) - (Number(left.value) || 0)
                            return difference || String(left.label).localeCompare(String(right.label))
                        })
                        const rowTotal = ordered.reduce(function(total, segment) {
                            return total + Math.max(0, Number(segment.value) || 0)
                        }, 0)
                        let cumulative = 0
                        const x = padLeft + step * (i + 0.5)
                        for (let k = 0; k < ordered.length; ++k) {
                            const segment = ordered[k]
                            const segmentIndex = segmentLabels.indexOf(String(segment.label || ""))
                            if (segmentIndex < 0)
                                continue
                            const rawValue = Math.max(0, Number(segment.value) || 0)
                            const height = rowTotal > 0 ? plotH * rawValue / ribbonScale : 0
                            const bottomY = padTop + plotH - plotH * cumulative / ribbonScale
                            const topY = bottomY - height
                            topBySegment[segmentIndex][i] = { x: x, y: topY }
                            bottomBySegment[segmentIndex][i] = { x: x, y: bottomY }
                            labelBySegment[segmentIndex][i] = {
                                x: x, y: (topY + bottomY) / 2, height: height, value: rawValue,
                                item: segment,  // FMT2: the original segment, so a clamped value keeps the raw label
                            }
                            const highlighted = root.highlightedSegmentValue(values[i].label, segment.label)
                            const highlightedHeight = highlighted === null || rowTotal <= 0
                                    ? 0
                                    : plotH * Math.min(highlighted, rawValue) / ribbonScale
                            highlightTopBySegment[segmentIndex][i] = {
                                x: x, y: bottomY - highlightedHeight,
                            }
                            highlightBottomBySegment[segmentIndex][i] = { x: x, y: bottomY }
                            cumulative += rawValue  // UX3.4: value units (it was pixels, so the second segment of a column was drawn off the plot)
                        }
                    }

                    // UX3.4: ranked ribbons between opaque stacked columns: each category is a column of opaque segments and a
                    // translucent band of the same colour joins a segment's right edge to its left edge in the next category.
                    const columnW = Math.max(6, step * 0.46)
                    for (let j = 0; j < segmentLabels.length; ++j) {
                        const topPoints = topBySegment[j]
                        const bottomPoints = bottomBySegment[j]
                        const highlightTop = highlightTopBySegment[j]
                        const highlightBottom = highlightBottomBySegment[j]
                        for (let i = 0; i + 1 < values.length; ++i) {
                            if (!topPoints[i] || !topPoints[i + 1])
                                continue
                            ctx.beginPath()
                            ctx.moveTo(topPoints[i].x + columnW / 2, topPoints[i].y)
                            ctx.lineTo(topPoints[i + 1].x - columnW / 2, topPoints[i + 1].y)
                            ctx.lineTo(bottomPoints[i + 1].x - columnW / 2, bottomPoints[i + 1].y)
                            ctx.lineTo(bottomPoints[i].x + columnW / 2, bottomPoints[i].y)
                            ctx.closePath()
                            ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                            ctx.globalAlpha = hasHighlights ? 0.6 : 0.4
                            ctx.fill()
                            root.noteMark(topPoints[i + 1].x - topPoints[i].x - columnW, Math.max(bottomPoints[i].y - topPoints[i].y, bottomPoints[i + 1].y - topPoints[i + 1].y))
                            ctx.globalAlpha = 1
                        }
                        for (let i = 0; i < values.length; ++i) {
                            if (!topPoints[i])
                                continue
                            const columnX = topPoints[i].x - columnW / 2
                            const columnHeight = Math.max(0, bottomPoints[i].y - topPoints[i].y)
                            ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                            ctx.fillRect(columnX, topPoints[i].y, columnW, columnHeight)
                            root.noteMark(columnW, columnHeight)
                            root.markPickedRect(ctx, values[i].label, columnX, topPoints[i].y, columnW, columnHeight)
                            if (hasHighlights && highlightTop[i] && bottomPoints[i].y > highlightTop[i].y) {
                                ctx.fillStyle = root.pieColor(j)
                                ctx.fillRect(columnX, highlightTop[i].y, columnW, bottomPoints[i].y - highlightTop[i].y)
                            }
                        }

                        if (root.showDataLabels) {
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = "middle"
                            for (let i = 0; i < labelBySegment[j].length; ++i) {
                                const labelPoint = labelBySegment[j][i]
                                if (!labelPoint)
                                    continue
                                const labelText = root.labelFor(labelPoint.value, labelPoint.item)
                                const shown = root.fittingLabel(ctx, labelText, labelPoint.value, labelPoint.item, ribbonUnit, columnW)
                                ctx.textBaseline = "middle"
                                if (labelPoint.height >= 18 && shown !== "" && root.wholeLabelFits(ctx, shown, labelPoint.x, columnW, width)) {
                                    // OI-449: with a highlight the column is grey above the highlighted part
                                    const coloured = !hasHighlights || (highlightTop[i] && labelPoint.y >= highlightTop[i].y)
                                    ctx.fillStyle = root.inkOn(coloured ? root.pieColor(j) : "#d4dce3")
                                    root.drawValueLabel(ctx, shown, labelPoint.x, labelPoint.y)
                                } else if (root.isOneSeries(values)) {
                                    const end = root.fittingLabel(ctx, labelText, labelPoint.value, labelPoint.item, ribbonUnit, step - 4)
                                    if (end !== "")
                                        root.drawEndLabel(ctx, end, labelPoint.x, labelPoint.y - labelPoint.height / 2,
                                            labelPoint.y + labelPoint.height / 2, labelPoint.value < 0)
                                }
                            }
                        }
                    }

                    ctx.fillStyle = "#647382"
                    const bottomLabels = root.layoutCategoryAxisLabels(ctx, values,
                        values.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                    for (let k = 0; k < bottomLabels.length; ++k)
                        root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, padTop + plotH + 5)
                } else if (root.chartType === "waterfall") {
                    // UX3.4: increase / decrease / total colours, a nice value axis and a Total bar after the deltas
                    const model = root.waterfallModel(values)
                    const axis = model.axis
                    const span = axis.max - axis.min > 0 ? axis.max - axis.min : 1
                    const yFor = function(value) {
                        return padTop + plotH * (axis.max - value) / span
                    }
                    root.drawStackedAxis(ctx, { padLeft: padLeft, padTop: padTop, plotW: plotW, plotH: plotH }, axis, false)
                    if (root.isSegmentedWaterfallOrTreemap())
                        root.drawStackLegend(ctx, width, values, padLeft)  // UX7.4: the Breakdown field's values
                    const zeroY = yFor(0)
                    ctx.strokeStyle = "#83909b"
                    ctx.lineWidth = 1.2
                    ctx.beginPath(); ctx.moveTo(padLeft, zeroY); ctx.lineTo(width - padRight, zeroY); ctx.stroke()
                    const barCount = values.length + 1
                    const step = plotW / barCount
                    const barW = Math.max(5, step * 0.56)
                    for (let i = 0; i < barCount; ++i) {
                        const isTotal = i === values.length
                        const x = padLeft + i * step + (step - barW) / 2
                        const delta = isTotal ? model.total : (Number(values[i].value) || 0)
                        const end = model.ends[i]
                        const top = yFor(Math.max(model.starts[i], end))
                        const bottom = yFor(Math.min(model.starts[i], end))
                        const height = Math.max(1, bottom - top)
                        const pieces = isTotal ? [] : (values[i].segments || [])
                        if (pieces.length) {
                            // UX7.4: the step is split into one piece per Breakdown value, each in its breakdown (legend) colour; the pieces add up to the step.
                            let upCursor = model.starts[i]
                            let downCursor = model.starts[i]
                            for (let j = 0; j < pieces.length; ++j) {
                                const pieceValue = Number(pieces[j].value) || 0
                                if (pieceValue === 0)
                                    continue
                                // a piece never overlaps another: positive pieces stack up from the step start, negative ones down from it
                                const from = pieceValue > 0 ? upCursor : downCursor
                                const pieceTop = yFor(Math.max(from, from + pieceValue))
                                const pieceBottom = yFor(Math.min(from, from + pieceValue))
                                ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                                ctx.fillRect(x, pieceTop, barW, Math.max(1, pieceBottom - pieceTop))
                                root.noteMark(barW, pieceBottom - pieceTop)
                                root.lastWaterfallPieces = root.lastWaterfallPieces.concat([{
                                    category: String(values[i].label), breakdown: String(pieces[j].label), value: pieceValue,
                                    x: x, y: pieceTop, w: barW, h: Math.max(1, pieceBottom - pieceTop) }])
                                if (pieceValue > 0) upCursor += pieceValue; else downCursor += pieceValue
                            }
                        } else {
                            ctx.fillStyle = hasHighlights ? "#d4dce3" : root.waterfallColour(delta, isTotal)
                            ctx.fillRect(x, top, barW, height)
                            root.noteMark(barW, height)
                        }
                        if (!isTotal) root.markPickedRect(ctx, values[i].label, x, top, barW, height)
                        const highlighted = isTotal ? null : root.highlightedValue(values[i].label)
                        if (highlighted !== null) {
                            const highlightedEnd = model.starts[i] + highlighted
                            const highlightTop = yFor(Math.max(model.starts[i], highlightedEnd))
                            const highlightBottom = yFor(Math.min(model.starts[i], highlightedEnd))
                            ctx.fillStyle = root.waterfallColour(highlighted, false)
                            ctx.fillRect(x, highlightTop, barW, Math.max(1, highlightBottom - highlightTop))
                        }
                        if (i + 1 < barCount) {
                            const connectorY = yFor(end)
                            ctx.strokeStyle = "#9da8b1"
                            ctx.lineWidth = 1
                            ctx.beginPath()
                            ctx.moveTo(x + barW, connectorY)
                            ctx.lineTo(padLeft + (i + 1) * step + (step - barW) / 2, connectorY)
                            ctx.stroke()
                        }
                        // the Total bar has no number label: a formatted number (FMT2) has no text for the sum, so it is read on the axis
                        if (root.showDataLabels && !isTotal) {
                            ctx.fillStyle = "#425466"
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = delta >= 0 ? "bottom" : "top"
                            root.drawValueLabel(ctx, root.labelFor(delta, values[i]),
                                x + barW / 2, delta >= 0 ? Math.max(10, top - 3) : bottom + 3)
                        }
                    }

                    ctx.fillStyle = "#647382"
                    const axisValues = values.concat([{ label: "Total", value: model.total }])
                    const bottomLabels = root.layoutCategoryAxisLabels(ctx, axisValues,
                        axisValues.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                    for (let k = 0; k < bottomLabels.length; ++k)
                        root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, padTop + plotH + 5)
                } else if (root.isStackedArea()) {
                    const hundredPercent = root.isHundredPercent()
                    // UX5.2 (CG-004): the nice tick range of the tallest stack, with tick texts (a 100% chart ends at 100%)
                    const areaAxis = root.stackedAxis(root.stackedExtent(values).top, 0, hundredPercent)
                    const scaleValue = areaAxis.max > 0 ? areaAxis.max : (hundredPercent ? 100 : maxValue)
                    const step = plotW / values.length
                    const areaSegments = values[0].segments || []
                    root.drawStackLegend(ctx, width, values, padLeft)
                    root.drawStackedAxis(ctx, { padLeft: padLeft, padTop: padTop, plotW: plotW, plotH: plotH }, areaAxis, false)
                    const areaLabels = []  // OI-351: drawn after every fill, so no later area paints over a label
                    for (let j = 0; j < areaSegments.length; ++j) {
                        const topPoints = []
                        const bottomPoints = []
                        const highlightedTop = []
                        const highlightedBottom = []
                        const labelPoints = []
                        let hasSegmentHighlight = false
                        for (let i = 0; i < values.length; ++i) {
                            const rowSegments = values[i].segments || []
                            const rowTotal = Number(values[i].value) || 1
                            let baseValue = 0
                            for (let prior = 0; prior < j; ++prior) {
                                const previous = Math.max(0, Number(rowSegments[prior] ? rowSegments[prior].value : 0) || 0)
                                baseValue += hundredPercent ? 100 * previous / rowTotal : previous
                            }
                            const rawValue = Math.max(0, Number(rowSegments[j] ? rowSegments[j].value : 0) || 0)
                            const value = hundredPercent ? 100 * rawValue / rowTotal : rawValue
                            const x = padLeft + step * (i + 0.5)
                            const baselineY = padTop + plotH - plotH * baseValue / scaleValue
                            const topY = padTop + plotH - plotH * (baseValue + value) / scaleValue
                            topPoints.push({ x: x, y: topY })
                            bottomPoints.push({ x: x, y: baselineY })
                            labelPoints.push({ x: x, y: (baselineY + topY) / 2, height: baselineY - topY })

                            const highlighted = root.highlightedSegmentValue(values[i].label, areaSegments[j].label)
                            const highlightValue = highlighted === null ? 0
                                    : (hundredPercent
                                        ? 100 * Math.min(highlighted, rawValue) / rowTotal
                                        : Math.min(highlighted, rawValue))
                            if (highlightValue > 0)
                                hasSegmentHighlight = true
                            highlightedBottom.push({ x: x, y: baselineY })
                            highlightedTop.push({
                                x: x,
                                y: padTop + plotH - plotH * (baseValue + highlightValue) / scaleValue,
                            })
                        }

                        if (topPoints.length === 1) {
                            // UX3.3: one category (values with no axis) is a band across the whole plot, not a zero-width area
                            topPoints[0].x = padLeft
                            bottomPoints[0].x = padLeft
                            topPoints.push({ x: padLeft + plotW, y: topPoints[0].y })
                            bottomPoints.push({ x: padLeft + plotW, y: bottomPoints[0].y })
                        }
                        ctx.beginPath()
                        ctx.moveTo(topPoints[0].x, topPoints[0].y)
                        for (let i = 1; i < topPoints.length; ++i)
                            ctx.lineTo(topPoints[i].x, topPoints[i].y)
                        for (let i = bottomPoints.length - 1; i >= 0; --i)
                            ctx.lineTo(bottomPoints[i].x, bottomPoints[i].y)
                        ctx.closePath()
                        ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                        ctx.globalAlpha = 0.9  // UX3.4: stacked areas do not overlap, so the fill keeps the legend colour (was 0.5)
                        ctx.fill()
                        root.noteBand(topPoints, bottomPoints, 0)
                        for (let i = 0; i < values.length; ++i)
                            if (topPoints[i]) root.markPickedPoint(ctx, values[i].label, topPoints[i].x, topPoints[i].y)
                        ctx.globalAlpha = 1

                        if (hasHighlights && hasSegmentHighlight) {
                            ctx.beginPath()
                            ctx.moveTo(highlightedTop[0].x, highlightedTop[0].y)
                            for (let i = 1; i < highlightedTop.length; ++i)
                                ctx.lineTo(highlightedTop[i].x, highlightedTop[i].y)
                            for (let i = highlightedBottom.length - 1; i >= 0; --i)
                                ctx.lineTo(highlightedBottom[i].x, highlightedBottom[i].y)
                            ctx.closePath()
                            ctx.fillStyle = root.pieColor(j)
                            ctx.globalAlpha = 0.9
                            ctx.fill()
                            ctx.globalAlpha = 1
                        }

                        if (root.showDataLabels) {
                            for (let i = 0; i < labelPoints.length; ++i) {
                                if (labelPoints[i].height < (root.panelKeys.length ? 12 : 18))  // OI-433: a plate is 12 px
                                    continue
                                const segmentValue = Number((values[i].segments || [])[j].value) || 0
                                const labelValue = hundredPercent
                                        ? 100 * segmentValue / (Number(values[i].value) || 1)
                                        : segmentValue
                                // FMT2: a 100% share is never labelFor (its number is not the raw value)
                                const labelText = hundredPercent
                                        ? root.shareLabel(labelValue)  // SHARE1
                                        : root.labelFor(labelValue, (values[i].segments || [])[j])
                                areaLabels.push({ text: labelText, x: labelPoints[i].x, y: labelPoints[i].y })
                            }
                        }
                    }
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "middle"
                    for (let k = 0; k < areaLabels.length; ++k)
                        root.drawPlatedLabel(ctx, areaLabels[k].text, areaLabels[k].x, areaLabels[k].y)

                    ctx.fillStyle = "#647382"
                    const bottomLabels = root.panelKeys.length ? [] : root.layoutCategoryAxisLabels(ctx, values,
                        values.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                    for (let k = 0; k < bottomLabels.length; ++k)
                        root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, padTop + plotH + 5)
                } else if (root.isStacked() && root.signedStackPath()) {
                    root.drawSignedStack(ctx, width, height, hasHighlights)  // CLICK2: negative numbers
                    root.drawPendingPlates(ctx)
                } else if (root.isStacked()) {
                    const horizontal = root.chartType === "stackedBar" || root.chartType === "bar100"
                    const hundredPercent = root.isHundredPercent()
                    // UX3.3: the scale is the nice tick range of the largest stack, so the longest stack ends inside the plot
                    const stackAxis = root.stackedAxisType()
                            ? root.stackedAxis(root.stackedExtent(values).top, 0, hundredPercent) : null
                    const scaleValue = stackAxis ? stackAxis.max : (hundredPercent ? 100 : maxValue)
                    const stackUnit = root.chooseAxisUnit(stackAxis ? stackAxis.ticks : scaleValue)
                    const stackOneSeries = root.stackedAxisType() && root.isOneSeries(values)
                    // AXIS2: the legend stays at the base 38 when the side labels widen the plot
                    root.drawStackLegend(ctx, width, values, horizontal ? 38 + root.axisTitleLeftPad : padLeft)
                    if (stackAxis)
                        root.drawStackedAxis(ctx, { padLeft: padLeft, padTop: padTop, plotW: plotW, plotH: plotH },
                                             stackAxis, horizontal)

                    if (horizontal) {
                        const step = plotH / values.length
                        const labelStride = Math.max(1, Math.ceil(12 / step))
                        ctx.font = "10px sans-serif"
                        ctx.textAlign = "right"
                        ctx.textBaseline = "middle"
                        const sideDrawn = []
                        for (let i = 0; i < values.length; ++i) {
                            const y = padTop + i * step + step * 0.18
                            const barH = Math.max(3, step * 0.64)
                            const rowTotal = Number(values[i].value) || 1
                            let cumulative = 0
                            const segments = values[i].segments || []
                            for (let j = 0; j < segments.length; ++j) {
                                const rawValue = Math.max(0, Number(segments[j].value) || 0)
                                const value = hundredPercent ? 100 * rawValue / rowTotal : rawValue
                                const start = plotW * cumulative / scaleValue
                                const barW = plotW * value / scaleValue
                                ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                                ctx.fillRect(padLeft + start, y, barW, barH)
                                root.noteMark(barW, barH)
                                const highlighted = root.highlightedSegmentValue(values[i].label, segments[j].label)
                                if (highlighted !== null && highlighted > 0) {
                                    const highlightValue = hundredPercent
                                            ? 100 * Math.min(highlighted, rawValue) / rowTotal
                                            : Math.min(highlighted, rawValue)
                                    ctx.fillStyle = root.pieColor(j)
                                    ctx.fillRect(
                                        padLeft + start, y,
                                        plotW * highlightValue / scaleValue, barH
                                    )
                                }
                                if (barW > 0)
                                    root.markPickedRect(ctx, values[i].label, padLeft + start, y, barW, barH)
                                if (root.showDataLabels) {
                                    const hlW = highlighted !== null && highlighted > 0
                                            ? plotW * (hundredPercent ? 100 * Math.min(highlighted, rawValue) / rowTotal
                                                : Math.min(highlighted, rawValue)) / scaleValue : 0
                                    root.stackBarLabel(ctx, hundredPercent, value, segments[j],
                                        padLeft + start, y, barW, barH, width,
                                        root.colourUnder(root.pieColor(j), hasHighlights,
                                            { x: padLeft + start, y: y, w: hlW, h: barH },
                                            padLeft + start + barW / 2, y + barH / 2))
                                    ctx.textAlign = "right"
                                }
                                cumulative += hundredPercent ? value : rawValue
                            }
                            if (i % labelStride === 0) {
                                const sideText = root.sideLabelText(values[i].label, padLeft)  // AXIS2: drawn rows only
                                ctx.textAlign = "right"
                                ctx.fillStyle = "#647382"
                                ctx.fillText(sideText, padLeft - 5, y + barH / 2, padLeft - 8 - root.axisTitleLeftPad)
                                if (sideText !== "")
                                    sideDrawn.push(sideText)
                            }
                        }
                        root.drawPendingPlates(ctx)
                        root.lastDrawnAxisLabels = sideDrawn
                    } else {
                        const step = plotW / values.length
                        const showLabel = []
                        const bottomLabels = root.layoutCategoryAxisLabels(ctx, values,
                            values.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                        for (let k = 0; k < bottomLabels.length; ++k)
                            showLabel[bottomLabels[k].index] = bottomLabels[k]
                        for (let i = 0; i < values.length; ++i) {
                            const barW = Math.max(5, step * 0.56)
                            const x = padLeft + i * step + (step - barW) / 2
                            const rowTotal = Number(values[i].value) || 1
                            let cumulative = 0
                            const segments = values[i].segments || []
                            for (let j = 0; j < segments.length; ++j) {
                                const rawValue = Math.max(0, Number(segments[j].value) || 0)
                                const value = hundredPercent ? 100 * rawValue / rowTotal : rawValue
                                const segmentHeight = plotH * value / scaleValue
                                const y = padTop + plotH - plotH * (cumulative + value) / scaleValue
                                ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                                ctx.fillRect(x, y, barW, segmentHeight)
                                root.noteMark(barW, segmentHeight)
                                const highlighted = root.highlightedSegmentValue(values[i].label, segments[j].label)
                                if (highlighted !== null && highlighted > 0) {
                                    const highlightValue = hundredPercent
                                            ? 100 * Math.min(highlighted, rawValue) / rowTotal
                                            : Math.min(highlighted, rawValue)
                                    const highlightedHeight = plotH * highlightValue / scaleValue
                                    ctx.fillStyle = root.pieColor(j)
                                    ctx.fillRect(x, y + segmentHeight - highlightedHeight, barW, highlightedHeight)
                                }
                                if (segmentHeight > 0)
                                    root.markPickedRect(ctx, values[i].label, x, y, barW, segmentHeight)
                                if (root.showDataLabels && segmentHeight > 0) {
                                    const hlH = highlighted !== null && highlighted > 0
                                            ? plotH * (hundredPercent ? 100 * Math.min(highlighted, rawValue) / rowTotal
                                                : Math.min(highlighted, rawValue)) / scaleValue : 0
                                    root.stackColumnLabel(ctx, hundredPercent, value, segments[j], stackUnit,
                                        x, y, barW, segmentHeight, step, stackOneSeries, width,
                                        root.colourUnder(root.pieColor(j), hasHighlights,
                                            { x: x, y: y + segmentHeight - hlH, w: barW, h: hlH },
                                            x + barW / 2, y + segmentHeight / 2))
                                }
                                cumulative += hundredPercent ? value : rawValue
                            }
                            if (showLabel[i]) {
                                ctx.fillStyle = "#647382"
                                ctx.font = "10px sans-serif"
                                ctx.textAlign = "center"
                                ctx.textBaseline = "top"
                                root.drawAxisText(ctx, showLabel[i].text, showLabel[i].x, padTop + plotH + 5)
                            }
                        }
                        if (root.chartType === "lineStackedColumn" && values.length) {
                            const linePoints = []
                            for (let i = 0; i < values.length; ++i) {
                                let matched = null
                                for (let j = 0; j < lineValues.length; ++j) {
                                    if (String(lineValues[j].label) === String(values[i].label)) {
                                        matched = lineValues[j]
                                        break
                                    }
                                }
                                if (matched) {
                                    linePoints.push({
                                        label: values[i].label,
                                        value: Number(matched.value) || 0,
                                        text: matched.text,
                                        x: padLeft + step * (i + 0.5),
                                    })
                                }
                            }
                            ctx.strokeStyle = hasHighlights ? "#b8c2cc" : "#C65911"
                            ctx.lineWidth = 2.5
                            ctx.beginPath()
                            for (let i = 0; i < linePoints.length; ++i) {
                                const y = padTop + plotH - plotH * (zeroFrac + linePoints[i].value / maxValue)
                                if (i === 0) ctx.moveTo(linePoints[i].x, y); else ctx.lineTo(linePoints[i].x, y)
                                if (i > 0) root.noteLine(linePoints[i - 1].x, padTop + plotH - plotH * (zeroFrac + linePoints[i - 1].value / maxValue), linePoints[i].x, y, ctx.lineWidth)
                            }
                            ctx.stroke()
                            for (let i = 0; i < linePoints.length; ++i) {
                                const point = linePoints[i]
                                const y = padTop + plotH - plotH * (zeroFrac + point.value / maxValue)
                                ctx.fillStyle = hasHighlights ? "#b8c2cc" : "#C65911"
                                ctx.beginPath(); ctx.arc(point.x, y, 3.5, 0, Math.PI * 2); ctx.fill()
                                root.noteDot(point.x, y, 3.5)
                                root.markPickedPoint(ctx, point.label, point.x, y)
                                const selectedValue = root.highlightedLineValue(point.label)
                                if (selectedValue !== null) {
                                    const selectedY = padTop + plotH - plotH * (zeroFrac + selectedValue / maxValue)
                                    ctx.fillStyle = "#C65911"
                                    ctx.beginPath(); ctx.arc(point.x, selectedY, 4.5, 0, Math.PI * 2); ctx.fill()
                                }
                                if (root.showDataLabels) {
                                    ctx.fillStyle = "#425466"
                                    ctx.font = "10px sans-serif"
                                    ctx.textAlign = "center"
                                    ctx.textBaseline = "bottom"
                                    root.drawPointLabel(ctx, root.labelFor(point.value, point), point.x, y)
                                }
                            }
                        }
                    }
                } else if (root.chartType === "line") {
                    ctx.strokeStyle = hasHighlights ? "#b8c2cc" : color
                    ctx.lineWidth = 2
                    ctx.beginPath()
                    let previousY = 0
                    for (let i = 0; i < values.length; ++i) {
                        const x = padLeft + plotW * (i + 0.5) / values.length
                        const y = padTop + plotH - plotH * (zeroFrac + (Number(values[i].value) || 0) / maxValue)
                        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
                        if (i > 0) root.noteLine(x - plotW / values.length, previousY, x, y, ctx.lineWidth)
                        previousY = y
                    }
                    ctx.stroke()
                    ctx.fillStyle = hasHighlights ? "#b8c2cc" : color
                    for (let i = 0; i < values.length; ++i) {
                        const x = padLeft + plotW * (i + 0.5) / values.length
                        const y = padTop + plotH - plotH * (zeroFrac + (Number(values[i].value) || 0) / maxValue)
                        if (plotW / values.length >= root.lineMarkerMinStep) {
                            ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill()
                            root.lastLineMarkerCount += 1
                            root.noteDot(x, y, 3)
                        }
                        root.markPickedPoint(ctx, values[i].label, x, y)
                        if (root.showDataLabels) {
                            ctx.fillStyle = "#425466"
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = "bottom"
                            root.drawValueLabel(ctx, root.labelFor(values[i].value, values[i]), x, Math.max(10, y - 5))
                            ctx.fillStyle = hasHighlights ? "#b8c2cc" : color
                        }
                    }
                    if (hasHighlights) {
                        ctx.fillStyle = color
                        for (let i = 0; i < values.length; ++i) {
                            const selectedValue = root.highlightedValue(values[i].label)
                            if (selectedValue === null) continue
                            const x = padLeft + plotW * (i + 0.5) / values.length
                            const y = padTop + plotH - plotH * (zeroFrac + selectedValue / maxValue)
                            ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill()
                        }
                    }
                    if (root.showXAxis) {
                        const step = plotW / values.length
                        const bottomLabels = root.layoutCategoryAxisLabels(ctx, values,
                            values.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                        ctx.fillStyle = "#647382"
                        for (let k = 0; k < bottomLabels.length; ++k)
                            root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, padTop + plotH + 5)
                    }
                } else if (root.chartType === "bar") {
                    const step = plotH / values.length
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "right"
                    ctx.textBaseline = "middle"
                    const labelStride = Math.max(1, Math.ceil(12 / step))
                    const sideDrawn = []
                    for (let i = 0; i < values.length; ++i) {
                        const y = padTop + i * step + step * 0.2
                        const barH = Math.max(3, step * 0.58)
                        const barW = plotW * (Number(values[i].value) || 0) / maxValue
                        const barBaseX = padLeft + plotW * zeroFrac
                        ctx.fillStyle = hasHighlights ? "#d4dce3" : root.seriesColor
                        ctx.fillRect(Math.min(barBaseX, barBaseX + barW), y, Math.abs(barW), barH)
                        root.noteMark(barW, barH)
                        const selectedValue = root.highlightedValue(values[i].label)
                        if (selectedValue !== null) {
                            ctx.fillStyle = color
                            const barHighlightW = plotW * Math.min(Math.max(0, selectedValue), Number(values[i].value) || 0) / maxValue
                            ctx.fillRect(
                                Math.min(barBaseX, barBaseX + barHighlightW), y,
                                Math.abs(barHighlightW),
                                barH
                            )
                        }
                        root.markPickedRect(ctx, values[i].label, barBaseX, y, barW, barH)
                        if (root.showYAxis && i % labelStride === 0) {
                            const sideText = root.sideLabelText(values[i].label, padLeft)  // AXIS2: drawn rows only
                            ctx.textAlign = "right"
                            ctx.fillStyle = "#647382"
                            ctx.fillText(sideText, padLeft - 5, y + barH / 2, padLeft - 8 - root.axisTitleLeftPad)
                            if (sideText !== "")
                                sideDrawn.push(sideText)
                        }
                        if (root.showDataLabels && root.barLabelsFormatted(values)) {
                            // FMT2 clip fix: never squeezed; a label that cannot fit before the canvas edge is not drawn
                            const barLabelText = root.labelFor(values[i].value, values[i])
                            const barLabelX = barBaseX + Math.max(0, barW) + 4
                            ctx.textAlign = "left"
                            ctx.textBaseline = "middle"
                            if (barLabelX + root.barLabelWidth(barLabelText) <= width - 2
                                    && root.panelBarLabelClear(ctx, barLabelText, barLabelX, y + barH / 2)) {
                                ctx.fillStyle = root.dataLabelColor
                                ctx.fillText(root.noteLabel(barLabelText), barLabelX, y + barH / 2)
                            }
                        } else if (root.showDataLabels) {
                            // VALUE1: a plain label is drawn whole or not at all (this Qt build ignores fillText maxWidth)
                            const plainText = root.labelFor(values[i].value, values[i])
                            const plainX = Math.min(barBaseX + Math.max(0, barW) + 4, width - padRight + 2)
                            ctx.textAlign = "left"
                            ctx.textBaseline = "middle"
                            if (plainX + root.barLabelWidth(plainText) <= width - 2
                                    && root.panelBarLabelClear(ctx, plainText, plainX, y + barH / 2)) {
                                ctx.fillStyle = root.dataLabelColor
                                ctx.fillText(root.noteLabel(plainText), plainX, y + barH / 2, Math.max(1, width - padRight - plainX))
                            }
                        }
                    }
                    root.lastDrawnAxisLabels = sideDrawn  // AXIS2
                } else if (root.chartType === "area") {
                    const step = plotW / values.length
                    const points = []
                    for (let i = 0; i < values.length; ++i) {
                        points.push({
                            x: padLeft + step * (i + 0.5),
                            y: padTop + plotH - plotH * (zeroFrac + (Number(values[i].value) || 0) / maxValue),
                        })
                    }
                    ctx.beginPath()
                    const areaBaseY = padTop + plotH - plotH * zeroFrac
                    ctx.moveTo(points[0].x, areaBaseY)
                    ctx.lineTo(points[0].x, points[0].y)
                    for (let i = 1; i < points.length; ++i)
                        ctx.lineTo(points[i].x, points[i].y)
                    ctx.lineTo(points[points.length - 1].x, areaBaseY)
                    ctx.closePath()
                    ctx.fillStyle = hasHighlights ? "#d4dce3" : color
                    ctx.globalAlpha = hasHighlights ? 0.8 : 0.24
                    ctx.fill()
                    root.noteBand(points, null, areaBaseY)
                    ctx.globalAlpha = 1

                    ctx.beginPath()
                    ctx.moveTo(points[0].x, points[0].y)
                    for (let i = 1; i < points.length; ++i)
                        ctx.lineTo(points[i].x, points[i].y)
                    ctx.strokeStyle = hasHighlights ? "#b8c2cc" : color
                    ctx.lineWidth = 2
                    ctx.stroke()

                    for (let i = 0; i < points.length; ++i) {
                        ctx.fillStyle = root.highlightedValue(values[i].label) !== null ? color
                                : (hasHighlights ? "#b8c2cc" : color)
                        if (step >= root.lineMarkerMinStep) {  // OI-010: the line chart's rule for a crowded axis
                            ctx.beginPath(); ctx.arc(points[i].x, points[i].y, 3, 0, Math.PI * 2); ctx.fill()
                            root.lastLineMarkerCount += 1
                            root.noteDot(points[i].x, points[i].y, 3)
                        }
                        root.markPickedPoint(ctx, values[i].label, points[i].x, points[i].y)
                        if (root.showDataLabels) {
                            ctx.fillStyle = root.dataLabelColor
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "center"
                            ctx.textBaseline = "bottom"
                            root.drawValueLabel(ctx, root.labelFor(values[i].value, values[i]), points[i].x, Math.max(10, points[i].y - 5))
                        }
                    }
                    if (root.showXAxis) {
                        const bottomLabels = root.layoutCategoryAxisLabels(ctx, values,
                            points.map(function(point) { return point.x }), plotW, width)
                        ctx.fillStyle = "#647382"
                        for (let k = 0; k < bottomLabels.length; ++k)
                            root.drawAxisText(ctx, bottomLabels[k].text, bottomLabels[k].x, padTop + plotH + 5)
                    }
                } else if (root.chartType === "lineStackedColumn" && root.signedStackPath()) {
                    root.drawSignedStack(ctx, width, height, hasHighlights)  // CLICK2: negative numbers, no legend
                    root.drawPendingPlates(ctx)
                } else {
                    const step = plotW / values.length
                    ctx.font = "10px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "top"
                    const showLabel = []
                    const columnLabels = root.layoutCategoryAxisLabels(ctx, values,
                        values.map(function(value, i) { return padLeft + step * (i + 0.5) }), plotW, width)
                    for (let k = 0; k < columnLabels.length; ++k)
                        showLabel[columnLabels[k].index] = columnLabels[k]
                    if (root.isClusteredColumnLine())
                        root.drawStackLegend(ctx, width, values, padLeft)  // UX3.4: the columns are coloured by the Column legend
                    for (let i = 0; i < values.length; ++i) {
                        if (root.isClusteredColumnLine()) {
                            // UX3.4: one column per legend value, side by side, in the legend colours
                            const segments = values[i].segments || []
                            const baseY = padTop + plotH - plotH * zeroFrac
                            const groupW = Math.max(5, step * 0.7)
                            const subW = groupW / Math.max(1, segments.length)
                            const subBarW = Math.max(2, subW - 2)
                            for (let j = 0; j < segments.length; ++j) {
                                const segmentValue = Number(segments[j].value) || 0
                                const segmentH = plotH * segmentValue / maxValue
                                const segmentX = padLeft + i * step + (step - groupW) / 2 + j * subW + (subW - subBarW) / 2
                                const segmentTop = Math.min(baseY, baseY - segmentH)
                                if (!segments[j].empty) {
                                    ctx.fillStyle = hasHighlights ? "#d4dce3" : root.pieColor(j)
                                    ctx.fillRect(segmentX, segmentTop, subBarW, Math.abs(segmentH))
                                    root.noteMark(subBarW, segmentH)
                                    root.markPickedRect(ctx, values[i].label, segmentX, segmentTop, subBarW, Math.abs(segmentH))
                                    const selectedSegment = root.highlightedSegmentValue(values[i].label, segments[j].label)
                                    if (selectedSegment !== null) {
                                        const selectedH = plotH * Math.min(Math.max(0, selectedSegment), segmentValue) / maxValue
                                        ctx.fillStyle = root.pieColor(j)
                                        ctx.fillRect(segmentX, Math.min(baseY, baseY - selectedH), subBarW, Math.abs(selectedH))
                                    }
                                    if (root.showDataLabels) {
                                        ctx.fillStyle = root.dataLabelColor
                                        ctx.textAlign = "center"
                                        ctx.textBaseline = "bottom"
                                        root.drawValueLabel(ctx, root.labelFor(segmentValue, segments[j]), segmentX + subBarW / 2,
                                            Math.max(10, segmentTop - 3))
                                    }
                                }
                            }
                            if (root.showXAxis && showLabel[i]) {
                                ctx.fillStyle = "#647382"
                                root.drawAxisText(ctx, showLabel[i].text, showLabel[i].x, padTop + plotH + 5)
                            }
                            continue
                        }
                        const v = Number(values[i].value) || 0
                        const barH = plotH * v / maxValue
                        const barBaseY = padTop + plotH - plotH * zeroFrac
                        const barW = Math.max(5, step * 0.56)
                        const x = padLeft + i * step + (step - barW) / 2
                        ctx.fillStyle = hasHighlights ? "#d4dce3" : root.seriesColor
                        ctx.fillRect(x, Math.min(barBaseY, barBaseY - barH), barW, Math.abs(barH))
                        root.noteMark(barW, barH)
                        if (root.chartType === "column" || root.chartType === "lineClusteredColumn")
                            barRects.push({ label: String(values[i].label), x: x, y: Math.min(barBaseY, barBaseY - barH), w: barW, h: Math.abs(barH) })
                        const selectedValue = root.highlightedValue(values[i].label)
                        if (selectedValue !== null) {
                            const highlightHeight = plotH * Math.min(
                                Math.max(0, selectedValue), v
                            ) / maxValue
                            ctx.fillStyle = color
                            ctx.fillRect(
                                x, Math.min(barBaseY, barBaseY - highlightHeight), barW, Math.abs(highlightHeight)
                            )
                        }
                        root.markPickedRect(ctx, values[i].label, x, barBaseY, barW, -barH)
                        if (root.showXAxis && showLabel[i]) {
                            ctx.fillStyle = "#647382"
                            root.drawAxisText(ctx, showLabel[i].text, showLabel[i].x, padTop + plotH + 5)
                        }
                        if (root.showDataLabels) {
                            ctx.fillStyle = root.dataLabelColor
                            ctx.textAlign = "center"
                            ctx.textBaseline = "bottom"
                            const labelText = root.labelFor(values[i].value, values[i])
                            const labelY = Math.max(10, Math.min(barBaseY, barBaseY - barH) - 3)
                            // negative columns all label on the zero line: one without room there steps up a row (two at most)
                            for (let row = 0; row < (v < 0 ? 3 : 1); ++row)
                                if (root.drawValueLabel(ctx, labelText, x + barW / 2, Math.max(10, labelY - 12 * row)))
                                    break
                        }
                    }
                    chart.barRects = barRects
                    if ((root.chartType === "lineClusteredColumn" || root.chartType === "lineStackedColumn") && values.length) {
                        const linePoints = []
                        for (let i = 0; i < values.length; ++i) {
                            let matched = null
                            for (let j = 0; j < lineValues.length; ++j) {
                                if (String(lineValues[j].label) === String(values[i].label)) {
                                    matched = lineValues[j]
                                    break
                                }
                            }
                            if (matched) {
                                linePoints.push({
                                    label: values[i].label,
                                    value: Number(matched.value) || 0,
                                    text: matched.text,
                                    x: padLeft + plotW * (i + 0.5) / values.length,
                                })
                            }
                        }
                        // UX7.4: with the secondary axis on, the line is placed on its own right-hand scale
                        const secondary = root.secondaryActive() ? root.secondaryScale() : null
                        const lineY = function(value) {
                            return secondary ? padTop + plotH - plotH * (value - secondary.min) / secondary.span
                                : padTop + plotH - plotH * (zeroFrac + value / maxValue)
                        }
                        if (secondary) {
                            const secUnit = root.chooseAxisUnit(secondary.ticks)
                            const secStep = secondary.ticks.length > 1 ? secondary.ticks[1] - secondary.ticks[0] : 1
                            ctx.fillStyle = "#647382"
                            ctx.font = "10px sans-serif"
                            ctx.textAlign = "left"
                            ctx.textBaseline = "middle"
                            const drawnTicks = []
                            for (let g = 0; g < secondary.ticks.length; ++g) {
                                const gy = lineY(secondary.ticks[g])
                                const lbl = root.axisValueLabel(secondary.ticks[g], secUnit, secStep)
                                root.claimText(ctx, lbl, padLeft + plotW + 6, gy)
                                ctx.fillText(lbl, padLeft + plotW + 6, gy)
                                drawnTicks.push({ text: lbl, value: secondary.ticks[g], y: gy })
                            }
                            root.lastSecondaryTicks = drawnTicks
                        }
                        const drawnPoints = []
                        ctx.strokeStyle = hasHighlights ? "#b8c2cc" : "#C65911"
                        ctx.lineWidth = 2.5
                        ctx.beginPath()
                        for (let i = 0; i < linePoints.length; ++i) {
                            const y = lineY(linePoints[i].value)
                            if (i === 0) ctx.moveTo(linePoints[i].x, y); else ctx.lineTo(linePoints[i].x, y)
                            if (i > 0) root.noteLine(linePoints[i - 1].x, lineY(linePoints[i - 1].value), linePoints[i].x, y, ctx.lineWidth)
                        }
                        ctx.stroke()
                        for (let i = 0; i < linePoints.length; ++i) {
                            const point = linePoints[i]
                            const y = lineY(point.value)
                            drawnPoints.push({ label: String(point.label), value: point.value, x: point.x, y: y })
                            ctx.fillStyle = hasHighlights ? "#b8c2cc" : "#C65911"
                            ctx.beginPath(); ctx.arc(point.x, y, 3.5, 0, Math.PI * 2); ctx.fill()
                            root.noteDot(point.x, y, 3.5)
                            root.markPickedPoint(ctx, point.label, point.x, y)
                            const selectedValue = root.highlightedLineValue(point.label)
                            if (selectedValue !== null) {
                                const selectedY = lineY(selectedValue)
                                ctx.fillStyle = "#C65911"
                                ctx.beginPath(); ctx.arc(point.x, selectedY, 4.5, 0, Math.PI * 2); ctx.fill()
                            }
                            if (root.showDataLabels) {
                                ctx.fillStyle = "#425466"
                                ctx.font = "10px sans-serif"
                                ctx.textAlign = "center"
                                ctx.textBaseline = "bottom"
                                root.drawPointLabel(ctx, root.labelFor(point.value, point), point.x, y)
                            }
                        }
                        root.lastComboLinePoints = drawnPoints
                    }
                }
            }
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
        }

        RowLayout {
            id: bottomLegendRow
            objectName: "chartLegendBottom"
            visible: root.showLegend && root.legendPosition === "bottom" && !root.hasMultiSeriesLegend()
                    && root.chartType !== "pie" && root.chartType !== "donut" && root.chartType !== "treemap"
                    && root.chartType !== "scatter" && root.chartType !== "gauge"
                    && root.chartType !== "kpi" && root.chartType !== "map"
                    && ((root.series || []).length > 0 || root.hasPanels) && !root.panelLegend.length
            Layout.fillWidth: true
            Layout.preferredHeight: visible ? 14 : 0
            spacing: 5
            Rectangle {
                width: 9
                height: 9
                radius: 2
                color: root.seriesColor
            }
            Text {
                Layout.fillWidth: true
                text: root.seriesLabel || "Series"
                color: "#46515b"
                font.pixelSize: 10
                elide: Text.ElideRight
            }
            Rectangle {
                visible: root.chartType === "lineClusteredColumn"
                width: visible ? 9 : 0
                height: 2
                color: "#C65911"
            }
            Text {
                visible: root.chartType === "lineClusteredColumn"
                text: root.lineSeriesLabel || "Line"
                color: "#46515b"
                font.pixelSize: 10
                elide: Text.ElideRight
            }
        }
    }

    // UX8.5: the hit test the click and the hover share: the data point under (mx, my) in this card -> pointHit(label)
    function panelHit(mx, my) {  // OI-247: the data point of the Small multiples panel at (mx, my)
        for (let i = 0; i < panelRepeater.count; ++i) {
            const panel = (panelRepeater.itemAt(i) || {}).item
            if (!panel)
                continue
            const at = panel.mapFromItem(root, mx, my)
            if (panel.contains(at)) {
                panel.hitTest(at.x, at.y)
                return
            }
        }
    }

    function hitTest(mx, my) {
        if (root.hasPanels) {
            if (root.filterOnCategory && !root.hoverProbe && !root.clickIsRight)  // a hover or a right click picks nothing
                root.panelHit(mx, my)
            return
        }
        if (!root.filterOnCategory || (root.chartType === "scatter"
                ? !(root.scatterPoints || []).length
                : root.chartType === "filledMap" || root.chartType === "shapeMap"
                    ? !(root.shapeRegions || []).length
                : root.chartType === "map"
                    ? !(root.mapPoints || []).length
                    : (!root.series || root.series.length === 0)))
            return
        const point = chart.mapFromItem(root, mx, my)
        const values = root.series
        let index = -1
        if (root.signedStackPath()) {
            index = root.signedStackIndex(point.x, point.y, chart.width, chart.height)  // CLICK2
        } else if (root.chartType === "filledMap" || root.chartType === "shapeMap") {
            const layout = root.shapeMapLayout(root.shapeRegions || [], chart.width, chart.height)
            for (let i = layout.regions.length - 1; i >= 0; --i) {
                const region = layout.regions[i]
                if (region.matched && root.pointInRegion(point.x, point.y, region)) {
                    root.pointHit(region.filterValue)
                    return
                }
            }
            return
        } else if (root.chartType === "map") {
            const layout = root.mapLayout(root.mapPoints || [], chart.width, chart.height)
            let nearest = null
            let nearestDistance = 400
            for (let i = 0; i < layout.points.length; ++i) {
                const candidate = layout.points[i]
                const dx = point.x - candidate.x
                const dy = point.y - candidate.y
                const distance = dx * dx + dy * dy
                if (distance < nearestDistance) {
                    nearest = candidate
                    nearestDistance = distance
                }
            }
            if (nearest)
                root.pointHit(nearest.label)
            return
        } else if (root.chartType === "kpi") {
            const trend = (root.kpiData || {}).trend || []
            if (!trend.length || point.y < chart.height * 0.40)
                return
            const plotLeft = 14
            const plotRight = chart.width - 14
            index = trend.length === 1 ? 0 : Math.round(
                Math.max(0, Math.min(1, (point.x - plotLeft) / Math.max(1, plotRight - plotLeft))) * (trend.length - 1)
            )
            if (index >= 0 && index < trend.length)
                root.pointHit(String(trend[index].label || ""))
            return
        } else if (root.chartType === "scatter") {
            const layout = root.scatterLayout(root.scatterPoints || [], chart.width, chart.height)
            let nearest = null
            let nearestDistance = 100
            for (let i = 0; i < layout.points.length; ++i) {
                const candidate = layout.points[i]
                const dx = point.x - candidate.x
                const dy = point.y - candidate.y
                const distance = dx * dx + dy * dy
                if (distance < nearestDistance) {
                    nearest = candidate
                    nearestDistance = distance
                }
            }
            if (nearest)
                root.pointHit(nearest.label)
            return
        } else if (root.chartType === "treemap") {
            const plotLeft = 38
            const plotTop = root.chartPadTop()  // UX7.4: the same top as the paint (a legend row pushes it down)
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotHeight = Math.max(12, chart.height - plotTop - 25)
            const tiles = root.treemapLayout(values, plotLeft, plotTop, plotWidth, plotHeight)
            for (let i = 0; i < tiles.length; ++i) {
                const tile = tiles[i]
                if (point.x >= tile.x && point.x <= tile.x + tile.width
                        && point.y >= tile.y && point.y <= tile.y + tile.height) {
                    root.pointHit(tile.label)
                    return
                }
            }
            return
        } else if (root.chartType === "pie" || root.chartType === "donut") {
            const label = root.pieCategoryAt(point.x, point.y, chart.width, chart.height)
            if (label)
                root.pointHit(label)
            return
        } else if (root.chartType === "funnel") {
            const plotLeft = 38
            const plotWidth = Math.max(12, chart.width - 46)
            const plotTop = root.chartPadTop()  // OI-248: the same top as the paint (a legend row pushes it down)
            const plotHeight = Math.max(12, chart.height - plotTop - 25)
            const step = plotHeight / values.length
            const segmentHeight = Math.max(5, step * 0.76)
            if (point.y >= plotTop && point.y < plotTop + plotHeight) {
                const candidate = Math.floor((point.y - plotTop) / step)
                if (candidate >= 0 && candidate < values.length) {
                    const segmentTop = plotTop + candidate * step + (step - segmentHeight) / 2
                    if (point.y >= segmentTop && point.y <= segmentTop + segmentHeight) {
                        let maxValue = 0
                        for (let i = 0; i < values.length; ++i)
                            maxValue = Math.max(maxValue, Number(values[i].value) || 0)
                        maxValue = maxValue || 1
                        const current = Math.max(0, Number(values[candidate].value) || 0)
                        const previous = candidate === 0
                                ? current
                                : Math.max(0, Number(values[candidate - 1].value) || 0)
                        const topWidth = plotWidth * previous / maxValue
                        const bottomWidth = plotWidth * current / maxValue
                        const fraction = (point.y - segmentTop) / segmentHeight
                        const widthAtPoint = topWidth + (bottomWidth - topWidth) * fraction
                        const left = plotLeft + (plotWidth - widthAtPoint) / 2
                        if (point.x >= left && point.x <= left + widthAtPoint)
                            index = candidate
                    }
                }
            }
        } else if (root.chartType === "ribbon") {
            const plotLeft = 38
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotTop = root.showLegend
                    ? Math.max(27, root.showDataLabels ? 20 : 0)
                    : (root.showDataLabels ? 20 : 9)
            const plotHeight = Math.max(12, chart.height - plotTop - 25)
            if (point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight)
                index = Math.floor((point.x - plotLeft) / (plotWidth / values.length))
        } else if (root.chartType === "waterfall") {
            const plotLeft = 38
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotTop = root.chartPadTop()  // UX7.4: the same top as the paint (a legend row pushes it down)
            const plotHeight = Math.max(12, chart.height - plotTop - 25)
            if (point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight) {
                const step = plotWidth / (values.length + 1)  // UX3.4: the Total bar takes the last slot
                const candidate = Math.floor((point.x - plotLeft) / step)
                const barWidth = Math.max(5, step * 0.56)
                const x = plotLeft + candidate * step + (step - barWidth) / 2
                const model = root.waterfallModel(values)
                const span = model.axis.max - model.axis.min > 0 ? model.axis.max - model.axis.min : 1
                const yFor = function(value) {
                    return plotTop + plotHeight * (model.axis.max - value) / span
                }
                if (candidate >= 0 && candidate < values.length
                        && point.x >= x && point.x <= x + barWidth) {
                    const top = yFor(Math.max(model.starts[candidate], model.ends[candidate]))
                    const bottom = yFor(Math.min(model.starts[candidate], model.ends[candidate]))
                    if (point.y >= top && point.y <= bottom)
                        index = candidate
                }
            }
        } else if (root.isStackedArea()) {
            const plotLeft = 38
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotTop = root.showLegend ? Math.max(27, root.showDataLabels ? 20 : 0) : (root.showDataLabels ? 20 : 9)
            const plotHeight = Math.max(12, chart.height - plotTop - root.paintPadBottom())
            if (point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight) {
                const step = plotWidth / values.length
                const candidate = Math.floor((point.x - plotLeft) / step)
                let maxValue = 0
                for (let i = 0; i < values.length; ++i)
                    maxValue = Math.max(maxValue, Number(values[i].value) || 0)
                const total = Number(values[candidate] ? values[candidate].value : 0) || 0
                const top = root.isHundredPercent()
                        ? plotTop
                        : plotTop + plotHeight - plotHeight * total / (maxValue || 1)
                if (candidate >= 0 && candidate < values.length && point.y >= top)
                    index = candidate
            }
        } else if (root.chartType === "stackedBar" || root.chartType === "bar100") {
            const plotLeft = root.sideBarPadLeft(chart.width)  // AXIS2: same left as the paint
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotTop = root.showLegend ? Math.max(27, root.showDataLabels ? 20 : 0) : (root.showDataLabels ? 20 : 9)
            const plotHeight = Math.max(1, chart.height - plotTop - 25)
            const step = plotHeight / values.length
            if (point.y >= plotTop && point.y < plotTop + plotHeight) {
                const candidate = Math.floor((point.y - plotTop) / step)
                if (candidate >= 0 && candidate < values.length) {
                    const y = plotTop + candidate * step + step * 0.18
                    const barHeight = Math.max(3, step * 0.64)
                    let total = 0
                    const segments = values[candidate].segments || []
                    for (let i = 0; i < segments.length; ++i)
                        total += Math.max(0, Number(segments[i].value) || 0)
                    const maxValue = root.stackedScaleMax(values)  // UX3.3: the paint's nice scale
                    const barWidth = plotWidth * (root.isHundredPercent() ? 1 : total / (maxValue || 1))
                    if (point.y >= y && point.y <= y + barHeight
                            && point.x >= plotLeft && point.x <= plotLeft + barWidth)
                        index = candidate
                }
            }
        } else if (root.chartType === "stackedColumn" || root.chartType === "column100" || (root.chartType === "lineStackedColumn" && (root.series || []).length > 0 && Boolean((root.series[0] || {}).segments))) {
            const plotLeft = 38
            const plotWidth = Math.max(12, chart.width - plotLeft - 8)
            const plotTop = root.showLegend ? Math.max(27, root.showDataLabels ? 20 : 0) : (root.showDataLabels ? 20 : 9)
            const plotHeight = Math.max(12, chart.height - plotTop - 25)
            if (point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight) {
                const step = plotWidth / values.length
                const candidate = Math.floor((point.x - plotLeft) / step)
                if (candidate >= 0 && candidate < values.length) {
                    const barWidth = Math.max(5, step * 0.56)
                    const x = plotLeft + candidate * step + (step - barWidth) / 2
                    let maxValue = 0
                    for (let i = 0; i < values.length; ++i)
                        maxValue = Math.max(maxValue, Number(values[i].value) || 0)
                    if (root.stackedAxisType())
                        maxValue = root.stackedScaleMax(values)  // UX3.3: the paint's nice scale
                    const barHeight = plotHeight * (root.isHundredPercent()
                            ? 1
                            : (Number(values[candidate].value) || 0) / (maxValue || 1))
                    const barTop = plotTop + plotHeight - barHeight
                    if (point.x >= x && point.x <= x + barWidth
                            && point.y >= barTop && point.y <= plotTop + plotHeight)
                        index = candidate
                }
            }
        } else if (root.chartType === "bar") {
            // FMT2 clip fix: the same padding as the paint (left, right, top and bottom)
            const plotLeft = root.sideBarPadLeft(chart.width)  // AXIS2: same left as the paint
            const plotWidth = Math.max(12, chart.width - plotLeft - root.barPadRight(root.series || [], chart.width))
            const plotTop = root.chartPadTop()
            const plotHeight = Math.max(12, chart.height - plotTop - root.barPadBottom())
            // CLICK1: (1) a point inside a painted bar rectangle selects the topmost (last painted) bar it is in;
            // (2) otherwise the row band rule: a bar between the zero line and bar end, a bar under 6 px gets a 6 px area.
            const step = plotHeight / values.length
            const ticks = root.computeValueTicks("bar", values, root.lineSeries || [])
            let maxValue = 0
            for (let i = 0; i < values.length; ++i)
                maxValue = Math.max(maxValue, Number(values[i].value) || 0)
            let zeroFrac = 0
            if (ticks.length > 0) {
                const scale = root.zeroAndSpan(ticks)
                maxValue = scale.span
                zeroFrac = scale.zeroFrac
            }
            const barH = Math.max(3, step * 0.58)  // same as the paint
            // the paint can run a little past the plot bottom, so painted rectangles are tested without the plot gate
            for (let i = values.length - 1; i >= 0; --i) {
                const rect = root.barRect(Number(values[i].value) || 0, plotLeft, plotWidth, zeroFrac, maxValue)
                const rectTop = plotTop + i * step + step * 0.2  // same as the paint
                if (point.x >= rect.x && point.x < rect.x + rect.w
                        && point.y >= rectTop && point.y < rectTop + barH) {  // fillRect covers [x, x+w) and [y, y+h)
                    index = i
                    break
                }
            }
            if (index < 0 && point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight) {
                const candidate = Math.floor((point.y - plotTop) / step)
                if (candidate >= 0 && candidate < values.length) {
                    const rect = root.barRect(Number(values[candidate].value) || 0, plotLeft, plotWidth, zeroFrac, maxValue)
                    let start = rect.x
                    let end = rect.x + rect.w
                    if (end - start < 6) {
                        const middle = (start + end) / 2
                        start = middle - 3
                        end = middle + 3
                    }
                    if (point.x >= start && point.x <= end)
                        index = candidate
                }
            }
        } else {
            // CLICK1: column, line, area and combo use the paint's padding (value-axis family); others keep 38 / 9 / 25
            const family = root.isValueAxisFamily()
            const plotLeft = family ? root.paintPadLeft(chart.width) : 38
            const plotWidth = family ? Math.max(12, chart.width - plotLeft - root.comboPadRight()) : Math.max(1, chart.width - 46)
            const plotTop = family ? root.chartPadTop() : 9
            const plotHeight = family ? Math.max(12, chart.height - plotTop - root.paintPadBottom())
                : Math.max(1, chart.height - 34)
            if (point.x >= plotLeft && point.x < plotLeft + plotWidth
                    && point.y >= plotTop && point.y < plotTop + plotHeight)
                index = Math.floor((point.x - plotLeft) / (plotWidth / values.length))
        }
        if (index >= 0 && index < values.length)
            root.pointHit(String(values[index].label || ""))
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        hoverEnabled: root.tooltipPageId !== "" || root.defaultTooltip
        onClicked: function(mouse) {
            root.clickIsRight = mouse.button === Qt.RightButton  // UX7.7: a right click finds the same data point, then opens the Drill through menu
            root.clickScenePoint = root.mapToItem(null, mouse.x, mouse.y)
            root.hoverProbe = false
            if (!root.requestSelection(mouse.modifiers))
                return
            root.hitTest(mouse.x, mouse.y)
        }
        onPositionChanged: function(mouse) {
            if (root.tooltipPageId === "" && !root.defaultTooltip)
                return
            root.hoverMove(mouse.x, mouse.y)
        }
        onExited: root.hoverLeft()
    }

    onSeriesChanged: chart.requestPaint()
    onLineSeriesChanged: chart.requestPaint()
    onHighlightSeriesChanged: chart.requestPaint()
    onHighlightLineSeriesChanged: chart.requestPaint()
    onGaugeDataChanged: chart.requestPaint()
    onKpiDataChanged: chart.requestPaint()
    onMapPointsChanged: chart.requestPaint()
    onHighlightMapPointsChanged: chart.requestPaint()
    onShapeRegionsChanged: chart.requestPaint()
    onHighlightShapeRegionsChanged: chart.requestPaint()
    onScatterPointsChanged: chart.requestPaint()
    onHighlightScatterPointsChanged: chart.requestPaint()
    onSeriesColorChanged: chart.requestPaint()
    onShowDataLabelsChanged: chart.requestPaint()
    onShowLegendChanged: chart.requestPaint()
    onLegendPositionChanged: chart.requestPaint()
    onShowTitleChanged: chart.requestPaint()
    onTitleFontSizeChanged: chart.requestPaint()
    onTitleColorChanged: chart.requestPaint()
    onTitleAlignChanged: chart.requestPaint()
    onShowXAxisChanged: chart.requestPaint()
    onShowXTitleChanged: chart.requestPaint()
    onShowYAxisChanged: chart.requestPaint()
    onShowYTitleChanged: chart.requestPaint()
    onShowGridlinesChanged: chart.requestPaint()
    onDataLabelColorChanged: chart.requestPaint()
    onShowBackgroundChanged: chart.requestPaint()
    onBackgroundColorChanged: chart.requestPaint()
    onBackgroundTransparencyChanged: chart.requestPaint()
    onShowBorderChanged: chart.requestPaint()
    onVisualBorderColorChanged: chart.requestPaint()
    onVisualBorderRadiusChanged: chart.requestPaint()
    onChartTypeChanged: chart.requestPaint()
    onEmptyMessageChanged: chart.requestPaint()
    Text {
        id: noticeText
        objectName: "chartNotice_" + root.visualName
        visible: root.notice !== ""
        text: root.notice
        color: "#5d6975"
        font.pixelSize: 11
        elide: Text.ElideRight
        horizontalAlignment: Text.AlignHCenter
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 4
        z: 5
    }
    onSelectedChanged: chart.requestPaint()
}
