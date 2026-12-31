import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "videoSelection"
    spacing: 10
    property var draft: ({})
    property var filters: ({})
    property var errors: ({})
    property bool scopePending: false
    readonly property bool valid: !scopePending && Object.keys(errors).length === 0
    readonly property string pendingMessage: scopePending && Object.keys(errors).length === 0
        ? qsTr("Apply the list range to load videos.")
        : qsTr("Changes pending. Correct the entries or undo to load videos.")
    readonly property var fields: ["title", "author", "tags", "duration", "quality", "date"]
    readonly property var names: [qsTr("Title"), qsTr("Author"), qsTr("Tags"), qsTr("Duration"),
                                  qsTr("Resolution"), qsTr("Publication date")]
    readonly property int count: fields.filter(key => draft[key] !== undefined).length
    readonly property bool scoped: !!(draft.scope && (draft.scope.lo || draft.scope.hi))
    readonly property string scopeSummary: errors.scope ? errorText(errors.scope)
        : !scoped ? qsTr("All list entries")
        : draft.scope.hi ? qsTr("Check positions %1–%2").arg(draft.scope.lo || 1).arg(draft.scope.hi)
                         : qsTr("From position %1 to the end").arg(draft.scope.lo)
    readonly property var qualities: appSettings.selection_qualities
    function focusEditor() { (add.enabled ? add : clear).forceActiveFocus(Qt.ShortcutFocusReason) }

    function errorText(code) {
        switch (code) {
        case "required": return qsTr("Enter a value.")
        case "regex": return qsTr("Invalid regular expression.")
        case "order": return qsTr("The end must be at least the start.")
        case "date": return qsTr("Enter a valid calendar date (YYYY-MM-DD).")
        case "duration": return qsTr("Enter whole minutes from 0 to 9999.")
        case "scope": return qsTr("Enter a position from 1 to 1000000.")
        case "quality": return qsTr("Choose a resolution.")
        default: return code ? qsTr("Check this value.") : ""
        }
    }
    function setDraft(rows, deferScope = false) {
        updateDraft(rows, deferScope, !deferScope)
    }
    function restoreDraft() {
        updateDraft(appSettings.video_selection(), false, false)
    }
    function updateDraft(rows, deferScope, commit) {
        const checked = appSettings.edit_video_selection(rows, commit)
        scopePending = deferScope
        draft = rows
        errors = checked.errors
        if (errors.scope || scopePending) scopeButton.checked = true
        if (valid) filters = checked.filters
    }
    function change(key, patch) {
        const rows = Object.assign({}, draft)
        rows[key] = Object.assign({}, rows[key], patch)
        setDraft(rows, key === "scope" || scopePending)
    }
    function remove(key) {
        const rows = Object.assign({}, draft)
        delete rows[key]
        setDraft(rows, key !== "scope" && scopePending)
    }
    Component.onCompleted: restoreDraft()
    GridLayout {
        id: header
        readonly property bool wide: width >= 820 * Math.max(1, appSettings.font_size / 12)
        Layout.fillWidth: true
        columns: wide ? 2 : 1
        columnSpacing: 20
        rowSpacing: 8
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 6
            Label { text: qsTr("Load filters"); font.bold: true; font.pixelSize: 22 * appSettings.font_size / 12; Accessible.role: Accessible.Heading }
            Label { text: qsTr("Choose which videos to include."); Layout.fillWidth: true; wrapMode: Text.Wrap }
            Label {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.muted
                visible: root.count > 0 || root.valid
                text: root.count ? qsTr("Only videos matching all filters.")
                    : root.scoped ? qsTr("All videos in the selected range are included.") : qsTr("All videos are included.")
            }
        }
        Flow {
            Layout.fillWidth: !header.wide
            Layout.preferredWidth: add.implicitWidth + (clear.visible ? clear.implicitWidth + spacing : 0)
            Layout.minimumWidth: 0
            spacing: 8
            AppButton {
                id: add
                objectName: "addFilterButton"
                enabled: root.count < root.fields.length
                text: qsTr("Add filter")
                highlighted: true
                background: Rectangle {
                    radius: 8
                    color: add.down ? Qt.darker(Theme.accent, 1.15) : Theme.accent
                    border.width: add.visualFocus ? 2 : 0
                    border.color: Theme.ink
                }
                palette.highlightedText: Theme.selectionInk
                onClicked: chooser.open()
                Menu {
                    id: chooser
                    y: add.height
                    property int selectedField: -1
                    function focusNewField() {
                        if (selectedField < 0) return
                        const row = rows.itemAt(selectedField)
                        selectedField = -1
                        if (row && row.visible) row.focusInput()
                    }
                    onClosed: Qt.callLater(focusNewField)
                    Repeater {
                        model: root.fields
                        MenuItem {
                            required property string modelData
                            required property int index
                            text: root.names[index]
                            enabled: root.draft[modelData] === undefined
                            onTriggered: {
                                chooser.selectedField = index
                                root.change(modelData, {op: index < 3 ? "contains" : "min"})
                                if (!chooser.visible) Qt.callLater(chooser.focusNewField)
                            }
                        }
                    }
                }
            }
            ToolButton {
                id: clear
                visible: root.count > 0
                text: qsTr("Remove all filters")
                onClicked: { root.setDraft(root.draft.scope ? {scope:root.draft.scope} : {}, root.scopePending); root.focusEditor() }
            }
        }
    }

    Repeater {
        id: rows
        model: root.fields
        delegate: ColumnLayout {
            id: row
            required property string modelData
            required property int index
            readonly property var rule: root.draft[modelData] || ({})
            readonly property string title: root.names[index]
            readonly property bool textual: index < 3
            readonly property string op: rule.op || (textual ? "contains" : "min")
            readonly property string feedback: root.errorText(root.errors[modelData])
            readonly property var modes: textual ? ["contains","starts","ends","exact","regex"] : ["min","max","between"]
            visible: root.draft[modelData] !== undefined
            Layout.fillWidth: true
            spacing: 4
            function focusInput() {
                if (textual) input.forceActiveFocus()
                else bounds.itemAt(op === "max" ? 1 : 0).focusInput()
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
            RowLayout {
                Layout.fillWidth: true
                Label { text: row.title; font.bold: true; Layout.fillWidth: true; wrapMode: Text.Wrap }
                ToolButton {
                    text: "×"; implicitWidth: 44; implicitHeight: 44
                    Accessible.name: qsTr("Remove filter") + " · " + row.title
                    onClicked: { root.remove(row.modelData); root.focusEditor() }
                }
            }
            GridLayout {
                Layout.fillWidth: true
                columns: width < 550 * Math.max(1, appSettings.font_size / 12) ? 1 : 2
                AppComboBox {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.maximumWidth: 250
                    Accessible.name: row.title + " · " + qsTr("Condition")
                    model: row.textual ? [qsTr("contains"),qsTr("starts with"),qsTr("ends with"),qsTr("is exactly"),qsTr("Regular expression …")]
                        : row.index === 5 ? [qsTr("from"),qsTr("until"),qsTr("between")]
                                          : [qsTr("at least"),qsTr("at most"),qsTr("between")]
                    currentIndex: row.modes.indexOf(row.op)
                    onActivated: index => root.change(row.modelData, {op: row.modes[index]})
                }
                AppTextField {
                    id: input
                    visible: row.textual
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: (row.op === "regex" ? row.rule.regex : row.rule.literal) || ""
                    font.family: row.op === "regex" ? "monospace" : root.fontFamily
                    Accessible.name: row.title; Accessible.description: row.feedback
                    onTextEdited: root.change(row.modelData, row.op === "regex" ? {regex:text} : {literal:text})
                }
                GridLayout {
                    columns: width >= 740 * Math.max(1, appSettings.font_size / 12) ? 2 : 1
                    columnSpacing: 16
                    visible: !row.textual
                    Layout.fillWidth: true
                    Repeater {
                        id: bounds
                        model: ["lo","hi"]
                        delegate: ColumnLayout {
                            id: bound
                            required property string modelData
                            required property int index
                            readonly property string value: row.rule[modelData] || ""
                            readonly property string label: index ? qsTr("Upper bound") : qsTr("Lower bound")
                            visible: row.op === "between" || (row.op === "min") === (index === 0)
                            Layout.fillWidth: true
                            function edit(value) { const patch = {}; patch[modelData] = value; root.change(row.modelData, patch) }
                            function focusInput() {
                                if (row.index === 3) number.forceActiveFocus()
                                else if (row.index === 4) quality.forceActiveFocus()
                                else day.focusInput()
                            }
                            RowLayout {
                                visible: row.index !== 5
                                Layout.fillWidth: true
                                Label {
                                    text: bound.label
                                    visible: row.op === "between"
                                    wrapMode: Text.Wrap
                                    Layout.maximumWidth: 140
                                }
                                AppTextField {
                                    id: number
                                    visible: row.index === 3; Layout.fillWidth: true; Layout.minimumWidth: 40
                                    text: bound.value; inputMethodHints: Qt.ImhDigitsOnly
                                    Accessible.name: row.title + " · " + bound.label
                                    Accessible.description: row.feedback
                                    onTextEdited: bound.edit(text)
                                }
                                Label { visible: row.index === 3; text: qsTr("min", "minutes") }
                                AppComboBox {
                                    id: quality
                                    visible: row.index === 4; Layout.fillWidth: true; Layout.minimumWidth: 0
                                    model: root.qualities
                                    currentIndex: model.indexOf(bound.value)
                                    displayText: currentIndex < 0 ? qsTr("Choose a resolution.") : currentText
                                    Accessible.name: row.title + " · " + bound.label
                                    Accessible.description: row.feedback
                                    onActivated: index => bound.edit(model[index])
                                }
                            }
                            Loader {
                                id: day
                                active: row.visible && row.index === 5 && bound.visible
                                visible: active
                                Layout.fillWidth: true
                                function focusInput() { if (item) item.focusInput() }
                                sourceComponent: SelectionDate {
                                    fieldLabel: row.title + " · " + bound.label
                                    iso: bound.value; feedback: row.feedback
                                    onEdited: value => bound.edit(value)
                                }
                            }
                        }
                    }
                }
            }
            Label {
                visible: text !== ""; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.muted
                text: row.index === 2 ? qsTr("At least one tag must match.")
                    : row.index === 4 ? qsTr("Compares the highest available resolution of the video.") : ""
            }
            Label { visible: row.op === "regex"; text: qsTr("Case is ignored."); color: Theme.muted }
            ToolButton { id: examples; visible: row.op === "regex"; text: qsTr("Pattern examples"); checkable: true }
            Label {
                visible: examples.visible && examples.checked
                text: qsTr("^Studio matches a prefix. A|B matches either alternative.")
                wrapMode: Text.Wrap; Layout.fillWidth: true
            }
            Label { visible: text !== ""; text: row.feedback; Layout.fillWidth: true; wrapMode: Text.Wrap; Accessible.role: Accessible.AlertMessage }
        }
    }
    readonly property string fontFamily: Qt.application.font.family
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
    AppButton {
        id: scopeButton
        objectName: "listRangeButton"
        flat: true; checkable: true; Layout.fillWidth: true
        text: qsTr("List range") + " · " + root.scopeSummary
        contentItem: Label { textFormat: Text.PlainText; text: (scopeButton.checked ? "▾  " : "▸  ") + scopeButton.text; wrapMode: Text.Wrap; verticalAlignment: Text.AlignVCenter }
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: scopeButton.checked; spacing: 5
        Label { text: qsTr("Positions in the original list, before filtering."); wrapMode: Text.Wrap; Layout.fillWidth: true }
        Repeater {
            model: ["lo", "hi"]
            delegate: ColumnLayout {
                required property string modelData
                Layout.fillWidth: true
                Label { id: positionLabel; text: parent.modelData === "lo" ? qsTr("Starting position") : qsTr("Ending position") }
                AppTextField {
                    Layout.fillWidth: true; Layout.maximumWidth: 240
                    Accessible.name: positionLabel.text; Accessible.description: root.errorText(root.errors.scope)
                    inputMethodHints: Qt.ImhDigitsOnly
                    placeholderText: parent.modelData === "lo" ? "1" : qsTr("To the end")
                    text: (root.draft.scope || {})[parent.modelData] || ""
                    onTextEdited: {
                        const patch = {op:"between"}
                        patch[parent.modelData] = text
                        root.change("scope", patch)
                    }
                }
            }
        }
        AppButton {
            visible: root.scopePending
            enabled: Object.keys(root.errors).length === 0
            text: qsTr("Apply list range")
            onClicked: root.setDraft(root.draft)
        }
        ToolButton { text: qsTr("All list entries"); visible: !!root.draft.scope; onClicked: root.remove("scope") }
    }
    Label { visible: !!root.errors.scope; text: root.errorText(root.errors.scope); Layout.fillWidth: true; wrapMode: Text.Wrap; Accessible.role: Accessible.AlertMessage }
    Label {
        text: root.valid ? qsTr("Filters are applied when loading.")
            : root.pendingMessage
        wrapMode: Text.Wrap; Layout.fillWidth: true; color: Theme.muted
    }
    ToolButton { visible: !root.valid; text: qsTr("Undo changes"); onClicked: root.restoreDraft() }
}
