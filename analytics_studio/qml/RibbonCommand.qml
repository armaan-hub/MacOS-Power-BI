import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

Item {
    id: root
    property string label: "Command"
    property string visibleLabel: ""
    property string accessibleLabel: ""
    property string iconName: "report"
    property color iconColor: "#647382"
    property string commandId: ""
    property string description: ""
    property string unavailableReason: ""
    property bool available: true
    // UX2.6 (UI-026): why the command is greyed. The rule lives in Main.qml (commandAvailable /
    // commandUnavailableReason); a command greyed with no named rule is a permanent placeholder.
    readonly property string disabledReason: available ? ""
        : (unavailableReason.length > 0 ? unavailableReason : "Not available in Analytics Studio.")
    property bool appearanceAvailable: false
    property bool hasDropdown: false
    property bool splitGetData: false
    property bool selected: false
    property int iconSize: 22
    property int commandWidth: 34
    readonly property string widestVisibleLine: {
        const labelText = visibleLabel.length > 0 ? visibleLabel : label
        const lines = labelText.split("\n")
        let widest = ""
        for (let i = 0; i < lines.length; ++i) {
            if (lines[i].length > widest.length)
                widest = lines[i]
        }
        return widest
    }
    signal triggered(string commandId, var sourceItem)
    signal dropdownTriggered(var sourceItem)
    implicitWidth: Math.max(commandWidth, Math.ceil(labelMetrics.advanceWidth) + 12)
    implicitHeight: 68
    width: implicitWidth
    height: implicitHeight

    TextMetrics {
        id: labelMetrics
        font.pixelSize: 11
        text: root.widestVisibleLine
    }

    HoverHandler { id: hover }
    // Opens below the button so it stays inside the window under the top ribbon row (UX2.5, UI-025).
    ToolTip {
        id: commandToolTip
        objectName: "ribbonCommandToolTip"
        visible: hover.hovered
        delay: 450
        y: root.height + 2
        text: (root.label.length > 0 ? root.label : root.visibleLabel)
              + (root.description.length > 0 ? "\n" + root.description : "")
              + (root.disabledReason.length > 0 ? "\n" + root.disabledReason : "")
    }

    Button {
        id: button
        objectName: "ribbonCommand_" + root.commandId
        anchors.fill: parent
        visible: !root.splitGetData
        enabled: root.available
        hoverEnabled: true
        padding: 2
        focusPolicy: Qt.StrongFocus
        Accessible.name: root.accessibleLabel.length > 0 ? root.accessibleLabel : root.label
        Accessible.description: root.description
                                + (root.disabledReason.length > 0 ? " " + root.disabledReason : "")
        property string disabledReason: root.disabledReason
        onClicked: {
            if (root.available)
                root.triggered(root.commandId, button)
        }

        background: Rectangle {
            radius: 4
            color: !root.available ? "transparent"
                   : (button.down ? "#dfe7ed" : (button.hovered || root.selected ? "#edf1f5" : "transparent"))
            border.width: button.activeFocus ? 2 : (root.selected ? 1 : 0)
            border.color: button.activeFocus ? "#426b8b" : (root.selected ? "#c4d1db" : "transparent")
        }

        contentItem: ColumnLayout {
            spacing: 1
            Icon {
                Layout.alignment: Qt.AlignHCenter
                name: root.iconName
                color: root.selected ? "#0078D4" : root.iconColor
                opacity: root.available || root.appearanceAvailable ? 1 : 0.78
                implicitWidth: root.iconSize
                implicitHeight: root.iconSize
            }
            Text {
                Layout.fillWidth: true
                Layout.preferredHeight: 30
                Layout.minimumHeight: 30
                Layout.maximumHeight: 30
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                text: root.visibleLabel.length > 0 ? root.visibleLabel : root.label
                color: root.available || root.appearanceAvailable ? "#283a48" : "#65717b"
                font.pixelSize: 11
                maximumLineCount: 2
                wrapMode: Text.WordWrap
            }
            Text {
                visible: root.hasDropdown
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredHeight: root.hasDropdown ? 8 : 0
                Layout.minimumHeight: root.hasDropdown ? 8 : 0
                Layout.maximumHeight: root.hasDropdown ? 8 : 0
                text: "⌄"
                color: root.available || root.appearanceAvailable ? ThemeTokens.text : ThemeTokens.textSecondary
                font.pixelSize: 9
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
        }
    }

    Column {
        anchors.fill: parent
        visible: root.splitGetData
        spacing: 0

        Button {
            id: getDataPrimaryButton
            objectName: "ribbonCommandPrimary_" + root.commandId
            width: parent.width
            height: 41
            enabled: root.available
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            property string disabledReason: root.disabledReason
            Accessible.name: "Get data"
            Accessible.description: "Open the full Get Data connector picker."
            onClicked: if (root.available) root.triggered(root.commandId, getDataPrimaryButton)
            background: Rectangle {
                radius: 4
                color: getDataPrimaryButton.down ? "#dfe7ed"
                       : (getDataPrimaryButton.hovered ? "#edf1f5" : "transparent")
                border.width: getDataPrimaryButton.activeFocus ? 2 : 0
                border.color: "#426b8b"
            }
            contentItem: Icon {
                name: root.iconName
                color: root.iconColor
                implicitWidth: root.iconSize
                implicitHeight: root.iconSize
            }
        }

        Button {
            id: getDataMenuButton
            objectName: "ribbonCommandMenu_" + root.commandId
            width: parent.width
            height: parent.height - getDataPrimaryButton.height
            padding: 0
            leftPadding: 0
            rightPadding: 0
            enabled: root.available
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            property string disabledReason: root.disabledReason
            Accessible.name: "Common data sources"
            Accessible.description: "Open the common data sources menu."
            onClicked: if (root.available) root.dropdownTriggered(getDataMenuButton)
            background: Rectangle {
                radius: 3
                color: getDataMenuButton.down ? "#dfe7ed"
                       : (getDataMenuButton.hovered ? "#edf1f5" : "transparent")
                border.width: getDataMenuButton.activeFocus ? 2 : 0
                border.color: "#426b8b"
            }
            contentItem: RowLayout {
                spacing: 1
                Text {
                    objectName: "ribbonGetDataLabel"
                    // Decorative copy of the primary button's name; the driver's text= locator skips it (UX2.5 fix r3).
                    property bool driverDecorative: true
                    Layout.fillWidth: true
                    text: "Get data"
                    color: "#283a48"
                    font.pixelSize: 11  // UX3.6 UI-025: the same size as the other ribbon labels (11 px)
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    wrapMode: Text.NoWrap
                    maximumLineCount: 1
                }
                Text {
                    text: "⌄"
                    color: ThemeTokens.text
                    font.pixelSize: 9
                    verticalAlignment: Text.AlignVCenter
                    rightPadding: 1
                }
            }
        }
    }
}
