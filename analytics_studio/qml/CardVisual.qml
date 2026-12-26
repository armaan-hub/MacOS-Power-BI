import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

Rectangle {
    id: root
    property real frameZoom: 1  // OI-303: the page scale; a 1 px side is lost on a scaled page
    readonly property int framePx: Math.ceil(1 / Math.max(0.15, frameZoom))
    property string title: "Card"
    property string visualName: title
    property var cardData: ({ label: "", value: "Add a field", aggregation: "", highlight_value: "", has_highlights: false })
    readonly property string detailLabel: !cardData.label
            ? ""
            : String(cardData.aggregation) === "Measure"
                ? String(cardData.label)
                : String(cardData.aggregation) + " of " + String(cardData.label)
    property color valueColor: "#0078D4"
    function tileLabel(tile) {
        return String(tile.aggregation) === "Measure" || String(tile.aggregation) === ""
            ? String(tile.label) : String(tile.aggregation) + " of " + String(tile.label)
    }
    // UX7.6: the Multi-row card (rows of values) and a card with several fields (one callout tile per field).
    readonly property string kind: String(cardData.kind || "")
    readonly property bool showsRows: kind === "multiRow"
    readonly property bool showsMessage: kind === "message" || (showsRows && String(cardData.message || "") !== "")
    readonly property bool showsTiles: kind === "tiles"
    readonly property var tileItems: showsTiles && cardData.tiles ? cardData.tiles : []
    readonly property real calloutSize: Number(cardData.calloutSize || (showsRows ? 17 : 24))
    readonly property bool labelShown: cardData.showLabel === undefined ? true : Boolean(cardData.showLabel)
    readonly property bool tilesInColumn: String(cardData.layout || "Row") === "Column"
    readonly property var rowItems: showsRows && cardData.rows ? cardData.rows : []
    property bool selected: false
    signal requestedSelection(string visualName)
    signal multipleSelectionRequested(string visualName)

    function requestSelection(modifiers) {
        if ((modifiers & Qt.ShiftModifier) !== 0) {
            root.multipleSelectionRequested(root.visualName)
            return false
        }
        root.requestedSelection(root.visualName)
        return true
    }

    implicitWidth: 250
    implicitHeight: 150
    radius: 7
    color: "#ffffff"
    border.width: selected || activeFocus ? Math.max(2, root.framePx) : Math.max(1, root.framePx)
    border.color: selected ? "#0078D4" : (activeFocus ? "#718b9e" : "#d9e0e6")
    Accessible.name: title + ": " + String(cardData.value || "")
    Accessible.description: root.detailLabel || "Card visual. Add a field to show a value."
    Accessible.role: Accessible.Button
    activeFocusOnTab: true
    Keys.onReturnPressed: requestedSelection(visualName)
    Keys.onSpacePressed: requestedSelection(visualName)

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 3

        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: root.title
                color: "#283746"
                font.pixelSize: 13
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Text {
                text: root.selected ? "Selected" : ""
                color: "#33536b"
                font.pixelSize: 10
            }
        }

        Item { Layout.fillHeight: true; visible: root.kind === "" }
        Text {
            visible: root.kind === ""
            Layout.fillWidth: true
            text: String(root.cardData.value || "—")
            color: root.valueColor
            font.pixelSize: Math.min(34, Math.max(18, root.height * 0.23))
            font.weight: Font.DemiBold
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            // OI-213: a number shrinks down to 12 px before it is cut; a cut one shows in full on hover
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 12
            elide: Text.ElideRight
            HoverHandler { id: valueHover }
            ToolTip.visible: valueHover.hovered && truncated
            ToolTip.text: text
            ToolTip.delay: 400
        }
        Text {
            Layout.fillWidth: true
            visible: root.kind === "" && Boolean(root.cardData.label)
            text: root.detailLabel
            color: "#46515b"
            font.pixelSize: 10
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
        }
        Text {
            Layout.fillWidth: true
            visible: root.kind === "" && Boolean(root.cardData.has_highlights)
            text: "Selected: " + String(root.cardData.highlight_value || "—")
            color: "#46515b"
            font.pixelSize: 10
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
        }
        Item { Layout.fillHeight: true; visible: root.kind === "" }

        Text {
            objectName: "cardMessage_" + root.visualName
            visible: root.showsMessage
            Layout.fillWidth: true
            Layout.fillHeight: true
            text: String(root.cardData.message || "")
            color: "#46515b"
            font.pixelSize: 12
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }

        // Card with several fields: one callout tile per field (value large, the field name under it), in a row that wraps or in a column.
        Flickable {
            id: tilesFlick
            objectName: "cardTilesFlick_" + root.visualName
            visible: root.showsTiles
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: tilesFlow.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {
                policy: tilesFlick.contentHeight > tilesFlick.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                width: 6
            }
            Flow {
                id: tilesFlow
                width: tilesFlick.width - 8
                spacing: 8
                readonly property int columns: root.tilesInColumn
                    ? 1
                    : Math.max(1, Math.min(root.tileItems.length, Math.floor((width + spacing) / (Math.max(90, root.calloutSize * 3.2) + spacing))))
                Repeater {
                    model: root.tileItems
                    delegate: Rectangle {
                        id: calloutTile
                        required property int index
                        required property var modelData
                        objectName: "cardTile_" + root.visualName + "_" + index
                        width: (tilesFlow.width - tilesFlow.spacing * (tilesFlow.columns - 1)) / tilesFlow.columns
                        height: tileContent.implicitHeight + 14
                        radius: 4
                        color: "#f6f8fa"
                        border.width: 1
                        border.color: "#e3e8ec"
                        Column {
                            id: tileContent
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.margins: 6
                            spacing: 1
                            Text {
                                objectName: "cardTileValue_" + root.visualName + "_" + calloutTile.index
                                width: parent.width
                                text: String(calloutTile.modelData.value)
                                color: root.valueColor
                                font.pixelSize: root.calloutSize
                                font.weight: Font.DemiBold
                                horizontalAlignment: Text.AlignHCenter
                                fontSizeMode: root.cardData.calloutSize === undefined ? Text.HorizontalFit : Text.FixedSize  // a set size stays
                                minimumPixelSize: 12
                                elide: Text.ElideRight
                                HoverHandler { id: tileHover }
                                ToolTip.visible: tileHover.hovered && truncated
                                ToolTip.text: text
                                ToolTip.delay: 400
                            }
                            Text {
                                objectName: "cardTileLabel_" + root.visualName + "_" + calloutTile.index
                                visible: root.labelShown
                                width: parent.width
                                text: root.tileLabel(calloutTile.modelData)  // OI-079: "<Aggregation> of <Field>" as the one-value card writes it
                                color: "#46515b"
                                font.pixelSize: 10
                                horizontalAlignment: Text.AlignHCenter
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }
        }

        // Multi-row card: one row per value of the text field; the rows scroll when they do not fit.
        Flickable {
            id: rowsFlick
            objectName: "multiRowFlick_" + root.visualName
            visible: root.showsRows && !root.showsMessage
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: rowsColumn.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {
                policy: rowsFlick.contentHeight > rowsFlick.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                width: 6
            }
            Column {
                id: rowsColumn
                width: rowsFlick.width - 8
                spacing: 6
                Repeater {
                    model: root.rowItems
                    delegate: Rectangle {
                        id: cardRow
                        required property int index
                        required property var modelData
                        objectName: "multiRow_" + root.visualName + "_" + index
                        width: rowsColumn.width
                        height: rowContent.implicitHeight + 10
                        radius: 4
                        color: "#ffffff"  // OI-344: the value colour reads 4.53:1 on white (4.25:1 on the old grey)
                        border.width: 1
                        border.color: "#e3e8ec"
                        Column {
                            id: rowContent
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.margins: 8
                            spacing: 2
                            Text {
                                objectName: "multiRowTitle_" + root.visualName + "_" + cardRow.index
                                visible: String(cardRow.modelData.title) !== ""
                                width: parent.width
                                text: String(cardRow.modelData.title)
                                color: "#283746"
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }
                            Flow {
                                width: parent.width
                                spacing: 14
                                Repeater {
                                    model: cardRow.modelData.cells
                                    delegate: Column {
                                        id: rowCell
                                        required property int index
                                        required property var modelData
                                        spacing: 0
                                        Text {
                                            objectName: "multiRowValue_" + root.visualName + "_" + cardRow.index + "_" + rowCell.index
                                            text: String(rowCell.modelData.value)
                                            color: root.valueColor
                                            font.pixelSize: root.calloutSize
                                            font.weight: Font.DemiBold
                                            width: Math.min(implicitWidth, rowContent.width)
                                            fontSizeMode: root.cardData.calloutSize === undefined ? Text.HorizontalFit : Text.FixedSize
                                            minimumPixelSize: 12
                                            elide: Text.ElideRight
                                            HoverHandler { id: rowValueHover }
                                            ToolTip.visible: rowValueHover.hovered && truncated
                                            ToolTip.text: text
                                            ToolTip.delay: 400
                                        }
                                        Text {
                                            objectName: "multiRowLabel_" + root.visualName + "_" + cardRow.index + "_" + rowCell.index
                                            visible: root.labelShown
                                            text: String(rowCell.modelData.label)
                                            color: "#46515b"
                                            font.pixelSize: 10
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

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton
        onClicked: function(mouse) { root.requestSelection(mouse.modifiers) }
    }
}
