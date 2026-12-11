import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: picker
    objectName: "desktopActionPicker"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(parent.width - 40, 650)
    height: Math.min(parent.height - 56, 500)
    modal: true
    focus: true
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, Theme.dark ? 0.48 : 0.32) }
    padding: 18
    title: reference ? qsTr("Keyboard shortcuts") : qsTr("Find an action")
    property bool reference: false
    property var entries: []
    property var returnFocus
    property var pending
    readonly property var matches: {
        const words = search.text.trim().toLocaleLowerCase().split(/\s+/)
        return entries.filter(entry => {
            const text = [entry.label, entry.group, entry.keywords || "", entry.nativeText || ""].join(" ").toLocaleLowerCase()
            return (reference || entry.available) && words.every(word => text.includes(word))
        })
    }

    function present(items, help) {
        returnFocus = parent.Window.window.activeFocusItem
        reference = help
        entries = items
        search.clear()
        open()
        search.forceActiveFocus(Qt.ShortcutFocusReason)
    }

    function choose(index) {
        const entry = matches[index]
        if (reference || !entry || !entry.available || pending) return
        pending = entry
        close()
    }

    function move(step) {
        if (!results.count) return
        results.currentIndex = Math.max(0, Math.min(results.count - 1, results.currentIndex + step))
        const entry = matches[results.currentIndex]
        search.Accessible.announce(entry.label + ", " + entry.group + " " + (entry.nativeText || ""), Accessible.Polite)
    }

    onMatchesChanged: if (results) results.currentIndex = matches.length ? 0 : -1
    onClosed: {
        const entry = pending
        pending = null
        entries = []
        if (returnFocus && returnFocus.visible && returnFocus.enabled) returnFocus.forceActiveFocus(Qt.ShortcutFocusReason)
        returnFocus = null
        if (entry && entry.available) entry.run()
    }

    background: Rectangle {
        color: Theme.surface
        radius: 12
        border.color: Theme.outline
        border.width: Theme.highContrast ? 2 : 1
    }
    header: RowLayout {
        Label {
            Layout.leftMargin: 20; Layout.topMargin: 12
            Layout.fillWidth: true
            text: picker.title
            color: Theme.ink
            font.bold: true
            font.pointSize: picker.font.pointSize + 3
            Accessible.role: Accessible.Heading
        }
        ToolButton {
            Layout.rightMargin: 10; Layout.topMargin: 8
            text: "×"
            Accessible.name: qsTr("Close")
            onClicked: picker.close()
        }
    }

    contentItem: ColumnLayout {
        spacing: 10
        AppTextField {
            id: search
            objectName: "actionSearch"
            Layout.fillWidth: true
            placeholderText: picker.reference ? qsTr("Search shortcuts") : qsTr("Search actions and settings")
            Accessible.name: placeholderText
            Keys.onDownPressed: picker.move(1)
            Keys.onUpPressed: picker.move(-1)
            Keys.onPressed: function(event) {
                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                    event.accepted = true
                    if (!event.isAutoRepeat) picker.choose(results.currentIndex)
                }
            }
        }
        ListView {
            id: results
            objectName: "actionResults"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: picker.matches
            keyNavigationEnabled: true
            Accessible.role: Accessible.List
            Accessible.name: picker.title
            highlightMoveDuration: 0
            ScrollBar.vertical: ScrollBar {}
            delegate: ItemDelegate {
                id: row
                required property var modelData
                required property int index
                width: results.width - 12
                height: Math.max(42, implicitHeight)
                highlighted: ListView.isCurrentItem
                Accessible.name: modelData.label + ", " + modelData.group + " " + (modelData.nativeText || "")
                onClicked: { results.currentIndex = index; picker.choose(index) }
                background: Rectangle {
                    radius: 6
                    color: row.highlighted || row.hovered ? Qt.tint(Theme.surface, Qt.alpha(Theme.accent, 0.16)) : "transparent"
                    border.width: row.highlighted ? 1 : 0
                    border.color: Theme.accent
                }
                contentItem: RowLayout {
                    spacing: 12
                    Label {
                        Layout.fillWidth: true
                        text: row.modelData.label
                        color: Theme.ink
                        elide: Text.ElideRight
                    }
                    Label {
                        text: row.modelData.group
                        color: Theme.muted
                        elide: Text.ElideRight
                        Layout.maximumWidth: row.width * 0.30
                    }
                    Label {
                        visible: text !== ""
                        text: row.modelData.nativeText || ""
                        font.bold: true
                        color: Theme.ink
                    }
                }
            }
            Label {
                anchors.centerIn: parent
                visible: results.count === 0
                text: qsTr("No matches")
                color: Theme.muted
            }
        }
    }
}
