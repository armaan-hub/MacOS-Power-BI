import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

Popup {
    id: root
    property string menuType: "commonSources"
    property var controller
    property var returnFocusItem: null
    property var navigatorTrigger: null
    property var navigatorFirstButton: null
    property var firstMenuButton: null
    property bool transferFocus: false
    readonly property var menuItems: {
        if (menuType === "commonSources")
            return [
                { label: "Excel Workbook", icon: "excel", action: "source.excel", enabled: true },
                { label: "Text/CSV", icon: "csv", action: "source.csv", enabled: true },
                { label: "JSON file", icon: "json", action: "source.json", enabled: true },
                { label: "XML file", icon: "xml", action: "source.xml", enabled: true },
                { label: "Parquet file", icon: "parquet", action: "source.parquet", enabled: true },
                { divider: true },
                { label: "More…", icon: "add", action: "data.more" }
            ]
        if (menuType === "recentSources") {
            if (controller && controller.recentSources && controller.recentSources.length > 0)
                return controller.recentSources.map(function(source, index) {
                    return { label: source.name, icon: source.kind, action: "recent." + index,
                             enabled: Boolean(source.exists),
                             detail: source.exists
                                     ? (({ csv: "Text/CSV", excel: "Excel Workbook", json: "JSON", xml: "XML", parquet: "Parquet", folder: "Folder" })[source.kind] || "File")
                                     : "Source is missing from this location" }
                })
            return [{ label: "No recent sources", icon: "history", enabled: false,
                      detail: "Your recent data sources will appear here." }]
        }
        if (menuType === "moreVisuals")
            return [
                { label: "From AppSource", icon: "apps", action: "visuals.appSource", enabled: false, detail: "External visual marketplace is not available in this local release." },
                { label: "From my files", icon: "open", action: "visuals.fromFiles", enabled: false, detail: "Custom visual import is not available in this release." }
            ]
        if (menuType === "buttons")
            return [
                { label: "Left arrow", icon: "arrow_left", action: "button.leftArrow", enabled: false, detail: "Report button objects are not available in this release." },
                { label: "Right arrow", icon: "arrow_right", action: "button.rightArrow", enabled: false, detail: "Report button objects are not available in this release." },
                { label: "Reset", icon: "reset", action: "button.reset", enabled: false, detail: "Report button objects are not available in this release." },
                { label: "Back", icon: "arrow_left", action: "button.back", detail: "Returns to the page you came from (drill-through source or previous page)." },
                { label: "Information", icon: "about", action: "button.information", enabled: false, detail: "Report button objects are not available in this release." },
                { label: "Help", icon: "help", action: "button.help", enabled: false, detail: "Report button objects are not available in this release." },
                { label: "Bookmark", icon: "bookmark", action: "button.bookmark", detail: "Applies a bookmark." },
                { label: "Blank", icon: "button", action: "button.blank", detail: "A button with no action yet; set one in Format > Action." },
                { label: "Apply all slicers", icon: "checkmark", action: "button.applySlicers", enabled: false, detail: "Report slicers are not available in this release." },
                { label: "Clear all slicers", icon: "clear", action: "button.clearSlicers", enabled: false, detail: "Report slicers are not available in this release." },
                { label: "Navigator", icon: "navigation", submenu: true, detail: "Page navigator or Bookmark navigator." }
            ]
        return []
    }

    signal actionRequested(string action, string label, var focusTarget)

    width: menuType === "buttons" ? 246 : 286
    height: Math.min(menuType === "buttons" ? 640 : 440,  // OI-136: every reason on two lines fits
                     menuList.contentHeight + padding * 2)
    padding: 5
    modal: false
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: Rectangle {
        color: "#ffffff"
        border.color: "#c8d1d7"
        radius: 4
        Rectangle {
            anchors.fill: parent
            anchors.margins: 1
            color: "transparent"
            border.color: "#f0f2f4"
            radius: 3
        }
    }

    function openAt(overlayItem, trigger, focusTarget) {
        if (!overlayItem || !trigger)
            return
        parent = overlayItem
        menuList.positionViewAtBeginning()
        returnFocusItem = focusTarget || trigger
        transferFocus = false
        const point = trigger.mapToItem(overlayItem, 0, trigger.height)
        x = Math.max(7, Math.min(overlayItem.width - width - 7, point.x))
        y = Math.max(7, Math.min(overlayItem.height - height - 7, point.y))
        open()
    }

    onMenuItemsChanged: firstMenuButton = null
    onOpened: Qt.callLater(function() {
        if (firstMenuButton && firstMenuButton.enabled)
            firstMenuButton.forceActiveFocus()
    })

    function dispatch(action, label) {
        transferFocus = true
        actionRequested(action, label, returnFocusItem)
        close()
    }

    function openNavigator(trigger) {
        navigatorTrigger = trigger
        const point = trigger.mapToItem(parent, 0, 0)
        const rightSpace = parent.width - (x + width)
        navigatorPopup.x = rightSpace >= navigatorPopup.width + 8
                             ? x + width - 4
                             : Math.max(7, x - navigatorPopup.width + 4)
        navigatorPopup.y = Math.max(7, Math.min(parent.height - navigatorPopup.height - 7, point.y - 2))
        navigatorPopup.open()
    }

    onClosed: {
        navigatorPopup.close()
        if (!transferFocus && returnFocusItem) {
            const target = returnFocusItem
            Qt.callLater(function() {
                if (target.visible)
                    target.forceActiveFocus()
            })
        }
        transferFocus = false
    }

    contentItem: ListView {
        id: menuList
        clip: true
        model: root.menuItems
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        delegate: Item {
            id: menuRow
            required property int index
            required property var modelData
            width: menuList.width
            readonly property bool wraps: root.menuType === "buttons"  // OI-136: the reason is shown whole
            height: modelData.divider ? 8 : (wraps ? Math.max(31, menuButton.implicitContentHeight + 10) : 31)
            Rectangle {
                visible: Boolean(menuRow.modelData.divider)
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                height: 1
                color: "#e1e5e8"
            }
            Button {
                id: menuButton
                objectName: "ribbonPopupItem_" + String(menuRow.modelData.action || menuRow.modelData.label || "")
                visible: !menuRow.modelData.divider
                anchors.fill: parent
                padding: 5
                enabled: menuRow.modelData.enabled !== false
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                Accessible.name: String(menuRow.modelData.label || "")
                Accessible.description: menuRow.modelData.submenu ? "Open Navigator submenu" :
                        (menuRow.modelData.detail ||
                         (menuRow.modelData.enabled === false ? "Not available in this release." :
                          "Opens this menu action."))
                background: Rectangle {
                    color: !menuButton.enabled ? "transparent"
                           : (menuButton.down ? "#e7edf1" : (menuButton.hovered || menuButton.activeFocus ? "#f0f4f6" : "transparent"))
                    radius: 3
                    border.color: menuButton.activeFocus ? "#6b9ab8" : "transparent"
                }
                Component.onCompleted: {
                    if (menuRow.index === 0 && !menuRow.modelData.divider
                            && menuRow.modelData.enabled !== false)
                        root.firstMenuButton = menuButton
                }
                contentItem: RowLayout {
                    spacing: 10
                    Icon {
                        name: String(menuRow.modelData.icon || "report")
                        color: menuRow.modelData.enabled === false ? "#a8b1b8" : "#506879"
                        implicitWidth: 18
                        implicitHeight: 18
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        Text {
                            Layout.fillWidth: true
                            text: String(menuRow.modelData.label || "")
                            color: menuRow.modelData.enabled === false ? "#87939b" : "#314450"
                            font.pixelSize: 11
                            elide: Text.ElideRight
                        }
                        Text {
                            visible: Boolean(menuRow.modelData.detail)
                            Layout.fillWidth: true
                            text: String(menuRow.modelData.detail || "")
                            color: "#495157"
                            font.pixelSize: 9
                            wrapMode: menuRow.wraps ? Text.WordWrap : Text.NoWrap
                            elide: menuRow.wraps ? Text.ElideNone : Text.ElideRight
                        }
                    }
                    Text {
                        visible: Boolean(menuRow.modelData.preview || menuRow.modelData.submenu)
                        text: menuRow.modelData.submenu ? "›" : "Preview"
                        color: menuRow.modelData.submenu ? "#60717d" : "#8a6d1d"
                        font.pixelSize: menuRow.modelData.submenu ? 17 : 9
                    }
                }
                Keys.onPressed: function(event) {
                    if (menuRow.modelData.submenu && event.key === Qt.Key_Right) {
                        root.openNavigator(menuButton)
                        event.accepted = true
                    }
                }
                onClicked: {
                    if (menuRow.modelData.submenu)
                        root.openNavigator(menuButton)
                    else if (menuRow.modelData.enabled !== false)
                        root.dispatch(String(menuRow.modelData.action || ""), String(menuRow.modelData.label || ""))
                }
            }
        }
    }

    Popup {
        id: navigatorPopup
        parent: root.parent
        width: 218
        height: 82
        padding: 4
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Rectangle { color: "#ffffff"; border.color: "#c8d1d7"; radius: 4 }
        onOpened: if (root.navigatorFirstButton) root.navigatorFirstButton.forceActiveFocus()
        onClosed: {
            if (root.visible && root.navigatorTrigger) {
                const trigger = root.navigatorTrigger
                Qt.callLater(function() {
                    if (trigger.visible)
                        trigger.forceActiveFocus()
                })
            }
        }
        contentItem: ColumnLayout {
            id: navigatorList
            spacing: 1
            Repeater {
                model: [
                    { label: "Page navigator", action: "button.pageNavigator" },
                    { label: "Bookmark navigator", action: "button.bookmarkNavigator" }
                ]
                delegate: Button {
                    id: navigatorItem
                    objectName: "ribbonNavigatorItem_" + String(modelData.action)
                    required property int index
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.preferredHeight: 36
                    Accessible.name: String(modelData.label)
                    focusPolicy: Qt.StrongFocus
                    Component.onCompleted: if (index === 0) root.navigatorFirstButton = navigatorItem
                    background: Rectangle {
                        color: navigatorItem.activeFocus || navigatorItem.hovered ? "#f0f4f6" : "transparent"
                        border.color: navigatorItem.activeFocus ? "#6b9ab8" : "transparent"
                        radius: 3
                    }
                    contentItem: Text {
                        text: String(modelData.label)
                        color: "#314450"
                        font.pixelSize: 11
                        leftPadding: 9
                        verticalAlignment: Text.AlignVCenter
                    }
                    Keys.onPressed: function(event) {
                        if (event.key === Qt.Key_Left || event.key === Qt.Key_Escape) {
                            navigatorPopup.close()
                            event.accepted = true
                        }
                    }
                    onClicked: root.dispatch(String(modelData.action), String(modelData.label))
                }
            }
        }
    }
}
