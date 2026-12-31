import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5
import QtQuick.Dialogs 6.5
import QtQml 6.5

ApplicationWindow {
    id: mainWindow
    visible: true
    palette.placeholderText: "#605e5c"
    width: 1740
    height: 1100
    minimumWidth: 1040
    minimumHeight: 680
    title: mainWindow.studioController.windowTitle
    color: "#f1f2f3"
    required property var studioController
    // OI-028: the drill buttons' tooltip looks like the chart's own hover popup, not the style's large one
    component DrillTip: ToolTip {
        id: drillTip
        objectName: parent ? "drillTip_" + parent.objectName : ""
        visible: parent ? parent.hovered : false
        padding: 6
        background: Rectangle { color: "#ffffff"; border.color: "#aab0b4"; radius: 4 }
        contentItem: Text { text: drillTip.text; color: "#1f2933"; font.pixelSize: ThemeTokens.smallSize }
    }
    // UX4.6: Esc also leaves Focus mode / Show as table when a focused control passes the key up
    contentItem.Keys.onEscapePressed: function(event) {
        if (mainWindow.activeHeaderMode !== "") {
            mainWindow.backToReport()
            event.accepted = true
        }
    }
    property string ribbonTabName: "Home"
    property string lastWorkspaceView: ""
    property bool navigationVisible: true
    property bool filtersExpanded: true
    property bool selectionPaneVisible: false   // UX8.6: View > Selection (the page's visuals with an eye each)
    property bool bookmarksPaneVisible: false   // UX8.6: View > Bookmarks
    property bool syncPaneVisible: false        // UX9.6: View > Sync slicers (a Sync and a Visible tick per page for the selected slicer)
    property string sidePaneTab: "selection"    // UX9.2: the tab shown when more than one pane is open
    readonly property var openSidePanes: {
        var list = []
        if (bookmarksPaneVisible) list.push("bookmarks")
        if (selectionPaneVisible) list.push("selection")
        if (syncPaneVisible) list.push("sync")
        return list
    }
    readonly property bool sidePaneVisible: openSidePanes.length > 0
    readonly property string shownSidePane: openSidePanes.length === 0 ? ""
                                            : (openSidePanes.length === 1 ? openSidePanes[0]
                                               : (openSidePanes.indexOf(sidePaneTab) >= 0 ? sidePaneTab : openSidePanes[0]))
    property bool dataPaneExpanded: mainWindow.studioController.sourceLoaded
    property bool fieldDragActive: false
    property point fieldDragPosition: Qt.point(0, 0)
    property var visualWellDropTargets: []
    property var reportCanvasDropTargets: []
    property bool visualizationsVisible: true
    property bool inspectorVisible: true
    property string activeVisualTab: "build"
    property string activeFormatSubTab: "Visual"
    property bool fitZoom: true
    property real reportZoom: 0.7
    // UX8.5: the editing canvas of a tooltip page is its small size (320 x 240 ours), any other page is 1280 x 720
    readonly property real pageW: (studioController.activePageTooltip || {}).enabled ? Number(studioController.activePageTooltip.width) : 1280
    readonly property real pageH: (studioController.activePageTooltip || {}).enabled ? Number(studioController.activePageTooltip.height) : 720
    onPageWChanged: if (fitZoom) Qt.callLater(zoomToFit)
    onPageHChanged: if (fitZoom) Qt.callLater(zoomToFit)
    // UX4.6: visual header. Focus mode and Show as table are view state only (Power BI does not save focus mode).
    property string headerMode: ""        // "", "focus" or "table"
    property string headerVisualId: ""
    // UX7.5: the visual under the mouse shows its header too (one header bar: the hovered visual wins, else the selected one)
    property string hoveredVisualId: ""
    readonly property var headerTargetVisual: {
        const visuals = mainWindow.studioController.activeVisualObjects || []
        const hovered = hoveredVisualId === "" ? null : visuals.find(function(item) { return String(item.id) === hoveredVisualId })
        return hovered || mainWindow.headerSelectedVisual
    }
    function updateHoveredVisual(position) {
        if (visualMoreMenu.visible)
            return  // the open menu belongs to the header it was opened from
        const visuals = mainWindow.studioController.activeVisualObjects || []
        let found = ""
        for (let index = visuals.length - 1; index >= 0; index--) {
            const item = visuals[index]
            if (item.hidden)
                continue  // UX8.6: a hidden visual takes no hover
            if (position.x >= Number(item.x) && position.x <= Number(item.x) + Number(item.width)
                    && position.y >= Number(item.y) && position.y <= Number(item.y) + Number(item.height)) {
                found = String(item.id)
                break
            }
        }
        hoveredVisualId = found
    }
    // a header button acts on the selected visual, so a hovered visual is selected first
    function selectHeaderTarget() {
        const target = mainWindow.headerTargetVisual
        if (target && mainWindow.studioController.selectedVisualIds.indexOf(String(target.id)) === -1)
            mainWindow.studioController.selectVisual(String(target.title))
    }
    readonly property var headerSelectedVisual: {
        const visuals = mainWindow.studioController.activeVisualObjects || []
        if (mainWindow.studioController.selectedVisualIds.length !== 1)
            return null
        const id = String(mainWindow.studioController.selectedVisualIds[0])
        return visuals.find(function(item) { return String(item.id) === id }) || null
    }
    // the mode is active only while its visual is still on the active page (a page change ends it)
    readonly property string activeHeaderMode: {
        const visuals = mainWindow.studioController.activeVisualObjects || []
        return headerMode !== "" && visuals.some(function(item) { return String(item.id) === headerVisualId })
            ? headerMode : ""
    }
    function visualHasHeader(visual) {
        if (!visual)
            return false
        const type = String(visual.type)
        return type !== "button" && type !== "navigator" && type !== "text_box" && type !== "image" && type !== "shape"
            && type.indexOf("shape:") !== 0
    }
    function visualSupportsTableView(visual) {
        return Boolean(visual) && ["column", "bar", "line", "area", "pie", "donut", "stackedColumn", "stackedBar",
                                   "bar100", "column100", "stackedArea", "area100", "funnel", "treemap", "waterfall",
                                   "ribbon", "lineClusteredColumn", "lineStackedColumn", "scatter", "map", "gauge", "kpi"].indexOf(String(visual.type)) >= 0
    }
    function visualSupportsSort(visual) {
        return Boolean(visual) && ["column", "bar", "line", "area", "pie", "donut", "stackedColumn", "stackedBar",
                                   "bar100", "column100"].indexOf(String(visual.type)) >= 0
    }
    // OI-005: a mode ends with its page for good, not until the page is shown again
    onActiveHeaderModeChanged: if (activeHeaderMode === "" && headerMode !== "") backToReport()
    function enterVisualMode(mode, visualId) {
        headerVisualId = String(visualId)
        headerMode = mode
    }
    function backToReport() {
        headerMode = ""
        headerVisualId = ""
    }
    function applyVisualSort(by, order, field) {
        selectHeaderTarget()
        const visual = mainWindow.headerSelectedVisual
        if (!visual)
            return
        const values = { sort_order: order || String(visual.sort_order || "desc"), sort_by: by || String(visual.sort_by || "value") }
        if (by === "field")
            values.sort_field = String(field)
        mainWindow.studioController.set_visual_sort(values)
    }
    function reportVisualItem(visualId) {
        const target = reportCanvasDropTargets.find(function(entry) { return entry.visualId === String(visualId) })
        return target ? target.item : null
    }
    property string fieldSearchQuery: ""
    property string selectedFieldBinding: ""
    property string expandedMeasureName: ""
    property var selectedReportFilterValues: []
    property bool reportPdfExporting: false
    property var reportPdfCapture: null
    readonly property var kpiNames: mainWindow.studioController.reportKpiNames
    readonly property var kpiColors: ["#107C71", "#0078D4", "#8764B8", "#D9A300", "#C65911"]

    // OI-167: at the clicked point, not at the system cursor (which a synthetic or touch click does not move)
    function popupAtPointer(menu, scenePoint) {
        const at = mainWindow.contentItem.mapFromItem(null, scenePoint.x, scenePoint.y)
        menu.popup(mainWindow.contentItem, at.x, at.y)
    }

    function fieldDataType(binding) {
        const field = String(binding)
        const types = mainWindow.studioController.columnTypes || []
        for (let index = 0; index < types.length; index++) {
            if (String(types[index].column) === field)
                return String(types[index].type || "text")
        }
        return mainWindow.studioController.visualFieldIsMeasure(field) ? "measure" : "text"
    }

    function measureNameForBinding(binding) {
        if (!mainWindow.studioController.visualFieldIsMeasure(String(binding)))
            return ""
        const label = String(mainWindow.studioController.visualFieldLabel(String(binding)))
        return label.indexOf("Measure · ") === 0 ? label.slice(10) : label
    }

    // Well rows: a measure reads "fx <name>" so it cannot match a column with the same name.
    // Everything else is shown exactly as visualFieldLabel returns it.
    function wellFieldText(binding) {
        const label = String(mainWindow.studioController.visualFieldLabel(binding))
        if (!mainWindow.studioController.visualFieldIsMeasure(String(binding)))
            return label
        return "fx " + (label.indexOf("Measure · ") === 0 ? label.slice(10) : label)
    }

    function measureExpressionForBinding(binding) {
        const name = mainWindow.measureNameForBinding(binding).toLocaleLowerCase()
        if (!name)
            return ""
        const measures = mainWindow.studioController.modelMeasures || []
        for (let index = 0; index < measures.length; index++) {
            if (String(measures[index].name).toLocaleLowerCase() === name)
                return String(measures[index].expression || "")
        }
        return ""
    }

    function fieldWellOptions(binding) {
        const wells = mainWindow.studioController.activeVisualWells || []
        const fieldOptions = mainWindow.studioController.activeVisualFieldOptions || []
        if (fieldOptions.indexOf(String(binding)) < 0)
            return []
        if (!mainWindow.studioController.visualFieldIsMeasure(String(binding)))
            return wells

        const chartType = String(mainWindow.studioController.selectedChartType || "")
        if (["scatter", "map", "slicer"].indexOf(chartType) >= 0)
            return []
        const measureWells = [
            "Y-axis", "Column Y-axis", "Line Y-axis", "Value", "Minimum",
            "Maximum", "Target", "Indicator", "Target goals", "Fields", "Values"
        ]
        return wells.filter(function(well) {
            return measureWells.indexOf(String(well.name)) >= 0
        })
    }

    function updateFieldDragPosition(x, y) {
        mainWindow.fieldDragPosition = Qt.point(x, y)
    }

    function beginFieldDrag(binding, label, x, y) {
        fieldDragProxy.fieldBinding = String(binding)
        fieldDragProxy.fieldLabel = String(label)
        updateFieldDragPosition(x, y)
        fieldDragActive = true
    }

    function finishFieldDrag(binding) {
        if (!fieldDragActive || fieldDragProxy.fieldBinding !== String(binding))
            return
        if (pointIsInsideItem(filterFieldDropTarget)) {
            if (!selectFilterField(binding))
                mainWindow.studioController.reportStagedAction(
                    "Filter field",
                    "Drop a column field here; DAX measures cannot be used as filter columns."
                )
        } else {
            let droppedOnTarget = false
            for (let index = visualWellDropTargets.length - 1; index >= 0; index--) {
                const target = visualWellDropTargets[index]
                if (pointIsInsideItem(target.item)) {
                    if (!addFieldToVisualWell(target.wellName, binding))
                        mainWindow.studioController.reportStagedAction(
                            "Visual field",
                            "That field type is not accepted in this visual's selected field well."
                        )
                    droppedOnTarget = true
                    break
                }
            }
            if (!droppedOnTarget) {
                for (let index = reportCanvasDropTargets.length - 1; index >= 0; index--) {
                    const target = reportCanvasDropTargets[index]
                    if (!target.item.visible || !pointIsInsideItem(target.item))
                        continue  // UX8.6: a hidden visual takes no drop
                    mainWindow.studioController.selectVisual(target.title)
                    const wellName = reportCanvasWellForField(binding)
                    if (!wellName) {
                        mainWindow.studioController.reportStagedAction(
                            "Visual field",
                            "This visual has no available field well for the dropped field."
                        )
                    } else {
                        mainWindow.studioController.add_field_to_well(wellName, String(binding))
                    }
                    droppedOnTarget = true
                    break
                }
            }
            if (!droppedOnTarget && pointIsInsideItem(reportPageBody))
                createVisualFromCanvasDrop(String(binding))
        }
        fieldDragActive = false
    }

    function reportCanvasWellForField(binding) {
        const options = fieldWellOptions(String(binding))
        if (!options.length)
            return ""
        const visual = (mainWindow.studioController.activeVisualObjects || []).find(function(item) {
            return String(item.title) === String(mainWindow.studioController.selectedVisual)
        })
        if (!visual)
            return ""
        const type = String(visual.type)
        const fields = visual.fields || {}
        const numericTypes = ["whole_number", "decimal_number"]
        const numeric = numericTypes.indexOf(fieldDataType(binding)) >= 0
        let preferred
        if (type === "card" || type === "multiRowCard" || type === "table")
            preferred = ["Fields"]
        else if (type === "slicer")
            preferred = ["Fields"]
        else if (type === "matrix")
            preferred = numeric ? ["Values", "Rows", "Columns"] : ["Rows", "Columns", "Values"]
        else if (type === "scatter")
            preferred = numeric ? ["X-axis", "Y-axis", "Tooltips"] : ["Details", "Legend", "Tooltips"]
        else if (type === "lineClusteredColumn" || type === "lineStackedColumn")
            preferred = numeric ? ["Column Y-axis", "Line Y-axis", "Tooltips"] : ["X-axis", "Column legend", "Legend", "Tooltips"]
        else if (type === "gauge")
            preferred = numeric ? ["Value", "Tooltips"] : ["Tooltips"]
        else if (type === "kpi")
            preferred = numeric ? ["Indicator", "Target goals", "Tooltips"] : ["Trend axis", "Tooltips"]
        else if (type === "map")
            preferred = numeric ? ["Latitude", "Longitude", "Size", "Tooltips"] : ["Location", "Legend", "Tooltips"]
        else if (type === "filledMap" || type === "shapeMap")
            preferred = numeric ? ["Values", "Tooltips"] : ["Location", "Legend", "Tooltips"]
        else if (mainWindow.studioController.visualFieldIsMeasure(String(binding)))
            preferred = ["Y-axis", "Value", "Indicator", "Values", "Fields", "Tooltips"]
        else
            preferred = numeric ? ["Y-axis", "Tooltips", "X-axis"] : ["X-axis", "Legend", "Tooltips"]

        for (let index = 0; index < preferred.length; index++) {
            const option = options.find(function(well) { return String(well.name) === preferred[index] })
            if (!option)
                continue
            const assigned = fields[preferred[index]] || []
            if (assigned.indexOf(String(binding)) >= 0)
                return preferred[index]
            const singleValueWells = ["Value", "Minimum", "Maximum", "Target", "Indicator", "Target goals", "Values"]
            if (singleValueWells.indexOf(preferred[index]) < 0 || assigned.length === 0)
                return preferred[index]
        }
        return ""
    }

    function createVisualFromCanvasDrop(binding) {
        if (!mainWindow.studioController.filteredFields.includes(String(binding)))
            return
        const isMeasure = mainWindow.studioController.visualFieldIsMeasure(String(binding))
        const type = isMeasure ? "card" : "table"
        const width = isMeasure ? 300 : 460
        const height = isMeasure ? 180 : 300
        const point = reportPageBody.mapFromItem(null, fieldDragPosition.x, fieldDragPosition.y)
        const x = Math.max(0, Math.min(pageW - width, Math.round((point.x - width / 2) / 10) * 10))
        const y = Math.max(0, Math.min(pageH - height, Math.round((point.y - height / 2) / 10) * 10))
        const baseTitle = isMeasure ? "Card" : "Table"
        let title = baseTitle
        let suffix = 2
        while ((mainWindow.studioController.activePageVisuals || []).indexOf(title) >= 0) {
            title = baseTitle + " " + suffix
            suffix++
        }
        mainWindow.studioController.add_visual(type, title, x, y, width, height)
        mainWindow.studioController.add_field_to_well("Fields", String(binding))
    }

    function pointIsInsideItem(item) {
        if (!item || !item.visible || !item.enabled)
            return false
        const point = item.mapFromItem(null, fieldDragPosition.x, fieldDragPosition.y)
        if (!(point.x >= 0 && point.y >= 0 && point.x <= item.width && point.y <= item.height))
            return false
        // A point scrolled out of a clipping ancestor (for example the Visualizations pane) is not a drop target.
        let ancestor = item.parent
        while (ancestor) {
            if (ancestor.clip) {
                const inside = ancestor.mapFromItem(null, fieldDragPosition.x, fieldDragPosition.y)
                if (!(inside.x >= 0 && inside.y >= 0 && inside.x <= ancestor.width && inside.y <= ancestor.height))
                    return false
            }
            ancestor = ancestor.parent
        }
        return true
    }

    function registerVisualWellDropTarget(wellName, item) {
        const targets = visualWellDropTargets.filter(function(target) {
            return target.wellName !== String(wellName) && target.item !== item
        })
        targets.push({ wellName: String(wellName), item: item })
        visualWellDropTargets = targets
    }

    function unregisterVisualWellDropTarget(item) {
        visualWellDropTargets = visualWellDropTargets.filter(function(target) {
            return target.item !== item
        })
    }

    function registerReportCanvasDropTarget(visualId, title, item) {
        const targets = reportCanvasDropTargets.filter(function(target) {
            return target.visualId !== String(visualId) && target.item !== item
        })
        targets.push({ visualId: String(visualId), title: String(title), item: item })
        reportCanvasDropTargets = targets
    }

    function unregisterReportCanvasDropTarget(visualId, item) {
        reportCanvasDropTargets = reportCanvasDropTargets.filter(function(target) {
            return target.visualId !== String(visualId) && target.item !== item
        })
    }

    function openReportPdfDialog() {
        reportPdfFileDialog.open()
    }

    function beginReportPdfExport(path) {
        if (!path || reportPdfExporting)
            return
        const pageIndices = []
        const pages = mainWindow.studioController.pages || []
        for (let index = 0; index < pages.length; index++) {
            if (!Boolean(pages[index].hidden))
                pageIndices.push(index)
        }
        if (!pageIndices.length) {
            mainWindow.studioController.reportStagedAction(
                "Export report PDF", "Unhide at least one report page before exporting."
            )
            return
        }
        if (!mainWindow.studioController.beginReportPageCapture())
            return
        reportPdfCapture = { path: String(path), pageIndices: pageIndices, images: [], nextIndex: 0 }
        reportPdfExporting = true
        captureNextReportPdfPage()
    }

    function captureNextReportPdfPage() {
        if (!reportPdfCapture)
            return
        if (reportPdfCapture.nextIndex >= reportPdfCapture.pageIndices.length) {
            mainWindow.studioController.exportReportPdfImages(
                reportPdfCapture.images, reportPdfCapture.path
            )
            mainWindow.studioController.endReportPageCapture()
            reportPdfCapture = null
            reportPdfExporting = false
            return
        }
        const pageIndex = reportPdfCapture.pageIndices[reportPdfCapture.nextIndex]
        if (!mainWindow.studioController.setReportPageForCapture(Number(pageIndex))) {
            finishReportPdfCaptureError("A report page could not be prepared for capture.")
            return
        }
        reportPdfCaptureTimer.restart()
    }

    function finishReportPdfCaptureError(message) {
        mainWindow.studioController.reportStagedAction("Export report PDF", message)
        mainWindow.studioController.endReportPageCapture()
        reportPdfCapture = null
        reportPdfExporting = false
    }

    function fieldDragOverItem(item) {
        return fieldDragActive && pointIsInsideItem(item)
    }

    function filterFieldIndexForBinding(binding) {
        if (!binding || mainWindow.studioController.visualFieldIsMeasure(String(binding)))
            return -1
        const tableId = String(mainWindow.studioController.activeTableId || "")
        const fields = mainWindow.studioController.pageFilterFields || []
        return fields.findIndex(function(field) {
            return String(field.tableId) === tableId && String(field.column) === String(binding)
        })
    }

    function selectFilterField(binding) {
        const index = filterFieldIndexForBinding(String(binding))
        if (index < 0)
            return false
        pageFilterFieldCombo.currentIndex = index
        selectedReportFilterValues = []
        filterValueSearch.text = ""
        pageFilterValueCombo.currentIndex = pageFilterValueCombo.count > 0 ? 0 : -1
        pageFilterValueCombo.editText = ""
        return true
    }

    function addFieldToVisualWell(wellName, binding) {
        if (String(wellName) === "__drillThrough")  // UX7.7: the page's Drill through well takes a column of the loaded table
            return mainWindow.studioController.addDrillThroughField(String(binding))
        const options = fieldWellOptions(String(binding))
        if (!options.some(function(well) { return String(well.name) === String(wellName) }))
            return false
        selectedFieldBinding = String(binding)
        expandedMeasureName = measureNameForBinding(String(binding))
        mainWindow.studioController.add_field_to_well(String(wellName), String(binding))
        return true
    }

    function defaultVisualWellForField(binding) {
        const options = fieldWellOptions(String(binding))
        if (!options.length)
            return ""
        const measure = mainWindow.studioController.visualFieldIsMeasure(String(binding))
        const chartType = String(mainWindow.studioController.selectedChartType || "")
        const numericTypes = ["whole_number", "decimal_number"]
        let preferred
        if (measure) {
            preferred = chartType === "matrix" ? ["Values"]
                        : chartType === "gauge" ? ["Value"]
                        : chartType === "kpi" ? ["Indicator"]
                        : (chartType === "lineClusteredColumn" || chartType === "lineStackedColumn") ? ["Column Y-axis", "Line Y-axis"]
                        : ["Y-axis", "Value", "Fields", "Values", "Indicator"]
        } else {
            preferred = chartType === "slicer" || chartType === "table" || chartType === "card" || chartType === "multiRowCard" ? ["Fields"]
                        : chartType === "matrix" ? ["Rows"]
                        : chartType === "map" ? ["Location"]
                        : chartType === "filledMap" || chartType === "shapeMap" ? (numericTypes.indexOf(fieldDataType(binding)) >= 0 ? ["Values"] : ["Location"])
                        : chartType === "scatter" ? ["Details", "X-axis", "Legend"]
                        : ["X-axis", "Rows", "Fields", "Location", "Details", "Legend"]
        }
        for (let index = 0; index < preferred.length; index++) {
            const found = options.find(function(well) { return String(well.name) === preferred[index] })
            if (found)
                return String(found.name)
        }
        return String(options[0].name)
    }

    Item {
        id: fieldDragProxy
        objectName: "fieldDragProxy"
        parent: Overlay.overlay
        x: parent.mapFromItem(null, mainWindow.fieldDragPosition.x, mainWindow.fieldDragPosition.y).x - width / 2
        y: parent.mapFromItem(null, mainWindow.fieldDragPosition.x, mainWindow.fieldDragPosition.y).y - height / 2
        width: 150
        height: 26
        z: 10000
        visible: mainWindow.fieldDragActive
        property string fieldBinding: ""
        property string fieldLabel: ""
        Rectangle {
            anchors.fill: parent
            radius: 4
            color: "#e6f2f0"
            border.color: "#107c71"
            Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                verticalAlignment: Text.AlignVCenter
                text: fieldDragProxy.fieldLabel
                color: "#244c49"
                font.pixelSize: ThemeTokens.smallSize
                elide: Text.ElideRight
            }
        }
    }

    // UX7.7: right click on a data point opens a menu with Drill through > the pages that take the point's field
    function openDrillThroughMenu(visualName, label, sceneX, sceneY) {
        const targets = mainWindow.studioController.drillThroughTargets(String(visualName), String(label))
        if (!targets.length)
            return
        drillThroughMenu.visualName = String(visualName)
        drillThroughMenu.label = String(label)
        drillThroughMenu.targets = targets
        drillThroughMenu.popup(sceneX, sceneY)
    }

    // UX8.5: hovering a bar / column of a chart with a Report page tooltip shows that page, filtered to the hovered category, after a short delay
    property string tooltipHoverVisual: ""
    property string tooltipHoverLabel: ""
    property real tooltipHoverX: 0
    property real tooltipHoverY: 0
    property rect tooltipCardRect: Qt.rect(0, 0, 0, 0)  // UX9.2 B5: the hovered chart card in window coordinates
    property bool tooltipHoverDefault: false  // UX9.4 B1: the hovered chart shows the Default popup, not a Report page
    function tooltipHoverAt(visualName, label, sceneX, sceneY, cardRect, isDefault) {
        const sameBar = tooltipHoverVisual === visualName && tooltipHoverLabel === label
        tooltipHoverDefault = isDefault === true
        tooltipHoverVisual = visualName
        tooltipHoverLabel = label
        tooltipHoverX = sceneX
        tooltipHoverY = sceneY
        tooltipCardRect = cardRect || Qt.rect(sceneX, sceneY, 0, 0)
        if (sameBar && (tooltipPopup.opened || defaultTooltipPopup.opened))
            return
        if (!sameBar && (tooltipPopup.opened || defaultTooltipPopup.opened)) {
            defaultTooltipPopup.close()
            tooltipPopup.close()  // moving to another bar: the old page goes, the new one shows after the delay
        }
        tooltipDelay.restart()
    }
    function tooltipHoverEnd() {
        tooltipDelay.stop()
        tooltipHoverVisual = ""
        tooltipHoverLabel = ""
        tooltipPopup.close()
        defaultTooltipPopup.close()
    }
    // UX11.3: a popup of a large table says "Calculating..." and asks again when the answer arrives
    Connections {
        target: mainWindow.studioController
        enabled: tooltipPopup.opened && tooltipPopup.content.calculating === true
        function onStateChanged() {
            if (mainWindow.tooltipHoverVisual !== "")
                tooltipPopup.content = mainWindow.studioController.tooltipPageContent(mainWindow.tooltipHoverVisual, mainWindow.tooltipHoverLabel)
        }
    }
    Timer {
        id: tooltipDelay
        objectName: "tooltipDelay"
        interval: 300
        onTriggered: {
            if (mainWindow.tooltipHoverVisual === "")
                return
            if (mainWindow.tooltipHoverDefault) {
                const shown = mainWindow.studioController.defaultTooltipContent(mainWindow.tooltipHoverVisual, mainWindow.tooltipHoverLabel)
                if (shown.ok) {
                    defaultTooltipPopup.rows = shown.rows
                    defaultTooltipPopup.open()
                }
                return
            }
            tooltipPopup.content = mainWindow.studioController.tooltipPageContent(mainWindow.tooltipHoverVisual, mainWindow.tooltipHoverLabel)
            if (tooltipPopup.content.ok || String(tooltipPopup.content.message) !== "") {
                tooltipPopup.label = mainWindow.tooltipHoverLabel
                tooltipPopup.open()
            }
        }
    }
    // UX9.2 B5 (OI-110): the popup sits beside the hovered chart card (right, left, below, above, the first place it fits in the
    // window), so it never covers the hovered bar (a bar is inside its card); the old place beside the pointer is the last resort
    function tooltipSpot(w, h) {
        const margin = 4, gap = 8
        const card = tooltipCardRect
        const cy = Math.max(margin, Math.min(mainWindow.height - h - margin, tooltipHoverY - h / 2))
        const cx = Math.max(margin, Math.min(mainWindow.width - w - margin, tooltipHoverX - w / 2))
        const places = [
            Qt.point(card.x + card.width + gap, cy),
            Qt.point(card.x - gap - w, cy),
            Qt.point(cx, card.y + card.height + gap),
            Qt.point(cx, card.y - gap - h)
        ]
        for (let i = 0; i < places.length; ++i) {
            const place = places[i]
            if (card.width > 0 && place.x >= margin && place.y >= margin
                    && place.x + w <= mainWindow.width - margin && place.y + h <= mainWindow.height - margin)
                return place
        }
        return Qt.point(Math.max(margin, Math.min(mainWindow.width - w - margin, tooltipHoverX + 14)),
                        Math.max(margin, Math.min(mainWindow.height - h - margin, tooltipHoverY + 14)))
    }
    // UX9.4 B1 (OI-096): the Default tooltip: the category field and its value, then each value field and its value, beside the pointer
    Popup {
        id: defaultTooltipPopup
        objectName: "defaultTooltipPopup"
        parent: Overlay.overlay
        modal: false
        focus: false
        closePolicy: Popup.NoAutoClose
        padding: 8
        property var rows: []
        readonly property string plainText: rows.map(function(row) { return String(row.name) + ": " + String(row.value) }).join("\n")
        x: Math.max(4, Math.min(mainWindow.width - width - 4, mainWindow.tooltipHoverX + 14))
        y: Math.max(4, Math.min(mainWindow.height - height - 4, mainWindow.tooltipHoverY + 14))
        background: Rectangle { color: "#ffffff"; border.color: "#aab0b4"; radius: 4 }
        contentItem: Column {
            spacing: 2
            Repeater {
                model: defaultTooltipPopup.rows
                delegate: Row {
                    required property var modelData
                    required property int index
                    spacing: 12
                    Text {
                        objectName: "defaultTooltipName_" + index
                        text: String(modelData.name)
                        color: "#5d6975"
                        font.pixelSize: ThemeTokens.smallSize
                    }
                    Text {
                        objectName: "defaultTooltipValue_" + index
                        text: String(modelData.value)
                        color: "#1f2933"
                        font.bold: true
                        font.pixelSize: ThemeTokens.smallSize
                    }
                }
            }
        }
    }
    Popup {
        id: tooltipPopup
        objectName: "tooltipPopup"
        parent: Overlay.overlay
        modal: false
        focus: false
        closePolicy: Popup.NoAutoClose
        padding: 6
        property var content: ({ ok: false, message: "", pageName: "", width: 0, height: 0, visuals: [] })
        property string label: ""
        readonly property var items: content.visuals || []
        readonly property real extentRight: Math.max(1, items.reduce(function(m, v) { return Math.max(m, Number(v.x) + Number(v.width)) }, 1))
        readonly property real extentBottom: Math.max(1, items.reduce(function(m, v) { return Math.max(m, Number(v.y) + Number(v.height)) }, 1))
        readonly property real pageWidth: Math.max(160, Number(content.width) || 320)
        readonly property real pageHeight: Math.max(80, Number(content.height) || 240)
        readonly property real fit: Math.min(1, pageWidth / extentRight, pageHeight / extentBottom)
        readonly property point spot: mainWindow.tooltipSpot(width, height)
        x: spot.x
        y: spot.y
        width: (content.ok ? pageWidth : 300) + 12
        height: (content.ok ? pageHeight : messageText.implicitHeight + 12) + 12
        background: Rectangle { color: "#ffffff"; border.color: "#aab0b4"; radius: 4 }
        contentItem: Item {
            Text {
                id: messageText
                objectName: "tooltipPopupMessage"
                visible: !tooltipPopup.content.ok
                anchors.fill: parent
                text: String(tooltipPopup.content.message || "")
                wrapMode: Text.WordWrap
                color: "#303030"
                font.pixelSize: ThemeTokens.smallSize
            }
            Item {
                id: tooltipCanvas
                objectName: "tooltipPopupCanvas"
                visible: tooltipPopup.content.ok
                anchors.fill: parent
                clip: true
                Repeater {
                    model: tooltipPopup.items
                    delegate: Item {
                        required property var modelData
                        x: Number(modelData.x) * tooltipPopup.fit
                        y: Number(modelData.y) * tooltipPopup.fit
                        width: Number(modelData.width)
                        height: Number(modelData.height)
                        scale: tooltipPopup.fit
                        transformOrigin: Item.TopLeft
                        CardVisual {
                            objectName: "tooltipCard_" + String(modelData.title)
                            visible: modelData.cardData !== undefined
                            anchors.fill: parent
                            title: String(modelData.title)
                            visualName: String(modelData.title)
                            cardData: modelData.cardData !== undefined ? modelData.cardData : ({ label: "", value: "", aggregation: "", highlight_value: "", has_highlights: false })
                            valueColor: modelData.color ? String(modelData.color) : "#0078D4"
                        }
                        ChartCard {
                            objectName: "tooltipChart_" + String(modelData.title)
                            visible: modelData.series !== undefined
                            anchors.fill: parent
                            title: String(modelData.title)
                            visualName: "tooltip:" + String(modelData.title)
                            chartType: String(modelData.type)
                            series: modelData.series !== undefined ? modelData.series : []
                            contentMargin: 6      // UX9.2 B5: the popup chart keeps its title whole at the default 320 x 240 page
                            titleFontSize: 11
                        }
                        TableCard {
                            objectName: (modelData.type === "matrix" ? "tooltipMatrix_" : "tooltipTable_") + String(modelData.title)
                            visible: modelData.tableData !== undefined
                            anchors.fill: parent
                            title: String(modelData.title)
                            isMatrix: modelData.type === "matrix"
                            visualName: "tooltip:" + String(modelData.title)
                            tableData: modelData.tableData !== undefined ? modelData.tableData : ({ columns: [], rows: [], total_rows: 0 })
                            totalsData: modelData.totalsData !== undefined ? modelData.totalsData : ({})
                            filterOnCategory: false
                        }
                        Text {
                            objectName: "tooltipNote_" + String(modelData.title)
                            visible: modelData.note !== undefined && String(modelData.note).length > 0
                            anchors.fill: parent
                            text: modelData.note !== undefined ? String(modelData.note) : ""
                            wrapMode: Text.WordWrap
                            color: "#606060"
                            font.pixelSize: ThemeTokens.smallSize
                        }
                    }
                }
            }
        }
    }

    Menu {
        id: drillThroughMenu
        objectName: "drillThroughMenu"
        parent: Overlay.overlay
        property string visualName: ""
        property string label: ""
        property var targets: []
        Menu {
            id: drillThroughSubmenu
            objectName: "drillThroughSubmenu"
            title: "Drill through"
            Repeater {
                model: drillThroughMenu.targets
                MenuItem {
                    required property var modelData
                    objectName: "drillThroughTarget_" + String(modelData.name)
                    text: String(modelData.name)
                    onTriggered: mainWindow.studioController.drillThrough(drillThroughMenu.visualName, drillThroughMenu.label, String(modelData.id))
                }
            }
        }
    }

    FileDialog {
        id: reportPdfFileDialog
        objectName: "reportPdfFileDialog"
        title: "Export report to PDF"
        fileMode: FileDialog.SaveFile
        nameFilters: ["PDF documents (*.pdf)"]
        defaultSuffix: "pdf"
        onAccepted: mainWindow.beginReportPdfExport(selectedFile.toLocalFile())
    }

    Timer {
        id: reportPdfCaptureTimer
        interval: 100
        repeat: false
        onTriggered: {
            if (!mainWindow.reportPdfCapture)
                return
            const capturePath = mainWindow.studioController.reportPageCapturePath(
                Number(mainWindow.reportPdfCapture.nextIndex)
            )
            if (!capturePath) {
                mainWindow.finishReportPdfCaptureError("A temporary report image path could not be created.")
                return
            }
            const accepted = reportPageBody.grabToImage(function(result) {
                if (!mainWindow.reportPdfCapture)
                    return
                if (!result.saveToFile(capturePath)) {
                    mainWindow.finishReportPdfCaptureError("Qt could not save a rendered report page.")
                    return
                }
                const imagePaths = mainWindow.reportPdfCapture.images.slice()
                imagePaths.push(capturePath)
                mainWindow.reportPdfCapture.images = imagePaths
                mainWindow.reportPdfCapture.nextIndex++
                mainWindow.captureNextReportPdfPage()
            }, Qt.size(2560, 1440))
            if (!accepted)
                mainWindow.finishReportPdfCaptureError("Qt could not render a report page for PDF export.")
        }
    }

    readonly property var ribbonTabs: ["File", "Home", "Insert", "Modeling", "View", "Optimize", "Help", "Table tools", "Measure tools", "Column tools"]
    // Contextual tabs: Table tools in Data view (or while a column is being written), Measure
    // tools while a measure is selected in the Data pane or being written in the formula bar,
    // and Column tools when a column is selected in Table view.
    readonly property bool formulaBarActive: mainWindow.studioController.formulaBar.active
    readonly property string formulaBarMode: mainWindow.studioController.formulaBar.mode
    readonly property bool columnToolsVisible: mainWindow.studioController.sourceLoaded
            && mainWindow.studioController.currentView === "Data"
            && !formulaBarActive
            && selectedFieldBinding !== ""
            && measureNameForBinding(selectedFieldBinding) === ""
            && (mainWindow.studioController.headers || []).indexOf(String(mainWindow.studioController.visualFieldLabel ? mainWindow.studioController.visualFieldLabel(selectedFieldBinding) : selectedFieldBinding)) >= 0
    readonly property bool measureToolsVisible: mainWindow.studioController.sourceLoaded
            && ((formulaBarActive && formulaBarMode === "measure")
                || (!formulaBarActive && mainWindow.studioController.currentView === "Data"
                    && measureNameForBinding(selectedFieldBinding) !== ""))
    readonly property bool tableToolsVisible: mainWindow.studioController.sourceLoaded
            && (mainWindow.studioController.currentView === "Data" || (formulaBarActive && formulaBarMode === "column"))
    readonly property var visibleRibbonTabs: {
        const tabs = ["File", "Home", "Insert", "Modeling", "View", "Optimize", "Help"]
        if (tableToolsVisible)
            tabs.push("Table tools")
        if (columnToolsVisible)
            tabs.push("Column tools")
        if (measureToolsVisible)
            tabs.push("Measure tools")
        return tabs
    }
    onVisibleRibbonTabsChanged: {
        if (visibleRibbonTabs.indexOf(ribbonTabName) < 0)
            ribbonTabName = "Home"
    }
    onFormulaBarActiveChanged: {
        // The mode property updates right after `active`, so read it on the next turn.
        Qt.callLater(function() {
            if (mainWindow.formulaBarActive)
                mainWindow.ribbonTabName = mainWindow.formulaBarMode === "measure" ? "Measure tools" : "Table tools"
        })
    }
    readonly property var dataHomeGroups: [
        { title: "Data", actions: [
            { label: "Get data", visibleLabel: "Get data", width: 56, iconName: "getData", commandId: "data.openPicker", splitGetData: true, description: "Choose a connector from the full data source picker." },
            { label: "Excel workbook", visibleLabel: "Excel\nworkbook", width: 50, iconName: "excel", commandId: "data.importExcel", description: "Import a workbook from an Excel file." },
            { label: "OneLake catalog", visibleLabel: "OneLake\ncatalog", width: 50, iconName: "databaseLink", commandId: "disabled.oneLake", available: false, description: "OneLake connections require an external service and are not available in this local release." },
            { label: "SQL Server", visibleLabel: "SQL Server", width: 44, iconName: "database", commandId: "data.sqlServer", description: "Connect to SQL Server over ODBC, preview a table or view, and import it locally." },
            { label: "Enter data", visibleLabel: "Enter\ndata", width: 38, iconName: "tableAdd", commandId: "data.source.enterData", description: "Create a local table from typed or pasted delimited data." },
            { label: "Dataverse", visibleLabel: "Dataverse", width: 46, iconName: "table", commandId: "disabled.dataverse", available: false, description: "Dataverse connections require an external service and are not available in this local release." },
            { label: "Recent sources", visibleLabel: "Recent\nsources", width: 46, iconName: "history", commandId: "data.recentSources", description: "Show a recently loaded data source." },
        ]},
        { title: "Queries", actions: [
            { label: "Transform data", visibleLabel: "Transform\ndata", width: 48, iconName: "tableEdit", commandId: "data.transform", description: "Preview and apply local steps to the active table." },
            { label: "Power Query Advanced Editor (M)", visibleLabel: "Advanced Editor\n(M)", width: 72, iconName: "tableEdit", commandId: "data.powerQueryM", description: "Edit and preview a supported Power Query M script for the active table." },
            { label: "Append queries", visibleLabel: "Append\nqueries", width: 52, iconName: "tableAdd", commandId: "data.appendQueries", description: "Append two loaded tables with matching ordered columns." },
            { label: "Merge queries", visibleLabel: "Merge\nqueries", width: 52, iconName: "relationship", commandId: "data.mergeQueries", description: "Join two loaded tables by matching selected columns." },
            { label: "Refresh", visibleLabel: "Refresh", width: 42, iconName: "refresh", commandId: "data.refresh", description: "Reload the active linked source and its included dependent queries." },
            { label: "Refresh all", visibleLabel: "Refresh\nall", width: 46, iconName: "refresh", commandId: "data.refreshAll", description: "Reload every supported linked source and rebuild included saved queries." }
        ]},
        { title: "Calculations", actions: [
            { label: "New DAX measure", visibleLabel: "New DAX\nmeasure", width: 54, iconName: "measure", commandId: "data.newMeasure", description: "Create a local DAX measure for the active table." },
            { label: "Quick measure", visibleLabel: "Quick\nmeasure", width: 46, iconName: "quickMeasure", commandId: "data.quickMeasure", description: "Create a sum, average, or count measure for a selected field." },
            { label: "New calculated column", visibleLabel: "New\ncolumn", width: 46, iconName: "column", commandId: "model.newCalculatedColumn", description: "Create a local DAX calculated column on the active table." },
            { label: "New calculated table", visibleLabel: "New\ntable", width: 46, iconName: "tableAdd", commandId: "model.newCalculatedTable", description: "Create a DISTINCT calculated table from a loaded model column." }
        ]},
        { title: "Workspace", actions: [
            { label: "Report view", visibleLabel: "Report\nview", width: 42, iconName: "report", commandId: "view.report", description: "Switch to Report view." },
            { label: "Model view", visibleLabel: "Model\nview", width: 42, iconName: "model", commandId: "view.model", description: "Switch to Model view." }
        ]}
    ]
    readonly property var ribbonDefinitions: [
        { groups: [
            { title: "Project", actions: [
                { label: "New project", visibleLabel: "New", iconName: "file", commandId: "project.new", description: "Create a new project." },
                { label: "Open project", visibleLabel: "Open", iconName: "open", commandId: "project.open", description: "Open a saved Analytics Studio project." },
                { label: "Save", visibleLabel: "Save", iconName: "save", commandId: "project.save", description: "Save the current project." },
                { label: "Save as", visibleLabel: "Save as", iconName: "saveAs", commandId: "project.saveAs", description: "Save a copy to another location." },
                { label: "Export report (PDF)", visibleLabel: "Export PDF", iconName: "pdf", commandId: "report.exportPdf", description: "Export visible report pages as an A4 landscape PDF." },
                { label: "Quit Analytics Studio", visibleLabel: "Quit", iconName: "close", commandId: "app.quit", description: "Close Analytics Studio." }
            ]},
            { title: "Data", actions: [
                { label: "Get data", visibleLabel: "Get data", width: 56, iconName: "getData", commandId: "data.openPicker", splitGetData: true, description: "Choose a connector from the full data source picker." },
                { label: "Import data", visibleLabel: "Import\ndata", iconName: "table", commandId: "data.importFile", description: "Import a CSV, Excel, or JSON file." },
                { label: "Export data", visibleLabel: "Export", iconName: "share", commandId: "project.exportData", description: "Export the active table to a CSV file." }
            ]}
        ]},
        { groups: [
            { title: "Clipboard", actions: [
                { label: "Paste", visibleLabel: "Paste", width: 28, iconName: "paste", commandId: "format.paste", description: "Paste a visual from the clipboard." },
                { label: "Cut", visibleLabel: "Cut", width: 28, iconName: "cut", commandId: "format.cut", description: "Cut the selected visual." },
                { label: "Copy", visibleLabel: "Copy", width: 28, iconName: "copy", commandId: "format.copy", description: "Copy the selected visual." },
                { label: "Format painter", visibleLabel: "Format\npainter", width: 40, iconName: "formatPainter", commandId: "format.painter", description: "Copy format of the selected report visual." }
            ]},
            { title: "Data", actions: [
                { label: "Get data", visibleLabel: "Get data", width: 56, iconName: "getData", commandId: "data.openPicker", splitGetData: true, description: "Choose a connector from the full data source picker." },
                { label: "Excel workbook", visibleLabel: "Excel\nworkbook", width: 50, iconName: "excel", commandId: "data.importExcel", description: "Import a workbook from an Excel file." },
                { label: "OneLake catalog", visibleLabel: "OneLake\ncatalog", width: 50, iconName: "databaseLink", commandId: "disabled.oneLake", available: false, description: "OneLake connections require an external service and are not available in this local release." },
                { label: "SQL Server", visibleLabel: "SQL Server", width: 44, iconName: "database", commandId: "data.sqlServer", description: "Connect to SQL Server over ODBC, preview a table or view, and import it locally." },
                { label: "Enter data", visibleLabel: "Enter\ndata", width: 38, iconName: "tableAdd", commandId: "data.source.enterData", description: "Create a local table from typed or pasted delimited data." },
                { label: "Dataverse", visibleLabel: "Dataverse", width: 46, iconName: "table", commandId: "disabled.dataverse", available: false, description: "Dataverse connections require an external service and are not available in this local release." },
                { label: "Recent sources", visibleLabel: "Recent\nsources", width: 46, iconName: "history", commandId: "data.recentSources", description: "Show a recently loaded data source." }
            ]},
            { title: "Queries", actions: [
                { label: "Transform data", visibleLabel: "Transform\ndata", width: 42, iconName: "tableEdit", commandId: "data.transform", description: "Preview and apply local steps to the active table." },
                { label: "Power Query Advanced Editor (M)", visibleLabel: "Advanced Editor\n(M)", width: 66, iconName: "tableEdit", commandId: "data.powerQueryM", description: "Edit and preview a supported Power Query M script for the active table." },
                { label: "Refresh", visibleLabel: "Refresh", width: 30, iconName: "refresh", commandId: "data.refresh", description: "Reload the active linked source and its included dependent queries." },
                { label: "Refresh all", visibleLabel: "Refresh\nall", width: 38, iconName: "refresh", commandId: "data.refreshAll", description: "Reload every supported linked source and rebuild included saved queries." }
            ]},
            { title: "Insert", actions: [
                { label: "New visual", visibleLabel: "New\nvisual", iconName: "visual", commandId: "insert.newVisual", description: "Choose a supported visual type to add to this page." },
                { label: "Text box", visibleLabel: "Text box", iconName: "text", commandId: "insert.textBox", description: "Insert an editable report text box." },
                { label: "More visuals", visibleLabel: "More\nvisuals", width: 40, iconName: "visual", commandId: "insert.moreVisuals", hasDropdown: true, description: "Browse visuals from AppSource or your files." }
            ]},
            { title: "Calculations", actions: [
                { label: "New visual calculation", visibleLabel: "New visual\ncalculation", width: 60, iconName: "dataLine", commandId: "disabled.visualCalculation", available: false, description: "Visual calculations are not available in this release." },
                { label: "New DAX measure", visibleLabel: "New\nmeasure", width: 46, iconName: "measure", commandId: "data.newMeasure", description: "Create a local DAX measure for the loaded table." },
                { label: "Quick measure", visibleLabel: "Quick\nmeasure", width: 40, iconName: "quickMeasure", commandId: "data.quickMeasure", description: "Create a sum, average, or count measure for a selected field." }
            ]},
            { title: "Sensitivity", actions: [
                { label: "Sensitivity", visibleLabel: "Sensitivity", width: 62, iconName: "security", commandId: "disabled.sensitivity", available: false, description: "Sensitivity labels are not available in this release." }
            ]},
            { title: "Share", actions: [
                { label: "Publish", visibleLabel: "Publish", width: 42, iconName: "share", commandId: "service.publish", available: false, description: "Publishing requires a service integration that is not available in this release." }
            ]},
        ]},
        { groups: [
            { title: "Pages", compact: true, actions: [
                { label: "New page", visibleLabel: "New\npage", width: 48, hasDropdown: true, iconName: "page", commandId: "report.addPage", description: "Add a report page." }
            ]},
            { title: "Visuals", compact: true, actions: [
                { label: "New visual", visibleLabel: "New\nvisual", width: 44, appearanceAvailable: true, iconName: "newVisual", commandId: "insert.newVisual", description: "Choose a supported blank visual type." },
                { label: "More visuals", visibleLabel: "More\nvisuals", width: 46, hasDropdown: true, appearanceAvailable: true, iconName: "moreVisuals", commandId: "insert.moreVisuals", description: "Browse visuals from AppSource or your files." }
            ]},
            { title: "AI visuals", compact: true, actions: [
                { label: "Key influencers", visibleLabel: "Key\ninfluencers", width: 58, appearanceAvailable: true, iconName: "keyInfluencers", commandId: "disabled.keyInfluencers", available: false, description: "Key influencers visuals are not available in this release." },
                { label: "Decomposition tree", visibleLabel: "Decomposition\ntree", width: 84, appearanceAvailable: true, iconName: "decomposition", commandId: "disabled.decomposition", available: false, description: "Decomposition tree visuals are not available in this release." },
                { label: "Narrative", visibleLabel: "Narrative", width: 50, appearanceAvailable: true, iconName: "narrative", commandId: "disabled.narrative", available: false, description: "Narrative visuals are not available in this release." }
            ]},
            { title: "Elements", compact: true, actions: [
                { label: "Text box", visibleLabel: "Text\nbox", width: 38, appearanceAvailable: true, iconName: "text", commandId: "insert.textBox", description: "Insert an editable report text box." },
                { label: "Buttons", visibleLabel: "Buttons", width: 46, hasDropdown: true, appearanceAvailable: true, iconName: "button", commandId: "insert.buttons", description: "Insert a clickable report button to trigger actions." },
                { label: "Shapes", visibleLabel: "Shapes", width: 43, hasDropdown: true, appearanceAvailable: true, iconName: "shape", commandId: "insert.shapes", description: "Insert a report shape." },
                { label: "Image", visibleLabel: "Image", width: 34, appearanceAvailable: true, iconName: "image", commandId: "insert.image", description: "Insert an image from a local file." }
            ]},
            { title: "Sparklines", compact: true, actions: [
                { label: "Add a sparkline", visibleLabel: "Add a\nsparkline", width: 52, iconName: "sparkline", commandId: "disabled.sparkline", available: false, description: "Sparklines are not available in this release." }
            ]}
        ]},
        { groups: [
            { title: "Data & model", actions: [
                { label: "Data view", visibleLabel: "Data\nview", iconName: "data", commandId: "view.data", description: "Switch to Data view." },
                { label: "Model view", visibleLabel: "Model\nview", iconName: "model", commandId: "view.model", description: "Switch to Model view." }
            ]},
            { title: "Relationships", actions: [
                { label: "Manage relationships", visibleLabel: "Manage\nrelationships", width: 72, iconName: "relationship", commandId: "model.manageRelationships", description: "Create, edit, or remove relationships between loaded model tables." }
            ]},
            { title: "Calculations", actions: [
                { label: "New visual calculation", visibleLabel: "New visual\ncalculation", width: 62, iconName: "dataLine", commandId: "disabled.visualCalculation", available: false, description: "Visual calculations are not available in this release." },
                { label: "New DAX measure", visibleLabel: "New\nmeasure", width: 46, iconName: "measure", commandId: "data.newMeasure", description: "Create a local DAX measure for the loaded table." },
                { label: "Quick measure", visibleLabel: "Quick\nmeasure", width: 40, iconName: "quickMeasure", commandId: "data.quickMeasure", description: "Create a sum, average, or count measure for a selected field." },
                { label: "New column", visibleLabel: "New\ncolumn", iconName: "column", commandId: "model.newCalculatedColumn", description: "Create, edit, or remove a local DAX calculated column on the active table." },
                { label: "New table", visibleLabel: "New\ntable", iconName: "tableAdd", commandId: "model.newCalculatedTable", description: "Create a DISTINCT calculated table from a loaded model column." }
            ]},
            { title: "Calendars", actions: [
                { label: "New calendar table", visibleLabel: "New calendar\ntable", width: 52, iconName: "calendar", commandId: "model.newCalendarTable", description: "Generate a saved, contiguous calendar table from dates or the model's date columns." },
                { label: "Mark as date table", visibleLabel: "Mark as\ndate table", width: 48, iconName: "calendar", commandId: "model.markDateTable", description: "Mark or unmark a loaded Date or DateTime column as a date table." }
            ]},
            { title: "Page refresh", actions: [
                { label: "Change detection", visibleLabel: "Change\ndetection", width: 56, iconName: "refresh", commandId: "disabled.changeDetection", available: false, description: "Change detection is not available in this release." }
            ]},
            { title: "Parameters", actions: [
                { label: "Power Query parameters", visibleLabel: "Power Query\nparameters", width: 72, iconName: "form", commandId: "data.transform", description: "Open the Power Query Editor to create, edit, and apply project parameters." }
            ]},
            { title: "Security", actions: [
                { label: "Manage roles", visibleLabel: "Manage\nroles", width: 48, iconName: "security", commandId: "security.manageRoles", available: false, description: "Role authoring and row-level security are not available in this release." },
                { label: "View as", visibleLabel: "View as", width: 42, iconName: "eye", commandId: "security.viewAs", available: false, description: "Role previews and row-level security are not available in this release." }
            ]},
            { title: "Q&A", actions: [
                { label: "Q&A setup", visibleLabel: "Q&A\nsetup", width: 46, iconName: "question", commandId: "ai.qa", available: false, description: "Q&A and natural-language report authoring are not available in this release." },
                { label: "Language", visibleLabel: "Language", width: 58, iconName: "format", commandId: "disabled.language", available: false, description: "Natural language configuration is not available in this release." },
                { label: "Linguistic schema", visibleLabel: "Linguistic\nschema", width: 58, iconName: "math", commandId: "disabled.linguisticSchema", available: false, description: "Linguistic schema editing is not available in this release." }
            ]}
        ]},
        { groups: [
            { title: "Themes", actions: [
                { label: "Default theme", visibleLabel: "Default\ntheme", iconName: "paintBrush", commandId: "theme.default", description: "Apply the default Power BI theme." },
                { label: "Executive theme", visibleLabel: "Executive\ntheme", iconName: "paintBrush", commandId: "theme.executive", description: "Apply a dark blue/grey corporate theme." },
                { label: "High Contrast", visibleLabel: "High\nContrast", iconName: "paintBrush", commandId: "theme.highContrast", description: "Apply High Contrast theme for accessibility." },
                { label: "Sunset theme", visibleLabel: "Sunset\ntheme", iconName: "paintBrush", commandId: "theme.sunset", description: "Apply the Sunset warm color theme." }
            ]},
            { title: "Scale to fit", actions: [
                { label: "Page view", visibleLabel: "Page view", iconName: "fit", commandId: "view.zoomFit", description: "Fit the report page in the available workspace." },
                { label: "Mobile layout", visibleLabel: "Mobile\nlayout", iconName: "phone", commandId: "view.mobileLayout", available: false, description: "Mobile report layout is not available in this release." }
            ]},
            { title: "Page options", actions: [
                { label: "Gridlines", visibleLabel: "Gridlines", iconName: "grid", commandId: "disabled.gridlines", available: false, description: "Canvas gridlines are not available in this release." },
                { label: "Snap to grid", visibleLabel: "Snap to\ngrid", iconName: "grid", commandId: "disabled.snapGrid", available: false, description: "Grid snapping is not available in this release." },
                { label: "Lock objects", visibleLabel: "Lock\nobjects", iconName: "lock", commandId: "disabled.lockObjects", available: false, description: "Object locking is not available in this release." }
            ]},
            { title: "Show panes", actions: [
                { label: "Filters", visibleLabel: "Filters", iconName: "filter", commandId: "view.filters", description: "Show or collapse the Filters pane." },
                { label: "Bookmarks", visibleLabel: "Bookmarks", iconName: "bookmark", commandId: "view.bookmarks", description: "Show or hide the Bookmarks pane." },
                { label: "Selection", visibleLabel: "Selection", iconName: "visual", commandId: "view.selection", description: "Show or hide the Selection pane." },
                { label: "Performance analyzer", visibleLabel: "Performance\nanalyzer", iconName: "optimize", commandId: "disabled.performance", available: false, description: "Performance analysis is not available in this release." },
                { label: "Sync slicers", visibleLabel: "Sync\nslicers", iconName: "refresh", commandId: "view.syncSlicers", description: "Show or hide the Sync slicers pane: choose the pages a slicer filters and where it is shown." }
            ]},
            { title: "Workspace", actions: [
                { label: "Visualizations pane", visibleLabel: "Visualizations", iconName: "visual", commandId: "view.visualizations", description: "Show or hide the Visualizations pane." },
                { label: "Data pane", visibleLabel: "Data pane", iconName: "data", commandId: "view.dataPane", description: "Show or collapse the Data pane." },
                { label: "Reset layout", visibleLabel: "Reset\nlayout", iconName: "reset", commandId: "view.resetLayout", description: "Restore the default pane and zoom layout." }
            ]}
        ]},
        { groups: [
            { title: "Queries", actions: [
                { label: "Pause visuals", visibleLabel: "Pause\nvisuals", width: 52, iconName: "pause", commandId: "disabled.pauseVisuals", available: false, description: "Pausing visual queries is not available in this release." },
                { label: "Refresh visuals", visibleLabel: "Refresh\nvisuals", width: 60, iconName: "refresh", commandId: "disabled.refreshVisuals", available: false, description: "Visual-only refresh is not available in this release." }
            ]},
            { title: "Report", actions: [
                { label: "Optimization presets", visibleLabel: "Optimization\npresets", width: 76, iconName: "optimize", commandId: "disabled.optimizationPresets", available: false, description: "Optimization presets are not available in this release." }
            ]},
            { title: "Review", actions: [
                { label: "Performance analyzer", visibleLabel: "Performance\nanalyzer", width: 82, iconName: "optimize", commandId: "disabled.performance", available: false, description: "Performance analysis is not available in this release." }
            ]},
            { title: "Apply", actions: [
                { label: "Apply all slicers", visibleLabel: "Apply all\nslicers", width: 62, iconName: "checkmark", commandId: "disabled.applySlicers", available: false, description: "Slicers are not available in this release." }
            ]}
        ]},
        { groups: [
            { title: "Learn", actions: [
                { label: "Guided learning", visibleLabel: "Guided\nlearning", iconName: "book", commandId: "disabled.guidedLearning", available: false, description: "Guided learning is not available in this release." },
                { label: "Training videos", visibleLabel: "Training\nvideos", iconName: "video", commandId: "disabled.trainingVideos", available: false, description: "Training videos are not available in this release." },
                { label: "Documentation", visibleLabel: "Documentation", iconName: "format", commandId: "help.projectFormat", description: "Open the Analytics Studio project format guide." }
            ]},
            { title: "Support", actions: [
                { label: "About", visibleLabel: "About", iconName: "about", commandId: "help.about", description: "About Analytics Studio." },
                { label: "Keyboard shortcuts", visibleLabel: "Keyboard\nshortcuts", width: 52, iconName: "shortcuts", commandId: "help.shortcuts", description: "Show available keyboard shortcuts." },
                { label: "Get support", visibleLabel: "Get\nsupport", iconName: "support", commandId: "disabled.support", available: false, description: "External support is not available in this release." }
            ]},
            { title: "Community", actions: [
                { label: "Community", visibleLabel: "Community", iconName: "people", commandId: "disabled.community", available: false, description: "Community links are not available in this release." },
                { label: "Submit an idea", visibleLabel: "Submit an\nidea", iconName: "lightbulb", commandId: "disabled.idea", available: false, description: "Feedback submission is not available in this release." }
            ]},
            { title: "Tools", actions: [
                { label: "Examples", visibleLabel: "Examples", iconName: "table", commandId: "disabled.examples", available: false, description: "Example projects are not available in this release." }
            ]}
        ]},
        { groups: [
            { title: "Structure", kind: "tableStructure", actions: [] },
            { title: "Calendars", actions: [
                { label: "New calendar table", visibleLabel: "New calendar\ntable", width: 52, iconName: "calendar", commandId: "model.newCalendarTable", description: "Generate a saved, contiguous calendar table from dates or the model's date columns." },
                { label: "Mark as date table", visibleLabel: "Mark as\ndate table", width: 48, iconName: "calendar", commandId: "model.markDateTable", description: "Mark or unmark a loaded Date or DateTime column as a date table." }
            ]},
            { title: "Relationships", actions: [
                { label: "Manage relationships", visibleLabel: "Manage\nrelationships", width: 72, iconName: "relationship", commandId: "model.manageRelationships", description: "Create, edit, or remove relationships between loaded model tables." }
            ]},
            { title: "Calculations", actions: [
                { label: "New measure", visibleLabel: "New\nmeasure", width: 46, iconName: "measure", commandId: "data.newMeasure", description: "Create a measure in the formula bar." },
                { label: "Quick measure", visibleLabel: "Quick\nmeasure", width: 46, iconName: "quickMeasure", commandId: "data.quickMeasure", description: "Create a sum, average, or count measure for a selected field." },
                { label: "New column", visibleLabel: "New\ncolumn", width: 46, iconName: "column", commandId: "model.newCalculatedColumn", description: "Create a calculated column in the formula bar." },
                { label: "New table", visibleLabel: "New\ntable", width: 46, iconName: "tableAdd", commandId: "model.newCalculatedTable", description: "Create a DISTINCT calculated table from a loaded model column." }
            ]}
        ]},
        { groups: [
            { title: "Structure", kind: "measureStructure", actions: [] },
            { title: "Formatting", kind: "measureFormatting", actions: [] },
            { title: "Properties", kind: "measureProperties", actions: [] },
            { title: "Calculations", actions: [
                { label: "New measure", visibleLabel: "New\nmeasure", width: 46, iconName: "measure", commandId: "data.newMeasure", description: "Create a measure in the formula bar." },
                { label: "Quick measure", visibleLabel: "Quick\nmeasure", width: 46, iconName: "quickMeasure", commandId: "data.quickMeasure", description: "Create a sum, average, or count measure for a selected field." }
            ]}
        ]},
        { groups: [
            { title: "Structure", kind: "columnStructure", actions: [] },
            { title: "Formatting", kind: "columnFormatting", actions: [] },
            { title: "Properties", kind: "columnProperties", actions: [] },
            { title: "Sort", kind: "columnSort", actions: [] },
            { title: "Groups", kind: "columnGroups", actions: [] },
            { title: "Relationships", actions: [
                { label: "Manage relationships", visibleLabel: "Manage\nrelationships", width: 72, iconName: "relationship", commandId: "model.manageRelationships", description: "Create, edit, or remove relationships between loaded model tables." }
            ]},
            { title: "Calculations", actions: [
                { label: "New column", visibleLabel: "New\ncolumn", width: 46, iconName: "column", commandId: "model.newCalculatedColumn", description: "Create a calculated column in the formula bar." }
            ]}
        ]}
    ]

    function ribbonIndexForName(tabName) {
        const index = ribbonTabs.indexOf(tabName)
        return index >= 0 ? index : 1
    }

    function groupsForRibbonTab(tabDefinition, tabName) {
        if (mainWindow.studioController.currentView === "Data" && tabName === "Home")
            return dataHomeGroups
        return tabDefinition.groups || []
    }

    function selectRibbonForView(viewName) {
        ribbonTabName = viewName === "Model" ? "Modeling" : "Home"
    }

    function navigateToView(viewName) {
        mainWindow.studioController.setCurrentView(viewName)
    }

    // Card, table and matrix visuals read their data through controller slots. A slot call does
    // not register a QML dependency, so these bindings read visualRevision instead. The revision
    // moves once per event-loop turn however many stateChanged notifications one action sends, so
    // each visual computes at most once per action. A result equal to the last one is returned
    // unchanged, so an unchanged table's rows are not rebuilt. A slot that fails (PySide prints the
    // traceback and returns nothing) shows the explicit failure object, never the old numbers.
    property int visualRevision: 0
    property bool visualRevisionQueued: false
    property var visualDataCache: ({})
    function queueVisualRevision() {
        if (mainWindow.visualRevisionQueued)
            return
        mainWindow.visualRevisionQueued = true
        Qt.callLater(function() {
            mainWindow.visualRevisionQueued = false
            mainWindow.visualRevision += 1
        })
    }
    function cachedVisualData(key, read, failure) {
        mainWindow.visualRevision
        let fresh
        try {
            fresh = read()
        } catch (error) {
            fresh = undefined
        }
        if (fresh === undefined || fresh === null)
            fresh = failure()
        const json = JSON.stringify(fresh)
        const entry = mainWindow.visualDataCache[key]
        if (entry && entry.json === json)
            return entry.value
        mainWindow.visualDataCache[key] = { json: json, value: fresh }
        return fresh
    }

    Connections {
        target: mainWindow.studioController
        function onStateChanged() {
            mainWindow.queueVisualRevision()
            const viewName = String(mainWindow.studioController.currentView)
            if (mainWindow.lastWorkspaceView !== viewName) {
                mainWindow.lastWorkspaceView = viewName
                mainWindow.selectRibbonForView(viewName)
                const bar = mainWindow.studioController.formulaBar
                if (viewName !== "Data" && bar.active && !bar.isNew && !bar.dirty)
                    bar.cancel()
            }
        }
        function onFieldQueryChanged(query) {
            mainWindow.fieldSearchQuery = query
        }
        function onActiveSourceReady() {
            mainWindow.dataPaneExpanded = true
        }
    }

    // Selecting a measure or calculated column in the Data view shows its formula in the formula
    // bar (like Power BI); selecting anything else closes a formula that was only being shown.
    function syncFormulaBarToSelection() {
        const controller = mainWindow.studioController
        if (controller.currentView !== "Data" || !controller.sourceLoaded)
            return
        const bar = controller.formulaBar
        if (bar.active && bar.dirty)
            return
        const measure = mainWindow.measureNameForBinding(mainWindow.selectedFieldBinding)
        if (measure !== "") {
            bar.previewMeasureInteractive(measure)
            return
        }
        if (mainWindow.selectedFieldBinding !== "" && bar.isCalculatedColumn(mainWindow.selectedFieldBinding)) {
            bar.previewColumn(mainWindow.selectedFieldBinding)
            return
        }
        if (bar.active && !bar.isNew)
            bar.cancel()
    }
    onSelectedFieldBindingChanged: {
        Qt.callLater(function() {
            mainWindow.syncFormulaBarToSelection()
            if (mainWindow.columnToolsVisible && mainWindow.studioController.currentView === "Data")
                mainWindow.ribbonTabName = "Column tools"
        })
    }

    // Right-click menu on a field in the Data pane: author or edit DAX with the formula bar.
    Menu {
        id: fieldContextMenu
        objectName: "fieldContextMenu"
        property string binding: ""
        property string fieldTableId: ""
        property string fieldName: ""
        readonly property string measureName: mainWindow.measureNameForBinding(binding)
        readonly property bool calculatedColumn: binding !== "" && measureName === ""
                && mainWindow.studioController.formulaBar.isCalculatedColumn(binding)
        MenuItem {
            objectName: "fieldMenuNewMeasure"
            text: "New measure"
            enabled: mainWindow.studioController.sourceLoaded
            onTriggered: mainWindow.runCommand("data.newMeasure")
        }
        MenuItem {
            objectName: "fieldMenuNewColumn"
            text: "New column"
            enabled: mainWindow.studioController.sourceLoaded
            onTriggered: mainWindow.runCommand("model.newCalculatedColumn")
        }
        MenuItem {
            objectName: "fieldMenuEditMeasure"
            text: "Edit measure"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.formulaBar.beginEditMeasure(fieldContextMenu.measureName)
        }
        MenuItem {
            objectName: "fieldMenuFormatGeneral"
            text: "Format: General"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.setMeasureFormat(fieldContextMenu.measureName, "")  // OI-042
        }
        MenuItem {
            objectName: "fieldMenuFormatWhole"
            text: "Format: Whole number"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.setMeasureFormat(fieldContextMenu.measureName, "#,0")  // OI-042
        }
        MenuItem {
            objectName: "fieldMenuFormatDecimal"
            text: "Format: Decimal number"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.setMeasureFormat(fieldContextMenu.measureName, "#,0.00")  // OI-042
        }
        MenuItem {
            objectName: "fieldMenuFormatPercent"
            text: "Format: Percentage"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.setMeasureFormat(fieldContextMenu.measureName, "0.00%")  // OI-042
        }
        MenuItem {
            objectName: "fieldMenuEditColumn"
            text: "Edit column"
            visible: fieldContextMenu.calculatedColumn
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.formulaBar.beginEditColumn(fieldContextMenu.binding)
        }
        MenuItem {
            objectName: "fieldMenuRename"
            readonly property string blocked: fieldContextMenu.opened && fieldContextMenu.binding !== ""
                    ? mainWindow.studioController.fieldRenameBlock(fieldContextMenu.fieldTableId, fieldContextMenu.binding) : ""
            text: "Rename"
            enabled: blocked === ""
            ToolTip.visible: hovered && !enabled
            ToolTip.text: blocked
            onTriggered: fieldRenamePopup.begin(fieldContextMenu.fieldTableId, fieldContextMenu.binding, fieldContextMenu.fieldName)
        }
        MenuItem {
            objectName: "fieldMenuDeleteMeasure"
            text: "Delete measure"
            visible: fieldContextMenu.measureName !== ""
            height: visible ? implicitHeight : 0
            onTriggered: mainWindow.studioController.deleteMeasure(fieldContextMenu.measureName)
        }
    }


    Popup {
        id: fieldRenamePopup
        objectName: "fieldRenamePopup"
        property string fieldTableId: ""
        property string binding: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        focus: true
        padding: 16
        function begin(tableId, fieldBinding, fieldName) {
            fieldTableId = tableId
            binding = fieldBinding
            fieldRenameInput.text = fieldName
            open()
            fieldRenameInput.forceActiveFocus()
            fieldRenameInput.selectAll()
        }
        background: Rectangle { color: "#ffffff"; border.color: "#c8d2da"; radius: 6 }
        contentItem: ColumnLayout {
            spacing: 8
            Text { text: "Rename"; color: "#1f2d3a"; font.pixelSize: ThemeTokens.smallSize; font.bold: true }
            Rectangle {
                Layout.preferredWidth: 260
                Layout.preferredHeight: 30
                border.color: fieldRenameInput.activeFocus ? "#0078d4" : "#c8d2da"
                radius: 4
                TextInput {
                    id: fieldRenameInput
                    objectName: "fieldRenameInput"
                    anchors.fill: parent
                    anchors.margins: 6
                    clip: true
                    selectByMouse: true
                    color: "#1f2d3a"
                    onAccepted: {
                        if (mainWindow.studioController.renameField(fieldRenamePopup.fieldTableId, fieldRenamePopup.binding, text))
                            fieldRenamePopup.close()
                    }
                }
            }
            Text {
                Layout.preferredWidth: 260
                wrapMode: Text.WordWrap
                color: "#5d6b78"
                font.pixelSize: ThemeTokens.smallSize
                text: "Enter applies, Esc cancels. " + (mainWindow.studioController.statusMessage.indexOf("Could not rename") === 0
                                                     ? mainWindow.studioController.statusMessage : "")
            }
        }
    }


    Menu {
        id: tableContextMenu
        objectName: "tableContextMenu"
        property string tableId: ""
        property string tableName: ""
        MenuItem {
            objectName: "tableMenuExpandAll"
            text: "Expand all"
            onTriggered: mainWindow.studioController.expandAllTables()
        }
        MenuItem {
            objectName: "tableMenuCollapseAll"
            text: "Collapse all"
            onTriggered: mainWindow.studioController.collapseAllTables()
        }
        MenuSeparator {}
        MenuItem {
            objectName: "tableMenuNewMeasure"
            text: "New measure"
            enabled: mainWindow.studioController.sourceLoaded
            onTriggered: {
                if (tableContextMenu.tableId && String(tableContextMenu.tableId) !== String(mainWindow.studioController.activeTableId))
                    mainWindow.studioController.selectTable(tableContextMenu.tableId)
                mainWindow.runCommand("data.newMeasure")
            }
        }
        MenuItem {
            objectName: "tableMenuNewColumn"
            text: "New column"
            enabled: mainWindow.studioController.sourceLoaded
            onTriggered: {
                if (tableContextMenu.tableId && String(tableContextMenu.tableId) !== String(mainWindow.studioController.activeTableId))
                    mainWindow.studioController.selectTable(tableContextMenu.tableId)
                mainWindow.runCommand("model.newCalculatedColumn")
            }
        }
        MenuItem {
            objectName: "tableMenuMarkDateTable"
            text: "Mark as date table"
            enabled: mainWindow.studioController.sourceLoaded
            onTriggered: {
                if (tableContextMenu.tableId && String(tableContextMenu.tableId) !== String(mainWindow.studioController.activeTableId))
                    mainWindow.studioController.selectTable(tableContextMenu.tableId)
                mainWindow.runCommand("model.markDateTable")
            }
        }
    }


    Connections {
        target: mainWindow.studioController.formulaBar
        function onCommitted(kind, name) {
            mainWindow.expandedMeasureName = ""
            mainWindow.selectedFieldBinding = mainWindow.studioController.formulaBar.lastBinding
            Qt.callLater(mainWindow.syncFormulaBarToSelection)
        }
    }

    // UX16.1 (OI-288): a canvas text box writes its text when its editing ends; a command that saves or changes
    // the report first asks the box that still has the focus to write what it holds.
    property var currentRibbonFlick: null  // OI-298: the scrolling row of the ribbon tab that is shown
    property string pendingTextBoxFocusId: ""
    property int pendingTextBoxCursor: 0
    // The edit is held here (box id -> live text), not read from the focused item: the box may have lost the focus,
    // or be about to be rebuilt or destroyed, before the write. A box that was not changed holds no entry.
    property var pendingTextEdits: ({})
    function noteTextEdit(id, text, committed) {
        if (text === committed)
            delete pendingTextEdits[id]
        else
            pendingTextEdits[id] = text
    }
    function commitTextEdits() {
        const edits = pendingTextEdits
        const ids = Object.keys(edits)
        if (ids.length === 0)
            return
        pendingTextEdits = ({})
        // Writing rebuilds the boxes. When another text box has the focus (the click that ended the editing was on it),
        // it is remembered and takes the focus, and its caret, when it is built again.
        const focused = mainWindow.activeFocusItem
        if (focused && String(focused.objectName).indexOf("reportTextInput_") === 0) {
            const focusedId = String(focused.objectName).substring(16)
            if (ids.indexOf(focusedId) === -1) {
                mainWindow.pendingTextBoxFocusId = focusedId
                mainWindow.pendingTextBoxCursor = focused.cursorPosition
            }
        }
        for (const id of ids)
            mainWindow.studioController.set_text_box_text(id, edits[id])
    }

    // An editing that ended by itself (focus out) is written when no press on the canvas is in progress: the write
    // rebuilds the visuals, and a rebuild under the pointer ends the drag that the press started.
    property bool canvasPressed: false
    function commitEndedTextEdits() {
        const focused = mainWindow.activeFocusItem
        if (canvasPressed || (focused && String(focused.objectName).indexOf("reportTextInput_") === 0
                              && pendingTextEdits[String(focused.objectName).substring(16)] !== undefined))
            return
        commitTextEdits()
    }

    // The controller asks for the write before it changes the report under the box (page switch, page commands, undo/redo,
    // save, the unsaved-changes question of New / Open / Quit / window close).
    Connections {
        target: mainWindow.studioController
        function onCommitTextEditsRequested() { mainWindow.commitTextEdits() }
    }

    function runCommand(commandId) {
        commitTextEdits()
        switch (commandId) {
        case "project.new": clearFieldSearch(); mainWindow.studioController.executeCommand("newProject"); break
        case "project.open": clearFieldSearch(); mainWindow.studioController.executeCommand("openProject"); break
        case "project.save": mainWindow.studioController.executeCommand("saveProject"); break
        case "project.saveAs": mainWindow.studioController.executeCommand("saveProjectAs"); break
        case "project.exportData": mainWindow.studioController.executeCommand("exportData"); break
        case "report.exportPdf": mainWindow.openReportPdfDialog(); break
        case "app.quit": mainWindow.studioController.executeCommand("quit"); break
        case "data.openPicker": openGetDataPicker(null); break
        case "data.sqlServer": clearFieldSearch(); mainWindow.studioController.connectDataSource("microsoft_sql_server"); break
        case "data.importCsv": clearFieldSearch(); mainWindow.studioController.executeCommand("importCsv"); break
        case "data.importExcel": clearFieldSearch(); mainWindow.studioController.executeCommand("importExcel"); break
        case "data.importFile": clearFieldSearch(); mainWindow.studioController.executeCommand("importData"); break
        case "data.enterBlank": mainWindow.studioController.executeCommand("pasteData"); break
        case "data.sampleData": mainWindow.studioController.executeCommand("sampleData"); break
        case "data.transform": mainWindow.studioController.executeCommand("transformData"); break
        case "data.powerQueryM": mainWindow.studioController.executeCommand("powerQueryM"); break
        case "data.appendQueries": mainWindow.studioController.executeCommand("appendQueries"); break
        case "data.mergeQueries": mainWindow.studioController.executeCommand("mergeQueries"); break
        case "data.newMeasure": mainWindow.studioController.executeCommand("newMeasure"); break
        case "data.quickMeasure": mainWindow.studioController.executeCommand("quickMeasure"); break
        case "model.manageRelationships": mainWindow.studioController.executeCommand("manageRelationships"); break
        case "model.newCalculatedColumn": mainWindow.studioController.executeCommand("newCalculatedColumn"); break
        case "model.newCalculatedTable": mainWindow.studioController.executeCommand("newCalculatedTable"); break
        case "model.newCalendarTable": mainWindow.studioController.executeCommand("newCalendarTable"); break
        case "model.markDateTable": mainWindow.studioController.executeCommand("markDateTable"); break
        case "security.manageRoles": mainWindow.studioController.executeCommand("manageRoles"); break
        case "security.viewAs": mainWindow.studioController.executeCommand("viewAsRoles"); break
        case "service.publish": mainWindow.studioController.executeCommand("publishReport"); break
        case "view.mobileLayout": mainWindow.studioController.executeCommand("toggleMobileLayout"); break
        case "ai.qa": mainWindow.studioController.executeCommand("qaSetup"); break
        case "data.refresh": mainWindow.studioController.executeCommand("refreshSource"); break
        case "data.refreshAll": mainWindow.studioController.executeCommand("refreshAllSources"); break
        case "filter.clear": mainWindow.studioController.executeCommand("clearFilters"); break
        case "report.addPage": mainWindow.studioController.executeCommand("addPage"); break
        case "report.addMonthly": mainWindow.studioController.executeCommand("addMonthlyChart"); break
        case "report.addRegion": mainWindow.studioController.executeCommand("addRegionChart"); break
        case "insert.newVisual":
            mainWindow.studioController.setCurrentView("Report")
            mainWindow.visualizationsVisible = true
            mainWindow.activeVisualTab = "build"
            mainWindow.studioController.begin_new_visual()
            break
        case "insert.textBox":
            let tc = mainWindow.studioController.activeVisualObjects.length + 1;
            mainWindow.studioController.add_visual("text_box", "Text Box " + tc, 100, 100, 200, 80);
            break
        case "insert.image":
            mainWindow.studioController.insert_image();
            break
        case "insert.buttons":
            mainWindow.studioController.insertReportButton("blank")
            break
        case "view.report": navigateToView("Report"); break
        case "view.data": navigateToView("Data"); break
        case "view.model": navigateToView("Model"); break
        case "view.filters": filtersExpanded = !filtersExpanded; break
        case "view.selection": selectionPaneVisible = !selectionPaneVisible; if (selectionPaneVisible) { inspectorVisible = true; sidePaneTab = "selection" } break
        case "view.bookmarks": bookmarksPaneVisible = !bookmarksPaneVisible; if (bookmarksPaneVisible) { inspectorVisible = true; sidePaneTab = "bookmarks" } break
        case "view.syncSlicers": syncPaneVisible = !syncPaneVisible; if (syncPaneVisible) { inspectorVisible = true; sidePaneTab = "sync" } break
        case "view.visualizations": visualizationsVisible = !visualizationsVisible; break
        case "view.dataPane": dataPaneExpanded = !dataPaneExpanded; break
        case "view.navigation": navigationVisible = !navigationVisible; break
        case "view.togglePanes": inspectorVisible = !inspectorVisible; break
        case "view.zoomFit": zoomToFit(); break
        case "view.resetLayout":
            navigationVisible = true; filtersExpanded = true; dataPaneExpanded = false
            selectionPaneVisible = false; bookmarksPaneVisible = false; syncPaneVisible = false
            visualizationsVisible = true; inspectorVisible = true; zoomToFit(); break
        case "view.zoomIn": fitZoom = false; reportZoom = Math.min(1.5, reportZoom + 0.1); break
        case "view.zoomOut": fitZoom = false; reportZoom = Math.max(0.15, reportZoom - 0.1); break
        case "format.copy": mainWindow.studioController.copy_selected_visual(); break
        case "format.cut": mainWindow.studioController.cut_selected_visual(); break
        case "format.paste": mainWindow.studioController.paste_visual(); break
        case "format.painter": mainWindow.studioController.copy_format(); break
        case "arrange.bringToFront": mainWindow.studioController.bring_to_front(); break
        case "arrange.sendToBack": mainWindow.studioController.send_to_back(); break
        case "arrange.bringForward": mainWindow.studioController.bring_forward(); break
        case "arrange.sendBackward": mainWindow.studioController.send_backward(); break
        case "arrange.group": mainWindow.studioController.group_visuals(); break
        case "arrange.ungroup": mainWindow.studioController.ungroup_visuals(); break
        case "theme.default": mainWindow.studioController.set_report_theme("Default"); break
        case "theme.executive": mainWindow.studioController.set_report_theme("Executive"); break
        case "theme.highContrast": mainWindow.studioController.set_report_theme("High Contrast"); break
        case "theme.sunset": mainWindow.studioController.set_report_theme("Sunset"); break
        // Dynamic chart type handler below in default
        case "help.about": mainWindow.studioController.executeCommand("about"); break
        case "help.shortcuts": mainWindow.studioController.executeCommand("shortcuts"); break
        case "help.projectFormat": mainWindow.studioController.executeCommand("projectFormat"); break
        default:
            if (commandId.startsWith("chart.type.")) {
                if (mainWindow.studioController.creatingVisual || !mainWindow.studioController.selectedVisual)
                    mainWindow.studioController.add_blank_visual(commandId.substring(11))
                else
                    mainWindow.studioController.set_visual_type(mainWindow.studioController.selectedVisual, commandId.substring(11))
            }
            break
        }
    }

    function openGetDataPicker(focusTarget) {
        if (ribbonPopupMenu.visible) {
            ribbonPopupMenu.transferFocus = true
            ribbonPopupMenu.close()
        }
        if (shapePalette.visible) {
            shapePalette.transferFocus = true
            shapePalette.close()
        }
        getDataDialog.returnFocusItem = focusTarget
        getDataDialog.open()
    }

    function showRibbonPopup(type, sourceItem, focusTarget) {
        if (shapePalette.visible) {
            shapePalette.transferFocus = true
            shapePalette.close()
        }
        ribbonPopupMenu.menuType = type
        ribbonPopupMenu.openAt(Overlay.overlay, sourceItem, focusTarget || sourceItem)
    }

    function handleRibbonAction(commandId, sourceItem) {
        switch (commandId) {
        case "data.openPicker": openGetDataPicker(sourceItem); return
        case "data.recentSources": showRibbonPopup("recentSources", sourceItem, sourceItem); return
        case "data.source.enterData":
            mainWindow.studioController.executeCommand("enterData")
            return
        case "insert.moreVisuals": showRibbonPopup("moreVisuals", sourceItem, sourceItem); return
        case "insert.buttons": showRibbonPopup("buttons", sourceItem, sourceItem); return
        case "insert.shapes": shapePalette.openAt(Overlay.overlay, sourceItem, sourceItem); return
        default: runCommand(commandId); return
        }
    }

    function handleRibbonDropdown(commandId, sourceItem) {
        if (commandId === "data.openPicker")
            showRibbonPopup("commonSources", sourceItem, sourceItem)
        else if (commandId === "insert.buttons")
            showRibbonPopup("buttons", sourceItem, sourceItem)
    }

    function handlePopupAction(action, label, focusTarget) {
        const reportButtonKinds = { "button.back": "back", "button.bookmark": "bookmark", "button.blank": "blank" }
        if (reportButtonKinds[action] !== undefined) {  // UX9.5: Insert > Buttons
            mainWindow.studioController.insertReportButton(reportButtonKinds[action])
            return
        }
        if (action === "button.pageNavigator" || action === "button.bookmarkNavigator") {
            mainWindow.studioController.insertNavigator(action === "button.pageNavigator" ? "page" : "bookmark")
            return
        }
        if (action === "data.more") {
            Qt.callLater(function() { mainWindow.openGetDataPicker(focusTarget) })
            return
        }
        if (action.indexOf("recent.") === 0) {
            const recentIndex = Number(action.substring("recent.".length))
            Qt.callLater(function() {
                mainWindow.studioController.openRecentSource(recentIndex)
                if (focusTarget && focusTarget.visible)
                    focusTarget.forceActiveFocus()
            })
            return
        }
        if (action === "source.csv") {
            Qt.callLater(function() {
                mainWindow.studioController.connectDataSource("file_text_csv")
                if (focusTarget && focusTarget.visible)
                    focusTarget.forceActiveFocus()
            })
            return
        }
        if (action === "source.excel") {
            Qt.callLater(function() {
                mainWindow.studioController.connectDataSource("file_excel_workbook")
                if (focusTarget && focusTarget.visible)
                    focusTarget.forceActiveFocus()
            })
            return
        }
        if (action === "source.json" || action === "source.xml" || action === "source.parquet") {
            Qt.callLater(function() {
                const sourceId = action === "source.json" ? "file_json"
                               : (action === "source.xml" ? "file_xml" : "file_parquet")
                mainWindow.studioController.connectDataSource(sourceId)
                if (focusTarget && focusTarget.visible)
                    focusTarget.forceActiveFocus()
            })
            return
        }
        mainWindow.studioController.reportStagedAction(label,
                "This menu entry is a UI surface; its workflow is not implemented yet.")
        if (focusTarget)
            Qt.callLater(function() {
                if (focusTarget.visible)
                    focusTarget.forceActiveFocus()
            })
    }

    function accentForIcon(iconName) {
        switch (iconName) {
        case "csv": case "data": case "table": case "refresh": case "getData": case "database": case "databaseMultiple": case "column": case "measure": return "#0078D4"
        case "excel": return "#217346"
        case "tableAdd": case "model": case "relationship": case "bar": return "#107C71"
        case "line": case "quickMeasure": return "#C65911"
        case "share": return "#0078D4"
        case "security": case "formatPainter": return "#8A6D1D"
        case "page": case "plus": return "#107C71"
        case "keyInfluencers": return "#647382"
        case "decomposition": case "narrative": case "newVisual": case "moreVisuals": return "#0078D4"
        case "report": case "visual": case "tableEdit": return "#107C71"
        case "filter": case "clear": return "#8A6D1D"
        default: return "#5F6B75"
        }
    }

    function galleryAccent(type) {
        switch (type) {
        case "bar": case "column": case "stackedBar": case "stackedColumn": case "bar100": case "column100":
        case "table": case "matrix": case "card": case "multiRowCard": case "multiCard": case "kpi": case "slicer": return "#0078D4"
        case "line": case "area": case "stackedArea": case "waterfall": case "funnel": case "scatter": return "#C65911"
        case "pie": case "donut": case "treemap": case "ribbon": return "#8A6D1D"
        case "map": case "filledMap": case "decomposition": return "#107C71"
        default: return "#647382"
        }
    }

    function commandAvailable(commandId) {
        if (commandId === "security.manageRoles" || commandId === "security.viewAs"
                || commandId === "service.publish" || commandId === "view.mobileLayout"
                || commandId === "ai.qa") return false
        const reportOnly = commandId.startsWith("report.") || commandId.startsWith("chart.type.")
                || commandId === "filter.clear" || commandId === "view.filters"
                || commandId === "view.selection" || commandId === "view.bookmarks" || commandId === "view.syncSlicers"
                || commandId === "view.visualizations" || commandId === "view.dataPane"
                || commandId === "view.togglePanes" || commandId === "view.zoomFit"
                || commandId === "view.zoomIn" || commandId === "view.zoomOut"
                || commandId === "view.resetLayout"
        if (reportOnly && mainWindow.studioController.currentView !== "Report") return false
        if (commandId === "data.refresh") return mainWindow.studioController.canRefreshSource
        if (commandId === "data.refreshAll") return mainWindow.studioController.canRefreshAllSources
        if (commandId === "model.manageRelationships") return mainWindow.studioController.canManageRelationships
        if (commandId === "model.markDateTable")
            return mainWindow.studioController.tableCatalog.some(function(table) { return Boolean(table.loaded) })
        if (commandId === "data.newMeasure" || commandId === "data.quickMeasure"
                || commandId === "data.transform" || commandId === "data.powerQueryM"
                || commandId === "model.newCalculatedColumn"
                || commandId === "model.newCalculatedTable")
            return mainWindow.studioController.sourceLoaded
        if (commandId === "data.appendQueries" || commandId === "data.mergeQueries")
            return mainWindow.studioController.tableCatalog.filter(function(table) {
                return Boolean(table.evaluated)
            }).length >= 2
        if (commandId === "project.exportData") return mainWindow.studioController.sourceLoaded
        if (commandId === "filter.clear") return mainWindow.studioController.filterActive
        return true
    }

    function commandUnavailableReason(commandId) {
        if (commandId === "security.manageRoles" || commandId === "security.viewAs")
            return "Role authoring, role previews, and row-level security are not available in this release."
        if (commandId === "service.publish")
            return "Publishing requires a service integration that is not available in this release."
        if (commandId === "view.mobileLayout")
            return "Mobile report layout is not available in this release."
        if (commandId === "ai.qa")
            return "Q&A and natural-language report authoring are not available in this release."
        const reportOnly = commandId.startsWith("report.") || commandId.startsWith("chart.type.")
                || commandId === "filter.clear" || commandId === "view.filters"
                || commandId === "view.selection" || commandId === "view.bookmarks" || commandId === "view.syncSlicers"
                || commandId === "view.visualizations" || commandId === "view.dataPane"
                || commandId === "view.togglePanes" || commandId === "view.zoomFit"
                || commandId === "view.zoomIn" || commandId === "view.zoomOut"
                || commandId === "view.resetLayout"
        if (reportOnly && mainWindow.studioController.currentView !== "Report")
            return "Switch to Report view to use this command."
        if (commandId === "data.transform" && !mainWindow.studioController.sourceLoaded)
            return "Load a table before transforming data."
        if ((commandId === "data.powerQueryM" || commandId === "data.newMeasure"
                || commandId === "data.quickMeasure" || commandId === "model.newCalculatedColumn"
                || commandId === "model.newCalculatedTable")
                && !mainWindow.studioController.sourceLoaded)
            return "Load a table before using this command."
        if ((commandId === "data.appendQueries" || commandId === "data.mergeQueries")
                && mainWindow.studioController.tableCatalog.filter(function(table) {
                    return Boolean(table.evaluated)
                }).length < 2)
            return "Load or evaluate at least two tables before using this command."
        if (commandId === "project.exportData" && !mainWindow.studioController.sourceLoaded)
            return "Load a table before exporting data."
        if (commandId === "data.refresh" && !mainWindow.studioController.canRefreshSource)
            return mainWindow.studioController.sourceLoaded
                    ? "Inline tables have no linked file to refresh."
                    : "Import data before refreshing."
        if (commandId === "data.refreshAll" && !mainWindow.studioController.canRefreshAllSources)
            return "Import or connect at least one linked source before refreshing all."
        if (commandId === "model.manageRelationships" && !mainWindow.studioController.canManageRelationships)
            return mainWindow.studioController.manageRelationshipsDisabledReason
        if (commandId === "model.markDateTable"
                && !mainWindow.studioController.tableCatalog.some(function(table) { return Boolean(table.loaded) }))
            return "Load a model table before marking a date table."
        if (commandId === "filter.clear" && !mainWindow.studioController.filterActive)
            return "There is no active filter to clear."
        return ""
    }

    function clearFieldSearch() {
        fieldSearchQuery = ""
        mainWindow.studioController.setFieldQuery("")
    }

    function zoomToFit() {
        fitZoom = true
        if (reportViewport.width > 0 && reportViewport.height > 0)
            reportZoom = Math.max(0.15, Math.min(1.25,
                                     (reportViewport.width - 8) / pageW,
                                     (reportViewport.height - 48) / pageH))
    }

    // UX2.7: one small down chevron for the Filters pane combos (the platform style draws an up/down pair).
    component FilterChevron: Item {
        implicitWidth: 16
        implicitHeight: 24
        x: parent ? parent.width - width - 3 : 0
        y: parent ? (parent.height - height) / 2 : 0
        Text {
            anchors.centerIn: parent
            text: "⌄"
            color: parent.parent && parent.parent.enabled ? "#39434a" : "#66737c"
            font.pixelSize: 13
            font.weight: Font.DemiBold
        }
    }

    // UX6.7: the Analytics pane controls keep the light pane colours in every system palette (the pane itself is light)
    component AnalyticsField: TextField {
        color: "#252423"
        leftPadding: 4
        rightPadding: 4
        palette.base: "#ffffff"
        palette.text: "#252423"
        palette.highlight: "#cfe3f5"
        palette.highlightedText: "#252423"
        palette.mid: "#ccd4da"
    }
    component AnalyticsButton: Button {
        palette.button: "#f3f2f1"
        palette.buttonText: "#252423"
        palette.mid: "#ccd4da"
    }
    component AnalyticsCombo: ComboBox {
        leftPadding: 4
        rightPadding: 14
        palette.button: "#ffffff"
        palette.buttonText: "#252423"
        palette.base: "#ffffff"
        palette.text: "#252423"
        palette.window: "#ffffff"
        palette.windowText: "#252423"
        palette.highlight: "#e9eff3"
        palette.highlightedText: "#252423"
        palette.mid: "#ccd4da"
    }
    // OI-068: a header menu entry; the active sort carries a check mark in the theme colour
    component SortMenuItem: MenuItem {
        id: sortItem
        readonly property color markColor: ThemeTokens.tealText
        font.pixelSize: ThemeTokens.smallSize
        indicator: Text {
            x: 8
            y: (sortItem.height - height) / 2
            text: "\u2713"
            visible: sortItem.checked
            color: sortItem.markColor
            font.pixelSize: ThemeTokens.bodySize
            font.bold: true
        }
        contentItem: Text {
            leftPadding: 20
            text: sortItem.text
            font: sortItem.font
            color: !sortItem.enabled ? "#87939b" : (sortItem.checked ? sortItem.markColor : ThemeTokens.text)
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            implicitWidth: 200
            implicitHeight: 28
            color: sortItem.highlighted ? "#f0f4f6" : "transparent"
        }
    }

    component AnalyticsCheck: CheckBox {
        palette.base: "#ffffff"
        palette.text: "#252423"
        palette.windowText: "#252423"
        palette.mid: "#8a8886"
        palette.dark: "#605e5c"
    }

    component RibbonGroup: Item {
        id: ribbonGroup
        property string caption: ""
        property var commands: []
        property bool compact: false
        property string kind: ""
        signal invoked(string commandId, var sourceItem)
        signal dropdownInvoked(string commandId, var sourceItem)
        implicitWidth: groupRow.implicitWidth + (compact ? 4 : 6)
        implicitHeight: 84
        width: implicitWidth
        height: implicitHeight

        RowLayout {
            id: groupRow
            anchors.fill: parent
            anchors.leftMargin: 3
            anchors.rightMargin: 3
            anchors.topMargin: 2
            anchors.bottomMargin: 14
            spacing: 1
            ToolsRibbonControls {
                kind: ribbonGroup.kind
                studio: mainWindow.studioController
                selectedBinding: mainWindow.selectedFieldBinding
                visible: ribbonGroup.kind !== ""
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: visible ? implicitWidth : 0
                Layout.preferredHeight: visible ? implicitHeight : 0
            }
            Repeater {
                model: ribbonGroup.commands
                delegate: RibbonCommand {
                    id: ribbonCommand
                    required property var modelData
                    label: String(modelData.label || "")
                    visibleLabel: String(modelData.visibleLabel || modelData.label || "")
                    iconName: String(modelData.iconName || "report")
                    iconColor: mainWindow.accentForIcon(String(modelData.iconName || "report"))
                    commandWidth: Math.max(ribbonGroup.compact ? 42 : 40, Math.round(Number(modelData.width || 34) * 1.08))
                    iconSize: ribbonGroup.compact ? 25 : 22
                    appearanceAvailable: modelData.appearanceAvailable === true
                    hasDropdown: modelData.hasDropdown === true
                    splitGetData: modelData.splitGetData === true
                    commandId: String(modelData.commandId || "")
                    description: String(modelData.description || "")
                    available: modelData.available === false ? false : mainWindow.commandAvailable(String(modelData.commandId || ""))
                    unavailableReason: mainWindow.commandUnavailableReason(String(modelData.commandId || ""))
                    onTriggered: function(id, sourceItem) { ribbonGroup.invoked(id, sourceItem) }
                    onDropdownTriggered: function(sourceItem) {
                        ribbonGroup.dropdownInvoked(String(modelData.commandId || ""), sourceItem)
                    }
                }
            }
        }
        Rectangle {
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 15
            width: 1
            color: "#d8dadd"
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 1
            text: ribbonGroup.caption
            color: "#4a5157"
            font.pixelSize: ThemeTokens.smallSize
        }
    }

    Shortcut {  // UX4.6: Esc leaves Focus mode and Show as table
        sequence: "Escape"
        enabled: mainWindow.activeHeaderMode !== ""
        onActivated: mainWindow.backToReport()
    }
    Shortcut {
        sequences: [StandardKey.Delete]
        onActivated: {
            let visName = mainWindow.studioController.selectedVisual
            let focusedItem = mainWindow.activeFocusItem
            let isEditingText = focusedItem instanceof TextInput || focusedItem instanceof TextEdit
            if (visName && mainWindow.studioController.activeVisualObjects && !isEditingText) {
                for (let i = 0; i < mainWindow.studioController.activeVisualObjects.length; ++i) {
                    if (mainWindow.studioController.activeVisualObjects[i].title === visName) {
                        mainWindow.studioController.remove_visual(mainWindow.studioController.activeVisualObjects[i].id)
                        break
                    }
                }
            }
        }
    }
    Shortcut {
        sequence: "Backspace"
        onActivated: {
            let visName = mainWindow.studioController.selectedVisual
            let focusedItem = mainWindow.activeFocusItem
            let isEditingText = focusedItem instanceof TextInput || focusedItem instanceof TextEdit
            if (visName && mainWindow.studioController.activeVisualObjects && !isEditingText) {
                for (let i = 0; i < mainWindow.studioController.activeVisualObjects.length; ++i) {
                    if (mainWindow.studioController.activeVisualObjects[i].title === visName) {
                        mainWindow.studioController.remove_visual(mainWindow.studioController.activeVisualObjects[i].id)
                        break
                    }
                }
            }
        }
    }

    GetDataDialog {
        id: getDataDialog
        objectName: "getDataDialog"
        controller: mainWindow.studioController
    }

    RibbonPopupMenu {
        id: ribbonPopupMenu
        objectName: "ribbonPopupMenu"
        controller: mainWindow.studioController
        onActionRequested: function(action, label, focusTarget) {
            mainWindow.handlePopupAction(action, label, focusTarget)
        }
    }

    ShapePalettePopup {
        id: shapePalette
        objectName: "shapePalette"
        controller: mainWindow.studioController
        onShapeChosen: function(shapeName) {
            const focusTarget = shapePalette.returnFocusItem
            // OI-466: visuals are found by title, so a second shape of a kind is "Oval 2" (ShapeGlyph draws the kind without the number)
            const taken = mainWindow.studioController.activeVisualObjects.map(function(v) { return String(v.title) })
            let title = shapeName
            for (let n = 2; taken.indexOf(title) !== -1; ++n)
                title = shapeName + " " + n
            mainWindow.studioController.add_visual("shape", title, 100, 100, 100, 100);
            if (focusTarget)
                Qt.callLater(function() {
                    if (focusTarget.visible)
                        focusTarget.forceActiveFocus()
                })
        }
    }

    // The menu bar has no File menu: the ribbon File tab is the one File entry (UX2.5, UI-024).
    // UX4.5: the bar stays on every platform because the Arrange commands (bring forward, send backward, group, ungroup)
    // exist only here, not on any ribbon tab, so hiding it on macOS would remove them. A native macOS global bar
    // (Qt.labs.platform) was not built: it cannot be tested offscreen. The bar now uses the body size token and a
    // compact strip instead of the platform's larger default type.
    menuBar: MenuBar {
        objectName: "inWindowMenuBar"
        implicitHeight: 24
        delegate: MenuBarItem {
            implicitHeight: 24
            padding: 0
            leftPadding: 10
            rightPadding: 10
            font.pixelSize: ThemeTokens.smallSize
        }
        Menu {
            title: "View"
            MenuItem { text: "Report"; onTriggered: mainWindow.runCommand("view.report") }
            MenuItem { text: "Data"; onTriggered: mainWindow.runCommand("view.data") }
            MenuItem { text: "Model"; onTriggered: mainWindow.runCommand("view.model") }
            MenuSeparator {}
            MenuItem { text: "Fit to Page"; onTriggered: mainWindow.runCommand("view.zoomFit") }
            MenuItem { text: "Reset Layout"; onTriggered: mainWindow.runCommand("view.resetLayout") }
        }
        Menu {
            title: "Format"
            MenuItem { text: "Copy Visual"; onTriggered: mainWindow.runCommand("format.copy") }
            MenuItem { text: "Paste Visual"; onTriggered: mainWindow.runCommand("format.paste") }
            MenuItem { text: "Cut Visual"; onTriggered: mainWindow.runCommand("format.cut") }
            MenuSeparator {}
            MenuItem { text: "Format Painter"; onTriggered: mainWindow.runCommand("format.painter") }
            MenuSeparator {}
            MenuItem { text: "Bring Forward"; onTriggered: mainWindow.runCommand("arrange.bringForward") }
            MenuItem { text: "Send Backward"; onTriggered: mainWindow.runCommand("arrange.sendBackward") }
            MenuItem { text: "Bring to Front"; onTriggered: mainWindow.runCommand("arrange.bringToFront") }
            MenuItem { text: "Send to Back"; onTriggered: mainWindow.runCommand("arrange.sendToBack") }
            MenuSeparator {}
            MenuItem { text: "Group"; onTriggered: mainWindow.runCommand("arrange.group") }
            MenuItem { text: "Ungroup"; onTriggered: mainWindow.runCommand("arrange.ungroup") }
        }
        Menu {
            title: "Help"
            MenuItem { text: "About Analytics Studio"; onTriggered: mainWindow.runCommand("help.about") }
            MenuItem { text: "Keyboard Shortcuts"; onTriggered: mainWindow.runCommand("help.shortcuts") }
            MenuItem { text: "Project Format"; onTriggered: mainWindow.runCommand("help.projectFormat") }
        }
    }

    Shortcut { sequences: [StandardKey.New]; onActivated: mainWindow.runCommand("project.new") }
    Shortcut { sequences: [StandardKey.Open]; onActivated: mainWindow.runCommand("project.open") }
    Shortcut { sequences: [StandardKey.Save]; onActivated: mainWindow.runCommand("project.save") }
    Shortcut { sequences: [StandardKey.Copy]; enabled: !mainWindow.textFieldFocused; onActivated: mainWindow.runCommand("format.copy") }  // UX16.1: a text editor keeps its own copy
    Shortcut { sequences: [StandardKey.Paste]; enabled: !mainWindow.textFieldFocused; onActivated: mainWindow.runCommand("format.paste") }  // UX16.1: a text editor keeps its own paste
    Shortcut { sequences: [StandardKey.Cut]; enabled: !mainWindow.textFieldFocused; onActivated: mainWindow.runCommand("format.cut") }  // UX16.1: a text editor keeps its own cut
    Shortcut { sequences: [StandardKey.SaveAs]; onActivated: mainWindow.runCommand("project.saveAs") }
    Shortcut { objectName: "quitShortcut"; readonly property var keys: [StandardKey.Quit]; sequences: keys; onActivated: studioController.executeCommand("quit") }

    // UX10.5: report Undo / Redo. Report view only; a focused text field keeps its own undo.
    readonly property bool reportUndoReachable: mainWindow.studioController.currentView === "Report"
    readonly property bool textFieldFocused: mainWindow.activeFocusItem instanceof TextInput || mainWindow.activeFocusItem instanceof TextEdit
    Shortcut {
        sequences: [StandardKey.Undo]
        enabled: mainWindow.reportUndoReachable && !mainWindow.textFieldFocused
        onActivated: mainWindow.studioController.undo()
        onActivatedAmbiguously: mainWindow.studioController.undo()
    }
    Shortcut {
        sequences: [StandardKey.Redo, "Ctrl+Y"]
        enabled: mainWindow.reportUndoReachable && !mainWindow.textFieldFocused
        onActivated: mainWindow.studioController.redo()
        onActivatedAmbiguously: mainWindow.studioController.redo()  // Ctrl+Y is also StandardKey.Redo on some platforms
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 30
            Layout.fillHeight: false
            Layout.minimumHeight: 30
            Layout.maximumHeight: 30
            color: "#ffffff"
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 9
                spacing: 0
                // UX10.5: Undo / Redo, always in reach at the top
                Repeater {
                    model: [
                        { name: "undoButton", label: "Undo", nothing: "Nothing to undo" },
                        { name: "redoButton", label: "Redo", nothing: "Nothing to redo" }
                    ]
                    delegate: Item {
                        id: historySlot
                        required property var modelData
                        Layout.preferredWidth: historyButton.implicitWidth + 2
                        Layout.fillHeight: true
                        HoverHandler { id: historyHover }  // a disabled button gets no hover of its own
                        ToolTip.visible: historyHover.hovered
                        ToolTip.text: historyButton.enabled ? modelData.label : historyButton.disabledReason
                        Button {
                            id: historyButton
                            objectName: historySlot.modelData.name
                            anchors.centerIn: parent
                            height: 22
                            padding: 4
                            leftPadding: 7
                            rightPadding: 7
                            focusPolicy: Qt.NoFocus
                            property string disabledReason: !mainWindow.reportUndoReachable ? "Undo and Redo work in Report view."
                                : historySlot.modelData.nothing + (mainWindow.studioController.undoEndedByModel ? " (the model changed)" : "")
                            enabled: mainWindow.reportUndoReachable
                                && (historySlot.modelData.name === "undoButton" ? mainWindow.studioController.canUndo : mainWindow.studioController.canRedo)
                            text: historySlot.modelData.label
                            Accessible.name: text
                            Accessible.description: enabled ? "" : disabledReason
                            background: Rectangle { radius: 3; color: historyButton.hovered ? "#eef0f1" : "transparent" }
                            contentItem: Text {
                                text: historyButton.text
                                verticalAlignment: Text.AlignVCenter
                                color: historyButton.enabled ? "#263a49" : "#a9b0b6"
                                font.pixelSize: ThemeTokens.smallSize
                            }
                            onClicked: {
                                mainWindow.commitTextEdits()
                                if (historySlot.modelData.name === "undoButton")
                                    mainWindow.studioController.undo()
                                else
                                    mainWindow.studioController.redo()
                            }
                        }
                    }
                }
                Repeater {
                    model: mainWindow.visibleRibbonTabs
                    delegate: Button {
                        required property int index
                        required property var modelData
                        objectName: "ribbonTab_" + String(modelData)
                            Layout.preferredWidth: Math.max(46, tabLabel.implicitWidth + 18)
                        Layout.fillHeight: true
                        text: String(modelData)
                        checkable: true
                        checked: mainWindow.ribbonTabName === String(modelData)
                        padding: 0
                        hoverEnabled: true
                        background: Rectangle { color: "transparent" }
                        contentItem: Text {
                            id: tabLabel
                            text: String(modelData)
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            color: mainWindow.ribbonTabName === String(modelData) ? "#263a49"
                                   : (String(modelData).indexOf(" tools") > 0 ? "#107c71" : "#52616e")
                            font.pixelSize: 11
                            font.weight: mainWindow.ribbonTabName === String(modelData) ? Font.DemiBold : Font.Normal
                        }
                        Rectangle {
                            visible: mainWindow.ribbonTabName === String(modelData)
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            height: 2
                            color: "#107C71"
                        }
                        onClicked: mainWindow.ribbonTabName = String(modelData)
                    }
                }
                Item { Layout.fillWidth: true }
                Button {
                    objectName: "shareReportButton"
                    text: "Share"
                    enabled: false
                    Layout.preferredWidth: 66
                    Layout.preferredHeight: 22
                    padding: 4
                    property string disabledReason: "Not available in Analytics Studio."
                    Accessible.name: "Share report"
                    Accessible.description: "Not available in Analytics Studio."
                    ToolTip.visible: hovered
                    ToolTip.text: "Not available in Analytics Studio."
                    background: Rectangle {
                        radius: 3
                        color: parent.enabled ? (parent.hovered ? "#006f65" : "#107c71") : "#eef0f1"
                        border.color: parent.enabled ? "#0d7269" : "#dfe3e5"
                    }
                    contentItem: RowLayout {
                        Icon { name: "share"; color: "#4c5154"; implicitWidth: 15; implicitHeight: 15 }
                        Text {
                            Layout.fillWidth: true
                            text: "Share"
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            color: "#4c5054"
                            font.pixelSize: ThemeTokens.smallSize
                        }
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 92
            Layout.fillHeight: false
            Layout.minimumHeight: 92
            Layout.maximumHeight: 92
            color: "#f8f9fa"
            border.color: "#d4d8dc"
            clip: true
            StackLayout {
                id: ribbonStack
                anchors.fill: parent
                anchors.leftMargin: 5
                anchors.rightMargin: 5
                currentIndex: mainWindow.ribbonIndexForName(mainWindow.ribbonTabName)
                Repeater {
                    model: mainWindow.ribbonDefinitions
                    delegate: Flickable {
                        required property int index
                        required property var modelData
                        property var tabDefinition: modelData
                        property string tabName: mainWindow.ribbonTabs[index]
                        clip: true
                        contentWidth: ribbonRow.implicitWidth
                        contentHeight: height
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
                        // OI-298: the commands of the groups cut off at the right edge stay reachable from the overflow button
                        readonly property bool overflowing: contentWidth > width + 1
                        property bool isCurrentTab: StackLayout.isCurrentItem
                        onIsCurrentTabChanged: if (isCurrentTab) mainWindow.currentRibbonFlick = this
                        Component.onCompleted: if (isCurrentTab) mainWindow.currentRibbonFlick = this
                        function hiddenActions() {
                            const out = []
                            for (let i = 0; i < groupRepeater.count; ++i) {
                                const group = groupRepeater.itemAt(i)
                                if (group && group.x + group.width > contentX + width + 1)
                                    for (const action of (group.commands || []))
                                        out.push(action)
                            }
                            return out
                        }
                        RowLayout {
                            id: ribbonRow
                            height: parent.height
                            spacing: 0
                            Repeater {
                                id: groupRepeater
                                model: mainWindow.groupsForRibbonTab(tabDefinition, tabName)
                                delegate: RibbonGroup {
                                    required property var modelData
                                    caption: String(modelData.title || "")
                                    commands: modelData.actions || []
                                    kind: String(modelData.kind || "")
                                    compact: Boolean(modelData.compact)
                                    onInvoked: function(id, sourceItem) { mainWindow.handleRibbonAction(id, sourceItem) }
                                    onDropdownInvoked: function(id, sourceItem) { mainWindow.handleRibbonDropdown(id, sourceItem) }
                                }
                            }
                        }
                    }
                }
            }
            ToolButton {
                id: ribbonOverflowButton
                objectName: "ribbonOverflowButton"
                visible: mainWindow.currentRibbonFlick !== null && mainWindow.currentRibbonFlick.overflowing
                text: "\u2026"
                z: 10
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.topMargin: 4
                width: 28
                height: 26
                ToolTip.visible: hovered
                ToolTip.text: "More commands"
                onClicked: {
                    ribbonOverflowMenu.hidden = mainWindow.currentRibbonFlick.hiddenActions()
                    ribbonOverflowMenu.popup(ribbonOverflowButton, 0, height)
                }
            }
            Menu {
                id: ribbonOverflowMenu
                objectName: "ribbonOverflowMenu"
                property var hidden: []
                Instantiator {
                    model: ribbonOverflowMenu.hidden
                    delegate: MenuItem {
                        required property var modelData
                        objectName: "ribbonOverflow_" + String(modelData.commandId || "")
                        text: String(modelData.label || "")
                        enabled: modelData.available === false ? false : mainWindow.commandAvailable(String(modelData.commandId || ""))
                        onTriggered: mainWindow.handleRibbonAction(String(modelData.commandId || ""), ribbonOverflowButton)
                    }
                    onObjectAdded: function(index, object) { ribbonOverflowMenu.insertItem(index, object) }
                    onObjectRemoved: function(index, object) { ribbonOverflowMenu.removeItem(object) }
                }
            }
        }

        Rectangle {
            visible: mainWindow.studioController.sourceWarning !== ""
            Layout.fillWidth: true
            Layout.preferredHeight: visible ? 29 : 0
            Layout.fillHeight: false
            Layout.minimumHeight: visible ? 29 : 0
            Layout.maximumHeight: visible ? 29 : 0
            color: "#fbf5e9"
            border.color: "#e7d7b6"
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                Icon { name: "about"; color: "#9a7940"; implicitWidth: 16; implicitHeight: 16 }
                Text {
                    Layout.fillWidth: true
                    text: mainWindow.studioController.sourceWarning
                    color: "#5b4e36"
                    font.pixelSize: ThemeTokens.smallSize
                    elide: Text.ElideRight
                    Accessible.name: "Data source recovery warning"
                }
                Button {
                    objectName: "relinkDataSourceButton"
                    text: "Relink data source"
                    background: Rectangle { radius: 3; color: parent.hovered ? "#f2ead8" : "#f8f3e9"; border.color: "#e0d2b5" }
                    contentItem: Text { text: parent.text; color: "#5d4e32"; font.pixelSize: ThemeTokens.smallSize; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: mainWindow.runCommand("data.importFile")
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 300
            spacing: 0

            Rectangle {
                visible: mainWindow.navigationVisible
                Layout.preferredWidth: visible ? 32 : 0
                Layout.fillHeight: true
                color: "#f8f9fa"
                border.color: "#d6dbe0"
                ColumnLayout {
                    anchors.fill: parent
                    anchors.topMargin: 5
                    spacing: 2
                    Repeater {
                        model: [
                            { name: "Report", icon: "report", enabled: true },
                            { name: "Data", icon: "data", enabled: true },
                            { name: "Model", icon: "model", enabled: true },
                            { name: "DAX", icon: "dax", enabled: true, action: "newMeasure" },
                            { name: "TMDL", icon: "tmdl", enabled: false }
                        ]
                        delegate: Button {
                            id: workspaceNavigationButton
                            required property var modelData
                            objectName: "workspaceNavigationButton_" + String(modelData.name)
                            Layout.fillWidth: true
                            Layout.preferredHeight: 32
                            Layout.leftMargin: 3
                            Layout.rightMargin: 3
                            enabled: Boolean(modelData.enabled)
                                     && (modelData.action !== "newMeasure" || mainWindow.studioController.sourceLoaded)
                            hoverEnabled: true
                            padding: 1
                            property string disabledReason: enabled ? ""
                                : (modelData.action === "newMeasure" ? "Import data before creating a DAX measure."
                                   : String(modelData.name) + " view is not available in this release.")
                            ToolTip.visible: hovered && (!enabled || modelData.action === "newMeasure")
                            ToolTip.text: enabled ? "Create a local DAX measure." : disabledReason
                            Accessible.name: modelData.action === "newMeasure" ? "New DAX measure" : String(modelData.name) + " view"
                            Accessible.description: modelData.action === "newMeasure"
                                                    ? (enabled ? "Open the local DAX measure editor." : "Import data before creating a measure.")
                                                    : (enabled ? "Switch to " + String(modelData.name) + " view." : "This view is not available in this release.")
                            background: Rectangle {
                                radius: 3
                                color: modelData.action !== "newMeasure" && modelData.enabled && mainWindow.studioController.currentView === modelData.name ? "#e3f0ef" : (parent.hovered ? "#f0f4f6" : "transparent")
                                Rectangle {
                                    visible: modelData.action !== "newMeasure" && modelData.enabled && mainWindow.studioController.currentView === modelData.name
                                    width: 3
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    radius: 2
                                    color: "#107c71"
                                }
                            }
                            contentItem: Item {
                                Icon {
                                    anchors.centerIn: parent
                                    name: String(modelData.icon)
                                    color: workspaceNavigationButton.enabled ? (modelData.action !== "newMeasure" && mainWindow.studioController.currentView === modelData.name ? "#0078D4" : mainWindow.accentForIcon(String(modelData.icon))) : "#a8afb5"
                                    width: 18
                                    height: 18
                                }
                            }
                            onClicked: {
                                if (modelData.action === "newMeasure")
                                    mainWindow.runCommand("data.newMeasure")
                                else
                                    mainWindow.navigateToView(String(modelData.name))
                            }
                        }
                    }
                    Item { Layout.fillHeight: true }
                }
            }

            ColumnLayout {
                id: workspaceColumn
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 0
                FormulaBar {
                    id: formulaBar
                    bar: mainWindow.studioController.formulaBar
                }
            StackLayout {
                id: viewStack
                Layout.fillWidth: true
                Layout.fillHeight: true
                currentIndex: mainWindow.studioController.currentView === "Report" ? 0
                              : (mainWindow.studioController.currentView === "Data" ? 1 : 2)
                Rectangle {
                    id: reportWorkspace
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    color: "#e7e8ea"
                    clip: true
                    Rectangle {
                        id: storeCalculatingBar
                        objectName: "storeCalculatingBar"
                        z: 10
                        anchors.top: parent.top
                        anchors.right: parent.right
                        anchors.margins: 8
                        width: storeCalculatingRow.implicitWidth + 16
                        height: storeCalculatingRow.implicitHeight + 8
                        radius: 4
                        color: "#fff8e1"
                        border.color: "#e0c97a"
                        visible: mainWindow.studioController.storeCalculating > 0 || mainWindow.studioController.storeCanRecalculate
                        Row {
                            id: storeCalculatingRow
                            anchors.centerIn: parent
                            spacing: 8
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                color: "#415264"
                                text: mainWindow.studioController.storeCalculating > 0 ? "Calculating..." : "A calculation was stopped."
                            }
                            Button {
                                objectName: "storeCancelButton"
                                visible: mainWindow.studioController.storeCalculating > 0
                                text: "Cancel"
                                onClicked: mainWindow.studioController.cancelStoreCalculations()
                            }
                            Button {
                                objectName: "storeCalculateAgainButton"
                                visible: mainWindow.studioController.storeCalculating === 0 && mainWindow.studioController.storeCanRecalculate
                                text: "Calculate again"
                                onClicked: mainWindow.studioController.recalculateStore()
                            }
                        }
                    }
                    // UX7.7: while a page is shown through drill through, a Back button returns to the source page (ours; no button visual is saved on the page)
                    Rectangle {
                        id: drillThroughBackStrip
                        objectName: "drillThroughBackStrip"
                        z: 10
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.margins: 8
                        visible: mainWindow.studioController.drillThroughActive
                        width: drillThroughBackRow.implicitWidth + 16
                        height: 30
                        radius: 4
                        color: "#ffffff"
                        border.color: "#107c71"
                        Row {
                            id: drillThroughBackRow
                            anchors.centerIn: parent
                            spacing: 8
                            Button {
                                objectName: "drillThroughBackButton"
                                text: "← Back"
                                height: 24
                                Accessible.name: "Back to " + mainWindow.studioController.drillThroughSourcePageName
                                onClicked: mainWindow.studioController.drillThroughBack()
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Drill through from " + mainWindow.studioController.drillThroughSourcePageName
                                color: "#0b5d55"
                                font.pixelSize: ThemeTokens.smallSize
                            }
                        }
                    }
                    // UX10.2 OI-140: a press on the report page takes the focus out of a text box elsewhere, so that Delete and
                    // Backspace act on the clicked visual. The handler only watches. It stays outside reportViewport: inside the
                    // Flickable its passive grab lets the Flickable take over a visual's drag (resize cancelled).
                    Item {
                        anchors.fill: reportViewport
                        z: 1
                        PointHandler {
                            onActiveChanged: {
                                mainWindow.canvasPressed = active
                                if (!active)
                                    Qt.callLater(mainWindow.commitEndedTextEdits)
                                const box = mainWindow.activeFocusItem
                                if (!active || !(box instanceof TextInput || box instanceof TextEdit))
                                    return
                                if (!box.contains(box.mapFromItem(null, point.scenePosition.x, point.scenePosition.y)))
                                    reportPageBody.forceActiveFocus()
                            }
                        }
                    }
                    Flickable {
                        id: reportViewport
                        anchors.fill: parent
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        contentWidth: Math.max(width, mainWindow.pageW * mainWindow.reportZoom + 8)
                        contentHeight: Math.max(height, mainWindow.pageH * mainWindow.reportZoom + 48)
                        ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        onWidthChanged: if (mainWindow.fitZoom) Qt.callLater(mainWindow.zoomToFit)
                        onHeightChanged: if (mainWindow.fitZoom) Qt.callLater(mainWindow.zoomToFit)

                        Item {
                            id: reportPagePositioner
                            width: reportViewport.contentWidth
                            height: reportViewport.contentHeight
                            Rectangle {
                                id: reportPage
                                width: mainWindow.pageW * mainWindow.reportZoom
                                height: mainWindow.pageH * mainWindow.reportZoom
                                anchors.centerIn: parent
                                color: "#ffffff"
                                border.color: "#d0d4d8"
                                border.width: 1
                                clip: true
                                Item {
                                    id: reportPageBody
                                    objectName: "reportPageBody"
                                    width: mainWindow.pageW
                                    height: mainWindow.pageH
                                    transform: Scale { xScale: mainWindow.reportZoom; yScale: mainWindow.reportZoom; origin.x: 0; origin.y: 0 }
                                    HoverHandler {
                                        objectName: "reportPageHover"
                                        enabled: mainWindow.activeHeaderMode === ""
                                        onPointChanged: mainWindow.updateHoveredVisual(point.position)
                                        onHoveredChanged: if (!hovered && !visualMoreMenu.visible) mainWindow.hoveredVisualId = ""
                                    }

                                    Item {
                                        anchors.fill: parent

                                        // Empty state overlay when no visual exists
                                        Item {
                                            objectName: "reportEmptyState"
                                            visible: mainWindow.studioController.activeVisualObjects.length === 0
                                                     && !mainWindow.reportPdfExporting
                                            anchors.fill: parent
                                            ColumnLayout {
                                                anchors.centerIn: parent
                                                spacing: 12
                                                Text {
                                                    Layout.alignment: Qt.AlignHCenter
                                                    text: "Choose a visual from Insert to add it to this page."
                                                    color: "#30383e"
                                                    font.pixelSize: 22
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                        }

                                        // UX4.6: the visual header of the selected visual (Power BI: Focus mode and More options at the top right)
                                        Rectangle {
                                            id: visualHeaderBar
                                            objectName: "visualHeader"
                                            readonly property var target: mainWindow.headerTargetVisual
                                            visible: mainWindow.activeHeaderMode === "" && mainWindow.visualHasHeader(target)
                                                     && !mainWindow.reportPdfExporting
                                            z: 500
                                            width: visualHeaderRow.implicitWidth + 8
                                            height: 26
                                            x: target ? Math.max(0, Number(target.x) + Number(target.width) - width - 4) : 0
                                            y: target ? Number(target.y) + 3 : 0
                                            transformOrigin: Item.TopRight
                                            scale: Math.min(2, 1 / Math.max(0.15, mainWindow.reportZoom))  // at most 2x: a tiny page zoom must not let it cover the visual
                                            radius: 4
                                            color: "#f8f8f8"
                                            border.color: "#c8c6c4"
                                            border.width: 1
                                            // UX6.6: the drill state of the selected visual (Power BI: Drill up, Drill down, Go to the next level, Expand all down one level)
                                            readonly property var drill: {
                                                const refresh = mainWindow.studioController.activeVisualObjects
                                                return target ? mainWindow.studioController.visualDrillState(String(target.title))
                                                              : ({ "available": false })
                                            }
                                            Row {
                                                id: visualHeaderRow
                                                anchors.centerIn: parent
                                                spacing: 2
                                                ToolButton {
                                                    objectName: "visualHeader_drillUp"
                                                    visible: visualHeaderBar.drill.available === true
                                                    width: visible ? 24 : 0
                                                    height: 22
                                                    hoverEnabled: true
                                                    enabled: visualHeaderBar.drill.canUp === true
                                                    text: "\u2191"
                                                    font.pixelSize: 14
                                                    Accessible.name: "Drill up"
                                                    Accessible.description: "Go up one level of the axis hierarchy."
                                                    DrillTip { text: "Drill up" }
                                                    onClicked: { mainWindow.selectHeaderTarget(); mainWindow.studioController.drillUp() }
                                                }
                                                ToolButton {
                                                    objectName: "visualHeader_drillMode"
                                                    visible: visualHeaderBar.drill.available === true
                                                    width: visible ? 24 : 0
                                                    height: 22
                                                    hoverEnabled: true
                                                    checkable: true
                                                    checked: visualHeaderBar.drill.mode === true
                                                    enabled: visualHeaderBar.drill.canDown === true || checked
                                                    text: "\u2193"
                                                    font.pixelSize: 14
                                                    font.bold: checked
                                                    Accessible.name: "Drill down"
                                                    Accessible.description: "While on, click a data point to drill down into it."
                                                    DrillTip { text: "Drill down (click a data point to go down one level)" }
                                                    background: Rectangle {
                                                        radius: 3
                                                        color: parent.checked ? "#c7e0f4" : (parent.hovered ? "#e1dfdd" : "transparent")
                                                        border.color: parent.checked ? "#0078d4" : "transparent"
                                                    }
                                                    onToggled: { mainWindow.selectHeaderTarget(); mainWindow.studioController.setDrillMode(checked) }
                                                }
                                                ToolButton {
                                                    objectName: "visualHeader_drillNext"
                                                    visible: visualHeaderBar.drill.available === true
                                                    width: visible ? 24 : 0
                                                    height: 22
                                                    hoverEnabled: true
                                                    enabled: visualHeaderBar.drill.canDown === true
                                                    text: "\u21CA"
                                                    font.pixelSize: 14
                                                    Accessible.name: "Go to the next level in the hierarchy"
                                                    Accessible.description: "Show the next level for all members."
                                                    DrillTip { text: "Go to the next level in the hierarchy" }
                                                    onClicked: { mainWindow.selectHeaderTarget(); mainWindow.studioController.drillToNextLevel() }
                                                }
                                                ToolButton {
                                                    objectName: "visualHeader_drillExpand"
                                                    visible: visualHeaderBar.drill.available === true
                                                    width: visible ? 24 : 0
                                                    height: 22
                                                    hoverEnabled: true
                                                    enabled: visualHeaderBar.drill.canDown === true
                                                    text: "\u2442"
                                                    font.pixelSize: 14
                                                    // UX7.2 C4: the glyph measured 4.2:1; these colours give at least 4.5:1 on the header, enabled and disabled
                                                    contentItem: Text {
                                                        text: parent.text
                                                        font: parent.font
                                                        color: parent.enabled ? "#201f1e" : "#605e5c"
                                                        horizontalAlignment: Text.AlignHCenter
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    Accessible.name: "Expand all down one level in the hierarchy"
                                                    Accessible.description: "Show the next level under each member, with the levels joined in the labels."
                                                    DrillTip { text: "Expand all down one level in the hierarchy" }
                                                    onClicked: { mainWindow.selectHeaderTarget(); mainWindow.studioController.drillExpandAll() }
                                                }
                                                ToolButton {
                                                    objectName: "visualHeader_focus"
                                                    width: 24
                                                    height: 22
                                                    hoverEnabled: true
                                                    Accessible.name: "Focus mode"
                                                    Accessible.description: "Show this visual full size. Press Escape to go back to the report."
                                                    ToolTip.visible: hovered
                                                    ToolTip.text: "Focus mode"
                                                    contentItem: Rectangle {
                                                        implicitWidth: 12
                                                        implicitHeight: 12
                                                        color: "transparent"
                                                        border.color: "#323130"
                                                        border.width: 1
                                                        Rectangle { x: 6; y: 0; width: 6; height: 6; color: "#323130" }
                                                    }
                                                    onClicked: mainWindow.enterVisualMode("focus", String(visualHeaderBar.target.id))
                                                }
                                                ToolButton {
                                                    id: visualMoreButton
                                                    objectName: "visualHeader_more"
                                                    width: 24
                                                    height: 22
                                                    hoverEnabled: true
                                                    text: "..."
                                                    font.pixelSize: 14
                                                    font.bold: true
                                                    // OI-302: the dots were drawn in the header's own light colour: a dark one, as the focus icon next to it
                                                    contentItem: Text {
                                                        text: parent.text
                                                        font: parent.font
                                                        color: "#201f1e"
                                                        horizontalAlignment: Text.AlignHCenter
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    Accessible.name: "More options"
                                                    Accessible.description: "Show as table, Export data and Sort axis."
                                                    ToolTip.visible: hovered
                                                    ToolTip.text: "More options"
                                                    onClicked: visualMoreMenu.popup(visualMoreButton, 0, visualMoreButton.height)
                                                }
                                            }
                                            Menu {
                                                id: visualMoreMenu
                                                objectName: "visualHeader_menu"
                                                delegate: SortMenuItem {}  // the submenu entry is themed like the others
                                                background: Rectangle { implicitWidth: visualMoreMenu.isTable ? 290 : 210; color: "#ffffff"; border.color: "#c8d1d7"; radius: 4 }
                                                readonly property var target: visualHeaderBar.target
                                                // OI-068: a table sorts by its header sort column; read when the menu opens
                                                readonly property bool isTable: Boolean(target) && String(target.type) === "table"
                                                property var tableSort: []
                                                onAboutToShow: tableSort = isTable ? mainWindow.studioController.visualTableSort(String(target.title)) : []
                                                readonly property string tableSortReason: isTable && !tableSort.length ? " (click a column header first)" : ""
                                                readonly property string chartOnlyReason: isTable ? " (charts only)" : ""
                                                SortMenuItem {
                                                    objectName: "visualHeader_showAsTable"
                                                    text: "Show as table"
                                                    enabled: mainWindow.visualSupportsTableView(visualMoreMenu.target)
                                                    onTriggered: mainWindow.enterVisualMode("table", String(visualMoreMenu.target.id))
                                                }
                                                SortMenuItem {
                                                    objectName: "visualHeader_exportData"
                                                    text: "Export data"
                                                    enabled: mainWindow.visualSupportsTableView(visualMoreMenu.target)
                                                    onTriggered: mainWindow.studioController.export_visual_data_dialog(String(visualMoreMenu.target.title))
                                                }
                                                MenuSeparator {}
                                                SortMenuItem {
                                                    objectName: "visualHeader_sortDesc"
                                                    text: "Sort descending" + visualMoreMenu.tableSortReason
                                                    enabled: visualMoreMenu.isTable ? visualMoreMenu.tableSort.length > 0
                                                             : mainWindow.visualSupportsSort(visualMoreMenu.target)
                                                    checkable: true
                                                    checked: visualMoreMenu.isTable ? visualMoreMenu.tableSort[1] === "desc"
                                                             : Boolean(visualMoreMenu.target) && visualMoreMenu.target.sort_order === "desc"
                                                    onTriggered: visualMoreMenu.isTable
                                                                 ? mainWindow.studioController.setVisualTableSort(String(visualMoreMenu.target.title), "desc")
                                                                 : mainWindow.applyVisualSort("", "desc")
                                                }
                                                SortMenuItem {
                                                    objectName: "visualHeader_sortAsc"
                                                    text: "Sort ascending" + visualMoreMenu.tableSortReason
                                                    enabled: visualMoreMenu.isTable ? visualMoreMenu.tableSort.length > 0
                                                             : mainWindow.visualSupportsSort(visualMoreMenu.target)
                                                    checkable: true
                                                    checked: visualMoreMenu.isTable ? visualMoreMenu.tableSort[1] === "asc"
                                                             : Boolean(visualMoreMenu.target) && visualMoreMenu.target.sort_order === "asc"
                                                    onTriggered: visualMoreMenu.isTable
                                                                 ? mainWindow.studioController.setVisualTableSort(String(visualMoreMenu.target.title), "asc")
                                                                 : mainWindow.applyVisualSort("", "asc")
                                                }
                                                MenuSeparator {}
                                                SortMenuItem {
                                                    objectName: "visualHeader_sortByValue"
                                                    text: "Sort by value" + visualMoreMenu.chartOnlyReason
                                                    enabled: mainWindow.visualSupportsSort(visualMoreMenu.target)
                                                    checkable: true
                                                    checked: Boolean(visualMoreMenu.target) && visualMoreMenu.target.sort_by === "value"
                                                    onTriggered: mainWindow.applyVisualSort("value", "")
                                                }
                                                Menu {
                                                    id: sortFieldMenu
                                                    objectName: "visualHeader_sortFieldMenu"
                                                    title: "Sort by another field" + visualMoreMenu.chartOnlyReason
                                                    enabled: sortFieldRepeater.count > 0
                                                    Repeater {
                                                        id: sortFieldRepeater
                                                        model: visualMoreMenu.target ? mainWindow.studioController.visualSortFields(String(visualMoreMenu.target.title)) : []
                                                        delegate: SortMenuItem {
                                                            required property var modelData
                                                            objectName: "visualHeader_sortField_" + String(modelData)
                                                            text: String(modelData)
                                                            checkable: true
                                                            checked: Boolean(visualMoreMenu.target) && visualMoreMenu.target.sort_by === "field"
                                                                     && visualMoreMenu.target.sort_field === String(modelData)
                                                            onTriggered: mainWindow.applyVisualSort("field", "", String(modelData))
                                                        }
                                                    }
                                                }
                                                SortMenuItem {
                                                    objectName: "visualHeader_sortByCategory"
                                                    text: "Sort by category" + visualMoreMenu.chartOnlyReason
                                                    enabled: mainWindow.visualSupportsSort(visualMoreMenu.target)
                                                    checkable: true
                                                    checked: Boolean(visualMoreMenu.target) && visualMoreMenu.target.sort_by === "category"
                                                    onTriggered: mainWindow.applyVisualSort("category", "")
                                                }
                                            }
                                        }

                                        // UX4.6: "Back to report" bar, shown in Focus mode and Show as table
                                        Rectangle {
                                            objectName: "visualHeader_backBar"
                                            visible: mainWindow.activeHeaderMode !== ""
                                            z: 600
                                            x: 0
                                            y: 0
                                            width: mainWindow.pageW
                                            height: 56
                                            color: "#f3f2f1"
                                            Button {
                                                objectName: "visualHeader_back"
                                                x: 8
                                                y: 4
                                                height: 28
                                                text: "Back to report"
                                                font.pixelSize: 12
                                                transformOrigin: Item.TopLeft
                                                scale: 1 / Math.max(0.15, mainWindow.reportZoom)
                                                Accessible.name: "Back to report"
                                                onClicked: mainWindow.backToReport()
                                            }
                                        }

                                        // UX4.6: Show as table: the rows of the visual's own series below the visual
                                        Rectangle {
                                            id: visualTableView
                                            objectName: "visualHeader_table"
                                            visible: mainWindow.activeHeaderMode === "table"
                                            z: 150
                                            x: 0
                                            y: 368
                                            width: mainWindow.pageW
                                            height: 344
                                            color: "#ffffff"
                                            border.color: "#d9e0e6"
                                            readonly property var visualInfo: {
                                                const visuals = mainWindow.studioController.activeVisualObjects || []
                                                return visuals.find(function(item) { return String(item.id) === mainWindow.headerVisualId }) || null
                                            }
                                            // UX12.4: scatter, map and Small multiples have their own columns (else {})
                                            readonly property var own: visible && visualInfo
                                                ? mainWindow.studioController.visualTableColumns(String(visualInfo.title)) : ({})
                                            readonly property var rows: !visible || !visualInfo ? [] : own.headers ? own.rows
                                                : mainWindow.studioController.visualTableSeries(String(visualInfo.title))
                                            readonly property var segmentLabels: {
                                                const labels = []
                                                for (let r = 0; !own.headers && r < rows.length; ++r) {
                                                    const segments = rows[r].segments || []
                                                    for (let s = 0; s < segments.length; ++s)
                                                        if (labels.indexOf(String(segments[s].label)) < 0)
                                                            labels.push(String(segments[s].label))
                                                }
                                                return labels
                                            }
                                            readonly property string categoryTitle: {
                                                const wells = visualInfo ? (visualInfo.fields || {}) : ({})
                                                const names = wells["X-axis"] || wells["Legend"] || []
                                                return names.length ? mainWindow.studioController.visualFieldLabel(names[0]) : "Category"
                                            }
                                            readonly property string valueTitle: {
                                                const wells = visualInfo ? (visualInfo.fields || {}) : ({})
                                                const names = wells["Y-axis"] || wells["Column Y-axis"] || wells["Values"] || []
                                                return names.length ? mainWindow.studioController.visualFieldLabel(names[0]) : "Value"
                                            }
                                            function cell(row, segmentLabel) {
                                                const delegateItem = mainWindow.reportVisualItem(mainWindow.headerVisualId)
                                                if (segmentLabel === "") {
                                                    if (row.blank)
                                                        return ""  // OI-268
                                                    return delegateItem ? String(delegateItem.labelFor(Number(row.value), row)) : String(row.value)
                                                }
                                                const segments = row.segments || []
                                                const match = segments.find(function(item) { return String(item.label) === segmentLabel })
                                                if (!match || match.blank)
                                                    return ""
                                                return delegateItem ? String(delegateItem.labelFor(Number(match.value), match)) : String(match.value)
                                            }
                                            // one column for the category, then one per legend value (or a single value column)
                                            readonly property var columnTitles: own.headers ? own.headers
                                                : [categoryTitle].concat(segmentLabels.length ? segmentLabels : [valueTitle])
                                            function ownCell(value) {
                                                if (value === undefined || value === null)
                                                    return ""
                                                if (typeof value === "string")
                                                    return value
                                                const delegateItem = mainWindow.reportVisualItem(mainWindow.headerVisualId)
                                                return delegateItem ? String(delegateItem.labelFor(Number(value), ({}))) : String(value)
                                            }
                                            ColumnLayout {
                                                anchors.fill: parent
                                                anchors.margins: 6
                                                spacing: 0
                                                Row {
                                                    objectName: "visualHeader_tableHeader"
                                                    Layout.fillWidth: true
                                                    Repeater {
                                                        model: visualTableView.columnTitles
                                                        delegate: Text {
                                                            width: Math.min(260, (visualTableView.width - 12) / Math.max(1, visualTableView.columnTitles.length))
                                                            height: 26
                                                            text: String(modelData)
                                                            font.pixelSize: 12
                                                            font.bold: true
                                                            color: "#252423"
                                                            verticalAlignment: Text.AlignVCenter
                                                            elide: Text.ElideRight
                                                            horizontalAlignment: index === 0 ? Text.AlignLeft : Text.AlignRight
                                                        }
                                                    }
                                                }
                                                ListView {
                                                    objectName: "visualHeader_tableRows"
                                                    Layout.fillWidth: true
                                                    Layout.fillHeight: true
                                                    clip: true
                                                    model: visualTableView.rows
                                                    delegate: Row {
                                                        readonly property var rowData: modelData
                                                        Text {
                                                            visible: !visualTableView.own.headers
                                                            width: Math.min(260, (visualTableView.width - 12) / Math.max(1, visualTableView.columnTitles.length))
                                                            height: 24
                                                            text: visualTableView.own.headers ? "" : String(rowData.label)
                                                            font.pixelSize: 12
                                                            color: "#252423"
                                                            verticalAlignment: Text.AlignVCenter
                                                            elide: Text.ElideRight
                                                        }
                                                        Repeater {
                                                            model: visualTableView.own.headers ? []
                                                                : visualTableView.segmentLabels.length ? visualTableView.segmentLabels : [""]
                                                            delegate: Text {
                                                                width: Math.min(260, (visualTableView.width - 12) / Math.max(1, visualTableView.columnTitles.length))
                                                                height: 24
                                                                text: visualTableView.cell(rowData, String(modelData))
                                                                font.pixelSize: 12
                                                                color: "#252423"
                                                                horizontalAlignment: Text.AlignRight
                                                                verticalAlignment: Text.AlignVCenter
                                                                elide: Text.ElideRight
                                                            }
                                                        }
                                                        Repeater {
                                                            model: visualTableView.own.headers ? rowData : []
                                                            delegate: Text {
                                                                width: Math.min(260, (visualTableView.width - 12) / Math.max(1, visualTableView.columnTitles.length))
                                                                height: 24
                                                                text: visualTableView.ownCell(modelData)
                                                                font.pixelSize: 12
                                                                color: "#252423"
                                                                horizontalAlignment: index === 0 ? Text.AlignLeft : Text.AlignRight
                                                                verticalAlignment: Text.AlignVCenter
                                                                elide: Text.ElideRight
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }

                                        Repeater {
                                            model: mainWindow.studioController.activeVisualObjects
                                            delegate: Item {
                                                id: reportVisualDelegate
                                                objectName: "reportVisual_" + String(modelData.id)
                                                property bool resizing: false
                                                // UX4.6: Focus mode fills the canvas below the Back bar; Show as table keeps the visual on top
                                                readonly property bool headerShown: mainWindow.activeHeaderMode !== ""
                                                    && mainWindow.headerVisualId === String(modelData.id)
                                                function labelFor(number, item) { return reportChartCard.labelFor(number, item) }
                                                x: headerShown ? 0 : Number(modelData.x)
                                                y: headerShown ? 60 : Number(modelData.y)
                                                width: headerShown ? mainWindow.pageW : Number(modelData.width)
                                                height: headerShown ? (mainWindow.activeHeaderMode === "table" ? 300 : 652) : Number(modelData.height)
                                                visible: !Boolean(modelData.hidden) && (mainWindow.activeHeaderMode === "" || headerShown)
                                                z: headerShown ? 100 : 0
                                                Component.onCompleted: mainWindow.registerReportCanvasDropTarget(
                                                    String(modelData.id), String(modelData.title), reportVisualDelegate
                                                )
                                                Component.onDestruction: mainWindow.unregisterReportCanvasDropTarget(
                                                    String(modelData.id), reportVisualDelegate
                                                )

                                                ChartCard {
                                                    id: reportChartCard
                                                    objectName: "chartCard_" + String(modelData.title)
                                                    frameZoom: mainWindow.reportZoom
                                                    headerInset: visualHeaderBar.visible && visualHeaderBar.target && String(visualHeaderBar.target.id) === String(modelData.id)
                                                                 ? visualHeaderBar.width * visualHeaderBar.scale + 6 : 0
                                                    visible: modelData.type !== "button" && modelData.type !== "navigator" && modelData.type !== "text_box" && modelData.type !== "image" && modelData.type !== "table" && modelData.type !== "matrix" && modelData.type !== "card" && modelData.type !== "multiRowCard" && String(modelData.type).indexOf("shape:") !== 0 && modelData.type !== "shape"
                                                    anchors.fill: parent
                                                    title: String(modelData.title)
                                                    visualName: String(modelData.title)
                                                    chartType: String(modelData.type)
                                                    selected: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1
                                                    seriesColor: modelData.color ? String(modelData.color) : "#0078D4" 
                                                    showDataLabels: Boolean(modelData.show_data_labels)
                                                    showLegend: Boolean(modelData.show_legend) || mainWindow.studioController.visualDrawsSeveralMeasures(String(modelData.title))
                                                    legendPosition: modelData.legend_position ? String(modelData.legend_position) : "top"
                                                    showTitle: modelData.show_title !== undefined ? Boolean(modelData.show_title) : true
                                                    titleFontSize: modelData.title_font_size !== undefined ? Number(modelData.title_font_size) : 14
                                                    titleColor: modelData.title_color ? String(modelData.title_color) : "#283746"
                                                    titleAlign: modelData.title_align ? String(modelData.title_align) : "left"
                                                    showXAxis: modelData.show_x_axis !== undefined ? Boolean(modelData.show_x_axis) : true
                                                    showXTitle: Boolean(modelData.show_x_title)
                                                    showYAxis: modelData.show_y_axis !== undefined ? Boolean(modelData.show_y_axis) : true
                                                    showYTitle: Boolean(modelData.show_y_title)
                                                    showSecondaryAxis: Boolean(modelData.show_secondary_axis)
                                                    showGridlines: modelData.show_gridlines !== undefined ? Boolean(modelData.show_gridlines) : true
                                                    dataLabelColor: modelData.data_label_color ? String(modelData.data_label_color) : "#425466"
                                                    showBackground: modelData.show_background !== undefined ? Boolean(modelData.show_background) : true
                                                    backgroundColor: modelData.background_color ? String(modelData.background_color) : "#FFFFFF"
                                                    backgroundTransparency: modelData.background_transparency !== undefined ? Number(modelData.background_transparency) : 0
                                                    showBorder: modelData.show_border !== undefined ? Boolean(modelData.show_border) : true
                                                    visualBorderColor: modelData.border_color ? String(modelData.border_color) : "#d9e0e6"
                                                    visualBorderRadius: modelData.border_radius !== undefined ? Number(modelData.border_radius) : 7
                                                    seriesLabel: {
                                                        const fields = modelData.fields || {}
                                                        const well = (modelData.type === "lineClusteredColumn" || modelData.type === "lineStackedColumn") ? "Column Y-axis" : "Y-axis"
                                                        const measures = fields[well] || []
                                                        return measures.length ? mainWindow.studioController.visualFieldLabel(measures[0]) : ""
                                                    }
                                                    categoryLabel: {
                                                        const fields = modelData.fields || {}
                                                        const categories = fields["X-axis"] || []
                                                        return categories.length ? mainWindow.studioController.visualFieldLabel(categories[0]) : ""
                                                    }
                                                    lineSeriesLabel: {
                                                        const fields = modelData.fields || {}
                                                        const measures = fields["Line Y-axis"] || []
                                                        return measures.length ? mainWindow.studioController.visualFieldLabel(measures[0]) : "Line"
                                                    }
                                                    notice: mainWindow.studioController.visualNotice(String(modelData.title))
                                                    emptyMessage: {
                                                        const visuals = mainWindow.studioController.activeVisualObjects
                                                        const visual = visuals.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        if (!visual) return "No data is available yet."
                                                        const errorMessage = mainWindow.studioController.visualErrorMessage(String(visual.title))
                                                        return errorMessage || "No data is available yet."
                                                    }

                                                    series: {
                                                        const visuals = mainWindow.studioController.activeVisualObjects
                                                        const visual = visuals.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        if (!visual || (visual.type !== "column" && visual.type !== "bar"
                                                                && visual.type !== "stackedBar" && visual.type !== "stackedColumn"
                                                                && visual.type !== "bar100" && visual.type !== "column100"
                                                                && visual.type !== "stackedArea" && visual.type !== "area100"
                                                                && visual.type !== "waterfall"
                                                                && visual.type !== "ribbon"
                                                                && visual.type !== "treemap"
                                                                && visual.type !== "scatter"
                                                                && visual.type !== "lineClusteredColumn"
                                                                && visual.type !== "lineStackedColumn"
                                                                && visual.type !== "kpi"
                                                                && visual.type !== "line" && visual.type !== "area"
                                                                && visual.type !== "pie" && visual.type !== "donut"
                                                                && visual.type !== "funnel"))
                                                            return []
                                                        return mainWindow.studioController.visualSeries(String(visual.title))
                                                    }

                                                    // UX4.3: a chart with a Small multiples field is a grid of panels (UX6.2: for every axis type that has the well)
                                                    readonly property var panelData: {
                                                        // OI-019: read activeVisualObjects so the panels are asked again when a reopened project's data arrives
                                                        const reopened = mainWindow.studioController.activeVisualObjects
                                                        if (!reopened) return ({ panels: [], more: 0 })
                                                        const type = String(modelData.type)
                                                        const wells = modelData.fields || {}
                                                        return ["column", "bar", "line", "stackedColumn", "stackedBar", "column100", "bar100", "area",
                                                                "stackedArea", "area100", "lineClusteredColumn", "lineStackedColumn", "ribbon",
                                                                "scatter"].indexOf(type) !== -1
                                                            && (wells["Small multiples"] || []).length
                                                            ? mainWindow.studioController.visualPanels(String(modelData.title))
                                                            : ({ panels: [], more: 0 })
                                                    }
                                                    panels: panelData.panels
                                                    panelsMore: panelData.more

                                                    lineSeries: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && (visual.type === "lineClusteredColumn" || visual.type === "lineStackedColumn")
                                                            ? mainWindow.studioController.visualLineSeries(String(visual.title))
                                                            : []
                                                    }

                                                    analyticsLines: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.analyticsLines
                                                            ? mainWindow.studioController.visualAnalyticsLines(String(visual.title))
                                                            : []
                                                    }

                                                    gaugeData: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "gauge"
                                                            ? mainWindow.studioController.visualGaugeData(String(visual.title), false)
                                                            : ({})
                                                    }

                                                    kpiData: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "kpi"
                                                            ? mainWindow.studioController.visualKpiData(String(visual.title), false)
                                                            : ({})
                                                    }

                                                    mapPoints: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "map"
                                                            ? mainWindow.studioController.visualMapData(String(visual.title), false)
                                                            : []
                                                    }

                                                    highlightMapPoints: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "map"
                                                            ? mainWindow.studioController.visualMapData(String(visual.title), true)
                                                            : []
                                                    }

                                                    shapeRegions: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && (visual.type === "filledMap" || visual.type === "shapeMap")
                                                            ? mainWindow.studioController.visualShapeMapData(String(visual.title), false)
                                                            : []
                                                    }

                                                    highlightShapeRegions: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && (visual.type === "filledMap" || visual.type === "shapeMap")
                                                            ? mainWindow.studioController.visualShapeMapData(String(visual.title), true)
                                                            : []
                                                    }

                                                    highlightSeries: {
                                                        const visuals = mainWindow.studioController.activeVisualObjects
                                                        const visual = visuals.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual
                                                            ? mainWindow.studioController.visualHighlightSeries(String(visual.title))
                                                            : []
                                                    }

                                                    highlightLineSeries: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && (visual.type === "lineClusteredColumn" || visual.type === "lineStackedColumn")
                                                            ? mainWindow.studioController.visualLineHighlightSeries(String(visual.title))
                                                            : []
                                                    }

                                                    scatterPoints: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "scatter"
                                                            ? mainWindow.studioController.visualScatterData(String(visual.title), false)
                                                            : []
                                                    }

                                                    highlightScatterPoints: {
                                                        const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual && visual.type === "scatter"
                                                            ? mainWindow.studioController.visualScatterData(String(visual.title), true)
                                                            : []
                                                    }

                                                    filterOnCategory: true

                                                    // UX8.5: a Report page tooltip (the Default tooltip: tooltipPageId is empty)
                                                    tooltipPageId: {
                                                        const pagesNow = mainWindow.studioController.pages
                                                        return modelData.tooltip_type === "Report page" && pagesNow
                                                            ? mainWindow.studioController.visualTooltipPageId(String(modelData.title)) : ""
                                                    }
                                                    // UX9.4 B1 (OI-096): the Default tooltip shows the category and value fields of the hovered point
                                                    defaultTooltip: tooltipPageId === ""
                                                        && ["column", "bar", "stackedColumn", "stackedBar", "column100", "bar100",
                                                            "line", "area", "pie", "donut", "scatter"].indexOf(String(modelData.type)) >= 0
                                                    onTooltipHover: function(label, sceneX, sceneY) {
                                                        const origin = reportChartCard.mapToItem(null, 0, 0)
                                                        mainWindow.tooltipHoverAt(String(modelData.title), label, sceneX, sceneY,
                                                                                  Qt.rect(origin.x, origin.y, reportChartCard.width, reportChartCard.height),
                                                                                  reportChartCard.tooltipPageId === "")
                                                    }
                                                    onTooltipLeave: mainWindow.tooltipHoverEnd()

                                                    pickedLabels: {  // UX10.2 OI-145: read again when the report visuals are rebuilt
                                                        const visuals = mainWindow.studioController.activeVisualObjects
                                                        return visuals ? mainWindow.studioController.selectedCrossFiltersForVisual(String(modelData.title)) : []
                                                    }

                                                    onCategoryRequested: function(label) {
                                                        mainWindow.studioController.toggle_cross_filter(String(modelData.title), label)
                                                    }

                                                    onContextRequested: function(label, sceneX, sceneY) {
                                                        mainWindow.openDrillThroughMenu(String(modelData.title), label, sceneX, sceneY)
                                                    }

                                                    onRequestedSelection: function(visualName) {
                                                        if (mainWindow.studioController.formatPainterActive) {
                                                            mainWindow.studioController.apply_format_painter(visualName)
                                                        }
                                                        mainWindow.studioController.selectVisual(visualName)
                                                    }

                                                    onMultipleSelectionRequested: function(visualName) {
                                                        mainWindow.studioController.toggleVisualSelection(visualName)
                                                    }
                                                }

                                                TableCard {
                                                    objectName: (modelData.type === "matrix" ? "matrixCard_" : "tableCard_") + String(modelData.title)
                                                    frameZoom: mainWindow.reportZoom
                                                    visible: modelData.type === "table" || modelData.type === "matrix"
                                                    anchors.fill: parent
                                                    title: String(modelData.title)
                                                    isMatrix: modelData.type === "matrix"
                                                    visualName: String(modelData.title)
                                                    tableData: modelData.type === "table" || modelData.type === "matrix"
                                                        ? mainWindow.cachedVisualData(
                                                            "table:" + String(modelData.title),
                                                            function() {
                                                                return modelData.type === "matrix"
                                                                    ? mainWindow.studioController.visualMatrixData(String(modelData.title))
                                                                    : mainWindow.studioController.visualTableData(String(modelData.title))
                                                            },
                                                            function() {
                                                                return { columns: [], rows: [], total_rows: 0, error: "The visual data could not be read." }
                                                            })
                                                        : ({ columns: [], rows: [], total_rows: 0 })
                                                    totalsData: modelData.type === "table"
                                                        ? mainWindow.cachedVisualData(
                                                            "totals:" + String(modelData.title),
                                                            function() {
                                                                return mainWindow.studioController.visualTableTotals(String(modelData.title))
                                                            },
                                                            function() { return ({}) })
                                                        : ({})
                                                    selected: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1
                                                    activeFilters: {
                                                        const visuals = mainWindow.studioController.activeVisualObjects
                                                        const visual = visuals.find(function(item) {
                                                            return String(item.title) === String(modelData.title)
                                                        })
                                                        return visual
                                                            ? mainWindow.studioController.selectedCrossFiltersForVisual(String(modelData.title)) || []
                                                            : []
                                                    }
                                                    filterOnCategory: true
                                                    sortable: modelData.type === "table"
                                                    onSortRequested: function(columnName) {
                                                        mainWindow.studioController.toggleVisualTableSort(String(modelData.title), columnName)
                                                    }

                                                    onCategoryRequested: function(label) {
                                                        mainWindow.studioController.toggle_cross_filter(String(modelData.title), label)
                                                    }

                                                    onContextRequested: function(label, sceneX, sceneY) {
                                                        mainWindow.openDrillThroughMenu(String(modelData.title), label, sceneX, sceneY)
                                                    }

                                                    onRequestedSelection: function(visualName) {
                                                        if (mainWindow.studioController.formatPainterActive)
                                                            mainWindow.studioController.apply_format_painter(visualName)
                                                        mainWindow.studioController.selectVisual(visualName)
                                                    }

                                                    onMultipleSelectionRequested: function(visualName) {
                                                        mainWindow.studioController.toggleVisualSelection(visualName)
                                                    }
                                                }

                                                CardVisual {
                                                    objectName: "cardVisual_" + String(modelData.title)
                                                    frameZoom: mainWindow.reportZoom
                                                    visible: modelData.type === "card" || modelData.type === "multiRowCard"
                                                    anchors.fill: parent
                                                    title: String(modelData.title)
                                                    visualName: String(modelData.title)
                                                    cardData: (modelData.type === "card" || modelData.type === "multiRowCard")
                                                        ? mainWindow.cachedVisualData(
                                                            "card:" + String(modelData.title),
                                                            function() { return mainWindow.studioController.visualCardData(String(modelData.title)) },
                                                            function() {
                                                                return { label: "", value: "Error", aggregation: "", highlight_value: "", has_highlights: false }
                                                            })
                                                        : ({ label: "", value: "", aggregation: "", highlight_value: "", has_highlights: false })
                                                    valueColor: modelData.color ? String(modelData.color) : "#0078D4"
                                                    selected: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1

                                                    onRequestedSelection: function(visualName) {
                                                        if (mainWindow.studioController.formatPainterActive)
                                                            mainWindow.studioController.apply_format_painter(visualName)
                                                        mainWindow.studioController.selectVisual(visualName)
                                                    }

                                                    onMultipleSelectionRequested: function(visualName) {
                                                        mainWindow.studioController.toggleVisualSelection(visualName)
                                                    }
                                                }

                                                Rectangle {
                                                    objectName: "reportTextBox_" + String(modelData.id)
                                                    visible: String(modelData.type) === "text_box"
                                                    anchors.fill: parent
                                                    color: "transparent"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "transparent"
                                                    border.width: 1
                                                    
                                                    TextArea {
                                                        id: textBox
                                                        objectName: "reportTextInput_" + String(modelData.id)
                                                        anchors.fill: parent
                                                        anchors.margins: 4
                                                        text: modelData.text || "Type here..."
                                                        font.pixelSize: 14
                                                        wrapMode: Text.WordWrap
                                                        background: Rectangle { color: "transparent" }
                                                        color: "#202020"
                                                        // OI-288: the text goes to the model when the editing ends (focus out, or a command that
                                                        // saves or undoes), never per key: a write rebuilds the visual and the box loses the focus.
                                                        property string committedText: String(modelData.text || "Type here...")
                                                        function noteText() { mainWindow.noteTextEdit(String(modelData.id), text, committedText) }
                                                        function commitText() {
                                                            noteText()
                                                            mainWindow.commitTextEdits()
                                                        }
                                                        onTextChanged: if (activeFocus) noteText()
                                                        // The press that moves the focus away must reach the box that was clicked, so the write waits
                                                        // until the press is over (a write inside the focus change rebuilds the boxes under the click).
                                                        onActiveFocusChanged: if (!activeFocus) Qt.callLater(mainWindow.commitEndedTextEdits)
                                                        Component.onCompleted: if (mainWindow.pendingTextBoxFocusId === String(modelData.id)) {
                                                            mainWindow.pendingTextBoxFocusId = ""
                                                            forceActiveFocus()
                                                            cursorPosition = Math.min(mainWindow.pendingTextBoxCursor, length)
                                                        }
                                                        onPressed: function(mouse) {
                                                            if (mouse.modifiers & Qt.ShiftModifier)
                                                                mainWindow.studioController.toggleVisualSelection(String(modelData.title))
                                                            else
                                                                mainWindow.studioController.selectVisual(String(modelData.title))
                                                        }
                                                    }
                                                }

                                                Rectangle {
                                                    objectName: "reportImageContainer_" + String(modelData.id)
                                                    property bool imageReady: reportImage.status === Image.Ready
                                                    property bool isImageVisual: String(modelData.type) === "image"
                                                    visible: isImageVisual
                                                    anchors.fill: parent
                                                    color: "#f8f9fa"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "#cbd1d6"
                                                    border.width: 1

                                                    Image {
                                                        id: reportImage
                                                        objectName: "reportImage_" + String(modelData.id)
                                                        anchors.fill: parent
                                                        anchors.margins: 2
                                                        source: modelData.image_path ? encodeURI("file://" + String(modelData.image_path)) : ""
                                                        fillMode: Image.PreserveAspectFit
                                                        asynchronous: true
                                                    }

                                                    Icon {
                                                        anchors.centerIn: parent
                                                        name: "image"
                                                        color: "#adb6bc"
                                                        implicitWidth: 48
                                                        implicitHeight: 48
                                                        visible: !modelData.image_path || reportImage.status === Image.Error
                                                    }
                                                    
                                                    MouseArea {
                                                        anchors.fill: parent
                                                        onClicked: function(mouse) {
                                                            if (mouse.modifiers & Qt.ShiftModifier)
                                                                mainWindow.studioController.toggleVisualSelection(String(modelData.title))
                                                            else
                                                                mainWindow.studioController.selectVisual(String(modelData.title))
                                                        }
                                                    }
                                                }

                                                Rectangle {
                                                    id: reportButtonBody
                                                    objectName: "reportButton_" + String(modelData.id)
                                                    visible: String(modelData.type) === "button"
                                                    anchors.fill: parent
                                                    color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#e5f1f8" : "#f3f2f1"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "#cccccc"
                                                    border.width: 1
                                                    radius: 4
                                                    property string actionType: String(modelData.actionType || "")

                                                    Text {
                                                        anchors.centerIn: parent
                                                        width: parent.width - 12
                                                        horizontalAlignment: Text.AlignHCenter
                                                        elide: Text.ElideRight
                                                        text: (reportButtonBody.actionType === "back" ? "\u2190 " : (reportButtonBody.actionType === "bookmark" ? "\u2691 " : "")) + String(modelData.text || modelData.title)
                                                        font.pixelSize: 12
                                                        color: "#333333"
                                                    }

                                                    MouseArea {
                                                        objectName: "reportButtonArea_" + String(modelData.id)
                                                        anchors.fill: parent
                                                        onClicked: function(mouse) {
                                                            if (mouse.modifiers & Qt.ShiftModifier) {
                                                                mainWindow.studioController.toggleVisualSelection(String(modelData.title))
                                                                return
                                                            }
                                                            // UX9.5 default (unmeasured): Ctrl+click runs, a plain click selects; one NEEDS-PBI-CHECK line in OPEN_ITEMS.
                                                            if (mouse.modifiers & Qt.ControlModifier) {
                                                                mainWindow.studioController.runButtonAction(String(modelData.id))
                                                                return
                                                            }
                                                            mainWindow.studioController.selectVisual(String(modelData.title))
                                                        }
                                                        onDoubleClicked: {
                                                            if (modelData.actionUrl && reportButtonBody.actionType === "") {  // before UX9.5 a double click opened the Web URL
                                                                mainWindow.studioController.open_button_action(String(modelData.actionUrl))
                                                            }
                                                        }
                                                    }
                                                }

                                                Rectangle {
                                                    id: reportNavigatorBody
                                                    objectName: "reportNavigator_" + String(modelData.id)
                                                    visible: String(modelData.type) === "navigator"
                                                    anchors.fill: parent
                                                    color: "transparent"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "transparent"
                                                    border.width: 1
                                                    property string kind: String(modelData.navigatorKind || "page")
                                                    property string navigatorVisualTitle: String(modelData.title)
                                                    property var items: kind === "bookmark" ? mainWindow.studioController.navigatorBookmarkItems : mainWindow.studioController.navigatorPageItems

                                                    Row {
                                                        anchors.fill: parent
                                                        anchors.margins: 3
                                                        spacing: 4
                                                        Repeater {
                                                            model: reportNavigatorBody.items
                                                            delegate: Rectangle {
                                                                id: navigatorItemBox
                                                                required property int index
                                                                required property var modelData
                                                                objectName: "reportNavigatorItem_" + String(reportNavigatorBody.kind) + "_" + String(index)
                                                                property bool isCurrent: modelData.current === true
                                                                height: parent.height
                                                                width: Math.max(40, Math.min(160, (reportNavigatorBody.width - 6 - 4 * (reportNavigatorBody.items.length - 1)) / Math.max(1, reportNavigatorBody.items.length)))
                                                                radius: 4
                                                                color: isCurrent ? "#dbeaf6" : "#f3f2f1"
                                                                border.color: isCurrent ? "#0078D4" : "#cccccc"
                                                                border.width: isCurrent ? 2 : 1
                                                                Text {
                                                                    anchors.centerIn: parent
                                                                    width: parent.width - 8
                                                                    horizontalAlignment: Text.AlignHCenter
                                                                    elide: Text.ElideRight
                                                                    text: String(navigatorItemBox.modelData.name)
                                                                    font.pixelSize: 12
                                                                    font.bold: navigatorItemBox.isCurrent
                                                                    color: "#333333"
                                                                }
                                                                MouseArea {
                                                                    objectName: "reportNavigatorItemArea_" + String(reportNavigatorBody.kind) + "_" + String(navigatorItemBox.index)
                                                                    anchors.fill: parent
                                                                    onClicked: function(mouse) {
                                                                        if (mouse.modifiers & Qt.ControlModifier) {
                                                                            mainWindow.studioController.runNavigatorItem(reportNavigatorBody.kind, String(navigatorItemBox.modelData.id))
                                                                            return
                                                                        }
                                                                        mainWindow.studioController.selectVisual(reportNavigatorBody.navigatorVisualTitle)
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                    Text {
                                                        visible: reportNavigatorBody.items.length === 0
                                                        anchors.centerIn: parent
                                                        text: reportNavigatorBody.kind === "bookmark" ? "No bookmarks yet" : "No pages"
                                                        font.pixelSize: 11
                                                        color: "#605e5c"
                                                    }
                                                    // an empty strip (between the items) selects the navigator
                                                    MouseArea {
                                                        z: -1
                                                        anchors.fill: parent
                                                        onClicked: mainWindow.studioController.selectVisual(String(modelData.title))
                                                    }
                                                }

                                                Rectangle {
                                                    objectName: "reportShape_" + String(modelData.id)
                                                    // CG-017: a drawn shape is "shape" or "shape:<name>"; the "shapeMap" chart type also starts with "shape" and was covered by a blank glyph + mouse area
                                                    property bool isShapeVisual: String(modelData.type) === "shape" || String(modelData.type).indexOf("shape:") === 0
                                                    visible: isShapeVisual
                                                    anchors.fill: parent
                                                    color: "transparent"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "transparent"
                                                    border.width: 1
                                                    
                                                    ShapeGlyph {
                                                        anchors.fill: parent
                                                        anchors.margins: 4
                                                        shapeName: String(modelData.title)
                                                    }
                                                    
                                                    MouseArea {
                                                        anchors.fill: parent
                                                        onClicked: function(mouse) {
                                                            if (mouse.modifiers & Qt.ShiftModifier)
                                                                mainWindow.studioController.toggleVisualSelection(String(modelData.title))
                                                            else
                                                                mainWindow.studioController.selectVisual(String(modelData.title))
                                                        }
                                                    }
                                                }

                                                Rectangle {
                                                    visible: modelData.type === "slicer"
                                                    anchors.fill: parent
                                                    color: "#ffffff"
                                                    border.color: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1 ? "#0078D4" : "#e1e5e8"
                                                    border.width: Math.max(1, Math.ceil(1 / Math.max(0.15, mainWindow.reportZoom)))  // OI-303: a 1 px side is lost on a scaled page
                                                    
                                                    ColumnLayout {
                                                        id: slicerBody
                                                        objectName: "slicerBody_" + String(modelData.id)
                                                        anchors.fill: parent
                                                        anchors.margins: 6
                                                        spacing: 3
                                                        property string visualTitle: String(modelData.title)
                                                        property string searchText: ""
                                                        property bool dropdownOpen: false
                                                        // UX6.5: style, selection mode, picked values and range of this slicer (saved on the visual)
                                                        property var cfg: {
                                                            const refresh = mainWindow.studioController.activeVisualObjects
                                                            return mainWindow.studioController.slicerSettings(visualTitle)
                                                        }
                                                        property var items: {
                                                            const refresh = mainWindow.studioController.activeVisualObjects
                                                            return mainWindow.studioController.slicerItems(visualTitle, searchText)
                                                        }
                                                        readonly property bool single: cfg.selection === "single"
                                                        function pick(label) {
                                                            mainWindow.studioController.selectVisual(visualTitle)
                                                            mainWindow.studioController.toggle_cross_filter(visualTitle, label)
                                                        }
                                                        Text {
                                                            Layout.fillWidth: true
                                                            Layout.preferredHeight: 22  // the visual header icons of a selected visual sit in this row
                                                            verticalAlignment: Text.AlignVCenter
                                                            text: modelData.title
                                                            font.pixelSize: 11
                                                            color: "#485158"
                                                            elide: Text.ElideRight
                                                        }
                                                        TextField {
                                                            id: slicerSearchBox
                                                            objectName: "slicerSearch_" + String(modelData.id)
                                                            visible: slicerBody.cfg.search && slicerBody.cfg.style !== "between"
                                                            Layout.fillWidth: true
                                                            Layout.preferredHeight: visible ? 24 : 0
                                                            placeholderText: "Search"
                                                            font.pixelSize: 11
                                                            color: "#333333"
                                                            placeholderTextColor: "#767676"
                                                            selectByMouse: true
                                                            background: Rectangle { color: "#ffffff"; border.color: "#c8c6c4"; border.width: 1 }
                                                            onTextChanged: slicerBody.searchText = text
                                                        }

                                                        Text {  // OI-051: a slicer with nothing to list says why
                                                            objectName: "slicerMessage_" + String(modelData.id)
                                                            visible: slicerBody.items.length === 0 && text !== ""
                                                            Layout.fillWidth: true
                                                            wrapMode: Text.Wrap
                                                            text: {
                                                                const refresh = mainWindow.studioController.activeVisualObjects
                                                                return slicerBody.items.length === 0 && slicerBody.searchText === ""
                                                                    ? mainWindow.studioController.visualErrorMessage(slicerBody.visualTitle) : ""
                                                            }
                                                            font.pixelSize: 11
                                                            color: "#333333"
                                                        }

                                                        // Dropdown header: the picked values, or "All"; click opens the list under it
                                                        Rectangle {
                                                            objectName: "slicerDropdown_" + String(modelData.id)
                                                            visible: slicerBody.cfg.style === "dropdown"
                                                            Layout.fillWidth: true
                                                            Layout.preferredHeight: visible ? 26 : 0
                                                            color: "#ffffff"
                                                            border.color: slicerBody.dropdownOpen ? "#0078D4" : "#8a8886"
                                                            border.width: 1
                                                            Text {
                                                                anchors.left: parent.left
                                                                anchors.leftMargin: 6
                                                                anchors.right: chevron.left
                                                                anchors.verticalCenter: parent.verticalCenter
                                                                text: slicerBody.cfg.summary
                                                                elide: Text.ElideRight
                                                                font.pixelSize: 11
                                                                color: "#333333"
                                                            }
                                                            Text {
                                                                id: chevron
                                                                anchors.right: parent.right
                                                                anchors.rightMargin: 6
                                                                anchors.verticalCenter: parent.verticalCenter
                                                                text: slicerBody.dropdownOpen ? "\u25B4" : "\u25BE"
                                                                font.pixelSize: 11
                                                                color: "#333333"
                                                            }
                                                            MouseArea {
                                                                anchors.fill: parent
                                                                onClicked: {
                                                                    mainWindow.studioController.selectVisual(slicerBody.visualTitle)
                                                                    slicerBody.dropdownOpen = !slicerBody.dropdownOpen
                                                                }
                                                            }
                                                        }

                                                        // Vertical list (and the open Dropdown): one row per value with a tick box, or a round box for Single select
                                                        ListView {
                                                            id: slicerList
                                                            objectName: "slicerList_" + String(modelData.id)
                                                            property string visualTitle: slicerBody.visualTitle
                                                            property var activeFilters: slicerBody.cfg.selected
                                                            visible: slicerBody.cfg.style === "list" || (slicerBody.cfg.style === "dropdown" && slicerBody.dropdownOpen)
                                                            Layout.fillWidth: true
                                                            Layout.fillHeight: true
                                                            clip: true
                                                            model: slicerBody.items
                                                            ScrollBar.vertical: ScrollBar { }
                                                            header: Item {
                                                                width: slicerList.width
                                                                height: slicerBody.cfg.selectAll ? 22 : 0
                                                                visible: slicerBody.cfg.selectAll
                                                                Rectangle {
                                                                    id: selectAllBox
                                                                    objectName: "slicerSelectAll_" + String(modelData.id)
                                                                    anchors.verticalCenter: parent.verticalCenter
                                                                    width: 14; height: 14
                                                                    border.width: 2  // OI-144
                                                                    border.color: "#333333"
                                                                    color: slicerBody.cfg.selected.length === 0 ? "#0078D4" : "transparent"
                                                                }
                                                                Text {
                                                                    anchors.left: selectAllBox.right
                                                                    anchors.leftMargin: 6
                                                                    anchors.verticalCenter: parent.verticalCenter
                                                                    text: "Select all"
                                                                    font.pixelSize: 11
                                                                    color: "#333333"
                                                                }
                                                                MouseArea {
                                                                    objectName: "slicerSelectAllHit_" + String(modelData.id)
                                                                    anchors.fill: parent
                                                                    onClicked: {
                                                                        mainWindow.studioController.selectVisual(slicerBody.visualTitle)
                                                                        mainWindow.studioController.slicer_select_all(slicerBody.visualTitle)
                                                                    }
                                                                }
                                                            }
                                                            delegate: Item {
                                                                required property var modelData
                                                                width: slicerList.width
                                                                height: 22
                                                                RowLayout {
                                                                    anchors.fill: parent
                                                                    spacing: 6
                                                                    Rectangle {
                                                                        Layout.preferredWidth: 14
                                                                        Layout.preferredHeight: 14
                                                                        radius: slicerBody.single ? 7 : 0
                                                                        border.width: 2  // OI-144: on the scaled page a 1 px side was not drawn
                                                                        border.color: "#333333"
                                                                        // Select all active (no pick, no filter): every value shows ticked; display only
                                                                        color: (modelData.selected || (slicerBody.cfg.selectAll && !slicerBody.single && slicerBody.cfg.selected.length === 0)) ? "#0078D4" : "transparent"
                                                                    }
                                                                    Text {
                                                                        Layout.fillWidth: true
                                                                        text: String(modelData.label).trim() === "" ? "(Blank)" : String(modelData.label)  // OI-381
                                                                        font.pixelSize: 11
                                                                        color: "#333333"
                                                                        elide: Text.ElideRight
                                                                    }
                                                                }
                                                                MouseArea {
                                                                    objectName: "slicerItem_" + String(modelData.label)
                                                                    anchors.fill: parent
                                                                    onClicked: slicerBody.pick(String(modelData.label))
                                                                }
                                                            }
                                                        }

                                                        // Tile: the values as buttons that wrap across the slicer
                                                        Flickable {
                                                            visible: slicerBody.cfg.style === "tile"
                                                            Layout.fillWidth: true
                                                            Layout.fillHeight: true
                                                            clip: true
                                                            contentWidth: width
                                                            contentHeight: tileFlow.height
                                                            ScrollBar.vertical: ScrollBar { }
                                                            Flow {
                                                                id: tileFlow
                                                                width: parent.width
                                                                spacing: 4
                                                                Rectangle {
                                                                    visible: slicerBody.cfg.selectAll
                                                                    objectName: "slicerSelectAllTile_" + String(modelData.id)
                                                                    width: Math.max(44, selectAllTileText.implicitWidth + 16)
                                                                    height: 24
                                                                    color: slicerBody.cfg.selected.length === 0 ? "#0078D4" : "#f3f2f1"
                                                                    border.color: "#c8c6c4"
                                                                    border.width: 1
                                                                    Text {
                                                                        id: selectAllTileText
                                                                        anchors.centerIn: parent
                                                                        text: "Select all"
                                                                        font.pixelSize: 11
                                                                        color: slicerBody.cfg.selected.length === 0 ? "#ffffff" : "#333333"
                                                                    }
                                                                    MouseArea {
                                                                        anchors.fill: parent
                                                                        onClicked: {
                                                                            mainWindow.studioController.selectVisual(slicerBody.visualTitle)
                                                                            mainWindow.studioController.slicer_select_all(slicerBody.visualTitle)
                                                                        }
                                                                    }
                                                                }
                                                                Repeater {
                                                                    model: slicerBody.cfg.style === "tile" ? slicerBody.items : []
                                                                    delegate: Rectangle {
                                                                        required property var modelData
                                                                        objectName: "slicerTile_" + String(modelData.label)
                                                                        width: Math.max(44, tileText.implicitWidth + 16)
                                                                        height: 24
                                                                        color: modelData.selected ? "#0078D4" : "#f3f2f1"
                                                                        border.color: "#c8c6c4"
                                                                        border.width: 1
                                                                        Text {
                                                                            id: tileText
                                                                            anchors.centerIn: parent
                                                                            text: String(modelData.label).trim() === "" ? "(Blank)" : String(modelData.label)  // OI-381
                                                                            font.pixelSize: 11
                                                                            color: modelData.selected ? "#ffffff" : "#333333"
                                                                        }
                                                                        MouseArea {
                                                                            anchors.fill: parent
                                                                            onClicked: slicerBody.pick(String(modelData.label))
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }

                                                        // Between: two boxes and a range slider over the number or date field
                                                        ColumnLayout {
                                                            visible: slicerBody.cfg.style === "between"
                                                            Layout.fillWidth: true
                                                            spacing: 4
                                                            RowLayout {
                                                                Layout.fillWidth: true
                                                                spacing: 6
                                                                id: rangeBoxes
                                                                // OI-551: an unchanged box shows the filtered bound; with no saved bound it stays an open end
                                                                function commit() {
                                                                    var cfg = slicerBody.cfg
                                                                    var low = cfg.rangeMin !== "" || fromBox.typed || fromBox.text !== cfg.lowText ? fromBox.text : ""
                                                                    var high = cfg.rangeMax !== "" || toBox.typed || toBox.text !== cfg.highText ? toBox.text : ""
                                                                    var from = fromBox, to = toBox
                                                                    if (mainWindow.studioController.set_slicer_range(slicerBody.visualTitle, low, high) && from && to)
                                                                        from.typed = to.typed = false
                                                                }
                                                                TextField {
                                                                    id: fromBox
                                                                    objectName: "slicerFrom_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredHeight: 24
                                                                    text: slicerBody.cfg.lowText
                                                                    font.pixelSize: 11
                                                                    color: "#333333"
                                                                    selectByMouse: true
                                                                    background: Rectangle { color: "#ffffff"; border.color: "#8a8886"; border.width: 1 }
                                                                    property bool typed: false
                                                                    onTextEdited: typed = true
                                                                    onEditingFinished: rangeBoxes.commit()
                                                                }
                                                                TextField {
                                                                    id: toBox
                                                                    objectName: "slicerTo_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredHeight: 24
                                                                    text: slicerBody.cfg.highText
                                                                    font.pixelSize: 11
                                                                    color: "#333333"
                                                                    selectByMouse: true
                                                                    background: Rectangle { color: "#ffffff"; border.color: "#8a8886"; border.width: 1 }
                                                                    property bool typed: false
                                                                    onTextEdited: typed = true
                                                                    onEditingFinished: rangeBoxes.commit()
                                                                }
                                                            }
                                                            RangeSlider {
                                                                id: rangeSlider
                                                                objectName: "slicerRange_" + String(modelData.id)
                                                                Layout.fillWidth: true
                                                                from: slicerBody.cfg.boundLow
                                                                to: Math.max(slicerBody.cfg.boundHigh, slicerBody.cfg.boundLow + 1)
                                                                first.value: slicerBody.cfg.lowValue
                                                                second.value: slicerBody.cfg.highValue
                                                                // OI-021: the handle values are set again once the bounds have moved (a reopened project's date or number
                                                                // bounds arrive after the values, and a value above the old `to` was clamped to it)
                                                                function syncHandles() {
                                                                    second.value = slicerBody.cfg.highValue
                                                                    first.value = slicerBody.cfg.lowValue
                                                                    second.value = slicerBody.cfg.highValue
                                                                }
                                                                onFromChanged: syncHandles()
                                                                onToChanged: syncHandles()
                                                                first.onPressedChanged: if (!first.pressed) mainWindow.studioController.slicer_range_from_slider(slicerBody.visualTitle, first.value, second.value)
                                                                second.onPressedChanged: if (!second.pressed) mainWindow.studioController.slicer_range_from_slider(slicerBody.visualTitle, first.value, second.value)
                                                            }
                                                        }
                                                        // keeps a closed Dropdown header (or the Between boxes) directly under the title instead of centred in the card
                                                        Item { Layout.fillHeight: true; visible: slicerBody.cfg.style === "between" || (slicerBody.cfg.style === "dropdown" && !slicerBody.dropdownOpen) }
                                                    }
                                                    
                                                    MouseArea {
                                                        anchors.fill: parent
                                                        propagateComposedEvents: true
                                                        onPressed: function(mouse) {
                                                            // We cannot swallow click if we want scrollbars/list items to work, 
                                                            // so let's just select
                                                            if (mouse.modifiers & Qt.ShiftModifier)
                                                                mainWindow.studioController.toggleVisualSelection(String(modelData.title))
                                                            else
                                                                mainWindow.studioController.selectVisual(String(modelData.title))
                                                            mouse.accepted = false
                                                        }
                                                    }
                                                }

                                                DragHandler {
                                                    target: parent
                                                    enabled: !reportVisualDelegate.resizing && mainWindow.activeHeaderMode === ""
                                                    onActiveChanged: {
                                                        if (!active) {
                                                            mainWindow.studioController.move_visual(String(modelData.id), Math.round(parent.x / 10) * 10, Math.round(parent.y / 10) * 10);
                                                        }
                                                    }
                                                }
                                                
                                                Rectangle {
                                                    objectName: "visualResizeHandle_" + String(modelData.id)
                                                    // Keep the selected resize target usable in scene space
                                                    // while the report page zoom changes.
                                                    width: Math.min(parent.width, 16 / Math.max(0.15, mainWindow.reportZoom))
                                                    height: Math.min(parent.height, 16 / Math.max(0.15, mainWindow.reportZoom))
                                                    anchors.right: parent.right
                                                    anchors.bottom: parent.bottom
                                                    color: "transparent"
                                                    visible: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1
                                                             && mainWindow.activeHeaderMode === ""

                                                    Canvas {
                                                        anchors.fill: parent
                                                        onPaint: {
                                                            var ctx = getContext("2d");
                                                            var zoom = Math.max(0.15, mainWindow.reportZoom);
                                                            var spacing = 5 / zoom;
                                                            ctx.strokeStyle = "#107c71";
                                                            ctx.lineWidth = 1 / zoom;
                                                            for (var mark = 0; mark < 3; mark++) {
                                                                var offset = mark * spacing;
                                                                ctx.beginPath();
                                                                ctx.moveTo(width - offset, 0);
                                                                ctx.lineTo(0, height - offset);
                                                                ctx.stroke();
                                                            }
                                                        }
                                                    }

                                                    MouseArea {
                                                        objectName: "visualResizeMouseArea_" + String(modelData.id)
                                                        anchors.fill: parent
                                                        cursorShape: Qt.SizeFDiagCursor
                                                        Accessible.name: "Resize visual"
                                                        property real startX
                                                        property real startY
                                                        property real startWidth
                                                        property real startHeight
                                                        property real dragWidth
                                                        property real dragHeight
                                                        function pointInVisual(mouseX, mouseY) {
                                                            return parent.parent.mapFromItem(parent, mouseX, mouseY)
                                                        }
                                                        onPressed: function(mouse) {
                                                            parent.parent.resizing = true
                                                            const point = pointInVisual(mouse.x, mouse.y)
                                                            startX = point.x
                                                            startY = point.y
                                                            startWidth = parent.parent.width
                                                            startHeight = parent.parent.height
                                                            dragWidth = startWidth
                                                            dragHeight = startHeight
                                                        }
                                                        onPositionChanged: function(mouse) {
                                                            if (pressed) {
                                                                const point = pointInVisual(mouse.x, mouse.y)
                                                                // Keep the interactive floor aligned with the controller and project schema.
                                                                let newWidth = Math.max(10, startWidth + (point.x - startX))
                                                                let newHeight = Math.max(10, startHeight + (point.y - startY))
                                                                dragWidth = newWidth
                                                                dragHeight = newHeight
                                                                parent.parent.width = newWidth
                                                                parent.parent.height = newHeight
                                                            }
                                                        }
                                                        onReleased: {
                                                            mainWindow.studioController.resize_visual(String(modelData.id), Math.round(dragWidth / 10) * 10, Math.round(dragHeight / 10) * 10);
                                                            parent.parent.resizing = false
                                                        }
                                                        onCanceled: parent.parent.resizing = false
                                                    }
                                                }

                                                Rectangle {
                                                    id: visualBusyOverlay
                                                    objectName: "visualBusyOverlay_" + String(modelData.id)
                                                    anchors.fill: parent
                                                    visible: mainWindow.studioController.reportBusy && (modelData.type !== "button" && modelData.type !== "navigator" && modelData.type !== "text_box" && modelData.type !== "image" && String(modelData.type) !== "shape" && String(modelData.type).indexOf("shape:") !== 0)
                                                    color: "#80FFFFFF"
                                                    radius: 4
                                                    z: 999

                                                    MouseArea {
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        preventStealing: true
                                                        onPressed: function(mouse) { mouse.accepted = true; }
                                                        onClicked: function(mouse) { mouse.accepted = true; }
                                                    }

                                                    ColumnLayout {
                                                        anchors.centerIn: parent
                                                        spacing: 6

                                                        BusyIndicator {
                                                            Layout.alignment: Qt.AlignHCenter
                                                            running: visualBusyOverlay.visible
                                                        }

                                                        Button {
                                                            Layout.alignment: Qt.AlignHCenter
                                                            objectName: "cancelReportEvaluationButton"
                                                            text: "Cancel"
                                                            onClicked: mainWindow.studioController.cancelReportEvaluation()
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }

                                }
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 0

                    DataView {
                        id: dataViewWorkspace
                        objectName: "dataViewWorkspace"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        appController: mainWindow.studioController
                        selectedFieldName: mainWindow.selectedFieldBinding
                        onSelectedColumnRequested: function(columnName) {
                            mainWindow.selectedFieldBinding = columnName
                            mainWindow.expandedMeasureName = ""
                        }
                    }

                    Rectangle {
                        Layout.preferredWidth: 210
                        Layout.minimumWidth: 190
                        Layout.fillHeight: true
                        color: "#ffffff"
                        border.color: "#d5d9dd"

                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 0

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 38
                                color: "#f8f9fa"
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 9
                                    Icon { name: "data"; color: "#107c71"; implicitWidth: 16; implicitHeight: 16 }
                                    Text { Layout.fillWidth: true; text: "Data fields"; color: "#344553"; font.pixelSize: 11; font.weight: Font.DemiBold }
                                }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#dce1e4" }

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.leftMargin: 8
                                Layout.rightMargin: 8
                                Layout.topMargin: 7
                                spacing: 5
                                Text {
                                    text: "Table"
                                    color: "#44525e"
                                    font.pixelSize: ThemeTokens.smallSize
                                }
                                ComboBox {
                                    id: dataPaneTableSelector
                                    objectName: "dataPaneTableSelector"
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 27
                                    model: mainWindow.studioController.tableCatalog.filter(function(table) {
                                        return Boolean(table.loaded) && Boolean(table.loadEnabled)
                                    })
                                    textRole: "displayName"
                                    valueRole: "sourceId"
                                    currentIndex: {
                                        const tables = mainWindow.studioController.tableCatalog.filter(function(table) {
                                            return Boolean(table.loaded) && Boolean(table.loadEnabled)
                                        })
                                        return tables.findIndex(function(table) {
                                            return String(table.sourceId) === String(mainWindow.studioController.activeTableId)
                                        })
                                    }
                                    enabled: count > 1
                                    Accessible.name: "Select loaded table for data fields"
                                    Accessible.description: "Choose which loaded model table appears in the fields list."
                                    indicator: FilterChevron { }
                                    background: Rectangle {
                                        radius: 3
                                        color: dataPaneTableSelector.enabled ? "#ffffff" : "#f3f5f6"
                                        border.color: dataPaneTableSelector.activeFocus ? "#6b91aa" : "#cfd7dd"
                                    }
                                    contentItem: Text {
                                        leftPadding: 7
                                        rightPadding: dataPaneTableSelector.indicator.width + 4
                                        text: dataPaneTableSelector.displayText || "No loaded tables"
                                        color: dataPaneTableSelector.enabled ? "#40515e" : "#7b878f"
                                        font.pixelSize: ThemeTokens.smallSize
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    delegate: ItemDelegate {
                                        required property string displayName
                                        width: dataPaneTableSelector.width
                                        text: displayName
                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                        contentItem: Text {
                                            text: displayName
                                            color: "#40515e"
                                            font.pixelSize: ThemeTokens.smallSize
                                            elide: Text.ElideRight
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                    }
                                    onActivated: function(index) {
                                        const selected = model[index]
                                        if (selected && String(selected.sourceId) !== String(mainWindow.studioController.activeTableId))
                                            mainWindow.studioController.focusTable(String(selected.sourceId))
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.leftMargin: 10
                                Layout.rightMargin: 10
                                Layout.topMargin: 8
                                text: mainWindow.studioController.sourceLoaded ? "Linked data · " + mainWindow.studioController.sourceName : "No linked data source"
                                color: mainWindow.studioController.sourceLoaded ? "#4f5f6b" : "#5f6b74"
                                font.pixelSize: ThemeTokens.smallSize
                                elide: Text.ElideRight
                                Accessible.name: text
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.leftMargin: 10
                                Layout.rightMargin: 10
                                Layout.topMargin: 4
                                Layout.bottomMargin: 7
                                text: mainWindow.studioController.sourceLoaded
                                      ? mainWindow.studioController.rowCount + " rows · " + mainWindow.studioController.columnCount + " source fields"
                                      : "Browse fields from the linked data file. Saved table metadata is in Model view."
                                color: "#495156"
                                font.pixelSize: ThemeTokens.smallSize
                                wrapMode: Text.Wrap
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.leftMargin: 10
                                Layout.rightMargin: 10
                                Layout.bottomMargin: 5
                                text: "Select a field to inspect its column profile or DAX."
                                color: "#485157"
                                font.pixelSize: ThemeTokens.smallSize
                                wrapMode: Text.Wrap
                            }
                            TextField {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 25
                                Layout.leftMargin: 8
                                Layout.rightMargin: 8
                                Layout.bottomMargin: 6
                                text: mainWindow.fieldSearchQuery
                                objectName: "dataPaneSearchFields"
                                placeholderText: "Search fields"
                                enabled: mainWindow.studioController.sourceLoaded
                                font.pixelSize: ThemeTokens.smallSize
                                color: "#40515e"
                                onTextChanged: {
                                    if (mainWindow.fieldSearchQuery !== text)
                                        mainWindow.fieldSearchQuery = text
                                    mainWindow.studioController.setFieldQuery(text)
                                }
                                Accessible.name: "Search source fields"
                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: "#cfd7dd" }
                            }
                            ListView {
                                id: dataFieldsList
                                objectName: "dataFieldsList"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                model: mainWindow.studioController.fieldTreeFlatNodes
                                clip: true
                                spacing: 2
                                delegate: ColumnLayout {
                                    id: dataNodeDelegate
                                    required property var modelData
                                    width: ListView.view.width
                                    spacing: 2
                                    readonly property var node: modelData
                                    readonly property bool isTableNode: Boolean(node.isTable)
                                    readonly property string tableId: String(node.tableId || "")
                                    readonly property string tableName: String(node.tableName || "")
                                    readonly property bool tableExpanded: Boolean(node.expanded)

                                    readonly property string bindingName: isTableNode ? "" : String(node.binding || "")
                                    readonly property string displayName: isTableNode ? "" : String(node.displayLabel || node.label || "")
                                    readonly property string daxName: isTableNode ? "" : String(node.daxName || "")
                                    readonly property bool daxExpanded: daxName !== "" && mainWindow.expandedMeasureName === daxName

                                    // Table Header Row
                                    Rectangle {
                                        visible: dataNodeDelegate.isTableNode
                                        objectName: dataNodeDelegate.isTableNode ? "fieldTable_" + dataNodeDelegate.tableName : ""
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: dataNodeDelegate.isTableNode ? 28 : 0
                                        radius: 4
                                        color: dataTableMouseArea.containsMouse ? "#f2f6f7" : "transparent"

                                        TapHandler {
                                            acceptedButtons: Qt.RightButton
                                            onTapped: {
                                                tableContextMenu.tableId = dataNodeDelegate.tableId
                                                tableContextMenu.tableName = dataNodeDelegate.tableName
                                                tableContextMenu.popup()
                                            }
                                        }

                                        MouseArea {
                                            id: dataTableMouseArea
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            acceptedButtons: Qt.LeftButton
                                            onClicked: mainWindow.studioController.setTableExpanded(dataNodeDelegate.tableId, !dataNodeDelegate.tableExpanded)
                                        }

                                        RowLayout {
                                            anchors.fill: parent
                                            anchors.leftMargin: 4
                                            anchors.rightMargin: 4
                                            spacing: 6

                                            Text {
                                                text: dataNodeDelegate.tableExpanded ? "▾" : "▸"
                                                font.pixelSize: 11
                                                color: "#465259"
                                            }

                                            Icon {
                                                name: "table"
                                                implicitWidth: 16
                                                implicitHeight: 16
                                                color: "#107c71"
                                            }

                                            Text {
                                                Layout.fillWidth: true
                                                text: dataNodeDelegate.tableName
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                                color: "#25333d"
                                                elide: Text.ElideRight
                                            }
                                        }
                                    }

                                    // Field Row
                                    RowLayout {
                                        visible: !dataNodeDelegate.isTableNode
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 18
                                        spacing: 4

                                        CheckBox {
                                            visible: !dataNodeDelegate.isTableNode
                                            objectName: !dataNodeDelegate.isTableNode ? (String(dataNodeDelegate.bindingName).indexOf("__dax_measure__:") === 0 ? "fieldCheck_" + dataNodeDelegate.bindingName : "fieldCheck_" + dataNodeDelegate.tableId + "_" + dataNodeDelegate.bindingName) : ""
                                            checked: Boolean(dataNodeDelegate.node.inVisual)
                                            enabled: Boolean(mainWindow.studioController.selectedVisual)
                                            // OI-749: the Report view's 14 px box; the default indicator drew a grey 28 px square here
                                            implicitWidth: 16
                                            implicitHeight: 28
                                            padding: 0
                                            spacing: 0
                                            indicator: Rectangle {
                                                x: (parent.width - width) / 2
                                                y: (parent.height - height) / 2
                                                width: 14
                                                height: 14
                                                radius: 3
                                                color: !parent.enabled ? "#eef1f3"
                                                       : (parent.down ? (parent.checked ? "#0b5a52" : "#d4ebe7")
                                                       : (parent.checked ? "#107c71" : "#ffffff"))
                                                border.width: parent.visualFocus ? 2 : 1
                                                border.color: parent.visualFocus ? "#0078d4"
                                                              : (!parent.enabled ? "#c4ccd2"
                                                              : (parent.checked || parent.hovered ? "#107c71" : "#8a9aa5"))
                                                Text {
                                                    visible: parent.parent.checked
                                                    anchors.centerIn: parent
                                                    text: "✓"
                                                    color: parent.parent.enabled ? "#ffffff" : "#8a9aa5"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    font.weight: Font.Bold
                                                }
                                            }
                                            onToggled: mainWindow.studioController.toggleFieldInVisual(dataNodeDelegate.tableId, dataNodeDelegate.bindingName, checked)
                                        }

                                        Button {
                                            visible: !dataNodeDelegate.isTableNode
                                            objectName: !dataNodeDelegate.isTableNode ? (dataNodeDelegate.tableId === String(mainWindow.studioController.activeTableId) || String(dataNodeDelegate.bindingName).indexOf("__dax_measure__:") === 0 ? "dataFieldSelect_" + dataNodeDelegate.bindingName : "dataFieldSelect_" + dataNodeDelegate.tableId + "_" + dataNodeDelegate.bindingName) : ""
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 28
                                            hoverEnabled: true
                                            focusPolicy: Qt.StrongFocus
                                            Accessible.name: "Select " + dataNodeDelegate.displayName
                                            TapHandler {
                                                acceptedButtons: Qt.RightButton
                                                onTapped: function(eventPoint) {
                                                    mainWindow.selectedFieldBinding = dataNodeDelegate.bindingName
                                                    fieldContextMenu.fieldTableId = dataNodeDelegate.tableId
                                                    fieldContextMenu.fieldName = mainWindow.measureNameForBinding(dataNodeDelegate.bindingName) || dataNodeDelegate.bindingName
                                                    fieldContextMenu.binding = dataNodeDelegate.bindingName
                                                    mainWindow.popupAtPointer(fieldContextMenu, eventPoint.scenePosition)  // OI-167
                                                }
                                            }
                                            Accessible.description: dataNodeDelegate.daxName !== ""
                                                    ? "Select this measure to inspect its saved DAX expression."
                                                    : "Select this field to inspect its column profile and type."
                                            background: Rectangle {
                                                radius: 4
                                                color: mainWindow.selectedFieldBinding === dataNodeDelegate.bindingName ? "#e7f2ee"
                                                       : (parent.hovered ? "#f2f6f7" : "transparent")
                                                border.color: mainWindow.selectedFieldBinding === dataNodeDelegate.bindingName ? "#c6dfd5"
                                                              : (parent.activeFocus ? "#0078d4" : "transparent")
                                                border.width: mainWindow.selectedFieldBinding === dataNodeDelegate.bindingName || parent.activeFocus ? 1 : 0
                                            }
                                            contentItem: RowLayout {
                                                spacing: 6
                                                FieldIcon {
                                                    kind: String(dataNodeDelegate.node.dataType || mainWindow.fieldDataType(dataNodeDelegate.bindingName))
                                                    Layout.preferredWidth: 22
                                                    Layout.preferredHeight: 20
                                                }
                                                Text {
                                                    id: dataFieldNameText
                                                    objectName: "dataFieldName_" + dataNodeDelegate.bindingName
                                                    Layout.fillWidth: true
                                                    // Measure rows show the measure's own name; other rows keep the base label.
                                                    text: dataNodeDelegate.daxName !== "" ? dataNodeDelegate.daxName : dataNodeDelegate.displayName
                                                    color: "#344553"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    // Right elision here: middle elision made names that differ only in the
                                                    // middle (LY / PY) read the same in this view.
                                                    elide: Text.ElideRight
                                                    HoverHandler { id: dataFieldNameHover }
                                                    ToolTip.visible: dataFieldNameHover.hovered && dataFieldNameText.truncated
                                                    ToolTip.text: dataFieldNameText.text
                                                }
                                            }
                                            onClicked: {
                                                mainWindow.selectedFieldBinding = dataNodeDelegate.bindingName
                                                mainWindow.expandedMeasureName = dataNodeDelegate.daxExpanded ? "" : dataNodeDelegate.daxName
                                            }
                                        }
                                    }

                                    Rectangle {
                                        visible: !dataNodeDelegate.isTableNode && dataNodeDelegate.daxExpanded
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 27
                                        Layout.rightMargin: 4
                                        implicitHeight: Math.min(112, daxExpressionText.implicitHeight + 12)
                                        radius: 4
                                        color: "#f6f8fa"
                                        border.color: "#e1e6e9"
                                        Text {
                                            id: daxExpressionText
                                            anchors.fill: parent
                                            anchors.margins: 6
                                            text: mainWindow.measureExpressionForBinding(dataNodeDelegate.bindingName)
                                            color: "#334b5d"
                                            font.family: "monospace"
                                            font.pixelSize: ThemeTokens.smallSize
                                            wrapMode: Text.WrapAnywhere
                                            maximumLineCount: 6
                                            elide: Text.ElideRight
                                            Accessible.name: "DAX expression for " + dataNodeDelegate.daxName
                                        }
                                    }
                                    Button {
                                        visible: !dataNodeDelegate.isTableNode && dataNodeDelegate.daxExpanded
                                        Layout.alignment: Qt.AlignRight
                                        Layout.rightMargin: 4
                                        Layout.preferredHeight: 23
                                        objectName: "dataNodeEditDax_" + dataNodeDelegate.daxName
                                        text: "Edit DAX"
                                        Accessible.name: "Edit DAX measure " + dataNodeDelegate.daxName
                                        onClicked: mainWindow.studioController.formulaBar.beginEditMeasure(dataNodeDelegate.daxName)
                                    }
                                }
                                Text {
                                    anchors.centerIn: parent
                                    width: parent.width - 20
                                    visible: mainWindow.studioController.fieldTreeFlatNodes.length === 0
                                    text: mainWindow.studioController.sourceLoaded ? "No matching fields." : "Import a CSV, Excel, JSON, XML, or Parquet file to browse its source fields."
                                    color: "#495157"
                                    font.pixelSize: ThemeTokens.smallSize
                                    wrapMode: Text.Wrap
                                    horizontalAlignment: Text.AlignHCenter
                                }
                                Button {
                                    objectName: "reportFieldsImportButton"
                                    visible: !mainWindow.studioController.sourceLoaded
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    anchors.top: parent.verticalCenter
                                    anchors.topMargin: 24
                                    text: "Import data"
                                    Accessible.name: "Import data from Data fields pane"
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Choose a supported CSV, Excel, JSON, XML, or Parquet file to browse its source fields."
                                    background: Rectangle { radius: 3; color: parent.hovered ? "#e7f1f8" : "#f4f8fb"; border.color: "#cbdde9" }
                                    contentItem: Text { text: parent.text; color: "#2c546e"; font.pixelSize: ThemeTokens.smallSize; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                    onClicked: mainWindow.runCommand("data.importFile")
                                }
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 0
                    ModelView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        appController: mainWindow.studioController
                        onImportRequested: mainWindow.runCommand("data.importFile")
                        onDataViewRequested: function(sourceId) {
                            if (mainWindow.studioController.selectTable(sourceId))
                                mainWindow.navigateToView("Data")
                        }
                    }
                    Rectangle {
                        Layout.preferredWidth: 210
                        Layout.fillHeight: true
                        color: "#ffffff"
                        border.color: "#d5d9dd"
                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 0
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 38
                                color: "#f8f9fa"
                                Text { anchors.verticalCenter: parent.verticalCenter; anchors.left: parent.left; anchors.leftMargin: 12; text: "Properties"; color: "#344553"; font.pixelSize: 11; font.weight: Font.DemiBold }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#dce1e4" }
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.margins: 12
                                spacing: 10
                                Text { text: "Model"; color: "#3a4c59"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                Text { Layout.fillWidth: true; text: "Data source"; color: "#475158"; font.pixelSize: ThemeTokens.smallSize }
                                TextField {
                                    objectName: "modelDataSourceField"
                                    Layout.fillWidth: true
                                    text: mainWindow.studioController.sourceLoaded ? mainWindow.studioController.sourceName : "No data source"
                                    readOnly: true
                                    font.pixelSize: ThemeTokens.smallSize
                                    color: "#475258"
                                    background: Rectangle { radius: 3; color: "#f7f8f9"; border.color: "#d6dce0" }
                                }
                                Text { text: "Tables"; color: "#475158"; font.pixelSize: ThemeTokens.smallSize }
                                Text { text: String(mainWindow.studioController.modelTables.length); color: "#334653"; font.pixelSize: 11 }
                                Text { text: "Relationships"; color: "#475158"; font.pixelSize: ThemeTokens.smallSize }
                                Text { text: String(mainWindow.studioController.modelRelationships.length); color: "#334653"; font.pixelSize: 11 }
                                Item { Layout.fillHeight: true }
                                Text { Layout.fillWidth: true; text: "Use Modeling to manage relationships and calculated columns. Open a table card to inspect its rows."; color: "#4b5156"; font.pixelSize: ThemeTokens.smallSize; wrapMode: Text.Wrap }
                            }
                        }
                    }
                    Rectangle {
                        Layout.preferredWidth: 220
                        Layout.fillHeight: true
                        color: "#ffffff"
                        border.color: "#d5d9dd"
                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 0
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 38
                                color: "#f8f9fa"
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 10
                                    Icon { name: "data"; color: "#64798a"; implicitWidth: 16; implicitHeight: 16 }
                                    Text { Layout.fillWidth: true; text: "Data"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                    Text { text: String(mainWindow.studioController.modelTables.length); color: ThemeTokens.text; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#dce1e4" }
                            ListView {
                                objectName: "modelDataTableList"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                model: (mainWindow.studioController.tableCatalog || []).filter(function(table) {
                                    return Boolean(table.loadEnabled)
                                })
                                clip: true
                                delegate: ColumnLayout {
                                    id: modelDataEntry
                                    required property var modelData
                                    objectName: "modelDataTableEntry"
                                    property string tableSourceId: String(modelData.sourceId)
                                    width: ListView.view.width
                                    spacing: 0
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 31
                                        Layout.leftMargin: 8
                                        Icon { name: "table"; color: "#637c8e"; implicitWidth: 15; implicitHeight: 15 }
                                        Text {
                                            objectName: "modelDataTableName"
                                            Layout.fillWidth: true
                                            text: String(modelData.name)
                                            color: "#3f505d"
                                            font.pixelSize: ThemeTokens.smallSize
                                            elide: Text.ElideRight
                                        }
                                    }
                                    Text {
                                        objectName: "modelDataTableUnavailable"
                                        visible: !Boolean(modelData.loaded)
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: visible ? 20 : 0
                                        Layout.leftMargin: 26
                                        text: "Source unavailable"
                                        color: "#6f4800"
                                        font.pixelSize: ThemeTokens.smallSize
                                        Accessible.name: "Source unavailable for " + String(modelData.name)
                                    }
                                    Repeater {
                                        model: Boolean(modelData.loaded) ? modelData.headers : []
                                        delegate: RowLayout {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 24
                                            Layout.leftMargin: 26
                                            FieldIcon {  // UX2.7 (UI-028): the same type icons as the Report view
                                                objectName: "modelDataTableFieldIcon"
                                                kind: String((modelDataEntry.modelData.columnTypes || ({}))[String(modelData)] || "text")
                                                Layout.preferredWidth: 20
                                                Layout.preferredHeight: 18
                                            }
                                            Text {
                                                objectName: "modelDataTableField"
                                                Layout.fillWidth: true
                                                text: String(modelData)
                                                color: "#465259"
                                                font.pixelSize: ThemeTokens.smallSize
                                                elide: Text.ElideRight
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            }

            Rectangle {
                id: reportDock
                visible: mainWindow.studioController.currentView === "Report" && mainWindow.inspectorVisible
                Layout.preferredWidth: visible ? ((mainWindow.sidePaneVisible ? 200 : 0)
                                                  + (mainWindow.filtersExpanded ? 176 : 32)
                                                  + (mainWindow.visualizationsVisible ? 172 : 24)
                                                  + (mainWindow.dataPaneExpanded ? 160 : 33)) : 0
                Layout.fillHeight: true
                color: "#ffffff"
                border.color: "#d4d9dd"
                RowLayout {
                    anchors.fill: parent
                    spacing: 0
                    // UX9.2 B3 (OI-113): Selection and Bookmarks share ONE pane column (200 px) with two tabs, so opening both leaves the canvas
                    // as wide as opening one
                    Item {
                        objectName: "sidePaneColumn"
                        visible: mainWindow.sidePaneVisible
                        Layout.preferredWidth: mainWindow.sidePaneVisible ? 200 : 0
                        Layout.fillHeight: true
                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 0
                            RowLayout {
                                objectName: "sidePaneTabs"
                                visible: mainWindow.openSidePanes.length > 1
                                Layout.fillWidth: true
                                Layout.fillHeight: false
                                Layout.preferredHeight: visible ? 26 : 0
                                Layout.maximumHeight: visible ? 26 : 0
                                spacing: 0
                                Repeater {
                                    model: [{ "key": "bookmarks", "label": "Bookmarks" }, { "key": "selection", "label": "Selection" },
                                            { "key": "sync", "label": "Sync" }].filter(function (tab) { return mainWindow.openSidePanes.indexOf(tab.key) >= 0 })
                                    delegate: Button {
                                        required property var modelData
                                        objectName: "sidePaneTab_" + modelData.key
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 26
                                        text: modelData.label
                                        checkable: false
                                        onClicked: mainWindow.sidePaneTab = modelData.key
                                        background: Rectangle {
                                            color: mainWindow.shownSidePane === modelData.key ? "#ffffff" : "#eef3f6"
                                            border.color: "#e0e3e6"
                                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 2; color: mainWindow.shownSidePane === modelData.key ? "#118dff" : "transparent" }
                                        }
                                        contentItem: Text {
                                            text: parent.text; color: "#354755"; font.pixelSize: ThemeTokens.smallSize
                                            font.weight: mainWindow.shownSidePane === modelData.key ? Font.DemiBold : Font.Normal
                                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                        }
                                    }
                                }
                            }
                            Item {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                    // UX9.6: Sync slicers pane (View > Sync slicers): for the selected slicer, a Sync and a Visible tick per page
                                    Item {
                                        id: syncPaneRoot
                                        objectName: "syncSlicersPane"
                                        visible: mainWindow.shownSidePane === "sync"
                                        anchors.fill: parent
                                        readonly property var info: mainWindow.studioController.syncSlicersPane
                                        Rectangle {
                                            anchors.fill: parent
                                            color: "#ffffff"
                                            border.color: "#e0e3e6"
                                            ColumnLayout {
                                                anchors.fill: parent
                                                spacing: 0
                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 29
                                                    Layout.leftMargin: 7
                                                    Icon { name: "refresh"; color: "#61798b"; implicitWidth: 14; implicitHeight: 14 }
                                                    Text { Layout.fillWidth: true; text: "Sync slicers"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                                    ToolButton {
                                                        objectName: "closeSyncPaneButton"
                                                        onClicked: mainWindow.syncPaneVisible = false
                                                        Accessible.name: "Close Sync slicers pane"
                                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                                        contentItem: Icon { name: "close"; color: "#45515a"; implicitWidth: 14; implicitHeight: 14 }
                                                    }
                                                }
                                                Text {
                                                    objectName: "syncSlicerTitle"
                                                    Layout.fillWidth: true
                                                    Layout.leftMargin: 8
                                                    Layout.rightMargin: 8
                                                    Layout.bottomMargin: 4
                                                    wrapMode: Text.WordWrap
                                                    text: String(syncPaneRoot.info.title) === "" ? "Select a slicer on the page to sync it." : String(syncPaneRoot.info.title)
                                                    color: String(syncPaneRoot.info.title) === "" ? "#7b8893" : "#2f3d49"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    font.weight: String(syncPaneRoot.info.title) === "" ? Font.Normal : Font.DemiBold
                                                }
                                                RowLayout {
                                                    visible: String(syncPaneRoot.info.title) !== ""
                                                    Layout.fillWidth: true
                                                    Layout.leftMargin: 8
                                                    Layout.rightMargin: 4
                                                    Layout.preferredHeight: visible ? 20 : 0
                                                    Text { Layout.fillWidth: true; text: "Page"; color: "#475158"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                                    Text { Layout.preferredWidth: 44; text: "Sync"; horizontalAlignment: Text.AlignHCenter; color: "#475158"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                                    Text { Layout.preferredWidth: 48; text: "Visible"; horizontalAlignment: Text.AlignHCenter; color: "#475158"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                                }
                                                ListView {
                                                    id: syncRowList
                                                    objectName: "syncRowList"
                                                    Layout.fillWidth: true
                                                    Layout.fillHeight: true
                                                    clip: true
                                                    spacing: 1
                                                    model: syncPaneRoot.info.rows
                                                    delegate: Rectangle {
                                                        id: syncRow
                                                        required property var modelData
                                                        objectName: "syncRow_" + String(modelData.pageId)
                                                        width: syncRowList.width
                                                        height: 32
                                                        color: modelData.own ? "#eef6fc" : "#ffffff"
                                                        RowLayout {
                                                            anchors.fill: parent
                                                            anchors.leftMargin: 8
                                                            anchors.rightMargin: 4
                                                            spacing: 0
                                                            Text {
                                                                objectName: "syncPageName_" + String(syncRow.modelData.pageId)
                                                                Layout.fillWidth: true
                                                                text: String(syncRow.modelData.pageName)
                                                                elide: Text.ElideRight
                                                                color: "#2f3d49"; font.pixelSize: ThemeTokens.smallSize
                                                                font.weight: syncRow.modelData.own ? Font.DemiBold : Font.Normal
                                                            }
                                                            CheckBox {
                                                                objectName: "syncTick_" + String(syncRow.modelData.pageId)
                                                                Layout.preferredWidth: 44
                                                                enabled: !syncRow.modelData.own
                                                                checked: Boolean(syncRow.modelData.sync)
                                                                Accessible.name: "Sync " + String(syncRow.modelData.pageName)
                                                                onToggled: if (!mainWindow.studioController.setSlicerSync(String(syncPaneRoot.info.title), String(syncRow.modelData.pageId), checked)) checked = !checked
                                                            }
                                                            CheckBox {
                                                                objectName: "syncVisibleTick_" + String(syncRow.modelData.pageId)
                                                                Layout.preferredWidth: 48
                                                                enabled: !syncRow.modelData.own
                                                                checked: Boolean(syncRow.modelData.visible)
                                                                Accessible.name: "Show on " + String(syncRow.modelData.pageName)
                                                                onToggled: if (!mainWindow.studioController.setSlicerVisibleOn(String(syncPaneRoot.info.title), String(syncRow.modelData.pageId), checked)) checked = !checked
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // UX8.6: Selection pane (View > Selection): the page's visuals, topmost first, an eye each
                                    Item {
                                        objectName: "selectionPane"
                                        visible: mainWindow.shownSidePane === "selection"
                                        anchors.fill: parent
                                        Rectangle {
                                            anchors.fill: parent
                                            color: "#ffffff"
                                            border.color: "#e0e3e6"
                                            ColumnLayout {
                                                anchors.fill: parent
                                                spacing: 0
                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 29
                                                    Layout.leftMargin: 7
                                                    Icon { name: "visual"; color: "#61798b"; implicitWidth: 14; implicitHeight: 14 }
                                                    Text { Layout.fillWidth: true; text: "Selection"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                                    ToolButton {
                                                        objectName: "closeSelectionPaneButton"
                                                        onClicked: mainWindow.selectionPaneVisible = false
                                                        Accessible.name: "Close Selection pane"
                                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                                        contentItem: Icon { name: "close"; color: "#45515a"; implicitWidth: 14; implicitHeight: 14 }
                                                    }
                                                }
                                                Text {
                                                    Layout.leftMargin: 8
                                                    Layout.bottomMargin: 4
                                                    text: "Layer order"
                                                    color: "#475158"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold
                                                }
                                                ListView {
                                                    id: selectionList
                                                    objectName: "selectionList"
                                                    Layout.fillWidth: true
                                                    Layout.fillHeight: true
                                                    clip: true
                                                    spacing: 1
                                                    model: (mainWindow.studioController.activeVisualObjects || []).slice().reverse()
                                                    delegate: Rectangle {
                                                        id: selectionRow
                                                        objectName: "selectionRow_" + String(modelData.id)
                                                        width: selectionList.width
                                                        height: 30
                                                        readonly property bool isHidden: Boolean(modelData.hidden)
                                                        readonly property bool isSelected: mainWindow.studioController.selectedVisualIds.indexOf(String(modelData.id)) !== -1
                                                        color: isSelected ? "#e5f1f8" : (rowArea.containsMouse ? "#f4f6f8" : "#ffffff")
                                                        MouseArea {
                                                            id: rowArea
                                                            anchors.fill: parent
                                                            hoverEnabled: true
                                                            enabled: !selectionRow.isHidden
                                                            onClicked: mainWindow.studioController.selectVisual(String(modelData.title))
                                                        }
                                                        RowLayout {
                                                            anchors.fill: parent
                                                            anchors.leftMargin: 8
                                                            anchors.rightMargin: 4
                                                            spacing: 6
                                                            ColumnLayout {
                                                                Layout.fillWidth: true
                                                                spacing: 0
                                                                Text {
                                                                    objectName: "selectionTitle_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    text: String(modelData.title)
                                                                    elide: Text.ElideRight
                                                                    color: selectionRow.isHidden ? "#8a96a0" : "#2f3d49"
                                                                    font.pixelSize: ThemeTokens.smallSize
                                                                    font.italic: selectionRow.isHidden
                                                                }
                                                                Text {
                                                                    Layout.fillWidth: true
                                                                    text: String(modelData.type)
                                                                    elide: Text.ElideRight
                                                                    color: "#7b8893"
                                                                    font.pixelSize: 11
                                                                }
                                                            }
                                                            ToolButton {
                                                                id: eyeButton
                                                                objectName: "selectionEye_" + String(modelData.id)
                                                                Layout.preferredWidth: 26
                                                                Layout.preferredHeight: 26
                                                                padding: 0
                                                                Accessible.name: (selectionRow.isHidden ? "Show " : "Hide ") + String(modelData.title)
                                                                ToolTip.visible: hovered
                                                                ToolTip.text: selectionRow.isHidden ? "Show this visual" : "Hide this visual"
                                                                onClicked: mainWindow.studioController.setVisualHidden(String(modelData.id), !selectionRow.isHidden)
                                                                background: Rectangle { color: eyeButton.hovered ? "#e8edf1" : "transparent"; radius: 3 }
                                                                contentItem: Item {
                                                                    Icon {
                                                                        anchors.centerIn: parent
                                                                        name: "eye"
                                                                        color: selectionRow.isHidden ? "#aab4bc" : "#45515a"
                                                                        implicitWidth: 16; implicitHeight: 16
                                                                    }
                                                                    Rectangle {
                                                                        visible: selectionRow.isHidden
                                                                        anchors.centerIn: parent
                                                                        width: 20; height: 2; rotation: -40
                                                                        color: "#7b8893"
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                    Text {
                                                        anchors.centerIn: parent
                                                        visible: selectionList.count === 0
                                                        text: "This page has no visuals."
                                                        color: "#7b8893"; font.pixelSize: ThemeTokens.smallSize
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // UX8.6: Bookmarks pane (View > Bookmarks): Add, click to apply, Update, Rename, Delete
                                    Item {
                                        objectName: "bookmarksPane"
                                        visible: mainWindow.shownSidePane === "bookmarks"
                                        anchors.fill: parent
                                        Rectangle {
                                            anchors.fill: parent
                                            color: "#ffffff"
                                            border.color: "#e0e3e6"
                                            ColumnLayout {
                                                anchors.fill: parent
                                                spacing: 0
                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 29
                                                    Layout.leftMargin: 7
                                                    Icon { name: "bookmark"; color: "#61798b"; implicitWidth: 14; implicitHeight: 14 }
                                                    Text { Layout.fillWidth: true; text: "Bookmarks"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                                    ToolButton {
                                                        objectName: "closeBookmarksPaneButton"
                                                        onClicked: mainWindow.bookmarksPaneVisible = false
                                                        Accessible.name: "Close Bookmarks pane"
                                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                                        contentItem: Icon { name: "close"; color: "#45515a"; implicitWidth: 14; implicitHeight: 14 }
                                                    }
                                                }
                                                Button {
                                                    objectName: "bookmarkAddButton"
                                                    Layout.fillWidth: true
                                                    Layout.leftMargin: 8
                                                    Layout.rightMargin: 8
                                                    Layout.preferredHeight: 28
                                                    text: "Add"
                                                    Accessible.name: "Add bookmark"
                                                    onClicked: mainWindow.studioController.addBookmark()
                                                }
                                                Item { Layout.preferredHeight: 6 }
                                                ListView {
                                                    id: bookmarkList
                                                    objectName: "bookmarkList"
                                                    Layout.fillWidth: true
                                                    Layout.fillHeight: true
                                                    clip: true
                                                    spacing: 2
                                                    model: mainWindow.studioController.bookmarks
                                                    delegate: Rectangle {
                                                        id: bookmarkRow
                                                        objectName: "bookmarkRow_" + String(modelData.id)
                                                        width: bookmarkList.width
                                                        height: renaming ? 62 : 58
                                                        property bool renaming: false
                                                        color: rowMouse.containsMouse ? "#f4f6f8" : "#ffffff"
                                                        border.color: "#e6eaed"
                                                        MouseArea {
                                                            id: rowMouse
                                                            anchors.fill: parent
                                                            hoverEnabled: true
                                                            enabled: !bookmarkRow.renaming
                                                            onClicked: mainWindow.studioController.applyBookmark(String(modelData.id))
                                                        }
                                                        ColumnLayout {
                                                            anchors.fill: parent
                                                            anchors.margins: 6
                                                            spacing: 2
                                                            Text {
                                                                objectName: "bookmarkName_" + String(modelData.id)
                                                                visible: !bookmarkRow.renaming
                                                                Layout.fillWidth: true
                                                                text: String(modelData.name)
                                                                elide: Text.ElideRight
                                                                color: "#2f3d49"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold
                                                            }
                                                            TextField {
                                                                id: renameField
                                                                objectName: "bookmarkRenameField_" + String(modelData.id)
                                                                visible: bookmarkRow.renaming
                                                                Layout.fillWidth: true
                                                                Layout.preferredHeight: 24
                                                                text: String(modelData.name)
                                                                font.pixelSize: ThemeTokens.smallSize
                                                                onAccepted: {
                                                                    mainWindow.studioController.renameBookmark(String(modelData.id), text)
                                                                    bookmarkRow.renaming = false
                                                                }
                                                                Keys.onEscapePressed: bookmarkRow.renaming = false
                                                                onVisibleChanged: if (visible) { forceActiveFocus(); selectAll() }
                                                            }
                                                            Text {
                                                                Layout.fillWidth: true
                                                                text: modelData.pageGone ? "Page deleted" : String(modelData.pageName)
                                                                elide: Text.ElideRight
                                                                color: "#7b8893"; font.pixelSize: 11
                                                            }
                                                            RowLayout {
                                                                Layout.fillWidth: true
                                                                spacing: 4
                                                                Button {
                                                                    objectName: "bookmarkUpdate_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredWidth: 0
                                                                    Layout.preferredHeight: 20
                                                                    text: "Update"
                                                                    font.pixelSize: 11
                                                                    padding: 2
                                                                    onClicked: mainWindow.studioController.updateBookmark(String(modelData.id))
                                                                }
                                                                Button {
                                                                    objectName: "bookmarkRename_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredWidth: 0
                                                                    Layout.preferredHeight: 20
                                                                    text: "Rename"
                                                                    font.pixelSize: 11
                                                                    padding: 2
                                                                    onClicked: bookmarkRow.renaming = true
                                                                }
                                                                Button {
                                                                    objectName: "bookmarkDelete_" + String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredWidth: 0
                                                                    Layout.preferredHeight: 20
                                                                    text: "Delete"
                                                                    font.pixelSize: 11
                                                                    padding: 2
                                                                    onClicked: mainWindow.studioController.deleteBookmark(String(modelData.id))
                                                                }
                                                            }
                                                        }
                                                    }
                                                    Text {
                                                        anchors.centerIn: parent
                                                        width: parent.width - 20
                                                        horizontalAlignment: Text.AlignHCenter
                                                        wrapMode: Text.Wrap
                                                        visible: bookmarkList.count === 0
                                                        text: "No bookmarks yet. Add one to save this page's view."
                                                        color: "#7b8893"; font.pixelSize: ThemeTokens.smallSize
                                                    }
                                                }
                                            }
                                        }
                                    }
                            }
                        }
                    }

                    Item {
                        Layout.preferredWidth: mainWindow.filtersExpanded ? 176 : 32
                        Layout.fillHeight: true
                        objectName: "reportFiltersPane"
                        Rectangle {
                            anchors.fill: parent
                            color: mainWindow.filtersExpanded ? "#ffffff" : "#f8f9fa"
                            border.color: "#e0e3e6"
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 0
                                RowLayout {
                                    visible: mainWindow.filtersExpanded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 29
                                    Layout.leftMargin: 7
                                    Icon { name: "filter"; color: "#61798b"; implicitWidth: 14; implicitHeight: 14 }
                                    Text { Layout.fillWidth: true; text: "Filters"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                    ToolButton {
                                        objectName: "collapseReportFiltersPaneButton"
                                        onClicked: mainWindow.filtersExpanded = false
                                        Accessible.name: "Collapse Filters pane"
                                        ToolTip.visible: hovered
                                        ToolTip.text: "Collapse Filters pane"
                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                        contentItem: Icon { name: "collapseLeft"; color: "#45515a"; implicitWidth: 14; implicitHeight: 14 }
                                    }
                                }
                                ColumnLayout {
                                    visible: mainWindow.filtersExpanded
                                    Layout.fillWidth: true
                                    Layout.margins: 8
                                    spacing: 7
                                    Text { text: "Report filters"; color: "#475158"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                    Rectangle {
                                        objectName: "reportRegionFilterCard"
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 66
                                        visible: mainWindow.studioController.regions.length > 1
                                        color: "#ffffff"
                                        border.color: "#d9dfe3"
                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.margins: 8
                                            spacing: 6
                                            Text { text: "Region"; color: "#42525e"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold }
                                            ComboBox {
                                                id: regionCombo
                                                objectName: "filterRegionCombo"
                                                Layout.fillWidth: true
                                                model: mainWindow.studioController.regions
                                                currentIndex: Math.max(0, mainWindow.studioController.regions.indexOf(mainWindow.studioController.currentRegion))
                                                enabled: mainWindow.studioController.sourceLoaded && mainWindow.studioController.regions.length > 1
                                                onActivated: function(index) { mainWindow.studioController.setRegionFilterInteractive(String(mainWindow.studioController.regions[index])) }
                                                background: Rectangle {
                                                    radius: 3
                                                    color: "#ffffff"
                                                    border.color: regionCombo.activeFocus ? "#718da1" : "#ccd4da"
                                                }
                                                indicator: FilterChevron { }
                                                contentItem: Text {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: regionCombo.displayText
                                                    color: regionCombo.enabled ? "#455661" : "#66737c"
                                                    clip: true
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                    elide: Text.ElideRight
                                                }
                                                delegate: ItemDelegate {
                                                    width: regionCombo.width
                                                    text: String(modelData)
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text {
                                                        text: String(modelData)
                                                        color: "#42525c"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                        elide: Text.ElideRight
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    Button {
                                        objectName: "clearFiltersButton"
                                        text: "Clear filters"
                                        enabled: mainWindow.studioController.filterActive
                                        property string disabledReason: enabled ? "" : mainWindow.commandUnavailableReason("filter.clear")
                                        ToolTip.visible: hovered && !enabled
                                        ToolTip.text: disabledReason
                                        background: Rectangle { radius: 3; color: parent.enabled ? "#f3f5f6" : "#f7f8f9"; border.color: "#d7dde1" }
                                        contentItem: Text { text: parent.text; color: parent.enabled ? "#445762" : "#98a1a8"; font.pixelSize: ThemeTokens.smallSize; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                        onClicked: mainWindow.runCommand("filter.clear")
                                    }
                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: filterCardColumn.implicitHeight + 12  // UX2.7: as tall as its controls, not a fixed 450
                                        color: "#ffffff"
                                        border.color: "#d9dfe3"
                                        ColumnLayout {
                                            id: filterCardColumn
                                            anchors.left: parent.left
                                            anchors.right: parent.right
                                            anchors.top: parent.top
                                            anchors.margins: 6
                                            spacing: 5
                                            Text {
                                                objectName: "filterCardTitle"
                                                Layout.fillWidth: true  // VIEW2: a long visual title never widens the pane
                                                elide: Text.ElideRight
                                                text: filterScopeCombo.currentIndex === 0
                                                      ? "Report filters"
                                                      : (filterScopeCombo.currentIndex === 1
                                                         ? "Page filters"
                                                         : (mainWindow.studioController.selectedVisual.length > 0
                                                         ? String(mainWindow.studioController.selectedVisual) + " filters"
                                                         : "Visual filters"))
                                                color: "#495b68"
                                                font.pixelSize: ThemeTokens.smallSize
                                                font.weight: Font.DemiBold
                                            }
                                            ComboBox {
                                                id: filterScopeCombo
                                                objectName: "filterScopeCombo"
                                                Layout.fillWidth: true
                                                model: ["Report", "Page", "Selected visual"]
                                                currentIndex: 1
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: filterScopeCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                indicator: FilterChevron { }
                                                contentItem: Text {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: filterScopeCombo.displayText
                                                    color: "#42525c"
                                                    clip: true
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                    elide: Text.ElideRight
                                                }
                                                delegate: ItemDelegate {
                                                    width: filterScopeCombo.width
                                                    text: String(modelData)
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text { text: String(modelData); color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                }
                                            }
                                            ComboBox {
                                                id: visualFilterTargetCombo
                                                objectName: "visualFilterTargetCombo"
                                                visible: filterScopeCombo.currentIndex === 2
                                                Layout.fillWidth: true
                                                model: mainWindow.studioController.activePageVisuals
                                                currentIndex: model.indexOf(mainWindow.studioController.selectedVisual)
                                                enabled: count > 0
                                                onActivated: function(index) {
                                                    mainWindow.studioController.selectVisual(String(model[index]))
                                                }
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: visualFilterTargetCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                indicator: FilterChevron { }
                                                contentItem: Text {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: visualFilterTargetCombo.displayText || "Choose a visual"
                                                    clip: true
                                                    color: visualFilterTargetCombo.enabled ? "#455661" : "#66737c"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                    elide: Text.ElideRight
                                                }
                                                delegate: ItemDelegate {
                                                    width: visualFilterTargetCombo.width
                                                    text: String(modelData)
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text { text: String(modelData); color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: filterScopeCombo.currentIndex === 0
                                                      ? "Filter every report page with one or two conditions per field. Conditions follow active relationships."
                                                      : (filterScopeCombo.currentIndex === 1
                                                         ? "Filter this page with one or two conditions per field. Conditions follow active relationships."
                                                         : "Conditions here affect only the chosen visual and follow active relationships.")
                                                color: "#4b5156"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.Wrap  // VIEW2: help text wraps inside the pane
                                            }
                                            Rectangle {
                                                id: drillThroughFilterRow
                                                objectName: "drillThroughFilterRow"
                                                visible: filterScopeCombo.currentIndex === 1 && mainWindow.studioController.activeDrillThroughFilters.length > 0
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: visible ? 38 : 0
                                                radius: 3
                                                color: "#eef6f5"
                                                border.color: "#107c71"
                                                readonly property var entry: (mainWindow.studioController.activeDrillThroughFilters || [])[0] || ({})
                                                Accessible.name: "Drill through filter: " + String(entry.column || "") + " " + String(entry.displayValue || "")
                                                Column {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 6
                                                    anchors.rightMargin: 6
                                                    anchors.topMargin: 3
                                                    Text {
                                                        width: parent.width
                                                        text: "Drill through filter"
                                                        elide: Text.ElideRight
                                                        color: "#0b5d55"
                                                        font.pixelSize: ThemeTokens.smallSize - 1
                                                        font.weight: Font.DemiBold
                                                    }
                                                    Text {
                                                        objectName: "drillThroughFilterText"
                                                        width: parent.width
                                                        text: String(drillThroughFilterRow.entry.column || "") + " " + String(drillThroughFilterRow.entry.displayValue || "")
                                                        elide: Text.ElideRight
                                                        color: "#202020"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                    }
                                                }
                                            }
                                            ScrollView {
                                                id: pageFilterList
                                                Layout.fillWidth: true
                                                // UX2.7: no empty 56 px box while nothing is set; up to three rows, then it scrolls
                                                readonly property int activeCount: filterScopeCombo.currentIndex === 0
                                                                                   ? mainWindow.studioController.activeReportFilters.length
                                                                                   : (filterScopeCombo.currentIndex === 1
                                                                                      ? mainWindow.studioController.activePageFilters.length
                                                                                      : mainWindow.studioController.activeVisualFilters.length)
                                                visible: activeCount > 0
                                                Layout.preferredHeight: Math.min(activeCount, 3) * 22
                                                clip: true
                                                    ColumnLayout {
                                                        width: pageFilterList.availableWidth
                                                        Repeater {
                                                        model: filterScopeCombo.currentIndex === 0
                                                               ? mainWindow.studioController.activeReportFilters
                                                               : (filterScopeCombo.currentIndex === 1
                                                                  ? mainWindow.studioController.activePageFilters
                                                                  : mainWindow.studioController.activeVisualFilters)
                                                        delegate: RowLayout {
                                                            required property var modelData
                                                            Layout.fillWidth: true
                                                            spacing: 3
                                                            Text {
                                                                Layout.fillWidth: true
                                                                text: String(modelData.tableName) + " · " + String(modelData.column) + " " + String(modelData.displayValue)
                                                                color: "#43525b"
                                                                font.pixelSize: ThemeTokens.smallSize
                                                                elide: Text.ElideRight
                                                                ToolTip.visible: filterRowMouse.containsMouse
                                                                ToolTip.text: String(modelData.tableName) + " · " + String(modelData.column) + " " + String(modelData.displayValue)
                                                                MouseArea { id: filterRowMouse; anchors.fill: parent; hoverEnabled: true }
                                                            }
                                                            ToolButton {
                                                                objectName: "removeFilterButton_" + String(modelData.tableName) + "_" + String(modelData.column)
                                                                Accessible.name: filterScopeCombo.currentIndex === 0
                                                                                 ? "Remove report filter"
                                                                                 : (filterScopeCombo.currentIndex === 1
                                                                                    ? "Remove page filter"
                                                                                    : "Remove visual filter")
                                                                onClicked: {
                                                                    if (filterScopeCombo.currentIndex === 0)
                                                                        mainWindow.studioController.removeReportFilterInteractive(Number(modelData.index))
                                                                    else if (filterScopeCombo.currentIndex === 1)
                                                                        mainWindow.studioController.removePageFilterInteractive(Number(modelData.index))
                                                                    else
                                                                        mainWindow.studioController.removeVisualFilterInteractive(Number(modelData.index))
                                                                }
                                                                contentItem: Text { text: "×"; color: "#45515a"; font.pixelSize: 14; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                                                background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                            Text {
                                                visible: filterScopeCombo.currentIndex === 0
                                                         ? mainWindow.studioController.activeReportFilters.length === 0
                                                         : (filterScopeCombo.currentIndex === 1
                                                            ? mainWindow.studioController.activePageFilters.length === 0
                                                            : mainWindow.studioController.activeVisualFilters.length === 0)
                                                text: filterScopeCombo.currentIndex === 0
                                                      ? "No report filters set."
                                                      : (filterScopeCombo.currentIndex === 1
                                                         ? "No page filters set."
                                                         : "No filters on this visual.")
                                                color: "#4b5156"
                                                font.pixelSize: ThemeTokens.smallSize
                                            }
                                            ComboBox {
                                                id: pageFilterFieldCombo
                                                objectName: "pageFilterFieldCombo"
                                                Layout.fillWidth: true
                                                model: mainWindow.studioController.pageFilterFields
                                                textRole: "label"
                                                currentIndex: count > 0 ? 0 : -1
                                                enabled: count > 0
                                                onActivated: function(index) {
                                                    pageFilterValueCombo.currentIndex = pageFilterValueCombo.count > 0 ? 0 : -1
                                                    if (pageFilterValueCombo.count === 0) pageFilterValueCombo.editText = ""
                                                    pageFilterOperatorCombo.currentIndex = 0
                                                    secondFilterOperatorCombo.currentIndex = 0
                                                    filterLogicCombo.currentIndex = 0
                                                    secondConditionCheck.checked = false
                                                    secondFilterValue.text = ""
                                                    filterValueSearch.text = ""
                                                    mainWindow.selectedReportFilterValues = []
                                                    relativeDateDirectionCombo.currentIndex = 0
                                                    relativeDateCount.value = 1
                                                    relativeDateUnitCombo.currentIndex = 0
                                                    relativeDateIncludeToday.checked = true
                                                }
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: pageFilterFieldCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                indicator: FilterChevron { }
                                                contentItem: Text {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: pageFilterFieldCombo.displayText || "Field"
                                                    clip: true
                                                    color: pageFilterFieldCombo.enabled ? "#455661" : "#66737c"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                    elide: Text.ElideRight
                                                }
                                                delegate: ItemDelegate {
                                                    required property string label
                                                    width: pageFilterFieldCombo.width
                                                    text: label
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                                                }
                                            }
                                            Rectangle {
                                                id: filterFieldDropTarget
                                                objectName: "filterFieldDropTarget"
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: 24
                                                color: mainWindow.fieldDragOverItem(filterFieldDropTarget) ? "#e6f2f0" : "#f8fafb"
                                                border.color: mainWindow.fieldDragOverItem(filterFieldDropTarget) ? "#107c71" : "#cbd5dc"
                                                Text {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 6
                                                    anchors.rightMargin: 6
                                                    verticalAlignment: Text.AlignVCenter
                                                    horizontalAlignment: Text.AlignHCenter
                                                    text: "Drop a field here"
                                                    color: "#3f535f"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    wrapMode: Text.Wrap
                                                }
                                            }
                                            ComboBox {
                                                id: pageFilterOperatorCombo
                                                objectName: "pageFilterOperatorCombo"
                                                Layout.fillWidth: true
                                                model: {
                                                    const fields = mainWindow.studioController.pageFilterFields
                                                    if (pageFilterFieldCombo.currentIndex < 0 || pageFilterFieldCombo.currentIndex >= fields.length) return []
                                                    const field = fields[pageFilterFieldCombo.currentIndex]
                                                    if (filterScopeCombo.currentIndex !== 2)
                                                        return mainWindow.studioController.pageFilterOperators(String(field.columnType))
                                                    return mainWindow.studioController.visualFilterOperators(
                                                        String(field.tableId), String(field.column), String(field.columnType),
                                                        String(mainWindow.studioController.selectedVisual)
                                                    )
                                                }
                                                textRole: "label"
                                                valueRole: "value"
                                                currentIndex: count > 0 ? 0 : -1
                                                enabled: pageFilterFieldCombo.currentIndex >= 0
                                                onActivated: function(index) {
                                                    mainWindow.selectedReportFilterValues = []
                                                    const op = String(currentValue)
                                                    if (op === "is_any_of" || op === "is_none_of") {
                                                        pageFilterValueCombo.currentIndex = -1
                                                        pageFilterValueCombo.editText = ""
                                                        secondConditionCheck.checked = false
                                                        filterValueSearch.text = ""
                                                    } else if (op === "is_blank" || op === "is_not_blank") {
                                                        pageFilterValueCombo.currentIndex = -1
                                                        pageFilterValueCombo.editText = ""
                                                    } else if (op === "relative_date" || op === "relative_time") {
                                                        pageFilterValueCombo.currentIndex = -1
                                                        pageFilterValueCombo.editText = ""
                                                        secondConditionCheck.checked = false
                                                        relativeDateDirectionCombo.currentIndex = 0
                                                        relativeDateCount.value = 1
                                                        relativeDateUnitCombo.currentIndex = 0
                                                        relativeDateIncludeToday.checked = true
                                                    } else if (op === "top_n") {
                                                        pageFilterValueCombo.currentIndex = -1
                                                        pageFilterValueCombo.editText = ""
                                                        secondConditionCheck.checked = false
                                                        topNDirectionCombo.currentIndex = 0
                                                        topNCount.value = 5
                                                        topNOrderByCombo.currentIndex = topNOrderByCombo.count > 0 ? 0 : -1
                                                    }
                                                }
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: pageFilterOperatorCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                indicator: FilterChevron { }
                                                contentItem: Text {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: pageFilterOperatorCombo.displayText || "Condition"
                                                    clip: true
                                                    color: pageFilterOperatorCombo.enabled ? "#455661" : "#66737c"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                    elide: Text.ElideRight
                                                }
                                                delegate: ItemDelegate {
                                                    required property string label
                                                    width: pageFilterOperatorCombo.width
                                                    text: label
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                }
                                            }
                                            Flow {  // VIEW2: the three controls wrap to one per line, so the row never runs past the pane
                                                visible: String(pageFilterOperatorCombo.currentValue) === "relative_date"
                                                         || String(pageFilterOperatorCombo.currentValue) === "relative_time"
                                                Layout.fillWidth: true
                                                spacing: 4
                                                ComboBox {
                                                    id: relativeDateDirectionCombo
                                                    objectName: "relativeDateDirectionCombo"
                                                    width: 118
                                                    model: ["Last", "This", "Next"]
                                                    currentIndex: 0
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: relativeDateDirectionCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 6
                                                        rightPadding: 4
                                                        text: relativeDateDirectionCombo.displayText
                                                        color: "#42525c"
                                                        clip: true
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    delegate: ItemDelegate {
                                                        width: relativeDateDirectionCombo.width
                                                        text: String(modelData)
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: String(modelData); color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                    }
                                                }
                                                SpinBox {
                                                    id: relativeDateCount
                                                    width: 118
                                                    from: 1
                                                    to: 1000
                                                    value: 1
                                                    editable: true
                                                    enabled: relativeDateDirectionCombo.currentText !== "This"
                                                }
                                                ComboBox {
                                                    id: relativeDateUnitCombo
                                                    objectName: "relativeDateUnitCombo"
                                                    width: 118  // one control per line, so the row never runs past the pane
                                                    model: String(pageFilterOperatorCombo.currentValue) === "relative_time"
                                                           ? [
                                                               { label: "Minutes", value: "minutes" },
                                                               { label: "Hours", value: "hours" }
                                                           ]
                                                           : [
                                                               { label: "Days", value: "days" },
                                                               { label: "Weeks", value: "weeks" },
                                                               { label: "Weeks (Calendar)", value: "calendar_weeks" },
                                                               { label: "Months", value: "months" },
                                                               { label: "Months (Calendar)", value: "calendar_months" },
                                                               { label: "Years", value: "years" },
                                                               { label: "Years (Calendar)", value: "calendar_years" }
                                                           ]
                                                    textRole: "label"
                                                    valueRole: "value"
                                                    currentIndex: 0
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: relativeDateUnitCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 6
                                                        rightPadding: 4
                                                        text: relativeDateUnitCombo.displayText
                                                        color: "#42525c"
                                                        clip: true
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                        elide: Text.ElideRight
                                                    }
                                                    delegate: ItemDelegate {
                                                        required property string label
                                                        width: relativeDateUnitCombo.width
                                                        text: label
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                                                    }
                                                }
                                            }
                                            Text {
                                                visible: String(pageFilterOperatorCombo.currentValue) === "relative_time"
                                                Layout.fillWidth: true
                                                text: "Relative-time windows use UTC; values without a timezone are treated as UTC."
                                                color: "#4b5156"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.Wrap
                                            }
                                            RowLayout {
                                                visible: String(pageFilterOperatorCombo.currentValue) === "top_n"
                                                Layout.fillWidth: true
                                                spacing: 4
                                                ComboBox {
                                                    id: topNDirectionCombo
                                                    objectName: "topNDirectionCombo"
                                                    Layout.preferredWidth: 68
                                                    model: [
                                                        { label: "Top", value: "top" },
                                                        { label: "Bottom", value: "bottom" }
                                                    ]
                                                    textRole: "label"
                                                    valueRole: "value"
                                                    currentIndex: 0
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: topNDirectionCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 6
                                                        rightPadding: 4
                                                        text: topNDirectionCombo.displayText
                                                        color: "#42525c"
                                                        clip: true
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    delegate: ItemDelegate {
                                                        required property string label
                                                        width: topNDirectionCombo.width
                                                        text: label
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                    }
                                                }
                                                SpinBox {
                                                    id: topNCount
                                                    objectName: "topNCountSpin"
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 26
                                                    from: 1
                                                    to: 1000
                                                    value: 5
                                                    editable: true
                                                    // UX9.2 r2: small -/+ buttons and a dark number field, so the count (5) stays readable.
                                                    padding: 0
                                                    leftPadding: 22
                                                    rightPadding: 22
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: topNCount.activeFocus ? "#718da1" : "#ccd4da" }
                                                    contentItem: TextInput {
                                                        objectName: "topNCountText"
                                                        z: 2
                                                        text: topNCount.textFromValue(topNCount.value, topNCount.locale)
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        color: "#2f3d46"
                                                        selectionColor: "#c9d8e2"
                                                        selectedTextColor: "#2f3d46"
                                                        horizontalAlignment: Qt.AlignHCenter
                                                        verticalAlignment: Qt.AlignVCenter
                                                        readOnly: !topNCount.editable
                                                        validator: topNCount.validator
                                                        inputMethodHints: Qt.ImhFormattedNumbersOnly
                                                    }
                                                    down.indicator: Rectangle {
                                                        x: topNCount.mirrored ? parent.width - width : 0
                                                        height: parent.height; implicitWidth: 22; implicitHeight: 26
                                                        color: topNCount.down.pressed ? "#dfe7ec" : "#f1f4f6"
                                                        border.color: "#ccd4da"
                                                        Text { anchors.centerIn: parent; text: "\u2212"; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize }
                                                    }
                                                    up.indicator: Rectangle {
                                                        x: topNCount.mirrored ? 0 : parent.width - width
                                                        height: parent.height; implicitWidth: 22; implicitHeight: 26
                                                        color: topNCount.up.pressed ? "#dfe7ec" : "#f1f4f6"
                                                        border.color: "#ccd4da"
                                                        Text { anchors.centerIn: parent; text: "+"; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize }
                                                    }
                                                }
                                            }
                                            ComboBox {
                                                    id: topNOrderByCombo
                                                    objectName: "topNOrderByCombo"
                                                    visible: String(pageFilterOperatorCombo.currentValue) === "top_n"
                                                    Layout.fillWidth: true
                                                    model: mainWindow.studioController.topNOrderByFields
                                                    textRole: "label"
                                                    valueRole: "column"
                                                    currentIndex: count > 0 ? 0 : -1
                                                    enabled: count > 0
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: topNOrderByCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 6
                                                        rightPadding: 4
                                                        text: topNOrderByCombo.displayText || "By"
                                                        clip: true
                                                        color: topNOrderByCombo.enabled ? "#455661" : "#66737c"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                        elide: Text.ElideRight
                                                    }
                                                    delegate: ItemDelegate {
                                                        required property string label
                                                        width: topNOrderByCombo.width
                                                        text: label
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                                                    }
                                            }
                                            Text {
                                                visible: String(pageFilterOperatorCombo.currentValue) === "top_n"
                                                Layout.fillWidth: true
                                                text: "Top N ranks the categories of the field by the sum of the selected numeric field."
                                                color: "#4b5156"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.Wrap
                                            }
                                            CheckBox {
                                                id: relativeDateIncludeToday
                                                visible: String(pageFilterOperatorCombo.currentValue) === "relative_date"
                                                         && relativeDateDirectionCombo.currentText !== "This"
                                                         && String(relativeDateUnitCombo.currentValue).indexOf("calendar_") !== 0
                                                Layout.fillWidth: true
                                                checked: true
                                                implicitHeight: 18
                                                text: "Include today"
                                                Accessible.name: text
                                                contentItem: Text {
                                                    text: relativeDateIncludeToday.text
                                                    leftPadding: relativeDateIncludeToday.indicator.width + 5
                                                    width: relativeDateIncludeToday.width
                                                    elide: Text.ElideRight
                                                    clip: true
                                                    color: "#43525b"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                            }
                                            ComboBox {
                                                id: pageFilterValueCombo
                                                objectName: "pageFilterValueCombo"
                                                visible: pageFilterFieldCombo.currentIndex >= 0  // UX2.7: no empty twin of the condition box before a field is chosen
                  && String(pageFilterOperatorCombo.currentValue) !== "is_any_of"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "is_none_of"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_date"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_time"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "top_n"
                                                Layout.fillWidth: true
                                                editable: true
                                                model: {
                                                    const fields = mainWindow.studioController.pageFilterFields
                                                    if (pageFilterFieldCombo.currentIndex < 0 || pageFilterFieldCombo.currentIndex >= fields.length) return []
                                                    const field = fields[pageFilterFieldCombo.currentIndex]
                                                    return mainWindow.studioController.pageFilterValues(String(field.tableId), String(field.column))
                                                }
                                                textRole: "label"
                                                valueRole: "value"
                                                currentIndex: count > 0 ? 0 : -1
                                                enabled: pageFilterFieldCombo.currentIndex >= 0
                                                         && String(pageFilterOperatorCombo.currentValue) !== "is_blank"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "is_not_blank"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_date"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_time"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "top_n"
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: pageFilterValueCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                indicator: FilterChevron { }
                                                onActivated: contentItem.cursorPosition = 0  // VIEW2: a picked value shows from its start
                                                contentItem: TextInput {
                                                    leftPadding: 8
                                                    rightPadding: 16
                                                    text: pageFilterValueCombo.editable ? pageFilterValueCombo.editText : pageFilterValueCombo.displayText
                                                    clip: true
                                                    autoScroll: activeFocus  // VIEW2: a long value scrolls only while it is being typed in
                                                    onActiveFocusChanged: if (!activeFocus) cursorPosition = 0  // and starts at its beginning otherwise
                                                    color: pageFilterValueCombo.enabled ? "#455661" : "#66737c"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: TextInput.AlignVCenter
                                                    readOnly: !pageFilterValueCombo.editable
                                                    selectByMouse: true
                                                    onTextEdited: pageFilterValueCombo.editText = text
                                                }
                                                delegate: ItemDelegate {
                                                    required property string label
                                                    width: pageFilterValueCombo.width
                                                    text: label
                                                    background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                    contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                                                }
                                            }
                                            TextField {
                                                id: filterValueSearch
                                                objectName: "filterValueSearch"
                                                visible: String(pageFilterOperatorCombo.currentValue) === "is_any_of"
                                                         || String(pageFilterOperatorCombo.currentValue) === "is_none_of"
                                                Layout.fillWidth: true
                                                placeholderText: "Search values"
                                                selectByMouse: true
                                                font.pixelSize: ThemeTokens.smallSize
                                                color: "#42525c"
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: filterValueSearch.activeFocus ? "#718da1" : "#ccd4da" }
                                            }
                                            ListView {
                                                id: multiValueChoices
                                                visible: filterValueSearch.visible
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: 68
                                                clip: true
                                                model: {
                                                    const fields = mainWindow.studioController.pageFilterFields
                                                    if (pageFilterFieldCombo.currentIndex < 0 || pageFilterFieldCombo.currentIndex >= fields.length) return []
                                                    const field = fields[pageFilterFieldCombo.currentIndex]
                                                    return mainWindow.studioController.searchPageFilterValues(
                                                        String(field.tableId), String(field.column), String(filterValueSearch.text)
                                                    )
                                                }
                                                delegate: CheckBox {
                                                    required property string label
                                                    required property string value
                                                    width: multiValueChoices.width
                                                    height: 20
                                                    text: label
                                                    checked: mainWindow.selectedReportFilterValues.indexOf(value) >= 0
                                                    Accessible.name: label
                                                    contentItem: Text {
                                                        text: parent.text
                                                        leftPadding: parent.indicator.width + 4
                                                        width: parent.width
                                                        clip: true
                                                        color: "#43525b"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                        elide: Text.ElideRight
                                                    }
                                                    onToggled: {
                                                        const updated = mainWindow.selectedReportFilterValues.slice()
                                                        const selectedIndex = updated.indexOf(value)
                                                        if (checked && selectedIndex < 0)
                                                            updated.push(value)
                                                        else if (!checked && selectedIndex >= 0)
                                                            updated.splice(selectedIndex, 1)
                                                        mainWindow.selectedReportFilterValues = updated
                                                    }
                                                }
                                            }
                                            Text {
                                                visible: multiValueChoices.visible
                                                Layout.fillWidth: true
                                                text: mainWindow.selectedReportFilterValues.length + " selected"
                                                color: "#4b5156"
                                                font.pixelSize: ThemeTokens.smallSize
                                            }
                                            CheckBox {
                                                id: secondConditionCheck
                                                objectName: "pageFilterSecondConditionCheck"
                                                visible: pageFilterFieldCombo.currentIndex >= 0
                  && String(pageFilterOperatorCombo.currentValue) !== "is_any_of"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "is_none_of"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_date"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "relative_time"
                                                         && String(pageFilterOperatorCombo.currentValue) !== "top_n"
                                                Layout.fillWidth: true
                                                implicitHeight: 18
                                                padding: 0
                                                spacing: 0
                                                text: "Add a second condition"
                                                Accessible.name: text
                                                indicator: Rectangle {  // UX2.7: a 13 px box like the field list, not the platform's 28 px square
                                                    x: 0
                                                    y: (parent.height - height) / 2
                                                    width: 13
                                                    height: 13
                                                    radius: 3
                                                    color: secondConditionCheck.checked ? "#107c71" : "#ffffff"
                                                    border.color: secondConditionCheck.checked || secondConditionCheck.hovered ? "#107c71" : "#8a9aa5"
                                                    Text {
                                                        visible: secondConditionCheck.checked
                                                        anchors.centerIn: parent
                                                        text: "✓"
                                                        color: "#ffffff"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        font.weight: Font.Bold
                                                    }
                                                }
                                                contentItem: Text {
                                                    text: secondConditionCheck.text
                                                    leftPadding: secondConditionCheck.indicator.width + 5
                                                    width: secondConditionCheck.width
                                                    elide: Text.ElideRight
                                                    clip: true
                                                    color: "#43525b"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                            }
                                            RowLayout {
                                                visible: secondConditionCheck.checked
                                                Layout.fillWidth: true
                                                spacing: 4
                                                ComboBox {
                                                    id: filterLogicCombo
                                                    objectName: "filterLogicCombo"
                                                    Layout.preferredWidth: 50
                                                    model: ["AND", "OR"]
                                                    currentIndex: 0
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: filterLogicCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 6
                                                        rightPadding: 4
                                                        text: filterLogicCombo.displayText
                                                        color: "#42525c"
                                                        clip: true
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    delegate: ItemDelegate {
                                                        width: filterLogicCombo.width
                                                        text: String(modelData)
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: String(modelData); color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter }
                                                    }
                                                }
                                                ComboBox {
                                                    id: secondFilterOperatorCombo
                                                    objectName: "secondFilterOperatorCombo"
                                                    Layout.fillWidth: true
                                                    model: {
                                                        const fields = mainWindow.studioController.pageFilterFields
                                                        if (pageFilterFieldCombo.currentIndex < 0 || pageFilterFieldCombo.currentIndex >= fields.length) return []
                                                        return mainWindow.studioController.pageFilterOperators(
                                                            String(fields[pageFilterFieldCombo.currentIndex].columnType)
                                                        ).filter(function(item) {
                                                            return item.value !== "is_any_of"
                                                                   && item.value !== "is_none_of"
                                                                   && item.value !== "relative_date"
                                                                   && item.value !== "relative_time"
                                                        })
                                                    }
                                                    textRole: "label"
                                                    valueRole: "value"
                                                    currentIndex: 0
                                                    onActivated: function(index) {
                                                        if (String(currentValue) === "is_blank" || String(currentValue) === "is_not_blank")
                                                            secondFilterValue.text = ""
                                                    }
                                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: secondFilterOperatorCombo.activeFocus ? "#718da1" : "#ccd4da" }
                                                    indicator: FilterChevron { }
                                                    contentItem: Text {
                                                        leftPadding: 8
                                                        rightPadding: 16
                                                        text: secondFilterOperatorCombo.displayText
                                                        color: "#42525c"
                                                        clip: true
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        verticalAlignment: Text.AlignVCenter
                                                        elide: Text.ElideRight
                                                    }
                                                    delegate: ItemDelegate {
                                                        required property string label
                                                        width: secondFilterOperatorCombo.width
                                                        text: label
                                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                                        contentItem: Text { text: label; color: "#42525c"; font.pixelSize: ThemeTokens.smallSize; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                                                    }
                                                }
                                            }
                                            TextField {
                                                id: secondFilterValue
                                                objectName: "secondFilterValue"
                                                visible: secondConditionCheck.checked
                                                         && String(secondFilterOperatorCombo.currentValue) !== "is_blank"
                                                         && String(secondFilterOperatorCombo.currentValue) !== "is_not_blank"
                                                Layout.fillWidth: true
                                                placeholderText: "Second condition value"
                                                selectByMouse: true
                                                font.pixelSize: ThemeTokens.smallSize
                                                color: "#42525c"
                                                background: Rectangle { radius: 3; color: "#ffffff"; border.color: secondFilterValue.activeFocus ? "#718da1" : "#ccd4da" }
                                            }
                                            Button {
                                                objectName: "applyFieldFilterButton"
                                                Layout.fillWidth: true
                                                text: filterScopeCombo.currentIndex === 0
                                                      ? "Add report filter"
                                                      : (filterScopeCombo.currentIndex === 1
                                                         ? "Add page filter"
                                                         : "Add visual filter")
                                                // UX2.6 (UI-026): the one rule; empty means the filter can be added.
                                                readonly property string disabledReason: {
                                                    if (pageFilterFieldCombo.currentIndex < 0)
                                                        return "Choose a field to filter."
                                                    if (filterScopeCombo.currentIndex === 2 && mainWindow.studioController.selectedVisual.length === 0)
                                                        return "Select a visual to add a visual filter."
                                                    const valueless = ["is_blank", "is_not_blank"]
                                                    const multiValueOperators = ["is_any_of", "is_none_of"]
                                                    const required = ["contains", "does_not_contain", "begins_with", "does_not_begin_with", "ends_with", "does_not_end_with", "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"]
                                                    const firstOperator = String(pageFilterOperatorCombo.currentValue)
                                                    if (firstOperator === "top_n") {
                                                        if (filterScopeCombo.currentIndex !== 2)
                                                            return "Top N filters apply to a visual; choose the visual scope."
                                                        return topNOrderByCombo.currentIndex >= 0 && topNCount.value >= 1
                                                               ? "" : "Choose a field to order by and a count of 1 or more."
                                                    }
                                                    if (firstOperator === "relative_date" || firstOperator === "relative_time")
                                                        return relativeDateDirectionCombo.currentText === "This"
                                                               || relativeDateCount.value >= 1 ? "" : "Enter a count of 1 or more."
                                                    if (multiValueOperators.indexOf(firstOperator) >= 0)
                                                        return !secondConditionCheck.checked && mainWindow.selectedReportFilterValues.length > 0
                                                               ? "" : (secondConditionCheck.checked
                                                                       ? "Turn off the second condition; this operator takes a value list."
                                                                       : "Tick at least one value.")
                                                    const firstValue = pageFilterValueCombo.currentIndex >= 0 && pageFilterValueCombo.editText === pageFilterValueCombo.currentText
                                                                      ? String(pageFilterValueCombo.currentValue)
                                                                      : String(pageFilterValueCombo.editText)
                                                    if (required.indexOf(firstOperator) >= 0 && firstValue.trim().length === 0)
                                                        return "Enter a value."
                                                    if (secondConditionCheck.checked) {
                                                        const secondOperator = String(secondFilterOperatorCombo.currentValue)
                                                        if (secondOperator.length === 0)
                                                            return "Choose the second condition's operator."
                                                        if (required.indexOf(secondOperator) >= 0 && secondFilterValue.text.trim().length === 0)
                                                            return "Enter a value for the second condition."
                                                        if (valueless.indexOf(secondOperator) >= 0 && secondFilterValue.text.length > 0)
                                                            return "Clear the second value; that operator takes none."
                                                    }
                                                    return ""
                                                }
                                                enabled: disabledReason.length === 0
                                                ToolTip.visible: hovered && !enabled
                                                ToolTip.text: disabledReason
                                                background: Rectangle { radius: 3; color: parent.enabled ? "#e8f2f0" : "#f7f8f9"; border.color: parent.enabled ? "#c0d9d4" : "#d7dde1" }
                                                contentItem: Text { text: parent.text; color: parent.enabled ? "#17665d" : "#98a1a8"; font.pixelSize: ThemeTokens.smallSize; font.weight: Font.DemiBold; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                                onClicked: {
                                                    const fields = mainWindow.studioController.pageFilterFields
                                                    const field = fields[pageFilterFieldCombo.currentIndex]
                                                    const operator = String(pageFilterOperatorCombo.currentValue)
                                                    if (operator === "relative_date") {
                                                        const direction = String(relativeDateDirectionCombo.currentText).toLowerCase()
                                                        const count = direction === "this" ? 1 : Number(relativeDateCount.value)
                                                        const unit = String(relativeDateUnitCombo.currentValue)
                                                        const includeToday = relativeDateIncludeToday.checked
                                                        if (filterScopeCombo.currentIndex === 0) {
                                                            mainWindow.studioController.addReportRelativeDateFilterInteractive(
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit, includeToday
                                                            )
                                                        } else if (filterScopeCombo.currentIndex === 1) {
                                                            mainWindow.studioController.addPageRelativeDateFilterInteractive(
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit, includeToday
                                                            )
                                                        } else {
                                                            mainWindow.studioController.addVisualRelativeDateFilterInteractive(
                                                                String(mainWindow.studioController.selectedVisual),
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit, includeToday
                                                            )
                                                        }
                                                        return
                                                    }
                                                    if (operator === "relative_time") {
                                                        const direction = String(relativeDateDirectionCombo.currentText).toLowerCase()
                                                        const count = direction === "this" ? 1 : Number(relativeDateCount.value)
                                                        const unit = String(relativeDateUnitCombo.currentValue)
                                                        if (filterScopeCombo.currentIndex === 0) {
                                                            mainWindow.studioController.addReportRelativeTimeFilterInteractive(
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit
                                                            )
                                                        } else if (filterScopeCombo.currentIndex === 1) {
                                                            mainWindow.studioController.addPageRelativeTimeFilterInteractive(
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit
                                                            )
                                                        } else {
                                                            mainWindow.studioController.addVisualRelativeTimeFilterInteractive(
                                                                String(mainWindow.studioController.selectedVisual),
                                                                String(field.tableId), String(field.column), direction,
                                                                count, unit
                                                            )
                                                        }
                                                        return
                                                    }
                                                    if (operator === "top_n") {
                                                        mainWindow.studioController.addVisualTopNFilterInteractive(
                                                            String(mainWindow.studioController.selectedVisual),
                                                            String(field.tableId), String(field.column),
                                                            String(topNDirectionCombo.currentValue), Number(topNCount.value),
                                                            String(topNOrderByCombo.currentValue)
                                                        )
                                                        return
                                                    }
                                                    if (operator === "is_any_of" || operator === "is_none_of") {
                                                        const valuesJson = JSON.stringify(mainWindow.selectedReportFilterValues)
                                                        let added = false
                                                        if (filterScopeCombo.currentIndex === 0) {
                                                            added = mainWindow.studioController.addReportMultiValueFilterInteractive(
                                                                String(field.tableId), String(field.column), operator, valuesJson
                                                            )
                                                        } else if (filterScopeCombo.currentIndex === 1) {
                                                            added = mainWindow.studioController.addPageMultiValueFilterInteractive(
                                                                String(field.tableId), String(field.column), operator, valuesJson
                                                            )
                                                        } else {
                                                            added = mainWindow.studioController.addVisualMultiValueFilterInteractive(
                                                                String(mainWindow.studioController.selectedVisual),
                                                                String(field.tableId), String(field.column), operator, valuesJson
                                                            )
                                                        }
                                                        if (added) mainWindow.selectedReportFilterValues = []
                                                        return
                                                    }
                                                    const value = operator === "is_blank" || operator === "is_not_blank"
                                                                  ? ""
                                                                  : (pageFilterValueCombo.currentIndex >= 0 && pageFilterValueCombo.editText === pageFilterValueCombo.currentText
                                                                     ? String(pageFilterValueCombo.currentValue)
                                                                     : String(pageFilterValueCombo.editText))
                                                    const secondOperator = secondConditionCheck.checked
                                                                          ? String(secondFilterOperatorCombo.currentValue)
                                                                          : ""
                                                    const secondValue = !secondConditionCheck.checked
                                                                        || secondOperator === "is_blank" || secondOperator === "is_not_blank"
                                                                        ? ""
                                                                        : String(secondFilterValue.text)
                                                    const logic = String(filterLogicCombo.currentText).toLowerCase()
                                                    if (filterScopeCombo.currentIndex === 0) {
                                                        mainWindow.studioController.addReportFilterRuleInteractive(
                                                            String(field.tableId), String(field.column), operator, value,
                                                            secondOperator, secondValue, logic
                                                        )
                                                    } else if (filterScopeCombo.currentIndex === 1) {
                                                        mainWindow.studioController.addPageFilterRuleInteractive(
                                                            String(field.tableId), String(field.column), operator, value,
                                                            secondOperator, secondValue, logic
                                                        )
                                                    } else {
                                                        mainWindow.studioController.addVisualFilterRuleInteractive(
                                                            String(mainWindow.studioController.selectedVisual),
                                                            String(field.tableId), String(field.column), operator, value,
                                                            secondOperator, secondValue, logic
                                                        )
                                                    }
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                visible: mainWindow.studioController.filterContextError.length > 0
                                                text: mainWindow.studioController.filterContextError
                                                color: "#7e3c2b"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.Wrap
                                            }
                                        }
                                    }
                                    Item { Layout.fillHeight: true }
                                }
                                ToolButton {
                                    objectName: "expandReportFiltersPaneButton"
                                    visible: !mainWindow.filtersExpanded
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    padding: 0
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: "Expand Filters pane"
                                    Accessible.description: mainWindow.studioController.filterActive
                                                            ? "Open report, page, and visual filters. A filter is currently active."
                                                            : "Open report, page, and visual filter controls."
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Report, page, and visual filters"
                                    background: Rectangle {
                                        color: parent.activeFocus ? "#e5f1f8" : (parent.hovered ? "#eef3f6" : "#f8f9fa")
                                        border.color: parent.activeFocus ? "#0078D4" : "#e0e3e6"
                                    }
                                    contentItem: Item {
                                        Icon { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 10; name: "collapseLeft"; color: "#45515a"; implicitWidth: 16; implicitHeight: 16 }
                                        Icon { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 39; name: "filterRail"; color: "#624d14"; implicitWidth: 16; implicitHeight: 16 }
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 67; text: "Filters"; rotation: -90; color: "#42525e"; font.pixelSize: ThemeTokens.smallSize }
                                        Rectangle {
                                            visible: mainWindow.studioController.filterActive
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            anchors.bottom: parent.bottom
                                            anchors.bottomMargin: 7
                                            width: 7
                                            height: 7
                                            radius: 4
                                            color: "#D9A300"
                                        }
                                    }
                                    onClicked: mainWindow.filtersExpanded = true
                                }
                            }
                        }
                    }

                    Item {
                        objectName: "visualizationsPane"
                        Layout.preferredWidth: mainWindow.visualizationsVisible ? 172 : 24
                        Layout.fillHeight: true
                        Rectangle {
                            anchors.fill: parent
                            color: "#f4f4f4"
                            border.color: "#e0e3e6"
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 0
                                RowLayout {
                                    visible: mainWindow.visualizationsVisible
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 29
                                    Layout.leftMargin: 8
                                    Layout.rightMargin: 2
                                    Text { Layout.fillWidth: true; text: "Visualizations"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                    ToolButton {
                                        padding: 0
                                        implicitWidth: 24
                                        implicitHeight: 16
                                        objectName: "collapseVisualizationsPaneButton"
                                        Accessible.name: "Collapse Visualizations pane"
                                        ToolTip.visible: hovered
                                        ToolTip.text: "Collapse Visualizations pane"
                                        onClicked: mainWindow.visualizationsVisible = false
                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                        contentItem: Icon { name: "collapsePane"; color: "#45515a"; implicitWidth: 16; implicitHeight: 16 }
                                    }
                                }
                                Rectangle { visible: mainWindow.visualizationsVisible; Layout.fillWidth: true; Layout.topMargin: 0; height: 1; color: "#e1e5e8" }
                                // One cell for the tab row and the scroll area, so spare pane height is not spread between them.
                                ColumnLayout {
                                    visible: mainWindow.visualizationsVisible
                                    Layout.fillWidth: true
                                    Layout.alignment: Qt.AlignTop
                                    Layout.maximumHeight: parent.height - y
                                    spacing: 0
                                // Fixed above the scroll area: the Build visual label and the Build/Format/Analytics tab row.
                                ColumnLayout {
                                    visible: mainWindow.visualizationsVisible
                                    Layout.fillWidth: true
                                    Layout.fillHeight: false
                                    Layout.alignment: Qt.AlignTop
                                    Layout.leftMargin: 4
                                    Layout.rightMargin: 6.5
                                    Layout.topMargin: 4
                                    Layout.bottomMargin: 1
                                    spacing: 4
                                    Text {
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 3
                                        text: "Build visual"
                                        color: "#354755"
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }
                                    Item {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 43
                                        Layout.topMargin: -6
                                        Repeater {
                                            model: [
                                                { label: "Build", icon: "buildVisual", active: true, tabId: "build" },
                                                { label: "Format", icon: "formatTab", active: true, tabId: "format" },
                                                { label: "Analytics", icon: "analyticsTab", active: true, tabId: "analytics" }
                                            ]
                                            delegate: Button {
                                                id: buildVisualTabBtn
                                                required property int index
                                                required property var modelData
                                                objectName: "visualTab_" + String(modelData.tabId)
                                                width: 40
                                                height: parent.height
                                                x: parent.width * (index === 0 ? 0.116 : (index === 1 ? 0.507 : 0.89)) - width / 2
                                                enabled: Boolean(modelData.active)
                                                hoverEnabled: true
                                                padding: 1
                                                property string disabledReason: enabled ? "" : String(modelData.label) + " settings are not available in this release."
                                                Accessible.name: String(modelData.label) + " visualization pane"
                                                Accessible.description: enabled ? "Build visual is available." : disabledReason
                                                ToolTip.visible: hovered && !enabled
                                                ToolTip.text: disabledReason
                                                onClicked: {
                                                    if (enabled) {
                                                        mainWindow.activeVisualTab = String(modelData.tabId)
                                                    }
                                                }
                                                background: Item {
                                                    Rectangle {
                                                        anchors.centerIn: parent
                                                        width: 30
                                                        height: 30
                                                        radius: 3
                                                        color: mainWindow.activeVisualTab === modelData.tabId ? "#d7d7d7" : (buildVisualTabBtn.hovered && modelData.active ? "#eaeaea" : "transparent")
                                                    }
                                                    Rectangle {
                                                        visible: mainWindow.activeVisualTab === modelData.tabId
                                                        width: 8
                                                        height: 8
                                                        anchors.horizontalCenter: parent.horizontalCenter
                                                        anchors.bottom: parent.bottom
                                                        anchors.bottomMargin: -4
                                                        rotation: 45
                                                        color: "#d7d7d7"
                                                    }
                                                }
                                                contentItem: Item {
                                                    Icon {
                                                        anchors.centerIn: parent
                                                        name: String(modelData.icon)
                                                        color: modelData.active ? "#0078d4" : "#6f777d"
                                                        useGalleryAtlas: true
                                                        implicitWidth: 24
                                                        implicitHeight: 24
                                                    }
                                                    Icon {
                                                        anchors.right: parent.right
                                                        anchors.bottom: parent.bottom
                                                        anchors.rightMargin: 8
                                                        anchors.bottomMargin: 5
                                                        visible: Boolean(modelData.overlay)
                                                        name: String(modelData.overlay || "")
                                                        color: "#6f777d"
                                                        implicitWidth: 14
                                                        implicitHeight: 14
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                                // Build and Format content scrolls vertically under the fixed header and tab row.
                                Flickable {
                                    id: visualizationsFlick
                                    objectName: "visualizationsScroll"
                                    visible: mainWindow.visualizationsVisible
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: visualizationsBody.height
                                    Layout.fillHeight: true
                                    Layout.alignment: Qt.AlignTop
                                    clip: true
                                    boundsBehavior: Flickable.StopAtBounds
                                    interactive: false
                                    contentWidth: width
                                    contentHeight: visualizationsBody.height
                                    property string shownVisual: ""
                                    Component.onCompleted: shownVisual = String(mainWindow.studioController.selectedVisual)
                                    ScrollBar.vertical: ScrollBar {
                                        policy: visualizationsFlick.contentHeight > visualizationsFlick.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                                        width: 6
                                    }
                                    // Drag on empty space must not pan the pane (interactive is off); the wheel still scrolls.
                                    WheelHandler {
                                        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                                        onWheel: function(event) {
                                            const delta = event.pixelDelta.y !== 0 ? event.pixelDelta.y : event.angleDelta.y / 120 * 48
                                            const limit = Math.max(0, visualizationsFlick.contentHeight - visualizationsFlick.height)
                                            visualizationsFlick.contentY = Math.max(0, Math.min(limit, visualizationsFlick.contentY - delta))
                                        }
                                    }
                                    Connections {
                                        target: mainWindow.studioController
                                        function onStateChanged() {
                                            const selected = String(mainWindow.studioController.selectedVisual)
                                            if (selected !== visualizationsFlick.shownVisual) {
                                                visualizationsFlick.shownVisual = selected
                                                visualizationsFlick.contentY = 0
                                            }
                                        }
                                    }
                                ColumnLayout {
                                    id: visualizationsBody
                                    width: visualizationsFlick.width
                                    height: implicitHeight
                                    spacing: 0
                                ColumnLayout {
                                    visible: mainWindow.visualizationsVisible && mainWindow.activeVisualTab === "build"
                                    Layout.fillWidth: true
                                    Layout.fillHeight: false
                                    Layout.alignment: Qt.AlignTop
                                    Layout.leftMargin: 4
                                    Layout.rightMargin: 6.5
                                    Layout.topMargin: 0
                                    Layout.bottomMargin: 4
                                    spacing: 4
                                    Rectangle { Layout.fillWidth: true; Layout.topMargin: 1; height: 1; color: "#e1e5e8" }
                                    Item {
                                        id: visualGallery
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 187

                                        Repeater {
                                            model: [
                                                { type: "bar", name: "Clustered bar chart", icon: "bar", accent: "#107C71", active: true },
                                                { type: "column", name: "Clustered column chart", icon: "column", accent: "#0078D4", active: true },
                                                { type: "stackedBar", name: "Stacked bar chart", icon: "stackedBar", accent: "#0078D4", active: true },
                                                { type: "stackedColumn", name: "Stacked column chart", icon: "stackedColumn", accent: "#0078D4", active: true },
                                                { type: "bar100", name: "100% stacked bar chart", icon: "bar100", accent: "#0078D4", active: true },
                                                { type: "column100", name: "100% stacked column chart", icon: "column100", accent: "#0078D4", active: true },
                                                { type: "line", name: "Line chart", icon: "line", accent: "#C65911", active: true },
                                                { type: "area", name: "Area chart", icon: "area", accent: "#0078D4", active: true },
                                                { type: "stackedArea", name: "Stacked area chart", icon: "stackedArea", accent: "#0078D4", active: true },
                                                { type: "area100", name: "100% stacked area chart", icon: "area100", accent: "#0078D4", active: true },
                                                { type: "lineStackedColumn", name: "Line and stacked column chart", icon: "lineStackedColumn", accent: "#C65911", active: true },
                                                { type: "lineClusteredColumn", name: "Line and clustered column chart", icon: "lineClusteredColumn", accent: "#C65911", active: true },
                                                { type: "ribbon", name: "Ribbon chart", icon: "ribbonChart", accent: "#0078D4", active: true },
                                                { type: "waterfall", name: "Waterfall chart", icon: "waterfall", accent: "#0078D4", active: true },
                                                { type: "funnel", name: "Funnel chart", icon: "funnel", accent: "#0078D4", active: true },
                                                { type: "scatter", name: "Scatter chart", icon: "scatter", accent: "#0078D4", active: true },
                                                { type: "pie", name: "Pie chart", icon: "pie", accent: "#0078D4", active: true },
                                                { type: "donut", name: "Donut chart", icon: "donut", accent: "#0078D4", active: true },
                                                { type: "treemap", name: "Treemap", icon: "treemap", accent: "#0078D4", active: true },
                                                { type: "map", name: "Map", icon: "worldMap", accent: "#107C71", active: true },
                                                { type: "filledMap", name: "Filled map", icon: "filledMap", active: true },
                                                { type: "shapeMap", name: "Shape map", icon: "shapeMap", active: true },
                                                { type: "azureMaps", name: "Azure Maps", icon: "azureMaps" },
                                                { type: "gauge", name: "Gauge", icon: "gauge", accent: "#0078D4", active: true },
                                                { type: "card", name: "Card (new)", icon: "newCard", active: true },
                                                { type: "kpi", name: "KPI", icon: "kpi", accent: "#0078D4", active: true },
                                                { type: "slicer", name: "Slicer", icon: "slicer", accent: "#0078D4", active: true },
                                                { type: "table", name: "Table", icon: "table", accent: "#0078D4", active: true },
                                                { type: "matrix", name: "Matrix", icon: "matrix", accent: "#0078D4", active: true },
                                                { type: "rScript", name: "R visual", icon: "rVisual", accent: "#0078D4" },
                                                { type: "pythonScript", name: "Python visual", icon: "pythonVisual", accent: "#0078D4" },
                                                { type: "keyInfluencers", name: "Key influencers", icon: "keyInfluencers" },
                                                { type: "decomposition", name: "Decomposition tree", icon: "decomposition" },
                                                { type: "qa", name: "Q&A visual", icon: "qaVisual" },
                                                { type: "scorecard", name: "Scorecard", icon: "scorecard" },
                                                { type: "paginated", name: "Paginated report", icon: "paginatedReport" },
                                                { type: "visualFilter", name: "Visual filter", icon: "visualFilter" },
                                                { type: "quickVisual", name: "Quick visual", icon: "quickVisual" },
                                                { type: "smartVisual", name: "Smart visual", icon: "smartVisual" },
                                                { type: "image", name: "Image", icon: "image" },
                                                { type: "moreVisuals", name: "More visuals", icon: "galleryMore" },
                                                { type: "multiRowCard", name: "Multi-row card", icon: "multiRowCard", accent: "#0078D4", active: true }
                                            ]
                                            delegate: Item {
                                                id: visualTypeTile
                                                objectName: "visualTypeTile_" + modelData.type
                                                required property int index
                                                required property var modelData
                                                property bool typeSelected: Boolean(modelData.active) && mainWindow.studioController.selectedChartType === modelData.type
                                                property real columnNudge: [0.5, 0, 0, -0.5, -1, -1.5][index % 6]
                                                property real rowHeight: visualGallery.height / 7 - 0.5
                                                x: (index % 6) * (visualGallery.width / 6) + columnNudge
                                                y: 1.5 + Math.floor(index / 6) * rowHeight
                                                width: visualGallery.width / 6
                                                height: rowHeight
                                                Rectangle {
                                                    anchors.fill: parent
                                                    visible: visualTypeTile.modelData.type === "removed"
                                                    color: "#f4f4f4"
                                                    Accessible.ignored: true
                                                }
                                                HoverHandler {
                                                    id: visualTypeHover
                                                    enabled: visualTypeTile.modelData.type !== "removed"
                                                }
                                                ToolTip.visible: visualTypeHover.hovered
                                                ToolTip.text: Boolean(modelData.active)
                                                        ? (mainWindow.studioController.selectedVisual && !mainWindow.studioController.creatingVisual
                                                           ? "Set chart type: " + String(modelData.name)
                                                           : "Add a blank " + String(modelData.name).toLowerCase())
                                                        : String(modelData.name) + " is not available in this release."
                                                Button {
                                                    objectName: "visualTypeButton_" + visualTypeTile.modelData.type
                                                    anchors.fill: parent
                                                    visible: visualTypeTile.modelData.type !== "removed"
                                                    enabled: Boolean(visualTypeTile.modelData.active)
                                                    property string disabledReason: enabled ? ""
                                                        : String(visualTypeTile.modelData.name) + " is not available in this release."
                                                    padding: 1
                                                    hoverEnabled: true
                                                    Accessible.name: String(visualTypeTile.modelData.name) + " visual"
                                                    Accessible.description: enabled
                                                            ? (visualTypeTile.typeSelected ? "Selected chart type. " : "")
                                                              + (mainWindow.studioController.selectedVisual && !mainWindow.studioController.creatingVisual
                                                                 ? "Set the selected chart to " + String(visualTypeTile.modelData.name).toLowerCase() + "."
                                                                 : "Add a blank " + String(visualTypeTile.modelData.name).toLowerCase() + ".")
                                                        : String(visualTypeTile.modelData.name) + " visuals are not available in this release."
                                                    background: Rectangle {
                                                        radius: 2
                                                        color: visualTypeTile.typeSelected ? "#2878c8" : (visualTypeHover.hovered && parent.enabled ? "#33d9e2e7" : "transparent")
                                                        opacity: visualTypeTile.typeSelected ? 0.12 : 1
                                                        border.width: visualTypeTile.typeSelected || parent.activeFocus ? 1 : 0
                                                        border.color: parent.activeFocus ? "#0078D4" : "#8aaebf"
                                                    }
                                                    contentItem: Item {
                                                        Accessible.ignored: true
                                                        Icon {
                                                            anchors.centerIn: parent
                                                            name: String(visualTypeTile.modelData.icon || "question")
                                                            color: visualTypeTile.modelData.accent || "#647382"
                                                            useGalleryAtlas: true
                                                            implicitWidth: 24
                                                            implicitHeight: 24
                                                        }
                                                    }
                                                    onClicked: {
                                                        mainWindow.runCommand("chart.type." + String(visualTypeTile.modelData.type))
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    Rectangle { Layout.fillWidth: true; height: 1; color: "#e1e5e8" }
                                    Repeater {
                                        model: mainWindow.studioController.activeVisualWells
                                        delegate: ColumnLayout {
                                            id: visualWellDelegate
                                            required property var modelData
                                            property string wellName: String(modelData.name)
                                            // OI-282: the field a Multi-row card groups its rows by counts nothing
                                            readonly property string groupField: {
                                                const controller = mainWindow.studioController
                                                if (wellName !== "Fields" || controller.selectedChartType !== "multiRowCard")
                                                    return ""
                                                const data = controller.visualCardData(controller.selectedVisual)
                                                return String((data && data.category) || "")
                                            }
                                            // UX4.3: an empty Small multiples well shows its name inside the box (no separate label row), so the pane keeps its height
                                            property bool compactEmpty: wellName === "Small multiples" && modelData.fields.length === 0
                                            Layout.fillWidth: true
                                            spacing: 1.5
                                            Text {
                                                visible: !visualWellDelegate.compactEmpty
                                                text: String(modelData.label || modelData.name)
                                                color: "#202020"
                                                font.pixelSize: 11
                                                font.weight: Font.Medium
                                                Layout.leftMargin: 7
                                                Layout.topMargin: 6
                                            }
                                            Rectangle {
                                                id: visualWellDropTarget
                                                objectName: "visualFieldDrop_" + visualWellDelegate.wellName.replace(/[^A-Za-z0-9]/g, "_")
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: visualWellDelegate.compactEmpty ? 22 : Math.max(27, modelData.fields.length * 30)
                                                color: mainWindow.fieldDragOverItem(visualWellDropTarget) ? "#e6f2f0" : "#fafafa"
                                                Component.onCompleted: mainWindow.registerVisualWellDropTarget(visualWellDelegate.wellName, visualWellDropTarget)
                                                Component.onDestruction: mainWindow.unregisterVisualWellDropTarget(visualWellDropTarget)
                                                
                                                Canvas {
                                                    anchors.fill: parent
                                                    onWidthChanged: requestPaint()
                                                    onHeightChanged: requestPaint()
                                                    onPaint: {
                                                        const ctx = getContext("2d")
                                                        ctx.clearRect(0, 0, width, height)
                                                        ctx.strokeStyle = "#bfc3c6"
                                                        ctx.lineWidth = 1
                                                        ctx.setLineDash([3, 3])
                                                        ctx.strokeRect(0.5, 0.5, width - 1, height - 1)
                                                    }
                                                }
                                                
                                                Column {
                                                    anchors.fill: parent
                                                    anchors.margins: 1
                                                    
                                                    // Placeholder
                                                    Item {
                                                        width: parent.width
                                                        height: visualWellDelegate.compactEmpty ? 20 : 25
                                                        visible: modelData.fields.length === 0
                                                        Text {
                                                            anchors.fill: parent
                                                            anchors.leftMargin: 9
                                                            verticalAlignment: Text.AlignVCenter
                                                            text: visualWellDelegate.compactEmpty ? String(modelData.label || modelData.name) + ": add field" : "Add data fields here"
                                                            color: "#4a5156"
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            elide: Text.ElideRight
                                                        }
                                                    }
                                                    
                                                    // Actual fields
                                                    Repeater {
                                                        model: modelData.fields
                                                        delegate: Rectangle {
                                                            required property var modelData
                                                            property var fieldBinding: modelData
                                                            property string fieldName: typeof modelData === "object" && modelData !== null
                                                                    ? String(modelData.column || "") : String(modelData)
                                                            width: parent.width
                                                            height: 29
                                                            color: "#ffffff"
                                                            border.color: "#e1e5e8"
                                                            RowLayout {
                                                                anchors.fill: parent
                                                                spacing: 4
                                                                Item { Layout.preferredWidth: 6; Layout.fillHeight: true }
                                                                Text {
                                                                    id: wellFieldNameText
                                                                    objectName: "visualWellField"
                                                                    Layout.fillWidth: true
                                                                    text: mainWindow.wellFieldText(fieldBinding)
                                                                    color: "#202020"
                                                                    font.pixelSize: ThemeTokens.smallSize
                                                                    elide: Text.ElideRight
                                                                    HoverHandler { id: wellFieldNameHover }
                                                                    ToolTip.visible: wellFieldNameHover.hovered && wellFieldNameText.truncated
                                                                    ToolTip.text: wellFieldNameText.text
                                                                }
                                                                ToolButton {
                                                                    id: visualAggregationButton
                                                                    objectName: "visualFieldAggregation"
                                                                    visible: !mainWindow.studioController.visualFieldIsMeasure(fieldBinding)
                                                                             && fieldName !== visualWellDelegate.groupField && (tableNumber || pointNumber || ((visualWellDelegate.wellName === "Y-axis"
                                                                                && mainWindow.studioController.selectedChartType !== "scatter")
                                                                            || ((visualWellDelegate.wellName === "Column Y-axis"
                                                                                 || visualWellDelegate.wellName === "Line Y-axis")
                                                                                && (mainWindow.studioController.selectedChartType === "lineClusteredColumn"
                                                                                    || mainWindow.studioController.selectedChartType === "lineStackedColumn")))
                                                                            || (visualWellDelegate.wellName === "Fields"
                                                                                && (mainWindow.studioController.selectedChartType === "card" || mainWindow.studioController.selectedChartType === "multiRowCard"))
                                                                            || ((visualWellDelegate.wellName === "Value"
                                                                                 || visualWellDelegate.wellName === "Minimum"
                                                                                 || visualWellDelegate.wellName === "Maximum"
                                                                                 || visualWellDelegate.wellName === "Target")
                                                                                && mainWindow.studioController.selectedChartType === "gauge")
                                                                            || (visualWellDelegate.wellName === "Values"
                                                                                && ["matrix", "filledMap", "shapeMap"].indexOf(String(mainWindow.studioController.selectedChartType)) >= 0)
                                                                            || ((visualWellDelegate.wellName === "Indicator"
                                                                                 || visualWellDelegate.wellName === "Target goals")
                                                                                && mainWindow.studioController.selectedChartType === "kpi"))
                                                                    property string aggregationLabel: "Sum"
                                                                    property bool tableNumber: false  // OI-850: a number column of a table
                                                                    property bool pointNumber: false  // OI-850: a number column of a scatter or bubble map
                                                                    function refreshAggregationLabel() {
                                                                        const controller = mainWindow.studioController
                                                                        tableNumber = visualWellDelegate.wellName === "Fields" && controller.selectedChartType === "table"
                                                                            && controller.visualFieldAggregation("Fields", fieldName) !== ""
                                                                        pointNumber = ["scatter", "map"].indexOf(String(controller.selectedChartType)) >= 0
                                                                            && controller.visualFieldAggregation(visualWellDelegate.wellName, fieldName) !== ""
                                                                        const selected = String(controller.selectedVisual)
                                                                        const visuals = controller.activeVisualObjects
                                                                        const visual = visuals.find(function(item) {
                                                                            return String(item.title) === selected
                                                                        })
                                                                        const aggregation = String(
                                                                            controller.visualFieldAggregation(visualWellDelegate.wellName, fieldName)
                                                                            || (visual && visual.field_aggregations && visual.field_aggregations[fieldName])
                                                                            || "Sum"
                                                                        ).toLowerCase().replace(" ", "")
                                                                        aggregationLabel = aggregation === "distinctcount" ? "Distinct count" : aggregation.charAt(0).toUpperCase() + aggregation.slice(1)
                                                                    }
                                                                    text: aggregationLabel
                                                                    font.pixelSize: ThemeTokens.smallSize  // OI-091: the same size as the field label, so "Average" / "Count" read whole
                                                                    leftPadding: 4
                                                                    rightPadding: 4
                                                                    Layout.preferredWidth: visible ? 60 : 0
                                                                    Layout.preferredHeight: 23
                                                                    Accessible.name: fieldName + " aggregation: " + text
                                                                    Component.onCompleted: refreshAggregationLabel()
                                                                    Connections {
                                                                        target: mainWindow.studioController
                                                                        function onStateChanged() {
                                                                            visualAggregationButton.refreshAggregationLabel()
                                                                        }
                                                                    }
                                                                    onClicked: {
                                                                        const controller = mainWindow.studioController
                                                                        const selected = String(controller.selectedVisual)
                                                                        const visual = controller.activeVisualObjects.find(function(item) {
                                                                            return String(item.title) === selected
                                                                        })
                                                                        const aggregation = String(
                                                                            controller.visualFieldAggregation(visualWellDelegate.wellName, fieldName)
                                                                            || (visual && visual.field_aggregations && visual.field_aggregations[fieldName])
                                                                            || "Sum"
                                                                        ).toLowerCase().replace(" ", "")
                                                                        visualAggregationMenu.visualName = selected
                                                                        visualAggregationMenu.wellName = visualWellDelegate.wellName
                                                                        visualAggregationMenu.fieldName = fieldName
                                                                        visualAggregationMenu.aggregation = aggregation === "distinctcount" ? "Distinct count" : aggregation.charAt(0).toUpperCase() + aggregation.slice(1)
                                                                        visualAggregationMenu.extraChoices = !!visual && ["matrix", "table", "card", "multiRowCard",
                                                                            "column", "bar", "line", "area", "stackedColumn", "stackedBar", "bar100", "column100",
                                                                            "stackedArea", "area100", "lineClusteredColumn", "lineStackedColumn", "pie", "donut",
                                                                            "treemap", "funnel", "waterfall", "ribbon", "gauge", "kpi", "filledMap", "shapeMap", "scatter", "map"].indexOf(visual.type) >= 0
                                                                        visualAggregationMenu.targetButton = visualAggregationButton
                                                                        visualAggregationMenu.popup()
                                                                    }
                                                                }
                                                                ToolButton {
                                                                    text: "×"
                                                                    objectName: "visualFieldRemove_" + visualWellDelegate.wellName.replace(/[^A-Za-z0-9]/g, "_") + "_" + fieldName  // UX4.3: no space in the name (the drop target is named the same way)
                                                                    Accessible.name: "Remove " + fieldName + " from " + visualWellDelegate.wellName
                                                                    onClicked: mainWindow.studioController.remove_field_from_well(visualWellDelegate.wellName, fieldBinding)
                                                                    contentItem: Text { text: "×"; color: "#45515a"; font.pixelSize: 14; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                                                    background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                                
                                                MouseArea {
                                                    anchors.fill: parent
                                                    z: -1
                                                    onClicked: function(mouse) {
                                                        fieldPickerMenu.wellName = visualWellDelegate.wellName
                                                        fieldPickerMenu.popup()
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    Button {
                                        objectName: "shapeMapChooseBoundary"
                                        visible: ["filledMap", "shapeMap"].indexOf(String(mainWindow.studioController.selectedChartType)) >= 0
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 7
                                        Layout.rightMargin: 8
                                        Layout.topMargin: 6
                                        text: {
                                            const visual = mainWindow.studioController.activeVisualObjects.find(function(item) {
                                                return String(item.title) === String(mainWindow.studioController.selectedVisual)
                                            })
                                            return visual && visual.shape_map_file ? "Change boundary file…" : "Choose boundary file…"
                                        }
                                        Accessible.name: text
                                        // OI-347: the pane is narrow, so the text wraps instead of being cut
                                        contentItem: Text {
                                            objectName: "shapeMapChooseBoundaryLabel"
                                            text: parent.text
                                            color: parent.palette.buttonText
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            horizontalAlignment: Text.AlignHCenter
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                        onClicked: mainWindow.studioController.choose_shape_map_file()
                                    }

                                    Text {
                                        visible: mainWindow.studioController.activeVisualInteractions.length > 0
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 7
                                        Layout.topMargin: 7
                                        text: "Visual interactions"
                                        color: "#202020"
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }
                                    Repeater {
                                        model: mainWindow.studioController.activeVisualInteractions
                                        // OI-324: the name on its own line over the full pane width, the drop-down under it.
                                        delegate: ColumnLayout {
                                            id: interactionRow
                                            required property var modelData
                                            required property int index
                                            // Visuals with the same full title are numbered in page order,
                                            // skipping a number that another visual's title already shows.
                                            readonly property string label: labelAt(index)
                                            function labelAt(row) {
                                                const titles = mainWindow.studioController.activeVisualInteractions.map(v => String(v.title))
                                                const taken = titles.slice()
                                                let shown = ""
                                                for (let i = 0; i <= row && i < titles.length; i++) {
                                                    shown = titles[i]
                                                    if (titles.indexOf(shown) === titles.lastIndexOf(shown)) continue
                                                    let n = 1
                                                    while (taken.indexOf(titles[i] + " (" + n + ")") >= 0) n++
                                                    shown = titles[i] + " (" + n + ")"
                                                    taken.push(shown)
                                                }
                                                return shown
                                            }
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 7
                                            Layout.rightMargin: 8
                                            spacing: 2
                                            Text {
                                                id: interactionTitleText
                                                objectName: "visualInteractionTitle"
                                                Layout.fillWidth: true
                                                Layout.preferredWidth: 0
                                                color: "#45525b"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.Wrap
                                                maximumLineCount: whole ? 1000 : 2
                                                // Qt elides wrapped text only at the end, so a name longer than
                                                // two lines is cut in the middle here.
                                                // UX24.B4 OI-467: the whole name (all lines) when the cut could also be another one
                                                property bool whole: false
                                                function fit() {
                                                    const full = interactionRow.label
                                                    let head = "", tail = ""
                                                    interactionTitleProbe.width = width
                                                    interactionTitleProbe.text = full
                                                    let shown = full
                                                    let low = 2, high = full.length - 1
                                                    while (width > 0 && interactionTitleProbe.lineCount > 2 && low <= high) {
                                                        const keep = (low + high) >> 1
                                                        const cut = full.slice(0, Math.ceil(keep / 2)) + "\u2026"
                                                                    + full.slice(full.length - Math.floor(keep / 2))
                                                        interactionTitleProbe.text = cut
                                                        if (interactionTitleProbe.lineCount > 2) {
                                                            high = keep - 1
                                                        } else {
                                                            shown = cut
                                                            head = full.slice(0, Math.ceil(keep / 2))
                                                            tail = full.slice(full.length - Math.floor(keep / 2))
                                                            low = keep + 1
                                                        }
                                                        interactionTitleProbe.text = full
                                                    }
                                                    whole = shown !== full && mainWindow.studioController.activeVisualInteractions.some((v, i) => {
                                                        const other = interactionRow.labelAt(i)  // numbered, as that row shows it
                                                        return i !== interactionRow.index && other.startsWith(head) && other.endsWith(tail)
                                                    })
                                                    text = whole ? full : shown
                                                }
                                                onWidthChanged: fit()
                                                Component.onCompleted: fit()
                                                Connections {
                                                    target: interactionRow
                                                    function onLabelChanged() { interactionTitleText.fit() }
                                                }
                                                Text {
                                                    id: interactionTitleProbe
                                                    visible: false
                                                    font: interactionTitleText.font
                                                    wrapMode: Text.Wrap
                                                }
                                                HoverHandler { id: interactionTitleHover }
                                                ToolTip.visible: interactionTitleHover.hovered && text !== interactionRow.label
                                                ToolTip.text: interactionRow.label
                                                Accessible.role: Accessible.StaticText
                                                Accessible.name: interactionRow.label  // OI-324: the full name, also when cut
                                            }
                                            ComboBox {
                                                id: interactionModeBox
                                                objectName: "visualInteractionMode"
                                                font.pixelSize: ThemeTokens.smallSize  // OI-324: the label's size, so the name keeps more room
                                                // Just wide enough for "Highlight" (the longest mode) in full, measured in this style.
                                                // rightPadding already reserves the arrow indicator's space; the inner
                                                // text item has its own left and right padding on top of the box's.
                                                // Its style left padding (12) is trimmed so the title keeps its room.
                                                Binding {
                                                    target: interactionModeBox.contentItem
                                                    property: "leftPadding"
                                                    value: 4
                                                }
                                                TextMetrics {
                                                    id: interactionModeMetrics
                                                    font: interactionModeBox.font
                                                    text: "Highlight"
                                                }
                                                Layout.preferredWidth: Math.ceil(interactionModeMetrics.advanceWidth) + interactionModeBox.leftPadding + interactionModeBox.rightPadding
                                                                       + (interactionModeBox.contentItem.leftPadding || 0) + (interactionModeBox.contentItem.rightPadding || 0) + 2
                                                Layout.preferredHeight: 25
                                                // The open list is wider than the closed box so every mode shows whole
                                                // (the current one is bold); right-aligned so it stays inside the window.
                                                popup.width: 108
                                                popup.x: width - popup.width
                                                model: ["Filter", "Highlight", "None"]
                                                currentIndex: Number(modelData.mode_index)
                                                Accessible.name: interactionRow.label + " interaction mode"
                                                indicator: Item {
                                                    implicitWidth: 16
                                                    implicitHeight: 25
                                                    x: parent.width - width - 4
                                                    y: (parent.height - height) / 2
                                                    Text {
                                                        anchors.centerIn: parent
                                                        text: "⌄"
                                                        color: "#39434a"
                                                        font.pixelSize: 13
                                                        font.weight: Font.DemiBold
                                                    }
                                                }
                                                function chooseInteraction(index) {
                                                    currentIndex = index
                                                    const mode = String(model[index]).toLowerCase()
                                                    mainWindow.studioController.set_visual_interaction(
                                                        String(mainWindow.studioController.selectedVisual),
                                                        String(modelData.title),
                                                        mode
                                                    )
                                                }
                                                onActivated: function(index) { chooseInteraction(index) }
                                            }
                                        }
                                    }
                                    
                                    Menu {
                                        id: fieldPickerMenu
                                        property string wellName: ""
                                        Repeater {
                                            model: mainWindow.studioController.activeVisualFieldOptions
                                            MenuItem {
                                                required property var modelData
                                                text: mainWindow.studioController.visualFieldLabel(String(modelData))
                                                onTriggered: {
                                                    mainWindow.studioController.add_field_to_well(fieldPickerMenu.wellName, String(modelData))
                                                }
                                            }
                                        }
                                    }
                                    Menu {
                                        id: visualAggregationMenu
                                        objectName: "visualAggregationMenu"
                                        property string visualName: ""
                                        property string wellName: ""
                                        property string fieldName: ""
                                        property string aggregation: "Sum"
                                        property bool extraChoices: false
                                        property var targetButton: null
                                        MenuItem {
                                            text: "Sum"
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Sum"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Sum")
                                        }
                                        MenuItem {
                                            text: "Count"
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Count"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Count")
                                        }
                                        MenuItem {
                                            text: "Average"
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Average"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Average")
                                        }
                                        MenuItem {
                                            objectName: "visualAggregationMin"
                                            text: "Min"
                                            visible: visualAggregationMenu.extraChoices
                                            height: visible ? implicitHeight : 0
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Min"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Min")
                                        }
                                        MenuItem {
                                            objectName: "visualAggregationMax"
                                            text: "Max"
                                            visible: visualAggregationMenu.extraChoices
                                            height: visible ? implicitHeight : 0
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Max"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Max")
                                        }
                                        MenuItem {
                                            objectName: "visualAggregationDistinctcount"
                                            text: "Distinct count"
                                            visible: visualAggregationMenu.extraChoices
                                            height: visible ? implicitHeight : 0
                                            checkable: true
                                            checked: visualAggregationMenu.aggregation === "Distinct count"
                                            onTriggered: visualAggregationMenu.chooseAggregation("Distinct count")
                                        }
                                        function chooseAggregation(value) {
                                            mainWindow.studioController.set_field_aggregation(
                                                visualAggregationMenu.wellName,
                                                visualAggregationMenu.fieldName,
                                                value
                                            )
                                            const shown = mainWindow.studioController.visualFieldAggregation(
                                                visualAggregationMenu.wellName, visualAggregationMenu.fieldName) || value
                                            visualAggregationMenu.aggregation = shown
                                            if (visualAggregationMenu.targetButton) {
                                                visualAggregationMenu.targetButton.aggregationLabel = shown
                                                visualAggregationMenu.targetButton.text = shown
                                            }
                                        }
                                    }
                                    RowLayout {
                                        objectName: "pageTooltipRow"
                                        visible: !mainWindow.studioController.selectedVisual
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: visible ? 24 : 0
                                        Layout.leftMargin: 7
                                        Layout.rightMargin: 17
                                        Text { Layout.fillWidth: true; text: "Tooltip page"; color: "#303030"; font.pixelSize: ThemeTokens.smallSize }
                                        Item {
                                            id: tooltipPageSwitch
                                            objectName: "pageTooltipSwitch"
                                            readonly property bool on: Boolean((mainWindow.studioController.activePageTooltip || {}).enabled)
                                            Layout.preferredWidth: 30
                                            Layout.preferredHeight: 16
                                            Accessible.name: "Tooltip page; " + (on ? "on" : "off")
                                            Accessible.role: Accessible.CheckBox
                                            Accessible.checked: on
                                            Rectangle {
                                                anchors.fill: parent
                                                radius: 9
                                                color: tooltipPageSwitch.on ? "#107c71" : "#ffffff"
                                                border.color: tooltipPageSwitch.on ? "#107c71" : "#aab0b4"
                                                border.width: 1
                                                Rectangle {
                                                    width: 10
                                                    height: 10
                                                    anchors.left: tooltipPageSwitch.on ? undefined : parent.left
                                                    anchors.right: tooltipPageSwitch.on ? parent.right : undefined
                                                    anchors.leftMargin: 2
                                                    anchors.rightMargin: 2
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    radius: 5
                                                    color: tooltipPageSwitch.on ? "#ffffff" : "#737b80"
                                                }
                                                Text {
                                                    anchors.left: tooltipPageSwitch.on ? parent.left : undefined
                                                    anchors.right: tooltipPageSwitch.on ? undefined : parent.right
                                                    anchors.leftMargin: 4
                                                    anchors.rightMargin: 3
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    text: tooltipPageSwitch.on ? "On" : "Off"
                                                    color: tooltipPageSwitch.on ? "#ffffff" : "#4b5155"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                onClicked: mainWindow.studioController.setPageTooltip(!tooltipPageSwitch.on)
                                            }
                                        }
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 7
                                        Layout.topMargin: 6.5
                                        visible: !mainWindow.studioController.selectedVisual
                                        text: "Drill through"
                                        color: "#202020"
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }
                                    RowLayout {
                                        visible: !mainWindow.studioController.selectedVisual
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: visible ? 24 : 0
                                        Layout.leftMargin: 7
                                        Layout.rightMargin: 17
                                        Text { Layout.fillWidth: true; text: "Cross-report"; color: "#303030"; font.pixelSize: ThemeTokens.smallSize }
                                        Item {
                                            Layout.preferredWidth: 30
                                            Layout.preferredHeight: 16
                                            Accessible.name: "Cross-report drill-through; unavailable and off"
                                            Rectangle {
                                                anchors.fill: parent
                                                radius: 8
                                                color: "#ffffff"
                                                border.color: "#aab0b4"
                                                border.width: 1
                                                Rectangle {
                                                    width: 10
                                                    height: 10
                                                    anchors.left: parent.left
                                                    anchors.leftMargin: 2
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    radius: 5
                                                    color: "#737b80"
                                                }
                                                Text {
                                                    anchors.right: parent.right
                                                    anchors.rightMargin: 3
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    text: "Off"
                                                    color: "#4b5155"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                        }
                                    }
                                    RowLayout {
                                        objectName: "drillThroughKeepAllRow"
                                        visible: !mainWindow.studioController.selectedVisual
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: visible ? 24 : 0
                                        Layout.leftMargin: 7
                                        Layout.rightMargin: 17
                                        Text { Layout.fillWidth: true; text: "Keep all filters"; color: "#303030"; font.pixelSize: ThemeTokens.smallSize }
                                        Item {
                                            id: keepAllSwitch
                                            objectName: "drillThroughKeepAllSwitch"
                                            readonly property bool on: Boolean((mainWindow.studioController.activePageDrillThrough || {}).keepAllFilters)
                                            Layout.preferredWidth: 30
                                            Layout.preferredHeight: 16
                                            Accessible.name: "Keep all filters; " + (on ? "on" : "off")
                                            Accessible.role: Accessible.CheckBox
                                            Accessible.checked: on
                                            Rectangle {
                                                anchors.fill: parent
                                                radius: 9
                                                color: keepAllSwitch.on ? "#107c71" : "#ffffff"
                                                border.color: keepAllSwitch.on ? "#107c71" : "#aab0b4"
                                                border.width: 1
                                                Rectangle {
                                                    width: 10
                                                    height: 10
                                                    anchors.left: keepAllSwitch.on ? undefined : parent.left
                                                    anchors.right: keepAllSwitch.on ? parent.right : undefined
                                                    anchors.leftMargin: 2
                                                    anchors.rightMargin: 2
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    radius: 5
                                                    color: keepAllSwitch.on ? "#ffffff" : "#737b80"
                                                }
                                                Text {
                                                    anchors.left: keepAllSwitch.on ? parent.left : undefined
                                                    anchors.right: keepAllSwitch.on ? undefined : parent.right
                                                    anchors.leftMargin: 4
                                                    anchors.rightMargin: 3
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    text: keepAllSwitch.on ? "On" : "Off"
                                                    color: keepAllSwitch.on ? "#ffffff" : "#4b5155"
                                                    font.pixelSize: ThemeTokens.smallSize
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                onClicked: mainWindow.studioController.setDrillThroughKeepAll(!keepAllSwitch.on)
                                            }
                                        }
                                    }
                                    // UX7.7: the Drill through well of the selected page (fields dragged here, saved on the page)
                                    Rectangle {
                                        id: drillThroughWell
                                        objectName: "drillThroughWell"
                                        visible: !mainWindow.studioController.selectedVisual
                                        readonly property var fields: (mainWindow.studioController.activePageDrillThrough || {}).fields || []
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: visible ? Math.max(23, fields.length * 29 + 2) : 0
                                        Layout.topMargin: 0.5
                                        color: mainWindow.fieldDragOverItem(drillThroughWell) ? "#e6f2f0" : "#fafafa"
                                        border.width: 0
                                        Component.onCompleted: mainWindow.registerVisualWellDropTarget("__drillThrough", drillThroughWell)
                                        Component.onDestruction: mainWindow.unregisterVisualWellDropTarget(drillThroughWell)
                                        Text {
                                            anchors.fill: parent
                                            anchors.leftMargin: 8
                                            anchors.rightMargin: 6
                                            verticalAlignment: Text.AlignVCenter
                                            visible: drillThroughWell.fields.length === 0
                                            text: "Add drill-through fields here"
                                            color: "#4a5156"
                                            font.pixelSize: ThemeTokens.smallSize
                                            elide: Text.ElideRight
                                        }
                                        Canvas {
                                            anchors.fill: parent
                                            onWidthChanged: requestPaint()
                                            onHeightChanged: requestPaint()
                                            onPaint: {
                                                const ctx = getContext("2d")
                                                ctx.clearRect(0, 0, width, height)
                                                ctx.strokeStyle = "#bfc3c6"
                                                ctx.lineWidth = 1
                                                ctx.setLineDash([3, 3])
                                                ctx.strokeRect(0.5, 0.5, width - 1, height - 1)
                                            }
                                        }
                                        Column {
                                            anchors.fill: parent
                                            anchors.margins: 1
                                            Repeater {
                                                model: drillThroughWell.fields
                                                delegate: Rectangle {
                                                    required property var modelData
                                                    required property int index
                                                    width: parent.width
                                                    height: 29
                                                    color: "#ffffff"
                                                    border.color: "#e1e5e8"
                                                    RowLayout {
                                                        anchors.fill: parent
                                                        spacing: 4
                                                        Item { Layout.preferredWidth: 6; Layout.fillHeight: true }
                                                        Text {
                                                            objectName: "drillThroughField"
                                                            Layout.fillWidth: true
                                                            text: String(modelData.column)
                                                            color: "#202020"
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            elide: Text.ElideRight
                                                        }
                                                        ToolButton {
                                                            objectName: "drillThroughFieldRemove"
                                                            Layout.preferredWidth: 22
                                                            Layout.preferredHeight: 22
                                                            text: "×"
                                                            Accessible.name: "Remove " + String(modelData.column) + " from Drill through"
                                                            onClicked: mainWindow.studioController.removeDrillThroughField(index)
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    } // End of Build Visual ColumnLayout

                                    // UX6.7: Analytics pane (constant, average, min, max, median, percentile and trend lines)
                                    ColumnLayout {
                                        id: analyticsSection
                                        objectName: "analyticsSection"
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 4
                                        Layout.rightMargin: 6.5
                                        visible: mainWindow.visualizationsVisible && mainWindow.activeVisualTab === "analytics"
                                        spacing: 6
                                        property var pane: ({ hasVisual: false, supported: false, emptyText: "", kinds: [], lines: [] })
                                        function refresh() { pane = mainWindow.studioController.analyticsPane() }
                                        onVisibleChanged: if (visible) refresh()
                                        Component.onCompleted: refresh()
                                        Connections {
                                            target: mainWindow.studioController
                                            function onStateChanged() { if (analyticsSection.visible) analyticsSection.refresh() }
                                        }

                                        Rectangle { Layout.fillWidth: true; Layout.topMargin: 1; height: 1; color: "#e1e5e8" }
                                        Text {
                                            objectName: "analyticsEmptyText"
                                            Layout.fillWidth: true
                                            Layout.topMargin: 8
                                            visible: !analyticsSection.pane.supported
                                            text: String(analyticsSection.pane.emptyText)
                                            wrapMode: Text.Wrap
                                            horizontalAlignment: Text.AlignHCenter
                                            color: "#505050"
                                            font.pixelSize: ThemeTokens.smallSize
                                        }
                                        AnalyticsCombo {
                                            id: analyticsKindCombo
                                            objectName: "analyticsKindCombo"
                                            Layout.fillWidth: true
                                            visible: Boolean(analyticsSection.pane.supported)
                                            model: analyticsSection.pane.kinds || []
                                            textRole: "label"
                                            valueRole: "kind"
                                            currentIndex: count > 0 ? 0 : -1
                                            Accessible.name: "Kind of line to add"
                                            indicator: FilterChevron { }
                                            font.pixelSize: ThemeTokens.smallSize
                                        }
                                        AnalyticsButton {
                                            objectName: "analyticsAddLine"
                                            Layout.fillWidth: true
                                            visible: Boolean(analyticsSection.pane.supported)
                                            text: "Add line"
                                            enabled: analyticsKindCombo.currentIndex >= 0
                                            Accessible.name: "Add the chosen line to this visual"
                                            font.pixelSize: ThemeTokens.smallSize
                                            onClicked: mainWindow.studioController.addAnalyticsLine(String(analyticsKindCombo.currentValue))
                                        }
                                        Text {
                                            objectName: "analyticsNoLines"
                                            Layout.fillWidth: true
                                            visible: Boolean(analyticsSection.pane.supported) && (analyticsSection.pane.lines || []).length === 0
                                            text: "No lines yet. Choose a kind and select Add line."
                                            wrapMode: Text.Wrap
                                            color: "#505050"
                                            font.pixelSize: ThemeTokens.smallSize
                                        }
                                        Repeater {
                                            model: analyticsSection.pane.lines || []
                                            delegate: Rectangle {
                                                id: analyticsCard
                                                required property var modelData
                                                readonly property int lineIndex: Number(modelData.index)
                                                readonly property bool hasValueField: modelData.kind === "constant" || modelData.kind === "percentile"
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: cardColumn.implicitHeight + 12
                                                color: "#f7f7f7"
                                                border.color: "#e1e5e8"
                                                radius: 3
                                                ColumnLayout {
                                                    id: cardColumn
                                                    anchors.left: parent.left
                                                    anchors.right: parent.right
                                                    anchors.top: parent.top
                                                    anchors.margins: 6
                                                    spacing: 4
                                                    Text {
                                                        objectName: "analyticsLineName_" + analyticsCard.lineIndex
                                                        Layout.fillWidth: true
                                                        text: String(analyticsCard.modelData.name)
                                                        font.pixelSize: 11
                                                        font.weight: Font.DemiBold
                                                        color: "#323130"
                                                        wrapMode: Text.Wrap
                                                    }
                                                    Text {
                                                        objectName: "analyticsLineResult_" + analyticsCard.lineIndex
                                                        Layout.fillWidth: true
                                                        wrapMode: Text.Wrap
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        color: "#505050"
                                                        text: !analyticsCard.modelData.available ? "This visual type cannot draw this line."
                                                            : analyticsCard.modelData.ok
                                                                ? (analyticsCard.modelData.kind === "trend" ? "Drawn over the plotted points"
                                                                   : "Drawn at " + Number(analyticsCard.modelData.result).toLocaleString(Qt.locale("en_US"), "f", 2))
                                                                : String(analyticsCard.modelData.message || "Not drawn yet.")
                                                    }
                                                    GridLayout {
                                                        Layout.fillWidth: true
                                                        columns: 2
                                                        columnSpacing: 6
                                                        rowSpacing: 4
                                                        Text { visible: analyticsCard.hasValueField; Layout.preferredWidth: 56; text: analyticsCard.modelData.kind === "percentile" ? "Percentile" : "Value"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsField {
                                                            objectName: "analyticsValue_" + analyticsCard.lineIndex
                                                            visible: analyticsCard.hasValueField
                                                            Layout.fillWidth: true
                                                            height: 24
                                                            text: analyticsCard.hasValueField ? String(analyticsCard.modelData.value) : ""
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            Accessible.name: "Line value"
                                                            onEditingFinished: mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "value", text)
                                                        }
                                                        Text { Layout.preferredWidth: 56; text: "Color"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsField {
                                                            objectName: "analyticsColor_" + analyticsCard.lineIndex
                                                            Layout.fillWidth: true
                                                            height: 24
                                                            text: String(analyticsCard.modelData.color)
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            Accessible.name: "Line color"
                                                            onEditingFinished: mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "color", text)
                                                        }
                                                        Text { Layout.preferredWidth: 56; text: "Style"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsCombo {
                                                            objectName: "analyticsStyle_" + analyticsCard.lineIndex
                                                            Layout.fillWidth: true
                                                            model: ["solid", "dashed", "dotted"]
                                                            currentIndex: model.indexOf(String(analyticsCard.modelData.style))
                                                            indicator: FilterChevron { }
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            Accessible.name: "Line style"
                                                            onActivated: function(idx) { mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "style", model[idx]) }
                                                        }
                                                        Text { Layout.preferredWidth: 56; text: "Transp. %"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsField {
                                                            objectName: "analyticsTransparency_" + analyticsCard.lineIndex
                                                            Layout.fillWidth: true
                                                            height: 24
                                                            text: String(analyticsCard.modelData.transparency)
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            Accessible.name: "Line transparency"
                                                            onEditingFinished: mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "transparency", text)
                                                        }
                                                        Text { Layout.preferredWidth: 56; text: "Position"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsCombo {
                                                            objectName: "analyticsPosition_" + analyticsCard.lineIndex
                                                            Layout.fillWidth: true
                                                            model: ["front", "behind"]
                                                            currentIndex: model.indexOf(String(analyticsCard.modelData.position))
                                                            indicator: FilterChevron { }
                                                            font.pixelSize: ThemeTokens.smallSize
                                                            Accessible.name: "Line position"
                                                            onActivated: function(idx) { mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "position", model[idx]) }
                                                        }
                                                        Text { Layout.preferredWidth: 56; text: "Data label"; font.pixelSize: ThemeTokens.smallSize; color: "#514f4e" }
                                                        AnalyticsCheck {
                                                            objectName: "analyticsLabel_" + analyticsCard.lineIndex
                                                            checked: Boolean(analyticsCard.modelData.label)
                                                            Accessible.name: "Show a data label on the line"
                                                            onClicked: mainWindow.studioController.setAnalyticsLineProperty(analyticsCard.lineIndex, "label", checked)
                                                        }
                                                    }
                                                    AnalyticsButton {
                                                        objectName: "analyticsRemove_" + analyticsCard.lineIndex
                                                        Layout.fillWidth: true
                                                        text: "Remove line"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        Accessible.name: "Remove " + String(analyticsCard.modelData.name)
                                                        onClicked: mainWindow.studioController.removeAnalyticsLine(analyticsCard.lineIndex)
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        visible: mainWindow.activeVisualTab === "format"
                                        
                                        Rectangle { Layout.fillWidth: true; Layout.topMargin: 1; height: 1; color: "#e1e5e8" }
                                        
                                        Item {
                                            Layout.fillWidth: true
                                            objectName: "formatSection"
                                            Layout.preferredHeight: mainWindow.studioController.selectedVisual ? Math.max(260, visualizationsFlick.parent.height - 100) : 100
                                            Text {
                                                anchors.centerIn: parent
                                                text: "Format visual properties\n(Select visual)"
                                                horizontalAlignment: Text.AlignHCenter
                                                color: "#505050"
                                                font.pixelSize: 11
                                                visible: !mainWindow.studioController.selectedVisual
                                            }
                                            ColumnLayout {
                                                anchors.fill: parent
                                                visible: Boolean(mainWindow.studioController.selectedVisual)
                                                spacing: 4

                                                // Format sub-tabs: Visual and General
                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 32
                                                    spacing: 0

                                                    Button {
                                                        id: formatTabVisualBtn
                                                        objectName: "formatTabVisual"
                                                        Layout.fillWidth: true
                                                        Layout.preferredHeight: 30
                                                        text: "Visual"
                                                        flat: true
                                                        hoverEnabled: true
                                                        onClicked: mainWindow.activeFormatSubTab = "Visual"
                                                        background: Rectangle {
                                                            color: mainWindow.activeFormatSubTab === "Visual" ? "#f3f2f1" : (formatTabVisualBtn.hovered ? "#f8f8f8" : "transparent")
                                                            Rectangle {
                                                                anchors.bottom: parent.bottom
                                                                width: parent.width
                                                                height: 2
                                                                color: mainWindow.activeFormatSubTab === "Visual" ? "#0078d4" : "transparent"
                                                            }
                                                        }
                                                        contentItem: Text {
                                                            text: formatTabVisualBtn.text
                                                            font.pixelSize: 11
                                                            font.weight: mainWindow.activeFormatSubTab === "Visual" ? Font.DemiBold : Font.Normal
                                                            color: mainWindow.activeFormatSubTab === "Visual" ? "#0078d4" : "#323130"
                                                            horizontalAlignment: Text.AlignHCenter
                                                            verticalAlignment: Text.AlignVCenter
                                                        }
                                                    }

                                                    Button {
                                                        id: formatTabGeneralBtn
                                                        objectName: "formatTabGeneral"
                                                        Layout.fillWidth: true
                                                        Layout.preferredHeight: 30
                                                        text: "General"
                                                        flat: true
                                                        hoverEnabled: true
                                                        onClicked: mainWindow.activeFormatSubTab = "General"
                                                        background: Rectangle {
                                                            color: mainWindow.activeFormatSubTab === "General" ? "#f3f2f1" : (formatTabGeneralBtn.hovered ? "#f8f8f8" : "transparent")
                                                            Rectangle {
                                                                anchors.bottom: parent.bottom
                                                                width: parent.width
                                                                height: 2
                                                                color: mainWindow.activeFormatSubTab === "General" ? "#0078d4" : "transparent"
                                                            }
                                                        }
                                                        contentItem: Text {
                                                            text: formatTabGeneralBtn.text
                                                            font.pixelSize: 11
                                                            font.weight: mainWindow.activeFormatSubTab === "General" ? Font.DemiBold : Font.Normal
                                                            color: mainWindow.activeFormatSubTab === "General" ? "#0078d4" : "#323130"
                                                            horizontalAlignment: Text.AlignHCenter
                                                            verticalAlignment: Text.AlignVCenter
                                                        }
                                                    }
                                                }
                                                
                                                ScrollView {
                                                    Layout.fillWidth: true
                                                    Layout.fillHeight: true
                                                    clip: true
                                                    
                                                    ColumnLayout {
                                                        width: parent.width
                                                        spacing: 2
                                                        
                                                        Repeater {
                                                            model: mainWindow.studioController.activeVisualPropertyGroups
                                                            delegate: ColumnLayout {
                                                                id: formatGroupCard
                                                                required property var modelData
                                                                objectName: "formatCard_" + String(modelData.name)
                                                                visible: !modelData.tab || modelData.tab === mainWindow.activeFormatSubTab
                                                                Layout.fillWidth: true
                                                                spacing: 0

                                                                property bool cardExpanded: true
                                                                
                                                                // Group Card Header
                                                                Rectangle {
                                                                    Layout.fillWidth: true
                                                                    Layout.preferredHeight: 28
                                                                    color: "#f3f2f1"
                                                                    border.width: 0

                                                                    MouseArea {
                                                                        anchors.fill: parent
                                                                        onClicked: formatGroupCard.cardExpanded = !formatGroupCard.cardExpanded
                                                                    }

                                                                    RowLayout {
                                                                        anchors.fill: parent
                                                                        anchors.leftMargin: 8
                                                                        anchors.rightMargin: 8
                                                                        spacing: 6

                                                                        Text {
                                                                            text: formatGroupCard.cardExpanded ? "▾" : "▸"
                                                                            font.pixelSize: ThemeTokens.smallSize
                                                                            color: "#514f4e"
                                                                        }

                                                                        Text {
                                                                            Layout.fillWidth: true
                                                                            text: String(modelData.name)
                                                                            font.pixelSize: 11
                                                                            font.weight: Font.DemiBold
                                                                            color: "#323130"
                                                                            elide: Text.ElideRight
                                                                        }

                                                                        Switch {
                                                                            objectName: {
                                                                                if (modelData.name === "Data labels") return "visualPropertyToggle_show_data_labels"
                                                                                if (modelData.name === "Legend") return "visualPropertyToggle_show_legend"
                                                                                return "formatCardToggle_" + String(modelData.name)
                                                                            }
                                                                            visible: Boolean(modelData.toggleKey)
                                                                            checked: Boolean(modelData.toggleValue)
                                                                            focusPolicy: Qt.NoFocus
                                                                            implicitWidth: 32
                                                                            implicitHeight: 20
                                                                            padding: 0
                                                                            indicator: Rectangle {
                                                                                implicitWidth: 32
                                                                                implicitHeight: 16
                                                                                x: parent.width - width
                                                                                y: (parent.height - height) / 2
                                                                                radius: 8
                                                                                color: parent.checked ? "#0c5a52" : "#ffffff"
                                                                                border.color: parent.checked ? "#0c5a52" : "#605e5c"
                                                                                Rectangle {
                                                                                    x: parent.parent.checked ? parent.width - width - 2 : 2
                                                                                    y: 2
                                                                                    width: 12
                                                                                    height: 12
                                                                                    radius: 6
                                                                                    color: parent.parent.checked ? "#ffffff" : "#605e5c"
                                                                                }
                                                                            }
                                                                            function applyVisualProperty() {
                                                                                if (modelData.toggleKey) {
                                                                                    mainWindow.studioController.set_visual_property(
                                                                                        String(modelData.toggleKey), checked
                                                                                    )
                                                                                }
                                                                            }
                                                                            onToggled: applyVisualProperty()
                                                                        }

                                                                        // Additional alias item if needed for test lookups
                                                                        Switch {
                                                                            objectName: "formatCardToggle_" + String(modelData.name)
                                                                            visible: false
                                                                            checked: Boolean(modelData.toggleValue)
                                                                            focusPolicy: Qt.NoFocus
                                                                            function applyVisualProperty() {
                                                                                if (modelData.toggleKey) {
                                                                                    mainWindow.studioController.set_visual_property(
                                                                                        String(modelData.toggleKey), checked
                                                                                    )
                                                                                }
                                                                            }
                                                                            onToggled: applyVisualProperty()
                                                                        }
                                                                    }
                                                                }
                                                                
                                                                // Properties Container (collapsible)
                                                                ColumnLayout {
                                                                    Layout.fillWidth: true
                                                                    visible: formatGroupCard.cardExpanded
                                                                    spacing: 0

                                                                    Repeater {
                                                                        model: modelData.properties
                                                                        delegate: Item {
                                                                            required property var modelData
                                                                            Layout.fillWidth: true
                                                                            // UX7.2 C1: a choice is label on top, the combo under it at the full row width (side by side it left 93 px)
                                                                            Layout.preferredHeight: modelData.type === "choice" ? 56 : 32

                                                                            Text {
                                                                                id: formatPropLabel
                                                                                anchors.left: parent.left
                                                                                anchors.leftMargin: 12
                                                                                y: modelData.type === "choice" ? 5 : (parent.height - height) / 2
                                                                                text: String(modelData.label)
                                                                                font.pixelSize: ThemeTokens.smallSize
                                                                                color: "#514f4e"
                                                                            }
                                                                            
                                                                            TextField {
                                                                                objectName: "visualProperty_" + String(modelData.key)
                                                                                visible: modelData.type === "string" || modelData.type === "number" || modelData.type === "color"
                                                                                anchors.right: parent.right
                                                                                anchors.rightMargin: 8
                                                                                anchors.verticalCenter: parent.verticalCenter
                                                                                width: parent.width / 2
                                                                                height: 24
                                                                                text: String(modelData.value)
                                                                                font.pixelSize: ThemeTokens.smallSize
                                                                                function applyVisualProperty() {
                                                                                    let val = text
                                                                                    if (modelData.type === "number") val = Number(text)
                                                                                    mainWindow.studioController.set_visual_property(String(modelData.key), val)
                                                                                }
                                                                                onEditingFinished: applyVisualProperty()
                                                                            }

                                                                            Switch {
                                                                                // UX7.2 C1: a switch shows its state (the empty white check box did not)
                                                                                objectName: "visualPropertyToggle_" + String(modelData.key)
                                                                                visible: modelData.type === "boolean"
                                                                                anchors.right: parent.right
                                                                                anchors.rightMargin: 8
                                                                                anchors.verticalCenter: parent.verticalCenter
                                                                                checked: Boolean(modelData.value)
                                                                                focusPolicy: Qt.NoFocus
                                                                                padding: 0
                                                                                implicitWidth: 32
                                                                                implicitHeight: 20
                                                                                indicator: Rectangle {
                                                                                    implicitWidth: 32
                                                                                    implicitHeight: 16
                                                                                    x: parent.width - width
                                                                                    y: (parent.height - height) / 2
                                                                                    radius: 8
                                                                                    color: parent.checked ? "#0c5a52" : "#ffffff"
                                                                                    border.color: parent.checked ? "#0c5a52" : "#605e5c"
                                                                                    Rectangle {
                                                                                        x: parent.parent.checked ? parent.width - width - 2 : 2
                                                                                        y: 2
                                                                                        width: 12
                                                                                        height: 12
                                                                                        radius: 6
                                                                                        color: parent.parent.checked ? "#ffffff" : "#605e5c"
                                                                                    }
                                                                                }
                                                                                Accessible.name: String(modelData.label)
                                                                                function applyVisualProperty() {
                                                                                    mainWindow.studioController.set_visual_property(
                                                                                        String(modelData.key), checked
                                                                                    )
                                                                                }
                                                                                onClicked: applyVisualProperty()
                                                                            }

                                                                            ComboBox {
                                                                                objectName: "formatProp_" + String(modelData.key)
                                                                                visible: modelData.type === "choice"
                                                                                anchors.left: parent.left
                                                                                anchors.leftMargin: 12
                                                                                anchors.right: parent.right
                                                                                anchors.rightMargin: 8
                                                                                anchors.bottom: parent.bottom
                                                                                anchors.bottomMargin: 5
                                                                                height: 24
                                                                                model: modelData.options || []
                                                                                indicator: FilterChevron { }
                                                                                contentItem: Text {
                                                                                    leftPadding: 6
                                                                                    rightPadding: 20
                                                                                    text: parent.displayText
                                                                                    font.pixelSize: ThemeTokens.smallSize
                                                                                    color: "#323130"
                                                                                    verticalAlignment: Text.AlignVCenter
                                                                                    elide: Text.ElideRight
                                                                                }
                                                                                currentIndex: {
                                                                                    const opts = modelData.options || []
                                                                                    return opts.indexOf(String(modelData.value))
                                                                                }
                                                                                onActivated: function(idx) {
                                                                                    const opts = modelData.options || []
                                                                                    if (idx >= 0 && idx < opts.length) {
                                                                                        mainWindow.studioController.set_visual_property(
                                                                                            String(modelData.key), opts[idx]
                                                                                        )
                                                                                    }
                                                                                }
                                                                            }
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                                }
                                }
                                // End of Visualizations Main ColumnLayout
                                ToolButton {
                                    objectName: "expandVisualizationsPaneButton"
                                    visible: !mainWindow.visualizationsVisible
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    padding: 0
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: "Expand Visualizations pane"
                                    Accessible.description: "Open chart type and report visual controls."
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Visualizations"
                                    background: Rectangle {
                                        color: parent.activeFocus ? "#e5f1f8" : (parent.hovered ? "#eef3f6" : "#f8f9fa")
                                        border.color: parent.activeFocus ? "#0078D4" : "#e0e3e6"
                                    }
                                    contentItem: Item {
                                        Icon { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 9; name: "visual"; color: ThemeTokens.tealText; implicitWidth: 20; implicitHeight: 20 }
                                        Text { anchors.centerIn: parent; text: "Visualizations"; rotation: -90; color: "#42525e"; font.pixelSize: 11 }
                                    }
                                    onClicked: mainWindow.visualizationsVisible = true
                                }
                            }
                        }
                    }

                    Item {
                        Layout.preferredWidth: mainWindow.dataPaneExpanded ? 160 : 33
                        Layout.fillHeight: true
                        Rectangle {
                            anchors.fill: parent
                            color: mainWindow.dataPaneExpanded ? "#ffffff" : "#f8f9fa"
                            border.color: "#e0e3e6"
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 0
                                RowLayout {
                                    visible: mainWindow.dataPaneExpanded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 29
                                    Layout.leftMargin: 7
                                    Icon { name: "data"; color: "#60798b"; implicitWidth: 14; implicitHeight: 14 }
                                    Text { Layout.fillWidth: true; text: "Data"; color: "#354755"; font.pixelSize: ThemeTokens.paneHeaderSize; font.weight: Font.DemiBold }
                                    ToolButton {
                                        padding: 0
                                        implicitWidth: 22
                                        implicitHeight: 22
                                        objectName: "collapseDataPaneButton"
                                        onClicked: mainWindow.dataPaneExpanded = false
                                        Accessible.name: "Collapse Data pane"
                                        ToolTip.visible: hovered
                                        ToolTip.text: "Collapse Data pane"
                                        background: Rectangle { color: parent.hovered ? "#f1f4f6" : "transparent" }
                                        contentItem: Icon { name: "collapsePane"; color: "#45515a"; implicitWidth: 14; implicitHeight: 14 }
                                    }
                                }
                                ComboBox {
                                    id: reportTableSelector
                                    objectName: "reportTableSelector"
                                    visible: mainWindow.dataPaneExpanded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 24
                                    Layout.leftMargin: 7
                                    Layout.rightMargin: 7
                                    Layout.bottomMargin: 3
                                    model: mainWindow.studioController.tableCatalog.filter(function(table) {
                                        return Boolean(table.loaded) && Boolean(table.loadEnabled)
                                    })
                                    textRole: "displayName"
                                    valueRole: "sourceId"
                                    currentIndex: {
                                        const tables = mainWindow.studioController.tableCatalog.filter(function(table) {
                                            return Boolean(table.loaded) && Boolean(table.loadEnabled)
                                        })
                                        return tables.findIndex(function(table) {
                                            return String(table.sourceId) === String(mainWindow.studioController.activeTableId)
                                        })
                                    }
                                    enabled: count > 1
                                    Accessible.name: "Select table for report fields"
                                    Accessible.description: "Choose a loaded model table to browse. Table visuals can use fields from directly related tables."
                                    indicator: FilterChevron { }
                                    background: Rectangle { radius: 3; color: reportTableSelector.enabled ? "#ffffff" : "#f3f5f6"; border.color: reportTableSelector.activeFocus ? "#6b91aa" : "#cfd7dd" }
                                    contentItem: Text {
                                        leftPadding: 6
                                        rightPadding: reportTableSelector.indicator.width + 3
                                        text: reportTableSelector.displayText || "No loaded tables"
                                        color: reportTableSelector.enabled ? "#40515e" : "#7b878f"
                                        font.pixelSize: ThemeTokens.bodySize
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    delegate: ItemDelegate {
                                        required property string displayName
                                        width: reportTableSelector.width
                                        text: displayName
                                        background: Rectangle { color: highlighted ? "#e9eff3" : "#ffffff" }
                                        contentItem: Text { text: displayName; color: "#40515e"; font.pixelSize: ThemeTokens.bodySize; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                                    }
                                    onActivated: function(index) {
                                        const selected = model[index]
                                        if (selected && String(selected.sourceId) !== String(mainWindow.studioController.activeTableId))
                                            mainWindow.studioController.focusTable(String(selected.sourceId))
                                    }
                                }
                                TextField {
                                    visible: mainWindow.dataPaneExpanded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 24
                                    Layout.leftMargin: 7
                                    Layout.rightMargin: 7
                                    text: mainWindow.fieldSearchQuery
                                    objectName: "reportFieldSearch"
                                    placeholderText: "Search fields"
                                    enabled: mainWindow.studioController.sourceLoaded
                                    font.pixelSize: ThemeTokens.bodySize
                                    color: "#40515e"
                                    onTextChanged: {
                                        if (mainWindow.fieldSearchQuery !== text)
                                            mainWindow.fieldSearchQuery = text
                                        mainWindow.studioController.setFieldQuery(text)
                                    }
                                    Accessible.name: "Search data fields"
                                    background: Rectangle { radius: 3; color: "#ffffff"; border.color: "#cfd7dd" }
                                }
                                Text {
                                    visible: mainWindow.dataPaneExpanded && mainWindow.studioController.sourceLoaded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 21
                                    Layout.leftMargin: 9
                                    Layout.rightMargin: 7
                                    text: mainWindow.studioController.rowCount + " rows · " + mainWindow.studioController.columnCount + " fields"
                                    color: "#3e5260"
                                    font.pixelSize: ThemeTokens.smallSize
                                    elide: Text.ElideRight
                                    Accessible.name: text
                                }
                                Text {
                                    visible: mainWindow.dataPaneExpanded && mainWindow.studioController.sourceLoaded
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 20
                                    Layout.leftMargin: 9
                                    Layout.rightMargin: 7
                                    text: mainWindow.studioController.selectedVisual
                                            ? "Select a field, then use + to add it."
                                            : "Select a visual first, then use + to add fields."
                                    color: "#475156"
                                    font.pixelSize: ThemeTokens.smallSize
                                    wrapMode: Text.Wrap
                                    Accessible.name: text
                                }
                                ListView {
                                    visible: mainWindow.dataPaneExpanded
                                    objectName: "reportFieldsList"
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    model: mainWindow.studioController.fieldTreeFlatNodes
                                    clip: true
                                    spacing: 2
                                    delegate: ColumnLayout {
                                        id: reportNodeDelegate
                                        required property var modelData
                                        width: ListView.view.width
                                        spacing: 2
                                        readonly property var node: (modelData && typeof modelData === "object" && !Array.isArray(modelData)) ? modelData : {}
                                        readonly property string nodeKey: (modelData && typeof modelData === "object" && !Array.isArray(modelData)) ? "" : String(modelData)
                                        readonly property bool isTableNode: node.isTable !== undefined ? Boolean(node.isTable) : (nodeKey.indexOf("__table__\t") === 0)
                                        readonly property var tableParts: (!node.isTable && isTableNode) ? nodeKey.split("\t") : []
                                        readonly property string tableId: node.tableId !== undefined ? String(node.tableId) : (isTableNode ? tableParts[1] : "")
                                        readonly property string tableName: node.tableName !== undefined ? String(node.tableName) : (isTableNode ? tableParts[2] : "")
                                        readonly property bool tableExpanded: node.expanded !== undefined ? Boolean(node.expanded) : (isTableNode ? mainWindow.studioController.isTableExpanded(tableId) : false)

                                        readonly property string bindingName: isTableNode ? "" : (node.binding !== undefined ? String(node.binding) : nodeKey)
                                        readonly property string displayName: isTableNode ? "" : (node.reportDisplayLabel !== undefined ? String(node.reportDisplayLabel) : mainWindow.studioController.reportFieldDisplayLabel(bindingName))
                                        readonly property string daxName: isTableNode ? "" : (node.daxName !== undefined ? String(node.daxName) : mainWindow.measureNameForBinding(bindingName))
                                        readonly property bool daxExpanded: daxName !== "" && mainWindow.expandedMeasureName === daxName
                                        readonly property bool isCurrentTable: !isTableNode && tableId !== "" && tableId === String(mainWindow.studioController.activeTableId)

                                        // Table Header Row
                                        Rectangle {
                                            visible: reportNodeDelegate.isTableNode
                                            objectName: reportNodeDelegate.isTableNode ? "fieldTable_" + reportNodeDelegate.tableName : ""
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: reportNodeDelegate.isTableNode ? 28 : 0
                                            radius: 4
                                            color: reportTableMouseArea.containsMouse ? "#f2f6f7" : "transparent"

                                            TapHandler {
                                                acceptedButtons: Qt.RightButton
                                                onTapped: {
                                                    tableContextMenu.tableId = reportNodeDelegate.tableId
                                                    tableContextMenu.tableName = reportNodeDelegate.tableName
                                                    tableContextMenu.popup()
                                                }
                                            }

                                            MouseArea {
                                                id: reportTableMouseArea
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                acceptedButtons: Qt.LeftButton
                                                onClicked: mainWindow.studioController.setTableExpanded(reportNodeDelegate.tableId, !reportNodeDelegate.tableExpanded)
                                            }

                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 4
                                                anchors.rightMargin: 4
                                                spacing: 6

                                                Text {
                                                    text: reportNodeDelegate.tableExpanded ? "▾" : "▸"
                                                    font.pixelSize: 11
                                                    color: "#465259"
                                                }

                                                Icon {
                                                    name: "table"
                                                    implicitWidth: 16
                                                    implicitHeight: 16
                                                    color: "#107c71"
                                                }

                                                Text {
                                                    Layout.fillWidth: true
                                                    text: reportNodeDelegate.tableName
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                    color: "#25333d"
                                                    elide: Text.ElideRight
                                                }
                                            }
                                        }

                                        // Field Row
                                        RowLayout {
                                            visible: !reportNodeDelegate.isTableNode
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 6
                                            spacing: 2

                                            CheckBox {
                                                visible: !reportNodeDelegate.isTableNode
                                                objectName: !reportNodeDelegate.isTableNode ? ("fieldCheck_" + ((reportNodeDelegate.tableId !== "" && !(String(reportNodeDelegate.bindingName).indexOf("__dax_measure__:") === 0)) ? (reportNodeDelegate.tableId + "_") : "") + reportNodeDelegate.bindingName) : ""
                                                checked: reportNodeDelegate.node.inVisual !== undefined ? Boolean(reportNodeDelegate.node.inVisual) : mainWindow.studioController.isFieldInVisual(reportNodeDelegate.bindingName)
                                                enabled: Boolean(mainWindow.studioController.selectedVisual)
                                                // Small Power BI-sized box (14 px) in a 16 px wide, row-high click area;
                                                // the freed width goes to the field name.
                                                implicitWidth: 16
                                                implicitHeight: 28
                                                padding: 0
                                                spacing: 0
                                                indicator: Rectangle {
                                                    x: (parent.width - width) / 2
                                                    y: (parent.height - height) / 2
                                                    width: 14
                                                    height: 14
                                                    radius: 3
                                                    color: !parent.enabled ? "#eef1f3"
                                                           : (parent.down ? (parent.checked ? "#0b5a52" : "#d4ebe7")
                                                           : (parent.checked ? "#107c71" : "#ffffff"))
                                                    border.width: parent.visualFocus ? 2 : 1
                                                    border.color: parent.visualFocus ? "#0078d4"
                                                                  : (!parent.enabled ? "#c4ccd2"
                                                                  : (parent.checked || parent.hovered ? "#107c71" : "#8a9aa5"))
                                                    Text {
                                                        visible: parent.parent.checked
                                                        anchors.centerIn: parent
                                                        text: "✓"
                                                        color: parent.parent.enabled ? "#ffffff" : "#8a9aa5"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        font.weight: Font.Bold
                                                    }
                                                }
                                                onToggled: mainWindow.studioController.toggleFieldInVisual(reportNodeDelegate.tableId, reportNodeDelegate.bindingName, checked)
                                            }

                                            Button {
                                                id: reportFieldSelectButton
                                                visible: !reportNodeDelegate.isTableNode
                                                objectName: !reportNodeDelegate.isTableNode ? (reportNodeDelegate.isCurrentTable || reportNodeDelegate.tableId === "" || String(reportNodeDelegate.bindingName).indexOf("__dax_measure__:") === 0 ? ("reportFieldSelect_" + reportNodeDelegate.bindingName) : ("reportFieldSelect_" + reportNodeDelegate.tableId + "_" + reportNodeDelegate.bindingName)) : ""
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: 28
                                                leftPadding: 3
                                                rightPadding: 2
                                                hoverEnabled: true
                                                focusPolicy: Qt.StrongFocus
                                                Accessible.name: "Select " + reportNodeDelegate.displayName
                                                TapHandler {
                                                    acceptedButtons: Qt.RightButton
                                                    onTapped: function(eventPoint) {
                                                        mainWindow.selectedFieldBinding = reportNodeDelegate.bindingName
                                                        fieldContextMenu.fieldTableId = reportNodeDelegate.tableId
                                                        fieldContextMenu.fieldName = mainWindow.measureNameForBinding(reportNodeDelegate.bindingName) || reportNodeDelegate.bindingName
                                                        fieldContextMenu.binding = reportNodeDelegate.bindingName
                                                        mainWindow.popupAtPointer(fieldContextMenu, eventPoint.scenePosition)  // OI-167
                                                    }
                                                }
                                                Accessible.description: reportNodeDelegate.daxName !== ""
                                                        ? "Select this measure to inspect its saved DAX expression."
                                                        : "Select this field. Use Add to visual to place it in a field well."
                                                background: Rectangle {
                                                    radius: 4
                                                    color: mainWindow.selectedFieldBinding === reportNodeDelegate.bindingName ? "#e7f2ee"
                                                           : (parent.hovered ? "#f2f6f7" : "transparent")
                                                    border.color: mainWindow.selectedFieldBinding === reportNodeDelegate.bindingName ? "#c6dfd5"
                                                                  : (parent.activeFocus ? "#0078d4" : "transparent")
                                                    border.width: mainWindow.selectedFieldBinding === reportNodeDelegate.bindingName || parent.activeFocus ? 1 : 0
                                                }
                                                contentItem: RowLayout {
                                                    spacing: 3
                                                    FieldIcon {
                                                        kind: reportNodeDelegate.node.dataType !== undefined ? reportNodeDelegate.node.dataType : mainWindow.fieldDataType(reportNodeDelegate.bindingName)
                                                        Layout.preferredWidth: 18
                                                        Layout.preferredHeight: 20
                                                    }
                                                    Text {
                                                        id: reportFieldNameText
                                                        objectName: "reportFieldName_" + reportNodeDelegate.bindingName
                                                        Layout.fillWidth: true
                                                        text: reportNodeDelegate.daxName !== "" ? reportNodeDelegate.daxName : reportNodeDelegate.displayName
                                                        color: "#344553"
                                                        font.pixelSize: ThemeTokens.smallSize
                                                        elide: reportNodeDelegate.daxName !== "" ? Text.ElideMiddle : Text.ElideRight
                                                        HoverHandler { id: reportFieldNameHover }
                                                        ToolTip.visible: reportFieldNameHover.hovered && reportFieldNameText.truncated
                                                        ToolTip.text: reportFieldNameText.text
                                                    }
                                                }
                                                DragHandler {
                                                    id: reportFieldDragHandler
                                                    target: null
                                                    onActiveChanged: {
                                                        if (active) {
                                                            mainWindow.beginFieldDrag(
                                                                reportNodeDelegate.bindingName,
                                                                reportNodeDelegate.displayName,
                                                                centroid.scenePosition.x,
                                                                centroid.scenePosition.y
                                                            )
                                                        } else {
                                                            mainWindow.finishFieldDrag(reportNodeDelegate.bindingName)
                                                        }
                                                    }
                                                    onCentroidChanged: {
                                                        if (active)
                                                            mainWindow.updateFieldDragPosition(
                                                                centroid.scenePosition.x,
                                                                centroid.scenePosition.y
                                                            )
                                                    }
                                                }
                                                onClicked: {
                                                    mainWindow.selectedFieldBinding = reportNodeDelegate.bindingName
                                                    mainWindow.expandedMeasureName = reportNodeDelegate.daxExpanded ? "" : reportNodeDelegate.daxName
                                                }
                                            }

                                            ToolButton {
                                                id: fieldAddButton
                                                visible: !reportNodeDelegate.isTableNode
                                                objectName: !reportNodeDelegate.isTableNode ? (reportNodeDelegate.isCurrentTable || reportNodeDelegate.tableId === "" || String(reportNodeDelegate.bindingName).indexOf("__dax_measure__:") === 0 ? ("reportFieldAdd_" + reportNodeDelegate.bindingName) : ("reportFieldAdd_" + reportNodeDelegate.tableId + "_" + reportNodeDelegate.bindingName)) : ""
                                                text: "+"
                                                enabled: mainWindow.fieldWellOptions(reportNodeDelegate.bindingName).length > 0
                                                property string disabledReason: enabled ? ""
                                                    : (mainWindow.studioController.selectedVisual
                                                       ? "This visual has no available well for this field."
                                                       : "Select a report visual first.")
                                                Accessible.name: "Add " + reportNodeDelegate.displayName + " to selected visual"
                                                Accessible.description: enabled
                                                        ? "Choose a field well on the selected visual."
                                                        : (mainWindow.studioController.selectedVisual
                                                           ? "This visual has no available well for this field."
                                                           : "Select a report visual first.")
                                                ToolTip.visible: hovered
                                                ToolTip.text: Accessible.description
                                                implicitWidth: 20
                                                implicitHeight: 25
                                                background: Rectangle {
                                                    radius: 4
                                                    color: parent.enabled ? (parent.hovered ? "#e7f2ee" : "transparent") : "transparent"
                                                    border.color: parent.activeFocus ? "#0078d4" : "transparent"
                                                }
                                                contentItem: Text {
                                                    text: "+"
                                                    color: fieldAddButton.enabled ? "#107c71" : "#a3adb4"
                                                    font.pixelSize: 16
                                                    horizontalAlignment: Text.AlignHCenter
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                                onClicked: fieldWellMenu.popup()
                                            }
                                        }

                                        Menu {
                                            id: fieldWellMenu
                                            objectName: "reportFieldWellMenu"
                                            Repeater {
                                                model: mainWindow.fieldWellOptions(reportNodeDelegate.bindingName)
                                                delegate: MenuItem {
                                                    required property var modelData
                                                    objectName: "reportFieldWell_" + String(modelData.name)
                                                    text: "Add to " + String(modelData.label || modelData.name)
                                                    Accessible.name: text + " for " + reportNodeDelegate.displayName
                                                    onTriggered: {
                                                        mainWindow.selectedFieldBinding = reportNodeDelegate.bindingName
                                                        mainWindow.expandedMeasureName = reportNodeDelegate.daxName
                                                        mainWindow.studioController.add_field_to_well(
                                                            String(modelData.name), reportNodeDelegate.bindingName
                                                        )
                                                    }
                                                }
                                            }
                                        }

                                        Rectangle {
                                            visible: !reportNodeDelegate.isTableNode && reportNodeDelegate.daxExpanded
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 24
                                            Layout.rightMargin: 3
                                            implicitHeight: Math.min(104, daxExpressionTextDetail.implicitHeight + 10)
                                            radius: 4
                                            color: "#f6f8fa"
                                            border.color: "#e1e6e9"
                                            Text {
                                                id: daxExpressionTextDetail
                                                anchors.fill: parent
                                                anchors.margins: 5
                                                text: mainWindow.measureExpressionForBinding(reportNodeDelegate.bindingName)
                                                color: "#334b5d"
                                                font.family: "monospace"
                                                font.pixelSize: ThemeTokens.smallSize
                                                wrapMode: Text.WrapAnywhere
                                                maximumLineCount: 6
                                                elide: Text.ElideRight
                                                Accessible.name: "DAX expression for " + reportNodeDelegate.daxName
                                            }
                                        }
                                        Button {
                                            visible: !reportNodeDelegate.isTableNode && reportNodeDelegate.daxExpanded
                                            Layout.alignment: Qt.AlignRight
                                            Layout.preferredHeight: 22
                                            objectName: "reportNodeEditDax_" + reportNodeDelegate.daxName
                                            text: "Edit DAX"
                                            Accessible.name: "Edit DAX measure " + reportNodeDelegate.daxName
                                            onClicked: mainWindow.studioController.formulaBar.beginEditMeasure(reportNodeDelegate.daxName)
                                        }
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        visible: mainWindow.studioController.fieldTreeFlatNodes.length === 0
                                        text: mainWindow.studioController.sourceLoaded ? "No matching fields" : "Import a CSV, Excel, JSON, XML, or Parquet file to browse its fields."
                                        color: "#495157"
                                        font.pixelSize: ThemeTokens.smallSize
                                        wrapMode: Text.Wrap
                                    }
                                    Button {
                                        visible: !mainWindow.studioController.sourceLoaded
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        anchors.top: parent.verticalCenter
                                        anchors.topMargin: 16
                                        objectName: "dataPaneImportDataButton"
                                        text: "Import data"
                                        Accessible.name: "Import data from Data pane"
                                        background: Rectangle { radius: 3; color: parent.hovered ? "#e7f1f8" : "#f4f8fb"; border.color: "#cbdde9" }
                                        contentItem: Text { text: parent.text; color: "#2c546e"; font.pixelSize: ThemeTokens.smallSize; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                        onClicked: mainWindow.runCommand("data.importFile")
                                    }
                                }
                                ToolButton {
                                    objectName: "expandDataPaneButton"
                                    visible: !mainWindow.dataPaneExpanded
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    padding: 0
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: "Expand Data pane"
                                    Accessible.description: mainWindow.studioController.sourceLoaded
                                                            ? String(mainWindow.studioController.columnCount) + " fields available. Open searchable field list."
                                                            : "No data source loaded. Open the Data pane for import options."
                                    ToolTip.visible: hovered
                                    ToolTip.text: mainWindow.studioController.sourceLoaded
                                                  ? "Data · " + mainWindow.studioController.columnCount + " fields"
                                                  : "Data · no source"
                                    background: Rectangle {
                                        color: parent.activeFocus ? "#e5f1f8" : (parent.hovered ? "#eef3f6" : "#f8f9fa")
                                        border.color: parent.activeFocus ? "#0078D4" : "#e0e3e6"
                                    }
                                    contentItem: Item {
                                        Icon { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 10; name: "collapseLeft"; color: "#45515a"; implicitWidth: 16; implicitHeight: 16 }
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; anchors.top: parent.top; anchors.topMargin: 50; text: "Data"; rotation: -90; color: "#42525e"; font.pixelSize: ThemeTokens.smallSize }
                                    }
                                    onClicked: mainWindow.dataPaneExpanded = true
                                }
                            }
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 31
            Layout.fillHeight: false
            Layout.minimumHeight: 31
            Layout.maximumHeight: 31
            spacing: 0
            Rectangle { Layout.preferredWidth: mainWindow.navigationVisible ? 32 : 0; Layout.fillHeight: true; color: "#f8f9fa"; border.color: "#d6dbe0" }
                                RowLayout {
                                    visible: mainWindow.studioController.currentView === "Report"
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 4
                Repeater {
                    model: mainWindow.studioController.pages
                    delegate: Button {
                        required property int index
                        required property var modelData
                        objectName: "reportPageTab_" + String(modelData.name)
                        Layout.preferredWidth: Math.max(90, pageLabel.implicitWidth + 28)
                        Layout.fillHeight: true
                        text: String(modelData.name)
                        onClicked: mainWindow.studioController.setActivePage(index)
                        background: Rectangle {
                            anchors.top: parent.top
                            anchors.bottom: parent.bottom
                            anchors.topMargin: 5
                            anchors.bottomMargin: 4
                            radius: 4
                            color: index === mainWindow.studioController.activePageIndex ? "#e8eff3" : "transparent"
                            border.color: index === mainWindow.studioController.activePageIndex ? "#cedbe3" : "transparent"
                        }
                        contentItem: Item {
                            implicitWidth: pageLabel.implicitWidth
                            implicitHeight: pageLabel.implicitHeight

                            Text {
                                id: pageLabel
                                anchors.fill: parent
                                text: String(modelData.name) + (modelData.tooltip ? " (tooltip)" : "")  // UX8.5: ours: a tooltip page is marked in the tabs
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                color: modelData.hidden ? "#5f6d78" : "#3d4c59"
                                font.pixelSize: ThemeTokens.smallSize
                                font.italic: modelData.hidden
                                visible: !pageEditor.visible
                            }
                            
                            TextField {
                                id: pageEditor
                                anchors.fill: parent
                                anchors.margins: -4
                                visible: false
                                text: String(modelData.name)
                                font.pixelSize: ThemeTokens.smallSize
                                background: Rectangle { color: "white"; border.color: "#0078d4" }
                                onEditingFinished: {
                                    visible = false;
                                    mainWindow.studioController.rename_page(String(modelData.id), text);
                                }
                                Keys.onEscapePressed: { visible = false; text = String(modelData.name); }
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            acceptedButtons: Qt.RightButton
                            onClicked: function(mouse) {
                                pageMenu.popup()
                            }
                        }

                        Menu {
                            id: pageMenu
                            MenuItem {
                                text: "Rename"
                                onTriggered: {
                                    pageEditor.text = String(modelData.name)
                                    pageEditor.visible = true
                                    pageEditor.forceActiveFocus()
                                    pageEditor.selectAll()
                                }
                            }
                            MenuItem {
                                text: "Duplicate"
                                onTriggered: mainWindow.studioController.duplicate_page(String(modelData.id))
                            }
                            MenuItem {
                                text: "Move Left"
                                visible: index > 0
                                onTriggered: mainWindow.studioController.reorder_page(String(modelData.id), index - 1)
                            }
                            MenuItem {
                                text: "Move Right"
                                visible: index < mainWindow.studioController.pages.length - 1
                                onTriggered: mainWindow.studioController.reorder_page(String(modelData.id), index + 1)
                            }
                            MenuItem {
                                text: modelData.hidden ? "Unhide" : "Hide"
                                onTriggered: mainWindow.studioController.hide_page(String(modelData.id), !modelData.hidden)
                            }
                            MenuSeparator {
                                visible: mainWindow.studioController.pages.length > 1
                            }
                            MenuItem {
                                text: "Delete"
                                visible: mainWindow.studioController.pages.length > 1
                                onTriggered: mainWindow.studioController.delete_page(String(modelData.id))
                            }
                        }
                    }
                }
                ToolButton {
                    objectName: "addReportPageButton"
                    text: "+"
                    Accessible.name: "Add report page"
                    background: Rectangle { radius: 3; color: parent.hovered ? "#edf1f3" : "transparent" }
                    contentItem: Text { text: "+"; color: "#3e5263"; font.pixelSize: 15; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: mainWindow.runCommand("report.addPage")
                }
                Item { Layout.fillWidth: true }
                Text { text: mainWindow.studioController.activePageName; color: "#485158"; font.pixelSize: ThemeTokens.smallSize; Layout.rightMargin: 10 }
            }
            Item { visible: mainWindow.studioController.currentView !== "Report"; Layout.fillWidth: true }
            Rectangle { visible: reportDock.visible; Layout.preferredWidth: reportDock.width; Layout.fillHeight: true; color: "#ffffff"; border.color: "#d4d9dd" }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 22
            Layout.fillHeight: false
            Layout.minimumHeight: 22
            Layout.maximumHeight: 22
            color: "#ffffff"
            border.color: "#d4d9dd"
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 12
                spacing: 8
                Text {
                    id: statusLineText
                    objectName: "statusLineText"
                    Layout.fillWidth: true
                    text: mainWindow.studioController.statusMessage
                    color: "#465158"
                    font.pixelSize: ThemeTokens.smallSize
                    elide: Text.ElideRight
                    // P2: the full status text on hover when the narrow line elides it (no layout change)
                    HoverHandler { id: statusLineHover }
                    ToolTip.visible: statusLineHover.hovered && statusLineText.truncated
                    ToolTip.text: mainWindow.studioController.statusMessage
                }
                Text { text: mainWindow.studioController.currentView + " view"; color: "#4a5156"; font.pixelSize: ThemeTokens.smallSize }
                Rectangle { width: 1; Layout.fillHeight: true; color: "#d9dee2" }
                ToolButton {
                    id: zoomOutButton
                    objectName: "zoomOutButton"
                    visible: mainWindow.studioController.currentView === "Report"
                    text: "−"
                    padding: 0
                    implicitWidth: 20
                    implicitHeight: 18
                    Accessible.name: "Zoom out"
                    background: Rectangle { radius: 3; color: zoomOutButton.hovered ? "#edf1f3" : "transparent" }
                    contentItem: Text { text: "−"; color: "#3f5360"; font.pixelSize: 14; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: mainWindow.runCommand("view.zoomOut")
                }
                Slider {
                    id: zoomSlider
                    objectName: "reportZoomSlider"
                    visible: mainWindow.studioController.currentView === "Report"
                    Layout.preferredWidth: 105
                    from: 0.15
                    to: 1.5
                    value: mainWindow.reportZoom
                    onMoved: { mainWindow.fitZoom = false; mainWindow.reportZoom = value }
                    Accessible.name: "Report zoom"
                    background: Rectangle {
                        x: zoomSlider.leftPadding
                        y: zoomSlider.topPadding + zoomSlider.availableHeight / 2 - height / 2
                        width: zoomSlider.availableWidth
                        height: 3
                        radius: 2
                        color: "#d9dfe3"
                        Rectangle { width: zoomSlider.visualPosition * parent.width; height: parent.height; radius: 2; color: "#6f899a" }
                    }
                    handle: Rectangle {
                        x: zoomSlider.leftPadding + zoomSlider.visualPosition * (zoomSlider.availableWidth - width)
                        y: zoomSlider.topPadding + zoomSlider.availableHeight / 2 - height / 2
                        implicitWidth: 12
                        implicitHeight: 12
                        radius: 6
                        color: "#ffffff"
                        border.color: "#6f899a"
                    }
                }
                ToolButton {
                    id: zoomInButton
                    objectName: "zoomInButton"
                    visible: mainWindow.studioController.currentView === "Report"
                    text: "+"
                    padding: 0
                    implicitWidth: 20
                    implicitHeight: 18
                    Accessible.name: "Zoom in"
                    background: Rectangle { radius: 3; color: zoomInButton.hovered ? "#edf1f3" : "transparent" }
                    contentItem: Text { text: "+"; color: "#3f5360"; font.pixelSize: 14; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: mainWindow.runCommand("view.zoomIn")
                }
                Button {
                    objectName: "reportZoomPercentButton"
                    visible: mainWindow.studioController.currentView === "Report"
                    text: Math.round(mainWindow.reportZoom * 100) + "%"
                    flat: true
                    padding: 2
                    font.pixelSize: ThemeTokens.smallSize
                    Accessible.name: "Zoom percentage; activate to fit page"
                    background: Rectangle { color: "transparent" }
                    contentItem: Text { text: parent.text; color: "#46525a"; font.pixelSize: ThemeTokens.smallSize; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: mainWindow.runCommand("view.zoomFit")
                }
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        z: 9999
        visible: mainWindow.reportPdfExporting
        color: "#bfffffff"
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
        }
        Text {
            anchors.centerIn: parent
            text: "Preparing report PDF…"
            color: "#344553"
            font.pixelSize: 16
            font.weight: Font.DemiBold
        }
    }

    function hasAnyKpis() {
        const visuals = mainWindow.studioController.activePageVisuals
        for (let i = 0; i < visuals.length; ++i)
            if (String(visuals[i]).indexOf(" KPI") >= 0) return true
        return false
    }

    function hasAnyCharts() {
        const visuals = mainWindow.studioController.activePageVisuals
        return visuals.indexOf("Monthly revenue") >= 0 || visuals.indexOf("Region revenue") >= 0
    }

    onClosing: function(close) {
        if (!mainWindow.studioController.confirmClose())
            close.accepted = false
    }

    Component.onCompleted: {
        mainWindow.lastWorkspaceView = String(mainWindow.studioController.currentView)
        mainWindow.selectRibbonForView(mainWindow.lastWorkspaceView)
        Qt.callLater(mainWindow.zoomToFit)
    }
}
