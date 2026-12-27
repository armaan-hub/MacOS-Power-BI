import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

Rectangle {
    id: root
    property real frameZoom: 1  // OI-303: the page scale; a 1 px side is lost on a scaled page
    readonly property int framePx: Math.ceil(1 / Math.max(0.15, frameZoom))
    property string title: "Table"
    property string visualName: title
    property var tableData: ({ columns: [], rows: [], total_rows: 0 })
    property var columns: tableData.columns || []
    property var rows: tableData.rows || []
    property int totalRows: Number(tableData.total_rows || 0)
    property string tableError: String(tableData.error || "")
    // Total cells come from controller.visualTableTotals; an empty object means no total row.
    property var totalsData: ({})
    readonly property var totalCells: totalsData.cells || []
    // Card margins 24 + titleRow.implicitHeight + gap 7 + scroll area (header 28 + one row 26)
    // + gap 7 + total row 26 + optional gap 7 and "Showing" line height when visible.
    readonly property int totalMinHeight: Math.ceil(24 + titleRow.implicitHeight + 7 + 54 + 7 + 26
            + (showingText.visible ? 7 + showingText.implicitHeight : 0))
    readonly property bool showTotal: tableError.length === 0 && columns.length > 0 && rows.length > 0
            && totalCells.length === columns.length && root.height >= totalMinHeight
    property var activeFilters: []
    property bool selected: false
    property bool filterOnCategory: true
    signal requestedSelection(string visualName)
    signal multipleSelectionRequested(string visualName)
    signal categoryRequested(string label)
    signal contextRequested(string label, real sceneX, real sceneY)  // UX7.7: right click on a row
    // UX7.5: a table visual sorts by a column header click (ascending, then descending)
    property bool sortable: false
    property bool isMatrix: false  // OI-123: only a matrix has a Total column; a table column named "Total" is data
    readonly property string sortColumn: String(tableData.sort_column || "")
    readonly property string sortDirection: String(tableData.sort_direction || "")
    signal sortRequested(string columnName)

    function requestSelection(modifiers) {
        if ((modifiers & Qt.ShiftModifier) !== 0) {
            root.multipleSelectionRequested(root.visualName)
            return false
        }
        root.requestedSelection(root.visualName)
        return true
    }

    implicitWidth: 420
    implicitHeight: 270
    radius: 7
    color: "#ffffff"
    border.width: selected || activeFocus ? Math.max(2, root.framePx) : Math.max(1, root.framePx)
    border.color: selected ? "#0078D4" : (activeFocus ? "#718b9e" : "#d9e0e6")
    Accessible.name: title + " table"
    Accessible.description: tableError.length > 0
            ? title + ". " + tableError
            : (columns.length
               ? title + " table with " + columns.length + " columns and " + totalRows + " rows."
               : title + " table. Add fields to display data.")
    Accessible.role: Accessible.Table
    activeFocusOnTab: true
    Keys.onReturnPressed: requestedSelection(visualName)
    Keys.onSpacePressed: requestedSelection(visualName)

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 7

        RowLayout {
            id: titleRow
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: root.title
                color: "#283746"
                font.pixelSize: 14
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Text {
                text: root.selected ? "Selected" : ""
                color: "#33536b"
                font.pixelSize: 10
            }
        }

        Text {
            Layout.fillWidth: true
            visible: root.tableError.length > 0
            text: root.tableError
            color: "#8a322a"
            font.pixelSize: 11
            wrapMode: Text.Wrap
        }

        Flickable {
            id: tableView
            objectName: "tableScroll_" + root.visualName
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: root.tableError.length === 0
            clip: true
            // UX2.7 (NEW-2): columns share the full width when they are fewer than the card is wide, so the cell
            // borders reach the right edge like the row striping does. UX8.4 (CG-016): a card made smaller squeezes up to four
            // columns down to 72 px each (a floor and a count of ours; the text elides) before the table scrolls sideways, so
            // a few columns are not cut by the card edge; 130 px each is the width a wide table keeps when it does scroll.
            // UX9.2 B1 (OI-094): a matrix with Column subtotals ends in a Total column; up to five columns squeeze down to 52 px each so
            // the Total column stays in view at the default 300 px card width (the floor and the count are ours).
            readonly property bool hasTotalColumn: root.isMatrix && root.columns.length > 0 && String(root.columns[root.columns.length - 1]) === "Total"
            readonly property int fitCount: hasTotalColumn ? 5 : 4
            readonly property int fitFloor: hasTotalColumn ? 52 : 72
            readonly property bool squeezed: hasTotalColumn && columnWidth < 90  // narrow cells also take smaller side margins
            readonly property int padLeft: squeezed ? 4 : 8
            readonly property int padRight: squeezed ? 3 : 6
            readonly property real columnWidth: root.columns.length > 0
                                                ? (root.columns.length <= fitCount && Math.floor(width / root.columns.length) >= fitFloor
                                                   ? Math.floor(width / root.columns.length)
                                                   : Math.max(130, Math.floor(width / root.columns.length))) : 130
            // OI-213: a number is never cut inside: its column is at least as wide as it, up to the card's width, then it scrolls
            FontMetrics { id: cellMetrics; font.pixelSize: 11 }
            FontMetrics { id: totalMetrics; font.pixelSize: 11; font.weight: Font.DemiBold }
            function numberWidth(value, metrics) {
                const text = String(value === undefined || value === null ? "" : value)
                return /^([A-Z]{3} )?[^A-Za-z]*\d[^A-Za-z]*$/.test(text) ? Math.ceil(metrics.advanceWidth(text)) + 2 : 0
            }
            readonly property var columnWidths: {
                const count = root.columns.length
                const need = []
                let cut = false
                for (let c = 0; c < count; ++c) {
                    let widest = 0
                    for (let r = 0; r < root.rows.length; ++r)
                        widest = Math.max(widest, numberWidth((root.rows[r].values || [])[c], cellMetrics)
                                          + (root.rows[r].formats && root.rows[r].formats[c] && root.rows[r].formats[c].icon ? 22 - padLeft : 0))
                    widest = Math.max(widest, numberWidth(root.totalCells[c], totalMetrics))
                    // the margins the cell really has; the last column also keeps the room of the vertical bar, when there is one
                    need.push(widest > 0 ? widest + padLeft + padRight + (c === count - 1 && 28 + root.rows.length * 26 > height ? 10 : 0) : 0)
                    cut = cut || need[c] > columnWidth
                }
                const widths = need.map(function() { return columnWidth })
                if (!cut || width <= 0)
                    return widths
                const least = need.map(function(n) { return Math.max(n, fitFloor) })
                const total = least.reduce(function(a, b) { return a + b }, 0)
                if (total <= width)
                    return least.map(function(n) { return n + Math.floor((width - total) / count) })
                return need.map(function(n) { return Math.max(columnWidth, Math.min(n, width)) })
            }
            contentWidth: Math.max(width, columnWidths.reduce(function(a, b) { return a + b }, 0))
            function widthOf(index) {
                if (index !== root.columns.length - 1)
                    return columnWidths[index] || columnWidth
                let before = 0
                for (let c = 0; c < index; ++c)
                    before += columnWidths[c] || columnWidth
                return contentWidth - before
            }
            // UX3.3 r2: the bars are drawn over the Flickable, so the room they take is reserved here and in the last
            // column's text margin (a bar must never cover a row's text)
            readonly property bool hOverflow: contentWidth > width + 0.5
            readonly property bool vOverflow: contentHeight > height + 0.5
            readonly property real hBarRoom: hOverflow ? 10 : 0
            readonly property real vBarRoom: vOverflow ? 10 : 0
            contentHeight: 28 + root.rows.length * 26 + hBarRoom
            boundsBehavior: Flickable.StopAtBounds
            // UX3.3 (CH-016): a partly cut last row must show that the table scrolls, so the bars stay visible
            // whenever the content is larger than the view (the default policy hides them until a flick)
            ScrollBar.vertical: ScrollBar {
                objectName: "tableVScroll_" + root.visualName
                visible: tableView.vOverflow
                policy: tableView.vOverflow ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
            }
            ScrollBar.horizontal: ScrollBar {
                objectName: "tableHScroll_" + root.visualName
                visible: tableView.hOverflow
                policy: tableView.hOverflow ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
            }

            Column {
                id: tableContents
                width: tableView.contentWidth

                Rectangle {
                    width: parent.width
                    height: 28
                    color: "#eef3f6"
                    Row {
                        anchors.fill: parent
                        Repeater {
                            model: root.columns
                            delegate: Rectangle {
                                required property int index
                                required property var modelData
                                width: tableView.widthOf(index)
                                height: 28
                                color: "transparent"
                                objectName: "tableHeaderCell_" + root.visualName + "_" + index
                                readonly property bool sortedHere: root.sortable && root.sortColumn === String(modelData)
                                MouseArea {
                                    objectName: "tableHeaderSort_" + root.visualName + "_" + index
                                    anchors.fill: parent
                                    enabled: root.sortable
                                    acceptedButtons: Qt.LeftButton
                                    cursorShape: root.sortable ? Qt.PointingHandCursor : Qt.ArrowCursor
                                    onClicked: root.sortRequested(String(modelData))
                                }
                                Text {
                                    anchors.fill: parent
                                    anchors.leftMargin: tableView.padLeft
                                    anchors.rightMargin: tableView.padRight + (index === root.columns.length - 1 ? tableView.vBarRoom : 0)
                                    verticalAlignment: Text.AlignVCenter
                                    text: String(modelData) + (sortedHere ? (root.sortDirection === "desc" ? "  \u25BC" : "  \u25B2") : "")
                                    color: "#344251"
                                    font.pixelSize: 11
                                    font.weight: Font.DemiBold
                                    elide: Text.ElideRight
                                    // UX5.6: a cut value shows its full text in a tooltip on hover (Power BI: truncated text, full text on hover; from docs, not measured)
                                    readonly property string tooltipText: truncated ? text : ""
                                    HoverHandler { id: cutTextHover }
                                    ToolTip.visible: cutTextHover.hovered && truncated
                                    ToolTip.text: text
                                    ToolTip.delay: 400
                                }
                            }
                        }
                    }
                }

                Repeater {
                    model: root.rows
                    delegate: Item {
                        id: tableRow
                        objectName: "tableRow_" + root.visualName + "_" + index
                        required property int index
                        required property var modelData
                        property var rowData: modelData
                        width: tableView.contentWidth
                        height: 26

                        Rectangle {
                            anchors.fill: parent
                            color: tableRow.rowData.highlighted
                                    ? "#fff2cc"
                                    : (root.activeFilters.indexOf(String(tableRow.rowData.category)) !== -1
                                       ? "#dceef9"
                                       : (tableRow.index % 2 === 0 ? "#ffffff" : "#fafbfc"))
                        }
                        Row {
                            anchors.fill: parent
                            Repeater {
                                model: root.columns
                                delegate: Rectangle {
                                    id: dataCell
                                    required property int index
                                    // UX4.7: conditional format of this cell (Power BI Cell elements, from docs, not measured):
                                    // background colour, font colour and a data bar from the controller's per-cell result
                                    readonly property var cellFormat: (tableRow.rowData.formats && tableRow.rowData.formats[index])
                                            ? tableRow.rowData.formats[index] : null
                                    objectName: "tableCell_" + root.visualName + "_" + tableRow.index + "_" + index
                                    width: tableView.widthOf(index)
                                    height: 26
                                    color: cellFormat && cellFormat.background ? cellFormat.background : "transparent"
                                    border.width: 0.5
                                    border.color: "#e7ebef"
                                    Rectangle {
                                        objectName: "cellDataBar"
                                        visible: dataCell.cellFormat !== null && dataCell.cellFormat.bar_color !== undefined
                                        color: visible ? dataCell.cellFormat.bar_color : "transparent"
                                        x: visible ? 2 + (dataCell.width - 4) * dataCell.cellFormat.bar_start : 0
                                        y: 2
                                        height: dataCell.height - 4
                                        width: visible ? (dataCell.width - 4) * (dataCell.cellFormat.bar_end - dataCell.cellFormat.bar_start) : 0
                                    }
                                    // UX7.5: a rule icon (circle, triangle or diamond) drawn left of the value
                                    Canvas {
                                        id: cellIcon
                                        objectName: "cellIcon"
                                        readonly property string shape: dataCell.cellFormat && dataCell.cellFormat.icon ? dataCell.cellFormat.icon : ""
                                        readonly property string tint: dataCell.cellFormat && dataCell.cellFormat.icon_color ? dataCell.cellFormat.icon_color : "#344251"
                                        visible: shape.length > 0
                                        x: 6
                                        y: (dataCell.height - height) / 2
                                        width: 12
                                        height: 12
                                        onShapeChanged: requestPaint()
                                        onTintChanged: requestPaint()
                                        onPaint: {
                                            const ctx = getContext("2d")
                                            ctx.reset()
                                            ctx.fillStyle = tint
                                            ctx.beginPath()
                                            if (shape === "circle") {
                                                ctx.arc(6, 6, 5.5, 0, Math.PI * 2)
                                            } else if (shape === "triangle") {
                                                ctx.moveTo(6, 0.5); ctx.lineTo(11.5, 11.5); ctx.lineTo(0.5, 11.5)
                                            } else if (shape === "diamond") {
                                                ctx.moveTo(6, 0.5); ctx.lineTo(11.5, 6); ctx.lineTo(6, 11.5); ctx.lineTo(0.5, 6)
                                            }
                                            ctx.closePath()
                                            ctx.fill()
                                        }
                                    }
                                    Text {
                                        anchors.fill: parent
                                        anchors.leftMargin: cellIcon.visible ? 22 : tableView.padLeft
                                        anchors.rightMargin: tableView.padRight + (index === root.columns.length - 1 ? tableView.vBarRoom : 0)
                                        verticalAlignment: Text.AlignVCenter
                                        text: String(tableRow.rowData.values[index] || "")
                                        color: dataCell.cellFormat && dataCell.cellFormat.font ? dataCell.cellFormat.font : "#344251"
                                        font.pixelSize: 11
                                        elide: Text.ElideRight
                                        // UX5.6: a cut value shows its full text in a tooltip on hover (Power BI: truncated text, full text on hover; from docs, not measured)
                                        readonly property string tooltipText: truncated ? text : ""
                                        HoverHandler { id: cutTextHover }
                                        ToolTip.visible: cutTextHover.hovered && truncated
                                        ToolTip.text: text
                                        ToolTip.delay: 400
                                    }
                                }
                            }
                        }
                        MouseArea {
                            anchors.fill: parent
                            acceptedButtons: Qt.LeftButton | Qt.RightButton
                            onClicked: function(mouse) {
                                if (!root.requestSelection(mouse.modifiers))
                                    return
                                if (root.filterOnCategory && (String(tableRow.rowData.category || "")
                                        // OI-342: the blank member: an empty category beside an empty cell ("no category" rows show a value)
                                        || tableRow.rowData.category === "" && tableRow.rowData.values.indexOf("") >= 0)) {
                                    if (mouse.button === Qt.RightButton) {  // UX7.7
                                        const scene = mapToItem(null, mouse.x, mouse.y)
                                        root.contextRequested(String(tableRow.rowData.category || ""), scene.x, scene.y)
                                    } else {
                                        root.categoryRequested(String(tableRow.rowData.category || ""))
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Text {
                // UX24.B4 OI-439: in the view, but never over the 28 px header row
                x: Math.max(0, Math.round((tableView.width - width) / 2))
                y: Math.max(36, Math.round((tableView.height - height) / 2))
                visible: root.tableError.length === 0
                        && root.columns.length > 0 && root.rows.length === 0
                text: "No rows match the current filters."
                color: "#46515b"
                font.pixelSize: 11
            }
        }

        // Pinned below the scrolling rows: no MouseArea, so it never filters or selects a row.
        // Its horizontal position follows the rows; it does not scroll vertically.
        Flickable {
            id: totalsView
            objectName: "tableTotal_" + root.visualName
            Layout.fillWidth: true
            Layout.preferredHeight: 26
            Layout.minimumHeight: 26
            Layout.maximumHeight: 26
            visible: root.showTotal
            clip: true
            interactive: false
            contentWidth: tableView.contentWidth
            contentHeight: 26
            contentX: tableView.contentX

            Rectangle {
                width: totalsView.contentWidth
                height: 26
                color: "#eef3f6"
                border.width: 0.5
                border.color: "#d9e0e6"
                Row {
                    anchors.fill: parent
                    Repeater {
                        model: root.columns
                        delegate: Rectangle {
                            required property int index
                            width: tableView.widthOf(index)
                            height: 26
                            color: "transparent"
                            Text {
                                anchors.fill: parent
                                anchors.leftMargin: tableView.padLeft
                                anchors.rightMargin: tableView.padRight
                                verticalAlignment: Text.AlignVCenter
                                text: String(root.totalCells[index] || "")
                                color: "#283746"
                                font.pixelSize: 11
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                                // UX5.6: a cut value shows its full text in a tooltip on hover (Power BI: truncated text, full text on hover; from docs, not measured)
                                readonly property string tooltipText: truncated ? text : ""
                                HoverHandler { id: cutTextHover }
                                ToolTip.visible: cutTextHover.hovered && truncated
                                ToolTip.text: text
                                ToolTip.delay: 400
                            }
                        }
                    }
                }
            }
        }

        Text {
            id: showingText
            Layout.fillWidth: true
            visible: root.columns.length === 0 || root.totalRows > root.rows.length
            text: root.columns.length === 0
                    ? "Add fields to display rows."
                    : "Showing " + root.rows.length + " of " + root.totalRows + " rows."
            color: "#46515b"
            font.pixelSize: 10
            elide: Text.ElideRight
        }
    }
}
