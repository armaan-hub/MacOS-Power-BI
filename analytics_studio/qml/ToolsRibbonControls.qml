import QtQuick 6.5
import QtQuick.Controls 6.5
import QtQuick.Layouts 6.5

// Controls inside the contextual "Table tools" and "Measure tools" ribbon tabs that are not
// plain buttons: the Name box, Home table, Format and Data category.  Anything the model does
// not support yet is shown disabled with a tooltip that says so.
Item {
    id: root
    property string kind: ""
    property var studio: null
    property string selectedBinding: ""
    readonly property var bar: studio ? studio.formulaBar : null
    readonly property var loadedTables: studio ? studio.tableCatalog.filter(function(table) {
        return Boolean(table.loaded) && Boolean(table.loadEnabled)
    }) : []
    readonly property string measureName: {
        if (!studio)
            return ""
        if (bar.active && bar.mode === "measure")
            return bar.name
        if (!studio.visualFieldIsMeasure(selectedBinding))
            return ""
        const label = String(studio.visualFieldLabel(selectedBinding))
        return label.indexOf("Measure · ") === 0 ? label.slice(10) : label
    }
    readonly property string unsupportedFormat: "Measure number formats are not supported yet."
    readonly property string unsupportedColumnFormat: "Column number formats are not supported yet."

    readonly property string columnName: {
        if (!studio)
            return ""
        if (studio.visualFieldIsMeasure && studio.visualFieldIsMeasure(selectedBinding))
            return ""
        const label = String(studio.visualFieldLabel ? studio.visualFieldLabel(selectedBinding) : selectedBinding)
        return (studio.headers || []).indexOf(label) >= 0 ? label : ""
    }

    readonly property var activeTableItem: {
        if (!studio)
            return null
        const catalog = studio.tableCatalog || []
        const currentId = String(studio.activeTableId || "")
        for (let i = 0; i < catalog.length; ++i) {
            if (String(catalog[i].id) === currentId)
                return catalog[i]
        }
        return catalog.length > 0 ? catalog[0] : null
    }

    readonly property string activeModelTableId: {
        return activeTableItem ? String(activeTableItem.id || "") : (studio ? String(studio.activeTableId || "") : "")
    }

    readonly property string columnType: {
        if (!studio || columnName === "")
            return "text"
        const types = studio.columnTypes || []
        for (let i = 0; i < types.length; ++i) {
            if (String(types[i].column) === columnName)
                return String(types[i].type || "text")
        }
        return "text"
    }

    // M1: the column holds converted cells of the open large-data table (the controller's list; empty otherwise)
    readonly property bool columnStoreConverted: studio && studio.storeConvertedColumns
        ? studio.storeConvertedColumns.indexOf(columnName) >= 0 : false

    readonly property bool hasTypeChangeSlot: studio !== null && studio !== undefined && typeof studio.setColumnType === "function"

    readonly property bool canEditColumnSummarization: {
        if (!studio || columnName === "" || !activeTableItem)
            return false
        const headers = activeTableItem.headers || studio.headers || []
        const isLoaded = headers.indexOf(columnName) >= 0
        const isNumeric = ["whole_number", "decimal_number"].indexOf(columnType) >= 0
        const calculated = activeTableItem.calculatedColumns || []
        const isCalculated = calculated.some(function(item) {
            return String(item.name) === columnName
        })
        return isLoaded && isNumeric && !isCalculated
    }

    readonly property string currentColumnSummarization: {
        if (!activeTableItem || !activeTableItem.columnSummarizations)
            return "auto"
        return String(activeTableItem.columnSummarizations[columnName] || "auto")
    }

    readonly property bool canEditColumnSortBy: {
        if (!studio || columnName === "" || !activeTableItem)
            return false
        const headers = activeTableItem.headers || studio.headers || []
        const isLoaded = headers.indexOf(columnName) >= 0
        const calculated = activeTableItem.calculatedColumns || []
        const isCalculated = calculated.some(function(item) {
            return String(item.name) === columnName
        })
        return isLoaded && !isCalculated
    }

    readonly property string currentColumnSortBy: {
        if (!activeTableItem || !activeTableItem.columnSortBy)
            return ""
        return String(activeTableItem.columnSortBy[columnName] || "")
    }

    readonly property var columnSortOptions: {
        var options = [{ "label": "No sort by column", "value": "", "enabled": true }]
        if (canEditColumnSortBy && activeTableItem) {
            var headers = activeTableItem.headers || studio.headers || []
            var calculated = activeTableItem.calculatedColumns || []
            for (var index = 0; index < headers.length; ++index) {
                var header = String(headers[index])
                var isCalculated = calculated.some(function(item) {
                    return String(item.name) === header
                })
                if (header !== columnName && !isCalculated)
                    options.push({ "label": header, "value": header, "enabled": true })
            }
            if (currentColumnSortBy !== ""
                    && options.every(function(item) {
                        return String(item.value) !== currentColumnSortBy
                    })) {
                options.push({
                    "label": currentColumnSortBy + " (unavailable)",
                    "value": currentColumnSortBy,
                    "enabled": false
                })
            }
        }
        return options
    }

    implicitWidth: kind === "measureStructure" ? structure.implicitWidth
                   : (kind === "measureFormatting" ? formatting.implicitWidth
                      : (kind === "measureProperties" ? properties.implicitWidth
                         : (kind === "tableStructure" ? tableStructure.implicitWidth
                            : (kind === "columnStructure" ? columnStructure.implicitWidth
                               : (kind === "columnFormatting" ? columnFormatting.implicitWidth
                                  : (kind === "columnProperties" ? columnProperties.implicitWidth
                                     : (kind === "columnSort" ? columnSort.implicitWidth
                                        : (kind === "columnGroups" ? columnGroups.implicitWidth : 0))))))))
    implicitHeight: 60

    GridLayout {
        id: structure
        visible: root.kind === "measureStructure"
        columns: 2
        columnSpacing: 6
        rowSpacing: 4
        Text { text: "Name"; color: "#344553"; font.pixelSize: 11 }
        TextField {
            id: nameBox
            objectName: "measureNameBox"
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            font.pixelSize: 11
            padding: 3
            text: root.measureName
            enabled: root.bar !== null && root.bar.active
            Accessible.name: "Measure name"
            HoverHandler { id: nameHover }
            ToolTip.visible: nameHover.hovered && !enabled
            ToolTip.text: "Select a measure to rename it."
            background: Rectangle { color: nameBox.enabled ? "#ffffff" : "#f3f5f6"; border.color: nameBox.activeFocus ? "#6b91aa" : "#cfd7dd" }
            onEditingFinished: {
                if (enabled && text !== root.bar.name)
                    root.bar.setName(text)
            }
        }
        Text { text: "Home table"; color: "#344553"; font.pixelSize: 11 }
        ComboBox {
            id: homeTable
            objectName: "measureHomeTableBox"
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            font.pixelSize: 11
            model: root.loadedTables
            textRole: "name"
            enabled: root.bar !== null && root.bar.active && root.loadedTables.length > 1
            currentIndex: {
                const id = root.bar ? String(root.bar.homeTableId) : ""
                return root.loadedTables.findIndex(function(table) { return String(table.id) === id })
            }
            displayText: root.bar ? root.bar.tableName : ""
            Accessible.name: "Home table"
            background: Rectangle { color: homeTable.enabled ? "#ffffff" : "#f3f5f6"; border.color: "#cfd7dd" }
            onActivated: function(index) { root.bar.setHomeTable(String(root.loadedTables[index].id)) }
        }
    }

    GridLayout {
        id: formatting
        visible: root.kind === "measureFormatting"
        columns: 6
        columnSpacing: 4
        rowSpacing: 4
        // The saved format of the measure in the bar ("" is General), read back into the controls.
        readonly property string savedFormat: root.bar ? String(root.bar.formatString) : ""
        readonly property bool formatOn: root.bar !== null && root.bar.formatEnabled
        readonly property bool hasFormat: savedFormat !== ""
        readonly property bool percentOn: savedFormat.slice(-1) === "%"
        readonly property string coreFormat: percentOn ? savedFormat.slice(0, -1) : savedFormat
        readonly property int decimalCount: coreFormat.indexOf(".") >= 0 ? coreFormat.length - coreFormat.indexOf(".") - 1 : 0
        readonly property bool separatorOn: coreFormat.indexOf(",") >= 0
        readonly property int choiceIndex: !hasFormat ? 0 : (percentOn ? 3 : (decimalCount === 0 ? 1 : 2))
        readonly property string controlReason: !formatOn ? String(root.bar ? root.bar.formatReason : "")
                                                          : (hasFormat ? "" : "Choose a number format first.")
        // Only patterns dax_format.is_measure_format accepts are built here; the engine refuses anything else.
        function pattern(separator, decimals, percent) {
            return (separator ? "#,0" : "0") + (decimals > 0 ? "." + "0".repeat(decimals) : "") + (percent ? "%" : "")
        }
        function choicePattern(index) {
            if (index === 1) return pattern(true, 0, false)
            if (index === 2) return pattern(true, 2, false)
            if (index === 3) return pattern(false, 2, true)
            return ""
        }
        function apply(format) {
            if (root.bar && root.studio)
                root.studio.setMeasureFormat(String(root.bar.originalName), format)
        }
        Text { text: "Format"; color: "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: formatBox
            objectName: "measureFormatBox"
            property string disabledReason: root.bar ? String(root.bar.formatReason) : ""
            Layout.columnSpan: 5
            Layout.preferredWidth: 150
            Layout.preferredHeight: 24
            enabled: formatting.formatOn
            model: ["General", "Whole number", "Decimal number", "Percentage"]
            currentIndex: formatting.choiceIndex
            Accessible.name: "Format"
            Accessible.description: formatBox.disabledReason
            HoverHandler { id: formatHover }
            ToolTip.visible: formatHover.hovered
            ToolTip.text: formatBox.enabled
                ? "Applies to cards, tables, matrix, measure lists and chart value labels. Axis numbers, pie shares and large-table charts do not use it."
                : formatBox.disabledReason
            background: Rectangle { color: formatBox.enabled ? "#ffffff" : "#f3f5f6"; border.color: "#dfe3e5" }
            onActivated: function(index) {
                // Re-picking the shown choice changes nothing (keeps its decimals and separator).
                if (index !== formatting.choiceIndex)
                    formatting.apply(formatting.choicePattern(index))
                formatBox.currentIndex = Qt.binding(function() { return formatting.choiceIndex })
            }
        }
        Text { text: "Decimals"; color: "#8d969c"; font.pixelSize: 11 }
        SpinBox {
            id: decimalBox
            objectName: "measureDecimalBox"
            Layout.columnSpan: 2
            Layout.preferredWidth: 100
            Layout.preferredHeight: 24
            from: 0
            to: 15
            editable: true
            enabled: formatting.formatOn && formatting.hasFormat
            value: formatting.decimalCount
            // Typed text that is not committed yet belongs to the measure and format it was typed for.
            // Ribbon buttons take no click focus on macOS, so the box can commit after another measure is shown.
            property string typedFor: ""
            readonly property string owner: root.bar ? root.bar.originalName + "\n" + root.bar.formatString : ""
            function liveOwner() {
                // Reads the bar directly: bindings may not have caught up when focus leaves the box.
                return root.bar && root.bar.formatEnabled
                    ? String(root.bar.originalName) + "\n" + String(root.bar.formatString) : ""
            }
            function discardTyped() {
                typedFor = ""
                // Not displayText: Qt also updates that while the user types.
                contentItem.text = Qt.binding(function() {
                    return decimalBox.textFromValue(decimalBox.value, decimalBox.locale)
                })
            }
            onOwnerChanged: discardTyped()
            valueFromText: function(text, locale) {
                const mine = typedFor !== "" && typedFor === liveOwner() && text !== ""
                Qt.callLater(decimalBox.discardTyped)  // show the saved decimals again
                return mine ? Number.fromLocaleString(locale, text) : decimalBox.value
            }
            Connections {
                target: decimalBox.contentItem
                function onTextEdited() { decimalBox.typedFor = decimalBox.liveOwner() }
            }
            Accessible.name: "Decimal places"
            Accessible.description: formatting.controlReason
            HoverHandler { id: decimalHover }
            ToolTip.visible: decimalHover.hovered && formatting.controlReason !== ""
            ToolTip.text: formatting.controlReason
            onValueModified: {
                if (formatting.formatOn && formatting.hasFormat)
                    formatting.apply(formatting.pattern(formatting.separatorOn, value, formatting.percentOn))
                decimalBox.value = Qt.binding(function() { return formatting.decimalCount })
            }
        }
        Button {
            id: currencyButton
            objectName: "measureFormatButton"
            Layout.preferredWidth: 28
            Layout.preferredHeight: 22
            enabled: false
            padding: 0
            text: "$"
            Accessible.name: "Format $"
            Accessible.description: root.unsupportedFormat
            HoverHandler { id: currencyHover }
            ToolTip.visible: currencyHover.hovered
            ToolTip.text: root.unsupportedFormat
            background: Rectangle { color: "transparent" }
            contentItem: Text {
                text: currencyButton.text
                color: "#a8afb5"
                font.pixelSize: 12
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
        }
        Button {
            id: percentButton
            objectName: "measureFormatPercentButton"
            Layout.preferredWidth: 28
            Layout.preferredHeight: 22
            checkable: true
            enabled: formatting.formatOn && formatting.hasFormat
            checked: formatting.percentOn
            padding: 0
            text: "%"
            Accessible.name: "Percentage"
            HoverHandler { id: percentHover }
            ToolTip.visible: percentHover.hovered && formatting.controlReason !== ""
            ToolTip.text: formatting.controlReason
            onClicked: {
                decimalBox.discardTyped()
                formatting.apply(formatting.pattern(formatting.separatorOn, formatting.decimalCount, !formatting.percentOn))
                percentButton.checked = Qt.binding(function() { return formatting.percentOn })
            }
        }
        Button {
            id: separatorButton
            objectName: "measureFormatSeparatorButton"
            Layout.preferredWidth: 28
            Layout.preferredHeight: 22
            checkable: true
            enabled: formatting.formatOn && formatting.hasFormat
            checked: formatting.separatorOn
            padding: 0
            text: ","
            Accessible.name: "Thousands separator"
            HoverHandler { id: separatorHover }
            ToolTip.visible: separatorHover.hovered && formatting.controlReason !== ""
            ToolTip.text: formatting.controlReason
            onClicked: {
                decimalBox.discardTyped()
                formatting.apply(formatting.pattern(!formatting.separatorOn, formatting.decimalCount, formatting.percentOn))
                separatorButton.checked = Qt.binding(function() { return formatting.separatorOn })
            }
        }
    }

    RowLayout {
        id: properties
        visible: root.kind === "measureProperties"
        spacing: 6
        Text { text: "Data category"; color: "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: categoryBox
            objectName: "measureDataCategoryBox"
            property string disabledReason: "Data categories are not supported yet."
            Layout.preferredWidth: 120
            Layout.preferredHeight: 24
            enabled: false
            model: []
            displayText: ""
            Accessible.name: "Data category"
            Accessible.description: "Data categories are not supported yet."
            HoverHandler { id: categoryHover }
            ToolTip.visible: categoryHover.hovered
            ToolTip.text: "Data categories are not supported yet."
            background: Rectangle { color: "#f3f5f6"; border.color: "#dfe3e5" }
        }
    }

    RowLayout {
        id: tableStructure
        visible: root.kind === "tableStructure"
        spacing: 6
        Text { text: "Table"; color: "#344553"; font.pixelSize: 11 }
        Text {
            objectName: "tableToolsTableName"
            Layout.preferredWidth: 130
            text: root.bar ? root.bar.activeTableName : ""
            color: "#1f2a33"
            font.pixelSize: 11
            font.weight: Font.DemiBold
            elide: Text.ElideRight
            Accessible.name: "Active table " + text
        }
    }

    GridLayout {
        id: columnStructure
        visible: root.kind === "columnStructure"
        columns: 2
        columnSpacing: 6
        rowSpacing: 4
        Text { text: "Name"; color: "#344553"; font.pixelSize: 11 }
        TextField {
            id: columnNameBox
            objectName: "columnToolsName"
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            font.pixelSize: 11
            padding: 3
            text: root.columnName
            readOnly: true
            Accessible.name: "Column name"
            HoverHandler { id: colNameHover }
            ToolTip.visible: colNameHover.hovered
            ToolTip.text: "Renaming columns here is not supported yet."
            background: Rectangle { color: "#f3f5f6"; border.color: "#cfd7dd" }
        }
        Text { text: "Data type"; color: "#344553"; font.pixelSize: 11 }
        ComboBox {
            id: columnDataTypeBox
            objectName: "columnToolsDataType"
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            font.pixelSize: 11
            textRole: "label"
            valueRole: "value"
            model: [
                { label: "Text", value: "text" },
                { label: "Whole number", value: "whole_number" },
                { label: "Decimal number", value: "decimal_number" },
                { label: "True/False", value: "boolean" },
                { label: "Date", value: "date" },
                { label: "Date/time", value: "datetime" },
                { label: "Time", value: "time" }
            ]
            enabled: root.hasTypeChangeSlot && root.columnName !== "" && !root.columnStoreConverted
            HoverHandler { id: columnTypeHover }
            ToolTip.visible: columnTypeHover.hovered && root.columnStoreConverted
            ToolTip.text: root.studio ? root.studio.storeConvertedHint : ""
            currentIndex: {
                const types = ["text", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
                const found = types.indexOf(root.columnType)
                return found < 0 ? 0 : found
            }
            Accessible.name: "Column data type"
            background: Rectangle { color: columnDataTypeBox.enabled ? "#ffffff" : "#f3f5f6"; border.color: "#cfd7dd" }
            onActivated: {
                if (root.hasTypeChangeSlot && root.columnName !== "")
                    root.studio.setColumnType(root.columnName, String(currentValue))
                // A user selection breaks the declared binding; restore it so the combo
                // shows the column's real type after a rejected or failed change.
                currentIndex = Qt.binding(function() {
                    const types = ["text", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
                    const found = types.indexOf(root.columnType)
                    return found < 0 ? 0 : found
                })
            }
        }
    }

    GridLayout {
        id: columnFormatting
        visible: root.kind === "columnFormatting"
        columns: 4
        columnSpacing: 4
        rowSpacing: 4
        Text { text: "Format"; color: "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: columnFormatBox
            objectName: "columnToolsFormat"
            property string disabledReason: root.unsupportedColumnFormat
            Layout.columnSpan: 3
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            enabled: false
            model: []
            displayText: ""
            Accessible.name: "Format"
            Accessible.description: root.unsupportedColumnFormat
            HoverHandler { id: colFormatHover }
            ToolTip.visible: colFormatHover.hovered
            ToolTip.text: root.unsupportedColumnFormat
            background: Rectangle { color: "#f3f5f6"; border.color: "#dfe3e5" }
        }
        Repeater {
            model: ["$", "%", ",", ".00"]
            delegate: Button {
                id: colFormatButton
                required property string modelData
                objectName: "columnFormatButton"
                Layout.preferredWidth: 28
                Layout.preferredHeight: 22
                enabled: false
                padding: 0
                Accessible.name: "Format " + modelData
                Accessible.description: root.unsupportedColumnFormat
                HoverHandler { id: colBtnHover }
                ToolTip.visible: colBtnHover.hovered
                ToolTip.text: root.unsupportedColumnFormat
                background: Rectangle { color: "transparent" }
                contentItem: Text {
                    text: colFormatButton.modelData
                    color: "#a8afb5"
                    font.pixelSize: 12
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }

    GridLayout {
        id: columnProperties
        visible: root.kind === "columnProperties"
        columns: 2
        columnSpacing: 6
        rowSpacing: 4
        Text { text: "Summarization"; color: root.canEditColumnSummarization ? "#344553" : "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: columnSummarizationBox
            objectName: "columnToolsSummarization"
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            font.pixelSize: 11
            model: [
                { "label": "Don't summarize", "value": "auto" },
                { "label": "Sum", "value": "sum" },
                { "label": "Average", "value": "average" },
                { "label": "Count", "value": "count" }
            ]
            textRole: "label"
            valueRole: "value"
            currentIndex: {
                var values = ["auto", "sum", "average", "count"]
                return Math.max(0, values.indexOf(root.currentColumnSummarization))
            }
            enabled: root.canEditColumnSummarization
            Accessible.name: "Summarization for " + (root.columnName || "selected column")
            background: Rectangle { color: columnSummarizationBox.enabled ? "#ffffff" : "#f3f5f6"; border.color: "#cfd7dd" }
            onActivated: {
                if (root.canEditColumnSummarization && root.studio)
                    root.studio.set_column_default_summarization(
                        root.activeModelTableId,
                        root.columnName,
                        String(currentValue)
                    )
            }
        }
        Text { text: "Data category"; color: "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: columnDataCategoryBox
            objectName: "columnToolsDataCategory"
            property string disabledReason: "Data categories are not supported yet."
            Layout.preferredWidth: 130
            Layout.preferredHeight: 24
            enabled: false
            model: []
            displayText: ""
            Accessible.name: "Data category"
            Accessible.description: "Data categories are not supported yet."
            HoverHandler { id: colCategoryHover }
            ToolTip.visible: colCategoryHover.hovered
            ToolTip.text: "Data categories are not supported yet."
            background: Rectangle { color: "#f3f5f6"; border.color: "#dfe3e5" }
        }
    }

    RowLayout {
        id: columnSort
        visible: root.kind === "columnSort"
        spacing: 6
        Text { text: "Sort by column"; color: root.canEditColumnSortBy ? "#344553" : "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: columnSortByBox
            objectName: "columnToolsSortBy"
            Layout.preferredWidth: 140
            Layout.preferredHeight: 24
            font.pixelSize: 11
            model: root.columnSortOptions
            textRole: "label"
            valueRole: "value"
            currentIndex: {
                var options = root.columnSortOptions
                for (var index = 0; index < options.length; ++index) {
                    if (String(options[index].value) === root.currentColumnSortBy)
                        return index
                }
                return -1
            }
            enabled: root.canEditColumnSortBy
            Accessible.name: "Sort by column for " + (root.columnName || "selected column")
            delegate: ItemDelegate {
                required property var modelData
                width: columnSortByBox.width
                text: String(modelData.label)
                enabled: modelData.enabled !== false
            }
            background: Rectangle { color: columnSortByBox.enabled ? "#ffffff" : "#f3f5f6"; border.color: "#cfd7dd" }
            onActivated: {
                if (root.canEditColumnSortBy && root.studio)
                    root.studio.set_model_column_sort_by(
                        root.activeModelTableId,
                        root.columnName,
                        String(currentValue)
                    )
            }
        }
    }

    RowLayout {
        id: columnGroups
        visible: root.kind === "columnGroups"
        spacing: 6
        Text { text: "Data groups"; color: "#8d969c"; font.pixelSize: 11 }
        ComboBox {
            id: columnGroupsBox
            objectName: "columnToolsDataGroups"
            property string disabledReason: "Data groups are not supported yet."
            Layout.preferredWidth: 120
            Layout.preferredHeight: 24
            enabled: false
            model: []
            displayText: ""
            Accessible.name: "Data groups"
            Accessible.description: "Data groups are not supported yet."
            HoverHandler { id: colGroupsHover }
            ToolTip.visible: colGroupsHover.hovered
            ToolTip.text: "Data groups are not supported yet."
            background: Rectangle { color: "#f3f5f6"; border.color: "#dfe3e5" }
        }
    }
}
